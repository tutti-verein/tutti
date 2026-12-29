# SPDX-License-Identifier: AGPL-3.0-or-later
"""Draws the reports of a fiscal year (#703) as A4 PDFs in the print design of the group.

``render_annual`` is the report for the general assembly: the money accounts from start to end,
income and expenses by groups with their ledger accounts, on wish the cost centers. A club with 40
ledger accounts fits on two pages. ``render_spheres`` lists income and expenses by tax area for the
tax adviser, with the limit of the taxation for a nonprofit club. Both carry "vorläufig" in the
heading while the year is not closed.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import pymupdf

from tutti.clock import today
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.i18n import _, format_day, format_money_grouped, pgettext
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
from tutti.models import AccountingFiscalYear, Group
from tutti.modules.buchhaltung import labels
from tutti.modules.buchhaltung.annual_report import AnnualReport, GroupAmount, ReportSide
from tutti.modules.buchhaltung.books import report_name
from tutti.modules.buchhaltung.ledger_groups import SIDES
from tutti.modules.buchhaltung.report_texts import (
    drafts_text,
    limit_text,
    reversals_text,
    sphere_name,
)
from tutti.modules.buchhaltung.sphere_report import SpherePart, SphereReport
from tutti.print_design import load_print_design

SMALL = SIZES["terms"]
ROW = 12.6
# Name, amount, year before
AMOUNTS = (0.64, 0.18, 0.18)
# Name and three amounts: money accounts and areas
BALANCES = (0.46, 0.18, 0.18, 0.18)
# Name and four amounts: cost centers with the year before
CENTERS = (0.36, 0.16, 0.16, 0.16, 0.16)
INDENT = 10


@dataclass(frozen=True)
class ReportSheet:
    """Head and footer of a report, read like a slip."""

    title: str
    group_name: str
    created_on: date
    logo: bytes | None
    color: tuple[float, float, float]
    heading_font: bytes | None
    year: AccountingFiscalYear
    notes: tuple[str, ...] = ()


def load_sheet(
    settings: Settings, group: Group, title: str, report: AnnualReport | SphereReport
) -> ReportSheet:
    """Collects the head of a report.

    :param settings: Settings naming the file store.
    :param group: The leading group, its design is used.
    :param title: Name of the report.
    :param report: The report.
    :return: The head.
    """
    design = load_print_design(file_store(settings), group)
    title = _("{report} {year}").format(report=title, year=report.year.name)
    if report.provisional:
        title = _("{title} (vorläufig)").format(title=title)
    return ReportSheet(
        title=title,
        group_name=report_name(group),
        created_on=today(),
        logo=design.logo,
        color=design.color,
        heading_font=design.heading_font,
        year=report.year,
    )


def money(amount: Decimal | None) -> str:
    """Writes an amount.

    :param amount: The amount.
    :return: With thousands separators, a dash for ``None``.
    """
    return "–" if amount is None else format_money_grouped(amount)


def _render(sheet: ReportSheet, draw: Callable[[Writer], None]) -> bytes:
    """Draws head, period, content and footers.

    :param sheet: The head.
    :param draw: Draws the content.
    :return: The PDF file.
    """
    document = pymupdf.open()
    writer = Writer(document, sheet)
    draw_head(writer, sheet)
    period = _("{first} bis {last}").format(
        first=format_day(sheet.year.starts_on), last=format_day(sheet.year.ends_on)
    )
    writer.text(MARGIN, period, "regular", SIZES["text"], CONTENT_WIDTH)
    writer.y += 4 * PT_PER_MM
    draw(writer)
    draw_footers(document, sheet)
    data = document.tobytes(garbage=3, deflate=True)
    document.close()
    return data


def draw_row(
    writer: Writer,
    columns: Sequence[float],
    cells: Sequence[str],
    weight: str = "regular",
    indent: float = 0,
    rule: bool = False,
) -> None:
    """Writes a row: the name at the left, amounts at the right edge of their column.

    :param writer: Position on the page.
    :param columns: Width of each column as part of the page.
    :param cells: Text of each column.
    :param weight: ``regular`` or ``bold``.
    :param indent: Moves the name to the right.
    :param rule: Draws a line below.
    """
    writer.y += ROW
    edge = MARGIN
    for index, (share, text) in enumerate(zip(columns, cells, strict=True)):
        width = CONTENT_WIDTH * share
        if index == 0:
            writer.text(edge + indent, text, weight, SMALL, width - indent - 4)
        else:
            write_right(writer, edge + width, text, weight, width - 2)
        edge += width
    if rule:
        draw_rule(writer)


def draw_columns(
    writer: Writer, text: str, columns: Sequence[float], names: Sequence[str], rows: int
) -> None:
    """Writes the heading of a table with the names of its columns, on a new page if needed.

    :param writer: Position on the page.
    :param text: The heading.
    :param columns: Width of each column.
    :param names: Names of the columns after the first.
    :param rows: Rows that stay with it.
    """
    writer.ensure(ROW * (rows + 1) + SIZES["text"] + 4 * PT_PER_MM)
    writer.y += SIZES["text"] + 3 * PT_PER_MM
    writer.heading(MARGIN, text, SIZES["text"] + 1, CONTENT_WIDTH * columns[0])
    writer.y -= ROW
    draw_row(writer, columns, ("", *names), "bold", rule=True)


def _note(writer: Writer, text: str, weight: str = "regular") -> None:
    """Writes a small paragraph, four lines at most.

    :param writer: Position on the page.
    :param text: The text.
    :param weight: ``regular`` or ``bold``.
    """
    lines = wrap_text(text, weight, SMALL, CONTENT_WIDTH, 4)
    writer.ensure(ROW * len(lines))
    for line in lines:
        writer.y += ROW
        writer.text(MARGIN, line, weight, SMALL, CONTENT_WIDTH, GREY)


def _draft_note(writer: Writer, drafts: int) -> None:
    """Says that drafts are missing in the report.

    :param writer: Position on the page.
    :param drafts: How many.
    """
    if drafts:
        _note(writer, drafts_text(drafts))


# ---- report for the assembly ---------------------------------------------------------------


def _draw_group(writer: Writer, part: GroupAmount, compared: bool) -> None:
    """Draws a group with its ledger accounts, the first of them always on the same page.

    :param writer: Position on the page.
    :param part: The group.
    :param compared: Whether there is a year before.
    """

    def cells(name: str, amount: Decimal, previous: Decimal | None) -> tuple[str, str, str]:
        """Builds the cells of a row.

        :param name: What it is about.
        :param amount: Amount of the year.
        :param previous: Amount of the year before.
        :return: Three texts, the last empty without a year before.
        """
        return name, money(amount), money(previous) if compared else ""

    writer.ensure(ROW * 2)
    name = part.group.name if part.group is not None else _("Ohne Kontengruppe")
    draw_row(writer, AMOUNTS, cells(name, part.amount, part.previous), "bold")
    for row in part.rows:
        writer.ensure(ROW)
        text = f"{row.ledger.number} {row.ledger.name}"
        draw_row(writer, AMOUNTS, cells(text, row.amount, row.previous), indent=INDENT)
    draw_rule(writer)


def _draw_side(writer: Writer, side: ReportSide, report: AnnualReport) -> None:
    """Draws income or expenses.

    :param writer: Position on the page.
    :param side: The side.
    :param report: The report, for the names of the years.
    """
    compared = report.previous is not None
    names = (report.year.name, report.previous.name if report.previous is not None else "")
    title = str(labels.SIDES[side.direction])
    draw_columns(writer, title, AMOUNTS, names, 3)
    for part in side.groups:
        _draw_group(writer, part, compared)
    writer.ensure(ROW)
    total = _("Summe {side}").format(side=title)
    draw_row(
        writer,
        AMOUNTS,
        (total, money(side.amount), money(side.previous) if compared else ""),
        "bold",
        rule=True,
    )


def _draw_annual(writer: Writer, report: AnnualReport, centers: bool) -> None:
    """Draws the content of the report for the assembly.

    :param writer: Position on the page.
    :param report: The report.
    :param centers: Whether the cost centers follow.
    """
    names = (_("Anfang"), _("Veränderung"), _("Ende"))
    draw_columns(writer, _("Bestände"), BALANCES, names, min(len(report.money), 4) + 1)
    for row in report.money:
        writer.ensure(ROW)
        cells = (row.money.name, money(row.opening), money(row.change), money(row.closing))
        draw_row(writer, BALANCES, cells, rule=True)
    writer.ensure(ROW)
    change = report.closing - report.opening
    cells = (_("Zusammen"), money(report.opening), money(change), money(report.closing))
    draw_row(writer, BALANCES, cells, "bold", rule=True)

    _draw_side(writer, report.income, report)
    _draw_side(writer, report.expenses, report)
    compared = report.previous is not None
    names = (report.year.name, report.previous.name if report.previous is not None else "")
    draw_columns(writer, _("Ergebnis"), AMOUNTS, names, 2)
    rows = [(_("Einnahmen minus Ausgaben"), report.result, report.previous_result, "bold")]
    if report.transit or report.previous_transit:
        text = _("Durchlaufende Posten, z. B. Pfand oder Wechselgeld")
        rows.append((text, report.transit, report.previous_transit, "regular"))
    for text, amount, previous, weight in rows:
        writer.ensure(ROW)
        cells = (text, money(amount), money(previous) if compared else "")
        draw_row(writer, AMOUNTS, cells, weight, rule=True)
    if centers and report.centers:
        before = report.previous
        names = (
            _("Einnahmen"),
            pgettext("money", "Ausgaben"),
            _("Ergebnis"),
            _("Ergebnis %(year)s") % {"year": before.name} if before is not None else "",
        )
        draw_columns(writer, _("Nach Kostenstellen"), CENTERS, names, 2)
        for row in report.centers:
            writer.ensure(ROW)
            cells = (
                row.center.name if row.center is not None else _("Ohne Kostenstelle"),
                money(row.income),
                money(row.expenses),
                money(row.result),
                money(row.previous_result) if compared else "",
            )
            draw_row(writer, CENTERS, cells, rule=True)
    writer.y += 2 * PT_PER_MM
    _draft_note(writer, report.drafts)


def render_annual(
    settings: Settings, group: Group, report: AnnualReport, centers: bool = False
) -> bytes:
    """Draws the report for the general assembly.

    :param settings: Settings naming the file store.
    :param group: The leading group.
    :param report: The report.
    :param centers: Whether the cost centers follow.
    :return: The PDF file.
    """
    sheet = load_sheet(settings, group, _("Kassenbericht"), report)
    return _render(sheet, lambda writer: _draw_annual(writer, report, centers))


# ---- income and expenses by area -----------------------------------------------------------


def _draw_part(writer: Writer, part: SpherePart) -> None:
    """Draws an area with its ledger accounts.

    :param writer: Position on the page.
    :param part: The area.
    """
    name = sphere_name(part.sphere)
    names = (_("Einnahmen"), pgettext("money", "Ausgaben"), _("Ergebnis"))
    draw_columns(writer, name, BALANCES, names, 2)
    for row in part.rows:
        writer.ensure(ROW)
        amounts = ["", "", ""]
        amounts[SIDES.index(row.direction)] = money(row.amount)
        draw_row(writer, BALANCES, (f"{row.ledger.number} {row.ledger.name}", *amounts))
    if part.rows:
        draw_rule(writer)
    writer.ensure(ROW)
    cells = (_("Summe"), money(part.income), money(part.expenses), money(part.result))
    draw_row(writer, BALANCES, cells, "bold", rule=True)


def _draw_spheres(writer: Writer, report: SphereReport) -> None:
    """Draws the content of the report by area.

    :param writer: Position on the page.
    :param report: The report.
    """
    names = (_("Einnahmen"), pgettext("money", "Ausgaben"), _("Ergebnis"))
    draw_columns(writer, _("Übersicht"), BALANCES, names, len(report.parts) + 1)
    for part in report.parts:
        cells = (
            sphere_name(part.sphere),
            money(part.income),
            money(part.expenses),
            money(part.result),
        )
        draw_row(writer, BALANCES, cells, rule=True)
    cells = (_("Zusammen"), money(report.income), money(report.expenses), money(report.result))
    draw_row(writer, BALANCES, cells, "bold", rule=True)
    if report.limit is not None:
        writer.y += 2 * PT_PER_MM
        for index, text in enumerate(limit_text(report.limit)):
            _note(writer, text, "regular" if index else "bold")
    for part in report.parts:
        if part.rows:
            _draw_part(writer, part)
    writer.y += 2 * PT_PER_MM
    _note(writer, _("Beträge brutto, wie das Geld geflossen ist."))
    if report.assets:
        _note(
            writer,
            _(
                "In den Ausgaben stecken Anschaffungen für {amount}. Der Steuerberater schreibt "
                "sie über die Jahre ab."
            ).format(amount=money(report.assets)),
        )
    if report.transit:
        _note(
            writer,
            _("Durchlaufende Posten zählen nicht: {amount}").format(amount=money(report.transit)),
        )
    if report.reversals:
        _note(writer, reversals_text(report.reversals))
    _draft_note(writer, report.drafts)


def render_spheres(settings: Settings, group: Group, report: SphereReport) -> bytes:
    """Draws income and expenses by area.

    :param settings: Settings naming the file store.
    :param group: The leading group.
    :param report: The report.
    :return: The PDF file.
    """
    sheet = load_sheet(settings, group, _("EÜR nach Bereichen"), report)
    return _render(sheet, lambda writer: _draw_spheres(writer, report))
