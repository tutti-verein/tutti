# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mapper events that number every change of the planning for the offline sync of the app.

A new or changed project, work package, task, milestone, checklist or checklist item (#447),
note, document, contact or contact link (#449), helper or helper request (#542), day, area,
shift, assignment or role of the shift plan (#541), category or pledge of the list to bring
(#544), reservation or reference to another module (#453) or feedback entry (#620) gets the next
change number of its group in ``change_seq`` (``tutti.change_seq``), the base of the sync of the
app (#451).

For the kinds the sync delivers (``SYNC_KINDS``) a deletion through the session leaves a
``PlanningSyncDeletion`` with a number of its own. Rows the database removes or changes along
with their parent fire no event, so the events number what the app has to learn about them:

- a dependency travels with its waiting task or milestone (``depends_on``), so adding or removing
  one renumbers that end; deleting a task or milestone renumbers what waited for it;
- deleting a work package renumbers its tasks, milestones, checklists, notes and feedback entries
  (the database sets their package to empty), deleting a task the documents and feedback entries
  that named it, deleting a shift the feedback entries that named it;
- the contents of a deleted project or checklist leave no record: the app drops them with it;
  the shift plan is the exception: deleting a project, a day, an area or a shift records the rows
  of the shift plan the database removes with it, since an assignment does not name its project;
- assignments and roles of the shift plan show the name of a person of the card index or of a
  member: a new name of the person, a new display name of the user or a member leaving the group
  renumbers them.

Cash registers (#698, #706) travel with their lines, counts, expenses, people and confirmations.
Every change of those raises ``version`` of the register (``cash.py``) and numbers it that way;
only a confirmation leaves the version alone and renumbers the register here. Only who may see a
register gets it (``sync.py``).

Numbering locks the group row. Every change therefore locks the group first and its own rows
afterwards (``tutti.change_seq.lock_groups_before_flush``); the other way round two requests, such
as moving a project and changing its status, would wait for each other (#1057). Code that locks
rows itself (``with_for_update``, bulk ``update()``), counts or looks for duplicates calls
``tutti.change_seq.lock_groups`` before it.

Rows must be written through the session (``service.py``); bulk ``update()`` and ``delete()``
statements fire no events. Importing this module registers the events.
"""

import uuid

from sqlalchemy import Connection, event, inspect, select, update

from tutti.change_seq import has_changes, lock_groups_before_flush, lock_groups_on, next_change
from tutti.models import (
    Membership,
    PlanningAttachment,
    PlanningBringCategory,
    PlanningBringPledge,
    PlanningCashConfirmation,
    PlanningCashRegister,
    PlanningChecklist,
    PlanningChecklistItem,
    PlanningContact,
    PlanningContactLink,
    PlanningDependency,
    PlanningFeedback,
    PlanningMilestone,
    PlanningNote,
    PlanningPackage,
    PlanningPerson,
    PlanningProject,
    PlanningReference,
    PlanningRequest,
    PlanningReservation,
    PlanningShift,
    PlanningShiftArea,
    PlanningShiftAssignment,
    PlanningShiftDay,
    PlanningShiftRole,
    PlanningSyncDeletion,
    PlanningTask,
    User,
)
from tutti.models.base import utc_now

# Kinds of objects the offline sync delivers (#451), in the order of a full sync
PROJECT = "project"
PACKAGE = "package"
TASK = "task"
MILESTONE = "milestone"
CHECKLIST = "checklist"
CHECKLIST_ITEM = "checklist_item"
NOTE = "note"
DOCUMENT = "document"
SHIFT_DAY = "shift_day"
SHIFT_AREA = "shift_area"
SHIFT = "shift"
SHIFT_ASSIGNMENT = "shift_assignment"
SHIFT_ROLE = "shift_role"
FEEDBACK = "feedback"
CASH_REGISTER = "cash_register"
SYNC_KINDS: dict[str, type] = {
    PROJECT: PlanningProject,
    PACKAGE: PlanningPackage,
    TASK: PlanningTask,
    MILESTONE: PlanningMilestone,
    CHECKLIST: PlanningChecklist,
    CHECKLIST_ITEM: PlanningChecklistItem,
    NOTE: PlanningNote,
    DOCUMENT: PlanningAttachment,
    # The shift plan for the day of the event (#541), offline since the decision of 06.12.2026
    SHIFT_DAY: PlanningShiftDay,
    SHIFT_AREA: PlanningShiftArea,
    SHIFT: PlanningShift,
    SHIFT_ASSIGNMENT: PlanningShiftAssignment,
    SHIFT_ROLE: PlanningShiftRole,
    # Feedback entries (#620), so the app keeps the entries it captured; each member gets their
    # own only (``OWN_KINDS``), the evaluation stays online
    FEEDBACK: PlanningFeedback,
    # Cash registers of events (#706), for counting where there is no network
    CASH_REGISTER: PlanningCashRegister,
}
KIND_OF = {table: kind for kind, table in SYNC_KINDS.items()}

# Tables whose rows carry a change number
NUMBERED = (
    PlanningProject,
    PlanningPackage,
    PlanningTask,
    PlanningRequest,
    PlanningMilestone,
    PlanningNote,
    PlanningPerson,
    PlanningChecklist,
    PlanningChecklistItem,
    PlanningContact,
    PlanningContactLink,
    PlanningAttachment,
    PlanningShiftDay,
    PlanningShiftArea,
    PlanningShift,
    PlanningShiftAssignment,
    PlanningShiftRole,
    PlanningBringCategory,
    PlanningBringPledge,
    PlanningReservation,
    PlanningReference,
    PlanningFeedback,
    PlanningCashRegister,
)

lock_groups_before_flush("planning_")


def mark_changed(
    connection: Connection, table: type, object_id: uuid.UUID, group_id: uuid.UUID | None = None
) -> None:
    """Gives a row of the planning the next change number of its group.

    :param connection: Connection of the flush.
    :param table: One of ``NUMBERED``.
    :param object_id: Id of the row; a row that is gone (deleted in the same flush) is skipped.
    :param group_id: Its group, when the caller knows it; saves asking for it.
    """
    if group_id is None:
        group_id = connection.execute(select(table.group_id).where(table.id == object_id)).scalar()
    if group_id is None:
        return
    seq = next_change(connection, group_id)
    connection.execute(update(table).where(table.id == object_id).values(change_seq=seq))


def _numbered_on_insert(mapper, connection, target) -> None:  # noqa: ANN001
    """Numbers a new row; before the insert, so it is written only once (#1055).

    :param mapper: Mapper of the class.
    :param connection: Connection of the flush.
    :param target: The new row.
    """
    target.change_seq = next_change(connection, target.group_id) or 0


def _numbered_on_update(mapper, connection, target) -> None:  # noqa: ANN001
    """Numbers a changed row, not one only touched through a relationship.

    :param mapper: Mapper of the class.
    :param connection: Connection of the flush.
    :param target: The changed row.
    """
    if has_changes(target):
        mark_changed(connection, type(target), target.id, target.group_id)


for _table in NUMBERED:
    event.listen(_table, "before_insert", _numbered_on_insert)
    event.listen(_table, "after_update", _numbered_on_update)


def _mark_all(connection: Connection, table: type, column: object, value: object) -> None:
    """Numbers every row of a table whose column holds a value, in a fixed order.

    :param connection: Connection of the flush.
    :param table: One of ``NUMBERED``.
    :param column: Column to compare, e.g. ``PlanningTask.package_id``.
    :param value: The value, e.g. the id of a package being deleted.
    """
    ids = connection.execute(select(table.id).where(column == value).order_by(table.id)).scalars()
    for object_id in list(ids):
        mark_changed(connection, table, object_id)


def _recorded_on_delete(mapper, connection, target) -> None:  # noqa: ANN001
    """Leaves a deletion record for a deleted object the sync delivers.

    :param mapper: Mapper of the class.
    :param connection: Connection of the flush.
    :param target: The deleted row.
    """
    seq = next_change(connection, target.group_id)
    if seq is None:
        return
    connection.execute(
        PlanningSyncDeletion.__table__.insert().values(
            id=uuid.uuid4(),
            group_id=target.group_id,
            kind=KIND_OF[type(target)],
            object_id=target.id,
            change_seq=seq,
            deleted_at=utc_now(),
        )
    )


def _record_deleted(connection: Connection, table: type, column: object, value: object) -> None:
    """Leaves deletion records for rows the database is about to remove along with a parent.

    :param connection: Connection of the flush.
    :param table: One of ``SYNC_KINDS``.
    :param column: Column naming the parent, e.g. ``PlanningShift.day_id``.
    :param value: Id of the parent being deleted.
    """
    rows = connection.execute(
        select(table.id, table.group_id).where(column == value).order_by(table.id)
    ).all()
    for object_id, group_id in rows:
        seq = next_change(connection, group_id)
        if seq is None:
            return
        connection.execute(
            PlanningSyncDeletion.__table__.insert().values(
                id=uuid.uuid4(),
                group_id=group_id,
                kind=KIND_OF[table],
                object_id=object_id,
                change_seq=seq,
                deleted_at=utc_now(),
            )
        )


def _shifts_of(connection: Connection, column: object, value: object) -> None:
    """Records the assignments, then the shifts, of shifts the database removes with a parent.

    :param connection: Connection of the flush.
    :param column: Column of ``PlanningShift`` naming the parent.
    :param value: Id of the parent being deleted.
    """
    shift_ids = connection.execute(
        select(PlanningShift.id).where(column == value).order_by(PlanningShift.id)
    ).scalars()
    for shift_id in list(shift_ids):
        _record_deleted(
            connection, PlanningShiftAssignment, PlanningShiftAssignment.shift_id, shift_id
        )
        # Feedback entries naming the shift lose it (#620); within a deleted project they go anyway
        _mark_all(connection, PlanningFeedback, PlanningFeedback.shift_id, shift_id)
    _record_deleted(connection, PlanningShift, column, value)


def _day_or_area_deleted(mapper, connection, target) -> None:  # noqa: ANN001
    """Records what the database removes with a day or an area of the shift plan.

    Its shifts with their assignments and its roles go along (foreign keys with ``CASCADE``).

    :param mapper: Mapper of ``PlanningShiftDay`` or ``PlanningShiftArea``.
    :param connection: Connection of the flush.
    :param target: The day or area being deleted.
    """
    if isinstance(target, PlanningShiftDay):
        _shifts_of(connection, PlanningShift.day_id, target.id)
        _record_deleted(connection, PlanningShiftRole, PlanningShiftRole.day_id, target.id)
    else:
        _shifts_of(connection, PlanningShift.area_id, target.id)
        _record_deleted(connection, PlanningShiftRole, PlanningShiftRole.area_id, target.id)
        # The database empties the area of the cash registers in it (#706)
        _mark_all(connection, PlanningCashRegister, PlanningCashRegister.area_id, target.id)


def _shift_deleted(mapper, connection, target: PlanningShift) -> None:  # noqa: ANN001
    """Records the assignments the database removes with a shift.

    :param mapper: Mapper of ``PlanningShift``.
    :param connection: Connection of the flush.
    :param target: The shift being deleted.
    """
    _record_deleted(
        connection, PlanningShiftAssignment, PlanningShiftAssignment.shift_id, target.id
    )
    # The database empties the shift of the feedback entries that named it (#620)
    _mark_all(connection, PlanningFeedback, PlanningFeedback.shift_id, target.id)


def _project_deleted(mapper, connection, target: PlanningProject) -> None:  # noqa: ANN001
    """Records the shift plan the database removes with a project.

    The other contents of a project leave no record (the app drops them with the project); the
    rows of the shift plan do, since an assignment does not name its project.

    :param mapper: Mapper of ``PlanningProject``.
    :param connection: Connection of the flush.
    :param target: The project being deleted.
    """
    _record_deleted(connection, PlanningShiftRole, PlanningShiftRole.project_id, target.id)
    _shifts_of(connection, PlanningShift.project_id, target.id)
    for table in (PlanningShiftArea, PlanningShiftDay):
        _record_deleted(connection, table, table.project_id, target.id)


def _changed(target: object, keys: tuple[str, ...]) -> bool:
    """Tells whether a flushed object changed one of the given columns.

    :param target: The object.
    :param keys: Names of the column attributes.
    :return: True when one of them has a net change.
    """
    state = inspect(target)
    return any(state.attrs[key].history.has_changes() for key in keys)


def _mark_shown_names(connection: Connection, person_ids: list, membership_ids: list) -> None:
    """Numbers the assignments and roles that show the name of these people or members.

    :param connection: Connection of the flush.
    :param person_ids: People of the card index whose name changed.
    :param membership_ids: Members whose name changed or who left.
    """
    if membership_ids:
        person_ids = [
            *person_ids,
            *connection.execute(
                select(PlanningPerson.id).where(PlanningPerson.membership_id.in_(membership_ids))
            ).scalars(),
        ]
    for person_id in sorted(set(person_ids)):
        _mark_all(connection, PlanningShiftAssignment, PlanningShiftAssignment.person_id, person_id)
        _mark_all(connection, PlanningShiftRole, PlanningShiftRole.person_id, person_id)
    for membership_id in sorted(set(membership_ids)):
        _mark_all(connection, PlanningShiftRole, PlanningShiftRole.membership_id, membership_id)


def _person_renamed(mapper, connection, target: PlanningPerson) -> None:  # noqa: ANN001
    """Numbers the shift plan where a person of the card index shows with a new name.

    :param mapper: Mapper of ``PlanningPerson``.
    :param connection: Connection of the flush.
    :param target: The changed person.
    """
    if _changed(target, ("first_name", "last_name", "membership_id")):
        _mark_shown_names(connection, [target.id], [])


def _user_renamed(mapper, connection, target: User) -> None:  # noqa: ANN001
    """Numbers the shift plan where a member shows, after a new display name.

    The groups of the member are locked first and in the order of their ids, like everywhere: the
    rows that show the name are in the order of their own ids.

    :param mapper: Mapper of ``User``.
    :param connection: Connection of the flush.
    :param target: The changed user.
    """
    if not _changed(target, ("display_name",)):
        return
    memberships = connection.execute(
        select(Membership.id, Membership.group_id).where(Membership.user_id == target.id)
    ).all()
    lock_groups_on(connection, [row.group_id for row in memberships])
    _mark_shown_names(connection, [], [row.id for row in memberships])


def _member_left(mapper, connection, target: Membership) -> None:  # noqa: ANN001
    """Numbers the shift plan where a member who leaves the group shows.

    :param mapper: Mapper of ``Membership``.
    :param connection: Connection of the flush.
    :param target: The membership being deleted; the database empties the links to it.
    """
    # Only a safeguard: a member less changes the view of every cursor (``sync_view``), so the app
    # syncs everything anyway; this keeps the delta right without that
    _mark_shown_names(connection, [], [target.id])


def _dependency_changed(mapper, connection, target: PlanningDependency) -> None:  # noqa: ANN001
    """Numbers the waiting end of a new or removed dependency, which carries it in ``depends_on``.

    :param mapper: Mapper of ``PlanningDependency``.
    :param connection: Connection of the flush.
    :param target: The dependency.
    """
    if target.task_id is not None:
        mark_changed(connection, PlanningTask, target.task_id, target.group_id)
    if target.milestone_id is not None:
        mark_changed(connection, PlanningMilestone, target.milestone_id, target.group_id)


def _register_confirmed(mapper, connection, target: PlanningCashConfirmation) -> None:  # noqa: ANN001
    """Numbers a cash register somebody confirmed; confirming does not raise its version.

    :param mapper: Mapper of ``PlanningCashConfirmation``.
    :param connection: Connection of the flush.
    :param target: The new confirmation.
    """
    mark_changed(connection, PlanningCashRegister, target.register_id)


def _predecessor_deleted(mapper, connection, target) -> None:  # noqa: ANN001
    """Numbers what waited for a task or milestone about to go, and the documents of a task.

    The database removes the dependencies and empties the task of the documents.

    :param mapper: Mapper of ``PlanningTask`` or ``PlanningMilestone``.
    :param connection: Connection of the flush.
    :param target: The task or milestone being deleted.
    """
    column = (
        PlanningDependency.predecessor_task_id
        if isinstance(target, PlanningTask)
        else PlanningDependency.predecessor_milestone_id
    )
    rows = connection.execute(
        select(PlanningDependency.task_id, PlanningDependency.milestone_id)
        .where(column == target.id)
        .order_by(PlanningDependency.id)
    ).all()
    for task_id, milestone_id in rows:
        if task_id is not None:
            mark_changed(connection, PlanningTask, task_id)
        if milestone_id is not None:
            mark_changed(connection, PlanningMilestone, milestone_id)
    if isinstance(target, PlanningTask):
        _mark_all(connection, PlanningAttachment, PlanningAttachment.task_id, target.id)
        _mark_all(connection, PlanningFeedback, PlanningFeedback.task_id, target.id)


def _package_deleted(mapper, connection, target: PlanningPackage) -> None:  # noqa: ANN001
    """Numbers the tasks, milestones, checklists and notes of a work package about to go.

    :param mapper: Mapper of ``PlanningPackage``.
    :param connection: Connection of the flush.
    :param target: The package being deleted; the database empties the package of its rows.
    """
    for table in (
        PlanningTask,
        PlanningMilestone,
        PlanningChecklist,
        PlanningNote,
        PlanningFeedback,
    ):
        _mark_all(connection, table, table.package_id, target.id)


for _table in SYNC_KINDS.values():
    event.listen(_table, "after_delete", _recorded_on_delete)
event.listen(PlanningCashConfirmation, "after_insert", _register_confirmed)
event.listen(PlanningDependency, "after_insert", _dependency_changed)
event.listen(PlanningDependency, "after_delete", _dependency_changed)
event.listen(PlanningTask, "before_delete", _predecessor_deleted)
event.listen(PlanningMilestone, "before_delete", _predecessor_deleted)
event.listen(PlanningPackage, "before_delete", _package_deleted)
event.listen(PlanningShiftDay, "before_delete", _day_or_area_deleted)
event.listen(PlanningShiftArea, "before_delete", _day_or_area_deleted)
event.listen(PlanningShift, "before_delete", _shift_deleted)
event.listen(PlanningProject, "before_delete", _project_deleted)
event.listen(PlanningPerson, "after_update", _person_renamed)
event.listen(User, "after_update", _user_renamed)
event.listen(Membership, "before_delete", _member_left)
