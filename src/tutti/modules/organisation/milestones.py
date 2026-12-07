# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reading milestones and dependencies of the module Organisation for pages and API (#445).

A milestone is open, reached or overdue (open and its day has passed). The project page lists the
milestones with the tasks still open that lead to each: everything it waits for, directly or
through other tasks and milestones, until a finished task or a reached milestone ends the chain.
The event day of a project shows as a fixed milestone that is not stored and cannot be deleted;
the open tasks leading to it are those due on or before it.

Dates never move with a dependency (decision of 05.12.2026). A task or milestone that begins
before something it waits for ends only gets a hint naming what ends later; a finished
predecessor gives none. Writing stays in ``service.py``.
"""

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, time
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.i18n import _, _l
from tutti.models import PlanningDependency, PlanningMilestone, PlanningProject, PlanningTask
from tutti.modules.organisation.service import (
    ACTIVE_TASK_STATUSES,
    DependencyKind,
    DependencyRef,
    Node,
    PlanningError,
    milestones,
    name_of,
    node_of,
    predecessor_of,
    project_dependencies,
    successor_of,
    tasks,
)

# Name of the fixed milestone that stands for the event day of a project
EVENT_DAY_NAME = "Veranstaltungstag"


class MilestoneState(StrEnum):
    """Where a milestone stands."""

    OPEN = "open"
    REACHED = "reached"
    OVERDUE = "overdue"


MILESTONE_STATE_LABELS = {
    MilestoneState.OPEN: _l("Offen"),
    MilestoneState.REACHED: _l("Erreicht"),
    MilestoneState.OVERDUE: _l("Überfällig"),
}

type Item = PlanningTask | PlanningMilestone
# A day with an optional time of day
type Moment = tuple[date, time | None]


def milestone_state(milestone: PlanningMilestone, day: date | None = None) -> MilestoneState:
    """Tells whether a milestone is reached, still open or overdue.

    :param milestone: The milestone.
    :param day: Today, ``None`` reads the clock.
    :return: Reached when it has a day it was reached, overdue when its day has passed.
    """
    if milestone.reached_on is not None:
        return MilestoneState.REACHED
    if milestone.due_on < (day or today()):
        return MilestoneState.OVERDUE
    return MilestoneState.OPEN


def _start(item: Item) -> Moment | None:
    """Gives when a task or milestone begins: its first day, else its due day.

    :param item: Task or milestone.
    :return: Day and time, ``None`` for an undated task.
    """
    if isinstance(item, PlanningMilestone):
        return item.due_on, item.due_time
    if item.starts_on is not None:
        return item.starts_on, item.start_time
    if item.due_on is not None:
        return item.due_on, item.due_time
    return None


def _end(item: Item) -> Moment | None:
    """Gives when a task or milestone is over: its due day, else its first day.

    :param item: Task or milestone.
    :return: Day and time, ``None`` for an undated task.
    """
    if isinstance(item, PlanningMilestone):
        return item.due_on, item.due_time
    if item.due_on is not None:
        return item.due_on, item.due_time
    if item.starts_on is not None:
        return item.starts_on, item.start_time
    return None


def is_finished(item: Item) -> bool:
    """Tells whether nobody has to wait for a task or milestone any more.

    :param item: Task or milestone.
    :return: ``True`` for a task done or dropped and a milestone reached.
    """
    if isinstance(item, PlanningMilestone):
        return item.reached_on is not None
    return item.status not in ACTIVE_TASK_STATUSES


def begins_before(start: Moment, end: Moment) -> bool:
    """Tells whether a start lies before an end; on the same day only when both have a time.

    :param start: Day and time something begins.
    :param end: Day and time something it waits for is over.
    :return: ``True`` when it begins too early.
    """
    if start[0] != end[0]:
        return start[0] < end[0]
    return start[1] is not None and end[1] is not None and start[1] < end[1]


def late_predecessors(item: Item, predecessors: Iterable[Item]) -> list[str]:
    """Names what a task or milestone waits for and what is over only after it begins.

    :param item: The waiting task or milestone.
    :param predecessors: What it waits for.
    :return: Names of the unfinished predecessors that end later; empty for a finished or
        undated item.
    """
    start = _start(item)
    if start is None or is_finished(item):
        return []
    late = []
    for predecessor in predecessors:
        end = _end(predecessor)
        if end is not None and not is_finished(predecessor) and begins_before(start, end):
            late.append(name_of(predecessor))
    return late


@dataclass(frozen=True)
class Waiting:
    """One entry of "wartet auf" as pages and API show it.

    :param kind: Task or milestone.
    :param id: Its id.
    :param name: Title of the task or name of the milestone.
    :param finished: Done, dropped or reached.
    """

    kind: DependencyKind
    id: uuid.UUID
    name: str
    finished: bool

    @property
    def value(self) -> str:
        """The value of the entry in forms.

        :return: ``task:<id>`` or ``milestone:<id>``.
        """
        return f"{self.kind.value}:{self.id}"


def waiting_of(item: Item) -> Waiting:
    """Describes a predecessor for display.

    :param item: Task or milestone.
    :return: The entry.
    """
    kind, item_id = node_of(item)
    return Waiting(kind, item_id, name_of(item), is_finished(item))


@dataclass(frozen=True)
class TaskPlan:
    """What a task waits for and the hint about its dates.

    :param depends_on: What it waits for, in the order entered.
    :param late: Names of unfinished predecessors that end after it begins.
    """

    depends_on: list[Waiting] = field(default_factory=list)
    late: list[str] = field(default_factory=list)


def _load_items(db: Session, nodes: Iterable[Node]) -> dict[Node, Item]:
    """Loads tasks and milestones named as nodes, two queries at most.

    :param db: Database session.
    :param nodes: The nodes.
    :return: Task or milestone by node; missing ones are left out.
    """
    wanted = list(nodes)
    task_ids = {item_id for kind, item_id in wanted if kind == DependencyKind.TASK}
    milestone_ids = {item_id for kind, item_id in wanted if kind == DependencyKind.MILESTONE}
    found: dict[Node, Item] = {}
    if task_ids:
        for task in db.scalars(select(PlanningTask).where(PlanningTask.id.in_(task_ids))):
            found[node_of(task)] = task
    if milestone_ids:
        for milestone in db.scalars(
            select(PlanningMilestone).where(PlanningMilestone.id.in_(milestone_ids))
        ):
            found[node_of(milestone)] = milestone
    return found


def task_plans(db: Session, task_list: Sequence[PlanningTask]) -> dict[uuid.UUID, TaskPlan]:
    """Reads what several tasks wait for and their hints, in three queries at most.

    :param db: Database session.
    :param task_list: The tasks, loaded restricted to the group.
    :return: Plan by task; tasks that wait for nothing are missing.
    """
    if not task_list:
        return {}
    rows = db.scalars(
        select(PlanningDependency)
        .where(PlanningDependency.task_id.in_([task.id for task in task_list]))
        .order_by(PlanningDependency.created_at, PlanningDependency.id)
    ).all()
    items = _load_items(db, (predecessor_of(row) for row in rows))
    by_task: dict[uuid.UUID, list[Item]] = {}
    for row in rows:
        predecessor = items.get(predecessor_of(row))
        if predecessor is not None:
            by_task.setdefault(row.task_id, []).append(predecessor)  # type: ignore[arg-type]
    return {
        task.id: TaskPlan(
            depends_on=[waiting_of(each) for each in by_task[task.id]],
            late=late_predecessors(task, by_task[task.id]),
        )
        for task in task_list
        if task.id in by_task
    }


@dataclass(frozen=True)
class MilestoneView:
    """A milestone as the project page and the API show it.

    :param milestone: The stored milestone, ``None`` for the fixed event day.
    :param name: Its name.
    :param due_on: Its day.
    :param due_time: Its time of day.
    :param state: Open, reached or overdue.
    :param depends_on: What it waits for.
    :param open_tasks: Tasks still to do that lead to it, the earliest due first.
    :param late: Names of unfinished predecessors that end after its day.
    """

    milestone: PlanningMilestone | None
    name: str
    due_on: date
    due_time: time | None
    state: MilestoneState
    depends_on: list[Waiting] = field(default_factory=list)
    open_tasks: list[PlanningTask] = field(default_factory=list)
    late: list[str] = field(default_factory=list)

    @property
    def fixed(self) -> bool:
        """Whether this is the event day, which cannot be changed or deleted here.

        :return: ``True`` for the event day.
        """
        return self.milestone is None


def _due_order(task: PlanningTask) -> tuple[bool, date, time, str]:
    """Sorts tasks by due day and time, undated last.

    :param task: The task.
    :return: Sort key.
    """
    return (task.due_on is None, task.due_on or date.max, task.due_time or time.min, task.title)


def _open_leading_tasks(
    start: Node, edges: dict[Node, list[Node]], items: dict[Node, Item]
) -> list[PlanningTask]:
    """Collects the unfinished tasks a node waits for, directly or through others.

    The walk stops at finished tasks and reached milestones: what they waited for no longer holds
    anything up.

    :param start: The milestone.
    :param edges: Predecessors by waiting node.
    :param items: Tasks and milestones of the project by node.
    :return: The tasks, the earliest due first.
    """
    seen: set[Node] = {start}
    todo = [start]
    found: list[PlanningTask] = []
    while todo:
        for predecessor in edges.get(todo.pop(), ()):
            item = items.get(predecessor)
            if predecessor in seen or item is None or is_finished(item):
                continue
            seen.add(predecessor)
            todo.append(predecessor)
            if isinstance(item, PlanningTask):
                found.append(item)
    return sorted(found, key=_due_order)


def event_day_view(
    project: PlanningProject, task_list: Iterable[PlanningTask], day: date
) -> MilestoneView | None:
    """Builds the fixed milestone of the event day.

    :param project: The project.
    :param task_list: Its tasks.
    :param day: Today.
    :return: The milestone, ``None`` for a project without an event day.
    """
    event_day = project.event_starts_on
    if event_day is None:
        return None
    leading = [
        task
        for task in task_list
        if task.status in ACTIVE_TASK_STATUSES and task.due_on and task.due_on <= event_day
    ]
    return MilestoneView(
        milestone=None,
        name=EVENT_DAY_NAME,
        due_on=event_day,
        due_time=None,
        state=MilestoneState.REACHED if event_day <= day else MilestoneState.OPEN,
        open_tasks=sorted(leading, key=_due_order),
    )


def project_milestones(db: Session, project: PlanningProject) -> list[MilestoneView]:
    """Lists the milestones of a project with state, open tasks and hints, the event day included.

    :param db: Database session.
    :param project: The project, loaded restricted to the group.
    :return: Milestones by day and time; the event day before others on the same day.
    """
    day = today()
    task_list = tasks(db, project)
    stored = milestones(db, project)
    items: dict[Node, Item] = {node_of(each): each for each in [*task_list, *stored]}
    edges: dict[Node, list[Node]] = {}
    for dependency in project_dependencies(db, project.id):
        edges.setdefault(successor_of(dependency), []).append(predecessor_of(dependency))
    views = []
    for milestone in stored:
        node = node_of(milestone)
        predecessors = [items[each] for each in edges.get(node, ()) if each in items]
        views.append(
            MilestoneView(
                milestone=milestone,
                name=milestone.name,
                due_on=milestone.due_on,
                due_time=milestone.due_time,
                state=milestone_state(milestone, day),
                depends_on=[waiting_of(each) for each in predecessors],
                open_tasks=_open_leading_tasks(node, edges, items),
                late=late_predecessors(milestone, predecessors),
            )
        )
    event = event_day_view(project, task_list, day)
    if event is not None:
        views.append(event)
    return sorted(
        views, key=lambda view: (view.due_on, not view.fixed, view.due_time or time.min, view.name)
    )


def dependency_choices(
    db: Session, project: PlanningProject, exclude: Item | None = None
) -> list[Waiting]:
    """Lists what a task or milestone of a project may wait for, for the form.

    :param db: Database session.
    :param project: The project.
    :param exclude: The task or milestone being changed, which cannot wait for itself.
    :return: Milestones first, then tasks, each by day.
    """
    skip = node_of(exclude) if exclude is not None else None
    choices = [*milestones(db, project), *tasks(db, project)]
    return [waiting_of(each) for each in choices if node_of(each) != skip]


def parse_ref(value: str) -> DependencyRef:
    """Reads an entry of "wartet auf" from a form.

    :param value: ``task:<id>`` or ``milestone:<id>``.
    :return: The entry.
    :raises PlanningError: in the field ``depends_on`` for anything else.
    """
    kind, _sep, raw = value.strip().partition(":")
    try:
        return DependencyRef(DependencyKind(kind), uuid.UUID(raw))
    except ValueError:
        raise PlanningError(_("Bitte nur Einträge der Liste wählen."), "depends_on") from None
