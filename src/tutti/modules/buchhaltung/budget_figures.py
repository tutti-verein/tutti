# SPDX-License-Identifier: AGPL-3.0-or-later
"""Plan and actual of one thing, with what is left and the traffic light (#701).

Apart from ``budget_report.py``, which reads the books: names and pages only need these values.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

from tutti.models import EntryDirection
from tutti.modules.buchhaltung.tax import ZERO

# From this part of the plan on an expense gets a warning
WARN_FROM = Decimal("0.9")


class BudgetState(StrEnum):
    """How an expense stands against its plan (the traffic light)."""

    OK = "ok"
    WARNING = "warning"
    OVER = "over"


@dataclass(frozen=True)
class Figure:
    """Plan and actual of one thing.

    :param direction: Income or expenses.
    :param planned: The plan of the whole year, ``None`` when nothing is planned.
    :param actual: What was booked in the period.
    """

    direction: EntryDirection
    planned: Decimal | None
    actual: Decimal

    @property
    def rest(self) -> Decimal | None:
        """Computes what is left of the plan.

        :return: Plan minus actual, negative when it is exceeded; ``None`` without a plan.
        """
        return None if self.planned is None else self.planned - self.actual

    @property
    def percent(self) -> int | None:
        """Computes how much of the plan is reached.

        :return: Whole percent, ``None`` without a plan.
        """
        if not self.planned:
            return None
        return int((self.actual * 100 / self.planned).quantize(Decimal(1), ROUND_HALF_UP))

    @property
    def state(self) -> BudgetState | None:
        """Tells whether an expense is still within its plan.

        :return: The state by the exact amounts; ``None`` for income and without a plan.
        """
        if self.planned is None or self.direction != EntryDirection.OUT:
            return None
        if self.actual > self.planned:
            return BudgetState.OVER
        return BudgetState.WARNING if self.actual >= self.planned * WARN_FROM else BudgetState.OK


def difference(income: Figure, expenses: Figure) -> tuple[Decimal | None, Decimal]:
    """Computes what is left of the income after the expenses.

    :param income: The income.
    :param expenses: The expenses.
    :return: Planned and actual difference; the planned one is ``None`` when nothing is planned.
    """
    planned = None
    if income.planned is not None or expenses.planned is not None:
        planned = (income.planned or ZERO) - (expenses.planned or ZERO)
    return planned, income.actual - expenses.actual
