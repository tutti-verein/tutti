# SPDX-License-Identifier: AGPL-3.0-or-later
"""Draws the schedule of a project as an SVG Gantt chart, on the server (#446).

Like the charts of the statistics (``stats/charts.py``, #373) the drawing needs no JavaScript
library: the CSP forbids inline scripts and styles, so the SVG carries no ``style`` attribute and
its colours come only from the classes ``nw-gantt-*`` in ``static/css/layout.css`` (tokens per
colour mode, the chart colours ``--nw-chart-*``). The state of a bar shows in fill and pattern,
not in colour alone: done is solid, in progress hatched, open hollow, overdue hatched in the alert
colour with a thick edge, dropped a dashed line. Milestones are diamonds (solid when reached),
work packages a thin track with their progress filled in. A dashed line marks today, a band the
event days; dependencies are arrows from the end of what is waited for to the start of what
waits, a violated one thick and dashed in the alert colour.

The chart is only the time axis: the names stand in an HTML column beside it (template
``organisation/_gantt.html``), so they stay links and stay put while the chart scrolls sideways
on a phone. Both share the row height ``ROW`` and the head height ``HEAD``, which ``layout.css``
repeats as ``--nw-gantt-row`` and ``--nw-gantt-head`` (``tests`` compare them). Every bar links
to its task, package or milestone and has a ``title`` the browser shows on hover; the table below
the chart is the text alternative.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta

from markupsafe import Markup, escape

from tutti.i18n import _, format_day
from tutti.modules.organisation.timeline import (
    RowKind,
    RowState,
    Timeline,
    TimelineRow,
    TimelineScale,
    bounded,
    next_day,
)
from tutti.stats.charts import MONTH_SHORT

# Height of one row and of the head with the axis labels, in pixels (see layout.css)
ROW = 36
HEAD = 56
# Room left of the first day and right of the last one for the labels after a bar
PAD_LEFT = 8
PAD_RIGHT = 150
# Width of one day per scale: a day is wide enough for its number, a week for "KW 52", a month
# for its short name
DAY_WIDTH = {TimelineScale.DAY: 28, TimelineScale.WEEK: 12, TimelineScale.MONTH: 4}
# Bars: height of a task bar and of a package track, edge of a milestone diamond
BAR = 18
TRACK = 12
DIAMOND = 9
RADIUS = 3
# Baselines of the three lines of the head: months or years, units, today and event
HEAD_LINES = (16, 34, 50)
# Arrows run this far out of a bar before they turn
ELBOW = 6
WEEKDAY_SATURDAY = 5

type Href = Callable[[TimelineRow], str | None]


@dataclass(frozen=True)
class Axis:
    """The time axis of a chart.

    :param start: First day drawn.
    :param end: Last day drawn, inclusive.
    :param scale: Unit of the axis.
    :param day_width: Pixels per day.
    """

    start: date
    end: date
    scale: TimelineScale
    day_width: float

    @property
    def days(self) -> int:
        """Number of days drawn.

        :return: Days from start to end, both included.
        """
        return (self.end - self.start).days + 1

    def x(self, day: date) -> float:
        """Gives the left edge of a day.

        :param day: The day; days outside the axis count as its edges.
        :return: Pixels from the left of the SVG.
        """
        day = min(max(bounded(day), self.start), self.end + timedelta(days=1))
        return PAD_LEFT + (day - self.start).days * self.day_width

    def center(self, day: date) -> float:
        """Gives the middle of a day.

        :param day: The day.
        :return: Pixels from the left of the SVG.
        """
        return self.x(day) + self.day_width / 2


def axis_for(first: date, last: date, scale: TimelineScale) -> Axis:
    """Aligns the axis to whole units around a period.

    :param first: First day to show.
    :param last: Last day to show.
    :param scale: Unit of the axis.
    :return: Days: one day of room on each side; weeks: Monday to Sunday; months: whole months.
    """
    if scale == TimelineScale.DAY:
        start, end = first - timedelta(days=1), last + timedelta(days=1)
    elif scale == TimelineScale.WEEK:
        start = first - timedelta(days=first.weekday())
        end = last + timedelta(days=6 - last.weekday())
    else:
        start = first.replace(day=1)
        following = date(last.year + last.month // 12, last.month % 12 + 1, 1)
        end = following - timedelta(days=1)
    return Axis(start, end, scale, DAY_WIDTH[scale])


@dataclass(frozen=True)
class Gantt:
    """What the template shows of a chart.

    :param svg: The drawing.
    :param width: Its width in pixels.
    :param height: Its height in pixels.
    :param scale: Unit of the axis.
    :param today_x: Position of today's line in pixels, ``None`` when today lies outside the
        axis; ``static/js/gantt.js`` scrolls the chart there.
    """

    svg: Markup
    width: int
    height: int
    scale: TimelineScale
    today_x: float | None = None


def _defs(prefix: str) -> str:
    """Patterns and arrow heads of a chart, with ids unique on the page.

    :param prefix: Start of every id.
    :return: The ``<defs>`` element.
    """
    return (
        "<defs>"
        f'<pattern id="{prefix}-hatch" width="6" height="6" patternUnits="userSpaceOnUse" '
        'patternTransform="rotate(45)">'
        '<rect class="nw-gantt-hatch-bg" width="6" height="6"/>'
        '<line class="nw-gantt-hatch" x1="1.5" y1="0" x2="1.5" y2="6"/></pattern>'
        f'<pattern id="{prefix}-alert" width="6" height="6" patternUnits="userSpaceOnUse" '
        'patternTransform="rotate(-45)">'
        '<rect class="nw-gantt-hatch-bg" width="6" height="6"/>'
        '<line class="nw-gantt-hatch-alert" x1="1.5" y1="0" x2="1.5" y2="6"/></pattern>'
        f'<marker id="{prefix}-arrow" viewBox="0 0 8 8" refX="8" refY="4" markerWidth="7" '
        'markerHeight="7" orient="auto"><path class="nw-gantt-arrow" d="M0,0L8,4L0,8Z"/></marker>'
        f'<marker id="{prefix}-arrow-alert" viewBox="0 0 8 8" refX="8" refY="4" markerWidth="7" '
        'markerHeight="7" orient="auto"><path class="nw-gantt-arrow-alert" d="M0,0L8,4L0,8Z"/>'
        "</marker>"
        "</defs>"
    )


def month_label(day: date, with_year: bool) -> str:
    """Writes a month for the axis.

    :param day: A day of the month.
    :param with_year: Add the year.
    :return: ``Dez`` or ``Dez 2026``.
    """
    name = _(MONTH_SHORT[day.month - 1])
    return f"{name} {day.year}" if with_year else name


def axis_ticks(axis: Axis) -> tuple[list[tuple[date, str]], list[tuple[date, str]]]:
    """Lists the labels of the two lines of the axis.

    :param axis: The axis.
    :return: Upper labels (months or years) and lower ones (days, calendar weeks or months), each
        with the day it starts at.
    """
    upper: list[tuple[date, str]] = []
    lower: list[tuple[date, str]] = []
    day = axis.start
    while day <= axis.end:
        if axis.scale == TimelineScale.DAY:
            lower.append((day, str(day.day)))
            if day == axis.start or day.day == 1:
                upper.append((day, month_label(day, True)))
        elif axis.scale == TimelineScale.WEEK:
            if day.weekday() == 0:
                lower.append((day, _("KW {week}").format(week=day.isocalendar().week)))
            if day == axis.start or day.day == 1:
                upper.append((day, month_label(day, True)))
        elif day.day == 1:
            lower.append((day, month_label(day, False)))
            if day == axis.start or day.month == 1:
                upper.append((day, str(day.year)))
        day += timedelta(days=1)
    return upper, lower


def _grid(axis: Axis, height: float) -> list[str]:
    """Draws weekends, grid lines and the labels of the axis.

    :param axis: The axis.
    :param height: Height of the SVG.
    :return: SVG elements.
    """
    parts = []
    if axis.scale == TimelineScale.DAY:
        day = axis.start
        while day <= axis.end:
            if day.weekday() >= WEEKDAY_SATURDAY:
                parts.append(
                    f'<rect class="nw-gantt-weekend" x="{axis.x(day):.1f}" y="{HEAD - 16}" '
                    f'width="{axis.day_width}" height="{height - HEAD + 16:.1f}"/>'
                )
            day += timedelta(days=1)
    upper, lower = axis_ticks(axis)
    for day, label in lower:
        x = axis.x(day)
        parts.append(
            f'<line class="nw-gantt-grid" x1="{x:.1f}" y1="{HEAD_LINES[0] + 6}" x2="{x:.1f}" '
            f'y2="{height:.1f}"/>'
        )
        if axis.scale == TimelineScale.DAY:
            parts.append(
                f'<text class="nw-gantt-tick" x="{axis.center(day):.1f}" y="{HEAD_LINES[1]}" '
                f'text-anchor="middle">{escape(label)}</text>'
            )
        else:
            parts.append(
                f'<text class="nw-gantt-tick" x="{x + 3:.1f}" y="{HEAD_LINES[1]}">'
                f"{escape(label)}</text>"
            )
    for day, label in upper:
        x = axis.x(day)
        parts.append(
            f'<line class="nw-gantt-grid-major" x1="{x:.1f}" y1="0" x2="{x:.1f}" '
            f'y2="{height:.1f}"/>'
        )
        parts.append(
            f'<text class="nw-gantt-tick nw-gantt-tick-major" x="{x + 3:.1f}" '
            f'y="{HEAD_LINES[0]}">{escape(label)}</text>'
        )
    parts.append(
        f'<line class="nw-gantt-axis" x1="0" y1="{HEAD - 0.5}" '
        f'x2="{PAD_LEFT + axis.days * axis.day_width + PAD_RIGHT}" y2="{HEAD - 0.5}"/>'
    )
    return parts


def _row_top(index: int) -> float:
    """Gives the top edge of a row.

    :param index: Position of the row.
    :return: Pixels from the top.
    """
    return HEAD + index * ROW


def diamond(cx: float, cy: float, size: float = DIAMOND) -> str:
    """Gives the points of a diamond.

    :param cx: Middle, x.
    :param cy: Middle, y.
    :param size: Distance from the middle to a tip.
    :return: The ``points`` attribute.
    """
    return (
        f"{cx:.1f},{cy - size:.1f} {cx + size:.1f},{cy:.1f} "
        f"{cx:.1f},{cy + size:.1f} {cx - size:.1f},{cy:.1f}"
    )


def bar_shape(state: RowState, x: float, y: float, width: float, prefix: str) -> str:
    """Draws the bar of a task in the look of its state.

    :param state: State of the task.
    :param x: Left edge.
    :param y: Top edge.
    :param width: Width.
    :param prefix: Id prefix of the patterns.
    :return: The SVG element.
    """
    if state == RowState.DROPPED:
        mid = y + BAR / 2
        return (
            f'<line class="nw-gantt-dropped" x1="{x:.1f}" y1="{mid:.1f}" '
            f'x2="{x + width:.1f}" y2="{mid:.1f}"/>'
        )
    fill = {
        RowState.IN_PROGRESS: f' fill="url(#{prefix}-hatch)"',
        RowState.OVERDUE: f' fill="url(#{prefix}-alert)"',
    }.get(state, "")
    return (
        f'<rect class="nw-gantt-bar nw-gantt-{state.value.replace("_", "-")}"{fill} '
        f'x="{x:.1f}" y="{y:.1f}" width="{width:.1f}" height="{BAR}" rx="{RADIUS}"/>'
    )


def milestone_shape(state: RowState, cx: float, cy: float, prefix: str) -> str:
    """Draws a milestone as a diamond in the look of its state.

    :param state: Reached, open or overdue.
    :param cx: Middle, x.
    :param cy: Middle, y.
    :param prefix: Id prefix of the patterns.
    :return: The SVG element.
    """
    fill = f' fill="url(#{prefix}-alert)"' if state == RowState.OVERDUE else ""
    css = {RowState.REACHED: "done", RowState.OVERDUE: "overdue"}.get(state, "open")
    return f'<polygon class="nw-gantt-milestone nw-gantt-{css}"{fill} points="{diamond(cx, cy)}"/>'


def track_shape(row: TimelineRow, x: float, y: float, width: float) -> list[str]:
    """Draws a work package or project as a track with its progress filled in.

    :param row: The package or project row.
    :param x: Left edge.
    :param y: Top edge of the track.
    :param width: Width.
    :return: SVG elements: track, filled share.
    """
    css = (
        "nw-gantt-track nw-gantt-track-overdue"
        if row.state == RowState.OVERDUE
        else "nw-gantt-track"
    )
    parts = [
        f'<rect class="{css}" x="{x:.1f}" y="{y:.1f}" width="{width:.1f}" height="{TRACK}" '
        f'rx="{RADIUS}"/>'
    ]
    share = row.progress.done / row.progress.total if row.progress and row.progress.total else 0
    if share:
        parts.append(
            f'<rect class="nw-gantt-track-done" x="{x:.1f}" y="{y:.1f}" '
            f'width="{max(width * share, 2):.1f}" height="{TRACK}" rx="{RADIUS}"/>'
        )
    return parts


def period_text(row: TimelineRow) -> str:
    """Writes the days of a row for tooltip and table.

    :param row: The row.
    :return: ``05.12.2026``, ``01.12.2026 – 05.12.2026`` or ``ohne Termin``.
    """
    if row.starts_on is None or row.ends_on is None:
        return _("ohne Termin")
    first = format_day(row.starts_on)
    if row.starts_on == row.ends_on:
        return first
    return f"{first} – {format_day(row.ends_on)}"


def tooltip(row: TimelineRow) -> str:
    """Text shown on hover over a bar.

    :param row: The row.
    :return: Name, days, state and responsible person, one per line, and a date conflict.
    """
    lines = [row.name, period_text(row), row.status_label]
    if row.assignee:
        lines.append(row.assignee)
    if row.late:
        lines.append(_("Beginnt vor dem Ende von: {names}").format(names=", ".join(row.late)))
    return "\n".join(lines)


def _side_label(row: TimelineRow) -> str:
    """Short text right of a bar.

    :param row: The row.
    :return: Progress in percent for packages and projects, the responsible person for tasks.
    """
    if row.kind in (RowKind.PACKAGE, RowKind.PROJECT):
        return f"{row.progress.percent} %" if row.progress and row.progress.total else ""
    if row.kind == RowKind.TASK:
        return row.assignee or ""
    return ""


@dataclass(frozen=True)
class Anchor:
    """Where an arrow leaves or reaches a row.

    :param start: x where the row begins.
    :param end: x where the row ends.
    :param mid: y of the middle of the row.
    :param index: Position of the row.
    """

    start: float
    end: float
    mid: float
    index: int


def _row_shapes(
    row: TimelineRow, index: int, axis: Axis, prefix: str, href: Href
) -> tuple[list[str], Anchor | None]:
    """Draws one row: its bar, diamond or track, the label beside it and the link.

    :param row: The row.
    :param index: Its position.
    :param axis: The axis.
    :param prefix: Id prefix of the patterns.
    :param href: Gives the page a row links to.
    :return: SVG elements and where arrows meet the row, ``None`` without a bar.
    """
    top = _row_top(index)
    mid = top + ROW / 2
    if not row.dated:
        return [
            f'<text class="nw-gantt-undated" x="{PAD_LEFT + 4}" y="{mid + 4:.1f}">'
            f"{escape(_('ohne Termin'))}</text>"
        ], None
    x0 = axis.x(row.starts_on)  # type: ignore[arg-type]
    x1 = axis.x(next_day(row.ends_on))  # type: ignore[operator]
    shapes: list[str] = []
    if row.kind == RowKind.MILESTONE:
        cx = axis.center(row.starts_on)  # type: ignore[arg-type]
        shapes.append(milestone_shape(row.state, cx, mid, prefix))
        anchor = Anchor(cx - DIAMOND, cx + DIAMOND, mid, index)
        right = cx + DIAMOND
    elif row.kind in (RowKind.PACKAGE, RowKind.PROJECT):
        shapes.extend(track_shape(row, x0, mid - TRACK / 2, x1 - x0))
        if row.event_starts_on is not None:
            cx = axis.center(row.event_starts_on)
            shapes.append(
                f'<polygon class="nw-gantt-milestone nw-gantt-event-mark" '
                f'points="{diamond(cx, mid, DIAMOND - 1)}"/>'
            )
            x1 = max(x1, cx + DIAMOND)
        anchor = Anchor(x0, x1, mid, index)
        right = x1
    else:
        shapes.append(bar_shape(row.state, x0, mid - BAR / 2, x1 - x0, prefix))
        anchor = Anchor(x0, x1, mid, index)
        right = x1
    side = _side_label(row)
    if side:
        shapes.append(
            f'<text class="nw-gantt-side" x="{right + 6:.1f}" y="{mid + 4:.1f}">{escape(side)}'
            "</text>"
        )
    title = f"<title>{escape(tooltip(row))}</title>"
    target = href(row)
    if target:
        opened = f'<a class="nw-gantt-item" href="{escape(target)}">'
        closed = "</a>"
    else:
        opened, closed = '<g class="nw-gantt-item">', "</g>"
    # A transparent strip over the whole row makes the link easy to hit on a phone
    hit = (
        f'<rect class="nw-gantt-hit" x="{min(x0, anchor.start) - 4:.1f}" y="{top:.1f}" '
        f'width="{right - min(x0, anchor.start) + 8:.1f}" height="{ROW}"/>'
    )
    return [opened, title, hit, *shapes, closed], anchor


def _link_path(source: Anchor, target: Anchor) -> str:
    """Routes an arrow from the end of one row to the start of another.

    :param source: What is waited for.
    :param target: What waits.
    :return: The ``d`` attribute: right, down or up, right; around the rows when the target
        begins too early.
    """
    out = source.end + ELBOW
    if target.start >= out + ELBOW:
        return f"M{source.end:.1f},{source.mid:.1f}H{out:.1f}V{target.mid:.1f}H{target.start:.1f}"
    between = target.mid - ROW / 2 if target.index > source.index else target.mid + ROW / 2
    back = target.start - ELBOW
    return (
        f"M{source.end:.1f},{source.mid:.1f}H{out:.1f}V{between:.1f}H{back:.1f}"
        f"V{target.mid:.1f}H{target.start:.1f}"
    )


def _markers(timeline: Timeline, axis: Axis, height: float) -> list[str]:
    """Draws the band of the event days and the line of today.

    :param timeline: The schedule.
    :param axis: The axis.
    :param height: Height of the SVG.
    :return: SVG elements.
    """
    parts = []
    event = timeline.event_starts_on
    if event is not None and axis.start <= event <= axis.end:
        last = min(timeline.event_ends_on or event, axis.end)
        x = axis.x(event)
        width = max(axis.x(next_day(last)) - x, 2)
        parts.append(
            f'<rect class="nw-gantt-event-band" x="{x:.1f}" y="{HEAD}" width="{width:.1f}" '
            f'height="{height - HEAD:.1f}"><title>{escape(_("Veranstaltung"))}</title></rect>'
        )
        parts.append(
            f'<line class="nw-gantt-event" x1="{x:.1f}" y1="{HEAD_LINES[1] + 6}" x2="{x:.1f}" '
            f'y2="{height:.1f}"/>'
        )
        parts.append(
            f'<text class="nw-gantt-marker nw-gantt-marker-event" x="{x + 3:.1f}" '
            f'y="{HEAD_LINES[2]}">{escape(_("Veranstaltung"))}</text>'
        )
    if axis.start <= timeline.day <= axis.end:
        x = axis.center(timeline.day)
        parts.append(
            f'<line class="nw-gantt-today" x1="{x:.1f}" y1="{HEAD_LINES[1] + 6}" x2="{x:.1f}" '
            f'y2="{height:.1f}"/>'
        )
        parts.append(
            f'<text class="nw-gantt-marker nw-gantt-marker-today" x="{x - 3:.1f}" '
            f'y="{HEAD_LINES[2]}" text-anchor="end">{escape(_("Heute"))}</text>'
        )
    return parts


def gantt(
    timeline: Timeline,
    href: Href,
    *,
    scale: TimelineScale | None = None,
    prefix: str = "gantt",
    label: str | None = None,
) -> Gantt | None:
    """Draws a schedule as SVG.

    :param timeline: The schedule.
    :param href: Gives the page a row links to, or ``None``.
    :param scale: Unit of the axis, ``None`` for the one that fits the length.
    :param prefix: Start of the ids of patterns and markers, unique on the page.
    :param label: Accessible name of the drawing.
    :return: The chart, ``None`` when no row has a day.
    """
    if timeline.first is None or timeline.last is None:
        return None
    chosen = scale or timeline.scale
    axis = axis_for(timeline.first, timeline.last, chosen)
    width = round(PAD_LEFT + axis.days * axis.day_width + PAD_RIGHT)
    height = HEAD + len(timeline.rows) * ROW + 4
    parts = [
        f'<svg class="nw-gantt-svg" xmlns="http://www.w3.org/2000/svg" width="{width}" '
        f'height="{height}" viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="{escape(label or _("Zeitplan"))}" focusable="false">',
        _defs(prefix),
    ]
    for index in range(1, len(timeline.rows), 2):
        parts.append(
            f'<rect class="nw-gantt-stripe" x="0" y="{_row_top(index)}" width="{width}" '
            f'height="{ROW}"/>'
        )
    parts.extend(_grid(axis, height))
    parts.extend(_markers(timeline, axis, height))
    anchors: dict[tuple[str, uuid.UUID], Anchor] = {}
    shapes: list[str] = []
    for index, row in enumerate(timeline.rows):
        drawn, anchor = _row_shapes(row, index, axis, prefix, href)
        shapes.extend(drawn)
        if anchor is not None and row.node is not None:
            anchors[(row.node[0].value, row.node[1])] = anchor
    for link in timeline.links:
        source = anchors.get((link.predecessor[0].value, link.predecessor[1]))
        target = anchors.get((link.successor[0].value, link.successor[1]))
        if source is None or target is None:
            continue
        css = "nw-gantt-link nw-gantt-link-violated" if link.violated else "nw-gantt-link"
        marker = f"{prefix}-arrow-alert" if link.violated else f"{prefix}-arrow"
        parts.append(
            f'<path class="{css}" d="{_link_path(source, target)}" marker-end="url(#{marker})"/>'
        )
    parts.extend(shapes)
    parts.append("</svg>")
    today_x = axis.center(timeline.day) if axis.start <= timeline.day <= axis.end else None
    return Gantt(Markup("".join(parts)), width, height, chosen, today_x)


@dataclass(frozen=True)
class LegendEntry:
    """One entry of the legend: a small drawing and its meaning.

    :param svg: The drawing, using the patterns of the chart.
    :param label: German meaning.
    """

    svg: Markup
    label: str


def _swatch(inner: str) -> Markup:
    """Wraps a legend drawing in a small SVG.

    :param inner: SVG elements on a 28 by 20 canvas.
    :return: The ``<svg>`` element, hidden from screen readers (the label says it).
    """
    return Markup(
        '<svg class="nw-gantt-swatch" width="28" height="20" viewBox="0 0 28 20" '
        f'aria-hidden="true" focusable="false">{inner}</svg>'
    )


def legend(prefix: str = "gantt", *, overview: bool = False) -> list[LegendEntry]:
    """Lists the legend of a chart.

    :param prefix: Id prefix of the chart whose patterns the swatches use.
    :param overview: The overview of projects, which has no tasks, milestones or arrows.
    :return: Entries in reading order.
    """
    y = (20 - BAR) / 2
    track = [
        '<rect class="nw-gantt-track" x="1" y="4" width="26" height="12" rx="3"/>'
        '<rect class="nw-gantt-track-done" x="1" y="4" width="14" height="12" rx="3"/>'
    ]
    if overview:
        return [
            LegendEntry(_swatch("".join(track)), _("Projekt mit Fortschritt der Aufgaben")),
            LegendEntry(
                _swatch(
                    '<polygon class="nw-gantt-milestone nw-gantt-event-mark" '
                    f'points="{diamond(14, 10, 8)}"/>'
                ),
                _("Veranstaltungstag"),
            ),
            LegendEntry(
                _swatch('<line class="nw-gantt-today" x1="14" y1="0" x2="14" y2="20"/>'), _("Heute")
            ),
        ]
    entries = [
        (bar_shape(RowState.DONE, 1, y, 26, prefix), _("Erledigt")),
        (bar_shape(RowState.IN_PROGRESS, 1, y, 26, prefix), _("In Arbeit")),
        (bar_shape(RowState.OPEN, 1, y, 26, prefix), _("Offen")),
        (bar_shape(RowState.OVERDUE, 1, y, 26, prefix), _("Überfällig")),
        (bar_shape(RowState.DROPPED, 1, y, 26, prefix), _("Entfällt")),
        ("".join(track), _("Arbeitspaket mit Fortschritt")),
        (milestone_shape(RowState.OPEN, 14, 10, prefix), _("Meilenstein")),
        (milestone_shape(RowState.REACHED, 14, 10, prefix), _("Meilenstein erreicht")),
        (
            f'<path class="nw-gantt-link" d="M1,10H26" marker-end="url(#{prefix}-arrow)"/>',
            _("Abhängigkeit"),
        ),
        (
            '<path class="nw-gantt-link nw-gantt-link-violated" d="M1,10H26" '
            f'marker-end="url(#{prefix}-arrow-alert)"/>',
            _("Abhängigkeit verletzt"),
        ),
        ('<line class="nw-gantt-today" x1="14" y1="0" x2="14" y2="20"/>', _("Heute")),
        (
            '<rect class="nw-gantt-event-band" x="6" y="0" width="16" height="20"/>'
            '<line class="nw-gantt-event" x1="6" y1="0" x2="6" y2="20"/>',
            _("Veranstaltung"),
        ),
    ]
    return [LegendEntry(_swatch(inner), label) for inner, label in entries]
