# SPDX-License-Identifier: AGPL-3.0-or-later
"""The report for the general assembly (Kassenbericht, #703).

What lay on every money account at the start of a fiscal year, what came in and went out by groups
of ledger accounts, and what lay there at the end, each beside the year before. Only booked entries
count. Amounts are gross, the money that moved, and the sides follow the kind of the ledger account
like in the budget (``ledger_groups.side_of``): a fee kept back is an expense, a refund lowers one.
So the report always closes: start plus income minus expenses plus what only passed through is the
end (``AnnualReport.closing``).

The order is always that of the groups today, also for a closed year. Nothing here writes, and
nothing here checks rights.
"""

import uuid
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.models import (
    AccountingCostCenter,
    AccountingEntry,
    AccountingFiscalYear,
    AccountingLedgerAccount,
    AccountingLedgerGroup,
    AccountingMoneyAccount,
    EntryDirection,
    EntryStatus,
    FiscalYearStatus,
)
from tutti.modules.buchhaltung.budget_report import booked_lines, center_key
from tutti.modules.buchhaltung.ledger_groups import side_of
from tutti.modules.buchhaltung.tax import ZERO
from tutti.modules.buchhaltung.years import fiscal_year_on, movements, start_balances

# Sums of the lines by cost center and ledger account, see ``booked_lines``
Booked = Mapping[tuple[uuid.UUID | None, uuid.UUID], Decimal]


@dataclass(frozen=True)
class LedgerAmount:
    """A ledger account in the report.

    :param amount: Income or expense of the year, positive in the usual case.
    :param previous: The same of the year before, ``None`` without such a year.
    """

    ledger: AccountingLedgerAccount
    amount: Decimal
    previous: Decimal | None


@dataclass(frozen=True)
class GroupAmount:
    """A group of ledger accounts, ``group`` is ``None`` for the accounts without one."""

    group: AccountingLedgerGroup | None
    rows: Sequence[LedgerAmount]
    amount: Decimal
    previous: Decimal | None


@dataclass(frozen=True)
class ReportSide:
    """Income or expenses with their groups."""

    direction: EntryDirection
    groups: Sequence[GroupAmount]
    amount: Decimal
    previous: Decimal | None


@dataclass(frozen=True)
class MoneyRow:
    """A money account from the first to the last day of the year.

    :param opening: What lay there at the start.
    :param change: Money in minus money out, transfers between two accounts included.
    """

    money: AccountingMoneyAccount
    opening: Decimal
    change: Decimal

    @property
    def closing(self) -> Decimal:
        """Computes what lies there at the end.

        :return: Start plus change.
        """
        return self.opening + self.change


@dataclass(frozen=True)
class CenterAmount:
    """A cost center, ``center`` is ``None`` for what names none.

    :param previous_result: Income minus expenses of the year before, ``None`` without such a year.
    """

    center: AccountingCostCenter | None
    income: Decimal
    expenses: Decimal
    previous_result: Decimal | None

    @property
    def result(self) -> Decimal:
        """Computes what is left.

        :return: Income minus expenses.
        """
        return self.income - self.expenses


@dataclass(frozen=True)
class AnnualReport:
    """The report of a fiscal year.

    :param year: The year.
    :param previous: The year before, ``None`` when the books start with this one.
    :param money: Money accounts with a balance or a movement.
    :param transit: What only passed through, money in minus money out.
    :param previous_transit: The same of the year before.
    :param centers: Cost centers with income or expenses in one of the two years.
    :param drafts: Drafts with a day in the year; they do not count yet.
    """

    year: AccountingFiscalYear
    previous: AccountingFiscalYear | None
    money: Sequence[MoneyRow]
    income: ReportSide
    expenses: ReportSide
    transit: Decimal
    previous_transit: Decimal | None
    centers: Sequence[CenterAmount]
    drafts: int

    @property
    def provisional(self) -> bool:
        """Tells whether the figures may still change.

        :return: ``True`` until the year is closed.
        """
        return self.year.status != FiscalYearStatus.CLOSED

    @property
    def opening(self) -> Decimal:
        """Adds up what lay on all money accounts at the start.

        :return: The sum.
        """
        return sum((row.opening for row in self.money), ZERO)

    @property
    def closing(self) -> Decimal:
        """Adds up what lies on all money accounts at the end.

        :return: The sum.
        """
        return sum((row.closing for row in self.money), ZERO)

    @property
    def result(self) -> Decimal:
        """Computes what is left of the income.

        :return: Income minus expenses.
        """
        return self.income.amount - self.expenses.amount

    @property
    def previous_result(self) -> Decimal | None:
        """Computes the same for the year before.

        :return: Income minus expenses, ``None`` without such a year.
        """
        if self.income.previous is None or self.expenses.previous is None:
            return None
        return self.income.previous - self.expenses.previous

    @property
    def empty(self) -> bool:
        """Tells whether there is nothing to report.

        :return: ``True`` without any balance and any entry.
        """
        return not (
            self.money or self.income.groups or self.expenses.groups or self.transit or self.centers
        )


def count_drafts(db: Session, year: AccountingFiscalYear) -> int:
    """Counts the drafts that will belong to a fiscal year.

    :param db: Database session.
    :param year: The year.
    :return: Drafts with a day in it; a draft has no year of its own yet.
    """
    entry = AccountingEntry
    return (
        db.scalar(
            select(func.count())
            .select_from(entry)
            .where(
                entry.account_id == year.account_id,
                entry.status == EntryStatus.DRAFT,
                entry.booked_on.between(year.starts_on, year.ends_on),
            )
        )
        or 0
    )


def _money_rows(db: Session, year: AccountingFiscalYear) -> list[MoneyRow]:
    """Lists the money accounts with their balances.

    :param db: Database session.
    :param year: The year.
    :return: Accounts by name; an archived one only while there is something to tell.
    """
    opening = start_balances(db, year)
    moved = movements(db, year)
    money = AccountingMoneyAccount
    rows = [
        MoneyRow(row, opening.get(row.id, (ZERO, False))[0], moved.get(row.id, ZERO))
        for row in db.scalars(
            select(money).where(money.account_id == year.account_id).order_by(money.name, money.id)
        )
    ]
    return [row for row in rows if not row.money.archived or row.opening or row.change]


def _by_ledger(booked: Booked) -> dict[uuid.UUID, Decimal]:
    """Adds up the cost centers.

    :param booked: Sums by cost center and ledger account.
    :return: Money in minus money out by ledger account.
    """
    found: dict[uuid.UUID, Decimal] = defaultdict(lambda: ZERO)
    for (_center, ledger_id), amount in booked.items():
        found[ledger_id] += amount
    return found


def _side(
    direction: EntryDirection,
    ledgers: Sequence[AccountingLedgerAccount],
    groups: Mapping[uuid.UUID, AccountingLedgerGroup],
    now: Mapping[uuid.UUID, Decimal],
    before: Mapping[uuid.UUID, Decimal] | None,
) -> ReportSide:
    """Builds income or expenses.

    :param direction: The side.
    :param ledgers: Ledger accounts with an entry in one of the two years, by number.
    :param groups: All groups by id.
    :param now: Money in minus money out of the year by ledger account.
    :param before: The same of the year before, ``None`` without such a year.
    :return: Groups in their order, the accounts without a group last.
    """

    def turned(amount: Decimal) -> Decimal:
        """Turns an amount so it is positive in the usual case.

        :param amount: Money in minus money out.
        :return: The income or expense; subtracted, because ``-ZERO`` would read as minus zero.
        """
        return amount if direction == EntryDirection.IN else ZERO - amount

    rows: dict[uuid.UUID | None, list[LedgerAmount]] = defaultdict(list)
    for ledger in ledgers:
        if side_of(ledger.kind) == direction:
            amount = turned(now.get(ledger.id, ZERO))
            previous = None if before is None else turned(before.get(ledger.id, ZERO))
            rows[ledger.ledger_group_id].append(LedgerAmount(ledger, amount, previous))

    def total(parts: Sequence[LedgerAmount | GroupAmount]) -> tuple[Decimal, Decimal | None]:
        """Adds up both years.

        :param parts: Accounts or groups.
        :return: Sum of the year and of the year before.
        """
        previous = None if before is None else sum((part.previous or ZERO for part in parts), ZERO)
        return sum((part.amount for part in parts), ZERO), previous

    found = [
        GroupAmount(groups.get(key) if key else None, part, *total(part))
        for key, part in rows.items()
    ]
    found.sort(key=lambda row: (row.group is None, row.group.position if row.group else 0))
    return ReportSide(direction, found, *total(found))


def _center_rows(
    centers: Mapping[uuid.UUID | None, AccountingCostCenter | None],
    ledgers: Mapping[uuid.UUID, AccountingLedgerAccount],
    now: Booked,
    before: Booked | None,
) -> list[CenterAmount]:
    """Adds up income and expenses of every cost center.

    :param centers: Cost centers by id, ``None`` for what names none.
    :param ledgers: Ledger accounts by id.
    :param now: Sums of the year.
    :param before: Sums of the year before, ``None`` without such a year.
    :return: Cost centers in the order of the budget.
    """

    def sums(booked: Booked) -> dict[uuid.UUID | None, tuple[Decimal, Decimal]]:
        """Adds up one year.

        :param booked: Its sums by cost center and ledger account.
        :return: Income and expenses by cost center, without what only passed through.
        """
        found: dict[uuid.UUID | None, tuple[Decimal, Decimal]] = {}
        for (place, ledger_id), amount in booked.items():
            side = side_of(ledgers[ledger_id].kind)
            if side is None:
                continue
            income, expenses = found.get(place, (ZERO, ZERO))
            if side == EntryDirection.IN:
                income += amount
            else:
                expenses -= amount
            found[place] = (income, expenses)
        return found

    current, earlier = sums(now), sums(before or {})
    rows = []
    for place in current.keys() | earlier.keys():
        income, expenses = current.get(place, (ZERO, ZERO))
        old_income, old_expenses = earlier.get(place, (ZERO, ZERO))
        previous = None if before is None else old_income - old_expenses
        rows.append(CenterAmount(centers[place], income, expenses, previous))
    return sorted(rows, key=lambda row: center_key(row.center))


def annual_report(db: Session, year: AccountingFiscalYear) -> AnnualReport:
    """Builds the report of a fiscal year.

    :param db: Database session.
    :param year: The year.
    :return: The report.
    """
    account_id = year.account_id
    previous = fiscal_year_on(db, account_id, year.starts_on - timedelta(days=1))
    now = booked_lines(db, account_id, year.starts_on, year.ends_on)
    before = (
        booked_lines(db, account_id, previous.starts_on, previous.ends_on) if previous else None
    )
    ledger, group, center = AccountingLedgerAccount, AccountingLedgerGroup, AccountingCostCenter
    used = {ledger_id for _center, ledger_id in (*now, *(before or {}))}
    ledgers = list(
        db.scalars(select(ledger).where(ledger.account_id == account_id).order_by(ledger.number))
    )
    ledgers = [row for row in ledgers if row.id in used]
    groups = {
        row.id: row for row in db.scalars(select(group).where(group.account_id == account_id))
    }
    centers: dict[uuid.UUID | None, AccountingCostCenter | None] = {
        row.id: row for row in db.scalars(select(center).where(center.account_id == account_id))
    }
    centers[None] = None
    totals = _by_ledger(now)
    earlier = None if before is None else _by_ledger(before)

    def passed(amounts: Mapping[uuid.UUID, Decimal]) -> Decimal:
        """Adds up what only passed through.

        :param amounts: Sums by ledger account.
        :return: Money in minus money out.
        """
        return sum(
            (amounts.get(row.id, ZERO) for row in ledgers if side_of(row.kind) is None), ZERO
        )

    return AnnualReport(
        year=year,
        previous=previous,
        money=_money_rows(db, year),
        income=_side(EntryDirection.IN, ledgers, groups, totals, earlier),
        expenses=_side(EntryDirection.OUT, ledgers, groups, totals, earlier),
        transit=passed(totals),
        previous_transit=None if earlier is None else passed(earlier),
        centers=_center_rows(centers, {row.id: row for row in ledgers}, now, before),
        drafts=count_drafts(db, year),
    )
