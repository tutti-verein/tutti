# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the notation of typed amounts, shared by all modules (#1013)."""

from decimal import Decimal, InvalidOperation

import pytest

from tutti.amounts import plain_amount
from tutti.modules.ausschuss.decision_routes import parse_amount as decision_amount
from tutti.modules.mitglieder.fees import parse_amount as fee_amount
from tutti.purchase import check_cost, parse_cost
from tutti.table_import import _cell_text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1.000", "1000"),
        ("12.500", "12500"),
        ("1.234.567", "1234567"),
        ("-1.000", "-1000"),
        ("1.000 €", "1000"),
        ("1.000,00", "1000.00"),
        ("1.234,50", "1234.50"),
        ("1234,5", "1234.5"),
        ("1234.50", "1234.50"),
        ("12.50", "12.50"),
        ("1 234,50\u00a0€", "1234.50"),
        ("\u22125,00", "-5.00"),
        ("1000", "1000"),
        # No thousands: a leading zero or groups that are not three digits
        ("0.500", "0.500"),
        ("1000.500", "1000.500"),
    ],
)
def test_plain_amount_reads_the_german_notation(text: str, expected: str) -> None:
    """Dots between groups of three digits are thousands, a comma starts the decimals."""
    assert plain_amount(text) == expected


@pytest.mark.parametrize("text", ["viel", "1,234.50", "1,2,3", "1.00.000"])
def test_plain_amount_leaves_other_text_unreadable(text: str) -> None:
    """Text that is no German amount is refused instead of becoming another amount."""
    with pytest.raises(InvalidOperation):
        Decimal(plain_amount(text))


def test_plain_amount_of_no_text_is_empty() -> None:
    """Blank text and a lone currency sign are no amount."""
    assert plain_amount("  ") == plain_amount(" € ") == ""


@pytest.mark.parametrize("read", [decision_amount, fee_amount, parse_cost])
def test_every_module_reads_a_thousands_dot(read) -> None:
    """Decisions, fees and purchase costs read "1.000" as a thousand euros."""
    assert read("1.000") == Decimal(1000)
    assert read("1.234,50") == Decimal("1234.50")


def test_numbers_of_the_api_have_no_thousands_dot() -> None:
    """A decimal with three places is a number already: 1.000 is one euro."""
    assert check_cost(Decimal("1.000")) == Decimal("1.00")
    assert fee_amount(Decimal("1.000")) == Decimal("1.00")


@pytest.mark.parametrize(
    ("cell", "expected"), [(53.393, "53.39"), (1.0, "1.00"), (49.9, "49.90"), (1000, "1000.00")]
)
def test_a_number_cell_of_a_spreadsheet_keeps_its_value(cell: float, expected: str) -> None:
    """A computed price with three decimals is not read as thousands."""
    assert parse_cost(_cell_text(cell)) == Decimal(expected)
