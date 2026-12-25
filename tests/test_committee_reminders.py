# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the reminder mail to the responsibles of topics before a meeting (#842).

``smtplib`` is replaced by the recording fake of ``test_mail``. The moment is passed to the
service, so no test waits for a clock.
"""

import smtplib
from datetime import date, datetime, time, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import (
    make_committee_item,
    make_committee_meeting,
    make_committee_section,
    make_committee_topic,
    make_group,
    make_rubric,
)
from tests.helpers import log_in
from tests.test_ausschuss_meeting_pages import with_permissions
from tests.test_mail import FakeSMTP, FakeSMTPSSL, relay
from tutti.config import Settings
from tutti.mail import MailError
from tutti.models import (
    AccountState,
    CommitteeMeeting,
    CommitteeReminderSent,
    CommitteeSettings,
    Group,
    GroupRole,
    MeetingStatus,
    Membership,
    RolePermission,
)
from tutti.models.base import utc_now
from tutti.modules.ausschuss import reminders as reminders_module
from tutti.modules.ausschuss.access import CONFIDENTIAL, READ, TEMPLATES
from tutti.modules.ausschuss.common import CommitteeError
from tutti.modules.ausschuss.meetings import (
    cancel_meeting,
    reinstate_meeting,
    reschedule_meeting,
)
from tutti.modules.ausschuss.reminders import (
    ReminderSettings,
    due_reminders,
    reminder_settings,
    send_reminders,
    store_reminder_settings,
)
from tutti.modules.ausschuss.responsibles import set_rubric_responsibles, set_topic_responsibles

DAY = date(2027, 5, 12)
BASE = "/g/beispiel/committee"
API = "/api/v1/g/beispiel/committee"


def local(day: int, hour: int, minute: int = 0) -> datetime:
    """Builds a moment of May 2027 in the local time zone, as the service reads it.

    :param day: Day of May 2027.
    :param hour: Hour.
    :param minute: Minute.
    :return: Timezone-aware moment.
    """
    return datetime(2027, 5, day, hour, minute).astimezone()


# Default settings: 3 days before at 18:00 -> due from 9 May 18:00, meeting on 12 May at 19:00
DUE = local(9, 18)
EARLY = local(9, 17, 59)


@pytest.fixture(autouse=True)
def fake_smtp(monkeypatch: pytest.MonkeyPatch) -> type[FakeSMTP]:
    """Replaces both smtplib connection classes by the recording fake.

    :param monkeypatch: Pytest monkeypatch.
    :return: The fake class.
    """
    FakeSMTP.instances = []
    FakeSMTP.fail_with = None
    FakeSMTP.fail_at = ""
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTPSSL)
    return FakeSMTP


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the module Ausschuss switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    group = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    group.enabled_modules = [*group.enabled_modules, "ausschuss"]
    db_session.commit()
    return group


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Connects the app to a fake identity provider.

    :param app: App under test.
    :param settings: Settings of the test.
    :return: The fake IdP.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


@pytest.fixture
def mail_settings(settings: Settings) -> Settings:
    """Settings with a configured relay and a base address.

    :param settings: Settings of the test.
    :return: The changed settings.
    """
    return relay(settings, base_url="https://tutti.example.org")


def sent_mails() -> list:
    """Lists every mail the fake relay took.

    :return: The messages in the order sent.
    """
    return [message for connection in FakeSMTP.instances for message in connection.sent]


def person(db: Session, group: Group, name: str, *keys: str) -> Membership:
    """Creates a member with the given permissions.

    :param db: Database session.
    :param group: The group.
    :param name: Name of the person.
    :param keys: Permission keys.
    :return: The membership.
    """
    return with_permissions(db, group, name, *keys)[1]


def enable(db: Session, group: Group, **changes: object) -> None:
    """Switches the reminders on for the group.

    :param db: Database session.
    :param group: The group.
    :param changes: Settings that differ from the defaults.
    """
    values = {"enabled": True, **changes}
    store_reminder_settings(db, group, ReminderSettings(**values))
    db.commit()


def agenda(db: Session, group: Group, *topics, secret_item: bool = False) -> CommitteeMeeting:
    """Creates a meeting at 19:00 whose agenda lists the topics.

    :param db: Database session.
    :param group: The group.
    :param topics: The topics on the agenda.
    :param secret_item: Whether the items are flagged confidential.
    :return: The meeting.
    """
    meeting = make_committee_meeting(db, group, DAY, title="Sitzung Mai")
    meeting.starts_at = time(19, 0)
    section = make_committee_section(db, group, meeting, "Vorstand")
    for topic in topics:
        item = make_committee_item(db, group, section, topic.title, confidential=secret_item)
        item.topic_id = topic.id
    db.commit()
    return meeting


def test_off_by_default_nothing_is_due(
    db_session: Session, group: Group, mail_settings: Settings
) -> None:
    """A group that never set anything gets no reminder, with a meeting and a responsible."""
    anna = person(db_session, group, "Anna", READ)
    topic = make_committee_topic(db_session, group, "Probenraum")
    set_topic_responsibles(db_session, group, topic, [anna.id])
    agenda(db_session, group, topic)
    db_session.commit()

    assert reminder_settings(db_session, group) == ReminderSettings(False, 3, 18)
    assert due_reminders(db_session, DUE) == []
    assert send_reminders(db_session, mail_settings, DUE) == 0
    assert sent_mails() == []


def test_due_at_the_local_hour_and_not_before(
    db_session: Session, group: Group, mail_settings: Settings
) -> None:
    """The reminder is due from the hour of the day ``days_before`` before the meeting."""
    anna = person(db_session, group, "Anna", READ)
    topic = make_committee_topic(db_session, group, "Probenraum")
    set_topic_responsibles(db_session, group, topic, [anna.id])
    agenda(db_session, group, topic)
    enable(db_session, group)

    assert due_reminders(db_session, EARLY) == []
    assert send_reminders(db_session, mail_settings, EARLY) == 0
    assert [reminder.membership_id for reminder in due_reminders(db_session, DUE)] == [anna.id]

    enable(db_session, group, days_before=1, hour=8)
    assert due_reminders(db_session, local(10, 17)) == []
    assert len(due_reminders(db_session, local(11, 8))) == 1


def test_one_mail_per_person_with_rubric_and_topic_responsibles(
    db_session: Session, group: Group, mail_settings: Settings
) -> None:
    """Responsibles of the rubric and of the topic get one mail each, listing their topics."""
    anna = person(db_session, group, "Anna", READ)
    ben = person(db_session, group, "Ben", READ)
    rubric = make_rubric(db_session, group, "Finanzen")
    set_rubric_responsibles(db_session, group, rubric, [anna.id])
    first = make_committee_topic(db_session, group, "Jahresabschluss")
    first.rubric_id = rubric.id
    second = make_committee_topic(db_session, group, "Probenraum")
    third = make_committee_topic(db_session, group, "Ohne Zuständige")
    set_topic_responsibles(db_session, group, first, [ben.id])
    set_topic_responsibles(db_session, group, second, [anna.id, ben.id])
    agenda(db_session, group, first, second, third)
    enable(db_session, group)

    assert send_reminders(db_session, mail_settings, DUE) == 2

    mails = {message["To"]: message for message in sent_mails()}
    assert set(mails) == {anna.user.email, ben.user.email}
    body = mails[anna.user.email].get_content()
    assert "Jahresabschluss (Finanzen)" in body
    assert "Probenraum" in body
    assert "Ohne Zuständige" not in body
    assert f"https://tutti.example.org/g/beispiel/committee/topics/{second.id}" in body
    assert "https://tutti.example.org/g/beispiel/committee/meetings/" in body
    assert "Stadtkapelle Beispielstadt" in mails[anna.user.email]["Subject"]
    assert "Probenraum" in mails[ben.user.email].get_content()


def test_a_second_run_sends_nothing(
    db_session: Session, group: Group, mail_settings: Settings
) -> None:
    """The record of sent reminders keeps each person to one mail per meeting."""
    anna = person(db_session, group, "Anna", READ)
    topic = make_committee_topic(db_session, group, "Probenraum")
    set_topic_responsibles(db_session, group, topic, [anna.id])
    agenda(db_session, group, topic)
    enable(db_session, group)

    assert send_reminders(db_session, mail_settings, DUE) == 1
    assert send_reminders(db_session, mail_settings, local(10, 9)) == 0
    assert len(sent_mails()) == 1
    assert len(db_session.scalars(select(CommitteeReminderSent)).all()) == 1


def one_topic_for(db: Session, group: Group, *people: Membership) -> None:
    """Puts one topic with the given responsibles on a meeting and switches the reminders on.

    :param db: Database session.
    :param group: The group.
    :param people: The responsible members.
    """
    topic = make_committee_topic(db, group, "Probenraum")
    set_topic_responsibles(db, group, topic, [each.id for each in people])
    agenda(db, group, topic)
    enable(db, group)


def records(db: Session) -> list[CommitteeReminderSent]:
    """Reads the records of the reminders, oldest first.

    :param db: Database session.
    :return: The rows.
    """
    db.expire_all()
    return list(db.scalars(select(CommitteeReminderSent).order_by(CommitteeReminderSent.id)))


def test_a_failed_mail_keeps_its_record_and_does_not_stop_the_others(
    db_session: Session, group: Group, mail_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With two recipients where only the first mail fails, the second is still sent."""
    anna = person(db_session, group, "Anna", READ)
    ben = person(db_session, group, "Ben", READ)
    one_topic_for(db_session, group, anna, ben)
    real = reminders_module.send_mail
    first = due_reminders(db_session, DUE)[0]

    def flaky(settings: Settings, to: str, subject: str, text: str) -> None:
        if to == first.email:
            raise MailError("down")
        real(settings, to, subject, text)

    monkeypatch.setattr(reminders_module, "send_mail", flaky)

    assert send_reminders(db_session, mail_settings, DUE) == 1

    assert [message["To"] for message in sent_mails()] != [first.email]
    assert len(sent_mails()) == 1
    failed = [each for each in records(db_session) if each.membership_id == first.membership_id]
    assert len(failed) == 1
    assert failed[0].sent_at is None and failed[0].attempts == 1
    # Within the hour nothing is tried again
    assert send_reminders(db_session, mail_settings, DUE + timedelta(minutes=59)) == 0


def test_a_failed_mail_is_retried_after_an_hour_and_given_up_after_three_attempts(
    db_session: Session,
    group: Group,
    mail_settings: Settings,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Retries are spaced by an hour, counted, and stop after three attempts with one warning."""
    anna = person(db_session, group, "Anna", READ)
    one_topic_for(db_session, group, anna)
    FakeSMTP.fail_at = "connect"
    FakeSMTP.fail_with = OSError("down")
    start = DUE

    assert send_reminders(db_session, mail_settings, DUE) == 0
    row = records(db_session)[0]
    assert (row.sent_at, row.attempts) == (None, 1)
    row.last_attempt_at = start - timedelta(minutes=59)
    db_session.commit()
    assert due_reminders(db_session, start) == []
    row.last_attempt_at = start - timedelta(hours=1)
    db_session.commit()
    assert [each.attempts for each in due_reminders(db_session, start)] == [1]

    assert send_reminders(db_session, mail_settings, DUE) == 0
    row = records(db_session)[0]
    assert (row.sent_at, row.attempts) == (None, 2)
    row.last_attempt_at = start - timedelta(hours=2)
    db_session.commit()

    with caplog.at_level("WARNING"):
        assert send_reminders(db_session, mail_settings, DUE) == 0
    row = records(db_session)[0]
    assert (row.sent_at, row.attempts) == (None, 3)
    assert len([each for each in caplog.records if "Giving up" in each.getMessage()]) == 1
    row.last_attempt_at = start - timedelta(days=1)
    db_session.commit()

    # Given up: even long after, no fourth attempt, with a working relay too
    FakeSMTP.fail_with = None
    assert due_reminders(db_session, DUE) == []
    assert send_reminders(db_session, mail_settings, DUE) == 0
    assert sent_mails() == []


def test_a_failed_mail_that_works_on_the_retry_is_sent_once(
    db_session: Session, group: Group, mail_settings: Settings
) -> None:
    """The retry delivers the mail and marks the record as sent."""
    anna = person(db_session, group, "Anna", READ)
    one_topic_for(db_session, group, anna)
    FakeSMTP.fail_at = "connect"
    FakeSMTP.fail_with = OSError("down")
    assert send_reminders(db_session, mail_settings, DUE) == 0
    row = records(db_session)[0]
    row.last_attempt_at = utc_now() - timedelta(hours=2)
    db_session.commit()

    FakeSMTP.fail_with = None
    assert send_reminders(db_session, mail_settings, DUE) == 1
    row = records(db_session)[0]
    assert row.sent_at is not None and row.attempts == 2
    assert send_reminders(db_session, mail_settings, DUE) == 0
    assert len(sent_mails()) == 1


def test_a_record_of_another_instance_prevents_the_mail(
    db_session: Session, group: Group, mail_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If another instance wrote the record between reading and claiming, nothing is sent."""
    anna = person(db_session, group, "Anna", READ)
    one_topic_for(db_session, group, anna)
    due = due_reminders(db_session, DUE)
    assert len(due) == 1
    db_session.add(
        CommitteeReminderSent(
            group_id=group.id,
            meeting_id=due[0].meeting_id,
            membership_id=anna.id,
            sent_at=utc_now(),
        )
    )
    db_session.commit()
    monkeypatch.setattr(reminders_module, "due_reminders", lambda db, now: due)

    assert send_reminders(db_session, mail_settings, DUE) == 0
    assert sent_mails() == []
    assert len(records(db_session)) == 1


def test_a_group_in_deletion_gets_no_reminder(
    db_session: Session, group: Group, mail_settings: Settings
) -> None:
    """A group whose account is being deleted is skipped like an unknown one."""
    anna = person(db_session, group, "Anna", READ)
    one_topic_for(db_session, group, anna)
    assert len(due_reminders(db_session, DUE)) == 1
    group.account.state = AccountState.DELETION
    db_session.commit()

    assert due_reminders(db_session, DUE) == []
    assert send_reminders(db_session, mail_settings, DUE) == 0
    assert sent_mails() == []


def test_a_confidential_topic_is_listed_only_to_who_may_read_it(
    db_session: Session, group: Group, mail_settings: Settings
) -> None:
    """Without ``ausschuss.vertraulich`` a person gets no word of it, and no mail if it is all."""
    anna = person(db_session, group, "Anna", READ)
    ben = person(db_session, group, "Ben", READ, CONFIDENTIAL)
    secret = make_committee_topic(db_session, group, "Gehalt der Dirigentin", confidential=True)
    plain = make_committee_topic(db_session, group, "Probenraum")
    set_topic_responsibles(db_session, group, secret, [anna.id, ben.id])
    set_topic_responsibles(db_session, group, plain, [ben.id])
    agenda(db_session, group, secret, plain)
    enable(db_session, group)

    assert send_reminders(db_session, mail_settings, DUE) == 1

    (message,) = sent_mails()
    assert message["To"] == ben.user.email
    assert "Gehalt der Dirigentin" in message.get_content()


def test_a_confidential_item_hides_its_topic_from_the_unauthorised(
    db_session: Session, group: Group, mail_settings: Settings
) -> None:
    """An item flagged confidential on the agenda counts like a confidential topic."""
    anna = person(db_session, group, "Anna", READ)
    topic = make_committee_topic(db_session, group, "Abfindung")
    set_topic_responsibles(db_session, group, topic, [anna.id])
    agenda(db_session, group, topic, secret_item=True)
    enable(db_session, group)

    assert send_reminders(db_session, mail_settings, DUE) == 0
    assert sent_mails() == []


def test_somebody_who_cannot_read_the_minutes_gets_nothing(
    db_session: Session, group: Group, mail_settings: Settings
) -> None:
    """A responsible without ``ausschuss.lesen`` or without an address is skipped."""
    nobody = person(db_session, group, "Ohne Recht")
    quiet = person(db_session, group, "Ohne Adresse", READ)
    quiet.user.email = None
    topic = make_committee_topic(db_session, group, "Probenraum")
    set_topic_responsibles(db_session, group, topic, [nobody.id, quiet.id])
    agenda(db_session, group, topic)
    enable(db_session, group)

    assert due_reminders(db_session, DUE) == []


def test_without_a_relay_nothing_is_sent(
    db_session: Session, group: Group, settings: Settings
) -> None:
    """No ``SMTP_HOST``: nothing goes out and nothing is recorded."""
    anna = person(db_session, group, "Anna", READ)
    topic = make_committee_topic(db_session, group, "Probenraum")
    set_topic_responsibles(db_session, group, topic, [anna.id])
    agenda(db_session, group, topic)
    enable(db_session, group)

    assert send_reminders(db_session, settings, DUE) == 0
    assert db_session.scalars(select(CommitteeReminderSent)).all() == []


@pytest.mark.parametrize(
    ("now", "status"),
    [
        (local(12, 19, 1), MeetingStatus.PLANNED),
        (local(13, 8), MeetingStatus.PLANNED),
        (DUE, MeetingStatus.CANCELLED),
        (DUE, MeetingStatus.FINAL),
    ],
)
def test_past_cancelled_and_closed_meetings_get_no_reminder(
    db_session: Session, group: Group, mail_settings: Settings, now: datetime, status: MeetingStatus
) -> None:
    """A meeting that has started, was cancelled or is closed is left out."""
    anna = person(db_session, group, "Anna", READ)
    topic = make_committee_topic(db_session, group, "Probenraum")
    set_topic_responsibles(db_session, group, topic, [anna.id])
    meeting = agenda(db_session, group, topic)
    meeting.status = status
    enable(db_session, group)

    assert send_reminders(db_session, mail_settings, now) == 0


def test_a_group_without_the_module_is_skipped(
    db_session: Session, group: Group, mail_settings: Settings
) -> None:
    """Switching the module off stops the reminders even with the setting on."""
    anna = person(db_session, group, "Anna", READ)
    topic = make_committee_topic(db_session, group, "Probenraum")
    set_topic_responsibles(db_session, group, topic, [anna.id])
    agenda(db_session, group, topic)
    enable(db_session, group)
    group.enabled_modules = [key for key in group.enabled_modules if key != "ausschuss"]
    db_session.commit()

    assert due_reminders(db_session, DUE) == []


def test_the_settings_are_checked(db_session: Session, group: Group) -> None:
    """Days run from 1 to 14, the hour from 0 to 23; nothing is stored for a bad value."""
    for bad in (
        ReminderSettings(True, 0, 18),
        ReminderSettings(True, 15, 18),
        ReminderSettings(True, 3, 24),
        ReminderSettings(True, 3, -1),
    ):
        with pytest.raises(CommitteeError):
            store_reminder_settings(db_session, group, bad)
    assert db_session.get(CommitteeSettings, group.id) is None

    store_reminder_settings(db_session, group, ReminderSettings(True, 14, 0))
    assert reminder_settings(db_session, group) == ReminderSettings(True, 14, 0)


# --- Settings route and API -------------------------------------------------------------------


def test_the_settings_route_saves_and_refuses(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The board saves the settings; a value out of range is refused with a message."""
    user, _membership = with_permissions(db_session, group, "Pflege", READ, TEMPLATES)
    log_in(client, user, settings)

    saved = client.post(
        f"{BASE}/reminder-settings",
        data={"reminders_enabled": "on", "reminder_days_before": "5", "reminder_hour": "7"},
    )
    assert saved.status_code == 200
    db_session.expire_all()
    assert reminder_settings(db_session, group) == ReminderSettings(True, 5, 7)

    client.post(
        f"{BASE}/reminder-settings",
        data={"reminders_enabled": "on", "reminder_days_before": "99", "reminder_hour": "7"},
    )
    db_session.expire_all()
    assert reminder_settings(db_session, group) == ReminderSettings(True, 5, 7)

    client.post(
        f"{BASE}/reminder-settings", data={"reminder_days_before": "5", "reminder_hour": "7"}
    )
    db_session.expire_all()
    assert reminder_settings(db_session, group).enabled is False


def test_the_settings_route_needs_the_right(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A reader gets 403, a member of no group 404."""
    user, _membership = with_permissions(db_session, group, "Leser", READ)
    log_in(client, user, settings)
    assert client.post(f"{BASE}/reminder-settings", data={}).status_code == 403

    other = make_group(db_session, "fremd", "Fremde Gruppe")
    other.enabled_modules = [*other.enabled_modules, "ausschuss"]
    db_session.commit()
    assert client.post("/g/fremd/committee/reminder-settings", data={}).status_code == 404


def api_header(db: Session, group: Group, idp: FakeIdp, sub: str, *keys: str) -> dict[str, str]:
    """Makes an API member whose only role holds the given permissions.

    :param db: Database session.
    :param group: The group.
    :param idp: Fake IdP that signs the token.
    :param sub: Subject of the token.
    :param keys: Permission keys of the role.
    :return: Authorization header.
    """
    membership = api_member(db, group, subject=sub)
    role = GroupRole(group_id=group.id, name=f"Rolle {sub}")
    role.permissions = [RolePermission(permission=key) for key in keys]
    db.add(role)
    membership.roles = [role]
    db.commit()
    return bearer(idp.token(sub=sub, email=f"{sub}@example.org"))


def test_the_api_reads_and_writes_the_settings(
    db_session: Session, group: Group, idp: FakeIdp, client: TestClient
) -> None:
    """GET gives the defaults, PUT needs ``ausschuss.vorlagen`` and checks the range."""
    reader = api_header(db_session, group, idp, "sub-reader", READ)
    maintainer = api_header(db_session, group, idp, "sub-pflege", READ, TEMPLATES)
    path = f"{API}/reminder-settings"

    assert client.get(path, headers=reader).json() == {
        "enabled": False,
        "days_before": 3,
        "hour": 18,
    }
    body = {"enabled": True, "days_before": 2, "hour": 9}
    assert client.put(path, headers=reader, json=body).status_code == 403
    assert client.put(path, headers=maintainer, json=body).json() == body
    assert client.get(path, headers=reader).json() == body
    for bad in ({"days_before": 0}, {"days_before": 15}, {"hour": 24}, {"hour": -1}):
        assert client.put(path, headers=maintainer, json={**body, **bad}).status_code == 422


def test_the_offices_page_shows_the_reminder_settings(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The form shows the stored values and warns while no mail relay is set up."""
    user, _membership = with_permissions(db_session, group, "Pflege", READ, TEMPLATES)
    log_in(client, user, settings)
    enable(db_session, group, days_before=4, hour=7)

    page = client.get(f"{BASE}/offices")
    assert page.status_code == 200
    html = page.text
    assert 'id="reminders-heading"' in html
    assert 'action="/g/beispiel/committee/reminder-settings"' in html
    assert 'name="reminder_days_before" value="4"' in html
    assert '<option value="7" selected>07:00 Uhr</option>' in html
    assert 'id="reminders-enabled"' in html
    assert "Der Versand von E-Mails ist nicht eingerichtet" in html


def test_the_offices_page_has_no_warning_with_a_relay(
    client: TestClient,
    settings: Settings,
    mail_settings: Settings,
    db_session: Session,
    group: Group,
) -> None:
    """With a configured relay the form shows no warning."""
    user, _membership = with_permissions(db_session, group, "Pflege", READ, TEMPLATES)
    log_in(client, user, settings)
    client.app.state.settings = mail_settings

    html = client.get(f"{BASE}/offices").text
    assert 'id="reminders-heading"' in html
    assert "Der Versand von E-Mails ist nicht eingerichtet" not in html


def test_a_moved_or_reinstated_meeting_is_reminded_of_again(
    db_session: Session, group: Group, mail_settings: Settings
) -> None:
    """The mail sent before names the wrong day; another hour alone sends nothing new (#1089)."""
    anna = person(db_session, group, "Anna", READ)
    topic = make_committee_topic(db_session, group, "Probenraum")
    set_topic_responsibles(db_session, group, topic, [anna.id])
    meeting = agenda(db_session, group, topic)
    enable(db_session, group)
    assert send_reminders(db_session, mail_settings, DUE) == 1

    reschedule_meeting(db_session, group, meeting, meeting.day, starts_at=time(20, 30))
    db_session.commit()
    assert send_reminders(db_session, mail_settings, DUE) == 0

    reschedule_meeting(db_session, group, meeting, meeting.day + timedelta(days=21))
    db_session.commit()
    later = DUE + timedelta(days=21)
    assert send_reminders(db_session, mail_settings, later) == 1
    assert send_reminders(db_session, mail_settings, later) == 0

    cancel_meeting(db_session, meeting)
    reinstate_meeting(db_session, meeting)
    db_session.commit()
    assert send_reminders(db_session, mail_settings, later) == 1
