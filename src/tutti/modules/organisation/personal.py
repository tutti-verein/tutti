# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the organisation gives the shared lists of the core (#597): own tasks and handed-over tasks.

``PERSONAL_TASKS`` puts the open tasks of the member (``mine.my_open_tasks``) into "Alle meine
Aufgaben"; the member works on them on "Meine Aufgaben" of this module, so every entry links
there. ``HOME_BLOCKS`` shows the member's next shifts on the start page (#1365).
``TASK_TARGET`` lets another module hand a task to a project: the committee turns a task
of its minutes into a task of an open project here and keeps only a reference. Both are announced
in the ``ModuleSpec`` so no module imports another. Handing a task over needs
``organisation.schreiben``; the project must be of the group and not finished or cancelled.
"""

import uuid
from collections.abc import Collection, Mapping

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.date_limits import any_day
from tutti.display_text import shown
from tutti.error_codes import coded, passed_on
from tutti.home_blocks.kinds import LIMIT, BlockContent, HomeBlock, HomeEntry
from tutti.i18n import _, _l
from tutti.models import PlanningProject, PlanningTask
from tutti.modules.organisation.access import OWN, READ, WRITE
from tutti.modules.organisation.mine import MINE_PATH, SHIFTS_ANCHOR, my_open_tasks
from tutti.modules.organisation.service import (
    OPEN_STATUSES,
    TASK_STATUS_LABELS,
    Person,
    PlanningError,
    TaskValues,
    create_task,
    project_in_group,
    projects,
)
from tutti.modules.organisation.shifts import my_duties
from tutti.personal_tasks.kinds import (
    PersonalTask,
    PersonalTaskSource,
    TaskHandover,
    TaskProject,
    TaskReference,
    TaskTarget,
    TaskTargetError,
)

# Kind of the tasks this module creates for other modules, stored there next to the id
TASK_KIND = "organisation.task"


def _own_tasks(db: Session, ctx: GroupContext) -> list[PersonalTask]:
    """Lists the open tasks assigned to the member in projects that are not over.

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: The tasks, the next due first; each links to the section of open tasks.
    """
    return [
        PersonalTask(
            module="organisation",
            id=entry.task.id,
            title=entry.task.title,
            due_on=entry.task.due_on,
            status=entry.task.status.value,
            status_label=shown(TASK_STATUS_LABELS[entry.task.status]),
            context=entry.project.name,
            path=f"{MINE_PATH}#task-{entry.task.id}",
            overdue=entry.overdue,
        )
        for entry in my_open_tasks(db, ctx)
    ]


PERSONAL_TASKS = PersonalTaskSource(permission=OWN, tasks=_own_tasks)


def _shift_entries(db: Session, ctx: GroupContext) -> BlockContent:
    """Lists the next shifts and duties of the member for the start page (#1365).

    :param db: Database session.
    :param ctx: Group context of a member.
    :return: The next ones by day and time, and the number of all.
    """
    duties = my_duties(db, ctx)
    entries = []
    for item in duties[:LIMIT]:
        duty = item.duty
        notes = [duty.time_text, item.project.name]
        if duty.assignment is not None and duty.assignment.tentative:
            notes.append(_("vorläufig"))
        if item.overlaps:
            notes.append(_("Überschneidung"))
        entries.append(
            HomeEntry(
                label=duty.title,
                path=f"{MINE_PATH}#{SHIFTS_ANCHOR}",
                module="organisation",
                id=(duty.assignment or duty.role).id,  # type: ignore[union-attr]
                detail=" · ".join(note for note in notes if note),
                on=duty.day.day,
            )
        )
    return entries, len(duties)


HOME_BLOCKS = (
    HomeBlock(
        key="shifts",
        label=_l("Meine Schichten"),
        icon="calendar3-week",
        position=20,
        more_path=f"{MINE_PATH}#{SHIFTS_ANCHOR}",
        build=_shift_entries,
        permission=OWN,
    ),
)


def _open_projects(db: Session, ctx: GroupContext) -> list[TaskProject]:
    """Lists the projects that still take tasks.

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: Projects that are not finished or cancelled, the next event first.
    """
    return [
        TaskProject(project.id, project.name) for project in projects(db, ctx.group, OPEN_STATUSES)
    ]


def _reference(task: PlanningTask, project: PlanningProject) -> TaskReference:
    """Describes a task for a reference of another module.

    :param task: The task.
    :param project: Its project.
    :return: Label ``Title · Project`` and the anchor of the task on the project page.
    """
    return TaskReference(
        kind=TASK_KIND,
        id=task.id,
        label=f"{task.title} · {project.name}",
        path=f"/organisation/projects/{project.id}#task-{task.id}",
    )


def _accept(db: Session, ctx: GroupContext, handover: TaskHandover) -> TaskReference:
    """Creates the task of a handover in a project of the group.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the request.
    :param handover: Where it goes and what it is.
    :return: Reference to the new task.
    :raises LookupError: for a project of another group or an unknown one.
    :raises TaskTargetError: for a project that is over or a value that breaks a rule.
    """
    project = project_in_group(db, ctx.group, handover.target_id)
    if project.status not in OPEN_STATUSES:
        raise coded(
            TaskTargetError(_("Das Projekt ist abgeschlossen, es nimmt keine Aufgabe mehr an.")),
            "closed",
        )
    try:
        # The day comes from the task that is handed over, nobody enters it here
        with any_day():
            task = create_task(
                db,
                ctx.group,
                project,
                TaskValues(
                    title=handover.title,
                    description=handover.description,
                    assignee=Person(membership_id=handover.membership_id, name=handover.name),
                    due_on=handover.due_on,
                ),
            )
    except PlanningError as error:
        raise passed_on(TaskTargetError(str(error)), error) from None
    return _reference(task, project)


def _describe(
    db: Session, group_id: uuid.UUID, ids: Collection[uuid.UUID]
) -> Mapping[uuid.UUID, TaskReference]:
    """Looks up handed-over tasks of a group.

    :param db: Database session.
    :param group_id: Group of the source; tasks of other groups are never returned.
    :param ids: Ids of the tasks.
    :return: References by task id; a task that is gone is missing.
    """
    if not ids:
        return {}
    rows = db.execute(
        select(PlanningTask, PlanningProject)
        .join(PlanningProject, PlanningProject.id == PlanningTask.project_id)
        .where(PlanningTask.group_id == group_id, PlanningTask.id.in_(list(ids)))
    )
    return {task.id: _reference(task, project) for task, project in rows}


TASK_TARGET = TaskTarget(
    kind=TASK_KIND,
    permission=WRITE,
    read_permission=READ,
    projects=_open_projects,
    accept=_accept,
    describe=_describe,
)
