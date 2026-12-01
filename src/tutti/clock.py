# SPDX-License-Identifier: AGPL-3.0-or-later
"""The local time zone of the installation, the one source of "today" in app and tests (#307).

A day value (retired on, issued on, next inspection, the day of a statistic, the month of a
quota, the last day of a shared setlist link) is the local day of the club, not the day in UTC:
retiring an item at 00:30 must not give it the day before. Timestamps shown on pages are local
times as well. The local zone is the one of the process, set with ``TZ`` (``.env.example``, the
image has the zone data); without ``TZ`` it is UTC. Timestamps are stored in UTC
(``models.base.utc_now``), only days and what people read are local.

Code never calls ``date.today()``, ``datetime.now()``, ``datetime.now(UTC).date()``,
``.astimezone(UTC).date()`` or a fixed ``ZoneInfo`` for this, and templates format timestamps
only with the filters ``date_de`` and ``datetime_de``; ``tests/test_clock.py`` looks for both.
"""

from datetime import date, datetime, time


def today() -> date:
    """Returns today in the local time zone of the installation (``TZ``).

    :return: The date.
    """
    return datetime.now().astimezone().date()


def now() -> datetime:
    """Returns the current moment in the local time zone, e.g. for "at 3 at night".

    :return: Timezone-aware timestamp; store ``models.base.utc_now`` instead.
    """
    return datetime.now().astimezone()


def to_local(value: datetime) -> datetime:
    """Converts a timestamp to the local time zone, with daylight saving time of that moment.

    :param value: Timezone-aware timestamp, usually UTC from the database.
    :return: The same moment in local time.
    """
    return value.astimezone()


def end_of_day(day: date) -> datetime:
    """Returns the last moment of a local day, e.g. for a link valid through that day.

    :param day: The local day.
    :return: Timezone-aware timestamp of 23:59:59.999999 local time.
    """
    return datetime.combine(day, time.max).astimezone()
