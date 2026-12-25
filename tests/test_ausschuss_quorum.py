# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for quorum, majorities and the chair of a meeting after the regulations (#754).

The three cases of the acceptance (twelve members and a half: quorate from six; 8 yes and 5 no
fail 2/3; a tie with the deciding vote gives the result of the chair), the mode ``any``, online
people, a person with two offices, the chair from the offices, the snapshot, rules copied from the
template into the meeting, the quorum mark of a decision and the rights of the routes. Groups,
names and dates are invented.
"""

# ruff: noqa: F811
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import make_template, make_user
from tests.test_account_ausschuss import build_committee, fingerprint, import_committee
from tests.test_account_inventory import new_groups
from tests.test_accounts import exported_archive
from tests.test_ausschuss_offices import (  # noqa: F401 - fixtures and helpers of the offices
    BASE,
    group,
    idp,
    maintainer,
    member,
    office,
    reader,
    seat_for,
)
from tutti.config import Settings
from tutti.groups.account_import import import_archive
from tutti.models import (
    AttendanceStatus,
    CommitteeDecision,
    CommitteeMeeting,
    CommitteeTemplate,
    DecisionResult,
    Group,
    Majority,
    MeetingStatus,
    ObjectEvent,
    QuorumMode,
    User,
)
from tutti.modules.ausschuss.common import CommitteeError, Person
from tutti.modules.ausschuss.decisions import CastingVote, DecisionValues, create_decision
from tutti.modules.ausschuss.meetings import (
    MeetingValues,
    close_meeting,
    create_meeting,
    plan_meeting,
    set_attendance,
)
from tutti.modules.ausschuss.quorum import (
    Rules,
    checked_rules,
    decide,
    quorum_of,
    required_for,
    suggested_chair,
)
from tutti.modules.ausschuss.templates import TemplateValues, update_template

DAY = date(2027, 5, 12)


def _committee(db: Session, group: Group, size: int) -> list[str]:
    """Seats ``size`` people by name, without offices.

    :param db: Database session.
    :param group: The group.
    :param size: Number of members.
    :return: Their names.
    """
    names = [f"Mitglied {number}" for number in range(1, size + 1)]
    for name in names:
        seat_for(db, group, name, None)
    return names


def _attend(
    db: Session,
    group: Group,
    meeting: CommitteeMeeting,
    names: list[str],
    status: AttendanceStatus = AttendanceStatus.PRESENT,
) -> None:
    """Notes people as present (or another status).

    :param db: Database session.
    :param group: The group.
    :param meeting: The meeting.
    :param names: Free-text names of the people.
    :param status: Their attendance.
    """
    for name in names:
        set_attendance(db, group, meeting, Person(name=name), status)
    db.commit()


# --- Acceptance: quorum ---------------------------------------------------------------------


def test_twelve_members_and_a_half_are_quorate_from_six_present(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Half of twelve is six: five present are not enough, six are (``>=``, not ``>``)."""
    names = _committee(db_session, group, 12)
    meeting = plan_meeting(db_session, group, MeetingValues(day=DAY, title="Sitzung"))
    db_session.commit()

    _attend(db_session, group, meeting, names[:5])
    five = client.get(f"{BASE}/meetings/{meeting.id}", headers=maintainer).json()["quorum"]
    _attend(db_session, group, meeting, names[5:6])
    six = client.get(f"{BASE}/meetings/{meeting.id}", headers=maintainer).json()["quorum"]

    assert five == {"mode": "share", "members": 12, "present": 5, "required": 6, "met": False}
    assert six == {"mode": "share", "members": 12, "present": 6, "required": 6, "met": True}


@pytest.mark.parametrize(
    ("members", "numerator", "denominator", "required"),
    [(12, 1, 2, 6), (11, 1, 2, 6), (12, 2, 3, 8), (10, 2, 3, 7), (1, 1, 2, 1), (0, 1, 2, 1)],
)
def test_the_share_is_rounded_up(
    members: int, numerator: int, denominator: int, required: int
) -> None:
    """At least ``members * share`` rounded up, and never fewer than one person."""
    rules = Rules(quorum_numerator=numerator, quorum_denominator=denominator)

    assert required_for(members, rules) == required


def test_any_mode_is_always_quorate(db_session: Session, group: Group) -> None:
    """A general meeting ("ohne Rücksicht auf die Zahl") needs nobody in particular."""
    _committee(db_session, group, 12)
    meeting = plan_meeting(db_session, group, MeetingValues(day=DAY, title="Sitzung"))
    meeting.quorum_mode = QuorumMode.ANY
    db_session.commit()

    quorum = quorum_of(db_session, meeting)

    assert (quorum.mode, quorum.members, quorum.present, quorum.required, quorum.met) == (
        QuorumMode.ANY,
        12,
        0,
        0,
        True,
    )


def test_online_counts_only_when_the_rules_say_so(db_session: Session, group: Group) -> None:
    """Online people are present with ``online_counts``, otherwise they are not."""
    names = _committee(db_session, group, 4)
    meeting = plan_meeting(db_session, group, MeetingValues(day=DAY, title="Sitzung"))
    _attend(db_session, group, meeting, names[:1])
    _attend(db_session, group, meeting, names[1:2], AttendanceStatus.ONLINE)

    counted = quorum_of(db_session, meeting)
    meeting.online_counts = False
    not_counted = quorum_of(db_session, meeting)

    assert (counted.present, counted.met) == (2, True)
    assert (not_counted.present, not_counted.met) == (1, False)


def test_guests_excused_absent_and_non_members_do_not_count(
    db_session: Session, group: Group
) -> None:
    """Only members with the attendance present count, not a guest or an unknown name."""
    names = _committee(db_session, group, 4)
    meeting = plan_meeting(db_session, group, MeetingValues(day=DAY, title="Sitzung"))
    _attend(db_session, group, meeting, names[:1], AttendanceStatus.GUEST)
    _attend(db_session, group, meeting, names[1:2], AttendanceStatus.EXCUSED)
    _attend(db_session, group, meeting, names[2:3], AttendanceStatus.ABSENT)
    _attend(db_session, group, meeting, ["Fremde Person"])

    assert quorum_of(db_session, meeting).present == 0


def test_a_person_with_two_offices_counts_once(db_session: Session, group: Group) -> None:
    """Kassier and Beisitzer at once are one member and one person present."""
    kassier = office(db_session, group, "Kassier")
    beisitzer = office(db_session, group, "Beisitzer", seats_max=2)
    anna = member(db_session, group, "Anna")
    seat_for(db_session, group, anna, kassier)
    seat_for(db_session, group, anna, beisitzer)
    seat_for(db_session, group, "Ben", beisitzer)
    meeting = plan_meeting(db_session, group, MeetingValues(day=DAY, title="Sitzung"))
    set_attendance(
        db_session, group, meeting, Person(membership_id=anna.id), AttendanceStatus.PRESENT
    )
    db_session.commit()

    quorum = quorum_of(db_session, meeting)

    assert (quorum.members, quorum.present, quorum.required) == (2, 1, 1)


def test_offices_outside_the_committee_and_seats_without_office_do_not_count(
    db_session: Session, group: Group
) -> None:
    """With offices defined, only seats at offices that belong to the committee are members."""
    kassier = office(db_session, group, "Kassier")
    pruefer = office(db_session, group, "Kassenprüfer", in_committee=False)
    seat_for(db_session, group, "Kassier N.", kassier)
    seat_for(db_session, group, "Prüfer P.", pruefer)
    seat_for(db_session, group, "Ohne Amt", None)
    meeting = plan_meeting(db_session, group, MeetingValues(day=DAY, title="Sitzung"))

    assert quorum_of(db_session, meeting).members == 1


def test_a_seat_that_has_ended_before_the_meeting_does_not_count(
    db_session: Session, group: Group
) -> None:
    """Members are those holding a seat on the day of the meeting."""
    seat_for(db_session, group, "Alt", None, active_to=date(2027, 1, 1))
    seat_for(db_session, group, "Neu", None, active_from=date(2027, 2, 1))
    meeting = plan_meeting(db_session, group, MeetingValues(day=DAY, title="Sitzung"))

    assert quorum_of(db_session, meeting).members == 1


# --- Acceptance: majorities -----------------------------------------------------------------


def test_eight_yes_and_five_no_fail_a_two_thirds_majority() -> None:
    """8 of 13 valid votes are less than two thirds."""
    proposal = decide(8, 5, 0, Majority.TWO_THIRDS, casting_vote=False)

    assert proposal.result == DecisionResult.REJECTED


@pytest.mark.parametrize(
    ("yes", "no", "abstain", "majority", "expected"),
    [
        (5, 4, 3, Majority.SIMPLE, DecisionResult.ACCEPTED),
        (4, 5, 0, Majority.SIMPLE, DecisionResult.REJECTED),
        # Abstentions are no valid votes: 3 against 2 wins however many abstain
        (3, 2, 20, Majority.SIMPLE, DecisionResult.ACCEPTED),
        (8, 4, 0, Majority.TWO_THIRDS, DecisionResult.ACCEPTED),
        (7, 4, 0, Majority.TWO_THIRDS, DecisionResult.REJECTED),
        (9, 3, 0, Majority.THREE_QUARTERS, DecisionResult.ACCEPTED),
        (8, 4, 0, Majority.THREE_QUARTERS, DecisionResult.REJECTED),
        (None, None, 4, Majority.SIMPLE, DecisionResult.REJECTED),
        (3, 0, 0, Majority.TWO_THIRDS, DecisionResult.ACCEPTED),
    ],
)
def test_majorities_count_only_the_valid_votes(
    yes: int | None,
    no: int | None,
    abstain: int,
    majority: Majority,
    expected: DecisionResult,
) -> None:
    """Simple, two thirds and three quarters of yes plus no."""
    assert decide(yes, no, abstain, majority, casting_vote=False).result == expected


def test_a_tie_with_the_deciding_vote_gives_the_result_of_the_chair() -> None:
    """Chair votes either way; the vote is used."""
    for chair_vote in (DecisionResult.ACCEPTED, DecisionResult.REJECTED):
        proposal = decide(4, 4, 1, Majority.SIMPLE, casting_vote=True, chair_vote=chair_vote)

        assert (proposal.result, proposal.tie, proposal.casting_vote_used) == (
            chair_vote,
            True,
            True,
        )


def test_a_tie_waits_for_the_chair_and_is_rejected_without_the_deciding_vote() -> None:
    """Without the vote of the chair the result is open; without the rule it is rejected."""
    waiting = decide(4, 4, 0, Majority.SIMPLE, casting_vote=True)
    without_rule = decide(
        4, 4, 0, Majority.SIMPLE, casting_vote=False, chair_vote=DecisionResult.ACCEPTED
    )

    assert (waiting.result, waiting.tie, waiting.casting_vote_used) == (None, True, False)
    assert (without_rule.result, without_rule.tie) == (DecisionResult.REJECTED, True)


def test_the_deciding_vote_never_helps_a_qualified_majority() -> None:
    """Half of the votes are never two thirds, so the chair cannot save it."""
    proposal = decide(
        4, 4, 0, Majority.TWO_THIRDS, casting_vote=True, chair_vote=DecisionResult.ACCEPTED
    )

    assert (proposal.result, proposal.casting_vote_used) == (DecisionResult.REJECTED, False)


# --- Rules ----------------------------------------------------------------------------------


def test_rules_are_checked() -> None:
    """A share above one, a zero and an unknown role are refused; lines are deduplicated."""
    for bad in (
        Rules(quorum_numerator=3, quorum_denominator=2),
        Rules(quorum_numerator=0),
        Rules(quorum_denominator=101),
        Rules(signature_lines=("chair", "kassier")),
    ):
        with pytest.raises(CommitteeError):
            checked_rules(bad)

    assert checked_rules(
        Rules(signature_lines=("minutes", "chair", "minutes"))
    ).signature_lines == (
        "minutes",
        "chair",
    )


def test_a_meeting_copies_the_rules_of_its_template(db_session: Session, group: Group) -> None:
    """Changing the template later leaves the meeting made from it as it was."""
    template = make_template(db_session, group)
    update_template(
        db_session,
        group,
        template,
        TemplateValues(
            name=template.name,
            is_default=True,
            rules=Rules(
                quorum_numerator=2,
                quorum_denominator=3,
                online_counts=False,
                default_majority=Majority.TWO_THIRDS,
                casting_vote=True,
                chair_from_offices=True,
                signature_lines=("chair",),
            ),
        ),
    )
    meeting = create_meeting(db_session, group, MeetingValues(day=DAY, title="Sitzung"), template)
    update_template(
        db_session,
        group,
        template,
        TemplateValues(name=template.name, is_default=True, rules=Rules()),
    )
    db_session.commit()
    db_session.refresh(meeting)
    db_session.refresh(template)

    assert (meeting.quorum_numerator, meeting.quorum_denominator) == (2, 3)
    assert (meeting.online_counts, meeting.default_majority) == (False, Majority.TWO_THIRDS)
    assert (meeting.casting_vote, meeting.chair_from_offices) == (True, True)
    assert list(meeting.signature_lines) == ["chair"]
    assert (template.quorum_numerator, template.quorum_denominator) == (1, 2)
    assert list(template.signature_lines) == ["chair", "minutes"]


def test_a_meeting_without_a_template_gets_the_defaults(db_session: Session, group: Group) -> None:
    """A half, online counts, simple majority, no deciding vote, chair and minutes sign."""
    meeting = create_meeting(db_session, group, MeetingValues(day=DAY, title="Sondersitzung"))
    db_session.commit()

    assert (meeting.quorum_mode, meeting.quorum_numerator, meeting.quorum_denominator) == (
        QuorumMode.SHARE,
        1,
        2,
    )
    assert (meeting.online_counts, meeting.default_majority) == (True, Majority.SIMPLE)
    assert (meeting.casting_vote, meeting.chair_from_offices) == (False, False)
    assert list(meeting.signature_lines) == ["chair", "minutes"]


def test_the_template_routes_read_and_write_the_rules(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """POST takes the defaults for what is left out, PATCH changes only the fields sent."""
    created = client.post(
        f"{BASE}/templates",
        headers=maintainer,
        json={"name": "Hauptversammlung", "rules": {"quorum_mode": "any", "casting_vote": True}},
    )
    patched = client.patch(
        f"{BASE}/templates/{created.json()['id']}",
        headers=maintainer,
        json={"rules": {"default_majority": "two_thirds", "signature_lines": ["chair", "other"]}},
    )

    assert created.status_code == 201, created.text
    assert created.json()["rules"] == {
        "quorum_mode": "any",
        "quorum_numerator": 1,
        "quorum_denominator": 2,
        "online_counts": True,
        "default_majority": "simple",
        "casting_vote": True,
        "chair_from_offices": False,
        "signature_lines": ["chair", "minutes"],
    }
    assert patched.status_code == 200, patched.text
    assert patched.json()["rules"]["quorum_mode"] == "any"
    assert patched.json()["rules"]["default_majority"] == "two_thirds"
    assert patched.json()["rules"]["signature_lines"] == ["chair", "other"]
    assert (
        client.get(f"{BASE}/templates", headers=maintainer).json()[0]["rules"]
        == patched.json()["rules"]
    )


def test_the_template_routes_refuse_wrong_rules(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """A share above one or an unknown role answers 422, the template stays as it was."""
    template = make_template(db_session, group)

    too_big = client.patch(
        f"{BASE}/templates/{template.id}",
        headers=maintainer,
        json={"rules": {"quorum_numerator": 3, "quorum_denominator": 2}},
    )
    unknown = client.patch(
        f"{BASE}/templates/{template.id}",
        headers=maintainer,
        json={"rules": {"signature_lines": ["kassier"]}},
    )
    empty = [
        client.patch(f"{BASE}/templates/{template.id}", headers=maintainer, json=body).status_code
        for body in (
            {"rules": {"online_counts": None}},
            {"assembly": {"kind": None}},
            {"assembly": {"extraordinary": None}},
        )
    ]

    assert too_big.status_code == 422
    assert unknown.status_code == 422
    assert empty == [422, 422, 422]
    db_session.refresh(template)
    assert (template.quorum_numerator, template.quorum_denominator) == (1, 2)


def test_changing_the_rules_of_a_template_is_in_its_history(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """The history of the template names the changed rule with old and new value."""
    template = make_template(db_session, group)

    client.patch(
        f"{BASE}/templates/{template.id}",
        headers=maintainer,
        json={"rules": {"casting_vote": True, "quorum_denominator": 3}},
    )

    event = db_session.scalars(
        select(ObjectEvent).where(
            ObjectEvent.object_id == template.id, ObjectEvent.event == "updated"
        )
    ).one()
    assert event.data["changes"] == {"casting_vote": [False, True], "quorum_share": ["1/2", "1/3"]}


def test_only_the_template_right_changes_rules_and_a_reader_reads_them(
    client: TestClient, db_session: Session, group: Group, reader: dict[str, str]
) -> None:
    """Rules follow the rights of the templates: reading is for readers, changing is not."""
    template = make_template(db_session, group)

    assert client.get(f"{BASE}/templates/{template.id}", headers=reader).json()["rules"]
    assert (
        client.patch(
            f"{BASE}/templates/{template.id}",
            headers=reader,
            json={"rules": {"casting_vote": True}},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"{BASE}/templates", headers=reader, json={"name": "X", "rules": {"casting_vote": True}}
        ).status_code
        == 403
    )


# --- The chair ------------------------------------------------------------------------------


def test_the_chair_is_suggested_from_the_present_chairs_in_order(
    db_session: Session, group: Group
) -> None:
    """The first present holder of a chair office; the second steps in when the first is out."""
    first = office(db_session, group, "1. Vorsitz", is_chair=True)
    second = office(db_session, group, "2. Vorsitz", is_chair=True)
    kassier = office(db_session, group, "Kassier")
    anna, ben, carl = (member(db_session, group, name) for name in ("Anna", "Ben", "Carl"))
    seat_for(db_session, group, anna, first)
    seat_for(db_session, group, ben, second)
    seat_for(db_session, group, carl, kassier)
    meeting = plan_meeting(db_session, group, MeetingValues(day=DAY, title="Sitzung"))
    meeting.chair_from_offices = True
    for person, status in ((ben, AttendanceStatus.PRESENT), (carl, AttendanceStatus.PRESENT)):
        set_attendance(db_session, group, meeting, Person(membership_id=person.id), status)
    db_session.commit()

    suggestion = suggested_chair(db_session, meeting)

    assert suggestion.person == Person(membership_id=ben.id)
    assert (suggestion.office, suggestion.hint) == ("2. Vorsitz", None)
    set_attendance(
        db_session, group, meeting, Person(membership_id=anna.id), AttendanceStatus.PRESENT
    )
    assert suggested_chair(db_session, meeting).person == Person(membership_id=anna.id)


def test_no_chair_present_gives_a_hint_and_no_person(db_session: Session, group: Group) -> None:
    """Without a present chair the hint says the people there pick the chair."""
    chair = office(db_session, group, "1. Vorsitz", is_chair=True)
    seat_for(db_session, group, "Vorsitzende V.", chair)
    meeting = plan_meeting(db_session, group, MeetingValues(day=DAY, title="Sitzung"))
    meeting.chair_from_offices = True

    suggestion = suggested_chair(db_session, meeting)

    assert suggestion.person is None
    assert suggestion.hint


def test_the_chair_is_only_suggested_when_the_rules_ask_for_it(
    db_session: Session, group: Group
) -> None:
    """Without ``chair_from_offices`` there is neither a suggestion nor a hint."""
    chair = office(db_session, group, "1. Vorsitz", is_chair=True)
    seat_for(db_session, group, "Vorsitzende V.", chair)
    meeting = plan_meeting(db_session, group, MeetingValues(day=DAY, title="Sitzung"))
    set_attendance(
        db_session, group, meeting, Person(name="Vorsitzende V."), AttendanceStatus.PRESENT
    )

    assert suggested_chair(db_session, meeting).person is None
    assert suggested_chair(db_session, meeting).hint is None
    meeting.chair_from_offices = True
    assert suggested_chair(db_session, meeting).person == Person(name="Vorsitzende V.")


# --- Decisions ------------------------------------------------------------------------------


def test_a_decision_starts_with_the_majority_of_the_meeting_and_marks_the_quorum(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Without a quorum the decision is still possible and carries the mark ``quorate: false``."""
    names = _committee(db_session, group, 4)
    meeting = plan_meeting(db_session, group, MeetingValues(day=DAY, title="Sitzung"))
    meeting.default_majority = Majority.TWO_THIRDS
    db_session.commit()
    from tests.factories import make_committee_item, make_committee_section

    item = make_committee_item(
        db_session, group, make_committee_section(db_session, group, meeting)
    )

    lonely = client.post(
        f"{BASE}/items/{item.id}/decisions", headers=maintainer, json={"text": "Kaufen"}
    )
    _attend(db_session, group, meeting, names[:2])
    quorate = client.post(
        f"{BASE}/items/{item.id}/decisions",
        headers=maintainer,
        json={"text": "Verkaufen", "majority": "three_quarters"},
    )

    assert lonely.status_code == 201, lonely.text
    assert lonely.json()["quorate"] is False
    assert lonely.json()["majority"] == "two_thirds"
    assert lonely.json()["casting_vote"] == {"used": False, "result": None}
    assert quorate.json()["quorate"] is True
    assert quorate.json()["majority"] == "three_quarters"


def test_a_decision_notes_the_deciding_vote_and_checks_it(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """The deciding vote needs a result, is cleared when unused and is listed in the book."""
    meeting = plan_meeting(db_session, group, MeetingValues(day=DAY, title="Sitzung"))
    meeting.casting_vote = True
    db_session.commit()
    from tests.factories import make_committee_item, make_committee_section

    item = make_committee_item(
        db_session, group, make_committee_section(db_session, group, meeting)
    )
    created = client.post(
        f"{BASE}/items/{item.id}/decisions",
        headers=maintainer,
        json={
            "text": "Fest",
            "votes_yes": 4,
            "votes_no": 4,
            "casting_vote": {"used": True, "result": "accepted"},
        },
    )
    without_result = client.patch(
        f"{BASE}/decisions/{created.json()['id']}",
        headers=maintainer,
        json={"casting_vote": {"used": True}},
    )
    cleared = client.patch(
        f"{BASE}/decisions/{created.json()['id']}",
        headers=maintainer,
        json={"casting_vote": {"used": False, "result": "rejected"}},
    )

    assert created.json()["casting_vote"] == {"used": True, "result": "accepted"}
    assert without_result.status_code == 422
    assert cleared.json()["casting_vote"] == {"used": False, "result": None}
    book = client.get(f"{BASE}/decisions", headers=maintainer).json()["items"]
    assert book[0]["casting_vote"] == {"used": False, "result": None}


def test_a_taken_over_meeting_leaves_the_quorum_unknown(db_session: Session, group: Group) -> None:
    """The line-up of today says nothing about an old meeting: no quorum, no mark."""
    _committee(db_session, group, 3)
    old = create_meeting(
        db_session, group, MeetingValues(day=date(2020, 3, 1), title="Alt"), imported=True
    )
    decision = create_decision(db_session, group, old, DecisionValues(text="Früher"))

    assert decision.quorate_at_decision is None
    assert decision.majority == Majority.SIMPLE


# --- Snapshot -------------------------------------------------------------------------------


def test_the_snapshot_keeps_the_quorum_the_majority_and_the_deciding_vote(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Closing freezes the quorum of the header and per decision the mark and the vote."""
    names = _committee(db_session, group, 4)
    meeting = plan_meeting(db_session, group, MeetingValues(day=DAY, title="Sitzung"))
    meeting.casting_vote = True
    _attend(db_session, group, meeting, names[:3])
    from tests.factories import make_committee_item, make_committee_section

    item = make_committee_item(
        db_session, group, make_committee_section(db_session, group, meeting)
    )
    create_decision(
        db_session,
        group,
        meeting,
        DecisionValues(
            text="Pattsituation",
            item_id=item.id,
            result=DecisionResult.REJECTED,
            votes_yes=1,
            votes_no=1,
            casting_vote=CastingVote(True, DecisionResult.REJECTED),
        ),
    )
    meeting.status = MeetingStatus.REVIEW
    db_session.flush()
    close_meeting(
        db_session, meeting, db_session.scalars(select(User)).first(), require_signatures=False
    )
    db_session.commit()
    # The line-up changes afterwards; the closed minutes keep what they saw
    seat_for(db_session, group, "Nachzügler", None)

    snapshot = meeting.snapshot
    minutes = client.get(f"{BASE}/meetings/{meeting.id}/minutes", headers=maintainer).json()
    detail = client.get(f"{BASE}/meetings/{meeting.id}", headers=maintainer).json()

    assert snapshot["version"] == 6
    assert snapshot["meeting"]["quorum"] == {
        "mode": "share",
        "members": 4,
        "present": 3,
        "required": 2,
        "met": True,
    }
    assert snapshot["meeting"]["rules"]["quorum_denominator"] == 2
    assert snapshot["decisions"][0]["quorate"] is True
    assert snapshot["decisions"][0]["majority"] == "simple"
    assert snapshot["decisions"][0]["casting_vote"] == {"used": True, "result": "rejected"}
    assert minutes["meeting"]["quorum"]["members"] == 4
    assert minutes["meeting"]["rules"]["casting_vote"] is True
    assert minutes["decisions"][0]["casting_vote"] == {"used": True, "result": "rejected"}
    assert minutes["decisions"][0]["quorate"] is True
    assert detail["quorum"]["members"] == 4


def test_the_open_minutes_show_the_quorum_live(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Open minutes count now, so the header follows the attendance."""
    names = _committee(db_session, group, 2)
    meeting = plan_meeting(db_session, group, MeetingValues(day=DAY, title="Sitzung"))
    db_session.commit()

    before = client.get(f"{BASE}/meetings/{meeting.id}/minutes", headers=maintainer).json()
    _attend(db_session, group, meeting, names[:1])
    after = client.get(f"{BASE}/meetings/{meeting.id}/minutes", headers=maintainer).json()

    assert before["meeting"]["quorum"]["met"] is False
    assert after["meeting"]["quorum"]["met"] is True


def test_the_sync_carries_the_new_fields(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Decisions and meetings of the sync show majority, deciding vote, quorum mark and rules."""
    meeting = plan_meeting(db_session, group, MeetingValues(day=DAY, title="Sitzung"))
    create_decision(db_session, group, meeting, DecisionValues(text="Sync"))
    db_session.commit()

    body = client.get(f"{BASE}/sync", headers=maintainer).json()

    decision = (
        body["decisions"]["items"][0]
        if isinstance(body["decisions"], dict)
        else body["decisions"][0]
    )
    assert decision["majority"] == "simple"
    assert decision["casting_vote"] == {"used": False, "result": None}
    assert "quorate" in decision
    meetings = body["meetings"]["items"] if isinstance(body["meetings"], dict) else body["meetings"]
    assert meetings[0]["rules"]["quorum_denominator"] == 2


def test_a_new_decision_gets_the_defaults_of_the_vote_columns(
    db_session: Session, group: Group
) -> None:
    """New decisions get the database defaults for the columns of #754."""
    meeting = plan_meeting(db_session, group, MeetingValues(day=DAY, title="Sitzung"))
    create_decision(db_session, group, meeting, DecisionValues(text="Standard"))
    db_session.commit()

    stored = db_session.scalars(select(CommitteeDecision)).one()
    assert (stored.majority, stored.casting_vote_used, stored.casting_vote_for) == (
        Majority.SIMPLE,
        False,
        None,
    )


# --- Account export and import ----------------------------------------------------------------


def test_rules_majority_and_deciding_vote_round_trip_through_export_and_import(
    db_session: Session, settings: Settings
) -> None:
    """Rules of templates and meetings and the vote columns of decisions arrive unchanged."""
    account, group = build_committee(db_session, settings)
    for target in (
        *db_session.scalars(
            select(CommitteeTemplate).where(CommitteeTemplate.group_id == group.id)
        ),
        *db_session.scalars(select(CommitteeMeeting).where(CommitteeMeeting.group_id == group.id)),
    ):
        target.quorum_mode = QuorumMode.ANY
        target.quorum_numerator, target.quorum_denominator = 2, 3
        target.online_counts = False
        target.default_majority = Majority.THREE_QUARTERS
        target.casting_vote = True
        target.chair_from_offices = True
        target.signature_lines = ["minutes", "other"]
    for decision in db_session.scalars(
        select(CommitteeDecision).where(CommitteeDecision.group_id == group.id)
    ):
        decision.majority = Majority.TWO_THIRDS
        decision.casting_vote_used = True
        decision.casting_vote_for = DecisionResult.REJECTED
        decision.quorate_at_decision = False
    db_session.commit()
    before = fingerprint(db_session, group)
    archive = exported_archive(db_session, settings, account)

    new_account, notes = import_archive(db_session, settings, archive, [make_user(db_session)])
    db_session.commit()

    new = new_groups(db_session, new_account)["Stadtkapelle Beispielstadt"]
    assert notes == []
    after = fingerprint(db_session, new)
    for name in ("committee_templates", "committee_meetings", "committee_decisions"):
        assert before[name], name
        assert after[name] == before[name], name


def test_an_archive_from_before_the_rules_imports_with_the_defaults(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """Missing rules are the neutral defaults, a broken share skips the entry with a note."""
    committee = {
        "templates": [
            {"id": "t1", "name": "Alt"},
            {
                "id": "t2",
                "name": "Kaputt",
                "rules": {"quorum_numerator": 5, "quorum_denominator": 2},
            },
        ]
    }

    group, notes = import_committee(db_session, settings, tmp_path, committee)

    templates = db_session.scalars(
        select(CommitteeTemplate).where(CommitteeTemplate.group_id == group.id)
    ).all()
    assert [template.name for template in templates] == ["Alt"]
    assert (templates[0].quorum_numerator, templates[0].quorum_denominator) == (1, 2)
    assert list(templates[0].signature_lines) == ["chair", "minutes"]
    assert any("Kaputt" in note for note in notes)


# --- Deciding vote and quorum mark of a decision (#754) ------------------------------------


def _decision_item(db: Session, group: Group, *, casting_vote: bool, members: int = 4):  # noqa: ANN202
    """Opens a meeting with an agenda item; the rules give the chair the deciding vote or not.

    :param db: Database session.
    :param group: The group.
    :param casting_vote: Whether the rules give the chair the deciding vote.
    :param members: Number of seats.
    :return: The meeting, the item and the names of the members.
    """
    from tests.factories import make_committee_item, make_committee_section

    names = _committee(db, group, members)
    meeting = plan_meeting(db, group, MeetingValues(day=DAY, title="Sitzung"))
    meeting.casting_vote = casting_vote
    db.commit()
    item = make_committee_item(db, group, make_committee_section(db, group, meeting))
    return meeting, item, names


@pytest.mark.parametrize(
    ("rules_allow", "majority", "yes", "no", "result", "why"),
    [
        (False, "simple", 4, 4, "accepted", "Regeln"),
        (True, "simple", 5, 4, "accepted", "Stimmengleichheit"),
        (True, "two_thirds", 4, 4, "accepted", "Stimmengleichheit"),
        (True, "simple", None, None, "accepted", "Stimmengleichheit"),
        (True, "simple", 4, 4, "rejected", "Ergebnis"),
    ],
)
def test_the_api_refuses_a_deciding_vote_that_does_not_fit(
    client: TestClient,
    db_session: Session,
    group: Group,
    maintainer: dict[str, str],
    rules_allow: bool,
    majority: str,
    yes: int | None,
    no: int | None,
    result: str,
    why: str,
) -> None:
    """Rules without it, no tie, another majority or a differing result answer 422."""
    _meeting, item, _names = _decision_item(db_session, group, casting_vote=rules_allow)

    response = client.post(
        f"{BASE}/items/{item.id}/decisions",
        headers=maintainer,
        json={
            "text": "Fest",
            "result": result,
            "majority": majority,
            "votes_yes": yes,
            "votes_no": no,
            "casting_vote": {"used": True, "result": "accepted"},
        },
    )

    assert response.status_code == 422, response.text
    assert why in response.text
    assert db_session.scalars(select(CommitteeDecision)).all() == []


def test_the_api_accepts_a_deciding_vote_on_a_tie_and_checks_a_patch_again(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """A fitting vote is saved; a patch that breaks the tie or the result is refused."""
    _meeting, item, _names = _decision_item(db_session, group, casting_vote=True)
    created = client.post(
        f"{BASE}/items/{item.id}/decisions",
        headers=maintainer,
        json={
            "text": "Fest",
            "votes_yes": 3,
            "votes_no": 3,
            "casting_vote": {"used": True, "result": "accepted"},
        },
    )
    url = f"{BASE}/decisions/{created.json()['id']}"

    broken_tie = client.patch(url, headers=maintainer, json={"votes_yes": 4})
    other_result = client.patch(url, headers=maintainer, json={"result": "rejected"})
    unchanged = client.patch(url, headers=maintainer, json={"text": "Fest, neu gefasst"})

    assert created.status_code == 201, created.text
    assert created.json()["casting_vote"] == {"used": True, "result": "accepted"}
    assert broken_tie.status_code == 422
    assert other_result.status_code == 422
    assert unchanged.status_code == 200
    assert unchanged.json()["votes_yes"] == 3


def test_editing_text_or_amount_keeps_the_quorum_mark_but_new_votes_count_again(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """The mark is counted when the decision is new and when votes or majority change."""
    meeting, item, names = _decision_item(db_session, group, casting_vote=False)
    created = client.post(
        f"{BASE}/items/{item.id}/decisions", headers=maintainer, json={"text": "Kaufen"}
    )
    url = f"{BASE}/decisions/{created.json()['id']}"
    _attend(db_session, group, meeting, names[:3])

    edited = client.patch(url, headers=maintainer, json={"text": "Kaufen, günstig"})
    voted = client.patch(url, headers=maintainer, json={"votes_yes": 3, "votes_no": 0})

    assert created.json()["quorate"] is False
    assert edited.json()["quorate"] is False
    assert voted.json()["quorate"] is True
    # The same votes again change nothing about the mark either way
    _attend(db_session, group, meeting, names[:1], AttendanceStatus.EXCUSED)
    same = client.patch(url, headers=maintainer, json={"votes_yes": 3, "votes_no": 0})
    assert same.json()["quorate"] is True


# --- Minutes closed before #754 (snapshot version 3) ---------------------------------------


def closed_as_version_three(db: Session, group: Group) -> CommitteeMeeting:
    """Closes a meeting with a decision and strips from its snapshot what #754 added.

    :param db: Database session.
    :param group: The group.
    :return: The closed meeting whose snapshot looks like one of version 3.
    """
    import copy

    meeting, item, names = _decision_item(db, group, casting_vote=False)
    _attend(db, group, meeting, names[:3])
    create_decision(db, group, meeting, DecisionValues(text="Alt beschlossen", item_id=item.id))
    meeting.status = MeetingStatus.REVIEW
    db.flush()
    close_meeting(db, meeting, db.scalars(select(User)).first(), require_signatures=False)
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


def test_old_minutes_claim_no_majority_in_the_api_and_the_sync(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Minutes of version 3 answer ``null`` for what they never recorded, not a default."""
    meeting = closed_as_version_three(db_session, group)

    minutes = client.get(f"{BASE}/meetings/{meeting.id}/minutes", headers=maintainer).json()
    detail = client.get(f"{BASE}/meetings/{meeting.id}", headers=maintainer).json()
    synced = client.get(f"{BASE}/sync", headers=maintainer).json()["minutes"][0]

    for body in (minutes, synced):
        assert body["meeting"]["quorum"] is None
        assert body["meeting"]["rules"] is None
        assert [d["majority"] for d in body["decisions"]] == [None]
        assert [d["casting_vote"] for d in body["decisions"]] == [None]
        assert [d["quorate"] for d in body["decisions"]] == [None]
    assert detail["quorum"] is None
