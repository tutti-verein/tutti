# SPDX-License-Identifier: AGPL-3.0-or-later
"""Which days a date field takes, one rule for pages, API and assistants (#1183).

A slip in the year ("0026" for 2026) used to be stored and showed up much later, in lists,
reminders or when a project moved. The services of the modules therefore refuse a day before 1900
or more than 100 years ahead. A field for something that may have happened long before that (who
joined a club in 1885, a statute of 1892) is ``historic``: it takes every year with four digits,
only the upper limit stays.

What nobody enters is never refused: a day the object holds already, as a form sends every field
again and an old slip must not block the others, a day a step takes over from another object (the
receipt of a claim that is paid, a task that is handed over), and what an import brings along.
Such a step and an import run inside ``any_day``, so the services they share with the pages take
the days they find.

``HistoricDay`` marks such a field in the body of a request. ``api/models.py`` describes the rule
in the API schema with ``DAY_RULE`` and ``HISTORIC_DAY_RULE``, without a day that would change
every night; ``tests/test_date_limits.py`` keeps both sides the same.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date
from typing import Annotated

from tutti.clock import today
from tutti.i18n import _, format_day

FIRST_DAY = date(1900, 1, 1)
FIRST_HISTORIC_DAY = date(1000, 1, 1)
YEARS_AHEAD = 100

DAY_RULE = "From 1900-01-01 to 100 years from today"
HISTORIC_DAY_RULE = "From the year 1000 to 100 years from today"


# Whether days are taken as they are, see ``any_day``
_any_day: ContextVar[bool] = ContextVar("tutti_any_day", default=False)


@contextmanager
def any_day() -> Iterator[None]:
    """Lets every day through while an import or a step takes over what a club has recorded.

    Days somebody enters in the same step are checked before.

    :return: Context without the rule.
    """
    token = _any_day.set(True)
    try:
        yield
    finally:
        _any_day.reset(token)


def import_runs() -> bool:
    """Tells whether the caller works inside ``any_day``.

    :return: Whether the limits for what people enter are off (also ``tutti.input_limits``).
    """
    return _any_day.get()


class HistoricMarker:
    """Marks a field of a request body whose day may lie before 1900."""


HistoricDay = Annotated[date, HistoricMarker()]


def last_day() -> date:
    """Gives the last day a date field takes.

    :return: The day 100 years from today.
    """
    now = today()
    # 29 February has no counterpart in a year without one
    day = 28 if (now.month, now.day) == (2, 29) else now.day
    return date(now.year + YEARS_AHEAD, now.month, day)


def _own_day(value: object) -> date | None:
    """Gives the day of a value as it is written, a moment without its time.

    :param value: A day, a moment or nothing.
    :return: The day, ``None`` for nothing.
    """
    return date(value.year, value.month, value.day) if isinstance(value, date) else None


def day_problem(day: date, *, historic: bool = False) -> str | None:
    """Tells what is wrong with a day that was entered.

    :param day: The day.
    :param historic: Whether the field takes days before 1900.
    :return: Text for the user, ``None`` when the day is fine.
    """
    first, last = FIRST_HISTORIC_DAY if historic else FIRST_DAY, last_day()
    # A moment does not compare with a day; its own day is close enough for this rule
    if first <= _own_day(day) <= last:
        return None
    return _("Bitte prüfe das Jahr. Möglich ist ein Datum vom {first} bis zum {last}.").format(
        first=format_day(first), last=format_day(last)
    )


def check_days(
    refuse: Callable[[str, str], Exception],
    stored: object | None = None,
    *,
    historic: bool = False,
    **days: date | None,
) -> None:
    """Refuses new days outside of what their field takes.

    Call it with the values as entered, before the first is written.

    :param refuse: Builds the error of the module from the text and the name of the field.
    :param stored: The object that is being changed; a day it holds already in the attribute of
        the same name is never refused. ``None`` for a new one.
    :param historic: Whether the fields take days before 1900.
    :param days: Days by the name of their field, ``None`` for an empty one.
    :raises Exception: What ``refuse`` builds, for the first day that is refused.
    """
    if import_runs():
        return
    for name, day in days.items():
        if day is None or _own_day(getattr(stored, name, None)) == _own_day(day):
            continue
        problem = day_problem(day, historic=historic)
        if problem is not None:
            raise refuse(problem, name)
