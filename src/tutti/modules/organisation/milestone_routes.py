# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages for the milestones of a project in the organisation module (#445).

The project page lists the milestones (``routes.show_project`` reads
``milestones.project_milestones``); here are the form to create and change a milestone with what
it waits for, marking it as reached (or not reached again) and deleting it. The event day of a
project is a fixed milestone without routes of its own. Every route needs
``organisation.schreiben``; a milestone of another group answers 404, a value that breaks a rule
shows the form again with the message at its field.
"""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request, status
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel

from tutti.access import GroupAccess, GroupContext
from tutti.clock import today
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.models import PlanningMilestone, PlanningProject
from tutti.modules.organisation.access import OrganisationWriteAccess
from tutti.modules.organisation.milestones import dependency_choices, parse_ref
from tutti.modules.organisation.routes import ProjectByPath, _day, project_path
from tutti.modules.organisation.seen_form import SeenForm, refuse_stale
from tutti.modules.organisation.service import (
    MilestoneValues,
    PlanningError,
    create_milestone,
    delete_milestone,
    dependencies,
    milestone_in_group,
    packages,
    predecessor_of,
    project_in_group,
    set_milestone_reached,
    update_milestone,
)
from tutti.modules.organisation.task_routes import _text, _time, _uuid
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/organisation", tags=["organisation"])


class MilestoneForm(SeenForm):
    """Fields of the form of a milestone, as text; ``depends_on`` holds ``task:<id>`` entries."""

    name: str = ""
    due_on: str = ""
    due_time: str = ""
    package_id: str = ""
    depends_on: list[str] = []


class ReachedForm(BaseModel):
    """Marks a milestone as reached (``reached=true``) or as not reached again."""

    reached: bool = False


def milestone_values(form: MilestoneForm) -> MilestoneValues:
    """Turns the sent form of a milestone into values for the service.

    :param form: The sent form.
    :return: The values.
    :raises PlanningError: for a field that cannot be read.
    """
    return MilestoneValues(
        name=form.name,
        due_on=_day(form.due_on, "due_on"),  # type: ignore[arg-type]
        due_time=_time(form.due_time, "due_time"),
        package_id=_uuid(
            form.package_id, "package_id", _("Bitte ein Arbeitspaket der Liste wählen.")
        ),
        depends_on=tuple(parse_ref(value) for value in form.depends_on),
    )


def milestone_form_of(db: DbSession, milestone: PlanningMilestone) -> MilestoneForm:
    """Fills the form with the values of a milestone and what it waits for.

    :param db: Database session.
    :param milestone: The milestone.
    :return: The form.
    """
    return MilestoneForm(
        name=milestone.name,
        due_on=_text(milestone.due_on),
        due_time=_text(milestone.due_time),
        package_id=str(milestone.package_id or ""),
        depends_on=[
            f"{kind.value}:{item_id}"
            for kind, item_id in (predecessor_of(each) for each in dependencies(db, milestone))
        ],
    )


def get_milestone(milestone_id: uuid.UUID, ctx: GroupAccess, db: DbSession) -> PlanningMilestone:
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
        raise not_found() from None


MilestoneByPath = Annotated[PlanningMilestone, Depends(get_milestone)]


def milestones_anchor(ctx: GroupContext, project_id: uuid.UUID) -> str:
    """Builds the path of the milestone section of a project page.

    :param ctx: Group context.
    :param project_id: Id of the project.
    :return: ``/g/<slug>/organisation/projects/<id>#meilensteine``.
    """
    return f"/g/{ctx.group.slug}/organisation/projects/{project_id}#meilensteine"


def render_milestone_form(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    project: PlanningProject,
    form: MilestoneForm,
    milestone: PlanningMilestone | None = None,
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders the form to create or change a milestone.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param project: Project of the milestone.
    :param form: Values to show.
    :param milestone: The milestone being changed, ``None`` for a new one.
    :param errors: Message by field.
    :return: The page, status 400 with errors.
    """
    base = f"/g/{ctx.group.slug}/organisation"
    return templates.TemplateResponse(
        request,
        "organisation/milestone_form.html",
        {
            "ctx": ctx,
            "project": project,
            "milestone": milestone,
            "values": form,
            "errors": errors or {},
            "packages": packages(db, project),
            "choices": dependency_choices(db, project, milestone),
            "action": (
                f"{base}/milestones/{milestone.id}"
                if milestone
                else f"{project_path(ctx, project)}/milestones"
            ),
            "back": milestones_anchor(ctx, project.id),
        },
        status_code=status.HTTP_400_BAD_REQUEST if errors else status.HTTP_200_OK,
    )


@router.get("/projects/{project_id}/milestones/new", response_class=HTMLResponse)
def new_milestone(
    request: Request, ctx: OrganisationWriteAccess, db: DbSession, project: ProjectByPath
) -> HTMLResponse:
    """Shows the empty form for a new milestone.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param project: Project from the path.
    :return: The page.
    """
    return render_milestone_form(request, ctx, db, project, MilestoneForm())


@router.post("/projects/{project_id}/milestones", response_model=None)
def create_milestone_route(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    project: ProjectByPath,
    form: Annotated[MilestoneForm, Form()],
) -> Response:
    """Adds a milestone to the project.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param project: Project from the path.
    :param form: The sent form.
    :return: Redirect to the milestones of the project, or the form with the error.
    """
    try:
        milestone = create_milestone(db, ctx.group, project, milestone_values(form))
    except PlanningError as error:
        db.rollback()
        project = project_in_group(db, ctx.group, project.id)
        return render_milestone_form(
            request, ctx, db, project, form, errors={error.field or "name": str(error)}
        )
    db.commit()
    flash(request, _("Meilenstein „{name}“ angelegt.").format(name=milestone.name))
    return redirect_to(milestones_anchor(ctx, project.id))


@router.get("/milestones/{milestone_id}/edit", response_class=HTMLResponse)
def edit_milestone(
    request: Request, ctx: OrganisationWriteAccess, db: DbSession, milestone: MilestoneByPath
) -> HTMLResponse:
    """Shows the form of a milestone with its values.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param milestone: Milestone from the path.
    :return: The page.
    """
    project = db.get(PlanningProject, milestone.project_id)
    form = milestone_form_of(db, milestone).stamped()
    return render_milestone_form(request, ctx, db, project, form, milestone)


@router.post("/milestones/{milestone_id}", response_model=None)
def update_milestone_route(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    milestone: MilestoneByPath,
    form: Annotated[MilestoneForm, Form()],
) -> Response:
    """Saves the changed form of a milestone.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param milestone: Milestone from the path.
    :param form: The sent form.
    :return: Redirect to the milestones of the project, or the form with the error.
    """
    try:
        refuse_stale(db, ctx.group.id, form, lambda: milestone_form_of(db, milestone))
        update_milestone(db, milestone, milestone_values(form))
    except PlanningError as error:
        db.rollback()
        milestone = milestone_in_group(db, ctx.group, milestone.id)
        project = db.get(PlanningProject, milestone.project_id)
        return render_milestone_form(
            request, ctx, db, project, form, milestone, errors={error.field or "name": str(error)}
        )
    db.commit()
    flash(request, _("Meilenstein gespeichert."))
    return redirect_to(milestones_anchor(ctx, milestone.project_id))


@router.post("/milestones/{milestone_id}/reached", response_model=None)
def milestone_reached_route(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    milestone: MilestoneByPath,
    form: Annotated[ReachedForm, Form()],
) -> Response:
    """Marks a milestone as reached today, or as not reached again.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param milestone: Milestone from the path.
    :param form: Whether it is reached.
    :return: Redirect to the milestones of the project.
    """
    reached_on: date | None = today() if form.reached else None
    set_milestone_reached(db, milestone, reached_on)
    db.commit()
    flash(
        request,
        (
            _("Meilenstein „{name}“ als erreicht markiert.")
            if form.reached
            else _("Meilenstein „{name}“ wieder offen.")
        ).format(name=milestone.name),
    )
    return redirect_to(milestones_anchor(ctx, milestone.project_id))


@router.post("/milestones/{milestone_id}/delete", response_model=None)
def delete_milestone_route(
    request: Request, ctx: OrganisationWriteAccess, db: DbSession, milestone: MilestoneByPath
) -> Response:
    """Deletes a milestone with what waits for it.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param milestone: Milestone from the path.
    :return: Redirect to the milestones of the project.
    """
    name, project_id = milestone.name, milestone.project_id
    delete_milestone(db, milestone)
    db.commit()
    flash(request, _("Meilenstein „{name}“ gelöscht.").format(name=name))
    return redirect_to(milestones_anchor(ctx, project_id))
