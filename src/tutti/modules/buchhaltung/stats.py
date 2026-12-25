# SPDX-License-Identifier: AGPL-3.0-or-later
"""Figures of the books for the start page and the statistics (#705).

The start page shows what is left (``overview_figures``): of the budget and up to the limit of the
commercial business. The statistics store every night how much is worked with (``stat_snapshot``):
entries, receipts, claims and donations. They only count and never hold an amount of money, because
the group and the operator of the instance read them too, not only those who may see the books.

Asked for the leading group only, no other one has the module on.
"""

from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal

from sqlalchemy import Select, extract, func, select
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.i18n import _, _l
from tutti.models import (
    AccountingDocument,
    AccountingDonation,
    AccountingEntry,
    AccountingExpenseClaim,
    AccountingFiscalYear,
    EntryStatus,
    Group,
)
from tutti.modules.buchhaltung.budget_report import budget_report
from tutti.modules.buchhaltung.journal import current_year
from tutti.modules.buchhaltung.sphere_report import CommercialLimit, commercial_limit
from tutti.modules.buchhaltung.years import list_years
from tutti.stats.figures import OverviewFigure, StatFigure

STAT_FIGURES: tuple[StatFigure, ...] = (
    StatFigure("buchhaltung.entries_year", _l("Buchungen im laufenden Geschäftsjahr")),
    StatFigure("buchhaltung.documents", _l("Belege")),
    StatFigure("buchhaltung.expenses_year", _l("Auslagen im laufenden Jahr")),
    StatFigure("buchhaltung.donations_year", _l("Spenden im laufenden Jahr")),
)


def stat_snapshot(db: Session, group: Group) -> dict[str, int]:
    """Counts what the books of the club hold, every night.

    :param db: Database session.
    :param group: The leading group.
    :return: Values by key of ``STAT_FIGURES``.
    """
    entry, claim, donation = AccountingEntry, AccountingExpenseClaim, AccountingDonation
    year = current_year(list_years(db, group.account_id))

    def count(model: type, *conditions: object) -> Select[tuple[int]]:
        """Builds the query that counts the rows of the club.

        :param model: The table.
        :param conditions: What they have to meet.
        :return: The query.
        """
        mine = model.account_id == group.account_id
        return select(func.count()).select_from(model).where(mine, *conditions)

    queries = {
        "buchhaltung.entries_year": count(
            entry,
            entry.status == EntryStatus.BOOKED,
            entry.fiscal_year_id == (year.id if year else None),
        ),
        "buchhaltung.documents": count(AccountingDocument),
        "buchhaltung.expenses_year": count(claim, extract("year", claim.spent_on) == today().year),
        "buchhaltung.donations_year": count(
            donation, extract("year", donation.donated_on) == today().year
        ),
    }
    return {key: db.scalar(query) or 0 for key, query in queries.items()}


def _budget_figure(db: Session, year: AccountingFiscalYear) -> OverviewFigure | None:
    """Counts what is left of the planned expenses.

    :param db: Database session.
    :param year: The fiscal year.
    :return: The figure, ``None`` without a plan for expenses.
    """
    rest = budget_report(db, year).expenses.rest
    if rest is None:
        return None
    return OverviewFigure(
        "buchhaltung.budget_rest",
        _("übrig im Budget %(name)s") % {"name": year.name},
        int(rest.quantize(Decimal(1), ROUND_HALF_UP)),
        path="/accounting/reports/budget",
        unit="€",
    )


def _limit_figure(
    year: AccountingFiscalYear, limit: CommercialLimit | None
) -> OverviewFigure | None:
    """Tells how far the commercial business is from its limit.

    :param year: The fiscal year.
    :param limit: The limit of that year.
    :return: The figure, rounded down so it never promises more; ``None`` for a club that is not
        nonprofit, the limit does not count for it.
    """
    if limit is None:
        return None
    above = limit.rest < 0
    label = _("über der Steuergrenze %(year)s") if above else _("bis zur Steuergrenze %(year)s")
    return OverviewFigure(
        "buchhaltung.tax_limit",
        label % {"year": limit.year},
        int(abs(limit.rest).quantize(Decimal(1), ROUND_FLOOR)),
        path=f"/accounting/reports/spheres?year={year.id}",
        unit="€",
    )


def figures_of(
    db: Session, year: AccountingFiscalYear, limit: CommercialLimit | None
) -> list[OverviewFigure]:
    """Counts what is left in a fiscal year; the start page has read year and limit already.

    :param db: Database session.
    :param year: The fiscal year.
    :param limit: Its limit of the commercial business.
    :return: The figures in whole euros.
    """
    return [figure for figure in (_budget_figure(db, year), _limit_figure(year, limit)) if figure]


def overview_figures(db: Session, group: Group) -> list[OverviewFigure]:
    """Counts what is left in the current fiscal year, for every reader of the books.

    :param db: Database session.
    :param group: The leading group.
    :return: The figures in whole euros, nothing without a fiscal year.
    """
    year = current_year(list_years(db, group.account_id))
    if year is None:
        return []
    return figures_of(db, year, commercial_limit(db, year))
