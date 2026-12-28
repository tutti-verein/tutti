# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages of the import of the books of another program (#1377), ``…/accounting/setup/import``.

One page takes the workbook, the next one shows what the accounts stand for and what would come
in. Its form has two buttons, check again or import. Nothing is stored before the import: the
workbook travels in a hidden field. Both need ``buchhaltung.einrichten`` and
``buchhaltung.buchen``.
"""

from typing import Annotated

from fastapi import APIRouter, File, Form, Request, UploadFile, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from tutti.access import GroupContext
from tutti.db import DbSession
from tutti.flash import flash
from tutti.form_limits import ManyFieldsRoute
from tutti.forms import SubmittedForm, errors_at, text_fields
from tutti.i18n import _, ngettext
from tutti.modules.buchhaltung.access import BooksImportAccess, account_scope
from tutti.modules.buchhaltung.books_import.planning import (
    CENTER,
    LEDGER,
    MONEY,
    PROGRAM_LENGTH,
    BooksOptions,
    BooksReport,
    analyze,
)
from tutti.modules.buchhaltung.books_import.reading import (
    MAX_TOTAL_ROWS,
    pack,
    read_file,
    unpack,
)
from tutti.modules.buchhaltung.books_import.writing import apply_books
from tutti.modules.buchhaltung.errors import AccountingError
from tutti.modules.buchhaltung.setup import lock_books
from tutti.modules.buchhaltung.setup_routes import setup_path
from tutti.ratelimit import enforce
from tutti.table_import import ImportFileError, read_upload
from tutti.templating import templates

router = APIRouter(
    prefix="/g/{slug}/accounting/setup/import", tags=["accounting"], route_class=ManyFieldsRoute
)


def _render_upload(
    request: Request, ctx: GroupContext, error: str = "", program: str = ""
) -> HTMLResponse:
    """Renders the form for the workbook.

    :param request: Current request.
    :param ctx: Group context.
    :param error: What is wrong with the workbook.
    :param program: Name of the other program as entered.
    :return: The page.
    """
    return templates.TemplateResponse(
        request,
        "buchhaltung/books_import.html",
        {
            "ctx": ctx,
            "base": setup_path(ctx, "/import"),
            "setup": setup_path(ctx),
            "errors": {"file": error} if error else {},
            "program": program,
            "program_length": PROGRAM_LENGTH,
            "max_rows": MAX_TOTAL_ROWS,
        },
        status_code=status.HTTP_400_BAD_REQUEST if error else status.HTTP_200_OK,
    )


def _render_review(
    request: Request, ctx: GroupContext, report: BooksReport, error: str = ""
) -> HTMLResponse:
    """Renders the accounts to assign and the report.

    :param request: Current request.
    :param ctx: Group context.
    :param report: The report of ``analyze``.
    :param error: Message about the last step.
    :return: The page.
    """
    return templates.TemplateResponse(
        request,
        "buchhaltung/books_import_review.html",
        {
            "ctx": ctx,
            "base": setup_path(ctx, "/import"),
            "report": report,
            "packed": pack(report.sheets),
            "kinds": (
                (MONEY, _("Geldkonten")),
                (LEDGER, _("Sachkonten")),
                (CENTER, _("Kostenstellen")),
            ),
            "errors": errors_at(error),
        },
        status_code=status.HTTP_400_BAD_REQUEST if error else status.HTTP_200_OK,
    )


@router.get("", response_class=HTMLResponse)
def import_page(request: Request, ctx: BooksImportAccess) -> HTMLResponse:
    """Shows the form for the workbook.

    :param request: Current request.
    :param ctx: Group context of whoever may import.
    :return: The page.
    """
    return _render_upload(request, ctx)


@router.post("", response_class=HTMLResponse)
def upload_books(
    request: Request,
    ctx: BooksImportAccess,
    db: DbSession,
    file: Annotated[UploadFile, File()],
    program: Annotated[str, Form(max_length=PROGRAM_LENGTH)] = "",
) -> HTMLResponse:
    """Reads the workbook and shows what it would do.

    :param request: Current request.
    :param ctx: Group context of whoever may import.
    :param db: Database session of the request.
    :param file: The workbook.
    :param program: Name of the other program.
    :return: The review page, or the upload form with an error.
    """
    enforce(request, "upload", str(ctx.user.id))
    program = program.strip()
    try:
        sheets = read_file(file.filename or "", read_upload(request, file))
        report = analyze(db, account_scope(ctx), sheets, BooksOptions(program=program))
        return _render_review(request, ctx, report)
    except ImportFileError as error:
        return _render_upload(request, ctx, str(error), program)


def _options(form: dict[str, str]) -> BooksOptions:
    """Reads the choices of the review page.

    :param form: Submitted text fields.
    :return: The choices; ``analyze`` drops what it does not offer.
    """
    targets = {}
    for name, key in form.items():
        if name.startswith("source_"):
            kind, _colon, source = key.partition(":")
            targets[kind, source] = form.get(f"target_{name.removeprefix('source_')}", "")
    return BooksOptions(
        program=form.get("program", "").strip()[:PROGRAM_LENGTH],
        targets=targets,
        archive="archive" in form,
        accept_differences="accept" in form,
    )


@router.post("/check", response_class=HTMLResponse)
def check_books(
    request: Request, ctx: BooksImportAccess, db: DbSession, submitted: SubmittedForm
) -> HTMLResponse:
    """Compares the workbook again with the choices of the page.

    :param request: Current request.
    :param ctx: Group context of whoever may import.
    :param db: Database session of the request.
    :param submitted: The form of the review page.
    :return: The review page with the new report.
    """
    enforce(request, "upload", str(ctx.user.id))
    form = text_fields(submitted)
    try:
        report = analyze(db, account_scope(ctx), unpack(form.get("sheets", "")), _options(form))
        return _render_review(request, ctx, report)
    except ImportFileError as error:
        return _render_upload(request, ctx, str(error))


@router.post("/confirm", response_model=None)
def confirm_books(
    request: Request, ctx: BooksImportAccess, db: DbSession, submitted: SubmittedForm
) -> Response:
    """Writes what the page has shown, in one transaction.

    :param request: Current request.
    :param ctx: Group context of whoever may import.
    :param db: Database session of the request.
    :param submitted: The form of the review page.
    :return: Redirect to the fiscal years, or the review page when something has changed since it
        was shown, is still open or was refused.
    """
    enforce(request, "upload", str(ctx.user.id))
    form = text_fields(submitted)
    options, account_id = _options(form), account_scope(ctx)
    lock_books(db, account_id)
    try:
        sheets = unpack(form.get("sheets", ""))
        report = analyze(db, account_id, sheets, options)
        if report.digest != form.get("checked"):
            message = _(
                "Seit der letzten Prüfung hat sich etwas geändert. Sieh dir den Bericht noch "
                "einmal an und übernimm ihn dann."
            )
            return _render_review(request, ctx, report, message)
        if not report.ready:
            message = _("Es ist noch etwas offen, es wurde nichts übernommen.")
            return _render_review(request, ctx, report, message)
        try:
            outcome = apply_books(db, request.app.state.settings, ctx.group, report, ctx.user)
        except AccountingError as error:
            db.rollback()
            return _render_review(
                request, ctx, analyze(db, account_id, sheets, options), str(error)
            )
    except ImportFileError as error:
        return _render_upload(request, ctx, str(error))
    db.commit()
    flash(
        request,
        ngettext("%(num)s Buchung übernommen.", "%(num)s Buchungen übernommen.", outcome.entries)
        % {"num": outcome.entries},
    )
    return RedirectResponse(setup_path(ctx, "/fiscal-years"), status.HTTP_303_SEE_OTHER)
