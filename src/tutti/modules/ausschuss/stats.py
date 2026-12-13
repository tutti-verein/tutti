# SPDX-License-Identifier: AGPL-3.0-or-later
"""Figures of the committee module for its start page and the statistics (#600).

Four counts: meetings of the current year, tasks still to do, those of them past their due day and
decisions of the current year. The start page shows them live (``overview_figures``), the
statistics store them every night (``stat_snapshot``) so the API of the statistics carries them
like those of the other modules. Everything only counts: who carries a task or voted how is never
part of a figure ("Statistiken zählen nur"), and what is confidential does not count: the tasks
and decisions of confidential items are left out for everybody, because a figure has no reader
with a right to look up. Meetings that were called off do not count.
"""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.i18n import _, _l
from tutti.models import (
    CommitteeDecision,
    CommitteeMeeting,
    CommitteeTask,
    Group,
    MeetingStatus,
)
from tutti.modules.ausschuss.tasks import ACTIVE_STATUSES
from tutti.modules.ausschuss.visibility import decision_query, task_query
from tutti.stats.figures import OverviewFigure, StatFigure

STAT_FIGURES: tuple[StatFigure, ...] = (
    StatFigure("ausschuss.meetings_year", _l("Sitzungen im laufenden Jahr")),
    StatFigure("ausschuss.tasks_open", _l("Offene Aufgaben aus Sitzungen")),
    StatFigure("ausschuss.tasks_overdue", _l("Überfällige Aufgaben aus Sitzungen")),
    StatFigure("ausschuss.decisions_year", _l("Beschlüsse im laufenden Jahr")),
)


def counts(db: Session, group: Group) -> dict[str, int]:
    """Counts the figures of the module for one group, the same way for page and statistics.

    :param db: Database session.
    :param group: The group.
    :return: Values by key of ``STAT_FIGURES``; nothing confidential is counted.
    """
    now = today()
    meetings = db.scalar(
        select(func.count()).where(
            CommitteeMeeting.group_id == group.id,
            CommitteeMeeting.status != MeetingStatus.CANCELLED,
            CommitteeMeeting.day >= now.replace(month=1, day=1),
            CommitteeMeeting.day < now.replace(year=now.year + 1, month=1, day=1),
        )
    )
    open_tasks, overdue_tasks = db.execute(
        task_query(group, False)
        .with_only_columns(
            func.count(),
            func.count().filter(CommitteeTask.due_on < now),
            maintain_column_froms=True,
        )
        .where(CommitteeTask.status.in_(ACTIVE_STATUSES))
    ).one()
    decisions = db.scalar(
        decision_query(group, False)
        .with_only_columns(func.count(), maintain_column_froms=True)
        .join(CommitteeMeeting, CommitteeMeeting.id == CommitteeDecision.meeting_id)
        .where(
            CommitteeDecision.year == now.year,
            CommitteeMeeting.status != MeetingStatus.CANCELLED,
        )
    )
    return {
        "ausschuss.meetings_year": meetings or 0,
        "ausschuss.tasks_open": open_tasks or 0,
        "ausschuss.tasks_overdue": overdue_tasks or 0,
        "ausschuss.decisions_year": decisions or 0,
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

    All of them are for every reader of the minutes (``ausschuss.lesen``); they count meetings,
    tasks and decisions, never people.

    :param db: Database session.
    :param group: The group.
    :return: The figures in display order.
    """
    values = counts(db, group)
    return [
        OverviewFigure(
            "ausschuss.meetings_year",
            _("Sitzungen in diesem Jahr"),
            values["ausschuss.meetings_year"],
            path="/committee/meetings",
        ),
        OverviewFigure(
            "ausschuss.tasks_open",
            _("offene Aufgaben"),
            values["ausschuss.tasks_open"],
            path="/committee/tasks",
        ),
        OverviewFigure(
            "ausschuss.tasks_overdue",
            _("überfällig"),
            values["ausschuss.tasks_overdue"],
            path="/committee/tasks?status=overdue",
        ),
        OverviewFigure(
            "ausschuss.decisions_year",
            _("Beschlüsse in diesem Jahr"),
            values["ausschuss.decisions_year"],
            path="/committee/decisions",
        ),
    ]
