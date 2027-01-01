# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for sending the agenda or minutes of a meeting to the committee by email (#599).

``smtplib`` is replaced by the recording fake of ``test_mail``. The central test of the issue:
no mail, in headers, text or attachment, contains text of a confidential item, whoever sends it.
Further: the function exists only with a relay (no button, API 409, route 404), who can be chosen,
the history entry with sender, time and names, the PDF only on request and the failure of the
relay.
"""

import email
import re
from datetime import date, timedelta

import pymupdf
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import (
    add_member,
    make_committee_item,
    make_committee_meeting,
    make_committee_section,
    make_group,
    make_user,
)
from tests.helpers import log_in
from tests.test_ausschuss_meeting_pages import sign_in, with_permissions
from tests.test_mail import FakeSMTP, FakeSMTPSSL, relay
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.roles import COMMITTEE_KEY, standard_role
from tutti.models import (
    CommitteeItem,
    CommitteeMeeting,
    CommitteeSeat,
    DecisionResult,
    Group,
    GroupRole,
    MeetingStatus,
    Membership,
    ObjectEvent,
    Role,
    RolePermission,
)
from tutti.modules.ausschuss.access import CONFIDENTIAL, READ, WRITE
from tutti.modules.ausschuss.common import Person
from tutti.modules.ausschuss.decisions import DecisionValues, create_decision
from tutti.modules.ausschuss.history import MEETING_KIND
from tutti.modules.ausschuss.offices import OfficeValues, create_office
from tutti.modules.ausschuss.seats import SeatValues, create_seat
from tutti.modules.ausschuss.send import committee_recipients
from tutti.ratelimit import DEFAULT_LIMITS, Limit, parse_limits

API = "/api/v1/g/beispiel/committee"
WEB = "/g/beispiel/committee"
SECRET = "Gehalt der Dirigentin"
SECRET_PREPARATION = "Vorschlag Abfindung Kassier"
SECRET_DECISION = "Kündigung Hausmeister beschlossen"
PUBLIC_DECISION = "Probenraum wird gemietet"


@pytest.fixture(autouse=True)
def fake_smtp(monkeypatch: pytest.MonkeyPatch) -> type[FakeSMTP]:
    """Replaces both smtplib connection classes by the recording fake.

    :param monkeypatch: Pytest monkeypatch.
    :return: The fake class, whose ``instances`` lists the connections.
    """
    FakeSMTP.instances = []
    FakeSMTP.fail_with = None
    FakeSMTP.fail_at = ""
    import smtplib

    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTPSSL)
    return FakeSMTP


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the module Ausschuss switched on.

    :return: The group.
    """
    group = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    group.enabled_modules = [*group.enabled_modules, "ausschuss"]
    db_session.commit()
    return group


@pytest.fixture
def meeting(db_session: Session, group: Group) -> CommitteeMeeting:
    """Creates a meeting with a public and a confidential item, each with text and a decision.

    :return: The meeting.
    """
    meeting = make_committee_meeting(db_session, group, date(2027, 5, 12), title="Sitzung Mai")
    section = make_committee_section(db_session, group, meeting, "Vorstand")
    public = make_committee_item(db_session, group, section, "Probenraum")
    secret = make_committee_item(db_session, group, section, SECRET, confidential=True)
    secret.preparation = SECRET_PREPARATION
    create_decision(
        db_session, group, meeting, DecisionValues(text=PUBLIC_DECISION, item_id=public.id)
    )
    create_decision(
        db_session, group, meeting, DecisionValues(text=SECRET_DECISION, item_id=secret.id)
    )
    db_session.commit()
    return meeting


def seat_member(
    db: Session, group: Group, name: str, *keys: str, email_address: bool = True
) -> Membership:
    """Creates a member with the given permissions and a seat in the line-up.

    :param db: Database session.
    :param group: The group.
    :param name: Name of the person.
    :param keys: Permission keys of the role.
    :param email_address: Whether the account has an address.
    :return: The membership.
    """
    user, membership = with_permissions(db, group, name, *keys)
    if not email_address:
        user.email = None
    create_seat(db, group, SeatValues(Person(membership_id=membership.id)))
    db.commit()
    return membership


@pytest.fixture
def committee(db_session: Session, group: Group) -> dict[str, Membership]:
    """Builds a line-up: two readers, one without right, one without address, one ended seat.

    :return: Memberships by name.
    """
    found = {
        "anna": seat_member(db_session, group, "Anna", READ),
        "ben": seat_member(db_session, group, "Ben", READ, CONFIDENTIAL),
        "clara": seat_member(db_session, group, "Clara"),
        "dora": seat_member(db_session, group, "Dora", READ, email_address=False),
    }
    gone = seat_member(db_session, group, "Emil", READ)
    seat = db_session.scalars(
        select(CommitteeSeat).where(CommitteeSeat.membership_id == gone.id)
    ).one()
    seat.active_to = date(2020, 1, 1)
    create_seat(db_session, group, SeatValues(Person(name="Gast ohne Konto")))
    db_session.commit()
    return found


@pytest.fixture
def mail_on(app: FastAPI, settings: Settings) -> Settings:
    """Switches the relay on for the app under test.

    :return: The settings with a relay.
    """
    custom = relay(settings)
    app.state.settings = custom
    return custom


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Connects the app to a fake identity provider.

    :return: The fake IdP.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


@pytest.fixture
def maintainer(db_session: Session, group: Group, idp: FakeIdp) -> dict[str, str]:
    """Makes an API member with the role Ausschuss (every right, confidential items included).

    :return: Authorization header.
    """
    membership = api_member(db_session, group, Role.MEMBER, subject="sub-all")
    membership.roles = [standard_role(db_session, group.id, COMMITTEE_KEY)]
    db_session.commit()
    return bearer(idp.token(sub="sub-all", email="all@example.org"))


def everything_of(message) -> str:  # noqa: ANN001
    """Collects all text of a mail: headers, body and the text of attached PDFs.

    :param message: The ``EmailMessage`` the fake relay took.
    :return: One string to search.
    """
    parts = [str(message)]
    for part in message.iter_attachments():
        content = part.get_content()
        if part.get_content_type() == "application/pdf":
            document = pymupdf.open(stream=content, filetype="pdf")
            parts.append(" ".join(page.get_text() for page in document))
            parts.append(part.get_filename() or "")
    return "\n".join(parts)


def sent_mails() -> list:
    """Lists every mail the fake relay took.

    :return: The messages in the order sent.
    """
    return [message for connection in FakeSMTP.instances for message in connection.sent]


def ids(*members: Membership) -> list[str]:
    """Writes membership ids for a request.

    :param members: The members.
    :return: Ids as text.
    """
    return [str(member.id) for member in members]


# --- Without a relay --------------------------------------------------------------------------


def test_without_a_relay_there_is_no_button_and_the_api_refuses(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    meeting: CommitteeMeeting,
    committee: dict[str, Membership],
    maintainer: dict[str, str],
) -> None:
    """The page works, shows no sending, the API answers 409 and the form route 404."""
    sign_in(client, settings, db_session, group, READ, WRITE)

    page = client.get(f"{WEB}/meetings/{meeting.id}")
    api = client.post(
        f"{API}/meetings/{meeting.id}/send",
        headers=maintainer,
        json={"member_ids": ids(committee["anna"])},
    )
    recipients = client.get(f"{API}/meetings/{meeting.id}/recipients", headers=maintainer)
    form = client.post(
        f"{WEB}/meetings/{meeting.id}/send",
        data={"members": ids(committee["anna"])},
        follow_redirects=False,
    )

    assert page.status_code == 200 and "An Ausschuss senden" not in page.text
    assert "Dokument hinzufügen" in page.text
    assert api.status_code == 409 and api.json()["detail"]["code"] == "mail_not_configured"
    assert recipients.status_code == 409
    assert form.status_code == 404
    assert sent_mails() == []


def test_with_a_relay_the_button_and_the_dialog_show_the_recipients(
    client: TestClient,
    settings: Settings,
    mail_on: Settings,
    db_session: Session,
    group: Group,
    meeting: CommitteeMeeting,
    committee: dict[str, Membership],
) -> None:
    """The dialog lists the people with address and read right, preselected."""
    sign_in(client, settings, db_session, group, READ, WRITE)

    page = client.get(f"{WEB}/meetings/{meeting.id}").text

    assert "An Ausschuss senden" in page
    assert "Anna" in page and "Ben" in page
    dialog = page.split('id="send-modal"')[1].split('class="modal fade"')[0]
    for hidden in ("Clara", "Dora", "Emil", "Gast ohne Konto"):
        assert hidden not in dialog
    assert page.count("checked") >= 2
    assert SECRET not in page


def test_the_recipients_are_the_current_line_up_with_address_and_read_right(
    client: TestClient,
    mail_on: Settings,
    meeting: CommitteeMeeting,
    committee: dict[str, Membership],
    maintainer: dict[str, str],
) -> None:
    """Nobody without address, read right, seat or with an ended seat is offered."""
    answer = client.get(f"{API}/meetings/{meeting.id}/recipients", headers=maintainer).json()

    assert answer["what"] == "agenda"
    assert {entry["membership_id"] for entry in answer["recipients"]} == set(
        ids(committee["anna"], committee["ben"])
    )
    assert all(entry["in_committee"] for entry in answer["recipients"])


def test_auditors_are_offered_but_not_preselected(
    client: TestClient,
    settings: Settings,
    mail_on: Settings,
    db_session: Session,
    group: Group,
    meeting: CommitteeMeeting,
    committee: dict[str, Membership],
    maintainer: dict[str, str],
) -> None:
    """Somebody outside the committee can be added by hand (#1452)."""
    offices = {
        name: create_office(db_session, group, OfficeValues(name, in_committee=belongs)).id
        for name, belongs in (("Kassier", True), ("Kassenprüfer", False))
    }
    for name, office in (("anna", "Kassier"), ("ben", "Kassenprüfer")):
        seat = db_session.scalars(
            select(CommitteeSeat).where(CommitteeSeat.membership_id == committee[name].id)
        ).one()
        seat.office_id = offices[office]
    db_session.commit()
    anna, ben = ids(committee["anna"], committee["ben"])

    answer = client.get(f"{API}/meetings/{meeting.id}/recipients", headers=maintainer).json()
    sign_in(client, settings, db_session, group, READ, WRITE)
    page = client.get(f"{WEB}/meetings/{meeting.id}").text

    chosen = {entry["membership_id"]: entry["in_committee"] for entry in answer["recipients"]}
    assert chosen == {anna: True, ben: False}
    assert re.search(rf'value="{anna}" checked>', page)
    assert re.search(rf'value="{ben}">', page)
    assert "ist nicht vorausgewählt" in page


# --- What is sent -----------------------------------------------------------------------------


def test_the_agenda_goes_as_a_link_to_each_person_alone(
    client: TestClient,
    mail_on: Settings,
    db_session: Session,
    meeting: CommitteeMeeting,
    committee: dict[str, Membership],
    maintainer: dict[str, str],
) -> None:
    """One mail per person, no attachment by default, the public items and the link in the text."""
    response = client.post(
        f"{API}/meetings/{meeting.id}/send",
        headers=maintainer,
        json={"member_ids": ids(committee["anna"], committee["ben"])},
    )

    assert response.status_code == 200
    assert response.json()["what"] == "agenda" and response.json()["attached"] is False
    mails = sent_mails()
    assert len(mails) == 2
    assert {mail["To"] for mail in mails} == {
        committee["anna"].user.email,
        committee["ben"].user.email,
    }
    body = mails[0].get_body().get_content()
    assert "Probenraum" in body
    assert f"/g/beispiel/committee/meetings/{meeting.id}" in body
    assert list(mails[0].iter_attachments()) == []


@pytest.mark.parametrize("attach", [False, True])
def test_no_mail_contains_confidential_text(
    client: TestClient,
    mail_on: Settings,
    db_session: Session,
    meeting: CommitteeMeeting,
    committee: dict[str, Membership],
    maintainer: dict[str, str],
    attach: bool,
) -> None:
    """Item title, preparation and decision of a confidential item never reach any mail.

    Holds for the agenda and the minutes, with and without the PDF, and although the sender holds
    the right for confidential items.
    """
    for status in (MeetingStatus.PLANNED, MeetingStatus.REVIEW, MeetingStatus.FINAL):
        meeting.status = status
        db_session.commit()
        client.post(
            f"{API}/meetings/{meeting.id}/send",
            headers=maintainer,
            json={"member_ids": ids(committee["ben"]), "attach_pdf": attach},
        )

    mails = sent_mails()
    assert len(mails) == 3
    for mail in mails:
        text = everything_of(mail)
        for secret in (SECRET, SECRET_PREPARATION, SECRET_DECISION):
            assert secret not in text
    minutes = mails[-1].get_body().get_content()
    assert PUBLIC_DECISION in minutes and "Probenraum" in minutes


def test_the_pdf_is_attached_only_on_request_and_without_confidential_items(
    client: TestClient,
    mail_on: Settings,
    meeting: CommitteeMeeting,
    committee: dict[str, Membership],
    maintainer: dict[str, str],
) -> None:
    """With ``attach_pdf`` one PDF named for the version without confidential items goes along."""
    response = client.post(
        f"{API}/meetings/{meeting.id}/send",
        headers=maintainer,
        json={"member_ids": ids(committee["anna"]), "attach_pdf": True},
    )

    assert response.json()["attached"] is True
    (attachment,) = list(sent_mails()[0].iter_attachments())
    assert attachment.get_content_type() == "application/pdf"
    assert attachment.get_filename() == "2027_05_12_Ausschusssitzung_ohne_Vertrauliches.pdf"
    assert email.message_from_bytes(bytes(sent_mails()[0])).is_multipart()
    # The real PDF (#599): the public item is in it, nothing of the confidential one
    pdf_text = " ".join(
        page.get_text() for page in pymupdf.open(stream=attachment.get_content(), filetype="pdf")
    )
    assert "Probenraum" in pdf_text
    assert SECRET not in pdf_text and SECRET_PREPARATION not in pdf_text


# --- History ----------------------------------------------------------------------------------


def test_sending_is_written_to_the_history_with_sender_time_and_names(
    client: TestClient,
    mail_on: Settings,
    db_session: Session,
    meeting: CommitteeMeeting,
    committee: dict[str, Membership],
    maintainer: dict[str, str],
) -> None:
    """The entry names the people (no addresses) and who sent it."""
    client.post(
        f"{API}/meetings/{meeting.id}/send",
        headers=maintainer,
        json={"member_ids": ids(committee["anna"], committee["ben"])},
    )

    entry = db_session.scalars(
        select(ObjectEvent).where(
            ObjectEvent.kind == MEETING_KIND,
            ObjectEvent.object_id == meeting.id,
            ObjectEvent.event == "sent",
        )
    ).one()
    assert entry.occurred_at is not None and entry.actor_id is not None
    assert entry.data["recipients"] == ["Anna", "Ben"]
    assert entry.data["attached"] is False
    assert "@" not in str(entry.data)


# --- Refusals ---------------------------------------------------------------------------------


def test_a_reader_may_not_send(
    client: TestClient,
    mail_on: Settings,
    db_session: Session,
    group: Group,
    meeting: CommitteeMeeting,
    committee: dict[str, Membership],
    idp: FakeIdp,
) -> None:
    """Sending needs ``ausschuss.schreiben``."""
    membership = api_member(db_session, group, Role.MEMBER, subject="sub-reader")
    role = GroupRole(group_id=group.id, name="Leser")
    role.permissions = [RolePermission(permission=READ)]
    db_session.add(role)
    membership.roles = [role]
    db_session.commit()
    headers = bearer(idp.token(sub="sub-reader", email="r@example.org"))

    response = client.post(
        f"{API}/meetings/{meeting.id}/send",
        headers=headers,
        json={"member_ids": ids(committee["anna"])},
    )

    assert response.status_code == 403 and sent_mails() == []


def test_people_who_cannot_receive_it_cancelled_meetings_and_a_failing_relay(
    client: TestClient,
    mail_on: Settings,
    db_session: Session,
    meeting: CommitteeMeeting,
    committee: dict[str, Membership],
    maintainer: dict[str, str],
) -> None:
    """Unknown recipients, nobody chosen and cancelled meetings are 422; a failing relay is 502."""
    url = f"{API}/meetings/{meeting.id}/send"
    refused = client.post(url, headers=maintainer, json={"member_ids": ids(committee["clara"])})
    empty = client.post(url, headers=maintainer, json={"member_ids": []})
    meeting.status = MeetingStatus.CANCELLED
    db_session.commit()
    cancelled = client.post(url, headers=maintainer, json={"member_ids": ids(committee["anna"])})
    meeting.status = MeetingStatus.PLANNED
    db_session.commit()
    FakeSMTP.fail_with = ConnectionRefusedError()
    FakeSMTP.fail_at = "connect"
    failing = client.post(url, headers=maintainer, json={"member_ids": ids(committee["anna"])})

    assert (refused.status_code, empty.status_code, cancelled.status_code) == (422, 422, 409)
    assert failing.status_code == 502
    assert (
        db_session.scalars(select(ObjectEvent).where(ObjectEvent.event == "sent")).first() is None
    )


def test_a_meeting_of_another_group_is_unknown(
    client: TestClient,
    mail_on: Settings,
    db_session: Session,
    meeting: CommitteeMeeting,
    committee: dict[str, Membership],
    idp: FakeIdp,
) -> None:
    """A member of another group gets 404 for the meeting."""
    other = make_group(db_session, "andere")
    other.enabled_modules = [*other.enabled_modules, "ausschuss"]
    db_session.commit()
    api_member(db_session, other, Role.MEMBER, subject="sub-fremd")
    headers = bearer(idp.token(sub="sub-fremd", email="f@example.org"))

    response = client.post(
        f"{API}/meetings/{meeting.id}/send",
        headers=headers,
        json={"member_ids": ids(committee["anna"])},
    )

    assert response.status_code == 404


# --- Web --------------------------------------------------------------------------------------


def test_the_form_sends_and_the_page_confirms(
    client: TestClient,
    settings: Settings,
    mail_on: Settings,
    db_session: Session,
    group: Group,
    meeting: CommitteeMeeting,
    committee: dict[str, Membership],
) -> None:
    """The dialog posts the chosen people; a reader without the right gets 403."""
    sign_in(client, settings, db_session, group, READ, WRITE)

    response = client.post(
        f"{WEB}/meetings/{meeting.id}/send",
        data={"members": ids(committee["anna"]), "attach_pdf": "1"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert len(sent_mails()) == 1
    assert len(list(sent_mails()[0].iter_attachments())) == 1
    other = make_user(db_session, "Leser")
    add_member(db_session, group, other, Role.MEMBER)
    log_in(client, other, settings)
    assert client.post(f"{WEB}/meetings/{meeting.id}/send", data={}).status_code == 403


# --- Limit and subject --------------------------------------------------------------------------


def test_sending_is_rate_limited_on_the_page_and_in_the_api(
    app: FastAPI,
    client: TestClient,
    settings: Settings,
    mail_on: Settings,
    db_session: Session,
    group: Group,
    meeting: CommitteeMeeting,
    committee: dict[str, Membership],
    maintainer: dict[str, str],
) -> None:
    """With ``committee_mail=1/3600`` the second sending of a user answers 429 (#599)."""
    app.state.settings = mail_on.model_copy(update={"rate_limits_enabled": True})
    app.state.rate_limits = parse_limits("committee_mail=1/3600")
    url = f"{API}/meetings/{meeting.id}/send"
    body = {"member_ids": ids(committee["anna"])}

    first = client.post(url, headers=maintainer, json=body)
    second = client.post(url, headers=maintainer, json=body)

    assert (first.status_code, second.status_code) == (200, 429)
    assert second.headers["Retry-After"] == "3600"
    assert len(sent_mails()) == 1
    assert DEFAULT_LIMITS["committee_mail"] == Limit(10, 3600)

    # The form counts per user too; the signed-in web user has an own counter
    sign_in(client, settings, db_session, group, READ, WRITE)
    web = [
        client.post(
            f"{WEB}/meetings/{meeting.id}/send",
            data={"members": ids(committee["anna"])},
            follow_redirects=False,
        ).status_code
        for _ in range(2)
    ]
    assert web == [303, 429]


def test_a_line_break_in_the_title_cannot_add_a_header(
    client: TestClient,
    mail_on: Settings,
    db_session: Session,
    meeting: CommitteeMeeting,
    committee: dict[str, Membership],
    maintainer: dict[str, str],
) -> None:
    """A title with CR/LF is sent as a one-line subject without an extra Bcc header."""
    meeting.title = "Titel\r\nBcc: x@example.org"
    db_session.commit()

    response = client.post(
        f"{API}/meetings/{meeting.id}/send",
        headers=maintainer,
        json={"member_ids": ids(committee["anna"])},
    )

    assert response.status_code == 200
    (message,) = sent_mails()
    assert message["Bcc"] is None
    assert "\n" not in message["Subject"] and "\r" not in message["Subject"]
    assert "Titel Bcc: x@example.org" in message["Subject"]


def test_subject_and_text_write_the_day_like_the_pdf(
    db_session: Session, mail_on: Settings, group: Group, meeting: CommitteeMeeting
) -> None:
    """German gets 12.05.2027, English the month name, in the subject and in the text."""
    from tutti.i18n import reset_language, set_language
    from tutti.modules.ausschuss.send import AGENDA, compose

    german = compose(db_session, mail_on, group, meeting, AGENDA)
    token = set_language("en")
    try:
        english = compose(db_session, mail_on, group, meeting, AGENDA)
    finally:
        reset_language(token)

    assert "12.05.2027" in german[0] and "12.05.2027" in german[1]
    assert "May 12, 2027" in english[0] and "May 12, 2027" in english[1]
    assert "Tagesordnung" not in english[0] and "05.2027" not in english[1]


def test_the_mail_says_whether_a_motion_was_accepted_or_rejected(
    db_session: Session, mail_on: Settings, group: Group, meeting: CommitteeMeeting
) -> None:
    """Every decision stands with its result and, once the minutes are closed, its number (#1090).

    A rejected motion must not read as if it had been decided; confidential ones stay away.
    """
    from tutti.modules.ausschuss.meetings import close_meeting
    from tutti.modules.ausschuss.send import MINUTES, compose

    item = db_session.scalars(
        select(CommitteeItem).where(CommitteeItem.title == "Probenraum")
    ).one()
    create_decision(
        db_session,
        group,
        meeting,
        DecisionValues(
            text="Der Probenraum wird verkauft",
            item_id=item.id,
            result=DecisionResult.REJECTED,
        ),
    )
    meeting.status = MeetingStatus.REVIEW
    db_session.commit()

    draft = compose(db_session, mail_on, group, meeting, MINUTES)[1].splitlines()

    assert f"- angenommen: {PUBLIC_DECISION}" in draft
    assert "- abgelehnt: Der Probenraum wird verkauft" in draft

    keeper = make_user(db_session, "Iris Beispiel")
    close_meeting(db_session, meeting, keeper, require_signatures=False)
    db_session.commit()

    text = compose(db_session, mail_on, group, meeting, MINUTES)[1]

    lines = text.splitlines()
    public = next(line for line in lines if PUBLIC_DECISION in line)
    rejected = next(line for line in lines if "verkauft" in line)
    assert re.fullmatch(rf"- 2027-00\d, angenommen: {re.escape(PUBLIC_DECISION)}", public)
    assert re.fullmatch(r"- 2027-00\d, abgelehnt: Der Probenraum wird verkauft", rejected)
    assert SECRET_DECISION not in text


def test_the_line_up_of_the_right_day_gets_the_mail(db_session: Session) -> None:
    """The agenda goes to the line-up of the meeting day, everything else to that of today."""
    group = make_group(db_session, "beispiel")
    group.enabled_modules = [*group.enabled_modules, "ausschuss"]
    change = today() + timedelta(days=20)
    members = {}
    for name in ("Alt", "Neu"):
        user = make_user(db_session, name, is_admin=True)
        members[name] = add_member(db_session, group, user).id
    db_session.flush()
    for name, period in (
        ("Alt", {"active_to": change - timedelta(days=1)}),
        ("Neu", {"active_from": change}),
    ):
        create_seat(db_session, group, SeatValues(Person(membership_id=members[name]), **period))
    soon = make_committee_meeting(db_session, group, today() + timedelta(days=5))
    later = make_committee_meeting(db_session, group, change + timedelta(days=5))
    past = make_committee_meeting(db_session, group, today() - timedelta(days=5))

    def reached(meeting: CommitteeMeeting | None) -> list[object]:
        """Lists the members a mail could go to."""
        return [each.membership_id for each in committee_recipients(db_session, group, meeting)]

    assert reached(None) == reached(soon) == reached(past) == [members["Alt"]]
    assert reached(later) == [members["Neu"]]
