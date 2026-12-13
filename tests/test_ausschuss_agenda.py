# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for planning the agenda of a committee meeting (#594).

Ordering sections and items, carrying open items over, moving a meeting, answering for oneself
and the numbering of visible items. Groups, names and dates are invented.
"""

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
    make_user,
)
from tutti.models import (
    AttendanceStatus,
    CommitteeAttendance,
    CommitteeItem,
    CommitteeMeeting,
    CommitteeSection,
    CommitteeTopic,
    Group,
    ItemOutcome,
    MeetingStatus,
    ObjectEvent,
    TopicStatus,
)
from tutti.modules.ausschuss.agenda import (
    carry_over,
    carry_over_candidates,
    order_meeting,
    previous_meeting,
)
from tutti.modules.ausschuss.common import CommitteeError, MeetingLocked, Person
from tutti.modules.ausschuss.history import ITEM_KIND, MEETING_KIND
from tutti.modules.ausschuss.items import defer_item, set_item_outcome
from tutti.modules.ausschuss.meetings import (
    MeetingValues,
    cancel_meeting,
    plan_meeting,
    reschedule_meeting,
    set_own_attendance,
    update_meeting,
)
from tutti.modules.ausschuss.seats import SeatValues, create_seat
from tutti.modules.ausschuss.visibility import item_numbers


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel``.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel")


def _titles(db: Session, section: CommitteeSection) -> list[str]:
    """Lists the item titles of a section in order.

    :param db: Database session.
    :param section: The section.
    :return: Titles by position.
    """
    return list(
        db.scalars(
            select(CommitteeItem.title)
            .where(CommitteeItem.section_id == section.id)
            .order_by(CommitteeItem.position)
        )
    )


def test_order_sorts_sections_and_items_and_moves_between_sections(
    db_session: Session, group: Group
) -> None:
    """Items move to the section they are listed under; sections follow the listed order."""
    meeting = make_committee_meeting(db_session, group)
    first = make_committee_section(db_session, group, meeting, "Vorstand")
    second = make_committee_section(db_session, group, meeting, "Finanzen")
    a = make_committee_item(db_session, group, first, "A")
    b = make_committee_item(db_session, group, first, "B")
    c = make_committee_item(db_session, group, second, "C")

    order_meeting(
        db_session,
        group,
        meeting,
        sections=[second.id, first.id],
        items={second.id: [b.id, c.id], first.id: [a.id]},
        can_confidential=True,
    )
    db_session.commit()

    assert (first.position, second.position) == (1, 0)
    assert _titles(db_session, second) == ["B", "C"]
    assert _titles(db_session, first) == ["A"]
    assert b.version == 1
    events = db_session.scalars(
        select(ObjectEvent).where(ObjectEvent.object_id == b.id, ObjectEvent.event == "moved")
    ).all()
    assert [event.data["section"] for event in events] == [["Vorstand", "Finanzen"]]
    ordered = db_session.scalars(
        select(ObjectEvent).where(
            ObjectEvent.object_id == meeting.id, ObjectEvent.event == "ordered"
        )
    ).one()
    assert ordered.kind == MEETING_KIND
    assert ordered.data["sections"] == ["Finanzen", "Vorstand"]


def test_order_keeps_hidden_items_in_place(db_session: Session, group: Group) -> None:
    """A reader without the right reorders what they see; the confidential item keeps its place."""
    meeting = make_committee_meeting(db_session, group)
    section = make_committee_section(db_session, group, meeting)
    a = make_committee_item(db_session, group, section, "A")
    secret = make_committee_item(db_session, group, section, "Geheim", confidential=True)
    b = make_committee_item(db_session, group, section, "B")

    order_meeting(
        db_session, group, meeting, items={section.id: [b.id, a.id]}, can_confidential=False
    )

    assert _titles(db_session, section) == ["B", "Geheim", "A"]
    assert secret.position == 1


def test_order_refuses_hidden_items_and_foreign_ids(db_session: Session, group: Group) -> None:
    """A confidential item is an unknown id for a reader without the right."""
    meeting = make_committee_meeting(db_session, group)
    section = make_committee_section(db_session, group, meeting)
    secret = make_committee_item(db_session, group, section, "Geheim", confidential=True)
    other = make_committee_meeting(db_session, group, date(2027, 6, 1))
    other_section = make_committee_section(db_session, group, other)
    foreign = make_committee_item(db_session, group, other_section, "Anderswo")

    for ids in ([secret.id], [foreign.id]):
        with pytest.raises(LookupError):
            order_meeting(
                db_session, group, meeting, items={section.id: ids}, can_confidential=False
            )
    with pytest.raises(LookupError):
        order_meeting(
            db_session, group, meeting, items={other_section.id: []}, can_confidential=True
        )
    with pytest.raises(CommitteeError):
        order_meeting(
            db_session, group, meeting, sections=[section.id, section.id], can_confidential=True
        )


def test_order_of_closed_meeting_is_refused(db_session: Session, group: Group) -> None:
    """Closed minutes cannot be reordered."""
    meeting = make_committee_meeting(db_session, group)
    section = make_committee_section(db_session, group, meeting)
    meeting.status = MeetingStatus.FINAL
    db_session.commit()

    with pytest.raises(MeetingLocked):
        order_meeting(db_session, group, meeting, sections=[section.id], can_confidential=True)


def _past_meeting_with_open_items(db: Session, group: Group) -> tuple[CommitteeMeeting, list]:
    """Makes a meeting with an open, a done and a deferred item.

    :param db: Database session.
    :param group: The group.
    :return: The meeting and its items open, done, deferred.
    """
    meeting = make_committee_meeting(db, group, date(2027, 3, 10), title="März")
    section = make_committee_section(db, group, meeting, "Vorstand")
    open_item = make_committee_item(db, group, section, "Offen")
    done = make_committee_item(db, group, section, "Erledigt")
    deferred = make_committee_item(db, group, section, "Verschoben")
    set_item_outcome(db, done, ItemOutcome.DONE, None)
    defer_item(db, deferred)
    db.commit()
    return meeting, [open_item, done, deferred]


def test_new_meeting_links_the_latest_meeting_before(db_session: Session, group: Group) -> None:
    """``previous_meeting_id`` skips cancelled meetings."""
    first = make_committee_meeting(db_session, group, date(2027, 1, 10))
    second = make_committee_meeting(db_session, group, date(2027, 2, 10))
    cancel_meeting(db_session, second)
    db_session.commit()

    third = make_committee_meeting(db_session, group, date(2027, 3, 10))

    assert third.previous_meeting_id == first.id
    assert first.previous_meeting_id is None


def test_carry_over_offers_only_open_items_and_never_twice(
    db_session: Session, group: Group
) -> None:
    """Open items are offered, taken over once, and then no longer offered."""
    previous, (open_item, _done, _deferred) = _past_meeting_with_open_items(db_session, group)
    meeting = make_committee_meeting(db_session, group, date(2027, 4, 14), title="April")

    candidates = carry_over_candidates(db_session, meeting, can_confidential=True)
    assert [item.title for item in candidates] == ["Offen"]

    created = carry_over(db_session, group, meeting, [open_item.id], can_confidential=True)
    db_session.commit()

    assert [item.title for item in created] == ["Offen"]
    topic = db_session.get(CommitteeTopic, open_item.topic_id)
    assert topic is not None and topic.status == TopicStatus.SCHEDULED
    assert created[0].topic_id == topic.id
    assert carry_over_candidates(db_session, meeting, can_confidential=True) == []
    section = db_session.get(CommitteeSection, created[0].section_id)
    assert section is not None and section.name == "Vorstand" and section.meeting_id == meeting.id
    # The origin keeps its minutes; only the link was added
    assert previous.status == MeetingStatus.PLANNED
    assert open_item.outcome == ItemOutcome.OPEN
    with pytest.raises(CommitteeError):
        carry_over(db_session, group, meeting, [open_item.id], can_confidential=True)


def test_carry_over_works_from_closed_minutes_and_a_chain(
    db_session: Session, group: Group
) -> None:
    """An item that stays open is carried on from meeting to meeting."""
    previous, (open_item, *_rest) = _past_meeting_with_open_items(db_session, group)
    previous.status = MeetingStatus.FINAL
    db_session.commit()
    april = make_committee_meeting(db_session, group, date(2027, 4, 14), title="April")
    carried = carry_over(db_session, group, april, [open_item.id], can_confidential=True)[0]
    db_session.commit()

    may = make_committee_meeting(db_session, group, date(2027, 5, 12), title="Mai")

    assert [item.id for item in carry_over_candidates(db_session, may, can_confidential=True)] == [
        carried.id
    ]
    again = carry_over(db_session, group, may, [carried.id], can_confidential=True)[0]
    assert again.topic_id == open_item.topic_id


def test_carry_over_skips_a_cancelled_meeting_and_hides_confidential(
    db_session: Session, group: Group
) -> None:
    """The meeting before is the latest one not cancelled; confidential items need the right."""
    previous, (open_item, *_rest) = _past_meeting_with_open_items(db_session, group)
    secret = make_committee_item(
        db_session,
        group,
        db_session.get(CommitteeSection, open_item.section_id),
        "Geheim",
        confidential=True,
    )
    cancelled = make_committee_meeting(db_session, group, date(2027, 4, 1), title="Abgesagt")
    cancel_meeting(db_session, cancelled)
    db_session.commit()
    meeting = make_committee_meeting(db_session, group, date(2027, 4, 14))

    open_titles = [
        item.title for item in carry_over_candidates(db_session, meeting, can_confidential=True)
    ]
    plain = carry_over_candidates(db_session, meeting, can_confidential=False)

    assert open_titles == ["Offen", "Geheim"]
    assert [item.title for item in plain] == ["Offen"]
    with pytest.raises(CommitteeError):
        carry_over(db_session, group, meeting, [secret.id], can_confidential=False)
    assert previous.id != cancelled.id


def test_numbers_skip_confidential_items_for_readers_without_the_right(
    db_session: Session, group: Group
) -> None:
    """The numbers have no gap and do not tell that an item is missing."""
    meeting = make_committee_meeting(db_session, group)
    first = make_committee_section(db_session, group, meeting, "Vorstand")
    second = make_committee_section(db_session, group, meeting, "Finanzen")
    a = make_committee_item(db_session, group, first, "A")
    secret = make_committee_item(db_session, group, first, "Geheim", confidential=True)
    c = make_committee_item(db_session, group, second, "C")

    assert item_numbers(db_session, meeting, True) == {a.id: 1, secret.id: 2, c.id: 3}
    assert item_numbers(db_session, meeting, False) == {a.id: 1, c.id: 2}


def test_reschedule_moves_day_and_time_and_relinks_the_previous_meeting(
    db_session: Session, group: Group
) -> None:
    """The meeting keeps everything else; its predecessor is looked up for the new day."""
    first = make_committee_meeting(db_session, group, date(2027, 1, 10))
    second = make_committee_meeting(db_session, group, date(2027, 2, 10))
    third = make_committee_meeting(db_session, group, date(2027, 3, 10))
    assert third.previous_meeting_id == second.id

    reschedule_meeting(db_session, group, third, date(2027, 2, 5), starts_at=time(18, 0))
    db_session.commit()

    assert third.day == date(2027, 2, 5)
    assert third.starts_at == time(18, 0)
    assert third.title == "Ausschusssitzung"
    assert third.previous_meeting_id == first.id
    event = db_session.scalars(
        select(ObjectEvent).where(ObjectEvent.object_id == third.id, ObjectEvent.event == "updated")
    ).one()
    assert event.data["changes"]["day"] == ["2027-03-10", "2027-02-05"]


def test_reschedule_only_a_planned_meeting(db_session: Session, group: Group) -> None:
    """A running or closed meeting does not move."""
    meeting = make_committee_meeting(db_session, group)
    meeting.status = MeetingStatus.RUNNING
    db_session.commit()

    with pytest.raises(CommitteeError):
        reschedule_meeting(db_session, group, meeting, date(2027, 6, 1))


def test_plan_meeting_expects_the_seats_of_the_day(db_session: Session, group: Group) -> None:
    """New meetings list the line-up of the day as expected."""
    member = add_member(db_session, group, make_user(db_session, "Anna Beispiel"))
    create_seat(db_session, group, SeatValues(Person(membership_id=member.id)))
    create_seat(db_session, group, SeatValues(Person(name="Ben Gast")))

    meeting = plan_meeting(db_session, group, MeetingValues(day=date(2027, 5, 12), title="Mai"))
    db_session.commit()

    assert sorted(entry.status for entry in meeting_attendance(db_session, meeting)) == [
        AttendanceStatus.EXPECTED,
        AttendanceStatus.EXPECTED,
    ]


def meeting_attendance(db: Session, meeting: CommitteeMeeting) -> list:
    """Lists the attendance entries of a meeting.

    :param db: Database session.
    :param meeting: The meeting.
    :return: Entries.
    """
    return list(
        db.scalars(select(CommitteeAttendance).where(CommitteeAttendance.meeting_id == meeting.id))
    )


def test_own_attendance_only_for_the_line_up(db_session: Session, group: Group) -> None:
    """A seat holder answers for themselves; others and unknown answers are refused."""
    seated = add_member(db_session, group, make_user(db_session, "Anna Beispiel"))
    outsider = add_member(db_session, group, make_user(db_session, "Cora Fremd"))
    create_seat(db_session, group, SeatValues(Person(membership_id=seated.id)))
    meeting = plan_meeting(db_session, group, MeetingValues(day=date(2027, 5, 12), title="Mai"))
    db_session.commit()

    entry = set_own_attendance(db_session, group, meeting, seated, AttendanceStatus.ONLINE)
    again = set_own_attendance(db_session, group, meeting, seated, AttendanceStatus.EXCUSED)

    assert entry.id == again.id
    assert again.status == AttendanceStatus.EXCUSED
    with pytest.raises(CommitteeError):
        set_own_attendance(db_session, group, meeting, outsider, AttendanceStatus.PRESENT)
    with pytest.raises(CommitteeError):
        set_own_attendance(db_session, group, meeting, seated, AttendanceStatus.ABSENT)
    meeting.status = MeetingStatus.REVIEW
    db_session.commit()
    with pytest.raises(CommitteeError):
        set_own_attendance(db_session, group, meeting, seated, AttendanceStatus.PRESENT)


def test_history_of_item_updates_uses_the_changes_format(db_session: Session, group: Group) -> None:
    """Updated events keep the old and new value under ``changes`` like the setup objects."""
    from tutti.modules.ausschuss.items import ItemValues, update_item

    section = make_committee_section(db_session, group, make_committee_meeting(db_session, group))
    item = make_committee_item(db_session, group, section, "Alt")

    update_item(db_session, group, item, ItemValues(title="Neu"), item.version)

    event = db_session.scalars(
        select(ObjectEvent).where(
            ObjectEvent.kind == ITEM_KIND,
            ObjectEvent.object_id == item.id,
            ObjectEvent.event == "updated",
        )
    ).one()
    assert event.data["changes"] == {"title": ["Alt", "Neu"]}


def test_order_moving_the_first_item_out_leaves_the_rest_of_the_section(
    db_session: Session, group: Group
) -> None:
    """An item leaves its section while an unlisted item stays behind it: no crash."""
    meeting = make_committee_meeting(db_session, group)
    first = make_committee_section(db_session, group, meeting, "Vorstand")
    second = make_committee_section(db_session, group, meeting, "Finanzen")
    x = make_committee_item(db_session, group, first, "X")
    make_committee_item(db_session, group, first, "A")
    make_committee_item(db_session, group, second, "B")

    order_meeting(db_session, group, meeting, items={second.id: [x.id]}, can_confidential=True)

    assert _titles(db_session, first) == ["A"]
    assert _titles(db_session, second) == ["B", "X"]


def test_order_with_hidden_item_behind_a_leaving_item(db_session: Session, group: Group) -> None:
    """Listed items run out before the hidden ones: the hidden item keeps its rank and no crash."""
    meeting = make_committee_meeting(db_session, group)
    first = make_committee_section(db_session, group, meeting, "Vorstand")
    second = make_committee_section(db_session, group, meeting, "Finanzen")
    x = make_committee_item(db_session, group, first, "X")
    a = make_committee_item(db_session, group, first, "A")
    make_committee_item(db_session, group, first, "Geheim", confidential=True)

    order_meeting(
        db_session,
        group,
        meeting,
        items={first.id: [a.id], second.id: [x.id]},
        can_confidential=False,
    )

    assert _titles(db_session, first) == ["A", "Geheim"]
    assert _titles(db_session, second) == ["X"]


def test_ordered_event_only_for_a_new_order_of_sections(db_session: Session, group: Group) -> None:
    """Moving items writes ``moved`` at the item, not ``ordered`` for the meeting."""
    meeting = make_committee_meeting(db_session, group)
    first = make_committee_section(db_session, group, meeting, "Vorstand")
    second = make_committee_section(db_session, group, meeting, "Finanzen")
    a = make_committee_item(db_session, group, first, "A")
    make_committee_item(db_session, group, second, "B")

    order_meeting(db_session, group, meeting, items={second.id: [a.id]}, can_confidential=True)
    order_meeting(db_session, group, meeting, sections=[first.id, second.id], can_confidential=True)
    db_session.commit()

    events = db_session.scalars(
        select(ObjectEvent).where(
            ObjectEvent.object_id == meeting.id, ObjectEvent.event == "ordered"
        )
    ).all()
    assert events == []
    order_meeting(db_session, group, meeting, sections=[second.id, first.id], can_confidential=True)
    ordered = db_session.scalars(
        select(ObjectEvent).where(
            ObjectEvent.object_id == meeting.id, ObjectEvent.event == "ordered"
        )
    ).one()
    assert "items" not in ordered.data


def test_order_leaves_the_version_of_unchanged_items(db_session: Session, group: Group) -> None:
    """Items that keep section and place keep their version."""
    meeting = make_committee_meeting(db_session, group)
    section = make_committee_section(db_session, group, meeting)
    a = make_committee_item(db_session, group, section, "A")
    b = make_committee_item(db_session, group, section, "B")
    c = make_committee_item(db_session, group, section, "C")

    order_meeting(
        db_session, group, meeting, items={section.id: [a.id, c.id, b.id]}, can_confidential=True
    )

    assert (a.version, b.version, c.version) == (0, 1, 1)


def test_previous_meeting_is_looked_up_not_trusted(db_session: Session, group: Group) -> None:
    """A meeting planned later between two others becomes the one before the later one."""
    first = make_committee_meeting(db_session, group, date(2027, 1, 10))
    third = make_committee_meeting(db_session, group, date(2027, 3, 10))
    middle = make_committee_meeting(db_session, group, date(2027, 2, 10))

    assert third.previous_meeting_id == first.id
    assert previous_meeting(db_session, third).id == middle.id


def test_update_moves_only_a_planned_meeting(db_session: Session, group: Group) -> None:
    """Changing the day of a running meeting is refused, other changes stay possible."""
    meeting = make_committee_meeting(db_session, group)
    meeting.status = MeetingStatus.RUNNING
    db_session.commit()
    values = MeetingValues(day=date(2027, 6, 1), title=meeting.title)

    with pytest.raises(CommitteeError):
        update_meeting(db_session, group, meeting, values)
    same_day = MeetingValues(day=meeting.day, title="Neuer Titel")
    assert update_meeting(db_session, group, meeting, same_day).title == "Neuer Titel"
