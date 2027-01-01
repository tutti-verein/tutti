# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the meeting service of the committee (#592): creating, template, attendance, groups.

They call ``tutti.modules.ausschuss.meetings`` against the migrated test database. Groups, names
and dates are invented.
"""

import uuid
from datetime import date, time

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import (
    add_member,
    make_committee_item,
    make_committee_meeting,
    make_committee_section,
    make_group,
    make_rubric,
    make_template,
    make_user,
)
from tutti.models import (
    AttendanceStatus,
    CommitteeAttendance,
    CommitteeOffice,
    CommitteeSeat,
    CommitteeSection,
    Group,
    MeetingKind,
    MeetingStatus,
    ObjectEvent,
    QuorumMode,
    Role,
)
from tutti.modules.ausschuss.common import CommitteeError, Person
from tutti.modules.ausschuss.history import MEETING_KIND
from tutti.modules.ausschuss.loading import (
    attendance_in_group,
    meeting_in_group,
    section_in_group,
    template_in_group,
)
from tutti.modules.ausschuss.meetings import (
    MeetingValues,
    add_section,
    create_meeting,
    delete_section,
    expect_seats,
    may_answer,
    plan_meeting,
    remove_attendance,
    set_attendance,
    set_own_attendance,
    update_meeting,
)

DAY = date(2027, 5, 12)


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel``.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel")


@pytest.fixture
def other_group(db_session: Session) -> Group:
    """Creates a second group ``nachbar`` for tests of isolation.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "nachbar")


def test_meeting_takes_template_defaults_and_copies_sections(
    db_session: Session, group: Group
) -> None:
    """A meeting from a template gets its title, place, time and the sections with rubric names."""
    vorstand = make_rubric(db_session, group, "Vorstand", 0)
    musik = make_rubric(db_session, group, "Musik", 1)
    template = make_template(
        db_session,
        group,
        (musik, vorstand),
        blocks={vorstand.id: ["appointments", "birthdays"]},
    )

    meeting = create_meeting(db_session, group, MeetingValues(day=DAY), template)

    assert (meeting.title, meeting.location, meeting.starts_at) == (
        "Ausschusssitzung",
        "Probelokal",
        time(19, 30),
    )
    assert meeting.status == MeetingStatus.PLANNED
    assert meeting.template_id == template.id
    sections = list(
        db_session.scalars(
            select(CommitteeSection)
            .where(CommitteeSection.meeting_id == meeting.id)
            .order_by(CommitteeSection.position)
        )
    )
    assert [(s.name, s.blocks) for s in sections] == [
        ("Musik", []),
        ("Vorstand", ["appointments", "birthdays"]),
    ]
    # Renaming the rubric later does not change the minutes
    musik.name = "Musik und Jugend"
    db_session.flush()
    assert sections[0].name == "Musik"


def test_values_win_over_template(db_session: Session, group: Group) -> None:
    """What is entered is used, the template only fills the gaps."""
    template = make_template(db_session, group)

    meeting = create_meeting(
        db_session,
        group,
        MeetingValues(day=DAY, title="Sondersitzung", starts_at=time(18, 0), location="Saal"),
        template,
    )

    assert (meeting.title, meeting.starts_at, meeting.location) == (
        "Sondersitzung",
        time(18, 0),
        "Saal",
    )


def test_previous_meeting_is_the_latest_one_that_took_place(
    db_session: Session, group: Group
) -> None:
    """The meeting before becomes ``previous_meeting_id``, a cancelled one is skipped."""
    from tutti.modules.ausschuss.meetings import cancel_meeting

    first = make_committee_meeting(db_session, group, date(2027, 3, 10))
    second = make_committee_meeting(db_session, group, date(2027, 4, 14))
    cancel_meeting(db_session, second)

    third = make_committee_meeting(db_session, group, date(2027, 5, 12))

    assert first.previous_meeting_id is None
    assert third.previous_meeting_id == first.id


@pytest.mark.parametrize("starts_at", [time(19, 10), time(19, 30, 5)])
def test_times_must_lie_on_a_quarter_hour(
    db_session: Session, group: Group, starts_at: time
) -> None:
    """A start off the quarter hour is refused with the form field."""
    with pytest.raises(CommitteeError) as raised:
        create_meeting(
            db_session, group, MeetingValues(day=DAY, title="Sitzung", starts_at=starts_at)
        )

    assert raised.value.field == "starts_at"


def test_end_before_start_is_refused(db_session: Session, group: Group) -> None:
    """The end must not precede the start."""
    with pytest.raises(CommitteeError) as raised:
        create_meeting(
            db_session,
            group,
            MeetingValues(day=DAY, title="Sitzung", starts_at=time(20, 0), ends_at=time(19, 0)),
        )

    assert raised.value.field == "ends_at"


def test_title_is_required(db_session: Session, group: Group) -> None:
    """Without a title and without a template the meeting is refused."""
    with pytest.raises(CommitteeError) as raised:
        create_meeting(db_session, group, MeetingValues(day=DAY))

    assert raised.value.field == "title"


def test_chair_must_be_a_member_of_the_group(
    db_session: Session, group: Group, other_group: Group
) -> None:
    """A membership of another group is no chair."""
    stranger = add_member(db_session, other_group, make_user(db_session, "Fremd"), Role.MEMBER)

    with pytest.raises(CommitteeError) as raised:
        create_meeting(
            db_session,
            group,
            MeetingValues(day=DAY, title="Sitzung", chair=Person(membership_id=stranger.id)),
        )

    assert raised.value.field == "chair_membership_id"


def test_update_records_changes_and_names_chair(db_session: Session, group: Group) -> None:
    """A change is written to the history with old and new value, people by name."""
    chair = add_member(db_session, group, make_user(db_session, "Anna Beispiel"), Role.MEMBER)
    meeting = make_committee_meeting(db_session, group)

    update_meeting(
        db_session,
        group,
        meeting,
        MeetingValues(
            day=DAY, title="Ausschusssitzung", location="Saal", chair=Person(membership_id=chair.id)
        ),
    )

    event = db_session.scalars(
        select(ObjectEvent).where(
            ObjectEvent.object_id == meeting.id, ObjectEvent.event == "updated"
        )
    ).one()
    assert event.data == {"changes": {"location": [None, "Saal"], "chair": [None, "Anna Beispiel"]}}


def test_meeting_with_decisions_cannot_move_to_another_year(
    db_session: Session, group: Group
) -> None:
    """The number of a decision carries the year, so the day stays in it."""
    from tutti.modules.ausschuss.decisions import DecisionValues, create_decision

    meeting = make_committee_meeting(db_session, group, date(2027, 12, 20))
    create_decision(db_session, group, meeting, DecisionValues(text="Kaufen!"))

    with pytest.raises(CommitteeError) as raised:
        update_meeting(
            db_session, group, meeting, MeetingValues(day=date(2028, 1, 5), title="Sitzung")
        )

    assert raised.value.field == "day"


def test_attendance_is_set_once_per_person_and_recorded(db_session: Session, group: Group) -> None:
    """Setting a person twice updates the entry; guests by name work too."""
    member = add_member(db_session, group, make_user(db_session, "Anna Beispiel"), Role.MEMBER)
    meeting = make_committee_meeting(db_session, group)

    first = set_attendance(
        db_session, group, meeting, Person(membership_id=member.id), AttendanceStatus.EXPECTED
    )
    second = set_attendance(
        db_session, group, meeting, Person(membership_id=member.id), AttendanceStatus.ONLINE
    )
    guest = set_attendance(db_session, group, meeting, Person(name="Gast"), AttendanceStatus.GUEST)

    assert first.id == second.id
    assert second.status == AttendanceStatus.ONLINE
    entries = db_session.scalars(
        select(CommitteeAttendance).where(CommitteeAttendance.meeting_id == meeting.id)
    ).all()
    assert len(entries) == 2
    events = db_session.scalars(
        select(ObjectEvent)
        .where(ObjectEvent.object_id == meeting.id, ObjectEvent.event == "attendance")
        .order_by(ObjectEvent.occurred_at)
    ).all()
    assert [event.data["status"] for event in events] == [
        [None, "expected"],
        ["expected", "online"],
        [None, "guest"],
    ]
    assert events[0].data["person"] == "Anna Beispiel"

    remove_attendance(db_session, guest)

    assert db_session.get(CommitteeAttendance, guest.id) is None


def test_attendance_needs_a_person(db_session: Session, group: Group) -> None:
    """An entry without membership and name is refused."""
    meeting = make_committee_meeting(db_session, group)

    with pytest.raises(CommitteeError):
        set_attendance(db_session, group, meeting, Person(), AttendanceStatus.PRESENT)


def test_seats_active_on_the_day_are_expected(db_session: Session, group: Group) -> None:
    """Only seats held on the day of the meeting are listed, nobody twice."""
    member = add_member(db_session, group, make_user(db_session, "Anna Beispiel"), Role.MEMBER)
    db_session.add_all(
        [
            CommitteeSeat(group_id=group.id, membership_id=member.id, function="Obfrau"),
            CommitteeSeat(group_id=group.id, name="Kassier Beispiel", position=1),
            CommitteeSeat(group_id=group.id, name="Früher", active_to=date(2027, 1, 1)),
            CommitteeSeat(group_id=group.id, name="Später", active_from=date(2028, 1, 1)),
        ]
    )
    db_session.commit()
    meeting = make_committee_meeting(db_session, group)

    added = expect_seats(db_session, group, meeting)
    again = expect_seats(db_session, group, meeting)

    assert sorted(entry.status for entry in added) == [AttendanceStatus.EXPECTED] * 2
    assert {entry.name for entry in added} == {None, "Kassier Beispiel"}
    assert again == []


def test_sections_are_added_in_order_and_only_empty_ones_deleted(
    db_session: Session, group: Group
) -> None:
    """A section with items cannot be removed, an empty one can."""
    rubric = make_rubric(db_session, group, "Finanzen")
    meeting = make_committee_meeting(db_session, group)
    first = add_section(db_session, group, meeting, rubric_id=rubric.id)
    second = add_section(db_session, group, meeting, name="Sonstiges")
    make_committee_item(db_session, group, first)

    assert (first.position, second.position, first.name) == (0, 1, "Finanzen")
    with pytest.raises(CommitteeError):
        delete_section(db_session, first)
    delete_section(db_session, second)
    assert db_session.get(CommitteeSection, second.id) is None


def test_loaders_do_not_find_objects_of_another_group(
    db_session: Session, group: Group, other_group: Group
) -> None:
    """Meeting, section, attendance and template of another group raise ``LookupError``."""
    meeting = make_committee_meeting(db_session, group)
    section = make_committee_section(db_session, group, meeting)
    template = make_template(db_session, group)
    entry = set_attendance(db_session, group, meeting, Person(name="Gast"), AttendanceStatus.GUEST)

    assert meeting_in_group(db_session, group, meeting.id) is meeting
    for load, ident in (
        (meeting_in_group, meeting.id),
        (section_in_group, section.id),
        (attendance_in_group, entry.id),
        (template_in_group, template.id),
    ):
        with pytest.raises(LookupError):
            load(db_session, other_group, ident)
    with pytest.raises(LookupError):
        meeting_in_group(db_session, group, uuid.uuid4())


def test_template_of_another_group_is_refused(
    db_session: Session, group: Group, other_group: Group
) -> None:
    """A meeting cannot be made from the template of another group."""
    template = make_template(db_session, other_group)

    with pytest.raises(LookupError):
        create_meeting(db_session, group, MeetingValues(day=DAY, title="Sitzung"), template)


def test_creation_is_in_the_history(db_session: Session, group: Group) -> None:
    """Creating a meeting writes the event ``created`` of the kind ``ausschuss.meeting``."""
    meeting = make_committee_meeting(db_session, group)

    event = db_session.scalars(select(ObjectEvent).where(ObjectEvent.object_id == meeting.id)).one()

    assert (event.kind, event.event, event.data["title"]) == (
        MEETING_KIND,
        "created",
        "Ausschusssitzung",
    )


def test_may_answer_follows_the_seat_on_the_day_or_the_list(
    db_session: Session, group: Group
) -> None:
    """A seat on the day or a list entry allows answering, a past seat or nothing does not."""
    seated = add_member(db_session, group, make_user(db_session, "Anna"), Role.MEMBER)
    listed = add_member(db_session, group, make_user(db_session, "Berta"), Role.MEMBER)
    former = add_member(db_session, group, make_user(db_session, "Carl"), Role.MEMBER)
    outsider = add_member(db_session, group, make_user(db_session, "Dora"), Role.MEMBER)
    db_session.add_all(
        [
            CommitteeSeat(group_id=group.id, membership_id=seated.id),
            CommitteeSeat(
                group_id=group.id, membership_id=former.id, active_to=date(2027, 1, 1), position=1
            ),
        ]
    )
    meeting = make_committee_meeting(db_session, group)
    set_attendance(
        db_session, group, meeting, Person(membership_id=listed.id), AttendanceStatus.EXPECTED
    )
    db_session.commit()

    assert may_answer(db_session, meeting, seated)
    assert may_answer(db_session, meeting, listed)
    assert not may_answer(db_session, meeting, former)
    assert not may_answer(db_session, meeting, outsider)


def _offices(db: Session, group: Group) -> tuple[CommitteeOffice, CommitteeOffice]:
    """Creates an office of the committee and one outside it.

    :param db: Database session.
    :param group: The group.
    :return: Treasurer (in the committee) and auditor (not in it).
    """
    treasurer = CommitteeOffice(group_id=group.id, name="Kassier")
    auditor = CommitteeOffice(
        group_id=group.id, name="Kassenprüfer", in_committee=False, position=1
    )
    db.add_all([treasurer, auditor])
    db.commit()
    return treasurer, auditor


@pytest.mark.parametrize("kind", [MeetingKind.COMMITTEE, MeetingKind.GENERAL_ASSEMBLY])
def test_auditors_are_not_expected(db_session: Session, group: Group, kind: MeetingKind) -> None:
    """Only offices of the committee count, a person with both kinds is listed once (#1448)."""
    treasurer, auditor = _offices(db_session, group)
    both = add_member(db_session, group, make_user(db_session, "Anna"), Role.MEMBER)
    db_session.add_all(
        [
            CommitteeSeat(group_id=group.id, membership_id=both.id, office_id=auditor.id),
            CommitteeSeat(
                group_id=group.id, membership_id=both.id, office_id=treasurer.id, position=1
            ),
            CommitteeSeat(group_id=group.id, name="Prüferin", office_id=auditor.id, position=2),
            CommitteeSeat(group_id=group.id, name="Ohne Amt", position=3),
        ]
    )
    template = make_template(db_session, group)
    template.kind = kind
    template.quorum_mode = QuorumMode.ANY
    db_session.commit()

    meeting = plan_meeting(db_session, group, MeetingValues(day=DAY, title="Sitzung"), template)

    listed = db_session.scalars(
        select(CommitteeAttendance).where(CommitteeAttendance.meeting_id == meeting.id)
    ).all()
    assert meeting.kind == kind
    assert [(entry.membership_id, entry.name) for entry in listed] == [(both.id, None)]


def test_an_auditor_answers_only_when_on_the_list(db_session: Session, group: Group) -> None:
    """A seat outside the committee alone does not let somebody enter themselves (#1448)."""
    _treasurer, auditor = _offices(db_session, group)
    member = add_member(db_session, group, make_user(db_session, "Berta"), Role.MEMBER)
    db_session.add(CommitteeSeat(group_id=group.id, membership_id=member.id, office_id=auditor.id))
    db_session.commit()
    meeting = make_committee_meeting(db_session, group)

    assert not may_answer(db_session, meeting, member)
    with pytest.raises(CommitteeError):
        set_own_attendance(db_session, group, meeting, member, AttendanceStatus.PRESENT)

    set_attendance(
        db_session, group, meeting, Person(membership_id=member.id), AttendanceStatus.GUEST
    )
    entry = set_own_attendance(db_session, group, meeting, member, AttendanceStatus.PRESENT)
    assert entry.status == AttendanceStatus.PRESENT
