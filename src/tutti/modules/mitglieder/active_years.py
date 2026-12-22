# SPDX-License-Identifier: AGPL-3.0-or-later
"""Years of active membership of a person (#712): the time that counts for the honours.

The honours of a club go by how long somebody was a member. A member may hold several statuses at
once, take a break (gap between two periods) or change from one status to the next, so the years
are not simply "today minus entry". Only status periods with ``counts_for_honours`` count; their
days are merged so that overlapping or touching periods count once and a gap counts not at all.

Decision on the unit (#712): the result is a number of **days** (every day of a period counts,
both end days included) and, for display, the years with **one decimal** (days / 365.25, rounded).
Calendar months of a split history are not unique, so no "years and months" are offered. A period
that has not ended counts up to the day asked for, a period that starts later does not count yet.
Nothing here writes to the database.
"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.models import RegisterStatusPeriod

# Mean length of a year in days (Gregorian rule of leap years rounded to a quarter day)
DAYS_PER_YEAR = 365.25


@dataclass(frozen=True)
class ActiveYears:
    """The counting time of a person on a day.

    :param since: Start of the first counting period, ``None`` when nothing counts yet.
    :param total_days: Days that count, gaps and overlaps taken out.
    """

    since: date | None
    total_days: int

    @property
    def total_years(self) -> float:
        """Gives the counting time in years with one decimal.

        :return: ``total_days`` divided by ``DAYS_PER_YEAR``, rounded to one decimal.
        """
        return round(self.total_days / DAYS_PER_YEAR, 1)


def years_of(spans: Iterable[tuple[date, date | None]], on: date) -> ActiveYears:
    """Merges periods and counts their days up to a day.

    :param spans: ``(valid_from, valid_to)`` of the counting periods, ``None`` for an open end.
    :param on: The day up to which open periods count; later starts and ends are ignored.
    :return: First start and the number of days in the union of all periods.
    """
    clipped = sorted(
        (start, min(end or on, on)) for start, end in spans if start <= on and (end or on) >= start
    )
    if not clipped:
        return ActiveYears(None, 0)
    total = 0
    run_start, run_end = clipped[0]
    for start, end in clipped[1:]:
        # A period that starts the day after the previous one ended continues it without a gap
        if start <= run_end + timedelta(days=1):
            run_end = max(run_end, end)
            continue
        total += (run_end - run_start).days + 1
        run_start, run_end = start, end
    total += (run_end - run_start).days + 1
    return ActiveYears(clipped[0][0], total)


def active_years(db: Session, person_id: uuid.UUID, on: date | None = None) -> ActiveYears:
    """Counts the time a person counts towards the honours up to a day.

    :param db: Database session.
    :param person_id: Id of the person.
    :param on: The day, today (``clock.today()``) when left out.
    :return: ``since`` and the days (and years) of all status periods with
        ``counts_for_honours``, overlaps counted once and gaps left out.
    """
    day = on or today()
    rows = db.execute(
        select(RegisterStatusPeriod.valid_from, RegisterStatusPeriod.valid_to).where(
            RegisterStatusPeriod.person_id == person_id,
            RegisterStatusPeriod.counts_for_honours.is_(True),
            RegisterStatusPeriod.valid_from <= day,
        )
    )
    return years_of(((start, end) for start, end in rows), day)
