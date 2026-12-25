# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages of the slips of the list to bring (#608): templates in the setup and printing.

Below ``/g/{slug}/organisation``:

- ``/print-templates/slips/new``, ``/print-templates/slips/{slip_template_id}`` add or change a
  slip template of the group (name, heading, text, ingredients) on the page "Druckvorlagen";
  ``…/image`` uploads its picture, ``…/image/delete`` removes it, ``…/delete`` deletes the
  template, ``…/{side}.png`` draws front or back of a sample slip for the preview.
  ``/print-templates/slips/example`` creates the example "Kuchen" with the drawing of a cake.
  All of it needs ``organisation.vorlagen``.
- ``/projects/{project_id}/bring-slips`` chooses what to print: a day, a category, a selection of
  pledges or a single one, unsure pledges or not, blank slips, the format; ``…/bring-slips.pdf``
  gives the numbers and sends the PDF. Printing needs ``organisation.helfer``, like keeping the
  pledges.

A template, project or pledge of another group answers 404. Phone numbers never reach a slip.
"""

import uuid
from typing import Annotated
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, Response
from pydantic import Field

from tutti.access import GroupAccess, GroupContext
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.flash import flash
from tutti.forms import day_or_none
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.models import PlanningBringSlipTemplate, QuotaMetric
from tutti.modules.organisation.access import (
    TEMPLATES,
    OrganisationHelpersAccess,
    OrganisationTemplatesAccess,
)
from tutti.modules.organisation.bring import bring_list
from tutti.modules.organisation.bring_slip_pdf import (
    pdf_file_name,
    sample_preview,
    slips_document,
)
from tutti.modules.organisation.bring_slips import (
    MAX_BLANK,
    MAX_IMAGE_BYTES,
    MAX_INGREDIENTS,
    PLACEHOLDERS,
    VARIETY_MARK,
    SlipChoice,
    SlipTemplateValues,
    create_example,
    create_slip_template,
    delete_slip_template,
    ingredients_of,
    ingredients_text,
    lock_template,
    numbers_of,
    parse_ingredients,
    pick_slips,
    remove_image,
    set_image,
    template_in_group,
    templates_in_use,
    update_slip_template,
)
from tutti.modules.organisation.print_templates import MAX_TEXT
from tutti.modules.organisation.routes import ProjectByPath, project_path
from tutti.modules.organisation.seen_form import SeenForm, refuse_stale
from tutti.modules.organisation.service import MAX_NAME, PlanningError
from tutti.modules.organisation.shift_routes import org_path
from tutti.print_sheets import FORMAT_LABELS, PRINTER_HINT, SheetFormat, format_of
from tutti.quotas.reconcile import refresh_storage
from tutti.quotas.usage import QuotaExceededError, ensure_room
from tutti.ratelimit import enforce
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/organisation", tags=["organisation"])


class SlipTemplateForm(SeenForm):
    """Fields of a slip template, as text; ingredients one per line."""

    name: str = Field("", max_length=1000)
    title: str = Field("", max_length=1000)
    body: str = Field("", max_length=MAX_TEXT * 2)
    ingredients: str = Field("", max_length=MAX_INGREDIENTS * 200)


# --- Paths and loading --------------------------------------------------------------------------


def templates_path(ctx: GroupContext) -> str:
    """Builds the path of the page "Druckvorlagen".

    :param ctx: Group context.
    :return: ``/g/<slug>/organisation/print-templates``.
    """
    return f"{org_path(ctx)}/print-templates"


def slip_template_path(ctx: GroupContext, template_id: uuid.UUID) -> str:
    """Builds the path of a slip template.

    :param ctx: Group context.
    :param template_id: Id of the template.
    :return: ``/g/<slug>/organisation/print-templates/slips/<id>``.
    """
    return f"{templates_path(ctx)}/slips/{template_id}"


def slips_path(ctx: GroupContext, project_id: uuid.UUID) -> str:
    """Builds the path of the print page of the slips of a project.

    :param ctx: Group context.
    :param project_id: Id of the project.
    :return: ``/g/<slug>/organisation/projects/<id>/bring-slips``.
    """
    return f"{org_path(ctx)}/projects/{project_id}/bring-slips"


def get_slip_template(
    slip_template_id: uuid.UUID, ctx: GroupAccess, db: DbSession
) -> PlanningBringSlipTemplate:
    """Loads the slip template of the path.

    :param slip_template_id: Id from the path.
    :param ctx: Group context.
    :param db: Database session.
    :return: The template.
    :raises HTTPException: 404 for a template of another group.
    """
    try:
        return template_in_group(db, ctx.group, slip_template_id)
    except LookupError:
        raise not_found() from None


SlipTemplateByPath = Annotated[PlanningBringSlipTemplate, Depends(get_slip_template)]


def slip_form_of(template: PlanningBringSlipTemplate) -> SlipTemplateForm:
    """Fills the form with the values of a template, the inverse of ``_values``.

    :param template: The template.
    :return: The form.
    """
    return SlipTemplateForm(
        name=template.name,
        title=template.title or "",
        body=template.body or "",
        ingredients=ingredients_text(ingredients_of(template)),
    )


def _values(form: SlipTemplateForm) -> SlipTemplateValues:
    """Turns the sent form into values.

    :param form: The sent form.
    :return: The values.
    """
    return SlipTemplateValues(
        name=form.name,
        title=form.title,
        body=form.body,
        ingredients=parse_ingredients(form.ingredients),
    )


# --- Templates ----------------------------------------------------------------------------------


def render_template_form(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    template: PlanningBringSlipTemplate | None,
    form: SlipTemplateForm | None = None,
    error: PlanningError | None = None,
) -> HTMLResponse:
    """Renders the form of a slip template, with picture and preview for a saved one.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session.
    :param template: The template, ``None`` for a new one.
    :param form: Values as sent, shown again with the message.
    :param error: The refused value.
    :return: The page, status 422 with a message.
    """
    if form is None and template is not None:
        form = slip_form_of(template).stamped()
    if error is not None and error.field is not None:
        # The ingredients are one text of the page, whichever of them is meant
        error.field = error.field.partition(".")[0]
    stamp = int(template.updated_at.timestamp()) if template is not None else 0
    return templates.TemplateResponse(
        request,
        "organisation/bring_slip_template.html",
        {
            "ctx": ctx,
            "template": template,
            "values": form or SlipTemplateForm(),
            "error": error,
            "placeholders": PLACEHOLDERS,
            "variety_mark": str(VARIETY_MARK),
            "max_text": MAX_TEXT,
            "max_name": MAX_NAME,
            "max_ingredients": MAX_INGREDIENTS,
            "usage": templates_in_use(db, ctx.group).get(template.id, 0) if template else 0,
            "back_url": f"{templates_path(ctx)}#zettel",
            "base": slip_template_path(ctx, template.id) if template else None,
            "create_url": f"{templates_path(ctx)}/slips/new",
            "preview_stamp": stamp,
        },
        status_code=422 if error else 200,
    )


@router.post("/print-templates/slips/example", response_model=None)
def create_example_route(
    request: Request, ctx: OrganisationTemplatesAccess, db: DbSession
) -> Response:
    """Creates the example "Kuchen" with texts, ingredients and the drawing of a cake.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session.
    :return: Redirect to the new template, or back to the page with the message.
    """
    settings = request.app.state.settings
    store = file_store(settings)
    try:
        ensure_room(db, settings, ctx.group.account_id, QuotaMetric.STORAGE, ctx.group.id)
        template = create_example(db, store, ctx.group)
    except QuotaExceededError as error:
        db.rollback()
        flash(request, error.message, "danger")
        return redirect_to(f"{templates_path(ctx)}#zettel")
    except PlanningError as error:
        db.rollback()
        flash(request, str(error), "danger")
        return redirect_to(f"{templates_path(ctx)}#zettel")
    refresh_storage(db, store, ctx.group.account_id)
    db.commit()
    flash(request, _("Zettelvorlage „{name}“ angelegt.").format(name=template.name))
    return redirect_to(slip_template_path(ctx, template.id))


@router.get("/print-templates/slips/new", response_class=HTMLResponse)
def new_template_page(
    request: Request, ctx: OrganisationTemplatesAccess, db: DbSession
) -> HTMLResponse:
    """Shows the form of a new slip template.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session.
    :return: The page.
    """
    return render_template_form(request, ctx, db, None)


@router.post("/print-templates/slips/new", response_model=None)
def create_template_route(
    request: Request,
    ctx: OrganisationTemplatesAccess,
    db: DbSession,
    form: Annotated[SlipTemplateForm, Form()],
) -> Response:
    """Adds a slip template.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session.
    :param form: The sent form.
    :return: Redirect to the template, or the form with the message.
    """
    try:
        template = create_slip_template(db, ctx.group, _values(form))
    except PlanningError as error:
        db.rollback()
        return render_template_form(request, ctx, db, None, form, error)
    db.commit()
    flash(request, _("Zettelvorlage „{name}“ angelegt.").format(name=template.name))
    return redirect_to(slip_template_path(ctx, template.id))


@router.get("/print-templates/slips/{slip_template_id}", response_class=HTMLResponse)
def template_page(
    request: Request,
    ctx: OrganisationTemplatesAccess,
    db: DbSession,
    template: SlipTemplateByPath,
) -> HTMLResponse:
    """Shows a slip template with picture and preview.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session.
    :param template: Template from the path.
    :return: The page.
    """
    return render_template_form(request, ctx, db, template)


@router.post("/print-templates/slips/{slip_template_id}", response_model=None)
def update_template_route(
    request: Request,
    ctx: OrganisationTemplatesAccess,
    db: DbSession,
    template: SlipTemplateByPath,
    form: Annotated[SlipTemplateForm, Form()],
) -> Response:
    """Changes a slip template.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session.
    :param template: Template from the path.
    :param form: The sent form.
    :return: Redirect to the template, or the form with the message.
    """
    try:
        refuse_stale(db, ctx.group.id, form, lambda: slip_form_of(template))
        update_slip_template(db, ctx.group, template, _values(form))
    except PlanningError as error:
        db.rollback()
        return render_template_form(request, ctx, db, template, form, error)
    db.commit()
    flash(request, _("Zettelvorlage gespeichert."))
    return redirect_to(slip_template_path(ctx, template.id))


@router.post("/print-templates/slips/{slip_template_id}/delete", response_model=None)
def delete_template_route(
    request: Request,
    ctx: OrganisationTemplatesAccess,
    db: DbSession,
    template: SlipTemplateByPath,
) -> Response:
    """Deletes a slip template with its picture; categories using it keep their numbers.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session.
    :param template: Template from the path.
    :return: Redirect to the page "Druckvorlagen".
    """
    store = file_store(request.app.state.settings)
    delete_slip_template(db, store, template)
    refresh_storage(db, store, ctx.group.account_id)
    db.commit()
    flash(request, _("Zettelvorlage gelöscht."))
    return redirect_to(f"{templates_path(ctx)}#zettel")


@router.post("/print-templates/slips/{slip_template_id}/image", response_model=None)
def upload_image_route(
    request: Request,
    ctx: OrganisationTemplatesAccess,
    db: DbSession,
    template: SlipTemplateByPath,
    image: Annotated[UploadFile, File()],
) -> Response:
    """Replaces the picture of a slip template.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session.
    :param template: Template from the path.
    :param image: The uploaded PNG, JPEG or WebP.
    :return: Redirect to the template, or the form with the message.
    :raises HTTPException: 429 above the limit ``upload``.
    """
    enforce(request, "upload", str(ctx.user.id))
    settings = request.app.state.settings
    store = file_store(settings)
    try:
        # Before the counter, as when its picture is removed
        lock_template(db, template)
        ensure_room(db, settings, ctx.group.account_id, QuotaMetric.STORAGE)
        set_image(db, store, template, image.file.read(MAX_IMAGE_BYTES + 1))
    except QuotaExceededError as error:
        db.rollback()
        return render_template_form(
            request, ctx, db, template, error=PlanningError(error.message, "image")
        )
    except PlanningError as error:
        db.rollback()
        return render_template_form(request, ctx, db, template, error=error)
    refresh_storage(db, store, ctx.group.account_id)
    db.commit()
    flash(request, _("Bild gespeichert."))
    return redirect_to(slip_template_path(ctx, template.id))


@router.post("/print-templates/slips/{slip_template_id}/image/delete", response_model=None)
def delete_image_route(
    request: Request,
    ctx: OrganisationTemplatesAccess,
    db: DbSession,
    template: SlipTemplateByPath,
) -> Response:
    """Removes the picture of a slip template.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session.
    :param template: Template from the path.
    :return: Redirect to the template.
    """
    store = file_store(request.app.state.settings)
    remove_image(db, store, template)
    refresh_storage(db, store, ctx.group.account_id)
    db.commit()
    flash(request, _("Bild entfernt."))
    return redirect_to(slip_template_path(ctx, template.id))


@router.get("/print-templates/slips/{slip_template_id}/{side}.png")
def template_preview(
    request: Request,
    ctx: OrganisationTemplatesAccess,
    template: SlipTemplateByPath,
    side: str,
) -> Response:
    """Draws front or back of a sample slip of the template, for the preview.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param template: Template from the path.
    :param side: ``front`` or ``back``.
    :return: The PNG.
    :raises HTTPException: 404 for another side, 429 above the limit ``shifts``.
    """
    if side not in ("front", "back"):
        raise not_found()
    enforce(request, "shifts", str(ctx.user.id))
    front, back = sample_preview(file_store(request.app.state.settings), ctx.group, template)
    return Response(
        front if side == "front" else back,
        media_type="image/png",
        headers={"Cache-Control": "private, no-store"},
    )


# --- Printing -----------------------------------------------------------------------------------


def _ids(values: list[str]) -> tuple[uuid.UUID, ...]:
    """Reads ids of the query, skipping nonsense.

    :param values: The texts.
    :return: The ids.
    """
    result = []
    for value in values:
        try:
            result.append(uuid.UUID(value))
        except ValueError:
            continue
    return tuple(result)


def _blank(value: str) -> int:
    """Reads the number of blank slips; nonsense counts as none.

    :param value: The text.
    :return: The number, cut to 0 to ``MAX_BLANK``.
    """
    try:
        return max(0, min(MAX_BLANK, int(value or 0)))
    except ValueError:
        return 0


@router.get("/projects/{project_id}/bring-slips", response_class=HTMLResponse)
def slips_print_page(
    request: Request,
    ctx: OrganisationHelpersAccess,
    db: DbSession,
    project: ProjectByPath,
    day: Annotated[str, Query(max_length=20)] = "",
    category: Annotated[str, Query(max_length=50)] = "",
) -> HTMLResponse:
    """Shows what to print: categories of a day with their pledges and numbers, blank slips.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param project: Project from the path.
    :param day: Day ``YYYY-MM-DD`` to show first, empty for the first day with categories.
    :param category: Category to preselect, empty for every category of the day.
    :return: The page.
    """
    current = bring_list(db, ctx.group, project)
    with_categories = [each for each in current.days if each.views]
    chosen = day_or_none(day)
    shown = next((each for each in with_categories if each.day.day == chosen), None)
    if shown is None and with_categories:
        shown = with_categories[0]
    selected = _ids([category])
    return templates.TemplateResponse(
        request,
        "organisation/bring_slips.html",
        {
            "ctx": ctx,
            "project": project,
            "days": with_categories,
            "shown": shown,
            "selected_category": selected[0] if selected else None,
            "numbers_of": numbers_of,
            "formats": {key.value: label for key, label in FORMAT_LABELS.items()},
            "printer_hint": PRINTER_HINT,
            "max_blank": MAX_BLANK,
            "base": slips_path(ctx, project.id),
            "list_url": f"{project_path(ctx, project)}/bring-list",
            "org_base": org_path(ctx),
            "templates_url": f"{templates_path(ctx)}#zettel",
            "can_templates": ctx.can(TEMPLATES),
        },
    )


@router.get("/projects/{project_id}/bring-slips.pdf")
def slips_pdf(
    request: Request,
    ctx: OrganisationHelpersAccess,
    db: DbSession,
    project: ProjectByPath,
    day: Annotated[str, Query(max_length=20)] = "",
    category_id: Annotated[str, Query(max_length=50)] = "",
    pledge_id: Annotated[list[str] | None, Query(max_length=500)] = None,
    tentative: Annotated[str, Query(max_length=5)] = "",
    blank: Annotated[str, Query(max_length=5)] = "0",
    blank_only: Annotated[str, Query(max_length=5)] = "",
    format: Annotated[str, Query(max_length=4)] = SheetFormat.A5_TWO_UP.value,  # noqa: A002
    sides: Annotated[str, Query(max_length=8)] = "both",
) -> Response:
    """Gives the numbers of the chosen slips and sends them as PDF.

    A choice without any slip or with more than one PDF takes goes back to the print page with
    a hint; nothing is numbered then.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param project: Project from the path.
    :param day: Day ``YYYY-MM-DD``, empty for every day.
    :param category_id: One category, empty for every category of the day.
    :param pledge_id: Only these pledges; none for all of the categories.
    :param tentative: ``1`` to print unsure pledges too.
    :param blank: Blank slips per category.
    :param blank_only: ``1`` for blank slips only.
    :param format: ``a5`` (two on A4 landscape, default) or ``a4``.
    :param sides: ``both`` (default) or ``one``.
    :return: The PDF as download, or the way back to the print page.
    :raises HTTPException: 429 above the limit ``shifts``.
    """
    enforce(request, "shifts", str(ctx.user.id))
    back = slips_path(ctx, project.id) + (f"?{urlencode({'day': day})}" if day else "")
    chosen_category = _ids([category_id])
    choice = SlipChoice(
        day=day_or_none(day),
        category_id=chosen_category[0] if chosen_category else None,
        pledge_ids=_ids(pledge_id or []),
        tentative=bool(tentative),
        blank=_blank(blank),
        blank_only=bool(blank_only),
    )
    store = file_store(request.app.state.settings)
    try:
        parts = pick_slips(db, ctx.group, project, choice)
        pdf = slips_document(
            db, store, ctx.group, project, parts, format_of(format), sides != "one"
        )
    except PlanningError as error:
        db.rollback()
        flash(request, str(error), "warning")
        return redirect_to(back)
    db.commit()
    return Response(
        pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": (
                f"attachment; filename*=utf-8''{quote(pdf_file_name(project.name))}"
            ),
            "Cache-Control": "private, no-store",
        },
    )
