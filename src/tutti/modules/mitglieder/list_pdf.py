# SPDX-License-Identifier: AGPL-3.0-or-later
"""A list of the card index (``lists.ListTable``) as an A4 PDF (#723).

Draws in the print design of the group like the master sheet (``person_pdf.py``): letterhead with
the title and the day, the table with a heading row that repeats on each page, the note about what
the list leaves out and the footer of the loan slip. Texts too long for their column are cut with
"…". The file decides nothing about rights, the routes do.
"""

from dataclasses import dataclass, field
from datetime import date

import pymupdf

from tutti.clock import today
from tutti.filestore import FileStore
from tutti.i18n import _, format_day
from tutti.labels.render import PT_PER_MM
from tutti.loans.slip_render import (
    CONTENT_WIDTH,
    GREY,
    MARGIN,
    Writer,
    draw_footers,
    draw_head,
)
from tutti.models import Group
from tutti.modules.mitglieder.lists import ListTable
from tutti.print_design import heading_font_ttf, hex_to_rgb, logo_png

# Font size and line height of the table, the gap between the columns
SIZE = 9.5
ROW_HEIGHT = 5.2 * PT_PER_MM
GAP = 3 * PT_PER_MM
# A column is never narrower than this
MIN_COLUMN = 14 * PT_PER_MM


@dataclass(frozen=True)
class ListSheet:
    """The list with the design of the group; it satisfies the ``Sheet`` protocol of the slip.

    :param table: The list.
    :param group_name: Name of the group for the letterhead.
    :param logo: Logo of the group as PNG, ``None`` without one.
    :param color: Primary colour of the print design.
    :param heading_font: Heading font as TrueType, ``None`` for Inter.
    :param created_on: Day of drawing, for the footer.
    :param notes: Unused, the page writer of the slip asks for it.
    """

    table: ListTable
    group_name: str
    logo: bytes | None = None
    color: tuple[float, float, float] = (0.0, 0.0, 0.0)
    heading_font: bytes | None = None
    created_on: date = field(default_factory=today)
    notes: tuple[str, ...] = ()

    @property
    def title(self) -> str:
        """Heading of the file: the list and its day or period.

        :return: ``Telefonliste 18.12.2026`` or ``Geburtstage 01.01.2027 – 31.03.2027``.
        """
        table = self.table
        if table.first is not None and table.last is not None:
            return f"{table.title} {format_day(table.first)} – {format_day(table.last)}"
        return f"{table.title} {format_day(table.on or today())}"


def load_sheet(db_group: Group, store: FileStore, table: ListTable) -> ListSheet:
    """Adds the print design of the group to a list.

    :param db_group: The group, for the letterhead.
    :param store: File store of the instance, for logo and heading font.
    :param table: The list.
    :return: The sheet ready to draw.
    """
    return ListSheet(
        table=table,
        group_name=db_group.name,
        logo=logo_png(store, db_group),
        color=hex_to_rgb(db_group.print_primary_color),
        heading_font=heading_font_ttf(store, db_group),
    )


def _widths(table: ListTable) -> list[float]:
    """Shares the content width among the columns by the length of their longest text.

    :param table: The list.
    :return: Width of each column in points; they add up to the content width.
    """
    weights = [
        max([len(column)] + [len(row[index]) for row in table.rows[:200]] + [4])
        for index, column in enumerate(table.columns)
    ]
    room = CONTENT_WIDTH - GAP * (len(weights) - 1)
    widths = [max(MIN_COLUMN, room * weight / sum(weights)) for weight in weights]
    scale = room / sum(widths)
    return [width * scale for width in widths]


def _row(writer: Writer, cells: tuple[str, ...], widths: list[float], bold: bool) -> None:
    """Draws one row of the table on the next baseline.

    :param writer: Position on the page.
    :param cells: The texts.
    :param widths: Column widths from ``_widths``.
    :param bold: Whether this is the heading row.
    """
    writer.y += ROW_HEIGHT
    x = MARGIN
    for cell, width in zip(cells, widths, strict=True):
        writer.text(
            x, cell, "bold" if bold else "regular", SIZE, width, writer.color if bold else (0, 0, 0)
        )
        x += width + GAP


def render_list(sheet: ListSheet) -> bytes:
    """Draws the list into a PDF.

    :param sheet: What ``load_sheet`` returned.
    :return: The PDF file; an empty list gets a line saying so.
    """
    table = sheet.table
    document = pymupdf.open()
    writer = Writer(document, sheet)  # type: ignore[arg-type]
    draw_head(writer, sheet)  # type: ignore[arg-type]
    widths = _widths(table)
    if not table.rows:
        writer.y += ROW_HEIGHT
        writer.text(MARGIN, _("Keine Einträge."), "regular", SIZE, CONTENT_WIDTH)
    else:
        _row(writer, table.columns, widths, True)
        writer.y += 2
        writer.rule()
        for cells in table.rows:
            if writer.ensure(ROW_HEIGHT * 2):
                _row(writer, table.columns, widths, True)
                writer.y += 2
                writer.rule()
            _row(writer, cells, widths, False)
    if table.note:
        writer.ensure(ROW_HEIGHT * 3)
        writer.y += ROW_HEIGHT * 1.5
        writer.text(MARGIN, table.note, "regular", SIZE - 1, CONTENT_WIDTH, GREY)
    draw_footers(document, sheet)  # type: ignore[arg-type]
    data = document.tobytes(garbage=3, deflate=True)
    document.close()
    return data
