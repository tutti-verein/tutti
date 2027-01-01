# SPDX-License-Identifier: AGPL-3.0-or-later
"""Which period of a fee falls due when (#720).

A fee kind says how often it is due and in which month and on which day. The period a due day pays
for is the part of the calendar year around it: the year, the half-year, the quarter or the month.
So the same fee always has the same periods, whichever run asks, and a period can be charged once.
"""

import calendar
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date

from tutti.i18n import _l
from tutti.models import FeeRhythm, RegisterFeeKind

# Months of a period by rhythm
MONTHS = {
    FeeRhythm.YEARLY: 12,
    FeeRhythm.HALF_YEARLY: 6,
    FeeRhythm.QUARTERLY: 3,
    FeeRhythm.MONTHLY: 1,
}
RHYTHM_LABELS = {
    FeeRhythm.YEARLY: _l("jährlich"),
    FeeRhythm.HALF_YEARLY: _l("halbjährlich"),
    FeeRhythm.QUARTERLY: _l("vierteljährlich"),
    FeeRhythm.MONTHLY: _l("monatlich"),
}


@dataclass(frozen=True)
class Period:
    """A part of a calendar year a fee is charged for."""

    first: date
    last: date


def period_around(day: date, rhythm: FeeRhythm) -> Period:
    """Finds the period a due day belongs to.

    :param day: The due day.
    :param rhythm: How often the fee is due.
    :return: The period.
    """
    months = MONTHS[rhythm]
    start = (day.month - 1) // months * months + 1
    end = start + months - 1
    return Period(
        date(day.year, start, 1), date(day.year, end, calendar.monthrange(day.year, end)[1])
    )


def due_days(kind: RegisterFeeKind, first: date, last: date) -> Iterator[date]:
    """Lists the days a fee falls due.

    :param kind: The fee kind.
    :param first: First day to look at.
    :param last: Last day to look at.
    :return: Days in order, one per period.
    """
    months = MONTHS[kind.rhythm]
    for year in range(first.year, last.year + 1):
        for month in range((kind.due_month - 1) % months + 1, 13, months):
            day = date(year, month, kind.due_day)
            if first <= day <= last:
                yield day


def period_label(first: date | None, last: date | None) -> str:
    """Writes a period so that it means the same in every language.

    :param first: First day, ``None`` for a charge without a period.
    :param last: Last day.
    :return: ``2027``, ``2027/H1``, ``2027/Q1`` or ``01/2027``, empty without a period.
    """
    if first is None or last is None:
        return ""
    months = last.month - first.month + 1
    if months == 12:
        return str(first.year)
    if months == 1:
        return f"{first.month:02d}/{first.year}"
    part = (first.month - 1) // months + 1
    return f"{first.year}/{'H' if months == 6 else 'Q'}{part}"
