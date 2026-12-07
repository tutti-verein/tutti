# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON route of the schedule of a project below ``/api/v1/g/{slug}/organisation`` (#446).

``GET …/projects/{project_id}/timeline`` gives the rows of the Gantt chart with their computed
periods, so the app draws a chart of its own: work packages in their order with their tasks and
milestones below them, then the tasks and milestones without a package; each with its first and
last day, its state, the progress of a package and the date hint. Besides the rows come the
dependencies with whether they are violated, the event days, today and the range and unit of the
axis the web page would choose. The rules are those of ``timeline.py``. Reading needs the read
permission of the module (checked by the registry); a project of another group answers 404.
"""

import uuid
from datetime import date, time
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from tutti.db import DbSession
from tutti.modules.organisation.api import ProgressOut, ProjectByPath
from tutti.modules.organisation.milestone_api import DependencyIn
from tutti.modules.organisation.service import Progress
from tutti.modules.organisation.timeline import (
    RowState,
    TimelineLink,
    TimelineRow,
    TimelineScale,
    project_timeline,
)

router = APIRouter(prefix="/api/v1/g/{slug}/organisation", tags=["organisation"])


class TimelineRowOut(BaseModel):
    """One row of the schedule: a work package, task or milestone with its computed period."""

    kind: Literal["package", "task", "milestone"] = Field(
        description="`package`, `task` or `milestone`"
    )
    id: uuid.UUID
    name: str = Field(description="Name of the package or milestone, title of the task")
    level: int = Field(description="0 for packages and entries without a package, 1 inside one")
    package_id: uuid.UUID | None = Field(
        description="Work package of a task or milestone, `null` for none and for packages"
    )
    starts_on: date | None = Field(
        description=(
            "First day: of a task its first day, else its due day; of a milestone its day; of a "
            "package the day set, else the earliest day of its tasks and milestones; `null` "
            "without any"
        )
    )
    ends_on: date | None = Field(
        description=(
            "Last day, inclusive: of a task its due day, else its first day; of a package the "
            "day set, else the latest day of its tasks and milestones; `null` without any"
        )
    )
    start_time: str | None = Field(description="Time of day of the first day of a task, `HH:MM`")
    end_time: str | None = Field(
        description="Time of day of the due day of a task or of a milestone, `HH:MM`"
    )
    state: RowState = Field(
        description=(
            "`done`, `in_progress`, `open`, `overdue` (still to do and the due day has passed), "
            "`dropped` for tasks; `reached`, `open`, `overdue` for milestones; for packages "
            "`done` when all counted tasks are, `overdue` when a task is or its end has passed, "
            "`in_progress` when something is done or running, else `open`"
        )
    )
    assignee: str | None = Field(description="Responsible person of a package or task")
    progress: ProgressOut | None = Field(
        description="Finished and counted tasks of a package, `null` for tasks and milestones"
    )
    schedule_conflict: list[str] = Field(
        description="Names of unfinished predecessors that end after it begins; only a hint"
    )


class TimelineLinkOut(BaseModel):
    """A dependency between two rows, drawn as an arrow."""

    predecessor: DependencyIn = Field(description="What is waited for")
    successor: DependencyIn = Field(description="What waits")
    violated: bool = Field(
        description="The successor begins before the unfinished predecessor ends"
    )


class TimelineOut(BaseModel):
    """The schedule of a project for a Gantt chart."""

    project_id: uuid.UUID
    today: date = Field(description="Today in the time zone of the instance")
    first_day: date | None = Field(
        description=(
            "First day the chart shows: the earliest day of rows, event and planning period; "
            "`null` when nothing has a day"
        )
    )
    last_day: date | None = Field(
        description="Last day the chart shows; up to today while the project is not over"
    )
    scale: TimelineScale | None = Field(
        description=(
            "Unit of the axis the web page picks: `day` up to 31 days, `week` up to 180, "
            "`month` beyond; `null` when nothing has a day"
        )
    )
    event_starts_on: date | None = Field(description="First day of the event, `null` without")
    event_ends_on: date | None = Field(description="Last day of the event, `null` without")
    rows: list[TimelineRowOut]
    dependencies: list[TimelineLinkOut]


def _clock(value: time | None) -> str | None:
    """Writes a time of day.

    :param value: The time or ``None``.
    :return: ``HH:MM`` or ``None``.
    """
    return value.strftime("%H:%M") if value else None


def _progress(progress: Progress | None) -> ProgressOut | None:
    """Converts the progress of a package.

    :param progress: The progress or ``None``.
    :return: The answer.
    """
    if progress is None:
        return None
    return ProgressOut(
        done=progress.done, open=progress.open, total=progress.total, percent=progress.percent
    )


def row_out(row: TimelineRow) -> TimelineRowOut:
    """Converts a row of the schedule.

    :param row: The row.
    :return: The answer.
    """
    return TimelineRowOut(
        kind=row.kind.value,  # type: ignore[arg-type]
        id=row.id,
        name=row.name,
        level=row.level,
        package_id=row.package_id,
        starts_on=row.starts_on,
        ends_on=row.ends_on,
        start_time=_clock(row.start_time),
        end_time=_clock(row.end_time),
        state=row.state,
        assignee=row.assignee,
        progress=_progress(row.progress),
        schedule_conflict=list(row.late),
    )


def link_out(link: TimelineLink) -> TimelineLinkOut:
    """Converts a dependency.

    :param link: The dependency.
    :return: The answer.
    """
    return TimelineLinkOut(
        predecessor=DependencyIn(kind=link.predecessor[0], id=link.predecessor[1]),
        successor=DependencyIn(kind=link.successor[0], id=link.successor[1]),
        violated=link.violated,
    )


@router.get("/projects/{project_id}/timeline")
def get_timeline(project: ProjectByPath, db: DbSession) -> TimelineOut:
    """Gives the schedule of a project with computed periods, for a Gantt chart in the app.

    :param project: Project from the path.
    :param db: Database session of the request.
    :return: Rows, dependencies, event days and the axis.
    """
    timeline = project_timeline(db, project)
    return TimelineOut(
        project_id=project.id,
        today=timeline.day,
        first_day=timeline.first,
        last_day=timeline.last,
        scale=None if timeline.empty else timeline.scale,
        event_starts_on=timeline.event_starts_on,
        event_ends_on=timeline.event_ends_on,
        rows=[row_out(row) for row in timeline.rows],
        dependencies=[link_out(link) for link in timeline.links],
    )
