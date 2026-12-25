# SPDX-License-Identifier: AGPL-3.0-or-later
"""Bringing transactions of the bank and entries together (#696).

**Assigning.** ``match`` links open transactions of one money account with entries that move money
on it. Both sides have to add up to the same amount, so a collection of the bank may pay twenty
entries and two instalments one. Drafts may be assigned, a reversed entry and its reversal not.
``create_entry`` makes the entry from the transaction instead. ``release`` takes an assignment
back as a whole.

**Suggesting.** Tutti only suggests and never assigns by itself. ``suggest`` looks for entries and
proposals of other modules with exactly the amount and rates them: day, name, invoice number in the
purpose. The rating is computed when a page asks, nothing is stored.

**Checking.** ``money_checks`` compares the balance of the last statement with the books of that
day and names what explains the difference: open transactions, and entries no transaction belongs
to.

The functions take the leading group and flush but never commit.
"""

import re
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import ColumnElement, exists, func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from tutti.i18n import _, format_money
from tutti.models import (
    AccountingBankImport,
    AccountingBankLink,
    AccountingBankTransaction,
    AccountingEntry,
    AccountingMoneyAccount,
    AccountingProposal,
    BankTransactionStatus,
    EntryDirection,
    EntryStatus,
    Group,
    ProposalStatus,
    User,
)
from tutti.modules.buchhaltung import bank_links, entries, proposals
from tutti.modules.buchhaltung.amount_search import amount_conditions
from tutti.modules.buchhaltung.bank_files import comparable
from tutti.modules.buchhaltung.bank_imports import importable
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.journal import loaded, moved, on_account
from tutti.modules.buchhaltung.setup import lock_books
from tutti.modules.buchhaltung.tax import ZERO
from tutti.modules.buchhaltung.years import fiscal_year_on, movements, start_balances

PAGE_SIZE = 50
# Most transactions and entries of one assignment
MAX_ASSIGNED = 200
# An entry may be made long before or after the bank moves the money
SEARCH_DAYS = 60
# Entries and further transactions the page of a transaction offers to tick
MAX_CANDIDATES = 100
MAX_SUGGESTIONS = 5


# ---- list ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class TransactionFilter:
    """Which transactions to list; what is left out does not filter.

    :param text: Part of name, purpose or reference, or an amount.
    :param money_account_id: Money account.
    :param status: Open, assigned or made into an entry.
    :param is_open: ``True`` for open ones, ``False`` for those that are in the books either way.
    :param starts_on: First day.
    :param ends_on: Last day.
    :param import_id: Only those that came with this file.
    """

    text: str = ""
    money_account_id: uuid.UUID | None = None
    status: BankTransactionStatus | None = None
    is_open: bool | None = None
    starts_on: date | None = None
    ends_on: date | None = None
    import_id: uuid.UUID | None = None


@dataclass(frozen=True)
class TransactionPage:
    """One page of the transactions.

    :param rows: Transactions, the newest first.
    :param total: Number of matching ones.
    :param page: Number of the page, from 1.
    :param pages: Number of pages, at least 1.
    """

    rows: Sequence[AccountingBankTransaction]
    total: int
    page: int
    pages: int


def _text_condition(text: str) -> ColumnElement[bool]:
    """Builds the condition of the search field.

    :param text: What was typed, not empty.
    :return: Condition on the transaction.
    """
    row = AccountingBankTransaction
    found = [
        column.icontains(text, autoescape=True)
        for column in (row.counterparty, row.purpose, row.reference, row.booking_text)
    ]
    return or_(*found, *amount_conditions(text, row.amount))


def _loaded() -> tuple:
    """Lists what every view of a transaction needs.

    :return: Loader options for a query of ``AccountingBankTransaction``.
    """
    row = AccountingBankTransaction
    return (
        joinedload(row.money_account),
        selectinload(row.entries).joinedload(AccountingEntry.fiscal_year),
    )


def list_transactions(
    db: Session,
    account_id: uuid.UUID,
    wanted: TransactionFilter,
    page: int = 1,
    page_size: int = PAGE_SIZE,
) -> TransactionPage:
    """Lists the transactions that match a filter.

    :param db: Database session.
    :param account_id: The account.
    :param wanted: The filter.
    :param page: Page from 1; beyond the last the last is returned.
    :param page_size: Transactions per page.
    :return: The page.
    """
    row = AccountingBankTransaction
    conditions = [row.account_id == account_id]
    if text := wanted.text.strip():
        conditions.append(_text_condition(text))
    if wanted.is_open is not None:
        conditions.append((row.status == BankTransactionStatus.OPEN) == wanted.is_open)
    if wanted.starts_on:
        conditions.append(row.booked_on >= wanted.starts_on)
    if wanted.ends_on:
        conditions.append(row.booked_on <= wanted.ends_on)
    for column, value in (
        (row.money_account_id, wanted.money_account_id),
        (row.status, wanted.status),
        (row.import_id, wanted.import_id),
    ):
        if value is not None:
            conditions.append(column == value)
    total = db.scalar(select(func.count()).select_from(row).where(*conditions)) or 0
    pages = max(1, -(-total // page_size))
    page = min(max(1, page), pages)
    rows = db.scalars(
        select(row)
        .where(*conditions)
        .options(*_loaded())
        .order_by(row.booked_on.desc(), row.created_at.desc(), row.position, row.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return TransactionPage(rows, total, page, pages)


def find_transaction(
    db: Session, account_id: uuid.UUID, transaction_id: uuid.UUID
) -> AccountingBankTransaction:
    """Loads a transaction of the club, freshly read.

    :param db: Database session.
    :param account_id: The account.
    :param transaction_id: Its id.
    :return: The transaction with its entries.
    :raises UnknownObjectError: When the club has none with this id.
    """
    row = AccountingBankTransaction
    found = db.scalar(
        select(row)
        .where(row.id == transaction_id, row.account_id == account_id)
        .options(*_loaded(), joinedload(row.bank_import))
        .execution_options(populate_existing=True)
    )
    if found is None:
        raise UnknownObjectError
    return found


def assigned_with(
    db: Session, transaction: AccountingBankTransaction
) -> Sequence[AccountingBankTransaction]:
    """Lists the other transactions that share an assignment.

    :param db: Database session.
    :param transaction: The transaction.
    :return: The others, the oldest first.
    """
    link, row = AccountingBankLink, AccountingBankTransaction
    mine = select(link.entry_id).where(link.transaction_id == transaction.id)
    return db.scalars(
        select(row)
        .where(
            row.id != transaction.id,
            row.money_account_id == transaction.money_account_id,
            exists().where(link.transaction_id == row.id, link.entry_id.in_(mine)),
        )
        .order_by(row.booked_on, row.id)
    ).all()


# ---- assign --------------------------------------------------------------------------------


def effect(entry: AccountingEntry, money_account_id: uuid.UUID) -> Decimal:
    """Computes what an entry does to the balance of a money account it is on.

    :param entry: The entry.
    :param money_account_id: The money account.
    :return: The amount, negative for money out; the same as ``journal.moved`` in the database.
    """
    arrives = (
        entry.direction == EntryDirection.IN or entry.transfer_money_account_id == money_account_id
    )
    return entry.amount if arrives else -entry.amount


def _assignable(money_account_id: uuid.UUID) -> tuple[ColumnElement[bool], ...]:
    """Builds what an entry has to be to take a transaction of a money account.

    :param money_account_id: The money account.
    :return: Conditions on ``AccountingEntry``: on this account, no part of a reversal and without
        a transaction of the same account.
    """
    entry, link, row = AccountingEntry, AccountingBankLink, AccountingBankTransaction
    other = AccountingEntry.__table__.alias("reversal")
    return (
        on_account(money_account_id),
        entry.reversal_of_id.is_(None),
        ~exists().where(other.c.reversal_of_id == entry.id),
        ~exists()
        .where(
            link.entry_id == entry.id,
            link.transaction_id == row.id,
            row.money_account_id == money_account_id,
        )
        .correlate(entry),
    )


def _open_transactions(
    db: Session, account_id: uuid.UUID, transaction_ids: Iterable[uuid.UUID]
) -> Sequence[AccountingBankTransaction]:
    """Loads the transactions of an assignment.

    :param db: Database session with the books locked.
    :param account_id: The account.
    :param transaction_ids: Their ids.
    :return: The transactions.
    :raises UnknownObjectError: When the club lacks one of them.
    :raises AccountingError: When one is assigned already, or they are of several money accounts.
    """
    wanted, row = set(transaction_ids), AccountingBankTransaction
    found = db.scalars(
        select(row)
        .where(row.id.in_(wanted), row.account_id == account_id)
        .execution_options(populate_existing=True)
    ).all()
    if not wanted or len(found) != len(wanted):
        raise UnknownObjectError
    if any(each.status != BankTransactionStatus.OPEN for each in found):
        raise AccountingError(
            _("Dieser Umsatz ist schon zugeordnet."), 409, api_code="already_done"
        )
    if len({each.money_account_id for each in found}) > 1:
        raise AccountingError(
            _("Die Umsätze gehören zu verschiedenen Geldkonten."), field="transaction_id"
        )
    return found


def match(
    db: Session,
    group: Group,
    transaction_ids: Iterable[uuid.UUID],
    entry_ids: Iterable[uuid.UUID],
    user: User | None = None,
    status: BankTransactionStatus = BankTransactionStatus.MATCHED,
) -> Sequence[AccountingBankTransaction]:
    """Assigns transactions of the bank to entries.

    :param db: Database session.
    :param group: Leading group.
    :param transaction_ids: Open transactions of one money account.
    :param entry_ids: Entries on that account.
    :param user: Who assigns them.
    :param status: ``BOOKED`` when the entry was made from the transaction.
    :return: The transactions, flushed.
    :raises UnknownObjectError: When the club lacks one of them.
    :raises AccountingError: When one is assigned already, an entry does not fit the money account
        or is reversed, or the two sides do not add up to the same amount.
    """
    lock_books(db, group.account_id)
    transactions = _open_transactions(db, group.account_id, transaction_ids)
    money_id, wanted = transactions[0].money_account_id, set(entry_ids)
    if not wanted:
        raise AccountingError(_("Bitte wähle mindestens eine Buchung."), field="entry_id")
    if len(wanted) > MAX_ASSIGNED or len(transactions) > MAX_ASSIGNED:
        raise AccountingError(
            _("Eine Zuordnung hat höchstens %(max)s Umsätze und Buchungen.")
            % {"max": MAX_ASSIGNED},
            field="entry_id" if len(wanted) > MAX_ASSIGNED else "transaction_id",
        )
    entry = AccountingEntry
    mine = (entry.id.in_(wanted), entry.account_id == group.account_id)
    if db.scalar(select(func.count()).select_from(entry).where(*mine)) != len(wanted):
        raise UnknownObjectError
    chosen = db.scalars(
        select(entry)
        .where(*mine, *_assignable(money_id))
        .order_by(entry.booked_on, entry.id)
        .execution_options(populate_existing=True)
    ).all()
    if len(chosen) != len(wanted):
        raise AccountingError(
            _(
                "Eine der Buchungen passt nicht: Sie liegt auf einem anderen Geldkonto, ist "
                "storniert oder hat schon einen Umsatz."
            ),
            409,
            "entry_id",
        )
    paid = sum((each.amount for each in transactions), ZERO)
    booked = sum((effect(each, money_id) for each in chosen), ZERO)
    if paid != booked:
        raise AccountingError(
            _("Die Umsätze ergeben %(paid)s, die Buchungen %(booked)s. Beides muss gleich sein.")
            % {"paid": format_money(paid), "booked": format_money(booked)},
            field="amount",
        )
    for transaction in transactions:
        transaction.status = status
        for each in chosen:
            db.add(
                AccountingBankLink(
                    transaction_id=transaction.id,
                    entry_id=each.id,
                    account_id=group.account_id,
                    created_by_id=user.id if user else None,
                )
            )
    db.flush()
    for each in chosen:
        entries.record(db, group, each, "bank_matched", {"amount": paid})
    db.flush()
    return transactions


def release(db: Session, group: Group, transaction_id: uuid.UUID) -> None:
    """Takes an assignment back; everything that was assigned together is open again.

    :param db: Database session.
    :param group: Leading group.
    :param transaction_id: One of its transactions.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When it is not assigned.
    """
    lock_books(db, group.account_id)
    transaction = find_transaction(db, group.account_id, transaction_id)
    if transaction.status == BankTransactionStatus.OPEN:
        raise AccountingError(_("Dieser Umsatz ist nicht zugeordnet."), 409)
    for entry in bank_links.dissolve(db, transaction):
        entries.record(db, group, entry, "bank_released", {})
    # Without any entry left (its year was deleted) it is open again as well
    transaction.status = BankTransactionStatus.OPEN
    db.flush()


def create_entry(
    db: Session,
    group: Group,
    values: entries.EntryValues,
    user: User | None = None,
    transaction_ids: Sequence[uuid.UUID] = (),
    proposal_id: uuid.UUID | None = None,
    proposal_version: int | None = None,
) -> AccountingEntry:
    """Creates a draft, also from transactions of the bank or a proposal of another module.

    :param db: Database session.
    :param group: Leading group.
    :param values: The values.
    :param user: Who creates it.
    :param transaction_ids: Open transactions the entry is made from.
    :param proposal_id: Open proposal it is made from.
    :param proposal_version: Change number of the proposal the values come from.
    :return: The draft, flushed.
    :raises UnknownObjectError: When the club lacks one of them.
    :raises AccountingError: When a value is not allowed or the amount does not fit.
    """
    entry = entries.create_entry(db, group, values, user)
    if transaction_ids:
        match(db, group, transaction_ids, [entry.id], user, BankTransactionStatus.BOOKED)
    if proposal_id is not None:
        proposals.accept(db, group.account_id, proposal_id, entry, user, proposal_version)
    return entry


# ---- suggestions ---------------------------------------------------------------------------

# How sure a suggestion is, from the best one down
SURE, LIKELY = 80, 60
_WORD = re.compile(r"[^\W_]{3,}")
_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})
# Words that say nothing about who it was
_FILLERS = {
    *("und", "der", "die", "das", "den", "von", "vom", "zum", "zur", "fuer", "mit", "aus"),
    *("gmbh", "mbh", "ohg", "gbr", "verein", "herr", "frau", "rechnung", "beitrag", "zahlung"),
    *("the", "and", "for", "nr", "rechnungsnummer", "kunde", "kundennummer"),
}


@dataclass(frozen=True)
class Suggestion:
    """An entry or a proposal that may belong to a transaction.

    :param score: 0 to 99, how well it fits.
    :param entry: The entry, ``None`` for a proposal.
    :param proposal: The proposal, ``None`` for an entry.
    """

    score: int
    entry: AccountingEntry | None = None
    proposal: AccountingProposal | None = None

    @property
    def level(self) -> str:
        """Names how sure the suggestion is.

        :return: ``sure``, ``likely`` or ``possible``.
        """
        if self.score >= SURE:
            return "sure"
        return "likely" if self.score >= LIKELY else "possible"


@dataclass(frozen=True)
class _Candidate:
    """What of an entry or proposal is compared.

    :param day: Its day, ``None`` when a proposal has none.
    :param name: Who paid or got the money.
    :param text: What it was for.
    :param numbers: Invoice number and own number.
    """

    day: date | None
    name: str
    text: str
    numbers: Sequence[str] = field(default_factory=tuple)


def _words(text: str) -> set[str]:
    """Splits a text into the words that say something.

    :param text: Text of an entry or a transaction.
    :return: Words in small letters without umlauts and without fillers.
    """
    return set(_WORD.findall(text.casefold().translate(_UMLAUTS))) - _FILLERS


def _overlap(known: set[str], other: set[str]) -> float:
    """Measures how many words of one text are in the other.

    :param known: Words of the shorter text.
    :param other: Words to look in.
    :return: 0 to 1.
    """
    return len(known & other) / len(known) if known else 0.0


def _score(transaction: AccountingBankTransaction, candidate: _Candidate, only: bool) -> int:
    """Rates how well a candidate with the right amount fits.

    :param transaction: The transaction.
    :param candidate: The candidate.
    :param only: Whether it is the only one with this amount.
    :return: 45 for the amount alone, up to 99.
    """
    score = 45.0 + (5 if only else 0)
    if candidate.day is not None:
        days = abs((candidate.day - transaction.booked_on).days)
        score += next(
            (points for limit, points in ((1, 25), (3, 20), (7, 12), (14, 6)) if days <= limit), 0
        )
    said = _words(f"{transaction.counterparty} {transaction.purpose}")
    # The name may stand in the purpose and the other way round
    score += 20 * _overlap(_words(candidate.name), said)
    score += 10 * _overlap(_words(candidate.text), said)
    purpose = comparable(transaction.purpose)
    if any(len(number) >= 4 and number in purpose for number in map(comparable, candidate.numbers)):
        score += 25
    return min(99, round(score))


def _rate(
    transaction: AccountingBankTransaction,
    found: Sequence[tuple[AccountingEntry | AccountingProposal, _Candidate]],
) -> list[Suggestion]:
    """Rates everything with the amount of a transaction.

    :param transaction: The transaction.
    :param found: Entries and proposals.
    :return: Suggestions, the best first.
    """
    rated = [
        Suggestion(
            _score(transaction, candidate, len(found) == 1),
            **{"entry" if isinstance(row, AccountingEntry) else "proposal": row},
        )
        for row, candidate in found
    ]
    rated.sort(key=lambda each: -each.score)
    return rated[:MAX_SUGGESTIONS]


def suggest(
    db: Session, account_id: uuid.UUID, transactions: Sequence[AccountingBankTransaction]
) -> dict[uuid.UUID, list[Suggestion]]:
    """Finds entries and proposals for open transactions, with two queries per money account.

    :param db: Database session.
    :param account_id: The account.
    :param transactions: Transactions of a page; the ones that are not open are left out.
    :return: Suggestions by id of the transaction, the best first.
    """
    waiting = [each for each in transactions if each.status == BankTransactionStatus.OPEN]
    if not waiting:
        return {}
    span = timedelta(days=SEARCH_DAYS)
    first = min(each.booked_on for each in waiting) - span
    last = max(each.booked_on for each in waiting) + span
    offered = db.scalars(
        select(AccountingProposal).where(
            AccountingProposal.account_id == account_id,
            AccountingProposal.status == ProposalStatus.OPEN,
            AccountingProposal.amount.in_({abs(each.amount) for each in waiting}),
        )
    ).all()
    result = {}
    for money_id in {each.money_account_id for each in waiting}:
        mine = [each for each in waiting if each.money_account_id == money_id]
        rows = db.scalars(
            select(AccountingEntry)
            .where(
                AccountingEntry.account_id == account_id,
                AccountingEntry.booked_on.between(first, last),
                moved(money_id).in_({each.amount for each in mine}),
                *_assignable(money_id),
            )
            .options(joinedload(AccountingEntry.fiscal_year))
        ).all()
        for transaction in mine:
            direction = EntryDirection.IN if transaction.amount > 0 else EntryDirection.OUT
            found: list[tuple[AccountingEntry | AccountingProposal, _Candidate]] = [
                (
                    row,
                    _Candidate(
                        row.booked_on,
                        row.counterparty,
                        row.text,
                        (row.external_reference, row.document_number),
                    ),
                )
                for row in rows
                if effect(row, money_id) == transaction.amount
                and abs(row.booked_on - transaction.booked_on) <= span
            ]
            found += [
                (
                    row,
                    _Candidate(
                        row.occurred_on, row.counterparty, row.text, (row.external_reference,)
                    ),
                )
                for row in offered
                if row.direction == direction
                and row.amount == abs(transaction.amount)
                and (
                    row.occurred_on is None or abs(row.occurred_on - transaction.booked_on) <= span
                )
            ]
            result[transaction.id] = _rate(transaction, found)
    return result


@dataclass(frozen=True)
class Candidates:
    """What the page of a transaction offers to tick.

    :param entries: Entries of the money account without a transaction, the nearest day first.
    :param transactions: Further open transactions of the same money account.
    """

    entries: Sequence[AccountingEntry]
    transactions: Sequence[AccountingBankTransaction]


def candidates(db: Session, transaction: AccountingBankTransaction) -> Candidates:
    """Lists what could be assigned by hand, whatever its amount is.

    :param db: Database session.
    :param transaction: An open transaction.
    :return: Entries and transactions within the days searched.
    """
    entry, row = AccountingEntry, AccountingBankTransaction
    span, day = timedelta(days=SEARCH_DAYS), transaction.booked_on
    near = (day - span, day + span)
    return Candidates(
        entries=db.scalars(
            select(entry)
            .where(
                entry.account_id == transaction.account_id,
                entry.booked_on.between(*near),
                *_assignable(transaction.money_account_id),
            )
            .options(*loaded())
            .order_by(func.abs(entry.booked_on - day), entry.booked_on, entry.id)
            .limit(MAX_CANDIDATES)
        ).all(),
        transactions=db.scalars(
            select(row)
            .where(
                row.money_account_id == transaction.money_account_id,
                row.id != transaction.id,
                row.status == BankTransactionStatus.OPEN,
                row.booked_on.between(*near),
            )
            .order_by(func.abs(row.booked_on - day), row.booked_on, row.id)
            .limit(MAX_CANDIDATES)
        ).all(),
    )


# ---- balances ------------------------------------------------------------------------------


@dataclass(frozen=True)
class MoneyCheck:
    """How a money account stands against the statements of the bank.

    :param money: The money account.
    :param last_import: Newest statement, ``None`` before the first one.
    :param open_count: Transactions without an entry.
    :param open_sum: What they add up to.
    :param balance: Balance of the newest statement that names one.
    :param balance_on: Its day.
    :param booked: Balance of the books on that day, ``None`` without a fiscal year.
    :param open_until: What the open transactions up to that day add up to.
    :param assigned_rest: What the assigned transactions up to that day have more than their entries
        booked up to that day: the entry is still a draft or booked on a later day.
    :param unmatched_count: Booked entries up to that day, since the first statement, without a
        transaction.
    :param unmatched_sum: What they add up to.
    """

    money: AccountingMoneyAccount
    last_import: AccountingBankImport | None = None
    open_count: int = 0
    open_sum: Decimal = ZERO
    balance: Decimal | None = None
    balance_on: date | None = None
    booked: Decimal | None = None
    open_until: Decimal = ZERO
    assigned_rest: Decimal = ZERO
    unmatched_count: int = 0
    unmatched_sum: Decimal = ZERO

    @property
    def difference(self) -> Decimal | None:
        """Compares bank and books.

        :return: What the bank has more than the books, ``None`` when one of the two is unknown.
        """
        if self.balance is None or self.booked is None:
            return None
        return self.balance - self.booked

    @property
    def unexplained(self) -> Decimal | None:
        """Computes what neither open or assigned transactions nor entries without one explain.

        :return: The rest of the difference; not zero e.g. for a wrong opening balance or a
            missing statement.
        """
        if self.difference is None:
            return None
        return self.difference - self.open_until - self.assigned_rest + self.unmatched_sum


def _booked_on(db: Session, money: AccountingMoneyAccount, day: date) -> Decimal | None:
    """Computes the balance of a money account in the books in the evening of a day.

    :param db: Database session.
    :param money: The money account.
    :param day: The day.
    :return: The balance, ``None`` when no fiscal year has the day.
    """
    year = fiscal_year_on(db, money.account_id, day)
    if year is None:
        return None
    opening = start_balances(db, year).get(money.id, (ZERO, False))[0]
    return opening + movements(db, year, day).get(money.id, ZERO)


def _assigned_rest(db: Session, money: AccountingMoneyAccount, day: date) -> Decimal:
    """Compares assigned transactions with their entries, both up to a day.

    :param db: Database session.
    :param money: The money account.
    :param day: The day.
    :return: What the bank has more, e.g. while the entry is only a draft.
    """
    row, entry, link = AccountingBankTransaction, AccountingEntry, AccountingBankLink
    paid = db.scalar(
        select(func.sum(row.amount)).where(
            row.money_account_id == money.id,
            row.status != BankTransactionStatus.OPEN,
            row.booked_on <= day,
        )
    )
    booked = db.scalar(
        select(func.sum(moved(money.id))).where(
            entry.account_id == money.account_id,
            entry.status == EntryStatus.BOOKED,
            entry.booked_on <= day,
            on_account(money.id),
            exists()
            .where(
                link.entry_id == entry.id,
                link.transaction_id == row.id,
                row.money_account_id == money.id,
            )
            .correlate(entry),
        )
    )
    return (paid or ZERO) - (booked or ZERO)


def _check(
    db: Session,
    money: AccountingMoneyAccount,
    waiting: tuple[int, Decimal],
    until: date | None,
) -> MoneyCheck:
    """Compares one money account with its statements.

    :param db: Database session.
    :param money: The money account.
    :param waiting: Number and sum of its open transactions.
    :param until: Only statements that end by this day, ``None`` for all.
    :return: The figures.
    """
    model, row, entry = AccountingBankImport, AccountingBankTransaction, AccountingEntry
    newest = select(model).where(model.money_account_id == money.id)
    if until is not None:
        newest = newest.where(model.ends_on <= until)
    newest = newest.order_by(model.ends_on.desc(), model.created_at.desc()).limit(1)
    last = db.scalar(newest)
    if last is None:
        return MoneyCheck(money)
    named = db.scalar(newest.where(model.closing_balance.is_not(None)))
    if named is None:
        return MoneyCheck(money, last, *waiting)
    day = named.ends_on
    first = db.scalar(select(func.min(model.starts_on)).where(model.money_account_id == money.id))
    open_until = db.scalar(
        select(func.sum(row.amount)).where(
            row.money_account_id == money.id,
            row.status == BankTransactionStatus.OPEN,
            row.booked_on <= day,
        )
    )
    count, total = db.execute(
        select(func.count(), func.sum(moved(money.id)))
        .select_from(entry)
        .where(
            entry.account_id == money.account_id,
            entry.status == EntryStatus.BOOKED,
            entry.booked_on.between(first, day),
            *_assignable(money.id),
        )
    ).one()
    return MoneyCheck(
        money,
        last,
        *waiting,
        balance=named.closing_balance,
        balance_on=day,
        booked=_booked_on(db, money, day),
        open_until=open_until or ZERO,
        assigned_rest=_assigned_rest(db, money, day),
        unmatched_count=count,
        unmatched_sum=total or ZERO,
    )


def money_checks(db: Session, account_id: uuid.UUID, until: date | None = None) -> list[MoneyCheck]:
    """Compares every money account that has statements with the books.

    :param db: Database session.
    :param account_id: The account.
    :param until: Looks at the books of this day, with the newest statement that had ended by then
        (#704); ``None`` for today.
    :return: Money accounts without cash boxes, by name; for today an archived one only while
        transactions of it are open.
    """
    row, money = AccountingBankTransaction, AccountingMoneyAccount
    still_open = [row.account_id == account_id, row.status == BankTransactionStatus.OPEN]
    if until is not None:
        still_open.append(row.booked_on <= until)
    waiting = {
        money_id: (count, total)
        for money_id, count, total in db.execute(
            select(row.money_account_id, func.count(), func.sum(row.amount))
            .where(*still_open)
            .group_by(row.money_account_id)
        )
    }
    return [
        _check(db, each, waiting.get(each.id, (0, ZERO)), until)
        for each in db.scalars(
            select(money).where(money.account_id == account_id).order_by(money.name, money.id)
        )
        if importable(each) and (until is not None or not each.archived or each.id in waiting)
    ]
