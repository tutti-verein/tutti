# SPDX-License-Identifier: AGPL-3.0-or-later
"""The page that compares plan and actual, below ``/g/{slug}/accounting/reports`` (#701).

Open for who reads the books and for who only holds ``buchhaltung.budget``: the organising team
sees what is planned and spent per cost center, but no ledger account and no entry. So the router
is one of the personal ones, open without the read permission of the module. Planning is part of
the setup (``budget_setup_routes.py``), the API is in ``budget_api.py``.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Query, Request
from fastapi.responses import HTMLResponse, Response

from tutti.access import GroupContext
from tutti.db import DbSession
from tutti.forms import day_or_none
from tutti.groups.routes import not_found
from tutti.models import AccountingCostCenter, AccountingFiscalYear, EntryStatus
from tutti.modules.buchhaltung import labels
from tutti.modules.buchhaltung.access import READ, SETUP, BudgetAccess, account_scope
from tutti.modules.buchhaltung.budget_answers import export_answer, visible_report
from tutti.modules.buchhaltung.budget_figures import difference
from tutti.modules.buchhaltung.budget_report import BudgetReport, BudgetRow
from tutti.modules.buchhaltung.cost_centers import list_cost_centers
from tutti.modules.buchhaltung.journal import current_year
from tutti.modules.buchhaltung.years import list_years
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/accounting/reports", tags=["accounting"])

Param = Annotated[str, Query(max_length=40)]
# Value of the filter for entries without a cost center
NO_CENTER = "none"


@dataclass(frozen=True)
class Shown:
    """What the page shows for a query.

    :param years: All fiscal years, the newest first.
    :param whole: The report with every cost center, ``None`` without a fiscal year.
    :param report: The same with the chosen cost center only.
    :param center: Value of the filter, empty for all.
    :param centers: Cost centers to choose, also the chosen one when it has nothing to show.
    """

    years: list[AccountingFiscalYear]
    whole: BudgetReport | None
    report: BudgetReport | None
    center: str
    centers: Sequence[AccountingCostCenter | None] = ()

    @property
    def query(self) -> str:
        """Builds the query that shows the same again.

        :return: Encoded parameters, empty without a fiscal year.
        """
        if self.report is None:
            return ""
        values = {"year": str(self.report.year.id), "center": self.center}
        if not self.report.whole_year:
            values["starts_on"] = self.report.starts_on.isoformat()
            values["ends_on"] = self.report.ends_on.isoformat()
        return urlencode({name: value for name, value in values.items() if value})


def _day(text: str, year: AccountingFiscalYear) -> date | None:
    """Reads a day of the filter.

    :param text: What the date field sent.
    :param year: The fiscal year shown.
    :return: The day, moved into the year when it lies outside; ``None`` for anything else.
    """
    day = day_or_none(text)
    return min(max(day, year.starts_on), year.ends_on) if day else None


def _shown(
    db: DbSession, ctx: GroupContext, year: str, starts_on: str, ends_on: str, center: str
) -> Shown:
    """Reads the filters like every list does: what makes no sense is left out.

    So is a period without ``buchhaltung.lesen``, see ``visible_report``. A cost center of the club
    stays chosen when nothing is planned and booked for it, the report is empty then.

    :param db: Database session.
    :param ctx: Group context.
    :param year: Id of a fiscal year, else the current one is shown.
    :param starts_on: First day.
    :param ends_on: Last day.
    :param center: Id of a cost center or ``none``.
    :return: The report.
    """
    years = list_years(db, account_scope(ctx))
    chosen = next((row for row in years if str(row.id) == year), current_year(years))
    if chosen is None:
        return Shown(years, None, None, "")
    first = _day(starts_on, chosen) if ctx.can(READ) else None
    last = _day(ends_on, chosen) if ctx.can(READ) else None
    if first and last and first > last:
        first, last = last, first
    whole = visible_report(db, ctx, chosen, first, last)
    centers = [row.center for row in whole.centers]
    if center == NO_CENTER:
        picked = None
    else:
        known = list_cost_centers(db, account_scope(ctx))
        picked = next((row.center for row in known if str(row.center.id) == center), None)
        if picked is None:
            return Shown(years, whole, whole, "", centers)
    if picked not in centers:
        centers.append(picked)
    return Shown(years, whole, whole.only({picked.id if picked else None}), center, centers)


def journal_path(
    ctx: GroupContext,
    report: BudgetReport | None,
    center: AccountingCostCenter | None,
    row: BudgetRow,
) -> str:
    """Builds the path of the entries behind a row.

    :param ctx: Group context.
    :param report: The report shown, for year and period.
    :param center: Cost center of the row.
    :param row: The row.
    :return: The journal with the filters set; empty for a planned group and for entries without a
        cost center, which the journal cannot filter.
    """
    if report is None or center is None or row.ledger is None:
        return ""
    values: dict[str, object] = {
        "year": report.year.id,
        "ledger": row.ledger.id,
        "center": center.id,
        "status": EntryStatus.BOOKED.value,
    }
    if not report.whole_year:
        values |= {"starts_on": report.starts_on, "ends_on": report.ends_on}
    return f"/g/{ctx.group.slug}/accounting/entries?{urlencode(values)}"


@router.get("/budget", response_class=HTMLResponse)
def budget_page(
    request: Request,
    ctx: BudgetAccess,
    db: DbSession,
    year: Param = "",
    starts_on: Param = "",
    ends_on: Param = "",
    center: Param = "",
) -> HTMLResponse:
    """Shows plan and actual per cost center.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.lesen`` or ``buchhaltung.budget``.
    :param db: Database session of the request.
    :param year: Id of a fiscal year; the current one without it.
    :param starts_on: First day of the entries that count.
    :param ends_on: Last day of the entries that count.
    :param center: Id of a cost center, ``none`` for entries without one.
    :return: The page.
    """
    shown = _shown(db, ctx, year, starts_on, ends_on, center)
    return templates.TemplateResponse(
        request,
        "buchhaltung/budget_report.html",
        {
            "ctx": ctx,
            "base": f"/g/{ctx.group.slug}/accounting",
            "labels": labels,
            "shown": shown,
            "report": shown.report,
            "difference": difference,
            "journal": lambda place, row: journal_path(ctx, shown.report, place, row),
            "can_read": ctx.can(READ),
            "can_plan": ctx.can(SETUP) and ctx.can(READ),
        },
    )


@router.get("/budget/export", response_class=Response)
def budget_export(
    request: Request,
    ctx: BudgetAccess,
    db: DbSession,
    file_format: Annotated[str, Query(alias="format", max_length=8)] = "xlsx",
    year: Param = "",
    starts_on: Param = "",
    ends_on: Param = "",
    center: Param = "",
) -> Response:
    """Downloads what the page shows as CSV or Excel file.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.lesen`` or ``buchhaltung.budget``.
    :param db: Database session of the request.
    :param file_format: ``csv`` or ``xlsx`` (``format``).
    :param year: Id of a fiscal year.
    :param starts_on: First day.
    :param ends_on: Last day.
    :param center: Id of a cost center or ``none``.
    :return: The file.
    :raises HTTPException: 404 while there is no fiscal year.
    """
    report = _shown(db, ctx, year, starts_on, ends_on, center).report
    if report is None:
        raise not_found()
    return export_answer(request, ctx, report, file_format)
