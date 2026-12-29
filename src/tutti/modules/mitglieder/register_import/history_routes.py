# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages of the import of the history of members (#1376), below ``…/register/import/history``.

The upload form stands on the page "Import" next to the lists and the photos. The review page
shows the names to assign and what happens to whom; like the review of the lists it has one form
with two buttons, check again or import. The workbook is never stored: it travels in a hidden
field, without the sheets of fees and bank data when the user may not see those.
"""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, File, Request, UploadFile, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from tutti.access import GroupContext
from tutti.clock import today
from tutti.db import DbSession
from tutti.flash import flash
from tutti.form_limits import ManyFieldsRoute
from tutti.forms import SubmittedForm, errors_at, text_fields
from tutti.i18n import _
from tutti.modules.mitglieder.access import RegisterImportAccess, account_scope
from tutti.modules.mitglieder.register_import.history import (
    ENTRY_LABELS,
    KIND_LABELS,
    HistoryOptions,
    HistoryReport,
    analyze,
    apply_history,
    history_counts,
    without_hidden,
)
from tutti.modules.mitglieder.register_import.reading import parse_day
from tutti.modules.mitglieder.register_import.routes import (
    import_path,
    pairs_of,
    render_upload,
    sheets_from_field,
    sheets_to_field,
)
from tutti.modules.mitglieder.register_import.service import (
    MAX_TOTAL_ROWS,
    ImportConflictError,
    lock_import,
    read_files,
)
from tutti.ratelimit import enforce
from tutti.table_import import ImportFileError, Sheet, read_upload
from tutti.templating import templates

router = APIRouter(
    prefix="/g/{slug}/register/import/history", tags=["register"], route_class=ManyFieldsRoute
)


def _options(form: dict[str, str]) -> HistoryOptions:
    """Reads the choices of the review page.

    :param form: Submitted text fields.
    :return: The choices; ``analyze`` drops what it does not offer.
    """
    names = {}
    for key, target in pairs_of(form, "value").items():
        kind, _colon, source = key.partition(":")
        names[kind, source.lower()] = target
    return HistoryOptions(names, parse_day(form.get("fees_from", "")))


def _render(
    request: Request, ctx: GroupContext, report: HistoryReport, error: str = ""
) -> HTMLResponse:
    """Renders the names to assign and the report.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param report: The report of ``analyze``.
    :param error: Message about the last step.
    :return: The page, or the upload forms when the lists are too large for the next step.
    """
    try:
        sheets_json = sheets_to_field(report.sheets)
    except ImportFileError as problem:
        return _failed(request, ctx, problem)
    return templates.TemplateResponse(
        request,
        "mitglieder/import_history.html",
        {
            "ctx": ctx,
            "report": report,
            "sheets_json": sheets_json,
            "kinds": KIND_LABELS,
            "labels": ENTRY_LABELS,
            "errors": errors_at(error),
            "base": import_path(ctx),
        },
        status_code=status.HTTP_400_BAD_REQUEST if error else status.HTTP_200_OK,
    )


def _failed(request: Request, ctx: GroupContext, error: ImportFileError) -> HTMLResponse:
    """Shows the upload forms again with a message.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param error: What is wrong with the workbook.
    :return: The page.
    """
    return render_upload(request, ctx, str(error), field="history")


@router.post("", response_class=HTMLResponse)
def upload_history(
    request: Request,
    ctx: RegisterImportAccess,
    db: DbSession,
    history: Annotated[list[UploadFile], File()],
) -> HTMLResponse:
    """Reads the workbook and shows what it would do.

    :param request: Current request.
    :param ctx: Group context of whoever may import.
    :param db: Database session of the request.
    :param history: The workbook, or its sheets as CSV files.
    :return: The review page, or the upload forms with an error.
    """
    enforce(request, "upload", str(ctx.user.id))
    try:
        files = ((file.filename or "", read_upload(request, file)) for file in history)
        sheets = without_hidden(ctx, read_files(files, MAX_TOTAL_ROWS, sheet_names=True))
        # Nothing is charged for the past unless the user says so
        options = HistoryOptions(fees_from=date(today().year + 1, 1, 1))
        report = analyze(db, request.app.state.settings, ctx, sheets, options)
    except ImportFileError as error:
        return _failed(request, ctx, error)
    return _render(request, ctx, report)


def _submitted(ctx: GroupContext, form: dict[str, str]) -> tuple[Sheet, ...]:
    """Restores the workbook of the review page.

    :param ctx: Group context of the request.
    :param form: Submitted text fields.
    :return: The sheets.
    :raises ImportFileError: When the field is broken.
    """
    return without_hidden(ctx, sheets_from_field(form.get("sheets", "")))


@router.post("/check", response_class=HTMLResponse)
def check_history(
    request: Request, ctx: RegisterImportAccess, db: DbSession, submitted: SubmittedForm
) -> HTMLResponse:
    """Compares the workbook again with the choices of the page.

    :param request: Current request.
    :param ctx: Group context of whoever may import.
    :param db: Database session of the request.
    :param submitted: The form of the review page.
    :return: The review page with the new report.
    """
    form = text_fields(submitted)
    try:
        sheets = _submitted(ctx, form)
        report = analyze(db, request.app.state.settings, ctx, sheets, _options(form))
    except ImportFileError as error:
        return _failed(request, ctx, error)
    return _render(request, ctx, report)


@router.post("/confirm", response_model=None)
def confirm_history(
    request: Request, ctx: RegisterImportAccess, db: DbSession, submitted: SubmittedForm
) -> Response:
    """Writes what the page has shown, in one transaction.

    :param request: Current request.
    :param ctx: Group context of whoever may import.
    :param db: Database session of the request.
    :param submitted: The form of the review page.
    :return: Redirect to the list of members, a page with what a rule has refused, or the review
        page when something has changed since it was shown or there is nothing to write.
    """
    form = text_fields(submitted)
    settings = request.app.state.settings
    options = _options(form)
    lock_import(db, account_scope(ctx))
    try:
        sheets = _submitted(ctx, form)
        report = analyze(db, settings, ctx, sheets, options)
    except ImportFileError as error:
        return _failed(request, ctx, error)
    if report.digest != form.get("checked"):
        message = _(
            "Seit der letzten Prüfung hat sich etwas geändert. Sieh dir den Bericht noch einmal "
            "an und übernimm ihn dann."
        )
        return _render(request, ctx, report, message)
    if not report.importable:
        return _render(request, ctx, report, _("Es gibt nichts zu übernehmen."))
    try:
        outcome = apply_history(db, settings, ctx, report)
    except ImportConflictError:
        db.rollback()
        message = _(
            "Der Import passt nicht mehr zur Kartei, es wurde nichts übernommen. Prüfe den "
            "Bericht neu."
        )
        return _render(request, ctx, analyze(db, settings, ctx, sheets, options), message)
    db.commit()
    if outcome.problems:
        return templates.TemplateResponse(
            request,
            "mitglieder/import_result.html",
            {
                "ctx": ctx,
                "summary": history_counts(outcome),
                "problems": outcome.problems,
                "base": import_path(ctx),
            },
        )
    flash(request, _("Import abgeschlossen: {parts}.").format(parts=history_counts(outcome)))
    return RedirectResponse(f"/g/{ctx.group.slug}/register/people", status.HTTP_303_SEE_OTHER)
