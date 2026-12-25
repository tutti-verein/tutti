# SPDX-License-Identifier: AGPL-3.0-or-later
"""Articles of the drinks as part of copies and templates of a project (#1005).

A copy takes articles and prices along, never quantities, and never the cash register an article
was compared with: the registers of the next festival are new. An area of the shift plan is found
again by its name.

Apart from ``drinks.py``, because the package registers this part when it is loaded, before the
module registry exists.
"""

import uuid
from collections.abc import Iterable, Mapping
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.error_codes import coded
from tutti.i18n import _
from tutti.models import DrinkContainer, Group, PlanningDrinkArticle, PlanningProject
from tutti.modules.organisation.blueprint import COPY_PARTS, Anchor, CopyPart
from tutti.modules.organisation.drink_figures import ZERO
from tutti.modules.organisation.service import PlanningError
from tutti.modules.organisation.shifts import areas
from tutti.modules.organisation.value_checks import checked_amount, required_text, short_text

# Key of the drinks among the parts of a copy (``blueprint.COPY_PARTS``)
DRINKS_PART_KEY = "drinks"
MAX_ARTICLES = 100
MAX_NAME = 100
# Portions of a container and of a rest; more is a typing error
MAX_PORTIONS = Decimal("9999.99")
MAX_REST = Decimal("999999.99")


def articles_of(db: Session, project: PlanningProject) -> list[PlanningDrinkArticle]:
    """Lists the articles of a project.

    :param db: Database session.
    :param project: The project, of the group of the request.
    :return: Articles in their order, as they are in the database now.
    """
    return list(
        db.scalars(
            select(PlanningDrinkArticle)
            .where(PlanningDrinkArticle.project_id == project.id)
            .order_by(PlanningDrinkArticle.position, PlanningDrinkArticle.name)
            .execution_options(populate_existing=True)
        )
    )


def checked_portions(value: Decimal, field_name: str, most: Decimal = MAX_REST) -> Decimal:
    """Checks a number of portions.

    :param value: The number, half a portion is fine.
    :param field_name: Form field for the message.
    :param most: The largest one.
    :return: The number with two decimals.
    :raises PlanningError: When it is negative, too large or has more decimals.
    """
    if not value.is_finite() or not 0 <= value <= most or value != value.quantize(ZERO):
        raise PlanningError(
            _("Bitte eine Zahl ab 0 mit höchstens zwei Nachkommastellen angeben."), field_name
        )
    return value.quantize(ZERO)


def next_position(db: Session, project_id: uuid.UUID, more: int = 1) -> int:
    """Finds the place of the next article.

    :param db: Database session.
    :param project_id: The project, its group is locked.
    :param more: How many are added.
    :return: Position behind the last one.
    :raises PlanningError: When the project would have too many.
    """
    count, last = db.execute(
        select(func.count(), func.max(PlanningDrinkArticle.position)).where(
            PlanningDrinkArticle.project_id == project_id
        )
    ).one()
    if count + more > MAX_ARTICLES:
        raise coded(
            PlanningError(
                _("Ein Projekt hat höchstens {count} Artikel.").format(count=MAX_ARTICLES)
            ),
            "limit_reached",
        )
    return (last or 0) + 1


def add_articles(
    db: Session, project: PlanningProject, entries: Iterable[Mapping[str, Any]]
) -> int:
    """Adds articles of a copy or template, without quantities.

    An area of the shift plan is found again by its name; registers do not come along.

    :param db: Database session.
    :param project: The project.
    :param entries: Articles as ``read_part`` or ``_check_part`` give them.
    :return: How many were added, without those whose name is there already.
    :raises PlanningError: When the project would have too many.
    """
    present = {article.name.casefold() for article in articles_of(db, project)}
    new = [entry for entry in entries if entry["name"].casefold() not in present]
    if not new:
        return 0
    position = next_position(db, project.id, len(new))
    by_name = {area.name.casefold(): area.id for area in areas(db, project)}
    for number, entry in enumerate(new):
        area = entry.get("area")
        db.add(
            PlanningDrinkArticle(
                group_id=project.group_id,
                project_id=project.id,
                position=position + number,
                name=entry["name"],
                container=DrinkContainer(entry["container"]),
                portions=Decimal(entry["portions"]),
                price=Decimal(entry["price"]),
                purchase_price=_optional(entry.get("purchase_price")),
                deposit=_optional(entry.get("deposit")),
                area_id=by_name.get(area.casefold()) if area else None,
            )
        )
    db.flush()
    return len(new)


def _optional(value: str | None) -> Decimal | None:
    """Reads an amount that may be missing.

    :param value: Euros as text.
    :return: The amount.
    """
    return None if value is None else Decimal(value)


def read_part(db: Session, project: PlanningProject, anchor: date | None) -> dict[str, Any]:
    """Reads the articles with their prices, without any quantity.

    :param db: Database session.
    :param project: The project.
    :param anchor: Anchor day; articles have no days.
    :return: JSON data, empty when the project has no articles.
    """
    del anchor
    names = {area.id: area.name for area in areas(db, project)}
    entries = [
        {
            "name": article.name,
            "container": article.container.value,
            "portions": str(article.portions),
            "price": str(article.price),
            "purchase_price": _written(article.purchase_price),
            "deposit": _written(article.deposit),
            "area": names.get(article.area_id) if article.area_id else None,
        }
        for article in articles_of(db, project)
    ]
    return {"articles": entries} if entries else {}


def _written(value: Decimal | None) -> str | None:
    """Writes an amount that may be missing.

    :param value: The amount.
    :return: Euros as text.
    """
    return None if value is None else str(value)


def _number(value: Any, path: str) -> Decimal:
    """Reads a number of a template or an import.

    :param value: The number as text.
    :param path: Where it stands, for the message.
    :return: The number, its range is checked by the caller.
    :raises PlanningError: When it is none.
    """
    try:
        if isinstance(value, str) and len(value) <= 20:
            return Decimal(value)
    except InvalidOperation:
        pass
    raise PlanningError(_("Mengen und Preise der Getränke sind Zahlen als Text."), path)


def _check_part(data: Any) -> dict[str, Any]:
    """Checks the drinks of a template, an import or the API and cleans them.

    :param data: The data.
    :return: The cleaned data, empty without articles.
    :raises PlanningError: For a structure or value that breaks a rule.
    """
    if not data:
        return {}
    entries = data.get("articles") if isinstance(data, dict) else None
    if not isinstance(entries, list) or not all(isinstance(each, dict) for each in entries):
        raise PlanningError(_("Die Getränke der Vorlage sind keine Liste."), "extras.drinks")
    if len(entries) > MAX_ARTICLES:
        raise PlanningError(
            _("Ein Projekt hat höchstens {count} Artikel.").format(count=MAX_ARTICLES),
            "extras.drinks",
        )
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        path = f"extras.drinks.articles.{index}"
        name, area = entry.get("name"), entry.get("area")
        if not isinstance(name, str) or not (area is None or isinstance(area, str)):
            raise PlanningError(_("Name und Bereich eines Artikels sind Texte."), path)
        name = required_text(name, path, _("Name"), MAX_NAME)
        if name.casefold() in seen:
            raise PlanningError(_("Ein Artikel steht zweimal in der Liste."), path)
        seen.add(name.casefold())
        try:
            container = DrinkContainer(str(entry.get("container")))
        except ValueError:
            raise PlanningError(_("Dieses Gebinde gibt es nicht."), path) from None
        portions = checked_portions(_number(entry.get("portions"), path), path, MAX_PORTIONS)
        if not portions:
            raise PlanningError(_("Ein Gebinde ergibt mindestens eine Portion."), path)
        prices = {
            key: None
            if entry.get(key) is None and key != "price"
            else str(checked_amount(_number(entry.get(key), path), path))
            for key in ("price", "purchase_price", "deposit")
        }
        result.append(
            {
                "name": name,
                "container": container.value,
                "portions": str(portions),
                **prices,
                "area": short_text(area or "", path, _("Bereich"), 200) or None,
            }
        )
    return {"articles": result} if result else {}


def _write_part(
    db: Session,
    group: Group,
    project: PlanningProject,
    data: Any,
    anchor: Anchor,
    keep_people: bool,
) -> None:
    """Creates the articles in a new project, after its shift plan.

    :param db: Database session.
    :param group: Group of the new project.
    :param project: The new project.
    :param data: Value of ``read_part`` or ``_check_part``.
    :param anchor: Unused, articles have no days.
    :param keep_people: Unused, articles name nobody.
    """
    del group, anchor, keep_people
    if isinstance(data, dict) and data:
        add_articles(db, project, data.get("articles") or [])


DRINKS_PART = CopyPart(
    key=DRINKS_PART_KEY, read_project=read_part, write_project=_write_part, check=_check_part
)
if all(part.key != DRINKS_PART_KEY for part in COPY_PARTS):
    COPY_PARTS.append(DRINKS_PART)
