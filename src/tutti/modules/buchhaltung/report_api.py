# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the reports of a year below ``/api/v1/g/{slug}/accounting/reports`` (#703).

``GET /reports/annual`` is the report for the general assembly (Kassenbericht), ``GET
/reports/spheres`` lists income and expenses by tax area with the limit of the taxation; each has
an ``/export`` that answers with a PDF, CSV or Excel file. Every reader of the books may call them.
The budget report beside them is in ``budget_api.py``.
"""

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi.responses import Response
from pydantic import Field

from tutti.access import ApiGroupAccess
from tutti.api.models import OptionalText, ResponseModel
from tutti.db import DbSession
from tutti.i18n import _
from tutti.models import AccountingFiscalYear, EntryDirection, MoneyAccountKind, Sphere
from tutti.modules.buchhaltung.annual_report import AnnualReport, ReportSide, annual_report
from tutti.modules.buchhaltung.answers import api_change
from tutti.modules.buchhaltung.report_answers import (
    ReportFormat,
    annual_file,
    report_year,
    sphere_file,
)
from tutti.modules.buchhaltung.report_texts import sphere_name
from tutti.modules.buchhaltung.sphere_report import (
    CommercialLimit,
    LimitState,
    SphereReport,
    sphere_report,
)

router = APIRouter(prefix="/api/v1/g/{slug}/accounting/reports", tags=["accounting"])

YearId = Annotated[
    uuid.UUID | None, Query(description="Without it the year of today, else the newest one")
]
Format = Annotated[ReportFormat, Query(alias="format")]
FILES = {
    200: {
        "description": "The file, as download",
        "content": {
            "application/pdf": {},
            "text/csv": {},
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": {},
        },
    }
}


class ReportHeadOut(ResponseModel):
    """The fiscal year of a report."""

    fiscal_year_id: uuid.UUID
    fiscal_year_name: str
    starts_on: date
    ends_on: date
    provisional: bool = Field(description="`true` until the fiscal year is closed")
    drafts: int = Field(description="Drafts with a day in the year, they do not count yet")


class ReportMoneyOut(ResponseModel):
    """A money account from the first to the last day of the year."""

    money_account_id: uuid.UUID
    name: str
    kind: MoneyAccountKind
    opening: Decimal
    change: Decimal = Field(description="Money in minus money out, with transfers")
    closing: Decimal


class ReportAmountOut(ResponseModel):
    """A ledger account in the report for the assembly."""

    ledger_account_id: uuid.UUID
    number: str
    name: str
    amount: Decimal
    previous: Decimal | None = Field(description="The year before, `null` without one")


class ReportGroupOut(ResponseModel):
    """A group of ledger accounts in the report for the assembly."""

    ledger_group_id: uuid.UUID | None = Field(description="`null` for accounts without a group")
    name: str
    amount: Decimal
    previous: Decimal | None
    ledger_accounts: list[ReportAmountOut]


class ReportSideOut(ResponseModel):
    """Income or expenses in the report for the assembly."""

    amount: Decimal
    previous: Decimal | None
    groups: list[ReportGroupOut]


class ReportCenterOut(ResponseModel):
    """A cost center in the report for the assembly."""

    cost_center_id: uuid.UUID | None = Field(description="`null` for entries without one")
    name: str
    code: str
    income: Decimal
    expenses: Decimal
    result: Decimal = Field(description="Income minus expenses")
    previous_result: Decimal | None


class AnnualReportOut(ReportHeadOut):
    """The report for the general assembly."""

    previous_year_id: uuid.UUID | None = Field(description="Fiscal year the amounts compare with")
    previous_year_name: OptionalText = Field(description="`null` without a year before")
    money_accounts: list[ReportMoneyOut]
    opening: Decimal = Field(description="All money accounts at the start")
    income: ReportSideOut
    expenses: ReportSideOut
    result: Decimal = Field(description="Income minus expenses")
    previous_result: Decimal | None
    transit: Decimal = Field(description="Only passed through, neither income nor expense")
    previous_transit: Decimal | None
    closing: Decimal = Field(description="`opening` plus `result` plus `transit`")
    cost_centers: list[ReportCenterOut]


class SphereAmountOut(ResponseModel):
    """A ledger account in a tax area."""

    ledger_account_id: uuid.UUID
    number: str
    name: str
    direction: EntryDirection = Field(description="`in` for income, `out` for expenses")
    amount: Decimal


class SphereOut(ResponseModel):
    """A tax area."""

    sphere: Sphere | None = Field(description="`null` for lines without one")
    name: str
    income: Decimal
    expenses: Decimal
    result: Decimal
    ledger_accounts: list[SphereAmountOut]


class CommercialLimitOut(ResponseModel):
    """The limit of § 64 Abs. 3 AO beside the income of the commercial business."""

    year: int = Field(description="Calendar year the fiscal year ends in")
    source_year: int = Field(description="Calendar year whose limit is used")
    limit: Decimal
    income: Decimal = Field(description="Gross income of the area `commercial`")
    rest: Decimal = Field(description="Limit without the income, negative when it is exceeded")
    percent: int
    state: LimitState = Field(description="`ok`, `warning` from 80 percent on, `exceeded`")


class SphereReportOut(ReportHeadOut):
    """Income and expenses by tax area."""

    spheres: list[SphereOut] = Field(description="The four areas, then lines without one")
    income: Decimal
    expenses: Decimal
    result: Decimal
    assets: Decimal = Field(description="Part of the expenses for things that are written off")
    transit: Decimal = Field(description="Only passed through, neither income nor expense")
    reversals: int = Field(
        description="Entries of the year that take back income or expenses of another year"
    )
    commercial_limit: CommercialLimitOut | None = Field(
        description="`null` for a club that is not nonprofit"
    )


def _head(report: AnnualReport | SphereReport) -> dict[str, object]:
    """Collects what both reports start with.

    :param report: The report.
    :return: Values of ``ReportHeadOut``.
    """
    year: AccountingFiscalYear = report.year
    return {
        "fiscal_year_id": year.id,
        "fiscal_year_name": year.name,
        "starts_on": year.starts_on,
        "ends_on": year.ends_on,
        "provisional": report.provisional,
        "drafts": report.drafts,
    }


def _side_out(side: ReportSide) -> ReportSideOut:
    """Converts income or expenses.

    :param side: The side.
    :return: The answer.
    """
    return ReportSideOut(
        amount=side.amount,
        previous=side.previous,
        groups=[
            ReportGroupOut(
                ledger_group_id=part.group.id if part.group is not None else None,
                name=part.group.name if part.group is not None else _("Ohne Kontengruppe"),
                amount=part.amount,
                previous=part.previous,
                ledger_accounts=[
                    ReportAmountOut(
                        ledger_account_id=row.ledger.id,
                        number=row.ledger.number,
                        name=row.ledger.name,
                        amount=row.amount,
                        previous=row.previous,
                    )
                    for row in part.rows
                ],
            )
            for part in side.groups
        ],
    )


def _annual_out(report: AnnualReport) -> AnnualReportOut:
    """Converts the report for the assembly.

    :param report: The report.
    :return: The answer.
    """
    return AnnualReportOut(
        **_head(report),
        previous_year_id=report.previous.id if report.previous is not None else None,
        previous_year_name=report.previous.name if report.previous is not None else "",
        money_accounts=[
            ReportMoneyOut(
                money_account_id=row.money.id,
                name=row.money.name,
                kind=row.money.kind,
                opening=row.opening,
                change=row.change,
                closing=row.closing,
            )
            for row in report.money
        ],
        opening=report.opening,
        income=_side_out(report.income),
        expenses=_side_out(report.expenses),
        result=report.result,
        previous_result=report.previous_result,
        transit=report.transit,
        previous_transit=report.previous_transit,
        closing=report.closing,
        cost_centers=[
            ReportCenterOut(
                cost_center_id=row.center.id if row.center is not None else None,
                name=row.center.name if row.center is not None else _("Ohne Kostenstelle"),
                code=row.center.code if row.center is not None else "",
                income=row.income,
                expenses=row.expenses,
                result=row.result,
                previous_result=row.previous_result,
            )
            for row in report.centers
        ],
    )


def limit_out(limit: CommercialLimit) -> CommercialLimitOut:
    """Converts the limit of the taxation, also for the figures of the start page.

    :param limit: The limit beside the income.
    :return: The answer.
    """
    return CommercialLimitOut(
        year=limit.year,
        source_year=limit.source_year,
        limit=limit.limit,
        income=limit.income,
        rest=limit.rest,
        percent=limit.percent,
        state=limit.state,
    )


def _spheres_out(report: SphereReport) -> SphereReportOut:
    """Converts income and expenses by area.

    :param report: The report.
    :return: The answer.
    """
    limit = report.limit
    return SphereReportOut(
        **_head(report),
        spheres=[
            SphereOut(
                sphere=part.sphere,
                name=sphere_name(part.sphere),
                income=part.income,
                expenses=part.expenses,
                result=part.result,
                ledger_accounts=[
                    SphereAmountOut(
                        ledger_account_id=row.ledger.id,
                        number=row.ledger.number,
                        name=row.ledger.name,
                        direction=row.direction,
                        amount=row.amount,
                    )
                    for row in part.rows
                ],
            )
            for part in report.parts
        ],
        income=report.income,
        expenses=report.expenses,
        result=report.result,
        assets=report.assets,
        transit=report.transit,
        reversals=report.reversals,
        commercial_limit=limit and limit_out(limit),
    )


@router.get("/annual")
def get_annual_report(
    ctx: ApiGroupAccess, db: DbSession, fiscal_year_id: YearId = None
) -> AnnualReportOut:
    """Builds the report for the general assembly.

    :param ctx: Group context; the registry has checked the read permission of the module.
    :param db: Database session.
    :param fiscal_year_id: The year.
    :return: The report.
    """
    with api_change(db):
        report = annual_report(db, report_year(db, ctx, fiscal_year_id))
    return _annual_out(report)


@router.get("/annual/export", response_class=Response, responses=FILES)
def export_annual_report(
    request: Request,
    ctx: ApiGroupAccess,
    db: DbSession,
    file_format: Format = "pdf",
    fiscal_year_id: YearId = None,
    cost_centers: Annotated[bool, Query(description="Also list the cost centers")] = False,
) -> Response:
    """Downloads the report for the general assembly as PDF, CSV or Excel file.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param file_format: ``pdf``, ``csv`` or ``xlsx`` (``format``).
    :param fiscal_year_id: The year.
    :param cost_centers: Also list the cost centers.
    :return: The file.
    """
    with api_change(db):
        report = annual_report(db, report_year(db, ctx, fiscal_year_id))
    return annual_file(request, ctx, report, file_format, cost_centers)


@router.get("/spheres")
def get_sphere_report(
    ctx: ApiGroupAccess, db: DbSession, fiscal_year_id: YearId = None
) -> SphereReportOut:
    """Lists income and expenses of a fiscal year by tax area.

    :param ctx: Group context.
    :param db: Database session.
    :param fiscal_year_id: The year.
    :return: The report.
    """
    with api_change(db):
        report = sphere_report(db, report_year(db, ctx, fiscal_year_id))
    return _spheres_out(report)


@router.get("/spheres/export", response_class=Response, responses=FILES)
def export_sphere_report(
    request: Request,
    ctx: ApiGroupAccess,
    db: DbSession,
    file_format: Format = "pdf",
    fiscal_year_id: YearId = None,
) -> Response:
    """Downloads income and expenses by tax area as PDF, CSV or Excel file.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param file_format: ``pdf``, ``csv`` or ``xlsx`` (``format``).
    :param fiscal_year_id: The year.
    :return: The file.
    """
    with api_change(db):
        report = sphere_report(db, report_year(db, ctx, fiscal_year_id))
    return sphere_file(request, ctx, report, file_format)
