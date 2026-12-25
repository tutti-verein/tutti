# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reading the statistics: everything comes from ``usage_daily`` and ``download_daily``.

Nothing here touches the big tables, so the pages stay cheap however large the archives are.
Figures of modules come as a section per module (``ModuleFigures``) next to those of the core.
Two charts come from the same tables (#373): downloads per day and score sets by status per month.
"""

import uuid
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.display_text import shown
from tutti.i18n import N_, _, format_day, format_day_month
from tutti.models import (
    Account,
    DownloadDaily,
    Group,
    Piece,
    ScoreSet,
    UsageDaily,
)
from tutti.modules import SCORES_MODULE
from tutti.stats.charts import ChartSeries, OverviewChart, month_labels, month_starts
from tutti.stats.daily import (
    ACCOUNT_ROW,
    ADDITIVE,
    GROUP_SNAPSHOT,
    additive_metrics,
    module_figures,
    snapshot_metrics,
    today,
)

WINDOW_DAYS = 30
TOP_LIMIT = 10
# Figures of the group itself, visible to everybody who sees the statistics at all
GROUP_FIGURES = frozenset({"members", "active_7", "active_30"})
# Figures of the score archive among those of the core: stock, downloads (#666)
SCORE_METRICS = (frozenset(GROUP_SNAPSHOT) - GROUP_FIGURES) | {"downloads"}
# Key of the module of the PDF import, its figures start with ``import_``
IMPORT_MODULE = "import"


@dataclass(frozen=True)
class FigureValue:
    """One figure of a module with its value.

    :param key: Stored name of the figure.
    :param label: German name.
    :param value: Newest snapshot value, or the sum of the last 30 days for a counting figure.
    :param additive: Whether it is a counting figure.
    :param row: Table row of the figure, empty for a tile (see ``StatFigure``).
    :param column: Table column of the figure, empty for a tile.
    """

    key: str
    label: str
    value: int
    additive: bool
    row: str = ""
    column: str = ""


@dataclass(frozen=True)
class ModuleFigures:
    """The figures of one module.

    :param key: Key of the module.
    :param label: Name of the module.
    :param figures: Its figures in the order the module announces them.
    """

    key: str
    label: str
    figures: list[FigureValue]


def module_sections(
    current: dict[str, int], last_30_days: dict[str, int], module_keys: set[str] | None = None
) -> list[ModuleFigures]:
    """Sorts stored values into one section per module.

    :param current: Snapshot values by name.
    :param last_30_days: Summed counting values by name.
    :param module_keys: Only these modules, ``None`` for all that announce figures.
    :return: Sections in registry order; modules without figures are left out.
    """
    sections: dict[str, ModuleFigures] = {}
    for key, label, figure in module_figures():
        if module_keys is not None and key not in module_keys:
            continue
        source = last_30_days if figure.additive else current
        section = sections.setdefault(key, ModuleFigures(key, shown(label), []))
        section.figures.append(
            FigureValue(
                figure.key,
                shown(figure.label),
                source.get(figure.key, 0),
                figure.additive,
                shown(figure.row) if figure.row else "",
                shown(figure.column) if figure.column else "",
            )
        )
    return list(sections.values())


@dataclass
class StatsData:
    """The figures of one group, ready for a page, a CSV or the API.

    :param snapshot_day: Day of the newest snapshot, ``None`` before the first night.
    :param current: Snapshot figures of that day by name.
    :param last_30_days: Counting figures summed over the last 30 days by name.
    :param downloads_per_day: Downloads of each of the last 30 days that had any.
    :param top_score_sets: Most downloaded score sets of the last 30 days as title and count.
    :param modules: Figures of the modules the group has on, one section per module.
    :param downloads_chart: Downloads of each of the last 30 days as a chart, only when
        ``group_stats`` was asked for charts (pages, not the API).
    :param sets_chart: Score sets by status, the last snapshot of each of the last 12 months,
        only when asked for charts.
    :param scores_visible: Whether the figures of the score archive are shown; ``False`` after
        ``restrict_stats`` for who does not write in it (the page leaves the block out).
    :param import_visible: The same for the figures of the PDF import.
    """

    snapshot_day: date | None = None
    current: dict[str, int] = field(default_factory=dict)
    last_30_days: dict[str, int] = field(default_factory=dict)
    downloads_per_day: list[tuple[date, int]] = field(default_factory=list)
    top_score_sets: list[tuple[str, int]] = field(default_factory=list)
    modules: list[ModuleFigures] = field(default_factory=list)
    downloads_chart: OverviewChart | None = None
    sets_chart: OverviewChart | None = None
    scores_visible: bool = True
    import_visible: bool = True

    @property
    def import_unchanged_percent(self) -> int | None:
        """Share of imported parts that the review confirmed unchanged.

        :return: Percent, ``None`` without imported parts. A running measure of the recognition.
        """
        parts = self.last_30_days.get("import_parts", 0)
        if not parts:
            return None
        return round(self.last_30_days.get("import_parts_unchanged", 0) * 100 / parts)

    def _average(self, total: str) -> int | None:
        """Averages a summed import time over the imports of the window.

        :param total: Name of the summed figure.
        :return: Seconds per import, ``None`` without imports.
        """
        jobs = self.last_30_days.get("import_jobs", 0)
        return round(self.last_30_days.get(total, 0) / jobs) if jobs else None

    @property
    def import_average_wait_seconds(self) -> int | None:
        """Average time an import waited in the queue.

        :return: Seconds, ``None`` without imports.
        """
        return self._average("import_wait_seconds")

    @property
    def import_average_run_seconds(self) -> int | None:
        """Average time an import took to process.

        :return: Seconds, ``None`` without imports.
        """
        return self._average("import_run_seconds")


def group_stats(
    db: Session, group: Group, day: date | None = None, charts: bool = False
) -> StatsData:
    """Reads the figures of a group.

    :param db: Database session.
    :param group: The group.
    :param day: Today, by default the current day.
    :param charts: Also build the charts of downloads and score sets (pages only; the API and
        the CSV leave them out and save the query).
    :return: Newest snapshot, 30-day sums, download series and the most downloaded score sets.
    """
    now = day or today()
    since = now - timedelta(days=WINDOW_DAYS - 1)
    data = StatsData()
    current: dict[str, int] = {}
    data.snapshot_day = db.scalar(
        select(func.max(UsageDaily.day)).where(
            UsageDaily.group_id == group.id, UsageDaily.metric == "members"
        )
    )
    if data.snapshot_day is not None:
        current = dict(
            db.execute(
                select(UsageDaily.metric, UsageDaily.value).where(
                    UsageDaily.group_id == group.id,
                    UsageDaily.day == data.snapshot_day,
                    UsageDaily.metric.in_(snapshot_metrics()),
                )
            ).all()
        )
    data.current = {metric: value for metric, value in current.items() if metric in GROUP_SNAPSHOT}
    summed = {
        metric: int(total)
        for metric, total in db.execute(
            select(UsageDaily.metric, func.sum(UsageDaily.value))
            .where(
                UsageDaily.group_id == group.id,
                UsageDaily.day >= since,
                UsageDaily.metric.in_(additive_metrics()),
            )
            .group_by(UsageDaily.metric)
        )
    }
    data.last_30_days = {metric: value for metric, value in summed.items() if metric in ADDITIVE}
    data.modules = module_sections(current, summed, set(group.enabled_modules))
    data.downloads_per_day = [
        (when, int(value))
        for when, value in db.execute(
            select(UsageDaily.day, UsageDaily.value)
            .where(
                UsageDaily.group_id == group.id,
                UsageDaily.metric == "downloads",
                UsageDaily.day >= since,
            )
            .order_by(UsageDaily.day)
        )
    ]
    if charts:
        data.downloads_chart = downloads_chart(data.downloads_per_day, now)
        data.sets_chart = sets_chart(db, group, now)
    data.top_score_sets = [
        (title, int(count))
        for title, count in db.execute(
            select(Piece.title, func.sum(DownloadDaily.count).label("total"))
            .join(ScoreSet, ScoreSet.id == DownloadDaily.score_set_id)
            .join(Piece, Piece.id == ScoreSet.piece_id)
            .where(DownloadDaily.group_id == group.id, DownloadDaily.day >= since)
            .group_by(Piece.title, ScoreSet.id)
            .order_by(func.sum(DownloadDaily.count).desc())
            .limit(TOP_LIMIT)
        )
    ]
    return data


def metric_visible(metric: str, module_keys: frozenset[str] | None) -> bool:
    """Tells whether a stored figure belongs to what a user sees on the statistics (#666).

    :param metric: Name of the figure.
    :param module_keys: Modules the user writes in, ``None`` for everything.
    :return: ``True`` for the figures of the group itself (members, activity), for those of the
        score archive and the import when their module is in the set, and for a module figure
        (``<module>.<name>``) of a module in the set; an unknown figure only with full access.
    """
    if module_keys is None:
        return True
    if metric in SCORE_METRICS:
        return SCORES_MODULE in module_keys
    if metric.startswith("import_"):
        return IMPORT_MODULE in module_keys
    if "." in metric:
        return metric.split(".", 1)[0] in module_keys
    return metric in GROUP_FIGURES


def restrict_stats(data: StatsData, module_keys: frozenset[str] | None) -> StatsData:
    """Cuts the figures down to the modules a user writes in (#666).

    Stock, loans and money of a module go only to those who work in it; the members and their
    activity stay for everybody who sees the statistics.

    :param data: Figures of a group as ``group_stats`` read them; changed in place.
    :param module_keys: Keys of the modules the user writes in, ``None`` keeps everything.
    :return: The same data without the figures of the other modules; ``scores_visible`` and
        ``import_visible`` tell the page which blocks to leave out.
    """
    if module_keys is None:
        return data
    data.modules = [section for section in data.modules if section.key in module_keys]
    data.current = {k: v for k, v in data.current.items() if metric_visible(k, module_keys)}
    data.last_30_days = {
        k: v for k, v in data.last_30_days.items() if metric_visible(k, module_keys)
    }
    data.scores_visible = SCORES_MODULE in module_keys
    data.import_visible = IMPORT_MODULE in module_keys
    if not data.scores_visible:
        data.downloads_per_day = []
        data.top_score_sets = []
        data.downloads_chart = None
        data.sets_chart = None
    return data


# Snapshot figures of the score sets by status, bottom to top in the chart
SET_STATUS = (
    ("sets_complete", N_("vollständig")),
    ("sets_incomplete", N_("unvollständig")),
    ("sets_missing", N_("ohne Stimmen")),
)


def downloads_chart(per_day: list[tuple[date, int]], now: date) -> OverviewChart:
    """Draws the downloads of the last 30 days, days without downloads as zero.

    :param per_day: Downloads of the days that had any.
    :param now: Today, the last day of the chart.
    :return: The chart, one column per day.
    """
    counts = dict(per_day)
    days = [now - timedelta(days=offset) for offset in range(WINDOW_DAYS - 1, -1, -1)]
    return OverviewChart(
        key="stats.downloads",
        title=_("Downloads je Tag"),
        categories=tuple(format_day_month(day) for day in days),
        details=tuple(format_day(day) for day in days),
        series=(ChartSeries("Downloads", tuple(counts.get(day, 0) for day in days)),),
    )


def sets_chart(db: Session, group: Group, now: date) -> OverviewChart:
    """Draws the score sets by status at the end of each of the last 12 months.

    Each month shows its last nightly snapshot, the current month the newest one. A month
    without any snapshot stays empty.

    :param db: Database session.
    :param group: The group.
    :param now: Today.
    :return: The chart, three stacked series.
    """
    starts = month_starts(day=now)
    latest: dict[tuple[str, int], tuple[date, int]] = {}
    rows = db.execute(
        select(UsageDaily.metric, UsageDaily.day, UsageDaily.value).where(
            UsageDaily.group_id == group.id,
            UsageDaily.metric.in_([metric for metric, _ in SET_STATUS]),
            UsageDaily.day >= starts[0],
        )
    )
    for metric, day, value in rows:
        slot = (day.year - starts[0].year) * 12 + day.month - starts[0].month
        known = latest.get((metric, slot))
        if known is None or day > known[0]:
            latest[(metric, slot)] = (day, int(value))
    short, long = month_labels(starts)
    return OverviewChart(
        key="stats.sets",
        title=_("Notensätze nach Status"),
        categories=short,
        details=long,
        series=tuple(
            ChartSeries(
                _(label),
                tuple(latest.get((metric, slot), (now, 0))[1] for slot in range(len(starts))),
            )
            for metric, label in SET_STATUS
        ),
        note=_("Stand am Ende jedes Monats."),
    )


def quota_history(
    db: Session, account_id: uuid.UUID, days: int = 90, day: date | None = None
) -> dict[str, list[tuple[date, int]]]:
    """Reads the quota history of an account: storage, members, groups and import pages.

    :param db: Database session.
    :param account_id: The account.
    :param days: How many days back.
    :param day: Today, by default the current day.
    :return: Per figure the values by day, oldest first.
    """
    since = (day or today()) - timedelta(days=days - 1)
    history: dict[str, list[tuple[date, int]]] = {}
    rows = db.execute(
        select(UsageDaily.metric, UsageDaily.day, UsageDaily.value)
        .where(
            UsageDaily.account_id == account_id,
            UsageDaily.group_id == ACCOUNT_ROW,
            UsageDaily.day >= since,
        )
        .order_by(UsageDaily.day)
    )
    for metric, when, value in rows:
        history.setdefault(metric, []).append((when, int(value)))
    return history


@dataclass(frozen=True)
class AccountRow:
    """One account in the overview of the app admin: figures only, no names of people or titles.

    :param name: Name of the account (the customer).
    :param groups: Number of groups.
    :param figures: Latest snapshot figures summed over the groups.
    :param quota: Latest quota snapshot by name.
    :param modules: Snapshot figures of the modules summed over the groups, one section per
        module that announces figures.
    :param account_id: Id of the account (#970), ``None`` for a row built without one.
    """

    name: str
    groups: int
    figures: dict[str, int]
    quota: dict[str, int]
    modules: list[ModuleFigures] = field(default_factory=list)
    account_id: uuid.UUID | None = None


def overview(db: Session) -> list[AccountRow]:
    """Builds the overview of all accounts for the app admin.

    :param db: Database session.
    :return: One row per account by name, without any title or person.
    """
    rows = []
    for account in db.scalars(select(Account).order_by(Account.name.collate("german"))):
        group_rows = db.execute(
            select(Group.id, Group.enabled_modules).where(Group.account_id == account.id)
        ).all()
        groups = [group_id for group_id, _ in group_rows]
        # Modules none of the groups has on get no section, not even one of zeros
        enabled = {key for _, keys in group_rows for key in keys}
        figures: dict[str, int] = {}
        for group_id in groups:
            latest = db.scalar(
                select(func.max(UsageDaily.day)).where(
                    UsageDaily.group_id == group_id, UsageDaily.metric == "members"
                )
            )
            if latest is None:
                continue
            for metric, value in db.execute(
                select(UsageDaily.metric, UsageDaily.value).where(
                    UsageDaily.group_id == group_id,
                    UsageDaily.day == latest,
                    UsageDaily.metric.in_(snapshot_metrics()),
                )
            ):
                figures[metric] = figures.get(metric, 0) + int(value)
        latest_quota = db.scalar(
            select(func.max(UsageDaily.day)).where(
                UsageDaily.account_id == account.id, UsageDaily.group_id == ACCOUNT_ROW
            )
        )
        quota = (
            dict(
                db.execute(
                    select(UsageDaily.metric, UsageDaily.value).where(
                        UsageDaily.account_id == account.id,
                        UsageDaily.group_id == ACCOUNT_ROW,
                        UsageDaily.day == latest_quota,
                    )
                ).all()
            )
            if latest_quota
            else {}
        )
        sections = [
            ModuleFigures(
                section.key, section.label, [f for f in section.figures if not f.additive]
            )
            for section in module_sections(figures, {}, enabled)
        ]
        rows.append(
            AccountRow(
                account.name,
                len(groups),
                {k: v for k, v in figures.items() if k in GROUP_SNAPSHOT},
                {k: int(v) for k, v in quota.items()},
                [section for section in sections if section.figures],
                account.id,
            )
        )
    return rows


def export_rows(
    db: Session, group_ids: list[uuid.UUID], account_id: uuid.UUID | None = None
) -> list[tuple]:
    """Lists the stored figures for a CSV export.

    :param db: Database session.
    :param group_ids: Groups whose figures are exported.
    :param account_id: Also export the quota history of this account.
    :return: Tuples of group id (``ACCOUNT_ROW`` for the account), day, figure and value.
    """
    statement = select(
        UsageDaily.group_id, UsageDaily.day, UsageDaily.metric, UsageDaily.value
    ).where(UsageDaily.group_id.in_(group_ids))
    if account_id is not None:
        statement = select(
            UsageDaily.group_id, UsageDaily.day, UsageDaily.metric, UsageDaily.value
        ).where(
            (UsageDaily.group_id.in_(group_ids))
            | ((UsageDaily.account_id == account_id) & (UsageDaily.group_id == ACCOUNT_ROW))
        )
    return [tuple(row) for row in db.execute(statement.order_by(UsageDaily.day, UsageDaily.metric))]
