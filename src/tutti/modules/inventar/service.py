# SPDX-License-Identifier: AGPL-3.0-or-later
"""Business logic of the inventory: categories, items, inventory numbers, retiring (#200).

Web pages, the API and the import of the existing list (#204) call these functions, so they
behave the same. Everything is loaded by group: an item or category of another group is not found
(``LookupError``, the routes answer 404). Errors meant for people are ``InventoryError`` with a
German message. Items are only written through the session, the mapper events in ``events.py``
number every change for the offline sync.
"""

import re
import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import BigInteger, cast, func, select
from sqlalchemy.orm import Session

from tutti.filestore import FileStore
from tutti.models import (
    Group,
    Instrument,
    InventoryCategory,
    InventoryItem,
    InventoryShare,
    ItemCondition,
    Loan,
)
from tutti.modules.inventar import events  # noqa: F401  (registers the change numbers)
from tutti.modules.inventar.attachment_storage import forget_attachments, has_attachments
from tutti.modules.inventar.types import TYPES_BY_KEY, ItemType
from tutti.purchase import MAX_COST, PurchaseValues, apply_purchase
from tutti.stats.daily import bump

# German labels of the conditions, in the order of the inventory template
CONDITION_LABELS = {
    ItemCondition.NEW: "Neu",
    ItemCondition.VERY_GOOD: "Sehr gut",
    ItemCondition.GOOD: "Gut",
    ItemCondition.USED: "Gebraucht",
    ItemCondition.NEEDS_REPAIR: "Reparaturbedürftig",
    ItemCondition.DEFECTIVE: "Defekt",
}
# Kind of items in loans and in the history (``history.ITEM_KIND`` is the same key)
ITEM_LOAN_KIND = "inventar.item"
# Counting figures of the statistics (#207): items taken in and retired, per day
ADDED_METRIC = "inventar.items_added"
RETIRED_METRIC = "inventar.items_retired"
# Digits of a generated inventory number: IN-0001
NUMBER_DIGITS = 4
# Prefixes are short upper case words, so a number reads like the template (IN-0001, ZU-0001)
PREFIX = re.compile(r"[A-Z][A-Z0-9]{0,9}")
# Longest texts of the common fields, the same as the columns
MAX_LENGTHS = {
    "number": 32,
    "name": 200,
    "manufacturer": 200,
    "model": 200,
    "serial_number": 100,
    "unit": 20,
    "location": 200,
    "retired_reason": 200,
}
MAX_NOTE_LENGTH = 5000
MAX_QUANTITY = 1_000_000
# Longest interval between two inspections: ten years (#212)
MAX_CHECK_INTERVAL = 120


class InventoryError(ValueError):
    """Input the inventory cannot take, with a German message for the person who entered it.

    :param message: German message.
    :param field: Name of the form field the message belongs to (``number``, ``details.size``),
        ``None`` for a message about the whole entry; forms show it at that field.
    """

    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


class InventoryConflict(InventoryError):
    """A value another item or category of the group already uses (number, category name).

    The web shows it at its field like any ``InventoryError``; the API answers 409 for it, like
    for a taken archive number (#202).
    """


@dataclass(frozen=True)
class ItemValues:
    """Values of an item as entered, before they are checked.

    :param name: Name of the item ("Tuba"), required.
    :param number: Inventory number; empty takes the next one of the category's prefix.
    :param category_id: Category inside the area, or none.
    :param manufacturer: Maker.
    :param model: Model name.
    :param serial_number: Serial number.
    :param quantity: Number of equal things, 1 for a single item.
    :param unit: Unit of the quantity, "Stück" by default.
    :param condition: Condition, or none when unknown.
    :param location: Where the item is kept.
    :param last_checked_on: Day of the last inspection or service.
    :param check_interval_months: Months between inspections, before the category's (#212).
    :param replacement_value: What a replacement would cost, in euros.
    :param details: Extra fields of the area by key.
    :param instrument_id: Entry of the global instrument list, only for instruments.
    :param note: Free note.
    :param purchase: Purchase data, already checked by ``tutti.purchase.parse_purchase``.
    """

    name: str
    number: str | None = None
    category_id: uuid.UUID | None = None
    manufacturer: str | None = None
    model: str | None = None
    serial_number: str | None = None
    quantity: int = 1
    unit: str | None = None
    condition: ItemCondition | None = None
    location: str | None = None
    last_checked_on: date | None = None
    check_interval_months: int | None = None
    replacement_value: Decimal | None = None
    details: dict[str, Any] = field(default_factory=dict)
    instrument_id: uuid.UUID | None = None
    note: str | None = None
    purchase: PurchaseValues = field(default_factory=PurchaseValues)


def item_type(area: str) -> ItemType:
    """Finds an area by its key.

    :param area: Key of the area, e.g. ``instrument``.
    :return: The area.
    :raises LookupError: for an unknown key (the routes answer 404).
    """
    found = TYPES_BY_KEY.get(area)
    if found is None:
        raise LookupError(area)
    return found


def _text(value: str | None, key: str, label: str) -> str | None:
    """Cleans an optional text field.

    :param value: Entered text.
    :param key: Column, for the length limit.
    :param label: German name of the field for the message.
    :return: The text without surrounding spaces, ``None`` when empty.
    :raises InventoryError: when the text is too long.
    """
    value = (value or "").strip()
    if not value:
        return None
    if len(value) > MAX_LENGTHS[key]:
        raise InventoryError(
            f"{label} darf höchstens {MAX_LENGTHS[key]} Zeichen lang sein.", field=key
        )
    return value


def check_details(area: ItemType, details: dict[str, Any]) -> dict[str, str]:
    """Checks the extra fields of an area and drops empty ones.

    :param area: The area of the item.
    :param details: Entered values by key.
    :return: The values without surrounding spaces, only non-empty ones.
    :raises InventoryError: for a key the area does not have, a value that is no text or too long.
    """
    fields = {item_field.key: item_field for item_field in area.fields}
    unknown = sorted(set(details) - set(fields))
    if unknown:
        raise InventoryError(f"Unbekanntes Feld für {area.label}: {', '.join(unknown)}.")
    checked: dict[str, str] = {}
    for key, value in details.items():
        if value is None:
            continue
        if not isinstance(value, str):
            raise InventoryError(f"{fields[key].label} muss ein Text sein.", field=f"details.{key}")
        value = value.strip()
        if len(value) > fields[key].max_length:
            raise InventoryError(
                f"{fields[key].label} darf höchstens {fields[key].max_length} Zeichen lang sein.",
                field=f"details.{key}",
            )
        if value:
            checked[key] = value
    return checked


def check_interval(months: int | None) -> int | None:
    """Checks the months between two inspections of an item or a category (#212).

    :param months: Months entered, ``None`` for no interval.
    :return: The months.
    :raises InventoryError: for less than one month or more than ten years.
    """
    if months is not None and not 1 <= months <= MAX_CHECK_INTERVAL:
        raise InventoryError(
            f"Das Prüfintervall muss zwischen 1 und {MAX_CHECK_INTERVAL} Monaten liegen.",
            field="check_interval_months",
        )
    return months


def check_prefix(prefix: str) -> str:
    """Checks the prefix of inventory numbers of a category.

    :param prefix: Entered prefix, any case.
    :return: The prefix in upper case.
    :raises InventoryError: when it is not one to ten letters and digits starting with a letter.
    """
    prefix = prefix.strip().upper()
    if not PREFIX.fullmatch(prefix):
        raise InventoryError(
            "Das Kürzel besteht aus 1 bis 10 Buchstaben und Ziffern "
            "und beginnt mit einem Buchstaben.",
            field="prefix",
        )
    return prefix


# --- categories -----------------------------------------------------------------------------


def categories(db: Session, group: Group, area: str | None = None) -> list[InventoryCategory]:
    """Lists the categories of a group in their order.

    :param db: Database session.
    :param group: The group.
    :param area: Only the categories of this area, or all.
    :return: Categories sorted by area, position and name.
    """
    query = select(InventoryCategory).where(InventoryCategory.group_id == group.id)
    if area is not None:
        query = query.where(InventoryCategory.area == area)
    return list(
        db.scalars(
            query.order_by(
                InventoryCategory.area, InventoryCategory.position, InventoryCategory.name
            )
        )
    )


def ensure_default_categories(db: Session, group: Group) -> bool:
    """Gives a group the default categories of every area the first time it uses the inventory.

    Only a group without any category gets them, so deleted defaults do not come back.

    :param db: Database session, the caller commits.
    :param group: The group.
    :return: True when categories were created.
    """
    # Two first visits at once (two tabs) would otherwise both insert and hit the unique index
    db.execute(select(Group.id).where(Group.id == group.id).with_for_update())
    exists = db.scalar(
        select(InventoryCategory.id).where(InventoryCategory.group_id == group.id).limit(1)
    )
    if exists is not None:
        return False
    for area in TYPES_BY_KEY.values():
        for position, default in enumerate(area.categories):
            db.add(
                InventoryCategory(
                    group_id=group.id,
                    area=area.key,
                    name=default.name,
                    number_prefix=default.prefix,
                    position=position,
                )
            )
    db.flush()
    return True


def category_in_group(db: Session, group: Group, category_id: uuid.UUID) -> InventoryCategory:
    """Loads a category of the group.

    :param db: Database session.
    :param group: The group.
    :param category_id: Id of the category.
    :return: The category.
    :raises LookupError: when it does not exist in this group.
    """
    category = db.get(InventoryCategory, category_id)
    if category is None or category.group_id != group.id:
        raise LookupError(category_id)
    return category


def _check_category_name(
    db: Session, group: Group, area: str, name: str, exclude: uuid.UUID | None = None
) -> str:
    """Checks the name of a category, unique per area and group whatever the case.

    :param db: Database session.
    :param group: The group.
    :param area: Key of the area.
    :param name: Entered name.
    :param exclude: The category being renamed.
    :return: The name without surrounding spaces.
    :raises InventoryError: when the name is empty or too long; ``InventoryConflict`` when
        it is taken.
    """
    name = name.strip()
    if not name:
        raise InventoryError("Die Kategorie braucht einen Namen.", field="name")
    if len(name) > 100:
        raise InventoryError(
            "Der Name der Kategorie darf höchstens 100 Zeichen lang sein.", field="name"
        )
    query = select(InventoryCategory.id).where(
        InventoryCategory.group_id == group.id,
        InventoryCategory.area == area,
        func.lower(InventoryCategory.name) == name.lower(),
    )
    if exclude is not None:
        query = query.where(InventoryCategory.id != exclude)
    if db.scalar(query) is not None:
        raise InventoryConflict(f"Die Kategorie „{name}“ gibt es schon.", field="name")
    return name


def create_category(
    db: Session,
    group: Group,
    area: str,
    name: str,
    prefix: str | None = None,
    check_interval_months: int | None = None,
) -> InventoryCategory:
    """Creates a category at the end of its area.

    :param db: Database session, the caller commits.
    :param group: The group.
    :param area: Key of the area.
    :param name: Name of the category.
    :param prefix: Prefix of its inventory numbers, the prefix of the area when empty.
    :param check_interval_months: Months between two inspections of its items (#212).
    :return: The new category.
    :raises LookupError: for an unknown area.
    :raises InventoryError: for a wrong name, prefix or interval.
    """
    found = item_type(area)
    name = _check_category_name(db, group, area, name)
    position = db.scalar(
        select(func.coalesce(func.max(InventoryCategory.position) + 1, 0)).where(
            InventoryCategory.group_id == group.id, InventoryCategory.area == area
        )
    )
    category = InventoryCategory(
        group_id=group.id,
        area=area,
        name=name,
        number_prefix=check_prefix(prefix or found.prefix),
        position=position or 0,
        check_interval_months=check_interval(check_interval_months),
    )
    db.add(category)
    db.flush()
    return category


def update_category(
    db: Session,
    category: InventoryCategory,
    name: str,
    prefix: str,
    check_interval_months: int | None,
) -> InventoryCategory:
    """Renames a category, changes its prefix or interval; existing numbers stay as they are.

    :param db: Database session, the caller commits.
    :param category: The category, loaded with ``category_in_group``.
    :param name: New name.
    :param prefix: New prefix.
    :param check_interval_months: Months between two inspections of its items, ``None`` for
        none (#212).
    :return: The category.
    :raises InventoryError: for a wrong name, prefix or interval.
    """
    group = db.get(Group, category.group_id)
    assert group is not None
    category.name = _check_category_name(db, group, category.area, name, exclude=category.id)
    category.number_prefix = check_prefix(prefix)
    category.check_interval_months = check_interval(check_interval_months)
    db.flush()
    return category


def delete_category(db: Session, category: InventoryCategory) -> None:
    """Deletes a category nobody uses, retired items included.

    Grants of the category to other groups are taken back first, so the history tells why they
    ended (the foreign key would remove them silently).

    :param db: Database session, the caller commits.
    :param category: The category.
    :raises InventoryError: while items are in it.
    """
    used = db.scalar(
        select(func.count())
        .select_from(InventoryItem)
        .where(InventoryItem.category_id == category.id)
    )
    if used:
        rest = "ist noch ein Gegenstand" if used == 1 else f"sind noch {used} Gegenstände"
        raise InventoryError(f"In „{category.name}“ {rest}. Ordne sie zuerst neu zu.")
    # Imported here: sharing builds on this module
    from tutti.modules.inventar.sharing import revoke_grant

    grants = db.scalars(select(InventoryShare).where(InventoryShare.category_id == category.id))
    for share in grants.all():
        revoke_grant(db, share, note=f"Die Kategorie „{category.name}“ wurde gelöscht.")
    db.delete(category)
    db.flush()


# --- items ----------------------------------------------------------------------------------


def item_in_group(db: Session, group: Group, item_id: uuid.UUID) -> InventoryItem:
    """Loads an item of the group.

    :param db: Database session.
    :param group: The group (the primary group of the item; sharing comes with #227).
    :param item_id: Id of the item.
    :return: The item.
    :raises LookupError: when it does not exist in this group.
    """
    item = db.get(InventoryItem, item_id)
    if item is None or item.group_id != group.id:
        raise LookupError(item_id)
    return item


def items(
    db: Session, group: Group, area: str | None = None, include_retired: bool = False
) -> list[InventoryItem]:
    """Lists the items of a group by inventory number.

    :param db: Database session.
    :param group: The group.
    :param area: Only the items of this area, or all.
    :param include_retired: Whether retired items are listed too.
    :return: The items.
    """
    query = select(InventoryItem).where(InventoryItem.group_id == group.id)
    if area is not None:
        query = query.where(InventoryItem.area == area)
    if not include_retired:
        query = query.where(InventoryItem.retired_on.is_(None))
    return list(db.scalars(query.order_by(func.lower(InventoryItem.number))))


def next_number(db: Session, group: Group, prefix: str) -> str:
    """Proposes the next free inventory number for a prefix, e.g. ``IN-0003`` after ``IN-0002``.

    Numbers of the form ``<prefix>-<digits>`` count, whatever the case; others are ignored.

    :param db: Database session.
    :param group: The group.
    :param prefix: Prefix of the category or area.
    :return: The number, at least four digits.
    """
    prefix = check_prefix(prefix)
    # At most 18 digits, so the cast to bigint never overflows on a hand-typed number
    pattern = f"^{prefix}-[0-9]{{1,18}}$"
    highest = db.scalar(
        select(
            func.max(cast(func.substring(InventoryItem.number, len(prefix) + 2), BigInteger))
        ).where(InventoryItem.group_id == group.id, InventoryItem.number.op("~*")(pattern))
    )
    return f"{prefix}-{(highest or 0) + 1:0{NUMBER_DIGITS}d}"


def _check_number(db: Session, group: Group, number: str, exclude: uuid.UUID | None) -> str:
    """Checks that an inventory number is free in the group.

    :param db: Database session.
    :param group: The group.
    :param number: Entered number.
    :param exclude: The item being changed.
    :return: The number without surrounding spaces.
    :raises InventoryError: when it is too long; ``InventoryConflict`` when it is taken.
    """
    checked = _text(number, "number", "Die Inventarnummer")
    if checked is None:
        raise InventoryError("Die Inventarnummer fehlt.", field="number")
    query = select(InventoryItem.id).where(
        InventoryItem.group_id == group.id,
        func.lower(InventoryItem.number) == checked.lower(),
    )
    if exclude is not None:
        query = query.where(InventoryItem.id != exclude)
    if db.scalar(query) is not None:
        raise InventoryConflict(f"Die Inventarnummer {checked} ist schon vergeben.", field="number")
    return checked


def _apply(
    db: Session, group: Group, area: ItemType, item: InventoryItem, values: ItemValues
) -> None:
    """Checks the values and writes them into the item.

    :param db: Database session.
    :param group: The group of the item.
    :param area: The area of the item.
    :param item: The item, new or loaded.
    :param values: Entered values.
    :raises InventoryError: for any value the inventory cannot take.
    """
    # Lock the group row first: two items created at the same time must not both get the
    # next number (the change numbers lock the same row later in the flush anyway)
    db.execute(select(Group.id).where(Group.id == group.id).with_for_update())
    name = _text(values.name, "name", "Die Bezeichnung")
    if name is None:
        raise InventoryError("Die Bezeichnung fehlt.", field="name")
    category = None
    if values.category_id is not None:
        try:
            category = category_in_group(db, group, values.category_id)
        except LookupError:
            raise InventoryError(
                "Die Kategorie gibt es in dieser Gruppe nicht.", field="category_id"
            ) from None
        if category.area != area.key:
            raise InventoryError(
                f"Die Kategorie „{category.name}“ gehört nicht zu {area.label}.",
                field="category_id",
            )
    if not 1 <= values.quantity <= MAX_QUANTITY:
        raise InventoryError(
            f"Die Anzahl muss zwischen 1 und {MAX_QUANTITY:,} liegen.".replace(",", "."),
            field="quantity",
        )
    if values.replacement_value is not None and not (
        Decimal(0) <= values.replacement_value <= MAX_COST
    ):
        raise InventoryError(
            "Der Wiederbeschaffungswert muss zwischen 0 und 99.999.999,99 € liegen.",
            field="replacement_value",
        )
    if values.instrument_id is not None:
        if area.key != "instrument":
            raise InventoryError(
                "Nur Instrumente können auf ein Instrument verweisen.", field="instrument_id"
            )
        if db.get(Instrument, values.instrument_id) is None:
            raise InventoryError("Das Instrument gibt es nicht.", field="instrument_id")
    note = (values.note or "").strip() or None
    if note is not None and len(note) > MAX_NOTE_LENGTH:
        raise InventoryError(
            f"Die Bemerkung darf höchstens {MAX_NOTE_LENGTH} Zeichen lang sein.", field="note"
        )

    number = values.number or ""
    # Only a new item gets a number by itself; a changed one keeps the number on its label
    if not number.strip() and item.number is None:
        number = next_number(db, group, category.number_prefix if category else area.prefix)
    item.number = _check_number(db, group, number, exclude=item.id)
    item.name = name
    item.category_id = category.id if category else None
    item.manufacturer = _text(values.manufacturer, "manufacturer", "Der Hersteller")
    item.model = _text(values.model, "model", "Das Modell")
    item.serial_number = _text(values.serial_number, "serial_number", "Die Seriennummer")
    item.quantity = values.quantity
    item.unit = _text(values.unit, "unit", "Die Einheit") or "Stück"
    item.condition = values.condition
    item.location = _text(values.location, "location", "Der Standort")
    item.last_checked_on = values.last_checked_on
    item.check_interval_months = check_interval(values.check_interval_months)
    item.replacement_value = values.replacement_value
    item.details = check_details(area, values.details)
    item.instrument_id = values.instrument_id
    item.note = note
    apply_purchase(item, values.purchase)


def create_item(
    db: Session, group: Group, area: str, values: ItemValues, *, counted: bool = True
) -> InventoryItem:
    """Creates an item in an area of the group.

    :param db: Database session, the caller commits.
    :param group: The primary group of the item.
    :param area: Key of the area.
    :param values: Entered values.
    :param counted: Count it as new in the statistics (``ADDED_METRIC``, #207); ``False`` for
        items that only move into Tutti (import of the old list, account import, seed).
    :return: The new item.
    :raises LookupError: for an unknown area.
    :raises InventoryError: for any value the inventory cannot take.
    """
    found = item_type(area)
    item = InventoryItem(id=uuid.uuid4(), group_id=group.id, area=found.key)
    _apply(db, group, found, item, values)
    db.add(item)
    db.flush()
    if counted:
        bump(db, group.account_id, group.id, ADDED_METRIC)
    return item


def update_item(db: Session, item: InventoryItem, values: ItemValues) -> InventoryItem:
    """Changes an item; the area stays, a category must belong to it.

    :param db: Database session, the caller commits.
    :param item: The item, loaded with ``item_in_group``.
    :param values: All values of the item, as in the form.
    :return: The item.
    :raises InventoryError: for any value the inventory cannot take, and for a quantity on an
        item of a set (#211, sets consist of single items).
    """
    group = db.get(Group, item.group_id)
    assert group is not None
    if values.quantity != 1:
        # The lock of sets.py, so the item cannot join a set while it gets its quantity
        db.execute(select(Group.id).where(Group.id == group.id).with_for_update())
    if values.quantity != 1 and (
        item.parent_id is not None
        or db.scalar(select(InventoryItem.id).where(InventoryItem.parent_id == item.id).limit(1))
    ):
        raise InventoryError(
            "Ein Satz besteht nur aus Einzelstücken. Nimm den Gegenstand zuerst aus dem Satz.",
            field="quantity",
        )
    _apply(db, group, item_type(item.area), item, values)
    db.flush()
    return item


def retire_item(
    db: Session, item: InventoryItem, on: date, reason: str | None, *, counted: bool = True
) -> InventoryItem:
    """Retires an item ("ausgesondert"): it leaves the lists, its history stays.

    :param db: Database session, the caller commits.
    :param item: The item.
    :param on: Day of retiring.
    :param reason: Why, e.g. "verkauft" or "irreparabel".
    :param counted: Count it on today in the statistics (``RETIRED_METRIC``, #207); ``False``
        for retirements an import only takes over.
    :return: The item.
    :raises InventoryError: when it is retired already or the reason is too long;
        ``InventoryConflict`` while it is issued (retiring removes the names of recipients, the
        open loan would no longer say who has it).
    """
    if item.retired_on is not None:
        raise InventoryError("Der Gegenstand ist schon ausgesondert.")
    open_loan = db.scalar(
        select(Loan.id).where(
            Loan.kind == ITEM_LOAN_KIND, Loan.object_id == item.id, Loan.returned_on.is_(None)
        )
    )
    if open_loan is not None:
        raise InventoryConflict(
            "Der Gegenstand ist ausgegeben. Nimm ihn vor dem Aussondern zurück."
        )
    item.retired_on = on
    item.retired_reason = _text(reason, "retired_reason", "Der Grund")
    db.flush()
    if counted:
        group = db.get(Group, item.group_id)
        assert group is not None
        bump(db, group.account_id, group.id, RETIRED_METRIC)
    return item


def restore_item(db: Session, item: InventoryItem) -> InventoryItem:
    """Takes back a retirement made by mistake.

    The retirement stays counted on its day in the statistics, counting figures only add up.

    :param db: Database session, the caller commits.
    :param item: The item.
    :return: The item.
    :raises InventoryError: when it is not retired.
    """
    if item.retired_on is None:
        raise InventoryError("Der Gegenstand ist nicht ausgesondert.")
    item.retired_on = None
    item.retired_reason = None
    db.flush()
    return item


def delete_item(db: Session, item: InventoryItem, store: FileStore | None = None) -> None:
    """Deletes an item that was entered by mistake; everything else is retired instead.

    The parts of a main item stay in the inventory on their own (#211); taking them out through
    the session records it in their history. Its attachments (#203) are removed through the
    session, their files after the commit.

    :param db: Database session, the caller commits.
    :param item: The item.
    :param store: File store with its attachments; may be left out for an item without any.
    :raises ValueError: When the item has attachments and no store is given.
    """
    if store is None:
        if has_attachments(db, [item.id]):
            raise ValueError("delete_item needs the file store for the attachments")
    else:
        forget_attachments(db, store, [item.id])
    for part in db.scalars(select(InventoryItem).where(InventoryItem.parent_id == item.id)):
        part.parent_id = None
    db.delete(item)
    db.flush()
