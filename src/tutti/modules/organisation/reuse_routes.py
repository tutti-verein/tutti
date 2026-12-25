# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages that reuse a plan (#448): a project from a template, a project as template, a copy
onto a new day ("Nächstes Mal planen") and shifting every day of a project.

- ``/templates/{id}/use`` shows the form with name and anchor day; with a day it previews every
  computed day and asks for a person per function, suggested from the previous project of the
  template. ``POST /templates/{id}/projects`` creates the project. Both need
  ``organisation.vorlagen`` (the template) and ``organisation.schreiben`` (the project).
- ``/projects/{id}/template`` saves a project as new template or over an existing one; each
  responsible person gets a function. Needs ``organisation.vorlagen``.
- ``/projects/{id}/copy`` copies a project onto a new day with its contacts and shows its review
  first; ``/projects/{id}/shift`` moves every day. Both need ``organisation.schreiben``.

Templates and projects of another group answer 404.
"""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel

from tutti.access import GroupContext
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import redirect_to
from tutti.i18n import _, ngettext
from tutti.models import PlanningProject, PlanningTemplate, ProjectKind
from tutti.modules.organisation.access import (
    CASH,
    HELPERS,
    WRITE,
    OrganisationTemplatesAccess,
    OrganisationWriteAccess,
)
from tutti.modules.organisation.blueprint import (
    Assignment,
    anchor_of,
    read_project,
    read_template,
)
from tutti.modules.organisation.helpers import copy_parts
from tutti.modules.organisation.notes import review_of
from tutti.modules.organisation.plan_templates import (
    LEAD_LABEL,
    copy_project,
    last_project_of,
    people_of,
    plan_preview,
    project_from_template,
    save_as_template,
    shift_project,
    shift_project_to,
    suggest_lead,
    suggest_people,
    template_in_group,
    templates,
)
from tutti.modules.organisation.routes import ProjectByPath, _day, get_project, project_path
from tutti.modules.organisation.service import (
    PROJECT_KIND_LABELS,
    Person,
    PlanningError,
    add_days,
    member_choices,
)
from tutti.modules.organisation.template_routes import (
    TemplateByPath,
    _errors,
    _int,
    template_path,
)
from tutti.templating import templates as jinja

router = APIRouter(prefix="/g/{slug}/organisation", tags=["organisation"])

# Most functions one form takes, far more than a template names
MAX_ROLES = 200


def _require_write(ctx: GroupContext) -> None:
    """Lets only members through who may also create projects.

    :param ctx: Group context with ``organisation.vorlagen``.
    :raises HTTPException: 403 without ``organisation.schreiben``.
    """
    if not ctx.can(WRITE):
        raise HTTPException(status.HTTP_403_FORBIDDEN)


def _membership(value: str, members: set[str]) -> uuid.UUID | None:
    """Reads a chosen member, ignoring one that is not of the group.

    :param value: Id sent, empty for none.
    :param members: Ids of the memberships of the group as text.
    :return: The id, ``None`` for none or an unknown one.
    """
    return uuid.UUID(value) if value in members else None


def _person_value(person: Person) -> tuple[str, str]:
    """Writes a person for the two inputs member and name.

    :param person: The person.
    :return: Membership id as text and free-text name.
    """
    if person.membership_id is not None:
        return str(person.membership_id), ""
    return "", person.name or ""


# --- Project from template ----------------------------------------------------------------


class UseForm(BaseModel):
    """Fields to create a project from a template; persons come as parallel lists by function."""

    name: str = ""
    anchor: str = ""
    lead_membership_id: str = ""
    lead_name: str = ""
    roles: list[str] = []
    members: list[str] = []
    names: list[str] = []


def _render_use(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    template: PlanningTemplate,
    form: UseForm,
    filled: bool,
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders the form of a project from a template with its preview.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param template: The template.
    :param form: Values to show; without sent people the suggestions fill them.
    :param filled: Whether the people come from the sent form instead of the suggestions.
    :param errors: Message by field.
    :return: The page, status 400 with errors.
    """
    plan = read_template(db, template)
    previous = last_project_of(db, template)
    anchor = None
    try:
        anchor = _day(form.anchor, "anchor")
    except PlanningError as error:
        errors = {**(errors or {}), "anchor": str(error)}
    preview = None
    if anchor is not None:
        try:
            preview = plan_preview(plan, anchor)
        except PlanningError as error:
            errors = {**(errors or {}), **_errors(error)}
    roles = plan.roles()
    if filled:
        sent = {
            role: (member, name)
            for role, member, name in zip(form.roles, form.members, form.names, strict=False)
        }
        people = [(role, *sent.get(role, ("", ""))) for role in roles]
        lead = (form.lead_membership_id, form.lead_name)
    else:
        suggested = suggest_people(db, previous, roles)
        people = [(role, *_person_value(suggested.get(role, Person()))) for role in roles]
        lead = _person_value(suggest_lead(previous))
    return jinja.TemplateResponse(
        request,
        "organisation/template_use.html",
        {
            "ctx": ctx,
            "template": template,
            "plan": plan,
            "values": form,
            "errors": errors or {},
            "preview": preview,
            "previous": previous,
            "people": people,
            "lead": lead,
            "lead_label": plan.lead_role or str(LEAD_LABEL),
            "members": member_choices(db, ctx.group),
            "back": template_path(ctx, template),
            "action": f"{template_path(ctx, template)}/projects",
            "preview_action": f"{template_path(ctx, template)}/use",
            "kind_labels": {kind.value: label for kind, label in PROJECT_KIND_LABELS.items()},
            # Creating a project is daily work (#572): the sidebar marks "Projekte", not the
            # administration where the template itself lives
            "nav_path": f"/g/{ctx.group.slug}/organisation/projects",
        },
        status_code=status.HTTP_400_BAD_REQUEST if errors else status.HTTP_200_OK,
    )


@router.get("/templates/{template_id}/use", response_class=HTMLResponse)
def use_template(
    request: Request,
    ctx: OrganisationTemplatesAccess,
    db: DbSession,
    template: TemplateByPath,
    name: Annotated[str, Query(max_length=200)] = "",
    anchor: Annotated[str, Query(max_length=10)] = "",
) -> HTMLResponse:
    """Shows the form of a project from a template; with an anchor day also the preview.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session of the request.
    :param template: Template from the path.
    :param name: Name of the new project, the template's name when empty.
    :param anchor: First event day ``YYYY-MM-DD``; empty shows the form without preview.
    :return: The page with suggested people.
    :raises HTTPException: 403 without ``organisation.schreiben``.
    """
    _require_write(ctx)
    form = UseForm(name=name or template.name, anchor=anchor)
    return _render_use(request, ctx, db, template, form, filled=False)


@router.post("/templates/{template_id}/projects", response_model=None)
def create_from_template(
    request: Request,
    ctx: OrganisationTemplatesAccess,
    db: DbSession,
    template: TemplateByPath,
    form: Annotated[UseForm, Form()],
) -> Response:
    """Creates a project from a template and opens it.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session of the request.
    :param template: Template from the path.
    :param form: Name, anchor day, the lead and a person per function.
    :return: Redirect to the new project, or the form with the error at its field.
    :raises HTTPException: 403 without ``organisation.schreiben``.
    """
    _require_write(ctx)
    members = {str(each) for each, __ in member_choices(db, ctx.group)}
    people = {
        role: Person(membership_id=_membership(member, members), name=name)
        for role, member, name in list(zip(form.roles, form.members, form.names, strict=False))[
            :MAX_ROLES
        ]
        if role
    }
    lead = Person(membership_id=_membership(form.lead_membership_id, members), name=form.lead_name)
    try:
        project = project_from_template(
            db,
            ctx.group,
            template,
            form.name,
            _day(form.anchor, "anchor"),
            Assignment(people=people, lead=lead),
        )
    except PlanningError as error:
        db.rollback()
        template = template_in_group(db, ctx.group, template.id)
        return _render_use(request, ctx, db, template, form, filled=True, errors=_errors(error))
    db.commit()
    flash(request, _("Projekt „{name}“ aus der Vorlage angelegt.").format(name=project.name))
    return redirect_to(project_path(ctx, project))


# --- Project as template ------------------------------------------------------------------


class SaveForm(BaseModel):
    """Fields to save a project as template; functions come as parallel lists by person."""

    name: str = ""
    template_id: str = ""
    lead_role: str = ""
    person_keys: list[str] = []
    person_roles: list[str] = []


def _render_save(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    project: PlanningProject,
    form: SaveForm,
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders the form to save a project as template.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session of the request.
    :param project: The project.
    :param form: Values to show.
    :param errors: Message by field.
    :return: The page, status 400 with errors.
    """
    plan_error = None
    people: list[tuple[str, str, str]] = []
    try:
        names = {f"m:{key}": name for key, name in member_choices(db, ctx.group)}
        sent = dict(zip(form.person_keys, form.person_roles, strict=False))
        for key, name, role in people_of(read_project(db, project)):
            people.append(
                (key, names.get(key, name or _("ehemaliges Mitglied")), sent.get(key, role or ""))
            )
    except PlanningError as error:
        plan_error = str(error)
    return jinja.TemplateResponse(
        request,
        "organisation/project_to_template.html",
        {
            "ctx": ctx,
            "project": project,
            "values": form,
            "errors": errors or {},
            "plan_error": plan_error,
            "people": people,
            "lead_name": project.lead_name,
            "templates": templates(db, ctx.group),
            "back": project_path(ctx, project),
            "action": f"{project_path(ctx, project)}/template",
        },
        status_code=status.HTTP_400_BAD_REQUEST if errors else status.HTTP_200_OK,
    )


@router.get("/projects/{project_id}/template", response_class=HTMLResponse)
def project_template_form(
    request: Request, ctx: OrganisationTemplatesAccess, db: DbSession, project: ProjectByPath
) -> HTMLResponse:
    """Shows the form to save a project as template.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :return: The page.
    """
    existing = next(
        (each for each in templates(db, ctx.group) if each.id == project.origin_template_id), None
    )
    form = SaveForm(
        name=existing.name if existing else project.name,
        template_id=str(existing.id) if existing else "",
        lead_role=project.lead_role or "",
    )
    return _render_save(request, ctx, db, project, form)


@router.post("/projects/{project_id}/template", response_model=None)
def save_project_as_template(
    request: Request,
    ctx: OrganisationTemplatesAccess,
    db: DbSession,
    project: ProjectByPath,
    form: Annotated[SaveForm, Form()],
) -> Response:
    """Saves a project as new template or as new content of an existing one.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :param form: Name, the template to replace (empty for a new one) and the functions.
    :return: Redirect to the template, or the form with the error at its field.
    """
    try:
        target = None
        if form.template_id:
            try:
                target = template_in_group(db, ctx.group, uuid.UUID(form.template_id))
            except (LookupError, ValueError):
                raise PlanningError(
                    _("Bitte eine Vorlage der Liste wählen."), "template_id"
                ) from None
        roles = dict(list(zip(form.person_keys, form.person_roles, strict=False))[:MAX_ROLES])
        template = save_as_template(
            db,
            ctx.group,
            project,
            form.name,
            roles,
            form.lead_role,
            target,
            # Functions land in the project only for those who may change it
            write_back=ctx.can(WRITE),
            keep_drinks=not ctx.can(CASH),
        )
    except PlanningError as error:
        db.rollback()
        project = project_in_group_or_404(db, ctx, project.id)
        return _render_save(request, ctx, db, project, form, _errors(error))
    db.commit()
    flash(request, _("Vorlage „{name}“ gespeichert.").format(name=template.name))
    return redirect_to(template_path(ctx, template))


def project_in_group_or_404(
    db: DbSession, ctx: GroupContext, project_id: uuid.UUID
) -> PlanningProject:
    """Loads a project again after a rollback.

    :param db: Database session.
    :param ctx: Group context.
    :param project_id: Id of the project.
    :return: The project.
    :raises HTTPException: 404 when it is gone.
    """
    return get_project(project_id, ctx, db)


# --- Copy and shift -----------------------------------------------------------------------


class CopyForm(BaseModel):
    """Fields of "Nächstes Mal planen": name, new day, whether the people and the requests of
    helpers (#542) come along."""

    name: str = ""
    anchor: str = ""
    keep_people: bool = False
    take_requests: bool = False


def _render_copy(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    project: PlanningProject,
    form: CopyForm,
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders the form to plan a project once more, with its review.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param project: The project to copy.
    :param form: Values to show.
    :param errors: Message by field.
    :return: The page, status 400 with errors.
    """
    return jinja.TemplateResponse(
        request,
        "organisation/project_copy.html",
        {
            "ctx": ctx,
            "project": project,
            "values": form,
            "errors": errors or {},
            "review": review_of(db, project),
            # Requests of helpers (#542) come along only for those who maintain them
            "may_take_requests": ctx.can(HELPERS),
            "event": project.kind == ProjectKind.EVENT,
            "back": project_path(ctx, project),
            "action": f"{project_path(ctx, project)}/copy",
        },
        status_code=status.HTTP_400_BAD_REQUEST if errors else status.HTTP_200_OK,
    )


def _next_name(name: str, old: date | None, new: date | None) -> str:
    """Suggests the name of the copy: the year in the name moves along, else it stays.

    :param name: Name of the project.
    :param old: Anchor day of the project.
    :param new: Anchor day of the copy.
    :return: The suggested name.
    """
    if old is not None and new is not None and str(old.year) in name:
        return name.replace(str(old.year), str(new.year))
    return name


@router.get("/projects/{project_id}/copy", response_class=HTMLResponse)
def copy_project_form(
    request: Request, ctx: OrganisationWriteAccess, db: DbSession, project: ProjectByPath
) -> HTMLResponse:
    """Shows the form of "Nächstes Mal planen" with the review of the project.

    The new day is suggested a year after the old one, on the same weekday (52 weeks).

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :return: The page.
    """
    old = anchor_of(project)
    try:
        new = add_days(old, 364) if old else None
    except PlanningError:
        new = None  # The project lies in the last year there is, somebody mistyped it
    form = CopyForm(
        name=_next_name(project.name, old, new),
        anchor=new.isoformat() if new else "",
        keep_people=True,
    )
    return _render_copy(request, ctx, db, project, form)


@router.post("/projects/{project_id}/copy", response_model=None)
def copy_project_route(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    project: ProjectByPath,
    form: Annotated[CopyForm, Form()],
) -> Response:
    """Copies a project onto a new day and opens the copy.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :param form: Name, new day, whether the people and, with ``organisation.helfer``, the
        requests of helpers come along.
    :return: Redirect to the copy, or the form with the error at its field.
    """
    try:
        copy = copy_project(
            db,
            ctx.group,
            project,
            form.name,
            _day(form.anchor, "anchor"),
            form.keep_people,
            copy_parts(form.take_requests and ctx.can(HELPERS)),
        )
    except PlanningError as error:
        db.rollback()
        project = project_in_group_or_404(db, ctx, project.id)
        return _render_copy(request, ctx, db, project, form, _errors(error))
    db.commit()
    flash(request, _("Projekt „{name}“ angelegt.").format(name=copy.name))
    return redirect_to(project_path(ctx, copy))


class ShiftForm(BaseModel):
    """Fields of shifting a project: a new anchor day or a number of days."""

    anchor: str = ""
    days: str = ""


def _render_shift(
    request: Request,
    ctx: GroupContext,
    project: PlanningProject,
    form: ShiftForm,
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders the form to shift a project.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param project: The project.
    :param form: Values to show.
    :param errors: Message by field.
    :return: The page, status 400 with errors.
    """
    return jinja.TemplateResponse(
        request,
        "organisation/project_shift.html",
        {
            "ctx": ctx,
            "project": project,
            "anchor": anchor_of(project),
            "event": project.event_starts_on is not None,
            "values": form,
            "errors": errors or {},
            "back": project_path(ctx, project),
            "action": f"{project_path(ctx, project)}/shift",
        },
        status_code=status.HTTP_400_BAD_REQUEST if errors else status.HTTP_200_OK,
    )


@router.get("/projects/{project_id}/shift", response_class=HTMLResponse)
def shift_project_form(
    request: Request, ctx: OrganisationWriteAccess, project: ProjectByPath
) -> HTMLResponse:
    """Shows the form to move every day of a project.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param project: Project from the path.
    :return: The page.
    """
    anchor = anchor_of(project)
    return _render_shift(
        request, ctx, project, ShiftForm(anchor=anchor.isoformat() if anchor else "")
    )


@router.post("/projects/{project_id}/shift", response_model=None)
def shift_project_route(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    project: ProjectByPath,
    form: Annotated[ShiftForm, Form()],
) -> Response:
    """Moves every day of a project, to a new anchor day or by a number of days.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :param form: New anchor day, or days when the project has no anchor day.
    :return: Redirect to the project, or the form with the error at its field.
    """
    try:
        new = _day(form.anchor, "anchor")
        if anchor_of(project) is None:
            days = _int(form.days, "days") or 0
            shift_project(db, project, days)
        elif new is None:
            raise PlanningError(_("Bitte den neuen Tag angeben."), "anchor")
        else:
            days = shift_project_to(db, project, new)
    except PlanningError as error:
        db.rollback()
        project = project_in_group_or_404(db, ctx, project.id)
        errors = _errors(error)
        if "anchor" in errors and anchor_of(project) is None:
            # The form of a project without any day has only the number of days
            errors = {"days": errors["anchor"]}
        return _render_shift(request, ctx, project, form, errors)
    db.commit()
    flash(
        request,
        ngettext(
            "Alle Termine um {num} Tag verschoben.",
            "Alle Termine um {num} Tage verschoben.",
            abs(days),
        ).format(num=abs(days)),
    )
    return redirect_to(project_path(ctx, project))
