# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON form of the start page of a module (#969): figures, charts and attention blocks.

The start pages of the modules "Noten", "Inventar" and "Organisation" show the same three parts
(``stats.overview``, ``stats.attention``). The API gives them as data under
``GET /api/v1/g/{slug}/<module>/overview``: the same numbers, series and hints as the page, for the
rights of the reader, without HTML, icons or colors. The module routes build the parts exactly like
their page does and hand them to ``module_overview_out``.
"""

from collections.abc import Iterable
from datetime import date
from decimal import Decimal

from pydantic import Field

from tutti.api.models import OptionalText, ResponseModel
from tutti.stats.attention import AttentionBlock, AttentionEntry
from tutti.stats.charts import OverviewChart
from tutti.stats.figures import OverviewFigure


class OverviewFigureOut(ResponseModel):
    """One current figure of the start page of a module."""

    key: str = Field(description="Stable name, starts with the module key, e.g. `noten.sets`")
    label: str = Field(description="Name in the language of the request")
    value: int = Field(description="The count, or whole euros with the unit `€`")
    unit: OptionalText = Field(description="`€` for an amount in euros, `null` for a count")
    path: str | None = Field(description="Page of the group the figure leads to, `null` for none")


class OverviewSeriesOut(ResponseModel):
    """One series of a chart, a value per category."""

    label: str = Field(description="Name of the series")
    values: list[Decimal] = Field(
        description="One value per category, always decimal text: a count (`12`) or euros "
        "(`840.00`), as `unit` of the chart says"
    )


class OverviewChartOut(ResponseModel):
    """A column chart of the start page as data."""

    key: str = Field(description="Stable name, starts with the module key, e.g. `inventar.costs`")
    title: str = Field(description="Title in the language of the request")
    categories: list[str] = Field(description="Short labels of the columns")
    details: list[str] = Field(description="Long labels of the same categories")
    series: list[OverviewSeriesOut] = Field(description="The series, stacked bottom to top")
    unit: OptionalText = Field(description="`€` for amounts in euros, `null` for counts")
    path: str | None = Field(description="Page of the group the title leads to, `null` for none")
    note: OptionalText = Field(description="Short note on what does not count, may be `null`")
    alert_index: int | None = Field(
        description="Index of the category the page marks as overdue, `null` for none"
    )


class AttentionEntryOut(ResponseModel):
    """One line of an attention block."""

    label: str = Field(description="Name of the object")
    path: str = Field(description="Page of the object below the group")
    detail: OptionalText = Field(
        description="Short text after the name (recipient, reason), may be `null`"
    )
    on: date | None = Field(description="Due or event day, `null` for none")
    on_label: OptionalText = Field(
        description="Word before the day (`fällig seit`), `null` without a day"
    )
    overdue: bool = Field(description="Whether the page marks the line as overdue")


class AttentionBlockOut(ResponseModel):
    """A titled list of what needs attention or is coming up."""

    key: str = Field(description="Stable key of the block")
    title: str = Field(description="Heading in the language of the request")
    soon: bool = Field(description="`true` for coming up, `false` for needs attention")
    total: int = Field(description="Number of all matching entries")
    entries: list[AttentionEntryOut] = Field(description="The first entries, at most five")
    more_path: str | None = Field(description="Page with the full list, `null` for none")


class ModuleOverviewOut(ResponseModel):
    """The start page of a module as data."""

    figures: list[OverviewFigureOut] = Field(
        description="Current figures; those about loans, condition and money only with the right"
    )
    charts: list[OverviewChartOut] = Field(description="Charts the reader may see")
    attention: list[AttentionBlockOut] = Field(
        description="What needs attention or is coming up, blocks without entries included; "
        "empty for a module without such blocks"
    )


def figure_out(figure: OverviewFigure) -> OverviewFigureOut:
    """Converts a figure.

    :param figure: The figure of the module.
    :return: The answer; the label is translated.
    """
    return OverviewFigureOut(
        key=figure.key,
        label=str(figure.label),
        value=figure.value,
        unit=figure.unit,
        path=figure.path,
    )


def _value_out(value: Decimal | int, unit: str) -> Decimal:
    """Converts a value of a chart.

    :param value: Count or amount.
    :param unit: Unit of the chart.
    :return: The value; an amount always has cents, also the zero of a month without entries.
    """
    return Decimal(value).quantize(Decimal("0.01")) if unit == "€" else Decimal(value)


def chart_out(chart: OverviewChart) -> OverviewChartOut:
    """Converts a chart.

    :param chart: The chart of the module.
    :return: The answer with the series as lists; the texts are translated.
    """
    return OverviewChartOut(
        key=chart.key,
        title=str(chart.title),
        categories=[str(label) for label in chart.categories],
        details=[str(label) for label in chart.details],
        series=[
            OverviewSeriesOut(
                label=str(series.label),
                values=[_value_out(value, chart.unit) for value in series.values],
            )
            for series in chart.series
        ],
        unit=chart.unit,
        path=chart.path,
        note=str(chart.note),
        alert_index=chart.alert,
    )


def _entry_out(entry: AttentionEntry) -> AttentionEntryOut:
    """Converts a line of a block.

    :param entry: The line.
    :return: The answer.
    """
    return AttentionEntryOut(
        label=entry.label,
        path=entry.path,
        detail=entry.detail,
        on=entry.on,
        on_label=entry.on_label,
        overdue=entry.overdue,
    )


def block_out(block: AttentionBlock) -> AttentionBlockOut:
    """Converts an attention block.

    :param block: The block.
    :return: The answer.
    """
    return AttentionBlockOut(
        key=block.key,
        title=str(block.title),
        soon=block.soon,
        total=block.total,
        entries=[_entry_out(entry) for entry in block.entries],
        more_path=block.more_path,
    )


def module_overview_out(
    figures: Iterable[OverviewFigure],
    charts: Iterable[OverviewChart],
    blocks: Iterable[AttentionBlock] = (),
) -> ModuleOverviewOut:
    """Builds the answer of a start page from the parts the page itself shows.

    :param figures: The figures the reader may see.
    :param charts: The charts the reader may see.
    :param blocks: The attention blocks, none for a module without.
    :return: The overview as data.
    """
    return ModuleOverviewOut(
        figures=[figure_out(figure) for figure in figures],
        charts=[chart_out(chart) for chart in charts],
        attention=[block_out(block) for block in blocks],
    )
