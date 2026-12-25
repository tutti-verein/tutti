# SPDX-License-Identifier: AGPL-3.0-or-later
"""Planning the budget of a fiscal year (#701).

A plan names a ledger account or a group of them (decided on 22.12.2026), a cost center or
none, and an amount for the whole year. A year starts with the plan or the actual amounts of the
year before (``take_over``). The plan of a closed year stays as it is, and so do the sums per cost
center in the comparison (``budget_report.py``). Which account belongs to which group is always the
grouping of today: an account that moves takes its entries of closed years along, there as an
account that was not planned. Nothing here commits, the caller has checked the rights in the
leading group.
"""

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.error_codes import coded
from tutti.i18n import _
from tutti.models import (
    AccountingBudgetLine,
    AccountingCostCenter,
    AccountingFiscalYear,
    AccountingLedgerAccount,
    AccountingLedgerGroup,
    CostCenterKind,
    EntryDirection,
    FiscalYearStatus,
)
from tutti.modules.buchhaltung.budget_figures import Figure
from tutti.modules.buchhaltung.budget_report import (
    BudgetRow,
    budget_report,
    center_key,
    plan_lines,
    row_key,
    side_of_line,
)
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.ledger_groups import side_of
from tutti.modules.buchhaltung.setup import clean_amount, lock_books
from tutti.modules.buchhaltung.tax import ZERO
from tutti.modules.buchhaltung.years import find_year, fiscal_year_on

# Longest note of a plan, as the column holds it
NOTE_LENGTH = 200
# Most plans of a year; every ledger account of a large club in several cost centers fits
MAX_LINES = 1000


class BudgetSource(StrEnum):
    """What a new budget starts with."""

    PLAN = "plan"
    ACTUAL = "actual"


# ---- reading -------------------------------------------------------------------------------


@dataclass(frozen=True)
class CenterPlan:
    """The plans of a cost center.

    :param center: The cost center, ``None`` for plans that name none.
    :param lines: Plans, income first, in the order of the groups and numbers.
    :param income: Sum of the planned income.
    :param expenses: Sum of the planned expenses.
    """

    center: AccountingCostCenter | None
    lines: Sequence[AccountingBudgetLine]
    income: Decimal
    expenses: Decimal


@dataclass(frozen=True)
class Budget:
    """The plan of a fiscal year.

    :param year: The year.
    :param previous: The year before, ``None`` without one.
    :param centers: Cost centers with a plan.
    """

    year: AccountingFiscalYear
    previous: AccountingFiscalYear | None
    centers: Sequence[CenterPlan]

    @property
    def editable(self) -> bool:
        """Tells whether the plan may still change.

        :return: ``False`` once the year is closed.
        """
        return self.year.status != FiscalYearStatus.CLOSED

    @property
    def income(self) -> Decimal:
        """Adds up the planned income.

        :return: The sum of all cost centers.
        """
        return sum((center.income for center in self.centers), ZERO)

    @property
    def expenses(self) -> Decimal:
        """Adds up the planned expenses.

        :return: The sum of all cost centers.
        """
        return sum((center.expenses for center in self.centers), ZERO)


def _sum(lines: Sequence[AccountingBudgetLine], direction: EntryDirection) -> Decimal:
    """Adds up the plans of one side.

    :param lines: The plans.
    :param direction: The side.
    :return: The sum.
    """
    return sum((line.amount for line in lines if side_of_line(line) == direction), ZERO)


def previous_year(db: Session, year: AccountingFiscalYear) -> AccountingFiscalYear | None:
    """Finds the fiscal year before another one.

    :param db: Database session.
    :param year: The year.
    :return: The year before, ``None`` without one.
    """
    return fiscal_year_on(db, year.account_id, year.starts_on - timedelta(days=1))


def read_budget(db: Session, year: AccountingFiscalYear) -> Budget:
    """Reads the plan of a fiscal year, by cost center.

    :param db: Database session.
    :param year: The year.
    :return: The plan.
    """
    groups = {
        row.id: row
        for row in db.scalars(
            select(AccountingLedgerGroup).where(AccountingLedgerGroup.account_id == year.account_id)
        )
    }
    found: dict[uuid.UUID | None, list[AccountingBudgetLine]] = {}
    for line in plan_lines(db, year.account_id, year.id):
        found.setdefault(line.cost_center_id, []).append(line)

    def order(line: AccountingBudgetLine) -> tuple[int, int, str]:
        """Builds the sort key of a plan.

        :param line: The plan.
        :return: See ``budget_report.row_key``.
        """
        ledger, group = line.ledger_account, line.ledger_group
        if ledger is not None and ledger.ledger_group_id is not None:
            group = groups[ledger.ledger_group_id]
        return row_key(side_of_line(line), ledger, group)

    plans = [
        CenterPlan(
            center=lines[0].cost_center,
            lines=sorted(lines, key=order),
            income=_sum(lines, EntryDirection.IN),
            expenses=_sum(lines, EntryDirection.OUT),
        )
        for lines in found.values()
    ]
    return Budget(
        year, previous_year(db, year), sorted(plans, key=lambda plan: center_key(plan.center))
    )


def find_line(db: Session, account_id: uuid.UUID, line_id: uuid.UUID) -> AccountingBudgetLine:
    """Loads a plan of the club.

    :param db: Database session.
    :param account_id: The account.
    :param line_id: Its id.
    :return: The plan.
    :raises UnknownObjectError: When the club has none with this id.
    """
    line = db.scalar(
        select(AccountingBudgetLine)
        .where(AccountingBudgetLine.id == line_id, AccountingBudgetLine.account_id == account_id)
        .execution_options(populate_existing=True)
    )
    if line is None:
        raise UnknownObjectError
    return line


# ---- changing ------------------------------------------------------------------------------


def _open_year(db: Session, account_id: uuid.UUID, year_id: uuid.UUID) -> AccountingFiscalYear:
    """Loads a fiscal year whose plan may change.

    :param db: Database session with the books locked.
    :param account_id: The account.
    :param year_id: The year.
    :return: The year.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When it is closed.
    """
    year = find_year(db, account_id, year_id)
    if year.status == FiscalYearStatus.CLOSED:
        raise AccountingError(
            _("Das Geschäftsjahr %(name)s ist abgeschlossen, sein Budget bleibt.")
            % {"name": year.name},
            409,
            api_code="closed",
        )
    return year


def _plan_amount(value: Decimal) -> Decimal:
    """Checks the amount of a plan.

    :param value: Amount as sent.
    :return: The amount with two decimals.
    :raises AccountingError: When it is not above zero, too large or has fractions of a cent.
    """
    if value.is_finite() and value <= 0:
        raise AccountingError(_("Der Planbetrag muss größer als 0 sein."), field="amount")
    return clean_amount(value, field="amount")


def _check_target(
    db: Session, account_id: uuid.UUID, changed: frozenset[str], values: Mapping[str, Any]
) -> None:
    """Checks what a plan names.

    :param db: Database session.
    :param account_id: The account.
    :param changed: Names of the references that are new; an old one may be archived meanwhile.
    :param values: ``ledger_account_id``, ``ledger_group_id`` and ``cost_center_id``.
    :raises AccountingError: For both or none of account and group, or an object that the club does
        not have, that is archived or cannot be planned.
    """
    ledger_id, group_id = values["ledger_account_id"], values["ledger_group_id"]
    if (ledger_id is None) == (group_id is None):
        raise AccountingError(
            _("Bitte wähle ein Sachkonto oder eine Kontengruppe."), field="ledger_account_id"
        )
    if ledger_id is not None and "ledger_account_id" in changed:
        ledger = db.get(AccountingLedgerAccount, ledger_id)
        if (
            ledger is None
            or ledger.account_id != account_id
            or ledger.archived
            or side_of(ledger.kind) is None
        ):
            raise AccountingError(
                _("Dieses Sachkonto lässt sich nicht planen."), field="ledger_account_id"
            )
    if group_id is not None and "ledger_group_id" in changed:
        group = db.get(AccountingLedgerGroup, group_id)
        if group is None or group.account_id != account_id:
            raise AccountingError(_("Diese Kontengruppe gibt es nicht."), field="ledger_group_id")
    center_id = values["cost_center_id"]
    if center_id is not None and "cost_center_id" in changed:
        center = db.get(AccountingCostCenter, center_id)
        if center is None or center.account_id != account_id or center.archived:
            raise AccountingError(_("Diese Kostenstelle gibt es nicht."), field="cost_center_id")


REFERENCES = ("ledger_account_id", "ledger_group_id", "cost_center_id")
# What a plan names, in the order of ``REFERENCES``
Target = tuple[uuid.UUID | None, uuid.UUID | None, uuid.UUID | None]


def too_many_lines() -> AccountingError:
    """Builds the refusal of a year with more than ``MAX_LINES`` plans.

    :return: The error to raise.
    """
    return AccountingError(
        _("Mehr als %(num)s Planwerte je Jahr sind nicht möglich.") % {"num": MAX_LINES},
        409,
        api_code="limit_reached",
    )


def _check_free(
    db: Session,
    year_id: uuid.UUID,
    values: Mapping[str, Any],
    line_id: uuid.UUID | None = None,
) -> None:
    """Refuses a second plan for the same account or group in the same cost center.

    :param db: Database session.
    :param year_id: The year.
    :param values: What the plan names.
    :param line_id: The plan that is changed, ``None`` for a new one.
    :raises AccountingError: When there is one already.
    """
    model = AccountingBudgetLine
    query = select(model.id).where(
        model.fiscal_year_id == year_id,
        *(getattr(model, name).is_not_distinct_from(values[name]) for name in REFERENCES),
    )
    if line_id is not None:
        query = query.where(model.id != line_id)
    if db.scalar(query) is not None:
        raise AccountingError(
            _("Dafür gibt es in dieser Kostenstelle schon einen Planwert."),
            409,
            "ledger_group_id" if values["ledger_account_id"] is None else "ledger_account_id",
            api_code="already_exists",
        )


def _clean_note(note: str) -> str:
    """Checks the note of a plan.

    :param note: As entered.
    :return: The note without blanks around it.
    :raises AccountingError: When it is too long.
    """
    note = note.strip()
    if len(note) > NOTE_LENGTH:
        raise AccountingError(
            _("Die Notiz darf höchstens %(num)s Zeichen haben.") % {"num": NOTE_LENGTH},
            field="note",
        )
    return note


def create_line(
    db: Session,
    account_id: uuid.UUID,
    year_id: uuid.UUID,
    *,
    amount: Decimal,
    ledger_account_id: uuid.UUID | None = None,
    ledger_group_id: uuid.UUID | None = None,
    cost_center_id: uuid.UUID | None = None,
    note: str = "",
) -> AccountingBudgetLine:
    """Adds a plan to a fiscal year.

    :param db: Database session.
    :param account_id: The account.
    :param year_id: The year.
    :param amount: Planned amount of the whole year, above zero.
    :param ledger_account_id: Ledger account it is for.
    :param ledger_group_id: Group of ledger accounts it is for, instead of one account.
    :param cost_center_id: Cost center, ``None`` for entries that name none.
    :param note: Why this much.
    :return: The new plan, flushed.
    :raises UnknownObjectError: When the club has no such year.
    :raises AccountingError: For bad values, a second plan for the same or a closed year.
    """
    lock_books(db, account_id)
    year = _open_year(db, account_id, year_id)
    values = {
        "ledger_account_id": ledger_account_id,
        "ledger_group_id": ledger_group_id,
        "cost_center_id": cost_center_id,
    }
    _check_target(db, account_id, frozenset(REFERENCES), values)
    _check_free(db, year.id, values)
    if len(plan_lines(db, account_id, year.id)) >= MAX_LINES:
        raise coded(too_many_lines(), "limit_reached")
    line = AccountingBudgetLine(
        account_id=account_id,
        fiscal_year_id=year.id,
        amount=_plan_amount(amount),
        note=_clean_note(note),
        **values,
    )
    db.add(line)
    db.flush()
    return line


def update_line(
    db: Session, account_id: uuid.UUID, line_id: uuid.UUID, changes: Mapping[str, Any]
) -> AccountingBudgetLine:
    """Changes a plan.

    :param db: Database session.
    :param account_id: The account.
    :param line_id: Its id.
    :param changes: New values by column name; what is left out stays.
    :return: The changed plan, flushed.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: For bad values, a second plan for the same or a closed year.
    """
    lock_books(db, account_id)
    line = find_line(db, account_id, line_id)
    _open_year(db, account_id, line.fiscal_year_id)
    values = {name: changes.get(name, getattr(line, name)) for name in REFERENCES}
    changed = frozenset(name for name in REFERENCES if values[name] != getattr(line, name))
    _check_target(db, account_id, changed, values)
    if changed:
        _check_free(db, line.fiscal_year_id, values, line.id)
    if "amount" in changes:
        values["amount"] = _plan_amount(changes["amount"])
    if "note" in changes:
        values["note"] = _clean_note(changes["note"])
    for name, value in values.items():
        setattr(line, name, value)
    db.flush()
    return line


def delete_line(db: Session, account_id: uuid.UUID, line_id: uuid.UUID) -> None:
    """Deletes a plan.

    :param db: Database session.
    :param account_id: The account.
    :param line_id: Its id.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When its year is closed.
    """
    lock_books(db, account_id)
    line = find_line(db, account_id, line_id)
    _open_year(db, account_id, line.fiscal_year_id)
    db.delete(line)
    db.flush()


# ---- starting with the year before ---------------------------------------------------------


@dataclass(frozen=True)
class TakenOver:
    """What taking over the year before did.

    :param added: New plans.
    :param kept: Rows that were planned already, on their own or as a part of a group or by its
        accounts; those plans stay as they are.
    :param left_out: Rows that do not fit the new year: an archived account or cost center.
    """

    added: int = 0
    kept: int = 0
    left_out: int = 0


def _target_of(line: AccountingBudgetLine) -> Target:
    """Reads what a plan names.

    :param line: The plan.
    :return: Ledger account, group and cost center.
    """
    return (line.ledger_account_id, line.ledger_group_id, line.cost_center_id)


def _target_of_row(center: AccountingCostCenter | None, row: BudgetRow) -> Target:
    """Builds what a plan for a row of the comparison names.

    :param center: Cost center of the row.
    :param row: The row.
    :return: Ledger account, group and cost center.
    """
    return (
        row.ledger.id if row.ledger is not None else None,
        row.group.id if row.group is not None else None,
        center.id if center is not None else None,
    )


def _whole_euros(figure: Figure) -> Decimal:
    """Rounds what was booked to a plan.

    :param figure: Actual amounts of the year before.
    :return: Whole euros.
    """
    return figure.actual.quantize(Decimal(1), ROUND_HALF_UP)


def _covers(
    line: AccountingBudgetLine, target: Target, group_id: uuid.UUID | None, sources: set[Target]
) -> bool:
    """Tells whether a plan of the new year already stands for a row of the year before.

    A group and one of its accounts would be planned twice when only one of them comes from the year
    before. A year that planned both side by side meant both, so there both are taken over.

    :param line: A plan of the new year.
    :param target: What the row names, in the order of ``REFERENCES``.
    :param group_id: Group of the ledger account of the row, ``None`` for a row of a group.
    :param sources: What all rows of the year before name.
    :return: ``True`` when the row must not be added.
    """
    mine = _target_of(line)
    if mine == target:
        return True
    if mine[2] != target[2] or mine in sources:
        return False
    if line.ledger_group_id is not None:
        return line.ledger_group_id == group_id
    assert line.ledger_account is not None
    return target[1] is not None and line.ledger_account.ledger_group_id == target[1]


def take_over(
    db: Session, account_id: uuid.UUID, year_id: uuid.UUID, source: BudgetSource
) -> TakenOver:
    """Starts the plan of a year with the year before.

    Plans that exist stay, and nothing they already stand for is added (``_covers``). The cost
    centers of projects are left out: a festival happens once, the next one is a project of its
    own. Actual amounts keep the rows of the old plan, so what was planned for a group is planned
    for it again, and are rounded to whole euros.

    :param db: Database session.
    :param account_id: The account.
    :param year_id: The year that gets the plan.
    :param source: Plan or actual amounts of the year before.
    :return: What was done.
    :raises UnknownObjectError: When the club has no such year.
    :raises AccountingError: When it is closed, there is no year before or nothing in it, or the
        year would hold too many plans.
    """
    lock_books(db, account_id)
    year = _open_year(db, account_id, year_id)
    previous = previous_year(db, year)
    if previous is None:
        raise AccountingError(_("Vor diesem Geschäftsjahr gibt es keins."), 409)
    rows = [
        (
            center.center,
            row,
            row.figure.planned if source == BudgetSource.PLAN else _whole_euros(row.figure),
        )
        for center in budget_report(db, previous).centers
        if center.center is None or center.center.kind != CostCenterKind.PROJECT
        for row in center.rows
    ]
    sources = {_target_of_row(center, row) for center, row, _amount in rows}
    rows = [(center, row, amount) for center, row, amount in rows if amount and amount > 0]
    if not rows:
        raise AccountingError(
            _("Im Geschäftsjahr %(name)s gibt es nichts zu übernehmen.") % {"name": previous.name},
            409,
        )
    present = plan_lines(db, account_id, year.id)
    added = kept = left_out = 0
    for center, row, amount in rows:
        target = _target_of_row(center, row)
        group_id = row.ledger.ledger_group_id if row.ledger is not None else None
        if any(_covers(line, target, group_id, sources) for line in present):
            kept += 1
        elif (center is not None and center.archived) or (
            row.ledger is not None and row.ledger.archived
        ):
            left_out += 1
        else:
            db.add(
                AccountingBudgetLine(
                    account_id=account_id,
                    fiscal_year_id=year.id,
                    amount=amount,
                    note=row.line.note if source == BudgetSource.PLAN and row.line else "",
                    **dict(zip(REFERENCES, target, strict=True)),
                )
            )
            added += 1
    if len(present) + added > MAX_LINES:
        raise too_many_lines()
    db.flush()
    return TakenOver(added, kept, left_out)
