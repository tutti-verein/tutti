# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the donation receipts, ``/api/v1/g/{slug}/accounting/donation-receipts`` (#700).

The API of ``donation_receipt_routes.py``. Reading and downloading need ``buchhaltung.lesen``,
issuing, cancelling and mailing ``buchhaltung.buchen``. The last three are documents for the tax
office or leave the house, so an AI assistant cannot do them.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query, Request, Response, status
from pydantic import Field

from tutti.access import ApiGroupAccess, GroupContext, refuse_assistant
from tutti.api.answers import PDF, file_answer
from tutti.api.models import OptionalText, RequestModel, ResponseModel
from tutti.api.paging import PageOut, Paging
from tutti.db import DbSession
from tutti.groups.routes import not_found
from tutti.i18n import _
from tutti.models import AccountingDonationReceipt, DonationReceiptKind, ReceiptMail
from tutti.modules.buchhaltung import donation_receipts
from tutti.modules.buchhaltung.access import ApiAccountingWriteAccess, account_scope
from tutti.modules.buchhaltung.answers import api_change
from tutti.modules.buchhaltung.donation_receipt_routes import send_pdf
from tutti.modules.buchhaltung.errors import UnknownObjectError
from tutti.modules.buchhaltung.expense_answers import api_upload

router = APIRouter(prefix="/api/v1/g/{slug}/accounting", tags=["accounting"])

Year = Annotated[int, Field(ge=1900, le=2999)]


class DonationReceiptOut(ResponseModel):
    """An issued donation receipt; nothing printed on it ever changes."""

    id: uuid.UUID
    number: str = Field(description="For example `ZB-2026-0001`")
    year: int = Field(description="Year of the donations")
    kind: DonationReceiptKind = Field(description="Official template that was used")
    donor_id: uuid.UUID
    donor_name: str = Field(description="Name and address as they were on the day of issue")
    donor_street: str
    donor_postal_code: str
    donor_city: str
    donor_country: OptionalText
    amount: Decimal
    starts_on: date = Field(description="First day of the donations")
    ends_on: date = Field(description="Last day of the donations")
    issued_on: date
    issued_by_name: OptionalText
    machine_made: bool = Field(description="Valid without a signature by hand")
    donation_ids: list[uuid.UUID]
    replaces_id: uuid.UUID | None = Field(description="Cancelled receipt it took the place of")
    cancelled_at: datetime | None
    cancel_reason: OptionalText
    mail_state: ReceiptMail
    mail_to: OptionalText
    mailed_at: datetime | None
    size_bytes: int = Field(description="Size of the PDF")
    sha256: str = Field(description="Checksum of the PDF")


class DonationReceiptsOut(PageOut[DonationReceiptOut]):
    """One page of the receipts, the highest number first, with the cancelled ones."""


class DonationReceiptsIn(RequestModel):
    """What to issue."""

    year: Year = Field(description="Calendar year of the donations")
    donor_id: uuid.UUID | None = Field(None, description="Only for this donor")


class DonationReceiptSkippedOut(ResponseModel):
    """A donation that got no receipt."""

    donation_id: uuid.UUID | None
    donor_id: uuid.UUID
    donor_name: str
    reason: str = Field(description="In the language of the request")


class DonationReceiptsIssuedOut(ResponseModel):
    """What issuing did."""

    receipts: list[DonationReceiptOut]
    skipped: list[DonationReceiptSkippedOut]
    remaining: int = Field(
        description="Donors that are left because one request takes at most 100; send it again"
    )


class DonationReceiptCancelIn(RequestModel):
    """Cancelling a receipt."""

    reason: str = Field(min_length=1, max_length=donation_receipts.MAX_REASON)


class DonationReceiptMailIn(RequestModel):
    """Sending a receipt to the donor."""

    email: str = Field("", max_length=254, description="Empty for the address of the donor")


class DonationReceiptsMailIn(RequestModel):
    """Sending all receipts of a year that were not sent yet."""

    year: Year


class DonationReceiptsMailedOut(ResponseModel):
    """What sending did."""

    queued: int = Field(description="Receipts that go out within a minute")
    without_address: int = Field(description="Receipts of donors without an email address")


def load_receipt(
    db: DbSession, ctx: GroupContext, receipt_id: uuid.UUID
) -> AccountingDonationReceipt:
    """Loads a receipt of the club.

    :param db: Database session.
    :param ctx: Group context.
    :param receipt_id: Id from the path.
    :return: The receipt.
    :raises HTTPException: 404 for one of another club.
    """
    try:
        return donation_receipts.find_receipt(db, account_scope(ctx), receipt_id)
    except UnknownObjectError as error:
        raise not_found() from error


def receipt_out(receipt: AccountingDonationReceipt) -> DonationReceiptOut:
    """Builds the answer for a receipt.

    :param receipt: The receipt with its donations.
    :return: The answer.
    """
    special = {"number", "donation_ids", "size_bytes", "starts_on", "ends_on"}
    return DonationReceiptOut(
        **{
            name: getattr(receipt, name)
            for name in DonationReceiptOut.model_fields
            if name not in special
        },
        number=receipt.label,
        starts_on=receipt.period_start,
        ends_on=receipt.period_end,
        size_bytes=receipt.size,
        donation_ids=[each.id for each in receipt.donations],
    )


@router.get("/donation-receipts")
def list_donation_receipts(
    ctx: ApiGroupAccess,
    db: DbSession,
    paging: Paging,
    year: Annotated[
        int | None, Query(ge=1900, le=2999, description="Year of the donations")
    ] = None,
    donor_id: uuid.UUID | None = None,
    q: Annotated[str, Query(max_length=100, description="Donor or number")] = "",
) -> DonationReceiptsOut:
    """Lists the donation receipts of the club.

    :param ctx: Group context.
    :param db: Database session.
    :param paging: Wanted page.
    :param year: Only for donations of this year.
    :param donor_id: Only those of a donor.
    :param q: Search text.
    :return: The page.
    """
    found = donation_receipts.list_receipts(
        db,
        account_scope(ctx),
        year=year,
        donor_id=donor_id,
        text=q,
        page=paging.page,
        page_size=paging.per_page,
    )
    return DonationReceiptsOut(
        **paging.of(found.rows, found.total, receipt_out),
    )


@router.post("/donation-receipts", status_code=status.HTTP_201_CREATED)
def issue_donation_receipts(
    request: Request, ctx: ApiAccountingWriteAccess, db: DbSession, body: DonationReceiptsIn
) -> DonationReceiptsIssuedOut:
    """Issues what is still missing for a year; not for an AI assistant.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param body: Year and donor.
    :return: The new receipts and what got none.
    :raises HTTPException: 403 for an assistant, 409 while the club may not issue receipts or the
        storage is full.
    """
    refuse_assistant(ctx, _("Das Ausstellen einer Zuwendungsbestätigung"))
    account_id = account_scope(ctx)
    with api_upload(db):
        result = donation_receipts.issue_year(
            db, request.app.state.settings, ctx.group, body.year, ctx.user, body.donor_id
        )
    return DonationReceiptsIssuedOut(
        receipts=[
            receipt_out(donation_receipts.find_receipt(db, account_id, each.id))
            for each in result.receipts
        ],
        skipped=[
            DonationReceiptSkippedOut(
                donation_id=each.donation_id,
                donor_id=each.donor.id,
                donor_name=each.donor.name,
                reason=each.reason,
            )
            for each in result.skipped
        ],
        remaining=result.remaining,
    )


@router.get("/donation-receipts/file", response_class=Response, responses=file_answer(PDF))
def get_donation_receipts_file(
    request: Request,
    ctx: ApiGroupAccess,
    db: DbSession,
    year: Annotated[int, Query(ge=1900, le=2999)],
) -> Response:
    """Sends all valid receipts of a year in one PDF.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param year: Year of the donations.
    :return: The PDF.
    :raises HTTPException: 404 without receipts, 409 when a file is missing or was changed.
    """
    with api_change(db):
        content = donation_receipts.merged_pdf(
            db, request.app.state.settings, account_scope(ctx), year
        )
    if content is None:
        raise not_found()
    return send_pdf(f"zuwendungsbestaetigungen-{year}.pdf", content)


@router.post("/donation-receipts/mail")
def mail_donation_receipts(
    request: Request, ctx: ApiAccountingWriteAccess, db: DbSession, body: DonationReceiptsMailIn
) -> DonationReceiptsMailedOut:
    """Sends every receipt of a year that was not sent yet; not for an AI assistant.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param body: The year.
    :return: How many go out.
    :raises HTTPException: 403 for an assistant, 409 without a mail relay.
    """
    refuse_assistant(ctx, _("Das Verschicken einer Zuwendungsbestätigung"))
    with api_change(db):
        queued, without = donation_receipts.queue_year(
            db, request.app.state.settings, account_scope(ctx), body.year
        )
    return DonationReceiptsMailedOut(queued=queued, without_address=without)


@router.get("/donation-receipts/{accounting_donation_receipt_id}")
def get_donation_receipt(
    ctx: ApiGroupAccess, db: DbSession, accounting_donation_receipt_id: uuid.UUID
) -> DonationReceiptOut:
    """Reads a receipt.

    :param ctx: Group context.
    :param db: Database session.
    :param accounting_donation_receipt_id: The receipt.
    :return: The receipt.
    """
    return receipt_out(load_receipt(db, ctx, accounting_donation_receipt_id))


@router.get(
    "/donation-receipts/{accounting_donation_receipt_id}/file",
    response_class=Response,
    responses=file_answer(PDF),
)
def get_donation_receipt_file(
    request: Request, ctx: ApiGroupAccess, db: DbSession, accounting_donation_receipt_id: uuid.UUID
) -> Response:
    """Sends the PDF exactly as it was issued.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param accounting_donation_receipt_id: The receipt.
    :return: The PDF.
    :raises HTTPException: 409 when the file is missing or was changed.
    """
    receipt = load_receipt(db, ctx, accounting_donation_receipt_id)
    with api_change(db):
        content = donation_receipts.read_pdf(request.app.state.settings, receipt)
    return send_pdf(donation_receipts.filename(receipt), content)


@router.post("/donation-receipts/{accounting_donation_receipt_id}/cancel")
def cancel_donation_receipt(
    ctx: ApiAccountingWriteAccess,
    db: DbSession,
    accounting_donation_receipt_id: uuid.UUID,
    body: DonationReceiptCancelIn,
) -> DonationReceiptOut:
    """Cancels a receipt, it stays with its number; not for an AI assistant.

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param accounting_donation_receipt_id: The receipt.
    :param body: The reason.
    :return: The receipt; its donations can be changed and confirmed again.
    :raises HTTPException: 403 for an assistant, 409 when it is cancelled already.
    """
    receipt = load_receipt(db, ctx, accounting_donation_receipt_id)
    refuse_assistant(ctx, _("Das Stornieren einer Zuwendungsbestätigung"))
    with api_change(db):
        donation_receipts.cancel(db, ctx.group, receipt.id, body.reason, ctx.user)
    return receipt_out(load_receipt(db, ctx, receipt.id))


@router.post("/donation-receipts/{accounting_donation_receipt_id}/mail")
def mail_donation_receipt(
    request: Request,
    ctx: ApiAccountingWriteAccess,
    db: DbSession,
    accounting_donation_receipt_id: uuid.UUID,
    body: DonationReceiptMailIn,
) -> DonationReceiptOut:
    """Sends a receipt to the donor, also again; not for an AI assistant.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param accounting_donation_receipt_id: The receipt.
    :param body: The address.
    :return: The receipt with ``mail_state=queued``.
    :raises HTTPException: 403 for an assistant, 409 when it is cancelled, has to be signed by hand
        or there is no mail relay.
    """
    receipt = load_receipt(db, ctx, accounting_donation_receipt_id)
    refuse_assistant(ctx, _("Das Verschicken einer Zuwendungsbestätigung"))
    with api_change(db):
        donation_receipts.queue_mail(
            db, request.app.state.settings, account_scope(ctx), receipt.id, body.email
        )
    return receipt_out(load_receipt(db, ctx, receipt.id))
