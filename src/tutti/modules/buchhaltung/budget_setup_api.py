# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes to plan a budget below ``/api/v1/g/{slug}/accounting/setup`` (#701).

The groups of ledger accounts and the plans of a fiscal year. Reading needs ``buchhaltung.lesen``
(checked by the registry), every change ``buchhaltung.einrichten``. An object of another club
answers 404, bad input 422, a second plan for the same or a closed year 409 with the reason. The
comparison with the entries is in ``budget_api.py``.
"""

import uuid
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Response, status
from pydantic import Field

from tutti.access import ApiGroupAccess
from tutti.api.models import BlankText, Omittable, OptionalText, RequestModel, ResponseModel
from tutti.db import DbSession
from tutti.models import AccountingBudgetLine, EntryDirection
from tutti.modules.buchhaltung import budget, ledger_groups, setup, years
from tutti.modules.buchhaltung.access import ApiAccountingSetupAccess, account_scope
from tutti.modules.buchhaltung.answers import DryRun, api_change
from tutti.modules.buchhaltung.budget_report import side_of_line
from tutti.modules.buchhaltung.setup_api import Name

router = APIRouter(prefix="/api/v1/g/{slug}/accounting/setup", tags=["accounting"])

# A group or a plan is about income (``in``) or expenses (``out``), never about a transfer
Side = Literal[EntryDirection.IN, EntryDirection.OUT]
PlanAmount = Annotated[Decimal, Field(gt=0, max_digits=10, decimal_places=2)]
PlanNote = Annotated[str, Field(max_length=budget.NOTE_LENGTH)]


# ---- groups of ledger accounts -------------------------------------------------------------


class LedgerGroupOut(ResponseModel):
    """A group of ledger accounts, for the budget and the report to the assembly."""

    id: uuid.UUID
    name: str
    direction: EntryDirection = Field(description="`in` for income, `out` for expenses")
    position: int = Field(description="Place among the groups of its direction, from 1")
    ledger_accounts: int = Field(description="Ledger accounts in it, archived ones included")
    budget_lines: int = Field(description="Plans that name it; with any it cannot be deleted")


class LedgerGroupIn(RequestModel):
    """A group to add; it becomes the last one of its direction."""

    name: Name
    direction: Side = Field(description="`in` for income, `out` for expenses; fixed afterwards")


class LedgerGroupPatch(RequestModel):
    """Changes of a group; fields left out stay."""

    name: Omittable[Name] = None
    position: Omittable[int] = Field(
        None, ge=1, le=ledger_groups.MAX_GROUPS, description="New place, the others move on"
    )


def group_out(row: ledger_groups.GroupRow) -> LedgerGroupOut:
    """Converts a group.

    :param row: The group with its use.
    :return: The answer.
    """
    group = row.group
    return LedgerGroupOut(
        id=group.id,
        name=group.name,
        direction=group.direction,
        position=group.position,
        ledger_accounts=row.ledgers,
        budget_lines=row.budget_lines,
    )


@router.get("/ledger-groups")
def list_ledger_groups(ctx: ApiGroupAccess, db: DbSession) -> list[LedgerGroupOut]:
    """Lists the groups of ledger accounts, those for income first, each in their order.

    :param ctx: Group context.
    :param db: Database session.
    :return: The groups.
    """
    return [group_out(row) for row in ledger_groups.list_groups(db, account_scope(ctx))]


@router.post("/ledger-groups", status_code=status.HTTP_201_CREATED)
def add_ledger_group(
    ctx: ApiAccountingSetupAccess, db: DbSession, body: LedgerGroupIn
) -> LedgerGroupOut:
    """Adds a group of ledger accounts.

    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session.
    :param body: Name and direction.
    :return: The new group.
    """
    with api_change(db):
        group = ledger_groups.create_group(db, account_scope(ctx), **body.model_dump())
    return group_out(ledger_groups.find_group(db, account_scope(ctx), group.id))


@router.patch("/ledger-groups/{ledger_group_id}")
def patch_ledger_group(
    ctx: ApiAccountingSetupAccess, db: DbSession, ledger_group_id: uuid.UUID, body: LedgerGroupPatch
) -> LedgerGroupOut:
    """Renames a group of ledger accounts or moves it to another place.

    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session.
    :param ledger_group_id: Id of the group.
    :param body: The changes.
    :return: The group.
    """
    with api_change(db):
        ledger_groups.update_group(
            db, account_scope(ctx), ledger_group_id, body.model_dump(exclude_unset=True)
        )
    return group_out(ledger_groups.find_group(db, account_scope(ctx), ledger_group_id))


@router.delete("/ledger-groups/{ledger_group_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_ledger_group(
    ctx: ApiAccountingSetupAccess, db: DbSession, ledger_group_id: uuid.UUID
) -> Response:
    """Deletes a group nothing is planned for; its ledger accounts stay without a group.

    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session.
    :param ledger_group_id: Id of the group.
    :return: Empty answer.
    """
    with api_change(db):
        ledger_groups.delete_group(db, account_scope(ctx), ledger_group_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---- plans ---------------------------------------------------------------------------------


class BudgetLineOut(ResponseModel):
    """A planned amount for a whole fiscal year."""

    id: uuid.UUID
    fiscal_year_id: uuid.UUID
    direction: EntryDirection = Field(description="`in` for income, `out` for expenses")
    ledger_account_id: uuid.UUID | None = Field(description="`null` for a plan of a group")
    ledger_account_number: OptionalText = Field(description="`null` for a plan of a group")
    ledger_group_id: uuid.UUID | None = Field(description="`null` for a plan of one account")
    name: str = Field(description="Name of the ledger account or the group")
    cost_center_id: uuid.UUID | None = Field(description="`null` for entries without one")
    amount: Decimal
    note: OptionalText


class BudgetLineIn(RequestModel):
    """A plan to add, for one ledger account or one group of them."""

    ledger_account_id: uuid.UUID | None = Field(
        None, description="An account for income, expenses, assets or taxes; or a group instead"
    )
    ledger_group_id: uuid.UUID | None = Field(None, description="A group instead of an account")
    cost_center_id: uuid.UUID | None = Field(
        None, description="Without it the plan is for entries that name no cost center"
    )
    amount: PlanAmount = Field(description="Euros for the whole year")
    note: PlanNote = ""


class BudgetLinePatch(RequestModel):
    """Changes of a plan; fields left out stay."""

    ledger_account_id: uuid.UUID | None = Field(
        None, description="Another account; send `ledger_group_id` as `null` with it"
    )
    ledger_group_id: uuid.UUID | None = Field(
        None, description="Another group; send `ledger_account_id` as `null` with it"
    )
    cost_center_id: uuid.UUID | None = Field(None, description="`null` for no cost center")
    amount: Omittable[PlanAmount] = None
    note: BlankText = Field(None, max_length=budget.NOTE_LENGTH)


class BudgetPlanOut(ResponseModel):
    """The plan of a fiscal year."""

    fiscal_year_id: uuid.UUID
    fiscal_year_name: str
    editable: bool = Field(description="`false` once the year is closed")
    previous_year_id: uuid.UUID | None = Field(
        description="Year to take a plan over from, `null` for the first"
    )
    planned_income: Decimal
    planned_expenses: Decimal
    lines: list[BudgetLineOut] = Field(description="By cost center, income first")


class TakeOverIn(RequestModel):
    """What the plan starts with."""

    source: budget.BudgetSource = Field(
        description="`plan` for the planned amounts of the year before, `actual` for what was "
        "booked, rounded to whole euros"
    )
    dry_run: DryRun = False


class TakenOverOut(ResponseModel):
    """What taking over the year before did."""

    added: int = Field(description="New plans")
    kept: int = Field(
        description="Rows planned already, themselves or by their group or its accounts"
    )
    left_out: int = Field(description="Rows with an archived ledger account or cost center")
    budget_lines: list[BudgetLineOut] = Field(description="The new plans")


def line_out(line: AccountingBudgetLine) -> BudgetLineOut:
    """Converts a plan.

    :param line: The plan.
    :return: The answer.
    """
    ledger, group = line.ledger_account, line.ledger_group
    named = ledger or group
    assert named is not None
    return BudgetLineOut(
        id=line.id,
        fiscal_year_id=line.fiscal_year_id,
        direction=side_of_line(line),
        ledger_account_id=line.ledger_account_id,
        ledger_account_number=ledger.number if ledger is not None else "",
        ledger_group_id=line.ledger_group_id,
        name=named.name,
        cost_center_id=line.cost_center_id,
        amount=line.amount,
        note=line.note,
    )


@router.get("/fiscal-years/{fiscal_year_id}/budget")
def get_budget(ctx: ApiGroupAccess, db: DbSession, fiscal_year_id: uuid.UUID) -> BudgetPlanOut:
    """Reads the plan of a fiscal year.

    :param ctx: Group context.
    :param db: Database session.
    :param fiscal_year_id: Id of the year.
    :return: The plans with their sums.
    """
    with api_change(db):
        year = years.find_year(db, account_scope(ctx), fiscal_year_id)
    plan = budget.read_budget(db, year)
    return BudgetPlanOut(
        fiscal_year_id=year.id,
        fiscal_year_name=year.name,
        editable=plan.editable,
        previous_year_id=plan.previous.id if plan.previous is not None else None,
        planned_income=plan.income,
        planned_expenses=plan.expenses,
        lines=[line_out(line) for center in plan.centers for line in center.lines],
    )


@router.post("/fiscal-years/{fiscal_year_id}/budget", status_code=status.HTTP_201_CREATED)
def add_budget_line(
    ctx: ApiAccountingSetupAccess, db: DbSession, fiscal_year_id: uuid.UUID, body: BudgetLineIn
) -> BudgetLineOut:
    """Adds a plan to a fiscal year.

    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session.
    :param fiscal_year_id: Id of the year.
    :param body: The plan.
    :return: The new plan.
    """
    with api_change(db):
        line = budget.create_line(db, account_scope(ctx), fiscal_year_id, **body.model_dump())
    return line_out(budget.find_line(db, account_scope(ctx), line.id))


@router.post("/fiscal-years/{fiscal_year_id}/budget/take-over")
def take_over_budget(
    ctx: ApiAccountingSetupAccess, db: DbSession, fiscal_year_id: uuid.UUID, body: TakeOverIn
) -> TakenOverOut:
    """Starts the plan of a year with the year before; plans that exist stay.

    The cost centers of projects are left out, a project happens once.

    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session.
    :param fiscal_year_id: Id of the year that gets the plan.
    :param body: Plan or actual amounts.
    :return: What was done.
    """
    account_id = account_scope(ctx)
    with api_change(db, dry_run=body.dry_run):
        setup.lock_books(db, account_id)
        before = {line.id for line in budget.plan_lines(db, account_id, fiscal_year_id)}
        done = budget.take_over(db, account_id, fiscal_year_id, body.source)
        lines = budget.plan_lines(db, account_id, fiscal_year_id)
        answer = TakenOverOut(
            **vars(done), budget_lines=[line_out(line) for line in lines if line.id not in before]
        )
    return answer


@router.patch("/budget-lines/{budget_line_id}")
def patch_budget_line(
    ctx: ApiAccountingSetupAccess, db: DbSession, budget_line_id: uuid.UUID, body: BudgetLinePatch
) -> BudgetLineOut:
    """Changes a plan.

    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session.
    :param budget_line_id: Id of the plan.
    :param body: The changes.
    :return: The plan.
    """
    with api_change(db):
        budget.update_line(
            db, account_scope(ctx), budget_line_id, body.model_dump(exclude_unset=True)
        )
    return line_out(budget.find_line(db, account_scope(ctx), budget_line_id))


@router.delete("/budget-lines/{budget_line_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_budget_line(
    ctx: ApiAccountingSetupAccess, db: DbSession, budget_line_id: uuid.UUID
) -> Response:
    """Deletes a plan.

    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session.
    :param budget_line_id: Id of the plan.
    :return: Empty answer.
    """
    with api_change(db):
        budget.delete_line(db, account_scope(ctx), budget_line_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
