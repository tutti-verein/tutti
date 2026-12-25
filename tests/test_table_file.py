# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for tables as CSV and Excel files (``tutti.table_file``, #701)."""

import io
from datetime import date
from decimal import Decimal

import pytest
from openpyxl import load_workbook

from tutti.table_file import render

HEADERS = ("Text", "Betrag", "Tag", "Zahl")
ROWS = [
    ["=SUM(A1)", Decimal("-1234.5"), date(2026, 12, 31), -3],
    ["Pult; \x0bgroß", None, None, None],
]


def test_csv_defuses_text_and_keeps_numbers() -> None:
    """A negative amount stays a number for the spreadsheet, text like a formula does not run."""
    content = render("csv", HEADERS, ROWS, "Blatt")
    assert content.startswith(b"\xef\xbb\xbf")
    lines = content.decode("utf-8-sig").split("\r\n")
    assert lines[:2] == ["Text;Betrag;Tag;Zahl", "'=SUM(A1);-1234,50;31.12.2026;-3"]
    assert lines[2].startswith('"Pult; ') and lines[2].endswith(";;;")


def test_excel_keeps_the_types() -> None:
    """Amounts and days are numbers and dates, text is text, control characters are dropped."""
    workbook = load_workbook(io.BytesIO(render("xlsx", HEADERS, ROWS, "Budget 2026/27: Plan")))
    sheet = workbook.active
    assert sheet.title == "Budget 202627 Plan"
    assert sheet["A2"].data_type == "s"
    assert (sheet["B2"].value, sheet["C2"].value.date(), sheet["D2"].value) == (
        -1234.5,
        date(2026, 12, 31),
        -3,
    )
    assert sheet["A3"].value == "Pult; groß"


def test_another_format_is_refused() -> None:
    """The routes check the format first, this is for a mistake in the code."""
    with pytest.raises(ValueError, match="pdf"):
        render("pdf", HEADERS, ROWS, "Blatt")
