# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the time line of the histories of a member (#712, ``mitglieder/timeline.py``)."""

from dataclasses import dataclass
from datetime import date

from tutti.modules.mitglieder.timeline import assign_lanes, build_timeline, year_step


@dataclass(frozen=True)
class Span:
    """A period as the chart reads it."""

    name: str
    valid_from: date | None
    valid_to: date | None


def test_overlapping_periods_get_their_own_lane() -> None:
    """Periods that overlap are drawn below each other, later ones reuse a free lane."""
    spans = [
        (date(2020, 1, 1), date(2020, 12, 31)),
        (date(2020, 6, 1), date(2021, 6, 1)),
        (date(2021, 1, 1), date(2021, 12, 31)),
    ]
    assert assign_lanes(spans) == [0, 1, 0]
    assert assign_lanes([]) == []


def test_year_step_thins_the_axis_for_long_histories() -> None:
    """The axis labels every year, then every second and every fifth."""
    assert [year_step(n) for n in (5, 12, 13, 24, 25)] == [1, 1, 2, 2, 5]


def test_no_periods_no_chart() -> None:
    """Without any period nothing is drawn."""
    assert build_timeline({}, date(2026, 1, 1)) is None
    assert build_timeline({"status": []}, date(2026, 1, 1)) is None


def test_chart_has_a_row_and_a_bar_per_period_and_escapes_names() -> None:
    """One row per history with periods, one titled bar per period, names are escaped."""
    rows = {
        "status": [Span("Aktiv", date(2000, 1, 1), None)],
        "areas": [
            Span("<b>Blasorchester</b>", date(2005, 1, 1), date(2010, 12, 31)),
            Span("Jugend", date(2008, 1, 1), date(2012, 1, 1)),
        ],
        "functions": [],
        "instruments": [Span("Klarinette", None, None)],
        "unknown": [Span("Ignoriert", date(1990, 1, 1), None)],
    }
    chart = build_timeline(rows, date(2026, 6, 1))
    assert chart is not None
    svg = str(chart.svg)
    assert svg.count("<rect") == 4 and "Ignoriert" not in svg
    assert "<b>" not in svg and "&lt;b&gt;Blasorchester" in svg
    assert 'class="nw-timeline-bar nw-chart-s1"' in svg and "nw-chart-s2" in svg
    assert "Aktiv: seit 01.01.2000" in svg and "nw-timeline-today" in svg
    assert "style=" not in svg and "Funktionen" not in svg
    # Overlapping areas stand in two lanes: the row is two lanes high
    assert chart.height == 24 + 34 + 56 + 34


def test_period_in_the_future_and_open_instrument_stay_inside_the_axis() -> None:
    """A start after today widens the axis, an instrument without a start has no gap."""
    rows = {
        "status": [Span("Aktiv", date(2030, 1, 1), None)],
        "instruments": [Span("Horn", None, date(2031, 5, 1))],
    }
    chart = build_timeline(rows, date(2026, 6, 1))
    assert chart is not None
    assert "2031" in str(chart.svg)
