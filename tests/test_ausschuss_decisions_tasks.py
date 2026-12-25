# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for decisions and tasks of committee meetings (#592, #597).

Numbers per group and year given when the minutes are closed, replacing and revoking, several
assignees with "?" and seats, status and loaders, editing after closing, the lists, the decision
book and the own tasks. Groups, names and dates are invented.
"""

import threading
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker

from tests.factories import (
    add_member,
    make_committee_item,
    make_committee_meeting,
    make_committee_section,
    make_group,
    make_rubric,
    make_user,
)
from tests.race_helpers import wait_for_locks
from tutti.models import (
    CommitteeDecision,
    CommitteeMeeting,
    CommitteeTask,
    CommitteeTaskAssignee,
    CommitteeTaskStatus,
    DecisionResult,
    Group,
    MeetingStatus,
    ObjectEvent,
    Role,
    User,
)
from tutti.modules.ausschuss.common import CommitteeError, DecisionNumbered, MeetingLocked, Person
from tutti.modules.ausschuss.decisions import (
    DecisionValues,
    assign_numbers,
    create_decision,
    decision_number,
    decisions_csv,
    delete_decision,
    list_decisions,
    replace_decision,
    replaces_of,
    set_replaced,
    update_decision,
)
from tutti.modules.ausschuss.loading import decision_in_group, task_in_group
from tutti.modules.ausschuss.meetings import add_section, close_meeting
from tutti.modules.ausschuss.seats import SeatValues, create_seat
from tutti.modules.ausschuss.tasks import (
    AssigneeValues,
    TaskValues,
    create_task,
    delete_task,
    list_tasks,
    open_from_earlier,
    own_task,
    set_task_status,
    suggested_due,
    task_counts,
    tasks_of,
    update_own_task,
    update_task,
)


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel``.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel")


def close(db: Session, meeting: CommitteeMeeting) -> CommitteeMeeting:
    """Closes the minutes of a meeting the way the review step does.

    :param db: Database session.
    :param meeting: The meeting.
    :return: The closed meeting.
    """
    user = make_user(db, f"Schriftführer {meeting.id}")
    meeting.status = MeetingStatus.REVIEW
    db.flush()
    closed = close_meeting(db, meeting, user, require_signatures=False)
    db.commit()
    return closed


@pytest.fixture
def other_group(db_session: Session) -> Group:
    """Creates a second group ``nachbar``.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "nachbar")


def test_numbers_are_given_when_the_minutes_are_closed(
    db_session: Session, group: Group, other_group: Group
) -> None:
    """No number before closing; then per group and year of the meeting, in the order noted."""
    in_2026 = make_committee_meeting(db_session, group, date(2026, 12, 9))
    in_2027 = make_committee_meeting(db_session, group, date(2027, 1, 13))
    foreign = make_committee_meeting(db_session, other_group, date(2027, 1, 13))
    first = create_decision(db_session, group, in_2026, DecisionValues(text="Eins"))
    second = create_decision(db_session, group, in_2026, DecisionValues(text="Zwei"))
    new_year = create_decision(db_session, group, in_2027, DecisionValues(text="Drei"))
    other = create_decision(db_session, other_group, foreign, DecisionValues(text="Vier"))
    assert [d.number for d in (first, second)] == [None, None]
    assert decision_number(first) is None

    close(db_session, in_2026)
    close(db_session, in_2027)
    close(db_session, foreign)

    assert [decision_number(d) for d in (first, second, new_year, other)] == [
        "2026-001",
        "2026-002",
        "2027-001",
        "2027-001",
    ]
    events = db_session.scalars(
        select(ObjectEvent).where(
            ObjectEvent.object_id == first.id, ObjectEvent.event == "numbered"
        )
    ).all()
    assert [e.data["number"] for e in events] == ["2026-001"]


def test_numbers_stay_after_reopening_and_a_new_decision_takes_the_next(
    db_session: Session, group: Group
) -> None:
    """Reopening keeps the numbers; closing again numbers only what is new."""
    from tutti.modules.ausschuss.meetings import reopen_meeting

    meeting = make_committee_meeting(db_session, group, date(2026, 3, 11))
    first = create_decision(db_session, group, meeting, DecisionValues(text="Eins"))
    close(db_session, meeting)
    reopen_meeting(db_session, meeting, "Nachtrag")
    second = create_decision(db_session, group, meeting, DecisionValues(text="Zwei"))

    close(db_session, meeting)

    assert (decision_number(first), decision_number(second)) == ("2026-001", "2026-002")


def test_decision_keeps_votes_amount_and_condition(db_session: Session, group: Group) -> None:
    """Votes, amount in cents and condition are stored; an update keeps the number."""
    meeting = make_committee_meeting(db_session, group)
    decision = create_decision(
        db_session,
        group,
        meeting,
        DecisionValues(
            text="Trommel kaufen",
            votes_yes=7,
            votes_no=1,
            votes_abstain=0,
            amount=Decimal("349.9"),
            condition="Wenn der Zuschuss kommt",
        ),
    )
    update_decision(
        db_session,
        decision,
        DecisionValues(
            text="Trommel kaufen", result=DecisionResult.REJECTED, amount=Decimal("349.90")
        ),
    )

    assert (decision.result, decision.amount, decision.votes_yes) == (
        DecisionResult.REJECTED,
        Decimal("349.90"),
        None,
    )


@pytest.mark.parametrize(
    ("values", "field"),
    [
        (DecisionValues(text=" "), "text"),
        (DecisionValues(text="x", votes_no=-1), "votes_no"),
        (DecisionValues(text="x", amount=Decimal("1e12")), "amount"),
    ],
)
def test_invalid_decisions_are_refused(
    db_session: Session, group: Group, values: DecisionValues, field: str
) -> None:
    """Empty text, negative votes and too large amounts name their field."""
    meeting = make_committee_meeting(db_session, group)

    with pytest.raises(CommitteeError) as raised:
        create_decision(db_session, group, meeting, values)

    assert raised.value.field == field


def test_decision_item_must_belong_to_the_meeting(db_session: Session, group: Group) -> None:
    """An item of another meeting is refused."""
    meeting = make_committee_meeting(db_session, group)
    other = make_committee_meeting(db_session, group, date(2027, 6, 9))
    item = make_committee_item(db_session, group, make_committee_section(db_session, group, other))

    with pytest.raises(CommitteeError) as raised:
        create_decision(db_session, group, meeting, DecisionValues(text="x", item_id=item.id))

    assert raised.value.field == "item"


def test_a_decision_can_be_replaced_by_a_later_one(db_session: Session, group: Group) -> None:
    """The earlier one stays readable with a link; a decision cannot replace itself."""
    old_meeting = make_committee_meeting(db_session, group, date(2027, 3, 10))
    new_meeting = make_committee_meeting(db_session, group, date(2027, 5, 12))
    old = create_decision(db_session, group, old_meeting, DecisionValues(text="Gage 300"))
    new = create_decision(db_session, group, new_meeting, DecisionValues(text="Gage 350"))

    replace_decision(db_session, old, new)

    assert old.replaced_by_id == new.id
    with pytest.raises(CommitteeError):
        replace_decision(db_session, new, new)
    replace_decision(db_session, old, None)
    assert old.replaced_by_id is None


def test_replacing_points_both_ways_and_refuses_circles(db_session: Session, group: Group) -> None:
    """The new decision lists what it replaces; a circle is refused."""
    old_meeting = make_committee_meeting(db_session, group, date(2027, 3, 10))
    new_meeting = make_committee_meeting(db_session, group, date(2027, 5, 12))
    old = create_decision(db_session, group, old_meeting, DecisionValues(text="Gage 300"))
    other = create_decision(db_session, group, old_meeting, DecisionValues(text="Probe Dienstag"))
    new = create_decision(db_session, group, new_meeting, DecisionValues(text="Gage 350"))

    set_replaced(db_session, new, [old, other], can_confidential=True)

    assert old.replaced_by_id == new.id
    assert replaces_of(db_session, [new])[new.id] == [old, other]
    with pytest.raises(CommitteeError):
        replace_decision(db_session, new, old)
    set_replaced(db_session, new, [other], can_confidential=True)
    assert old.replaced_by_id is None
    assert other.replaced_by_id == new.id


def test_set_replaced_leaves_links_the_caller_could_not_choose(
    db_session: Session, group: Group
) -> None:
    """Hidden (confidential) and not offered decisions stay replaced; offered ones are released."""
    old_meeting = make_committee_meeting(db_session, group, date(2026, 3, 10))
    new_meeting = make_committee_meeting(db_session, group, date(2026, 6, 10))
    section = make_committee_section(db_session, group, old_meeting)
    secret_item = make_committee_item(db_session, group, section, "Personal", confidential=True)
    secret = create_decision(
        db_session, group, old_meeting, DecisionValues(text="Gage", item_id=secret_item.id)
    )
    offered = create_decision(db_session, group, old_meeting, DecisionValues(text="Probe"))
    not_offered = create_decision(db_session, group, old_meeting, DecisionValues(text="Alt"))
    new = create_decision(db_session, group, new_meeting, DecisionValues(text="Neu"))
    set_replaced(db_session, new, [secret, offered, not_offered], can_confidential=True)

    set_replaced(db_session, new, [], can_confidential=False, selectable={offered.id})

    assert (secret.replaced_by_id, not_offered.replaced_by_id) == (new.id, new.id)
    assert offered.replaced_by_id is None
    set_replaced(db_session, new, [], can_confidential=True)
    assert replaces_of(db_session, [new]) == {}


def test_a_numbered_decision_cannot_be_deleted(db_session: Session, group: Group) -> None:
    """Once numbered, a decision stays; an unnumbered one can go and the number is not reused."""
    meeting = make_committee_meeting(db_session, group, date(2026, 3, 10))
    first = create_decision(db_session, group, meeting, DecisionValues(text="Eins"))
    assign_numbers(db_session, meeting)

    with pytest.raises(DecisionNumbered):
        delete_decision(db_session, first)
    second = create_decision(db_session, group, meeting, DecisionValues(text="Zwei"))
    delete_decision(db_session, second)
    third = create_decision(db_session, group, meeting, DecisionValues(text="Drei"))
    assign_numbers(db_session, meeting)

    assert (first.number, third.number) == (1, 2)


def test_decision_book_filters_and_leaves_out_confidential(
    db_session: Session, group: Group
) -> None:
    """Text, year, rubric, amount and numbered; confidential items only with the right."""
    meeting = make_committee_meeting(db_session, group, date(2026, 6, 10))
    later = make_committee_meeting(db_session, group, date(2027, 2, 10))
    finance = make_committee_section(db_session, group, meeting, "Finanzen")
    rubric = make_rubric(db_session, group, "Vorstand")
    board = add_section(db_session, group, later, rubric_id=rubric.id)
    db_session.commit()
    open_item = make_committee_item(db_session, group, finance, "Kasse")
    secret = make_committee_item(db_session, group, finance, "Personal", confidential=True)
    board_item = make_committee_item(db_session, group, board, "Lokal")
    create_decision(
        db_session,
        group,
        meeting,
        DecisionValues(text="Trommel 100% neu", amount=Decimal("350"), item_id=open_item.id),
    )
    create_decision(
        db_session,
        group,
        meeting,
        DecisionValues(text="Gehalt erhöhen", amount=Decimal("90"), item_id=secret.id),
    )
    create_decision(
        db_session, group, later, DecisionValues(text="Lokal mieten", item_id=board_item.id)
    )
    close(db_session, meeting)

    def texts(can: bool, **filters: Any) -> list[str]:
        """Searches the book and returns the texts."""
        return [r.decision.text for r in list_decisions(db_session, group, can, **filters)]

    assert texts(True, numbered_only=True) == ["Gehalt erhöhen", "Trommel 100% neu"]
    assert sorted(texts(True, year=2026)) == ["Gehalt erhöhen", "Trommel 100% neu"]
    assert texts(False, year=2026) == ["Trommel 100% neu"]
    assert texts(False) == ["Lokal mieten", "Trommel 100% neu"]
    assert texts(False, numbered_only=True) == ["Trommel 100% neu"]
    assert texts(True, query="100%") == ["Trommel 100% neu"]
    assert texts(True, query="TROMMEL") == ["Trommel 100% neu"]
    assert texts(True, query="%") == ["Trommel 100% neu"]
    assert texts(True, amount_min=Decimal("100")) == ["Trommel 100% neu"]
    assert texts(True, amount_max=Decimal("100")) == ["Gehalt erhöhen"]
    rows = list_decisions(db_session, group, True, year=2027)
    assert rows[0].rubric_name == "Vorstand"
    assert texts(True, rubric_id=rows[0].rubric_id) == ["Lokal mieten"]


def test_decision_csv_has_numbers_and_no_confidential_rows(
    db_session: Session, group: Group
) -> None:
    """The CSV holds exactly the visible rows, amounts German, and neutralises formulas."""
    meeting = make_committee_meeting(db_session, group, date(2026, 6, 10))
    section = make_committee_section(db_session, group, meeting, "Finanzen")
    secret = make_committee_item(db_session, group, section, "Personal", confidential=True)
    create_decision(
        db_session, group, meeting, DecisionValues(text="=1+1", amount=Decimal("1234.5"))
    )
    create_decision(db_session, group, meeting, DecisionValues(text="Gehalt", item_id=secret.id))
    close(db_session, meeting)

    rows = list_decisions(db_session, group, False, numbered_only=True)
    content = decisions_csv(rows, db_session, False).decode("utf-8-sig")

    assert "Gehalt" not in content
    assert "2026-001;10.06.2026" in content
    assert "1234,50" in content
    assert "'=1+1" in content


def test_numbered_decisions_of_two_meetings_closed_at_once_are_consecutive(
    migrated_engine: Engine,
) -> None:
    """The second closing waits for the first one and then numbers after it.

    Uses real commits on two connections, so it cleans up after itself.
    """
    factory = sessionmaker(bind=migrated_engine, expire_on_commit=False)
    with factory() as setup:
        group = make_group(setup, "gleichzeitig")
        user = make_user(setup, "Schriftführer")
        ids = []
        for day in (date(2027, 3, 10), date(2027, 4, 14)):
            meeting = make_committee_meeting(setup, group, day)
            create_decision(setup, group, meeting, DecisionValues(text="Eins"))
            create_decision(setup, group, meeting, DecisionValues(text="Zwei"))
            meeting.status = MeetingStatus.REVIEW
            ids.append(meeting.id)
        setup.commit()
        group_id, user_id = group.id, user.id
    outcome: dict[str, Any] = {}

    def second_closing() -> None:
        """Closes the second meeting in a session of its own."""
        try:
            with factory() as second:
                close_meeting(
                    second,
                    second.get(CommitteeMeeting, ids[1]),
                    second.get(User, user_id),
                    require_signatures=False,
                )
                second.commit()
        except Exception as error:  # noqa: BLE001  (handed to the test thread)
            outcome["error"] = error

    try:
        with factory() as first:
            close_meeting(
                first,
                first.get(CommitteeMeeting, ids[0]),
                first.get(User, user_id),
                require_signatures=False,
            )
            thread = threading.Thread(target=second_closing)
            thread.start()
            wait_for_locks(factory, thread)  # waits for the lock of the first session
            first.commit()
        thread.join(timeout=15)
        assert not thread.is_alive()
        assert "error" not in outcome, outcome.get("error")
        with factory() as check:
            numbers = sorted(
                (d.year, d.number)
                for d in check.scalars(
                    select(CommitteeDecision).where(CommitteeDecision.group_id == group_id)
                )
            )
        assert numbers == [(2027, 1), (2027, 2), (2027, 3), (2027, 4)]
    finally:
        with factory() as cleanup:
            cleanup.delete(cleanup.get(Group, group_id))
            cleanup.delete(cleanup.get(User, user_id))
            cleanup.commit()


def test_task_with_several_assignees_and_a_tentative_one(db_session: Session, group: Group) -> None:
    """Members and free-text names together, ``tentative`` per person, each person once."""
    anna = add_member(db_session, group, make_user(db_session, "Anna Beispiel"), Role.MEMBER)
    meeting = make_committee_meeting(db_session, group)

    task = create_task(
        db_session,
        group,
        meeting,
        TaskValues(
            title="Instrumente prüfen",
            due_on=date(2027, 6, 1),
            assignees=(
                AssigneeValues(Person(membership_id=anna.id)),
                AssigneeValues(Person(name="Ben"), tentative=True),
                AssigneeValues(Person(name="ben")),
            ),
        ),
    )

    rows = db_session.scalars(
        select(CommitteeTaskAssignee).where(CommitteeTaskAssignee.task_id == task.id)
    ).all()
    assert sorted((r.membership_id is not None, r.name, r.tentative) for r in rows) == [
        (False, "Ben", True),
        (True, None, False),
    ]
    created = db_session.scalars(
        select(ObjectEvent).where(ObjectEvent.object_id == task.id, ObjectEvent.event == "created")
    ).one()
    assert sorted(created.data["assignees"]) == ["Anna Beispiel", "Ben?"]


def test_update_replaces_the_people_and_records_the_change(
    db_session: Session, group: Group
) -> None:
    """People removed are gone, kept ones update their mark, the event shows before and after."""
    meeting = make_committee_meeting(db_session, group)
    task = create_task(
        db_session,
        group,
        meeting,
        TaskValues(
            title="Angebot",
            assignees=(
                AssigneeValues(Person(name="Ben"), tentative=True),
                AssigneeValues(Person(name="Cora")),
            ),
        ),
    )

    update_task(
        db_session,
        group,
        task,
        TaskValues(
            title="Angebot",
            assignees=(AssigneeValues(Person(name="Ben")), AssigneeValues(Person(name="Dora"))),
        ),
    )

    names = db_session.scalars(
        select(CommitteeTaskAssignee.name).where(CommitteeTaskAssignee.task_id == task.id)
    ).all()
    assert sorted(names) == ["Ben", "Dora"]
    event = db_session.scalars(
        select(ObjectEvent).where(ObjectEvent.object_id == task.id, ObjectEvent.event == "assigned")
    ).one()
    assert sorted(event.data["assignees"][0]) == ["Ben?", "Cora"]
    assert sorted(event.data["assignees"][1]) == ["Ben", "Dora"]


def test_assignee_must_be_a_member_of_the_group(
    db_session: Session, group: Group, other_group: Group
) -> None:
    """A member of another group cannot be responsible."""
    stranger = add_member(db_session, other_group, make_user(db_session, "Fremd"), Role.MEMBER)
    meeting = make_committee_meeting(db_session, group)

    with pytest.raises(CommitteeError) as raised:
        create_task(
            db_session,
            group,
            meeting,
            TaskValues(title="x", assignees=(AssigneeValues(Person(membership_id=stranger.id)),)),
        )

    assert raised.value.field == "assignees.0.membership_id"


def test_task_status_and_deleting(db_session: Session, group: Group) -> None:
    """Status changes are recorded; deleting removes task and people."""
    user = make_user(db_session, "Anna Beispiel")
    meeting = make_committee_meeting(db_session, group)
    task = create_task(
        db_session,
        group,
        meeting,
        TaskValues(title="Angebot", assignees=(AssigneeValues(Person(name="Ben")),)),
    )

    set_task_status(db_session, task, CommitteeTaskStatus.IN_PROGRESS, user)
    set_task_status(db_session, task, CommitteeTaskStatus.DONE, user)
    events = db_session.scalars(
        select(ObjectEvent)
        .where(ObjectEvent.object_id == task.id, ObjectEvent.event == "status")
        .order_by(ObjectEvent.occurred_at, ObjectEvent.id)
    ).all()
    assert [e.data["status"] for e in events] == [["open", "in_progress"], ["in_progress", "done"]]

    delete_task(db_session, task)
    db_session.flush()
    assert db_session.scalars(select(CommitteeTask)).all() == []
    assert db_session.scalars(select(CommitteeTaskAssignee)).all() == []


def test_loaders_check_group_and_confidential_item(
    db_session: Session, group: Group, other_group: Group
) -> None:
    """Decisions and tasks of another group or of a confidential item are not loadable."""
    meeting = make_committee_meeting(db_session, group)
    item = make_committee_item(
        db_session, group, make_committee_section(db_session, group, meeting), confidential=True
    )
    decision = create_decision(
        db_session, group, meeting, DecisionValues(text="Geheim", item_id=item.id)
    )
    task = create_task(db_session, group, meeting, TaskValues(title="Geheim", item_id=item.id))
    plain = create_decision(db_session, group, meeting, DecisionValues(text="Offen"))

    assert decision_in_group(db_session, group, decision.id, can_confidential=True) is decision
    assert task_in_group(db_session, group, task.id, can_confidential=True) is task
    assert decision_in_group(db_session, group, plain.id, can_confidential=False) is plain
    for load, ident in ((decision_in_group, decision.id), (task_in_group, task.id)):
        with pytest.raises(LookupError):
            load(db_session, other_group, ident, can_confidential=True)
        with pytest.raises(LookupError):
            load(db_session, group, ident, can_confidential=False)


def test_decisions_and_tasks_refuse_a_meeting_of_another_group(
    db_session: Session, group: Group, other_group: Group
) -> None:
    """The meeting must belong to the group the call is made for."""
    foreign = make_committee_meeting(db_session, other_group)

    with pytest.raises(LookupError):
        create_decision(db_session, group, foreign, DecisionValues(text="Fremd"))
    with pytest.raises(LookupError):
        create_task(db_session, group, foreign, TaskValues(title="Fremd"))

    assert db_session.scalars(select(CommitteeDecision)).all() == []
    assert db_session.scalars(select(CommitteeTask)).all() == []


def test_a_task_after_closing_changes_status_due_people_and_note_but_not_the_title(
    db_session: Session, group: Group
) -> None:
    """Closed minutes lock the title, the item, creating and deleting; the rest stays open."""
    user = make_user(db_session, "Anna Beispiel")
    meeting = make_committee_meeting(db_session, group)
    task = create_task(
        db_session,
        group,
        meeting,
        TaskValues(title="Angebot", assignees=(AssigneeValues(Person(name="Ben")),)),
    )
    close(db_session, meeting)

    update_task(
        db_session,
        group,
        task,
        TaskValues(
            title="Angebot",
            note="Zwei Angebote einholen",
            due_on=date(2027, 7, 1),
            assignees=(AssigneeValues(Person(name="Cora")),),
        ),
    )
    set_task_status(db_session, task, CommitteeTaskStatus.DONE, user)

    assert (task.note, task.due_on, task.status) == (
        "Zwei Angebote einholen",
        date(2027, 7, 1),
        CommitteeTaskStatus.DONE,
    )
    with pytest.raises(CommitteeError) as raised:
        update_task(db_session, group, task, TaskValues(title="Neuer Titel"))
    assert raised.value.field == "title"
    with pytest.raises(MeetingLocked):
        delete_task(db_session, task)
    with pytest.raises(MeetingLocked):
        create_task(db_session, group, meeting, TaskValues(title="Neu"))
    # The snapshot keeps the state on closing
    entry = next(t for t in meeting.snapshot["tasks"] if t["id"] == str(task.id))
    assert (entry["status"], entry["due_on"], entry["assignees"][0]["name"]) == (
        "open",
        None,
        "Ben",
    )


def test_a_seat_is_a_person_and_the_task_follows_whoever_holds_it(
    db_session: Session, group: Group
) -> None:
    """A task of a seat shows the function and belongs to the member holding it today."""
    anna = add_member(db_session, group, make_user(db_session, "Anna Beispiel"), Role.MEMBER)
    ben = add_member(db_session, group, make_user(db_session, "Ben Muster"), Role.MEMBER)
    seat = create_seat(
        db_session,
        group,
        SeatValues(Person(membership_id=anna.id), function="Kassier", active_to=date(2000, 1, 1)),
    )
    held = create_seat(
        db_session, group, SeatValues(Person(membership_id=ben.id), function="Schriftführer")
    )
    meeting = make_committee_meeting(db_session, group)
    task = create_task(
        db_session,
        group,
        meeting,
        TaskValues(
            title="Kasse prüfen",
            assignees=(AssigneeValues(seat_id=seat.id), AssigneeValues(seat_id=held.id)),
        ),
    )
    db_session.commit()

    assert [t.title for t in tasks_of(db_session, ben)] == ["Kasse prüfen"]
    assert tasks_of(db_session, anna) == []
    assert list_tasks(db_session, group, True, membership_id=ben.id) == [task]
    assert list_tasks(db_session, group, True, membership_id=anna.id) == []
    created = db_session.scalars(
        select(ObjectEvent).where(ObjectEvent.object_id == task.id, ObjectEvent.event == "created")
    ).one()
    assert sorted(created.data["assignees"]) == [
        "Kassier (Anna Beispiel)",
        "Schriftführer (Ben Muster)",
    ]


def test_a_seat_of_another_group_is_refused(
    db_session: Session, group: Group, other_group: Group
) -> None:
    """Only seats of the line-up of the group count."""
    seat = create_seat(db_session, other_group, SeatValues(Person(name="Fremd")))
    meeting = make_committee_meeting(db_session, group)

    with pytest.raises(CommitteeError) as raised:
        create_task(
            db_session,
            group,
            meeting,
            TaskValues(title="x", assignees=(AssigneeValues(seat_id=seat.id),)),
        )

    assert raised.value.field == "assignees.0.seat_id"


def test_lists_filter_by_status_overdue_person_and_meeting(
    db_session: Session, group: Group
) -> None:
    """Open, overdue, by person and by meeting; counts follow the same rules."""
    user = make_user(db_session, "Anna Beispiel")
    anna = add_member(db_session, group, user, Role.MEMBER)
    first = make_committee_meeting(db_session, group, date(2020, 1, 8))
    second = make_committee_meeting(db_session, group, date(2020, 2, 12))
    late = create_task(
        db_session,
        group,
        first,
        TaskValues(
            title="Überfällig",
            due_on=date(2020, 1, 20),
            assignees=(AssigneeValues(Person(membership_id=anna.id)),),
        ),
    )
    future = create_task(
        db_session,
        group,
        second,
        TaskValues(
            title="Später",
            due_on=date(2099, 1, 1),
            assignees=(AssigneeValues(Person(name="Ben")),),
        ),
    )
    done = create_task(db_session, group, second, TaskValues(title="Fertig"))
    set_task_status(db_session, done, CommitteeTaskStatus.DONE, user)

    def titles(**filters: Any) -> list[str]:
        """Lists the titles found."""
        return [t.title for t in list_tasks(db_session, group, True, **filters)]

    assert titles() == ["Überfällig", "Später", "Fertig"]
    assert titles(statuses=(CommitteeTaskStatus.DONE,)) == ["Fertig"]
    assert titles(overdue=True) == ["Überfällig"]
    assert titles(membership_id=anna.id) == ["Überfällig"]
    assert titles(name="ben") == ["Später"]
    assert titles(meeting_id=second.id) == ["Später", "Fertig"]
    counts = task_counts(db_session, group, True)
    assert (counts.open, counts.overdue) == (2, 1)
    assert [t.id for t in open_from_earlier(db_session, second, True)] == [late.id]
    assert future.id not in [t.id for t in open_from_earlier(db_session, first, True)]


def test_confidential_tasks_are_missing_in_lists_and_counts(
    db_session: Session, group: Group
) -> None:
    """Without the right a confidential task is in no list, count or earlier-open list."""
    earlier = make_committee_meeting(db_session, group, date(2020, 1, 8))
    later = make_committee_meeting(db_session, group, date(2020, 2, 12))
    item = make_committee_item(
        db_session,
        group,
        make_committee_section(db_session, group, earlier),
        confidential=True,
    )
    create_task(db_session, group, earlier, TaskValues(title="Geheim", item_id=item.id))
    create_task(db_session, group, earlier, TaskValues(title="Offen"))

    assert [t.title for t in list_tasks(db_session, group, False)] == ["Offen"]
    assert [t.title for t in open_from_earlier(db_session, later, False)] == ["Offen"]
    assert task_counts(db_session, group, False).open == 1
    assert task_counts(db_session, group, True).open == 2


def test_own_confidential_task_stays_visible_without_the_text_of_the_item(
    db_session: Session, group: Group
) -> None:
    """The person responsible sees title, due day, day of the meeting, status and note only."""
    user = make_user(db_session, "Anna Beispiel")
    anna = add_member(db_session, group, user, Role.MEMBER)
    meeting = make_committee_meeting(db_session, group, date(2020, 1, 8))
    item = make_committee_item(
        db_session, group, make_committee_section(db_session, group, meeting), confidential=True
    )
    task = create_task(
        db_session,
        group,
        meeting,
        TaskValues(
            title="Vertrag unterschreiben",
            note="bis Freitag",
            due_on=date(2020, 1, 10),
            item_id=item.id,
            assignees=(AssigneeValues(Person(membership_id=anna.id)),),
        ),
    )

    own = tasks_of(db_session, anna)
    update_own_task(
        db_session,
        anna,
        task.id,
        user,
        status=CommitteeTaskStatus.DONE,
        note="erledigt",
        note_given=True,
    )

    assert [(t.title, t.due_on, t.meeting_day, t.note, t.overdue) for t in own] == [
        ("Vertrag unterschreiben", date(2020, 1, 10), date(2020, 1, 8), "bis Freitag", True)
    ]
    assert not hasattr(own[0], "item_id")
    assert (task.status, task.note) == (CommitteeTaskStatus.DONE, "erledigt")
    assert tasks_of(db_session, anna) == []
    assert [t.title for t in tasks_of(db_session, anna, include_closed=True)] == [
        "Vertrag unterschreiben"
    ]


def test_own_task_loader_refuses_other_people_and_groups(
    db_session: Session, group: Group, other_group: Group
) -> None:
    """A task that is not the member's is not found, also from another group."""
    anna = add_member(db_session, group, make_user(db_session, "Anna"), Role.MEMBER)
    ben = add_member(db_session, group, make_user(db_session, "Ben"), Role.MEMBER)
    stranger = add_member(db_session, other_group, make_user(db_session, "Cora"), Role.MEMBER)
    task = create_task(
        db_session,
        group,
        make_committee_meeting(db_session, group),
        TaskValues(title="x", assignees=(AssigneeValues(Person(membership_id=anna.id)),)),
    )

    assert own_task(db_session, anna, task.id) is task
    for member in (ben, stranger):
        with pytest.raises(LookupError):
            own_task(db_session, member, task.id)


def test_without_a_due_day_the_next_meeting_is_suggested(db_session: Session, group: Group) -> None:
    """The day of the next meeting that is not cancelled; nothing stored."""
    first = make_committee_meeting(db_session, group, date(2027, 1, 13))
    make_committee_meeting(db_session, group, date(2027, 3, 10))
    make_committee_meeting(db_session, group, date(2027, 2, 10))

    task = create_task(db_session, group, first, TaskValues(title="Ohne Frist"))

    assert suggested_due(db_session, first) == date(2027, 2, 10)
    assert task.due_on is None
