# SPDX-License-Identifier: AGPL-3.0-or-later
"""API of the offline sync of the books below ``/api/v1/g/{slug}/accounting`` (#706).

- ``GET …/accounting/sync`` gives the app of the treasurer the books: fiscal years with opening
  balances and budget (#1064), groups of ledger accounts, ledger accounts, money accounts, cost
  centers, receipts, entries, proposals and expense claims. Needs ``buchhaltung.lesen``. The files
  of the receipts come from their own routes.
- ``GET …/accounting/my-expenses/sync`` gives a member the own expense claims and nothing of
  anybody else. Needs ``buchhaltung.auslagen``, so it is a personal router.

Objects come as they are stored and name each other by id; sums and states the app works out
itself, so nothing goes stale between two syncs. No bank data travels: neither an IBAN nor its last
digits nor the account holder. Changes are sent online through the usual routes (approve a claim,
book a proposal), nothing is locked from an app. How to sync is described in
``docs/api/ablaeufe.md``, how the cursor works in ``sync.py``.
"""

import uuid
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from pathlib import PurePath
from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from tutti.access import ApiGroupAccess, GroupContext
from tutti.api.models import OptionalText, ResponseModel
from tutti.api.sync import DeletedOut, Since, SyncPageOut, cursor_expired
from tutti.change_sync import DEFAULT_LIMIT, MAX_LIMIT, ChangePage, CursorExpiredError
from tutti.db import DbSession
from tutti.models import (
    AccountingDocument,
    AccountingDocumentKind,
    AccountingEntry,
    AccountingExpenseClaim,
    AccountingFiscalYear,
    AccountingProposal,
    CostCenterKind,
    EntryDirection,
    EntryStatus,
    ExpenseStatus,
    LedgerKind,
    MoneyAccountKind,
    ProposalStatus,
    Sphere,
    TaxKey,
)
from tutti.modules.buchhaltung import expenses
from tutti.modules.buchhaltung.access import books_scope
from tutti.modules.buchhaltung.documents import waiting_ids
from tutti.modules.buchhaltung.events import (
    COST_CENTER,
    DOCUMENT,
    ENTRY,
    EXPENSE,
    FISCAL_YEAR,
    LEDGER_ACCOUNT,
    LEDGER_GROUP,
    MONEY_ACCOUNT,
    PROPOSAL,
    SYNC_KINDS,
)
from tutti.modules.buchhaltung.own_expenses_api import OwnAccess
from tutti.modules.buchhaltung.setup_api import FiscalYearOut, year_out
from tutti.modules.buchhaltung.sync import Scope, changes_since, purge_deleted
from tutti.sync_view import view_of

router = APIRouter(prefix="/api/v1/g/{slug}/accounting/sync", tags=["accounting"])
# Open without the right to read the books
own_router = APIRouter(prefix="/api/v1/g/{slug}/accounting/my-expenses/sync", tags=["accounting"])

Limit = Annotated[int, Query(ge=1, le=MAX_LIMIT)]


class _Stored(ResponseModel):
    """An object as it is stored, read from the attributes of its row."""

    model_config = ConfigDict(from_attributes=True)


class SyncOpeningBalanceOut(_Stored):
    """What a money account held at the start of the fiscal year."""

    money_account_id: uuid.UUID
    amount: Decimal = Field(description="May be negative")


class SyncBudgetLineOut(_Stored):
    """A planned amount for the whole fiscal year, for one ledger account or one group of them."""

    id: uuid.UUID
    ledger_account_id: uuid.UUID | None = Field(description="`null` for a plan of a group")
    ledger_group_id: uuid.UUID | None = Field(description="`null` for a plan of one account")
    cost_center_id: uuid.UUID | None = Field(description="`null` for entries without one")
    amount: Decimal
    note: OptionalText


class SyncFiscalYearOut(FiscalYearOut):
    """A fiscal year with what the app needs for the balances and the rest of the budget."""

    opening_balances: list[SyncOpeningBalanceOut] = Field(
        description="All of the year, an account without one is missing"
    )
    budget_lines: list[SyncBudgetLineOut] = Field(description="All plans of the year")


class SyncLedgerGroupOut(_Stored):
    """A group of ledger accounts, for the budget and the report to the assembly."""

    id: uuid.UUID
    name: str
    direction: EntryDirection = Field(description="`in` for income, `out` for expenses")
    position: int = Field(description="Place among the groups of its direction, from 1")


class SyncLedgerAccountOut(_Stored):
    """A ledger account."""

    id: uuid.UUID
    number: str
    name: str
    kind: LedgerKind
    sphere: Sphere | None = Field(description="Usual tax area")
    default_tax_key: TaxKey | None = Field(description="Usual tax key")
    ledger_group_id: uuid.UUID | None
    archived: bool


class SyncMoneyAccountOut(_Stored):
    """A money account, without anything of its IBAN."""

    id: uuid.UUID
    name: str
    kind: MoneyAccountKind
    ledger_account_id: uuid.UUID
    archived: bool


class SyncCostCenterOut(_Stored):
    """A cost center: a group, a project or something of its own."""

    id: uuid.UUID
    name: str
    code: str
    kind: CostCenterKind
    group_id: uuid.UUID | None = Field(description="`null` for other kinds or once it is deleted")
    project_id: uuid.UUID | None = Field(
        validation_alias="planning_project_id",
        description="`null` for other kinds or once it is deleted",
    )
    archived: bool


class SyncDocumentOut(_Stored):
    """What is known about a receipt; its file is `GET /accounting/documents/{id}/file`."""

    id: uuid.UUID
    filename: str = Field(description="`Kontoauszug` with its ending for a bank statement")
    content_type: str
    size_bytes: int = Field(validation_alias="size")
    sha256: str = Field(description="To tell whether the app holds the file already")
    kind: AccountingDocumentKind
    document_date: date | None
    amount: Decimal | None
    issuer: OptionalText
    waiting: bool = Field(
        default=False,
        description="Whether it still waits for an entry, as `unlinked` of "
        "`GET /accounting/documents` lists it: no entry, proposal, imported statement or donation "
        "names it",
    )
    created_at: datetime
    updated_at: datetime


class SyncEntryLineOut(_Stored):
    """A line of an entry."""

    id: uuid.UUID
    ledger_account_id: uuid.UUID
    cost_center_id: uuid.UUID | None
    sphere: Sphere | None
    tax_key: TaxKey
    tax_rate: Decimal = Field(description="Percent, as it was on the day of the service")
    amount: Decimal = Field(description="Gross, negative for a fee that was kept back")
    net_amount: Decimal
    tax_amount: Decimal = Field(description="With `reverse_charge` on top of the amount")
    text: OptionalText


class SyncEntryOut(_Stored):
    """An entry with its lines, as the app keeps it offline.

    Whether it was reversed follows from the entry that names it in `reversal_of_id`.
    """

    id: uuid.UUID
    number: OptionalText = Field(
        validation_alias="display_number", description="`2027-0042`, `null` for a draft"
    )
    status: EntryStatus
    fiscal_year_id: uuid.UUID | None = Field(description="`null` for a draft")
    booked_on: date = Field(description="Day of the payment, decides the fiscal year")
    document_date: date | None
    service_date: date | None = Field(description="Only when it differs from the document date")
    document_number: OptionalText
    external_reference: OptionalText = Field(description="Invoice number of the issuer")
    counterparty: OptionalText
    text: OptionalText
    direction: EntryDirection
    amount: Decimal = Field(description="Positive, only a reversal is negative")
    money_account_id: uuid.UUID
    transfer_money_account_id: uuid.UUID | None = Field(description="Target of a transfer")
    no_document_reason: OptionalText
    lines: list[SyncEntryLineOut] = Field(description="Empty for a transfer")
    document_ids: Annotated[
        list[uuid.UUID], BeforeValidator(lambda rows: [row.id for row in rows])
    ] = Field(validation_alias="documents", description="Its receipts")
    reversal_of_id: uuid.UUID | None = Field(description="Entry this one takes back")
    booked_at: datetime | None
    locked_at: datetime | None = Field(description="From then on nothing can be changed")
    version: int = Field(description="Send it with the next change")
    created_at: datetime
    updated_at: datetime


class SyncProposalLineOut(_Stored):
    """What a line of the entry starts with; everything but the amount may be missing."""

    ledger_account_id: uuid.UUID | None
    cost_center_id: uuid.UUID | None
    sphere: Sphere | None
    tax_key: TaxKey | None
    amount: Decimal
    text: OptionalText


class SyncProposalOut(_Stored):
    """A proposal for an entry, as the app keeps it offline."""

    id: uuid.UUID
    version: int = Field(validation_alias="change_seq", description="Send it with the decision")
    status: ProposalStatus
    source_kind: str = Field(description="Kind of the object, `<module>.<object>`")
    source_id: uuid.UUID
    group_id: uuid.UUID | None = Field(description="Group of the club that spent the money")
    direction: EntryDirection
    amount: Decimal
    occurred_on: date | None = Field(description="Day of the purchase, not of the payment")
    text: OptionalText
    counterparty: OptionalText
    external_reference: OptionalText = Field(description="Invoice number")
    money_account_id: uuid.UUID | None
    document_id: uuid.UUID | None = Field(description="Receipt of the source")
    entry_id: uuid.UUID | None = Field(
        description="Entry made from it. While it is open, the reversed entry it was in"
    )
    lines: list[SyncProposalLineOut]
    reason: OptionalText = Field(description="Why it was rejected")
    decided_at: datetime | None
    created_at: datetime
    updated_at: datetime


class SyncExpenseBaseOut(_Stored):
    """An expense claim without bank data, which only the online routes answer."""

    id: uuid.UUID
    client_id: uuid.UUID | None = Field(description="Id the app chose when it captured the claim")
    number: str = Field(validation_alias="label", description="For example `AL-00017`")
    version: int = Field(validation_alias="change_seq", description="Send it with a change")
    status: ExpenseStatus
    amount: Decimal
    spent_on: date = Field(description="Day on the receipt")
    purpose: OptionalText
    cost_center_id: uuid.UUID | None = Field(description="Group or project it was for")
    donate: bool = Field(description="The member does without the money and donates it")
    filename: str
    content_type: str
    size_bytes: int = Field(validation_alias="size")
    question: OptionalText = Field(description="Last question of the treasurer")
    answer: OptionalText = Field(
        description="Answer of the member to it, `null` while it is missing"
    )
    reason: OptionalText = Field(description="Why it was rejected")
    approved_at: datetime | None
    done_at: datetime | None = Field(description="When it was reimbursed, rejected or donated")
    created_at: datetime
    updated_at: datetime


class SyncExpenseOut(SyncExpenseBaseOut):
    """An expense claim for the treasurer."""

    member_name: str
    ledger_account_id: uuid.UUID | None = Field(description="What it is booked on, once approved")
    second_approved_at: datetime | None
    payment_id: uuid.UUID | None = Field(description="Payment file it is or was in")


class SyncMyExpenseOut(SyncExpenseBaseOut):
    """An expense claim of the member."""

    cost_center_name: OptionalText = Field(
        "", description="As of the last change; `null` for a project the member may not see"
    )


class AccountingSyncOut(SyncPageOut):
    """One page of changes of the books since a cursor."""

    fiscal_years: list[SyncFiscalYearOut]
    ledger_groups: list[SyncLedgerGroupOut]
    ledger_accounts: list[SyncLedgerAccountOut]
    money_accounts: list[SyncMoneyAccountOut]
    cost_centers: list[SyncCostCenterOut]
    documents: list[SyncDocumentOut]
    entries: list[SyncEntryOut]
    proposals: list[SyncProposalOut]
    expenses: list[SyncExpenseOut]


class MyExpensesSyncOut(SyncPageOut):
    """One page of changes of the own expense claims since a cursor."""

    expenses: list[SyncMyExpenseOut]
    deleted: list[DeletedOut] = Field(
        description="Claims of the member deleted since the cursor, `kind` is always `expense`"
    )


def _year_out(row: AccountingFiscalYear) -> SyncFiscalYearOut:
    """Converts a fiscal year.

    :param row: The year.
    :return: What the other routes say about it, with its opening balances and its budget.
    """
    return SyncFiscalYearOut(
        **dict(year_out(row)),
        opening_balances=[SyncOpeningBalanceOut.model_validate(b) for b in row.opening_balances],
        budget_lines=[SyncBudgetLineOut.model_validate(line) for line in row.budget_lines],
    )


def _document_out(row: AccountingDocument, waiting: bool) -> SyncDocumentOut:
    """Converts a receipt.

    Banks name the file of a statement after the account number, so it gets a neutral name.

    :param row: The receipt.
    :param waiting: Whether it waits for an entry.
    :return: What the app keeps of it.
    """
    out = SyncDocumentOut.model_validate(row)
    out.waiting = waiting
    if row.kind == AccountingDocumentKind.BANK_STATEMENT:
        out.filename = f"Kontoauszug{PurePath(row.filename).suffix}"
    return out


# What is read along with the rows of a kind, so a page takes a fixed number of queries
LOADED: dict[str, tuple] = {
    FISCAL_YEAR: (
        selectinload(AccountingFiscalYear.opening_balances),
        selectinload(AccountingFiscalYear.budget_lines),
    ),
    ENTRY: (
        selectinload(AccountingEntry.lines),
        selectinload(AccountingEntry.documents).load_only(AccountingDocument.created_at),
        joinedload(AccountingEntry.fiscal_year).load_only(AccountingFiscalYear.name),
    ),
    PROPOSAL: (selectinload(AccountingProposal.lines),),
    EXPENSE: (joinedload(AccountingExpenseClaim.cost_center),),
}


# List of the answer and converter by kind, receipts have ``_documents_out``
OUT: dict[str, tuple[str, Callable[[Any], BaseModel]]] = {
    FISCAL_YEAR: ("fiscal_years", _year_out),
    LEDGER_GROUP: ("ledger_groups", SyncLedgerGroupOut.model_validate),
    LEDGER_ACCOUNT: ("ledger_accounts", SyncLedgerAccountOut.model_validate),
    MONEY_ACCOUNT: ("money_accounts", SyncMoneyAccountOut.model_validate),
    COST_CENTER: ("cost_centers", SyncCostCenterOut.model_validate),
    ENTRY: ("entries", SyncEntryOut.model_validate),
    PROPOSAL: ("proposals", SyncProposalOut.model_validate),
    EXPENSE: ("expenses", SyncExpenseOut.model_validate),
}


def _page(
    db: Session, ctx: GroupContext, scope: Scope, since: str | None, limit: int
) -> ChangePage:
    """Reads a page of changes.

    :param db: Database session of the request.
    :param ctx: Group context.
    :param scope: What the sync delivers.
    :param since: Cursor of the previous answer.
    :param limit: Entries per page.
    :return: The page.
    :raises HTTPException: 410 with code ``cursor_expired`` when the app has to sync in full.
    """
    purge_deleted(db, scope.books_id)
    db.commit()
    try:
        return changes_since(db, scope, view_of(db, ctx), since, limit)
    except CursorExpiredError as error:
        raise cursor_expired() from error


def _load(db: Session, scope: Scope, page: ChangePage, kind: str) -> list[Any]:
    """Loads the objects of a kind a page lists, in its order.

    One that is gone meanwhile (deleted between listing and loading) is gone for the app as well.

    :param db: Database session.
    :param scope: What the sync delivers.
    :param page: The page; what is gone is added to ``deleted``.
    :param kind: One of ``SYNC_KINDS``.
    :return: The rows.
    """
    ids = page.changed.get(kind)
    if not ids:
        return []
    table = SYNC_KINDS[kind]
    query = scope.rows(select(table).where(table.id.in_(ids)), table)
    found = {row.id: row for row in db.scalars(query.options(*LOADED.get(kind, ())))}
    page.deleted += [(kind, object_id) for object_id in ids if object_id not in found]
    return [found[object_id] for object_id in ids if object_id in found]


def _documents_out(db: Session, rows: list[AccountingDocument]) -> list[SyncDocumentOut]:
    """Converts the receipts of a page with one query for all of them.

    :param db: Database session.
    :param rows: The receipts.
    :return: What the app keeps of them, in the same order.
    """
    waiting = waiting_ids(db, [row.id for row in rows])
    return [_document_out(row, row.id in waiting) for row in rows]


@router.get("")
def list_accounting_changes(
    ctx: ApiGroupAccess, db: DbSession, since: Since = None, limit: Limit = DEFAULT_LIMIT
) -> AccountingSyncOut:
    """Lists objects of the books changed, new or gone since the cursor, oldest change first.

    :param ctx: Group context with ``buchhaltung.lesen``.
    :param db: Database session of the request.
    :param since: Cursor from the previous answer; left out starts a full sync.
    :param limit: Entries per page (objects of all kinds and deletions together).
    :return: The page with the cursor for the next call.
    :raises HTTPException: 410 with code ``cursor_expired`` when the cursor is too old, damaged or
        from before a change of rights.
    """
    scope = Scope(books_scope(ctx))
    page = _page(db, ctx, scope, since, limit)
    lists: dict[str, Any] = {
        name: [convert(row) for row in _load(db, scope, page, kind)]
        for kind, (name, convert) in OUT.items()
    }
    lists["documents"] = _documents_out(db, _load(db, scope, page, DOCUMENT))
    return AccountingSyncOut(
        cursor=page.cursor.encode(),
        has_more=page.has_more,
        full=page.full,
        deleted=[DeletedOut(kind=kind, id=each) for kind, each in page.deleted],
        **lists,
    )


@own_router.get("")
def list_my_expense_changes(
    ctx: OwnAccess, db: DbSession, since: Since = None, limit: Limit = DEFAULT_LIMIT
) -> MyExpensesSyncOut:
    """Lists the expense claims of the member changed, new or gone since the cursor.

    :param ctx: Group context of a member with ``buchhaltung.auslagen``.
    :param db: Database session of the request.
    :param since: Cursor from the previous answer; left out starts a full sync.
    :param limit: Entries per page.
    :return: The page with the cursor for the next call.
    :raises HTTPException: 410 with code ``cursor_expired`` as in ``GET /accounting/sync``.
    """
    scope = Scope(books_scope(ctx), ctx.user.id)
    page = _page(db, ctx, scope, since, limit)
    claims = _load(db, scope, page, EXPENSE)
    hidden = expenses.hidden_centers(db, ctx.user, claims)
    found = []
    for claim in claims:
        out = SyncMyExpenseOut.model_validate(claim)
        if claim.cost_center is not None and claim.cost_center_id not in hidden:
            out.cost_center_name = claim.cost_center.name
        found.append(out)
    return MyExpensesSyncOut(
        cursor=page.cursor.encode(),
        has_more=page.has_more,
        full=page.full,
        expenses=found,
        deleted=[DeletedOut(kind=kind, id=each) for kind, each in page.deleted],
    )
