# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the JSON routes of the import of books (#1377); the rules are in the other file."""

# ruff: noqa: F811
import json
from typing import Any

import pytest

from tests.accounting_helpers import Books
from tests.test_buchhaltung_bank_api import api, books  # noqa: F401
from tests.test_buchhaltung_books_import import book, workbook
from tests.test_buchhaltung_entries_api import Api

NEW_CASH = {"targets": [{"kind": "money", "source": "1000", "target": "new"}]}


def send(
    api: Api, step: str, status: int = 200, content: bytes | None = None, **options: Any
) -> Any:
    """Sends the workbook to a step.

    :param api: The client.
    :param step: ``analyze`` or ``apply``.
    :param status: Expected status.
    :param content: Another file.
    :param options: Choices of the client.
    :return: The answer.
    """
    return api(
        "POST",
        f"/import/{step}",
        status=status,
        files={"file": ("alt.xlsx", content or workbook(book()))},
        data={"options": json.dumps(options)} if options else {},
    )


def test_analyze_reports_and_apply_writes(api: Api) -> None:
    """The digest of the report leads to exactly these entries."""
    report = send(api, "analyze", program="Altprogramm", **NEW_CASH)
    assert (report["ready"], report["outcome"], report["archive"]) == (True, None, True)
    assert [choice["source"] for choice in report["choices"]] == [
        "1000",
        "1200",
        "2110",
        "4600",
        "sommerfest",
    ]
    assert report["years"][0] == {
        "label": "2024",
        "new": True,
        "entries": 4,
        "income": "100.00",
        "expenses": "25.00",
        "transfers": 1,
    }
    assert api("GET", "/entries")["total"] == 0
    done = send(api, "apply", program="Altprogramm", checked=report["digest"], **NEW_CASH)
    assert done["outcome"] == {
        "entries": 5,
        "fiscal_years": 2,
        "money_accounts": 1,
        "ledger_accounts": 2,
        "cost_centers": 0,
    }
    assert api("GET", "/entries?year=2024")["total"] >= 4


def test_apply_refuses_what_is_open_or_changed(api: Api) -> None:
    """An open choice, another digest and a second run all answer 409 and write nothing."""
    assert "Vereinskonto" not in send(api, "apply", 409)["detail"]["message"]
    send(api, "apply", 409, checked="anders", **NEW_CASH)
    assert api("GET", "/entries")["total"] == 0
    send(api, "apply", **NEW_CASH)
    send(api, "apply", 409, **NEW_CASH)


@pytest.mark.parametrize(
    "options", [{"program": "x" * 51}, {"targets": [{"kind": "mond"}]}, {"unknown": 1}]
)
def test_bad_choices_are_refused(api: Api, options: dict[str, Any]) -> None:
    """The answer names the field."""
    answer = send(api, "analyze", 422, **options)
    assert "options" in json.dumps(answer)


def test_a_file_nobody_can_read_is_refused(api: Api, books: Books) -> None:
    """The field ``file`` is named."""
    answer = send(api, "analyze", 422, content=b"Hallo")
    assert "file" in json.dumps(answer)
