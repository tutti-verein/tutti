# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the statistics page of a group (#744): tiles, cards, jump bar, ranking."""

# ruff: noqa: F811

import re
from collections.abc import Callable

from sqlalchemy.orm import Session

from tests.factories import make_score_set
from tests.test_module_admin_rights import Club, acting, club  # noqa: F401
from tutti.models import DownloadDaily
from tutti.modules import MODULES, enabled_modules
from tutti.stats.charts import ChartSeries, OverviewChart
from tutti.stats.daily import snapshot_all, today
from tutti.stats.overview import StatsCharts
from tutti.stats.page import build_stats_page
from tutti.stats.read import group_stats, restrict_stats


def page_of(acting: Callable, club: Club, name: str) -> str:
    """Fetches the statistics page as a member of the club.

    :param acting: Fixture that logs in a member.
    :param club: The club.
    :param name: Member, a key of ``Club.users``.
    :return: HTML of the page.
    """
    response = acting(name).get(f"/g/{club.group.slug}/admin/stats")
    assert response.status_code == 200
    return response.text


def card_ids(html: str) -> list[str]:
    """Lists the ids of the cards in page order.

    :param html: Page HTML.
    :return: Ids like ``stats-usage``.
    """
    return re.findall(r'<section class="nw-card nw-stat-card" id="(stats-[a-z_-]+)"', html)


def chip_targets(html: str) -> list[str]:
    """Lists the targets of the jump bar in page order.

    :param html: Page HTML.
    :return: Ids without the hash.
    """
    return re.findall(r'class="nw-jump-chip" href="#([^"]+)"', html)


def test_board_sees_headline_tiles_and_a_card_per_area(
    acting,
    club: Club,
    db_session: Session,
) -> None:
    """Expects the six key figures, then Nutzung and the module cards, Import among them."""
    make_score_set(db_session, club.group, "Marsch")
    snapshot_all(db_session)

    html = page_of(acting, club, "board")

    head = html.split('class="nw-jump"')[0]
    assert "nw-figures nw-stat-tiles" in head
    for label in (
        "Mitglieder",
        "Aktiv in 30 Tagen",
        "Notensätze",
        "Stimmen",
        "Speicher",
        "Downloads (30 Tage)",
    ):
        assert label in head, label
    ids = card_ids(html)
    assert ids[0] == "stats-usage" and "stats-import" in ids
    assert "stats-noten" in ids


def test_cards_follow_the_module_order_of_the_sidebar(
    acting,
    club: Club,
    db_session: Session,
) -> None:
    """Expects module cards in the order of ``enabled_modules``, the order of the sidebar."""
    snapshot_all(db_session)

    ids = card_ids(page_of(acting, club, "board"))

    order = [f"stats-{module.key}" for module in enabled_modules(club.group)]
    shown = [card for card in ids if card in order]
    assert shown == [card for card in order if card in shown]
    assert len(shown) >= 2


def test_jump_chips_match_the_cards(acting, club: Club, db_session: Session) -> None:
    """Expects one chip per card, in the same order, each pointing at a card id."""
    snapshot_all(db_session)

    html = page_of(acting, club, "board")

    assert chip_targets(html) == card_ids(html)
    for target in chip_targets(html):
        assert f'id="{target}"' in html


def test_a_writer_of_one_module_sees_only_that_card_and_no_score_tiles(
    acting,
    club: Club,
    db_session: Session,
) -> None:
    """Expects the inventory warden to see neither score tiles nor the score and import cards."""
    snapshot_all(db_session)

    html = page_of(acting, club, "inventarwart")

    head = html.split('class="nw-jump"')[0]
    assert "Mitglieder" in head and "Aktiv in 30 Tagen" in head
    for label in ("Notensätze", "Stimmen", "Speicher", "Downloads"):
        assert label not in head, label
    ids = card_ids(html)
    assert "stats-noten" not in ids and "stats-import" not in ids
    assert "stats-usage" in ids and "stats-inventar" in ids


def test_the_notenwart_sees_score_and_import_cards(
    acting,
    club: Club,
    db_session: Session,
) -> None:
    """Expects the score archive writer to get the score tiles and both cards."""
    snapshot_all(db_session)

    html = page_of(acting, club, "notenwart")

    assert "Downloads (30 Tage)" in html.split('class="nw-jump"')[0]
    assert {"stats-noten", "stats-import"} <= set(card_ids(html))


def test_the_ranking_draws_bars_without_inline_styles(
    acting, club: Club, db_session: Session
) -> None:
    """Expects the first set to get a full bar, the others a share of it, and no style attribute."""
    from tutti.stats.page import RankRow

    data = restrict_stats(group_stats(db_session, club.group, charts=True), None)
    data.top_score_sets = [("Marsch", 8_000), ("Walzer", 2_000)]
    page = build_stats_page(enabled_modules(club.group), data, StatsCharts(None, []))
    card = next(card for card in page.cards if card.key == "noten")

    assert card.ranking == [
        RankRow("Marsch", 8_000, 100, "8.000"),
        RankRow("Walzer", 2_000, 25, "2.000"),
    ]

    marsch = make_score_set(db_session, club.group, "Marsch")
    db_session.add(
        DownloadDaily(group_id=club.group.id, score_set_id=marsch.id, day=today(), count=1234)
    )
    snapshot_all(db_session)
    html = page_of(acting, club, "board")
    ranking = html.split('<ol class="nw-rank')[1].split("</ol>")[0]
    assert "<svg" in ranking and ">1.234<" in ranking
    assert "style=" not in ranking


def test_headline_hides_score_tiles_when_the_score_module_is_off(
    db_session: Session, club: Club
) -> None:
    """Expects no score tiles in the headline when the group has no score module."""
    snapshot_all(db_session)
    data = restrict_stats(group_stats(db_session, club.group), None)
    others = [m for m in enabled_modules(club.group) if m.key != "noten"]

    with_scores = build_stats_page(enabled_modules(club.group), data, StatsCharts(None, []))
    without = build_stats_page(others, data, StatsCharts(None, []))

    assert "sets" in [t.key for t in with_scores.headline]
    assert [t.key for t in without.headline] == ["members", "active_30"]
    assert "noten" not in [card.key for card in without.cards]


def test_the_costs_card_only_appears_with_a_combined_chart(
    db_session: Session,
    club: Club,
) -> None:
    """Expects "Kosten" right after "Nutzung" when a combined chart exists, otherwise none."""
    data = restrict_stats(group_stats(db_session, club.group), None)
    chart = OverviewChart(
        "inventar.costs",
        "Kosten",
        ("Jan",),
        ("Januar",),
        (ChartSeries("Wartung", (5,)),),
    )

    without = build_stats_page(MODULES, data, StatsCharts(None, []))
    with_costs = build_stats_page(MODULES, data, StatsCharts(chart, []))

    assert "costs" not in [card.key for card in without.cards]
    assert [card.key for card in with_costs.cards][:2] == ["usage", "costs"]


def test_tiles_and_tables_use_the_fill_row_layout_classes(
    acting, club: Club, db_session: Session
) -> None:
    """Expects tables in the shared macro (one stat table per area) and tiles in a list (#744)."""
    make_score_set(db_session, club.group, "Marsch")
    snapshot_all(db_session)

    html = page_of(acting, club, "board")

    assert 'class="nw-figures nw-stat-tiles"' in html
    assert "style=" not in html
    area = html.split('id="stats-inventar"')[1]
    assert 'class="table nw-stat-table"' in area and "Je Bereich" in area
