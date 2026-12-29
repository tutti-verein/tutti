# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages of the stock import below ``/g/{slug}/admin/stock-import``.

Step 1 uploads the file, the page then shows the column mapping with a preview and the report of
the dry run. Changing the mapping checks again, confirming creates the score sets. The file is
never stored: the parsed table travels in a hidden field from page to page and is checked again
against the limits and the database at every step.
"""

from typing import Annotated

from fastapi import APIRouter, File, Request, UploadFile, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette.datastructures import FormData

from tutti.db import DbSession
from tutti.flash import flash
from tutti.forms import SubmittedForm, errors_at, text_fields
from tutti.i18n import N_, _, ngettext
from tutti.modules.noten.access import WriteAccess
from tutti.modules.noten.stock_import.service import (
    FIELDS,
    MAX_ROWS,
    ImportConflictError,
    ImportFileError,
    Mapping,
    Table,
    analyze,
    apply_import,
    parse_table,
    suggest_mapping,
)
from tutti.parts import short_number
from tutti.ratelimit import enforce
from tutti.table_import import pack_field, read_upload, unpack_field
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/admin/stock-import")

PREVIEW_ROWS = 5
NOTHING_TO_IMPORT = N_("Es gibt nichts anzulegen. Prüfe die Zuordnung und die Hinweise.")


def mapping_from_form(form: dict[str, str], table: Table) -> Mapping:
    """Reads the ``map_<field>`` choices of the mapping form.

    :param form: Submitted form fields.
    :param table: The table, its width bounds the column indexes.
    :return: Field key mapped to a column index; empty or invalid choices are left out.
    """
    mapping: Mapping = {}
    for key in FIELDS:
        column = short_number(form.get(f"map_{key}", ""))
        if column is not None and column < len(table.headers):
            mapping[key] = column
    return mapping


def render_review(
    request: Request,
    ctx: WriteAccess,
    db: DbSession,
    table: Table,
    mapping: Mapping,
    error: ImportFileError | str | None = None,
) -> HTMLResponse:
    """Renders the mapping with preview and the report of the dry run.

    :param request: Current request.
    :param ctx: Group context, editor role.
    :param db: Database session of the request.
    :param table: The parsed table.
    :param mapping: Current column mapping.
    :param error: Message when the mapping is incomplete.
    :return: The page, or the upload form when the table is too large for the next step.
    """
    try:
        table_json = pack_field(table.to_json())
    except ImportFileError as problem:
        return render_upload(request, ctx, str(problem))
    report = None
    if error is None:
        try:
            report = analyze(db, ctx.group.id, ctx.group.account_id, table, mapping)
        except ImportFileError as problem:
            error = problem
    return templates.TemplateResponse(
        request,
        "stock_import/review.html",
        {
            "ctx": ctx,
            "table": table,
            "table_json": table_json,
            "preview": table.rows[:PREVIEW_ROWS],
            "mapping": mapping,
            "FIELDS": FIELDS,
            "report": report,
            # The one column that has to be chosen
            "errors": errors_at(error, {"mapping": "map_title"}),
            "base": f"/g/{ctx.group.slug}/admin/stock-import",
        },
        status_code=status.HTTP_400_BAD_REQUEST if error else status.HTTP_200_OK,
    )


def render_upload(request: Request, ctx: WriteAccess, error: str | None = None) -> HTMLResponse:
    """Renders the upload form.

    :param request: Current request.
    :param ctx: Group context, editor role.
    :param error: Message about the last upload.
    :return: The page.
    """
    return templates.TemplateResponse(
        request,
        "stock_import/upload.html",
        {
            "ctx": ctx,
            "error": error,
            "MAX_ROWS": MAX_ROWS,
            "FIELDS": FIELDS,
            "base": f"/g/{ctx.group.slug}/admin/stock-import",
        },
        status_code=status.HTTP_400_BAD_REQUEST if error else status.HTTP_200_OK,
    )


@router.get("", response_class=HTMLResponse)
def upload_form(request: Request, ctx: WriteAccess) -> HTMLResponse:
    """Shows the upload form.

    :param request: Current request.
    :param ctx: Group context, editor role.
    :return: The page.
    """
    return render_upload(request, ctx)


@router.post("", response_class=HTMLResponse)
def upload_table(
    request: Request,
    ctx: WriteAccess,
    db: DbSession,
    file: Annotated[UploadFile, File()],
) -> HTMLResponse:
    """Reads the uploaded table and shows mapping, preview and report.

    :param request: Current request.
    :param ctx: Group context, editor role.
    :param db: Database session of the request.
    :param file: CSV or xlsx file.
    :return: The review page, or the upload form with an error.
    :raises HTTPException: 429 when the user used up the limit ``upload``.
    """
    # Counts like any other upload; the later steps only resend the table already read
    enforce(request, "upload", str(ctx.user.id))
    try:
        table = parse_table(file.filename or "", read_upload(request, file))
    except ImportFileError as error:
        return render_upload(request, ctx, str(error))
    return render_review(request, ctx, db, table, suggest_mapping(table.headers))


def read_step(submitted: FormData) -> tuple[Table, Mapping, dict[str, str]]:
    """Reads table and mapping that the review page sends on to the next step.

    :param submitted: The form of the review page.
    :return: Table, mapping and the raw form.
    :raises ImportFileError: When the table field is missing or broken.
    """
    form = text_fields(submitted)
    table = Table.from_json(unpack_field(form.get("table", "")))
    return table, mapping_from_form(form, table), form


@router.post("/check", response_class=HTMLResponse)
def check_mapping(
    request: Request, ctx: WriteAccess, db: DbSession, form: SubmittedForm
) -> HTMLResponse:
    """Checks the table again with the mapping chosen on the review page.

    :param request: Current request.
    :param ctx: Group context, editor role.
    :param db: Database session of the request.
    :param form: The review form.
    :return: The review page with the new report.
    """
    try:
        table, mapping, _ = read_step(form)
    except ImportFileError as error:
        return render_upload(request, ctx, str(error))
    return render_review(request, ctx, db, table, mapping)


@router.post("/confirm", response_model=None)
def confirm_import(
    request: Request, ctx: WriteAccess, db: DbSession, form: SubmittedForm
) -> Response:
    """Creates the score sets of all rows without errors, in one transaction.

    :param request: Current request.
    :param ctx: Group context, editor role.
    :param db: Database session of the request.
    :param form: The review form.
    :return: Redirect to the score list, or the review page with an error.
    """
    try:
        table, mapping, _names = read_step(form)
        report = analyze(db, ctx.group.id, ctx.group.account_id, table, mapping)
    except ImportFileError as error:
        return render_upload(request, ctx, str(error))
    if report.importable == 0:
        return render_review(request, ctx, db, table, mapping, NOTHING_TO_IMPORT)
    try:
        created = apply_import(db, ctx.group.id, ctx.group.account_id, report)
    except ImportConflictError:
        return render_review(
            request, ctx, db, table, mapping, _("Eine Archivnummer wurde inzwischen vergeben.")
        )
    flash(
        request,
        ngettext("{count} Notensatz angelegt.", "{count} Notensätze angelegt.", created).format(
            count=created
        ),
    )
    return RedirectResponse(f"/g/{ctx.group.slug}/scores", status.HTTP_303_SEE_OTHER)
