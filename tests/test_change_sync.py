# SPDX-License-Identifier: AGPL-3.0-or-later
"""The common core of the offline syncs: cursors and pages (#1091).

What the modules deliver is tested with their routes (``tests/test_*_sync.py``,
``tests/test_api_changes.py``).
"""

import base64
import json
import uuid
from typing import Any

import pytest

from tutti.change_sync import DELTA, FULL, Cursor, CursorExpiredError, Entry, page_of

ID = str(uuid.UUID(int=7))
KINDS = ("item", "task")


def _text(values: Any) -> str:
    """Packs any value like a cursor."""
    return base64.urlsafe_b64encode(json.dumps(values).encode()).decode().rstrip("=")


def test_a_cursor_survives_the_way_to_the_app() -> None:
    cursor = Cursor(DELTA, 0, 12, "view", "item", ID)
    assert Cursor.decode(cursor.encode(), KINDS) == cursor


@pytest.mark.parametrize(
    "text",
    [
        "!!",
        "ä",
        _text({}),
        _text(5),
        _text([FULL, 1, 2, "view", "item"]),
        _text(["half", 1, 2, "view", "", ""]),
        _text([FULL, "1", 2, "view", "", ""]),
        _text([FULL, True, 2, "view", "", ""]),
        _text([FULL, 1, 2.5, "view", "", ""]),
        _text([FULL, -1, 2, "view", "", ""]),
        _text([FULL, 1, -(10**30), "view", "", ""]),
        base64.urlsafe_b64encode(b"[" * 200_000).decode().rstrip("="),
        _text([FULL, 1, 2, "view", "note", ID]),
        _text([FULL, 1, 2, "view", [], ID]),
        _text([FULL, 1, 2, "view", {}, ID]),
        _text([FULL, 1, 2, "view", None, ID]),
        _text([FULL, 1, 2, "view", "item", "7"]),
    ],
)
def test_a_damaged_cursor_is_refused(text: str) -> None:
    """Whatever an app sends back, the answer is a full sync and never an error of the server."""
    with pytest.raises(CursorExpiredError):
        Cursor.decode(text, KINDS)


def _entry(seq: int, number: int, deleted: bool = False, kind: str = "item") -> Entry:
    """Makes an entry with a short id."""
    return Entry(seq, kind, uuid.UUID(int=number), deleted)


def test_the_last_page_of_a_full_sync_goes_on_where_it_started() -> None:
    start = Cursor(FULL, 40, -1, "view")
    first = page_of(start, [_entry(-1, 1), _entry(-1, 2), _entry(-1, 3)], 2)
    assert first.has_more and first.full
    assert first.ids("item") == [uuid.UUID(int=1), uuid.UUID(int=2)]
    assert first.cursor == Cursor(FULL, 40, -1, "view", "item", str(uuid.UUID(int=2)))

    last = page_of(first.cursor, [_entry(-1, 3)], 2)
    assert not last.has_more and last.full
    assert last.cursor == Cursor(DELTA, 0, 40, "view")


def test_a_delta_names_an_object_once() -> None:
    """An object that came back is changed, its older deletion record is left out."""
    entries = [_entry(5, 1, deleted=True), _entry(6, 2, deleted=True), _entry(7, 1)]
    page = page_of(Cursor(DELTA, 0, 4, "view"), entries, 10)
    assert page.ids("item") == [uuid.UUID(int=1)]
    assert page.deleted == [("item", uuid.UUID(int=2))]
    assert page.cursor == Cursor(DELTA, 0, 7, "view", "item", str(uuid.UUID(int=1)))


def test_an_empty_delta_keeps_the_cursor() -> None:
    cursor = Cursor(DELTA, 0, 4, "view", "item", ID)
    page = page_of(cursor, [], 10)
    assert page.cursor == cursor and not page.changed and not page.deleted and not page.has_more
