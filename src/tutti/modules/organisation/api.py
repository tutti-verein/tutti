# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the organisation module below ``/api/v1/g/{slug}/organisation``.

Projects (#443): list with search and filters, create, read, change (only the fields sent),
finish or cancel through the status, delete. The members of the group to choose a responsible
person from (#455), so a client of the API (the MCP server) can turn a name into a membership
like the member list of the forms. The same services as the pages
(``service.py``), so both check the same rules and write the same history. Reading needs the
read permission of the module (checked by the registry), everything else ``organisation.schreiben``.
A project of another group answers 404, a value that breaks a rule 422 with a German message.
"""

import uuid
from collections.abc import Mapping
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import Field

from tutti.access import ApiGroupAccess
from tutti.api.errors import refusal, refused_field
from tutti.api.models import ClockTime, Omittable, RequestModel, ResponseModel, Shown
from tutti.api.paging import PageOut, Paging
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.history.api import add_event_routes
from tutti.i18n import _
from tutti.models import PlanningMilestone, PlanningProject, ProjectKind, ProjectStatus
from tutti.modules.organisation.access import CASH, ApiOrganisationWriteAccess
from tutti.modules.organisation.service import (
    MAX_DESCRIPTION,
    MAX_NAME,
    PROJECT_KIND,
    STATUS_FILTERS,
    Person,
    PlanningError,
    Progress,
    ProjectValues,
    create_project,
    delete_project,
    member_choices,
    next_milestones,
    progress_of,
    project_in_group,
    project_rows,
    update_project,
)

router = APIRouter(prefix="/api/v1/g/{slug}/organisation", tags=["organisation"])


class ProgressOut(ResponseModel):
    """How far the tasks of a project are; dropped tasks do not count."""

    done: int = Field(description="Finished tasks")
    open: int = Field(description="Tasks still to do")
    total: int = Field(description="Tasks that count")
    percent: int = Field(description="Share of finished tasks in whole percent, 0 without tasks")


class MilestoneBriefOut(ResponseModel):
    """The next milestone of a project."""

    id: uuid.UUID
    name: str
    due_on: date
    due_time: ClockTime | None = Field(description="Time of day `HH:MM`, on a quarter of an hour")


class ProjectOut(ResponseModel):
    """A project or an event of the group."""

    id: uuid.UUID
    name: str
    kind: ProjectKind = Field(description="`event` with event days, `project` without")
    description: str | None
    location: str | None
    starts_on: date | None = Field(description="First day of the planning")
    ends_on: date | None = Field(description="Last day of the planning")
    event_starts_on: date | None = Field(description="First day of the event, events only")
    event_ends_on: date | None = Field(description="Last day of the event, `null` for one day")
    status: ProjectStatus
    closed_on: date | None = Field(
        description="Day it was finished or cancelled; set exactly for `done` and `cancelled`"
    )
    lead_membership_id: uuid.UUID | None = Field(description="Lead as member of the group")
    lead_name: str | None = Field(description="Name of the lead, member or free text")
    origin_project_id: uuid.UUID | None = Field(
        description="Previous project: the one this was copied from, or the last project of its "
        "template when it was made from one (#448)"
    )
    origin_template_id: uuid.UUID | None = Field(
        description="Template it was made from, `null` without one or when it is gone (#448)"
    )
    progress: ProgressOut
    next_milestone: MilestoneBriefOut | None = Field(
        description="Earliest milestone not reached yet"
    )


class ProjectPage(PageOut[ProjectOut]):
    """One page of the projects."""


class MemberChoiceOut(ResponseModel):
    """A member of the group who can be made responsible for something (#455)."""

    membership_id: uuid.UUID = Field(description="Membership in the group")
    name: str = Field(description="Display name of the member")


class ProjectInput(RequestModel):
    """A new project."""

    name: str = Field(min_length=1, max_length=MAX_NAME)
    kind: ProjectKind = ProjectKind.EVENT
    description: str | None = Field(None, max_length=MAX_DESCRIPTION)
    location: str | None = Field(None, max_length=MAX_NAME)
    starts_on: date | None = None
    ends_on: date | None = None
    event_starts_on: date | None = Field(None, description="Only for `event`")
    event_ends_on: date | None = None
    status: ProjectStatus = ProjectStatus.DRAFT
    closed_on: date | None = Field(
        None,
        description="Only with `done` or `cancelled`, not in the future; empty takes today",
    )
    lead_membership_id: uuid.UUID | None = Field(
        None, description="Membership of the group; its member's name wins over `lead_name`"
    )
    lead_name: str | None = Field(
        None, max_length=MAX_NAME, description="Free-text name for someone without an account"
    )


class ProjectPatch(RequestModel):
    """Changes to a project; only the fields sent change."""

    name: Omittable[str] = Field(None, min_length=1, max_length=MAX_NAME)
    kind: Omittable[ProjectKind] = None
    description: str | None = Field(None, max_length=MAX_DESCRIPTION)
    location: str | None = Field(None, max_length=MAX_NAME)
    starts_on: date | None = None
    ends_on: date | None = None
    event_starts_on: date | None = None
    event_ends_on: date | None = None
    status: Omittable[ProjectStatus] = Field(
        None, description="`done` or `cancelled` finishes or cancels the project"
    )
    closed_on: date | None = Field(
        None, description="Only with `done` or `cancelled`; empty keeps the day or takes today"
    )
    lead_membership_id: uuid.UUID | None = Field(
        None, description="Sent together with `lead_name` or alone; both replace the lead"
    )
    lead_name: str | None = Field(None, max_length=MAX_NAME)


# People of a plan: the services and forms have one field for a member or a name, a request two.
# The name is limited by the model, so what a service refuses is the member
PERSON_FIELDS = {
    "lead": "lead_membership_id",
    "assignee": "assignee_membership_id",
    "requested_by": "requested_by_membership_id",
}


def unprocessable(error: PlanningError, names: Mapping[str, str] = PERSON_FIELDS) -> HTTPException:
    """Turns a rejected value into the answer of the API.

    :param error: Error of the service, with a German message.
    :param names: Fields of the request by their name in the service, where the two differ.
    :return: 422 with the message.
    """
    if error.field is not None:
        error.field = names.get(error.field, error.field)
    return refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error)


def project_out(
    project: PlanningProject, progress: Progress | None, milestone: PlanningMilestone | None
) -> ProjectOut:
    """Converts a project with its progress and next milestone.

    :param project: The project.
    :param progress: Its progress, ``None`` without tasks.
    :param milestone: Its next milestone, if any.
    :return: The answer.
    """
    figures = progress or Progress()
    return ProjectOut(
        id=project.id,
        name=project.name,
        kind=project.kind,
        description=project.description,
        location=project.location,
        starts_on=project.starts_on,
        ends_on=project.ends_on,
        event_starts_on=project.event_starts_on,
        event_ends_on=project.event_ends_on,
        status=project.status,
        closed_on=project.closed_on,
        lead_membership_id=project.lead_membership_id,
        lead_name=project.lead_name,
        origin_project_id=project.origin_project_id,
        origin_template_id=project.origin_template_id,
        progress=ProgressOut(
            done=figures.done, open=figures.open, total=figures.total, percent=figures.percent
        ),
        next_milestone=MilestoneBriefOut(
            id=milestone.id,
            name=milestone.name,
            due_on=milestone.due_on,
            due_time=milestone.due_time,
        )
        if milestone
        else None,
    )


def _single_out(db: DbSession, project: PlanningProject) -> ProjectOut:
    """Converts one project, looking up its progress and next milestone.

    :param db: Database session.
    :param project: The project.
    :return: The answer.
    """
    return project_out(
        project,
        progress_of(db, [project.id]).get(project.id),
        next_milestones(db, [project.id]).get(project.id),
    )


def get_project(project_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession) -> PlanningProject:
    """Loads the project of the path from the group.

    :param project_id: Id from the path.
    :param ctx: Group context; the registry checked the read permission.
    :param db: Database session of the request.
    :return: The project.
    :raises HTTPException: 404 for a project of another group.
    """
    try:
        return project_in_group(db, ctx.group, project_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


ProjectByPath = Annotated[PlanningProject, Depends(get_project)]


@router.get("/members")
def list_members_api(ctx: ApiOrganisationWriteAccess, db: DbSession) -> list[MemberChoiceOut]:
    """Lists the members of the group to choose a responsible person from, by name.

    The same list as the person fields of the forms; it needs the right to write, because only
    writing assigns people.

    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :return: Membership and name of every member.
    """
    return [
        MemberChoiceOut(membership_id=membership_id, name=name)
        for membership_id, name in member_choices(db, ctx.group)
    ]


@router.get("/projects")
def list_projects(
    ctx: ApiGroupAccess,
    db: DbSession,
    paging: Paging,
    q: Annotated[str, Query(max_length=200, description="Search in name, place, description")] = "",
    kind: Annotated[ProjectKind | None, Query(description="Only events or only projects")] = None,
    show: Annotated[
        Annotated[str, Shown(one_of=lambda: STATUS_FILTERS)],
        Query(
            max_length=16,
            description="Empty: not over yet; `closed`: finished and cancelled; `all`; or one "
            "status",
        ),
    ] = "",
) -> ProjectPage:
    """Lists the projects of the group: current ones by their next day, then closed ones.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param paging: Wanted page.
    :param q: Search in name, place and description, ignoring case and accents.
    :param kind: Only events or only projects.
    :param show: Status filter.
    :return: The projects with progress and next milestone.
    :raises HTTPException: 422 for an unknown status filter.
    """
    if show not in STATUS_FILTERS:
        raise refused_field("show", _("Diesen Filter gibt es nicht."))
    rows = project_rows(db, ctx.group, text=q, kind=kind, show=show)
    return ProjectPage(
        **paging.cut(rows, lambda row: project_out(row.project, row.progress, row.next_milestone))
    )


@router.post("/projects", status_code=status.HTTP_201_CREATED)
def create_project_api(
    body: ProjectInput, ctx: ApiOrganisationWriteAccess, db: DbSession
) -> ProjectOut:
    """Creates a project.

    :param body: Values of the project.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :return: The new project.
    :raises HTTPException: 422 for a value that breaks a rule.
    """
    values = ProjectValues(
        name=body.name,
        kind=body.kind,
        description=body.description,
        location=body.location,
        starts_on=body.starts_on,
        ends_on=body.ends_on,
        event_starts_on=body.event_starts_on,
        event_ends_on=body.event_ends_on,
        status=body.status,
        closed_on=body.closed_on,
        lead=Person(membership_id=body.lead_membership_id, name=body.lead_name),
    )
    try:
        project = create_project(db, ctx.group, values)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return _single_out(db, project)


@router.get("/projects/{project_id}")
def get_project_api(project: ProjectByPath, db: DbSession) -> ProjectOut:
    """Reads a project.

    :param project: Project from the path.
    :param db: Database session of the request.
    :return: The project with progress and next milestone.
    """
    return _single_out(db, project)


@router.patch("/projects/{project_id}")
def update_project_api(
    body: ProjectPatch, ctx: ApiOrganisationWriteAccess, db: DbSession, project: ProjectByPath
) -> ProjectOut:
    """Changes a project; only the fields sent change.

    ``null`` empties an optional field. A changed status is its own event in the history.

    :param body: Fields to change.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :return: The changed project.
    :raises HTTPException: 422 for a value that breaks a rule or an empty required field.
    """
    sent = body.model_fields_set

    def pick(field: str) -> object:
        """Takes a sent field, else the stored value.

        :param field: Name of the field.
        :return: The value.
        """
        return getattr(body, field) if field in sent else getattr(project, field)

    if sent & {"lead_membership_id", "lead_name"}:
        lead = Person(membership_id=body.lead_membership_id, name=body.lead_name)
    else:
        lead = Person(
            membership_id=project.lead_membership_id,
            name=None if project.lead_membership_id else project.lead_name,
        )
    new_status = pick("status")
    values = ProjectValues(
        name=pick("name"),  # type: ignore[arg-type]
        kind=pick("kind"),  # type: ignore[arg-type]
        description=pick("description"),  # type: ignore[arg-type]
        location=pick("location"),  # type: ignore[arg-type]
        starts_on=pick("starts_on"),  # type: ignore[arg-type]
        ends_on=pick("ends_on"),  # type: ignore[arg-type]
        event_starts_on=pick("event_starts_on"),  # type: ignore[arg-type]
        event_ends_on=pick("event_ends_on"),  # type: ignore[arg-type]
        status=new_status,  # type: ignore[arg-type]
        # The stored day stays when the status does not change; a reopened project drops it
        closed_on=body.closed_on if "closed_on" in sent else None,
        lead=lead,
    )
    try:
        update_project(db, ctx.group, project, values)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return _single_out(db, project)


@router.delete("/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project_api(
    request: Request, ctx: ApiOrganisationWriteAccess, db: DbSession, project: ProjectByPath
) -> Response:
    """Deletes a project entered by mistake, with everything in it and its history.

    :param request: Current request, names the file store of the documents.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :return: Empty answer.
    :raises HTTPException: 403 when the project has cash registers and the member may not delete
        them (#698), and through the MCP server when one of them is closed (#1124).
    """
    store = file_store(request.app.state.settings)
    try:
        delete_project(db, project, store, with_cash=ctx.can(CASH), assistant=ctx.assistant)
    except PermissionError as error:
        db.rollback()
        raise refusal(status.HTTP_403_FORBIDDEN, error) from None
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- History of projects (#923) --------------------------------------------------------------

add_event_routes(
    router,
    path="/projects/{project_id}",
    kind_key=PROJECT_KIND,
    loader=ProjectByPath,
    name="project",
    label="a project",
)
