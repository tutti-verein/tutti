# SPDX-License-Identifier: AGPL-3.0-or-later
"""Years of active membership of a person (#712): the time that counts for the honours.

The honours of a club go by how long somebody was a member. A member may hold several statuses at
once, take a break (gap between two periods) or change from one status to the next, so the years
are not simply "today minus entry". Only status periods with ``counts_for_honours`` count, never
one of a status that ends the membership ("Ausgetreten", "Verstorben"), whatever its flag; their
days are merged so that overlapping or touching periods count once and a gap counts not at all.

Decision on the unit (#712): the result is a number of **days** (every day of a period counts,
both end days included) and, for display, the years with **one decimal** (days / 365.25, rounded).
Calendar months of a split history are not unique, so no "years and months" are offered. A period
that has not ended counts up to the day asked for, a period that starts later does not count yet.
A period without a start day (#722) adds nothing, its length is unknown: the result is then
``incomplete``, and the person has no anniversary in the lists, it would be too low.
Nothing here writes to the database.

The start page and the lists show anniversaries by the same rule (#1069): ``counted_since`` moves
the running membership back by the earlier ones, so a break does not count there either.
"""

import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.models import RegisterStatusPeriod, RegisterValue
from tutti.modules.mitglieder.register import LEFT, meaning_not_in

# Mean length of a year in days (Gregorian rule of leap years rounded to a quarter day)
DAYS_PER_YEAR = 365.25


@dataclass(frozen=True)
class ActiveYears:
    """The counting time of a person on a day.

    :param since: Start of the first counting period, ``None`` when nothing counts yet.
    :param total_days: Days that count, gaps and overlaps taken out.
    :param incomplete: Whether a counting period has no start day, so the person has more time than
        ``total_days`` says (#722).
    :param whole_years: Calendar years completed within the single runs. How many days a year has
        depends on when it was, so a run that ended long ago is not measured by later leap days
        (#1441).
    :param rest_days: The days of the runs beyond those years, ``None`` when only ``total_days`` is
        known.
    """

    since: date | None
    total_days: int
    incomplete: bool = False
    whole_years: int = field(default=0, compare=False)
    rest_days: int | None = field(default=None, compare=False)

    @property
    def total_years(self) -> float:
        """Gives the counting time in years with one decimal.

        :return: ``total_days`` divided by ``DAYS_PER_YEAR``, rounded to one decimal.
        """
        return round(self.total_days / DAYS_PER_YEAR, 1)


Span = tuple[date, date | None]


def yearly_day(origin: date, year: int) -> date:
    """Finds the day a yearly date falls on in a year.

    :param origin: The original date (birth, wedding or entry).
    :param year: The year.
    :return: Same day and month; 29 February falls on 28 February in other years, as for the
        birthdays of the committee.
    """
    try:
        return origin.replace(year=year)
    except ValueError:
        return date(year, 2, 28)


def yearly_days(origin: date, first: date, last: date) -> list[date]:
    """Finds the days of a yearly date inside a period.

    :param origin: The original date.
    :param first: First day of the period, included.
    :param last: Last day, included.
    :return: One day per year in which it falls inside.
    """
    days = (yearly_day(origin, year) for year in range(first.year, last.year + 1))
    return [day for day in days if first <= day <= last]


def _runs(spans: Iterable[Span], on: date) -> list[tuple[date, date]]:
    """Joins periods that overlap or follow each other without a gap, up to a day.

    :param spans: ``(valid_from, valid_to)`` of the periods, ``None`` for an open end.
    :param on: The day open periods run to; later starts and ends are ignored.
    :return: First and last day of the joined periods in their order.
    """
    merged: list[tuple[date, date]] = []
    clipped = ((start, min(end or on, on)) for start, end in spans if start <= on)
    for start, end in sorted(clipped):
        # A period that starts the day after the previous one ended continues it without a gap
        if merged and start <= merged[-1][1] + timedelta(days=1):
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _whole_years(start: date, end: date) -> tuple[int, int]:
    """Splits a run into the calendar years it completed and the days beyond them.

    :param start: First day.
    :param end: Last day, included.
    :return: Years and days: 1 January 1997 to 31 December 2011 gives 15 and 0.
    """
    after = end + timedelta(days=1)
    years = after.year - start.year
    years -= yearly_day(start, after.year) > after
    return years, (after - yearly_day(start, start.year + years)).days


def counted_since(spans: Iterable[Span], on: date) -> date | None:
    """Gives the day a running membership counts from, earlier ones added and breaks left out.

    Ten years, a break of any length and a new entry on 1 March 2020 count from 1 March 2010.

    :param spans: ``(valid_from, valid_to)`` of the counting periods.
    :param on: The day asked for.
    :return: The day, ``None`` when nobody is a member on ``on``.
    """
    runs = _runs(spans, on)
    if not runs or runs[-1][1] < on:
        return None
    since = runs[-1][0]
    for start, end in runs[:-1]:
        years, days = _whole_years(start, end)
        since -= timedelta(days=days)
        since = yearly_day(since, since.year - years)
    return since


def anniversaries(
    spans: Sequence[Span], first: date, last: date, step: int
) -> list[tuple[date, int]]:
    """Lists the round anniversaries of a membership inside a period.

    :param spans: ``(valid_from, valid_to)`` of the counting periods.
    :param first: First day, included.
    :param last: Last day, included.
    :param step: Every this many years.
    :return: Day and years of membership. Nobody has one during a break.
    """
    found = []
    # Within a period the membership may start again, so every beginning in it is looked at too
    for on in sorted({last, *(end for _start, end in spans if end and first <= end < last)}):
        since = counted_since(spans, on)
        for day in yearly_days(since, first, on) if since is not None else []:
            years = day.year - since.year
            if years > 0 and years % step == 0 and counted_since(spans, day) == since:
                found.append((day, years))
    return sorted(set(found))


def counting_spans(db: Session, person_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, list[Span]]:
    """Loads the periods that count for the honours of some people with one query.

    :param db: Database session.
    :param person_ids: The people.
    :return: ``(valid_from, valid_to)`` of their counting status periods by person. The time of
        a status that ends the membership is a break, although its flag is on by default (#1069).
        A period without a start day adds nothing: nobody knows how long it was (#722).
    """
    spans: dict[uuid.UUID, list[Span]] = defaultdict(list)
    if person_ids:
        for person_id, start, end in db.execute(
            select(
                RegisterStatusPeriod.person_id,
                RegisterStatusPeriod.valid_from,
                RegisterStatusPeriod.valid_to,
            )
            .join(RegisterValue, RegisterValue.id == RegisterStatusPeriod.value_id)
            .where(
                RegisterStatusPeriod.person_id.in_(person_ids),
                RegisterStatusPeriod.valid_from.is_not(None),
                RegisterStatusPeriod.counts_for_honours.is_(True),
                meaning_not_in(LEFT),
            )
        ):
            spans[person_id].append((start, end))
    return spans


def unknown_starts(db: Session, person_ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
    """Finds the people with a counting period of which nobody knows the start day.

    :param db: Database session.
    :param person_ids: The people to look at.
    :return: The ids of those whose counted time is too low.
    """
    if not person_ids:
        return set()
    return set(
        db.scalars(
            select(RegisterStatusPeriod.person_id)
            .join(RegisterValue, RegisterValue.id == RegisterStatusPeriod.value_id)
            .where(
                RegisterStatusPeriod.person_id.in_(person_ids),
                RegisterStatusPeriod.valid_from.is_(None),
                RegisterStatusPeriod.counts_for_honours.is_(True),
                meaning_not_in(LEFT),
            )
        )
    )


def anniversary_spans(db: Session, person_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, list[Span]]:
    """Loads the counting periods of the people whose anniversaries can be told.

    :param db: Database session.
    :param person_ids: The people.
    :return: As ``counting_spans``, without the people of ``unknown_starts``.
    """
    unknown = unknown_starts(db, person_ids)
    return counting_spans(db, [each for each in person_ids if each not in unknown])


def years_of(spans: Iterable[Span], on: date) -> ActiveYears:
    """Merges periods and counts their days up to a day.

    :param spans: ``(valid_from, valid_to)`` of the counting periods, ``None`` for an open end.
    :param on: The day up to which open periods count; later starts and ends are ignored.
    :return: First start and the number of days in the union of all periods.
    """
    runs = _runs(spans, on)
    if not runs:
        return ActiveYears(None, 0)
    split = [_whole_years(start, end) for start, end in runs]
    return ActiveYears(
        runs[0][0],
        sum((end - start).days + 1 for start, end in runs),
        whole_years=sum(years for years, _days in split),
        rest_days=sum(days for _years, days in split),
    )


def active_years_by_person(
    db: Session, person_ids: Sequence[uuid.UUID], on: date
) -> dict[uuid.UUID, ActiveYears]:
    """Counts the time towards the honours up to a day for some people with two queries.

    :param db: Database session.
    :param person_ids: The people.
    :param on: The day up to which open periods count.
    :return: As ``active_years`` for each of the people.
    """
    spans = counting_spans(db, person_ids)
    unknown = unknown_starts(db, person_ids)
    return {
        person_id: replace(years_of(spans.get(person_id, []), on), incomplete=person_id in unknown)
        for person_id in person_ids
    }


def active_years(db: Session, person_id: uuid.UUID, on: date | None = None) -> ActiveYears:
    """Counts the time a person counts towards the honours up to a day.

    :param db: Database session.
    :param person_id: Id of the person.
    :param on: The day, today (``clock.today()``) when left out.
    :return: ``since`` and the days (and years) of all status periods with
        ``counts_for_honours`` but the leaving ones, overlaps counted once and gaps left out;
        ``incomplete`` when one of them has no start day.
    """
    return active_years_by_person(db, [person_id], on or today())[person_id]
