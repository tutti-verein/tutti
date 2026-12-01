# SPDX-License-Identifier: AGPL-3.0-or-later
"""Writing the statistics: counting figures as they happen and the nightly snapshot.

``bump`` adds to a counting figure of today. ``snapshot_all`` writes the snapshot figures of every
group and the quota history of every account for one day and folds old days into months.

Modules add figures of their own (``ModuleSpec.stat_figures``): counting figures through ``bump``,
snapshot figures through their ``stat_snapshot``, which runs here every night for the groups that
have the module on. The registry is imported inside the functions, because modules import this
file.
"""

import logging
import uuid
from datetime import date, timedelta

from sqlalchemy import Date, cast, delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.models import (
    Account,
    DownloadDaily,
    Group,
    Membership,
    QuotaMetric,
    ScoreFile,
    ScoreSet,
    ScoreSetStatus,
    Setlist,
    SetlistKind,
    UsageDaily,
)
from tutti.quotas.usage import current
from tutti.stats.figures import StatFigure

logger = logging.getLogger(__name__)

# Account-level figures use this group id, no group has it
ACCOUNT_ROW = uuid.UUID(int=0)

# Figures that are summed over a day, all other figures hold the value of the night
ADDITIVE = (
    "downloads",
    "import_jobs",
    "import_pages",
    "import_wait_seconds",
    "import_run_seconds",
    "import_parts",
    "import_parts_unchanged",
)
GROUP_SNAPSHOT = (
    "sets_complete",
    "sets_incomplete",
    "sets_missing",
    "parts",
    "storage_bytes",
    "setlists",
    "members",
    "active_7",
    "active_30",
)
ACCOUNT_SNAPSHOT = {
    "quota_storage": QuotaMetric.STORAGE,
    "quota_members": QuotaMetric.MEMBERS,
    "quota_groups": QuotaMetric.GROUPS,
    "quota_import_pages": QuotaMetric.IMPORT_PAGES,
}
# Days kept as single rows; older days are folded into one row per month
RETENTION_DAYS = 730


def module_figures() -> list[tuple[str, str, StatFigure]]:
    """Lists the figures all modules announce.

    :return: Triples of module key, module label and figure, in registry order.
    """
    from tutti import modules

    return [
        (module.key, module.label, figure)
        for module in modules.MODULES
        for figure in module.stat_figures
    ]


def additive_metrics() -> set[str]:
    """Names of all counting figures: those of the core and of the modules.

    :return: The names.
    """
    return set(ADDITIVE) | {figure.key for _, _, figure in module_figures() if figure.additive}


def snapshot_metrics() -> set[str]:
    """Names of all snapshot figures of a group: those of the core and of the modules.

    :return: The names.
    """
    return set(GROUP_SNAPSHOT) | {
        figure.key for _, _, figure in module_figures() if not figure.additive
    }


def bump(
    db: Session,
    account_id: uuid.UUID,
    group_id: uuid.UUID,
    metric: str,
    amount: int = 1,
    *,
    day: date | None = None,
) -> None:
    """Adds to a counting figure of a day.

    :param db: Database session, the caller commits.
    :param account_id: Account of the group.
    :param group_id: The group.
    :param metric: One of ``ADDITIVE`` or a counting figure of a module.
    :param amount: How much to add.
    :param day: The day, today by default.
    """
    when = day or today()
    statement = insert(UsageDaily).values(
        account_id=account_id, group_id=group_id, day=when, metric=metric, value=amount
    )
    db.execute(
        statement.on_conflict_do_update(
            index_elements=["account_id", "group_id", "day", "metric"],
            set_={"value": UsageDaily.value + amount},
        )
    )


def count_download(db: Session, group: Group, score_set_id: uuid.UUID | None) -> None:
    """Counts one download, for the group and, when known, for its score set.

    Only the counters change; who downloaded is not stored.

    :param db: Database session, the caller commits.
    :param group: Group the download belongs to.
    :param score_set_id: Score set that was downloaded, ``None`` for a merged folder.
    """
    bump(db, group.account_id, group.id, "downloads")
    if score_set_id is not None:
        statement = insert(DownloadDaily).values(
            group_id=group.id, score_set_id=score_set_id, day=today(), count=1
        )
        db.execute(
            statement.on_conflict_do_update(
                index_elements=["group_id", "score_set_id", "day"],
                set_={"count": DownloadDaily.count + 1},
            )
        )


def set_value(
    db: Session, account_id: uuid.UUID, group_id: uuid.UUID, day: date, metric: str, value: int
) -> None:
    """Writes a snapshot figure of a day, replacing an earlier value of the same day.

    :param db: Database session, the caller commits.
    :param account_id: Account of the group.
    :param group_id: The group, or ``ACCOUNT_ROW``.
    :param day: The day.
    :param metric: Name of the figure.
    :param value: Its value.
    """
    statement = insert(UsageDaily).values(
        account_id=account_id, group_id=group_id, day=day, metric=metric, value=value
    )
    db.execute(
        statement.on_conflict_do_update(
            index_elements=["account_id", "group_id", "day", "metric"], set_={"value": value}
        )
    )


def snapshot_group(db: Session, group: Group, day: date) -> None:
    """Writes the snapshot figures of one group.

    :param db: Database session, the caller commits.
    :param group: The group.
    :param day: The day the figures are for.
    """
    status_counts = dict(
        db.execute(
            select(ScoreSet.status, func.count())
            .where(ScoreSet.group_id == group.id)
            .group_by(ScoreSet.status)
        ).all()
    )
    parts, storage = db.execute(
        select(func.count(ScoreFile.id), func.coalesce(func.sum(ScoreFile.size_bytes), 0))
        .join(ScoreSet, ScoreSet.id == ScoreFile.score_set_id)
        .where(ScoreSet.group_id == group.id)
    ).one()
    members = db.scalar(
        select(func.count()).select_from(Membership).where(Membership.group_id == group.id)
    )
    seen = Membership.last_seen_on

    def active(days: int) -> int:
        return (
            db.scalar(
                select(func.count())
                .select_from(Membership)
                .where(Membership.group_id == group.id, seen >= day - timedelta(days=days - 1))
            )
            or 0
        )

    values = {
        "sets_complete": status_counts.get(ScoreSetStatus.COMPLETE, 0),
        "sets_incomplete": status_counts.get(ScoreSetStatus.INCOMPLETE, 0),
        "sets_missing": status_counts.get(ScoreSetStatus.MISSING, 0),
        "parts": parts,
        "storage_bytes": int(storage),
        # Repertoire folders (#408) are no event, like on the start page of the module
        "setlists": db.scalar(
            select(func.count())
            .select_from(Setlist)
            .where(Setlist.group_id == group.id, Setlist.kind != SetlistKind.REPERTOIRE)
        )
        or 0,
        "members": members or 0,
        "active_7": active(7),
        "active_30": active(30),
    }
    for metric, value in values.items():
        set_value(db, group.account_id, group.id, day, metric, int(value))
    snapshot_modules(db, group, day)


def snapshot_modules(db: Session, group: Group, day: date) -> None:
    """Writes the snapshot figures of the modules a group has on.

    Each module runs in a savepoint: a module that fails or returns a figure it did not announce
    is logged and skipped, the figures of the core and of the other modules are still written.
    A module that is off writes nothing, its older values stay.

    :param db: Database session, the caller commits.
    :param group: The group.
    :param day: The day the figures are for.
    """
    from tutti import modules

    for module in modules.enabled_modules(group):
        if module.stat_snapshot is None:
            continue
        announced = {figure.key for figure in module.stat_figures if not figure.additive}
        try:
            with db.begin_nested():
                for metric, value in module.stat_snapshot(db, group).items():
                    if metric not in announced:
                        raise ValueError(f"figure {metric!r} is not announced")
                    set_value(db, group.account_id, group.id, day, metric, int(value))
        except Exception:
            logger.exception(
                "Statistics snapshot of module %s failed for group %s", module.key, group.id
            )


def snapshot_account(db: Session, account: Account, day: date) -> None:
    """Writes the quota history figures of one account.

    :param db: Database session, the caller commits.
    :param account: The account.
    :param day: The day the figures are for.
    """
    for name, metric in ACCOUNT_SNAPSHOT.items():
        set_value(db, account.id, ACCOUNT_ROW, day, name, current(db, account.id, metric))


def compact(db: Session, day: date) -> None:
    """Folds days older than the retention into one row per month.

    Counting figures are summed, snapshot figures keep the value of the last day of the month.

    :param db: Database session, the caller commits.
    :param day: Today; days before ``day - RETENTION_DAYS`` are folded.
    """
    cutoff = day - timedelta(days=RETENTION_DAYS)
    month = cast(func.date_trunc("month", UsageDaily.day), Date)
    old = select(
        UsageDaily.account_id,
        UsageDaily.group_id,
        month.label("month"),
        UsageDaily.metric,
        UsageDaily.day,
        UsageDaily.value,
    ).where(UsageDaily.day < cutoff)
    additive = additive_metrics()
    folded: dict[tuple, int] = {}
    last_day: dict[tuple, date] = {}
    for account_id, group_id, first, metric, when, value in db.execute(old):
        key = (account_id, group_id, first, metric)
        if metric in additive:
            folded[key] = folded.get(key, 0) + value
        elif key not in last_day or when >= last_day[key]:
            last_day[key] = when
            folded[key] = value
    # Download counters per score set are only read for 30 days; a year is more than enough
    db.execute(delete(DownloadDaily).where(DownloadDaily.day < day - timedelta(days=365)))
    if not folded:
        return
    db.execute(delete(UsageDaily).where(UsageDaily.day < cutoff))
    for (account_id, group_id, first, metric), value in folded.items():
        set_value(db, account_id, group_id, first, metric, value)


def snapshot_all(db: Session, day: date | None = None) -> None:
    """Writes tonight's figures for every group and account and folds old days.

    :param db: Database session, committed here.
    :param day: The day to write, today by default.
    """
    when = day or today()
    for group in db.scalars(select(Group)).all():
        snapshot_group(db, group, when)
    for account in db.scalars(select(Account)).all():
        snapshot_account(db, account, when)
    compact(db, when)
    db.commit()
