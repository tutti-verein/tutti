# SPDX-License-Identifier: AGPL-3.0-or-later
"""Days on which banks move money in euros (#720).

A direct debit is only due on a day the TARGET system of the central banks is open: Monday to
Friday except 1 January, Good Friday, Easter Monday, 1 May, 25 and 26 December. Holidays of a
country or a federal state do not count.
"""

from datetime import date, timedelta

# Month and day of the fixed holidays
_FIXED = frozenset({(1, 1), (5, 1), (12, 25), (12, 26)})


def easter_sunday(year: int) -> date:
    """Computes Easter Sunday of the Gregorian calendar.

    :param year: The year.
    :return: The day.
    """
    golden = year % 19
    century, rest = divmod(year, 100)
    leap_centuries, leap_rest = divmod(century, 4)
    correction = (8 * century + 13) // 25
    epact = (19 * golden + century - leap_centuries - correction + 15) % 30
    leaps, leap_years = divmod(rest, 4)
    weekday = (32 + 2 * leap_rest + 2 * leaps - epact - leap_years) % 7
    shift = (golden + 11 * epact + 22 * weekday) // 451
    month, day = divmod(epact + weekday - 7 * shift + 114, 31)
    return date(year, month, day + 1)


def is_bank_day(day: date) -> bool:
    """Tells whether banks move money on a day.

    :param day: The day.
    :return: ``True`` when TARGET is open.
    """
    if day.weekday() >= 5 or (day.month, day.day) in _FIXED:
        return False
    easter = easter_sunday(day.year)
    return day not in (easter - timedelta(days=2), easter + timedelta(days=1))


def next_bank_day(day: date) -> date:
    """Finds the first bank day from a day on.

    :param day: The day.
    :return: The same day when it is one.
    """
    while not is_bank_day(day):
        day += timedelta(days=1)
    return day


def add_bank_days(day: date, count: int) -> date:
    """Counts bank days forward.

    :param day: Start, itself not counted.
    :param count: How many bank days.
    :return: The last one counted.
    """
    for _index in range(count):
        day = next_bank_day(day + timedelta(days=1))
    return day
