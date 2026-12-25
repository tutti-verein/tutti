# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the page and the API of the budget report share (#701): the rights and the file."""

from datetime import date

from fastapi import HTTPException, Request, status
from fastapi.responses import Response
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.i18n import _
from tutti.models import AccountingFiscalYear
from tutti.modules.buchhaltung.access import READ
from tutti.modules.buchhaltung.budget_export import EXPORT_HEADERS, export_rows
from tutti.modules.buchhaltung.budget_report import BudgetReport, budget_report
from tutti.modules.buchhaltung.errors import AccountingError
from tutti.ratelimit import enforce
from tutti.table_file import FORMATS, render


def visible_report(
    db: Session,
    ctx: GroupContext,
    year: AccountingFiscalYear,
    starts_on: date | None = None,
    ends_on: date | None = None,
) -> BudgetReport:
    """Compares plan and actual as far as the member may see it.

    Who may not read the books gets the whole year only: day by day the sums of a cost center would
    tell amount and date of a single entry.

    :param db: Database session.
    :param ctx: Group context with one of ``access.BUDGET_READERS``.
    :param year: The fiscal year.
    :param starts_on: First day that counts, ``None`` for the first of the year.
    :param ends_on: Last day that counts, ``None`` for the last of the year.
    :return: The report; without ``buchhaltung.lesen`` only the sums of the cost centers.
    :raises AccountingError: When the period is not within the year, 403 for a period without
        ``buchhaltung.lesen``.
    """
    if (starts_on or ends_on) and not ctx.can(READ):
        raise AccountingError(
            _("Einen Zeitraum wählen kann nur, wer die Buchhaltung lesen darf."), 403, "starts_on"
        )
    report = budget_report(db, year, starts_on=starts_on, ends_on=ends_on)
    return report if ctx.can(READ) else report.totals_only()


def export_answer(
    request: Request, ctx: GroupContext, report: BudgetReport, file_format: str
) -> Response:
    """Answers with the report as a file.

    :param request: Current request, for the rate limit.
    :param ctx: Group context.
    :param report: What the member may see of the report.
    :param file_format: ``csv`` or ``xlsx``.
    :return: The file with ``Content-Disposition: attachment``.
    :raises HTTPException: 422 for an unknown format, 429 above the rate limit ``export``.
    """
    if file_format not in FORMATS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, _("Format: csv oder xlsx."))
    enforce(request, "export", str(ctx.user.id))
    period = "" if report.whole_year else f"-{report.starts_on:%Y%m%d}-{report.ends_on:%Y%m%d}"
    return Response(
        render(file_format, EXPORT_HEADERS, export_rows(report), f"Budget {report.year.name}"),
        media_type=FORMATS[file_format],
        headers={
            "Content-Disposition": "attachment; "
            f'filename="budget-{report.year.name}{period}.{file_format}"',
            "Cache-Control": "private, no-store",
        },
    )
