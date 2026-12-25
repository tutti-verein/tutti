# SPDX-License-Identifier: AGPL-3.0-or-later
"""Plan and actual of a fiscal year per cost center (#701).

The actual amounts are the lines of the booked entries, drafts do not count. A line belongs to
exactly one place: to the plan of its ledger account in its cost center, else to the plan of the
group of the account there, else it is listed as not planned. So nothing counts twice and the sums
of a cost center are those of its entries. What is income or an expense follows from the kind of the
ledger account: money that comes back on an expense lowers the expense. Amounts are gross, the
money that moved. What only passes through is no part of a budget and shown next to it.

A project may go over the turn of a year, so ``project_budget`` adds up all years and also names
what is not booked yet, e.g. a cash register that was just closed.

Nothing here writes, and nothing here checks rights: who may only see totals gets
``BudgetReport.totals_only``.
"""

import uuid
from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session, joinedload

from tutti.i18n import _
from tutti.models import (
    AccountingBudgetLine,
    AccountingCostCenter,
    AccountingEntry,
    AccountingEntryLine,
    AccountingFiscalYear,
    AccountingLedgerAccount,
    AccountingLedgerGroup,
    AccountingProposal,
    AccountingProposalLine,
    CostCenterKind,
    EntryDirection,
    EntryStatus,
    PlanningProject,
    ProposalStatus,
)
from tutti.modules.buchhaltung.budget_figures import Figure
from tutti.modules.buchhaltung.cost_centers import project_center
from tutti.modules.buchhaltung.errors import AccountingError
from tutti.modules.buchhaltung.ledger_groups import SIDES, side_of
from tutti.modules.buchhaltung.tax import ZERO
from tutti.project_links.kinds import ProjectBudget

# Cost centers in the order of the setup, what names none comes last
CENTER_ORDER = {CostCenterKind.GROUP: 0, CostCenterKind.PROJECT: 1, CostCenterKind.CUSTOM: 2}


@dataclass(frozen=True)
class BudgetRow:
    """A ledger account or a group of them in a cost center.

    :param ledger: The account, ``None`` for a row of a group.
    :param group: The group a plan names, ``None`` for a row of an account.
    :param line: The plan, ``None`` for an account that was not planned.
    :param figure: Plan and actual.
    """

    ledger: AccountingLedgerAccount | None
    group: AccountingLedgerGroup | None
    line: AccountingBudgetLine | None
    figure: Figure


@dataclass(frozen=True)
class CenterBudget:
    """A cost center in the comparison.

    :param center: The cost center, ``None`` for what names none.
    :param rows: Income first, in the order of the groups and numbers.
    :param income: Sum of the income.
    :param expenses: Sum of the expenses.
    :param transit: What only passed through, money in minus money out.
    """

    center: AccountingCostCenter | None
    rows: Sequence[BudgetRow]
    income: Figure
    expenses: Figure
    transit: Decimal


@dataclass(frozen=True)
class BudgetReport:
    """Plan and actual of a fiscal year.

    :param year: The year.
    :param starts_on: First day of the entries that count.
    :param ends_on: Last day of the entries that count.
    :param centers: Cost centers with a plan or an entry.
    :param income: Sum of the income of the listed cost centers.
    :param expenses: Sum of their expenses.
    :param transit: What only passed through there.
    """

    year: AccountingFiscalYear
    starts_on: date
    ends_on: date
    centers: Sequence[CenterBudget]
    income: Figure
    expenses: Figure
    transit: Decimal

    @property
    def whole_year(self) -> bool:
        """Tells whether the entries of the whole year count.

        :return: ``False`` for a part of the year.
        """
        return (self.starts_on, self.ends_on) == (self.year.starts_on, self.year.ends_on)

    def totals_only(self) -> "BudgetReport":
        """Leaves out the ledger accounts, for who may see a budget but not the books.

        :return: The same report with the sums of every cost center only.
        """
        return replace(self, centers=[replace(center, rows=()) for center in self.centers])

    def only(self, places: Collection[uuid.UUID | None]) -> "BudgetReport":
        """Keeps some cost centers and adds up the sums of those.

        :param places: Ids of the cost centers, ``None`` for what names none.
        :return: The smaller report.
        """
        found = [row for row in self.centers if (row.center.id if row.center else None) in places]
        return replace(
            self,
            centers=found,
            income=_total(EntryDirection.IN, [row.income for row in found]),
            expenses=_total(EntryDirection.OUT, [row.expenses for row in found]),
            transit=sum((row.transit for row in found), ZERO),
        )


def _total(direction: EntryDirection, figures: Sequence[Figure]) -> Figure:
    """Adds up the figures of one side.

    :param direction: The side.
    :param figures: Figures of both sides.
    :return: The sum; without any plan nothing is planned.
    """
    mine = [figure for figure in figures if figure.direction == direction]
    plans = [figure.planned for figure in mine if figure.planned is not None]
    return Figure(
        direction,
        sum(plans, ZERO) if plans else None,
        sum((figure.actual for figure in mine), ZERO),
    )


def booked_lines(
    db: Session,
    account_id: uuid.UUID,
    starts_on: date,
    ends_on: date,
    center_id: uuid.UUID | None = None,
) -> dict[tuple[uuid.UUID | None, uuid.UUID], Decimal]:
    """Adds up the lines of the booked entries of a period.

    :param db: Database session.
    :param account_id: The account.
    :param starts_on: First day of the payment.
    :param ends_on: Last day of the payment.
    :param center_id: Only this cost center, ``None`` for all.
    :return: Money in minus money out by cost center and ledger account.
    """
    entry, line = AccountingEntry, AccountingEntryLine
    signed = case((entry.direction == EntryDirection.IN, line.amount), else_=-line.amount)
    query = (
        select(line.cost_center_id, line.ledger_account_id, func.sum(signed))
        .join(entry, entry.id == line.entry_id)
        .where(
            entry.account_id == account_id,
            entry.status == EntryStatus.BOOKED,
            entry.booked_on.between(starts_on, ends_on),
        )
        .group_by(line.cost_center_id, line.ledger_account_id)
    )
    if center_id is not None:
        query = query.where(line.cost_center_id == center_id)
    return {(center, ledger): amount for center, ledger, amount in db.execute(query)}


def plan_lines(
    db: Session, account_id: uuid.UUID, year_id: uuid.UUID
) -> list[AccountingBudgetLine]:
    """Loads the plans of a fiscal year with everything they name.

    :param db: Database session.
    :param account_id: The account.
    :param year_id: The year.
    :return: The plans, not sorted.
    """
    line = AccountingBudgetLine
    return list(
        db.scalars(
            select(line)
            .where(line.account_id == account_id, line.fiscal_year_id == year_id)
            .options(
                joinedload(line.ledger_account),
                joinedload(line.ledger_group),
                joinedload(line.cost_center),
            )
            .execution_options(populate_existing=True)
        )
    )


def side_of_line(line: AccountingBudgetLine) -> EntryDirection:
    """Tells whether a plan is about income or expenses.

    :param line: The plan with its account or group loaded.
    :return: The side.
    """
    if line.ledger_group is not None:
        return line.ledger_group.direction
    assert line.ledger_account is not None
    return side_of(line.ledger_account.kind) or EntryDirection.OUT


def center_key(center: AccountingCostCenter | None) -> tuple[int, str, str]:
    """Builds the sort key of a cost center.

    :param center: The cost center, ``None`` for what names none.
    :return: Groups, projects, custom ones by name, then what names none.
    """
    if center is None:
        return (len(CENTER_ORDER), "", "")
    return (CENTER_ORDER[center.kind], center.name.casefold(), center.code)


def row_key(
    direction: EntryDirection,
    ledger: AccountingLedgerAccount | None,
    group: AccountingLedgerGroup | None,
) -> tuple[int, int, str]:
    """Builds the sort key of a row within a cost center.

    :param direction: Its side.
    :param ledger: The ledger account, ``None`` for a group.
    :param group: The group itself or the one of the account.
    :return: Side, place of the group and number; a group stands before its accounts.
    """
    place = group.position if group is not None else 32767
    return (SIDES.index(direction), place, ledger.number if ledger is not None else "")


def budget_report(
    db: Session,
    year: AccountingFiscalYear,
    *,
    starts_on: date | None = None,
    ends_on: date | None = None,
) -> BudgetReport:
    """Compares the plan of a fiscal year with its entries.

    :param db: Database session.
    :param year: The year.
    :param starts_on: First day of the entries that count, ``None`` for the first of the year.
    :param ends_on: Last day of the entries that count, ``None`` for the last of the year.
    :return: The report; the plan is always that of the whole year.
    :raises AccountingError: When the period is not within the year.
    """
    first, last = starts_on or year.starts_on, ends_on or year.ends_on
    if not year.starts_on <= first <= last <= year.ends_on:
        raise AccountingError(
            _("Der Zeitraum muss im Geschäftsjahr %(name)s liegen.") % {"name": year.name},
            field="starts_on",
        )
    account_id = year.account_id
    plans = plan_lines(db, account_id, year.id)
    booked = booked_lines(db, account_id, first, last)
    ledgers = {
        row.id: row
        for row in db.scalars(
            select(AccountingLedgerAccount).where(AccountingLedgerAccount.account_id == account_id)
        )
    }
    groups = {
        row.id: row
        for row in db.scalars(
            select(AccountingLedgerGroup).where(AccountingLedgerGroup.account_id == account_id)
        )
    }
    centers: dict[uuid.UUID | None, AccountingCostCenter | None] = {
        row.id: row
        for row in db.scalars(
            select(AccountingCostCenter).where(AccountingCostCenter.account_id == account_id)
        )
    }
    centers[None] = None
    by_target = {
        (line.cost_center_id, line.ledger_account_id or line.ledger_group_id): line
        for line in plans
    }
    actual: dict[uuid.UUID, Decimal] = defaultdict(lambda: ZERO)
    transit: dict[uuid.UUID | None, Decimal] = defaultdict(lambda: ZERO)
    rows: dict[uuid.UUID | None, list[BudgetRow]] = defaultdict(list)
    for (place, ledger_id), amount in booked.items():
        ledger = ledgers[ledger_id]
        side = side_of(ledger.kind)
        if side is None:
            transit[place] += amount
            continue
        amount = amount if side == EntryDirection.IN else -amount
        line = by_target.get((place, ledger_id)) or by_target.get((place, ledger.ledger_group_id))
        if line is None:
            rows[place].append(BudgetRow(ledger, None, None, Figure(side, None, amount)))
        else:
            actual[line.id] += amount
    for line in plans:
        figure = Figure(side_of_line(line), line.amount, actual[line.id])
        rows[line.cost_center_id].append(
            BudgetRow(line.ledger_account, line.ledger_group, line, figure)
        )

    def order(row: BudgetRow) -> tuple[int, int, str]:
        """Builds the sort key of a row.

        :param row: The row.
        :return: See ``row_key``.
        """
        group = row.group
        if group is None and row.ledger is not None and row.ledger.ledger_group_id is not None:
            group = groups[row.ledger.ledger_group_id]
        return row_key(row.figure.direction, row.ledger, group)

    found = [
        CenterBudget(
            center=centers[place],
            rows=sorted(rows[place], key=order),
            income=_total(EntryDirection.IN, [row.figure for row in rows[place]]),
            expenses=_total(EntryDirection.OUT, [row.figure for row in rows[place]]),
            transit=transit[place],
        )
        for place in sorted(
            {*rows, *(key for key, amount in transit.items() if amount)},
            key=lambda key: center_key(centers[key]),
        )
    ]
    return BudgetReport(
        year=year,
        starts_on=first,
        ends_on=last,
        centers=found,
        income=_total(EntryDirection.IN, [center.income for center in found]),
        expenses=_total(EntryDirection.OUT, [center.expenses for center in found]),
        transit=sum((center.transit for center in found), ZERO),
    )


# ---- one project ---------------------------------------------------------------------------


def _by_side(
    amounts: Mapping[uuid.UUID | None, Decimal],
    ledgers: Mapping[uuid.UUID, AccountingLedgerAccount],
) -> dict[EntryDirection, Decimal]:
    """Splits signed amounts into income and expenses.

    :param amounts: Money in minus money out by ledger account, ``None`` for an unknown one.
    :param ledgers: The ledger accounts.
    :return: Amount by side; what only passes through is left out.
    """
    sums = dict.fromkeys(SIDES, ZERO)
    for ledger_id, amount in amounts.items():
        if ledger_id is not None:
            side = side_of(ledgers[ledger_id].kind)
        else:
            side = EntryDirection.IN if amount > 0 else EntryDirection.OUT
        if side is not None:
            sums[side] += amount if side == EntryDirection.IN else -amount
    return sums


def project_budget(db: Session, project: PlanningProject) -> ProjectBudget | None:
    """Adds up plan, actual and what is not booked yet of a project, over all fiscal years.

    :param db: Database session.
    :param project: The project.
    :return: Sums, never a ledger account or an entry; ``None`` when it is no cost center.
    """
    center = project_center(db, project)
    if center is None or center.archived:
        return None
    account_id, line = center.account_id, AccountingBudgetLine
    planned: dict[EntryDirection, Decimal | None] = dict.fromkeys(SIDES)
    for plan in db.scalars(
        select(line)
        .where(line.account_id == account_id, line.cost_center_id == center.id)
        .options(joinedload(line.ledger_account), joinedload(line.ledger_group))
    ):
        side = side_of_line(plan)
        planned[side] = (planned[side] or ZERO) + plan.amount
    ledgers = {
        row.id: row
        for row in db.scalars(
            select(AccountingLedgerAccount).where(AccountingLedgerAccount.account_id == account_id)
        )
    }
    booked: dict[uuid.UUID | None, Decimal] = {
        ledger_id: amount
        for (_center, ledger_id), amount in booked_lines(
            db, account_id, date.min, date.max, center.id
        ).items()
    }
    actual = _by_side(booked, ledgers)
    waiting = [
        _by_side(amounts, ledgers)
        for amounts in (_waiting_drafts(db, center), *_waiting_proposals(db, center))
    ]
    return ProjectBudget(
        planned_income=planned[EntryDirection.IN],
        planned_expenses=planned[EntryDirection.OUT],
        income=actual[EntryDirection.IN],
        expenses=actual[EntryDirection.OUT],
        open_income=sum((sums[EntryDirection.IN] for sums in waiting), ZERO),
        open_expenses=sum((sums[EntryDirection.OUT] for sums in waiting), ZERO),
    )


def _waiting_drafts(db: Session, center: AccountingCostCenter) -> dict[uuid.UUID | None, Decimal]:
    """Adds up the lines of the drafts of a cost center.

    :param db: Database session.
    :param center: The cost center.
    :return: Money in minus money out by ledger account.
    """
    entry, line = AccountingEntry, AccountingEntryLine
    signed = case((entry.direction == EntryDirection.IN, line.amount), else_=-line.amount)
    rows = db.execute(
        select(line.ledger_account_id, func.sum(signed))
        .join(entry, entry.id == line.entry_id)
        .where(
            entry.account_id == center.account_id,
            entry.status == EntryStatus.DRAFT,
            line.cost_center_id == center.id,
        )
        .group_by(line.ledger_account_id)
    )
    return {ledger_id: amount for ledger_id, amount in rows}


def _waiting_proposals(
    db: Session, center: AccountingCostCenter
) -> list[dict[uuid.UUID | None, Decimal]]:
    """Adds up the lines of the open proposals of a cost center.

    :param db: Database session.
    :param center: The cost center.
    :return: Money in and money out apart, each by ledger account: a line without an account is
        income when money comes in.
    """
    proposal, line = AccountingProposal, AccountingProposalLine
    signed = case((proposal.direction == EntryDirection.IN, line.amount), else_=-line.amount)
    # One object for both places: as two, their parameters differ and Postgres refuses the group
    comes_in = signed > 0
    rows = db.execute(
        select(line.ledger_account_id, comes_in, func.sum(signed))
        .join(proposal, proposal.id == line.proposal_id)
        .where(
            proposal.account_id == center.account_id,
            proposal.status == ProposalStatus.OPEN,
            proposal.withdrawn.is_(False),
            line.cost_center_id == center.id,
        )
        .group_by(line.ledger_account_id, comes_in)
    ).all()
    return [
        {ledger_id: amount for ledger_id, arrives, amount in rows if arrives == side}
        for side in (True, False)
    ]
