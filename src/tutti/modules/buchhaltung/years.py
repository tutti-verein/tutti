# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fiscal years with the opening balances of the money accounts (#692, #693).

Years follow each other without a gap. The opening balance of a year should be the closing balance
of the one before; it is entered nevertheless, because the first year has none and a bank
statement decides. Nothing here commits.
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import ColumnElement, case, func, select
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.db import read_again
from tutti.i18n import _
from tutti.models import (
    AccountingEntry,
    AccountingFiscalYear,
    AccountingMoneyAccount,
    AccountingOpeningBalance,
    EntryDirection,
    EntryStatus,
    FiscalYearStatus,
)
from tutti.modules.buchhaltung import events  # noqa: F401  (registers the change numbers)
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.setup import (
    check_unlocked,
    clean_amount,
    lock_books,
    locked_until,
    settings_of,
)
from tutti.modules.buchhaltung.tax import ZERO


def year_bounds(start_month: int, year: int) -> tuple[date, date]:
    """Computes first and last day of a full fiscal year.

    :param start_month: Month the fiscal year starts with.
    :param year: Calendar year it starts in.
    :return: First and last day.
    """
    starts_on = date(year, start_month, 1)
    return starts_on, date(year + 1, start_month, 1) - timedelta(days=1)


def next_bounds(start_month: int, last: AccountingFiscalYear) -> tuple[date, date]:
    """Computes first and last day of the fiscal year after another one.

    :param start_month: Month a fiscal year starts with from now on.
    :param last: The year before it.
    :return: First and last day. It is a short year when the start month was changed: it ends where
        the first full year begins.
    """
    starts_on = last.ends_on + timedelta(days=1)
    turn = date(starts_on.year, start_month, 1)
    if turn <= starts_on:
        turn = date(starts_on.year + 1, start_month, 1)
    return starts_on, turn - timedelta(days=1)


def _year_name(db: Session, account_id: uuid.UUID, starts_on: date, ends_on: date) -> str:
    """Names a fiscal year; the name is the first part of its document numbers.

    :param db: Database session.
    :param account_id: The account.
    :param starts_on: First day.
    :param ends_on: Last day.
    :return: ``2027``, ``2027-28`` for one over the turn of the year, with a letter when a short
        year has the name already.
    """
    name = str(starts_on.year)
    if ends_on.year != starts_on.year:
        name = f"{name}-{ends_on.year % 100:02d}"
    taken = set(
        db.scalars(
            select(AccountingFiscalYear.name).where(AccountingFiscalYear.account_id == account_id)
        )
    )
    return next(
        each for each in (name, *(name + letter for letter in "bcdefghijkl")) if each not in taken
    )


def create_fiscal_year(
    db: Session, account_id: uuid.UUID, year: int | None = None
) -> AccountingFiscalYear:
    """Opens a fiscal year right before the first or right after the last one.

    :param db: Database session.
    :param account_id: The account.
    :param year: Calendar year it starts in; without one the next year, or the one of today when it
        is the first.
    :return: The new year, flushed.
    :raises AccountingError: When it overlaps with another one, would leave a gap or lies before a
        locked day.
    """
    # Two requests at once must not open overlapping years
    lock_books(db, account_id)
    month = settings_of(db, account_id).fiscal_year_start_month
    present = list_years(db, account_id)
    if not present:
        day = today()
        first = year if year is not None else day.year - (day.month < month)
        starts_on, ends_on = year_bounds(month, first)
    else:
        starts_on, ends_on = next_bounds(month, present[0])
        if year is not None and year != starts_on.year:
            starts_on, ends_on = year_bounds(month, year)
    for other in present:
        if other.starts_on <= ends_on and other.ends_on >= starts_on:
            raise AccountingError(
                _("Der Zeitraum überschneidet sich mit dem Geschäftsjahr %(name)s.")
                % {"name": other.name},
                409,
                "year",
                api_code="already_exists",
            )
    day = timedelta(days=1)
    if present and present[0].ends_on + day != starts_on and ends_on + day != present[-1].starts_on:
        raise AccountingError(
            _("Zwischen den Geschäftsjahren darf keine Lücke bleiben."), 409, "year"
        )
    # A year before the first one would change what the locked months started with
    if present and starts_on < present[-1].starts_on:
        check_unlocked(db, account_id, present[-1].starts_on, "year")
    row = AccountingFiscalYear(
        account_id=account_id,
        name=_year_name(db, account_id, starts_on, ends_on),
        starts_on=starts_on,
        ends_on=ends_on,
    )
    db.add(row)
    db.flush()
    return row


def fiscal_year_on(
    db: Session, account_id: uuid.UUID, day: date, *, lock: bool = False
) -> AccountingFiscalYear | None:
    """Finds the fiscal year of a day.

    :param db: Database session.
    :param account_id: The account.
    :param day: The day.
    :param lock: Locks the row until the end of the transaction, for the next number.
    :return: The year, ``None`` when none is set up for the day.
    """
    query = select(AccountingFiscalYear).where(
        AccountingFiscalYear.account_id == account_id,
        AccountingFiscalYear.starts_on <= day,
        AccountingFiscalYear.ends_on >= day,
    )
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    return db.scalar(query)


def open_year_on(
    db: Session, account_id: uuid.UUID, day: date, *, lock: bool = True
) -> AccountingFiscalYear:
    """Finds the fiscal year of a day for a change and locks it.

    :param db: Database session.
    :param account_id: The account.
    :param day: Day of the entry.
    :param lock: ``False`` only to find out whether something could be entered.
    :return: The year.
    :raises AccountingError: When there is none for the day, it is closed or the day is locked.
    """
    year = fiscal_year_on(db, account_id, day, lock=lock)
    if year is None:
        raise AccountingError(
            _("Für dieses Datum gibt es noch kein Geschäftsjahr."), 409, "booked_on"
        )
    if year.status != FiscalYearStatus.OPEN:
        raise AccountingError(
            _("Das Geschäftsjahr %(name)s ist abgeschlossen.") % {"name": year.name},
            409,
            "booked_on",
            api_code="closed",
        )
    check_unlocked(db, account_id, day, "booked_on")
    return year


def _check_balances_open(db: Session, year: AccountingFiscalYear) -> None:
    """Refuses a change of the opening balances once the first day of the year is locked.

    :param db: Database session.
    :param year: The fiscal year.
    :raises AccountingError: When the year is closed or its start is locked.
    """
    if year.status != FiscalYearStatus.OPEN:
        raise AccountingError(
            _("Das Geschäftsjahr %(name)s ist abgeschlossen.") % {"name": year.name},
            409,
            api_code="closed",
        )
    last = locked_until(db, year.account_id)
    if last is not None and year.starts_on <= last:
        raise AccountingError(
            _("Der Beginn des Geschäftsjahres ist festgeschrieben, die Anfangsbestände bleiben."),
            409,
            api_code="closed",
        )


def set_opening_balance(
    db: Session,
    year: AccountingFiscalYear,
    money_account: AccountingMoneyAccount,
    amount: Decimal,
    field: str = "",
) -> AccountingOpeningBalance:
    """Sets what a money account held at the start of a fiscal year.

    :param db: Database session.
    :param year: The fiscal year.
    :param money_account: Money account of the same club.
    :param amount: Amount in euros, may be negative.
    :param field: Form field a refused amount names, empty for none.
    :return: The balance, flushed.
    :raises AccountingError: For a closed or locked year, a money account of another club or a bad
        amount.
    """
    _check_balances_open(db, year)
    if money_account.account_id != year.account_id:
        raise AccountingError(_("Dieses Geldkonto gibt es nicht."), field="money_account_id")
    row = db.scalar(
        select(AccountingOpeningBalance).where(
            AccountingOpeningBalance.fiscal_year_id == year.id,
            AccountingOpeningBalance.money_account_id == money_account.id,
        )
    )
    if row is None:
        row = AccountingOpeningBalance(
            account_id=year.account_id, fiscal_year_id=year.id, money_account_id=money_account.id
        )
        db.add(row)
    row.amount = clean_amount(amount, negative=True, zero=True, field=field)
    db.flush()
    return row


# ---- list, delete, balances ----------------------------------------------------------------


def list_years(db: Session, account_id: uuid.UUID) -> list[AccountingFiscalYear]:
    """Lists the fiscal years of the club.

    :param db: Database session.
    :param account_id: The account.
    :return: Years, the newest first.
    """
    return list(
        db.scalars(
            select(AccountingFiscalYear)
            .where(AccountingFiscalYear.account_id == account_id)
            .order_by(AccountingFiscalYear.starts_on.desc())
        )
    )


def find_year(db: Session, account_id: uuid.UUID, year_id: uuid.UUID) -> AccountingFiscalYear:
    """Loads a fiscal year of the club.

    :param db: Database session.
    :param account_id: The account.
    :param year_id: Its id.
    :return: The year.
    :raises UnknownObjectError: When the club has none with this id.
    """
    year = db.get(AccountingFiscalYear, year_id)
    if year is None or year.account_id != account_id:
        raise UnknownObjectError
    return year


def delete_year(db: Session, account_id: uuid.UUID, year_id: uuid.UUID) -> None:
    """Deletes a fiscal year without entries, with its opening balances.

    :param db: Database session.
    :param account_id: The account.
    :param year_id: Its id.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When numbers were given out in it, it is closed, its start is locked or
        it lies between others.
    """
    lock_books(db, account_id)
    year = find_year(db, account_id, year_id)
    read_again(db, year)
    if year.last_number or year.status != FiscalYearStatus.OPEN:
        raise AccountingError(
            _("Im Geschäftsjahr %(name)s ist schon gebucht. Es bleibt.") % {"name": year.name},
            409,
            api_code="in_use",
        )
    check_unlocked(db, account_id, year.starts_on)
    years = list_years(db, account_id)
    if year not in (years[0], years[-1]):
        raise AccountingError(_("Zwischen den Geschäftsjahren darf keine Lücke bleiben."), 409)
    for balance in db.scalars(
        select(AccountingOpeningBalance).where(AccountingOpeningBalance.fiscal_year_id == year.id)
    ):
        db.delete(balance)
    db.flush()
    db.delete(year)
    db.flush()


def _moved(db: Session, *entries: ColumnElement[bool]) -> dict[uuid.UUID, Decimal]:
    """Adds up booked entries by money account.

    :param db: Database session.
    :param entries: Which entries count.
    :return: Money in minus money out by money account; without those nothing was booked on.
    """
    entry = AccountingEntry
    booked = [entry.status == EntryStatus.BOOKED, *entries]
    signed = case((entry.direction == EntryDirection.IN, entry.amount), else_=-entry.amount)
    totals: dict[uuid.UUID, Decimal] = {}
    for query in (
        select(entry.money_account_id, func.sum(signed)).where(*booked),
        # A transfer leaves the first account and arrives on the second one
        select(entry.transfer_money_account_id, func.sum(entry.amount)).where(
            *booked, entry.transfer_money_account_id.is_not(None)
        ),
    ):
        for money_account_id, total in db.execute(query.group_by(query.selected_columns[0])):
            totals[money_account_id] = totals.get(money_account_id, ZERO) + total
    return totals


def movements(
    db: Session, year: AccountingFiscalYear, until: date | None = None
) -> dict[uuid.UUID, Decimal]:
    """Adds up what was booked on each money account in a fiscal year.

    :param db: Database session.
    :param year: The year.
    :param until: Last day that counts, ``None`` for the whole year.
    :return: Money in minus money out by money account; without those nothing was booked on.
    """
    booked = [AccountingEntry.fiscal_year_id == year.id]
    if until is not None:
        booked.append(AccountingEntry.booked_on <= until)
    return _moved(db, *booked)


def movements_after(db: Session, account_id: uuid.UUID, day: date) -> dict[uuid.UUID, Decimal]:
    """Adds up what is booked on each money account for later days, in every fiscal year.

    :param db: Database session.
    :param account_id: The account.
    :param day: The last day that does not count.
    :return: Money in minus money out by money account; without those nothing is booked on.
    """
    return _moved(db, AccountingEntry.account_id == account_id, AccountingEntry.booked_on > day)


def opening_balances(db: Session, year: AccountingFiscalYear) -> dict[uuid.UUID, Decimal]:
    """Reads the opening balances of a fiscal year.

    :param db: Database session.
    :param year: The year.
    :return: Amount by money account; without those not entered yet.
    """
    return dict(
        db.execute(
            select(
                AccountingOpeningBalance.money_account_id, AccountingOpeningBalance.amount
            ).where(AccountingOpeningBalance.fiscal_year_id == year.id)
        ).all()
    )


def start_balances(
    db: Session, year: AccountingFiscalYear
) -> dict[uuid.UUID, tuple[Decimal, bool]]:
    """Finds what every money account held at the start of a fiscal year.

    :param db: Database session.
    :param year: The year.
    :return: Amount by money account and whether it was entered. Where it was not, the balance of
        the year before goes on; without both the account is missing.
    """
    entered = opening_balances(db, year)
    found = {money_id: (amount, True) for money_id, amount in entered.items()}
    accounts = set(
        db.scalars(
            select(AccountingMoneyAccount.id).where(
                AccountingMoneyAccount.account_id == year.account_id
            )
        )
    )
    if accounts - entered.keys():
        previous = fiscal_year_on(db, year.account_id, year.starts_on - timedelta(days=1))
        if previous is not None:
            for money_id, amount in closing_balances(db, previous).items():
                found.setdefault(money_id, (amount, False))
    return found


def closing_balances(
    db: Session, year: AccountingFiscalYear, until: date | None = None
) -> dict[uuid.UUID, Decimal]:
    """Computes what every money account holds at the end of a fiscal year.

    :param db: Database session.
    :param year: The year.
    :param until: Last day that counts, ``None`` for the whole year.
    :return: Balance at the start plus movements by money account.
    """
    totals = {money_id: amount for money_id, (amount, _entered) in start_balances(db, year).items()}
    for money_account_id, total in movements(db, year, until).items():
        totals[money_account_id] = totals.get(money_account_id, ZERO) + total
    return totals


@dataclass(frozen=True)
class BalanceRow:
    """The opening balance of a money account in a year.

    :param amount: What is entered, ``None`` while nothing is.
    :param suggestion: Closing balance of the year before, ``None`` without such a year.
    """

    money: AccountingMoneyAccount
    amount: Decimal | None
    suggestion: Decimal | None


def balance_rows(db: Session, year: AccountingFiscalYear) -> list[BalanceRow]:
    """Lists the money accounts with their opening balance and what it should be.

    :param db: Database session.
    :param year: The year.
    :return: Active money accounts, and archived ones with an amount.
    """
    entered = opening_balances(db, year)
    previous = fiscal_year_on(db, year.account_id, year.starts_on - timedelta(days=1))
    expected = closing_balances(db, previous) if previous is not None else None
    accounts = db.scalars(
        select(AccountingMoneyAccount)
        .where(AccountingMoneyAccount.account_id == year.account_id)
        .order_by(AccountingMoneyAccount.name, AccountingMoneyAccount.id)
    )
    return [
        BalanceRow(
            account,
            entered.get(account.id),
            expected.get(account.id, ZERO) if expected is not None else None,
        )
        for account in accounts
        if not account.archived or entered.get(account.id) or (expected or {}).get(account.id)
    ]


def set_opening_balances(
    db: Session, year: AccountingFiscalYear, amounts: Mapping[uuid.UUID, Decimal | None]
) -> None:
    """Sets the opening balances of several money accounts at once.

    :param db: Database session.
    :param year: The year.
    :param amounts: Amount by id of the money account, ``None`` removes it; accounts left out stay.
    :raises AccountingError: For a closed or locked year, an unknown money account or a bad amount,
        which are named by their place (``amount#1``), like the fields of the form.
    :raises ObjectDeletedError: When somebody else deleted the year meanwhile.
    """
    lock_books(db, year.account_id)
    read_again(db, year)
    _check_balances_open(db, year)
    for index, (money_account_id, amount) in enumerate(amounts.items()):
        money = db.get(AccountingMoneyAccount, money_account_id)
        if money is None or money.account_id != year.account_id:
            raise AccountingError(
                _("Dieses Geldkonto gibt es nicht."), field=f"money_account_id#{index}"
            )
        if amount is not None:
            set_opening_balance(db, year, money, amount, f"amount#{index}")
            continue
        row = db.scalar(
            select(AccountingOpeningBalance).where(
                AccountingOpeningBalance.fiscal_year_id == year.id,
                AccountingOpeningBalance.money_account_id == money.id,
            )
        )
        if row is not None:
            db.delete(row)
            db.flush()
