# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages of the info sheets for helpers (#607) and of the print templates of the group.

Below ``/g/{slug}/organisation``:

- ``/print-templates`` "Druckvorlagen" in the setup of the module (``admin_nav``): the default
  texts of every kind of printed sheet (``print_templates.PRINT_KINDS``), one section per kind,
  for ``organisation.schichten``, and the slip templates of the list to bring (#608, pages in
  ``bring_slip_routes``) for ``organisation.vorlagen``; the page opens with either right and
  shows each section to its holders. ``…/{print_kind}`` saves the texts of one kind,
  ``…/{print_kind}/reset`` brings back the built-in texts.
- ``/projects/{project_id}/info-sheet`` sets up the info sheet of a project: texts, picture,
  contact with phone number, sections on or off, and a preview of front and back
  (``…/info-sheet/front.png``, ``…/back.png``); ``…/info-sheet/reset`` goes back to the default
  texts of the group.
- ``/projects/{project_id}/info-sheets`` prints them: everybody, the sheets changed since the last
  print, a selection, the people of a day or of an area, A5 two on A4 or A4 single, one- or
  double-sided, with the hint for the printer; ``…/info-sheets.pdf`` is the file.

Everything here needs ``organisation.schichten`` besides reading (the registry checks the read
permission); the own sheet under "Meine Aufgaben" is in ``mine_routes``. A project of another
group answers 404, phone numbers of the card index never reach a page or a sheet.
"""

import uuid
from collections.abc import Mapping
from typing import Annotated
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import Field

from tutti.access import GroupContext
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.flash import flash
from tutti.forms import SubmittedForm, day_or_none
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.models import PlanningProject
from tutti.modules.organisation.access import (
    SHIFTS,
    TEMPLATES,
    OrganisationPrintTemplatesAccess,
    OrganisationShiftsAccess,
)
from tutti.modules.organisation.bring_slips import (
    ingredients_of,
    slip_templates,
    templates_in_use,
)
from tutti.modules.organisation.info_sheet_pdf import (
    document_for,
    image_bytes,
    pdf_file_name,
    preview_pages,
)
from tutti.modules.organisation.info_sheets import (
    PersonSheet,
    SheetSet,
    SheetValues,
    changed_keys,
    choose,
    image_choices,
    record_prints,
    reset_sheet,
    save_sheet,
    sheet_image,
    sheet_row,
    sheet_set,
    sheet_values,
)
from tutti.modules.organisation.print_templates import (
    INFO_SHEET_KIND,
    MAX_TEXT,
    PLACEHOLDERS,
    PRINT_KINDS,
    group_texts,
    kind_of,
    reset_group_texts,
    set_group_texts,
)
from tutti.modules.organisation.routes import ProjectByPath, project_path
from tutti.modules.organisation.seen_form import SeenForm, refuse_stale
from tutti.modules.organisation.service import MAX_NAME, PlanningError
from tutti.modules.organisation.shift_routes import org_path, plan_path
from tutti.modules.organisation.shifts import areas, days
from tutti.print_design import load_print_design
from tutti.print_sheets import FORMAT_LABELS, PRINTER_HINT, SheetFormat, format_of
from tutti.ratelimit import enforce
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/organisation", tags=["organisation"])

# Who is printed: everybody, the sheets changed since the last print, a selection, a day, an area
SCOPES = ("all", "changed", "selected", "day", "area")


class SheetForm(SeenForm):
    """Fields of the info sheet of a project, as text; checkboxes are sent only when ticked."""

    intro: str = Field("", max_length=MAX_TEXT * 2)
    plan_note: str = Field("", max_length=MAX_TEXT * 2)
    work_note: str = Field("", max_length=MAX_TEXT * 2)
    closing: str = Field("", max_length=MAX_TEXT * 2)
    contact_name: str = Field("", max_length=1000)
    contact_phone: str = Field("", max_length=1000)
    image_id: str = Field("", max_length=50)
    show_setup_days: str = Field("", max_length=5)
    show_team: str = Field("", max_length=5)
    show_pledges: str = Field("", max_length=5)
    show_tentative: str = Field("", max_length=5)


class TextsForm(SeenForm):
    """Default texts of one kind of printed sheet by the key of their field."""

    texts: dict[str, str] = {}


def texts_form_of(texts: Mapping[str, str | None]) -> TextsForm:
    """Fills the form with the default texts of a kind of sheet.

    :param texts: Text by field, as stored.
    :return: The form.
    """
    return TextsForm(texts={key: text or "" for key, text in texts.items()})


def sheet_path(ctx: GroupContext, project_id: uuid.UUID) -> str:
    """Builds the path of the info sheet of a project.

    :param ctx: Group context.
    :param project_id: Id of the project.
    :return: ``/g/<slug>/organisation/projects/<id>/info-sheet``.
    """
    return f"{org_path(ctx)}/projects/{project_id}/info-sheet"


def sheet_form_of(values: SheetValues) -> SheetForm:
    """Fills the form with values, the inverse of ``_values_of``.

    :param values: The values.
    :return: The form.
    """
    return SheetForm(
        intro=values.intro or "",
        plan_note=values.plan_note or "",
        work_note=values.work_note or "",
        closing=values.closing or "",
        contact_name=values.contact_name or "",
        contact_phone=values.contact_phone or "",
        image_id=str(values.image_id or ""),
        show_setup_days="1" if values.show_setup_days else "",
        show_team="1" if values.show_team else "",
        show_pledges="1" if values.show_pledges else "",
        show_tentative="1" if values.show_tentative else "",
    )


def _values_of(form: SheetForm) -> SheetValues:
    """Turns the sent form into values.

    :param form: The sent form.
    :return: The values; an unknown picture id counts as none and is refused by the check.
    """
    try:
        image_id = uuid.UUID(form.image_id) if form.image_id.strip() else None
    except ValueError:
        image_id = uuid.uuid4()
    return SheetValues(
        intro=form.intro,
        plan_note=form.plan_note,
        work_note=form.work_note,
        closing=form.closing,
        contact_name=form.contact_name,
        contact_phone=form.contact_phone,
        image_id=image_id,
        show_setup_days=bool(form.show_setup_days),
        show_team=bool(form.show_team),
        show_pledges=bool(form.show_pledges),
        show_tentative=bool(form.show_tentative),
    )


# --- Print templates of the group ---------------------------------------------------------------


def render_templates(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    sent: tuple[str, TextsForm] | None = None,
    error: PlanningError | None = None,
) -> HTMLResponse:
    """Renders the page "Druckvorlagen": texts per kind of sheet and the slip templates.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten`` or ``organisation.vorlagen``.
    :param db: Database session.
    :param sent: Key of a kind with its texts as sent, shown again with the message.
    :param error: Why they were refused.
    :return: The page, status 422 with a message.
    """
    can_shifts = ctx.can(SHIFTS)
    can_templates = ctx.can(TEMPLATES)
    sections = []
    for kind in PRINT_KINDS if can_shifts else ():
        form, refused = texts_form_of(group_texts(db, ctx.group, kind.key)).stamped(), None
        if sent is not None and sent[0] == kind.key:
            form, refused = sent[1], error
        sections.append({"kind": kind, "form": form, "error": refused})
    slips = slip_templates(db, ctx.group) if can_templates else []
    return templates.TemplateResponse(
        request,
        "organisation/print_templates.html",
        {
            "ctx": ctx,
            "sections": sections,
            "placeholders": PLACEHOLDERS,
            "max_text": MAX_TEXT,
            "base": f"{org_path(ctx)}/print-templates",
            "can_templates": can_templates,
            "slip_templates": [
                {"row": row, "ingredients": len(ingredients_of(row))} for row in slips
            ],
            "slip_usage": templates_in_use(db, ctx.group) if can_templates else {},
        },
        status_code=422 if error else 200,
    )


@router.get("/print-templates", response_class=HTMLResponse)
def print_templates_page(
    request: Request, ctx: OrganisationPrintTemplatesAccess, db: DbSession
) -> HTMLResponse:
    """Shows the default texts of the printed sheets and the slip templates of the group.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten`` or ``organisation.vorlagen``.
    :param db: Database session.
    :return: The page.
    """
    return render_templates(request, ctx, db)


@router.post("/print-templates/{print_kind}", response_model=None)
def save_print_templates(
    request: Request,
    ctx: OrganisationShiftsAccess,
    db: DbSession,
    print_kind: str,
    form: SubmittedForm,
) -> Response:
    """Saves the default texts of one kind of sheet.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param print_kind: Key of the kind (``PRINT_KINDS``).
    :param form: The texts by key.
    :return: Redirect to the page, or the page with the message.
    :raises HTTPException: 404 for an unknown kind.
    """
    try:
        kind = kind_of(print_kind)
    except LookupError:
        raise not_found() from None
    sent = TextsForm(
        texts={each.key: str(form.get(each.key) or "") for each in kind.fields},
        # Cut to what this app writes, a longer text is none of ours and counts as another state
        seen=str(form.get("seen") or "")[:40],
    )
    try:
        refuse_stale(
            db,
            ctx.group.id,
            sent,
            lambda: texts_form_of(group_texts(db, ctx.group, kind.key)),
        )
        set_group_texts(db, ctx.group, kind.key, sent.texts)
    except PlanningError as error:
        db.rollback()
        return render_templates(request, ctx, db, (kind.key, sent), error)
    db.commit()
    flash(request, _("Druckvorlage gespeichert."))
    return redirect_to(f"{org_path(ctx)}/print-templates#{kind.key}")


@router.post("/print-templates/{print_kind}/reset", response_model=None)
def reset_print_templates(
    request: Request, ctx: OrganisationShiftsAccess, db: DbSession, print_kind: str
) -> Response:
    """Brings back the built-in texts of one kind of sheet.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param print_kind: Key of the kind (``PRINT_KINDS``).
    :return: Redirect to the page.
    :raises HTTPException: 404 for an unknown kind.
    """
    try:
        reset_group_texts(db, ctx.group, print_kind)
    except LookupError:
        raise not_found() from None
    db.commit()
    flash(request, _("Standardtexte wiederhergestellt."))
    return redirect_to(f"{org_path(ctx)}/print-templates#{print_kind}")


# --- Setup of a project -------------------------------------------------------------------------


def render_sheet(
    request: Request,
    ctx: OrganisationShiftsAccess,
    db: DbSession,
    project: PlanningProject,
    form: SheetForm | None = None,
    error: PlanningError | None = None,
) -> HTMLResponse:
    """Renders the setup of the info sheet of a project.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param project: The project.
    :param form: The form as sent, shown again with the message.
    :param error: The refused value.
    :return: The page, status 422 with a message.
    """
    values = _values_of(form) if form else sheet_values(db, ctx.group, project)
    row = sheet_row(db, project)
    stamp = row.updated_at.timestamp() if row is not None else 0
    return templates.TemplateResponse(
        request,
        "organisation/info_sheet.html",
        {
            "ctx": ctx,
            "project": project,
            "values": values,
            "seen_form": form or sheet_form_of(values).stamped(),
            "own": row is not None,
            "fields": INFO_SHEET_KIND.fields,
            "placeholders": PLACEHOLDERS,
            "images": image_choices(db, project),
            "max_text": MAX_TEXT,
            "max_name": MAX_NAME,
            "error": error,
            "base": sheet_path(ctx, project.id),
            "project_url": project_path(ctx, project),
            "plan_url": plan_path(ctx, project.id),
            "print_url": f"{org_path(ctx)}/projects/{project.id}/info-sheets",
            "templates_url": f"{org_path(ctx)}/print-templates",
            "preview_stamp": int(stamp),
        },
        status_code=422 if error else 200,
    )


@router.get("/projects/{project_id}/info-sheet", response_class=HTMLResponse)
def info_sheet_page(
    request: Request, ctx: OrganisationShiftsAccess, db: DbSession, project: ProjectByPath
) -> HTMLResponse:
    """Shows the setup of the info sheet with a preview.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param project: Project from the path.
    :return: The page.
    """
    return render_sheet(request, ctx, db, project)


@router.post("/projects/{project_id}/info-sheet", response_model=None)
def save_info_sheet(
    request: Request,
    ctx: OrganisationShiftsAccess,
    db: DbSession,
    project: ProjectByPath,
    form: Annotated[SheetForm, Form()],
) -> Response:
    """Saves the info sheet of a project.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param project: Project from the path.
    :param form: The sent form.
    :return: Redirect to the setup, or the page with the message.
    """
    values = _values_of(form)
    try:
        refuse_stale(
            db,
            ctx.group.id,
            form,
            lambda: sheet_form_of(sheet_values(db, ctx.group, project)),
        )
        save_sheet(db, ctx.group, project, values)
    except PlanningError as error:
        db.rollback()
        return render_sheet(request, ctx, db, project, form, error)
    db.commit()
    flash(request, _("Infozettel gespeichert."))
    return redirect_to(sheet_path(ctx, project.id))


@router.post("/projects/{project_id}/info-sheet/reset", response_model=None)
def reset_info_sheet(
    request: Request, ctx: OrganisationShiftsAccess, db: DbSession, project: ProjectByPath
) -> Response:
    """Drops the texts of the project, so it uses the default texts of the group again.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param project: Project from the path.
    :return: Redirect to the setup.
    """
    if reset_sheet(db, project):
        db.commit()
    flash(request, _("Der Infozettel nutzt wieder die Druckvorlage der Gruppe."))
    return redirect_to(sheet_path(ctx, project.id))


def sample_person() -> PersonSheet:
    """Makes the person of the preview while nobody is in the plan.

    :return: A person without duties.
    """
    name = _("Maxi Beispiel")
    return PersonSheet(
        key="sample", name=name, first_name=name.split()[0], sort_key=("", ""), duties=()
    )


@router.get("/projects/{project_id}/info-sheet/{side}.png")
def info_sheet_preview(
    request: Request,
    ctx: OrganisationShiftsAccess,
    db: DbSession,
    project: ProjectByPath,
    side: str,
    person: Annotated[str, Query(max_length=60)] = "",
) -> Response:
    """Draws front or back of one sheet as picture, for the preview on the setup page.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param project: Project from the path.
    :param side: ``front`` or ``back``.
    :param person: Key of the person shown, the first of the plan without one.
    :return: The PNG.
    :raises HTTPException: 404 for another side, 429 above the limit ``shifts``.
    """
    if side not in ("front", "back"):
        raise not_found()
    enforce(request, "shifts", str(ctx.user.id))
    sheets = sheet_set(db, ctx.group, project)
    shown = next((each for each in sheets.people if each.key == person), None)
    if shown is None:
        # The preview shows a person with a single shift when there is one, it is the common case
        shown = next(
            (each for each in sheets.people if len(each.duties) == 1),
            sheets.people[0] if sheets.people else sample_person(),
        )
    store = file_store(request.app.state.settings)
    front, back = preview_pages(
        sheets,
        shown,
        ctx.group,
        load_print_design(store, ctx.group),
        image_bytes(store, sheet_image(db, sheets)),
    )
    return Response(
        front if side == "front" else back,
        media_type="image/png",
        headers={"Cache-Control": "private, no-store"},
    )


# --- Printing -----------------------------------------------------------------------------------


def _area(value: str) -> uuid.UUID | None:
    """Reads an area of the query.

    :param value: Id or empty.
    :return: The id, ``None`` for none or nonsense.
    """
    try:
        return uuid.UUID(value) if value else None
    except ValueError:
        return None


def picked(
    db: DbSession,
    sheets: SheetSet,
    scope: str,
    person: list[str],
    day: str,
    area: str,
) -> list[PersonSheet]:
    """Picks the sheets of a print by the choice of the page.

    :param db: Database session.
    :param sheets: The sheets of the project.
    :param scope: One of ``SCOPES``.
    :param person: Keys of the selection.
    :param day: Day for ``day``.
    :param area: Area for ``area``.
    :return: The sheets by last name.
    """
    if scope == "changed":
        return choose(sheets, keys=sorted(changed_keys(db, sheets)))
    # Ticked people are a selection unless another scope is chosen; the PDF link of one
    # person sends only the person
    if scope == "selected" or (person and scope in ("", "all")):
        return choose(sheets, keys=person)
    if scope == "day":
        return choose(sheets, day=day_or_none(day)) if day_or_none(day) else []
    if scope == "area":
        return choose(sheets, area_id=_area(area)) if _area(area) else []
    return choose(sheets)


@router.get("/projects/{project_id}/info-sheets", response_class=HTMLResponse)
def info_sheets_print_page(
    request: Request, ctx: OrganisationShiftsAccess, db: DbSession, project: ProjectByPath
) -> HTMLResponse:
    """Shows whom to print, the format and which sheets changed since the last print.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param project: Project from the path.
    :return: The page.
    """
    sheets = sheet_set(db, ctx.group, project)
    base = f"{org_path(ctx)}/projects/{project.id}/info-sheets"
    return templates.TemplateResponse(
        request,
        "organisation/info_sheet_print.html",
        {
            "ctx": ctx,
            "project": project,
            "people": sheets.people,
            "changed": changed_keys(db, sheets),
            "days": days(db, project),
            "areas": areas(db, project),
            "formats": {key.value: label for key, label in FORMAT_LABELS.items()},
            "printer_hint": PRINTER_HINT,
            "base": base,
            "single_url": lambda key: f"{base}.pdf?" + urlencode({"person": key}),
            "setup_url": sheet_path(ctx, project.id),
            "people_url": f"{plan_path(ctx, project.id)}/people",
        },
    )


@router.get("/projects/{project_id}/info-sheets.pdf")
def info_sheets_pdf(
    request: Request,
    ctx: OrganisationShiftsAccess,
    db: DbSession,
    project: ProjectByPath,
    scope: Annotated[str, Query(max_length=10)] = "all",
    person: Annotated[list[str] | None, Query(max_length=500)] = None,
    day: Annotated[str, Query(max_length=20)] = "",
    area: Annotated[str, Query(max_length=50)] = "",
    format: Annotated[str, Query(max_length=4)] = SheetFormat.A5_TWO_UP.value,  # noqa: A002
    sides: Annotated[str, Query(max_length=8)] = "both",
) -> Response:
    """Sends the info sheets of the chosen people as PDF and remembers what they showed.

    A choice without anybody (nobody ticked, a day without duties) or with more notes than one
    PDF takes goes back to the print page with a hint instead of sending an empty or cut PDF.
    Every print remembers what the sheets showed, so opening the PDF of one person counts as
    printing it.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param project: Project from the path.
    :param scope: One of ``SCOPES``; with ``person`` alone a selection.
    :param person: Keys of the people (``p:<id>``, ``m:<id>``).
    :param day: Day ``YYYY-MM-DD`` for the scope ``day``.
    :param area: Id of an area for the scope ``area``.
    :param format: ``a5`` (two on A4 landscape, default) or ``a4``.
    :param sides: ``both`` (default) or ``one``.
    :return: The PDF as download, or the way back to the print page.
    :raises HTTPException: 429 above the limit ``shifts``.
    """
    enforce(request, "shifts", str(ctx.user.id))
    sheets = sheet_set(db, ctx.group, project)
    people = picked(db, sheets, scope, person or [], day, area)
    if not people:
        flash(request, _("Für diese Auswahl gibt es keinen Infozettel."), "warning")
        return redirect_to(f"{org_path(ctx)}/projects/{project.id}/info-sheets")
    store = file_store(request.app.state.settings)
    try:
        pdf = document_for(
            store,
            ctx.group,
            sheets,
            people,
            format_of(format),
            sides != "one",
            lambda: sheet_image(db, sheets),
        )
    except PlanningError as error:
        # The printout failed, no entry of a form was refused
        flash(request, str(error), "danger", refused=False)
        return redirect_to(f"{org_path(ctx)}/projects/{project.id}/info-sheets")
    record_prints(db, sheets, people)
    db.commit()
    return Response(
        pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": (
                f"attachment; filename*=utf-8''{quote(pdf_file_name(project.name, people))}"
            ),
            "Cache-Control": "private, no-store",
        },
    )
