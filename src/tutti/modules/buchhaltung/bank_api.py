# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the bank statements below ``/api/v1/g/{slug}/accounting`` (#696).

Figures per money account, imported files, transactions with what may belong to them, and the
rules that fill in an entry. Reading needs ``buchhaltung.lesen`` (checked by the registry), every
change ``buchhaltung.buchen``: importing and assigning is daily work, also the rules and the
columns of a CSV file come up in the middle of it. An entry is made from a transaction with
``POST /accounting/entries`` and ``bank_transaction_ids``.

No field holds an IBAN in full, only its hint; the file of a statement is a receipt and has them. A
rule for the IBAN of a transaction is made with ``transaction_id``.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile, status
from pydantic import Field, model_validator

from tutti.access import ApiGroupAccess
from tutti.api.models import (
    BlankText,
    Omittable,
    OptionalText,
    RequestModel,
    ResponseModel,
    iban_changes,
)
from tutti.api.paging import PageOut, Paging
from tutti.db import DbSession
from tutti.groups.routes import not_found
from tutti.models import (
    AccountingBankRule,
    AccountingBankTransaction,
    AccountingEntry,
    AccountingProposal,
    BankFileFormat,
    BankTransactionStatus,
    EntryDirection,
    EntryStatus,
)
from tutti.modules.buchhaltung import bank_imports, bank_matching, bank_rules
from tutti.modules.buchhaltung.access import ApiAccountingWriteAccess, account_scope
from tutti.modules.buchhaltung.answers import api_change
from tutti.modules.buchhaltung.bank_csv import MAX_NAME, CsvMapping
from tutti.modules.buchhaltung.bank_files import MAX_FILE_BYTES
from tutti.modules.buchhaltung.errors import UnknownObjectError
from tutti.modules.buchhaltung.money_accounts import find_money_account
from tutti.quotas.guard import api_error
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce

router = APIRouter(prefix="/api/v1/g/{slug}/accounting", tags=["accounting"])


# ---- models --------------------------------------------------------------------------------


class SuggestionLevel(StrEnum):
    """How sure a suggestion is."""

    SURE = "sure"
    LIKELY = "likely"
    POSSIBLE = "possible"


class BankEntryOut(ResponseModel):
    """An entry in short, as it stands beside a transaction."""

    id: uuid.UUID
    number: OptionalText = Field(description="`null` for a draft")
    status: EntryStatus
    booked_on: date
    amount: Decimal = Field(
        description="Effect on the money account of the transaction, negative for money out"
    )
    counterparty: OptionalText
    text: OptionalText


class BankProposalOut(ResponseModel):
    """A proposal of another module in short."""

    id: uuid.UUID = Field(description="Send it as `proposal_id` with the new entry")
    source_kind: str = Field(description="Kind of the object it comes from, `<module>.<object>`")
    direction: EntryDirection
    amount: Decimal
    occurred_on: date | None
    counterparty: OptionalText
    text: OptionalText


class BankSuggestionOut(ResponseModel):
    """What may belong to a transaction: an entry or a proposal, never both."""

    level: SuggestionLevel
    score: int = Field(description="0 to 99, the amount always fits")
    entry: BankEntryOut | None
    proposal: BankProposalOut | None


class BankTransactionBriefOut(ResponseModel):
    """A transaction in short."""

    id: uuid.UUID
    booked_on: date
    amount: Decimal = Field(description="Negative for money out")
    counterparty: OptionalText
    purpose: OptionalText


class BankTransactionOut(BankTransactionBriefOut):
    """A transaction of a money account as the bank reported it; it never changes."""

    money_account_id: uuid.UUID
    money_account_name: str
    import_id: uuid.UUID = Field(description="File it came with first")
    value_date: date | None
    fee: Decimal | None = Field(
        description="Fee that is part of the amount, negative when it was kept back (PayPal)"
    )
    iban_hint: OptionalText = Field(description="Country and last four digits of the other side")
    booking_text: OptionalText = Field(
        description="Kind of the transaction in the words of the bank"
    )
    reference: OptionalText = Field(description="Reference of the bank")
    status: BankTransactionStatus
    entries: list[BankEntryOut] = Field(description="Entries it is assigned to")
    suggestions: list[BankSuggestionOut] = Field(
        description="At most five, the best first; empty once it is assigned"
    )


class BankTransactionsOut(PageOut[BankTransactionOut]):
    """One page of the transactions, the newest first."""


class BankRuleOut(ResponseModel):
    """A rule that fills in the entry of a transaction."""

    id: uuid.UUID
    direction: EntryDirection = Field(description="`in` or `out`")
    iban_hint: OptionalText = Field(description="IBAN it looks for, country and last four digits")
    counterparty: OptionalText = Field(description="Name behind the IBAN, only shown")
    search_text: OptionalText = Field(
        description="Text in name, purpose or kind of the transaction"
    )
    ledger_account_id: uuid.UUID
    ledger_account_number: str
    ledger_account_name: str
    cost_center_id: uuid.UUID | None
    cost_center_name: OptionalText = Field(description="`null` without a cost center")
    created_at: datetime
    updated_at: datetime


class BankTransactionDetailOut(BankTransactionOut):
    """A transaction with what is needed to assign it."""

    assigned_with: list[BankTransactionBriefOut] = Field(
        description="Other transactions of the same assignment"
    )
    rule: BankRuleOut | None = Field(
        description="Rule that fits, for ledger account and cost center of a new entry"
    )


class BankCandidatesOut(ResponseModel):
    """What can be assigned to a transaction by hand."""

    entries: list[BankEntryOut] = Field(
        description="Entries on the money account without a transaction, the nearest day first"
    )
    transactions: list[BankTransactionBriefOut] = Field(
        description="Further open transactions of the money account"
    )


class BankMatchIn(RequestModel):
    """What belongs to a transaction."""

    entry_ids: list[uuid.UUID] = Field(
        min_length=1,
        max_length=bank_matching.MAX_ASSIGNED,
        description="Both sides have to add up to the same amount",
    )
    transaction_ids: list[uuid.UUID] = Field(
        default_factory=list,
        max_length=bank_matching.MAX_ASSIGNED,
        description="Further transactions that pay the same entries, e.g. instalments",
    )


# Fields of ``BankMatchIn`` by the names of the service, which are those of the form; the amount is
# the sum of the chosen entries
MATCH_NAMES = {
    "entry_id": "entry_ids",
    "transaction_id": "transaction_ids",
    "amount": "entry_ids",
}


class BankImportOut(ResponseModel):
    """An imported file."""

    id: uuid.UUID
    money_account_id: uuid.UUID
    money_account_name: str
    document_id: uuid.UUID = Field(description="The file as a receipt")
    filename: str
    file_format: BankFileFormat
    starts_on: date
    ends_on: date
    opening_balance: Decimal | None = Field(description="`null` when the file names none")
    closing_balance: Decimal | None = Field(description="`null` when the file names none")
    balance_gap: Decimal | None = Field(
        description="What the transactions of the file do not explain between its balances; "
        "anything but 0 means that it is not complete"
    )
    transaction_count: int = Field(description="Transactions in the file")
    duplicate_count: int = Field(description="How many of them were there already")
    ignored_count: int = Field(
        description="Rows left out: reserved, in another currency or without money"
    )
    open_count: int = Field(description="New transactions without an entry so far")
    assigned_count: int = Field(description="With any, the import cannot be deleted")
    expense_count: int = Field(
        description="Expense claims of members its debits have reimbursed, each with a draft"
    )
    created_at: datetime


class BankImportsOut(PageOut[BankImportOut]):
    """One page of the imports, the newest first."""


class BankMoneyOut(ResponseModel):
    """How a money account stands against the statements of the bank."""

    money_account_id: uuid.UUID
    name: str
    last_import_on: date | None = Field(description="Last day of the newest file")
    open_count: int = Field(description="Transactions without an entry")
    open_sum: Decimal
    balance: Decimal | None = Field(description="Balance of the newest file that names one")
    balance_on: date | None = Field(description="Day of that balance")
    booked_balance: Decimal | None = Field(description="Balance of the books on that day")
    difference: Decimal | None = Field(description="What the bank has more than the books")
    open_until: Decimal = Field(description="Open transactions up to that day")
    assigned_rest: Decimal = Field(
        description="What assigned transactions up to that day have more than their entries: these "
        "are drafts or booked on a later day"
    )
    unmatched_count: int = Field(description="Booked entries up to that day without a transaction")
    unmatched_sum: Decimal
    unexplained: Decimal | None = Field(
        description="Rest of the difference, e.g. a wrong opening balance or a missing file"
    )


class SkipRow(RequestModel):
    """Rows of a CSV file to leave out."""

    column: str = Field(min_length=1, max_length=MAX_NAME)
    text: str = Field(min_length=1, max_length=MAX_NAME, description="What its cell contains")


Column = Annotated[str, Field(max_length=MAX_NAME)]


class CsvMappingIn(RequestModel):
    """Which column of a CSV file means what; each value is the name of a column."""

    booked_on: Annotated[str, Field(min_length=1, max_length=MAX_NAME)]
    amount: Column = Field("", description="With its sign; or else the next two")
    amount_in: Column = Field("", description="Money in")
    amount_out: Column = Field("", description="Money out, with or without a minus")
    value_date: Column = ""
    counterparty: Column = ""
    iban: Column = Field("", description="IBAN of the other side")
    purpose: list[Column] = Field(default_factory=list, max_length=3)
    booking_text: Column = ""
    reference: Column = Field("", description="Unique per transaction, finds it again")
    fee: Column = Field("", description="Fee that is part of the amount")
    balance: Column = Field("", description="Balance after the transaction")
    currency: Column = Field("", description="Rows in another one than euros are left out")
    own_iban: Column = Field("", description="Own IBAN, refuses the file of another account")
    skip: list[SkipRow] = Field(default_factory=list, max_length=5)


class CsvMappingOut(ResponseModel):
    """The columns a money account remembers; `null` for one the file does not have."""

    booked_on: str
    amount: OptionalText = Field(description="With its sign; or else the next two")
    amount_in: OptionalText = Field(description="Money in")
    amount_out: OptionalText = Field(description="Money out, with or without a minus")
    value_date: OptionalText
    counterparty: OptionalText
    iban: OptionalText = Field(description="IBAN of the other side")
    purpose: list[str]
    booking_text: OptionalText
    reference: OptionalText = Field(description="Unique per transaction, finds it again")
    fee: OptionalText = Field(description="Fee that is part of the amount")
    balance: OptionalText = Field(description="Balance after the transaction")
    currency: OptionalText = Field(description="Rows in another one than euros are left out")
    own_iban: OptionalText = Field(description="Own IBAN, refuses the file of another account")
    skip: list[SkipRow]


class BankRuleIn(RequestModel):
    """A new rule; the same condition again changes the rule that has it."""

    transaction_id: uuid.UUID | None = Field(
        None,
        description="Transaction to take direction and name from, and without a `search_text` "
        "its IBAN",
    )
    direction: EntryDirection | None = Field(None, description="Without a `transaction_id`")
    iban: str = Field("", max_length=60, description="Stored encrypted")
    counterparty: str = Field("", max_length=200)
    search_text: str = Field("", max_length=bank_rules.TEXT_LENGTH)
    ledger_account_id: uuid.UUID
    cost_center_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _has_direction(self) -> "BankRuleIn":
        """Checks that the rule knows its direction and has one source for the IBAN.

        :return: The rule.
        :raises ValueError: Without transaction and direction, or with both transaction and IBAN.
        """
        if self.transaction_id is None and self.direction is None:
            raise ValueError("direction or transaction_id is required")
        if self.transaction_id is not None and self.iban.strip():
            raise ValueError("iban is taken from the transaction, send only one of the two")
        return self


class BankRulePatch(RequestModel):
    """Changes of a rule; fields left out stay."""

    direction: Omittable[EntryDirection] = None
    iban: str | None = Field(None, max_length=60, description="`null` removes it")
    counterparty: BlankText = Field(None, max_length=200)
    search_text: BlankText = Field(None, max_length=bank_rules.TEXT_LENGTH)
    ledger_account_id: Omittable[uuid.UUID] = None
    cost_center_id: uuid.UUID | None = Field(None, description="`null` removes it")


# ---- helpers -------------------------------------------------------------------------------


def get_transaction(
    bank_transaction_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession
) -> AccountingBankTransaction:
    """Loads the transaction of the path from the books of the club.

    :param bank_transaction_id: Id from the path.
    :param ctx: Group context; the registry has checked module and read permission.
    :param db: Database session.
    :return: The transaction with its entries.
    :raises HTTPException: 404 for one of another club.
    """
    try:
        return bank_matching.find_transaction(db, account_scope(ctx), bank_transaction_id)
    except UnknownObjectError as error:
        raise not_found() from error


def get_import(
    bank_import_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession
) -> bank_imports.ImportRow:
    """Loads the import of the path from the books of the club.

    :param bank_import_id: Id from the path.
    :param ctx: Group context; the registry has checked module and read permission.
    :param db: Database session.
    :return: The import.
    :raises HTTPException: 404 for one of another club.
    """
    try:
        return bank_imports.find_import(db, account_scope(ctx), bank_import_id)
    except UnknownObjectError as error:
        raise not_found() from error


TransactionByPath = Annotated[AccountingBankTransaction, Depends(get_transaction)]
ImportByPath = Annotated[bank_imports.ImportRow, Depends(get_import)]


def _entry_out(entry: AccountingEntry, money_account_id: uuid.UUID) -> BankEntryOut:
    """Builds an entry beside a transaction.

    :param entry: The entry with its fiscal year.
    :param money_account_id: Money account of the transaction.
    :return: The answer.
    """
    return BankEntryOut(
        id=entry.id,
        number=entry.display_number,
        status=entry.status,
        booked_on=entry.booked_on,
        amount=bank_matching.effect(entry, money_account_id),
        counterparty=entry.counterparty,
        text=entry.text,
    )


def _proposal_out(proposal: AccountingProposal) -> BankProposalOut:
    """Builds a proposal beside a transaction.

    :param proposal: The proposal.
    :return: The answer.
    """
    return BankProposalOut(
        **{name: getattr(proposal, name) for name in BankProposalOut.model_fields}
    )


def _brief(row: AccountingBankTransaction) -> BankTransactionBriefOut:
    """Builds a transaction in short.

    :param row: The transaction.
    :return: The answer.
    """
    return BankTransactionBriefOut(
        **{name: getattr(row, name) for name in BankTransactionBriefOut.model_fields}
    )


def transaction_out(
    row: AccountingBankTransaction, found: list[bank_matching.Suggestion]
) -> BankTransactionOut:
    """Builds a transaction for an answer.

    :param row: The transaction with money account and entries.
    :param found: Its suggestions.
    :return: The answer.
    """
    built = {"money_account_name", "entries", "suggestions"}
    return BankTransactionOut(
        **{name: getattr(row, name) for name in BankTransactionOut.model_fields.keys() - built},
        money_account_name=row.money_account.name,
        entries=[_entry_out(entry, row.money_account_id) for entry in row.entries],
        suggestions=[
            BankSuggestionOut(
                level=SuggestionLevel(each.level),
                score=each.score,
                entry=_entry_out(each.entry, row.money_account_id) if each.entry else None,
                proposal=_proposal_out(each.proposal) if each.proposal else None,
            )
            for each in found
        ],
    )


def rule_out(rule: AccountingBankRule) -> BankRuleOut:
    """Builds a rule for an answer.

    :param rule: The rule with ledger account and cost center.
    :return: The answer.
    """
    built = {"ledger_account_number", "ledger_account_name", "cost_center_name"}
    return BankRuleOut(
        **{name: getattr(rule, name) for name in BankRuleOut.model_fields.keys() - built},
        ledger_account_number=rule.ledger_account.number,
        ledger_account_name=rule.ledger_account.name,
        cost_center_name=rule.cost_center.name if rule.cost_center else "",
    )


def _detail(
    request: Request, db: DbSession, account_id: uuid.UUID, transaction_id: uuid.UUID
) -> BankTransactionDetailOut:
    """Builds a transaction with everything that helps to assign it.

    :param request: Current request, for the key of the bank data.
    :param db: Database session.
    :param account_id: The account.
    :param transaction_id: The transaction.
    :return: The answer.
    """
    row = bank_matching.find_transaction(db, account_id, transaction_id)
    is_open = row.status == BankTransactionStatus.OPEN
    rule = bank_rules.rule_for(db, request.app.state.settings, row) if is_open else None
    found = bank_matching.suggest(db, account_id, [row]).get(row.id, [])
    return BankTransactionDetailOut(
        **transaction_out(row, found).model_dump(),
        assigned_with=[_brief(each) for each in bank_matching.assigned_with(db, row)],
        rule=rule_out(rule) if rule else None,
    )


def import_out(row: bank_imports.ImportRow) -> BankImportOut:
    """Builds an import for an answer.

    :param row: The import with its counts.
    :return: The answer.
    """
    bank_import = row.bank_import
    counted = ("open_count", "assigned_count", "expense_count")
    built = {"money_account_name", "filename", "balance_gap", *counted}
    return BankImportOut(
        **{name: getattr(bank_import, name) for name in BankImportOut.model_fields.keys() - built},
        money_account_name=bank_import.money_account.name,
        filename=bank_import.document.filename,
        balance_gap=row.gap,
        **{name: getattr(row, name) for name in counted},
    )


# ---- figures, transactions -----------------------------------------------------------------


@router.get("/bank")
def get_bank_overview(ctx: ApiGroupAccess, db: DbSession) -> list[BankMoneyOut]:
    """Compares every money account with its statements: open transactions, balance, difference.

    :param ctx: Group context.
    :param db: Database session.
    :return: Money accounts without cash boxes, by name.
    """
    return [
        BankMoneyOut(
            money_account_id=each.money.id,
            name=each.money.name,
            last_import_on=each.last_import.ends_on if each.last_import else None,
            booked_balance=each.booked,
            **{
                name: getattr(each, name)
                for name in (
                    "open_count",
                    "open_sum",
                    "balance",
                    "balance_on",
                    "difference",
                    "open_until",
                    "assigned_rest",
                    "unmatched_count",
                    "unmatched_sum",
                    "unexplained",
                )
            },
        )
        for each in bank_matching.money_checks(db, account_scope(ctx))
    ]


@router.get("/bank-transactions")
def list_transactions_api(
    ctx: ApiGroupAccess,
    db: DbSession,
    paging: Paging,
    q: Annotated[
        str, Query(max_length=100, description="Name, purpose, reference or an amount")
    ] = "",
    money_account_id: uuid.UUID | None = None,
    transaction_status: Annotated[BankTransactionStatus | None, Query(alias="status")] = None,
    starts_on: date | None = None,
    ends_on: date | None = None,
    import_id: Annotated[uuid.UUID | None, Query(description="Only those of this file")] = None,
) -> BankTransactionsOut:
    """Lists the transactions of the bank with suggestions for the open ones, the newest first.

    :param ctx: Group context.
    :param db: Database session.
    :param paging: Wanted page.
    :param q: Search text.
    :param money_account_id: Only of this money account.
    :param transaction_status: Only with this status.
    :param starts_on: First day.
    :param ends_on: Last day.
    :param import_id: Only those that came with this file.
    :return: The page.
    """
    wanted = bank_matching.TransactionFilter(
        text=q,
        money_account_id=money_account_id,
        status=transaction_status,
        starts_on=starts_on,
        ends_on=ends_on,
        import_id=import_id,
    )
    found = bank_matching.list_transactions(
        db, account_scope(ctx), wanted, paging.page, paging.per_page
    )
    suggested = bank_matching.suggest(db, account_scope(ctx), found.rows)
    return BankTransactionsOut(
        **paging.of(
            found.rows, found.total, lambda row: transaction_out(row, suggested.get(row.id, []))
        ),
    )


@router.get("/bank-transactions/{bank_transaction_id}")
def get_transaction_api(
    request: Request, ctx: ApiGroupAccess, db: DbSession, row: TransactionByPath
) -> BankTransactionDetailOut:
    """Reads a transaction with its entries, or with suggestions and the rule that fits.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param row: Transaction of the path.
    :return: The transaction.
    """
    return _detail(request, db, account_scope(ctx), row.id)


@router.get("/bank-transactions/{bank_transaction_id}/candidates")
def get_candidates_api(db: DbSession, row: TransactionByPath) -> BankCandidatesOut:
    """Lists what could be assigned to a transaction by hand, whatever its amount is.

    :param db: Database session.
    :param row: Transaction of the path.
    :return: At most 100 entries and 100 open transactions within 60 days; both empty once it is
        assigned.
    """
    if row.status != BankTransactionStatus.OPEN:
        return BankCandidatesOut(entries=[], transactions=[])
    found = bank_matching.candidates(db, row)
    return BankCandidatesOut(
        entries=[_entry_out(entry, row.money_account_id) for entry in found.entries],
        transactions=[_brief(each) for each in found.transactions],
    )


@router.post("/bank-transactions/{bank_transaction_id}/match")
def match_transaction_api(
    request: Request,
    ctx: ApiAccountingWriteAccess,
    db: DbSession,
    row: TransactionByPath,
    body: BankMatchIn,
) -> BankTransactionDetailOut:
    """Assigns a transaction to entries.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param row: Transaction of the path.
    :param body: The entries, and further transactions they are paid with.
    :return: The transaction with its entries.
    """
    with api_change(db, names=MATCH_NAMES):
        bank_matching.match(
            db, ctx.group, [row.id, *body.transaction_ids], body.entry_ids, ctx.user
        )
    return _detail(request, db, account_scope(ctx), row.id)


@router.delete("/bank-transactions/{bank_transaction_id}/match")
def release_transaction_api(
    request: Request, ctx: ApiAccountingWriteAccess, db: DbSession, row: TransactionByPath
) -> BankTransactionDetailOut:
    """Takes an assignment back as a whole; the entries stay as they are.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param row: Transaction of the path.
    :return: The transaction, open again.
    """
    with api_change(db):
        bank_matching.release(db, ctx.group, row.id)
    return _detail(request, db, account_scope(ctx), row.id)


# ---- files ---------------------------------------------------------------------------------


@router.get("/bank-imports")
def list_imports_api(
    ctx: ApiGroupAccess,
    db: DbSession,
    paging: Paging,
    money_account_id: uuid.UUID | None = None,
) -> BankImportsOut:
    """Lists the imported files, the newest first.

    :param ctx: Group context.
    :param db: Database session.
    :param paging: Wanted page.
    :param money_account_id: Only of this money account.
    :return: The page.
    """
    found = bank_imports.list_imports(
        db, account_scope(ctx), money_account_id, paging.page, paging.per_page
    )
    return BankImportsOut(
        **paging.of(found.rows, found.total, import_out),
    )


@router.post("/bank-imports", status_code=status.HTTP_201_CREATED)
def add_import_api(
    request: Request,
    ctx: ApiAccountingWriteAccess,
    db: DbSession,
    file: Annotated[UploadFile, File(description="CAMT.053 as XML or ZIP, or CSV, at most 10 MB")],
    money_account_id: Annotated[uuid.UUID, Form()],
) -> BankImportOut:
    """Imports a statement; transactions that are there already are left out.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param file: The file.
    :param money_account_id: Money account it belongs to.
    :return: The import.
    :raises HTTPException: 409 with the code ``quota_exceeded`` when the storage is full or
        without it when the file was imported before, 422 when it cannot be read or its columns
        are unknown.
    """
    enforce(request, "upload", str(ctx.user.id))
    content = file.file.read(MAX_FILE_BYTES + 1)
    try:
        with api_change(db):
            row = bank_imports.import_statement(
                db,
                request.app.state.settings,
                ctx.group,
                money_account_id,
                content,
                file.filename,
                ctx.user,
            )
    except QuotaExceededError as error:
        db.rollback()
        raise api_error(error) from error
    return import_out(bank_imports.find_import(db, account_scope(ctx), row.id))


@router.get("/bank-imports/{bank_import_id}")
def get_import_api(row: ImportByPath) -> BankImportOut:
    """Reads an import; its file is at ``/accounting/documents/{document_id}/file``.

    :param row: Import of the path.
    :return: The import.
    """
    return import_out(row)


@router.delete("/bank-imports/{bank_import_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_import_api(
    request: Request, ctx: ApiAccountingWriteAccess, db: DbSession, row: ImportByPath
) -> Response:
    """Deletes an import with its transactions and its file while none of them is assigned.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param row: Import of the path.
    :return: Empty answer.
    """
    with api_change(db):
        bank_imports.delete_import(db, request.app.state.settings, ctx.group, row.bank_import.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---- columns of a CSV file -----------------------------------------------------------------


@router.get("/setup/money-accounts/{money_account_id}/csv-mapping")
def get_csv_mapping_api(
    ctx: ApiGroupAccess, db: DbSession, money_account_id: uuid.UUID
) -> CsvMappingOut | None:
    """Reads which columns a money account expects in a CSV file.

    :param ctx: Group context.
    :param db: Database session.
    :param money_account_id: The money account.
    :return: The columns, ``null`` while only the known layouts are read.
    :raises HTTPException: 404 for an account of another club.
    """
    try:
        money = find_money_account(db, account_scope(ctx), money_account_id).money
    except UnknownObjectError as error:
        raise not_found() from error
    mapping = CsvMapping.from_json(money.csv_mapping)
    return _mapping_out(mapping) if mapping else None


def _mapping_out(mapping: CsvMapping) -> CsvMappingOut:
    """Builds the columns for an answer.

    :param mapping: The mapping.
    :return: The answer.
    """
    names = CsvMappingOut.model_fields.keys() - {"purpose", "skip"}
    return CsvMappingOut(
        **{name: getattr(mapping, name) for name in names},
        purpose=list(mapping.purpose),
        skip=[SkipRow(column=column, text=text) for column, text in mapping.skip],
    )


@router.put("/setup/money-accounts/{money_account_id}/csv-mapping")
def put_csv_mapping_api(
    ctx: ApiAccountingWriteAccess, db: DbSession, money_account_id: uuid.UUID, body: CsvMappingIn
) -> CsvMappingOut:
    """Says what the columns of the CSV files of a money account mean.

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param money_account_id: The money account.
    :param body: The columns.
    :return: The columns.
    """
    mapping = CsvMapping(
        **body.model_dump(exclude={"purpose", "skip"}),
        purpose=tuple(body.purpose),
        skip=tuple((each.column, each.text) for each in body.skip),
    )
    with api_change(db):
        money = bank_imports.set_csv_mapping(db, account_scope(ctx), money_account_id, mapping)
    return _mapping_out(CsvMapping.from_json(money.csv_mapping) or mapping)


@router.delete(
    "/setup/money-accounts/{money_account_id}/csv-mapping", status_code=status.HTTP_204_NO_CONTENT
)
def delete_csv_mapping_api(
    ctx: ApiAccountingWriteAccess, db: DbSession, money_account_id: uuid.UUID
) -> Response:
    """Forgets the columns; the known layouts are read again.

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param money_account_id: The money account.
    :return: Empty answer.
    """
    with api_change(db):
        bank_imports.set_csv_mapping(db, account_scope(ctx), money_account_id, None)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---- rules ---------------------------------------------------------------------------------


def get_rule(bank_rule_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession) -> AccountingBankRule:
    """Loads the rule of the path from the books of the club.

    :param bank_rule_id: Id from the path.
    :param ctx: Group context; the registry has checked module and read permission.
    :param db: Database session.
    :return: The rule.
    :raises HTTPException: 404 for one of another club.
    """
    try:
        return bank_rules.find_rule(db, account_scope(ctx), bank_rule_id)
    except UnknownObjectError as error:
        raise not_found() from error


RuleByPath = Annotated[AccountingBankRule, Depends(get_rule)]


@router.get("/setup/bank-rules")
def list_rules_api(ctx: ApiGroupAccess, db: DbSession) -> list[BankRuleOut]:
    """Lists the rules that fill in the entry of a transaction.

    :param ctx: Group context.
    :param db: Database session.
    :return: Rules by name and text.
    """
    return [rule_out(rule) for rule in bank_rules.list_rules(db, account_scope(ctx))]


@router.post("/setup/bank-rules", status_code=status.HTTP_201_CREATED)
def add_rule_api(
    request: Request, ctx: ApiAccountingWriteAccess, db: DbSession, body: BankRuleIn
) -> BankRuleOut:
    """Adds a rule, from a transaction or by itself; it only fills in, nothing is ever booked.

    :param request: Current request, for the key of the bank data.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param body: The rule.
    :return: The rule.
    """
    settings, account_id = request.app.state.settings, account_scope(ctx)
    # Without an IBAN the transaction needs a text to look for
    with api_change(db, names={"remember": "search_text"}):
        if body.transaction_id is not None:
            rule = bank_rules.remember(
                db,
                settings,
                bank_matching.find_transaction(db, account_id, body.transaction_id),
                body.ledger_account_id,
                body.cost_center_id,
                body.search_text,
            )
        else:
            values = bank_rules.RuleValues(**body.model_dump(exclude={"transaction_id"}))
            rule = bank_rules.save_rule(db, settings, account_id, values)
    return rule_out(bank_rules.find_rule(db, account_id, rule.id))


@router.patch("/setup/bank-rules/{bank_rule_id}")
def patch_rule_api(
    request: Request,
    ctx: ApiAccountingWriteAccess,
    db: DbSession,
    rule: RuleByPath,
    body: BankRulePatch,
) -> BankRuleOut:
    """Changes a rule; entries made with it stay.

    :param request: Current request, for the key of the bank data.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param rule: Rule of the path.
    :param body: The changes.
    :return: The rule.
    """
    changes = iban_changes(body.model_dump(exclude_unset=True))
    with api_change(db):
        bank_rules.change_rule(db, request.app.state.settings, account_scope(ctx), rule.id, changes)
    return rule_out(bank_rules.find_rule(db, account_scope(ctx), rule.id))


@router.delete("/setup/bank-rules/{bank_rule_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_rule_api(ctx: ApiAccountingWriteAccess, db: DbSession, rule: RuleByPath) -> Response:
    """Deletes a rule; entries made with it stay.

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param rule: Rule of the path.
    :return: Empty answer.
    """
    with api_change(db):
        bank_rules.delete_rule(db, account_scope(ctx), rule.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
