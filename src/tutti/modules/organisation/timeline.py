# SPDX-License-Identifier: AGPL-3.0-or-later
"""The schedule of a project as rows over time, for the Gantt chart, its PDF and the API (#446).

A project becomes a list of rows: each work package in its order with its tasks and milestones
below it (indented), then the tasks and milestones without a package. Every row carries the
period it covers, computed the same way everywhere:

- a task runs from its first day to its due day; with only one of them it lasts that day; a task
  without either has no bar,
- a milestone is its day,
- a work package runs over the days set by hand, else over the days of its tasks and milestones
  (``service.package_period``, computed here from the rows already loaded).

Each row has a state the chart draws as fill and pattern, not by colour alone: done, in progress,
open, overdue (open and its due day has passed) and dropped for tasks, reached, open and overdue
for milestones; a package is done when all its counted tasks are, overdue when one of them is or
its end has passed. Dependencies (#445) become links from the end of what is waited for to the
start of what waits; a link is violated when the waiting end begins before the unfinished
predecessor ends (``milestones.late_predecessors``, the same rule as ``schedule_conflict``).

The time axis shows days, weeks or months; ``auto_scale`` picks one by the length of the
project. The start page of the module shows every project that is not over yet as one row
(``overview``). Nothing here draws or writes: ``gantt.py`` draws the SVG, ``timeline_pdf.py``
the PDF, ``timeline_api.py`` gives the rows as JSON.
"""

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, time, timedelta
from enum import StrEnum

from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.i18n import _, _l
from tutti.models import (
    PlanningMilestone,
    PlanningPackage,
    PlanningProject,
    PlanningTask,
    ProjectStatus,
    TaskStatus,
)
from tutti.modules.organisation.milestones import (
    MilestoneState,
    late_predecessors,
    milestone_state,
)
from tutti.modules.organisation.service import (
    PROJECT_STATUS_LABELS,
    DependencyKind,
    Node,
    Progress,
    ProjectRow,
    milestones,
    node_of,
    packages,
    predecessor_of,
    project_dependencies,
    successor_of,
    tasks,
)
from tutti.modules.organisation.tasks import progress_from

# Projects up to this many days are drawn in days, up to ``WEEKS_UP_TO`` in weeks, longer ones
# in months: a day stays wide enough to read on a phone, a month chart fits a year on a page
DAYS_UP_TO = 31
WEEKS_UP_TO = 180
# Longest axis: five years cover any club project; a longer span is a mistyped year
MAX_AXIS_DAYS = 5 * 366
# Days outside this range are drawn at its edge, so adding a day never overflows
EARLIEST = date(1000, 1, 1)
LATEST = date(9000, 12, 31)


class TimelineScale(StrEnum):
    """Unit of the time axis."""

    DAY = "day"
    WEEK = "week"
    MONTH = "month"


SCALE_LABELS = {
    TimelineScale.DAY: _l("Tage"),
    TimelineScale.WEEK: _l("Wochen"),
    TimelineScale.MONTH: _l("Monate"),
}


class RowKind(StrEnum):
    """What a row of the schedule stands for."""

    PACKAGE = "package"
    TASK = "task"
    MILESTONE = "milestone"
    PROJECT = "project"


class RowState(StrEnum):
    """Where a row stands, drawn as fill and pattern."""

    DONE = "done"
    IN_PROGRESS = "in_progress"
    OPEN = "open"
    OVERDUE = "overdue"
    DROPPED = "dropped"
    REACHED = "reached"


ROW_STATE_LABELS = {
    RowState.DONE: _l("Erledigt"),
    RowState.IN_PROGRESS: _l("In Arbeit"),
    RowState.OPEN: _l("Offen"),
    RowState.OVERDUE: _l("Überfällig"),
    RowState.DROPPED: _l("Entfällt"),
    RowState.REACHED: _l("Erreicht"),
}

ROW_KIND_LABELS = {
    RowKind.PACKAGE: _l("Arbeitspaket"),
    RowKind.TASK: _l("Aufgabe"),
    RowKind.MILESTONE: _l("Meilenstein"),
    RowKind.PROJECT: _l("Projekt"),
}


@dataclass(frozen=True)
class TimelineRow:
    """One row of the schedule.

    :param kind: Package, task, milestone or (overview) project.
    :param id: Id of the package, task, milestone or project.
    :param name: Its name or title.
    :param level: 0 for packages, projects and items without a package, 1 inside a package.
    :param starts_on: First day, ``None`` when nothing gives one.
    :param ends_on: Last day (inclusive), ``None`` like ``starts_on``.
    :param state: Where it stands.
    :param package_id: Work package of a task or milestone, ``None`` for none.
    :param assignee: Responsible person or project lead, may be ``None``.
    :param progress: Finished and counted tasks of a package or project, ``None`` otherwise.
    :param start_time: Time of day of the first day of a task, ``None`` without one.
    :param end_time: Time of day of the due day of a task or of a milestone.
    :param late: Names of unfinished predecessors that end after it begins.
    :param event_starts_on: Overview only: first event day of the project.
    :param status_label: German status shown in table and tooltip.
    """

    kind: RowKind
    id: uuid.UUID
    name: str
    level: int
    starts_on: date | None
    ends_on: date | None
    state: RowState
    package_id: uuid.UUID | None = None
    assignee: str | None = None
    progress: Progress | None = None
    start_time: time | None = None
    end_time: time | None = None
    late: tuple[str, ...] = ()
    event_starts_on: date | None = None
    status_label: str = ""

    @property
    def node(self) -> Node | None:
        """The row as a node of the dependency graph.

        :return: Kind and id for tasks and milestones, ``None`` for other rows.
        """
        if self.kind == RowKind.TASK:
            return node_key(RowKind.TASK, self.id)
        if self.kind == RowKind.MILESTONE:
            return node_key(RowKind.MILESTONE, self.id)
        return None

    @property
    def dated(self) -> bool:
        """Whether the row has a bar.

        :return: ``True`` with a period.
        """
        return self.starts_on is not None and self.ends_on is not None


@dataclass(frozen=True)
class TimelineLink:
    """A dependency drawn as an arrow.

    :param predecessor: What is waited for (kind and id).
    :param successor: What waits.
    :param violated: The successor begins before the unfinished predecessor ends.
    """

    predecessor: Node
    successor: Node
    violated: bool


@dataclass(frozen=True)
class Timeline:
    """The schedule of a project or the overview of the projects.

    :param rows: The rows in display order.
    :param links: Dependencies between rows of the chart.
    :param first: First day of the axis, ``None`` when no row has a day.
    :param last: Last day of the axis (inclusive), ``None`` like ``first``.
    :param day: Today.
    :param scale: Unit of the axis chosen by the length (``auto_scale``).
    :param event_starts_on: First event day of the project, ``None`` without one.
    :param event_ends_on: Last event day, ``None`` without one.
    """

    rows: list[TimelineRow]
    links: list[TimelineLink]
    first: date | None
    last: date | None
    day: date
    scale: TimelineScale
    event_starts_on: date | None = None
    event_ends_on: date | None = None

    @property
    def empty(self) -> bool:
        """Whether there is nothing to draw.

        :return: ``True`` when no row has a day.
        """
        return self.first is None


def node_key(kind: RowKind, item_id: uuid.UUID) -> Node:
    """Names a task or milestone row as a node like ``service.node_of``.

    :param kind: ``RowKind.TASK`` or ``RowKind.MILESTONE``.
    :param item_id: Its id.
    :return: The node.
    """
    return DependencyKind(kind.value), item_id


def auto_scale(first: date | None, last: date | None) -> TimelineScale:
    """Picks the unit of the axis by the length of the period.

    :param first: First day.
    :param last: Last day.
    :return: Days up to a month, weeks up to half a year, months beyond.
    """
    if first is None or last is None:
        return TimelineScale.WEEK
    days = (last - first).days + 1
    if days <= DAYS_UP_TO:
        return TimelineScale.DAY
    if days <= WEEKS_UP_TO:
        return TimelineScale.WEEK
    return TimelineScale.MONTH


def parse_scale(value: str | None) -> TimelineScale | None:
    """Reads a chosen scale from the query string.

    :param value: ``day``, ``week``, ``month``; anything else means automatic.
    :return: The scale, ``None`` for automatic.
    """
    try:
        return TimelineScale(value) if value else None
    except ValueError:
        return None


def task_state(task: PlanningTask, day: date) -> RowState:
    """Gives the state of a task for the chart.

    :param task: The task.
    :param day: Today.
    :return: Done, dropped, overdue (still to do and its due day has passed), in progress, open.
    """
    if task.status == TaskStatus.DONE:
        return RowState.DONE
    if task.status == TaskStatus.DROPPED:
        return RowState.DROPPED
    if task.due_on is not None and task.due_on < day:
        return RowState.OVERDUE
    if task.status == TaskStatus.IN_PROGRESS:
        return RowState.IN_PROGRESS
    return RowState.OPEN


def task_period(task: PlanningTask) -> tuple[date | None, date | None]:
    """Gives the days a task covers.

    :param task: The task.
    :return: First and last day; one day with only one of them; ``(None, None)`` without both.
    """
    first = task.starts_on or task.due_on
    last = task.due_on or task.starts_on
    return first, last


MILESTONE_ROW_STATES = {
    MilestoneState.REACHED: RowState.REACHED,
    MilestoneState.OPEN: RowState.OPEN,
    MilestoneState.OVERDUE: RowState.OVERDUE,
}


def package_state(
    progress: Progress, own_tasks: Sequence[PlanningTask], ends_on: date | None, day: date
) -> RowState:
    """Gives the state of a work package from its tasks.

    :param progress: Finished and counted tasks of the package.
    :param own_tasks: Its tasks.
    :param ends_on: Its last day, set or computed.
    :param day: Today.
    :return: Done when every counted task is; overdue when a task is or its end has passed;
        in progress when something is done or running; open otherwise.
    """
    if progress.total and progress.done == progress.total:
        return RowState.DONE
    states = {task_state(task, day) for task in own_tasks}
    if RowState.OVERDUE in states or (ends_on is not None and ends_on < day and progress.open):
        return RowState.OVERDUE
    if progress.done or RowState.IN_PROGRESS in states:
        return RowState.IN_PROGRESS
    return RowState.OPEN


def _start_order(row: TimelineRow) -> tuple[bool, date, int, str]:
    """Sorts rows inside a package: by first day, undated last, milestones after tasks.

    :param row: The row.
    :return: Sort key.
    """
    return (
        row.starts_on is None,
        row.starts_on or date.max,
        row.kind == RowKind.MILESTONE,
        row.name.lower(),
    )


def _task_row(task: PlanningTask, day: date, level: int, late: Sequence[str] = ()) -> TimelineRow:
    """Builds the row of a task.

    :param task: The task.
    :param day: Today.
    :param level: Indentation.
    :param late: Names of predecessors that end later.
    :return: The row.
    """
    first, last = task_period(task)
    state = task_state(task, day)
    return TimelineRow(
        kind=RowKind.TASK,
        id=task.id,
        name=task.title,
        level=level,
        starts_on=first,
        ends_on=last,
        state=state,
        package_id=task.package_id,
        assignee=task.assignee_name,
        start_time=task.start_time if task.starts_on else None,
        end_time=task.due_time if task.due_on else None,
        late=tuple(late),
        status_label=str(ROW_STATE_LABELS[state]),
    )


def _milestone_row(
    milestone: PlanningMilestone, day: date, level: int, late: Sequence[str] = ()
) -> TimelineRow:
    """Builds the row of a milestone.

    :param milestone: The milestone.
    :param day: Today.
    :param level: Indentation.
    :param late: Names of predecessors that end later.
    :return: The row.
    """
    state = MILESTONE_ROW_STATES[milestone_state(milestone, day)]
    return TimelineRow(
        kind=RowKind.MILESTONE,
        id=milestone.id,
        name=milestone.name,
        level=level,
        starts_on=milestone.due_on,
        ends_on=milestone.due_on,
        state=state,
        package_id=milestone.package_id,
        end_time=milestone.due_time,
        late=tuple(late),
        status_label=str(ROW_STATE_LABELS[state]),
    )


def _package_row(
    package: PlanningPackage,
    children: Sequence[TimelineRow],
    own_tasks: Sequence[PlanningTask],
    day: date,
) -> TimelineRow:
    """Builds the row of a work package from its children.

    :param package: The package.
    :param children: Rows of its tasks and milestones.
    :param own_tasks: Its tasks, for the progress.
    :param day: Today.
    :return: The row; its period is set by hand or spans the days of its children.
    """
    days = [each for row in children for each in (row.starts_on, row.ends_on) if each is not None]
    first = package.starts_on or (min(days) if days else None)
    last = package.ends_on or (max(days) if days else None)
    if first is not None and last is None:
        last = first
    if last is not None and first is None:
        first = last
    if first is not None and last is not None and last < first:
        first, last = last, first
    progress = progress_from(own_tasks)
    state = package_state(progress, own_tasks, last, day)
    return TimelineRow(
        kind=RowKind.PACKAGE,
        id=package.id,
        name=package.name,
        level=0,
        starts_on=first,
        ends_on=last,
        state=state,
        assignee=package.assignee_name,
        progress=progress,
        status_label=(
            _("{done} von {total} erledigt").format(done=progress.done, total=progress.total)
            if progress.total
            else str(ROW_STATE_LABELS[state])
        ),
    )


def bounded(day: date) -> date:
    """Moves a day into the range a chart can draw.

    Forms and the API take any year from 1 to 9999, so a typo like ``0026`` must not make the
    axis span two thousand years or overflow when a day is added.

    :param day: The day.
    :return: The day, at least ``EARLIEST`` and at most ``LATEST``.
    """
    return min(max(day, EARLIEST), LATEST)


def next_day(day: date) -> date:
    """Gives the day after a day of a row, for the right edge of its bar.

    :param day: The last day of a row.
    :return: The following day, kept inside the range a chart can draw.
    """
    return bounded(day) + timedelta(days=1)


def axis_range(
    days: Iterable[date | None], day: date, include_today: bool
) -> tuple[date | None, date | None]:
    """Gives the first and last day of the axis.

    A span longer than ``MAX_AXIS_DAYS`` (a mistyped year) is cut to a window around the
    middle day, so the chart stays drawable; rows outside it end at the edge.

    :param days: Every day the chart shows (rows, event days, planning period).
    :param day: Today.
    :param include_today: Stretch the axis to today, for projects that are not over.
    :return: First and last day, ``(None, None)`` without any day.
    """
    known = sorted(bounded(each) for each in days if each is not None)
    if not known:
        return None, None
    if include_today:
        known = sorted([*known, day])
    first, last = known[0], known[-1]
    if (last - first).days > MAX_AXIS_DAYS:
        middle = known[len(known) // 2]
        first = max(first, middle - timedelta(days=MAX_AXIS_DAYS // 2))
        last = min(last, first + timedelta(days=MAX_AXIS_DAYS))
        first = max(known[0], last - timedelta(days=MAX_AXIS_DAYS))
    return first, last


def project_timeline(db: Session, project: PlanningProject, day: date | None = None) -> Timeline:
    """Builds the schedule of a project.

    :param db: Database session.
    :param project: The project, loaded restricted to the group.
    :param day: Today, ``None`` reads the clock.
    :return: Rows, links, axis range and the scale that fits.
    """
    day = day or today()
    task_list = tasks(db, project)
    stored = milestones(db, project)
    items: dict[Node, PlanningTask | PlanningMilestone] = {
        node_of(each): each for each in [*task_list, *stored]
    }
    edges: dict[Node, list[Node]] = {}
    for dependency in project_dependencies(db, project.id):
        edges.setdefault(successor_of(dependency), []).append(predecessor_of(dependency))

    def late_of(item: PlanningTask | PlanningMilestone) -> list[str]:
        """Names the predecessors of an item that end after it begins.

        :param item: Task or milestone.
        :return: Names.
        """
        return late_predecessors(
            item, [items[n] for n in edges.get(node_of(item), ()) if n in items]
        )

    by_package: dict[uuid.UUID | None, list[TimelineRow]] = {}
    tasks_by_package: dict[uuid.UUID | None, list[PlanningTask]] = {}
    for task in task_list:
        level = 1 if task.package_id else 0
        by_package.setdefault(task.package_id, []).append(
            _task_row(task, day, level, late_of(task))
        )
        tasks_by_package.setdefault(task.package_id, []).append(task)
    for milestone in stored:
        level = 1 if milestone.package_id else 0
        by_package.setdefault(milestone.package_id, []).append(
            _milestone_row(milestone, day, level, late_of(milestone))
        )
    rows: list[TimelineRow] = []
    for package in packages(db, project):
        children = sorted(by_package.get(package.id, []), key=_start_order)
        rows.append(_package_row(package, children, tasks_by_package.get(package.id, []), day))
        rows.extend(children)
    rows.extend(sorted(by_package.get(None, []), key=_start_order))

    links = []
    for successor, predecessors in edges.items():
        if successor not in items:
            continue
        for predecessor in predecessors:
            if predecessor not in items:
                continue
            violated = bool(late_predecessors(items[successor], [items[predecessor]]))
            links.append(TimelineLink(predecessor, successor, violated))
    first, last = axis_range(
        [
            *(each for row in rows for each in (row.starts_on, row.ends_on)),
            project.event_starts_on,
            project.event_ends_on,
            project.starts_on,
            project.ends_on,
        ],
        day,
        include_today=project.status not in (ProjectStatus.DONE, ProjectStatus.CANCELLED),
    )
    return Timeline(
        rows=rows,
        links=links,
        first=first,
        last=last,
        day=day,
        scale=auto_scale(first, last),
        event_starts_on=project.event_starts_on,
        event_ends_on=project.event_ends_on or project.event_starts_on,
    )


def _project_state(project: PlanningProject, progress: Progress, day: date) -> RowState:
    """Gives the state of a project for the overview.

    :param project: The project.
    :param progress: Its tasks.
    :param day: Today.
    :return: In progress while running or partly done, overdue when its end has passed, open.
    """
    end = project.ends_on or project.event_ends_on or project.event_starts_on
    if end is not None and end < day:
        return RowState.OVERDUE
    if project.status == ProjectStatus.RUNNING or progress.done:
        return RowState.IN_PROGRESS
    return RowState.OPEN


def overview(entries: Sequence[ProjectRow], day: date | None = None) -> Timeline:
    """Builds the overview of projects, one row per project, for the start page of the module.

    A project covers its planning period, else its event days; its event day shows as a
    milestone in the row.

    :param entries: The projects with their progress (``service.project_rows``).
    :param day: Today, ``None`` reads the clock.
    :return: The overview, without links.
    """
    day = day or today()
    rows = []
    for entry in entries:
        project = entry.project
        first = project.starts_on or project.event_starts_on
        last = project.ends_on or project.event_ends_on or project.event_starts_on
        if first is None and last is not None:
            first = last
        if last is None and first is not None:
            last = first
        if first is not None and last is not None and last < first:
            first, last = last, first
        rows.append(
            TimelineRow(
                kind=RowKind.PROJECT,
                id=project.id,
                name=project.name,
                level=0,
                starts_on=first,
                ends_on=last,
                state=_project_state(project, entry.progress, day),
                assignee=project.lead_name,
                progress=entry.progress,
                event_starts_on=project.event_starts_on,
                status_label=str(PROJECT_STATUS_LABELS[project.status]),
            )
        )
    first, last = axis_range(
        [each for row in rows for each in (row.starts_on, row.ends_on)], day, include_today=True
    )
    return Timeline(
        rows=rows, links=[], first=first, last=last, day=day, scale=auto_scale(first, last)
    )
