# SPDX-License-Identifier: AGPL-3.0-or-later
"""A few weeks of statistics for the demo: page, CSV and quota history get a course to show.

The app writes its figures night by night (``stats.daily``); a fresh demo would show a single
day. Here tonight's snapshot is written for every group and account, then copied to one day per
week back to ``WEEKS`` weeks ago and one day per month back to ``MONTHS`` months ago (the chart of
the score sets by month, #373), a little smaller the further back, as if the group had grown.
Downloads are counted for every day, more on the rehearsal evening. All of it is invented.
"""

import random
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.models import Account, DownloadDaily, Group, ScoreSet, UsageDaily
from tutti.stats.daily import (
    ACCOUNT_ROW,
    ACCOUNT_SNAPSHOT,
    bump,
    snapshot_account,
    snapshot_group,
    snapshot_metrics,
)

WEEKS = 8
MONTHS = 12
# Weekday of the rehearsal (Thursday), most downloads happen the evening before and on it
REHEARSAL_DAY = 3


def seed_downloads(db: Session, group: Group, rng: random.Random) -> None:
    """Counts invented downloads for the past weeks, in total and per score set.

    :param db: Database session, the caller commits.
    :param group: The demo group.
    :param rng: Random numbers of this group.
    """
    score_set_ids = list(db.scalars(select(ScoreSet.id).where(ScoreSet.group_id == group.id)))
    start = today() - timedelta(weeks=WEEKS)
    for offset in range(WEEKS * 7):
        day = start + timedelta(days=offset)
        busy = day.weekday() in (REHEARSAL_DAY - 1, REHEARSAL_DAY)
        amount = rng.randint(4, 14) if busy else rng.randint(0, 3)
        if not amount:
            continue
        bump(db, group.account_id, group.id, "downloads", amount, day=day)
        if score_set_ids:
            chosen = rng.choice(score_set_ids)
            db.execute(
                pg_insert(DownloadDaily)
                .values(group_id=group.id, score_set_id=chosen, day=day, count=amount)
                .on_conflict_do_nothing()
            )


def seed_history(db: Session, groups: list[Group]) -> None:
    """Writes tonight's snapshot and a smaller copy of it for each of the past weeks.

    :param db: Database session, the caller commits.
    :param groups: The demo groups created in this run.
    """
    now = today()
    for group in groups:
        snapshot_group(db, group, now)
    account_ids = {group.account_id for group in groups}
    for account in db.scalars(select(Account).where(Account.id.in_(account_ids))):
        snapshot_account(db, account, now)
    db.flush()
    rows = db.execute(
        select(UsageDaily.account_id, UsageDaily.group_id, UsageDaily.metric, UsageDaily.value)
        .where(UsageDaily.day == now, UsageDaily.account_id.in_(account_ids))
        .where(UsageDaily.group_id.in_([group.id for group in groups] + [ACCOUNT_ROW]))
        .where(UsageDaily.metric.in_(snapshot_metrics() | set(ACCOUNT_SNAPSHOT)))
    ).all()
    past = []
    # Weekly for the recent weeks, then the last day of each older month, so every month of
    # the chart has a value; the share shrinks by the age in days
    days = [7 * week for week in range(1, WEEKS + 1)]
    first = now.replace(day=1)
    for _ in range(1, MONTHS):
        last_of_month = first - timedelta(days=1)
        first = last_of_month.replace(day=1)
        age = (now - last_of_month).days
        if age > days[WEEKS - 1]:
            days.append(age)
    oldest = days[-1]
    for age in days:
        share = 1 - age / (oldest * 2)
        for account_id, group_id, metric, value in rows:
            past.append(
                {
                    "account_id": account_id,
                    "group_id": group_id,
                    "day": now - timedelta(days=age),
                    "metric": metric,
                    "value": round(value * share),
                }
            )
    if past:
        # An account seen in an earlier run keeps the days it has already
        db.execute(pg_insert(UsageDaily).values(past).on_conflict_do_nothing())
