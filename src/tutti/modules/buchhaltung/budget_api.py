# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the budget report below ``/api/v1/g/{slug}/accounting/reports`` (#701).

``GET /reports/budget`` compares plan and actual per cost center, ``GET /reports/budget/export``
gives the same as a file. Both need ``buchhaltung.lesen`` or ``buchhaltung.budget``; who only holds
the second gets the sums of the cost centers, never a ledger account. So the router is one of the
personal ones, open without the read permission of the module. Planning is in
``budget_setup_api.py``.
"""

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request, status
from fastapi.responses import Response
from pydantic import Field

from tutti.access import GroupContext
from tutti.api.errors import ApiError
from tutti.api.models import OptionalText, ResponseModel
from tutti.db import DbSession
from tutti.i18n import _
from tutti.models import CostCenterKind, EntryDirection, FiscalYearStatus
from tutti.modules.buchhaltung.access import READ, ApiBudgetAccess, account_scope
from tutti.modules.buchhaltung.answers import api_change
from tutti.modules.buchhaltung.budget_answers import export_answer, visible_report
from tutti.modules.buchhaltung.budget_figures import BudgetState, Figure, difference
from tutti.modules.buchhaltung.budget_report import BudgetReport, BudgetRow, CenterBudget
from tutti.modules.buchhaltung.cost_centers import find_cost_center
from tutti.modules.buchhaltung.journal import current_year
from tutti.modules.buchhaltung.years import find_year, list_years

router = APIRouter(prefix="/api/v1/g/{slug}/accounting/reports", tags=["accounting"])


class BudgetFigureOut(ResponseModel):
    """Plan and actual of one thing."""

    planned: Decimal | None = Field(description="Plan of the whole year, `null` without one")
    actual: Decimal = Field(description="Booked in the period, drafts do not count")
    rest: Decimal | None = Field(description="Plan minus actual, negative when it is exceeded")
    percent: int | None = Field(description="Whole percent of the plan that is reached")
    state: BudgetState | None = Field(
        description="Only for planned expenses: `ok`, `warning` from 90 percent on, `over`"
    )


class BudgetRowOut(BudgetFigureOut):
    """A ledger account or a planned group of them in a cost center."""

    direction: EntryDirection = Field(description="`in` for income, `out` for expenses")
    ledger_account_id: uuid.UUID | None = Field(description="`null` for a planned group")
    ledger_account_number: OptionalText = Field(description="`null` for a planned group")
    ledger_group_id: uuid.UUID | None = Field(description="Set for a planned group")
    name: str
    note: OptionalText = Field(description="Note of the plan")


class CenterBudgetOut(ResponseModel):
    """A cost center in the report."""

    cost_center_id: uuid.UUID | None = Field(description="`null` for entries without one")
    name: str
    code: str
    kind: CostCenterKind | None
    project_id: uuid.UUID | None = Field(description="Project of the organisation it stands for")
    income: BudgetFigureOut
    expenses: BudgetFigureOut
    planned_result: Decimal | None = Field(description="Planned income minus planned expenses")
    result: Decimal = Field(description="Income minus expenses")
    transit: Decimal = Field(description="Only passed through, no part of the budget")
    rows: list[BudgetRowOut] = Field(description="Empty without `buchhaltung.lesen`")


class ReportYearOut(ResponseModel):
    """A fiscal year to choose."""

    id: uuid.UUID
    name: str
    starts_on: date
    ends_on: date
    closed: bool


class BudgetReportOut(ResponseModel):
    """Plan and actual of a fiscal year per cost center."""

    fiscal_year_id: uuid.UUID
    fiscal_year_name: str
    starts_on: date = Field(description="First day of the entries that count")
    ends_on: date = Field(description="Last day of the entries that count")
    detailed: bool = Field(
        description="`false` when only the sums are shown, for who may not read the books"
    )
    income: BudgetFigureOut
    expenses: BudgetFigureOut
    planned_result: Decimal | None
    result: Decimal
    transit: Decimal
    cost_centers: list[CenterBudgetOut]
    fiscal_years: list[ReportYearOut] = Field(description="All fiscal years, the newest first")


def figure_out(figure: Figure) -> BudgetFigureOut:
    """Converts plan and actual.

    :param figure: The figure.
    :return: The answer.
    """
    return BudgetFigureOut(
        planned=figure.planned,
        actual=figure.actual,
        rest=figure.rest,
        percent=figure.percent,
        state=figure.state,
    )


def row_out(row: BudgetRow) -> BudgetRowOut:
    """Converts a row.

    :param row: The row.
    :return: The answer.
    """
    named = row.ledger or row.group
    assert named is not None
    return BudgetRowOut(
        **figure_out(row.figure).model_dump(),
        direction=row.figure.direction,
        ledger_account_id=row.ledger.id if row.ledger is not None else None,
        ledger_account_number=row.ledger.number if row.ledger is not None else "",
        ledger_group_id=row.group.id if row.group is not None else None,
        name=named.name,
        note=row.line.note if row.line is not None else "",
    )


def center_out(row: CenterBudget) -> CenterBudgetOut:
    """Converts a cost center of the report.

    :param row: The cost center.
    :return: The answer.
    """
    center = row.center
    planned, result = difference(row.income, row.expenses)
    return CenterBudgetOut(
        cost_center_id=center.id if center is not None else None,
        name=center.name if center is not None else _("Ohne Kostenstelle"),
        code=center.code if center is not None else "",
        kind=center.kind if center is not None else None,
        project_id=center.planning_project_id if center is not None else None,
        income=figure_out(row.income),
        expenses=figure_out(row.expenses),
        planned_result=planned,
        result=result,
        transit=row.transit,
        rows=[row_out(line) for line in row.rows],
    )


YearId = Annotated[
    uuid.UUID | None, Query(description="Without it the year of today, else the newest one")
]
FirstDay = Annotated[
    date | None,
    Query(description="First day of the payment, within the year; needs `buchhaltung.lesen`"),
]
LastDay = Annotated[
    date | None,
    Query(description="Last day of the payment, within the year; needs `buchhaltung.lesen`"),
]
Center = Annotated[
    uuid.UUID | Literal["none"] | None,
    Query(description="Only this cost center, `none` for entries without one"),
]


def _report(
    db: DbSession,
    ctx: GroupContext,
    fiscal_year_id: uuid.UUID | None,
    starts_on: date | None,
    ends_on: date | None,
    cost_center_id: uuid.UUID | Literal["none"] | None,
) -> BudgetReport:
    """Builds the report a query asks for.

    :param db: Database session.
    :param ctx: Group context.
    :param fiscal_year_id: The year, ``None`` for the current one.
    :param starts_on: First day.
    :param ends_on: Last day.
    :param cost_center_id: Only this cost center, ``none`` for entries without one.
    :return: What the member may see.
    :raises HTTPException: 403 for a period without ``buchhaltung.lesen``, 404 for an unknown year
        or cost center, 409 without any year, 422 for a
        period outside the year.
    """
    account_id = account_scope(ctx)
    with api_change(db):
        if fiscal_year_id is not None:
            year = find_year(db, account_id, fiscal_year_id)
        else:
            current = current_year(list_years(db, account_id))
            if current is None:
                raise ApiError(
                    status.HTTP_409_CONFLICT, "no_year", _("Es gibt noch kein Geschäftsjahr.")
                )
            year = current
        if cost_center_id is not None and cost_center_id != "none":
            find_cost_center(db, account_id, cost_center_id)
        report = visible_report(db, ctx, year, starts_on, ends_on)
    if cost_center_id is None:
        return report
    return report.only({None if cost_center_id == "none" else cost_center_id})


@router.get("/budget")
def get_budget_report(
    ctx: ApiBudgetAccess,
    db: DbSession,
    fiscal_year_id: YearId = None,
    starts_on: FirstDay = None,
    ends_on: LastDay = None,
    cost_center_id: Center = None,
) -> BudgetReportOut:
    """Compares plan and actual of a fiscal year per cost center.

    With ``buchhaltung.budget`` alone only the sums of the cost centers are there.

    :param ctx: Group context with ``buchhaltung.lesen`` or ``buchhaltung.budget``.
    :param db: Database session.
    :param fiscal_year_id: The year.
    :param starts_on: First day.
    :param ends_on: Last day.
    :param cost_center_id: Only this cost center.
    :return: The report.
    """
    report = _report(db, ctx, fiscal_year_id, starts_on, ends_on, cost_center_id)
    planned, result = difference(report.income, report.expenses)
    return BudgetReportOut(
        fiscal_year_id=report.year.id,
        fiscal_year_name=report.year.name,
        starts_on=report.starts_on,
        ends_on=report.ends_on,
        detailed=ctx.can(READ),
        income=figure_out(report.income),
        expenses=figure_out(report.expenses),
        planned_result=planned,
        result=result,
        transit=report.transit,
        cost_centers=[center_out(row) for row in report.centers],
        fiscal_years=[
            ReportYearOut(
                id=year.id,
                name=year.name,
                starts_on=year.starts_on,
                ends_on=year.ends_on,
                closed=year.status == FiscalYearStatus.CLOSED,
            )
            for year in list_years(db, account_scope(ctx))
        ],
    )


@router.get(
    "/budget/export",
    response_class=Response,
    responses={
        200: {
            "description": "The file, as download",
            "content": {
                "text/csv": {},
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": {},
            },
        }
    },
)
def export_budget_report(
    request: Request,
    ctx: ApiBudgetAccess,
    db: DbSession,
    file_format: Annotated[Literal["csv", "xlsx"], Query(alias="format")] = "xlsx",
    fiscal_year_id: YearId = None,
    starts_on: FirstDay = None,
    ends_on: LastDay = None,
    cost_center_id: Center = None,
) -> Response:
    """Downloads the comparison as CSV or Excel file.

    With ``buchhaltung.budget`` alone the file holds a row per cost center and side.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.lesen`` or ``buchhaltung.budget``.
    :param db: Database session.
    :param file_format: ``csv`` or ``xlsx`` (``format``).
    :param fiscal_year_id: The year.
    :param starts_on: First day.
    :param ends_on: Last day.
    :param cost_center_id: Only this cost center.
    :return: The file.
    """
    report = _report(db, ctx, fiscal_year_id, starts_on, ends_on, cost_center_id)
    return export_answer(request, ctx, report, file_format)
