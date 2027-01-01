# SPDX-License-Identifier: AGPL-3.0-or-later
"""Kinds of objects the planning records in the history (#442): projects, tasks and the
requests of helpers (#542), cash registers (#698) and drinks (#1005).

The events are written by ``service.py`` with every change; this file only names them for the
history pages and the API. Reading and correcting both need the permission to write the
planning (#443): the history names free-text helpers and is a tool of the organisers.
"""

from dataclasses import replace
from functools import partial

from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.history.found import named_in_group
from tutti.history.kinds import HistoryKind
from tutti.history.service import history_kind_for
from tutti.i18n import _l
from tutti.models import PlanningCashRegister, PlanningProject, PlanningTask
from tutti.modules.organisation.access import CASH, HELPERS, WRITE
from tutti.modules.organisation.cash_figures import (
    CASH_EVENTS,
    CASH_FIELDS,
    CASH_KIND,
    present_event,
)
from tutti.modules.organisation.drink_figures import (
    DRINK_AMOUNTS,
    DRINK_EVENTS,
    DRINK_FIELDS,
    DRINKS_KIND,
    present_drinks,
)
from tutti.modules.organisation.helpers import REQUEST_EVENTS, REQUEST_FIELDS, REQUEST_KIND
from tutti.modules.organisation.history_objects import (
    find_projects,
    find_requests,
    find_tasks,
)
from tutti.modules.organisation.history_text import (
    KnownNames,
    known_names,
    project_change,
    request_change,
    task_change,
)
from tutti.modules.organisation.service import (
    PROJECT_EVENTS,
    PROJECT_FIELDS,
    PROJECT_KIND,
    TASK_EVENTS,
    TASK_FIELDS,
    TASK_KIND,
)

PROJECT_HISTORY_KIND = HistoryKind(
    PROJECT_KIND,
    _l("Projekt"),
    read_permission=WRITE,
    write_permission=WRITE,
    events=PROJECT_EVENTS,
    fields=PROJECT_FIELDS,
    # Without the names of the project; the page adds them (``project_history_kind``)
    change_text=partial(project_change, KnownNames()),
    change_events=frozenset({"updated", "status"}),
    find_objects=find_projects,
)
TASK_HISTORY_KIND = HistoryKind(
    TASK_KIND,
    _l("Aufgabe"),
    read_permission=WRITE,
    write_permission=WRITE,
    events=TASK_EVENTS,
    fields=TASK_FIELDS,
    change_text=partial(task_change, KnownNames()),
    change_events=frozenset({"updated", "status", "assigned", "rescheduled"}),
    find_objects=find_tasks,
)
# Requests of helpers (#542): who changed an answer when. Reading and correcting need the right
# for the card index, the history holds no names but belongs to it
REQUEST_HISTORY_KIND = HistoryKind(
    REQUEST_KIND,
    _l("Helfer-Anfrage"),
    read_permission=HELPERS,
    write_permission=HELPERS,
    events=REQUEST_EVENTS,
    fields=REQUEST_FIELDS,
    change_text=request_change,
    change_events=frozenset({"updated", "status"}),
    find_objects=find_requests,
)
# Cash registers of events (#698): money, so only for those who see all of them
CASH_HISTORY_KIND = HistoryKind(
    CASH_KIND,
    _l("Kasse"),
    read_permission=CASH,
    write_permission=CASH,
    events=CASH_EVENTS,
    fields=CASH_FIELDS,
    amounts=frozenset({"amount", "income"}),
    present=present_event,
    find_objects=named_in_group(PlanningCashRegister.name, "/organisation/cash-registers/{}"),
)
# Drinks of an event (#1005), one history per project with the id of the project
DRINKS_HISTORY_KIND = HistoryKind(
    DRINKS_KIND,
    _l("Getränke"),
    read_permission=CASH,
    write_permission=CASH,
    events=DRINK_EVENTS,
    fields=DRINK_FIELDS,
    amounts=DRINK_AMOUNTS,
    present=present_drinks,
    core_events=("correction",),
    find_objects=named_in_group(PlanningProject.name, "/organisation/projects/{}/drinks"),
)


def project_history_kind(db: Session, ctx: GroupContext, project: PlanningProject) -> HistoryKind:
    """Gives the kind for the history page of a project, with the names it may show (#1258).

    :param db: Database session.
    :param ctx: Group context.
    :param project: The project.
    :return: The kind.
    :raises HTTPException: 404 when the group has no such history, 403 without the permission.
    """
    kind = history_kind_for(ctx, PROJECT_KIND)
    return replace(kind, change_text=partial(project_change, known_names(db, project)))


def task_history_kind(db: Session, ctx: GroupContext, task: PlanningTask) -> HistoryKind:
    """Gives the kind for the history page of a task, with the names it may show (#1258).

    :param db: Database session.
    :param ctx: Group context.
    :param task: The task.
    :return: The kind.
    :raises HTTPException: 404 when the group has no such history, 403 without the permission.
    """
    kind = history_kind_for(ctx, TASK_KIND)
    project = db.get_one(PlanningProject, task.project_id)
    return replace(kind, change_text=partial(task_change, known_names(db, project)))
