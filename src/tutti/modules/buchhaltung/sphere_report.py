# SPDX-License-Identifier: AGPL-3.0-or-later
"""Income and expenses by the four tax areas of a club (EÜR nach Sphären, #703).

For the tax office and the tax adviser: per area what came in, what went out and the ledger
accounts behind it. The area is that of the **line**, not the usual one of its ledger account,
because an entry may differ from it. Amounts are gross. A purchase the club uses for years counts
in full, like the money that left; the tax adviser writes it off (``SphereReport.assets``). What
only passes through is no part of it.

**Limit of the taxation** (§ 64 Abs. 3 AO). A nonprofit club pays no corporate and trade tax for
its commercial business (wirtschaftlicher Geschäftsbetrieb) while the income of it, VAT included,
does not exceed a limit. It comes from the values of the year (``tax.tax_values``), and the income
of the fiscal year counts (AEAO zu § 64), here for the calendar year it ends in. Above the limit
the **whole** business is liable to tax, not only the part above it. The books cannot tell which
income is no payment for a service, e.g. from the sale of an instrument, so the figure is a warning
and no assessment. An entry of a closed year is taken back by a reversal in the running one, which
lowers the income of the running year as well; ``SphereReport.reversals`` counts them.

Nothing here writes, and nothing here checks rights.
"""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_FLOOR, Decimal
from enum import StrEnum

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session, aliased

from tutti.models import (
    AccountingEntry,
    AccountingEntryLine,
    AccountingFiscalYear,
    AccountingLedgerAccount,
    EntryDirection,
    EntryStatus,
    FiscalYearStatus,
    LedgerKind,
    Sphere,
)
from tutti.modules.buchhaltung.annual_report import count_drafts
from tutti.modules.buchhaltung.ledger_groups import SIDES, side_of
from tutti.modules.buchhaltung.setup import settings_of
from tutti.modules.buchhaltung.tax import ZERO, tax_values

# From this part of the limit on there is a warning
WARN_FROM = Decimal("0.8")


class LimitState(StrEnum):
    """How close the commercial income is to the limit."""

    OK = "ok"
    WARNING = "warning"
    EXCEEDED = "exceeded"


@dataclass(frozen=True)
class CommercialLimit:
    """The limit of § 64 Abs. 3 AO beside the income of the commercial business.

    :param year: Calendar year the limit is that of.
    :param source_year: Calendar year whose limit is used, another one while that of ``year`` is
        not known.
    :param limit: The limit.
    :param income: Gross income of the area ``commercial``.
    """

    year: int
    source_year: int
    limit: Decimal
    income: Decimal

    @property
    def state(self) -> LimitState:
        """Compares income and limit.

        :return: Exceeded only above the limit, as the law says; a warning from 80 percent on.
        """
        if self.income > self.limit:
            return LimitState.EXCEEDED
        return LimitState.WARNING if self.income >= self.limit * WARN_FROM else LimitState.OK

    @property
    def rest(self) -> Decimal:
        """Computes how much is left.

        :return: Limit without the income, negative when it is exceeded.
        """
        return self.limit - self.income

    @property
    def percent(self) -> int:
        """Computes how much of the limit is reached.

        :return: Whole percent, rounded down so it never says more than ``state``.
        """
        share = (self.income * 100 / self.limit).quantize(Decimal(1), ROUND_FLOOR)
        return max(0, int(share))


@dataclass(frozen=True)
class SphereRow:
    """A ledger account in an area.

    :param direction: Income or expense.
    :param amount: Its sum there, positive in the usual case.
    """

    ledger: AccountingLedgerAccount
    direction: EntryDirection
    amount: Decimal


@dataclass(frozen=True)
class SpherePart:
    """An area with its ledger accounts, ``sphere`` is ``None`` for lines without one."""

    sphere: Sphere | None
    rows: Sequence[SphereRow]

    def side(self, direction: EntryDirection) -> Sequence[SphereRow]:
        """Picks the ledger accounts of one side.

        :param direction: Income or expenses.
        :return: They, by number.
        """
        return [row for row in self.rows if row.direction == direction]

    @property
    def income(self) -> Decimal:
        """Adds up the income.

        :return: The sum.
        """
        return sum((row.amount for row in self.side(EntryDirection.IN)), ZERO)

    @property
    def expenses(self) -> Decimal:
        """Adds up the expenses.

        :return: The sum.
        """
        return sum((row.amount for row in self.side(EntryDirection.OUT)), ZERO)

    @property
    def result(self) -> Decimal:
        """Computes what is left.

        :return: Income minus expenses.
        """
        return self.income - self.expenses


@dataclass(frozen=True)
class SphereReport:
    """Income and expenses of a fiscal year by area.

    :param year: The year.
    :param parts: The four areas in their order, also empty ones, then the lines without an area
        if there are any.
    :param assets: Part of the expenses that was spent on things the club uses for years.
    :param transit: What only passed through, money in minus money out.
    :param limit: The limit of the taxation, ``None`` for a club that is not nonprofit.
    :param drafts: Drafts with a day in the year; they do not count yet.
    :param reversals: Entries of the year that take back income or expenses of another year.
    """

    year: AccountingFiscalYear
    parts: Sequence[SpherePart]
    assets: Decimal
    transit: Decimal
    limit: CommercialLimit | None
    drafts: int
    reversals: int

    @property
    def provisional(self) -> bool:
        """Tells whether the figures may still change.

        :return: ``True`` until the year is closed.
        """
        return self.year.status != FiscalYearStatus.CLOSED

    @property
    def income(self) -> Decimal:
        """Adds up the income of all areas.

        :return: The sum.
        """
        return sum((part.income for part in self.parts), ZERO)

    @property
    def expenses(self) -> Decimal:
        """Adds up the expenses of all areas.

        :return: The sum.
        """
        return sum((part.expenses for part in self.parts), ZERO)

    @property
    def result(self) -> Decimal:
        """Computes what is left.

        :return: Income minus expenses.
        """
        return self.income - self.expenses

    @property
    def without_sphere(self) -> SpherePart | None:
        """Finds the lines without an area.

        :return: They, ``None`` when every line has one.
        """
        return next((part for part in self.parts if part.sphere is None), None)


def _signed():  # noqa: ANN202  (a column expression)
    """Builds what a line did to the money.

    :return: Its amount, negative for money out.
    """
    entry, line = AccountingEntry, AccountingEntryLine
    return case((entry.direction == EntryDirection.IN, line.amount), else_=-line.amount)


def _limit(year: AccountingFiscalYear, income: Decimal) -> CommercialLimit:
    """Puts the limit of a fiscal year beside its income.

    :param year: The fiscal year.
    :param income: Gross income of the commercial business.
    :return: Both; a fiscal year over the turn of the year belongs to the one it ends in.
    """
    values = tax_values(year.ends_on.year)
    return CommercialLimit(values.year, values.source_year, values.commercial_limit, income)


def commercial_limit(db: Session, year: AccountingFiscalYear) -> CommercialLimit | None:
    """Compares the commercial income with the limit, for a hint without the whole report.

    :param db: Database session.
    :param year: The fiscal year.
    :return: Both, ``None`` for a club that is not nonprofit.
    """
    if not settings_of(db, year.account_id).nonprofit:
        return None
    entry, line, ledger = AccountingEntry, AccountingEntryLine, AccountingLedgerAccount
    income = db.scalar(
        select(func.sum(_signed()))
        .select_from(line)
        .join(entry, entry.id == line.entry_id)
        .join(ledger, ledger.id == line.ledger_account_id)
        .where(
            entry.account_id == year.account_id,
            entry.fiscal_year_id == year.id,
            entry.status == EntryStatus.BOOKED,
            line.sphere == Sphere.COMMERCIAL,
            ledger.kind == LedgerKind.INCOME,
        )
    )
    return _limit(year, income or ZERO)


def _count_reversals(db: Session, year: AccountingFiscalYear) -> int:
    """Counts the entries of a year that take back one of another year.

    :param db: Database session.
    :param year: The year.
    :return: How many, transfers left out because they are neither income nor expense.
    """
    entry, original = AccountingEntry, aliased(AccountingEntry)
    return (
        db.scalar(
            select(func.count())
            .select_from(entry)
            .join(original, original.id == entry.reversal_of_id)
            .where(
                entry.account_id == year.account_id,
                entry.fiscal_year_id == year.id,
                entry.status == EntryStatus.BOOKED,
                entry.direction != EntryDirection.TRANSFER,
                original.fiscal_year_id != year.id,
            )
        )
        or 0
    )


def sphere_report(db: Session, year: AccountingFiscalYear) -> SphereReport:
    """Adds up the booked entries of a fiscal year by area.

    :param db: Database session.
    :param year: The year.
    :return: The report.
    """
    entry, line, ledger = AccountingEntry, AccountingEntryLine, AccountingLedgerAccount
    sums = (
        select(line.sphere, line.ledger_account_id, func.sum(_signed()).label("amount"))
        .join(entry, entry.id == line.entry_id)
        .where(
            entry.account_id == year.account_id,
            entry.fiscal_year_id == year.id,
            entry.status == EntryStatus.BOOKED,
        )
        .group_by(line.sphere, line.ledger_account_id)
        .subquery()
    )
    found: dict[Sphere | None, list[SphereRow]] = defaultdict(list)
    transit = assets = ZERO
    for sphere, amount, account in db.execute(
        select(sums.c.sphere, sums.c.amount, ledger)
        .join(ledger, ledger.id == sums.c.ledger_account_id)
        .order_by(ledger.number)
    ):
        side = side_of(account.kind)
        if side is None:
            transit += amount
            continue
        amount = amount if side == EntryDirection.IN else ZERO - amount
        if account.kind == LedgerKind.ASSET:
            assets += amount
        found[sphere].append(SphereRow(account, side, amount))
    order: list[Sphere | None] = [*Sphere, *([None] if None in found else [])]
    parts = [
        SpherePart(sphere, sorted(found[sphere], key=lambda row: SIDES.index(row.direction)))
        for sphere in order
    ]
    commercial = next(part for part in parts if part.sphere == Sphere.COMMERCIAL)
    nonprofit = settings_of(db, year.account_id).nonprofit
    return SphereReport(
        year=year,
        parts=parts,
        assets=assets,
        transit=transit,
        limit=_limit(year, commercial.income) if nonprofit else None,
        drafts=count_drafts(db, year),
        reversals=_count_reversals(db, year),
    )
