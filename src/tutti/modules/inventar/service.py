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
from collections import Counter
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import BigInteger, cast, func, inspect, select
from sqlalchemy.orm import Session

# German labels of the conditions, re-exported for the module; the list lives in the core (#492)
from tutti.conditions import CONDITION_LABELS as CONDITION_LABELS
from tutti.date_limits import check_days
from tutti.display_text import shown_unit
from tutti.error_codes import coded, passed_on
from tutti.filestore import FileStore
from tutti.i18n import _, ngettext
from tutti.loans.service import MAX_QUANTITY
from tutti.models import (
    Group,
    Instrument,
    InventoryCategory,
    InventoryItem,
    InventoryShare,
    ItemCondition,
    Loan,
)
from tutti.modules.inventar.attachment_storage import forget_attachments, has_attachments

# Importing them also registers the change numbers
from tutti.modules.inventar.events import ITEM_LOAN_KIND, lock_items
from tutti.modules.inventar.types import TYPES_BY_KEY, ItemType, default_lists
from tutti.purchase import (
    MAX_COST,
    PurchaseError,
    PurchaseValues,
    apply_purchase,
    check_purchase_day,
)
from tutti.stats.daily import bump
from tutti.value_lists import (
    LOCATION,
    MANUFACTURER,
    MODEL,
    SHOP,
    ValueListError,
    check_choice,
    model_scope,
)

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
    :param check_interval_months: Months between inspections, before the category's (#212); one
        of the intervals of the category (#488).
    :param check_kind: Kind of inspection, one of the kinds of the category (#488).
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
    check_kind: str | None = None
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
            _("{label} darf höchstens {limit} Zeichen lang sein.").format(
                label=label, limit=MAX_LENGTHS[key]
            ),
            field=key,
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
        raise InventoryError(
            _("Unbekanntes Feld für {area}: {fields}.").format(
                area=area.label, fields=", ".join(unknown)
            ),
            field=f"details.{unknown[0]}",
        )
    checked: dict[str, str] = {}
    for key, value in details.items():
        if value is None:
            continue
        if not isinstance(value, str):
            raise InventoryError(
                _("{label} muss ein Text sein.").format(label=fields[key].label),
                field=f"details.{key}",
            )
        value = value.strip()
        if len(value) > fields[key].max_length:
            raise InventoryError(
                _("{label} darf höchstens {limit} Zeichen lang sein.").format(
                    label=fields[key].label, limit=fields[key].max_length
                ),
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
            _("Das Prüfintervall muss zwischen 1 und {limit} Monaten liegen.").format(
                limit=MAX_CHECK_INTERVAL
            ),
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
            _(
                "Das Kürzel besteht aus 1 bis 10 Buchstaben und Ziffern "
                "und beginnt mit einem Buchstaben."
            ),
            field="number_prefix",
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


def start_lists(category: InventoryCategory) -> None:
    """Gives a new category the default values of the listed fields of its area (#493).

    Every way a category comes into being passes here (``create_category``,
    ``ensure_default_categories``); an account import then replaces the lists its export
    brings along. Today only the cut of clothing has defaults.

    :param category: The new category, area set.
    """
    lists = default_lists(category.area)
    sizes = lists.pop("size", None)
    if sizes is not None:
        category.size_options = sizes
    if lists:
        category.value_options = {**(category.value_options or {}), **lists}


def ensure_default_categories(db: Session, group: Group) -> bool:
    """Gives a group the default categories of every area the first time it uses the inventory.

    Only a group without any category gets them, so deleted defaults do not come back.

    :param db: Database session, the caller commits.
    :param group: The group.
    :return: True when categories were created.
    """
    known = select(InventoryCategory.id).where(InventoryCategory.group_id == group.id).limit(1)
    # Every visit asks, so whoever has categories gets away without a lock
    if db.scalar(known) is not None:
        return False
    # Two first visits at once (two tabs) would otherwise both insert and hit the unique index
    lock_items(db, (), [group.id])
    if db.scalar(known) is not None:
        return False
    for area in TYPES_BY_KEY.values():
        for position, default in enumerate(area.categories):
            category = InventoryCategory(
                group_id=group.id,
                area=area.key,
                name=default.name,
                number_prefix=default.prefix,
                position=position,
            )
            start_lists(category)
            db.add(category)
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
        raise InventoryError(_("Die Kategorie braucht einen Namen."), field="name")
    if len(name) > 100:
        raise InventoryError(
            _("Der Name der Kategorie darf höchstens 100 Zeichen lang sein."), field="name"
        )
    query = select(InventoryCategory.id).where(
        InventoryCategory.group_id == group.id,
        InventoryCategory.area == area,
        func.lower(InventoryCategory.name) == name.lower(),
    )
    if exclude is not None:
        query = query.where(InventoryCategory.id != exclude)
    if db.scalar(query) is not None:
        raise coded(
            InventoryConflict(
                _("Die Kategorie „{name}“ gibt es schon.").format(name=name), field="name"
            ),
            "already_exists",
        )
    return name


def create_category(
    db: Session,
    group: Group,
    area: str,
    name: str,
    prefix: str | None = None,
    check_interval_months: int | None = None,
    *,
    check_kinds: Iterable[Any] = (),
    check_intervals: Iterable[Any] = (),
    learn_default: bool = True,
) -> InventoryCategory:
    """Creates a category at the end of its area, with the default lists of the area (#493).

    :param db: Database session, the caller commits.
    :param group: The group.
    :param area: Key of the area.
    :param name: Name of the category.
    :param prefix: Prefix of its inventory numbers, the prefix of the area when empty.
    :param check_interval_months: Default months between two inspections of its items (#212),
        one of ``check_intervals``.
    :param check_kinds: Kinds of inspection of its items (#488).
    :param check_intervals: Intervals in months its items may choose (#488).
    :param learn_default: Add a default interval missing from ``check_intervals`` to the list
        instead of refusing it (``checks.set_checks``).
    :return: The new category.
    :raises LookupError: for an unknown area.
    :raises InventoryError: for a wrong name, prefix, kind or interval.
    """
    # Imported here: checks builds on this module
    from tutti.modules.inventar.checks import set_checks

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
    )
    set_checks(
        category,
        check_kinds,
        check_intervals,
        check_interval(check_interval_months),
        learn_default=learn_default,
    )
    start_lists(category)
    db.add(category)
    db.flush()
    return category


def update_category(
    db: Session,
    category: InventoryCategory,
    name: str,
    prefix: str,
    check_interval_months: int | None,
    *,
    check_kinds: Iterable[Any] | None = None,
    check_intervals: Iterable[Any] | None = None,
    learn_default: bool = True,
) -> InventoryCategory:
    """Renames a category, changes its prefix or inspections; existing numbers stay as they are.

    Items keep their kinds and intervals, also those no longer listed (#488).

    :param db: Database session, the caller commits.
    :param category: The category, loaded with ``category_in_group``.
    :param name: New name.
    :param prefix: New prefix.
    :param check_interval_months: Default months between two inspections of its items, ``None``
        for none (#212); one of the intervals.
    :param check_kinds: Kinds of inspection (#488), ``None`` keeps them.
    :param check_intervals: Intervals in months (#488), ``None`` keeps them.
    :param learn_default: Add a default interval missing from the intervals to the list instead
        of refusing it (``checks.set_checks``).
    :return: The category.
    :raises InventoryError: for a wrong name, prefix, kind or interval.
    """
    # Imported here: checks builds on this module
    from tutti.modules.inventar.checks import set_checks

    group = db.get(Group, category.group_id)
    assert group is not None
    category.name = _check_category_name(db, group, category.area, name, exclude=category.id)
    category.number_prefix = check_prefix(prefix)
    set_checks(
        category,
        list(category.check_kinds or []) if check_kinds is None else check_kinds,
        list(category.check_intervals or []) if check_intervals is None else check_intervals,
        check_interval(check_interval_months),
        learn_default=learn_default,
    )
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
    # Each grant that ends numbers its receiver, the owner would come last (#1259)
    lock_items(db, (), [category.group_id])
    used = db.scalar(
        select(func.count())
        .select_from(InventoryItem)
        .where(InventoryItem.category_id == category.id)
    )
    if used:
        raise coded(
            InventoryError(
                ngettext(
                    "In „{name}“ ist noch ein Gegenstand. Ordne sie zuerst neu zu.",
                    "In „{name}“ sind noch {count} Gegenstände. Ordne sie zuerst neu zu.",
                    used,
                ).format(name=category.name, count=used)
            ),
            "in_use",
        )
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
    checked = _text(number, "number", _("Die Inventarnummer"))
    if checked is None:
        raise InventoryError(_("Die Inventarnummer fehlt."), field="number")
    query = select(InventoryItem.id).where(
        InventoryItem.group_id == group.id,
        func.lower(InventoryItem.number) == checked.lower(),
    )
    if exclude is not None:
        query = query.where(InventoryItem.id != exclude)
    if db.scalar(query) is not None:
        raise coded(
            InventoryConflict(
                _("Die Inventarnummer {number} ist schon vergeben.").format(number=checked),
                field="number",
            ),
            "already_exists",
        )
    return checked


def _check_lists(
    db: Session,
    group: Group,
    area: ItemType,
    item: InventoryItem,
    values: ItemValues,
    extend_lists: bool,
) -> tuple[str | None, str | None, str | None, PurchaseValues]:
    """Checks maker, model, location and shop against the lists of the group (#490).

    The lists are closed: a value outside them is refused, except the value the item had before
    (old values stay until someone changes them). The models are those of the chosen maker in the
    area; a model needs a maker. Imports pass ``extend_lists`` and add what is missing instead.

    :param db: Database session.
    :param group: The group of the item, whose lists apply.
    :param area: The area of the item.
    :param item: The item, new or loaded; its current values are the ones that may stay.
    :param values: Entered values.
    :param extend_lists: Add values the lists do not have instead of refusing them.
    :return: Maker, model and location as the lists spell them, and the purchase data with the
        shop spelled that way.
    :raises InventoryError: at ``manufacturer``, ``model``, ``location`` or ``purchase_shop`` for
        a value outside its list.
    """
    maker = _text(values.manufacturer, "manufacturer", _("Der Hersteller"))
    model = _text(values.model, "model", _("Das Modell"))
    location = _text(values.location, "location", _("Der Standort"))
    shop = values.purchase.purchase_shop
    try:
        maker = check_choice(
            db, group.id, MANUFACTURER, area.key, maker,
            field="manufacturer", previous=item.manufacturer, extend=extend_lists,
        )  # fmt: skip
        if model is not None and maker is None:
            # Only a legacy model that never had a maker may stay; clearing the maker drops it
            legacy = item.manufacturer is None and _same(model, item.model)
            if not extend_lists and not legacy:
                raise ValueListError(_("Für ein Modell zuerst einen Hersteller wählen."), "model")
        elif model is not None and maker is not None:
            # A model stays only together with the maker it had
            kept = item.model if _same(maker, item.manufacturer) else None
            model = check_choice(
                db, group.id, MODEL, model_scope(area.key, maker), model,
                field="model", previous=kept, extend=extend_lists,
            )  # fmt: skip
        location = check_choice(
            db, group.id, LOCATION, "", location,
            field="location", previous=item.location, extend=extend_lists,
        )  # fmt: skip
        shop = check_choice(
            db, group.id, SHOP, "", shop,
            field="purchase_shop", previous=item.purchase_shop, extend=extend_lists,
        )  # fmt: skip
    except ValueListError as error:
        raise passed_on(InventoryError(str(error), field=error.field), error) from None
    return maker, model, location, replace(values.purchase, purchase_shop=shop)


def _same(first: str | None, second: str | None) -> bool:
    """Compares two optional texts without case and spacing.

    :param first: A text, ``None`` for none.
    :param second: A text, ``None`` for none.
    :return: ``True`` when both are given and equal in that sense.
    """
    return (
        first is not None
        and second is not None
        and " ".join(first.split()).casefold() == " ".join(second.split()).casefold()
    )


def _apply(
    db: Session,
    group: Group,
    area: ItemType,
    item: InventoryItem,
    values: ItemValues,
    extend_lists: bool = False,
) -> None:
    """Checks the values and writes them into the item.

    :param db: Database session, the groups are locked (``events.lock_items``).
    :param group: The group of the item.
    :param area: The area of the item.
    :param item: The item, new or loaded.
    :param values: Entered values.
    :param extend_lists: Add values of listed fields (size, colour, #485) the category does not
        list, and maker, model, location and shop the lists of the group do not have (#490), to
        their lists instead of refusing them; for imports of existing lists.
    :raises InventoryError: for any value the inventory cannot take.
    :raises InventoryConflict: for a taken number, or a category that would hide the item from a
        partner group that has issued it (#1074).
    """
    # Imported here: field_values, checks and sharing build on this module
    from tutti.modules.inventar.checks import check_item_checks, learn_checks
    from tutti.modules.inventar.field_values import (
        DEFAULT_UNIT,
        UNIT_KEY,
        check_listed,
        check_unit,
        find_option,
        is_default_unit,
        learn_values,
        options_of,
        with_unit,
    )
    from tutti.modules.inventar.sharing import check_partner_loans

    name = _text(values.name, "name", _("Die Bezeichnung"))
    if name is None:
        raise InventoryError(_("Die Bezeichnung fehlt."), field="name")
    category = None
    if values.category_id is not None:
        try:
            category = category_in_group(db, group, values.category_id)
        except LookupError:
            raise InventoryError(
                _("Die Kategorie gibt es in dieser Gruppe nicht."), field="category_id"
            ) from None
        if category.area != area.key:
            raise InventoryError(
                _("Die Kategorie „{name}“ gehört nicht zu {area}.").format(
                    name=category.name, area=area.label
                ),
                field="category_id",
            )
    # 0 is an emptied stock (#483), e.g. after writing every unit off as lost
    if not 0 <= values.quantity <= MAX_QUANTITY:
        raise InventoryError(
            _("Die Anzahl muss zwischen 0 und {limit} liegen.").format(
                limit=f"{MAX_QUANTITY:,}".replace(",", ".")
            ),
            field="quantity",
        )
    if values.replacement_value is not None and not (
        Decimal(0) <= values.replacement_value <= MAX_COST
    ):
        raise InventoryError(
            _("Der Wiederbeschaffungswert muss zwischen 0 und 99.999.999,99 € liegen."),
            field="replacement_value",
        )
    if values.instrument_id is not None:
        if area.key != "instrument":
            raise InventoryError(
                _("Nur Instrumente können auf ein Instrument verweisen."), field="instrument_id"
            )
        if db.get(Instrument, values.instrument_id) is None:
            raise InventoryError(_("Das Instrument gibt es nicht."), field="instrument_id")
    note = (values.note or "").strip() or None
    if note is not None and len(note) > MAX_NOTE_LENGTH:
        raise InventoryError(
            _("Die Bemerkung darf höchstens {limit} Zeichen lang sein.").format(
                limit=MAX_NOTE_LENGTH
            ),
            field="note",
        )

    check_days(InventoryError, item, last_checked_on=values.last_checked_on)
    maker, model, location, purchase = _check_lists(db, group, area, item, values, extend_lists)
    try:
        check_purchase_day(item, purchase)
    except PurchaseError as error:
        raise InventoryError(str(error), field=error.field) from None

    if inspect(item).persistent and item.category_id != values.category_id:
        check_partner_loans(db, [item.id], group.id, values.category_id)

    number = values.number or ""
    # Only a new item gets a number by itself; a changed one keeps the number on its label
    if not number.strip() and item.number is None:
        number = next_number(db, group, category.number_prefix if category else area.prefix)
    item.number = _check_number(db, group, number, exclude=item.id)
    item.name = name
    item.category_id = category.id if category else None
    item.manufacturer = maker
    item.model = model
    item.serial_number = _text(values.serial_number, "serial_number", _("Die Seriennummer"))
    item.quantity = values.quantity
    unit = _text(values.unit, "unit", _("Die Einheit")) or DEFAULT_UNIT
    item.condition = values.condition
    item.location = location
    item.last_checked_on = values.last_checked_on
    interval = check_interval(values.check_interval_months)
    item.replacement_value = values.replacement_value
    details = check_details(area, values.details)
    if extend_lists:
        # Imports keep every unit and add it to the list of the category (#527)
        learn_values(category, area.key, with_unit(details, unit))
        # A unit the list has (now) takes its spelling, "meter" becomes "Meter"
        listed = find_option(options_of(category, UNIT_KEY), unit)
        item.unit = DEFAULT_UNIT if is_default_unit(unit) else listed or unit
        kind, interval = learn_checks(category, values.check_kind, interval)
    else:
        details = check_listed(category, area.key, details, dict(item.details or {}))
        # The unit is a closed list per category like the size (#527)
        item.unit = check_unit(category, unit, item.unit)
        kind, interval = check_item_checks(
            category, values.check_kind, interval, item.check_kind, item.check_interval_months
        )
    item.details = details
    item.check_kind = kind
    item.check_interval_months = interval
    item.instrument_id = values.instrument_id
    item.note = note
    apply_purchase(item, purchase)


def create_item(
    db: Session,
    group: Group,
    area: str,
    values: ItemValues,
    *,
    counted: bool = True,
    extend_lists: bool = False,
) -> InventoryItem:
    """Creates an item in an area of the group.

    :param db: Database session, the caller commits.
    :param group: The primary group of the item.
    :param area: Key of the area.
    :param values: Entered values.
    :param counted: Count it as new in the statistics (``ADDED_METRIC``, #207); ``False`` for
        items that only move into Tutti (import of the old list, account import, seed).
    :param extend_lists: Add sizes and other listed values the category does not list to its
        lists instead of refusing them (#485); for imports and seeds.
    :return: The new item.
    :raises LookupError: for an unknown area.
    :raises InventoryError: for any value the inventory cannot take, also a size outside the
        list of the category when it allows no other sizes (``details.size``).
    """
    found = item_type(area)
    # Lock the group first: two items created at the same time must not both get the next number
    # (the change numbers lock the same row later in the flush anyway)
    lock_items(db, (), [group.id])
    item = InventoryItem(id=uuid.uuid4(), group_id=group.id, area=found.key)
    _apply(db, group, found, item, values, extend_lists)
    db.add(item)
    db.flush()
    if counted:
        bump(db, group.account_id, group.id, ADDED_METRIC)
    return item


def update_item(
    db: Session, item: InventoryItem, values: ItemValues, *, extend_lists: bool = False
) -> InventoryItem:
    """Changes an item; the area stays, a category must belong to it.

    A size outside the list of the category is refused unless the category allows other sizes
    or the item had this size before (#485).

    :param db: Database session, the caller commits.
    :param item: The item, loaded with ``item_in_group``.
    :param values: All values of the item, as in the form.
    :param extend_lists: Add listed values the category does not list to its lists instead of
        refusing them (#485); for the import of the existing list.
    :return: The item.
    :raises InventoryError: for any value the inventory cannot take, for a quantity on an
        item of a set (#211, sets consist of single items) and for a quantity below the units
        that are out (#483; lost units are written off on their loan instead).
    :raises InventoryConflict: for a category that would hide the item from a partner group that
        still has it issued (#1074).
    """
    group = db.get(Group, item.group_id)
    assert group is not None
    # Group first, then the item: the order of sets.py and of issue_loan (#483), so a change of the
    # quantity and a loan or a set change of the same item cannot deadlock
    lock_items(db, [item.id], [group.id])
    if values.quantity < item.quantity:
        # The lock issue_loan takes on a stock, so no unit goes out while the stock shrinks
        db.execute(select(InventoryItem.id).where(InventoryItem.id == item.id).with_for_update())
        out = db.scalar(
            select(func.coalesce(func.sum(Loan.quantity), 0)).where(
                Loan.kind == ITEM_LOAN_KIND, Loan.object_id == item.id, Loan.returned_on.is_(None)
            )
        )
        if values.quantity < out:
            raise InventoryError(
                _(
                    "{count} {unit} sind ausgegeben, die Menge kann nicht darunter "
                    "liegen. Verlorene Einheiten bucht die Rücknahme als verloren aus."
                ).format(count=out, unit=shown_unit(item.unit)),
                field="quantity",
            )
    # The group lock above is also the lock of sets.py, so the item cannot join a set while it
    # gets its quantity
    if values.quantity != 1 and (
        item.parent_id is not None
        or db.scalar(select(InventoryItem.id).where(InventoryItem.parent_id == item.id).limit(1))
    ):
        raise InventoryError(
            _("Ein Satz besteht nur aus Einzelstücken. Nimm den Gegenstand zuerst aus dem Satz."),
            field="quantity",
        )
    _apply(db, group, item_type(item.area), item, values, extend_lists)
    db.flush()
    return item


def _require_returned(db: Session, item: InventoryItem, message: str) -> None:
    """Refuses a step that would take away the proof who has an issued item (#1073).

    The item is locked first, its group before it like everywhere in the inventory: an issue at
    the same time, also by a partner group, either is seen here or waits and finds the item gone.

    :param db: Database session, the lock holds until the commit.
    :param item: The item.
    :param message: Translated message for an item that is issued.
    :raises InventoryConflict: while any group has the item or a part of the stock issued, or
        when the item was deleted in the meantime.
    """
    lock_items(db, [item.id])
    if (
        db.scalar(select(InventoryItem.id).where(InventoryItem.id == item.id).with_for_update())
        is None
    ):
        raise coded(InventoryConflict(_("Den Gegenstand gibt es nicht mehr.")), "already_done")
    open_loan = db.scalar(
        select(Loan.id)
        .where(Loan.kind == ITEM_LOAN_KIND, Loan.object_id == item.id, Loan.returned_on.is_(None))
        .limit(1)
    )
    if open_loan is not None:
        raise coded(InventoryConflict(message), "already_lent")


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
    for problem in retire_items(db, [item], on, reason, counted=counted).values():
        raise problem
    return item


def retire_items(
    db: Session,
    items: Collection[InventoryItem],
    on: date,
    reason: str | None,
    *,
    counted: bool = True,
) -> dict[uuid.UUID, InventoryError]:
    """Retires many items at once, with the same number of statements for any number (#1076).

    :param db: Database session, the caller commits.
    :param items: The items.
    :param on: Day of retiring.
    :param reason: Why, the same for all.
    :param counted: Count them in the statistics, see ``retire_item``.
    :return: Why an item could not be retired, by its id; the others are.
    :raises InventoryError: when the reason is too long or the day has a year that cannot be meant.
    """
    check_days(InventoryError, retired_on=on)
    ids = [item.id for item in items]
    # Groups first, then the items, both in the order of their ids like everywhere: an issue at
    # the same time either is seen here or waits and finds the item gone (#1073)
    lock_items(db, ids)
    # Read under the lock: of two requests at once the second must not overwrite day and reason
    rows = db.execute(
        select(InventoryItem.id, InventoryItem.retired_on)
        .where(InventoryItem.id.in_(ids))
        .order_by(InventoryItem.id)
        .with_for_update()
    )
    retired_on = {item_id: day for item_id, day in rows}
    issued = set(
        db.scalars(
            select(Loan.object_id).where(
                Loan.kind == ITEM_LOAN_KIND, Loan.object_id.in_(ids), Loan.returned_on.is_(None)
            )
        )
    )
    problems: dict[uuid.UUID, InventoryError] = {}
    retired: Counter[uuid.UUID] = Counter()
    text = _text(reason, "retired_reason", _("Der Grund"))
    for item in items:
        if item.id not in retired_on:
            problems[item.id] = coded(
                InventoryConflict(_("Den Gegenstand gibt es nicht mehr.")), "already_done"
            )
        elif item.id in issued:
            problems[item.id] = coded(
                InventoryConflict(
                    _("Der Gegenstand ist ausgegeben. Nimm ihn vor dem Aussondern zurück.")
                ),
                "already_lent",
            )
        elif retired_on[item.id] is not None:
            problems[item.id] = coded(
                InventoryError(_("Der Gegenstand ist schon ausgesondert.")), "already_done"
            )
        else:
            item.retired_on = on
            item.retired_reason = text
            retired[item.group_id] += 1
    db.flush()
    if counted:
        for group_id, amount in sorted(retired.items()):
            group = db.get(Group, group_id)
            assert group is not None
            bump(db, group.account_id, group.id, RETIRED_METRIC, amount)
    return problems


def restore_item(db: Session, item: InventoryItem) -> InventoryItem:
    """Takes back a retirement made by mistake.

    The retirement stays counted on its day in the statistics, counting figures only add up.

    :param db: Database session, the caller commits.
    :param item: The item.
    :return: The item.
    :raises InventoryError: when it is not retired.
    """
    if item.retired_on is None:
        raise coded(InventoryError(_("Der Gegenstand ist nicht ausgesondert.")), "already_done")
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
    :raises InventoryConflict: while the item is issued, also by a group it is shared with: the
        loan goes with the item, nobody would know who has it (#1073).
    :raises ValueError: When the item has attachments and no store is given.
    """
    _require_returned(
        db, item, _("Der Gegenstand ist ausgegeben. Nimm ihn vor dem Löschen zurück.")
    )
    if store is None:
        if has_attachments(db, [item.id]):
            raise ValueError("delete_item needs the file store for the attachments")
    else:
        forget_attachments(db, store, [item.id])
    for part in db.scalars(select(InventoryItem).where(InventoryItem.parent_id == item.id)):
        part.parent_id = None
    db.delete(item)
    db.flush()
