# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the SVG charts of the statistics and the start pages of the modules (#373).

The first part covers the pure helpers of ``tutti.stats.charts`` (months, due periods, number
format, axis, SVG, view, combining) without a database. The second part counts the charts of
Noten and Inventar from real rows, checks the permission filter of ``tutti.stats.overview``, the
chart of score sets by status and the pages ``/g/{slug}/music`` and ``/g/{slug}/admin/stats``.
Days are passed in where a function takes them, the database tests use ``today()`` and compute
every other day from it. Groups and people are invented.
"""

import math
import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.factories import (
    add_member,
    inspect_item,
    make_group,
    make_inventory_item,
    make_score_set,
    make_user,
)
from tests.helpers import log_in
from tests.test_module_overview import member_with, member_with_permissions
from tutti.access import GroupContext
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.roles import standard_permissions
from tutti.i18n import reset_language, set_language
from tutti.loans.service import undated_note
from tutti.models import Group, InventoryItem, Loan, RecipientKind, Role, UsageDaily
from tutti.modules.inventar.access import ISSUE, READ, WRITE
from tutti.modules.inventar.maintenance import (
    MaintenanceKind,
    MaintenanceStatus,
    MaintenanceValues,
    add_months,
    create_record,
)
from tutti.modules.inventar.service import ITEM_LOAN_KIND
from tutti.modules.inventar.sharing import ShareLevel, set_grant
from tutti.modules.noten.catalog.service import SCORE_SET_KIND
from tutti.stats.charts import (
    ChartSeries,
    OverviewChart,
    chart_svg,
    chart_view,
    combine_charts,
    due_counts,
    due_slot,
    format_number,
    month_slot,
    month_starts,
    monthly_sums,
    nice_maximum,
    tick_label,
)
from tutti.stats.overview import overview_charts, stats_charts
from tutti.stats.read import sets_chart

NOW = date(2026, 3, 15)


def make_chart(
    *,
    values: tuple[tuple[int, ...], ...] = ((0, 3, 5),),
    alert: int | None = None,
    title: str = "Beispiel",
    unit: str = "",
    labels: tuple[str, ...] = ("Eins", "Zwei"),
) -> OverviewChart:
    """Builds a chart over three categories with the given series.

    :param values: One tuple per series, three values each.
    :param alert: Index of the category in the status color.
    :param title: Title of the chart.
    :param unit: Unit of the values.
    :param labels: Names of the series.
    :return: The chart.
    """
    return OverviewChart(
        key="test.chart",
        title=title,
        categories=("A", "B", "C"),
        details=("Alpha", "Beta", "Gamma"),
        series=tuple(ChartSeries(labels[i % 2], tuple(row)) for i, row in enumerate(values)),
        unit=unit,
        alert=alert,
    )


# --- months ------------------------------------------------------------------------------------


def test_month_starts_lists_twelve_first_days_ending_in_the_given_month() -> None:
    """Twelve months before and including March 2026 run from April 2025 to March 2026."""
    starts = month_starts(12, date(2026, 3, 15))

    assert len(starts) == 12
    assert starts[0] == date(2025, 4, 1)
    assert starts[-1] == date(2026, 3, 1)
    assert all(start.day == 1 for start in starts)


def test_month_slot_finds_days_inside_and_rejects_the_rest() -> None:
    """A day maps to its month index; days before, after and ``None`` have no slot."""
    starts = month_starts(12, NOW)

    assert month_slot(date(2025, 4, 1), starts) == 0
    assert month_slot(date(2026, 3, 31), starts) == 11
    assert month_slot(date(2025, 3, 31), starts) is None
    assert month_slot(date(2026, 4, 1), starts) is None
    assert month_slot(None, starts) is None


def test_monthly_sums_adds_up_each_month_and_skips_incomplete_or_outside_entries() -> None:
    """Amounts add per month; entries without day or amount or outside the months are ignored."""
    starts = month_starts(12, NOW)

    sums = monthly_sums(
        [
            (date(2026, 3, 1), Decimal("10.50")),
            (date(2026, 3, 20), 4),
            (date(2025, 4, 2), Decimal("1")),
            (None, Decimal("99")),
            (date(2026, 2, 1), None),
            (date(2024, 1, 1), Decimal("77")),
            (date(2026, 4, 1), Decimal("88")),
        ],
        starts,
    )

    assert sums[11] == Decimal("14.50")
    assert sums[0] == Decimal("1")
    assert sum(sums) == Decimal("15.50")
    assert len(sums) == 12


# --- due periods -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("offset", "slot"),
    [(-1, 0), (0, 1), (7, 1), (8, 2), (30, 3), (90, 5), (91, None)],
)
def test_due_slot_assigns_the_period_of_a_day(offset: int, slot: int | None) -> None:
    """Yesterday is overdue (0), today to day 7 is 1, day 8 is 2, day 30 is 3, day 90 is 5."""
    assert due_slot(NOW + timedelta(days=offset), NOW) == slot


def test_due_slot_of_no_day_is_none() -> None:
    """A loan without due day has no period."""
    assert due_slot(None, NOW) is None


def test_due_counts_counts_each_period_and_leaves_out_days_beyond_or_missing() -> None:
    """Counts fall into the six periods; the 91st day and ``None`` are not counted."""
    days = [
        NOW - timedelta(days=3),
        NOW,
        NOW + timedelta(days=7),
        NOW + timedelta(days=8),
        NOW + timedelta(days=90),
        NOW + timedelta(days=91),
        None,
    ]

    assert due_counts(days, NOW) == (1, 2, 1, 0, 0, 1)


# --- OverviewChart -----------------------------------------------------------------------------


def test_chart_rejects_a_series_of_the_wrong_length() -> None:
    """A series with another number of values than categories is refused."""
    with pytest.raises(ValueError, match="wrong length"):
        make_chart(values=((1, 2),))


def test_chart_rejects_more_than_three_series() -> None:
    """Four stacked series would not be told apart, so the chart refuses them."""
    with pytest.raises(ValueError, match="1 to 3 series"):
        make_chart(values=((1, 1, 1),) * 4)


def test_chart_rejects_an_alert_outside_the_categories() -> None:
    """An alert index beyond the last category is refused."""
    with pytest.raises(ValueError, match="alert"):
        make_chart(alert=3)


# --- number format -----------------------------------------------------------------------------


def test_format_number_writes_euros_with_cents_the_german_way() -> None:
    """1234.5 with unit and cents reads ``1.234,50 €``."""
    assert format_number(Decimal("1234.5"), "€", cents=True) == "1.234,50 €"


def test_format_number_rounds_half_up_to_whole_euros_without_cents() -> None:
    """1234.5 euros without cents reads ``1.235 €``, not the banker's rounding 1.234."""
    assert format_number(Decimal("1234.5"), "€") == "1.235 €"


def test_format_number_rounds_to_whole_euros_without_cents() -> None:
    """1234.6 euros without cents reads ``1.235 €``."""
    assert format_number(Decimal("1234.6"), "€") == "1.235 €"


def test_format_number_writes_counts_without_unit_and_with_thousand_dots() -> None:
    """A small count has no separator, a large one groups thousands with dots."""
    assert format_number(12) == "12"
    assert format_number(1234567) == "1.234.567"


def test_figures_and_axis_follow_the_language_of_the_page() -> None:
    """English writes separators, the euro sign and millions its own way (#1103)."""
    assert (tick_label(1500), tick_label(1_500_000)) == ("1.500", "1,5 Mio.")
    token = set_language("en")
    try:
        assert format_number(Decimal("4976.5"), "€", cents=True) == "€4,976.50"
        assert format_number(Decimal("1234.5"), "€") == "€1,235"
        assert format_number(1234567) == "1,234,567"
        assert (tick_label(1500), tick_label(1_500_000)) == ("1,500", "1.5 M")
    finally:
        reset_language(token)


# --- axis --------------------------------------------------------------------------------------


def test_nice_maximum_of_zero_is_one_with_step_one() -> None:
    """An empty chart gets the axis 0 to 1."""
    assert nice_maximum(0) == (1, 1)


def test_nice_maximum_of_a_small_count_has_a_whole_step() -> None:
    """The top covers 7 and the step between grid lines is a whole number."""
    top, step = nice_maximum(7)

    assert top >= 7
    assert step == int(step)
    assert top % step == 0


def test_nice_maximum_of_a_large_value_uses_a_round_step() -> None:
    """The top covers 1234 and the step is 1, 2, 2.5 or 5 times a power of ten."""
    top, step = nice_maximum(1234)

    assert top >= 1234
    assert top % step == 0
    mantissa = step / 10 ** math.floor(math.log10(step))
    assert any(math.isclose(mantissa, allowed) for allowed in (1, 2, 2.5, 5))


# --- SVG ---------------------------------------------------------------------------------------


def test_chart_svg_of_only_zeros_is_empty() -> None:
    """Nothing is drawn when every value is zero."""
    assert chart_svg(make_chart(values=((0, 0, 0),))) == ""


def test_chart_svg_is_an_image_without_inline_style_and_has_a_hit_target_per_category() -> None:
    """The SVG has ``role="img"``, no ``style=`` (CSP) and one titled hit rect per category."""
    svg = str(chart_svg(make_chart()))

    assert 'role="img"' in svg
    assert "style=" not in svg
    assert svg.count('<rect class="nw-chart-hit"') == 3
    assert svg.count("<title>") == 3
    assert "Beta" in svg


def test_chart_svg_marks_only_the_alert_column() -> None:
    """``nw-chart-alert`` appears for the alert column alone, the others use the series color."""
    svg = str(chart_svg(make_chart(values=((4, 3, 5),), alert=0)))

    assert svg.count('class="nw-chart-alert"') == 1
    assert svg.count('class="nw-chart-s1"') == 2


def test_chart_svg_stacks_two_series_with_their_own_classes() -> None:
    """Two series in one column are drawn with ``nw-chart-s1`` and ``nw-chart-s2``."""
    svg = str(chart_svg(make_chart(values=((1, 2, 3), (3, 2, 1)))))

    assert 'class="nw-chart-s1"' in svg
    assert 'class="nw-chart-s2"' in svg
    assert "nw-chart-s3" not in svg


def test_chart_svg_escapes_the_title() -> None:
    """A title with ``<`` does not break out of the label attribute."""
    svg = str(chart_svg(make_chart(title="Zahl <b> & mehr")))

    assert "<b>" not in svg
    assert "Zahl &lt;b&gt; &amp; mehr" in svg


# --- view and combining ------------------------------------------------------------------------


def test_chart_view_formats_total_and_rows() -> None:
    """The total and every row of the table are written as euros with cents."""
    view = chart_view(make_chart(values=((Decimal("1000"), Decimal("234.5"), 0),), unit="€"))

    assert view.total == "1.234,50 €"
    assert [row.label for row in view.rows] == ["Alpha", "Beta", "Gamma"]
    assert view.rows[0].values == ("1.000,00 €",)
    assert view.rows[1].total == "234,50 €"
    assert not view.empty
    assert view.svg


def test_chart_view_of_zeros_is_empty() -> None:
    """A chart with only zeros has no drawing and is marked empty."""
    view = chart_view(make_chart(values=((0, 0, 0),)))

    assert view.empty
    assert view.svg == ""
    assert view.total == "0"


def test_combine_charts_needs_at_least_two_charts() -> None:
    """One card alone is not combined."""
    assert combine_charts([make_chart()], "x", "X", ["Noten"]) is None


def test_combine_charts_needs_the_same_categories() -> None:
    """Charts over different categories cannot be stacked."""
    other = OverviewChart(
        key="test.other",
        title="Andere",
        categories=("X", "Y", "Z"),
        details=("x", "y", "z"),
        series=(ChartSeries("S", (1, 1, 1)),),
    )

    assert combine_charts([make_chart(), other], "x", "X", ["A", "B"]) is None


def test_combine_charts_sums_every_card_into_one_named_series() -> None:
    """Each card becomes one series named by the label, with its series summed per category."""
    first = make_chart(values=((1, 2, 3), (10, 20, 30)))
    second = make_chart(values=((5, 0, 1),))

    combined = combine_charts([first, second], "stats.costs", "Alles", ["Noten", "Inventar"])

    assert combined is not None
    assert combined.key == "stats.costs"
    assert combined.title == "Alles"
    assert [series.label for series in combined.series] == ["Noten", "Inventar"]
    assert [list(map(Decimal, series.values)) for series in combined.series] == [
        [Decimal(11), Decimal(22), Decimal(33)],
        [Decimal(5), Decimal(0), Decimal(1)],
    ]


# --- note on undated loans ---------------------------------------------------------------------


def test_undated_note_is_empty_when_every_entry_has_a_day() -> None:
    """No missing days, no note."""
    assert undated_note([NOW, NOW], "Ausleihe", "Ausleihen") == ""


def test_undated_note_uses_the_singular_for_one_entry() -> None:
    """One entry without day is named in the singular."""
    assert undated_note([NOW, None], "Ausleihe", "Ausleihen") == (
        "1 Ausleihe ohne Rückgabedatum nicht gezählt."
    )


def test_undated_note_uses_the_plural_for_several_entries() -> None:
    """Two entries without day are named in the plural."""
    assert undated_note([None, None], "Ausleihe", "Ausleihen") == (
        "2 Ausleihen ohne Rückgabedatum nicht gezählt."
    )


# --- database: fixtures and helpers ------------------------------------------------------------


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the modules Noten and Inventar switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


def context_of(db: Session, group: Group, *standard: str) -> GroupContext:
    """Builds the group context of a new member holding the given standard roles.

    :param db: Database session of the test, committed by the factories.
    :param group: Group to join.
    :param standard: Keys of the standard roles (``"member"``, ``"board"``).
    :return: Context whose permissions are the union of those roles.
    """
    user = make_user(db, "Gast")
    membership = add_member(db, group, user, Role.MEMBER, extra_roles=())
    permissions = frozenset().union(*(standard_permissions(key) for key in standard))
    return GroupContext(group, user, membership, permissions)


def context_with(db: Session, group: Group, *permissions: str) -> GroupContext:
    """Builds the group context of a new member holding exactly the given permissions.

    :param db: Database session of the test, committed by the factories.
    :param group: Group to join.
    :param permissions: Permission keys such as ``inventar.schreiben``.
    :return: Context whose permissions are the given ones, nothing more.
    """
    user = make_user(db, "Gast")
    membership = add_member(db, group, user, Role.MEMBER, extra_roles=())
    return GroupContext(group, user, membership, frozenset(permissions))


def add_repair(
    db: Session,
    item: InventoryItem,
    cost: Decimal,
    *,
    reported_on: date,
    done_on: date | None,
) -> None:
    """Adds a repair with a cost to an item.

    :param db: Database session, committed at the end.
    :param item: The repaired item.
    :param cost: Cost in euros.
    :param reported_on: Day the damage was reported.
    :param done_on: Day it was finished, ``None`` for an open repair.
    """
    create_record(
        db,
        item,
        MaintenanceValues(
            kind=MaintenanceKind.REPAIR,
            status=MaintenanceStatus.DONE if done_on else MaintenanceStatus.OPEN,
            description="Ventil getauscht",
            reported_on=reported_on,
            done_on=done_on,
            cost=cost,
        ),
    )
    db.commit()


def add_loan(
    db: Session,
    group: Group,
    kind: str,
    *,
    due_on: date | None,
    returned_on: date | None = None,
) -> Loan:
    """Adds a loan of a fresh object to the group.

    :param db: Database session, committed at the end.
    :param group: Lending group.
    :param kind: Loan kind of the module.
    :param due_on: Due day, ``None`` for none.
    :param returned_on: Day it came back, ``None`` for an open loan.
    :return: The loan.
    """
    loan = Loan(
        id=uuid.uuid4(),
        group_id=group.id,
        kind=kind,
        object_id=uuid.uuid4(),
        recipient_kind=RecipientKind.TEXT,
        recipient_name="Frieda Muster",
        issued_on=today() - timedelta(days=30),
        due_on=due_on,
        returned_on=returned_on,
    )
    db.add(loan)
    db.commit()
    return loan


def chart_of(charts: list[OverviewChart], key: str) -> OverviewChart:
    """Picks a chart by its key.

    :param charts: Charts of a module.
    :param key: Key such as ``noten.costs``.
    :return: The chart.
    """
    return next(chart for chart in charts if chart.key == key)


def totals(chart: OverviewChart) -> list[Decimal]:
    """Adds the series of a chart per category.

    :param chart: The chart.
    :return: One sum per category.
    """
    return [
        sum((Decimal(s.values[i]) for s in chart.series), Decimal(0))
        for i in range(len(chart.categories))
    ]


# --- database: Noten ---------------------------------------------------------------------------


def test_noten_costs_count_this_months_purchase_in_the_last_column_and_skip_old_ones(
    db_session: Session, group: Group
) -> None:
    """A purchase today lands in the last month, one 13 months ago is not in the chart."""
    recent = make_score_set(db_session, group, "Marsch")
    recent.purchase_date = today()
    recent.purchase_cost = Decimal("42.50")
    old = make_score_set(db_session, group, "Polka")
    old.purchase_date = today() - timedelta(days=400)
    old.purchase_cost = Decimal("1000")
    db_session.commit()

    chart = chart_of(
        overview_charts(db_session, context_of(db_session, group, "board"), "noten"), "noten.costs"
    )

    assert len(chart.series) == 1
    assert chart.series[0].values[-1] == Decimal("42.50")
    assert sum(Decimal(v) for v in chart.series[0].values) == Decimal("42.50")


def test_noten_loans_due_counts_an_overdue_open_loan_but_not_a_returned_one(
    db_session: Session, group: Group
) -> None:
    """An open loan due yesterday is overdue; a returned one with the same day does not count."""
    yesterday = today() - timedelta(days=1)
    add_loan(db_session, group, SCORE_SET_KIND, due_on=yesterday)
    add_loan(db_session, group, SCORE_SET_KIND, due_on=yesterday, returned_on=today())

    chart = chart_of(
        overview_charts(db_session, context_of(db_session, group, "board"), "noten"),
        "noten.loans_due",
    )

    assert chart.series[0].values[0] == 1
    assert sum(chart.series[0].values) == 1
    assert chart.alert == 0
    assert chart.note == ""


def test_noten_loans_due_names_an_open_loan_without_day_in_the_note(
    db_session: Session, group: Group
) -> None:
    """A loan without due day is not counted but named in the note."""
    add_loan(db_session, group, SCORE_SET_KIND, due_on=None)

    chart = chart_of(
        overview_charts(db_session, context_of(db_session, group, "board"), "noten"),
        "noten.loans_due",
    )

    assert sum(chart.series[0].values) == 0
    assert chart.note == "1 Ausleihe ohne Rückgabedatum nicht gezählt."


# --- database: Inventar ------------------------------------------------------------------------


def test_inventar_costs_split_purchases_and_maintenance_into_two_series(
    db_session: Session, group: Group
) -> None:
    """Purchase cost is series one, the cost of a finished repair series two, both this month."""
    item = make_inventory_item(db_session, group, "Tuba")
    item.purchase_date = today()
    item.purchase_cost = Decimal("1200.00")
    db_session.commit()
    create_record(
        db_session,
        item,
        MaintenanceValues(
            kind=MaintenanceKind.REPAIR,
            status=MaintenanceStatus.DONE,
            description="Ventil getauscht",
            reported_on=today(),
            done_on=today(),
            cost=Decimal("80.00"),
        ),
    )
    db_session.commit()

    chart = chart_of(
        overview_charts(db_session, context_of(db_session, group, "board"), "inventar"),
        "inventar.costs",
    )

    assert [series.label for series in chart.series] == ["Anschaffungen", "Wartung und Reparatur"]
    assert chart.series[0].values[-1] == Decimal("1200.00")
    assert chart.series[1].values[-1] == Decimal("80.00")


def test_inventar_costs_ignore_an_item_shared_by_another_group(
    db_session: Session, group: Group
) -> None:
    """A shared item of another group of the account does not count in the spending."""
    other = make_group(db_session, "musterhausen", "Brassband Musterhausen")
    shared = make_inventory_item(db_session, other, "Pauke")
    shared.purchase_date = today()
    shared.purchase_cost = Decimal("500")
    set_grant(db_session, other, group.id, ShareLevel.READ)
    db_session.commit()

    chart = chart_of(
        overview_charts(db_session, context_of(db_session, group, "board"), "inventar"),
        "inventar.costs",
    )

    assert sum(totals(chart)) == 0


def test_inventar_loans_due_counts_an_open_item_loan_in_its_period(
    db_session: Session, group: Group
) -> None:
    """An item loan due in five days is counted in the first period after overdue."""
    add_loan(db_session, group, ITEM_LOAN_KIND, due_on=today() + timedelta(days=5))

    chart = chart_of(
        overview_charts(db_session, context_of(db_session, group, "board"), "inventar"),
        "inventar.loans_due",
    )

    assert chart.series[0].values == (0, 1, 0, 0, 0, 0)


def test_inventar_costs_count_a_repair_in_the_month_it_was_finished(
    db_session: Session, group: Group
) -> None:
    """A repair reported 60 days ago and finished today counts in this month, not the old one."""
    item = make_inventory_item(db_session, group, "Tuba")
    add_repair(
        db_session,
        item,
        Decimal("180.00"),
        reported_on=today() - timedelta(days=60),
        done_on=today(),
    )

    chart = chart_of(
        overview_charts(db_session, context_of(db_session, group, "board"), "inventar"),
        "inventar.costs",
    )

    maintenance = chart.series[1]
    assert maintenance.label == "Wartung und Reparatur"
    assert maintenance.values[-1] == Decimal("180.00")
    assert sum(Decimal(v) for v in maintenance.values) == Decimal("180.00")
    assert sum(Decimal(v) for v in chart.series[0].values) == 0


def test_inventar_costs_count_an_open_repair_in_the_month_it_was_reported(
    db_session: Session, group: Group
) -> None:
    """An open repair without finishing day counts in the month of ``reported_on``."""
    item = make_inventory_item(db_session, group, "Tuba")
    reported = month_starts()[-3]
    add_repair(db_session, item, Decimal("95.50"), reported_on=reported, done_on=None)

    chart = chart_of(
        overview_charts(db_session, context_of(db_session, group, "board"), "inventar"),
        "inventar.costs",
    )

    assert chart.series[1].values[-3] == Decimal("95.50")
    assert sum(Decimal(v) for v in chart.series[1].values) == Decimal("95.50")


def test_inventar_costs_leave_out_maintenance_of_another_group(
    db_session: Session, group: Group
) -> None:
    """A repair of an item of another group does not count in the spending of this group."""
    other = make_group(db_session, "musterhausen", "Brassband Musterhausen")
    foreign = make_inventory_item(db_session, other, "Pauke")
    add_repair(db_session, foreign, Decimal("300"), reported_on=today(), done_on=today())

    chart = chart_of(
        overview_charts(db_session, context_of(db_session, group, "board"), "inventar"),
        "inventar.costs",
    )

    assert sum(totals(chart)) == 0


def test_inventar_costs_leave_out_purchase_and_repair_of_a_writable_shared_item(
    db_session: Session, group: Group
) -> None:
    """An item shared with write level stays in the books of its primary group."""
    other = make_group(db_session, "musterhausen", "Brassband Musterhausen")
    shared = make_inventory_item(db_session, other, "Pauke")
    shared.purchase_date = today()
    shared.purchase_cost = Decimal("500")
    set_grant(db_session, other, group.id, ShareLevel.WRITE)
    db_session.commit()
    add_repair(db_session, shared, Decimal("70"), reported_on=today(), done_on=today())

    mine = chart_of(
        overview_charts(db_session, context_of(db_session, group, "board"), "inventar"),
        "inventar.costs",
    )
    theirs = chart_of(
        overview_charts(db_session, context_of(db_session, other, "board"), "inventar"),
        "inventar.costs",
    )

    assert sum(totals(mine)) == 0
    assert theirs.series[0].values[-1] == Decimal("500")
    assert theirs.series[1].values[-1] == Decimal("70")


def test_inventar_costs_count_a_retired_item_purchase_but_skip_old_ones(
    db_session: Session, group: Group
) -> None:
    """A retired item still counts with its purchase this month; one bought 400 days ago not."""
    retired = make_inventory_item(db_session, group, "Tuba")
    retired.purchase_date = today()
    retired.purchase_cost = Decimal("100")
    retired.retired_on = today()
    old = make_inventory_item(db_session, group, "Horn")
    old.purchase_date = today() - timedelta(days=400)
    old.purchase_cost = Decimal("900")
    db_session.commit()

    chart = chart_of(
        overview_charts(db_session, context_of(db_session, group, "board"), "inventar"),
        "inventar.costs",
    )

    assert chart.series[0].values[-1] == Decimal("100")
    assert sum(totals(chart)) == Decimal("100")


def test_inventar_checks_due_counts_an_item_in_the_period_of_its_next_check(
    db_session: Session, group: Group
) -> None:
    """An item checked 25 days ago with a 1 month interval falls due in its computed period."""
    item = make_inventory_item(db_session, group, "Tuba")
    item.check_interval_months = 1
    inspect_item(db_session, item)
    item.last_checked_on = today() - timedelta(days=25)
    db_session.commit()
    expected = due_slot(add_months(item.last_checked_on, 1), today())
    assert expected is not None

    chart = chart_of(
        overview_charts(db_session, context_of(db_session, group, "board"), "inventar"),
        "inventar.checks_due",
    )

    assert chart.series[0].values[expected] == 1
    assert sum(chart.series[0].values) == 1
    assert chart.note == ""


def test_inventar_checks_due_names_never_checked_items_in_the_note(
    db_session: Session, group: Group
) -> None:
    """Items with an interval but no check are not counted but named in the note."""
    for name in ("Tuba", "Horn"):
        item = make_inventory_item(db_session, group, name)
        item.check_interval_months = 12
        inspect_item(db_session, item)
    db_session.commit()

    chart = chart_of(
        overview_charts(db_session, context_of(db_session, group, "board"), "inventar"),
        "inventar.checks_due",
    )

    assert sum(chart.series[0].values) == 0
    assert chart.note == "Dazu 2 noch nie geprüft."


def test_inventar_checks_due_ignores_retired_shared_and_intervalless_items(
    db_session: Session, group: Group
) -> None:
    """Retired items, shared ones and items without an interval are not in the chart."""
    retired = make_inventory_item(db_session, group, "Tuba")
    retired.check_interval_months = 1
    inspect_item(db_session, retired)
    retired.last_checked_on = today() - timedelta(days=25)
    retired.retired_on = today()
    make_inventory_item(db_session, group, "Horn")
    other = make_group(db_session, "musterhausen", "Brassband Musterhausen")
    shared = make_inventory_item(db_session, other, "Pauke")
    shared.check_interval_months = 1
    inspect_item(db_session, shared)
    set_grant(db_session, other, group.id, ShareLevel.WRITE)
    db_session.commit()

    chart = chart_of(
        overview_charts(db_session, context_of(db_session, group, "board"), "inventar"),
        "inventar.checks_due",
    )

    assert sum(chart.series[0].values) == 0
    assert chart.note == ""


# --- database: permissions ---------------------------------------------------------------------


def test_member_with_read_right_only_sees_no_cost_and_no_loan_chart(
    db_session: Session, group: Group
) -> None:
    """A plain member gets neither the spending nor the due loans of Noten."""
    ctx = context_of(db_session, group, "member")

    assert overview_charts(db_session, ctx, "noten") == []


def test_board_sees_every_chart_of_noten(db_session: Session, group: Group) -> None:
    """The board sees the spending and the due loans."""
    ctx = context_of(db_session, group, "board")

    keys = [chart.key for chart in overview_charts(db_session, ctx, "noten")]

    assert keys == ["noten.costs", "noten.loans_due"]


def test_inventar_member_with_issue_right_only_sees_the_due_loans(
    db_session: Session, group: Group
) -> None:
    """Without the right to write, only the chart of due returns is drawn."""
    ctx = context_with(db_session, group, ISSUE)

    keys = [chart.key for chart in overview_charts(db_session, ctx, "inventar")]

    assert keys == ["inventar.loans_due"]


def test_inventar_member_with_write_right_sees_costs_and_checks_but_not_loans(
    db_session: Session, group: Group
) -> None:
    """Writing does not imply issuing: the due returns need their own right."""
    ctx = context_with(db_session, group, WRITE)

    keys = [chart.key for chart in overview_charts(db_session, ctx, "inventar")]

    assert keys == ["inventar.costs", "inventar.checks_due"]


def test_inventar_member_with_read_right_only_sees_no_chart(
    db_session: Session, group: Group
) -> None:
    """A reader of the inventory gets none of the three charts."""
    ctx = context_with(db_session, group, READ)

    assert overview_charts(db_session, ctx, "inventar") == []


def test_board_sees_every_chart_of_inventar(db_session: Session, group: Group) -> None:
    """The board sees spending, due returns and due inspections."""
    ctx = context_of(db_session, group, "board")

    keys = [chart.key for chart in overview_charts(db_session, ctx, "inventar")]

    assert sorted(keys) == ["inventar.checks_due", "inventar.costs", "inventar.loans_due"]


# --- database: statistics page charts ----------------------------------------------------------


def test_stats_charts_stack_the_costs_of_both_modules_and_list_a_section_each(
    db_session: Session, group: Group
) -> None:
    """The combined spending has one series per module; every module has its section."""
    ctx = context_of(db_session, group, "board")

    result = stats_charts(db_session, ctx)

    assert result.costs is not None
    assert [series.label for series in result.costs.series] == ["Noten", "Inventar"]
    assert [section.label for section in result.sections] == ["Noten", "Inventar"]


def test_stats_charts_leave_out_a_module_that_is_switched_off(
    db_session: Session, group: Group
) -> None:
    """Without Inventar there is only one cost chart, so nothing is combined."""
    group.enabled_modules = [key for key in group.enabled_modules if key != "inventar"]
    db_session.commit()

    result = stats_charts(db_session, context_of(db_session, group, "board"))

    assert result.costs is None
    assert [section.label for section in result.sections] == ["Noten"]


# --- database: score sets by status ------------------------------------------------------------


def test_sets_chart_takes_the_latest_snapshot_of_each_month(
    db_session: Session, group: Group
) -> None:
    """Of two snapshots in March the later one counts, whatever order they were stored in."""
    for day, value in ((date(2026, 3, 10), 9), (date(2026, 3, 2), 5), (date(2026, 2, 20), 4)):
        db_session.add(
            UsageDaily(
                account_id=group.account_id,
                group_id=group.id,
                day=day,
                metric="sets_complete",
                value=value,
            )
        )
    db_session.commit()

    chart = sets_chart(db_session, group, NOW)

    complete = chart.series[0]
    assert complete.label == "vollständig"
    assert complete.values[-1] == 9
    assert complete.values[-2] == 4
    assert complete.values[0] == 0


# --- pages -------------------------------------------------------------------------------------


def test_music_page_shows_the_spending_chart_to_the_notenwart(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A Notenwart sees "Ausgaben für Noten" and the drawn chart."""
    score_set = make_score_set(db_session, group, "Marsch")
    score_set.purchase_date = today()
    score_set.purchase_cost = Decimal("30")
    db_session.commit()
    log_in(client, member_with(db_session, group, Role.EDITOR, extra_roles=()), settings)

    html = client.get("/g/beispiel/music").text

    assert "Ausgaben für Noten" in html
    assert "nw-chart" in html


def test_music_page_hides_the_spending_chart_from_a_plain_member(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A member with the read right only does not see "Ausgaben für Noten"."""
    log_in(client, member_with(db_session, group, Role.MEMBER), settings)

    response = client.get("/g/beispiel/music")

    assert response.status_code == 200
    assert "Ausgaben für Noten" not in response.text


def test_stats_page_shows_the_charts_to_the_board(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The board gets the statistics with the charts inside the card of their module."""
    score_set = make_score_set(db_session, group, "Marsch")
    score_set.purchase_date = today()
    score_set.purchase_cost = Decimal("30")
    db_session.commit()
    log_in(
        client,
        member_with(db_session, group, Role.MEMBER, extra_roles=("board",)),
        settings,
    )

    response = client.get("/g/beispiel/admin/stats")

    assert response.status_code == 200
    assert 'id="stats-noten"' in response.text
    assert "nw-chart" in response.text


def test_stats_page_is_forbidden_for_a_plain_member(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A member without the right to run the group gets 403 on the statistics."""
    log_in(client, member_with(db_session, group, Role.MEMBER), settings)

    assert client.get("/g/beispiel/admin/stats").status_code == 403


def test_inventory_page_shows_costs_and_checks_to_a_member_with_write_right(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A member who may write sees "Ausgaben für das Inventar" and "Fällige Prüfungen"."""
    item = make_inventory_item(db_session, group, "Tuba")
    item.purchase_date = today()
    item.purchase_cost = Decimal("30")
    db_session.commit()
    log_in(client, member_with_permissions(db_session, group, [READ, WRITE]), settings)

    response = client.get("/g/beispiel/inventory")

    assert response.status_code == 200
    assert "Ausgaben für das Inventar" in response.text
    assert "Fällige Prüfungen" in response.text
    assert "Fällige Rückgaben" not in response.text


def test_inventory_page_hides_the_charts_from_a_plain_reader(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A member with the read right only sees none of the chart titles."""
    log_in(client, member_with_permissions(db_session, group, [READ]), settings)

    response = client.get("/g/beispiel/inventory")

    assert response.status_code == 200
    for title in ("Ausgaben für das Inventar", "Fällige Prüfungen", "Fällige Rückgaben"):
        assert title not in response.text
