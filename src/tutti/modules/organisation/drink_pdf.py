# SPDX-License-Identifier: AGPL-3.0-or-later
"""Draws the settlement of the drinks of an event (#1005) as an A4 PDF in the design of the group.

From top to bottom: the letterhead, the event, a table with the quantities of every article and
what it should have brought, the sums, the comparison with the cash registers and the deliveries.
The settlement explains a difference to the board and the brewery, so it shows every number the
result comes from.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import pymupdf
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.i18n import _, format_day, format_money_grouped, format_number
from tutti.labels.render import PT_PER_MM, wrap_text
from tutti.loans.slip_render import (
    CONTENT_WIDTH,
    GREY,
    MARGIN,
    SIZES,
    Writer,
    draw_footers,
    draw_head,
    draw_rule,
    write_right,
)
from tutti.models import Group, PlanningProject
from tutti.modules.organisation.cash_pdf import SMALL, write_small
from tutti.modules.organisation.drink_figures import (
    CONTAINER_LABELS,
    Comparison,
    DrinkFigures,
)
from tutti.modules.organisation.drinks import DrinksView, view_of
from tutti.print_design import load_print_design

ROW = 13.5
# Article, container, delivered, back, left, free, broken, sold, price, expected
COLUMNS = (0.24, 0.12, 0.08, 0.075, 0.075, 0.075, 0.075, 0.085, 0.08, 0.095)
# Register or area, expected, taken in, difference, percent
COMPARED = (0.4, 0.16, 0.16, 0.16, 0.12)


@dataclass(frozen=True)
class DrinksSheet:
    """Everything the PDF shows; head and footer read it like a slip."""

    title: str
    group_name: str
    created_on: date
    logo: bytes | None
    color: tuple[float, float, float]
    heading_font: bytes | None
    project_name: str
    days: str
    view: DrinksView
    notes: tuple[str, ...] = ()


def percent_text(value: Decimal | None) -> str:
    """Writes a difference in percent.

    :param value: Percent with one decimal.
    :return: ``-3,5 %`` in the notation of the language, empty for ``None``.
    """
    return "" if value is None else _("{number} %").format(number=format_number(value, 1))


def missing_text(row: Comparison) -> str:
    """Says why the income of a comparison is not known.

    :param row: The comparison.
    :return: A few words, empty when it is known.
    """
    return {
        "": "",
        "count": _("noch nicht gezählt"),
        "split": _("noch nicht aufgeteilt"),
        "register": _("keine Kasse im Bereich"),
    }[row.missing]


def problem_text(row: DrinkFigures) -> str:
    """Says what cannot be right about an article.

    :param row: Its figures.
    :return: A sentence, empty when nothing is wrong.
    """
    return {
        "": "",
        "returned": _("Es ging mehr zurück, als geliefert wurde."),
        "used": _("Rest, Freigetränke und Bruch sind mehr, als da war."),
    }[row.problem]


def load_sheet(
    db: Session, group: Group, settings: Settings, project: PlanningProject
) -> DrinksSheet:
    """Collects what the settlement shows.

    :param db: Database session.
    :param group: Group of the project.
    :param settings: Settings naming the file store.
    :param project: The project.
    :return: The sheet.
    """
    design = load_print_design(file_store(settings), group)
    first, last = project.event_starts_on, project.event_ends_on
    days = "" if first is None else format_day(first)
    if first is not None and last is not None and last != first:
        days = _("{first} bis {last}").format(first=days, last=format_day(last))
    return DrinksSheet(
        title=_("Getränkeabrechnung"),
        group_name=group.name,
        created_on=today(),
        logo=design.logo,
        color=design.color,
        heading_font=design.heading_font,
        project_name=project.name,
        days=days,
        view=view_of(db, project),
    )


def render_sheet(sheet: DrinksSheet) -> bytes:
    """Draws the settlement.

    :param sheet: What it shows.
    :return: The PDF file.
    """
    document = pymupdf.open()
    writer = Writer(document, sheet)
    draw_head(writer, sheet)
    writer.text(MARGIN, sheet.project_name, "bold", SIZES["text"], CONTENT_WIDTH * 0.65)
    write_right(
        writer, MARGIN + CONTENT_WIDTH, sheet.days, "regular", CONTENT_WIDTH * 0.33, SIZES["text"]
    )
    writer.y += 6 * PT_PER_MM
    _draw_articles(writer, sheet)
    _draw_sums(writer, sheet)
    _draw_comparison(writer, sheet)
    _draw_deliveries(writer, sheet)
    draw_footers(document, sheet)
    data = document.tobytes(garbage=3, deflate=True)
    document.close()
    return data


def _row(
    writer: Writer, columns: Sequence[float], cells: Sequence[str], left_columns: int, weight: str
) -> None:
    """Writes a row of a table.

    :param writer: Position on the page.
    :param columns: Width of each column as part of the page.
    :param cells: Text of each column.
    :param left_columns: How many columns start at the left, the others end at the right.
    :param weight: ``regular`` or ``bold``.
    """
    left = MARGIN
    for index, (share, text) in enumerate(zip(columns, cells, strict=True)):
        width = CONTENT_WIDTH * share
        if index < left_columns:
            writer.text(left, text, weight, SMALL, width - 4)
        else:
            write_right(writer, left + width, text, weight, width - 2)
        left += width


def _draw_articles(writer: Writer, sheet: DrinksSheet) -> None:
    """Draws the table of the articles; the heading comes again on every page.

    :param writer: Position on the page.
    :param sheet: The sheet.
    """

    def heading() -> None:
        """Writes the names of the columns."""
        writer.y += SMALL
        names = (
            _("Artikel"),
            _("Gebinde"),
            _("Geliefert"),
            _("Zurück"),
            _("Rest"),
            _("Frei"),
            _("Bruch"),
            _("Verkauft"),
            _("Preis"),
            _("Soll"),
        )
        _row(writer, COLUMNS, names, 2, "bold")
        draw_rule(writer)

    heading()
    for row in sheet.view.rows:
        article = row.article
        problem = problem_text(row)
        if writer.ensure(ROW * (2 if problem else 1)):
            heading()
        writer.y += ROW
        cells = (
            article.name,
            _("{container} zu {number}").format(
                container=CONTAINER_LABELS[article.container],
                number=format_number(article.portions),
            ),
            str(row.delivered),
            str(article.returned),
            *(
                format_number(value) if value else "–"
                for value in (article.leftover, article.free, article.broken)
            ),
            format_number(row.sold),
            format_money_grouped(article.price),
            format_money_grouped(row.expected),
        )
        _row(writer, COLUMNS, cells, 2, "regular")
        if problem:
            writer.y += ROW - 2
            writer.text(MARGIN, problem, "regular", SMALL, CONTENT_WIDTH, GREY)
        draw_rule(writer)
    # The sum and its explanation stay together, above the footer
    writer.ensure(ROW * 4)
    writer.y += ROW + 2
    _row(
        writer,
        COLUMNS,
        (_("Summe"), *[""] * 8, format_money_grouped(sheet.view.expected)),
        2,
        "bold",
    )
    writer.y += ROW
    text = _(
        "Geliefert und Zurück in Gebinden, Rest, Frei, Bruch und Verkauft in Portionen. Soll ist, "
        "was die verkauften Portionen zum Preis ergeben."
    )
    for line in wrap_text(text, "regular", SMALL, CONTENT_WIDTH, 2):
        writer.text(MARGIN, line, "regular", SMALL, CONTENT_WIDTH, GREY)
        writer.y += ROW - 2
    writer.y += 3 * PT_PER_MM


def _heading(writer: Writer, text: str, rows: int) -> None:
    """Writes the heading of a section, on a new page when its first rows do not fit.

    :param writer: Position on the page.
    :param text: The heading.
    :param rows: Rows that stay with it.
    """
    writer.ensure(ROW * (rows + 2))
    writer.y += SIZES["text"]
    writer.heading(MARGIN, text, SIZES["text"], CONTENT_WIDTH)
    writer.y += 3


def _draw_sums(writer: Writer, sheet: DrinksSheet) -> None:
    """Draws expected income, cost of goods and deposit.

    :param writer: Position on the page.
    :param sheet: The sheet.
    """
    view = sheet.view
    rows = [(_("Soll-Einnahmen"), view.expected)]
    if view.cost is not None:
        label = _("Wareneinsatz (ohne Pfand)")
        if not view.cost_complete:
            label = _("Wareneinsatz (ohne Pfand, nicht für alle Artikel bekannt)")
        rows.append((label, view.cost))
    if view.deposit:
        rows.append((_("Pfand, kommt mit dem Leergut zurück"), view.deposit))
    _heading(writer, _("Ergebnis"), len(rows))
    for text, amount in rows:
        writer.y += ROW
        writer.text(MARGIN, text, "regular", SMALL, CONTENT_WIDTH * 0.6)
        write_right(
            writer, MARGIN + CONTENT_WIDTH * 0.72, format_money_grouped(amount), "regular", 90
        )
        draw_rule(writer, MARGIN, CONTENT_WIDTH * 0.72)
    writer.y += 5 * PT_PER_MM


def _draw_comparison(writer: Writer, sheet: DrinksSheet) -> None:
    """Draws what should have been taken in beside what was counted.

    :param writer: Position on the page.
    :param sheet: The sheet.
    """
    rows, total = list(sheet.view.comparisons), sheet.view.total
    if not rows or total is None:
        return
    _heading(writer, _("Vergleich mit den Kassen"), min(len(rows), 4) + 1)
    writer.y += SMALL
    names = (_("Kasse oder Bereich"), _("Soll"), _("Ist"), _("Differenz"), _("in Prozent"))
    _row(writer, COMPARED, names, 1, "bold")
    draw_rule(writer)
    if len(rows) > 1:
        rows.append(total)
    for row in rows:
        writer.ensure(ROW)
        writer.y += ROW
        label = row.label
        if row.actual is not None and row.provisional and row is not total:
            label = _("{name} (noch offen)").format(name=label)
        actual, difference = "–", missing_text(row)
        if row.actual is not None and row.difference is not None:
            actual = format_money_grouped(row.actual)
            difference = format_money_grouped(row.difference)
        cells = (
            label,
            format_money_grouped(row.expected),
            actual,
            difference,
            percent_text(row.percent),
        )
        _row(writer, COMPARED, cells, 1, "bold" if row is total else "regular")
        draw_rule(writer)
    if sheet.view.unassigned:
        text = _("Ohne Kasse oder Bereich, nicht verglichen: {amount}").format(
            amount=format_money_grouped(sheet.view.unassigned)
        )
        write_small(writer, text)
    writer.y += 5 * PT_PER_MM


def _draw_deliveries(writer: Writer, sheet: DrinksSheet) -> None:
    """Lists the deliveries with their containers.

    :param writer: Position on the page.
    :param sheet: The sheet.
    """
    if not sheet.view.deliveries:
        return
    names = {row.article.id: row.article for row in sheet.view.rows}
    _heading(writer, _("Lieferungen"), 1)
    for delivery in sheet.view.deliveries:
        came = {item.article_id: item.quantity for item in delivery.items}
        parts = [f"{came[key]} × {each.name}" for key, each in names.items() if key in came]
        head = format_day(delivery.delivered_on)
        if delivery.note:
            head = f"{head}, {delivery.note}"
        for line in wrap_text(f"{head}: {', '.join(parts)}", "regular", SMALL, CONTENT_WIDTH, 12):
            writer.ensure(ROW)
            writer.y += ROW - 1
            writer.text(MARGIN, line, "regular", SMALL, CONTENT_WIDTH)
