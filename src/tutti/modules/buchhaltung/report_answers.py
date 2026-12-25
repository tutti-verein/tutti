# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the pages and the API of the reports share (#703): the year and the files."""

import uuid
from collections.abc import Callable
from typing import Literal

from fastapi import HTTPException, Request, status
from fastapi.responses import Response
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.api.errors import ApiError
from tutti.i18n import _
from tutti.models import AccountingFiscalYear
from tutti.modules.buchhaltung.access import account_scope
from tutti.modules.buchhaltung.annual_report import AnnualReport
from tutti.modules.buchhaltung.journal import current_year
from tutti.modules.buchhaltung.report_export import (
    ANNUAL_HEADERS,
    SPHERE_HEADERS,
    annual_rows,
    sphere_rows,
)
from tutti.modules.buchhaltung.report_pdf import render_annual, render_spheres
from tutti.modules.buchhaltung.sphere_report import SphereReport
from tutti.modules.buchhaltung.years import find_year, list_years
from tutti.ratelimit import enforce
from tutti.table_file import FORMATS, render

ReportFormat = Literal["pdf", "csv", "xlsx"]


def report_year(
    db: Session, ctx: GroupContext, fiscal_year_id: uuid.UUID | None
) -> AccountingFiscalYear:
    """Finds the fiscal year of a report for the API.

    :param db: Database session.
    :param ctx: Group context.
    :param fiscal_year_id: Id of the year, ``None`` for the current one.
    :return: The year.
    :raises UnknownObjectError: When the club has none with this id.
    :raises HTTPException: 409 while there is no year at all.
    """
    if fiscal_year_id is not None:
        return find_year(db, account_scope(ctx), fiscal_year_id)
    year = current_year(list_years(db, account_scope(ctx)))
    if year is None:
        raise ApiError(status.HTTP_409_CONFLICT, "no_year", _("Es gibt noch kein Geschäftsjahr."))
    return year


def _file(
    request: Request,
    ctx: GroupContext,
    name: str,
    report: AnnualReport | SphereReport,
    file_format: str,
    draw: Callable[[], bytes],
) -> Response:
    """Answers with a file.

    :param request: Current request, for the rate limit.
    :param ctx: Group context.
    :param name: Start of the file name, ASCII only.
    :param report: The report; its year follows in the name, and that it is provisional.
    :param file_format: ``pdf``, ``csv`` or ``xlsx``.
    :param draw: Builds the content, only called when the limit is not reached.
    :return: The file with ``Content-Disposition: attachment``.
    :raises HTTPException: 422 for an unknown format, 429 above the rate limit ``export``.
    """
    if file_format != "pdf" and file_format not in FORMATS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, _("Format: pdf, csv oder xlsx."))
    enforce(request, "export", str(ctx.user.id))
    state = "-vorlaeufig" if report.provisional else ""
    file_name = f"{name}-{report.year.name}{state}.{file_format}"
    return Response(
        draw(),
        media_type="application/pdf" if file_format == "pdf" else FORMATS[file_format],
        headers={
            "Content-Disposition": f'attachment; filename="{file_name}"',
            "Cache-Control": "private, no-store",
        },
    )


def annual_file(
    request: Request,
    ctx: GroupContext,
    report: AnnualReport,
    file_format: str,
    centers: bool,
) -> Response:
    """Answers with the report for the assembly as a file.

    :param request: Current request.
    :param ctx: Group context.
    :param report: The report.
    :param file_format: ``pdf``, ``csv`` or ``xlsx``.
    :param centers: Also the cost centers.
    :return: The file.
    """

    def draw() -> bytes:
        """Builds the file.

        :return: Its content.
        """
        if file_format == "pdf":
            return render_annual(request.app.state.settings, ctx.group, report, centers)
        rows = annual_rows(report, centers)
        return render(file_format, ANNUAL_HEADERS, rows, f"Kassenbericht {report.year.name}")

    return _file(request, ctx, "kassenbericht", report, file_format, draw)


def sphere_file(
    request: Request, ctx: GroupContext, report: SphereReport, file_format: str
) -> Response:
    """Answers with income and expenses by area as a file.

    :param request: Current request.
    :param ctx: Group context.
    :param report: The report.
    :param file_format: ``pdf``, ``csv`` or ``xlsx``.
    :return: The file.
    """

    def draw() -> bytes:
        """Builds the file.

        :return: Its content.
        """
        if file_format == "pdf":
            return render_spheres(request.app.state.settings, ctx.group, report)
        return render(file_format, SPHERE_HEADERS, sphere_rows(report), f"EÜR {report.year.name}")

    return _file(request, ctx, "euer", report, file_format, draw)
