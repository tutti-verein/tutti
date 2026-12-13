# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the local day and time of the installation (``tutti.clock``, #307).

"Today" and the times shown on pages follow ``TZ`` of the process. The zones are switched with
``time.tzset`` inside the test and restored afterwards; the zones far east and west of UTC make
the local day differ from the day in UTC at almost any hour.
"""

import ast
import re
import time
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from tutti.clock import end_of_day, to_local, today
from tutti.models import InventoryCount, QuotaMetric
from tutti.modules.inventar.counts import finished_on
from tutti.quotas.usage import period_for
from tutti.templating import format_date, format_datetime

SOURCE = Path(__file__).parent.parent / "src" / "tutti"
# Ways to get a day or zone around the clock; only tutti/clock.py may hold them
FORBIDDEN = re.compile(
    r"date\.today\(\)|datetime\.now\(\)|datetime\.now\(UTC\)\.date\(\)"
    r"|astimezone\(UTC\)\.date\(\)|utc_now\(\)\.date\(\)|ZoneInfo\("
)
TEMPLATES = SOURCE / "templates"
# A timestamp formatted in a template skips the local zone; dates (no time) may use strftime
FORBIDDEN_IN_TEMPLATES = re.compile(r"(_at|\.at)\.strftime\(|strftime\([^)]*%H")


@pytest.fixture
def zone(monkeypatch: pytest.MonkeyPatch) -> Iterator[object]:
    """Lets a test switch the local time zone of the process.

    :param monkeypatch: Restores ``TZ`` after the test.
    :return: Iterator yielding a function that takes the name of a zone.
    """

    def switch(name: str) -> None:
        monkeypatch.setenv("TZ", name)
        time.tzset()

    yield switch
    monkeypatch.undo()
    time.tzset()


@pytest.mark.parametrize("name", ["Pacific/Kiritimati", "Etc/GMT+12", "Europe/Berlin", "UTC"])
def test_today_is_the_day_in_the_zone_of_tz(zone, name: str) -> None:
    """``today`` is the calendar day of ``TZ``, not the day in UTC."""
    zone(name)

    assert today() == datetime.now(ZoneInfo(name)).date()


def test_today_differs_between_zones_far_apart(zone) -> None:
    """UTC+14 and UTC-12 are always one or two days apart, so the zone really counts."""
    zone("Pacific/Kiritimati")
    east = today()
    zone("Etc/GMT+12")
    west = today()

    assert east - west in (timedelta(days=1), timedelta(days=2))


def test_to_local_follows_daylight_saving_time(zone) -> None:
    """A UTC timestamp is shown with the offset of its own moment, winter or summer."""
    zone("Europe/Berlin")

    assert to_local(datetime(2027, 1, 15, 12, 0, tzinfo=UTC)).hour == 13
    assert to_local(datetime(2027, 7, 15, 12, 0, tzinfo=UTC)).hour == 14


def test_end_of_day_is_the_last_moment_of_the_local_day(zone) -> None:
    """A link valid through a day ends at local midnight, which is 22:00 UTC in summer."""
    zone("Europe/Berlin")

    end = end_of_day(date(2027, 7, 15))

    assert end.astimezone(UTC).replace(microsecond=0) == datetime(
        2027, 7, 15, 21, 59, 59, tzinfo=UTC
    )


def test_code_takes_days_and_zones_only_from_the_clock() -> None:
    """No module outside ``tutti/clock.py`` asks for today or a zone by itself."""
    offenders = [
        f"{path.relative_to(SOURCE)}:{number}"
        for path in SOURCE.rglob("*.py")
        if path.name != "clock.py" or path.parent != SOURCE
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
        if FORBIDDEN.search(line) and not line.lstrip().startswith("#")
    ]

    assert offenders == []


CLOCK_NAMES = {"today", "now", "utc_now"}


def import_time_clock_calls(tree: ast.Module) -> list[int]:
    """Finds calls of ``today``/``now``/``utc_now`` that run while a test module is imported.

    Function and lambda bodies run later and are skipped; decorators (``parametrize``), default
    values (of functions and lambdas), class bodies and module constants run at import, i.e. while
    pytest collects.

    Limits: a call counts when its name is ``today``/``now``/``utc_now`` (plain or as attribute,
    e.g. ``clock.today()``, ``datetime.now()``) or an alias made by ``from ... import today as x``.
    A function defined at the top level of the same file whose body reads the clock counts as a
    clock call itself (one level; a helper that only calls another helper is not followed).
    Helpers imported from other modules, calls through variables and ``getattr`` are not seen.

    :param tree: Parsed test module.
    :return: Line numbers of the calls, in the order found.
    """
    clock_names = set(CLOCK_NAMES)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            clock_names.update(
                alias.asname for alias in node.names if alias.name in CLOCK_NAMES and alias.asname
            )

    def called_name(call: ast.Call) -> str:
        callee = call.func
        return callee.attr if isinstance(callee, ast.Attribute) else getattr(callee, "id", "")

    helpers = {
        node.name
        for node in tree.body
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        and any(
            isinstance(inner, ast.Call) and called_name(inner) in clock_names
            for statement in node.body
            for inner in ast.walk(statement)
        )
    }
    lines: list[int] = []

    def visit(node: ast.AST) -> None:
        """Walks the parts of ``node`` that run at import and records clock calls."""
        if isinstance(node, ast.Lambda):
            for default in [*node.args.defaults, *node.args.kw_defaults]:
                if default is not None:
                    visit(default)
            return
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            for part in [*node.decorator_list, *node.args.defaults, *node.args.kw_defaults]:
                if part is not None:
                    visit(part)
            return
        if isinstance(node, ast.Call):
            name = called_name(node)
            is_helper = isinstance(node.func, ast.Name) and name in helpers
            if name in clock_names or is_helper:
                lines.append(node.lineno)
        for child in ast.iter_child_nodes(node):
            visit(child)

    visit(tree)
    return lines


FUTURE_HELPER = """
from tutti.clock import today
def future_day():
    return today() + 1
"""


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("X = today()", [1]),
        ("@pytest.mark.parametrize('d', [today()])\ndef test_a(d): pass", [1]),
        ("def test_a(d=today()): pass", [1]),
        ("class Samples:\n    day = today()", [2]),
        ("X = clock.today()", [1]),
        ("X = date.today()", [1]),
        ("X = datetime.now()", [1]),
        ("from tutti.stats.daily import today as heute\nX = heute()", [2]),
        ("f = lambda d=today(): d", [1]),
        (FUTURE_HELPER + "FUTURE = future_day()", [5]),
        ("def test_a():\n    return today()", []),
        ("f = lambda: today()", []),
        (FUTURE_HELPER + "def test_a():\n    return future_day()", []),
    ],
    ids=[
        "constant",
        "parametrize",
        "default-argument",
        "class-body",
        "clock-attribute",
        "date-today",
        "datetime-now",
        "alias-import",
        "lambda-default",
        "helper-constant",
        "function-body",
        "lambda-body",
        "helper-in-function",
    ],
)
def test_the_import_time_check_finds_clock_calls_in_snippets(
    source: str, expected: list[int]
) -> None:
    """The collecting check flags what runs at import and leaves what runs inside tests alone."""
    assert import_time_clock_calls(ast.parse(source)) == expected


def test_tests_do_not_read_the_clock_while_collecting() -> None:
    """A day computed at import (constant, ``parametrize``) is stale after midnight (#807)."""
    tests = Path(__file__).parent
    offenders = [
        f"{path.relative_to(tests)}:{number}"
        for path in sorted(tests.rglob("*.py"))
        for number in import_time_clock_calls(ast.parse(path.read_text(encoding="utf-8")))
    ]

    assert offenders == []


def test_templates_format_timestamps_only_with_the_filters() -> None:
    """Templates show timestamps through ``date_de``/``datetime_de``, never with ``strftime``."""
    offenders = [
        f"{path.relative_to(TEMPLATES)}:{number}"
        for path in TEMPLATES.rglob("*.html")
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
        if FORBIDDEN_IN_TEMPLATES.search(line)
    ]

    assert offenders == []


def test_filters_show_timestamps_in_the_local_zone(zone) -> None:
    """Noon in UTC is 2 at night of the next day at UTC+14, on the page as well."""
    zone("Pacific/Kiritimati")
    moment = datetime(2027, 1, 15, 12, 0, tzinfo=UTC)

    assert format_datetime(moment) == "16.01.2027, 02:00"
    assert format_date(moment) == "16.01.2027"


def test_monthly_quota_counts_the_local_month(zone) -> None:
    """The monthly counter starts on the first of the month of the local day."""
    zone("Pacific/Kiritimati")

    assert period_for(QuotaMetric.IMPORT_PAGES) == today().replace(day=1)


def test_count_finished_late_at_night_belongs_to_the_local_day(zone) -> None:
    """A count finished at 00:30 in Berlin is a count of that day, not of the day before."""
    zone("Europe/Berlin")
    count = InventoryCount(finished_at=datetime(2027, 7, 15, 22, 30, tzinfo=UTC))

    assert finished_on(count) == date(2027, 7, 16)
