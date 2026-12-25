# SPDX-License-Identifier: AGPL-3.0-or-later
"""Page "Meine Aufgaben" (#444): the tasks assigned to the member asking, with status and notes.

A personal router of the module (``ModuleSpec.load_personal_routers``): the registry only checks
that the group has the module on, the routes need ``organisation.eigene`` and no read permission.
On their own task the member sets the status (open, in progress, done) and writes a note, nothing
else (decision of 05.12.2026); checklist items assigned to them (#447) they tick off or untick.
Task and item come from the path (``get_my_task``, ``get_my_item``) before the form is read, so
another member's one answers 404 like an unknown one. An app admin or service user without
membership has no own tasks and gets 404 everywhere here. The page links the feedback (#620) of
every project the member has a duty in, the only way there without the read permission.
"""

import uuid
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, Response

from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.modules.organisation.access import OrganisationOwnAccess
from tutti.modules.organisation.cash import my_registers
from tutti.modules.organisation.checklist_routes import (
    CheckForm,
    back_after_check,
    item_row_context,
    render_item_row,
)
from tutti.modules.organisation.checklists import set_item_checked
from tutti.modules.organisation.info_sheet_pdf import own_document
from tutti.modules.organisation.mine import (
    MyChecklistItem,
    MyTask,
    check_own_change,
    check_own_item_change,
    mine_sections,
    my_checklist_item,
    my_task,
)
from tutti.modules.organisation.routes import row_context
from tutti.modules.organisation.service import (
    MAX_NOTE,
    OWN_TASK_STATUSES,
    TASK_STATUS_LABELS,
    PlanningError,
    add_task_note,
    set_task_status,
)
from tutti.modules.organisation.task_routes import (
    StatusForm,
    back_after_refusal,
    back_after_tick,
    is_htmx,
    render_task_row,
)
from tutti.print_sheets import SheetFormat, format_of
from tutti.ratelimit import enforce
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/organisation", tags=["organisation"])


def get_my_task(task_id: uuid.UUID, ctx: OrganisationOwnAccess, db: DbSession) -> MyTask:
    """Loads the task of the path if it is assigned to the member asking.

    :param task_id: Id from the path.
    :param ctx: Group context with ``organisation.eigene``.
    :param db: Database session of the request.
    :return: The task with project and notes.
    :raises HTTPException: 404 for another member's task, a task of another group or without
        membership.
    """
    try:
        return my_task(db, ctx, task_id)
    except LookupError:
        raise not_found() from None


MyTaskByPath = Annotated[MyTask, Depends(get_my_task)]


@router.get("/mine", response_class=HTMLResponse)
def my_tasks_page(request: Request, ctx: OrganisationOwnAccess, db: DbSession) -> HTMLResponse:
    """Shows the sections of "Meine Aufgaben", the own cash registers and the links to feedback.

    :param request: Current request.
    :param ctx: Group context with ``organisation.eigene``.
    :param db: Database session of the request.
    :return: The page.
    :raises HTTPException: 404 without membership.
    """
    try:
        sections = mine_sections(db, ctx)
    except LookupError:
        raise not_found() from None
    # Projects of the member's duties, each with a link to its feedback (#620); members without the
    # read permission reach it only from here
    projects = {
        entry.project.id: entry.project for section in sections for entry in section.entries
    }
    return templates.TemplateResponse(
        request,
        "organisation/mine.html",
        {
            "ctx": ctx,
            "sections": sections,
            # Open cash registers the member counts (#698), left out without any
            "cash_registers": my_registers(db, ctx),
            "feedback_projects": sorted(projects.values(), key=lambda each: each.name.lower()),
            "view": "mine",
            **row_context(ctx),
            # Checklist items of the member (#447) share the row partial with the checklist page
            **item_row_context(ctx),
        },
    )


@router.post("/mine/{task_id}/status", response_model=None)
def my_task_status(
    request: Request,
    ctx: OrganisationOwnAccess,
    db: DbSession,
    entry: MyTaskByPath,
    form: Annotated[StatusForm, Form()],
) -> Response:
    """Sets the status of the member's own task: open, in progress or done.

    :param request: Current request.
    :param ctx: Group context with ``organisation.eigene``.
    :param db: Database session of the request.
    :param entry: The member's task from the path.
    :param form: New status and the view that sent it.
    :return: The row again for htmx, else a redirect back.
    """
    task = entry.task
    allowed = {value.value: value for value in OWN_TASK_STATUSES}
    if form.status not in allowed:
        flash(request, _("Diesen Status setzen die Organisatoren."), "danger")
        return back_after_refusal(request, back_after_tick(ctx, task, form.view))
    try:
        check_own_change(entry)
    except PlanningError as error:
        flash(request, str(error), "danger")
        return back_after_refusal(request, back_after_tick(ctx, task, form.view))
    set_task_status(db, task, allowed[form.status], ctx.user)
    db.commit()
    if is_htmx(request):
        return render_task_row(request, ctx, db, task, form.view)
    flash(request, _("Status: {status}.").format(status=TASK_STATUS_LABELS[task.status]))
    return redirect_to(back_after_tick(ctx, task, form.view))


@router.post("/mine/{task_id}/note", response_model=None)
def my_task_note(
    request: Request,
    ctx: OrganisationOwnAccess,
    db: DbSession,
    entry: MyTaskByPath,
    note: Annotated[str, Form(max_length=MAX_NOTE)] = "",
    view: Annotated[str, Form(max_length=16)] = "mine",
) -> Response:
    """Adds a note of the member to their own task, e.g. how far it is.

    :param request: Current request.
    :param ctx: Group context with ``organisation.eigene``.
    :param db: Database session of the request.
    :param entry: The member's task from the path.
    :param note: The text.
    :param view: The view that sent it, where the member returns to.
    :return: Redirect back to the task.
    """
    try:
        check_own_change(entry)
        add_task_note(db, entry.task, note)
    except PlanningError as error:
        db.rollback()
        flash(request, str(error), "danger", field=error.field)
    else:
        db.commit()
        flash(request, _("Notiz gespeichert."))
    return redirect_to(back_after_tick(ctx, entry.task, view))


def get_my_item(
    checklist_item_id: uuid.UUID, ctx: OrganisationOwnAccess, db: DbSession
) -> MyChecklistItem:
    """Loads the checklist item of the path if it is assigned to the member asking (#447).

    :param checklist_item_id: Id from the path.
    :param ctx: Group context with ``organisation.eigene``.
    :param db: Database session of the request.
    :return: The item with list and project.
    :raises HTTPException: 404 for another member's item, an item of another group or without
        membership.
    """
    try:
        return my_checklist_item(db, ctx, checklist_item_id)
    except LookupError:
        raise not_found() from None


MyItemByPath = Annotated[MyChecklistItem, Depends(get_my_item)]


@router.post("/mine/checklist-items/{checklist_item_id}/check", response_model=None)
def my_item_check(
    request: Request,
    ctx: OrganisationOwnAccess,
    db: DbSession,
    entry: MyItemByPath,
    form: Annotated[CheckForm, Form()],
) -> Response:
    """Ticks off the member's own checklist item or clears the tick (#447).

    :param request: Current request.
    :param ctx: Group context with ``organisation.eigene``.
    :param db: Database session of the request.
    :param entry: The member's item from the path.
    :param form: Whether it is ticked and the view that sent it.
    :return: The row again for htmx, else a redirect back.
    """
    item = entry.item
    try:
        check_own_item_change(entry)
    except PlanningError as error:
        flash(request, str(error), "danger")
        return back_after_refusal(request, back_after_check(ctx, item, form.view))
    set_item_checked(db, item, form.checked, ctx.user)
    db.commit()
    if is_htmx(request):
        return render_item_row(request, ctx, db, item, form.view)
    return redirect_to(back_after_check(ctx, item, form.view))


@router.get("/mine/info-sheet.pdf")
def my_info_sheet(
    request: Request,
    ctx: OrganisationOwnAccess,
    db: DbSession,
    project_id: Annotated[str, Query(max_length=50)] = "",
    format: Annotated[str, Query(max_length=4)] = SheetFormat.A5_TWO_UP.value,  # noqa: A002
    sides: Annotated[str, Query(max_length=8)] = "one",
) -> Response:
    """Sends the own info sheet of the member (#607) as PDF.

    :param request: Current request.
    :param ctx: Group context with ``organisation.eigene``.
    :param db: Database session of the request.
    :param project_id: The project, empty for every open project with own duties.
    :param format: ``a5`` (default) or ``a4``.
    :param sides: ``one`` (default) or ``both``.
    :return: The PDF as download.
    :raises HTTPException: 404 without membership or own sheet, 429 above the limit ``shifts``.
    """
    enforce(request, "shifts", str(ctx.user.id))
    try:
        project = uuid.UUID(project_id) if project_id else None
    except ValueError:
        raise not_found() from None
    found = own_document(
        db,
        file_store(request.app.state.settings),
        ctx,
        project,
        format_of(format),
        sides == "both",
    )
    if found is None:
        raise not_found()
    pdf, name = found
    return Response(
        pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"attachment; filename*=utf-8''{quote(name)}",
            "Cache-Control": "private, no-store",
        },
    )
