# SPDX-License-Identifier: AGPL-3.0-or-later
"""View model of the statistics page of a group (#744): key-figure tiles and one card per area.

``group_stats`` and ``stats_charts`` deliver the numbers; this file only arranges them for the
page: the headline tiles, then a card for "Nutzung", one for the spending across modules, one per
switched-on module in the order of the sidebar (``ordered_modules``, #738; the PDF import is a
module and sits at its place). The template draws what it gets and decides nothing.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field

from tutti.display_text import shown
from tutti.i18n import _, format_number
from tutti.modules import SCORES_MODULE, ModuleSpec
from tutti.stats.charts import OverviewChart
from tutti.stats.overview import StatsCharts
from tutti.stats.read import (
    IMPORT_MODULE,
    AccountRow,
    FigureValue,
    ModuleFigures,
    StatsData,
)

# Anchor ids of the cards that are not modules; module cards use ``stats-<module key>``
USAGE_CARD = "usage"
COSTS_CARD = "costs"
IMPORT_CARD = "import"


@dataclass(frozen=True)
class StatTile:
    """One key figure as a tile, shaped like ``OverviewFigure`` so the figure macro draws it.

    :param key: Stable name of the figure.
    :param label: Text under the value.
    :param value: The value, already written for the reader (``1.234``, ``12,3 MB``).
    :param sub: Small line under the label, empty for none.
    :param path: Always ``None``, tiles of the statistics do not link.
    :param unit: Always empty, the value carries its unit.
    """

    key: str
    label: str
    value: str
    sub: str = ""
    path: str | None = None
    unit: str = ""


@dataclass(frozen=True)
class RankRow:
    """One line of the ranking of the most downloaded score sets.

    :param title: Title of the score set (the statistics keep titles, no ids).
    :param count: Downloads in the window.
    :param shown_count: The count written with the separators of the language.
    :param percent: Length of the bar, 100 for the first line.
    """

    title: str
    count: int
    percent: int
    shown_count: str = ""


@dataclass(frozen=True)
class StatTable:
    """A small table of figures with one row per area (the figures that carry a row and a column).

    :param title: Heading above the table.
    :param columns: Column titles in the order the module announces them.
    :param rows: Per row its name and one written value per column (``–`` where it has none).
    """

    title: str
    columns: list[str]
    rows: list[tuple[str, list[str]]]


@dataclass
class StatCard:
    """One card of the page.

    :param key: Short name; the anchor of the card is ``stats-<key>``.
    :param label: Heading of the card, also the text of its chip in the jump bar.
    :param icon: Name of the icon in front of the heading.
    :param tiles: Small figure tiles at the top of the card.
    :param charts: Charts below the tiles.
    :param ranking: Ranked bars below the charts, empty for none.
    :param table: Table of the figures per area (#744), ``None`` for none.
    """

    key: str
    label: str
    icon: str
    tiles: list[StatTile] = field(default_factory=list)
    charts: list[OverviewChart] = field(default_factory=list)
    ranking: list[RankRow] = field(default_factory=list)
    table: StatTable | None = None

    @property
    def anchor(self) -> str:
        """Gives the id of the card in the page.

        :return: ``stats-<key>``, the target of its chip.
        """
        return f"stats-{self.key}"


@dataclass
class StatsPage:
    """Everything the template needs.

    :param headline: Key-figure tiles above the cards, empty before the first snapshot.
    :param cards: The cards in page order, which is also the order of the jump bar.
    """

    headline: list[StatTile] = field(default_factory=list)
    cards: list[StatCard] = field(default_factory=list)


def _count(value: int) -> str:
    """Writes a whole number with the thousands separator of the language.

    :param value: The number.
    :return: ``1.234`` in German, ``1,234`` in English.
    """
    return format_number(value)


def _megabytes(size: int) -> str:
    """Writes a size in bytes as megabytes with one decimal.

    :param size: Bytes.
    :return: ``12,3 MB`` in German, ``12.3 MB`` in English.
    """
    return format_number(size / 1048576, 1) + " MB"


def _size(size: int) -> str:
    """Writes a size in bytes as gigabytes from one gigabyte on, else as megabytes.

    :param size: Bytes.
    :return: ``1,25 GB`` or ``12,3 MB``, in the separators of the language.
    """
    if size >= 1073741824:
        return format_number(size / 1073741824, 2) + " GB"
    return _megabytes(size)


def _seconds(value: int | None) -> str:
    """Writes a duration in seconds, a dash without a value.

    :param value: Seconds or ``None``.
    :return: ``12 s`` or ``–``.
    """
    return "–" if value is None else f"{value} s"


def _headline(stats: StatsData, scores_active: bool) -> list[StatTile]:
    """Builds the key figures above the cards.

    :param stats: Figures of the group after ``restrict_stats``.
    :param scores_active: Whether the score module is switched on for the group.
    :return: Members and activity for everybody; sets, parts, storage and downloads only with
        ``scores_visible`` and an active score module. Empty before the first snapshot.
    """
    if stats.snapshot_day is None:
        return []
    c = stats.current
    tiles = [
        StatTile("members", _("Mitglieder"), _count(c.get("members", 0))),
        StatTile("active_30", _("Aktiv in 30 Tagen"), _count(c.get("active_30", 0))),
    ]
    if stats.scores_visible and scores_active:
        complete = c.get("sets_complete", 0)
        total = complete + c.get("sets_incomplete", 0) + c.get("sets_missing", 0)
        tiles += [
            StatTile(
                "sets", _("Notensätze"), f"{_count(complete)} / {_count(total)}", _("vollständig")
            ),
            StatTile("parts", _("Stimmen"), _count(c.get("parts", 0))),
            StatTile("storage", _("Speicher"), _megabytes(c.get("storage_bytes", 0))),
            StatTile(
                "downloads",
                _("Downloads (30 Tage)"),
                _count(stats.last_30_days.get("downloads", 0)),
            ),
        ]
    return tiles


def _usage_card(stats: StatsData) -> StatCard:
    """Builds the card "Nutzung" with the figures of the group itself.

    :param stats: Figures of the group.
    :return: The card; without tiles before the first snapshot.
    """
    card = StatCard(USAGE_CARD, _("Nutzung"), "people")
    if stats.snapshot_day is not None:
        c = stats.current
        card.tiles = [
            StatTile("members", _("Mitglieder"), _count(c.get("members", 0))),
            StatTile("active_7", _("Aktiv in 7 Tagen"), _count(c.get("active_7", 0))),
            StatTile("active_30", _("Aktiv in 30 Tagen"), _count(c.get("active_30", 0))),
        ]
    return card


def _scores_card(stats: StatsData, label: str, icon: str) -> StatCard:
    """Builds the card of the score archive: stock, downloads, charts and the ranking.

    :param stats: Figures of the group, ``scores_visible`` set.
    :param label: Name of the module.
    :param icon: Icon of the module.
    :return: The card.
    """
    card = StatCard(SCORES_MODULE, label, icon)
    if stats.snapshot_day is not None:
        c = stats.current
        card.tiles = [
            StatTile(
                "sets_complete", _("Notensätze vollständig"), _count(c.get("sets_complete", 0))
            ),
            StatTile(
                "sets_incomplete",
                _("Notensätze unvollständig"),
                _count(c.get("sets_incomplete", 0)),
            ),
            StatTile(
                "sets_missing", _("Notensätze ohne Stimmen"), _count(c.get("sets_missing", 0))
            ),
            StatTile("parts", _("Stimmen"), _count(c.get("parts", 0))),
            StatTile("storage", _("Speicher"), _megabytes(c.get("storage_bytes", 0))),
            StatTile("setlists", _("Setlists"), _count(c.get("setlists", 0))),
            StatTile(
                "downloads",
                _("Downloads (30 Tage)"),
                _count(stats.last_30_days.get("downloads", 0)),
            ),
        ]
    card.charts = [chart for chart in (stats.sets_chart, stats.downloads_chart) if chart]
    top = stats.top_score_sets[0][1] if stats.top_score_sets else 0
    card.ranking = [
        RankRow(title, count, round(count * 100 / top) if top else 0, _count(count))
        for title, count in stats.top_score_sets
    ]
    return card


def _import_card(stats: StatsData) -> StatCard:
    """Builds the card of the PDF import.

    :param stats: Figures of the group, ``import_visible`` set.
    :return: The card; without tiles before the first snapshot.
    """
    card = StatCard(IMPORT_CARD, _("Import"), "upload")
    if stats.snapshot_day is not None:
        month = stats.last_30_days
        percent = stats.import_unchanged_percent
        card.tiles = [
            StatTile("import_jobs", _("Aufträge (30 Tage)"), _count(month.get("import_jobs", 0))),
            StatTile("import_pages", _("Seiten (30 Tage)"), _count(month.get("import_pages", 0))),
            StatTile(
                "import_wait", _("Mittlere Wartezeit"), _seconds(stats.import_average_wait_seconds)
            ),
            StatTile("import_run", _("Mittlere Dauer"), _seconds(stats.import_average_run_seconds)),
            StatTile(
                "import_unchanged",
                _("Unverändert bestätigte Stimmen"),
                "–" if percent is None else f"{percent} %",
            ),
        ]
    return card


def _table(figures: Sequence[FigureValue]) -> StatTable | None:
    """Collects the figures that carry a row and a column into one table.

    :param figures: Figures of one module in display order.
    :return: The table "Je Bereich", or ``None`` when no figure has a row and a column.
    """
    cells = [f for f in figures if f.row and f.column]
    if not cells:
        return None
    columns = list(dict.fromkeys(f.column for f in cells))
    rows = list(dict.fromkeys(f.row for f in cells))
    values = {(f.row, f.column): _count(f.value) for f in cells}
    return StatTable(
        _("Je Bereich"), columns, [(r, [values.get((r, c), "–") for c in columns]) for r in rows]
    )


def build_stats_page(
    group_modules: Sequence[ModuleSpec], stats: StatsData, charts: StatsCharts
) -> StatsPage:
    """Arranges the figures and charts of a group into the headline and the cards.

    :param group_modules: Switched-on modules in sidebar order (``ordered_modules(group)``).
    :param stats: Figures of the group, already cut down to what the user may see.
    :param charts: Live charts per module and the combined spending.
    :return: The page model. Order: "Nutzung", "Kosten" (only with a combined chart), then one
        card per module that has figures or charts. The score archive and the PDF import (a
        module of its own) get their cards at the place of their module; a module
        without figures and charts gets none.
    """
    scores_active = any(spec.key == SCORES_MODULE for spec in group_modules)
    page = StatsPage(headline=_headline(stats, scores_active), cards=[_usage_card(stats)])
    if charts.costs:
        page.cards.append(StatCard(COSTS_CARD, _("Kosten"), "cash-coin", charts=[charts.costs]))
    figures = {section.key: section for section in stats.modules}
    live = {section.key: section.charts for section in charts.sections}
    for spec in group_modules:
        label = shown(spec.label)
        if spec.key == SCORES_MODULE:
            if stats.scores_visible:
                card = _scores_card(stats, label, spec.nav_icon)
                card.charts += live.get(spec.key, [])
                page.cards.append(card)
            continue
        if spec.key == IMPORT_MODULE:
            if stats.import_visible:
                page.cards.append(_import_card(stats))
            continue
        section = figures.get(spec.key)
        card = StatCard(spec.key, label, spec.nav_icon, charts=list(live.get(spec.key, [])))
        if section is not None:
            card.tiles = [
                StatTile(
                    f.key,
                    f.label + (" " + _("(30 Tage)") if f.additive else ""),
                    _count(f.value),
                )
                for f in section.figures
                if not (f.row and f.column)
            ]
            card.table = _table(section.figures)
        if card.tiles or card.charts or card.table:
            page.cards.append(card)
    return page


@dataclass(frozen=True)
class AccountModuleView:
    """The figures of one module of an account for the app admin, written for the reader.

    :param label: Name of the module.
    :param rows: Figures without a row as label and written value.
    :param table: The per-area table, ``None`` when the module has none.
    """

    label: str
    rows: list[tuple[str, str]]
    table: StatTable | None


@dataclass(frozen=True)
class AccountView:
    """One account of the app-admin overview with every number already written.

    :param name: Name of the account.
    :param groups: Number of groups.
    :param sets: Score sets of all groups.
    :param storage: Storage in use (the quota snapshot when there is one).
    :param members: Members of all groups.
    :param active: Members active in the last 30 days.
    :param modules: Figures per module.
    """

    name: str
    groups: str
    sets: str
    storage: str
    members: str
    active: str
    modules: list[AccountModuleView]


def _module_view(section: ModuleFigures) -> AccountModuleView:
    """Splits a module section into plain figures and the per-area table.

    :param section: Snapshot figures of one module.
    :return: Rows for the figures without area, and the table "Je Bereich" for the others.
    """
    rows = [(f.label, _count(f.value)) for f in section.figures if not (f.row and f.column)]
    return AccountModuleView(section.label, rows, _table(section.figures))


def build_account_views(rows: Sequence[AccountRow]) -> list[AccountView]:
    """Writes the figures of all accounts the way the group statistics write them (#744).

    :param rows: Accounts from ``stats.read.overview``.
    :return: One view per account in the same order.
    """
    views = []
    for row in rows:
        f = row.figures
        sets = f.get("sets_complete", 0) + f.get("sets_incomplete", 0) + f.get("sets_missing", 0)
        views.append(
            AccountView(
                row.name,
                _count(row.groups),
                _count(sets),
                _size(row.quota.get("quota_storage", f.get("storage_bytes", 0))),
                _count(f.get("members", 0)),
                _count(f.get("active_30", 0)),
                [_module_view(section) for section in row.modules],
            )
        )
    return views
