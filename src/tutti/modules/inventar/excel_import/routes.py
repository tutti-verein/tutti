# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages of the inventory import below ``/g/{slug}/inventory/import`` (#204).

Step 1 uploads the workbook, the page then shows per sheet the role and the column mapping with
a preview, and the report of the dry run. Changing the plan checks again, confirming writes the
report. The file is never stored: the parsed sheets travel in a hidden field from page to page and
are checked again against the limits and the database at every step. Writing the inventory is
needed for the pages, issuing for the loans of the file.
"""

from typing import Annotated

from fastapi import APIRouter, File, Request, UploadFile, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette.datastructures import FormData

from tutti.access import GroupContext
from tutti.db import DbSession
from tutti.flash import flash
from tutti.forms import SubmittedForm, errors_at, text_fields
from tutti.i18n import N_, _
from tutti.modules.inventar.access import ISSUE, InventoryWriteAccess
from tutti.modules.inventar.excel_import.service import (
    ImportConflictError,
    InventoryReport,
    SheetPlan,
    analyze,
    apply_import,
    fields_for,
    role_choices,
    suggest_columns,
    suggest_plan,
)
from tutti.modules.inventar.maintenance import KIND_LABELS, STATUS_LABELS
from tutti.modules.inventar.service import ensure_default_categories
from tutti.ratelimit import enforce
from tutti.table_import import (
    MAX_ROWS,
    MAX_SHEETS,
    ImportFileError,
    Sheet,
    pack_field,
    parse_workbook,
    read_upload,
    sheets_from_json,
    unpack_field,
)
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/inventory/import", tags=["inventar"])

PREVIEW_ROWS = 3
NOTHING_TO_IMPORT = N_("Es gibt nichts zu übernehmen. Prüfe die Zuordnung und die Hinweise.")


def import_path(ctx: GroupContext) -> str:
    """Builds the path of the import pages.

    :param ctx: Group context.
    :return: ``/g/<slug>/inventory/import``.
    """
    return f"/g/{ctx.group.slug}/inventory/import"


def plan_from_form(form: dict[str, str], sheets: tuple[Sheet, ...]) -> list[SheetPlan]:
    """Reads role and columns per sheet from the review form.

    :param form: Submitted fields ``role_<sheet>``, ``prev_role_<sheet>`` (role the page was
        shown with) and ``map_<sheet>_<column>``.
    :param sheets: The sheets, their size bounds the indexes.
    :return: One plan per sheet; unknown values are dropped later by ``checked_plan``.
    """
    plans = []
    for index, sheet in enumerate(sheets):
        role = form.get(f"role_{index}", "skip")
        previous = form.get(f"prev_role_{index}")
        if previous is not None and previous != role:
            # A new role needs other fields: guess them again instead of keeping old choices
            plans.append(SheetPlan(sheet.name, role, suggest_columns(sheet.table.headers, role)))
            continue
        columns = {}
        for column in range(len(sheet.table.headers)):
            key = form.get(f"map_{index}_{column}", "")
            if key:
                columns[column] = key
        plans.append(SheetPlan(sheet.name, role, columns))
    return plans


def render_review(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    sheets: tuple[Sheet, ...],
    plans: list[SheetPlan],
    create_categories: bool,
    error: str | None = None,
) -> HTMLResponse:
    """Renders sheets, mapping, preview and the report of the dry run.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param sheets: The parsed sheets.
    :param plans: Role and columns per sheet.
    :param create_categories: Whether unknown categories are created.
    :param error: Message about the last step.
    :return: The page, or the upload form when the sheets are too large for the next step.
    """
    try:
        sheets_json = pack_field([sheet.to_json() for sheet in sheets])
    except ImportFileError as problem:
        return render_upload(request, ctx, str(problem))
    report: InventoryReport = analyze(
        db,
        ctx.group,
        sheets,
        plans,
        may_issue=ctx.can(ISSUE),
        create_categories=create_categories,
    )
    return templates.TemplateResponse(
        request,
        "inventory/import_review.html",
        {
            "ctx": ctx,
            "sheets": sheets,
            "sheets_json": sheets_json,
            "report": report,
            "preview_rows": PREVIEW_ROWS,
            "roles": role_choices(),
            "fields_for": fields_for,
            "create_categories": create_categories,
            "may_issue": ctx.can(ISSUE),
            "kind_labels": KIND_LABELS,
            "status_labels": STATUS_LABELS,
            "errors": errors_at(error),
            "base": import_path(ctx),
        },
        status_code=status.HTTP_400_BAD_REQUEST if error else status.HTTP_200_OK,
    )


def render_upload(
    request: Request, ctx: InventoryWriteAccess, error: str | None = None
) -> HTMLResponse:
    """Renders the upload form.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param error: Message about the last upload.
    :return: The page.
    """
    return templates.TemplateResponse(
        request,
        "inventory/import_upload.html",
        {
            "ctx": ctx,
            "error": error,
            "MAX_ROWS": MAX_ROWS,
            "MAX_SHEETS": MAX_SHEETS,
            "may_issue": ctx.can(ISSUE),
            "base": import_path(ctx),
        },
        status_code=status.HTTP_400_BAD_REQUEST if error else status.HTTP_200_OK,
    )


def _prepare(db: DbSession, ctx: InventoryWriteAccess) -> None:
    """Gives the group its default categories before the file is compared with them.

    :param db: Database session of the request.
    :param ctx: Group context; read-only accounts never reach the POST routes.
    """
    if ensure_default_categories(db, ctx.group):
        db.commit()


@router.get("", response_class=HTMLResponse)
def upload_form(request: Request, ctx: InventoryWriteAccess) -> HTMLResponse:
    """Shows the upload form.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :return: The page.
    """
    return render_upload(request, ctx)


@router.post("", response_class=HTMLResponse)
def upload_workbook(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    file: Annotated[UploadFile, File()],
) -> HTMLResponse:
    """Reads the uploaded workbook and shows plan, preview and report.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param file: xlsx or CSV file.
    :return: The review page, or the upload form with an error.
    """
    enforce(request, "upload", str(ctx.user.id))
    try:
        sheets = parse_workbook(file.filename or "", read_upload(request, file))
    except ImportFileError as error:
        return render_upload(request, ctx, str(error))
    _prepare(db, ctx)
    return render_review(request, ctx, db, sheets, suggest_plan(sheets), create_categories=True)


def read_step(submitted: FormData) -> tuple[tuple[Sheet, ...], list[SheetPlan], bool]:
    """Reads sheets and plan that the review page sends on to the next step.

    :param submitted: The form of the review page.
    :return: Sheets, plan and whether unknown categories are created.
    :raises ImportFileError: When the sheets field is missing or broken.
    """
    form = text_fields(submitted)
    sheets = sheets_from_json(unpack_field(form.get("sheets", "")))
    return sheets, plan_from_form(form, sheets), form.get("create_categories") == "1"


@router.post("/check", response_class=HTMLResponse)
def check_plan(
    request: Request, ctx: InventoryWriteAccess, db: DbSession, form: SubmittedForm
) -> HTMLResponse:
    """Checks the workbook again with the plan chosen on the review page.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param form: The review form.
    :return: The review page with the new report.
    """
    try:
        sheets, plans, create_categories = read_step(form)
    except ImportFileError as error:
        return render_upload(request, ctx, str(error))
    return render_review(request, ctx, db, sheets, plans, create_categories)


@router.post("/confirm", response_model=None)
def confirm_import(
    request: Request, ctx: InventoryWriteAccess, db: DbSession, form: SubmittedForm
) -> Response:
    """Writes items, categories, loans and maintenance records without errors, in one transaction.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param form: The review form.
    :return: Redirect to the start page of the inventory, or the review page with an error.
    """
    try:
        sheets, plans, create_categories = read_step(form)
    except ImportFileError as error:
        return render_upload(request, ctx, str(error))
    _prepare(db, ctx)
    report = analyze(
        db,
        ctx.group,
        sheets,
        plans,
        may_issue=ctx.can(ISSUE),
        create_categories=create_categories,
    )
    if report.importable == 0:
        return render_review(
            request, ctx, db, sheets, plans, create_categories, _(NOTHING_TO_IMPORT)
        )
    try:
        outcome = apply_import(db, ctx.group, report, ctx.user.id)
    except ImportConflictError:
        return render_review(
            request,
            ctx,
            db,
            sheets,
            plans,
            create_categories,
            _("Inzwischen hat sich im Inventar etwas geändert. Bitte prüfe den Bericht neu."),
        )
    parts = [
        _("{count} neu").format(count=outcome.created),
        _("{count} geändert").format(count=outcome.updated),
    ]
    if outcome.retired:
        parts.append(_("{count} ausgesondert").format(count=outcome.retired))
    if outcome.loans:
        parts.append(_("{count} Ausgaben").format(count=outcome.loans))
    if outcome.maintenance:
        parts.append(_("{count} Wartungseinträge").format(count=outcome.maintenance))
    if outcome.categories:
        parts.append(_("{count} Kategorien angelegt").format(count=outcome.categories))
    flash(request, _("Import abgeschlossen: {parts}.").format(parts=", ".join(parts)))
    return RedirectResponse(f"/g/{ctx.group.slug}/inventory", status.HTTP_303_SEE_OTHER)
