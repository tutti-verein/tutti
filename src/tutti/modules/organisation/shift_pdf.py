# SPDX-License-Identifier: AGPL-3.0-or-later
"""Draws days of the shift plan as a PDF in A4 or A3 landscape with PyMuPDF (#541, #606).

The sheet to hang up at the event, in the layout of the old spreadsheet and in the print design
of the group: the letterhead of the core (``print_design.draw_letterhead``: logo at the top right,
group name and "Schichtplan <Projekt>" in the heading font, the title in the primary colour), then
the day, the day it was drawn ("Stand"), first and last of the whole event, and a table with the
times of the shift blocks on the left and a column per area. The head of a column names the area,
its responsible people, first and last, under a bar in the colour of the area (or of the group);
the colour is only a bar and a light tint behind black text, so the sheet reads the same on a
black-and-white printer. A cell lists the people (a "?" behind the name for "vorläufig", their own
time in brackets), placeholders of a group with their places and a "?" for each open place. Phone
numbers never appear, the plan holds none.

Every day should fit on one sheet (#606), so the layout tries, in this order, until it fits:

1. only the areas with shifts or duties on the day (``ShiftPlan.grid`` leaves the others out);
2. columns as wide as their content, all areas side by side; names wrap instead of being cut off,
   and a cell wide enough lists its names in two columns;
3. a smaller head and less space (``COMPACT_HEAD``);
4. a smaller font, down to ``MIN_SIZE`` (6.5 pt);
5. only then more pages, with the note "<Tag> passt nicht auf A4, drucke A3" on the first page of
   the day (on A3: "passt nicht auf eine Seite"), the heads of the columns repeated.

Fonts come from ``labels.render`` (Inter) and the heading font of the group through
``print_design.SheetFonts``; an SVG logo is drawn from its print PNG
(``print_design``), never from the uploaded SVG.

Marks for the working copy (#614, ``PlanMarks``), switched off by default for the sheet to hang up:

- a red striped bar at the left edge of a shift with fewer people than needed, its "?" line in
  white on a dark red highlight with the number missing ("2 fehlen"); counted like the overview of
  the project page (``Figures.open``: placeholders and "vorläufig" fill a place);
- a yellow highlight, like a marker, behind the name of each person not asked for the project yet
  (no request or the status "offen"), exactly as wide as the text of each wrapped line, with a
  thin dark outline and dark text so it reads on a black-and-white print; placeholders and people
  deleted since stay plain. Only with ``organisation.helfer``, the highlight tells nothing of the
  request but "not asked";
- a legend in the bottom margin of every page with marks.

The red bars sit in the padding of the cell, the highlight behind the text and the legend in the
margin, so the marks take no room from the table; the number missing may make a line wider, and a
day that fits one page only without it is drawn without the number (the "?" keeps
its highlight). Without marks the PDF is the same as before.
"""

import math
import re
import uuid
from dataclasses import dataclass, field, replace
from datetime import date
from enum import StrEnum

import pymupdf
from babel.dates import format_date
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.filestore import FileStore
from tutti.i18n import N_, _, babel_locale, format_day, ngettext
from tutti.labels.render import FONT_NAMES, PT_PER_MM, keep_balanced, measuring_font, wrap_all
from tutti.models import Group, PlanningProject
from tutti.modules.organisation.access import HELPERS
from tutti.modules.organisation.helpers import asked_people
from tutti.modules.organisation.shifts import (
    DAY_KIND_LABELS,
    DayGrid,
    Entry,
    RoleEntry,
    ShiftView,
)
from tutti.modules.organisation.timeline_pdf import PAPER_SIZES, Paper
from tutti.print_design import (
    BLACK,
    RGB,
    HeadLayout,
    PrintDesign,
    SheetFonts,
    draw_letterhead,
    load_print_design,
)

MARGIN_MM = 10
# Font size of the table to start with on A4; A3 starts larger by the ratio of the paper sizes
START_SIZE = 10.0
# Smallest font size before a day runs over more pages; below, the sheet is no longer readable
MIN_SIZE = 6.5
# Steps by which the font shrinks while a day does not fit
SIZE_STEP = 0.5
# Line height relative to the font size, and padding of a cell relative to it
LEADING = 1.22
PAD = 0.45
# Narrowest column, in millimetres on A4; a day with more areas than fit runs over more pages
MIN_COLUMN_MM = 16
# Room between the two columns of names in a wide cell, relative to the font size
NAME_GUTTER = 1.2
# A cell lists names in two columns from this many names on
TWO_COLUMNS_FROM = 3
# Letterhead of the plan: a little smaller than on the loan slip, much smaller when the day is full
HEAD = HeadLayout().scaled(0.8)
COMPACT_HEAD = HeadLayout().scaled(0.5)
GREY = (0.38, 0.38, 0.38)
RULE = (0.72, 0.72, 0.72)
SHADE = (0.93, 0.93, 0.93)
WHITE = (1.0, 1.0, 1.0)
# Colours of the areas (``shifts.AREA_COLORS``), the chart colours of the app in print; "akzent"
# and an area without colour take the primary colour of the group
AREA_RGB = {
    "blau": (0x25 / 255, 0x7D / 255, 0xE0 / 255),
    "orange": (0xF4 / 255, 0x72 / 255, 0x30 / 255),
    "gruen": (0x00 / 255, 0xB8 / 255, 0x94 / 255),
}
# Share of the colour in the tint behind the head of a column
TINT = 0.14
# Most pages of one PDF, against a plan of many days with many areas
MAX_PAGES = 120
WEEKDAYS = (N_("Mo"), N_("Di"), N_("Mi"), N_("Do"), N_("Fr"), N_("Sa"), N_("So"))
# Marks of the working copy (#614): red for a shift with places missing, yellow for a person not
# asked yet; red is a striped bar, yellow a highlight behind the name, so they differ in black and
# white
GAP_RGB = (0.84, 0.12, 0.12)
UNASKED_RGB = (0.98, 0.78, 0.05)
# Dark red fill behind the "?" line of a shift marked red, with white text: in grey it is far darker
# than the yellow, and its colour differs from the stripes of the bar so a test can tell them apart
GAP_MARK_RGB = (0.72, 0.08, 0.08)
# Thin dark outline of the yellow highlight, so the light yellow still shows on a grey print
UNASKED_EDGE = (0.45, 0.35, 0.0)
# Red bar in the left padding of a cell (``PAD``), relative to the font size: over the rule at the
# edge (a little into the unused right padding of the cell before)
GAP_BAR = (-0.1, 0.16)
# Yellow highlight behind a name, relative to the font size: room left and right of the text, and
# from the top of the line to below the baseline (the lines are ``LEADING`` apart, so two never
# touch)
UNASKED_PAD = (0.15, 0.12)
UNASKED_BOX = (0.02, 0.2)
# Stripes of the red bar: length of a red piece and of the gap after it
STRIPE = (0.5, 0.3)
# Font size of the legend in the bottom margin on A4, and its baseline below the table area
LEGEND_SIZE = 7.0
LEGEND_DROP_MM = 4.5


class ShiftMarks(StrEnum):
    """What the print of the shift plan marks (#614), the parameter ``marks`` of page and API."""

    NONE = "none"
    GAPS = "gaps"
    UNASKED = "unasked"
    BOTH = "both"

    @classmethod
    def of(cls, value: str | None) -> "ShiftMarks":
        """Reads the choice of a page, anything unknown or empty as no marks.

        :param value: ``none``, ``gaps``, ``unasked`` or ``both``.
        :return: The choice.
        """
        try:
            return cls(value or cls.NONE)
        except ValueError:
            return cls.NONE


@dataclass(frozen=True)
class PlanMarks:
    """The marks of one print (#614).

    :param gaps: Mark shifts with fewer people than needed.
    :param asked: People asked for the project; ``None`` marks nobody yellow (not chosen, or the
        reader lacks ``organisation.helfer``).
    """

    gaps: bool = False
    asked: frozenset[uuid.UUID] | None = None

    @property
    def active(self) -> bool:
        """Tells whether anything is marked, and so the legend printed.

        :return: ``True`` with red or yellow marks.
        """
        return self.gaps or self.asked is not None

    def gap(self, view: ShiftView) -> bool:
        """Tells whether a shift gets the red bar.

        :param view: The shift.
        :return: ``True`` when red is on and the shift has open places.
        """
        return self.gaps and view.figures.open > 0

    def unasked(self, entry: Entry) -> bool:
        """Tells whether an assigned person gets the yellow bar.

        :param entry: The assignment.
        :return: ``True`` for a person of the card index not asked yet; placeholders and people
            deleted since never.
        """
        return (
            self.asked is not None
            and entry.kind == "person"
            and entry.assignment.person_id not in self.asked
        )


NO_MARKS = PlanMarks()


def plan_marks(
    db: Session, ctx: GroupContext, project: PlanningProject, choice: ShiftMarks
) -> PlanMarks:
    """Works out the marks of a print from the choice and the rights of the reader (#614).

    Red is for everybody who may print the plan; yellow rests on the requests of the card index
    and needs ``organisation.helfer``, without it the choice ``unasked`` marks nothing.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :param project: The project.
    :param choice: The marks asked for.
    :return: The marks.
    """
    gaps = choice in (ShiftMarks.GAPS, ShiftMarks.BOTH)
    yellow = choice in (ShiftMarks.UNASKED, ShiftMarks.BOTH) and ctx.can(HELPERS)
    return PlanMarks(gaps, asked_people(db, project) if yellow else None)


def gap_text(missing: int) -> str:
    """Writes how many people a shift misses.

    :param missing: Open places.
    :return: E.g. "2 fehlen".
    """
    return ngettext("{count} fehlt", "{count} fehlen", missing).format(count=missing)


@dataclass(frozen=True)
class Line:
    """One line of text in a cell or head, before wrapping.

    :param text: The text.
    :param weight: ``regular`` or ``bold``.
    :param muted: Grey instead of black, e.g. for open places.
    :param name: A name of a person or placeholder; names may stand in two columns.
    :param gap: Number of the shift in its cell when the shift gets the red bar (#614), from 1;
        0 for none. Every line of the shift carries it, the bar spans them.
    :param unasked: A person not asked yet, with the yellow highlight behind the name (#614).
    :param alert: The "?" line of a shift marked red, white on a red highlight, with the number
        missing.
    """

    text: str
    weight: str = "regular"
    muted: bool = False
    name: bool = False
    gap: int = 0
    unasked: bool = False
    alert: bool = False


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


def overflow_note(grid: DayGrid, paper: Paper) -> str:
    """Writes the note on a day that does not fit on one sheet.

    :param grid: The grid of the day.
    :param paper: The paper printed on.
    :return: E.g. "Samstag passt nicht auf A4, drucke A3".
    """
    weekday = format_date(grid.day.day, "EEEE", locale=babel_locale())
    if paper == Paper.A4:
        return _("{day} passt nicht auf A4, drucke A3").format(day=weekday)
    return _("{day} passt nicht auf eine Seite").format(day=weekday)


def _roles_text(label: str, entries: list[RoleEntry]) -> str:
    """Writes roles of one kind, e.g. "Auf: Mia Muster".

    :param label: Short German name of the kind.
    :param entries: The roles.
    :return: The text, empty without roles.
    """
    if not entries:
        return ""
    return f"{label}: " + ", ".join(each.text for each in entries)


def cell_lines(
    views: list[ShiftView], marks: PlanMarks = NO_MARKS, counts: bool = True
) -> list[Line]:
    """Lists the lines of one cell: per shift its label, people, placeholders and open places.

    :param views: The shifts of the cell.
    :param marks: Red and yellow marks (#614), none by default.
    :param counts: Write the number missing behind the "?" of a shift marked red.
    :return: The lines.
    """
    lines: list[Line] = []
    for number, view in enumerate(views, start=1):
        gap = number if marks.gap(view) else 0
        if view.shift.label or len(views) > 1:
            lines.append(Line(view.shift.label or view.time_text, "bold", gap=gap))
        for entry in view.entries:
            text = entry.name
            if entry.kind == "placeholder":
                text = f"{entry.name} ({entry.assignment.places})"
            if entry.assignment.tentative:
                text += " ?"
            if entry.own_time:
                text += f" ({entry.own_time})"
            lines.append(
                Line(
                    text,
                    muted=entry.kind == "deleted",
                    name=True,
                    gap=gap,
                    unasked=marks.unasked(entry),
                )
            )
        if view.figures.open:
            text = " ".join(["?"] * view.figures.open)
            if gap and counts:
                text += f" {gap_text(view.figures.open)}"
            lines.append(Line(text, "bold", muted=True, gap=gap, alert=bool(gap)))
    return lines


def column_head(grid: DayGrid, area_id: object, name: str) -> list[Line]:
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


def _width(line: Line, size: float) -> float:
    """Measures a line unwrapped.

    :param line: The line.
    :param size: Font size.
    :return: Width in points.
    """
    return measuring_font(line.weight).text_length(line.text, fontsize=size)


def _pieces(text: str) -> list[str]:
    """Splits a text into the pieces a line may break after: words, and double names after "-".

    The "?" of a tentative name stays with the name before it, it never starts a line.

    :param text: The text.
    :return: The pieces; a piece ending in "-" joins the next one without a space.
    """
    pieces: list[str] = []
    for word in text.split():
        if word == "?" and pieces and not pieces[-1].startswith("?"):
            pieces[-1] += " ?"
            continue
        pieces.extend(re.split(r"(?<=-)(?=\w)", word))
    return pieces


def wrap(text: str, weight: str, size: float, width: float) -> list[str]:
    """Breaks a text into lines of a width without shortening anything.

    Lines break at spaces and after the hyphen of a double name ("Schmidt-" / "Musterfrau"); a
    piece still wider than the width is broken letter by letter (``labels.render.wrap_all``).

    :param text: The text.
    :param weight: ``regular`` or ``bold``.
    :param size: Font size in points.
    :param width: Available width in points.
    :return: The lines, every letter of the text in them.
    """
    font = measuring_font(weight)
    lines: list[str] = []
    current = ""
    for piece in _pieces(text):
        joined = (
            f"{current}{piece}" if current.endswith("-") or not current else f"{current} {piece}"
        )
        if font.text_length(joined, fontsize=size) <= width:
            current = joined
            continue
        if current:
            lines.append(current)
        broken = wrap_all(piece, weight, size, width) or [""]
        lines.extend(broken[:-1])
        current = broken[-1]
    if current:
        lines.append(current)
    return lines


def _longest_word(lines: list[Line], size: float) -> float:
    """Measures the widest piece a line cannot break inside, the narrowest a column can be.

    :param lines: The lines.
    :param size: Font size.
    :return: Width in points.
    """
    return max(
        (
            measuring_font(line.weight).text_length(piece, fontsize=size)
            for line in lines
            for piece in _pieces(line.text)
        ),
        default=0.0,
    )


@dataclass(frozen=True)
class Placed:
    """One wrapped line placed in a cell.

    :param text: The text of the line.
    :param line: The line it comes from (weight and colour).
    :param x: Offset from the left edge of the text area of the cell.
    :param row: Line number from the top of the cell.
    """

    text: str
    line: Line
    x: float
    row: int


def place_cell(lines: list[Line], width: float, size: float) -> tuple[list[Placed], int]:
    """Wraps the lines of a cell to its width, names in two columns when they fit side by side.

    A run of at least ``TWO_COLUMNS_FROM`` names that each fit into half the width stands in two
    columns, the first half on the left; everything else wraps over the full width. Nothing is
    shortened.

    :param lines: The lines of the cell.
    :param width: Width of the text area in points.
    :param size: Font size.
    :return: The placed lines and the number of rows the cell needs.
    """
    placed: list[Placed] = []
    row = 0
    half = (width - NAME_GUTTER * size) / 2
    index = 0
    while index < len(lines):
        line = lines[index]
        if line.name:
            run = [line]
            while index + len(run) < len(lines) and lines[index + len(run)].name:
                run.append(lines[index + len(run)])
            if len(run) >= TWO_COLUMNS_FROM and all(_width(each, size) <= half for each in run):
                rows = math.ceil(len(run) / 2)
                for number, each in enumerate(run):
                    column, offset = divmod(number, rows)
                    x = column * (half + NAME_GUTTER * size)
                    placed.append(Placed(each.text, each, x, row + offset))
                row += rows
                index += len(run)
                continue
        for text in wrap(line.text, line.weight, size, width) or [""]:
            placed.append(Placed(text, line, 0.0, row))
            row += 1
        index += 1
    return placed, row


def allocate(naturals: list[float], minimums: list[float], available: float) -> list[float] | None:
    """Shares the width of the table among its columns by their content.

    Columns that fit their content get it; when all fit, the rest of the width is shared in
    proportion. Otherwise the widest columns are cut down to a common width (never below their
    minimum), so narrow columns keep their size and the wide ones wrap.

    :param naturals: Width each column wants for its content unwrapped.
    :param minimums: Narrowest width of each column.
    :param available: Width of the table.
    :return: The widths, ``None`` when even the minimums do not fit.
    """
    if not naturals:
        return []
    if sum(minimums) > available + 0.01:
        return None
    if sum(naturals) <= available:
        total = sum(naturals) or 1.0
        return [each + (available - sum(naturals)) * each / total for each in naturals]
    low, high = 0.0, max(naturals)
    for _step in range(40):
        level = (low + high) / 2
        used = sum(max(m, min(n, level)) for n, m in zip(naturals, minimums, strict=True))
        if used > available:
            high = level
        else:
            low = level
    widths = [max(m, min(n, low)) for n, m in zip(naturals, minimums, strict=True)]
    # The bisection stops a hair short; the widest column takes the rest
    widest = widths.index(max(widths))
    widths[widest] += available - sum(widths)
    return widths


@dataclass
class Table:
    """The table of a day laid out at one font size.

    :param size: Font size.
    :param time_width: Width of the column with the times.
    :param widths: Width of each area column.
    :param heads: Placed lines and rows of the head of each area column.
    :param rows: Per shift block its time and the placed lines and rows of each cell.
    """

    size: float
    time_width: float
    widths: list[float]
    heads: list[tuple[list[Placed], int]]
    rows: list[tuple[str, list[tuple[list[Placed], int]]]] = field(default_factory=list)

    @property
    def line(self) -> float:
        """Line height.

        :return: Points.
        """
        return self.size * LEADING

    @property
    def pad(self) -> float:
        """Padding inside a cell.

        :return: Points.
        """
        return self.size * PAD

    def head_height(self) -> float:
        """Height of the row of column heads, with the coloured bar.

        :return: Points.
        """
        rows = max((each[1] for each in self.heads), default=1)
        return max(rows, 1) * self.line + 2 * self.pad + self.bar

    @property
    def bar(self) -> float:
        """Thickness of the coloured bar above a column head.

        :return: Points.
        """
        return self.size * 0.35

    def row_height(self, cells: list[tuple[list[Placed], int]]) -> float:
        """Height of one shift block.

        :param cells: The cells of the row.
        :return: Points.
        """
        rows = max((each[1] for each in cells), default=1)
        return max(rows, 1) * self.line + 2 * self.pad

    def height(self) -> float:
        """Height of the whole table.

        :return: Points.
        """
        return self.head_height() + sum(self.row_height(cells) for _time, cells in self.rows)


@dataclass(frozen=True)
class Columns:
    """The area columns of a day, in content before layout.

    :param heads: Lines of the head of each column.
    :param cells: Per shift block its time and the lines of each cell.
    """

    heads: list[list[Line]]
    cells: list[tuple[str, list[list[Line]]]]


def columns_of(grid: DayGrid, marks: PlanMarks = NO_MARKS, counts: bool = True) -> Columns:
    """Collects the content of the table of a day.

    :param grid: The grid of the day.
    :param marks: Red and yellow marks (#614), none by default.
    :param counts: Write the number missing behind the "?" of a shift marked red.
    :return: Heads and cells of the areas, shift blocks without any shift left out.
    """
    heads = [column_head(grid, area.id, area.name) for area in grid.areas]
    cells = [
        (slot.text, [cell_lines(cells.get(area.id, []), marks, counts) for area in grid.areas])
        for slot, cells in grid.rows
    ]
    return Columns(heads, [row for row in cells if any(row[1])])


def lay_out(
    columns: Columns, areas: range, size: float, available: float, break_words: bool = False
) -> Table | None:
    """Lays out some area columns of a day at one font size.

    :param columns: Content of the day.
    :param areas: Indexes of the area columns to lay out.
    :param size: Font size.
    :param available: Width of the table, time column included.
    :param break_words: Let a column be narrower than its longest word, which is then broken;
        only for a single area that is wider than the page.
    :return: The table, ``None`` when the columns do not fit the width even at their narrowest.
    """
    pad = size * PAD
    time_width = (
        max(
            (_width(Line(time, "bold"), size) for time, _cells in columns.cells),
            default=_width(Line(_("Zeit"), "bold"), size),
        )
        + 2 * pad
    )
    naturals, minimums = [], []
    for index in areas:
        lines = columns.heads[index] + [
            line for _time, cells in columns.cells for line in cells[index]
        ]
        naturals.append(max((_width(each, size) for each in lines), default=0.0) + 2 * pad)
        narrowest = MIN_COLUMN_MM * PT_PER_MM * size / START_SIZE
        if not break_words:
            narrowest = max(narrowest, _longest_word(lines, size) + 2 * pad)
        minimums.append(narrowest)
    widths = allocate(naturals, minimums, available - time_width)
    if widths is None:
        return None
    heads = [
        place_cell(columns.heads[index], width - 2 * pad, size)
        for index, width in zip(areas, widths, strict=True)
    ]
    table = Table(size, time_width, widths, heads)
    table.rows = [
        (
            time,
            [
                place_cell(cells[index], width - 2 * pad, size)
                for index, width in zip(areas, widths, strict=True)
            ],
        )
        for time, cells in columns.cells
    ]
    return table


@dataclass(frozen=True)
class ShiftSheet:
    """What every page of the PDF shares.

    :param project: Name of the project.
    :param group: Name of the group.
    :param drawn_on: Day of the print ("Stand").
    :param paper: A4 or A3, always landscape.
    :param design: Logo, colour and heading font of the group.
    :param marks: Red and yellow marks (#614); with any, every page of a day has the legend.
    """

    project: str
    group: str
    drawn_on: date
    paper: Paper = Paper.A4
    design: PrintDesign = field(default_factory=PrintDesign)
    marks: PlanMarks = NO_MARKS

    @property
    def scale(self) -> float:
        """Grows sizes from A4 to A3.

        :return: 1 on A4, about 1.41 on A3.
        """
        return PAPER_SIZES[self.paper][0] / PAPER_SIZES[Paper.A4][0]

    @property
    def size(self) -> tuple[float, float]:
        """Width and height of a page.

        :return: Points.
        """
        width, height = PAPER_SIZES[self.paper]
        return width * PT_PER_MM, height * PT_PER_MM

    @property
    def margin(self) -> float:
        """Margin of a page.

        :return: Points.
        """
        return MARGIN_MM * PT_PER_MM * self.scale

    @property
    def title(self) -> str:
        """Title in the letterhead.

        :return: E.g. "Schichtplan Sommerfest".
        """
        return _("Schichtplan {project}").format(project=self.project)


class Drawing:
    """Draws the pages of the PDF one after the other."""

    def __init__(self, sheet: ShiftSheet) -> None:
        """Starts an empty document.

        :param sheet: What every page shares.
        """
        self.sheet = sheet
        self.document = pymupdf.open()
        self.fonts = SheetFonts(sheet.design.heading_font)

    @property
    def full(self) -> bool:
        """Tells whether the document has reached ``MAX_PAGES``.

        :return: ``True`` when no page may be added.
        """
        return self.document.page_count >= MAX_PAGES

    def head_layout(self, compact: bool) -> HeadLayout:
        """Gives the sizes of the letterhead.

        :param compact: The smaller head of a full day.
        :return: The layout, grown for A3.
        """
        return (COMPACT_HEAD if compact else HEAD).scaled(self.sheet.scale)

    def intro_height(self, grid: DayGrid | None, size: float, compact: bool, note: bool) -> float:
        """Measures the head of a page down to the table.

        :param grid: The day, ``None`` for the page of a plan without days.
        :param size: Font size of the table.
        :param compact: The smaller head.
        :param note: Whether the note on a day that does not fit is printed.
        :return: Points from the top margin.
        """
        layout = self.head_layout(compact)
        height = layout.height(self.sheet.design.logo is not None)
        height += size * 1.3 * LEADING
        if grid is not None:
            height += len(self._event_lines(grid, size)) * size * LEADING
        if note:
            height += size * 1.15 * LEADING
        return height + size * 0.6 + size * (LEADING - 1)

    def _event_lines(self, grid: DayGrid, size: float) -> list[str]:
        """Wraps first and last of the whole event to the width of the page.

        :param grid: The grid of the day.
        :param size: Font size.
        :return: The lines, none without first and last.
        """
        width = self.sheet.size[0] - 2 * self.sheet.margin
        return wrap(self._event_roles(grid), "regular", size, width)

    def _event_roles(self, grid: DayGrid) -> str:
        """Writes first and last of the whole event.

        :param grid: The grid of the day.
        :return: E.g. "Erster: Jonas Beispiel (Schlüssel)", empty without.
        """
        return "   ".join(
            text
            for text in (
                _roles_text(_("Erster"), grid.firsts.get(None, [])),
                _roles_text(_("Letzter"), grid.lasts.get(None, [])),
            )
            if text
        )

    def new_page(
        self, grid: DayGrid | None, size: float, compact: bool, note: str = "", part: str = ""
    ) -> tuple[pymupdf.Page, float]:
        """Adds a page with the letterhead and the day.

        :param grid: The day, ``None`` for the page of a plan without days.
        :param size: Font size of the table.
        :param compact: The smaller head.
        :param note: Note on a day that does not fit, empty for none.
        :param part: "Fortsetzung" on a continued page.
        :return: The page and the top of the table.
        """
        width, height = self.sheet.size
        margin = self.sheet.margin
        page = keep_balanced(self.document.new_page(width=width, height=height))
        self.fonts.add_to(page)
        layout = self.head_layout(compact)
        box = pymupdf.Rect(margin, margin, width - margin, height - margin)
        y = draw_letterhead(
            page,
            self.fonts,
            box,
            group_name=self.sheet.group,
            title=self.sheet.title,
            design=self.sheet.design,
            layout=layout,
        )
        if grid is None:
            return page, y
        day_size = size * 1.3
        y += day_size
        stand = _("Stand {date}").format(date=format_day(self.sheet.drawn_on))
        stand_width = measuring_font("regular").text_length(stand, fontsize=size)
        title = day_title(grid) + (f" · {part}" if part else "")
        self.fonts.display(
            page, (margin, y), title, day_size, box.width - stand_width - size * 2, BLACK
        )
        write(page, (width - margin - stand_width, y), stand, "regular", size, GREY)
        y += (LEADING - 1) * day_size
        for text in self._event_lines(grid, size):
            y += size * LEADING
            write(page, (margin, y), text, "regular", size, BLACK)
        if note:
            y += size * 1.15 * LEADING
            write(page, (margin, y), note, "bold", size * 1.15, self.sheet.design.color)
        if self.sheet.marks.active:
            self.legend(page)
        return page, y + size * 0.6 + size * (LEADING - 1)

    def legend(self, page: pymupdf.Page) -> None:
        """Explains the marks in the bottom margin, so they take no room from the table (#614).

        :param page: The page.
        """
        sheet = self.sheet
        size = LEGEND_SIZE * sheet.scale
        x = sheet.margin
        baseline = sheet.size[1] - sheet.margin + LEGEND_DROP_MM * PT_PER_MM * sheet.scale
        items = []
        if sheet.marks.gaps:
            items.append((True, _("Schicht mit fehlenden Plätzen")))
        if sheet.marks.asked is not None:
            items.append((False, _("noch nicht gefragt")))
        for gap, text in items:
            top, bottom = baseline - size * 0.95, baseline + size * 0.2
            width = measuring_font("regular").text_length(text, fontsize=size)
            if gap:
                draw_gap_bar(page, x, x + size * 0.35, top, bottom, size)
                x += size * 0.8
            # The legend shows the highlight itself: the words stand on it
            box = (
                x - UNASKED_PAD[0] * size,
                baseline - size * (1 - UNASKED_BOX[0]),
                x + width + UNASKED_PAD[1] * size,
                baseline + size * UNASKED_BOX[1],
            )
            if gap:
                draw_highlight(page, box, GAP_MARK_RGB)
            else:
                draw_highlight(page, box, UNASKED_RGB, UNASKED_EDGE)
            write(page, (x, baseline), text, "regular", size, WHITE if gap else BLACK)
            x += width + size * 2.5


def write(
    page: pymupdf.Page, point: tuple[float, float], text: str, weight: str, size: float, color: RGB
) -> None:
    """Writes one line of Inter, never shortened (the caller wrapped it).

    :param page: The page.
    :param point: Left edge and baseline.
    :param text: The text.
    :param weight: ``regular`` or ``bold``.
    :param size: Font size.
    :param color: RGB from 0 to 1.
    """
    if text:
        page.insert_text(point, text, fontname=FONT_NAMES[weight], fontsize=size, color=color)


def area_color(area_key: str | None, design: PrintDesign) -> RGB:
    """Picks the colour of the bar above an area column.

    :param area_key: Key of ``shifts.AREA_COLORS`` or ``None``.
    :param design: The design of the group, whose primary colour the others take.
    :return: RGB; a dark grey instead of a black or missing primary colour.
    """
    if area_key in AREA_RGB:
        return AREA_RGB[area_key]
    return design.color if design.color != BLACK else (0.3, 0.3, 0.3)


def tint(color: RGB) -> RGB:
    """Lightens a colour to a tint behind black text.

    :param color: RGB from 0 to 1.
    :return: The tint.
    """
    return tuple(1 - TINT * (1 - part) for part in color)  # type: ignore[return-value]


def draw_gap_bar(
    page: pymupdf.Page, left: float, right: float, top: float, bottom: float, size: float
) -> None:
    """Draws the red bar of a shift with places missing, striped so it reads in black and white.

    :param page: The page.
    :param left: Left edge of the bar.
    :param right: Right edge of the bar.
    :param top: Top of the bar.
    :param bottom: Bottom of the bar.
    :param size: Font size, for the length of the stripes.
    """
    piece, space = (each * size for each in STRIPE)
    y = top
    while y < bottom - 0.01:
        end = min(y + piece, bottom)
        page.draw_rect(pymupdf.Rect(left, y, right, end), color=None, fill=GAP_RGB)
        y = end + space


def draw_highlight(
    page: pymupdf.Page,
    box: tuple[float, float, float, float],
    fill: RGB,
    edge: RGB | None = None,
) -> None:
    """Draws the highlight of a mark: a filled rectangle, with a thin outline if given.

    :param page: The page.
    :param box: Left, top, right and bottom.
    :param fill: Fill colour.
    :param edge: Colour of the outline, ``None`` for none.
    """
    page.draw_rect(pymupdf.Rect(*box), color=edge, fill=fill, width=0.3)


def draw_line_highlight(
    page: pymupdf.Page, x: float, top: float, placed: Placed, table: Table
) -> None:
    """Draws the highlight behind one wrapped line, as wide as its text (#614).

    Yellow with a dark outline for a person not asked yet, dark red for the "?" line of a shift
    with places missing.

    :param page: The page.
    :param x: Left edge of the text.
    :param top: Top of the line.
    :param placed: The placed line.
    :param table: The table, for size.
    """
    size = table.size
    width = measuring_font(placed.line.weight).text_length(placed.text, fontsize=size)
    box = (
        x - UNASKED_PAD[0] * size,
        top + UNASKED_BOX[0] * size,
        x + width + UNASKED_PAD[1] * size,
        top + size * (1 + UNASKED_BOX[1]),
    )
    if placed.line.alert:
        draw_highlight(page, box, GAP_MARK_RGB)
    else:
        draw_highlight(page, box, UNASKED_RGB, UNASKED_EDGE)


def _line_color(line: Line) -> RGB:
    """Picks the colour of a line of a cell.

    :param line: The line.
    :return: White for the "?" line of a shift marked red (on its highlight), grey for muted
        lines, else black.
    """
    if line.alert:
        return WHITE
    return GREY if line.muted else BLACK


def _draw_marks(page: pymupdf.Page, x: float, y: float, cell: list[Placed], table: Table) -> None:
    """Draws the red bars of a cell in its left padding (#614); highlights are drawn with the text.

    :param page: The page.
    :param x: Left edge of the text area.
    :param y: Top of the text area.
    :param cell: The placed lines.
    :param table: The table, for size and line height.
    """
    size, line = table.size, table.line
    spans: dict[int, tuple[int, int]] = {}
    for each in cell:
        if each.line.gap:
            low, high = spans.get(each.line.gap, (each.row, each.row))
            spans[each.line.gap] = (min(low, each.row), max(high, each.row))
    for low, high in spans.values():
        left = x - table.pad + GAP_BAR[0] * size
        draw_gap_bar(
            page,
            left,
            left + (GAP_BAR[1] - GAP_BAR[0]) * size,
            y + low * line + size * 0.1,
            y + (high + 1) * line + size * 0.05,
            size,
        )


def _draw_cell(page: pymupdf.Page, x: float, y: float, cell: list[Placed], table: Table) -> None:
    """Writes the placed lines of a cell, a yellow highlight first behind each name not asked yet.

    :param page: The page.
    :param x: Left edge of the text area.
    :param y: Top of the text area.
    :param cell: The placed lines.
    :param table: The table, for size and line height.
    """
    for each in cell:
        if each.line.unasked or each.line.alert:
            draw_line_highlight(page, x + each.x, y + each.row * table.line, each, table)
    for each in cell:
        write(
            page,
            (x + each.x, y + table.size + each.row * table.line),
            each.text,
            each.line.weight,
            table.size,
            _line_color(each.line),
        )


def _draw_heads(
    page: pymupdf.Page, top: float, left: float, table: Table, colors: list[RGB]
) -> float:
    """Draws the row of column heads: a tinted cell under a bar in the colour of each area.

    :param page: The page.
    :param top: Top of the table.
    :param left: Left edge of the table.
    :param table: The table.
    :param colors: Colour of each area column.
    :return: Top of the first shift block.
    """
    height = table.head_height()
    page.draw_rect(
        pymupdf.Rect(left, top, left + table.time_width, top + height), color=None, fill=SHADE
    )
    write(
        page,
        (left + table.pad, top + table.bar + table.pad + table.size),
        _("Zeit"),
        "bold",
        table.size,
        BLACK,
    )
    x = left + table.time_width
    for (cell, _rows), width, color in zip(table.heads, table.widths, colors, strict=True):
        page.draw_rect(pymupdf.Rect(x, top, x + width, top + height), color=None, fill=tint(color))
        page.draw_rect(pymupdf.Rect(x, top, x + width, top + table.bar), color=None, fill=color)
        _draw_cell(page, x + table.pad, top + table.bar + table.pad, cell, table)
        page.draw_line((x, top), (x, top + height), color=WHITE, width=1.0)
        x += width
    return top + height


def _draw_row(
    page: pymupdf.Page,
    y: float,
    left: float,
    table: Table,
    row: tuple[str, list[tuple[list[Placed], int]]],
) -> float:
    """Draws one shift block with its rule and the lines between the columns.

    :param page: The page.
    :param y: Top of the row.
    :param left: Left edge of the table.
    :param table: The table.
    :param row: Time and cells.
    :return: Top of the next row.
    """
    time, cells = row
    height = table.row_height(cells)
    write(page, (left + table.pad, y + table.pad + table.size), time, "bold", table.size, BLACK)
    x = left + table.time_width
    for (cell, _rows), width in zip(cells, table.widths, strict=True):
        _draw_cell(page, x + table.pad, y + table.pad, cell, table)
        page.draw_line((x, y), (x, y + height), color=RULE, width=0.5)
        x += width
    page.draw_line((left, y + height), (x, y + height), color=RULE, width=0.5)
    # The bars of the marks (#614) last, over the rule at the edge of a cell
    x = left + table.time_width
    for (cell, _rows), width in zip(cells, table.widths, strict=True):
        if any(each.line.gap or each.line.unasked for each in cell):
            _draw_marks(page, x + table.pad, y + table.pad, cell, table)
        x += width
    return y + height


def _fitting_table(drawing: Drawing, grid: DayGrid, columns: Columns) -> tuple[Table, bool] | None:
    """Finds the largest layout of a day that fits one page, in the order of the module docblock.

    :param drawing: The document.
    :param grid: The grid of the day.
    :param columns: Content of the day.
    :return: The table and whether the head is the compact one, ``None`` when nothing fits.
    """
    width, height = drawing.sheet.size
    margin = drawing.sheet.margin
    start = START_SIZE * drawing.sheet.scale
    sizes = [start]
    while sizes[-1] - SIZE_STEP >= MIN_SIZE - 1e-9:
        sizes.append(round(sizes[-1] - SIZE_STEP, 2))
    if sizes[-1] > MIN_SIZE:
        sizes.append(MIN_SIZE)
    attempts = [(start, False)] + [(size, True) for size in sizes]
    areas = range(len(grid.areas))
    for size, compact in attempts:
        table = lay_out(columns, areas, size, width - 2 * margin)
        if table is None:
            continue
        top = margin + drawing.intro_height(grid, size, compact, note=False)
        if top + table.height() <= height - margin:
            return table, compact
    return None


def _chunks(columns: Columns, count: int, size: float, available: float) -> list[range]:
    """Splits the area columns into groups that fit the width side by side.

    :param columns: Content of the day.
    :param count: Number of areas.
    :param size: Font size.
    :param available: Width of the table.
    :return: Ranges of area indexes, at least one area each.
    """
    chunks: list[range] = []
    start = 0
    while start < count:
        end = start + 1
        while end < count and lay_out(columns, range(start, end + 1), size, available):
            end += 1
        chunks.append(range(start, end))
        start = end
    return chunks or [range(0)]


def _split_row(
    row: tuple[str, list[tuple[list[Placed], int]]], lines: int
) -> tuple[
    tuple[str, list[tuple[list[Placed], int]]], tuple[str, list[tuple[list[Placed], int]]] | None
]:
    """Cuts a shift block after a number of lines, for a block longer than the rest of a page.

    :param row: Time and placed cells of the block.
    :param lines: Lines that fit; at least 1.
    :return: The part that fits and the rest with its lines moved up (the time repeated),
        ``None`` as rest when everything fits.
    """
    time, cells = row
    if max((rows for _cell, rows in cells), default=0) <= lines:
        return row, None
    head = [([each for each in cell if each.row < lines], min(rows, lines)) for cell, rows in cells]
    rest = [
        (
            [replace(each, row=each.row - lines) for each in cell if each.row >= lines],
            max(rows - lines, 0),
        )
        for cell, rows in cells
    ]
    return (time, head), (time, rest)


def _draw_day(drawing: Drawing, grid: DayGrid) -> None:
    """Draws one day: on one page when it fits in any layout, else over as many as it needs.

    :param drawing: The document.
    :param grid: The grid of the day.
    """
    sheet = drawing.sheet
    columns = columns_of(grid, sheet.marks)
    colors = [area_color(area.color, sheet.design) for area in grid.areas]
    margin = sheet.margin
    width, height = sheet.size
    if not columns.cells:
        if drawing.full:
            return
        page, y = drawing.new_page(grid, START_SIZE * sheet.scale, False)
        write(
            page,
            (margin, y + 14 * sheet.scale),
            _("Keine Schichten an diesem Tag."),
            "regular",
            START_SIZE * sheet.scale,
            GREY,
        )
        return
    found = _fitting_table(drawing, grid, columns)
    if found is None and sheet.marks.gaps:
        # The number missing must not push a day onto a second page; the bars take no room
        plain = columns_of(grid, sheet.marks, counts=False)
        found = _fitting_table(drawing, grid, plain)
        if found is not None:
            columns = plain
    if found is not None:
        if drawing.full:
            return
        table, compact = found
        page, y = drawing.new_page(grid, table.size, compact)
        y = _draw_heads(page, y, margin, table, colors)
        for row in table.rows:
            y = _draw_row(page, y, margin, table, row)
        return
    note = overflow_note(grid, sheet.paper)
    for number, chunk in enumerate(_chunks(columns, len(grid.areas), MIN_SIZE, width - 2 * margin)):
        table = lay_out(columns, chunk, MIN_SIZE, width - 2 * margin) or lay_out(
            columns, chunk, MIN_SIZE, width - 2 * margin, break_words=True
        )
        if table is None:
            continue
        chunk_colors = [colors[index] for index in chunk]
        rows = [row for row in table.rows if any(cell[1] for cell in row[1])]
        if drawing.full:
            return
        page, y = drawing.new_page(
            grid, MIN_SIZE, True, note if number == 0 else "", _("Fortsetzung") if number else ""
        )
        y = _draw_heads(page, y, margin, table, chunk_colors)
        fresh = True
        pending = list(rows)
        while pending:
            row = pending.pop(0)
            if y + table.row_height(row[1]) > height - margin:
                lines = int((height - margin - y - 2 * table.pad) // table.line)
                if lines < 1 and fresh:
                    lines = 1
                if lines >= 1:
                    # A block longer than the rest of the page goes on over the next one
                    head, rest = _split_row(row, lines)
                    y = _draw_row(page, y, margin, table, head)
                    if rest is None:
                        continue
                    pending.insert(0, rest)
                if drawing.full:
                    return
                page, y = drawing.new_page(grid, MIN_SIZE, True, part=_("Fortsetzung"))
                y = _draw_heads(page, y, margin, table, chunk_colors)
                fresh = True
                continue
            y = _draw_row(page, y, margin, table, row)
            fresh = False


def render_shift_plan(
    grids: list[DayGrid],
    project: str,
    group: str,
    drawn_on: date,
    *,
    paper: Paper = Paper.A4,
    design: PrintDesign | None = None,
    marks: PlanMarks = NO_MARKS,
) -> bytes:
    """Draws days of a shift plan as a PDF, a page per day when the day fits on one.

    :param grids: The grids of the days to print.
    :param project: Name of the project.
    :param group: Name of the group.
    :param drawn_on: Day of the print ("Stand").
    :param paper: A4 (default) or A3, landscape.
    :param design: Logo, primary colour and heading font of the group; ``None`` for none.
    :param marks: Red and yellow marks of the working copy (#614), none by default.
    :return: The PDF file; without days one page with a note.
    """
    sheet = ShiftSheet(project, group, drawn_on, paper, design or PrintDesign(), marks)
    drawing = Drawing(sheet)
    for grid in grids:
        _draw_day(drawing, grid)
    if drawing.document.page_count == 0:
        page, y = drawing.new_page(None, START_SIZE * sheet.scale, False)
        write(
            page,
            (sheet.margin, y + 4 * sheet.scale),
            _("Der Schichtplan hat noch keine Tage."),
            "regular",
            START_SIZE * sheet.scale,
            GREY,
        )
    data = drawing.document.tobytes(garbage=3, deflate=True)
    drawing.document.close()
    return data


def shift_plan_document(
    store: FileStore,
    group: Group,
    project: str,
    grids: list[DayGrid],
    paper: Paper,
    marks: PlanMarks = NO_MARKS,
) -> bytes:
    """Draws the PDF of some days in the print design of the group, for the page and the API.

    :param store: Storage of the instance, for logo and heading font.
    :param group: The group.
    :param project: Name of the project.
    :param grids: The grids of the days to print.
    :param paper: A4 or A3, landscape.
    :param marks: Red and yellow marks (#614, ``plan_marks``), none by default.
    :return: The PDF file.
    """
    return render_shift_plan(
        grids,
        project,
        group.name,
        today(),
        paper=paper,
        design=load_print_design(store, group),
        marks=marks,
    )


def pdf_file_name(project: str, grids: list[DayGrid]) -> str:
    """Names the PDF for the download, with the day when it holds one day.

    :param project: Name of the project.
    :param grids: The printed days.
    :return: E.g. "Schichtplan Sommerfest 2027-07-03.pdf".
    """
    suffix = f" {grids[0].day.day.isoformat()}" if len(grids) == 1 else ""
    return _("Schichtplan {project}").format(project=project) + f"{suffix}.pdf"
