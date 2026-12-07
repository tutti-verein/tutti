# SPDX-License-Identifier: AGPL-3.0-or-later
"""Draws the schedule of a project as a PDF in landscape, A4 or A3, with PyMuPDF (#446).

The print version of the Gantt chart for meetings of the board or the festival committee
(decision of 05.12.2026: A4 landscape by default, A3 landscape to choose; long projects run over
several pages). Each page carries the project name, the day it was drawn ("Stand"), the unit of
the axis, a legend and its page number. The names of the rows stand in a column on the left of
every page. A project too long for one page is cut into slices of whole days, weeks or months;
too many rows run on over further pages, each slice with all its rows before the next slice.
A short project is stretched to the width of the page.

The look follows the chart on the page (``gantt.py``) in print colours: done solid, in progress
hatched, open hollow, overdue hatched in red with a thick edge, dropped a dashed line, milestones
as diamonds, packages as a track with their progress filled in, today as a dashed line and the
event days as a band. Arrows of dependencies are drawn when both ends lie on the page; a violated
one is red. Fonts and shortening come from ``labels.render`` (Inter from ``static/vendor/fonts``).
"""

import math
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum

import pymupdf

from tutti.i18n import _, _l, format_day
from tutti.labels.render import FONT_NAMES, PT_PER_MM, fit_text, font_buffer, measuring_font
from tutti.modules.organisation.gantt import Axis, axis_for, axis_ticks
from tutti.modules.organisation.timeline import (
    SCALE_LABELS,
    RowKind,
    RowState,
    Timeline,
    TimelineRow,
    TimelineScale,
    bounded,
    next_day,
)


class Paper(StrEnum):
    """Paper size of the print, always landscape."""

    A4 = "a4"
    A3 = "a3"


PAPER_LABELS = {Paper.A4: _l("A4 quer"), Paper.A3: _l("A3 quer")}
# Width and height in millimetres, landscape
PAPER_SIZES = {Paper.A4: (297, 210), Paper.A3: (420, 297)}
# Width of the column with the names; A3 has room for longer ones
LABEL_WIDTH = {Paper.A4: 62, Paper.A3: 85}
MARGIN = 12 * PT_PER_MM
HEADER = 17 * PT_PER_MM
FOOTER = 13 * PT_PER_MM
HEAD = 9 * PT_PER_MM
ROW = 6 * PT_PER_MM
INDENT = 4 * PT_PER_MM
# Distance between the two lines of the legend
LEGEND_LINE = 5 * PT_PER_MM
# Millimetres per day for each unit; a short project is stretched up to ``MAX_STRETCH`` times
DAY_MM = {TimelineScale.DAY: 6.0, TimelineScale.WEEK: 1.9, TimelineScale.MONTH: 0.62}
MAX_STRETCH = 3.0
# Pages at most, so an absurdly long plan cannot keep the server busy
MAX_PAGES = 60
SIZES = {"title": 15.0, "meta": 8.5, "label": 7.5, "tick": 6.5, "legend": 7.0}

BLACK = (0, 0, 0)
GREY = (0.4, 0.4, 0.4)
GRID = (0.85, 0.85, 0.85)
STRIPE = (0.965, 0.965, 0.965)
WEEKEND = (0.94, 0.94, 0.94)
BLUE = (0.145, 0.49, 0.878)
RED = (0.863, 0.235, 0.239)
ORANGE = (0.957, 0.447, 0.188)
TRACK = (0.88, 0.88, 0.88)
WHITE = (1, 1, 1)


@dataclass(frozen=True)
class TimelinePrint:
    """What the PDF of a schedule shows.

    :param timeline: The schedule.
    :param project_name: Name of the project, the title of every page.
    :param group_name: Name of the group.
    :param drawn_on: Day the PDF is drawn ("Stand").
    :param scale: Unit of the axis.
    :param paper: Paper size.
    """

    timeline: Timeline
    project_name: str
    group_name: str
    drawn_on: date
    scale: TimelineScale
    paper: Paper = Paper.A4


@dataclass(frozen=True)
class Frame:
    """Where the parts of a page lie, in points.

    :param width: Width of the page.
    :param height: Height of the page.
    :param label_width: Width of the name column.
    :param chart_left: Left edge of the time axis.
    :param chart_width: Width of the time axis.
    :param top: Top edge of the axis head.
    :param rows: Rows that fit on a page.
    """

    width: float
    height: float
    label_width: float
    chart_left: float
    chart_width: float
    top: float
    rows: int


def frame_of(paper: Paper) -> Frame:
    """Lays out a page of the given size.

    :param paper: Paper size.
    :return: The frame.
    """
    width, height = (side * PT_PER_MM for side in PAPER_SIZES[paper])
    label_width = LABEL_WIDTH[paper] * PT_PER_MM
    top = MARGIN + HEADER
    rows = int((height - top - HEAD - FOOTER - MARGIN) // ROW)
    return Frame(
        width=width,
        height=height,
        label_width=label_width,
        chart_left=MARGIN + label_width,
        chart_width=width - 2 * MARGIN - label_width,
        top=top,
        rows=rows,
    )


def unit_starts(start: date, end: date, scale: TimelineScale) -> list[date]:
    """Lists where the units of the axis begin.

    :param start: First day of the axis, aligned to a unit.
    :param end: Last day, inclusive.
    :param scale: Unit.
    :return: First day of every day, week or month, and the day after the last one.
    """
    starts = []
    day = start
    while day <= end:
        starts.append(day)
        if scale == TimelineScale.DAY:
            day += timedelta(days=1)
        elif scale == TimelineScale.WEEK:
            day += timedelta(days=7)
        else:
            day = date(day.year + day.month // 12, day.month % 12 + 1, 1)
    starts.append(end + timedelta(days=1))
    return starts


def slices_of(
    start: date, end: date, scale: TimelineScale, chart_width: float
) -> tuple[list[tuple[date, date]], float]:
    """Cuts the axis into pieces that fit the width of a page.

    :param start: First day of the axis.
    :param end: Last day, inclusive.
    :param scale: Unit; a piece holds whole units.
    :param chart_width: Width of the time axis on a page, in points.
    :return: First and last day of every piece, and the points per day.
    """
    per_day = DAY_MM[scale] * PT_PER_MM
    total = ((end - start).days + 1) * per_day
    if total <= chart_width:
        return [(start, end)], per_day * min(chart_width / total, MAX_STRETCH)
    starts = unit_starts(start, end, scale)
    pieces = []
    first = starts[0]
    for current, following in zip(starts, starts[1:], strict=False):
        if (following - first).days * per_day > chart_width and current > first:
            pieces.append((first, current - timedelta(days=1)))
            first = current
    pieces.append((first, end))
    return pieces, per_day


def _hatch(
    page: pymupdf.Page, rect: pymupdf.Rect, color: tuple[float, ...], rising: bool = True
) -> None:
    """Fills a rectangle with diagonal lines.

    :param page: The page.
    :param rect: The rectangle.
    :param color: Colour of the lines.
    :param rising: Lines from bottom left to top right, else the other way.
    """
    step = 2.6
    height = rect.height
    position = rect.x0 - height
    while position < rect.x1:
        x0, x1 = position, position + height
        y0, y1 = (rect.y1, rect.y0) if rising else (rect.y0, rect.y1)
        if x0 < rect.x0:
            y0 += (rect.x0 - x0) * (-1 if rising else 1)
            x0 = rect.x0
        if x1 > rect.x1:
            y1 += (x1 - rect.x1) * (1 if rising else -1)
            x1 = rect.x1
        if x1 > x0:
            page.draw_line((x0, y0), (x1, y1), color=color, width=0.7)
        position += step


def draw_bar(page: pymupdf.Page, state: RowState, rect: pymupdf.Rect) -> None:
    """Draws the bar of a task in the look of its state.

    :param page: The page.
    :param state: State of the task.
    :param rect: Where the bar lies.
    """
    if state == RowState.DROPPED:
        mid = (rect.y0 + rect.y1) / 2
        page.draw_line((rect.x0, mid), (rect.x1, mid), color=GREY, width=1, dashes="[2 1.5] 0")
        return
    if state == RowState.DONE:
        page.draw_rect(rect, color=BLUE, fill=BLUE, width=0.6)
        return
    page.draw_rect(rect, color=None, fill=WHITE)
    if state == RowState.IN_PROGRESS:
        _hatch(page, rect, BLUE)
    elif state == RowState.OVERDUE:
        _hatch(page, rect, RED, rising=False)
    edge = RED if state == RowState.OVERDUE else BLUE
    page.draw_rect(rect, color=edge, width=1.4 if state == RowState.OVERDUE else 0.8)


def _diamond_points(cx: float, cy: float, size: float) -> list[pymupdf.Point]:
    """Gives the corners of a diamond.

    :param cx: Middle, x.
    :param cy: Middle, y.
    :param size: Distance from the middle to a tip.
    :return: Four points.
    """
    return [
        pymupdf.Point(cx, cy - size),
        pymupdf.Point(cx + size, cy),
        pymupdf.Point(cx, cy + size),
        pymupdf.Point(cx - size, cy),
    ]


def draw_milestone(
    page: pymupdf.Page, state: RowState, cx: float, cy: float, size: float = 2.6 * PT_PER_MM
) -> None:
    """Draws a milestone as a diamond.

    :param page: The page.
    :param state: Reached, open or overdue.
    :param cx: Middle, x.
    :param cy: Middle, y.
    :param size: Distance from the middle to a tip.
    """
    points = _diamond_points(cx, cy, size)
    if state == RowState.REACHED:
        page.draw_polyline(points, color=BLUE, fill=BLUE, width=0.8, closePath=True)
    elif state == RowState.OVERDUE:
        page.draw_polyline(points, color=RED, fill=RED, width=1.2, closePath=True)
    else:
        page.draw_polyline(points, color=BLUE, fill=WHITE, width=1, closePath=True)


def draw_track(page: pymupdf.Page, rect: pymupdf.Rect, row: TimelineRow, share: float) -> None:
    """Draws a work package as a track with its progress.

    :param page: The page.
    :param rect: The part of the track on this page.
    :param row: The package row.
    :param share: The share of the track (0 to 1) on this page that is done.
    """
    page.draw_rect(rect, color=None, fill=TRACK)
    if share > 0:
        done = pymupdf.Rect(rect.x0, rect.y0, rect.x0 + rect.width * share, rect.y1)
        page.draw_rect(done, color=None, fill=BLUE)
    edge = RED if row.state == RowState.OVERDUE else GREY
    page.draw_rect(rect, color=edge, width=1.2 if row.state == RowState.OVERDUE else 0.5)


def _write(
    page: pymupdf.Page,
    x: float,
    y: float,
    text: str,
    size: float,
    weight: str = "regular",
    color: tuple[float, ...] = BLACK,
) -> None:
    """Writes one line of text.

    :param page: The page.
    :param x: Left edge.
    :param y: Baseline.
    :param text: The text, already fitted.
    :param size: Font size.
    :param weight: ``regular`` or ``bold``.
    :param color: Colour.
    """
    if text:
        page.insert_text((x, y), text, fontname=FONT_NAMES[weight], fontsize=size, color=color)


class PageDrawer:
    """Draws one page: a slice of the axis with a chunk of the rows."""

    def __init__(
        self,
        page: pymupdf.Page,
        sheet: TimelinePrint,
        frame: Frame,
        piece: tuple[date, date],
        per_day: float,
    ) -> None:
        """Keeps what every part of the page needs.

        :param page: The page.
        :param sheet: What the PDF shows.
        :param frame: Layout of the page.
        :param piece: First and last day of the slice.
        :param per_day: Points per day.
        """
        self.page = page
        self.sheet = sheet
        self.frame = frame
        self.start, self.end = piece
        self.per_day = per_day

    def x(self, day: date) -> float:
        """Gives the left edge of a day on this page.

        :param day: The day.
        :return: Points from the left; may lie outside the slice.
        """
        return self.frame.chart_left + (bounded(day) - self.start).days * self.per_day

    @property
    def right(self) -> float:
        """Right edge of the slice.

        :return: Points from the left.
        """
        return self.x(self.end + timedelta(days=1))

    def row_top(self, position: int) -> float:
        """Gives the top edge of a row on this page.

        :param position: Position on the page, from 0.
        :return: Points from the top.
        """
        return self.frame.top + HEAD + position * ROW

    def axis(self, rows: int) -> None:
        """Draws stripes, weekends, grid, the labels of the axis, today and the event days.

        :param rows: Number of rows on the page.
        """
        frame = self.frame
        bottom = self.row_top(rows)
        for position in range(1, rows, 2):
            top = self.row_top(position)
            self.page.draw_rect(
                pymupdf.Rect(MARGIN, top, self.right, top + ROW), color=None, fill=STRIPE
            )
        scale = self.sheet.scale
        if scale == TimelineScale.DAY:
            day = self.start
            while day <= self.end:
                if day.weekday() >= 5:
                    self.page.draw_rect(
                        pymupdf.Rect(
                            self.x(day), frame.top + HEAD, self.x(day) + self.per_day, bottom
                        ),
                        color=None,
                        fill=WEEKEND,
                    )
                day += timedelta(days=1)
        event = self.sheet.timeline.event_starts_on
        if event is not None:
            last = self.sheet.timeline.event_ends_on or event
            x0, x1 = (
                max(self.x(event), frame.chart_left),
                min(self.x(next_day(last)), self.right),
            )
            if x1 > x0:
                self.page.draw_rect(
                    pymupdf.Rect(x0, frame.top + HEAD, x1, bottom),
                    color=None,
                    fill=ORANGE,
                    fill_opacity=0.18,
                )
            if self.start <= event <= self.end:
                self.page.draw_line(
                    (self.x(event), frame.top + HEAD / 2),
                    (self.x(event), bottom),
                    color=ORANGE,
                    width=1.2,
                )
        upper, lower = axis_ticks(Axis(self.start, self.end, scale, self.per_day))
        for day, label in lower:
            x = self.x(day)
            self.page.draw_line((x, frame.top + HEAD / 2), (x, bottom), color=GRID, width=0.4)
            room = self.per_day if scale == TimelineScale.DAY else max(self.right - x - 2, 0)
            text = fit_text(label, "regular", SIZES["tick"], room)
            if scale == TimelineScale.DAY:
                text_x = x + (self.per_day - _text_width(text, SIZES["tick"])) / 2
            else:
                text_x = x + 1.5
            _write(self.page, text_x, frame.top + HEAD - 2.5, text, SIZES["tick"], color=GREY)
        for day, label in upper:
            x = self.x(day)
            self.page.draw_line((x, frame.top), (x, bottom), color=GREY, width=0.5)
            _write(
                self.page,
                x + 1.5,
                frame.top + HEAD / 2 - 2,
                fit_text(label, "bold", SIZES["tick"], max(self.right - x - 2, 0)),
                SIZES["tick"],
                "bold",
                GREY,
            )
        self.page.draw_line(
            (MARGIN, frame.top + HEAD), (self.right, frame.top + HEAD), color=GREY, width=0.6
        )
        self.page.draw_line(
            (frame.chart_left, frame.top), (frame.chart_left, bottom), color=GREY, width=0.6
        )
        today = self.sheet.timeline.day
        if self.start <= today <= self.end:
            x = self.x(today) + self.per_day / 2
            self.page.draw_line(
                (x, frame.top + HEAD / 2), (x, bottom), color=RED, width=0.9, dashes="[3 2] 0"
            )
            _write(
                self.page, x + 1.5, frame.top + HEAD / 2 - 2, _("Heute"), SIZES["tick"], "bold", RED
            )

    def row(self, row: TimelineRow, position: int, first_slice: bool) -> tuple[float, float] | None:
        """Draws the name and the bar of a row.

        :param row: The row.
        :param position: Position on the page.
        :param first_slice: The page shows the start of the axis, where "ohne Termin" stands.
        :return: Where arrows leave and reach the row (x of start and end), ``None`` when its bar
            is not on this page.
        """
        top = self.row_top(position)
        mid = top + ROW / 2
        indent = INDENT * row.level
        weight = "bold" if row.kind in (RowKind.PACKAGE, RowKind.PROJECT) else "regular"
        name = fit_text(row.name, weight, SIZES["label"], self.frame.label_width - indent - 4)
        color = GREY if row.state == RowState.DROPPED else BLACK
        _write(self.page, MARGIN + 2 + indent, mid + 2.5, name, SIZES["label"], weight, color)
        if not row.dated:
            if first_slice:
                _write(
                    self.page,
                    self.frame.chart_left + 3,
                    mid + 2.5,
                    _("ohne Termin"),
                    SIZES["tick"],
                    color=GREY,
                )
            return None
        first, last = row.starts_on, row.ends_on
        if last < self.start or first > self.end:  # type: ignore[operator]
            return None
        x0 = max(self.x(first), self.frame.chart_left)  # type: ignore[arg-type]
        x1 = min(self.x(next_day(last)), self.right)  # type: ignore[operator]
        if row.kind == RowKind.MILESTONE:
            cx = self.x(first) + self.per_day / 2  # type: ignore[arg-type]
            draw_milestone(self.page, row.state, cx, mid)
            size = 2.6 * PT_PER_MM
            return cx - size, cx + size
        if row.kind in (RowKind.PACKAGE, RowKind.PROJECT):
            rect = pymupdf.Rect(x0, mid - 1.6 * PT_PER_MM, max(x1, x0 + 1), mid + 1.6 * PT_PER_MM)
            full_start = self.x(first)  # type: ignore[arg-type]
            full_end = self.x(next_day(last))  # type: ignore[operator]
            done_until = full_start + (full_end - full_start) * (
                row.progress.done / row.progress.total if row.progress and row.progress.total else 0
            )
            share = min(max((done_until - x0) / rect.width, 0), 1) if rect.width else 0
            draw_track(self.page, rect, row, share)
        else:
            rect = pymupdf.Rect(x0, mid - 2.2 * PT_PER_MM, max(x1, x0 + 1), mid + 2.2 * PT_PER_MM)
            draw_bar(self.page, row.state, rect)
        return x0, x1

    def arrow(
        self, source: tuple[float, float, float], target: tuple[float, float, float], violated: bool
    ) -> None:
        """Draws a dependency from the end of one row to the start of another.

        :param source: x of start and end and y of the middle of what is waited for.
        :param target: The same of what waits.
        :param violated: Draw it red and dashed.
        """
        color = RED if violated else GREY
        dashes = "[2 1.2] 0" if violated else None
        out = source[1] + 2
        points = [(source[1], source[2]), (out, source[2])]
        if target[0] >= out + 2:
            points += [(out, target[2]), (target[0], target[2])]
        else:
            between = target[2] - ROW / 2 if target[2] > source[2] else target[2] + ROW / 2
            back = target[0] - 2
            points += [(out, between), (back, between), (back, target[2]), (target[0], target[2])]
        self.page.draw_polyline(points, color=color, width=1.1 if violated else 0.6, dashes=dashes)
        tip_x, tip_y = target[0], target[2]
        self.page.draw_polyline(
            [(tip_x - 3, tip_y - 1.8), (tip_x, tip_y), (tip_x - 3, tip_y + 1.8)],
            color=color,
            fill=color,
            width=0.5,
            closePath=True,
        )


def _text_width(text: str, size: float, weight: str = "regular") -> float:
    """Measures a text in Inter.

    :param text: The text.
    :param size: Font size.
    :param weight: ``regular`` or ``bold``.
    :return: Width in points.
    """
    return measuring_font(weight).text_length(text, fontsize=size)


def _head(page: pymupdf.Page, sheet: TimelinePrint, frame: Frame) -> None:
    """Writes title and facts at the top of a page.

    :param page: The page.
    :param sheet: What the PDF shows.
    :param frame: Layout of the page.
    """
    width = frame.width - 2 * MARGIN
    _write(
        page,
        MARGIN,
        MARGIN + 5 * PT_PER_MM,
        fit_text(
            _("Zeitplan: {name}").format(name=sheet.project_name), "bold", SIZES["title"], width
        ),
        SIZES["title"],
        "bold",
    )
    facts = [sheet.group_name, _("Stand {day}").format(day=format_day(sheet.drawn_on))]
    timeline = sheet.timeline
    if timeline.event_starts_on is not None:
        event = format_day(timeline.event_starts_on)
        if timeline.event_ends_on and timeline.event_ends_on != timeline.event_starts_on:
            event += f" – {format_day(timeline.event_ends_on)}"
        facts.append(_("Veranstaltung {days}").format(days=event))
    facts.append(_("Einheit: {unit}").format(unit=SCALE_LABELS[sheet.scale]))
    _write(
        page,
        MARGIN,
        MARGIN + 10.5 * PT_PER_MM,
        fit_text(" · ".join(facts), "regular", SIZES["meta"], width),
        SIZES["meta"],
        color=GREY,
    )


def _legend(page: pymupdf.Page, frame: Frame, number: int, count: int) -> None:
    """Draws the legend and the page number at the bottom of a page.

    :param page: The page.
    :param frame: Layout of the page.
    :param number: Number of the page, from 1.
    :param count: Number of pages.
    """
    y = frame.height - MARGIN - 9 * PT_PER_MM
    x = MARGIN
    swatch = 7 * PT_PER_MM
    size = SIZES["legend"]
    entries = [
        ("bar", RowState.DONE, _("Erledigt")),
        ("bar", RowState.IN_PROGRESS, _("In Arbeit")),
        ("bar", RowState.OPEN, _("Offen")),
        ("bar", RowState.OVERDUE, _("Überfällig")),
        ("bar", RowState.DROPPED, _("Entfällt")),
        ("track", RowState.IN_PROGRESS, _("Arbeitspaket mit Fortschritt")),
        ("milestone", RowState.OPEN, _("Meilenstein")),
        ("milestone", RowState.REACHED, _("erreicht")),
        ("arrow", RowState.OPEN, _("Abhängigkeit")),
        ("arrow", RowState.OVERDUE, _("verletzt")),
        ("today", RowState.OPEN, _("Heute")),
        ("event", RowState.OPEN, _("Veranstaltung")),
    ]
    for kind, state, label in entries:
        # Wrap to a second line before an entry would run into the page number
        needed = swatch + 1.5 + _text_width(label, size)
        if x + needed > frame.width - MARGIN - 25 * PT_PER_MM:
            x, y = MARGIN, y + LEGEND_LINE
        rect = pymupdf.Rect(x, y - 1.8 * PT_PER_MM, x + swatch, y + 1.8 * PT_PER_MM)
        if kind == "bar":
            draw_bar(page, state, rect)
        elif kind == "track":
            page.draw_rect(rect, color=None, fill=TRACK)
            page.draw_rect(
                pymupdf.Rect(rect.x0, rect.y0, rect.x0 + rect.width / 2, rect.y1),
                color=None,
                fill=BLUE,
            )
            page.draw_rect(rect, color=GREY, width=0.5)
        elif kind == "milestone":
            draw_milestone(page, state, rect.x0 + swatch / 2, y, 1.8 * PT_PER_MM)
        elif kind == "arrow":
            violated = state == RowState.OVERDUE
            color = RED if violated else GREY
            page.draw_line(
                (rect.x0, y),
                (rect.x1 - 2, y),
                color=color,
                width=1.1 if violated else 0.6,
                dashes="[2 1.2] 0" if violated else None,
            )
            page.draw_polyline(
                [(rect.x1 - 3, y - 1.8), (rect.x1, y), (rect.x1 - 3, y + 1.8)],
                color=color,
                fill=color,
                width=0.5,
                closePath=True,
            )
        elif kind == "today":
            mid = rect.x0 + swatch / 2
            page.draw_line(
                (mid, rect.y0 - 2), (mid, rect.y1 + 2), color=RED, width=0.9, dashes="[3 2] 0"
            )
        else:
            page.draw_rect(rect, color=None, fill=ORANGE, fill_opacity=0.18)
            page.draw_line((rect.x0, rect.y0 - 2), (rect.x0, rect.y1 + 2), color=ORANGE, width=1.2)
        _write(page, x + swatch + 1.5, y + 2.4, label, size)
        x += swatch + 1.5 + _text_width(label, size) + 4 * PT_PER_MM
    if count > 1:
        text = _("Seite {number} von {count}").format(number=number, count=count)
        _write(
            page,
            frame.width - MARGIN - _text_width(text, size),
            frame.height - MARGIN,
            text,
            size,
            color=GREY,
        )


def render_timeline(sheet: TimelinePrint) -> bytes:
    """Draws the schedule as a PDF.

    :param sheet: What to draw.
    :return: The PDF file; a project without dates gets one page with its rows and a note.
    """
    frame = frame_of(sheet.paper)
    timeline = sheet.timeline
    if timeline.first is None or timeline.last is None:
        axis_start = axis_end = sheet.drawn_on
    else:
        axis = axis_for(timeline.first, timeline.last, sheet.scale)
        axis_start, axis_end = axis.start, axis.end
    pieces, per_day = slices_of(axis_start, axis_end, sheet.scale, frame.chart_width)
    chunks = max(math.ceil(len(timeline.rows) / frame.rows), 1)
    layout = [(piece, chunk) for piece in pieces for chunk in range(chunks)][:MAX_PAGES]
    document = pymupdf.open()
    for number, (piece, chunk) in enumerate(layout, start=1):
        page = document.new_page(width=frame.width, height=frame.height)
        for weight, name in FONT_NAMES.items():
            page.insert_font(fontname=name, fontbuffer=font_buffer(weight))
        rows = timeline.rows[chunk * frame.rows : (chunk + 1) * frame.rows]
        drawer = PageDrawer(page, sheet, frame, piece, per_day)
        _head(page, sheet, frame)
        drawer.axis(len(rows))
        anchors: dict[object, tuple[float, float, float]] = {}
        for position, row in enumerate(rows):
            ends = drawer.row(row, position, piece == pieces[0])
            if ends is not None and row.node is not None:
                anchors[row.node] = (ends[0], ends[1], drawer.row_top(position) + ROW / 2)
        for link in timeline.links:
            source, target = anchors.get(link.predecessor), anchors.get(link.successor)
            if source is not None and target is not None:
                drawer.arrow(source, target, link.violated)
        if not rows:
            _write(
                page,
                MARGIN,
                drawer.row_top(0) + 12,
                _("Noch keine Arbeitspakete, Aufgaben oder Meilensteine."),
                SIZES["label"],
                color=GREY,
            )
        _legend(page, frame, number, len(layout))
    data = document.tobytes(garbage=3, deflate=True)
    document.close()
    return data
