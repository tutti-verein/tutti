# SPDX-License-Identifier: AGPL-3.0-or-later
"""The reports of a fiscal year as rows for a CSV or Excel file (#703), see ``tutti.table_file``.

German like every export: the files are for the assembly and the tax adviser. Every row is a single
figure, sums are left out, so a spreadsheet can add up a column of one section. The last column
says whether the figures may still change, because a file has no heading and gets passed on.
"""

from tutti.models import Sphere
from tutti.modules.buchhaltung.annual_report import AnnualReport, ReportSide
from tutti.modules.buchhaltung.budget_export import EXPORT_SIDES
from tutti.modules.buchhaltung.sphere_report import SphereReport
from tutti.table_file import Cell

ANNUAL_HEADERS = ("Abschnitt", "Kontengruppe", "Konto", "Bezeichnung", "Betrag", "Vorjahr", "Stand")
SPHERE_HEADERS = ("Bereich", "Art", "Konto", "Bezeichnung", "Betrag", "Stand")
# Names of the areas in the files, see ``labels.SPHERES`` for the pages
EXPORT_SPHERES = {
    Sphere.IDEAL: "Ideeller Bereich",
    Sphere.ASSET_MANAGEMENT: "Vermögensverwaltung",
    Sphere.PURPOSE_BUSINESS: "Zweckbetrieb",
    Sphere.COMMERCIAL: "Wirtschaftlicher Geschäftsbetrieb",
}


def _with_state(rows: list[list[Cell]], provisional: bool) -> list[list[Cell]]:
    """Adds the column "Stand".

    :param rows: The rows.
    :param provisional: Whether the year is still open.
    :return: The rows with the column.
    """
    state = "vorläufig" if provisional else "endgültig"
    return [[*row, state] for row in rows]


def _side_rows(side: ReportSide) -> list[list[Cell]]:
    """Lists the ledger accounts of income or expenses.

    :param side: The side.
    :return: Typed values in the order of ``ANNUAL_HEADERS``, without the last one.
    """
    return [
        [
            EXPORT_SIDES[side.direction],
            part.group.name if part.group is not None else "",
            row.ledger.number,
            row.ledger.name,
            row.amount,
            row.previous,
        ]
        for part in side.groups
        for row in part.rows
    ]


def annual_rows(report: AnnualReport, centers: bool = False) -> list[list[Cell]]:
    """Lists the rows of the report for the assembly.

    :param report: The report.
    :param centers: Also what is left per cost center.
    :return: Typed values in the order of ``ANNUAL_HEADERS``.
    """
    rows: list[list[Cell]] = [
        ["Anfangsbestand", "", "", row.money.name, row.opening, None] for row in report.money
    ]
    rows += _side_rows(report.income) + _side_rows(report.expenses)
    if report.transit or report.previous_transit:
        rows.append(
            [
                "Durchlaufend",
                "",
                "",
                "Durchlaufende Posten",
                report.transit,
                report.previous_transit,
            ]
        )
    rows += [["Endbestand", "", "", row.money.name, row.closing, None] for row in report.money]
    if centers:
        for row in report.centers:
            name = row.center.name if row.center is not None else "Ohne Kostenstelle"
            rows.append(["Einnahmen je Kostenstelle", "", "", name, row.income, None])
            rows.append(["Ausgaben je Kostenstelle", "", "", name, row.expenses, None])
            rows.append(["Ergebnis je Kostenstelle", "", "", name, row.result, row.previous_result])
    return _with_state(rows, report.provisional)


def sphere_rows(report: SphereReport) -> list[list[Cell]]:
    """Lists the ledger accounts by area, then what only passed through.

    :param report: The report.
    :return: Typed values in the order of ``SPHERE_HEADERS``.
    """
    rows: list[list[Cell]] = [
        [
            EXPORT_SPHERES[part.sphere] if part.sphere is not None else "Ohne Bereich",
            EXPORT_SIDES[row.direction],
            row.ledger.number,
            row.ledger.name,
            row.amount,
        ]
        for part in report.parts
        for row in part.rows
    ]
    if report.transit:
        rows.append(["", "Durchlaufend", "", "Durchlaufende Posten", report.transit])
    return _with_state(rows, report.provisional)
