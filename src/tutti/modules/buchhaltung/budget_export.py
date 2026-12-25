# SPDX-License-Identifier: AGPL-3.0-or-later
"""Plan and actual as rows for a CSV or Excel file (#701), see ``tutti.table_file``."""

from tutti.models import AccountingCostCenter, EntryDirection
from tutti.modules.buchhaltung.budget_figures import Figure
from tutti.modules.buchhaltung.budget_report import BudgetReport
from tutti.table_file import Cell

# German like every export: the file is for the assembly and the tax adviser
EXPORT_HEADERS = (
    "Kostenstelle",
    "Kürzel",
    "Art",
    "Konto",
    "Bezeichnung",
    "Plan",
    "Ist",
    "Rest",
    "Prozent",
    "Notiz",
)
EXPORT_SIDES = {EntryDirection.IN: "Einnahmen", EntryDirection.OUT: "Ausgaben"}


def _export_row(
    center: AccountingCostCenter | None, figure: Figure, number: str, name: str, note: str
) -> list[Cell]:
    """Builds a row of the export.

    :param center: The cost center.
    :param figure: Plan and actual.
    :param number: Number of the ledger account, empty for a group or a sum.
    :param name: What the row is about.
    :param note: Note of the plan.
    :return: Values in the order of ``EXPORT_HEADERS``.
    """
    return [
        center.name if center is not None else "Ohne Kostenstelle",
        center.code if center is not None else "",
        EXPORT_SIDES[figure.direction],
        number,
        name,
        figure.planned,
        figure.actual,
        figure.rest,
        figure.percent,
        note,
    ]


def export_rows(report: BudgetReport) -> list[list[Cell]]:
    """Lists the rows of the export: ledger accounts and groups, never their sums.

    :param report: The report; one with totals only gives a row per cost center and side.
    :return: Typed values in the order of ``EXPORT_HEADERS``.
    """
    found: list[list[Cell]] = []
    for center in report.centers:
        for row in center.rows:
            number = row.ledger.number if row.ledger is not None else ""
            named = row.ledger or row.group
            assert named is not None
            note = row.line.note if row.line is not None else ""
            found.append(_export_row(center.center, row.figure, number, named.name, note))
        if not center.rows:
            for figure in (center.income, center.expenses):
                if figure.planned is not None or figure.actual:
                    found.append(_export_row(center.center, figure, "", "Summe", ""))
    return found
