# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the donations below ``/api/v1/g/{slug}/accounting/donations`` (#700).

The API of ``donation_routes.py``. Reading needs ``buchhaltung.lesen``, changes
``buchhaltung.buchen``. An invoice about a thing is uploaded as a receipt of the books first
(``documents_api.py``). Issuing the donation receipt is not for an AI assistant.
"""

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import Field
from sqlalchemy.orm import Session

from tutti.access import ApiGroupAccess, GroupContext, refuse_assistant
from tutti.api.models import BlankText, Omittable, OptionalText, RequestModel, ResponseModel
from tutti.api.paging import PageOut, Paging
from tutti.api.versions import SeenNumber
from tutti.db import DbSession
from tutti.groups.routes import not_found
from tutti.history.api import add_event_routes
from tutti.i18n import _
from tutti.models import AccountingDonation, DonationKind, DonationOrigin
from tutti.modules.buchhaltung import donation_receipts, donations
from tutti.modules.buchhaltung.access import (
    ApiAccountingWriteAccess,
    account_scope,
    book_group_ids,
)
from tutti.modules.buchhaltung.answers import api_change
from tutti.modules.buchhaltung.donation_receipts_api import DonationReceiptOut, receipt_out
from tutti.modules.buchhaltung.donations import (
    TEXT_LIMITS,
    DonationRow,
    DonationState,
    DonationValues,
)
from tutti.modules.buchhaltung.errors import UnknownObjectError
from tutti.modules.buchhaltung.expense_answers import api_upload
from tutti.modules.buchhaltung.history import DONATION_KIND

router = APIRouter(prefix="/api/v1/g/{slug}/accounting", tags=["accounting"])

Amount = Annotated[Decimal, Field(max_digits=10, decimal_places=2, gt=0)]
# Fields of a donation in the order of ``DonationValues``
FIELDS = tuple(DonationValues.__dataclass_fields__)


# ---- models --------------------------------------------------------------------------------


class DonationOut(ResponseModel):
    """A gift to the club: money, a thing or an expense somebody does not want back."""

    id: uuid.UUID
    donor_id: uuid.UUID
    donor_name: str
    kind: DonationKind
    amount: Decimal = Field(description="Amount, or the value of a thing")
    donated_on: date
    purpose: OptionalText
    state: DonationState = Field(
        description="`unbooked`: money without a booked entry; `open`: can be confirmed; "
        "`confirmed`: has a valid receipt; `reversed`: confirmed, but its entry is gone"
    )
    blocked: str = Field(
        description="Why no receipt can be issued for it now, in the language of the request"
    )
    simplified: bool = Field(
        description="Up to the limit of § 50 Abs. 4 EStDV a bank statement of the donor is enough"
    )
    entry_id: uuid.UUID | None = Field(description="Entry the money is booked with")
    expense_id: uuid.UUID | None = Field(description="Expense claim whose member waived it")
    description: OptionalText = Field(
        description="What it is, like all fields below only for `in_kind`"
    )
    age: OptionalText
    condition: OptionalText
    purchase_price: Decimal | None
    origin: DonationOrigin | None
    valuation: OptionalText = Field(description="How the value was found")
    document_id: uuid.UUID | None = Field(description="Invoice or report about the value")
    receipt_id: uuid.UUID | None = Field(description="Valid donation receipt")
    receipt_number: OptionalText = Field(
        description="For example `ZB-2026-0001`, `null` without one"
    )
    version: int = Field(description="Changes with every change, see `version` of the PATCH")


class DonationsOut(PageOut[DonationOut]):
    """One page of the donations, the newest first."""

    amount: Decimal = Field(description="Sum of all donations that match, not only of this page")


class DonationIn(RequestModel):
    """A new donation. ``description``, ``condition``, ``origin`` and ``valuation`` are needed for
    a thing; what a kind does not have is ignored.
    """

    donor_id: uuid.UUID
    kind: DonationKind
    amount: Amount
    donated_on: date = Field(description="Not in the future")
    purpose: str = Field("", max_length=TEXT_LIMITS["purpose"], description="Not on the receipt")
    entry_id: uuid.UUID | None = Field(
        None, description="Income that holds the money, only for `money`"
    )
    description: str = Field("", max_length=TEXT_LIMITS["description"])
    age: str = Field("", max_length=TEXT_LIMITS["age"])
    condition: str = Field("", max_length=TEXT_LIMITS["condition"])
    purchase_price: Amount | None = None
    origin: DonationOrigin | None = None
    valuation: str = Field(
        "", max_length=TEXT_LIMITS["valuation"], description="Not needed for `origin=business`"
    )
    document_id: uuid.UUID | None = Field(None, description="Receipt of the books")


class DonationPatch(RequestModel):
    """Changes of a donation without a valid receipt; fields left out stay."""

    donor_id: Omittable[uuid.UUID] = None
    kind: Omittable[DonationKind] = None
    amount: Omittable[Amount] = None
    donated_on: Omittable[date] = None
    purpose: BlankText = Field(None, max_length=TEXT_LIMITS["purpose"])
    entry_id: uuid.UUID | None = Field(None, description="`null` removes the link")
    description: BlankText = Field(None, max_length=TEXT_LIMITS["description"])
    age: BlankText = Field(None, max_length=TEXT_LIMITS["age"])
    condition: BlankText = Field(None, max_length=TEXT_LIMITS["condition"])
    purchase_price: Amount | None = Field(None, description="`null` empties it")
    origin: DonationOrigin | None = None
    valuation: BlankText = Field(None, max_length=TEXT_LIMITS["valuation"])
    document_id: uuid.UUID | None = Field(None, description="`null` removes the link")
    version: Omittable[SeenNumber] = Field(
        None, description="`version` the client saw; another one by now is a 409"
    )


class DonationEntryIn(RequestModel):
    """The entry the money of a donation is booked with."""

    entry_id: uuid.UUID | None = Field(description="`null` for none")
    version: SeenNumber | None = Field(None, description="As in the PATCH")


class DonationEntryOut(ResponseModel):
    """An entry a donation can belong to."""

    id: uuid.UUID
    number: OptionalText = Field(description="`null` for a draft")
    booked_on: date
    amount: Decimal
    counterparty: OptionalText
    text: OptionalText


class DonationEntriesOut(ResponseModel):
    """Income on ledger accounts for donations with money left, the newest first."""

    entries: list[DonationEntryOut]


class DonatedTransactionIn(RequestModel):
    """What makes a credit of the bank a donation."""

    donor_id: uuid.UUID
    purpose: str = Field("", max_length=TEXT_LIMITS["purpose"])
    ledger_account_id: uuid.UUID | None = Field(
        None, description="Income account; left out takes the usual one for donations"
    )
    cost_center_id: uuid.UUID | None = None


# ---- shared --------------------------------------------------------------------------------


def load_donation(db: Session, ctx: GroupContext, donation_id: uuid.UUID) -> DonationRow:
    """Loads a donation of the club.

    :param db: Database session.
    :param ctx: Group context.
    :param donation_id: Id from the path.
    :return: The donation.
    :raises HTTPException: 404 for one of another club.
    """
    try:
        return donations.find_donation(db, account_scope(ctx), donation_id)
    except UnknownObjectError as error:
        raise not_found() from error


def donation_by_path(
    accounting_donation_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession
) -> AccountingDonation:
    """Loads the donation of the path.

    :param accounting_donation_id: Id from the path.
    :param ctx: Group context.
    :param db: Database session.
    :return: The donation.
    """
    return load_donation(db, ctx, accounting_donation_id).donation


DonationByPath = Annotated[AccountingDonation, Depends(donation_by_path)]


def donation_out(row: DonationRow) -> DonationOut:
    """Builds the answer for a donation.

    :param row: The donation.
    :return: The answer.
    """
    donation = row.donation
    return DonationOut(
        **{name: getattr(donation, name) for name in ("id", *FIELDS)},
        donor_name=donation.donor.name,
        state=row.state,
        blocked=donation_receipts.blocked(row),
        simplified=row.simplified,
        expense_id=donation.claim_id,
        receipt_id=row.receipt.id if row.receipt else None,
        receipt_number=row.receipt.label if row.receipt else "",
        version=donation.change_seq,
    )


# ---- routes --------------------------------------------------------------------------------


@router.get("/donations")
def list_donations(
    ctx: ApiGroupAccess,
    db: DbSession,
    paging: Paging,
    year: Annotated[int | None, Query(ge=1900, le=2999, description="Calendar year")] = None,
    state: DonationState | None = None,
    kind: DonationKind | None = None,
    donor_id: uuid.UUID | None = None,
    entry_id: uuid.UUID | None = None,
    q: Annotated[str, Query(max_length=100, description="Donor, purpose or thing")] = "",
) -> DonationsOut:
    """Lists the donations of the club.

    :param ctx: Group context.
    :param db: Database session.
    :param paging: Wanted page.
    :param year: Only this calendar year.
    :param state: Only in this state.
    :param kind: Only this kind.
    :param donor_id: Only those of a donor.
    :param entry_id: Only those an entry holds.
    :param q: Search text.
    :return: The page.
    """
    found = donations.list_donations(
        db,
        account_scope(ctx),
        year=year,
        state=state,
        kind=kind,
        donor_id=donor_id,
        entry_id=entry_id,
        text=q,
        page=paging.page,
        page_size=paging.per_page,
    )
    return DonationsOut(
        **paging.of(found.rows, found.total, donation_out),
        amount=found.amount,
    )


@router.get("/donations/entries")
def list_donation_entries(
    ctx: ApiGroupAccess,
    db: DbSession,
    donation_id: Annotated[
        uuid.UUID | None, Query(description="Only entries that hold enough for this donation")
    ] = None,
) -> DonationEntriesOut:
    """Lists the entries the money of a donation can be booked with, at most 200.

    :param ctx: Group context.
    :param db: Database session.
    :param donation_id: The donation; its own entry is always in the list.
    :return: The entries.
    """
    donation = load_donation(db, ctx, donation_id).donation if donation_id else None
    return DonationEntriesOut(
        entries=[
            DonationEntryOut(
                id=each.id,
                number=each.display_number or "",
                booked_on=each.booked_on,
                amount=each.amount,
                counterparty=each.counterparty,
                text=each.text,
            )
            for each in donations.linkable_entries(db, account_scope(ctx), donation)
        ]
    )


@router.post("/donations", status_code=status.HTTP_201_CREATED)
def add_donation(ctx: ApiAccountingWriteAccess, db: DbSession, body: DonationIn) -> DonationOut:
    """Enters a donation.

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param body: The donation.
    :return: The donation.
    """
    with api_change(db):
        donation = donations.create_donation(
            db, ctx.group, DonationValues(**body.model_dump()), ctx.user
        )
    return donation_out(load_donation(db, ctx, donation.id))


@router.post(
    "/bank-transactions/{bank_transaction_id}/donation", status_code=status.HTTP_201_CREATED
)
def donate_transaction(
    ctx: ApiAccountingWriteAccess,
    db: DbSession,
    bank_transaction_id: uuid.UUID,
    body: DonatedTransactionIn,
) -> DonationOut:
    """Books an open credit of the bank as a donation: entry, assignment and donation in one step.

    For an assistant the entry stays a draft, it never books without one (#707).

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param bank_transaction_id: The transaction.
    :param body: Who gave it and what it is booked on.
    :return: The donation.
    """
    account_id = account_scope(ctx)
    with api_change(db, names=donations.LINE_FIELDS):
        donation = donations.donate_transaction(
            db,
            ctx.group,
            bank_transaction_id,
            body.donor_id,
            body.purpose,
            body.ledger_account_id or donations.usual_ledger(db, account_id),
            body.cost_center_id,
            ctx.user,
            book=not ctx.assistant,
        )
    return donation_out(load_donation(db, ctx, donation.id))


@router.get("/donations/{accounting_donation_id}")
def get_donation(
    ctx: ApiGroupAccess, db: DbSession, accounting_donation_id: uuid.UUID
) -> DonationOut:
    """Reads a donation.

    :param ctx: Group context.
    :param db: Database session.
    :param accounting_donation_id: The donation.
    :return: The donation.
    """
    return donation_out(load_donation(db, ctx, accounting_donation_id))


@router.patch("/donations/{accounting_donation_id}")
def patch_donation(
    ctx: ApiAccountingWriteAccess,
    db: DbSession,
    donation: DonationByPath,
    body: DonationPatch,
) -> DonationOut:
    """Changes a donation that has no valid receipt.

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param donation: Donation of the path.
    :param body: The changes.
    :return: The donation.
    """
    changes = body.model_dump(exclude_unset=True, exclude={"version"})
    values = {name: getattr(donation, name) for name in FIELDS}
    with api_change(db):
        donations.update_donation(
            db,
            ctx.group,
            donation.id,
            DonationValues(**{**values, **changes}),
            body.version if body.version is not None else donation.change_seq,
        )
    return donation_out(load_donation(db, ctx, donation.id))


@router.put("/donations/{accounting_donation_id}/entry")
def put_donation_entry(
    ctx: ApiAccountingWriteAccess, db: DbSession, donation: DonationByPath, body: DonationEntryIn
) -> DonationOut:
    """Says with which entry the money is booked, also for a confirmed donation.

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param donation: Donation of the path.
    :param body: The entry.
    :return: The donation.
    """
    # Amount and day of the donation stay, it is the entry that does not fit them
    with api_change(db, names={"amount": "entry_id", "donated_on": "entry_id"}):
        donations.link_entry(db, ctx.group, donation.id, body.entry_id, body.version)
    return donation_out(load_donation(db, ctx, donation.id))


@router.delete("/donations/{accounting_donation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_donation(
    ctx: ApiAccountingWriteAccess, db: DbSession, donation: DonationByPath
) -> Response:
    """Deletes a donation that was never confirmed; its entry stays.

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param donation: Donation of the path.
    :return: Empty answer.
    """
    with api_change(db):
        donations.delete_donation(db, ctx.group, donation.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/donations/{accounting_donation_id}/receipt", status_code=status.HTTP_201_CREATED)
def issue_donation_receipt(
    request: Request, ctx: ApiAccountingWriteAccess, db: DbSession, donation: DonationByPath
) -> DonationReceiptOut:
    """Issues the receipt for one donation; not for an AI assistant.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param donation: Donation of the path.
    :return: The receipt.
    :raises HTTPException: 403 for an assistant, 409 while something is missing or the storage is
        full.
    """
    refuse_assistant(ctx, _("Das Ausstellen einer Zuwendungsbestätigung"))
    with api_upload(db):
        receipt = donation_receipts.issue(
            db, request.app.state.settings, ctx.group, donation.id, ctx.user
        )
    return receipt_out(donation_receipts.find_receipt(db, account_scope(ctx), receipt.id))


add_event_routes(
    router,
    path="/donations/{accounting_donation_id}",
    kind_key=DONATION_KIND,
    loader=DonationByPath,
    name="accounting_donation",
    label="a donation",
    group_ids=book_group_ids,
)
