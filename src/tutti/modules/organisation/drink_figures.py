# SPDX-License-Identifier: AGPL-3.0-or-later
"""Figures of the drinks of an event (#1005): what was used, what it should have brought.

For every article::

    used     = (delivered - returned) x portions - left over
    sold     = used - given away - broken
    expected = sold x price

Containers that did not go back are paid to the supplier whether they are empty or not, so the
cost of goods counts whole containers. Apart from ``drinks.py``, because the history
(``history.py``) is named in the ``ModuleSpec`` and must not import anything that needs the module
registry.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from tutti.i18n import _l, format_day, format_number
from tutti.models import DrinkContainer, PlanningDrinkArticle

DRINKS_KIND = "organisation.drinks"
DRINK_EVENTS = {
    "drink_added": _l("Artikel angelegt"),
    "drink_changed": _l("Artikel geändert"),
    "drink_deleted": _l("Artikel gelöscht"),
    "drinks_copied": _l("Artikel übernommen"),
    "delivery_added": _l("Lieferung eingetragen"),
    "delivery_changed": _l("Lieferung geändert"),
    "delivery_deleted": _l("Lieferung gelöscht"),
    "rest_counted": _l("Rückgabe und Rest eingetragen"),
}
DRINK_FIELDS = {
    "name": _l("Name"),
    "container": _l("Gebinde"),
    "portions": _l("Portionen je Gebinde"),
    "price": _l("Verkaufspreis"),
    "purchase_price": _l("Einkaufspreis"),
    "deposit": _l("Pfand"),
    "returned": _l("Voll zurück"),
    "leftover": _l("Angebrochener Rest"),
    "free": _l("Freigetränke"),
    "broken": _l("Bruch"),
    "delivered_on": _l("Tag"),
    "items": _l("Gelieferte Gebinde"),
    "target": _l("Kasse oder Bereich"),
}
# Stored as decimal text, shown without the zeros behind the comma
DRINK_PORTIONS = frozenset({"portions", "leftover", "free", "broken"})
DRINK_AMOUNTS = frozenset({"price", "purchase_price", "deposit"})
CONTAINER_LABELS = {
    DrinkContainer.KEG: _l("Fass"),
    DrinkContainer.CRATE: _l("Kiste"),
    DrinkContainer.BOTTLE: _l("Flasche"),
}
ZERO = Decimal("0.00")


def _shown(field: str, value: Any) -> Any:
    """Turns a stored value of an article into what is read.

    :param field: Name of the field.
    :param value: Stored value.
    :return: The label of a container, a number of portions in the notation of the language, any
        other value as it is.
    """
    if field == "container":
        labels = {kind.value: str(label) for kind, label in CONTAINER_LABELS.items()}
        return labels.get(value, value)
    if field in DRINK_PORTIONS and value is not None:
        return format_number(Decimal(str(value)))
    return value


def present_drinks(event: str, data: Mapping[str, Any]) -> dict[str, Any]:
    """Describes an event of the drinks in the language of the request.

    :param event: The stored event.
    :param data: Its stored details.
    :return: The details with ``part``, the article or the day of the delivery it is about.
    """
    del event
    result = dict(data)
    if "delivered_on" in data:
        result["part"] = format_day(date.fromisoformat(data["delivered_on"]))
    elif "source" in data:
        result["part"] = data["source"]
    else:
        result["part"] = data.get("name", "")
    if changes := data.get("changes"):
        result["changes"] = {
            key: [_shown(key, each) for each in values] for key, values in changes.items()
        }
    return result


def _cents(amount: Decimal) -> Decimal:
    """Rounds an amount to cents.

    :param amount: Euros.
    :return: The amount with two decimals.
    """
    return amount.quantize(ZERO, ROUND_HALF_UP)


@dataclass(frozen=True)
class DrinkFigures:
    """The figures of one article.

    :param article: The article.
    :param delivered: Containers of all deliveries.
    """

    article: PlanningDrinkArticle
    delivered: int

    @property
    def kept(self) -> int:
        """Containers that did not go back full.

        :return: Number, negative when more went back than was delivered.
        """
        return self.delivered - self.article.returned

    @property
    def used(self) -> Decimal:
        """What was used of it.

        :return: Portions.
        """
        return self.kept * self.article.portions - self.article.leftover

    @property
    def sold(self) -> Decimal:
        """What should have been sold.

        :return: Portions, without what was given away and what broke.
        """
        return self.used - self.article.free - self.article.broken

    @property
    def expected(self) -> Decimal:
        """What the guests should have paid.

        :return: Euros.
        """
        return _cents(self.sold * self.article.price)

    @property
    def cost(self) -> Decimal | None:
        """What the supplier gets for it, without the deposit.

        :return: Euros, ``None`` without a purchase price.
        """
        price = self.article.purchase_price
        return None if price is None else _cents(self.kept * price)

    @property
    def deposit(self) -> Decimal:
        """Deposit that comes back with the empties.

        :return: Euros.
        """
        return _cents(self.kept * (self.article.deposit or ZERO))

    @property
    def problem(self) -> str:
        """Names figures that cannot be right.

        :return: ``returned`` when more went back than was delivered, ``used`` when more was left,
            given away or broken than there was, or nothing.
        """
        if self.kept < 0:
            return "returned"
        return "used" if self.sold < 0 else ""


@dataclass(frozen=True)
class Comparison:
    """What articles should have brought beside what was counted.

    :param key: What it is compared with: ``register:<id>``, ``line:<id>`` or ``area:<id>``;
        ``total`` for all of them together.
    :param label: Its name.
    :param expected: What the articles should have brought.
    :param actual: What was taken in, ``None`` while it is not known.
    :param missing: Why it is not known: ``count`` before the money is counted, ``split`` before
        the income is split between the kinds of income, ``register`` for an area without one.
    :param provisional: Whether a register is still open, so its figures may change.
    """

    key: str
    label: str
    expected: Decimal
    actual: Decimal | None
    missing: str = ""
    provisional: bool = False

    @property
    def difference(self) -> Decimal | None:
        """How much more was taken in than expected.

        :return: Euros, negative when money is missing; ``None`` while ``actual`` is not known.
        """
        return None if self.actual is None else self.actual - self.expected

    @property
    def percent(self) -> Decimal | None:
        """The difference in percent of what was expected.

        :return: Percent with one decimal, ``None`` without anything to compare.
        """
        if self.difference is None or not self.expected:
            return None
        return (self.difference * 100 / self.expected).quantize(Decimal("0.1"), ROUND_HALF_UP)


def together(rows: Iterable[Comparison], label: str) -> Comparison:
    """Adds up comparisons.

    :param rows: The comparisons, no two with the same money.
    :param label: Name of the sum.
    :return: The sum; what was taken in is only known when every row knows it.
    """
    rows = list(rows)
    known = [row.actual for row in rows if row.actual is not None]
    return Comparison(
        key="total",
        label=label,
        expected=sum((row.expected for row in rows), ZERO),
        actual=sum(known, ZERO) if len(known) == len(rows) else None,
        missing=next((row.missing for row in rows if row.missing), ""),
        provisional=any(row.provisional for row in rows),
    )
