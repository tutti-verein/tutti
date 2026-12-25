# SPDX-License-Identifier: AGPL-3.0-or-later
"""The reports of a fiscal year below ``/g/{slug}/accounting/reports`` (#703).

``annual`` is the report for the general assembly (Kassenbericht), ``spheres`` lists income and
expenses by tax area (EÜR). Both are open for every reader of the books, the auditors included, and
come as PDF, CSV and Excel. The budget report beside them has rights of its own
(``budget_routes.py``), the API is in ``report_api.py``.
"""

import uuid
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Query, Request
from fastapi.responses import HTMLResponse, Response

from tutti.access import GroupAccess, GroupContext
from tutti.db import DbSession
from tutti.groups.routes import not_found
from tutti.models import AccountingFiscalYear, EntryStatus, Sphere
from tutti.modules.buchhaltung import labels
from tutti.modules.buchhaltung.access import WRITE, account_scope
from tutti.modules.buchhaltung.annual_report import annual_report
from tutti.modules.buchhaltung.journal import NO_SPHERE, current_year
from tutti.modules.buchhaltung.report_answers import annual_file, sphere_file
from tutti.modules.buchhaltung.report_texts import (
    drafts_text,
    limit_text,
    reversals_text,
    sphere_name,
)
from tutti.modules.buchhaltung.sphere_report import sphere_report
from tutti.modules.buchhaltung.years import list_years
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/accounting/reports", tags=["accounting"])

Param = Annotated[str, Query(max_length=40)]
FileFormat = Annotated[str, Query(alias="format", max_length=8)]


def _chosen(years: list[AccountingFiscalYear], year: str) -> AccountingFiscalYear | None:
    """Picks the fiscal year of the filter.

    :param years: Years of the club, the newest first.
    :param year: Id from the query.
    :return: The year, the current one for anything else, ``None`` without any.
    """
    return next((row for row in years if str(row.id) == year), current_year(years))


def _exported(db: DbSession, ctx: GroupContext, year: str) -> AccountingFiscalYear:
    """Picks the fiscal year of a file; unlike a page it never shows another year than the wanted.

    :param db: Database session.
    :param ctx: Group context.
    :param year: Id from the query, empty for the current one.
    :return: The year.
    :raises HTTPException: 404 for an unknown year and while there is none.
    """
    chosen = _chosen(list_years(db, account_scope(ctx)), year)
    if chosen is None or (year and str(chosen.id) != year):
        raise not_found()
    return chosen


def _render(
    request: Request,
    ctx: GroupContext,
    name: str,
    years: list[AccountingFiscalYear],
    report: object,
    **values: object,
) -> HTMLResponse:
    """Renders a report.

    :param request: Current request.
    :param ctx: Group context.
    :param name: File name of the template.
    :param years: Years to choose.
    :param report: The report, ``None`` without a year.
    :param values: Further values of the page.
    :return: The page.
    """
    base = f"/g/{ctx.group.slug}/accounting"

    def journal(ledger_id: uuid.UUID, sphere: Sphere | str | None = None) -> str:
        """Builds the path of the entries behind a ledger account.

        :param ledger_id: The ledger account.
        :param sphere: Only lines of this area, ``NO_SPHERE`` for those without one.
        :return: The journal with the filters set.
        """
        query: dict[str, object] = {
            "year": report.year.id,  # type: ignore[attr-defined]
            "ledger": ledger_id,
            "status": EntryStatus.BOOKED.value,
        }
        if sphere is not None:
            query["sphere"] = str(sphere)
        return f"{base}/entries?{urlencode(query)}"

    return templates.TemplateResponse(
        request,
        f"buchhaltung/{name}",
        {
            "ctx": ctx,
            "base": base,
            "labels": labels,
            "years": years,
            "report": report,
            "journal": journal,
            "drafts_text": drafts_text,
            **values,
        },
    )


@router.get("/annual", response_class=HTMLResponse)
def annual_page(
    request: Request, ctx: GroupAccess, db: DbSession, year: Param = "", centers: Param = ""
) -> HTMLResponse:
    """Shows the report for the general assembly.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the read permission of the module.
    :param db: Database session of the request.
    :param year: Id of a fiscal year; the current one without it.
    :param centers: Set to also show the cost centers.
    :return: The page.
    """
    years = list_years(db, account_scope(ctx))
    chosen = _chosen(years, year)
    report = annual_report(db, chosen) if chosen else None
    return _render(request, ctx, "report_annual.html", years, report, centers=bool(centers))


@router.get("/annual/export", response_class=Response)
def annual_export(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    file_format: FileFormat = "pdf",
    year: Param = "",
    centers: Param = "",
) -> Response:
    """Downloads the report for the general assembly.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param file_format: ``pdf``, ``csv`` or ``xlsx`` (``format``).
    :param year: Id of a fiscal year.
    :param centers: Set to also list the cost centers.
    :return: The file.
    :raises HTTPException: 404 for an unknown fiscal year and while there is none.
    """
    report = annual_report(db, _exported(db, ctx, year))
    return annual_file(request, ctx, report, file_format, bool(centers))


@router.get("/spheres", response_class=HTMLResponse)
def spheres_page(
    request: Request, ctx: GroupAccess, db: DbSession, year: Param = ""
) -> HTMLResponse:
    """Shows income and expenses by tax area.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param year: Id of a fiscal year; the current one without it.
    :return: The page.
    """
    years = list_years(db, account_scope(ctx))
    chosen = _chosen(years, year)
    report = sphere_report(db, chosen) if chosen else None
    return _render(
        request,
        ctx,
        "report_spheres.html",
        years,
        report,
        can_write=ctx.can(WRITE),
        no_sphere=NO_SPHERE,
        limit_text=limit_text,
        reversals_text=reversals_text,
        sphere_name=sphere_name,
    )


@router.get("/spheres/export", response_class=Response)
def spheres_export(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    file_format: FileFormat = "pdf",
    year: Param = "",
) -> Response:
    """Downloads income and expenses by tax area.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param file_format: ``pdf``, ``csv`` or ``xlsx`` (``format``).
    :param year: Id of a fiscal year.
    :return: The file.
    :raises HTTPException: 404 for an unknown fiscal year and while there is none.
    """
    report = sphere_report(db, _exported(db, ctx, year))
    return sphere_file(request, ctx, report, file_format)
