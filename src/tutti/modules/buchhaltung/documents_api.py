# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the receipts below ``/api/v1/g/{slug}/accounting/documents`` (#694).

A receipt can be uploaded first and booked later; ``unlinked=true`` lists what still waits. Reading
needs ``buchhaltung.lesen`` (checked by the registry), every change ``buchhaltung.buchen``. The file
never changes, and a receipt of a booked entry cannot be deleted (409).
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile, status
from pydantic import Field

from tutti.access import ApiGroupAccess
from tutti.api.answers import UPLOADED, file_answer
from tutti.api.models import (
    BlankText,
    DecimalText,
    Omittable,
    OptionalText,
    RequestModel,
    ResponseModel,
)
from tutti.api.paging import PageOut, Paging
from tutti.date_limits import DAY_RULE
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.groups.routes import not_found
from tutti.history.api import add_event_routes
from tutti.models import AccountingDocument, AccountingDocumentKind, EntryStatus
from tutti.modules.buchhaltung import documents
from tutti.modules.buchhaltung.access import (
    ApiAccountingWriteAccess,
    account_scope,
    book_group_ids,
)
from tutti.modules.buchhaltung.answers import api_change
from tutti.modules.buchhaltung.errors import UnknownObjectError
from tutti.modules.buchhaltung.history import DOCUMENT_KIND
from tutti.purchase import is_shown
from tutti.quotas.guard import api_error
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce

router = APIRouter(prefix="/api/v1/g/{slug}/accounting/documents", tags=["accounting"])

Amount = Annotated[Decimal, Field(max_digits=10, decimal_places=2, gt=0)]
FormAmount = Annotated[DecimalText, Field(max_digits=10, decimal_places=2, gt=0)]


class DocumentEntryOut(ResponseModel):
    """An entry a receipt belongs to."""

    id: uuid.UUID
    number: OptionalText = Field(description="`null` for a draft")
    status: EntryStatus
    booked_on: date
    text: OptionalText
    amount: Decimal


class AccountingDocumentOut(ResponseModel):
    """A receipt of the books."""

    id: uuid.UUID
    filename: str
    content_type: str = Field(description="PDF, JPEG or PNG, a statement XML, ZIP or CSV")
    size_bytes: int
    sha256: str
    kind: AccountingDocumentKind
    document_date: date | None
    amount: Decimal | None
    issuer: OptionalText
    from_other_module: bool = Field(description="The file lies in another module and is not copied")
    entries: list[DocumentEntryOut] = Field(description="Empty while it waits to be booked")
    bank_import_id: uuid.UUID | None = Field(
        description="Import of the statement of the bank it is, see `GET /accounting/bank-imports`"
    )
    file_error_at: datetime | None = Field(
        description="When a check found the file missing or changed, `null` while it is fine"
    )
    created_at: datetime
    updated_at: datetime


class UploadedDocumentOut(AccountingDocumentOut):
    """A receipt that was just uploaded."""

    duplicate_of_id: uuid.UUID | None = Field(
        description="Another receipt with exactly the same file, probably uploaded twice"
    )


class AccountingDocumentsOut(PageOut[AccountingDocumentOut]):
    """One page of the receipts, the newest first."""


class AccountingDocumentPatch(RequestModel):
    """Changes of what is known about a receipt; fields left out stay."""

    kind: Omittable[AccountingDocumentKind] = None
    document_date: date | None = None
    amount: Amount | None = None
    issuer: BlankText = Field(None, max_length=documents.MAX_ISSUER)


def get_document(
    accounting_document_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession
) -> AccountingDocument:
    """Loads the receipt of the path from the books of the club.

    :param accounting_document_id: Id from the path.
    :param ctx: Group context; the registry has checked module and read permission.
    :param db: Database session.
    :return: The receipt.
    :raises HTTPException: 404 for a receipt of another club.
    """
    try:
        return documents.find_document(db, account_scope(ctx), accounting_document_id).document
    except UnknownObjectError as error:
        raise not_found() from error


DocumentByPath = Annotated[AccountingDocument, Depends(get_document)]


def document_out(row: documents.DocumentRow) -> AccountingDocumentOut:
    """Builds a receipt for an answer.

    :param row: The receipt with its entries.
    :return: The answer.
    """
    document = row.document
    return AccountingDocumentOut(
        **{
            name: getattr(document, name)
            for name in AccountingDocumentOut.model_fields.keys()
            - {"entries", "from_other_module", "bank_import_id", "size_bytes"}
        },
        size_bytes=document.size,
        bank_import_id=row.bank_import_id,
        from_other_module=document.source_storage_key is not None,
        entries=[
            DocumentEntryOut(
                id=entry.id,
                number=entry.display_number,
                status=entry.status,
                booked_on=entry.booked_on,
                text=entry.text,
                amount=entry.amount,
            )
            for entry in row.entries
        ],
    )


@router.get("")
def list_documents_api(
    ctx: ApiGroupAccess,
    db: DbSession,
    paging: Paging,
    q: Annotated[str, Query(max_length=100, description="File name, issuer or amount")] = "",
    kind: AccountingDocumentKind | None = None,
    unlinked: Annotated[bool, Query(description="Only receipts without an entry")] = False,
    damaged: Annotated[
        bool, Query(description="Only receipts whose file a check found missing or changed")
    ] = False,
) -> AccountingDocumentsOut:
    """Lists the receipts of the books, the newest first.

    :param ctx: Group context.
    :param db: Database session.
    :param paging: Wanted page.
    :param q: Search text.
    :param kind: Only this kind.
    :param unlinked: Only those that wait to be booked.
    :param damaged: Only those with a damaged file.
    :return: The page.
    """
    found = documents.list_documents(
        db,
        account_scope(ctx),
        text=q,
        kind=kind,
        unlinked=unlinked,
        damaged=damaged,
        page=paging.page,
        page_size=paging.per_page,
    )
    return AccountingDocumentsOut(
        **paging.of(found.rows, found.total, document_out),
    )


@router.post("", status_code=status.HTTP_201_CREATED)
def add_document_api(
    request: Request,
    ctx: ApiAccountingWriteAccess,
    db: DbSession,
    file: Annotated[UploadFile, File(description="PDF, JPEG or PNG, at most 10 MB")],
    kind: Annotated[AccountingDocumentKind, Form()] = AccountingDocumentKind.INVOICE,
    document_date: Annotated[date | None, Form(description=DAY_RULE)] = None,
    amount: Annotated[FormAmount | None, Form()] = None,
    issuer: Annotated[str, Form(max_length=documents.MAX_ISSUER)] = "",
) -> UploadedDocumentOut:
    """Uploads a receipt; it waits in the inbox until an entry names it.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param file: The upload.
    :param kind: Kind of the receipt.
    :param document_date: Date on it.
    :param amount: Amount on it.
    :param issuer: Who issued it.
    :return: The new receipt.
    :raises HTTPException: 409 with the code ``quota_exceeded`` when the storage is full, 422 for a
        file that is empty, too large or of another type.
    """
    enforce(request, "upload", str(ctx.user.id))
    values = documents.DocumentValues(kind, document_date, amount, issuer)
    try:
        with api_change(db):
            document = documents.store_document(
                db,
                request.app.state.settings,
                ctx.group,
                file.file,
                file.filename,
                values,
                ctx.user,
            )
    except QuotaExceededError as error:
        db.rollback()
        raise api_error(error) from error
    twin = documents.same_file(db, document)
    return UploadedDocumentOut(
        **document_out(documents.DocumentRow(document)).model_dump(),
        duplicate_of_id=twin.id if twin else None,
    )


@router.get("/{accounting_document_id}")
def get_document_api(
    ctx: ApiGroupAccess, db: DbSession, document: DocumentByPath
) -> AccountingDocumentOut:
    """Reads a receipt with the entries it belongs to.

    :param ctx: Group context.
    :param db: Database session.
    :param document: Receipt of the path.
    :return: The receipt.
    """
    return document_out(documents.find_document(db, account_scope(ctx), document.id))


@router.patch("/{accounting_document_id}")
def patch_document_api(
    ctx: ApiAccountingWriteAccess,
    db: DbSession,
    document: DocumentByPath,
    body: AccountingDocumentPatch,
) -> AccountingDocumentOut:
    """Changes what is known about a receipt; not while an entry of it is locked.

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param document: Receipt of the path.
    :param body: The changes; ``null`` empties date and amount.
    :return: The receipt.
    """
    changes = body.model_dump(exclude_unset=True)
    now = {name: getattr(document, name) for name in documents.DocumentValues.__dataclass_fields__}
    with api_change(db):
        documents.update_document(
            db, ctx.group, document, documents.DocumentValues(**{**now, **changes})
        )
    return document_out(documents.find_document(db, account_scope(ctx), document.id))


@router.delete("/{accounting_document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document_api(
    request: Request, ctx: ApiAccountingWriteAccess, db: DbSession, document: DocumentByPath
) -> Response:
    """Deletes a receipt no booked entry needs, with its file; a draft loses the link.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param document: Receipt of the path.
    :return: Empty answer.
    """
    with api_change(db):
        documents.delete_document(db, request.app.state.settings, ctx.group, document)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/{accounting_document_id}/file",
    response_class=Response,
    responses=file_answer(UPLOADED, ranges=True),
)
def get_document_file(
    request: Request, document: DocumentByPath, download: bool = False
) -> Response:
    """Sends the file of a receipt, answering ``Range`` with 206.

    :param request: Current request.
    :param document: Receipt of the path.
    :param download: ``Content-Disposition: attachment`` instead of ``inline``.
    :return: The file.
    :raises HTTPException: 404 when the file is gone.
    """
    return send_file(request, document, download)


def send_file(request: Request, document: AccountingDocument, download: bool) -> Response:
    """Sends the file of a receipt, for the API and the pages.

    :param request: Current request.
    :param document: The receipt.
    :param download: Save instead of showing in the browser; anything but a PDF or a picture is
        always saved, the XML or CSV of the bank for example comes from outside.
    :return: The file.
    :raises HTTPException: 404 when the file is gone.
    """
    download = download or not is_shown(document.content_type)
    try:
        return file_store(request.app.state.settings).response(
            request,
            documents.document_file_key(document),
            document.content_type,
            # The file of a receipt never changes, but whoever lost the right shall not keep it
            {"Cache-Control": "private, no-cache"},
            filename=document.filename,
            disposition="attachment" if download else "inline",
        )
    except FileNotFoundError as error:
        raise not_found() from error


add_event_routes(
    router,
    path="/{accounting_document_id}",
    kind_key=DOCUMENT_KIND,
    loader=DocumentByPath,
    name="accounting_document",
    label="a receipt of the books",
    group_ids=book_group_ids,
)
