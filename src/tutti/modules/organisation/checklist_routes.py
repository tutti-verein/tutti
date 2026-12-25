# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages for the checklists of a project in the organisation module (#447).

The project page lists the checklists with their progress (``routes.show_project``). Here are the
page of one checklist, made to be ticked off on a phone on the day itself, its print view with
boxes for paper, the forms to create, change, move and delete lists and items, and resetting a
list. Ticking off goes by htmx and the row comes back re-rendered; the state lives in the
database, so everybody sees the same list. Reading needs the read permission of the module
(checked by the registry), everything that writes or ticks here ``organisation.schreiben``.
Members tick off the items assigned to them with ``organisation.eigene`` through the route of
"Meine Aufgaben" (``mine_routes.py``). A list or item of another group answers 404.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Query, Request, status
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel

from tutti.access import GroupAccess, GroupContext
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.models import PlanningChecklist, PlanningChecklistItem, PlanningProject
from tutti.modules.organisation.access import OWN, WRITE, OrganisationWriteAccess
from tutti.modules.organisation.checklists import (
    ChecklistValues,
    ItemValues,
    checker_names,
    checklist_in_group,
    checklists,
    create_checklist,
    create_item,
    delete_checklist,
    delete_item,
    item_in_group,
    items,
    move_checklist,
    move_item,
    progress_of,
    reset_checklist,
    set_item_checked,
    update_checklist,
    update_item,
)
from tutti.modules.organisation.routes import ProjectByPath, project_path
from tutti.modules.organisation.seen_form import SeenForm, refuse_stale
from tutti.modules.organisation.service import (
    CLOSED_STATUSES,
    Person,
    PlanningError,
    member_choices,
    packages,
)
from tutti.modules.organisation.task_routes import (
    MoveForm,
    _text,
    _time,
    _uuid,
    is_htmx,
)
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/organisation", tags=["organisation"])

# Lists a tick can come from: the page of the checklist or "Meine Aufgaben"
VIEWS = ("checklist", "mine")


class ChecklistForm(SeenForm):
    """Fields of the form of a checklist, as text."""

    name: str = ""
    package_id: str = ""


class ItemForm(SeenForm):
    """Fields of the form of a checklist item, as text."""

    title: str = ""
    at_time: str = ""
    assignee_membership_id: str = ""
    assignee_name: str = ""


class CheckForm(BaseModel):
    """Ticks an item off (``checked=true``) or clears the tick, with the view that sent it."""

    checked: bool = True
    view: str = "checklist"


def checklist_values(form: ChecklistForm) -> ChecklistValues:
    """Turns the sent form of a checklist into values for the service.

    :param form: The sent form.
    :return: The values.
    :raises PlanningError: for a field that cannot be read.
    """
    return ChecklistValues(
        name=form.name,
        package_id=_uuid(
            form.package_id, "package_id", _("Bitte ein Arbeitspaket der Liste wählen.")
        ),
    )


def item_values(form: ItemForm) -> ItemValues:
    """Turns the sent form of an item into values for the service.

    :param form: The sent form.
    :return: The values.
    :raises PlanningError: for a field that cannot be read.
    """
    return ItemValues(
        title=form.title,
        at_time=_time(form.at_time, "at_time"),
        assignee=Person(
            membership_id=_uuid(
                form.assignee_membership_id, "assignee", _("Bitte ein Mitglied der Liste wählen.")
            ),
            name=form.assignee_name,
        ),
    )


def checklist_form_of(checklist: PlanningChecklist) -> ChecklistForm:
    """Fills the form with the values of a checklist.

    :param checklist: The checklist.
    :return: The form.
    """
    return ChecklistForm(name=checklist.name, package_id=str(checklist.package_id or ""))


def item_form_of(item: PlanningChecklistItem) -> ItemForm:
    """Fills the form with the values of an item.

    :param item: The item.
    :return: The form.
    """
    return ItemForm(
        title=item.title,
        at_time=_text(item.at_time),
        assignee_membership_id=str(item.assignee_membership_id or ""),
        assignee_name="" if item.assignee_membership_id else item.assignee_name or "",
    )


def get_checklist(checklist_id: uuid.UUID, ctx: GroupAccess, db: DbSession) -> PlanningChecklist:
    """Loads the checklist of the path from the group.

    :param checklist_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The checklist.
    :raises HTTPException: 404 for a checklist of another group.
    """
    try:
        return checklist_in_group(db, ctx.group, checklist_id)
    except LookupError:
        raise not_found() from None


def get_item(
    checklist_item_id: uuid.UUID, ctx: GroupAccess, db: DbSession
) -> PlanningChecklistItem:
    """Loads the checklist item of the path from the group.

    :param checklist_item_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The item.
    :raises HTTPException: 404 for an item of another group.
    """
    try:
        return item_in_group(db, ctx.group, checklist_item_id)
    except LookupError:
        raise not_found() from None


ChecklistByPath = Annotated[PlanningChecklist, Depends(get_checklist)]
ItemByPath = Annotated[PlanningChecklistItem, Depends(get_item)]


def checklist_path(ctx: GroupContext, checklist_id: uuid.UUID) -> str:
    """Builds the path of the page of a checklist.

    :param ctx: Group context.
    :param checklist_id: Id of the checklist.
    :return: ``/g/<slug>/organisation/checklists/<id>``.
    """
    return f"/g/{ctx.group.slug}/organisation/checklists/{checklist_id}"


def checklists_anchor(ctx: GroupContext, project_id: uuid.UUID) -> str:
    """Builds the path of the checklist section of a project page.

    :param ctx: Group context.
    :param project_id: Id of the project.
    :return: ``/g/<slug>/organisation/projects/<id>#checklisten``.
    """
    return f"/g/{ctx.group.slug}/organisation/projects/{project_id}#checklisten"


def back_after_check(ctx: GroupContext, item: PlanningChecklistItem, view: str) -> str:
    """Gives the page a tick without htmx leads back to.

    :param ctx: Group context.
    :param item: The item.
    :param view: The view that sent the tick.
    :return: The path, with the row as anchor.
    """
    if view == "mine":
        return f"/g/{ctx.group.slug}/organisation/mine#item-{item.id}"
    return f"{checklist_path(ctx, item.checklist_id)}#item-{item.id}"


def item_row_context(ctx: GroupContext) -> dict[str, object]:
    """Gives what the partial of an item row needs besides the item.

    :param ctx: Group context of the request.
    :return: Permission to write, the member's own membership, the base path and the project
        statuses in which members may no longer tick their own items.
    """
    return {
        "closed_statuses": CLOSED_STATUSES,
        "can_write": ctx.can(WRITE),
        # Ticking off one's own items needs a membership, an app admin without one has none
        "own_membership_id": ctx.membership.id if ctx.is_member and ctx.can(OWN) else None,
        "org_base": f"/g/{ctx.group.slug}/organisation",
    }


def render_item_row(
    request: Request, ctx: GroupContext, db: DbSession, item: PlanningChecklistItem, view: str
) -> HTMLResponse:
    """Renders one item row again, the answer to a tick by htmx.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session.
    :param item: The item.
    :param view: ``checklist`` or ``mine``, the list the row belongs to.
    :return: The row.
    """
    checklist = db.get(PlanningChecklist, item.checklist_id)
    return templates.TemplateResponse(
        request,
        "organisation/_checklist_item.html",
        {
            "ctx": ctx,
            "item": item,
            "checklist": checklist,
            "item_project": db.get(PlanningProject, checklist.project_id),
            "checked_by": checker_names(db, [item]).get(item.checked_by_id),
            "view": view if view in VIEWS else "checklist",
            **item_row_context(ctx),
        },
    )


def _step(form: MoveForm) -> int:
    """Reads one step up or down.

    :param form: The sent form.
    :return: -1, 1 or 0 for anything else.
    """
    return {"up": -1, "down": 1}.get(form.direction, 0)


# --- Checklists -----------------------------------------------------------------------------


def render_checklist_form(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    project: PlanningProject,
    form: ChecklistForm,
    checklist: PlanningChecklist | None = None,
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders the form to create or change a checklist.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param project: Project of the checklist.
    :param form: Values to show.
    :param checklist: The checklist being changed, ``None`` for a new one.
    :param errors: Message by field.
    :return: The page, status 400 with errors.
    """
    return templates.TemplateResponse(
        request,
        "organisation/checklist_form.html",
        {
            "ctx": ctx,
            "project": project,
            "checklist": checklist,
            "values": form,
            "errors": errors or {},
            "packages": packages(db, project),
            "action": checklist_path(ctx, checklist.id)
            if checklist
            else f"{project_path(ctx, project)}/checklists",
            "back": checklist_path(ctx, checklist.id)
            if checklist
            else checklists_anchor(ctx, project.id),
        },
        status_code=status.HTTP_400_BAD_REQUEST if errors else status.HTTP_200_OK,
    )


@router.get("/projects/{project_id}/checklists/new", response_class=HTMLResponse)
def new_checklist(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    project: ProjectByPath,
    package: Annotated[str, Query(max_length=40)] = "",
) -> HTMLResponse:
    """Shows the empty form for a new checklist, optionally for a work package.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param project: Project from the path.
    :param package: Id of the work package to preselect.
    :return: The page.
    """
    return render_checklist_form(request, ctx, db, project, ChecklistForm(package_id=package))


@router.post("/projects/{project_id}/checklists", response_model=None)
def create_checklist_route(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    project: ProjectByPath,
    form: Annotated[ChecklistForm, Form()],
) -> Response:
    """Adds a checklist to the project and opens it to add the items.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param project: Project from the path.
    :param form: The sent form.
    :return: Redirect to the new checklist, or the form with the error.
    """
    try:
        checklist = create_checklist(db, ctx.group, project, checklist_values(form))
    except PlanningError as error:
        db.rollback()
        project = db.get(PlanningProject, project.id)
        return render_checklist_form(
            request, ctx, db, project, form, errors={error.field or "name": str(error)}
        )
    db.commit()
    flash(request, _("Checkliste „{name}“ angelegt.").format(name=checklist.name))
    return redirect_to(checklist_path(ctx, checklist.id))


def _page_context(
    ctx: GroupContext, db: DbSession, checklist: PlanningChecklist
) -> dict[str, object]:
    """Gathers what the page and the print view of a checklist show.

    :param ctx: Group context of the request.
    :param db: Database session.
    :param checklist: The checklist.
    :return: Project, package, items, names of who ticked and the progress.
    """
    project = db.get(PlanningProject, checklist.project_id)
    entries = items(db, checklist)
    package = next(
        (each for each in packages(db, project) if each.id == checklist.package_id), None
    )
    return {
        "ctx": ctx,
        "checklist": checklist,
        "project": project,
        "item_project": project,
        "package": package,
        "items": entries,
        "names": checker_names(db, entries),
        "progress": progress_of(db, [checklist.id]).get(checklist.id),
        "base": checklist_path(ctx, checklist.id),
        "project_url": project_path(ctx, project),
    }


@router.get("/checklists/{checklist_id}", response_class=HTMLResponse)
def show_checklist(
    request: Request, ctx: GroupAccess, db: DbSession, checklist: ChecklistByPath
) -> HTMLResponse:
    """Shows a checklist to tick off, with the form for a new item for the organisers.

    :param request: Current request.
    :param ctx: Group context; the registry checked the read permission.
    :param db: Database session.
    :param checklist: Checklist from the path.
    :return: The page.
    """
    context = _page_context(ctx, db, checklist)
    return templates.TemplateResponse(
        request,
        "organisation/checklist.html",
        {
            **context,
            "members": member_choices(db, ctx.group) if ctx.can(WRITE) else [],
            "values": ItemForm(),
            "errors": {},
            "view": "checklist",
            **item_row_context(ctx),
        },
    )


@router.get("/checklists/{checklist_id}/print", response_class=HTMLResponse)
def print_checklist(
    request: Request, ctx: GroupAccess, db: DbSession, checklist: ChecklistByPath
) -> HTMLResponse:
    """Shows the print view of a checklist with boxes to tick off on paper.

    :param request: Current request.
    :param ctx: Group context; the registry checked the read permission.
    :param db: Database session.
    :param checklist: Checklist from the path.
    :return: The page, a sheet of its own without the frame of the app.
    """
    return templates.TemplateResponse(
        request,
        "organisation/checklist_print.html",
        {
            **_page_context(ctx, db, checklist),
            "group": ctx.group,
            "back_url": checklist_path(ctx, checklist.id),
            "design_url": f"/g/{ctx.group.slug}/design.css",
            "logo_url": f"/g/{ctx.group.slug}/logo",
        },
    )


@router.get("/checklists/{checklist_id}/edit", response_class=HTMLResponse)
def edit_checklist(
    request: Request, ctx: OrganisationWriteAccess, db: DbSession, checklist: ChecklistByPath
) -> HTMLResponse:
    """Shows the form of a checklist with its values.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param checklist: Checklist from the path.
    :return: The page.
    """
    project = db.get(PlanningProject, checklist.project_id)
    form = checklist_form_of(checklist).stamped()
    return render_checklist_form(request, ctx, db, project, form, checklist)


@router.post("/checklists/{checklist_id}", response_model=None)
def update_checklist_route(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    checklist: ChecklistByPath,
    form: Annotated[ChecklistForm, Form()],
) -> Response:
    """Saves the changed form of a checklist.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param checklist: Checklist from the path.
    :param form: The sent form.
    :return: Redirect to the checklist, or the form with the error.
    """
    try:
        refuse_stale(db, ctx.group.id, form, lambda: checklist_form_of(checklist))
        update_checklist(db, checklist, checklist_values(form))
    except PlanningError as error:
        db.rollback()
        checklist = checklist_in_group(db, ctx.group, checklist.id)
        project = db.get(PlanningProject, checklist.project_id)
        return render_checklist_form(
            request, ctx, db, project, form, checklist, errors={error.field or "name": str(error)}
        )
    db.commit()
    flash(request, _("Checkliste gespeichert."))
    return redirect_to(checklist_path(ctx, checklist.id))


@router.post("/checklists/{checklist_id}/move", response_model=None)
def move_checklist_route(
    ctx: OrganisationWriteAccess,
    db: DbSession,
    checklist: ChecklistByPath,
    form: Annotated[MoveForm, Form()],
) -> Response:
    """Moves a checklist one place up or down among the lists of its project.

    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param checklist: Checklist from the path.
    :param form: ``up`` or ``down``; anything else keeps the place.
    :return: Redirect to the checklists of the project.
    """
    project = db.get(PlanningProject, checklist.project_id)
    siblings = checklists(db, project)
    index = next(i for i, each in enumerate(siblings) if each.id == checklist.id)
    if _step(form):
        move_checklist(db, checklist, index + _step(form))
        db.commit()
    return redirect_to(checklists_anchor(ctx, checklist.project_id))


@router.post("/checklists/{checklist_id}/reset", response_model=None)
def reset_checklist_route(
    request: Request, ctx: OrganisationWriteAccess, db: DbSession, checklist: ChecklistByPath
) -> Response:
    """Clears every tick of a checklist, e.g. for the second day of a festival.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param checklist: Checklist from the path.
    :return: Redirect to the checklist.
    """
    cleared = reset_checklist(db, checklist)
    db.commit()
    flash(request, _("Checkliste zurückgesetzt, {count} Haken entfernt.").format(count=cleared))
    return redirect_to(checklist_path(ctx, checklist.id))


@router.post("/checklists/{checklist_id}/delete", response_model=None)
def delete_checklist_route(
    request: Request, ctx: OrganisationWriteAccess, db: DbSession, checklist: ChecklistByPath
) -> Response:
    """Deletes a checklist with its items.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param checklist: Checklist from the path.
    :return: Redirect to the checklists of the project.
    """
    name, project_id = checklist.name, checklist.project_id
    delete_checklist(db, checklist)
    db.commit()
    flash(request, _("Checkliste „{name}“ gelöscht.").format(name=name))
    return redirect_to(checklists_anchor(ctx, project_id))


# --- Items ----------------------------------------------------------------------------------


@router.post("/checklists/{checklist_id}/items", response_model=None)
def create_item_route(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    checklist: ChecklistByPath,
    form: Annotated[ItemForm, Form()],
) -> Response:
    """Adds an item to a checklist from the form below the list.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param checklist: Checklist from the path.
    :param form: The sent form.
    :return: Redirect to the form below the list, or the page with the error.
    """
    try:
        create_item(db, ctx.group, checklist, item_values(form))
    except PlanningError as error:
        db.rollback()
        checklist = checklist_in_group(db, ctx.group, checklist.id)
        context = _page_context(ctx, db, checklist)
        return templates.TemplateResponse(
            request,
            "organisation/checklist.html",
            {
                **context,
                "members": member_choices(db, ctx.group),
                "values": form,
                "errors": {error.field or "title": str(error)},
                "view": "checklist",
                **item_row_context(ctx),
            },
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    db.commit()
    return redirect_to(f"{checklist_path(ctx, checklist.id)}#neuer-punkt")


def render_item_form(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    item: PlanningChecklistItem,
    form: ItemForm,
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders the form to change a checklist item.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param item: The item.
    :param form: Values to show.
    :param errors: Message by field.
    :return: The page, status 400 with errors.
    """
    checklist = db.get(PlanningChecklist, item.checklist_id)
    return templates.TemplateResponse(
        request,
        "organisation/checklist_item_form.html",
        {
            "ctx": ctx,
            "item": item,
            "checklist": checklist,
            "values": form,
            "errors": errors or {},
            "members": member_choices(db, ctx.group),
            "org_base": f"/g/{ctx.group.slug}/organisation",
            "back": f"{checklist_path(ctx, checklist.id)}#item-{item.id}",
        },
        status_code=status.HTTP_400_BAD_REQUEST if errors else status.HTTP_200_OK,
    )


@router.get("/checklist-items/{checklist_item_id}/edit", response_class=HTMLResponse)
def edit_item(
    request: Request, ctx: OrganisationWriteAccess, db: DbSession, item: ItemByPath
) -> HTMLResponse:
    """Shows the form of a checklist item with its values.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param item: Item from the path.
    :return: The page.
    """
    return render_item_form(request, ctx, db, item, item_form_of(item).stamped())


@router.post("/checklist-items/{checklist_item_id}", response_model=None)
def update_item_route(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    item: ItemByPath,
    form: Annotated[ItemForm, Form()],
) -> Response:
    """Saves the changed form of a checklist item.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param item: Item from the path.
    :param form: The sent form.
    :return: Redirect to the item in its list, or the form with the error.
    """
    try:
        refuse_stale(db, ctx.group.id, form, lambda: item_form_of(item))
        update_item(db, ctx.group, item, item_values(form))
    except PlanningError as error:
        db.rollback()
        item = item_in_group(db, ctx.group, item.id)
        return render_item_form(
            request, ctx, db, item, form, errors={error.field or "title": str(error)}
        )
    db.commit()
    flash(request, _("Punkt gespeichert."))
    return redirect_to(f"{checklist_path(ctx, item.checklist_id)}#item-{item.id}")


@router.post("/checklist-items/{checklist_item_id}/move", response_model=None)
def move_item_route(
    ctx: OrganisationWriteAccess,
    db: DbSession,
    item: ItemByPath,
    form: Annotated[MoveForm, Form()],
) -> Response:
    """Moves a checklist item one place up or down in its list.

    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param item: Item from the path.
    :param form: ``up`` or ``down``; anything else keeps the place.
    :return: Redirect to the item in its list.
    """
    siblings = items(db, db.get(PlanningChecklist, item.checklist_id))
    index = next(i for i, each in enumerate(siblings) if each.id == item.id)
    if _step(form):
        move_item(db, item, index + _step(form))
        db.commit()
    return redirect_to(f"{checklist_path(ctx, item.checklist_id)}#item-{item.id}")


@router.post("/checklist-items/{checklist_item_id}/delete", response_model=None)
def delete_item_route(
    request: Request, ctx: OrganisationWriteAccess, db: DbSession, item: ItemByPath
) -> Response:
    """Deletes a checklist item.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param item: Item from the path.
    :return: Redirect to its list.
    """
    title, checklist_id = item.title, item.checklist_id
    delete_item(db, item)
    db.commit()
    flash(request, _("Punkt „{title}“ gelöscht.").format(title=title))
    return redirect_to(checklist_path(ctx, checklist_id))


@router.post("/checklist-items/{checklist_item_id}/check", response_model=None)
def check_item_route(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    item: ItemByPath,
    form: Annotated[CheckForm, Form()],
) -> Response:
    """Ticks a checklist item off or clears the tick, for the organisers.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param item: Item from the path.
    :param form: Whether it is ticked and the view that sent it.
    :return: The row again for htmx, else a redirect back to the list.
    """
    set_item_checked(db, item, form.checked, ctx.user)
    db.commit()
    if is_htmx(request):
        return render_item_row(request, ctx, db, item, form.view)
    return redirect_to(back_after_check(ctx, item, form.view))
