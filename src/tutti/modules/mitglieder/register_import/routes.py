# SPDX-License-Identifier: AGPL-3.0-or-later
"""Admin page "Import" of the member records (#722), below ``/g/{slug}/register/import``.

Step 1 uploads the lists of another program, several at once. The review page then shows what the
columns mean, what the names of status, areas and functions stand for, which rows need a choice
and what would be written. One form holds all of it with two buttons: check again, or import. The
first one checks, because a browser presses it for the Enter key.
The files are never stored: the parsed lists travel in a hidden field and are compared with the
card index again at every step. Importing writes only what the page has shown (``checked`` is the
digest of the report), so a choice changed at the last moment is shown first. A second form on the
upload page takes a ZIP file of photos, a third one the workbook of ``history_routes``.

The page needs ``mitglieder.einrichten``, uploading and writing also ``mitglieder.bearbeiten``.
"""

from collections.abc import Sequence
from typing import Annotated

from fastapi import APIRouter, File, Form, Request, UploadFile, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from tutti.access import GroupContext
from tutti.db import DbSession
from tutti.flash import flash
from tutti.form_limits import ManyFieldsRoute
from tutti.forms import SubmittedForm, errors_at, text_fields
from tutti.i18n import N_, _, ngettext
from tutti.modules.mitglieder.access import (
    FEES,
    WRITE,
    RegisterImportAccess,
    RegisterSetupAccess,
    account_scope,
)
from tutti.modules.mitglieder.register_import.photos import MAX_PHOTOS, import_photos
from tutti.modules.mitglieder.register_import.reading import ROLE_LABELS
from tutti.modules.mitglieder.register_import.service import (
    EMPTY,
    KEEP,
    MAX_FILES,
    MAX_TOTAL_ROWS,
    MAX_TOTAL_SHEETS,
    SALUTATIONS,
    ImportConflictError,
    Options,
    Report,
    analyze,
    apply_import,
    check_total,
    lock_import,
    outcome_counts,
    outcome_text,
    read_files,
)
from tutti.ratelimit import enforce
from tutti.table_import import (
    ImportFileError,
    Sheet,
    Table,
    pack_field,
    read_upload,
    unpack_field,
)
from tutti.templating import templates

router = APIRouter(
    prefix="/g/{slug}/register/import", tags=["register"], route_class=ManyFieldsRoute
)

PREVIEW_ROWS = 3
# Headings of the names to assign, in the order of the page
KIND_LABELS = {
    "status": N_("Status"),
    "area": N_("Bereiche"),
    "function": N_("Funktionen"),
    "instrument": N_("Instrumente"),
    "qualification": N_("Qualifikationen"),
}
BROKEN = N_("Die Tabelle ist nicht mehr lesbar. Bitte lade die Datei neu hoch.")


def import_path(ctx: GroupContext) -> str:
    """Builds the path of the import pages.

    :param ctx: Group context.
    :return: ``/g/<slug>/register/import``.
    """
    return f"/g/{ctx.group.slug}/register/import"


def sheets_to_field(sheets: Sequence[Sheet]) -> str:
    """Writes the lists for the hidden field that carries them to the next step.

    :param sheets: The lists.
    :return: Text for ``sheets_from_field``.
    :raises ImportFileError: When they are too large for a form field.
    """
    return pack_field([sheet.to_json() for sheet in sheets])


def sheets_from_field(text: str) -> tuple[Sheet, ...]:
    """Restores the lists from the hidden field.

    The limits are those of ``read_files``: each list as long as a file, all together longer.

    :param text: Text of ``sheets_to_field``, possibly tampered with.
    :return: The sheets.
    :raises ImportFileError: When the field is missing, broken or over a limit.
    """
    data = unpack_field(text)
    if not isinstance(data, list) or not data or len(data) > MAX_TOTAL_SHEETS:
        raise ImportFileError(_(BROKEN))
    sheets = []
    for entry in data:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            raise ImportFileError(_(BROKEN))
        sheets.append(Sheet(entry["name"][:100], Table.from_json(entry, True, whole=True)))
    check_total(sheets)
    return tuple(sheets)


def pairs_of(form: dict[str, str], prefix: str) -> dict[str, str]:
    """Reads selects whose source stands in a hidden field next to them.

    :param form: The form.
    :param prefix: ``value`` reads ``value_key_<n>`` and ``value_<n>``.
    :return: Choice by source.
    """
    keys = f"{prefix}_key_"
    return {
        source: form.get(f"{prefix}_{name.removeprefix(keys)}", "")
        for name, source in form.items()
        if name.startswith(keys)
    }


def options_from_form(form: dict[str, str], sheets: tuple[Sheet, ...]) -> Options:
    """Reads the choices of the review page.

    :param form: Submitted text fields.
    :param sheets: The lists, their size bounds the columns.
    :return: The choices; ``analyze`` drops what it does not offer.
    """
    values = {}
    for key, target in pairs_of(form, "value").items():
        kind, _colon, source = key.partition(":")
        values[kind, source.lower()] = target
    return Options(
        roles=[
            [form.get(f"role_{index}_{column}", "") for column in range(len(sheet.table.headers))]
            for index, sheet in enumerate(sheets)
        ],
        values=values,
        salutations=pairs_of(form, "salutation"),
        people={
            name.removeprefix("match_"): choice
            for name, choice in form.items()
            if name.startswith("match_") and choice
        },
        left_out=frozenset(name.removeprefix("drop_") for name in form if name.startswith("drop_")),
        overwrite=form.get("overwrite") == "1",
    )


def render_upload(
    request: Request,
    ctx: GroupContext,
    error: str = "",
    problems: Sequence[tuple[str, str]] = (),
    field: str = "files",
) -> HTMLResponse:
    """Renders the page with the two upload forms.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param error: Message about the last upload.
    :param problems: Photos that were left out, with the reason.
    :param field: The upload ``error`` is about, ``files`` for the lists, ``history`` for the
        workbook with the history (``history_routes``), ``file`` for the photos.
    :return: The page.
    """
    return templates.TemplateResponse(
        request,
        "mitglieder/import_upload.html",
        {
            "ctx": ctx,
            "errors": {field: error} if error else {},
            "problems": problems,
            "may_import": ctx.can(WRITE),
            "may_fees": ctx.can(FEES),
            "MAX_FILES": MAX_FILES,
            "MAX_TOTAL_ROWS": MAX_TOTAL_ROWS,
            "MAX_PHOTOS": MAX_PHOTOS,
            "base": import_path(ctx),
        },
        status_code=status.HTTP_400_BAD_REQUEST if error else status.HTTP_200_OK,
    )


def render_review(
    request: Request, ctx: GroupContext, report: Report, error: str = ""
) -> HTMLResponse:
    """Renders columns, choices and the report.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param report: The report of ``analyze``.
    :param error: Message about the last step.
    :return: The page, or the upload forms when the lists are too large for the next step.
    """
    try:
        sheets_json = sheets_to_field(report.sheets)
    except ImportFileError as problem:
        return render_upload(request, ctx, str(problem))
    return templates.TemplateResponse(
        request,
        "mitglieder/import_review.html",
        {
            "ctx": ctx,
            "report": report,
            "sheets_json": sheets_json,
            "roles": ROLE_LABELS,
            "kinds": KIND_LABELS,
            "preview_rows": PREVIEW_ROWS,
            "salutations": SALUTATIONS,
            "KEEP": KEEP,
            "EMPTY": EMPTY,
            "errors": errors_at(error),
            "base": import_path(ctx),
        },
        status_code=status.HTTP_400_BAD_REQUEST if error else status.HTTP_200_OK,
    )


@router.get("", response_class=HTMLResponse)
def upload_form(request: Request, ctx: RegisterSetupAccess) -> HTMLResponse:
    """Shows the upload forms, or which right is missing for them.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :return: The page.
    """
    return render_upload(request, ctx)


@router.post("", response_class=HTMLResponse)
def upload_lists(
    request: Request,
    ctx: RegisterImportAccess,
    db: DbSession,
    files: Annotated[list[UploadFile], File()],
) -> HTMLResponse:
    """Reads the uploaded lists and shows what they would do.

    :param request: Current request.
    :param ctx: Group context of whoever may import.
    :param db: Database session of the request.
    :param files: CSV or xlsx files.
    :return: The review page, or the upload forms with an error.
    """
    enforce(request, "upload", str(ctx.user.id))
    try:
        sheets = read_files((file.filename or "", read_upload(request, file)) for file in files)
    except ImportFileError as error:
        return render_upload(request, ctx, str(error))
    return render_review(request, ctx, analyze(db, ctx, sheets, Options()))


@router.post("/check", response_class=HTMLResponse)
def check_lists(
    request: Request, ctx: RegisterImportAccess, db: DbSession, submitted: SubmittedForm
) -> HTMLResponse:
    """Compares the lists again with the choices of the page.

    :param request: Current request.
    :param ctx: Group context of whoever may import.
    :param db: Database session of the request.
    :param submitted: The form of the review page.
    :return: The review page with the new report.
    """
    form = text_fields(submitted)
    try:
        sheets = sheets_from_field(form.get("sheets", ""))
    except ImportFileError as error:
        return render_upload(request, ctx, str(error))
    return render_review(request, ctx, analyze(db, ctx, sheets, options_from_form(form, sheets)))


@router.post("/confirm", response_model=None)
def confirm_import(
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
    try:
        sheets = sheets_from_field(form.get("sheets", ""))
    except ImportFileError as error:
        return render_upload(request, ctx, str(error))
    options = options_from_form(form, sheets)
    lock_import(db, account_scope(ctx))
    report = analyze(db, ctx, sheets, options)
    if report.digest != form.get("checked"):
        message = _(
            "Seit der letzten Prüfung hat sich etwas geändert. Sieh dir den Bericht noch einmal "
            "an und übernimm ihn dann."
        )
        return render_review(request, ctx, report, message)
    if not report.importable:
        return render_review(request, ctx, report, _("Es gibt nichts zu übernehmen."))
    try:
        outcome = apply_import(db, ctx, report)
    except ImportConflictError:
        db.rollback()
        message = _(
            "Der Import passt nicht mehr zur Kartei, es wurde nichts übernommen. Prüfe den "
            "Bericht neu."
        )
        return render_review(request, ctx, analyze(db, ctx, sheets, options), message)
    db.commit()
    if outcome.problems:
        return templates.TemplateResponse(
            request,
            "mitglieder/import_result.html",
            {
                "ctx": ctx,
                "summary": outcome_counts(outcome),
                "problems": outcome.problems,
                "base": import_path(ctx),
            },
        )
    flash(request, outcome_text(outcome))
    return RedirectResponse(f"/g/{ctx.group.slug}/register/people", status.HTTP_303_SEE_OTHER)


@router.post("/photos", response_model=None)
def upload_photos(
    request: Request,
    ctx: RegisterImportAccess,
    db: DbSession,
    file: Annotated[UploadFile, File()],
    replace: Annotated[bool, Form()] = False,
) -> Response:
    """Stores the photos of a ZIP file named after the member numbers.

    :param request: Current request.
    :param ctx: Group context of whoever may import.
    :param db: Database session of the request.
    :param file: The ZIP file.
    :param replace: Whether photos that are there are replaced.
    :return: The page with what was left out, or a redirect to it when all is stored.
    """
    enforce(request, "upload", str(ctx.user.id))
    try:
        outcome = import_photos(
            db, request.app.state.settings, ctx, read_upload(request, file), replace=replace
        )
    except ImportFileError as error:
        return render_upload(request, ctx, str(error), field="file")
    db.commit()
    stored = ngettext("%(num)s Foto übernommen.", "%(num)s Fotos übernommen.", outcome.stored)
    flash(request, stored % {"num": outcome.stored})
    if outcome.kept:
        kept = ngettext(
            "%(num)s Person behält ihr Foto.", "%(num)s Personen behalten ihr Foto.", outcome.kept
        )
        flash(request, kept % {"num": outcome.kept})
    if outcome.problems:
        return render_upload(request, ctx, problems=outcome.problems)
    return RedirectResponse(import_path(ctx), status.HTTP_303_SEE_OTHER)
