# SPDX-License-Identifier: AGPL-3.0-or-later
"""Helpers of the tests for the drinks of an event (#1005): eight articles, two deliveries and what
was left, worked out by hand, and the register that took the money in."""

import uuid
from datetime import date
from decimal import Decimal

from tests.cash_helpers import Festival
from tutti.models import (
    CashCountKind,
    DrinkContainer,
    PlanningCashRegister,
    PlanningDrinkArticle,
)
from tutti.modules.organisation import cash, drinks

# Name, container, portions, price, purchase price, deposit; containers of both deliveries,
# returned; portions left, free, broken
ARTICLES = (
    ("Bier vom Fass", "keg", "75", "3.50", "72.00", "30.00", 3, 1, 1, "15", "10", "5"),
    ("Radler", "crate", "20", "3.50", "17.90", "3.10", 5, 2, 2, "5", "0", "1"),
    ("Bier alkoholfrei", "crate", "20", "3.50", "18.50", "3.10", 2, 0, 0, "7", "3", "0"),
    ("Mineralwasser", "crate", "12", "2.50", "6.90", "3.30", 6, 0, 1, "4", "20", "0"),
    ("Apfelschorle", "crate", "20", "2.50", "14.80", "4.50", 4, 1, 1, "10", "0", "0"),
    ("Limonade", "crate", "24", "2.00", "15.60", "5.10", 3, 0, 0, "12", "0", "0"),
    ("Weißwein", "bottle", "5", "4.00", "6.40", None, 12, 6, 4, "2.5", "0", "0"),
    ("Sekt", "bottle", "7", "3.00", None, None, 10, 0, 3, "4", "5", "0"),
)  # fmt: skip
# What that makes: portions used and euros expected
RESULTS = (
    ("210", "682.50"),
    ("95", "329.00"),
    ("33", "105.00"),
    ("56", "90.00"),
    ("70", "175.00"),
    ("60", "120.00"),
    ("67.5", "270.00"),
    ("45", "120.00"),
)
EXPECTED = Decimal("1891.50")
FIRST_DAY, SECOND_DAY = date(2026, 5, 1), date(2026, 5, 2)


def add_article(
    fest: Festival,
    name: str = "Bier",
    register: PlanningCashRegister | None = None,
    line: uuid.UUID | None = None,
    area: uuid.UUID | None = None,
    **values: object,
) -> PlanningDrinkArticle:
    """Adds a crate with 20 portions of 3 €.

    :param fest: The festival.
    :param name: Its name.
    :param register: Register it is compared with.
    :param line: Kind of income of that register.
    :param area: Area of the shift plan instead.
    :param values: Further values of ``ArticleValues``.
    :return: The article, committed.
    """
    entered = {
        "container": DrinkContainer.CRATE,
        "portions": Decimal(20),
        "price": Decimal(3),
        **values,
    }
    article = drinks.create_article(
        fest.db,
        fest.project,
        drinks.ArticleValues(
            name,
            register_id=register.id if register else None,
            line_id=line,
            area_id=area,
            **entered,  # type: ignore[arg-type]
        ),
    )
    fest.db.commit()
    return article


def deliver(fest: Festival, quantities: dict[uuid.UUID, int], day: date = FIRST_DAY) -> None:
    """Records a delivery.

    :param fest: The festival.
    :param quantities: Containers by article.
    :param day: Its day.
    """
    drinks.create_delivery(fest.db, fest.project, drinks.DeliveryValues(day, quantities))
    fest.db.commit()


def eight_articles(
    fest: Festival, register: PlanningCashRegister | None = None
) -> list[PlanningDrinkArticle]:
    """Writes the articles of ``ARTICLES`` with both deliveries and what was left.

    :param fest: The festival.
    :param register: Register that sells them.
    :return: The articles in their order.
    """
    articles = [
        add_article(
            fest,
            row[0],
            register,
            container=DrinkContainer(row[1]),
            portions=Decimal(row[2]),
            price=Decimal(row[3]),
            purchase_price=Decimal(row[4]) if row[4] else None,
            deposit=Decimal(row[5]) if row[5] else None,
        )
        for row in ARTICLES
    ]
    for column, day in ((6, FIRST_DAY), (7, SECOND_DAY)):
        deliver(fest, {a.id: row[column] for a, row in zip(articles, ARTICLES, strict=True)}, day)
    drinks.save_rests(
        fest.db,
        fest.project,
        {
            a.id: drinks.RestValues(row[8], Decimal(row[9]), Decimal(row[10]), Decimal(row[11]), 1)
            for a, row in zip(articles, ARTICLES, strict=True)
        },
    )
    fest.db.commit()
    return articles


def counted_register(fest: Festival, *lines: cash.LineValues) -> PlanningCashRegister:
    """Adds a register that took in 1.850 €: 50 € change, 1.900 € at the end.

    :param fest: The festival.
    :param lines: Kinds of income, none for one.
    :return: The register, counted and still open.
    """
    register = fest.register("Kasse Getränke", *lines)
    fest.count(register, CashCountKind.FLOAT, {1000: 5})
    fest.count(register, CashCountKind.FINAL, {5000: 38})
    return register
