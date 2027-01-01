# SPDX-License-Identifier: AGPL-3.0-or-later
"""Names and pages of the objects of the planning for the change log of the group (#1458)."""

import uuid
from collections.abc import Collection
from dataclasses import replace
from functools import partial

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.history.found import FoundObject, FoundObjects, found_rows, short_name
from tutti.history.kinds import HistoryKind
from tutti.models import PlanningProject, PlanningRequest, PlanningTask
from tutti.modules.organisation.history_text import (
    known_names_of,
    project_change,
    task_change,
)


def find_projects(
    db: Session, ctx: GroupContext, kind: HistoryKind, ids: Collection[uuid.UUID]
) -> FoundObjects:
    """Finds projects of the group, each with the names its history may show.

    :param db: Database session.
    :param ctx: Group context.
    :param kind: The kind.
    :param ids: Their ids.
    :return: The projects by id.
    """
    rows = db.execute(
        select(PlanningProject.id, PlanningProject.name).where(
            PlanningProject.group_id == ctx.group.id, PlanningProject.id.in_(ids)
        )
    ).all()
    names = known_names_of(db, ctx.group.id, [row.id for row in rows])
    return {
        row.id: FoundObject(
            short_name(row.name),
            f"/organisation/projects/{row.id}",
            replace(kind, change_text=partial(project_change, names[row.id])),
        )
        for row in rows
    }


def find_tasks(
    db: Session, ctx: GroupContext, kind: HistoryKind, ids: Collection[uuid.UUID]
) -> FoundObjects:
    """Finds tasks of the group, each with the names its history may show.

    :param db: Database session.
    :param ctx: Group context.
    :param kind: The kind.
    :param ids: Their ids.
    :return: The tasks by id.
    """
    rows = db.execute(
        select(PlanningTask.id, PlanningTask.title, PlanningTask.project_id)
        .join(PlanningProject, PlanningProject.id == PlanningTask.project_id)
        .where(PlanningProject.group_id == ctx.group.id, PlanningTask.id.in_(ids))
    ).all()
    names = known_names_of(db, ctx.group.id, {row.project_id for row in rows})
    return {
        row.id: FoundObject(
            short_name(row.title),
            f"/organisation/tasks/{row.id}/edit",
            replace(kind, change_text=partial(task_change, names[row.project_id])),
        )
        for row in rows
    }


def find_requests(
    db: Session, ctx: GroupContext, kind: HistoryKind, ids: Collection[uuid.UUID]
) -> FoundObjects:
    """Finds requests of helpers of the group.

    :param db: Database session.
    :param ctx: Group context.
    :param kind: The kind.
    :param ids: Their ids.
    :return: The requests by id, named by their project: the history of a request names nobody.
    """
    query = (
        select(PlanningRequest.id, PlanningProject.name)
        .join(PlanningProject, PlanningProject.id == PlanningRequest.project_id)
        .where(PlanningRequest.group_id == ctx.group.id, PlanningRequest.id.in_(ids))
    )
    return found_rows(db, query, "/organisation/helper-requests/{}")
