# SPDX-License-Identifier: AGPL-3.0-or-later
"""Charts of the statistics and of the start pages of the modules, drawn as SVG (#373).

A module announces its charts like its figures: ``ModuleSpec.overview_charts`` returns
``OverviewChart`` values counted live from its tables, each with the permission that shows it
(``stats/overview.py`` filters them). The core draws them here, without a JavaScript library:
the CSP forbids inline scripts and styles, so the SVG carries no ``style`` attribute and colors
come only from the classes ``nw-chart-*`` in ``static/css/layout.css`` (tokens per color mode).

Every chart is a column chart over fixed categories (months or due periods), with one series or
several stacked ones. The template ``_chart.html`` adds title, total, legend and the values as a
table, which is the text alternative and the relief for colors below 3:1 on the light surface.
Nothing here imports a module, so the registry can use it.
"""

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from markupsafe import Markup, escape

from tutti import i18n
from tutti.clock import today
from tutti.i18n import N_, _

# Month names stay German text marked with ``N_``; ``month_labels`` translates them, other users
# show ``_(MONTH_LONG[i])``
MONTH_SHORT = (
    N_("Jan"),
    N_("Feb"),
    N_("Mär"),
    N_("Apr"),
    N_("Mai"),
    N_("Jun"),
    N_("Jul"),
    N_("Aug"),
    N_("Sep"),
    N_("Okt"),
    N_("Nov"),
    N_("Dez"),
)
MONTH_LONG = (
    N_("Januar"),
    N_("Februar"),
    N_("März"),
    N_("April"),
    N_("Mai"),
    N_("Juni"),
    N_("Juli"),
    N_("August"),
    N_("September"),
    N_("Oktober"),
    N_("November"),
    N_("Dezember"),
)
# Months of a cost chart, the current one last
COST_MONTHS = 12
# Due periods: first and last day from today (None = before today), short and long label
DUE_PERIODS: tuple[tuple[int | None, int, str, str], ...] = (
    (None, -1, N_("überfällig"), N_("überfällig")),
    (0, 7, N_("7 Tage"), N_("in den nächsten 7 Tagen")),
    (8, 14, N_("14 Tage"), N_("in 8 bis 14 Tagen")),
    (15, 30, N_("30 Tage"), N_("in 15 bis 30 Tagen")),
    (31, 60, N_("60 Tage"), N_("in 31 bis 60 Tagen")),
    (61, 90, N_("90 Tage"), N_("in 61 bis 90 Tagen")),
)
# The series a chart may stack; a fourth would no longer be told apart (dataviz palette)
MAX_SERIES = 3
# Geometry of the SVG in user units; it scales to the width of its box
WIDTH = 400
HEIGHT = 200
# Room for tick labels up to "100.000"; larger ones are written in millions
LEFT = 54
RIGHT = 8
TOP = 10
BOTTOM = 26
BAR_MAX = 24
BAR_SHARE = 0.62
GAP = 2
RADIUS = 4
# Categories with a label below the axis: every one up to this count; with more (30 days)
# about DENSE_LABELS labels, so dates of 12 units font do not overlap
MAX_LABELS = 12
DENSE_LABELS = 8


@dataclass(frozen=True)
class ChartSeries:
    """One series of a chart, a value per category.

    :param label: German name in legend and table.
    :param values: One value per category of the chart, euros or counts, never negative.
    """

    label: str
    values: tuple[Decimal | int, ...]


@dataclass(frozen=True)
class OverviewChart:
    """A column chart a module announces for its start page and the statistics.

    :param key: Stable name, starts with the module key and a dot (``inventar.costs``).
    :param title: German title shown above the chart.
    :param categories: Short labels below the columns (``Jan``, ``7 Tage``).
    :param details: Long labels of the same categories for the table and the tooltips.
    :param series: The series, stacked bottom to top in this order, at most ``MAX_SERIES``.
    :param permission: Permission that shows the chart, ``None`` for everyone who may read the
        module. Charts about loans and money name the write or lend permission.
    :param unit: ``"€"`` for amounts in euros, empty for counts.
    :param path: Page below ``/g/{slug}`` the title links to, or ``None``.
    :param note: Short German note below the chart (what does not count), may be empty.
    :param alert: Index of a category drawn in the status color with its label (``überfällig``),
        only for charts with one series, or ``None``.
    :param combine: Name of the charts the statistics page stacks into one (``"costs"``), empty
        for none. Combined charts share their categories.
    """

    key: str
    title: str
    categories: tuple[str, ...]
    details: tuple[str, ...]
    series: tuple[ChartSeries, ...]
    permission: str | None = None
    unit: str = ""
    path: str | None = None
    note: str = ""
    alert: int | None = None
    combine: str = ""

    def __post_init__(self) -> None:
        """Checks that every series fits the categories.

        :raises ValueError: When a series has another length, there are too many series or the
            alert category does not exist.
        """
        if len(self.details) != len(self.categories):
            raise ValueError(f"{self.key}: details and categories differ in length")
        if not 1 <= len(self.series) <= MAX_SERIES:
            raise ValueError(f"{self.key}: 1 to {MAX_SERIES} series")
        for series in self.series:
            if len(series.values) != len(self.categories):
                raise ValueError(f"{self.key}: series {series.label} has the wrong length")
        if self.alert is not None and not 0 <= self.alert < len(self.categories):
            raise ValueError(f"{self.key}: alert outside the categories")


@dataclass(frozen=True)
class ChartRow:
    """One category of a chart as a table row.

    :param label: Long label of the category.
    :param values: Formatted value of each series.
    :param total: Formatted sum of the row.
    """

    label: str
    values: tuple[str, ...]
    total: str


@dataclass(frozen=True)
class ChartView:
    """What the template shows of a chart.

    :param chart: The chart.
    :param svg: The drawing, empty when there is nothing to draw.
    :param total: Formatted sum of all values (``1.234,50 €``, ``12``).
    :param rows: The values as table rows.
    :param empty: ``True`` when every value is zero.
    """

    chart: OverviewChart
    svg: Markup
    total: str
    rows: tuple[ChartRow, ...]
    empty: bool


def month_starts(count: int = COST_MONTHS, day: date | None = None) -> list[date]:
    """Lists the first days of the last months, the current one last.

    :param count: Number of months.
    :param day: A day of the last month, today when ``None``.
    :return: ``count`` first days, oldest first.
    """
    day = day or today()
    index = day.year * 12 + day.month - 1
    return [date(i // 12, i % 12 + 1, 1) for i in range(index - count + 1, index + 1)]


def month_labels(starts: Sequence[date]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Labels months for a chart.

    :param starts: First days of the months.
    :return: Short labels (``Jan``) and long ones (``Januar 2026``).
    """
    return (
        tuple(_(MONTH_SHORT[start.month - 1]) for start in starts),
        tuple(f"{_(MONTH_LONG[start.month - 1])} {start.year}" for start in starts),
    )


def month_slot(day: date | None, starts: Sequence[date]) -> int | None:
    """Finds the month of a day among the months of a chart.

    :param day: The day, may be ``None``.
    :param starts: First days of the months, oldest first, without gaps.
    :return: Index of the month, ``None`` for no day or a day outside the months.
    """
    if day is None or not starts:
        return None
    index = (day.year - starts[0].year) * 12 + day.month - starts[0].month
    return index if 0 <= index < len(starts) else None


def monthly_sums(
    entries: Iterable[tuple[date | None, Decimal | int | None]], starts: Sequence[date]
) -> tuple[Decimal, ...]:
    """Sums amounts by month.

    :param entries: Pairs of day and amount; entries without day or amount are left out.
    :param starts: First days of the months.
    :return: One sum per month.
    """
    sums = [Decimal(0)] * len(starts)
    for day, amount in entries:
        slot = month_slot(day, starts)
        if slot is not None and amount is not None:
            sums[slot] += Decimal(amount)
    return tuple(sums)


def due_labels() -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Labels the due periods.

    :return: Short labels and long ones, in the order of ``DUE_PERIODS``.
    """
    return (
        tuple(_(period[2]) for period in DUE_PERIODS),
        tuple(_(period[3]) for period in DUE_PERIODS),
    )


def due_slot(day: date | None, now: date | None = None) -> int | None:
    """Finds the due period of a day.

    :param day: Due day, may be ``None``.
    :param now: Today, ``clock.today()`` when ``None``.
    :return: Index in ``DUE_PERIODS`` (0 is overdue), ``None`` for no day or one after the last
        period.
    """
    if day is None:
        return None
    now = now or today()
    if day < now:
        return 0
    days = (day - now).days
    for index, (first, last, _short, _long) in enumerate(DUE_PERIODS):
        if first is not None and first <= days <= last:
            return index
    return None


def due_counts(days: Iterable[date | None], now: date | None = None) -> tuple[int, ...]:
    """Counts due days by period.

    :param days: Due days, ``None`` ones are left out.
    :param now: Today, ``clock.today()`` when ``None``.
    :return: One count per period of ``DUE_PERIODS``.
    """
    now = now or today()
    counts = [0] * len(DUE_PERIODS)
    for day in days:
        slot = due_slot(day, now)
        if slot is not None:
            counts[slot] += 1
    return tuple(counts)


def due_chart(
    key: str,
    title: str,
    days: Iterable[date | None],
    label: str,
    *,
    permission: str | None = None,
    path: str | None = None,
    note: str = "",
) -> OverviewChart:
    """Builds the chart of what falls due in the next 90 days, overdue first.

    :param key: Key of the chart.
    :param title: German title.
    :param days: Due days of the open entries.
    :param label: German name of the single series (``Rückgaben``).
    :param permission: Permission that shows it.
    :param path: Page the title links to.
    :param note: Note below the chart.
    :return: The chart, overdue in the status color.
    """
    short, long = due_labels()
    return OverviewChart(
        key=key,
        title=title,
        categories=short,
        details=long,
        series=(ChartSeries(label, due_counts(days)),),
        permission=permission,
        path=path,
        note=note,
        alert=0,
    )


def cost_chart(
    key: str,
    title: str,
    series: Sequence[tuple[str, Iterable[tuple[date | None, Decimal | int | None]]]],
    *,
    permission: str | None = None,
    path: str | None = None,
    note: str = "",
) -> OverviewChart:
    """Builds the chart of the spending of the last 12 months.

    :param key: Key of the chart.
    :param title: German title.
    :param series: Name and entries (day, amount) of each series.
    :param permission: Permission that shows it.
    :param path: Page the title links to.
    :param note: Note below the chart.
    :return: The chart in euros, combined on the statistics page with the other cost charts.
    """
    starts = month_starts()
    short, long = month_labels(starts)
    return OverviewChart(
        key=key,
        title=title,
        categories=short,
        details=long,
        series=tuple(ChartSeries(name, monthly_sums(entries, starts)) for name, entries in series),
        permission=permission,
        unit="€",
        path=path,
        note=note,
        combine="costs",
    )


def combine_charts(
    charts: Sequence[OverviewChart], key: str, title: str, labels: Sequence[str]
) -> OverviewChart | None:
    """Stacks charts with the same categories into one, one series per chart.

    :param charts: The charts, each series summed into one.
    :param key: Key of the new chart.
    :param title: Its title.
    :param labels: Series name for each chart (the module name).
    :return: The combined chart, ``None`` for fewer than two charts or more than ``MAX_SERIES``.
    """
    if not 2 <= len(charts) <= MAX_SERIES:
        return None
    first = charts[0]
    if any(chart.categories != first.categories for chart in charts):
        return None
    series = tuple(
        ChartSeries(
            label,
            tuple(
                sum((Decimal(s.values[i]) for s in chart.series), Decimal(0))
                for i in range(len(first.categories))
            ),
        )
        for label, chart in zip(labels, charts, strict=True)
    )
    return OverviewChart(
        key=key,
        title=title,
        categories=first.categories,
        details=first.details,
        series=series,
        unit=first.unit,
    )


def format_number(value: Decimal | int | float, unit: str = "", cents: bool = False) -> str:
    """Writes a figure of the statistics the way the language of the page does.

    :param value: The value.
    :param unit: ``"€"`` writes an amount, another unit follows after a space.
    :param cents: ``True`` writes two decimals (amounts in tables).
    :return: ``1.234,50 €``, ``1.235 €`` or ``12``, in English ``€1,234.50`` and ``€1,235``.
    """
    # Half up like the figures (inventar.stats._euros), not to the even number like round()
    exact = Decimal(str(value)) if isinstance(value, float) else Decimal(value)
    digits = 2 if cents else 0
    rounded = exact.quantize(Decimal("0.01") if cents else Decimal(1), rounding=ROUND_HALF_UP)
    if unit == "€":
        return i18n.format_money_grouped(rounded, digits)
    text = i18n.format_number(rounded, digits)
    return f"{text} {unit}" if unit else text


def tick_label(value: float) -> str:
    """Writes a value on the axis, short enough for the left margin.

    :param value: The value of a grid line.
    :return: ``1.500``, ``250.000`` or from a million on ``1,5 Mio.`` (``1.5 M`` in English).
    """
    if value >= 1_000_000:
        millions = i18n.format_number(Decimal(f"{value / 1_000_000:.1f}").normalize())
        return _("%(number)s Mio.") % {"number": millions}
    return format_number(value)


def nice_maximum(value: float) -> tuple[float, float]:
    """Rounds the top of the axis up to a round step.

    :param value: Largest stacked value, may be 0.
    :return: Top of the axis and the step between grid lines (two to five lines).
    """
    if value <= 0:
        return 1.0, 1.0
    rough = value / 4
    magnitude = 10 ** math.floor(math.log10(rough))
    step = next(factor * magnitude for factor in (1, 2, 2.5, 5, 10) if factor * magnitude >= rough)
    if step < 1:
        step = 1.0
    return math.ceil(value / step) * step, step


def _column_path(x: float, y: float, width: float, height: float, rounded: bool) -> str:
    """Path of one column segment, rounded at its top when it is the top of the column.

    :param x: Left edge.
    :param y: Top edge.
    :param width: Width.
    :param height: Height.
    :param rounded: Round the two top corners (4 units, less for a short segment).
    :return: The ``d`` attribute.
    """
    r = min(RADIUS, height, width / 2) if rounded else 0
    bottom = y + height
    if r <= 0:
        return f"M{x:.1f},{bottom:.1f}V{y:.1f}H{x + width:.1f}V{bottom:.1f}Z"
    return (
        f"M{x:.1f},{bottom:.1f}V{y + r:.1f}Q{x:.1f},{y:.1f} {x + r:.1f},{y:.1f}"
        f"H{x + width - r:.1f}Q{x + width:.1f},{y:.1f} {x + width:.1f},{y + r:.1f}"
        f"V{bottom:.1f}Z"
    )


def chart_svg(chart: OverviewChart) -> Markup:
    """Draws a chart as SVG: grid, axis labels, stacked columns and a hover target per column.

    Each column has a ``title`` with its values, which the browser shows on hover; the target
    spans the whole height of its slot, so it is easy to hit on a phone too.

    :param chart: The chart.
    :return: The ``<svg>`` element, empty markup when every value is zero.
    """
    count = len(chart.categories)
    totals = [float(sum(Decimal(s.values[i]) for s in chart.series)) for i in range(count)]
    if not any(totals):
        return Markup("")
    top, step = nice_maximum(max(totals))
    plot_width = WIDTH - LEFT - RIGHT
    plot_height = HEIGHT - TOP - BOTTOM
    slot = plot_width / count
    bar = min(BAR_MAX, slot * BAR_SHARE)
    baseline = TOP + plot_height
    parts = [
        f'<svg class="nw-chart-svg" viewBox="0 0 {WIDTH} {HEIGHT}" role="img" '
        f'aria-label="{escape(chart.title)}" focusable="false">'
    ]
    tick = 0.0
    while tick <= top + step / 2:
        y = baseline - tick / top * plot_height
        parts.append(
            f'<line class="nw-chart-grid" x1="{LEFT}" y1="{y:.1f}" x2="{WIDTH - RIGHT}" '
            f'y2="{y:.1f}"/>'
        )
        parts.append(
            f'<text class="nw-chart-tick" x="{LEFT - 6}" y="{y + 4:.1f}" text-anchor="end">'
            f"{escape(tick_label(tick))}</text>"
        )
        tick += step
    every = 1 if count <= MAX_LABELS else math.ceil(count / DENSE_LABELS)
    for index, label in enumerate(chart.categories):
        center = LEFT + slot * (index + 0.5)
        x = center - bar / 2
        filled = [
            (number, float(series.values[index]))
            for number, series in enumerate(chart.series, start=1)
            if series.values[index]
        ]
        y = baseline
        for position, (number, value) in enumerate(filled):
            height = value / top * plot_height
            # The gap in the surface color sits below every segment but the lowest
            gap = GAP if position > 0 else 0
            drawn = max(height - gap, 0.5)
            y -= height
            css = "nw-chart-alert" if chart.alert == index else f"nw-chart-s{number}"
            parts.append(
                f'<path class="{css}" '
                f'd="{_column_path(x, y, bar, drawn, position == len(filled) - 1)}"/>'
            )
        if index % every == 0:
            parts.append(
                f'<text class="nw-chart-tick" x="{center:.1f}" y="{HEIGHT - 8}" '
                f'text-anchor="middle">{escape(label)}</text>'
            )
        tip = _tooltip(chart, index)
        parts.append(
            f'<rect class="nw-chart-hit" x="{LEFT + slot * index:.1f}" y="{TOP}" '
            f'width="{slot:.1f}" height="{plot_height}"><title>{escape(tip)}</title></rect>'
        )
    parts.append("</svg>")
    return Markup("".join(parts))


def _tooltip(chart: OverviewChart, index: int) -> str:
    """Text shown on hover over a column.

    :param chart: The chart.
    :param index: The category.
    :return: Long label and the value of each series, one per line.
    """
    lines = [chart.details[index]]
    for series in chart.series:
        value = format_number(series.values[index], chart.unit, cents=bool(chart.unit))
        lines.append(f"{series.label}: {value}" if len(chart.series) > 1 else value)
    return "\n".join(lines)


def chart_view(chart: OverviewChart) -> ChartView:
    """Prepares a chart for the template ``_chart.html``.

    :param chart: The chart.
    :return: Drawing, total and table rows.
    """
    cents = bool(chart.unit)
    rows = []
    grand = Decimal(0)
    for index, label in enumerate(chart.details):
        values = [Decimal(series.values[index]) for series in chart.series]
        grand += sum(values, Decimal(0))
        rows.append(
            ChartRow(
                label,
                tuple(format_number(value, chart.unit, cents) for value in values),
                format_number(sum(values, Decimal(0)), chart.unit, cents),
            )
        )
    svg = chart_svg(chart)
    return ChartView(
        chart=chart,
        svg=svg,
        total=format_number(grand, chart.unit, cents),
        rows=tuple(rows),
        empty=not svg,
    )
