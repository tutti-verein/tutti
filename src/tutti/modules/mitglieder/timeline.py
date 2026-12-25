# SPDX-License-Identifier: AGPL-3.0-or-later
"""Draws the histories of a person as one time line, an SVG built on the server (#712).

The master sheet shows status, areas, functions and instruments as tables; this chart puts all
periods on one axis so that a career in the club reads at a glance. Like the charts of the
statistics (``stats/charts.py``) and the Gantt chart of the organisation the drawing needs no
JavaScript: the CSP forbids inline scripts and styles, so the SVG carries no ``style`` attribute
and its colours come only from the classes ``nw-chart-s1`` to ``s3`` and ``nw-timeline-*`` in
``static/css/layout.css`` (tokens per colour mode).

One row per history that has periods, one bar per period. Periods of a row that overlap in time
are drawn in lanes below each other so that none hides another. A period that has not ended runs
up to the reference day, a period without a start (an instrument "from the beginning") from the
left edge of the axis. The rows are told apart by their label and by the colour; every bar has a
``title`` the browser shows on hover, and the tables of the sheet are the text alternative.
On a narrow screen the box scrolls sideways (``nw-timeline-scroll``); the SVG is never scaled below
its drawing width, so the labels stay readable, and ``timeline-scroll.js`` starts at "today".
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Protocol

from markupsafe import Markup, escape

from tutti.i18n import _, format_day

# Width of the viewBox, of the label column and of the room right of the last year (its label
# starts inside it and needs about 30 px, so it does not run over the edge)
WIDTH = 720
LABEL_WIDTH = 96
PAD_RIGHT = 32
# Height of the axis line with the years, of one lane and of a bar inside it
HEAD = 24
LANE = 22
BAR = 16
# Space above and below the lanes of a row
ROW_PAD = 6
# A bar is never narrower than this, so a one day period stays visible
MIN_BAR = 3
# Width of one character of the bar text, to cut a name that does not fit
CHAR_WIDTH = 6.2
# Colour class per history, in the order of the rows; instruments reuse the first colour, their
# row label tells them apart
ROW_CLASSES = {
    "status": "nw-chart-s1",
    "areas": "nw-chart-s2",
    "functions": "nw-chart-s3",
    "instruments": "nw-chart-s1 nw-timeline-bar-soft",
}


class PeriodLike(Protocol):
    """What the chart needs of a period: the rows of the sheet and the API items both fit."""

    name: str
    valid_from: date | None
    valid_to: date | None


@dataclass(frozen=True)
class Timeline:
    """What the template shows of the chart.

    :param svg: The drawing.
    :param width: Width of its viewBox in pixels.
    :param height: Height of its viewBox in pixels.
    """

    svg: Markup
    width: int
    height: int


def row_labels() -> dict[str, str]:
    """Names the rows in the language of the request.

    :return: Label per history key.
    """
    return {
        "status": _("Status"),
        "areas": _("Bereiche"),
        "functions": _("Funktionen"),
        "instruments": _("Instrumente"),
    }


def _end_of(period: PeriodLike, on: date) -> date:
    """Gives the last day a period is drawn to.

    :param period: The period.
    :param on: Reference day, where an open period ends.
    :return: Its end day, ``on`` for an open one; never before its start.
    """
    end = period.valid_to or on
    if period.valid_from and end < period.valid_from:
        return period.valid_from
    return end


def assign_lanes(spans: Sequence[tuple[date, date]]) -> list[int]:
    """Puts periods into lanes so that no two in one lane overlap.

    :param spans: ``(start, end)`` of each period, both days included.
    :return: The lane of each period (0 first), in the order of ``spans``.
    """
    lanes: list[int] = [0] * len(spans)
    ends: list[date] = []
    for index in sorted(range(len(spans)), key=lambda i: spans[i]):
        start, end = spans[index]
        for lane, last in enumerate(ends):
            if last < start:
                ends[lane] = end
                lanes[index] = lane
                break
        else:
            ends.append(end)
            lanes[index] = len(ends) - 1
    return lanes


def year_step(years: int) -> int:
    """Chooses how many years lie between two labels of the axis.

    :param years: Number of years the axis covers.
    :return: 1 up to 12 years, 2 up to 24, else 5.
    """
    if years <= 12:
        return 1
    return 2 if years <= 24 else 5


def _bounds(rows: Mapping[str, Sequence[PeriodLike]], on: date) -> tuple[date, date] | None:
    """Finds the first and the last day to draw.

    :param rows: Periods per history.
    :param on: Reference day.
    :return: First day of the first year and last day of the last year, ``None`` without periods.
    """
    periods = [period for items in rows.values() for period in items]
    if not periods:
        return None
    days = [d for p in periods for d in (p.valid_from, p.valid_to) if d is not None]
    first = min(days, default=on)
    last = max([on, *days])
    return date(first.year, 1, 1), date(last.year, 12, 31)


def _text(period: PeriodLike, on: date) -> str:
    """Writes the tooltip of a bar.

    :param period: The period.
    :param on: Reference day.
    :return: ``Name: 01.01.2020 – 31.12.2021`` or ``Name: seit 01.01.2020``; without a start day
        ``Name: bis 31.12.2021, Beginn unbekannt``.
    """
    start = format_day(period.valid_from) if period.valid_from else ""
    if period.valid_to:
        end = format_day(period.valid_to)
        span = f"{start} – {end}" if start else _("bis {end}").format(end=end)
    elif period.valid_from:
        span = _("seit {start}").format(start=start)
    else:
        span = _("läuft")
    if period.valid_from is None:
        span = f"{span}, {_('Beginn unbekannt')}"
    return f"{period.name}: {span}"


def build_timeline(rows: Mapping[str, Sequence[PeriodLike]], on: date) -> Timeline | None:
    """Draws the histories of a person on one axis.

    :param rows: Periods per history key (``status``, ``areas``, ``functions``, ``instruments``);
        keys without periods get no row, unknown keys are ignored.
    :param on: Reference day: where open periods end and where the line "today" stands.
    :return: The chart, ``None`` when there is no period at all.
    """
    shown = {key: rows[key] for key in ROW_CLASSES if rows.get(key)}
    bounds = _bounds(shown, on)
    if bounds is None:
        return None
    start, end = bounds
    total = (end - start).days + 1
    plot = WIDTH - LABEL_WIDTH - PAD_RIGHT

    def x(day: date) -> float:
        """Gives the left edge of a day.

        :param day: The day, clamped to the axis.
        :return: Pixels from the left of the SVG.
        """
        day = min(max(day, start), end)
        return LABEL_WIDTH + (day - start).days / total * plot

    labels = row_labels()
    parts: list[str] = []
    top = HEAD
    bands: list[tuple[str, float, float]] = []
    body: list[str] = []
    for key, periods in shown.items():
        spans = [(p.valid_from or start, _end_of(p, on)) for p in periods]
        lanes = assign_lanes(spans)
        height = (max(lanes) + 1) * LANE + 2 * ROW_PAD
        bands.append((key, top, height))
        for period, (first, last), lane in zip(periods, spans, lanes, strict=True):
            left = x(first)
            width = max(x(last) - left + plot / total, MIN_BAR)
            width = min(width, LABEL_WIDTH + plot - left)
            y = top + ROW_PAD + lane * LANE + (LANE - BAR) / 2
            tip = _text(period, on)
            # The bar of a period without a start day begins at the edge, the arrow says so (#722)
            name = str(period.name) if period.valid_from else f"← {period.name}"
            fit = int((width - 8) / CHAR_WIDTH)
            shown_name = name if len(name) <= fit else name[: max(fit - 1, 0)] + "…"
            body.append(
                f'<g role="listitem" aria-label="{escape(tip)}"><title>{escape(tip)}</title>'
                f'<rect class="nw-timeline-bar {ROW_CLASSES[key]}" x="{left:.1f}" y="{y:.1f}" '
                f'width="{width:.1f}" height="{BAR}" rx="3"/>'
                + (
                    f'<text class="nw-timeline-name" x="{left + 5:.1f}" y="{y + BAR - 4.5:.1f}">'
                    f"{escape(shown_name)}</text>"
                    if fit >= 3
                    else ""
                )
                + "</g>"
            )
        top += height
    height = int(top)

    # Year grid and labels first, so bars and the today line lie on top
    step = year_step(end.year - start.year + 1)
    for year in range(start.year, end.year + 1):
        line = x(date(year, 1, 1))
        parts.append(
            f'<line class="nw-chart-grid" x1="{line:.1f}" y1="{HEAD - 4}" x2="{line:.1f}" '
            f'y2="{height}"/>'
        )
        if (year - start.year) % step == 0:
            parts.append(
                f'<text class="nw-chart-tick" x="{line + 3:.1f}" y="{HEAD - 8}">{year}</text>'
            )
    for key, band_top, band_height in bands:
        parts.append(
            f'<line class="nw-chart-grid" x1="0" y1="{band_top:.1f}" x2="{WIDTH}" '
            f'y2="{band_top:.1f}"/>'
        )
        parts.append(
            f'<text class="nw-timeline-label" x="4" y="{band_top + band_height / 2 + 4:.1f}">'
            f"{escape(labels[key])}</text>"
        )
    parts.append(f'<line class="nw-chart-grid" x1="0" y1="{height}" x2="{WIDTH}" y2="{height}"/>')
    parts.append('<g role="list">' + "".join(body) + "</g>")
    if start <= on <= end:
        today_x = x(on) + plot / total / 2
        parts.append(
            f'<line class="nw-timeline-today" x1="{today_x:.1f}" y1="{HEAD - 4}" '
            f'x2="{today_x:.1f}" y2="{height}"><title>{escape(_("Heute"))}</title></line>'
        )
    summary = _("Zeitstrahl der Verläufe")
    svg = (
        f'<svg class="nw-chart-svg nw-timeline-svg" viewBox="0 0 {WIDTH} {height}" '
        f'role="group" aria-label="{escape(summary)}" xmlns="http://www.w3.org/2000/svg">'
        f"<title>{escape(summary)}</title>" + "".join(parts) + "</svg>"
    )
    return Timeline(Markup(svg), WIDTH, height)
