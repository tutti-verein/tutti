# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the pages of quorum and majorities of the committee (#754).

The section "Regeln" of a template, the header "beschlussfähig" of a meeting (live and frozen),
the suggestion for the chair, the proposal of the dialog "Beschluss" (8 yes and 5 no fail 2/3, a
tie with the deciding vote of the chair), the marks of a decision without a quorum, the minutes and
the PDF and the rights of the new routes. Groups, names and dates are invented.
"""

# ruff: noqa: F811
from datetime import date
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import make_committee_item, make_committee_section, make_template
from tests.helpers import HTMX, log_in
from tests.test_ausschuss_offices_web import (  # noqa: F401 - fixture and helpers of the offices
    BASE,
    group,
    seat_in,
    with_permissions,
)
from tutti.access import load_group_context
from tutti.config import Settings
from tutti.models import (
    AttendanceStatus,
    CommitteeDecision,
    CommitteeMeeting,
    CommitteeTemplate,
    DecisionResult,
    Group,
    Majority,
    MeetingStatus,
    QuorumMode,
)
from tutti.modules.ausschuss.access import READ, TEMPLATES, WRITE
from tutti.modules.ausschuss.common import Person
from tutti.modules.ausschuss.meetings import (
    MeetingValues,
    close_meeting,
    plan_meeting,
    set_attendance,
    start_meeting,
)
from tutti.modules.ausschuss.offices import OfficeValues, create_office
from tutti.modules.ausschuss.pdf import PdfOptions, minutes_pdf
from tutti.modules.ausschuss.quorum import Rules, apply_rules
from tutti.modules.ausschuss.seats import SeatValues, create_seat

DAY = date(2027, 5, 12)
LAYOUT_CSS = Path(__file__).parent.parent / "src/tutti/static/css/layout.css"


def sign_in(
    client: TestClient, settings: Settings, db: Session, group: Group, *keys: str
) -> TestClient:
    """Logs in a member whose only role holds exactly the given permissions.

    :param client: Test client.
    :param settings: Settings of the app.
    :param db: Database session.
    :param group: The group.
    :param keys: Permission keys of the role.
    :return: The logged-in client.
    """
    user, _membership = with_permissions(db, group, f"Mitglied {'-'.join(keys)}", *keys)
    log_in(client, user, settings)
    return client


def names_of(count: int) -> list[str]:
    """Names the members of a committee of the given size.

    :param count: Number of members.
    :return: Invented names.
    """
    return [f"Mitglied {number}" for number in range(1, count + 1)]


def running_meeting(
    db: Session, group: Group, *, members: int = 12, present: int = 0, rules: Rules | None = None
) -> CommitteeMeeting:
    """Seats a committee without offices and opens a meeting with some of them present.

    :param db: Database session.
    :param group: The group.
    :param members: Number of seats.
    :param present: How many of them are present, from the first.
    :param rules: Rules of the meeting; the neutral defaults without.
    :return: The running meeting.
    """
    names = names_of(members)
    for name in names:
        seat_in(db, group, name, None)
    meeting = plan_meeting(db, group, MeetingValues(day=DAY, title="Sitzung"))
    if rules is not None:
        apply_rules(meeting, rules)
    start_meeting(db, meeting)
    db.commit()
    mark_present(db, group, meeting, names[:present])
    return meeting


def mark_present(
    db: Session,
    group: Group,
    meeting: CommitteeMeeting,
    names: list[str],
    status: AttendanceStatus = AttendanceStatus.PRESENT,
) -> None:
    """Notes people by their name as present, or with another status.

    :param db: Database session.
    :param group: The group.
    :param meeting: The meeting.
    :param names: Names of the people.
    :param status: Their attendance.
    """
    for name in names:
        set_attendance(db, group, meeting, Person(name=name), status)
    db.commit()


def decisions_of(db: Session, meeting: CommitteeMeeting) -> list[CommitteeDecision]:
    """Reads the decisions of a meeting in the order they were noted.

    :param db: Database session.
    :param meeting: The meeting.
    :return: The decisions.
    """
    db.expire_all()
    return list(
        db.scalars(
            select(CommitteeDecision)
            .where(CommitteeDecision.meeting_id == meeting.id)
            .order_by(CommitteeDecision.created_at, CommitteeDecision.id)
        )
    )


def post_decision(client: TestClient, meeting: CommitteeMeeting, **fields: str):  # noqa: ANN201
    """Notes a decision through the dialog of the page.

    :param client: Logged-in client.
    :param meeting: The meeting.
    :param fields: Fields of the dialog besides the text.
    :return: The response, with redirects followed.
    """
    data = {"text": "Wir beschließen", "result": "accepted", **fields}
    return client.post(f"{BASE}/meetings/{meeting.id}/decisions", data=data, follow_redirects=True)


# --- Rules of a template --------------------------------------------------------------------


def test_the_rules_of_a_template_are_saved_from_the_form(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The section "Regeln" writes the share, the majority, the deciding vote and the lines."""
    template = make_template(db_session, group)
    maintainer = sign_in(client, settings, db_session, group, READ, TEMPLATES)

    saved = maintainer.post(
        f"{BASE}/templates/{template.id}/rules",
        data={
            "quorum_mode": "share",
            "quorum_share": "2/3",
            "online_counts": "1",
            "default_majority": "two_thirds",
            "casting_vote": "1",
            "chair_from_offices": "1",
            "signature_lines": ["chair", "minutes", "other"],
        },
        follow_redirects=True,
    )

    db_session.expire_all()
    assert "Regeln gespeichert." in saved.text
    assert (template.quorum_mode, template.quorum_numerator, template.quorum_denominator) == (
        QuorumMode.SHARE,
        2,
        3,
    )
    assert template.default_majority == Majority.TWO_THIRDS
    assert template.casting_vote and template.chair_from_offices and template.online_counts
    assert template.signature_lines == ["chair", "minutes", "other"]
    assert template.is_default is False
    # The page shows the rules in the section and in the dialog
    assert "mindestens 2/3 der Mitglieder" in saved.text
    assert "2/3-Mehrheit" in saved.text
    assert 'name="quorum_share"' in saved.text


def test_another_share_and_the_mode_any_are_saved(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """ "Anderer Anteil" reads numerator and denominator; "ohne Rücksicht" ignores them."""
    template = make_template(db_session, group)
    maintainer = sign_in(client, settings, db_session, group, READ, TEMPLATES)

    maintainer.post(
        f"{BASE}/templates/{template.id}/rules",
        data={
            "quorum_mode": "share",
            "quorum_share": "custom",
            "quorum_numerator": "3",
            "quorum_denominator": "5",
        },
    )
    db_session.expire_all()
    assert (template.quorum_numerator, template.quorum_denominator) == (3, 5)
    # Nothing ticked: online does not count, the deciding vote is off, no lines to sign
    assert template.online_counts is False and template.casting_vote is False
    assert template.signature_lines == []

    maintainer.post(
        f"{BASE}/templates/{template.id}/rules",
        data={"quorum_mode": "any", "quorum_share": "custom", "quorum_numerator": ""},
    )
    db_session.expire_all()
    assert template.quorum_mode == QuorumMode.ANY
    page = maintainer.get(f"{BASE}/templates/{template.id}").text
    assert "ohne Rücksicht auf die Zahl" in page


@pytest.mark.parametrize(
    "data",
    [
        {
            "quorum_mode": "share",
            "quorum_share": "custom",
            "quorum_numerator": "5",
            "quorum_denominator": "3",
        },
        {
            "quorum_mode": "share",
            "quorum_share": "custom",
            "quorum_numerator": "x",
            "quorum_denominator": "3",
        },
        {
            "quorum_mode": "share",
            "quorum_share": "custom",
            "quorum_numerator": "1",
            "quorum_denominator": "101",
        },
        {"quorum_mode": "nobody"},
        {"quorum_mode": "share", "quorum_share": "1/2", "default_majority": "unanimous"},
        {"quorum_mode": "share", "quorum_share": "1/2", "signature_lines": ["treasurer"]},
    ],
)
def test_refused_rules_leave_the_template_as_it_is(
    data: dict[str, object],
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
) -> None:
    """A share above 1, text, a denominator above 100 or an unknown value change nothing."""
    template = make_template(db_session, group)
    maintainer = sign_in(client, settings, db_session, group, READ, TEMPLATES)

    response = maintainer.post(
        f"{BASE}/templates/{template.id}/rules", data=data, follow_redirects=True
    )

    db_session.expire_all()
    assert "Regeln gespeichert." not in response.text
    assert (template.quorum_numerator, template.quorum_denominator) == (1, 2)
    assert template.default_majority == Majority.SIMPLE


def test_a_meeting_keeps_the_rules_it_was_made_with(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Changing the template afterwards leaves the meeting made before as it was."""
    template = make_template(db_session, group)
    meeting = plan_meeting(db_session, group, MeetingValues(day=DAY, title="Sitzung"), template)
    db_session.commit()
    maintainer = sign_in(client, settings, db_session, group, READ, TEMPLATES)

    maintainer.post(
        f"{BASE}/templates/{template.id}/rules",
        data={"quorum_mode": "share", "quorum_share": "2/3", "default_majority": "three_quarters"},
    )

    db_session.expire_all()
    assert template.default_majority == Majority.THREE_QUARTERS
    assert meeting.default_majority == Majority.SIMPLE
    assert meeting.quorum_denominator == 2


# --- The header "beschlussfähig" ------------------------------------------------------------


def test_the_header_turns_quorate_from_six_of_twelve(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Five of twelve are "nicht beschlussfähig" (danger), six are "beschlussfähig" (success)."""
    meeting = running_meeting(db_session, group, present=5)
    writer = sign_in(client, settings, db_session, group, READ, WRITE)

    five = writer.get(f"{BASE}/meetings/{meeting.id}/minutes").text
    assert "nicht beschlussfähig · 5 von 12 (nötig 6)" in five
    assert "nw-badge-danger" in five.split('id="quorum-status"')[1].split("</div>")[0]

    mark_present(db_session, group, meeting, names_of(12)[5:6])
    six = writer.get(f"{BASE}/meetings/{meeting.id}/minutes").text
    assert "beschlussfähig · 6 von 12 (nötig 6)" in six
    assert "nicht beschlussfähig" not in six
    assert "nw-badge-ok" in six.split('id="quorum-status"')[1].split("</div>")[0]


def test_the_header_reloads_when_the_attendance_changes(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The box asks the fragment again on the event of the attendance buttons and while it runs."""
    meeting = running_meeting(db_session, group, present=5)
    writer = sign_in(client, settings, db_session, group, READ, WRITE)
    page = writer.get(f"{BASE}/meetings/{meeting.id}/minutes").text

    assert f'hx-get="{BASE}/meetings/{meeting.id}/quorum"' in page
    assert 'hx-trigger="attendance-changed from:body, every 30s"' in page

    before = writer.get(f"{BASE}/meetings/{meeting.id}/quorum")
    # The attendance button saves with JSON; the next call of the fragment counts the new entry
    saved = writer.post(
        f"{BASE}/meetings/{meeting.id}/minutes/attendance",
        data={"name": "Mitglied 6", "status": "online"},
        headers={"Accept": "application/json"},
    )
    after = writer.get(f"{BASE}/meetings/{meeting.id}/quorum")

    assert saved.json()["ok"] is True
    assert "nicht beschlussfähig · 5 von 12" in before.text
    assert "beschlussfähig · 6 von 12 (nötig 6)" in after.text


def test_online_counts_only_when_the_rules_say_so(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """With "online zählt" off the people taking part online are not counted."""
    meeting = running_meeting(db_session, group, present=3, rules=Rules(online_counts=False))
    mark_present(db_session, group, meeting, names_of(12)[3:8], AttendanceStatus.ONLINE)
    reader = sign_in(client, settings, db_session, group, READ)

    page = reader.get(f"{BASE}/meetings/{meeting.id}/quorum").text

    assert "nicht beschlussfähig · 3 von 12 (nötig 6)" in page


def test_the_mode_any_is_always_quorate(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A general meeting has no number to reach."""
    meeting = running_meeting(db_session, group, present=1, rules=Rules(quorum_mode=QuorumMode.ANY))
    reader = sign_in(client, settings, db_session, group, READ)

    page = reader.get(f"{BASE}/meetings/{meeting.id}/quorum").text

    assert "beschlussfähig · ohne Rücksicht auf die Zahl" in page
    assert "nw-badge-danger" not in page


def test_the_meeting_page_shows_the_header_too(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Under "Teilnahme" of the meeting page, without a button to adopt a chair for a reader."""
    meeting = running_meeting(db_session, group, present=7)
    reader = sign_in(client, settings, db_session, group, READ)

    page = reader.get(f"{BASE}/meetings/{meeting.id}").text

    assert "beschlussfähig · 7 von 12 (nötig 6)" in page
    assert 'id="quorum-status"' in page


def test_closed_minutes_show_the_frozen_quorum(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A seat added after closing does not change the quorum the minutes were closed with."""
    meeting = running_meeting(db_session, group, present=7)
    user, _membership = with_permissions(db_session, group, "Schließer", READ)
    meeting.status = MeetingStatus.REVIEW
    close_meeting(db_session, meeting, user, require_signatures=False)
    db_session.commit()
    seat_in(db_session, group, "Neues Mitglied", None)
    reader = sign_in(client, settings, db_session, group, READ)

    page = reader.get(f"{BASE}/meetings/{meeting.id}/minutes").text

    assert "beschlussfähig · 7 von 12 (nötig 6)" in page
    assert "beim Abschluss festgehalten" in page
    # A closed header never reloads
    assert "hx-get" not in page.split('id="quorum-status"')[1].split(">")[0]


def test_a_taken_over_or_cancelled_meeting_has_no_header(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The line-up of today says nothing about an old meeting, so the fragment is empty."""
    meeting = running_meeting(db_session, group, present=7)
    meeting.imported = True
    db_session.commit()
    reader = sign_in(client, settings, db_session, group, READ)

    response = reader.get(f"{BASE}/meetings/{meeting.id}/quorum")

    assert response.status_code == 200 and response.text.strip() == ""


# --- The chair ------------------------------------------------------------------------------


def chaired_meeting(db: Session, group: Group, *, chair_present: bool) -> CommitteeMeeting:
    """Opens a meeting of a committee with a chair office and the rule "Leitung laut Ämtern".

    :param db: Database session.
    :param group: The group.
    :param chair_present: Whether the holder of the chair office is there.
    :return: The running meeting.
    """
    chair = create_office(db, group, OfficeValues("1. Vorsitz", in_committee=True, is_chair=True))
    clerk = create_office(db, group, OfficeValues("Schriftführung", in_committee=True))
    create_seat(db, group, SeatValues(Person(name="Vera Vorsitz"), office_id=chair.id))
    create_seat(db, group, SeatValues(Person(name="Sven Schrift"), office_id=clerk.id))
    meeting = plan_meeting(db, group, MeetingValues(day=DAY, title="Sitzung"))
    apply_rules(meeting, Rules(chair_from_offices=True))
    start_meeting(db, meeting)
    db.commit()
    mark_present(db, group, meeting, ["Sven Schrift"])
    if chair_present:
        mark_present(db, group, meeting, ["Vera Vorsitz"])
    return meeting


def test_the_present_chair_is_suggested_and_adopted(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The button "übernehmen" writes the suggested person as the chair of the meeting."""
    meeting = chaired_meeting(db_session, group, chair_present=True)
    writer = sign_in(client, settings, db_session, group, READ, WRITE)

    page = writer.get(f"{BASE}/meetings/{meeting.id}/minutes").text
    assert "Vorschlag für die Leitung" in page and "Vera Vorsitz" in page
    assert "(1. Vorsitz)" in page
    assert f'action="{BASE}/meetings/{meeting.id}/chair"' in page

    adopted = writer.post(
        f"{BASE}/meetings/{meeting.id}/chair",
        data={"return_to": f"{BASE}/meetings/{meeting.id}/minutes"},
        follow_redirects=True,
    )

    db_session.expire_all()
    assert "Die Leitung ist übernommen." in adopted.text
    assert meeting.chair_name == "Vera Vorsitz"
    assert f'action="{BASE}/meetings/{meeting.id}/chair"' not in adopted.text
    assert "übernommen" in adopted.text


def test_a_hint_says_when_no_chair_is_there(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Without a chair present there is a hint and nothing to adopt."""
    meeting = chaired_meeting(db_session, group, chair_present=False)
    writer = sign_in(client, settings, db_session, group, READ, WRITE)

    page = writer.get(f"{BASE}/meetings/{meeting.id}/minutes").text
    refused = writer.post(f"{BASE}/meetings/{meeting.id}/chair", follow_redirects=True)

    assert "Kein Vorsitz ist anwesend. Die Anwesenden bestimmen die Leitung." in page
    assert "/chair" not in page
    assert "Es ist kein Vorsitz zum Übernehmen anwesend." in refused.text
    db_session.expire_all()
    assert meeting.chair_name is None


def test_a_reader_sees_the_suggestion_without_the_button(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Adopting is writing: a reader sees the name only."""
    meeting = chaired_meeting(db_session, group, chair_present=True)
    reader = sign_in(client, settings, db_session, group, READ)

    page = reader.get(f"{BASE}/meetings/{meeting.id}/quorum").text

    assert "Vera Vorsitz" in page
    assert "/chair" not in page


# --- The dialog "Beschluss" -----------------------------------------------------------------


def proposal(client: TestClient, meeting: CommitteeMeeting, **query: str) -> str:
    """Asks for the proposal of the dialog.

    :param client: Logged-in client.
    :param meeting: The meeting.
    :param query: Majority, votes and the deciding vote.
    :return: The fragment.
    """
    response = client.get(f"{BASE}/meetings/{meeting.id}/decisions/proposal", params=query)
    assert response.status_code == 200
    return response.text


def test_eight_yes_and_five_no_fail_a_two_thirds_majority(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """8 to 5 is 8/13, short of 2/3: rejected; 8 to 4 is exactly 2/3: accepted."""
    meeting = running_meeting(db_session, group, present=7)
    writer = sign_in(client, settings, db_session, group, READ, WRITE)

    failed = proposal(writer, meeting, majority="two_thirds", votes_yes="8", votes_no="5")
    passed = proposal(writer, meeting, majority="two_thirds", votes_yes="8", votes_no="4")
    simple = proposal(writer, meeting, majority="simple", votes_yes="8", votes_no="5")

    assert "Vorschlag: abgelehnt nach 2/3-Mehrheit (8 Ja : 5 Nein)." in failed
    assert 'data-apply-result="rejected"' in failed
    assert "Vorschlag: angenommen nach 2/3-Mehrheit (8 Ja : 4 Nein)." in passed
    assert "Vorschlag: angenommen nach einfacher Mehrheit" in simple
    assert "data-tie" not in failed


@pytest.mark.parametrize("votes", ["²", "x"])
def test_votes_that_are_no_number_count_as_an_empty_field(
    client: TestClient, settings: Settings, db_session: Session, group: Group, votes: str
) -> None:
    """While somebody types, the proposal goes on without what cannot be read."""
    meeting = running_meeting(db_session, group, present=7)
    writer = sign_in(client, settings, db_session, group, READ, WRITE)

    typed, empty = (
        proposal(writer, meeting, votes_yes=value, votes_no="5") for value in (votes, "")
    )
    assert typed == empty


def test_the_proposal_starts_with_the_majority_of_the_rules(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Without a chosen majority the meeting default counts; abstentions count for nothing."""
    meeting = running_meeting(
        db_session, group, present=7, rules=Rules(default_majority=Majority.THREE_QUARTERS)
    )
    writer = sign_in(client, settings, db_session, group, READ, WRITE)

    text = proposal(writer, meeting, votes_yes="6", votes_no="3", votes_abstain="20")

    assert "abgelehnt nach 3/4-Mehrheit (6 Ja : 3 Nein)" in text
    assert "Vorschlag" not in proposal(writer, meeting)


def test_a_tie_asks_for_the_deciding_vote_of_the_chair(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """With the rule the tie waits for the chair and the field shows; without it the tie fails."""
    meeting = running_meeting(db_session, group, present=7, rules=Rules(casting_vote=True))
    plain = running_meeting_without_rule(db_session, group)
    writer = sign_in(client, settings, db_session, group, READ, WRITE)

    waiting = proposal(writer, meeting, votes_yes="4", votes_no="4")
    decided = proposal(writer, meeting, votes_yes="4", votes_no="4", casting_vote="accepted")
    lost = proposal(writer, plain, votes_yes="4", votes_no="4")

    assert "data-tie" in waiting and "Stichentscheid" in waiting
    assert "data-apply-result" not in waiting
    assert "data-tie" in decided
    assert "angenommen durch Stichentscheid der Leitung" in decided
    assert "data-tie" not in lost
    assert "abgelehnt bei Stimmengleichheit" in lost


def running_meeting_without_rule(db: Session, group: Group) -> CommitteeMeeting:
    """Makes a second meeting of the same committee, whose rules give no deciding vote.

    :param db: Database session.
    :param group: The group, seated already.
    :return: The meeting.
    """
    meeting = plan_meeting(db, group, MeetingValues(day=date(2027, 6, 9), title="Zweite"))
    start_meeting(db, meeting)
    db.commit()
    return meeting


def test_the_proposal_warns_without_a_quorum_and_never_blocks(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The hint is shown while the committee is not quorate; the decision is noted all the same."""
    meeting = running_meeting(db_session, group, present=3)
    writer = sign_in(client, settings, db_session, group, READ, WRITE)

    warned = proposal(writer, meeting, votes_yes="3", votes_no="0")
    noted = post_decision(writer, meeting, votes_yes="3", votes_no="0")

    assert "Bei diesem Beschluss ist das Gremium nicht beschlussfähig." in warned
    assert "Beschluss notiert." in noted.text
    decision = decisions_of(db_session, meeting)[0]
    assert decision.quorate_at_decision is False


def test_the_dialog_offers_the_majority_and_the_field_of_the_deciding_vote(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The dialog starts with the majority of the rules; the deciding vote needs the rule."""
    with_vote = running_meeting(
        db_session,
        group,
        present=7,
        rules=Rules(default_majority=Majority.TWO_THIRDS, casting_vote=True),
    )
    writer = sign_in(client, settings, db_session, group, READ, WRITE)

    page = writer.get(f"{BASE}/meetings/{with_vote.id}/minutes").text
    without = running_meeting_without_rule(db_session, group)
    other = writer.get(f"{BASE}/meetings/{without.id}/minutes").text

    assert '<option value="two_thirds" selected>2/3-Mehrheit</option>' in page
    assert 'name="casting_vote"' in page and "Leitung stimmt Ja" in page
    assert f'hx-get="{BASE}/meetings/{with_vote.id}/decisions/proposal"' in page
    assert '<option value="simple" selected>' in other
    assert 'name="casting_vote"' not in other


def test_a_decision_notes_its_majority_and_the_deciding_vote(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A tie with the deciding vote gets the result of the chair; the page notes it."""
    meeting = running_meeting(db_session, group, present=7, rules=Rules(casting_vote=True))
    writer = sign_in(client, settings, db_session, group, READ, WRITE)

    response = post_decision(
        writer,
        meeting,
        result="rejected",
        majority="two_thirds",
        votes_yes="8",
        votes_no="5",
        return_to=f"{BASE}/meetings/{meeting.id}/minutes",
    )
    tie = post_decision(
        writer,
        meeting,
        text="Gleichstand",
        result="rejected",
        votes_yes="4",
        votes_no="4",
        casting_vote="accepted",
        return_to=f"{BASE}/meetings/{meeting.id}/minutes",
    )

    failed, decided = decisions_of(db_session, meeting)
    assert (failed.majority, failed.result) == (Majority.TWO_THIRDS, DecisionResult.REJECTED)
    assert failed.casting_vote_used is False
    assert (decided.casting_vote_used, decided.casting_vote_for) == (
        True,
        DecisionResult.ACCEPTED,
    )
    # The result follows the deciding vote, although the dialog still said "abgelehnt"
    assert decided.result == DecisionResult.ACCEPTED
    assert "Mehrheit: 2/3-Mehrheit" in response.text
    assert "Stichentscheid der Leitung: angenommen" in tie.text


def test_a_deciding_vote_without_a_tie_is_dropped(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The field only counts on a tie under the rule: other votes, other rules, no deciding vote."""
    meeting = running_meeting(db_session, group, present=7, rules=Rules(casting_vote=True))
    plain = running_meeting_without_rule(db_session, group)
    writer = sign_in(client, settings, db_session, group, READ, WRITE)

    post_decision(writer, meeting, votes_yes="5", votes_no="4", casting_vote="rejected")
    post_decision(writer, plain, votes_yes="4", votes_no="4", casting_vote="accepted")

    first = decisions_of(db_session, meeting)[0]
    second = decisions_of(db_session, plain)[0]
    assert (first.casting_vote_used, first.casting_vote_for) == (False, None)
    assert (second.casting_vote_used, second.result) == (False, DecisionResult.ACCEPTED)


def test_an_unknown_majority_is_refused(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A majority that does not exist gives a toast and no decision."""
    meeting = running_meeting(db_session, group, present=7)
    writer = sign_in(client, settings, db_session, group, READ, WRITE)

    response = post_decision(writer, meeting, majority="unanimous")

    assert "Bitte eine Mehrheit wählen." in response.text
    assert decisions_of(db_session, meeting) == []


def test_editing_a_decision_keeps_or_changes_its_majority(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The dialog of an existing decision sends its majority again; the payload carries it."""
    meeting = running_meeting(db_session, group, present=7)
    writer = sign_in(client, settings, db_session, group, READ, WRITE)
    post_decision(writer, meeting, majority="three_quarters", votes_yes="9", votes_no="3")
    decision = decisions_of(db_session, meeting)[0]

    page = writer.get(f"{BASE}/meetings/{meeting.id}/minutes").text
    assert (
        "&#34;majority&#34;: &#34;three_quarters&#34;" in page
        or '"majority": "three_quarters"' in page
    )

    writer.post(
        f"{BASE}/decisions/{decision.id}",
        data={
            "text": "Neu",
            "result": "accepted",
            "majority": "two_thirds",
            "votes_yes": "9",
            "votes_no": "3",
        },
    )

    db_session.expire_all()
    assert decision.majority == Majority.TWO_THIRDS


# --- Marks and lists ------------------------------------------------------------------------


def test_a_decision_without_a_quorum_is_marked_in_the_lists(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The badge "Ohne Beschlussfähigkeit" stands on the page of the meeting and in the book."""
    meeting = running_meeting(db_session, group, present=3)
    writer = sign_in(client, settings, db_session, group, READ, WRITE)
    post_decision(writer, meeting, votes_yes="3", votes_no="0")

    minutes = writer.get(f"{BASE}/meetings/{meeting.id}/minutes").text
    book = writer.get(f"{BASE}/decisions?open=1").text

    assert "Ohne Beschlussfähigkeit" in minutes
    assert "Ohne Beschlussfähigkeit" in book
    assert "Mehrheit: Einfache Mehrheit" in book


def test_a_decision_with_a_quorum_carries_no_mark(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A decision of a quorate committee has no badge."""
    meeting = running_meeting(db_session, group, present=7)
    writer = sign_in(client, settings, db_session, group, READ, WRITE)
    post_decision(writer, meeting, votes_yes="7", votes_no="0")

    assert "Ohne Beschlussfähigkeit" not in writer.get(f"{BASE}/decisions?open=1").text


# --- Minutes and PDF ------------------------------------------------------------------------


def closed_with_decisions(db: Session, group: Group, client: TestClient) -> CommitteeMeeting:
    """Closes a meeting of seven of twelve with a 2/3 vote and a tie the chair decided.

    :param db: Database session.
    :param group: The group.
    :param client: Logged-in client who writes.
    :return: The closed meeting.
    """
    meeting = running_meeting(db, group, present=7, rules=Rules(casting_vote=True))
    section = make_committee_section(db, group, meeting, "Vorstand")
    item = make_committee_item(db, group, section, "Mitgliedsbeitrag")
    post_decision(
        client, meeting, text="Beitrag erhöhen", result="rejected", item=str(item.id),
        majority="two_thirds", votes_yes="8", votes_no="5",
    )  # fmt: skip
    post_decision(
        client, meeting, text="Sommerfest im Park", item=str(item.id),
        votes_yes="4", votes_no="4", casting_vote="accepted",
    )  # fmt: skip
    user, _membership = with_permissions(db, group, "Schließer", READ)
    meeting.status = MeetingStatus.REVIEW
    close_meeting(db, meeting, user, require_signatures=False)
    db.commit()
    return meeting


def test_closed_minutes_note_the_majority_and_the_deciding_vote(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The page of the closed minutes reads the notes from the snapshot."""
    writer = sign_in(client, settings, db_session, group, READ, WRITE)
    meeting = closed_with_decisions(db_session, group, writer)
    reader = sign_in(client, settings, db_session, group, READ)

    page = reader.get(f"{BASE}/meetings/{meeting.id}/minutes").text

    assert "Mehrheit: 2/3-Mehrheit" in page
    assert "Stichentscheid der Leitung: angenommen" in page
    assert "Ohne Beschlussfähigkeit" not in page


def pdf_text(
    db: Session, settings: Settings, group: Group, meeting: CommitteeMeeting, **options: bool
) -> str:
    """Draws the minutes and reads their text in one line.

    :param db: Database session.
    :param settings: Settings of the app.
    :param group: The group.
    :param meeting: The meeting.
    :param options: Options of the PDF.
    :return: The text, white space collapsed.
    """
    user, _membership = with_permissions(db, group, f"Leser {len(options)}", READ)
    ctx = load_group_context(group.slug, user, db)
    content = minutes_pdf(
        db, ctx, meeting, confidential=False, options=PdfOptions(**options), settings=settings
    )[0]
    return " ".join(
        " ".join(page.get_text() for page in pymupdf.open(stream=content, filetype="pdf")).split()
    )


def test_the_pdf_states_the_quorum_the_majority_and_the_deciding_vote(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The head tells "festgestellt (7 von 12)", each decision its majority and casting vote."""
    writer = sign_in(client, settings, db_session, group, READ, WRITE)
    meeting = closed_with_decisions(db_session, group, writer)

    text = pdf_text(db_session, settings, group, meeting)

    assert "Beschlussfähig festgestellt (7 von 12)" in text
    assert "Mehrheit: 2/3-Mehrheit" in text
    assert "Stichentscheid der Leitung: angenommen" in text


def test_the_pdf_says_when_the_committee_was_not_quorate(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Five of twelve: "nicht festgestellt" with the number needed, and the decision is marked."""
    meeting = running_meeting(db_session, group, present=5)
    writer = sign_in(client, settings, db_session, group, READ, WRITE)
    post_decision(writer, meeting, votes_yes="5", votes_no="0")
    user, _membership = with_permissions(db_session, group, "Schließer", READ)
    meeting.status = MeetingStatus.REVIEW
    close_meeting(db_session, meeting, user, require_signatures=False)
    db_session.commit()

    text = pdf_text(db_session, settings, group, meeting)

    assert "nicht festgestellt (5 von 12, nötig 6)" in text
    assert "Gremium nicht beschlussfähig" in text


def test_the_lines_to_sign_follow_the_rules_of_the_meeting(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The roles of ``signature_lines`` are drawn, in this order, not a fixed pair."""
    meeting = running_meeting(
        db_session,
        group,
        present=7,
        rules=Rules(signature_lines=("minutes", "other", "chair")),
    )
    user, _membership = with_permissions(db_session, group, "Schließer", READ)
    meeting.status = MeetingStatus.REVIEW
    close_meeting(db_session, meeting, user, require_signatures=False)
    db_session.commit()

    signed = pdf_text(db_session, settings, group, meeting, signature_lines=True)
    plain = pdf_text(db_session, settings, group, meeting)

    assert "Unterschriften" in signed
    block = signed[signed.index("Unterschriften") :]
    assert block.index("Protokollführung") < block.index("Weitere Unterschrift")
    assert block.index("Weitere Unterschrift") < block.index("Sitzungsleitung")
    assert "Unterschriften" not in plain


def test_without_lines_in_the_rules_nothing_is_drawn_to_sign(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A meeting whose rules name no line draws no block, even when the option is on."""
    meeting = running_meeting(db_session, group, present=7, rules=Rules(signature_lines=()))
    user, _membership = with_permissions(db_session, group, "Schließer", READ)
    meeting.status = MeetingStatus.REVIEW
    close_meeting(db_session, meeting, user, require_signatures=False)
    db_session.commit()

    assert "Unterschriften" not in pdf_text(
        db_session, settings, group, meeting, signature_lines=True
    )


# --- Rights ---------------------------------------------------------------------------------


def test_a_reader_reads_the_header_but_changes_nothing(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Reading is 200; the proposal, the chair and the rules need writing or the templates (403)."""
    meeting = running_meeting(db_session, group, present=7)
    template = make_template(db_session, group)
    reader = sign_in(client, settings, db_session, group, READ)

    assert reader.get(f"{BASE}/meetings/{meeting.id}/quorum").status_code == 200
    assert reader.get(f"{BASE}/meetings/{meeting.id}/decisions/proposal").status_code == 403
    assert reader.post(f"{BASE}/meetings/{meeting.id}/chair").status_code == 403
    assert (
        reader.post(
            f"{BASE}/templates/{template.id}/rules", data={"quorum_mode": "any"}
        ).status_code
        == 403
    )
    db_session.expire_all()
    assert template.quorum_mode == QuorumMode.SHARE


def test_a_member_without_the_read_right_sees_no_header(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A plain member gets 403 on the fragment."""
    meeting = running_meeting(db_session, group, present=7)
    plain = sign_in(client, settings, db_session, group, "ausschuss.eigene")

    assert plain.get(f"{BASE}/meetings/{meeting.id}/quorum").status_code == 403


def test_the_routes_of_another_group_answer_404(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A meeting or template of another group is not found by the new routes."""
    from tests.factories import make_committee_meeting, make_group

    other = make_group(db_session, "fremd")
    foreign_meeting = make_committee_meeting(db_session, other, DAY)
    foreign_template = make_template(db_session, other)
    admin = sign_in(client, settings, db_session, group, READ, WRITE, TEMPLATES)

    assert admin.get(f"{BASE}/meetings/{foreign_meeting.id}/quorum").status_code == 404
    assert admin.get(f"{BASE}/meetings/{foreign_meeting.id}/decisions/proposal").status_code == 404
    assert admin.post(f"{BASE}/meetings/{foreign_meeting.id}/chair").status_code == 404
    assert admin.post(f"{BASE}/templates/{foreign_template.id}/rules", data={}).status_code == 404
    assert isinstance(foreign_template, CommitteeTemplate)


# --- Minutes closed before #754 -------------------------------------------------------------


def closed_as_version_three(
    db: Session, group: Group, client: TestClient, **options: object
) -> CommitteeMeeting:
    """Closes a meeting with a decision of votes and strips from its snapshot what #754 added.

    :param db: Database session.
    :param group: The group.
    :param client: Logged-in client who writes.
    :param options: Not used; keeps the call open for variants.
    :return: The closed meeting whose snapshot looks like one of version 3.
    """
    import copy

    meeting = closed_with_decisions(db, group, client)
    snapshot = copy.deepcopy(meeting.snapshot)
    snapshot["version"] = 3
    for key in ("quorum", "rules"):
        snapshot["meeting"].pop(key)
    for decision in snapshot["decisions"]:
        for key in ("majority", "casting_vote", "quorate"):
            decision.pop(key)
    meeting.snapshot = snapshot
    db.commit()
    return meeting


def test_old_minutes_show_no_majority_on_the_page_and_in_the_pdf(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A version 3 snapshot has no majority: the page and the PDF say nothing about one."""
    writer = sign_in(client, settings, db_session, group, READ, WRITE)
    meeting = closed_as_version_three(db_session, group, writer)
    reader = sign_in(client, settings, db_session, group, READ)

    page = reader.get(f"{BASE}/meetings/{meeting.id}/minutes").text
    text = pdf_text(db_session, settings, group, meeting, signature_lines=True)

    assert "Beitrag erhöhen" in page and "Sommerfest im Park" in page
    for claim in ("Mehrheit", "Einfache Mehrheit", "Stichentscheid", "Ohne Beschlussfähigkeit"):
        assert claim not in page.split("Beschlüsse")[1].split("</section>")[0]
    assert "Beitrag erhöhen" in text and "Sommerfest im Park" in text
    for claim in ("Mehrheit", "Stichentscheid", "nicht beschlussfähig", "Beschlussfähig "):
        assert claim not in text
    # No rules in the snapshot: the lines to sign fall back to the chair and the keeper
    block = text[text.index("Unterschriften") :]
    assert block.index("Sitzungsleitung") < block.index("Protokollführung")


# --- Template page, history and phone -------------------------------------------------------


def test_the_facts_of_a_template_wrap_at_words(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The head, the rules and the general meeting use the stacked facts (#754, #755)."""
    template = make_template(db_session, group)
    maintainer = sign_in(client, settings, db_session, group, READ, TEMPLATES)

    page = maintainer.get(f"{BASE}/templates/{template.id}").text

    assert page.count('<dl class="nw-facts nw-facts-stacked">') == 3


def test_the_history_of_a_template_names_the_rules_in_plain_words(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Majority, mode, lines to sign and the share read as the page names them."""
    template = make_template(db_session, group)
    maintainer = sign_in(client, settings, db_session, group, READ, TEMPLATES)
    maintainer.post(
        f"{BASE}/templates/{template.id}/rules",
        data={
            "quorum_mode": "share",
            "quorum_share": "2/3",
            "default_majority": "two_thirds",
            "signature_lines": ["chair", "minutes", "other"],
        },
    )
    maintainer.post(
        f"{BASE}/templates/{template.id}/rules",
        data={"quorum_mode": "any", "default_majority": "three_quarters"},
    )

    history = maintainer.get(f"{BASE}/templates/{template.id}/history", headers=HTMX).text

    assert "Einfache Mehrheit → 2/3-Mehrheit" in history
    assert "2/3-Mehrheit → 3/4-Mehrheit" in history
    assert "Anteil der Mitglieder → ohne Rücksicht auf die Zahl" in history
    assert "Anteil für die Beschlussfähigkeit: 1/2 → 2/3" in history
    assert (
        "Sitzungsleitung, Protokollführung → Sitzungsleitung, Protokollführung, Weitere" in history
    )
    assert "two_thirds" not in history and "simple" not in history
    assert "quorum_numerator" not in history and "Zähler" not in history


def test_the_history_of_a_decision_names_the_majority() -> None:
    """The change of a decision shows labels for majority and deciding vote, not keys."""
    from tutti.modules.ausschuss.history import DECISION_HISTORY_KIND

    shown = DECISION_HISTORY_KIND.shown_data(
        "updated",
        {
            "changes": {
                "majority": ["simple", "two_thirds"],
                "casting_vote_for": [None, "accepted"],
                "votes_yes": [4, 5],
            }
        },
    )

    assert shown["changes"] == {
        "majority": ["Einfache Mehrheit", "2/3-Mehrheit"],
        "casting_vote_for": [None, "angenommen"],
        "votes_yes": [4, 5],
    }


def test_the_mode_any_keeps_the_share_of_the_template(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Switching to "ohne Rücksicht" and back finds the share the template had."""
    template = make_template(db_session, group)
    maintainer = sign_in(client, settings, db_session, group, READ, TEMPLATES)
    url = f"{BASE}/templates/{template.id}/rules"
    maintainer.post(url, data={"quorum_mode": "share", "quorum_share": "3/4"})

    maintainer.post(url, data={"quorum_mode": "any"})

    db_session.expire_all()
    assert template.quorum_mode == QuorumMode.ANY
    assert (template.quorum_numerator, template.quorum_denominator) == (3, 4)


def test_the_button_to_adopt_the_chair_keeps_a_touch_target() -> None:
    """The small button in the quorum header is 44 px high and wide, the rule is not coarse-only."""
    css = LAYOUT_CSS.read_text()

    assert ".nw-quorum .btn { min-height: var(--nw-touch); min-width: var(--nw-touch); }" in css


def test_adopting_the_chair_of_closed_minutes_is_refused(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The meeting is locked first: closed minutes keep their chair and a toast says why."""
    meeting = chaired_meeting(db_session, group, chair_present=True)
    user, _membership = with_permissions(db_session, group, "Schließer", READ)
    meeting.status = MeetingStatus.REVIEW
    close_meeting(db_session, meeting, user, require_signatures=False)
    db_session.commit()
    writer = sign_in(client, settings, db_session, group, READ, WRITE)

    response = writer.post(
        f"{BASE}/meetings/{meeting.id}/chair",
        data={"return_to": f"{BASE}/meetings/{meeting.id}/minutes"},
        follow_redirects=True,
    )

    db_session.expire_all()
    assert meeting.chair_name != "Vera Vorsitz"
    assert "Die Leitung ist übernommen." not in response.text
