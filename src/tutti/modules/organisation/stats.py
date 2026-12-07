# SPDX-License-Identifier: AGPL-3.0-or-later
"""Figures and charts of the organisation module for its start page and the statistics (#450).

The start page counts live what is coming (``overview_figures``): projects that are not over,
tasks still to do and those past their due day, milestones of the next 30 days and tasks finished
this month. The statistics store the same counts every night (``stat_snapshot``), plus the
projects finished this year, so the API of the statistics carries them like those of the other
modules. Two charts (``overview_charts``, #373) show the tasks falling due and the tasks finished
per month of the last twelve. Everything only counts: who did or carries a task is never part of
a figure (rule "Statistiken zählen nur"). Tasks and milestones of finished or cancelled projects
do not count as open, like on the page "Offene Aufgaben".
"""

from collections.abc import Callable, Iterable
from datetime import date, datetime, time, timedelta

from sqlalchemy import extract, func, select
from sqlalchemy.orm import Session

from tutti.clock import to_local, today
from tutti.i18n import _, _l, ngettext
from tutti.models import (
    Group,
    PlanningMilestone,
    PlanningProject,
    PlanningTask,
    ProjectStatus,
    TaskStatus,
)
from tutti.modules.organisation.service import ACTIVE_TASK_STATUSES, CLOSED_STATUSES
from tutti.stats.charts import (
    ChartSeries,
    OverviewChart,
    due_chart,
    month_labels,
    month_slot,
    month_starts,
)
from tutti.stats.figures import OverviewFigure, StatFigure

# Milestones the start page and the statistics count as coming up, in days from today
MILESTONE_DAYS = 30

STAT_FIGURES: tuple[StatFigure, ...] = (
    StatFigure("organisation.projects_open", _l("Laufende und geplante Projekte")),
    StatFigure("organisation.projects_done_year", _l("Im laufenden Jahr abgeschlossene Projekte")),
    StatFigure("organisation.tasks_open", _l("Offene Aufgaben")),
    StatFigure("organisation.tasks_overdue", _l("Überfällige Aufgaben")),
    StatFigure("organisation.milestones_next", _l("Meilensteine der nächsten 30 Tage")),
    StatFigure("organisation.tasks_done_month", _l("Im laufenden Monat erledigte Aufgaben")),
)


def _month_begin(day: date) -> datetime:
    """Gives the first moment of the local month of a day.

    :param day: A local day.
    :return: Timezone-aware timestamp of midnight on the first of its month.
    """
    return datetime.combine(day.replace(day=1), time.min).astimezone()


def counts(db: Session, group: Group) -> dict[str, int]:
    """Counts the figures of the module for one group, the same way for page and statistics.

    :param db: Database session.
    :param group: The group.
    :return: Values by key of ``STAT_FIGURES``.
    """
    now = today()
    by_status = dict(
        db.execute(
            select(PlanningProject.status, func.count())
            .where(PlanningProject.group_id == group.id)
            .group_by(PlanningProject.status)
        ).all()
    )
    done_year = db.scalar(
        select(func.count()).where(
            PlanningProject.group_id == group.id,
            PlanningProject.status == ProjectStatus.DONE,
            extract("year", PlanningProject.closed_on) == now.year,
        )
    )
    open_tasks, overdue_tasks = db.execute(
        select(
            func.count(),
            func.count().filter(PlanningTask.due_on < now),
        )
        .select_from(PlanningTask)
        .join(PlanningProject, PlanningProject.id == PlanningTask.project_id)
        .where(
            PlanningTask.group_id == group.id,
            PlanningTask.status.in_(ACTIVE_TASK_STATUSES),
            PlanningProject.status.not_in(CLOSED_STATUSES),
        )
    ).one()
    milestones = db.scalar(
        select(func.count())
        .select_from(PlanningMilestone)
        .join(PlanningProject, PlanningProject.id == PlanningMilestone.project_id)
        .where(
            PlanningMilestone.group_id == group.id,
            PlanningMilestone.reached_on.is_(None),
            PlanningMilestone.due_on >= now,
            PlanningMilestone.due_on <= now + timedelta(days=MILESTONE_DAYS),
            PlanningProject.status.not_in(CLOSED_STATUSES),
        )
    )
    done_month = db.scalar(
        select(func.count()).where(
            PlanningTask.group_id == group.id,
            PlanningTask.status == TaskStatus.DONE,
            PlanningTask.completed_at >= _month_begin(now),
        )
    )
    return {
        "organisation.projects_open": sum(
            value for key, value in by_status.items() if key not in CLOSED_STATUSES
        ),
        "organisation.projects_done_year": done_year or 0,
        "organisation.tasks_open": open_tasks or 0,
        "organisation.tasks_overdue": overdue_tasks or 0,
        "organisation.milestones_next": milestones or 0,
        "organisation.tasks_done_month": done_month or 0,
    }


def stat_snapshot(db: Session, group: Group) -> dict[str, int]:
    """Computes the snapshot figures of the module for one group, every night.

    :param db: Database session.
    :param group: The group.
    :return: Values by key, see ``counts``.
    """
    return counts(db, group)


def overview_figures(db: Session, group: Group) -> list[OverviewFigure]:
    """Counts the current figures for the start page of the module.

    All of them are for every reader of the plans (``organisation.lesen``); they count tasks and
    milestones, never people.

    :param db: Database session.
    :param group: The group.
    :return: The figures in display order.
    """
    values = counts(db, group)
    return [
        OverviewFigure(
            "organisation.projects_open",
            _("laufende und geplante Projekte"),
            values["organisation.projects_open"],
            path="/organisation/projects",
        ),
        OverviewFigure(
            "organisation.tasks_open",
            _("offene Aufgaben"),
            values["organisation.tasks_open"],
            path="/organisation/tasks",
        ),
        OverviewFigure(
            "organisation.tasks_overdue",
            _("überfällig"),
            values["organisation.tasks_overdue"],
            path="/organisation/tasks",
        ),
        OverviewFigure(
            "organisation.milestones_next",
            _("Meilensteine in {days} Tagen").format(days=MILESTONE_DAYS),
            values["organisation.milestones_next"],
        ),
        OverviewFigure(
            "organisation.tasks_done_month",
            _("diesen Monat erledigt"),
            values["organisation.tasks_done_month"],
        ),
    ]


def monthly_counts(moments: Iterable[datetime | None], starts: list[date]) -> tuple[int, ...]:
    """Counts timestamps by local month.

    :param moments: Timestamps, ``None`` ones are left out.
    :param starts: First days of the months, oldest first, without gaps.
    :return: One count per month; timestamps outside the months are left out.
    """
    result = [0] * len(starts)
    for moment in moments:
        if moment is None:
            continue
        slot = month_slot(to_local(moment).date(), starts)
        if slot is not None:
            result[slot] += 1
    return tuple(result)


def done_chart(db: Session, group: Group) -> OverviewChart:
    """Draws the tasks finished in each of the last 12 months.

    Counted by the moment the task was ticked off; a task reopened since has no such moment and
    does not count. Dropped tasks are not finished.

    :param db: Database session.
    :param group: The group.
    :return: The chart, one series.
    """
    starts = month_starts()
    moments = db.scalars(
        select(PlanningTask.completed_at).where(
            PlanningTask.group_id == group.id,
            PlanningTask.status == TaskStatus.DONE,
            PlanningTask.completed_at >= _month_begin(starts[0]),
        )
    ).all()
    short, long = month_labels(starts)
    return OverviewChart(
        key="organisation.tasks_done",
        title=_("Erledigte Aufgaben je Monat"),
        categories=short,
        details=long,
        series=(ChartSeries(_("Erledigte Aufgaben"), monthly_counts(moments, starts)),),
        note=_("Nach dem Tag, an dem die Aufgabe abgehakt wurde."),
    )


def overview_charts(
    db: Session, group: Group, may: Callable[[str | None], bool]
) -> list[OverviewChart]:
    """Draws the charts of the module: tasks falling due and tasks finished per month.

    Both are for every reader of the plans. Due tasks are those still to do in projects that are
    not over; tasks without due day are not drawn, the note says how many.

    :param db: Database session.
    :param group: The group.
    :param may: Whether the member may see a permission; ``None`` stands for the read right.
    :return: The charts in display order, empty for a member without the read right.
    """
    if not may(None):
        return []
    days = db.scalars(
        select(PlanningTask.due_on)
        .join(PlanningProject, PlanningProject.id == PlanningTask.project_id)
        .where(
            PlanningTask.group_id == group.id,
            PlanningTask.status.in_(ACTIVE_TASK_STATUSES),
            PlanningProject.status.not_in(CLOSED_STATUSES),
        )
    ).all()
    undated = sum(1 for day in days if day is None)
    note = ""
    if undated:
        note = ngettext(
            "{count} Aufgabe ohne Fälligkeit.", "{count} Aufgaben ohne Fälligkeit.", undated
        ).format(count=undated)
    return [
        due_chart(
            "organisation.tasks_due",
            _("Fällige Aufgaben"),
            days,
            _("Aufgaben"),
            path="/organisation/tasks",
            note=note,
        ),
        done_chart(db, group),
    ]
