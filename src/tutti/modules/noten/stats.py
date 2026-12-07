# SPDX-License-Identifier: AGPL-3.0-or-later
"""Figures of the module "Noten" for the statistics of the core (#206).

Loans (#223): open and overdue score sets as nightly snapshot, loans and returns per day as
counting figures (booked by ``tutti.loans.service``). Purchase data (#228): spending on score
sets in the current year and how many score sets have purchase data at all. The same figures,
counted live, appear on the start page of the module (``overview_figures``). Charts (#373):
spending on score sets by month of purchase and the loans that fall due, for the start page and
the statistics page (``overview_charts``).
"""

from collections.abc import Callable

from sqlalchemy import extract, func, or_, select
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.i18n import _, _l
from tutti.links.service import link_figures
from tutti.loans.service import loan_figures, loan_snapshot, open_due_days, undated_note
from tutti.models import (
    Group,
    ScoreFile,
    ScoreFileRole,
    ScoreSet,
    ScoreSetStatus,
    Setlist,
    SetlistKind,
)
from tutti.modules.noten.access import WRITE
from tutti.modules.noten.catalog.service import SCORE_SET_KIND
from tutti.modules.noten.loans import LEND
from tutti.stats.charts import OverviewChart, cost_chart, due_chart, month_starts
from tutti.stats.figures import OverviewFigure, StatFigure

STAT_FIGURES: tuple[StatFigure, ...] = (
    *loan_figures("noten", "Notensätze"),
    *link_figures("noten"),
    StatFigure("noten.purchase_cost_year", _l("Ausgaben für Noten im laufenden Jahr (Euro)")),
    StatFigure("noten.with_purchase", _l("Notensätze mit Kaufdaten")),
    StatFigure("noten.without_purchase", _l("Notensätze ohne Kaufdaten")),
)


def stat_snapshot(db: Session, group: Group) -> dict[str, int]:
    """Computes the snapshot figures of the module for one group.

    :param db: Database session.
    :param group: The group.
    :return: Values by key; the spending is rounded to whole euros.
    """
    values = loan_snapshot(db, group, "noten", [SCORE_SET_KIND])
    spent = db.scalar(
        select(func.coalesce(func.sum(ScoreSet.purchase_cost), 0)).where(
            ScoreSet.group_id == group.id,
            extract("year", ScoreSet.purchase_date) == today().year,
        )
    )
    with_purchase = db.scalar(
        select(func.count()).where(
            ScoreSet.group_id == group.id,
            or_(
                ScoreSet.purchase_date.is_not(None),
                ScoreSet.purchase_shop.is_not(None),
                ScoreSet.invoice_number.is_not(None),
                ScoreSet.purchase_cost.is_not(None),
                ScoreSet.receipt_stored_name.is_not(None),
            ),
        )
    )
    total = db.scalar(select(func.count()).where(ScoreSet.group_id == group.id))
    values["noten.purchase_cost_year"] = round(spent or 0)
    values["noten.with_purchase"] = with_purchase or 0
    values["noten.without_purchase"] = (total or 0) - (with_purchase or 0)
    return values


def overview_figures(db: Session, group: Group) -> list[OverviewFigure]:
    """Counts the current figures for the start page of the module.

    Stock (score sets by status, parts, setlists) is for every reader; only files with the role
    "part" count as parts, full scores and other files do not. Loans need the right to lend,
    spending and missing purchase data the right to write, because who may change score sets
    also sees their purchase data. Loans and purchase data reuse ``stat_snapshot``, so the start
    page and the nightly statistics count the same way.

    :param db: Database session.
    :param group: The group.
    :return: The figures in display order; the core drops those the member may not see.
    """
    by_status = dict(
        db.execute(
            select(ScoreSet.status, func.count())
            .where(ScoreSet.group_id == group.id)
            .group_by(ScoreSet.status)
        ).all()
    )
    parts = db.scalar(
        select(func.count(ScoreFile.id))
        .join(ScoreSet, ScoreSet.id == ScoreFile.score_set_id)
        .where(ScoreSet.group_id == group.id, ScoreFile.role == ScoreFileRole.PART)
    )
    # Repertoire folders (#408) are no event, they have their own list
    setlists = db.scalar(
        select(func.count()).where(
            Setlist.group_id == group.id, Setlist.kind != SetlistKind.REPERTOIRE
        )
    )
    snapshot = stat_snapshot(db, group)
    return [
        OverviewFigure("noten.sets", _("Notensätze"), sum(by_status.values()), path="/scores"),
        OverviewFigure(
            "noten.sets_complete",
            _("vollständig"),
            by_status.get(ScoreSetStatus.COMPLETE, 0),
            path="/scores?status=complete",
        ),
        OverviewFigure(
            "noten.sets_incomplete",
            _("unvollständig"),
            by_status.get(ScoreSetStatus.INCOMPLETE, 0),
            path="/scores?status=incomplete",
        ),
        OverviewFigure(
            "noten.sets_missing",
            _("ohne Stimmen"),
            by_status.get(ScoreSetStatus.MISSING, 0),
            path="/scores?status=missing",
        ),
        OverviewFigure("noten.parts", _("Stimmen"), parts or 0),
        OverviewFigure("noten.setlists", _("Setlists"), setlists or 0, path="/setlists"),
        OverviewFigure(
            "noten.loans_open",
            _("ausgeliehen"),
            snapshot["noten.loans_open"],
            permission=LEND,
            path="/loans?module=noten",
        ),
        OverviewFigure(
            "noten.loans_overdue",
            _("überfällig"),
            snapshot["noten.loans_overdue"],
            permission=LEND,
            path="/loans?module=noten&overdue=true",
        ),
        OverviewFigure(
            "noten.purchase_cost_year",
            _("Ausgaben {year}").format(year=today().year),
            snapshot["noten.purchase_cost_year"],
            permission=WRITE,
            unit="€",
        ),
        OverviewFigure(
            "noten.without_purchase",
            _("ohne Kaufdaten"),
            snapshot["noten.without_purchase"],
            permission=WRITE,
        ),
    ]


def overview_charts(
    db: Session, group: Group, may: Callable[[str | None], bool]
) -> list[OverviewChart]:
    """Draws the charts of the module: spending of the last 12 months and loans falling due.

    Spending counts in the month of the purchase date; score sets without date or cost are left
    out. Like the figures, spending needs the right to write, loans the right to lend.

    :param db: Database session.
    :param group: The group.
    :param may: Whether the member may see a permission; charts they may not are not counted.
    :return: The charts the member may see, in display order.
    """
    charts = []
    if may(WRITE):
        purchases = db.execute(
            select(ScoreSet.purchase_date, ScoreSet.purchase_cost).where(
                ScoreSet.group_id == group.id,
                ScoreSet.purchase_date >= month_starts()[0],
                ScoreSet.purchase_cost.is_not(None),
            )
        ).all()
        charts.append(
            cost_chart(
                "noten.costs",
                _("Ausgaben für Noten"),
                [(_("Noten"), [(day, cost) for day, cost in purchases])],
                permission=WRITE,
                note=_("Nach Kaufdatum der Notensätze."),
            )
        )
    if may(LEND):
        days = open_due_days(db, group, [SCORE_SET_KIND])
        charts.append(
            due_chart(
                "noten.loans_due",
                _("Fällige Rückgaben"),
                days,
                _("Notensätze"),
                permission=LEND,
                path="/loans?module=noten",
                note=undated_note(days, "Ausleihe", "Ausleihen"),
            )
        )
    return charts
