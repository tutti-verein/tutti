# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for the milestones of a project below ``/api/v1/g/{slug}/organisation`` (#445).

``GET …/projects/{project_id}/milestones`` lists the milestones with state, what they wait for,
the open tasks leading to them and the date hint; the event day of the project comes as a fixed
entry without id. ``POST`` on the same path adds one, ``PATCH|DELETE …/milestones/{milestone_id}``
change (only the fields sent, ``reached_on`` marks it as reached) and delete it. What a milestone
or task waits for is the field ``depends_on``, a list of ``{"kind": "task"|"milestone", "id"}`` of
the same project; it replaces the whole list. Dates never move with it, ``schedule_conflict``
only says that something begins before a predecessor ends. Reading needs the read permission of
the module (checked by the registry), writing ``organisation.schreiben``. A milestone of another
group answers 404, a value that breaks a rule (a cycle, another project) 422 with a German message.
"""

import uuid
from datetime import date, time
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field

from tutti.access import ApiGroupAccess
from tutti.db import DbSession
from tutti.i18n import _
from tutti.models import PlanningMilestone, PlanningProject
from tutti.modules.organisation.access import ApiOrganisationWriteAccess
from tutti.modules.organisation.api import ProjectByPath, unprocessable
from tutti.modules.organisation.milestones import (
    MilestoneState,
    MilestoneView,
    Waiting,
    project_milestones,
)
from tutti.modules.organisation.service import (
    MAX_NAME,
    DependencyKind,
    DependencyRef,
    MilestoneValues,
    PlanningError,
    create_milestone,
    delete_milestone,
    milestone_in_group,
    set_milestone_reached,
    update_milestone,
)

router = APIRouter(prefix="/api/v1/g/{slug}/organisation", tags=["organisation"])


class DependencyIn(BaseModel):
    """One entry of "wartet auf": a task or milestone of the same project."""

    kind: DependencyKind = Field(description="`task` or `milestone`")
    id: uuid.UUID


class DependencyOut(DependencyIn):
    """One entry of "wartet auf" with its name and whether it is finished."""

    name: str = Field(description="Title of the task or name of the milestone")
    finished: bool = Field(description="Task done or dropped, milestone reached")


class MilestoneOut(BaseModel):
    """A milestone of a project, or the fixed event day."""

    id: uuid.UUID | None = Field(description="`null` for the fixed event day")
    project_id: uuid.UUID
    package_id: uuid.UUID | None = Field(description="Work package, `null` for none")
    name: str
    due_on: date
    due_time: str | None = Field(description="Time of day `HH:MM`, on a quarter of an hour")
    reached_on: date | None = Field(description="Day it was reached, `null` while open")
    state: MilestoneState = Field(
        description="`open`; `reached`; `overdue`: not reached and its day has passed"
    )
    fixed: bool = Field(
        description="The event day of the project: cannot be changed or deleted here"
    )
    depends_on: list[DependencyOut] = Field(description="What it waits for")
    open_task_ids: list[uuid.UUID] = Field(
        description="Tasks still to do that lead to it, the earliest due first"
    )
    schedule_conflict: list[str] = Field(
        description="Names of unfinished predecessors that end after its day; only a hint"
    )


class MilestoneInput(BaseModel):
    """A new milestone."""

    name: str = Field(min_length=1, max_length=MAX_NAME)
    due_on: date
    due_time: time | None = Field(None, description="`HH:MM` on a quarter of an hour")
    package_id: uuid.UUID | None = Field(None, description="Work package of the same project")
    depends_on: list[DependencyIn] = Field(
        default_factory=list, description="What it waits for, tasks and milestones of the project"
    )


class MilestonePatch(BaseModel):
    """Changes to a milestone; only the fields sent change."""

    name: str | None = Field(None, min_length=1, max_length=MAX_NAME)
    due_on: date | None = None
    due_time: time | None = None
    package_id: uuid.UUID | None = None
    reached_on: date | None = Field(
        None, description="Day it was reached, not in the future; `null` opens it again"
    )
    depends_on: list[DependencyIn] | None = Field(
        None, description="Replaces the whole list; `[]` waits for nothing"
    )


def refs_of(entries: list[DependencyIn]) -> tuple[DependencyRef, ...]:
    """Turns the sent entries of "wartet auf" into values for the service.

    :param entries: The entries.
    :return: The references.
    """
    return tuple(DependencyRef(entry.kind, entry.id) for entry in entries)


def dependency_out(entry: Waiting) -> DependencyOut:
    """Converts an entry of "wartet auf".

    :param entry: The entry.
    :return: The answer.
    """
    return DependencyOut(kind=entry.kind, id=entry.id, name=entry.name, finished=entry.finished)


def milestone_out(project: PlanningProject, view: MilestoneView) -> MilestoneOut:
    """Converts a milestone as the project page shows it.

    :param project: Its project.
    :param view: The milestone with state, open tasks and hint.
    :return: The answer.
    """
    stored = view.milestone
    return MilestoneOut(
        id=stored.id if stored else None,
        project_id=project.id,
        package_id=stored.package_id if stored else None,
        name=view.name,
        due_on=view.due_on,
        due_time=view.due_time.strftime("%H:%M") if view.due_time else None,
        reached_on=stored.reached_on if stored else None,
        state=view.state,
        fixed=view.fixed,
        depends_on=[dependency_out(entry) for entry in view.depends_on],
        open_task_ids=[task.id for task in view.open_tasks],
        schedule_conflict=view.late,
    )


def single_out(db: DbSession, milestone: PlanningMilestone) -> MilestoneOut:
    """Converts one stored milestone with everything the list shows.

    :param db: Database session.
    :param milestone: The milestone.
    :return: The answer.
    """
    project = db.get(PlanningProject, milestone.project_id)
    view = next(
        each
        for each in project_milestones(db, project)
        if each.milestone is not None and each.milestone.id == milestone.id
    )
    return milestone_out(project, view)


def get_milestone(milestone_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession) -> PlanningMilestone:
    """Loads the milestone of the path from the group.

    :param milestone_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The milestone.
    :raises HTTPException: 404 for a milestone of another group.
    """
    try:
        return milestone_in_group(db, ctx.group, milestone_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


MilestoneByPath = Annotated[PlanningMilestone, Depends(get_milestone)]


@router.get("/projects/{project_id}/milestones")
def list_milestones(project: ProjectByPath, db: DbSession) -> list[MilestoneOut]:
    """Lists the milestones of a project by day, the event day as a fixed entry.

    :param project: Project from the path.
    :param db: Database session of the request.
    :return: The milestones.
    """
    return [milestone_out(project, view) for view in project_milestones(db, project)]


@router.post("/projects/{project_id}/milestones", status_code=status.HTTP_201_CREATED)
def create_milestone_api(
    body: MilestoneInput,
    ctx: ApiOrganisationWriteAccess,
    db: DbSession,
    project: ProjectByPath,
) -> MilestoneOut:
    """Adds a milestone to a project.

    :param body: Values of the milestone.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :return: The new milestone.
    :raises HTTPException: 422 for a value that breaks a rule.
    """
    values = MilestoneValues(
        name=body.name,
        due_on=body.due_on,
        due_time=body.due_time,
        package_id=body.package_id,
        depends_on=refs_of(body.depends_on),
    )
    try:
        milestone = create_milestone(db, ctx.group, project, values)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return single_out(db, milestone)


@router.patch("/milestones/{milestone_id}")
def update_milestone_api(
    body: MilestonePatch,
    ctx: ApiOrganisationWriteAccess,
    db: DbSession,
    milestone: MilestoneByPath,
) -> MilestoneOut:
    """Changes a milestone; only the fields sent change.

    :param body: Fields to change.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param milestone: Milestone from the path.
    :return: The changed milestone.
    :raises HTTPException: 422 for a value that breaks a rule or an emptied required field.
    """
    sent = body.model_fields_set
    for name in ("name", "due_on"):
        if name in sent and getattr(body, name) is None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                _("Das Feld {field} braucht einen Wert.").format(field=name),
            )
    values = MilestoneValues(
        name=body.name if "name" in sent else milestone.name,  # type: ignore[arg-type]
        due_on=body.due_on if "due_on" in sent else milestone.due_on,  # type: ignore[arg-type]
        due_time=body.due_time if "due_time" in sent else milestone.due_time,
        package_id=body.package_id if "package_id" in sent else milestone.package_id,
        depends_on=refs_of(body.depends_on or []) if "depends_on" in sent else None,
    )
    try:
        update_milestone(db, milestone, values)
        if "reached_on" in sent:
            set_milestone_reached(db, milestone, body.reached_on)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return single_out(db, milestone)


@router.delete("/milestones/{milestone_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_milestone_api(
    ctx: ApiOrganisationWriteAccess, db: DbSession, milestone: MilestoneByPath
) -> Response:
    """Deletes a milestone; whatever waited for it no longer does.

    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param milestone: Milestone from the path.
    :return: Empty answer.
    """
    delete_milestone(db, milestone)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
