# SPDX-License-Identifier: AGPL-3.0-or-later
"""Counting and checking: bookings on the counters of an account and the limit check.

Bookings (``book``) never refuse anything: they follow what happens (a file is stored, a file is
deleted) and are written by the mapper events in ``events`` as well as by explicit calls. The
check (``ensure_room``) runs before an action that adds load and refuses it once an account has
reached a limit. It locks the counter row, so parallel uploads of one account queue up and cannot
all pass at once. A single action that crosses the limit is still accepted (courtesy), the next
one is refused. Reading, deleting and exporting are never limited.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy import Connection, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from tutti.change_seq import lock_groups
from tutti.clock import today as local_today
from tutti.config import Settings
from tutti.i18n import N_, _
from tutti.models import (
    Account,
    AccountUsage,
    Group,
    Membership,
    QuotaMetric,
    UsageEvent,
)
from tutti.quotas.entitlements import WARN_AT_PERCENT, entitlements_for, limits_enforced

# Counters that are not monthly use this period
ALWAYS = date(1970, 1, 1)
MONTHLY = {QuotaMetric.IMPORT_PAGES, QuotaMetric.VISION_PAGES}
# Counters computed from the tables when asked; the stored value is refreshed by the nightly job
LIVE = {QuotaMetric.MEMBERS, QuotaMetric.GROUPS}


class QuotaExceededError(Exception):
    """An action was refused because the account reached a limit.

    :param metric: The counter that is full.
    :param limit: Its limit.
    :param used: Its current value.
    """

    api_code = "quota_exceeded"

    def __init__(self, metric: QuotaMetric, limit: int, used: int) -> None:
        """Stores what is full and builds the German message.

        :param metric: The counter that is full.
        :param limit: Its limit.
        :param used: Its current value.
        """
        self.message = _(MESSAGES[metric])
        super().__init__(self.message)
        self.metric = metric
        self.limit = limit
        self.used = used


MESSAGES = {
    QuotaMetric.STORAGE: N_("Der Speicher des Kontos ist voll."),
    QuotaMetric.MEMBERS: N_("Das Konto hat die Höchstzahl an Mitgliedern erreicht."),
    QuotaMetric.GROUPS: N_("Das Konto hat die Höchstzahl an Gruppen erreicht."),
    QuotaMetric.IMPORT_PAGES: N_("Die Importseiten dieses Monats sind aufgebraucht."),
    QuotaMetric.VISION_PAGES: N_("Die Seiten für die Bildanalyse dieses Monats sind aufgebraucht."),
}


def period_for(metric: QuotaMetric, today: date | None = None) -> date:
    """Returns the period row a metric is booked on.

    :param metric: The counter.
    :param today: Day to use, today by default.
    :return: First day of the month for monthly counters, a fixed day otherwise.
    """
    if metric not in MONTHLY:
        return ALWAYS
    day = today or local_today()
    return day.replace(day=1)


def book_on(
    connection: Connection,
    account_id: uuid.UUID,
    metric: QuotaMetric,
    delta: int,
    *,
    group_id: uuid.UUID | None = None,
    ref: str | None = None,
) -> None:
    """Books a change on a counter with plain SQL, usable inside mapper events.

    :param connection: Connection of the running transaction.
    :param account_id: The account.
    :param metric: The counter.
    :param delta: Change, negative to give back.
    :param group_id: Group the booking belongs to, for the statistics.
    :param ref: Object that caused it, for the record.
    """
    now = datetime.now(UTC)
    statement = insert(AccountUsage).values(
        account_id=account_id,
        metric=metric.value,
        period=period_for(metric),
        value=delta,
        updated_at=now,
    )
    connection.execute(
        statement.on_conflict_do_update(
            index_elements=["account_id", "metric", "period"],
            set_={"value": AccountUsage.value + delta, "updated_at": now},
        )
    )
    connection.execute(
        insert(UsageEvent).values(
            id=uuid.uuid4(),
            account_id=account_id,
            group_id=group_id,
            metric=metric.value,
            delta=delta,
            ref=ref,
            at=now,
        )
    )


def book(
    db: Session,
    account_id: uuid.UUID,
    metric: QuotaMetric,
    delta: int,
    *,
    group_id: uuid.UUID | None = None,
    ref: str | None = None,
) -> None:
    """Books a change on a counter.

    :param db: Database session, the caller commits.
    :param account_id: The account.
    :param metric: The counter.
    :param delta: Change, negative to give back.
    :param group_id: Group the booking belongs to, for the statistics.
    :param ref: Object that caused it, for the record.
    """
    book_on(db.connection(), account_id, metric, delta, group_id=group_id, ref=ref)


def lock_counter(db: Session, account_id: uuid.UUID, metric: QuotaMetric) -> None:
    """Creates the row of a counter if it is missing and locks it until the transaction ends.

    :param db: Database session in the transaction that needs a stable value.
    :param account_id: The account.
    :param metric: The counter.
    """
    period = period_for(metric)
    db.execute(
        insert(AccountUsage)
        .values(
            account_id=account_id,
            metric=metric.value,
            period=period,
            value=0,
            updated_at=datetime.now(UTC),
        )
        .on_conflict_do_nothing()
    )
    db.execute(
        select(AccountUsage.value)
        .where(
            AccountUsage.account_id == account_id,
            AccountUsage.metric == metric.value,
            AccountUsage.period == period,
        )
        .with_for_update()
    )


def current(db: Session, account_id: uuid.UUID, metric: QuotaMetric) -> int:
    """Returns the current value of a counter.

    :param db: Database session.
    :param account_id: The account.
    :param metric: The counter.
    :return: Members and groups are counted from the tables, the rest read from the counter.
    """
    if metric == QuotaMetric.MEMBERS:
        return (
            db.scalar(
                select(func.count(func.distinct(Membership.user_id)))
                .join(Group, Group.id == Membership.group_id)
                .where(Group.account_id == account_id)
            )
            or 0
        )
    if metric == QuotaMetric.GROUPS:
        return (
            db.scalar(select(func.count()).select_from(Group).where(Group.account_id == account_id))
            or 0
        )
    return (
        db.scalar(
            select(AccountUsage.value).where(
                AccountUsage.account_id == account_id,
                AccountUsage.metric == metric.value,
                AccountUsage.period == period_for(metric),
            )
        )
        or 0
    )


def ensure_room(
    db: Session,
    settings: Settings,
    account_id: uuid.UUID,
    metric: QuotaMetric,
    group_id: uuid.UUID | None = None,
    *,
    lock: bool = True,
) -> None:
    """Refuses an action once the account has reached the limit of a counter.

    Does nothing without ``QUOTAS_ENABLED`` (outside the demo) or without a limit. The counter
    row is locked until the end of the transaction, so parallel actions of one account pass the
    check one by one.

    :param db: Database session in the transaction of the action.
    :param settings: App settings.
    :param account_id: The account.
    :param metric: The counter the action adds to.
    :param group_id: Group the action goes on to change. It is locked before the counter, as whoever
        deletes a file of it does (#1085); without a limit nothing is locked. ``None`` when the
        caller holds the group already or changes none.
    :param lock: ``False`` only looks, before a file is prepared; the check that counts follows
        with the lock.
    :raises QuotaExceededError: when the counter has already reached its limit.
    """
    if not limits_enforced(settings):
        return
    limit = entitlements_for(settings).limits_for(db, account_id).limit(metric)
    if limit is None:
        return
    if lock:
        if group_id is not None:
            lock_groups(db, [group_id])
        if metric in LIVE:
            # Members and groups are counted from the tables, so the account row is the lock:
            # parallel joins or new groups of one account queue up here and see each other's result.
            # In full, not FOR NO KEY UPDATE: a group that moves in or an import takes no such
            # lock, it only refers to the account. Waiting for that reference is what counts it
            db.execute(select(Account.id).where(Account.id == account_id).with_for_update())
        else:
            lock_counter(db, account_id, metric)
    used = current(db, account_id, metric)
    if used >= limit:
        raise QuotaExceededError(metric, limit, used)


def remaining(
    db: Session, settings: Settings, account_id: uuid.UUID, metric: QuotaMetric
) -> int | None:
    """Tells how much of a counter is left, for jobs that count their own calls.

    :param db: Database session.
    :param settings: App settings.
    :param account_id: The account.
    :param metric: The counter.
    :return: The amount left (never below zero), ``None`` for unlimited or without quotas.
    """
    if not limits_enforced(settings):
        return None
    limit = entitlements_for(settings).limits_for(db, account_id).limit(metric)
    if limit is None:
        return None
    return max(0, limit - current(db, account_id, metric))


@dataclass(frozen=True)
class UsageLine:
    """One counter of an account with its limit, for the pages and the API.

    :param metric: The counter.
    :param used: Current value.
    :param limit: Limit, ``None`` for unlimited.
    """

    metric: QuotaMetric
    used: int
    limit: int | None

    @property
    def percent(self) -> int | None:
        """Share of the limit that is used.

        :return: Percent, ``None`` without a limit.
        """
        if not self.limit:
            return None
        return int(self.used * 100 / self.limit)

    @property
    def level(self) -> str:
        """Names how full the counter is.

        :return: ``full`` at 100 percent, ``warning`` from 80 percent, else ``ok``.
        """
        percent = self.percent
        if percent is None:
            return "ok"
        if percent >= 100:
            return "full"
        return "warning" if percent >= WARN_AT_PERCENT else "ok"


def usage_of(db: Session, settings: Settings, account_id: uuid.UUID) -> list[UsageLine]:
    """Lists all counters of an account with their limits.

    :param db: Database session.
    :param settings: App settings, the limits only count with ``QUOTAS_ENABLED``.
    :param account_id: The account.
    :return: One line per counter, in a fixed order.
    """
    limits = entitlements_for(settings).limits_for(db, account_id)
    return [
        UsageLine(metric, current(db, account_id, metric), limits.limit(metric))
        for metric in QuotaMetric
    ]
