# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reading the tasks of the module Organisation for pages and API (#444).

A project shows its tasks grouped by work package, each package with its progress, the tasks in
the order the organisers set. Filters narrow it by person, status and "überfällig". The overview
"Alle offenen Aufgaben" lists the tasks still to do across all current projects, grouped by the
responsible person, so the organisers see who carries how much. Writing stays in ``service.py``.

A person is a membership or a free-text name. Filters and groups key them as ``m:<membership
id>`` or ``n:<name>``; ``none`` stands for tasks nobody is responsible for.
"""

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, time

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.i18n import _
from tutti.models import (
    Group,
    ObjectEvent,
    PlanningPackage,
    PlanningProject,
    PlanningTask,
    TaskPriority,
    TaskStatus,
)
from tutti.modules.organisation.milestones import TaskPlan, task_plans
from tutti.modules.organisation.service import (
    ACTIVE_TASK_STATUSES,
    CLOSED_STATUSES,
    NOBODY,
    TASK_STATUS_FILTERS,
    Progress,
    packages,
    task_notes,
)

# Higher priority first among tasks due at the same time
PRIORITY_ORDER = {TaskPriority.HIGH: 0, TaskPriority.NORMAL: 1, TaskPriority.LOW: 2}


def person_key(membership_id: uuid.UUID | None, name: str | None) -> str:
    """Builds the key of a responsible person for filters and groups.

    :param membership_id: Membership, if a member is responsible.
    :param name: Stored name.
    :return: ``m:<id>``, ``n:<name>`` or ``none``.
    """
    if membership_id is not None:
        return f"m:{membership_id}"
    if name:
        return f"n:{name}"
    return NOBODY


def is_overdue(task: PlanningTask, day: date | None = None) -> bool:
    """Tells whether a task still to do is past its due day.

    :param task: The task.
    :param day: Today, ``None`` reads the clock.
    :return: ``True`` for an open or running task due before today.
    """
    return (
        task.status in ACTIVE_TASK_STATUSES
        and task.due_on is not None
        and task.due_on < (day or today())
    )


def due_order(task: PlanningTask) -> tuple[bool, date, time, int, str]:
    """Sort key "next due first": day, time, priority, title; undated last.

    :param task: The task.
    :return: The key.
    """
    return (
        task.due_on is None,
        task.due_on or date.min,
        task.due_time or time.min,
        PRIORITY_ORDER.get(task.priority, 1),
        task.title.lower(),
    )


@dataclass(frozen=True)
class TaskFilter:
    """Filters of the tasks of a project, as chosen on the page or in the API.

    :param person: Key of a person (``person_key``), empty for everybody.
    :param status: Key of ``TASK_STATUS_FILTERS``, empty for every status.
    :param overdue: Only tasks past their due day.
    """

    person: str = ""
    status: str = ""
    overdue: bool = False

    @property
    def active(self) -> bool:
        """Tells whether any filter narrows the list.

        :return: ``True`` when something is chosen.
        """
        return bool(self.person or self.status or self.overdue)

    def matches(self, task: PlanningTask, day: date) -> bool:
        """Tells whether a task passes the filters.

        :param task: The task.
        :param day: Today.
        :return: ``True`` when it is shown.
        """
        if self.person and person_key(task.assignee_membership_id, task.assignee_name) != (
            self.person
        ):
            return False
        if self.status == "open" and task.status not in ACTIVE_TASK_STATUSES:
            return False
        if self.status in ("done", "dropped") and task.status != TaskStatus(self.status):
            return False
        return not (self.overdue and not is_overdue(task, day))


def task_filter(person: str = "", status: str = "", overdue: bool = False) -> TaskFilter:
    """Builds a filter from sent values; unknown statuses count as none.

    :param person: Key of a person.
    :param status: Key of ``TASK_STATUS_FILTERS``.
    :param overdue: Only overdue tasks.
    :return: The filter.
    """
    return TaskFilter(
        person=person.strip()[:250],
        status=status if status in TASK_STATUS_FILTERS else "",
        overdue=overdue,
    )


def progress_from(tasks: Iterable[PlanningTask]) -> Progress:
    """Counts finished and counted tasks; dropped ones do not count.

    :param tasks: The tasks.
    :return: The progress.
    """
    counted = [task for task in tasks if task.status != TaskStatus.DROPPED]
    return Progress(sum(task.status == TaskStatus.DONE for task in counted), len(counted))


@dataclass(frozen=True)
class PackageGroup:
    """A work package with its tasks as the project page shows it.

    :param package: The package, ``None`` for the tasks without one.
    :param tasks: Its tasks that pass the filters, in their order.
    :param progress: Progress over all its tasks, filtered or not.
    :param count: Number of all its tasks.
    """

    package: PlanningPackage | None
    tasks: list[PlanningTask]
    progress: Progress
    count: int


@dataclass(frozen=True)
class TaskBoard:
    """The tasks of a project grouped by package, filtered (#444).

    :param groups: Packages in their order, then the tasks without package (only when there are
        any).
    :param people: Persons named by the tasks, key and label, for the filter.
    :param notes: Notes by task, the newest first.
    :param total: Tasks of the project.
    :param shown: Tasks that pass the filters.
    :param day: Today, for "überfällig".
    :param plans: What the shown tasks wait for and their date hints (#445), by task.
    """

    groups: list[PackageGroup]
    people: list[tuple[str, str]]
    notes: dict[uuid.UUID, list[ObjectEvent]] = field(default_factory=dict)
    total: int = 0
    shown: int = 0
    day: date = date.min
    plans: dict[uuid.UUID, TaskPlan] = field(default_factory=dict)


def people_of(tasks: Iterable[PlanningTask]) -> list[tuple[str, str]]:
    """Lists the persons named by tasks, for the person filter.

    :param tasks: The tasks.
    :return: Key and label by label; "Niemand zuständig" last when a task has nobody.
    """
    found: dict[str, str] = {}
    for task in tasks:
        key = person_key(task.assignee_membership_id, task.assignee_name)
        found.setdefault(key, task.assignee_name or _("Niemand zuständig"))
    return sorted(found.items(), key=lambda item: (item[0] == NOBODY, item[1].lower()))


def task_board(
    db: Session, group: Group, project: PlanningProject, chosen: TaskFilter | None = None
) -> TaskBoard:
    """Groups the tasks of a project by work package and applies the filters.

    :param db: Database session.
    :param group: Group of the request.
    :param project: The project, loaded with ``project_in_group``.
    :param chosen: Filters, ``None`` for none.
    :return: The board; packages without matching tasks stay listed while no filter is chosen.
    """
    chosen = chosen or TaskFilter()
    day = today()
    rows = db.scalars(
        select(PlanningTask)
        .where(PlanningTask.project_id == project.id)
        .order_by(PlanningTask.position, PlanningTask.title)
    ).all()
    by_package: dict[uuid.UUID | None, list[PlanningTask]] = {}
    for task in rows:
        by_package.setdefault(task.package_id, []).append(task)
    groups = []
    for package in [*packages(db, project), None]:
        own = by_package.get(package.id if package else None, [])
        if package is None and not own:
            continue
        shown = [task for task in own if chosen.matches(task, day)]
        if chosen.active and not shown:
            continue
        groups.append(PackageGroup(package, shown, progress_from(own), len(own)))
    shown_tasks = [task for each in groups for task in each.tasks]
    shown_ids = [task.id for task in shown_tasks]
    return TaskBoard(
        groups=groups,
        people=people_of(rows),
        notes=task_notes(db, group, shown_ids),
        total=len(rows),
        shown=len(shown_ids),
        day=day,
        plans=task_plans(db, shown_tasks),
    )


def project_tasks(
    db: Session, project: PlanningProject, chosen: TaskFilter | None = None
) -> list[PlanningTask]:
    """Lists the tasks of a project in the order of the page: package order, then position.

    :param db: Database session.
    :param project: The project.
    :param chosen: Filters, ``None`` for none.
    :return: The tasks passing the filters; those without package last.
    """
    chosen = chosen or TaskFilter()
    day = today()
    order = {package.id: index for index, package in enumerate(packages(db, project))}
    rows = db.scalars(select(PlanningTask).where(PlanningTask.project_id == project.id)).all()
    return sorted(
        (task for task in rows if chosen.matches(task, day)),
        key=lambda task: (
            task.package_id is None,
            order.get(task.package_id, 0) if task.package_id else 0,
            task.position,
            task.title.lower(),
        ),
    )


@dataclass(frozen=True)
class OpenTask:
    """A task still to do with the project it belongs to.

    :param task: The task.
    :param project: Its project.
    :param overdue: Past its due day.
    """

    task: PlanningTask
    project: PlanningProject
    overdue: bool


@dataclass(frozen=True)
class PersonTasks:
    """The tasks still to do of one responsible person, for the overview.

    :param key: Key of the person (``person_key``).
    :param label: Name, or "Niemand zuständig".
    :param tasks: Their tasks, the next due first.
    """

    key: str
    label: str
    tasks: list[OpenTask]

    @property
    def overdue(self) -> int:
        """Counts the tasks past their due day.

        :return: The number.
        """
        return sum(entry.overdue for entry in self.tasks)


def open_tasks(db: Session, group: Group, where: Sequence[object] = ()) -> list[OpenTask]:
    """Lists the tasks still to do in the projects of a group that are not over.

    :param db: Database session.
    :param group: The group.
    :param where: Further conditions on ``PlanningTask``.
    :return: The tasks, the next due first.
    """
    day = today()
    rows = db.execute(
        select(PlanningTask, PlanningProject)
        .join(PlanningProject, PlanningProject.id == PlanningTask.project_id)
        .where(
            PlanningTask.group_id == group.id,
            PlanningTask.status.in_(ACTIVE_TASK_STATUSES),
            PlanningProject.status.not_in(CLOSED_STATUSES),
            *where,
        )
    ).all()
    entries = [OpenTask(task, project, is_overdue(task, day)) for task, project in rows]
    return sorted(
        entries,
        key=lambda entry: (due_order(entry.task), entry.project.name.lower(), entry.task.id),
    )


def open_tasks_by_person(db: Session, group: Group) -> list[PersonTasks]:
    """Groups the tasks still to do of all current projects by the responsible person (#444).

    :param db: Database session.
    :param group: The group.
    :return: Persons with the most tasks first, then by name; tasks without anybody last.
    """
    by_person: dict[str, PersonTasks] = {}
    for entry in open_tasks(db, group):
        task = entry.task
        key = person_key(task.assignee_membership_id, task.assignee_name)
        if key not in by_person:
            by_person[key] = PersonTasks(key, task.assignee_name or _("Niemand zuständig"), [])
        by_person[key].tasks.append(entry)
    return sorted(
        by_person.values(),
        key=lambda person: (person.key == NOBODY, -len(person.tasks), person.label.lower()),
    )
