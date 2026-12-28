# SPDX-License-Identifier: AGPL-3.0-or-later
""" "Meine Aufgaben" (#444): what the member asking has to do in the organisation module.

A member with ``organisation.eigene`` sees the tasks assigned to their own membership in the
projects that are not over, the next due first, and the ones they finished in the last days, so a
mistaken tick can be undone. They set the status of such a task (open, in progress, done) and
write a note on it (decision of 05.12.2026); everything else about the task stays with
``organisation.schreiben``. Nothing is sent: the page and the app are where a member looks
(decision of 05.12.2026, no notifications).

The page is built from sections (``MineSection``), each with its own partial template. Tasks are
the first, the checklist items assigned to the member (#447) follow, then the shifts and duties of
the shift plan (#541, read only: who works when is decided by the organisers). A new kind of duty
is one more function in ``SECTIONS`` and one partial, not a new page. An app admin or a service
user without membership has no own tasks: the pages and the API answer 404 (``require_member``).
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.error_codes import coded
from tutti.i18n import _
from tutti.models import (
    ObjectEvent,
    PlanningChecklist,
    PlanningChecklistItem,
    PlanningProject,
    PlanningTask,
    TaskStatus,
)
from tutti.models.base import utc_now
from tutti.modules import OverviewTile
from tutti.modules.organisation.access import OWN
from tutti.modules.organisation.checklists import checker_names
from tutti.modules.organisation.service import (
    ACTIVE_TASK_STATUSES,
    CLOSED_STATUSES,
    PlanningError,
    task_notes,
)
from tutti.modules.organisation.shifts import my_duties
from tutti.modules.organisation.tasks import OpenTask, is_overdue, open_tasks

# Path of the page below ``/g/{slug}``
MINE_PATH = "/organisation/mine"
# Section of the shifts on that page
SHIFTS_ANCHOR = "schichten"
# How long finished tasks stay on the page, so a mistaken tick can be undone
RECENTLY_DONE_DAYS = 14


@dataclass(frozen=True)
class MyTask:
    """A task assigned to the member, with its project and its notes.

    :param task: The task.
    :param project: Its project.
    :param overdue: Past its due day and not done.
    :param notes: Notes on the task, the newest first.
    """

    task: PlanningTask
    project: PlanningProject
    overdue: bool
    notes: list[ObjectEvent] = field(default_factory=list)


@dataclass(frozen=True)
class MineSection:
    """One part of the page "Meine Aufgaben".

    :param key: Stable key, also the anchor of the section on the page.
    :param title: Heading.
    :param template: Partial template that renders ``section.entries``.
    :param entries: What the section lists; an empty section shows its empty text.
    :param empty: Text when there is nothing.
    :param extra: Further data of the section for its template.
    """

    key: str
    title: str
    template: str
    entries: list[object]
    empty: str
    extra: dict[str, object] = field(default_factory=dict)


def require_member(ctx: GroupContext) -> None:
    """Rejects a caller without membership, who has no own tasks.

    :param ctx: Group context of the request.
    :raises LookupError: for an app admin or service user without membership.
    """
    if not ctx.is_member:
        raise LookupError("no membership")


def _own(ctx: GroupContext) -> object:
    """Condition "assigned to the member asking".

    :param ctx: Group context of the request.
    :return: The SQL condition.
    """
    return PlanningTask.assignee_membership_id == ctx.membership.id


def _with_notes(db: Session, ctx: GroupContext, entries: list[OpenTask]) -> list[MyTask]:
    """Adds the notes to the tasks of the member.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param entries: Tasks with their projects.
    :return: The tasks with notes, in the same order.
    """
    notes = task_notes(db, ctx.group, [entry.task.id for entry in entries])
    return [
        MyTask(entry.task, entry.project, entry.overdue, notes.get(entry.task.id, []))
        for entry in entries
    ]


def my_open_tasks(db: Session, ctx: GroupContext) -> list[MyTask]:
    """Lists the tasks still to do assigned to the member, the next due first.

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: The tasks; empty without membership.
    """
    if not ctx.is_member:
        return []
    return _with_notes(db, ctx, open_tasks(db, ctx.group, [_own(ctx)]))


def my_recently_done(db: Session, ctx: GroupContext) -> list[MyTask]:
    """Lists the tasks of the member finished in the last days, the latest first.

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: The tasks; empty without membership.
    """
    if not ctx.is_member:
        return []
    since = utc_now() - timedelta(days=RECENTLY_DONE_DAYS)
    rows = db.execute(
        select(PlanningTask, PlanningProject)
        .join(PlanningProject, PlanningProject.id == PlanningTask.project_id)
        .where(
            PlanningTask.group_id == ctx.group.id,
            _own(ctx),
            PlanningTask.status == TaskStatus.DONE,
            PlanningTask.completed_at >= since,
        )
        .order_by(PlanningTask.completed_at.desc(), PlanningTask.id.desc())
    ).all()
    return _with_notes(db, ctx, [OpenTask(task, project, False) for task, project in rows])


def my_task(db: Session, ctx: GroupContext, task_id: uuid.UUID) -> MyTask:
    """Loads one task assigned to the member, whatever its status.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param task_id: Id of the task.
    :return: The task with project and notes.
    :raises LookupError: for a task of another group or another person, or without membership.
    """
    require_member(ctx)
    task = db.get(PlanningTask, task_id)
    if (
        task is None
        or task.group_id != ctx.group.id
        or task.assignee_membership_id != ctx.membership.id
    ):
        raise LookupError(task_id)
    project = db.get(PlanningProject, task.project_id)
    notes = task_notes(db, ctx.group, [task.id]).get(task.id, [])
    return MyTask(task, project, is_overdue(task), notes)


def check_own_change(entry: MyTask) -> None:
    """Refuses a change by the member where the organisers have the last word.

    A task the organisers dropped stays dropped, and a finished or cancelled project is not
    changed any more; the member sees such tasks but neither ticks them nor adds notes.

    :param entry: The member's task.
    :raises PlanningError: for a dropped task or a task of a closed project.
    """
    if entry.task.status == TaskStatus.DROPPED:
        raise coded(
            PlanningError(_("Diese Aufgabe entfällt, das ändern nur die Organisatoren.")), "closed"
        )
    if entry.project.status in CLOSED_STATUSES:
        raise coded(
            PlanningError(_("Das Projekt ist abgeschlossen, die Aufgabe ändert sich nicht mehr.")),
            "closed",
        )


def _tasks_section(db: Session, ctx: GroupContext) -> MineSection:
    """Builds the section of the open tasks.

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: The section.
    """
    return MineSection(
        key="aufgaben",
        title=_("Offene Aufgaben"),
        template="organisation/_mine_tasks.html",
        entries=list(my_open_tasks(db, ctx)),
        empty=_("Dir ist gerade keine offene Aufgabe zugewiesen."),
    )


def _done_section(db: Session, ctx: GroupContext) -> MineSection:
    """Builds the section of the tasks finished in the last days.

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: The section.
    """
    return MineSection(
        key="erledigt",
        title=_("Kürzlich erledigt"),
        template="organisation/_mine_tasks.html",
        entries=list(my_recently_done(db, ctx)),
        empty=_("In den letzten {days} Tagen nichts erledigt.").format(days=RECENTLY_DONE_DAYS),
    )


@dataclass(frozen=True)
class MyChecklistItem:
    """A checklist item assigned to the member (#447), with its list and project.

    :param item: The item.
    :param checklist: Its checklist.
    :param project: The project of the list.
    :param checked_by: Name of who ticked it off, ``None`` while open or unknown.
    """

    item: PlanningChecklistItem
    checklist: PlanningChecklist
    project: PlanningProject
    checked_by: str | None = None


def _own_item(ctx: GroupContext) -> object:
    """Condition "checklist item assigned to the member asking".

    :param ctx: Group context of the request.
    :return: The SQL condition.
    """
    return PlanningChecklistItem.assignee_membership_id == ctx.membership.id


def my_checklist_items(db: Session, ctx: GroupContext) -> list[MyChecklistItem]:
    """Lists the checklist items assigned to the member in projects that are not over.

    Open items come first, then ticked ones, so a mistaken tick can be undone; inside both the
    order of projects, lists and items holds.

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: The items; empty without membership.
    """
    if not ctx.is_member:
        return []
    rows = db.execute(
        select(PlanningChecklistItem, PlanningChecklist, PlanningProject)
        .join(PlanningChecklist, PlanningChecklist.id == PlanningChecklistItem.checklist_id)
        .join(PlanningProject, PlanningProject.id == PlanningChecklist.project_id)
        .where(
            PlanningChecklistItem.group_id == ctx.group.id,
            _own_item(ctx),
            PlanningProject.status.not_in(CLOSED_STATUSES),
        )
        .order_by(
            PlanningChecklistItem.checked_at.is_not(None),
            PlanningProject.name,
            PlanningChecklist.position,
            PlanningChecklistItem.position,
        )
    ).all()
    names = checker_names(db, (row[0] for row in rows))
    return [
        MyChecklistItem(item, checklist, project, names.get(item.checked_by_id))
        for item, checklist, project in rows
    ]


def my_checklist_item(db: Session, ctx: GroupContext, item_id: uuid.UUID) -> MyChecklistItem:
    """Loads one checklist item assigned to the member.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param item_id: Id of the item.
    :return: The item with list and project.
    :raises LookupError: for an item of another group or another person, or without membership.
    """
    require_member(ctx)
    item = db.get(PlanningChecklistItem, item_id)
    if (
        item is None
        or item.group_id != ctx.group.id
        or item.assignee_membership_id != ctx.membership.id
    ):
        raise LookupError(item_id)
    checklist = db.get(PlanningChecklist, item.checklist_id)
    project = db.get(PlanningProject, checklist.project_id)
    return MyChecklistItem(
        item, checklist, project, checker_names(db, [item]).get(item.checked_by_id)
    )


def check_own_item_change(entry: MyChecklistItem) -> None:
    """Refuses a tick by the member on an item of a finished or cancelled project.

    :param entry: The member's item.
    :raises PlanningError: for an item of a closed project.
    """
    if entry.project.status in CLOSED_STATUSES:
        raise coded(
            PlanningError(_("Das Projekt ist abgeschlossen, die Liste ändert sich nicht mehr.")),
            "closed",
        )


def _checklist_section(db: Session, ctx: GroupContext) -> MineSection:
    """Builds the section of the member's checklist items (#447).

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: The section.
    """
    return MineSection(
        key="checklisten",
        title=_("Checklistenpunkte"),
        template="organisation/_mine_checklist_items.html",
        entries=list(my_checklist_items(db, ctx)),
        empty=_("Dir ist gerade kein Punkt einer Checkliste zugewiesen."),
    )


def _shifts_section(db: Session, ctx: GroupContext) -> MineSection:
    """Builds the section of the member's shifts and duties of the shift plan (#541).

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: The section, entries are ``shifts.MyDuty``, past ones left out.
    """
    return MineSection(
        key=SHIFTS_ANCHOR,
        title=_("Schichten"),
        template="organisation/_mine_shifts.html",
        entries=list(my_duties(db, ctx)),
        empty=_("Du bist gerade in keiner Schicht eingeteilt."),
    )


# The sections of the page in their order
SECTIONS: tuple[Callable[[Session, GroupContext], MineSection], ...] = (
    _tasks_section,
    _done_section,
    _checklist_section,
    _shifts_section,
)


def mine_sections(db: Session, ctx: GroupContext) -> list[MineSection]:
    """Builds every section of the page "Meine Aufgaben".

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: The sections in their order.
    :raises LookupError: without membership.
    """
    require_member(ctx)
    return [build(db, ctx) for build in SECTIONS]


def count_my_open_tasks(db: Session, ctx: GroupContext) -> int:
    """Counts the tasks still to do assigned to the member, for the tile.

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: The number, 0 without membership.
    """
    if not ctx.is_member:
        return 0
    return (
        db.scalar(
            select(func.count())
            .select_from(PlanningTask)
            .join(PlanningProject, PlanningProject.id == PlanningTask.project_id)
            .where(
                PlanningTask.group_id == ctx.group.id,
                _own(ctx),
                PlanningTask.status.in_(ACTIVE_TASK_STATUSES),
                PlanningProject.status.not_in(CLOSED_STATUSES),
            )
        )
        or 0
    )


def personal_tiles(db: Session, ctx: GroupContext) -> list[OverviewTile]:
    """Offers the tile "Meine Aufgaben" on the overview while tasks are open for the member.

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: The tile with the number of open tasks, empty without permission or tasks.
    """
    if not ctx.can(OWN) or not ctx.is_member:
        return []
    count = count_my_open_tasks(db, ctx)
    if not count:
        return []
    return [
        OverviewTile(
            _("Meine Aufgaben ({count})").format(count=count),
            MINE_PATH,
            permission=OWN,
            icon="check2-square",
            description=_("Aufgaben, die dir zugeteilt sind."),
            key="organisation-mine",
        )
    ]
