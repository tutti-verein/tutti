# SPDX-License-Identifier: AGPL-3.0-or-later
"""Figures of a cash register (#698), what it took in and how that is split, and its history.

Apart from ``cash.py``, because the source for the bookkeeping (``accounting.py``) and the history
(``history.py``) are named in the ``ModuleSpec`` and must not import anything that needs the
module registry.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from tutti.i18n import _l
from tutti.models import CashCountKind, PlanningCashCount, PlanningCashRegister

CASH_KIND = "organisation.cash_register"
CASH_EVENTS = {
    "cash_counted": _l("Zählung eingetragen"),
    "count_changed": _l("Zählung geändert"),
    "count_deleted": _l("Zählung gelöscht"),
    "expense_added": _l("Ausgabe eingetragen"),
    "expense_changed": _l("Ausgabe geändert"),
    "expense_deleted": _l("Ausgabe gelöscht"),
    "split": _l("Einnahmen aufgeteilt"),
    "cash_confirmed": _l("Abrechnung bestätigt"),
    "closed": _l("Kasse abgeschlossen"),
    "reopened": _l("Kasse wieder geöffnet"),
}
CASH_FIELDS = {
    "name": _l("Name"),
    "text": _l("Bezeichnung"),
    "amount": _l("Betrag"),
    "income": _l("Einnahmen"),
    "people": _l("Gezählt von"),
}
COUNT_LABELS = {
    CashCountKind.FLOAT: _l("Wechselgeld"),
    CashCountKind.SKIM: _l("Abschöpfung"),
    CashCountKind.FINAL: _l("Endstand"),
}
ZERO = Decimal("0.00")


def present_event(event: str, data: Mapping[str, Any]) -> dict[str, Any]:
    """Describes an event of a register in the language of the request.

    :param event: The stored event.
    :param data: Its stored details.
    :return: The details with ``part``, what the amount belongs to (the kind of count, the text of
        the expense or the income), and its ``amount``.
    """
    shown = dict(data)
    if data.get("count") in COUNT_LABELS:
        shown["part"] = str(COUNT_LABELS[CashCountKind(data["count"])])
    elif event.startswith("expense_"):
        shown["part"] = data.get("text", "")
    elif "income" in data:
        shown |= {"part": str(CASH_FIELDS["income"]), "amount": data["income"]}
    return shown


@dataclass(frozen=True)
class CashResult:
    """The figures of a register.

    :param start: Change put in at the start.
    :param counted: What was taken out in between and lay in it at the end.
    :param expenses: What was paid out of it.
    """

    start: Decimal
    counted: Decimal
    expenses: Decimal

    @property
    def earned(self) -> Decimal:
        """What the register brought: the money without the change.

        :return: Amount, negative when more was paid out than taken in.
        """
        return self.counted - self.start

    @property
    def income(self) -> Decimal:
        """What the guests paid.

        :return: Amount.
        """
        return self.earned + self.expenses


def result_of(register: PlanningCashRegister) -> CashResult:
    """Adds up the counts and expenses of a register.

    :param register: The register.
    :return: Its figures.
    """
    start = sum((c.amount for c in register.counts if c.kind == CashCountKind.FLOAT), ZERO)
    counted = sum((c.amount for c in register.counts if c.kind != CashCountKind.FLOAT), ZERO)
    return CashResult(start, counted, sum((e.amount for e in register.expenses), ZERO))


def final_count(register: PlanningCashRegister) -> PlanningCashCount | None:
    """Finds the count at the end.

    :param register: The register.
    :return: The count, ``None`` before it.
    """
    return next((c for c in register.counts if c.kind == CashCountKind.FINAL), None)


def shares(register: PlanningCashRegister) -> list[Decimal | None]:
    """Reads how the income is split.

    :param register: The register.
    :return: Share of each line; the only line has the whole income once the end is counted.
    """
    if len(register.lines) == 1:
        return [result_of(register).income if final_count(register) else None]
    return [line.amount for line in register.lines]
