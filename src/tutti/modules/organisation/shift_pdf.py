# SPDX-License-Identifier: AGPL-3.0-or-later
"""Draws days of the shift plan as a PDF in A4 landscape with PyMuPDF (#541).

The sheet to hang up at the event, in the layout of the old spreadsheet: a page per day with the
group, project, day and the date it was drawn ("Stand") at the top, first and last of the whole
event below, then a table with the times of the shift blocks on the left and a column per area.
The head of a column names the area, its responsible people, first and last; a cell lists the
people (a "?" behind the name for "vorläufig", their own time in brackets), placeholders of a
group with their places and a "?" for each open place. More than ``AREAS_PER_PAGE`` areas or
more rows than fit continue on further pages of the same day. Phone numbers never appear, the
plan holds none. Fonts and shortening come from ``labels.render`` (Inter).
"""

from dataclasses import dataclass
from datetime import date

import pymupdf

from tutti.i18n import N_, _, format_day
from tutti.labels.render import FONT_NAMES, PT_PER_MM, fit_text, font_buffer
from tutti.modules.organisation.shifts import (
    DAY_KIND_LABELS,
    DayGrid,
    RoleEntry,
    ShiftView,
)

WIDTH = 297 * PT_PER_MM
HEIGHT = 210 * PT_PER_MM
MARGIN = 12 * PT_PER_MM
TIME_COLUMN = 24 * PT_PER_MM
AREAS_PER_PAGE = 6
LINE = 3.8 * PT_PER_MM
PAD = 1.2 * PT_PER_MM
SIZE = 8
HEAD_SIZE = 8.5
TITLE_SIZE = 14
BLACK = (0, 0, 0)
GREY = (0.4, 0.4, 0.4)
RULE = (0.7, 0.7, 0.7)
SHADE = (0.93, 0.93, 0.93)
# Most pages of one PDF, against a plan of many days with many areas
MAX_PAGES = 120
WEEKDAYS = (N_("Mo"), N_("Di"), N_("Mi"), N_("Do"), N_("Fr"), N_("Sa"), N_("So"))


@dataclass(frozen=True)
class Line:
    """One line of text in a cell.

    :param text: The text.
    :param weight: ``regular`` or ``bold``.
    :param muted: Grey instead of black, e.g. for open places.
    """

    text: str
    weight: str = "regular"
    muted: bool = False


def day_title(grid: DayGrid) -> str:
    """Writes the heading of a day, e.g. "Fr 03.07.2027 · Veranstaltung · Festbetrieb".

    :param grid: The grid of the day.
    :return: The text.
    """
    day = grid.day
    parts = [
        f"{_(WEEKDAYS[day.day.weekday()])} {format_day(day.day)}",
        str(DAY_KIND_LABELS[day.kind]),
    ]
    if day.title:
        parts.append(day.title)
    return " · ".join(parts)


def _roles_text(label: str, entries: list[RoleEntry]) -> str:
    """Writes roles of one kind, e.g. "Auf: Mia Muster".

    :param label: Short German name of the kind.
    :param entries: The roles.
    :return: The text, empty without roles.
    """
    if not entries:
        return ""
    return f"{label}: " + ", ".join(each.text for each in entries)


def cell_lines(views: list[ShiftView]) -> list[Line]:
    """Lists the lines of one cell: per shift its label, people, placeholders and open places.

    :param views: The shifts of the cell.
    :return: The lines.
    """
    lines: list[Line] = []
    for view in views:
        if view.shift.label or len(views) > 1:
            lines.append(Line(view.shift.label or view.time_text, "bold"))
        for entry in view.entries:
            text = entry.name
            if entry.kind == "placeholder":
                text = f"{entry.name} ({entry.assignment.places})"
            if entry.assignment.tentative:
                text += " ?"
            if entry.own_time:
                text += f" ({entry.own_time})"
            lines.append(Line(text, muted=entry.kind == "deleted"))
        if view.figures.open:
            lines.append(Line(" ".join(["?"] * view.figures.open), "bold", muted=True))
    return lines


def _write(page: pymupdf.Page, x: float, y: float, line: Line, size: float, width: float) -> None:
    """Writes one line, shortened to a width.

    :param page: The page.
    :param x: Left edge.
    :param y: Baseline.
    :param line: The line.
    :param size: Font size.
    :param width: Available width.
    """
    text = fit_text(line.text, line.weight, size, width)
    if text:
        page.insert_text(
            (x, y),
            text,
            fontname=FONT_NAMES[line.weight],
            fontsize=size,
            color=GREY if line.muted else BLACK,
        )


def _new_page(document: pymupdf.Document) -> pymupdf.Page:
    """Adds a page in A4 landscape with the fonts.

    :param document: The document.
    :return: The page.
    """
    page = document.new_page(width=WIDTH, height=HEIGHT)
    for weight, name in FONT_NAMES.items():
        page.insert_font(fontname=name, fontbuffer=font_buffer(weight))
    return page


def _head(
    page: pymupdf.Page, grid: DayGrid, project: str, group: str, drawn_on: date, part: str
) -> float:
    """Draws the head of a page.

    :param page: The page.
    :param grid: The grid of the day.
    :param project: Name of the project.
    :param group: Name of the group.
    :param drawn_on: Day of the print ("Stand").
    :param part: Note on a continued page, e.g. "Fortsetzung".
    :return: Top of the table.
    """
    width = WIDTH - 2 * MARGIN
    y = MARGIN + 4
    _write(page, MARGIN, y, Line(group, muted=True), SIZE, width)
    _write(
        page,
        MARGIN,
        y + 16,
        Line(_("Schichtplan {project}").format(project=project), "bold"),
        TITLE_SIZE,
        width,
    )
    title = day_title(grid) + (f" · {part}" if part else "")
    _write(page, MARGIN, y + 30, Line(title, "bold"), HEAD_SIZE + 1, width)
    stand = _("Stand {date}").format(date=format_day(drawn_on))
    _write(page, WIDTH - MARGIN - 60, y, Line(stand, muted=True), SIZE, 60)
    y += 42
    event = "   ".join(
        text
        for text in (
            _roles_text(_("Erster"), grid.firsts.get(None, [])),
            _roles_text(_("Letzter"), grid.lasts.get(None, [])),
        )
        if text
    )
    if event:
        _write(page, MARGIN, y, Line(event), SIZE, width)
        y += LINE + 2
    return y


def _column_head(grid: DayGrid, area_id: object, name: str) -> list[Line]:
    """Lists the lines of the head of an area column.

    :param grid: The grid of the day.
    :param area_id: Id of the area.
    :param name: Name of the area.
    :return: Name, responsible people, first and last.
    """
    lines = [Line(name, "bold")]
    for label, entries in (
        (_("Verantw."), grid.leads.get(area_id, [])),  # type: ignore[arg-type]
        (_("Erster"), grid.firsts.get(area_id, [])),  # type: ignore[arg-type]
        (_("Letzter"), grid.lasts.get(area_id, [])),  # type: ignore[arg-type]
    ):
        text = _roles_text(label, entries)
        if text:
            lines.append(Line(text, muted=True))
    return lines


@dataclass(frozen=True)
class Columns:
    """The area columns of one page of a day.

    :param heads: Lines of the head of each column.
    :param head_height: Height of the row of heads.
    :param width: Width of one area column.
    """

    heads: list[list[Line]]
    head_height: float
    width: float


def _start_page(
    document: pymupdf.Document,
    grid: DayGrid,
    texts: tuple[str, str, date],
    note: str,
    columns: Columns,
) -> tuple[pymupdf.Page, float] | None:
    """Begins a page of a day with its head and the heads of the columns.

    :param document: The document.
    :param grid: The grid of the day.
    :param texts: Name of the project, name of the group and day of the print.
    :param note: Note on a continued page.
    :param columns: The columns of the page.
    :return: The page and the top of its first row, ``None`` past ``MAX_PAGES``.
    """
    if document.page_count >= MAX_PAGES:
        return None
    project, group, drawn_on = texts
    page = _new_page(document)
    top = _head(page, grid, project, group, drawn_on, note)
    page.draw_rect(
        pymupdf.Rect(MARGIN, top, WIDTH - MARGIN, top + columns.head_height),
        color=None,
        fill=SHADE,
    )
    _write(page, MARGIN + PAD, top + PAD + SIZE, Line(_("Zeit"), "bold"), SIZE, TIME_COLUMN)
    for index, lines in enumerate(columns.heads):
        x = MARGIN + TIME_COLUMN + index * columns.width
        for number, line in enumerate(lines):
            _write(
                page, x + PAD, top + PAD + SIZE + number * LINE, line, SIZE, columns.width - 2 * PAD
            )
    return page, top + columns.head_height


def _draw_day(
    document: pymupdf.Document, grid: DayGrid, project: str, group: str, drawn_on: date
) -> None:
    """Draws the pages of one day.

    :param document: The document.
    :param grid: The grid of the day.
    :param project: Name of the project.
    :param group: Name of the group.
    :param drawn_on: Day of the print.
    """
    texts = (project, group, drawn_on)
    chunks = [
        grid.areas[start : start + AREAS_PER_PAGE]
        for start in range(0, max(len(grid.areas), 1), AREAS_PER_PAGE)
    ]
    for number, chunk in enumerate(chunks):
        heads = [_column_head(grid, area.id, area.name) for area in chunk]
        columns = Columns(
            heads=heads,
            head_height=max((len(each) for each in heads), default=1) * LINE + 2 * PAD,
            width=(WIDTH - 2 * MARGIN - TIME_COLUMN) / max(len(chunk), 1),
        )
        rows = [
            (slot, [cell_lines(cells.get(area.id, [])) for area in chunk])
            for slot, cells in grid.rows
        ]
        rows = [row for row in rows if any(row[1])]
        started = _start_page(document, grid, texts, _("Fortsetzung") if number else "", columns)
        if started is None:
            return
        page, y = started
        if not rows:
            _write(
                page,
                MARGIN,
                y + 14,
                Line(_("Keine Schichten an diesem Tag."), muted=True),
                SIZE,
                200,
            )
        for slot, cells in rows:
            height = max((len(lines) for lines in cells), default=1) * LINE + 2 * PAD
            if y + height > HEIGHT - MARGIN:
                started = _start_page(document, grid, texts, _("Fortsetzung"), columns)
                if started is None:
                    return
                page, y = started
            _write(page, MARGIN + PAD, y + PAD + SIZE, Line(slot.text, "bold"), SIZE, TIME_COLUMN)
            for index, lines in enumerate(cells):
                x = MARGIN + TIME_COLUMN + index * columns.width
                for line_number, line in enumerate(lines):
                    _write(
                        page,
                        x + PAD,
                        y + PAD + SIZE + line_number * LINE,
                        line,
                        SIZE,
                        columns.width - 2 * PAD,
                    )
            page.draw_line(
                (MARGIN, y + height), (WIDTH - MARGIN, y + height), color=RULE, width=0.5
            )
            for index in range(len(chunk) + 1):
                x = MARGIN + TIME_COLUMN + index * columns.width
                page.draw_line((x, y), (x, y + height), color=RULE, width=0.5)
            y += height


def render_shift_plan(grids: list[DayGrid], project: str, group: str, drawn_on: date) -> bytes:
    """Draws days of a shift plan as a PDF, a page (or more) per day.

    :param grids: The grids of the days to print.
    :param project: Name of the project.
    :param group: Name of the group.
    :param drawn_on: Day of the print ("Stand").
    :return: The PDF file; without days one page with a note.
    """
    document = pymupdf.open()
    for grid in grids:
        _draw_day(document, grid, project, group, drawn_on)
    if document.page_count == 0:
        page = _new_page(document)
        width = WIDTH - 2 * MARGIN
        _write(
            page,
            MARGIN,
            MARGIN + 20,
            Line(_("Schichtplan {project}").format(project=project), "bold"),
            TITLE_SIZE,
            width,
        )
        _write(
            page,
            MARGIN,
            MARGIN + 40,
            Line(_("Der Schichtplan hat noch keine Tage."), muted=True),
            SIZE,
            width,
        )
    data = document.tobytes(garbage=3, deflate=True)
    document.close()
    return data
