# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reading the entries of the books (#694): journal and ledger of a money account.

**Journal.** ``list_entries`` returns a page of the entries that match an ``EntryFilter`` and the
sums of all of them. A filter for ledger account, cost center or sphere looks at the lines: the
entry is listed when one line matches all of them, and only the matching lines are added up. Without
such a filter the sums are the money that moved, a transfer counts for the money account asked for
and else not at all. Drafts are listed but not added up, unless the filter asks for drafts only.

**Ledger of a money account.** ``money_ledger`` lists what was booked on it in a fiscal year with
the balance after every entry, in the order of the statement of a bank.

Everything filters by the account the books belong to. Nothing here writes.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import ColumnElement, String, and_, case, cast, exists, func, literal, or_, select
from sqlalchemy.orm import Session, aliased, joinedload, selectinload

from tutti.clock import today
from tutti.models import (
    AccountingEntry,
    AccountingEntryDocument,
    AccountingEntryLine,
    AccountingFiscalYear,
    AccountingMoneyAccount,
    EntryDirection,
    EntryStatus,
    Sphere,
)
from tutti.modules.buchhaltung.amount_search import amount_conditions, read_span
from tutti.modules.buchhaltung.errors import UnknownObjectError
from tutti.modules.buchhaltung.setup import misfit
from tutti.modules.buchhaltung.tax import ZERO
from tutti.modules.buchhaltung.years import (
    closing_balances,
    list_years,
    movements_after,
    start_balances,
)

PAGE_SIZE = 50
# What the filter by sphere of the page says for lines without one
NO_SPHERE = "none"
LEDGER_PAGE_SIZE = 200


@dataclass(frozen=True)
class EntryFilter:
    """Which entries to list; what is left out does not filter.

    :param text: Part of text, payment partner, a number of the entry or the receipt, or an amount
        (``amount_search.py``).
    :param starts_on: First day of the payment.
    :param ends_on: Last day of the payment.
    :param money_account_id: Money account, also as the target of a transfer.
    :param ledger_account_id: Ledger account of a line.
    :param cost_center_id: Cost center of a line.
    :param sphere: Sphere of a line.
    :param without_sphere: Only lines without a sphere.
    :param direction: Income, expense or transfer.
    :param status: Draft or booked.
    :param without_document: Only entries without a receipt.
    :param tax_misfit: Only entries whose tax key does not fit the VAT status of their day.
    :param changeable: Only entries that can still be changed, also by adding a receipt: neither
        locked nor reversed nor a reversal.
    """

    text: str = ""
    starts_on: date | None = None
    ends_on: date | None = None
    money_account_id: uuid.UUID | None = None
    ledger_account_id: uuid.UUID | None = None
    cost_center_id: uuid.UUID | None = None
    sphere: Sphere | None = None
    without_sphere: bool = False
    direction: EntryDirection | None = None
    status: EntryStatus | None = None
    without_document: bool = False
    tax_misfit: bool = False
    changeable: bool = False


@dataclass(frozen=True)
class Sums:
    """What the filtered entries add up to.

    :param income: Money in.
    :param expenses: Money out, as a positive amount.
    """

    income: Decimal = ZERO
    expenses: Decimal = ZERO

    @property
    def difference(self) -> Decimal:
        """Computes what is left.

        :return: Income minus expenses.
        """
        return self.income - self.expenses


@dataclass(frozen=True)
class EntryPage:
    """One page of the journal.

    :param entries: Entries, the newest first, with lines, receipts and money accounts loaded.
    :param total: Number of matching entries.
    :param page: Number of the page, from 1.
    :param pages: Number of pages, at least 1.
    :param sums: Sums of all matching entries, not only of the page.
    """

    entries: Sequence[AccountingEntry]
    total: int
    page: int
    pages: int
    sums: Sums


def has_document() -> ColumnElement[bool]:
    """Builds the condition that an entry has a receipt.

    :return: ``EXISTS`` clause on ``AccountingEntry``.
    """
    link = AccountingEntryDocument
    return exists().where(link.entry_id == AccountingEntry.id).correlate(AccountingEntry)


def loaded() -> tuple[Any, ...]:
    """Lists what every view of an entry needs, so no page asks for it row by row.

    :return: Loader options for a query of ``AccountingEntry``.
    """
    line = AccountingEntryLine
    return (
        joinedload(AccountingEntry.fiscal_year),
        joinedload(AccountingEntry.money_account),
        joinedload(AccountingEntry.transfer_money_account),
        joinedload(AccountingEntry.recurring_entry),
        selectinload(AccountingEntry.lines).options(
            joinedload(line.ledger_account), joinedload(line.cost_center)
        ),
        selectinload(AccountingEntry.documents),
        selectinload(AccountingEntry.bank_transactions),
        selectinload(AccountingEntry.proposals),
        *(
            joinedload(other).joinedload(AccountingEntry.fiscal_year)
            for other in (AccountingEntry.reversal_of, AccountingEntry.reversed_by)
        ),
    )


def find_entry(db: Session, account_id: uuid.UUID, entry_id: uuid.UUID) -> AccountingEntry:
    """Loads an entry of the club, freshly read, with everything a view needs.

    :param db: Database session.
    :param account_id: The account.
    :param entry_id: Its id.
    :return: The entry.
    :raises UnknownObjectError: When the club has none with this id.
    """
    entry = db.scalar(
        select(AccountingEntry)
        .where(AccountingEntry.id == entry_id, AccountingEntry.account_id == account_id)
        .options(*loaded())
        .execution_options(populate_existing=True)
    )
    if entry is None:
        raise UnknownObjectError
    return entry


# ---- journal -------------------------------------------------------------------------------


def _text_condition(text: str) -> ColumnElement[bool]:
    """Builds the condition of the search field.

    :param text: What was typed, not empty.
    :return: Matches texts, numbers and, for an amount, the amount of the entry or a line.
    """
    entry, line, year = AccountingEntry, AccountingEntryLine, AccountingFiscalYear
    digits = cast(entry.number, String)
    # As ``display_number`` writes it; ``lpad`` would cut off a fifth digit
    number = func.lpad(digits, func.greatest(4, func.length(digits)), "0")
    found = [
        *(
            column.icontains(text, autoescape=True)
            for column in (
                entry.text,
                entry.counterparty,
                entry.external_reference,
                entry.document_number,
            )
        ),
        exists().where(line.entry_id == entry.id, line.text.icontains(text, autoescape=True)),
    ]
    if "-" in text:
        full = (year.name + literal("-") + number).icontains(text, autoescape=True)
        found.append(exists().where(year.id == entry.fiscal_year_id, full))
    elif text.isdecimal() and len(text) < 10:
        # Digits alone mean the running number; as a part of 2026-0025 they would find every entry
        found.append(entry.number == int(text))
    if read_span(text):
        found += amount_conditions(text, entry.amount)
        found.append(
            exists().where(line.entry_id == entry.id, *amount_conditions(text, line.amount))
        )
    return or_(*found)


def _line_conditions(wanted: EntryFilter) -> list[ColumnElement[bool]]:
    """Builds the conditions a line has to meet.

    :param wanted: The filter.
    :return: Conditions on ``AccountingEntryLine``, empty when the lines do not matter.
    """
    line = AccountingEntryLine
    found: list[ColumnElement[bool]] = [
        column == value
        for column, value in (
            (line.ledger_account_id, wanted.ledger_account_id),
            (line.cost_center_id, wanted.cost_center_id),
            (line.sphere, wanted.sphere),
        )
        if value is not None
    ]
    if wanted.without_sphere:
        found.append(line.sphere.is_(None))
    return found


def entry_conditions(account_id: uuid.UUID, wanted: EntryFilter) -> list[ColumnElement[bool]]:
    """Builds the conditions an entry has to meet.

    :param account_id: The account.
    :param wanted: The filter.
    :return: Conditions on ``AccountingEntry``.
    """
    entry, line = AccountingEntry, AccountingEntryLine
    found = [entry.account_id == account_id]
    if text := wanted.text.strip():
        found.append(_text_condition(text))
    if wanted.starts_on:
        found.append(entry.booked_on >= wanted.starts_on)
    if wanted.ends_on:
        found.append(entry.booked_on <= wanted.ends_on)
    if wanted.money_account_id:
        found.append(on_account(wanted.money_account_id))
    if wanted.direction:
        found.append(entry.direction == wanted.direction)
    if wanted.status:
        found.append(entry.status == wanted.status)
    if wanted.without_document:
        found.append(~has_document())
    if on_line := _line_conditions(wanted):
        found.append(exists().where(line.entry_id == entry.id, *on_line).correlate(entry))
    if wanted.changeable:
        reversal = aliased(AccountingEntry)
        found += [
            entry.locked_at.is_(None),
            entry.reversal_of_id.is_(None),
            ~exists().where(reversal.reversal_of_id == entry.id).correlate(entry),
        ]
    if wanted.tax_misfit:
        found.append(exists().where(line.entry_id == entry.id, misfit(account_id)).correlate(entry))
    return found


def _sums(db: Session, wanted: EntryFilter, conditions: list[ColumnElement[bool]]) -> Sums:
    """Adds up the filtered entries.

    :param db: Database session.
    :param wanted: The filter.
    :param conditions: Its conditions on the entries.
    :return: The sums.
    """
    entry, line = AccountingEntry, AccountingEntryLine
    money_in, money_out = EntryDirection.IN, EntryDirection.OUT
    if wanted.status is None:
        conditions = [*conditions, entry.status == EntryStatus.BOOKED]
    if on_line := _line_conditions(wanted):
        # A fee kept back is a cost although the entry is an income. A reversal turns both signs
        # around, so the comparison holds and its amounts are taken off again
        along = line.amount * entry.amount > 0
        income = case(
            (and_(entry.direction == money_in, along), line.amount),
            (and_(entry.direction == money_out, ~along), -line.amount),
            else_=ZERO,
        )
        expenses = case(
            (and_(entry.direction == money_out, along), line.amount),
            (and_(entry.direction == money_in, ~along), -line.amount),
            else_=ZERO,
        )
        row = db.execute(
            select(func.sum(income), func.sum(expenses))
            .select_from(entry)
            .join(line, line.entry_id == entry.id)
            .where(*conditions, *on_line)
        ).one()
    else:
        account = wanted.money_account_id
        arrives = [(entry.direction == money_in, entry.amount)]
        leaves = [(entry.direction == money_out, entry.amount)]
        if account:
            arrives.append((entry.transfer_money_account_id == account, entry.amount))
            leaves.append(
                (
                    and_(
                        entry.direction == EntryDirection.TRANSFER,
                        entry.money_account_id == account,
                    ),
                    entry.amount,
                )
            )
        row = db.execute(
            select(func.sum(case(*arrives, else_=ZERO)), func.sum(case(*leaves, else_=ZERO))).where(
                *conditions
            )
        ).one()
    return Sums(row[0] or ZERO, row[1] or ZERO)


def list_entries(
    db: Session,
    account_id: uuid.UUID,
    wanted: EntryFilter,
    page: int = 1,
    page_size: int = PAGE_SIZE,
) -> EntryPage:
    """Lists the entries that match a filter, the newest first.

    :param db: Database session.
    :param account_id: The account.
    :param wanted: The filter.
    :param page: Page from 1; beyond the last the last is returned.
    :param page_size: Entries per page.
    :return: The page with the sums of all matching entries.
    """
    entry = AccountingEntry
    conditions = entry_conditions(account_id, wanted)
    total = db.scalar(select(func.count()).select_from(entry).where(*conditions)) or 0
    pages = max(1, -(-total // page_size))
    page = min(max(1, page), pages)
    rows = db.scalars(
        select(entry)
        .where(*conditions)
        .options(*loaded())
        # Drafts have no number and stand above the booked ones of their day
        .order_by(
            entry.booked_on.desc(),
            entry.number.desc().nulls_first(),
            entry.created_at.desc(),
            entry.id,
        )
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return EntryPage(rows, total, page, pages, _sums(db, wanted, conditions))


# ---- ledger of a money account -------------------------------------------------------------


@dataclass(frozen=True)
class LedgerLine:
    """An entry on a money account.

    :param entry: The entry.
    :param amount: What it did to the balance, negative for money out.
    :param balance: Balance after it.
    """

    entry: AccountingEntry
    amount: Decimal
    balance: Decimal


@dataclass(frozen=True)
class MoneyLedger:
    """What was booked on a money account in a fiscal year.

    :param money: The money account.
    :param year: The fiscal year.
    :param opening: Balance at the start of the year.
    :param opening_entered: ``False`` when nobody entered it yet: the balance of the year before
        goes on, else it is zero.
    :param closing: Balance after everything booked in the year.
    :param lines: Entries of the page, the oldest first.
    :param total: Number of entries in the year.
    :param page: Number of the page, from 1.
    :param pages: Number of pages, at least 1.
    :param drafts: Drafts of the year on the account, they are not part of it.
    """

    money: AccountingMoneyAccount
    year: AccountingFiscalYear
    opening: Decimal
    opening_entered: bool
    closing: Decimal
    lines: Sequence[LedgerLine]
    total: int
    page: int
    pages: int
    drafts: int


def current_year(years: Sequence[AccountingFiscalYear]) -> AccountingFiscalYear | None:
    """Finds the fiscal year the pages show first.

    :param years: Years of the club, the newest first.
    :return: The one of today, else the newest one; ``None`` without any.
    """
    day = today()
    running = (year for year in years if year.starts_on <= day <= year.ends_on)
    return next(running, years[0] if years else None)


def on_account(money_account_id: uuid.UUID) -> ColumnElement[bool]:
    """Builds the condition that an entry moves money on a money account.

    :param money_account_id: The money account.
    :return: Condition on ``AccountingEntry``, also for the target of a transfer.
    """
    entry = AccountingEntry
    return or_(
        entry.money_account_id == money_account_id,
        entry.transfer_money_account_id == money_account_id,
    )


def moved(money_account_id: uuid.UUID) -> ColumnElement[Decimal]:
    """Builds what an entry does to the balance of a money account it is on.

    :param money_account_id: The money account.
    :return: The amount, negative for money out.
    """
    entry = AccountingEntry
    arrives = or_(
        entry.direction == EntryDirection.IN, entry.transfer_money_account_id == money_account_id
    )
    return case((arrives, entry.amount), else_=-entry.amount)


def money_ledger(
    db: Session,
    money: AccountingMoneyAccount,
    year: AccountingFiscalYear,
    page: int = 1,
    page_size: int = LEDGER_PAGE_SIZE,
) -> MoneyLedger:
    """Reads the ledger of a money account.

    :param db: Database session.
    :param money: Money account of the club.
    :param year: Fiscal year of the same club.
    :param page: Page from 1; beyond the last the last is returned.
    :param page_size: Entries per page.
    :return: The ledger with the running balance.
    """
    entry = AccountingEntry
    here, signed = on_account(money.id), moved(money.id)
    booked = (entry.fiscal_year_id == year.id, entry.status == EntryStatus.BOOKED, here)
    total = db.scalar(select(func.count()).select_from(entry).where(*booked)) or 0
    pages = max(1, -(-total // page_size))
    page = min(max(1, page), pages)
    order = (entry.booked_on, entry.number)
    opening, entered = start_balances(db, year).get(money.id, (ZERO, False))
    # The window function runs over the whole year before the page is cut out
    rows = db.execute(
        select(entry, signed, func.sum(signed).over(order_by=order))
        .where(*booked)
        .options(*loaded())
        .order_by(*order)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    drafts = db.scalar(
        select(func.count())
        .select_from(entry)
        .where(
            entry.account_id == money.account_id,
            entry.status == EntryStatus.DRAFT,
            entry.booked_on.between(year.starts_on, year.ends_on),
            here,
        )
    )
    return MoneyLedger(
        money=money,
        year=year,
        opening=opening,
        opening_entered=entered,
        closing=closing_balances(db, year).get(money.id, ZERO),
        lines=[LedgerLine(row, amount, opening + balance) for row, amount, balance in rows],
        total=total,
        page=page,
        pages=pages,
        drafts=drafts or 0,
    )


# ---- start page ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Balance:
    """What lies on a money account today.

    :param money: The money account.
    :param amount: Its balance, with everything booked up to and including today.
    :param upcoming: What is booked for later days already, money in minus money out.
    """

    money: AccountingMoneyAccount
    amount: Decimal
    upcoming: Decimal = ZERO


@dataclass(frozen=True)
class Overview:
    """What the start page of the books shows.

    :param year: Fiscal year of today, else the newest one.
    :param balances: Money accounts with their balance, archived ones only while money lies there
        or is booked for a later day.
    :param sums: Income and expenses booked in that year.
    """

    year: AccountingFiscalYear | None
    balances: Sequence[Balance]
    sums: Sums

    @property
    def total(self) -> Decimal:
        """Adds up the money accounts.

        :return: All balances together.
        """
        return sum((row.amount for row in self.balances), ZERO)

    @property
    def upcoming(self) -> Decimal:
        """Adds up what is booked for later days on the money accounts.

        :return: Money in minus money out; a transfer between two of them does not count.
        """
        return sum((row.upcoming for row in self.balances), ZERO)


def overview(db: Session, account_id: uuid.UUID) -> Overview:
    """Collects the figures of the start page.

    :param db: Database session.
    :param account_id: The account.
    :return: The figures.
    """
    money = AccountingMoneyAccount
    year = current_year(list_years(db, account_id))
    totals = closing_balances(db, year, today()) if year else {}
    later = movements_after(db, account_id, today())
    in_year = [AccountingEntry.fiscal_year_id == year.id] if year else []  # drafts have no year
    return Overview(
        year=year,
        balances=[
            Balance(row, totals.get(row.id, ZERO), later.get(row.id, ZERO))
            for row in db.scalars(
                select(money).where(money.account_id == account_id).order_by(money.name, money.id)
            )
            # Money on an archived account is still there, the total would lack it
            if not row.archived or totals.get(row.id) or later.get(row.id)
        ],
        sums=_sums(db, EntryFilter(), in_year) if year else Sums(),
    )
