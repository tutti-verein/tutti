# SPDX-License-Identifier: AGPL-3.0-or-later
"""Drinks of an event by consumption (#1005): the only place that writes them.

Festivals buy their drinks on commission: the brewery takes back what stayed closed and charges
the rest. From what was used follows what should have been taken in, a check of the money that
needs no till system.

- **Articles.** A project has its drinks with the container they come in, the portions it gives
  and the prices. Names are unique within a project.
- **Quantities.** Every delivery is entered with its containers. At the end each article gets what
  went back full, what is left in opened containers, what was given away and what broke. The
  figures are calculated (``drink_figures.py``), nothing is stored twice.
- **Comparison.** An article may name a cash register, one kind of income of it or an area of the
  shift plan; ``compared`` puts the expected money beside the income counted there. The same money
  never counts twice: once an article names an area, its registers belong to that area, and once
  one names a whole register, its kinds of income belong to it (``_pool``).
- **Who sees it.** Prices and income are money of the club: everything needs
  ``organisation.kasse``, like setting up the registers. All of it works without the bookkeeping.
- **Copies.** Templates and copies of a project take articles and prices along
  (``drink_copies.py``), never quantities. A template shows its prices only with the right
  (``shown_plan``), and saving one without it keeps them (``keep_drinks``).

Every function that writes locks the group first and never commits.
"""

import uuid
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from tutti.access import GroupContext
from tutti.date_limits import check_days
from tutti.error_codes import coded
from tutti.history.service import record_event
from tutti.i18n import _
from tutti.models import (
    CashRegisterStatus,
    DrinkContainer,
    Group,
    PlanningCashRegister,
    PlanningDrinkArticle,
    PlanningDrinkDelivery,
    PlanningDrinkDeliveryItem,
    PlanningProject,
    PlanningShiftArea,
)
from tutti.modules.organisation.access import CASH
from tutti.modules.organisation.blueprint import Blueprint
from tutti.modules.organisation.cash import REGISTER_PARTS, missing
from tutti.modules.organisation.cash_figures import final_count, result_of, shares
from tutti.modules.organisation.drink_copies import (
    DRINKS_PART_KEY,
    MAX_NAME,
    MAX_PORTIONS,
    add_articles,
    articles_of,
    checked_portions,
    next_position,
    read_part,
)
from tutti.modules.organisation.drink_figures import (
    DRINKS_KIND,
    ZERO,
    Comparison,
    DrinkFigures,
    together,
)
from tutti.modules.organisation.service import PlanningError
from tutti.modules.organisation.shifts import areas
from tutti.modules.organisation.value_checks import (
    checked_amount,
    lock_group,
    required_text,
    short_text,
)

MAX_DELIVERIES = 100
MAX_NOTE = 300
# Containers of one delivery or return; more is a typing error
MAX_CONTAINERS = 9_999
# Projects offered to take articles from
MAX_SOURCES = 50


# --- Values -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ArticleValues:
    """An article as entered.

    :param name: Name of the drink ("Helles vom Fass 0,5 l").
    :param container: What the supplier delivers it in.
    :param portions: What one container gives.
    :param price: Price of a portion for the guests.
    :param purchase_price: Price of a container, without the deposit.
    :param deposit: Deposit of a container.
    :param register_id: Cash register that sells it.
    :param line_id: Kind of income of that register, when it sells more than drinks.
    :param area_id: Area of the shift plan instead of a register.
    """

    name: str
    container: DrinkContainer
    portions: Decimal
    price: Decimal
    purchase_price: Decimal | None = None
    deposit: Decimal | None = None
    register_id: uuid.UUID | None = None
    line_id: uuid.UUID | None = None
    area_id: uuid.UUID | None = None


@dataclass(frozen=True)
class RestValues:
    """What was left of an article at the end.

    :param returned: Full containers that went back.
    :param leftover: Portions left in opened containers.
    :param free: Portions given away.
    :param broken: Portions broken or spilled.
    :param version: Version of the article the numbers were entered on.
    """

    returned: int = 0
    leftover: Decimal = ZERO
    free: Decimal = ZERO
    broken: Decimal = ZERO
    version: int | None = None


@dataclass(frozen=True)
class DeliveryValues:
    """A delivery as entered.

    :param delivered_on: Its day.
    :param quantities: Containers by article, zero for what did not come.
    :param note: Supplier or number of the delivery note.
    """

    delivered_on: date
    quantities: Mapping[uuid.UUID, int] = field(default_factory=dict)
    note: str = ""


# --- Loading ------------------------------------------------------------------------------------


def deliveries_of(db: Session, project: PlanningProject) -> list[PlanningDrinkDelivery]:
    """Lists the deliveries of a project.

    :param db: Database session.
    :param project: The project, of the group of the request.
    :return: Deliveries with their items, the oldest first.
    """
    return list(
        db.scalars(
            select(PlanningDrinkDelivery)
            .where(PlanningDrinkDelivery.project_id == project.id)
            .order_by(PlanningDrinkDelivery.delivered_on, PlanningDrinkDelivery.created_at)
            .options(selectinload(PlanningDrinkDelivery.items))
            .execution_options(populate_existing=True)
        )
    )


def article_in_group(db: Session, group: Group, article_id: uuid.UUID) -> PlanningDrinkArticle:
    """Loads an article of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param article_id: Its id.
    :return: The article.
    :raises LookupError: For one of another group.
    """
    article = db.get(PlanningDrinkArticle, article_id)
    if article is None or article.group_id != group.id:
        raise LookupError(article_id)
    return article


def delivery_in_group(db: Session, group: Group, delivery_id: uuid.UUID) -> PlanningDrinkDelivery:
    """Loads a delivery of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param delivery_id: Its id.
    :return: The delivery.
    :raises LookupError: For one of another group.
    """
    delivery = db.get(PlanningDrinkDelivery, delivery_id)
    if delivery is None or delivery.group_id != group.id:
        raise LookupError(delivery_id)
    return delivery


def _relock[Row: (PlanningDrinkArticle, PlanningDrinkDelivery)](
    db: Session, row: Row, version: int | None
) -> None:
    """Locks the group and reads an article or a delivery again for a change.

    :param db: Database session.
    :param row: The row as loaded by the route.
    :param version: Version the change was made on, ``None`` when it does not matter.
    :raises LookupError: When it was deleted meanwhile.
    :raises PlanningError: When somebody else changed it.
    """
    model = type(row)
    lock_group(db, row.group_id)
    if (
        db.scalar(
            select(model)
            .where(model.id == row.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        is None
    ):
        raise LookupError(row.id)
    _check_version(row.version, version)
    row.version += 1


def _check_version(stored: int, seen: int | None) -> None:
    """Checks that somebody changes the figures as they are.

    :param stored: Version in the database.
    :param seen: Version the form or the app showed.
    :raises PlanningError: When it changed since.
    """
    if seen is not None and seen != stored:
        raise coded(
            PlanningError(
                _("Jemand hat die Getränke inzwischen geändert. Bitte sieh dir den Stand noch an."),
                "version",
            ),
            "version_conflict",
        )


def _event(
    db: Session, project_id: uuid.UUID, group_id: uuid.UUID, event: str, **data: Any
) -> None:
    """Notes a change in the history of the drinks of a project.

    :param db: Database session.
    :param project_id: The project, whose id the history of its drinks has.
    :param group_id: Its group.
    :param event: What happened.
    :param data: Details.
    """
    record_event(
        db, group_id=group_id, kind=DRINKS_KIND, object_id=project_id, event=event, data=data
    )


# --- Checks -------------------------------------------------------------------------------------


def _containers(value: int, field_name: str) -> int:
    """Checks a number of containers.

    :param value: The number.
    :param field_name: Form field for the message.
    :return: The number.
    :raises PlanningError: When it is negative or a typing error.
    """
    if not 0 <= value <= MAX_CONTAINERS:
        raise PlanningError(
            _("Bitte eine Anzahl von 0 bis {max} angeben.").format(max=MAX_CONTAINERS), field_name
        )
    return value


def _price(value: Decimal | None, field_name: str) -> Decimal | None:
    """Checks a price that may be left out.

    :param value: Euros.
    :param field_name: Form field for the message.
    :return: The amount with cents, ``None`` for none.
    :raises PlanningError: When it is no valid amount.
    """
    return None if value is None else checked_amount(value, field_name)


def _apply(db: Session, article: PlanningDrinkArticle, values: ArticleValues) -> None:
    """Writes entered values to an article.

    :param db: Database session.
    :param article: The locked or new article.
    :param values: The values.
    :raises PlanningError: When one breaks a rule.
    """
    name = required_text(values.name, "name", _("Name"), MAX_NAME)
    same = select(PlanningDrinkArticle.id).where(
        PlanningDrinkArticle.project_id == article.project_id,
        PlanningDrinkArticle.id != article.id,
        func.lower(PlanningDrinkArticle.name) == name.lower(),
    )
    if db.scalar(same) is not None:
        raise coded(
            PlanningError(_("Diesen Artikel gibt es im Projekt schon."), "name"), "already_exists"
        )
    portions = checked_portions(values.portions, "portions", MAX_PORTIONS)
    if not portions:
        raise PlanningError(_("Ein Gebinde ergibt mindestens eine Portion."), "portions")
    price = checked_amount(values.price, "price")
    purchase_price = _price(values.purchase_price, "purchase_price")
    deposit = _price(values.deposit, "deposit")
    _check_target(db, article.project_id, values)
    article.name, article.container, article.portions = name, values.container, portions
    article.price, article.purchase_price, article.deposit = price, purchase_price, deposit
    article.register_id, article.line_id = values.register_id, values.line_id
    article.area_id = values.area_id


def _check_target(db: Session, project_id: uuid.UUID, values: ArticleValues) -> None:
    """Checks what an article is compared with.

    :param db: Database session.
    :param project_id: Project of the article.
    :param values: The values.
    :raises PlanningError: For a register, kind of income or area of another project, or both a
        register and an area.
    """
    if values.area_id is not None:
        area = db.get(PlanningShiftArea, values.area_id)
        if area is None or area.project_id != project_id or values.register_id is not None:
            raise PlanningError(_("Diesen Bereich gibt es im Projekt nicht."), "area_id")
    if values.register_id is None:
        if values.line_id is not None:
            raise PlanningError(_("Diese Kasse gibt es im Projekt nicht."), "register_id")
        return
    register = db.get(PlanningCashRegister, values.register_id)
    if register is None or register.project_id != project_id:
        raise PlanningError(_("Diese Kasse gibt es im Projekt nicht."), "register_id")
    if values.line_id is not None and all(each.id != values.line_id for each in register.lines):
        raise PlanningError(_("Diese Kasse gibt es im Projekt nicht."), "line_id")


def _target_label(db: Session, article: PlanningDrinkArticle) -> str | None:
    """Names what an article is compared with, for the history.

    :param db: Database session.
    :param article: The article.
    :return: Name of the register, its kind of income or the area, ``None`` for nothing.
    """
    if article.area_id is not None:
        return db.get_one(PlanningShiftArea, article.area_id).name
    if article.register_id is None:
        return None
    register = db.get_one(PlanningCashRegister, article.register_id)
    line = next((each.text for each in register.lines if each.id == article.line_id), None)
    return f"{register.name}: {line}" if line and len(register.lines) > 1 else register.name


def _changes(before: Mapping[str, Any], row: object) -> dict[str, list[Any]]:
    """Compares a row with what it was.

    :param before: Value by name of the column.
    :param row: The row as it is now.
    :return: Old and new value of every column that changed.
    """
    return {
        key: [old, getattr(row, key)] for key, old in before.items() if getattr(row, key) != old
    }


# --- Articles -----------------------------------------------------------------------------------

_ARTICLE_COLUMNS = ("name", "container", "portions", "price", "purchase_price", "deposit")
_REST_COLUMNS = ("returned", "leftover", "free", "broken")


def create_article(
    db: Session, project: PlanningProject, values: ArticleValues
) -> PlanningDrinkArticle:
    """Adds an article to a project.

    :param db: Database session.
    :param project: The project, of the group of the request.
    :param values: The article as entered.
    :return: The article, flushed.
    :raises PlanningError: When a value breaks a rule or the project has too many.
    """
    lock_group(db, project.group_id)
    article = PlanningDrinkArticle(
        id=uuid.uuid4(),
        group_id=project.group_id,
        project_id=project.id,
        position=next_position(db, project.id),
        version=1,
        returned=0,
        leftover=ZERO,
        free=ZERO,
        broken=ZERO,
    )
    _apply(db, article, values)
    db.add(article)
    db.flush()
    _event(db, project.id, project.group_id, "drink_added", name=article.name)
    return article


def update_article(
    db: Session, article: PlanningDrinkArticle, values: ArticleValues, version: int | None = None
) -> None:
    """Changes an article; its quantities stay.

    :param db: Database session.
    :param article: The article.
    :param values: The values as entered.
    :param version: Version the form showed.
    :raises PlanningError: When it changed meanwhile or a value breaks a rule.
    :raises LookupError: When it was deleted meanwhile.
    """
    _relock(db, article, version)
    before = {key: getattr(article, key) for key in _ARTICLE_COLUMNS}
    target = _target_label(db, article)
    _apply(db, article, values)
    db.flush()
    changes = _changes(before, article)
    if (new_target := _target_label(db, article)) != target:
        changes["target"] = [target, new_target]
    _event(
        db,
        article.project_id,
        article.group_id,
        "drink_changed",
        name=article.name,
        changes=changes,
    )


def delete_article(db: Session, article: PlanningDrinkArticle, version: int | None = None) -> None:
    """Deletes an article with its quantities; a delivery that brought nothing else goes too.

    :param db: Database session.
    :param article: The article.
    :param version: Version the page showed.
    :raises PlanningError: When it changed meanwhile.
    :raises LookupError: When it was deleted meanwhile.
    """
    _relock(db, article, version)
    _event(db, article.project_id, article.group_id, "drink_deleted", name=article.name)
    for delivery in deliveries_of(db, db.get_one(PlanningProject, article.project_id)):
        if all(item.article_id == article.id for item in delivery.items):
            db.delete(delivery)
    db.flush()
    db.delete(article)
    db.flush()


def save_rests(db: Session, project: PlanningProject, rests: Mapping[uuid.UUID, RestValues]) -> int:
    """Records what was left of the articles, e.g. all of them from one form.

    An article whose numbers stay the same is left alone, so two people may count different
    articles with the same form.

    :param db: Database session.
    :param project: The project, of the group of the request.
    :param rests: Numbers by article; articles left out keep theirs.
    :return: How many articles changed.
    :raises PlanningError: For a wrong number, its field is ``<name>_<id of the article>``, or when
        somebody else changed the article meanwhile.
    :raises LookupError: For an article the project does not have.
    """
    lock_group(db, project.group_id)
    found = {article.id: article for article in articles_of(db, project)}
    if unknown := rests.keys() - found.keys():
        raise LookupError(next(iter(unknown)))
    changed = 0
    for article_id, values in rests.items():
        article = found[article_id]
        new = {
            "returned": _containers(values.returned, f"returned_{article_id}"),
            **{
                key: checked_portions(getattr(values, key), f"{key}_{article_id}")
                for key in _REST_COLUMNS[1:]
            },
        }
        before = {key: getattr(article, key) for key in _REST_COLUMNS}
        if before == new:
            continue
        _check_version(article.version, values.version)
        for key, value in new.items():
            setattr(article, key, value)
        article.version += 1
        changed += 1
        _event(
            db,
            project.id,
            project.group_id,
            "rest_counted",
            name=article.name,
            changes=_changes(before, article),
        )
    db.flush()
    return changed


# --- Deliveries ---------------------------------------------------------------------------------


def _apply_delivery(
    db: Session, project_id: uuid.UUID, delivery: PlanningDrinkDelivery, values: DeliveryValues
) -> None:
    """Writes entered values to a delivery.

    :param db: Database session.
    :param project_id: Its project, whose group is locked.
    :param delivery: The locked or new delivery.
    :param values: The values.
    :raises PlanningError: For a wrong number, its field is ``quantity_<id of the article>``, or a
        delivery of nothing.
    :raises LookupError: For an article the project does not have.
    """
    check_days(PlanningError, delivery, delivered_on=values.delivered_on)
    known = set(
        db.scalars(
            select(PlanningDrinkArticle.id).where(PlanningDrinkArticle.project_id == project_id)
        )
    )
    quantities = {}
    for article_id, quantity in values.quantities.items():
        if article_id not in known:
            raise LookupError(article_id)
        if _containers(quantity, f"quantity_{article_id}"):
            quantities[article_id] = quantity
    if not quantities:
        raise PlanningError(_("Bitte bei mindestens einem Artikel eine Anzahl eintragen."), "items")
    delivery.delivered_on = values.delivered_on
    delivery.note = short_text(values.note, "note", _("Notiz"), MAX_NOTE) or None
    present = {item.article_id: item for item in delivery.items}
    items = []
    for article_id, quantity in quantities.items():
        item = present.get(article_id) or PlanningDrinkDeliveryItem(
            group_id=delivery.group_id, article_id=article_id
        )
        item.quantity = quantity
        items.append(item)
    delivery.items = items


def create_delivery(
    db: Session, project: PlanningProject, values: DeliveryValues
) -> PlanningDrinkDelivery:
    """Records a delivery.

    :param db: Database session.
    :param project: The project, of the group of the request.
    :param values: The delivery as entered.
    :return: The delivery, flushed.
    :raises PlanningError: When a value breaks a rule or the project has too many.
    :raises LookupError: For an article the project does not have.
    """
    lock_group(db, project.group_id)
    count = db.scalar(select(func.count()).where(PlanningDrinkDelivery.project_id == project.id))
    if (count or 0) >= MAX_DELIVERIES:
        raise coded(
            PlanningError(
                _("Ein Projekt hat höchstens {count} Lieferungen.").format(count=MAX_DELIVERIES)
            ),
            "limit_reached",
        )
    delivery = PlanningDrinkDelivery(
        id=uuid.uuid4(), group_id=project.group_id, project_id=project.id, version=1
    )
    _apply_delivery(db, project.id, delivery, values)
    db.add(delivery)
    db.flush()
    _event(
        db,
        project.id,
        project.group_id,
        "delivery_added",
        delivered_on=delivery.delivered_on,
        quantity=sum(item.quantity for item in delivery.items),
    )
    return delivery


def update_delivery(
    db: Session, delivery: PlanningDrinkDelivery, values: DeliveryValues, version: int | None = None
) -> None:
    """Corrects a delivery.

    :param db: Database session.
    :param delivery: The delivery.
    :param values: The whole delivery as it shall be.
    :param version: Version the form showed.
    :raises PlanningError: When it changed meanwhile or a value breaks a rule.
    :raises LookupError: When it was deleted meanwhile or for an unknown article.
    """
    _relock(db, delivery, version)
    db.refresh(delivery, ["items"])
    day, came = delivery.delivered_on, {i.article_id: i.quantity for i in delivery.items}
    _apply_delivery(db, delivery.project_id, delivery, values)
    db.flush()
    now = {item.article_id: item.quantity for item in delivery.items}
    names = {
        article_id: name
        for article_id, name in db.execute(
            select(PlanningDrinkArticle.id, PlanningDrinkArticle.name)
            .where(PlanningDrinkArticle.project_id == delivery.project_id)
            .order_by(PlanningDrinkArticle.position, PlanningDrinkArticle.name)
        )
        if came.get(article_id) != now.get(article_id)
    }
    changes: dict[str, list[Any]] = {}
    if day != delivery.delivered_on:
        changes["delivered_on"] = [day, delivery.delivered_on]
    if names:
        # Only the articles whose number changed: "5 × Bier, 3 × Wein"
        changes["items"] = [
            ", ".join(f"{numbers.get(key, 0)} × {name}" for key, name in names.items())
            for numbers in (came, now)
        ]
    _event(
        db,
        delivery.project_id,
        delivery.group_id,
        "delivery_changed",
        delivered_on=delivery.delivered_on,
        changes=changes,
    )


def delete_delivery(
    db: Session, delivery: PlanningDrinkDelivery, version: int | None = None
) -> None:
    """Deletes a delivery.

    :param db: Database session.
    :param delivery: The delivery.
    :param version: Version the page showed.
    :raises PlanningError: When it changed meanwhile.
    :raises LookupError: When it was deleted meanwhile.
    """
    _relock(db, delivery, version)
    _event(
        db,
        delivery.project_id,
        delivery.group_id,
        "delivery_deleted",
        delivered_on=delivery.delivered_on,
    )
    db.delete(delivery)
    db.flush()


# --- The settlement -----------------------------------------------------------------------------


@dataclass(frozen=True)
class DrinksView:
    """The drinks of a project with everything a page, the API or the PDF says about them.

    :param project: The project.
    :param rows: Figures of every article.
    :param deliveries: Deliveries, the oldest first.
    :param comparisons: Expected money beside the income, by register, kind of income or area.
    :param unassigned: What articles without any of these should have brought.
    """

    project: PlanningProject
    rows: Sequence[DrinkFigures]
    deliveries: Sequence[PlanningDrinkDelivery]
    comparisons: Sequence[Comparison]
    unassigned: Decimal

    @property
    def expected(self) -> Decimal:
        """What all articles should have brought.

        :return: Euros.
        """
        return sum((row.expected for row in self.rows), ZERO)

    @property
    def cost(self) -> Decimal | None:
        """What the supplier gets for all articles with a purchase price.

        :return: Euros, ``None`` when no article has one.
        """
        known = [row.cost for row in self.rows if row.cost is not None]
        return sum(known, ZERO) if known else None

    @property
    def cost_complete(self) -> bool:
        """Tells whether every article has a purchase price.

        :return: Whether ``cost`` is the whole cost of goods.
        """
        return all(row.cost is not None for row in self.rows)

    @property
    def deposit(self) -> Decimal:
        """Deposit that comes back with the empties.

        :return: Euros.
        """
        return sum((row.deposit for row in self.rows), ZERO)

    @property
    def total(self) -> Comparison | None:
        """All comparisons together.

        :return: The sum, ``None`` when no article is compared with anything.
        """
        return together(self.comparisons, _("Zusammen")) if self.comparisons else None


def view_of(db: Session, project: PlanningProject) -> DrinksView:
    """Calculates the drinks of a project.

    :param db: Database session.
    :param project: The project, of the group of the request.
    :return: The view.
    """
    deliveries = deliveries_of(db, project)
    delivered: dict[uuid.UUID, int] = defaultdict(int)
    for delivery in deliveries:
        for item in delivery.items:
            delivered[item.article_id] += item.quantity
    rows = [DrinkFigures(article, delivered[article.id]) for article in articles_of(db, project)]
    registers = list(
        db.scalars(
            select(PlanningCashRegister)
            .where(PlanningCashRegister.project_id == project.id)
            .order_by(PlanningCashRegister.position, PlanningCashRegister.name)
            .options(*REGISTER_PARTS)
        )
    )
    comparisons, unassigned = compared(rows, registers, areas(db, project))
    return DrinksView(project, rows, deliveries, comparisons, unassigned)


def compared(
    rows: Iterable[DrinkFigures],
    registers: Sequence[PlanningCashRegister],
    plan_areas: Sequence[PlanningShiftArea],
) -> tuple[list[Comparison], Decimal]:
    """Puts what articles should have brought beside the income of their registers.

    :param rows: Figures of the articles.
    :param registers: Registers of the project with their parts, in their order.
    :param plan_areas: Areas of its shift plan, in their order.
    :return: Comparisons, registers before areas, and the expected money of articles without any.
    """
    by_id = {register.id: register for register in registers}
    rows = list(rows)
    used_areas = {row.article.area_id for row in rows if row.article.area_id is not None}
    whole = {
        row.article.register_id
        for row in rows
        if row.article.register_id is not None and row.article.line_id is None
    }

    def pool(article: PlanningDrinkArticle) -> tuple[str, uuid.UUID] | None:
        """Finds the money an article is compared with.

        :param article: The article.
        :return: Kind and id of a register, a kind of income or an area, ``None`` for none.
        """
        register = by_id.get(article.register_id) if article.register_id else None
        if register is None:
            return ("area", article.area_id) if article.area_id is not None else None
        if register.area_id in used_areas and register.area_id is not None:
            return "area", register.area_id
        if article.line_id is not None and register.id not in whole and len(register.lines) > 1:
            return "line", article.line_id
        return "register", register.id

    expected: dict[tuple[str, uuid.UUID] | None, Decimal] = defaultdict(lambda: ZERO)
    for row in rows:
        expected[pool(row.article)] += row.expected
    found = []
    for register in registers:
        if (key := ("register", register.id)) in expected:
            found.append(_register_row(f"register:{register.id}", expected[key], register))
        for line, share in zip(register.lines, shares(register), strict=True):
            if (key := ("line", line.id)) in expected:
                # A share that was split before the count or an expense changed does not count
                open_step = {"negative": "split"}.get(missing(register), missing(register))
                found.append(
                    Comparison(
                        key=f"line:{line.id}",
                        label=f"{register.name}: {line.text}",
                        expected=expected[key],
                        actual=None if open_step else share,
                        missing=open_step,
                        provisional=register.status == CashRegisterStatus.OPEN,
                    )
                )
    for area in plan_areas:
        if (key := ("area", area.id)) in expected:
            own = [
                _register_row("", ZERO, register)
                for register in registers
                if register.area_id == area.id
            ]
            money = together(own, "")
            found.append(
                Comparison(
                    key=f"area:{area.id}",
                    label=area.name,
                    expected=expected[key],
                    actual=money.actual if own else None,
                    missing=money.missing if own else "register",
                    provisional=money.provisional,
                )
            )
    return found, expected[None]


def _register_row(key: str, expected: Decimal, register: PlanningCashRegister) -> Comparison:
    """Compares articles with the whole income of a register.

    :param key: Key of the row.
    :param expected: What the articles should have brought.
    :param register: The register.
    :return: The row; before the count at the end the income is not known.
    """
    counted = final_count(register) is not None
    return Comparison(
        key=key,
        label=register.name,
        expected=expected,
        actual=result_of(register).income if counted else None,
        missing="" if counted else "count",
        provisional=register.status == CashRegisterStatus.OPEN,
    )


# --- Copies and templates -----------------------------------------------------------------------


def source_projects(
    db: Session, project: PlanningProject, *, offset: int = 0, limit: int = MAX_SOURCES
) -> list[tuple[uuid.UUID, str, int]]:
    """Lists the other projects of the group whose articles can be taken over.

    :param db: Database session.
    :param project: The project that wants articles.
    :param offset: Number of projects to skip.
    :param limit: Most projects to list; the choice of the page shows the latest.
    :return: Id, name and number of articles, the latest project first.
    """
    count = func.count(PlanningDrinkArticle.id)
    rows = db.execute(
        select(PlanningProject.id, PlanningProject.name, count)
        .join(PlanningDrinkArticle, PlanningDrinkArticle.project_id == PlanningProject.id)
        .where(PlanningProject.group_id == project.group_id, PlanningProject.id != project.id)
        .group_by(PlanningProject.id)
        .order_by(
            func.coalesce(PlanningProject.event_starts_on, PlanningProject.starts_on)
            .desc()
            .nulls_last(),
            PlanningProject.name,
            PlanningProject.id,
        )
        .offset(offset)
        .limit(limit)
    )
    return [(source_id, name, number) for source_id, name, number in rows]


def source_project_count(db: Session, project: PlanningProject) -> int:
    """Counts the other projects of the group whose articles can be taken over.

    :param db: Database session.
    :param project: The project that wants articles.
    :return: The number of projects ``source_projects`` pages through.
    """
    return (
        db.scalar(
            select(func.count(PlanningDrinkArticle.project_id.distinct()))
            .join(PlanningProject, PlanningProject.id == PlanningDrinkArticle.project_id)
            .where(PlanningProject.group_id == project.group_id, PlanningProject.id != project.id)
        )
        or 0
    )


def copy_articles(db: Session, project: PlanningProject, source: PlanningProject) -> int:
    """Takes articles and prices over from another project; those there already stay as they are.

    :param db: Database session.
    :param project: The project, of the group of the request.
    :param source: The other project, of the same group.
    :return: How many were added.
    :raises PlanningError: When the project would have too many.
    """
    lock_group(db, project.group_id)
    number = add_articles(db, project, read_part(db, source, None).get("articles", []))
    if number:
        _event(db, project.id, project.group_id, "drinks_copied", source=source.name, count=number)
        db.flush()
    return number


def shown_plan(ctx: GroupContext, plan: Blueprint) -> Blueprint:
    """Takes the drinks out of a template for a reader who may not see prices.

    :param ctx: Group context of the request.
    :param plan: The template, just read; it is changed in place.
    :return: The same plan.
    """
    if not ctx.can(CASH):
        plan.extras.pop(DRINKS_PART_KEY, None)
    return plan


def keep_drinks(
    ctx: GroupContext, plan: Blueprint, stored: Callable[[], Blueprint] | None = None
) -> Blueprint:
    """Decides which drinks a template gets from somebody who sends it.

    Without the right the drinks sent do not count and those stored stay: whoever does not see
    them can neither change nor lose them.

    :param ctx: Group context of the request.
    :param plan: The template as sent; it is changed in place.
    :param stored: Reads the template it replaces, ``None`` for a new one.
    :return: The same plan.
    """
    if not ctx.can(CASH):
        plan.extras.pop(DRINKS_PART_KEY, None)
        kept = stored().extras.get(DRINKS_PART_KEY) if stored is not None else None
        if kept:
            plan.extras[DRINKS_PART_KEY] = kept
    return plan
