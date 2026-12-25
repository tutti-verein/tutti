# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the entries below ``/api/v1/g/{slug}/accounting`` (#694).

Journal with filters and sums, single entries, booking a draft and the ledger of a money account.
The figures of the start page and the search are in ``overview_api.py``. Reading needs
``buchhaltung.lesen`` (checked by the registry), every change ``buchhaltung.buchen``. An entry of
another club answers 404, bad input 422, and a change its state does not allow 409; whoever changes
an entry sends the ``version`` they saw.
"""

import uuid
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import Field

from tutti.access import ApiGroupAccess, refuse_assistant
from tutti.api.models import BlankText, Omittable, OptionalText, RequestModel, ResponseModel
from tutti.api.paging import PageOut, Paging
from tutti.api.versions import SeenNumber
from tutti.db import DbSession
from tutti.groups.routes import not_found
from tutti.history.api import add_event_routes
from tutti.i18n import _
from tutti.models import (
    AccountingEntry,
    EntryDirection,
    EntryStatus,
    ProposalStatus,
    Sphere,
    TaxKey,
)
from tutti.modules.buchhaltung import bank_matching, entries, journal
from tutti.modules.buchhaltung.access import (
    ApiAccountingWriteAccess,
    account_scope,
    book_group_ids,
)
from tutti.modules.buchhaltung.answers import api_change
from tutti.modules.buchhaltung.errors import UnknownObjectError
from tutti.modules.buchhaltung.history import ENTRY_KIND
from tutti.modules.buchhaltung.money_accounts import find_money_account
from tutti.modules.buchhaltung.reversal import MAX_REASON, reverse_entry
from tutti.modules.buchhaltung.years import find_year, list_years

router = APIRouter(prefix="/api/v1/g/{slug}/accounting", tags=["accounting"])

Amount = Annotated[Decimal, Field(max_digits=10, decimal_places=2)]


# ---- models --------------------------------------------------------------------------------


class EntryLineOut(ResponseModel):
    """A part of an entry with its own ledger account, cost center and tax."""

    ledger_account_id: uuid.UUID
    ledger_account_number: str
    ledger_account_name: str
    cost_center_id: uuid.UUID | None
    cost_center_code: OptionalText = Field(description="`null` without a cost center")
    cost_center_name: OptionalText = Field(description="`null` without a cost center")
    sphere: Sphere | None
    tax_key: TaxKey
    tax_rate: Decimal = Field(description="Percent, as it was on the day of the service")
    amount: Decimal = Field(description="Gross, negative for a fee that was kept back")
    net_amount: Decimal
    tax_amount: Decimal = Field(description="With `reverse_charge` on top of the amount")
    text: OptionalText


class EntryDocumentOut(ResponseModel):
    """A receipt of an entry; the file is at `/accounting/documents/{id}/file`."""

    id: uuid.UUID
    filename: str
    content_type: str


class EntryBankTransactionOut(ResponseModel):
    """A transaction of the bank that belongs to an entry."""

    id: uuid.UUID
    money_account_id: uuid.UUID
    booked_on: date
    amount: Decimal = Field(description="Negative for money out")
    counterparty: OptionalText
    purpose: OptionalText


class EntryProposalOut(ResponseModel):
    """A purchase of another module an entry was made from or is linked with."""

    id: uuid.UUID = Field(description="See `GET /accounting/proposals/{id}`")
    status: ProposalStatus = Field(
        description="`changed` when the purchase has changed since, `open` after a reversal"
    )
    source_kind: str = Field(description="Kind of the object, `<module>.<object>`")
    source_id: uuid.UUID
    text: OptionalText
    amount: Decimal


class AccountingEntryOut(ResponseModel):
    """An entry of the books."""

    id: uuid.UUID
    number: OptionalText = Field(description="`2027-0042`, `null` for a draft")
    status: EntryStatus
    fiscal_year_id: uuid.UUID | None = Field(description="`null` for a draft")
    booked_on: date = Field(description="Day of the payment, decides the fiscal year")
    document_date: date | None
    service_date: date | None = Field(description="Only when it differs from the document date")
    document_number: OptionalText = Field(description="Own number of the club for the receipt")
    external_reference: OptionalText = Field(description="Invoice number of the issuer")
    counterparty: OptionalText = Field(description="Who paid or got the money")
    text: OptionalText
    direction: EntryDirection
    amount: Decimal = Field(description="Positive, only a reversal is negative")
    money_account_id: uuid.UUID
    money_account_name: str
    transfer_money_account_id: uuid.UUID | None = Field(description="Target of a transfer")
    transfer_money_account_name: OptionalText = Field(description="`null` unless it is a transfer")
    no_document_reason: OptionalText = Field(description="Why there is no receipt")
    lines: list[EntryLineOut] = Field(description="Empty for a transfer")
    documents: list[EntryDocumentOut]
    bank_transactions: list[EntryBankTransactionOut] = Field(
        description="Transactions of the bank it is assigned to; while there are any, amount, "
        "direction and money account stay"
    )
    proposals: list[EntryProposalOut] = Field(description="Purchases it belongs to")
    reversal_of_id: uuid.UUID | None = Field(description="Entry this one takes back")
    reversal_of_number: OptionalText = Field(description="`null` unless it is a reversal")
    reversed_by_id: uuid.UUID | None = Field(description="Reversal that takes this entry back")
    reversed_by_number: OptionalText = Field(description="`null` while the entry counts")
    recurring_entry_id: uuid.UUID | None = Field(
        description="Recurring entry the draft was made of; `null` once that is deleted"
    )
    recurring_entry_name: OptionalText = Field(description="`null` without a recurring entry")
    recurring_on: date | None = Field(description="Date the draft was made for")
    booked_at: datetime | None
    locked_at: datetime | None = Field(description="From then on nothing can be changed")
    version: int = Field(description="Send it with the next change")
    created_at: datetime
    updated_at: datetime


class EntrySumsOut(ResponseModel):
    """What the filtered entries add up to."""

    income: Decimal
    expenses: Decimal = Field(description="As a positive amount")
    difference: Decimal = Field(description="Income minus expenses")


class AccountingEntriesOut(PageOut[AccountingEntryOut]):
    """One page of the journal, the newest entry first."""

    sums: EntrySumsOut = Field(
        description="Over all pages. Drafts only count with `status=draft`, transfers only with "
        "`money_account_id`; with a filter on the lines only the matching lines are added up"
    )


class EntryLineIn(RequestModel):
    """A line of a new or changed entry."""

    ledger_account_id: uuid.UUID
    amount: Amount = Field(description="Gross, may be negative")
    tax_key: TaxKey | None = Field(None, description="`null` for the usual one of the account")
    sphere: Sphere | None = Field(None, description="`null` for the usual one of the account")
    cost_center_id: uuid.UUID | None = None
    text: str = Field("", max_length=entries.LINE_TEXT_LIMIT)


class EntryFields(RequestModel):
    """Texts and days an entry may have."""

    document_date: date | None = None
    service_date: date | None = Field(
        None, description="Day of the service; decides about the VAT, else the document date does"
    )
    transfer_money_account_id: uuid.UUID | None = Field(
        None, description="Required for a transfer, forbidden otherwise"
    )


class AccountingEntryIn(EntryFields):
    """A new entry."""

    booked_on: date = Field(description="Day of the payment")
    direction: EntryDirection
    amount: Amount = Field(gt=0)
    money_account_id: uuid.UUID
    document_number: str = Field("", max_length=50)
    external_reference: str = Field("", max_length=100)
    counterparty: str = Field("", max_length=200)
    text: str = Field("", max_length=500)
    no_document_reason: str = Field(
        "", max_length=200, description="Required for booking without a receipt"
    )
    lines: list[EntryLineIn] = Field(
        default_factory=list,
        max_length=entries.MAX_LINES,
        description="Must add up to the amount before the entry is booked; none for a transfer",
    )
    document_ids: list[uuid.UUID] = Field(
        default_factory=list, max_length=entries.MAX_DOCUMENTS, description="Its receipts"
    )
    bank_transaction_ids: list[uuid.UUID] = Field(
        default_factory=list,
        max_length=bank_matching.MAX_ASSIGNED,
        description="Open transactions of the bank it is made from; they have to add up to the "
        "amount",
    )
    proposal_id: uuid.UUID | None = Field(
        None, description="Open proposal it is made from, see `GET /accounting/proposals`"
    )
    proposal_version: SeenNumber | None = Field(
        None,
        description="`version` of the proposal the values come from. Has the source changed since, "
        "the entry is made and the proposal is `changed`",
    )
    book: bool = Field(False, description="Books it at once; a refusal then saves nothing")


class AccountingEntryPatch(EntryFields):
    """Changes of an entry; fields left out stay, `lines` and `document_ids` replace all."""

    version: SeenNumber = Field(description="Version the client saw; another one answers 409")
    booked_on: Omittable[date] = Field(None, description="Stays in the fiscal year once booked")
    direction: Omittable[EntryDirection] = None
    amount: Omittable[Amount] = Field(None, gt=0)
    money_account_id: Omittable[uuid.UUID] = None
    document_number: BlankText = Field(None, max_length=50)
    external_reference: BlankText = Field(None, max_length=100)
    counterparty: BlankText = Field(None, max_length=200)
    text: BlankText = Field(None, max_length=500)
    no_document_reason: BlankText = Field(None, max_length=200)
    lines: Omittable[list[EntryLineIn]] = Field(None, max_length=entries.MAX_LINES)
    document_ids: Omittable[list[uuid.UUID]] = Field(None, max_length=entries.MAX_DOCUMENTS)


class BookIn(RequestModel):
    """Booking a draft."""

    version: SeenNumber | None = Field(None, description="Version the client saw")
    no_document_reason: str = Field(
        "", max_length=200, description="Why there is no receipt; empty keeps what the draft says"
    )


class ReverseIn(RequestModel):
    """Taking a booked entry back."""

    version: SeenNumber | None = Field(None, description="Version the client saw")
    booked_on: date = Field(
        description="Day of the reversal: not before the entry, in an open fiscal year, not locked"
    )
    reason: str = Field(min_length=1, max_length=MAX_REASON, description="Goes into the text")


class LedgerEntryOut(ResponseModel):
    """An entry on a money account with the balance after it."""

    entry: AccountingEntryOut
    amount: Decimal = Field(description="Effect on the balance, negative for money out")
    balance: Decimal


class MoneyLedgerOut(PageOut[LedgerEntryOut]):
    """What was booked on a money account in a fiscal year, the oldest entry first."""

    money_account_id: uuid.UUID
    money_account_name: str
    fiscal_year_id: uuid.UUID
    fiscal_year_name: str
    starts_on: date
    ends_on: date
    opening_balance: Decimal
    opening_balance_entered: bool = Field(
        description="`false` when nobody entered it: the balance of the year before goes on"
    )
    closing_balance: Decimal = Field(description="After everything booked in the year")
    drafts: int = Field(description="Drafts of the year on the account, not part of the ledger")


# ---- helpers -------------------------------------------------------------------------------


def get_entry(
    accounting_entry_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession
) -> AccountingEntry:
    """Loads the entry of the path from the books of the club.

    :param accounting_entry_id: Id from the path.
    :param ctx: Group context; the registry has checked module and read permission.
    :param db: Database session.
    :return: The entry with lines and receipts.
    :raises HTTPException: 404 for an entry of another club.
    """
    try:
        return journal.find_entry(db, account_scope(ctx), accounting_entry_id)
    except UnknownObjectError as error:
        raise not_found() from error


EntryByPath = Annotated[AccountingEntry, Depends(get_entry)]


def entry_out(entry: AccountingEntry) -> AccountingEntryOut:
    """Builds an entry for an answer.

    :param entry: Entry loaded with ``journal.loaded``.
    :return: The answer.
    """
    target = entry.transfer_money_account
    return AccountingEntryOut(
        **{
            name: getattr(entry, name)
            for name in (*entries.PLAIN_FIELDS, "id", "status", "fiscal_year_id", "reversal_of_id")
        },
        number=entry.display_number,
        money_account_name=entry.money_account.name,
        transfer_money_account_name=target.name if target else "",
        lines=[
            EntryLineOut(
                **{
                    name: getattr(line, name)
                    for name in (
                        "ledger_account_id",
                        "cost_center_id",
                        "sphere",
                        "tax_key",
                        "tax_rate",
                        "amount",
                        "net_amount",
                        "tax_amount",
                        "text",
                    )
                },
                ledger_account_number=line.ledger_account.number,
                ledger_account_name=line.ledger_account.name,
                cost_center_code=line.cost_center.code if line.cost_center else "",
                cost_center_name=line.cost_center.name if line.cost_center else "",
            )
            for line in entry.lines
        ],
        documents=[
            EntryDocumentOut(id=row.id, filename=row.filename, content_type=row.content_type)
            for row in entry.documents
        ],
        bank_transactions=[
            EntryBankTransactionOut(
                **{name: getattr(row, name) for name in EntryBankTransactionOut.model_fields}
            )
            for row in entry.bank_transactions
        ],
        proposals=[
            EntryProposalOut(**{name: getattr(row, name) for name in EntryProposalOut.model_fields})
            for row in entry.proposals
        ],
        reversal_of_number=entry.reversal_of.display_number if entry.reversal_of else "",
        reversed_by_id=entry.reversed_by.id if entry.reversed_by else None,
        reversed_by_number=entry.reversed_by.display_number if entry.reversed_by else "",
        recurring_entry_id=entry.recurring_entry_id,
        recurring_entry_name=entry.recurring_entry.name if entry.recurring_entry else "",
        recurring_on=entry.recurring_on,
        booked_at=entry.booked_at,
        locked_at=entry.locked_at,
        version=entry.version,
        created_at=entry.created_at,
        updated_at=entry.updated_at,
    )


def sums_out(sums: journal.Sums) -> EntrySumsOut:
    """Builds sums for an answer.

    :param sums: The sums.
    :return: The answer.
    """
    return EntrySumsOut(income=sums.income, expenses=sums.expenses, difference=sums.difference)


def lines_of(lines: list[EntryLineIn]) -> tuple[entries.LineValues, ...]:
    """Turns the lines of a body into those of the service.

    :param lines: Lines of the body.
    :return: The values.
    """
    return tuple(entries.LineValues(**line.model_dump()) for line in lines)


# Fields of a new entry by the names of the assignment to the bank; the entry itself is refused
# there only because it is on another money account than the transactions
BANK_NAMES = {"transaction_id": "bank_transaction_ids", "entry_id": "money_account_id"}


# ---- journal -------------------------------------------------------------------------------


def entry_filter(
    q: Annotated[
        str,
        Query(
            max_length=100,
            description="Text, payment partner, a number or an amount; `~50` also finds amounts "
            "nearby",
        ),
    ] = "",
    starts_on: Annotated[date | None, Query(description="First day of the payment")] = None,
    ends_on: Annotated[date | None, Query(description="Last day of the payment")] = None,
    money_account_id: Annotated[
        uuid.UUID | None, Query(description="Also as the target of a transfer")
    ] = None,
    ledger_account_id: uuid.UUID | None = None,
    cost_center_id: uuid.UUID | None = None,
    sphere: Sphere | None = None,
    without_sphere: Annotated[bool, Query(description="Only lines without a tax area")] = False,
    direction: EntryDirection | None = None,
    entry_status: Annotated[EntryStatus | None, Query(alias="status")] = None,
    without_document: Annotated[bool, Query(description="Only entries without a receipt")] = False,
    tax_misfit: Annotated[
        bool,
        Query(description="Only entries whose tax key does not fit the VAT status of their day"),
    ] = False,
    changeable: Annotated[
        bool,
        Query(
            description="Only entries that can still be changed, also by adding a receipt: neither "
            "locked nor reversed nor a reversal"
        ),
    ] = False,
) -> journal.EntryFilter:
    """Reads the filter of the journal from the query.

    :param q: Search text.
    :param starts_on: First day.
    :param ends_on: Last day.
    :param money_account_id: Money account.
    :param ledger_account_id: Ledger account of a line.
    :param cost_center_id: Cost center of a line.
    :param sphere: Sphere of a line.
    :param without_sphere: Only lines without a sphere.
    :param direction: Direction.
    :param entry_status: Status.
    :param without_document: Only without a receipt.
    :param tax_misfit: Only with a tax key that does not fit.
    :param changeable: Only what can still be changed.
    :return: The filter.
    """
    return journal.EntryFilter(
        text=q,
        starts_on=starts_on,
        ends_on=ends_on,
        money_account_id=money_account_id,
        ledger_account_id=ledger_account_id,
        cost_center_id=cost_center_id,
        sphere=sphere,
        without_sphere=without_sphere,
        direction=direction,
        status=entry_status,
        without_document=without_document,
        tax_misfit=tax_misfit,
        changeable=changeable,
    )


@router.get("/entries")
def list_entries_api(
    ctx: ApiGroupAccess,
    db: DbSession,
    paging: Paging,
    wanted: Annotated[journal.EntryFilter, Depends(entry_filter)],
) -> AccountingEntriesOut:
    """Lists the entries of the books, the newest first, with the sums of all that match.

    :param ctx: Group context.
    :param db: Database session.
    :param paging: Wanted page.
    :param wanted: The filter.
    :return: The page.
    """
    found = journal.list_entries(db, account_scope(ctx), wanted, paging.page, paging.per_page)
    return AccountingEntriesOut(
        **paging.of(found.entries, found.total, entry_out),
        sums=sums_out(found.sums),
    )


@router.post("/entries", status_code=status.HTTP_201_CREATED)
def add_entry_api(
    ctx: ApiAccountingWriteAccess, db: DbSession, body: AccountingEntryIn
) -> AccountingEntryOut:
    """Creates a draft, or with ``book`` a booked entry.

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param body: The entry.
    :return: The new entry.
    :raises HTTPException: 403 for an assistant with ``book``, it only makes drafts (#707).
    """
    if body.book:
        refuse_assistant(ctx, _("Das Buchen ohne Entwurf"))
    values = entries.EntryValues(
        **body.model_dump(
            exclude={"book", "lines", "bank_transaction_ids", "proposal_id", "proposal_version"}
        ),
        lines=lines_of(body.lines),
    )
    with api_change(db, names=BANK_NAMES):
        entry = bank_matching.create_entry(
            db,
            ctx.group,
            values,
            ctx.user,
            body.bank_transaction_ids,
            body.proposal_id,
            body.proposal_version,
        )
        if body.book:
            entry = entries.book_entry(db, ctx.group, entry, ctx.user)
    return entry_out(journal.find_entry(db, account_scope(ctx), entry.id))


@router.get("/entries/{accounting_entry_id}")
def get_entry_api(entry: EntryByPath) -> AccountingEntryOut:
    """Reads an entry.

    :param entry: Entry of the path.
    :return: The entry.
    """
    return entry_out(entry)


@router.patch("/entries/{accounting_entry_id}")
def patch_entry_api(
    ctx: ApiAccountingWriteAccess, db: DbSession, entry: EntryByPath, body: AccountingEntryPatch
) -> AccountingEntryOut:
    """Changes a draft or a booked entry that is not locked yet.

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param entry: Entry of the path.
    :param body: The changes.
    :return: The changed entry.
    """
    changes = body.model_dump(exclude_unset=True, exclude={"version"})
    if body.lines is not None:
        changes["lines"] = lines_of(body.lines)
    with api_change(db):
        entries.update_entry(
            db, ctx.group, entry, replace(entries.values_of(entry), **changes), body.version
        )
    return entry_out(journal.find_entry(db, account_scope(ctx), entry.id))


@router.delete("/entries/{accounting_entry_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_entry_api(
    ctx: ApiAccountingWriteAccess,
    db: DbSession,
    entry: EntryByPath,
    version: Annotated[SeenNumber | None, Query(description="Version the client saw")] = None,
) -> Response:
    """Deletes a draft; its receipts stay. A booked entry is never deleted.

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param entry: Entry of the path.
    :param version: Version the client saw.
    :return: Empty answer.
    """
    with api_change(db):
        entries.delete_draft(db, ctx.group, entry, version)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/entries/{accounting_entry_id}/book")
def book_entry_api(
    ctx: ApiAccountingWriteAccess, db: DbSession, entry: EntryByPath, body: BookIn
) -> AccountingEntryOut:
    """Books a draft: checks it completely and gives it the next number of its fiscal year.

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param entry: Entry of the path.
    :param body: Version and, without a receipt, the reason.
    :return: The booked entry.
    """
    with api_change(db):
        entries.book_entry(
            db, ctx.group, entry, ctx.user, body.version, no_document_reason=body.no_document_reason
        )
    return entry_out(journal.find_entry(db, account_scope(ctx), entry.id))


@router.post("/entries/{accounting_entry_id}/reverse", status_code=status.HTTP_201_CREATED)
def reverse_entry_api(
    ctx: ApiAccountingWriteAccess, db: DbSession, entry: EntryByPath, body: ReverseIn
) -> AccountingEntryOut:
    """Takes a booked entry back with a new one of the opposite amounts, also a locked entry.

    An assistant may not: nobody can take a reversal back (#707).

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param entry: Entry of the path.
    :param body: Day and reason.
    :return: The reversal.
    """
    refuse_assistant(ctx, _("Das Stornieren einer Buchung"))
    with api_change(db):
        reversal = reverse_entry(
            db, ctx.group, entry, body.booked_on, body.reason, ctx.user, body.version
        )
    return entry_out(journal.find_entry(db, account_scope(ctx), reversal.id))


add_event_routes(
    router,
    path="/entries/{accounting_entry_id}",
    kind_key=ENTRY_KIND,
    loader=EntryByPath,
    name="accounting_entry",
    label="an entry of the books",
    group_ids=book_group_ids,
)


# ---- ledger of a money account -------------------------------------------------------------


@router.get("/money-accounts/{money_account_id}/ledger")
def get_money_ledger(
    ctx: ApiGroupAccess,
    db: DbSession,
    paging: Paging,
    money_account_id: uuid.UUID,
    fiscal_year_id: Annotated[
        uuid.UUID | None, Query(description="Without it the year of today, else the newest one")
    ] = None,
) -> MoneyLedgerOut:
    """Reads what was booked on a money account in a fiscal year with the running balance.

    :param ctx: Group context.
    :param db: Database session.
    :param paging: Wanted page.
    :param money_account_id: Id of the money account.
    :param fiscal_year_id: Id of the fiscal year.
    :return: The ledger.
    :raises HTTPException: 404 for an account or a year of another club or without any year.
    """
    account_id = account_scope(ctx)
    try:
        money = find_money_account(db, account_id, money_account_id).money
        year = (
            find_year(db, account_id, fiscal_year_id)
            if fiscal_year_id
            else journal.current_year(list_years(db, account_id))
        )
    except UnknownObjectError as error:
        raise not_found() from error
    if year is None:
        raise not_found()
    found = journal.money_ledger(db, money, year, paging.page, paging.per_page)
    return MoneyLedgerOut(
        money_account_id=money.id,
        money_account_name=money.name,
        fiscal_year_id=year.id,
        fiscal_year_name=year.name,
        starts_on=year.starts_on,
        ends_on=year.ends_on,
        opening_balance=found.opening,
        opening_balance_entered=found.opening_entered,
        closing_balance=found.closing,
        **paging.of(
            found.lines,
            found.total,
            lambda row: LedgerEntryOut(
                entry=entry_out(row.entry), amount=row.amount, balance=row.balance
            ),
        ),
        drafts=found.drafts,
    )
