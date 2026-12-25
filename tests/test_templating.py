# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the filters of the templates: German dates, history values and e-mail addresses.

The filters show times in the zone of ``TZ`` (``tutti.clock``); a test that needs a zone sets it
itself, CI runs in UTC.
"""

import re
import time
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from tutti.templating import (
    breakable_address,
    format_date,
    format_datetime,
    format_history_value,
)


@pytest.fixture
def berlin(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Runs a test in the zone Europe/Berlin and restores the zone of the process afterwards.

    :param monkeypatch: Restores ``TZ`` after the test.
    :return: Iterator without a value.
    """
    monkeypatch.setenv("TZ", "Europe/Berlin")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.mark.usefixtures("berlin")
def test_timestamp_shortly_after_midnight_shows_the_local_day() -> None:
    """A UTC timestamp before midnight is already the next day in Berlin."""
    half_past_midnight_in_berlin = datetime(2027, 4, 17, 22, 30, tzinfo=UTC)

    assert format_date(half_past_midnight_in_berlin) == "18.04.2027"
    assert format_datetime(half_past_midnight_in_berlin) == "18.04.2027, 00:30"


def test_plain_date_stays_unchanged() -> None:
    """Dates without time are not shifted by the time zone."""
    assert format_date(date(2027, 4, 17)) == "17.04.2027"


def test_missing_date_gives_empty_text() -> None:
    """An empty date renders as empty text, not as None."""
    assert format_date(None) == ""


def test_address_may_break_after_the_at_sign_and_each_dot() -> None:
    """The browser wraps at these points instead of letting the address run out of its box (#81)."""
    assert str(breakable_address("erika.muster@beispielstadt.example.org")) == (
        "erika.<wbr>muster@<wbr>beispielstadt.<wbr>example.<wbr>org"
    )


def test_address_is_escaped_before_the_break_hints_are_added() -> None:
    """A hostile claim must not smuggle markup into the page through the break hints."""
    assert "<script>" not in str(breakable_address("<script>@x.de"))


@pytest.mark.parametrize(
    ("value", "amount", "shown"),
    [
        ("12.50", True, "12,50 €"),
        (1500, True, "1500,00 €"),
        (12.5, True, "12,50 €"),
        # Costs of maintenance are stored already formatted and stay as they are
        ("1299,00 €", True, "1299,00 €"),
        ("NaN", True, "NaN"),
        ("1299.00", False, "1299.00"),
        (None, True, "–"),
        ("", True, "–"),
        ("2027-04-17", False, "17.04.2027"),
        ("2027-04-17", True, "2027-04-17"),
    ],
)
def test_history_value_shows_amounts_the_german_way(
    value: object, amount: bool, shown: str
) -> None:
    """Amount fields read like ``1299,00 €`` (#327), other text and dates keep their rules."""
    assert format_history_value(value, amount) == shown


def test_modal_retry_script_exists_and_every_page_loads_it_after_confirm() -> None:
    """``modal-retry.js`` (#790) is in ``base.html`` after ``confirm.js`` (focus).

    The behaviour is tested in a browser, see ``tests/test_modal_retry_browser.py``.
    """
    root = Path(__file__).parent.parent / "src/tutti"
    base = (root / "templates/base.html").read_text()

    assert (root / "static/js/modal-retry.js").is_file()
    assert "js/modal-retry.js" in base
    assert base.index("js/confirm.js") < base.index("js/modal-retry.js")


@pytest.mark.parametrize(
    ("template", "action", "attribute"),
    [
        ("mitglieder/templates/mitglieder/_access_section.html", "/revoke", "data-confirm"),
        ("noten/templates/scores/_parts.html", "score_file.id }}/delete", "data-confirm"),
        ("noten/templates/scores/detail.html", "/delete", "data-confirm"),
        ("noten/templates/setlists/detail.html", "/share/revoke", "data-confirm"),
        ("mitglieder/templates/mitglieder/access_link.html", "/sheet.pdf", "data-nw-download"),
    ],
)
def test_forms_ask_before_deleting_and_mark_downloads(
    template: str, action: str, attribute: str
) -> None:
    """Deleting and revoking asks first (#1102); a form that loads a file is not locked (#1101)."""
    source = (Path(__file__).parent.parent / "src/tutti/modules" / template).read_text()
    forms = re.findall(r"<form\b(?:[^>{]|\{\{.*?\}\}|\{%.*?%\})*>", source)
    found = [form for form in forms if f'{action}"' in form]

    assert found, "the form is gone, adapt the list"
    assert all(attribute in form for form in found)


def test_every_page_carries_the_texts_and_reasons_of_failed_requests() -> None:
    """``toasts.js`` (#1101) finds its texts in the region and the reason on the error page."""
    root = Path(__file__).parent.parent / "src/tutti/templates"
    region = (root / "layout/_toasts.html").read_text()

    for name in ("save", "load", "offline"):
        assert f"data-error-{name}=" in region
    assert "data-nw-reason=" in (root / "error.html").read_text()
