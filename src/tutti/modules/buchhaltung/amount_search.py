# SPDX-License-Identifier: AGPL-3.0-or-later
"""Amounts in the search fields of the books (#705).

Every list has its own search field and they all read an amount the way people type it. With ``~``
or ``ca.`` in front it also finds amounts nearby. One place for all of them, so the hits of the page
"Suche" (``search.py``) and the full lists it links to never disagree.
"""

from contextlib import suppress
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import ColumnElement, func

from tutti.modules.buchhaltung.errors import AccountingError
from tutti.modules.buchhaltung.reading import read_amount
from tutti.modules.buchhaltung.setup import CENT, clean_amount

# What stands in front of an amount that is only roughly known
NEAR_SIGN = "~"
NEAR_SIGNS = (NEAR_SIGN, "≈", "ca.", "ca ")
# How far away a rough amount may be, and at least that many euros
NEAR_SHARE, NEAR_LEAST = Decimal("0.05"), Decimal(1)


@dataclass(frozen=True)
class AmountSpan:
    """The amounts a search text asks for, without their sign.

    :param low: Smallest amount.
    :param high: Largest amount, the same as ``low`` for an exact one.
    """

    low: Decimal
    high: Decimal

    @property
    def exact(self) -> bool:
        """Tells whether one amount is meant.

        :return: ``False`` for a rough one.
        """
        return self.low == self.high

    def around(self) -> "AmountSpan":
        """Widens an exact amount to those nearby.

        :return: Five percent to both sides, at least one euro.
        """
        away = max(self.low * NEAR_SHARE, NEAR_LEAST).quantize(CENT)
        return AmountSpan(max(self.low - away, CENT), self.high + away)


def read_span(text: str) -> AmountSpan | None:
    """Reads the amount in a search field.

    :param text: What was typed, e.g. ``50``, ``1.234,56``, ``~50`` or ``ca. 50``.
    :return: The amounts, ``None`` for any other text.
    """
    text = text.strip()
    sign = next((each for each in NEAR_SIGNS if text.lower().startswith(each)), "")
    with suppress(AccountingError):
        amount = abs(clean_amount(read_amount(text[len(sign) :], "q"), negative=True))
        span = AmountSpan(amount, amount)
        return span.around() if sign else span
    return None


def amount_conditions(text: str, *columns: Any) -> list[ColumnElement[bool]]:
    """Builds the part of a search that compares amounts.

    :param text: What was typed.
    :param columns: Columns with an amount, whatever their sign.
    :return: One condition per column, none when the text is no amount.
    """
    span = read_span(text)
    if span is None:
        return []
    return [func.abs(column).between(span.low, span.high) for column in columns]
