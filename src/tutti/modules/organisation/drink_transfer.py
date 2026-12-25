# SPDX-License-Identifier: AGPL-3.0-or-later
"""Drinks of an event in the account export and import (#1005), a part of ``transfer.py``.

``drinks_data`` describes the articles and deliveries of a project for ``export.json``,
``import_drinks`` creates them again. Prices and portions travel as text, containers as numbers.
What an article is compared with is found again among the registers and areas of the imported
project; when that did not arrive, the article comes without it.

``transfer.py`` imports this file when it needs it, like ``cash_transfer.py``: the module registry
loads that one before the services of the drinks can be imported.
"""

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from tutti.i18n import _
from tutti.models import (
    DrinkContainer,
    PlanningDrinkArticle,
    PlanningDrinkDelivery,
    PlanningProject,
)
from tutti.modules.organisation import drinks
from tutti.modules.organisation.cash_figures import CASH_KIND
from tutti.modules.organisation.cash_transfer import LINE_KIND, _money
from tutti.modules.organisation.drink_copies import MAX_ARTICLES, MAX_NAME, articles_of
from tutti.modules.organisation.drink_figures import DRINKS_KIND
from tutti.modules.organisation.transfer import (
    MAX_POSITION,
    _attempt,
    _day,
    _entries,
    _id,
    _Import,
    _quoted,
    _text,
    _whole,
)


def drinks_data(db: Session, project: PlanningProject) -> dict[str, Any]:
    """Describes the drinks of a project.

    :param db: Database session.
    :param project: The project.
    :return: JSON-compatible description with ``articles`` and ``deliveries``.
    """
    return {
        "articles": [
            {
                "id": str(article.id),
                "name": article.name,
                "position": article.position,
                "container": article.container.value,
                "portions": str(article.portions),
                "price": str(article.price),
                "purchase_price": _written(article.purchase_price),
                "deposit": _written(article.deposit),
                "cash_register": _id(article.register_id),
                "cash_line": _id(article.line_id),
                "area": _id(article.area_id),
                "returned": article.returned,
                "leftover": str(article.leftover),
                "free": str(article.free),
                "broken": str(article.broken),
            }
            for article in articles_of(db, project)
        ],
        "deliveries": [
            {
                "delivered_on": delivery.delivered_on.isoformat(),
                "note": delivery.note,
                "items": [
                    {"article": str(item.article_id), "quantity": item.quantity}
                    for item in delivery.items
                ],
            }
            for delivery in drinks.deliveries_of(db, project)
        ],
    }


def _written(value: Decimal | None) -> str | None:
    """Writes an amount that may be missing.

    :param value: The amount.
    :return: Euros as text.
    """
    return None if value is None else str(value)


def _optional(value: Any) -> Decimal | None:
    """Reads an amount that may be missing.

    :param value: The amount as text.
    :return: Euros.
    :raises ValueError: For something that is no number.
    """
    return None if value is None else _money(value)


def _article(
    run: _Import, project: PlanningProject, data: dict[str, Any], areas: dict[str, uuid.UUID]
) -> PlanningDrinkArticle:
    """Creates an article with its quantities.

    :param run: The import of the group.
    :param project: The new project.
    :param data: The article as exported.
    :param areas: New areas of the shift plan by their id in the export.
    :return: The article, added.
    :raises PlanningError: When a value breaks a rule.
    :raises ValueError: For a broken value.
    """
    register_id = run.objects.get((CASH_KIND, str(data.get("cash_register"))))
    line_id = run.objects.get((LINE_KIND, str(data.get("cash_line"))))
    if data.get("cash_line") and line_id is None:
        # Without its kind of income it would be compared with everything the register took in
        register_id = None
    rests = {
        key: drinks.checked_portions(_money(data.get(key, "0")), key)
        for key in ("leftover", "free", "broken")
    }
    article = PlanningDrinkArticle(
        id=uuid.uuid4(),
        group_id=run.group.id,
        project_id=project.id,
        position=_whole(data.get("position"), 0, MAX_POSITION, 0),
        returned=_whole(data.get("returned"), 0, drinks.MAX_CONTAINERS, 0),
        **rests,
    )
    drinks._apply(  # noqa: SLF001
        run.db,
        article,
        drinks.ArticleValues(
            name=_text(data.get("name"), MAX_NAME) or "",
            container=DrinkContainer(str(data.get("container"))),
            portions=_money(data.get("portions")),
            price=_money(data.get("price")),
            purchase_price=_optional(data.get("purchase_price")),
            deposit=_optional(data.get("deposit")),
            register_id=register_id,
            line_id=line_id if register_id else None,
            area_id=None if register_id else areas.get(str(data.get("area"))),
        ),
    )
    run.db.add(article)
    return article


def _delivery(
    run: _Import, project: PlanningProject, data: dict[str, Any], articles: dict[str, uuid.UUID]
) -> PlanningDrinkDelivery:
    """Creates a delivery.

    :param run: The import of the group.
    :param project: The new project.
    :param data: The delivery as exported.
    :param articles: New articles by their id in the export; the quantity of one that did not
        arrive is dropped.
    :return: The delivery, added.
    :raises PlanningError: When a value breaks a rule or nothing of it is left.
    :raises ValueError: Without a day.
    """
    day = _day(data.get("delivered_on"))
    if day is None:
        raise ValueError(data.get("delivered_on"))
    delivery = PlanningDrinkDelivery(
        id=uuid.uuid4(), group_id=run.group.id, project_id=project.id, version=1
    )
    drinks._apply_delivery(  # noqa: SLF001
        run.db,
        project.id,
        delivery,
        drinks.DeliveryValues(
            delivered_on=day,
            quantities={
                articles[str(item.get("article"))]: _whole(
                    item.get("quantity"), 0, drinks.MAX_CONTAINERS, 0
                )
                for item in _entries(data, "items")[:MAX_ARTICLES]
                if str(item.get("article")) in articles
            },
            note=_text(data.get("note"), drinks.MAX_NOTE) or "",
        ),
    )
    run.db.add(delivery)
    return delivery


def import_drinks(
    run: _Import,
    entry: dict[str, Any],
    project: PlanningProject,
    prefix: str,
    areas: dict[str, uuid.UUID],
) -> None:
    """Creates the drinks of a project of the archive, after its registers.

    :param run: The import of the group; ``objects`` gets the project as home of the history of
        its drinks.
    :param entry: The project as written by the export.
    :param project: The new project.
    :param prefix: Start of every note, names the project.
    :param areas: New areas of the shift plan by their id in the export.
    """
    data = entry.get("drinks")
    if not isinstance(data, dict):
        return
    if entry.get("id") is not None:
        run.objects[(DRINKS_KIND, str(entry["id"]))] = project.id
    articles: dict[str, uuid.UUID] = {}
    for each in _entries(data, "articles")[:MAX_ARTICLES]:
        article = _attempt(
            run.db,
            run.notes,
            _("{prefix} Artikel {name}").format(prefix=prefix, name=_quoted(each.get("name"))),
            lambda each=each: _article(run, project, each, areas),
        )
        if article is not None:
            articles[str(each.get("id"))] = article.id
    for each in _entries(data, "deliveries")[: drinks.MAX_DELIVERIES]:
        _attempt(
            run.db,
            run.notes,
            _("{prefix} Lieferung vom {day}").format(
                prefix=prefix, day=_quoted(each.get("delivered_on"))
            ),
            lambda each=each: _delivery(run, project, each, articles),
        )
