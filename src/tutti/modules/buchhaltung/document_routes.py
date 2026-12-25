# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages of the receipts below ``/g/{slug}/accounting/documents`` (#694).

The list with the inbox (receipts without an entry), a page per receipt with a preview, upload,
change and deletion. Reading needs the read permission of the module (checked by the registry),
every change ``buchhaltung.buchen``. Several files at once are stored one by one, so a file of the
wrong type does not lose the others. The API does the same things (``documents_api.py``).
"""

import uuid
from collections.abc import Sequence
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from tutti.access import GroupAccess, GroupContext
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.history.service import add_correction, history_kind_for
from tutti.history.views import render_history
from tutti.i18n import _, ngettext
from tutti.models import AccountingDocument, AccountingDocumentKind, EntryStatus
from tutti.modules.buchhaltung import documents, labels
from tutti.modules.buchhaltung.access import (
    WRITE,
    AccountingWriteAccess,
    account_scope,
    book_group_ids,
)
from tutti.modules.buchhaltung.answers import page_change
from tutti.modules.buchhaltung.documents_api import send_file
from tutti.modules.buchhaltung.entry_form import posted_files
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.history import DOCUMENT_KIND
from tutti.modules.buchhaltung.reading import read_amount, read_choice, read_day
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/accounting/documents", tags=["accounting"])

Uploads = Annotated[list[UploadFile], Depends(posted_files)]
Text = Annotated[str, Form(max_length=1000)]


def documents_path(ctx: GroupContext, page: str = "") -> str:
    """Builds the path of a page of the receipts.

    :param ctx: Group context.
    :param page: Last part of the path, starting with a slash.
    :return: ``/g/<slug>/accounting/documents…``.
    """
    return f"/g/{ctx.group.slug}/accounting/documents{page}"


def load_document(
    db: Session, ctx: GroupContext, accounting_document_id: uuid.UUID
) -> documents.DocumentRow:
    """Loads the receipt of a path from the books of the club.

    :param db: Database session.
    :param ctx: Group context.
    :param accounting_document_id: Id from the path.
    :return: The receipt with its entries.
    :raises HTTPException: 404 for a receipt of another club.
    """
    try:
        return documents.find_document(db, account_scope(ctx), accounting_document_id)
    except UnknownObjectError as error:
        raise not_found() from error


def store_uploads(
    request: Request,
    ctx: GroupContext,
    db: Session,
    uploads: Sequence[UploadFile],
    values: documents.DocumentValues,
) -> tuple[list[AccountingDocument], list[str]]:
    """Stores uploads as receipts and commits each, so a bad file does not lose the others.

    :param request: Current request; takes a toast for a file the books already have.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param uploads: The uploads.
    :param values: What is known about all of them.
    :return: The new receipts and what was wrong with the others.
    """
    if uploads:
        enforce(request, "upload", str(ctx.user.id))
    stored, problems = [], []
    for upload in uploads:
        try:
            document = documents.store_document(
                db,
                request.app.state.settings,
                ctx.group,
                upload.file,
                upload.filename,
                values,
                ctx.user,
            )
            db.commit()
        except AccountingError as error:
            db.rollback()
            problems.append(f"{upload.filename}: {error}")
        except QuotaExceededError as error:
            db.rollback()
            problems.append(error.message)
            break
        else:
            stored.append(document)
            if twin := documents.same_file(db, document):
                flash(
                    request,
                    _("„%(name)s“ gibt es schon als „%(other)s“, vielleicht doppelt hochgeladen.")
                    % {"name": document.filename, "other": twin.filename},
                    "warning",
                )
    return stored, problems


def read_document(
    kind: str, document_date: str, amount: str, issuer: str
) -> documents.DocumentValues:
    """Reads the form of a receipt.

    :param kind: Kind.
    :param document_date: Date on the receipt, may be empty.
    :param amount: Amount on it, may be empty.
    :param issuer: Who issued it.
    :return: The values.
    :raises AccountingError: When a field cannot be read.
    """
    return documents.DocumentValues(
        kind=read_choice(AccountingDocumentKind, kind, "kind"),
        document_date=read_day(document_date, "document_date") if document_date else None,
        amount=read_amount(amount, "amount") if amount.strip() else None,
        issuer=issuer,
    )


@router.get("", response_class=HTMLResponse)
def documents_page(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    q: Annotated[str, Query(max_length=100)] = "",
    kind: Annotated[str, Query(max_length=32)] = "",
    unlinked: Annotated[str, Query(max_length=8)] = "",
    damaged: Annotated[str, Query(max_length=8)] = "",
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
) -> HTMLResponse:
    """Shows the receipts, all or only the inbox.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param q: Search text.
    :param kind: Only this kind; an unknown one does not filter.
    :param unlinked: Not empty for the inbox.
    :param damaged: Not empty for receipts whose file is missing or changed.
    :param page: Page from 1.
    :return: The page.
    """
    chosen = next((each for each in AccountingDocumentKind if each.value == kind), None)
    account_id = account_scope(ctx)
    filters = {
        "q": q.strip(),
        "kind": chosen.value if chosen else "",
        "unlinked": unlinked and "1",
        "damaged": damaged and "1",
    }
    filters = {name: value for name, value in filters.items() if value}
    return templates.TemplateResponse(
        request,
        "buchhaltung/documents.html",
        {
            "ctx": ctx,
            "base": documents_path(ctx),
            "result": documents.list_documents(
                db,
                account_id,
                text=q,
                kind=chosen,
                unlinked=bool(unlinked),
                damaged=bool(damaged),
                page=page,
            ),
            "waiting": documents.count_unlinked(db, account_id),
            "filters": filters,
            "query": urlencode(filters),
            "labels": labels,
            "can_write": ctx.can(WRITE),
        },
    )


@router.post("", response_model=None)
def upload_documents(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    uploads: Uploads,
    kind: Text = "",
) -> RedirectResponse:
    """Uploads one or more receipts into the inbox.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param uploads: Files and photos.
    :param kind: Kind of all of them.
    :return: Redirect to the receipt, or to the inbox after several.
    """
    try:
        values = read_document(kind or AccountingDocumentKind.INVOICE.value, "", "", "")
    except AccountingError as error:
        flash(request, str(error), "danger", field=error.field)
        return redirect_to(documents_path(ctx))
    if not uploads:
        flash(request, _("Bitte wähle eine Datei aus."), "danger", field="files")
        return redirect_to(documents_path(ctx))
    stored, problems = store_uploads(request, ctx, db, uploads, values)
    for problem in problems:
        flash(request, problem, "danger", field="files")
    if stored:
        done = ngettext("Beleg hochgeladen.", "%(num)s Belege hochgeladen.", len(stored))
        flash(request, done % {"num": len(stored)})
    if len(stored) == 1 and not problems:
        return redirect_to(documents_path(ctx, f"/{stored[0].id}"))
    return redirect_to(documents_path(ctx, "?unlinked=1" if stored and not problems else ""))


@router.get("/{accounting_document_id}", response_class=HTMLResponse)
def document_page(
    request: Request, ctx: GroupAccess, db: DbSession, accounting_document_id: uuid.UUID
) -> HTMLResponse:
    """Shows a receipt with its preview and the entries it belongs to.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param accounting_document_id: The receipt.
    :return: The page.
    """
    row = load_document(db, ctx, accounting_document_id)
    booked = any(entry.status == EntryStatus.BOOKED for entry in row.entries)
    locked = any(entry.locked_at for entry in row.entries)
    return templates.TemplateResponse(
        request,
        "buchhaltung/document.html",
        {
            "ctx": ctx,
            "base": documents_path(ctx, f"/{row.document.id}"),
            "books": f"/g/{ctx.group.slug}/accounting",
            "row": row,
            "document": row.document,
            "twin": documents.same_file(db, row.document),
            "labels": labels,
            "can_edit": ctx.can(WRITE) and not locked,
            "can_delete": ctx.can(WRITE) and not booked and row.bank_import_id is None,
            "can_write": ctx.can(WRITE),
        },
    )


@router.post("/{accounting_document_id}", response_model=None)
def change_document(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    accounting_document_id: uuid.UUID,
    kind: Text = "",
    document_date: Text = "",
    amount: Text = "",
    issuer: Text = "",
) -> RedirectResponse:
    """Changes what is known about a receipt.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_document_id: The receipt.
    :param kind: Kind.
    :param document_date: Date on it.
    :param amount: Amount on it.
    :param issuer: Who issued it.
    :return: Redirect to the receipt with a toast.
    """
    document = load_document(db, ctx, accounting_document_id).document
    return page_change(
        request,
        db,
        documents_path(ctx, f"/{document.id}"),
        lambda: documents.update_document(
            db, ctx.group, document, read_document(kind, document_date, amount, issuer)
        ),
    )


@router.post("/{accounting_document_id}/delete", response_model=None)
def delete_document(
    request: Request, ctx: AccountingWriteAccess, db: DbSession, accounting_document_id: uuid.UUID
) -> RedirectResponse:
    """Deletes a receipt no booked entry needs.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_document_id: The receipt.
    :return: Redirect to the list with a toast.
    """
    document = load_document(db, ctx, accounting_document_id).document
    return page_change(
        request,
        db,
        documents_path(ctx),
        lambda: documents.delete_document(db, request.app.state.settings, ctx.group, document),
        _("Beleg gelöscht."),
    )


@router.get("/{accounting_document_id}/file")
def document_file(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    accounting_document_id: uuid.UUID,
    download: bool = False,
) -> Response:
    """Sends the file of a receipt.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param accounting_document_id: The receipt.
    :param download: Save instead of showing it.
    :return: The file.
    """
    return send_file(request, load_document(db, ctx, accounting_document_id).document, download)


@router.get("/{accounting_document_id}/history", response_class=HTMLResponse)
def document_history(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    accounting_document_id: uuid.UUID,
    event: Annotated[str | None, Query(max_length=32)] = None,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    per_page: Annotated[str, Query(max_length=8)] = "",
) -> Response:
    """Returns the part "Verlauf" of a receipt.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param accounting_document_id: The receipt.
    :param event: Only this event.
    :param page: Page from 1.
    :param per_page: Events per page.
    :return: The part.
    """
    kind = history_kind_for(ctx, DOCUMENT_KIND)
    document = load_document(db, ctx, accounting_document_id).document
    return render_history(
        request,
        db,
        ctx,
        kind,
        document.id,
        url=documents_path(ctx, f"/{document.id}/history"),
        event=event,
        page=page,
        per_page=per_page,
        group_ids=book_group_ids(db, ctx),
    )


@router.post("/{accounting_document_id}/history", response_model=None)
def add_document_correction(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    accounting_document_id: uuid.UUID,
    note: Annotated[str, Form(max_length=2000)],
) -> RedirectResponse:
    """Adds a correction to the history of a receipt; blank notes are ignored.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_document_id: The receipt.
    :param note: Text of the correction.
    :return: Redirect to the receipt.
    """
    kind = history_kind_for(ctx, DOCUMENT_KIND, write=True)
    document = load_document(db, ctx, accounting_document_id).document
    if note.strip():
        add_correction(db, ctx, kind, document.id, note.strip())
        db.commit()
        flash(request, _("Korrektur eingetragen."))
    return redirect_to(documents_path(ctx, f"/{document.id}#verlauf"))
