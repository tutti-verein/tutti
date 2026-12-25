# SPDX-License-Identifier: AGPL-3.0-or-later
"""Rules for the tasks of a meeting (#592, #597).

A task has several people responsible, each a member of the group, a seat of the line-up or a
free-text name, with the mark ``tentative`` ("Max?" in the minutes). Creating and deleting a task
belong to the minutes and stop when the meeting is closed. Tasks live on after the meeting
(decision of 12.12.2026): then ``update_task`` still changes status, due day, people and note,
but not the title or the item, and ``set_task_status`` ticks a task off. The snapshot of the
minutes keeps the state the tasks had on closing. A task done sets ``completed_at`` and
``completed_by_id``, reopening it clears both. Without a due day ``suggested_due`` names the day of
the next meeting as a suggestion; it is never stored. A task of a confidential item is
confidential with it: every list, count and the loader of this module build on
``visibility.task_query``, except ``tasks_of`` which gives a person their own tasks, the
confidential ones too, with nothing of the item (decision of 12.12.2026).
"""

import uuid
from bisect import bisect_right
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time

from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from tutti.change_seq import lock_groups
from tutti.clock import today
from tutti.date_limits import check_days
from tutti.error_codes import coded
from tutti.history.service import record_event
from tutti.i18n import _, _l
from tutti.input_limits import check_count
from tutti.models import (
    CommitteeItem,
    CommitteeMeeting,
    CommitteeSeat,
    CommitteeSection,
    CommitteeTask,
    CommitteeTaskAssignee,
    CommitteeTaskStatus,
    Group,
    MeetingStatus,
    Membership,
    User,
)
from tutti.models.base import utc_now
from tutti.modules.ausschuss.common import (
    LOCKED_STATUSES,
    MAX_TEXT,
    CommitteeError,
    Person,
    assignee_label,
    changes_of,
    deleted_flag,
    lock_and_reread,
    lock_meeting,
    on_confidential_item,
    required_text,
    resolve_person,
    text_or_none,
    values_of,
    writable_meeting,
)
from tutti.modules.ausschuss.history import TASK_FIELDS, TASK_KIND
from tutti.modules.ausschuss.responsibles import MAX_RESPONSIBLES
from tutti.modules.ausschuss.visibility import item_visible, not_open_import, task_query

# Statuses of a task somebody still has to look after
ACTIVE_STATUSES = (CommitteeTaskStatus.OPEN, CommitteeTaskStatus.IN_PROGRESS)

# Statuses a member sets on their own task; dropping is for the committee
OWN_STATUSES = (
    CommitteeTaskStatus.OPEN,
    CommitteeTaskStatus.IN_PROGRESS,
    CommitteeTaskStatus.DONE,
)

TASK_STATUS_LABELS = {
    CommitteeTaskStatus.OPEN: _l("Offen"),
    CommitteeTaskStatus.IN_PROGRESS: _l("In Arbeit"),
    CommitteeTaskStatus.DONE: _l("Erledigt"),
    CommitteeTaskStatus.DROPPED: _l("Entfällt"),
}


@dataclass(frozen=True)
class AssigneeValues:
    """A person responsible for a task as entered.

    :param person: A member of the group or a free-text name; empty when ``seat_id`` is set.
    :param tentative: Whether it is not settled yet ("?" behind the name).
    :param seat_id: A seat of the line-up instead of a person: the task belongs to whoever holds
        the seat on the day looked at.
    """

    person: Person = field(default_factory=Person)
    tentative: bool = False
    seat_id: uuid.UUID | None = None


@dataclass(frozen=True)
class TaskValues:
    """What is entered for a task.

    :param title: Short title.
    :param note: Markdown text.
    :param due_on: Day it is due, if any.
    :param item_id: Agenda item of the same meeting it came out of, or none.
    :param assignees: People responsible; at least none is fine, the minutes often leave it open.
    """

    title: str
    note: str | None = None
    due_on: date | None = None
    item_id: uuid.UUID | None = None
    assignees: tuple[AssigneeValues, ...] = field(default_factory=tuple)


def _assignee_labels(db: Session, task: CommitteeTask) -> list[str]:
    """Lists the people responsible for a task as the minutes show them.

    :param db: Database session.
    :param task: The task.
    :return: Names, ``?`` appended for tentative ones, in the order they were added.
    """
    rows = db.scalars(
        select(CommitteeTaskAssignee)
        .where(CommitteeTaskAssignee.task_id == task.id)
        .order_by(CommitteeTaskAssignee.created_at, CommitteeTaskAssignee.id)
    )
    return [f"{assignee_label(db, row) or ''}{'?' if row.tentative else ''}" for row in rows]


def _set_assignees(
    db: Session, group: Group, task: CommitteeTask, assignees: tuple[AssigneeValues, ...]
) -> bool:
    """Makes the people responsible for a task match the entered ones.

    :param db: Database session.
    :param group: Group of the task.
    :param task: The task.
    :param assignees: Entered people; a person named twice counts once, the first mark wins.
    :return: Whether anything changed.
    :raises CommitteeError: when a person is empty or not a member of the group, or a seat is
        not one of the group, or there are too many people.
    """
    wanted: dict[tuple[str, str], tuple[uuid.UUID | None, str | None, uuid.UUID | None, bool]] = {}
    for place, entry in enumerate(assignees):
        row_name = f"assignees.{place}."
        if entry.seat_id is not None:
            seat = db.get(CommitteeSeat, entry.seat_id)
            if seat is None or seat.group_id != group.id:
                raise CommitteeError(
                    _("Dieser Platz gehört nicht zur Besetzung."), f"{row_name}seat_id"
                )
            wanted.setdefault(("seat", str(seat.id)), (None, None, seat.id, entry.tentative))
            continue
        membership_id, name = resolve_person(db, group, entry.person, row_name)
        if membership_id is None and name is None:
            raise CommitteeError(_("Die Person fehlt."), f"{row_name}membership_id")
        key = (
            ("member", str(membership_id))
            if membership_id is not None
            else ("name", (name or "").lower())
        )
        wanted.setdefault(key, (membership_id, name, None, entry.tentative))
    changed = False
    rows = list(
        db.scalars(select(CommitteeTaskAssignee).where(CommitteeTaskAssignee.task_id == task.id))
    )
    check_count("assignees", len(wanted), MAX_RESPONSIBLES, stored=len(rows), refuse=CommitteeError)
    for row in rows:
        if row.seat_id is not None:
            key = ("seat", str(row.seat_id))
        elif row.membership_id is not None:
            key = ("member", str(row.membership_id))
        else:
            key = ("name", (row.name or "").lower())
        if key not in wanted:
            db.delete(row)
            changed = True
            continue
        tentative = wanted.pop(key)[3]
        if row.tentative != tentative:
            row.tentative = tentative
            changed = True
    for membership_id, name, seat_id, tentative in wanted.values():
        db.add(
            CommitteeTaskAssignee(
                id=uuid.uuid4(),
                group_id=group.id,
                task_id=task.id,
                membership_id=membership_id,
                name=name,
                seat_id=seat_id,
                tentative=tentative,
            )
        )
        changed = True
    db.flush()
    return changed


def values_from_task(db: Session, task: CommitteeTask) -> TaskValues:
    """Reads the values of a task as a form or a patch starts from them.

    :param db: Database session.
    :param task: The task.
    :return: The title, note, due day, item and people as stored.
    """
    rows = db.scalars(
        select(CommitteeTaskAssignee)
        .where(CommitteeTaskAssignee.task_id == task.id)
        .order_by(CommitteeTaskAssignee.created_at, CommitteeTaskAssignee.id)
    )
    return TaskValues(
        title=task.title,
        note=task.note,
        due_on=task.due_on,
        item_id=task.item_id,
        assignees=tuple(
            AssigneeValues(
                Person(membership_id=row.membership_id, name=row.name),
                tentative=row.tentative,
                seat_id=row.seat_id,
            )
            for row in rows
        ),
    )


def _item_of_meeting(
    db: Session, meeting: CommitteeMeeting, item_id: uuid.UUID | None
) -> uuid.UUID | None:
    """Checks that an item belongs to the meeting.

    :param db: Database session.
    :param meeting: The meeting of the task.
    :param item_id: Entered item, or none.
    :return: The item id.
    :raises CommitteeError: when the item is not on the agenda of this meeting.
    """
    if item_id is None:
        return None
    found = db.scalar(
        select(CommitteeItem.id)
        .join(CommitteeSection, CommitteeSection.id == CommitteeItem.section_id)
        .where(CommitteeItem.id == item_id, CommitteeSection.meeting_id == meeting.id)
    )
    if found is None:
        raise CommitteeError(_("Der Punkt gehört nicht zu dieser Sitzung."), "item")
    return found


def _apply_task(
    db: Session, meeting: CommitteeMeeting, task: CommitteeTask, values: TaskValues
) -> None:
    """Checks the values of a task and writes them into it.

    :param db: Database session.
    :param meeting: The meeting.
    :param task: The task to fill.
    :param values: Entered values.
    :raises CommitteeError: when a value breaks a rule.
    """
    check_days(CommitteeError, task, due_on=values.due_on)
    task.title = required_text(values.title, "title", _("Der Titel"))
    task.note = text_or_none(values.note, "note", _("Die Notiz"), MAX_TEXT)
    task.due_on = values.due_on
    task.item_id = _item_of_meeting(db, meeting, values.item_id)


def settled_at(meeting: CommitteeMeeting) -> datetime:
    """Names the moment a task of taken-over minutes counts as done: noon (UTC) of the day (#603).

    So "Kürzlich erledigt" and the history do not show an old task as finished today.

    :param meeting: The taken-over meeting.
    :return: The day of the meeting at 12:00 UTC.
    """
    return datetime.combine(meeting.day, time(12), tzinfo=UTC)


def appointments_item_id(db: Session, meeting: CommitteeMeeting) -> uuid.UUID | None:
    """Finds the item that a task made out of an appointment hangs at.

    That is the first item that is not confidential in the first section with the building block
    of appointments (#597).

    :param db: Database session.
    :param meeting: The meeting.
    :return: The id of the item, ``None`` when no section with the block has one.
    """
    from tutti.modules.ausschuss.snapshot import BLOCK_APPOINTMENTS

    return db.scalar(
        select(CommitteeItem.id)
        .join(CommitteeSection, CommitteeSection.id == CommitteeItem.section_id)
        .where(
            CommitteeSection.meeting_id == meeting.id,
            CommitteeSection.blocks.contains([BLOCK_APPOINTMENTS]),
            CommitteeItem.confidential.is_(False),
        )
        .order_by(CommitteeSection.position, CommitteeItem.position, CommitteeItem.id)
        .limit(1)
    )


def create_task(
    db: Session,
    group: Group,
    meeting: CommitteeMeeting,
    values: TaskValues,
    user: User | None = None,
) -> CommitteeTask:
    """Creates a task out of a meeting.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param meeting: The meeting, loaded with ``loading.meeting_in_group``.
    :param values: Entered values.
    :param user: The acting user, recorded as who finished a task of taken-over minutes.
    :return: The new task, status ``open`` (``done`` in taken-over minutes, #603), flushed.
    :raises MeetingLocked: when the minutes are closed.
    :raises CommitteeError: when a value breaks a rule.
    :raises LookupError: when the meeting belongs to another group.
    """
    if meeting.group_id != group.id:
        raise LookupError(meeting.id)
    meeting = writable_meeting(db, meeting.id)
    task = CommitteeTask(
        id=uuid.uuid4(), group_id=group.id, meeting_id=meeting.id, status=CommitteeTaskStatus.OPEN
    )
    _apply_task(db, meeting, task, values)
    if meeting.imported:
        # Settled long ago: a task of taken-over minutes is never open (#603)
        task.status = CommitteeTaskStatus.DONE
        task.completed_at = settled_at(meeting)
        task.completed_by_id = user.id if user is not None else None
    db.add(task)
    db.flush()
    _set_assignees(db, group, task, values.assignees)
    record_event(
        db,
        group_id=group.id,
        kind=TASK_KIND,
        object_id=task.id,
        event="created",
        data={
            **values_of(task, TASK_FIELDS),
            "assignees": _assignee_labels(db, task),
            "meeting": str(meeting.id),
        },
    )
    return task


def update_task(
    db: Session, group: Group, task: CommitteeTask, values: TaskValues
) -> CommitteeTask:
    """Changes a task and its people, recording what changed; the status has its own function.

    After the minutes are closed (``signing``, ``final``) the due day, the note and the people
    still change, the title and the item do not.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param task: The task, loaded with ``loading.task_in_group``.
    :param values: Entered values.
    :return: The task, flushed.
    :raises CommitteeError: when a value breaks a rule, or the title or item of a task of closed
        minutes would change.
    """
    meeting = lock_meeting(db, task.meeting_id)
    if meeting.status in LOCKED_STATUSES:
        if (values.title or "").strip() != task.title:
            raise coded(
                CommitteeError(
                    _("Der Titel lässt sich nach dem Abschluss der Sitzung nicht mehr ändern."),
                    "title",
                ),
                "closed",
            )
        if values.item_id != task.item_id:
            raise coded(
                CommitteeError(
                    _("Der Punkt lässt sich nach dem Abschluss der Sitzung nicht mehr ändern."),
                    "item",
                ),
                "closed",
            )
    before = values_of(task, TASK_FIELDS)
    before_people = _assignee_labels(db, task)
    _apply_task(db, meeting, task, values)
    db.flush()
    people_changed = _set_assignees(db, group, task, values.assignees)
    changes = changes_of(before, values_of(task, TASK_FIELDS))
    if changes:
        record_event(
            db,
            group_id=group.id,
            kind=TASK_KIND,
            object_id=task.id,
            event="updated",
            data={"changes": changes, "meeting": str(meeting.id)},
        )
    if people_changed:
        record_event(
            db,
            group_id=group.id,
            kind=TASK_KIND,
            object_id=task.id,
            event="assigned",
            data={
                "assignees": [before_people, _assignee_labels(db, task)],
                "meeting": str(meeting.id),
            },
        )
    return task


def set_task_status(
    db: Session, task: CommitteeTask, status: CommitteeTaskStatus, user: User
) -> CommitteeTask:
    """Sets the status of a task, also after the meeting was closed.

    ``done`` records when and by whom, any other status clears both.

    :param db: Database session, the caller commits.
    :param task: The task.
    :param status: The new status.
    :param user: The user who ticks it off.
    :return: The task, flushed.
    :raises LookupError: when the task was deleted in the meantime.
    :raises CommitteeError: when the task was handed over to a project and is reopened or
        dropped: the work goes on there, so a second open entry would show up twice; or when a
        task of taken-over minutes (#603) is set to anything but ``done`` or ``dropped``.
    """
    lock_and_reread(db, task)
    if task.status == status:
        return task
    if status not in (CommitteeTaskStatus.DONE, CommitteeTaskStatus.DROPPED) and db.scalar(
        select(CommitteeMeeting.imported).where(CommitteeMeeting.id == task.meeting_id)
    ):
        raise coded(
            CommitteeError(
                _("Eine Aufgabe aus einer übernommenen Sitzung ist erledigt oder entfällt."),
                "status",
            ),
            "closed",
        )
    if status != CommitteeTaskStatus.DONE and task.handover_id is not None:
        raise coded(
            CommitteeError(
                _("Die Aufgabe ist an ein Projekt übergeben, dort wird sie weiterbearbeitet."),
                "status",
            ),
            "closed",
        )
    old = task.status
    task.status = status
    if status == CommitteeTaskStatus.DONE:
        task.completed_at = utc_now()
        task.completed_by_id = user.id
    else:
        task.completed_at = None
        task.completed_by_id = None
    db.flush()
    record_event(
        db,
        group_id=task.group_id,
        kind=TASK_KIND,
        object_id=task.id,
        event="status",
        data={"status": [old, status], "meeting": str(task.meeting_id)},
    )
    return task


def delete_task(db: Session, task: CommitteeTask) -> None:
    """Deletes a task with its people.

    :param db: Database session, the caller commits.
    :param task: The task.
    :raises LookupError: when the task was deleted in the meantime.
    :raises MeetingLocked: when the minutes are closed.
    """
    lock_and_reread(db, task)
    meeting = writable_meeting(db, task.meeting_id)
    record_event(
        db,
        group_id=task.group_id,
        kind=TASK_KIND,
        object_id=task.id,
        event="deleted",
        data={
            "title": task.title,
            "meeting": str(meeting.id),
            **deleted_flag(on_confidential_item(db, task.item_id)),
        },
    )
    db.delete(task)
    db.flush()


def set_task_note(db: Session, task: CommitteeTask, note: str | None) -> CommitteeTask:
    """Sets the note of a task, also after the meeting was closed.

    :param db: Database session, the caller commits.
    :param task: The task.
    :param note: The new Markdown note, empty for none.
    :return: The task, flushed.
    :raises LookupError: when the task was deleted in the meantime.
    :raises CommitteeError: when the note is too long.
    """
    lock_and_reread(db, task)
    before = values_of(task, TASK_FIELDS)
    task.note = text_or_none(note, "note", _("Die Notiz"), MAX_TEXT)
    db.flush()
    changes = changes_of(before, values_of(task, TASK_FIELDS))
    if changes:
        record_event(
            db,
            group_id=task.group_id,
            kind=TASK_KIND,
            object_id=task.id,
            event="updated",
            data={"changes": changes, "meeting": str(task.meeting_id)},
        )
    return task


# --- Lists -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class AssigneeView:
    """A person responsible for a task as a list shows it.

    :param label: Name of the member, the free text or the seat ("Kassier (Anna Beispiel)");
        ``None`` when the member left or the seat was deleted.
    :param tentative: Whether it is not settled yet.
    :param membership_id: The member, if the person is one.
    :param seat_id: The seat, if the person is one.
    :param name: The free text, if the person is one.
    """

    label: str | None
    tentative: bool
    membership_id: uuid.UUID | None
    seat_id: uuid.UUID | None
    name: str | None


@dataclass(frozen=True)
class TaskCounts:
    """How many tasks a reader sees that somebody still has to look after.

    :param open: Tasks that are open or in progress.
    :param overdue: Of these, those whose due day lies before today.
    """

    open: int
    overdue: int


def assignees_of(db: Session, tasks: list[CommitteeTask]) -> dict[uuid.UUID, list[AssigneeView]]:
    """Reads the people responsible for several tasks at once.

    :param db: Database session.
    :param tasks: The tasks.
    :return: The people by task id, in the order they were added; a task without people maps to
        an empty list.
    """
    found: dict[uuid.UUID, list[AssigneeView]] = {task.id: [] for task in tasks}
    if not tasks:
        return found
    rows = db.scalars(
        select(CommitteeTaskAssignee)
        .where(CommitteeTaskAssignee.task_id.in_(found))
        .order_by(CommitteeTaskAssignee.created_at, CommitteeTaskAssignee.id)
    )
    for row in rows:
        found[row.task_id].append(
            AssigneeView(
                label=assignee_label(db, row),
                tentative=row.tentative,
                membership_id=row.membership_id,
                seat_id=row.seat_id,
                name=row.name,
            )
        )
    return found


def suggested_due_days(
    db: Session, meetings: Collection[CommitteeMeeting]
) -> dict[uuid.UUID, date | None]:
    """Suggests the due day for the tasks of several meetings with one query (#1090).

    :param db: Database session.
    :param meetings: Meetings of one group the tasks came out of.
    :return: By id of the meeting what ``suggested_due`` says for it.
    """
    if not meetings:
        return {}
    first = min(meetings, key=lambda meeting: meeting.day)
    days = list(
        db.scalars(
            select(CommitteeMeeting.day)
            .where(
                CommitteeMeeting.group_id == first.group_id,
                CommitteeMeeting.day > first.day,
                CommitteeMeeting.status != MeetingStatus.CANCELLED,
                CommitteeMeeting.imported.is_(False),
            )
            .order_by(CommitteeMeeting.day)
        )
    )
    # The days are in order, so the first one after the day of the meeting is the next meeting
    following = {meeting.id: bisect_right(days, meeting.day) for meeting in meetings}
    return {
        meeting_id: days[position] if position < len(days) else None
        for meeting_id, position in following.items()
    }


def suggested_due(db: Session, meeting: CommitteeMeeting) -> date | None:
    """Suggests the due day of a task without one: the day of the next meeting.

    Only a suggestion for the form and the answer of the API; it is never stored.

    :param db: Database session.
    :param meeting: The meeting the task came out of.
    :return: The day of the next meeting of the group after this one (not cancelled), ``None``
        when none is planned.
    """
    return suggested_due_days(db, [meeting])[meeting.id]


def held_seat_ids(db: Session, membership_id: uuid.UUID, day: date) -> list[uuid.UUID]:
    """Finds the seats a member holds on a day.

    :param db: Database session.
    :param membership_id: The member.
    :param day: The day, usually ``clock.today()``.
    :return: Ids of the seats whose period contains the day.
    """
    return list(
        db.scalars(
            select(CommitteeSeat.id).where(
                CommitteeSeat.membership_id == membership_id,
                or_(CommitteeSeat.active_from.is_(None), CommitteeSeat.active_from <= day),
                or_(CommitteeSeat.active_to.is_(None), CommitteeSeat.active_to >= day),
            )
        )
    )


def _belongs_to(membership_id: uuid.UUID, seat_ids: list[uuid.UUID]):  # noqa: ANN202
    """Builds the condition that a task has a person who is this member or one of their seats.

    :param membership_id: The member.
    :param seat_ids: Seats the member holds on the day looked at.
    :return: SQL condition on ``CommitteeTask``.
    """
    own = CommitteeTaskAssignee.membership_id == membership_id
    if seat_ids:
        own = or_(own, CommitteeTaskAssignee.seat_id.in_(seat_ids))
    return exists().where(CommitteeTaskAssignee.task_id == CommitteeTask.id, own)


def list_tasks(
    db: Session,
    group: Group,
    can_confidential: bool,
    *,
    statuses: tuple[CommitteeTaskStatus, ...] | None = None,
    overdue: bool = False,
    membership_id: uuid.UUID | None = None,
    name: str | None = None,
    meeting_id: uuid.UUID | None = None,
) -> list[CommitteeTask]:
    """Lists the tasks of a group a reader may see, with filters.

    :param db: Database session.
    :param group: The group.
    :param can_confidential: Whether the reader holds the right for confidential items; the
        tasks of confidential items are left out without it.
    :param statuses: Only tasks in these statuses, all when left out.
    :param overdue: Only tasks somebody still has to look after whose due day has passed
        (``clock.today()``).
    :param membership_id: Only tasks of this member, also those of the seats they hold today.
    :param name: Only tasks of a person with this free-text name, upper and lower case alike.
    :param meeting_id: Only tasks that came out of this meeting.
    :return: Tasks by due day (those without a day last), then creation.
    """
    statement = task_query(group, can_confidential, with_imported=meeting_id is not None)
    if statuses is not None:
        statement = statement.where(CommitteeTask.status.in_(statuses))
    if overdue:
        statement = statement.where(
            CommitteeTask.status.in_(ACTIVE_STATUSES), CommitteeTask.due_on < today()
        )
    if membership_id is not None:
        statement = statement.where(
            _belongs_to(membership_id, held_seat_ids(db, membership_id, today()))
        )
    if name is not None and name.strip():
        statement = statement.where(
            exists().where(
                CommitteeTaskAssignee.task_id == CommitteeTask.id,
                func.lower(CommitteeTaskAssignee.name) == name.strip().lower(),
            )
        )
    if meeting_id is not None:
        statement = statement.where(CommitteeTask.meeting_id == meeting_id)
    return list(
        db.scalars(
            statement.order_by(
                CommitteeTask.due_on.is_(None),
                CommitteeTask.due_on,
                CommitteeTask.created_at,
                CommitteeTask.id,
            )
        )
    )


def task_counts(db: Session, group: Group, can_confidential: bool) -> TaskCounts:
    """Counts the open and the overdue tasks a reader may see.

    :param db: Database session.
    :param group: The group.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: The counts; tasks of confidential items count only with the right.
    """
    rows = db.execute(
        task_query(group, can_confidential)
        .with_only_columns(
            func.count(),
            func.count().filter(CommitteeTask.due_on < today()),
            maintain_column_froms=True,
        )
        .where(CommitteeTask.status.in_(ACTIVE_STATUSES))
    ).one()
    return TaskCounts(open=rows[0], overdue=rows[1])


def open_from_earlier(
    db: Session, meeting: CommitteeMeeting, can_confidential: bool
) -> list[CommitteeTask]:
    """Lists the tasks still open from earlier meetings, to tick off before the first item.

    :param db: Database session.
    :param meeting: The new meeting.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: Open tasks and tasks in progress of other meetings of the group on or before the
        day of this one, by due day (those without a day last), then creation.
    """
    group = db.get(Group, meeting.group_id)
    statement = (
        task_query(group, can_confidential)  # type: ignore[arg-type]
        .join(CommitteeMeeting, CommitteeMeeting.id == CommitteeTask.meeting_id)
        .where(
            CommitteeTask.meeting_id != meeting.id,
            CommitteeMeeting.day <= meeting.day,
            CommitteeTask.status.in_(ACTIVE_STATUSES),
        )
    )
    return list(
        db.scalars(
            statement.order_by(
                CommitteeTask.due_on.is_(None),
                CommitteeTask.due_on,
                CommitteeTask.created_at,
                CommitteeTask.id,
            )
        )
    )


# --- Own tasks -------------------------------------------------------------------------------


@dataclass(frozen=True)
class OwnTask:
    """A task of the member as "Meine Aufgaben" shows it: nothing of the minutes besides the day.

    :param id: The task.
    :param title: Title of the task.
    :param due_on: Day it is due, if any.
    :param meeting_id: The meeting it came out of.
    :param meeting_day: Day of that meeting.
    :param status: Status of the task.
    :param note: Markdown note.
    :param completed_at: When it was done, if it is.
    :param overdue: Whether it is not done and the due day has passed.
    :param updated_at: Last change of the task.
    """

    id: uuid.UUID
    title: str
    due_on: date | None
    meeting_id: uuid.UUID
    meeting_day: date
    status: CommitteeTaskStatus
    note: str | None
    completed_at: datetime | None
    overdue: bool
    updated_at: datetime


def _own_tasks_query(db: Session, membership: Membership, *, with_confidential: bool = True):  # noqa: ANN202
    """Builds the query for the tasks of a member, their seats of today included.

    :param db: Database session.
    :param membership: The member.
    :param with_confidential: Whether the tasks of confidential items belong to it; the
        responsible member sees them, an AI assistant acting for them does not (#602).
    :return: A query for ``CommitteeTask`` and the day of its meeting.
    """
    seat_ids = held_seat_ids(db, membership.id, today())
    query = (
        select(CommitteeTask, CommitteeMeeting.day)
        .join(CommitteeMeeting, CommitteeMeeting.id == CommitteeTask.meeting_id)
        .where(
            CommitteeTask.group_id == membership.group_id,
            _belongs_to(membership.id, seat_ids),
            not_open_import(),
        )
    )
    if with_confidential:
        return query
    return query.outerjoin(CommitteeItem, CommitteeItem.id == CommitteeTask.item_id).where(
        item_visible(False)
    )


def tasks_of(
    db: Session,
    membership: Membership,
    *,
    include_closed: bool = False,
    with_confidential: bool = True,
) -> list[OwnTask]:
    """Lists the tasks of a member: those named after them and those of the seats they hold today.

    Confidential tasks are included, the member is responsible for them, but only the title, due
    day, day of the meeting, status and note leave: never the text of the item they hang at.

    :param db: Database session.
    :param membership: The member, of the group of the request.
    :param include_closed: Also tasks that are done or dropped.
    :param with_confidential: ``False`` leaves out the tasks of confidential items (for an AI
        assistant, #602).
    :return: By due day (those without a day last), then the day of the meeting.
    """
    statement = _own_tasks_query(db, membership, with_confidential=with_confidential)
    if not include_closed:
        statement = statement.where(CommitteeTask.status.in_(ACTIVE_STATUSES))
    rows = db.execute(
        statement.order_by(
            CommitteeTask.due_on.is_(None),
            CommitteeTask.due_on,
            CommitteeMeeting.day,
            CommitteeTask.created_at,
            CommitteeTask.id,
        )
    ).all()
    return [
        OwnTask(
            id=task.id,
            title=task.title,
            due_on=task.due_on,
            meeting_id=task.meeting_id,
            meeting_day=day,
            status=task.status,
            note=task.note,
            completed_at=task.completed_at,
            overdue=(
                task.status in ACTIVE_STATUSES and task.due_on is not None and task.due_on < today()
            ),
            updated_at=task.updated_at,
        )
        for task, day in rows
    ]


def own_task(
    db: Session,
    membership: Membership,
    task_id: uuid.UUID,
    *,
    with_confidential: bool = True,
) -> CommitteeTask:
    """Loads a task of a member.

    :param db: Database session.
    :param membership: The member.
    :param task_id: Id of the task.
    :param with_confidential: ``False`` treats a task of a confidential item as not found.
    :return: The task.
    :raises LookupError: when it does not exist, is of another group or is not the member's.
    """
    row = db.execute(
        _own_tasks_query(db, membership, with_confidential=with_confidential).where(
            CommitteeTask.id == task_id
        )
    ).first()
    if row is None:
        raise LookupError(task_id)
    return row[0]


def update_own_task(
    db: Session,
    membership: Membership,
    task_id: uuid.UUID,
    user: User,
    *,
    status: CommitteeTaskStatus | None = None,
    note: str | None = None,
    note_given: bool = False,
    with_confidential: bool = True,
) -> CommitteeTask:
    """Lets a member tick off their own task or change its note; nothing else.

    :param db: Database session, the caller commits.
    :param membership: The member.
    :param task_id: Id of the task.
    :param user: The user of the member.
    :param status: The new status, ``None`` to leave it.
    :param note: The new note when ``note_given``.
    :param note_given: Whether to change the note (``note=None`` then clears it).
    :param with_confidential: ``False`` treats a task of a confidential item as not found.
    :return: The task, flushed.
    :raises LookupError: when it is not one of the member's tasks.
    :raises CommitteeError: when the note is too long, the task was dropped (the committee has the
        last word), the status is not one a member sets (``OWN_STATUSES``) or the task was handed
        over to a project and is reopened.
    """
    lock_groups(db, [membership.group_id])  # Whose task it is counts as it is by then, too
    task = own_task(db, membership, task_id, with_confidential=with_confidential)
    lock_and_reread(db, task)
    if task.status == CommitteeTaskStatus.DROPPED:
        raise coded(
            CommitteeError(
                _("Diese Aufgabe entfällt, das ändern nur die Zuständigen im Ausschuss.")
            ),
            "closed",
        )
    if status is not None and status not in OWN_STATUSES:
        raise CommitteeError(_("Diesen Status setzt der Ausschuss."), "status")
    if status is not None:
        set_task_status(db, task, status, user)
    if note_given:
        set_task_note(db, task, note)
    return task
