# SPDX-License-Identifier: AGPL-3.0-or-later
"""Handing a task of the minutes to a project of the organisation (#597).

The committee keeps its task in the minutes and creates a task in a project of the organisation
through the interface the core announces (``ModuleSpec.task_target``, ``tutti.personal_tasks``):
this module imports nothing of the organisation. The new task has exactly one person, so the first
person of the committee task is taken: a member, a free-text name, or whoever holds a seat today.
Afterwards the committee task counts as done (decision of 12.12.2026): the work goes on in the
project, and a second open entry for the same duty would show up twice in "Alle meine Aufgaben";
kind and id of the new task stay on the committee task, so the minutes link to it. The status is
not synchronised afterwards. A task of a confidential item is never handed over: the project is
read by every member of the group. Handing over needs ``ausschuss.schreiben`` and the permission
of the target (``organisation.schreiben``).
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.history.service import record_event
from tutti.i18n import _, format_day
from tutti.models import (
    CommitteeItem,
    CommitteeMeeting,
    CommitteeSeat,
    CommitteeTask,
    CommitteeTaskAssignee,
    CommitteeTaskStatus,
)
from tutti.modules import ModuleSpec, enabled_modules
from tutti.modules.ausschuss.common import CommitteeError
from tutti.modules.ausschuss.history import TASK_KIND
from tutti.modules.ausschuss.tasks import ACTIVE_STATUSES, set_task_status
from tutti.personal_tasks.kinds import (
    TaskHandover,
    TaskProject,
    TaskReference,
    TaskTarget,
    TaskTargetError,
)


class HandoverUnavailable(LookupError):
    """No module accepts tasks in this group: the target module is switched off."""


class HandoverForbidden(PermissionError):
    """The member lacks the permission of the module that accepts tasks."""


@dataclass(frozen=True)
class Target:
    """The module a task is handed to and what it offers.

    :param module: Spec of the module.
    :param target: Its ``TaskTarget``.
    """

    module: ModuleSpec
    target: TaskTarget


def find_target(ctx: GroupContext) -> Target:
    """Finds the module that accepts tasks and checks the member may use it.

    :param ctx: Group context of the request.
    :return: The module and its target.
    :raises HandoverUnavailable: when no enabled module accepts tasks (the organisation is off).
    :raises HandoverForbidden: when the member lacks the permission of the target.
    """
    for module in enabled_modules(ctx.group):
        if module.task_target is None:
            continue
        if not ctx.can(module.task_target.permission):
            raise HandoverForbidden(module.task_target.permission)
        return Target(module, module.task_target)
    raise HandoverUnavailable()


def target_projects(db: Session, ctx: GroupContext) -> list[TaskProject]:
    """Lists the projects a task can be handed to.

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: The open projects of the group.
    :raises HandoverUnavailable: when the module that accepts tasks is off.
    :raises HandoverForbidden: when the member lacks its permission.
    """
    return find_target(ctx).target.projects(db, ctx)


def _first_person(db: Session, task: CommitteeTask) -> tuple[uuid.UUID | None, str | None]:
    """Picks the one responsible person of the new task: the first of the committee task.

    A seat is resolved to whoever holds it today; a person that is gone (member left, seat
    deleted) is skipped.

    :param db: Database session.
    :param task: The committee task.
    :return: Membership id and free-text name, both ``None`` when nobody can be named.
    """
    rows = db.scalars(
        select(CommitteeTaskAssignee)
        .where(CommitteeTaskAssignee.task_id == task.id)
        .order_by(CommitteeTaskAssignee.created_at, CommitteeTaskAssignee.id)
    )
    for row in rows:
        membership_id, name = row.membership_id, row.name
        if row.seat_id is not None:
            seat = db.get(CommitteeSeat, row.seat_id)
            if seat is None or not _holds_today(seat):
                continue
            membership_id, name = seat.membership_id, seat.name
        if membership_id is not None or name:
            return membership_id, name
    return None, None


def _holds_today(seat: CommitteeSeat) -> bool:
    """Tells whether a seat is held today.

    :param seat: The seat.
    :return: ``True`` when today lies inside its period.
    """
    day = today()
    return (seat.active_from is None or seat.active_from <= day) and (
        seat.active_to is None or seat.active_to >= day
    )


def hand_over(
    db: Session, ctx: GroupContext, task: CommitteeTask, project_id: uuid.UUID
) -> TaskReference:
    """Hands a task over to a project and marks it done with a reference to the new task.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the request, with ``ausschuss.schreiben``.
    :param task: The committee task, loaded from the group.
    :param project_id: Project to hand it to.
    :return: Reference to the new task.
    :raises HandoverUnavailable: when the target module is off.
    :raises HandoverForbidden: when the member lacks the permission of the target.
    :raises LookupError: for a project that is not one of the group.
    :raises CommitteeError: for a task already handed over, one that is not open, one of a
        confidential item, or a project that does not take it.
    """
    found = find_target(ctx)
    return hand_over_to(db, ctx, found.target, task, project_id)


def hand_over_to(
    db: Session, ctx: GroupContext, target: TaskTarget, task: CommitteeTask, project_id: uuid.UUID
) -> TaskReference:
    """Hands a task over through a given target: ``hand_over`` after the check of rights.

    Also used by the demo seed, which has no request and so no rights to check: it passes a
    stand-in for the context that has ``group`` and ``user``, the only parts used here and by the
    target.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the request, or a stand-in with ``group`` and ``user``.
    :param target: The ``TaskTarget`` of the module that accepts tasks.
    :param task: The committee task, loaded from the group.
    :param project_id: Project to hand it to.
    :return: Reference to the new task.
    :raises LookupError: for a project that is not one of the group.
    :raises CommitteeError: for a task already handed over, one that is not open, one of a
        confidential item, or a project that does not take it.
    """
    # Lock the row and read it again: a second hand-over of the same task waits here and then
    # sees ``handover_id``, so the project gets one task only
    db.refresh(task, with_for_update=True)
    if task.handover_id is not None:
        raise CommitteeError(_("Die Aufgabe ist schon übergeben."))
    if task.status not in ACTIVE_STATUSES:
        raise CommitteeError(_("Nur eine offene Aufgabe lässt sich übergeben."))
    item = db.get(CommitteeItem, task.item_id) if task.item_id else None
    if item is not None and item.confidential:
        raise CommitteeError(
            _(
                "Aufgaben vertraulicher Punkte bleiben im Protokoll, sie lassen sich nicht übergeben."  # noqa: E501
            ),
        )
    meeting = db.get(CommitteeMeeting, task.meeting_id)
    membership_id, name = _first_person(db, task)
    description = _("Aus der Ausschusssitzung vom {day}.").format(
        day=format_day(meeting.day)  # type: ignore[union-attr]
    )
    if task.note:
        description = f"{description}\n\n{task.note}"
    try:
        reference = target.accept(
            db,
            ctx,
            TaskHandover(
                target_id=project_id,
                title=task.title,
                due_on=task.due_on,
                membership_id=membership_id,
                name=name,
                description=description,
            ),
        )
    except TaskTargetError as error:
        raise CommitteeError(str(error)) from None
    task.handover_kind, task.handover_id = reference.kind, reference.id
    set_task_status(db, task, CommitteeTaskStatus.DONE, ctx.user)
    record_event(
        db,
        group_id=task.group_id,
        kind=TASK_KIND,
        object_id=task.id,
        event="handed_over",
        data={"to": reference.kind, "id": str(reference.id), "meeting": str(task.meeting_id)},
    )
    return reference


def references_of(
    db: Session, ctx: GroupContext, tasks: list[CommitteeTask]
) -> Mapping[uuid.UUID, TaskReference]:
    """Looks up where handed-over tasks live now, for readers who may follow the reference.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param tasks: Tasks of the group.
    :return: References by committee task id. Empty while the target module is off or the reader
        lacks its read permission (like ``planning_references`` the rows stay stored but unseen); a
        task that is gone in the target is missing.
    """
    handed = [task for task in tasks if task.handover_id is not None]
    if not handed:
        return {}
    target = next(
        (m.task_target for m in enabled_modules(ctx.group) if m.task_target is not None), None
    )
    if target is None or not ctx.can(target.read_permission):
        return {}
    found = target.describe(db, ctx.group.id, {task.handover_id for task in handed})  # type: ignore[misc]
    return {
        task.id: found[task.handover_id]  # type: ignore[index]
        for task in handed
        if task.handover_kind == target.kind and task.handover_id in found
    }
