# SPDX-License-Identifier: AGPL-3.0-or-later
"""Lists of values per category for extra fields such as size and colour (#485).

An extra field with ``ItemField.listed`` keeps a list of values in each category: the size in
``InventoryCategory.size_options`` (also used for sorting, #211), every
other field in ``value_options`` under its key. The item form offers the values of the chosen
category in a select. The lists are closed: another value may only be entered when the category
allows it for the field (``free_fields``, e.g. "Andere Größen erlauben"). The service checks this
when an item is created or changed (``check_listed``), so web and API behave the same; a value
the item already had stays, also outside the list, and removing a value from a list changes no
item. Imports of old lists (Excel, account import, seed) never refuse a value, they add it to
the list of the category instead (``learn_values``).

The unit of an item (``InventoryItem.unit``, #527) is listed the same way, although it is a
column of its own and no extra field: ``UNIT_FIELD`` is part of ``listed_fields`` of every area,
so the page "Kategorien", the category API and the account export keep its list in
``value_options["unit"]``. "Stück" (``DEFAULT_UNIT``) is always allowed, is never part of a list
and is the unit of an item without one. It is stored in German in every language; pages show it
through ``shown_unit`` (#579). Code that walks the extra fields of an item uses
``detail_fields``, which leaves the unit out; the service checks the unit with ``check_unit``.
"""

from collections.abc import Iterable
from typing import Any

from tutti.display_text import DEFAULT_UNIT, is_default_unit, named_default_unit
from tutti.i18n import _, _l
from tutti.models import InventoryCategory
from tutti.modules.inventar.service import InventoryError
from tutti.modules.inventar.types import TYPES_BY_KEY, ItemField

# Key of the size, the one listed field with a column of its own (``size_options``)
SIZE_KEY = "size"
# Most values one category lists per field; more is a typing accident, not a uniform
MAX_OPTIONS = 60
# Key of the unit (#527) in value_options and free_fields; a column of the item, not a detail
UNIT_KEY = "unit"
# The unit as a listed field; max_length as the column InventoryItem.unit
UNIT_FIELD = ItemField(
    key=UNIT_KEY,
    label=_l("Einheit"),
    max_length=20,
    suggest=False,
    listed=True,
    plural=_l("Einheiten"),
)
# Value of the option "Andere…" in the select of a listed field; never a value of a list
OTHER = "__other__"


def listed_fields(area: str) -> list[ItemField]:
    """Lists the extra fields of an area that keep values per category.

    :param area: Key of the area.
    :return: The listed fields in form order, the unit (``UNIT_FIELD``, #527) last; none for an
        unknown area.
    """
    item_type = TYPES_BY_KEY.get(area)
    if item_type is None:
        return []
    return [*(f for f in item_type.fields if f.listed), UNIT_FIELD]


def detail_fields(area: str) -> list[ItemField]:
    """Lists the listed extra fields of an area stored in ``InventoryItem.details``.

    :param area: Key of the area.
    :return: The listed fields without the unit, which is a column of its own.
    """
    return [f for f in listed_fields(area) if f.key != UNIT_KEY]


def listed_field(area: str, key: str) -> ItemField | None:
    """Finds a listed extra field of an area.

    :param area: Key of the area.
    :param key: Key of the field.
    :return: The field, ``None`` when the area has no such listed field.
    """
    return next((f for f in listed_fields(area) if f.key == key), None)


def options_of(category: InventoryCategory | None, key: str) -> list[str]:
    """Returns the values a category lists for a field.

    :param category: The category, ``None`` for an item without one.
    :param key: Key of the field.
    :return: The values in their order; empty without category or list.
    """
    if category is None:
        return []
    if key == SIZE_KEY:
        return list(category.size_options or [])
    values = (category.value_options or {}).get(key) or []
    return [value for value in values if isinstance(value, str)]


def free_allowed(category: InventoryCategory | None, item_field: ItemField) -> bool:
    """Tells whether a value outside the list of the category may be entered.

    :param category: The category, ``None`` for an item without one (never free then).
    :param item_field: A listed field.
    :return: ``True`` when the category names the field in ``free_fields``.
    """
    return category is not None and item_field.key in (category.free_fields or [])


def find_option(options: Iterable[str], value: str) -> str | None:
    """Finds a value in a list, whatever the case.

    :param options: The values of the list.
    :param value: The value looked for.
    :return: The value as the list spells it, ``None`` when it is not listed.
    """
    wanted = value.strip().lower()
    return next((option for option in options if option.lower() == wanted), None)


def check_values(item_field: ItemField, values: Iterable[str], field: str) -> list[str]:
    """Checks the list of values of a field: each at most as long as the field, each once.

    :param item_field: The listed field.
    :param values: Values in the wanted order.
    :param field: Name of the form or API field for errors, e.g. ``size_options``.
    :return: The values without surrounding spaces and without empty ones; a repeated value
        (whatever the case) keeps its first place.
    :raises InventoryError: for a value that is too long, the reserved value ``OTHER`` or too
        many values.
    """
    limit = item_field.max_length
    found: list[str] = []
    seen: set[str] = set()
    for raw in values:
        value = raw.strip()
        if not value or value.lower() in seen:
            continue
        # "Stück" is always allowed and never listed (#527)
        if item_field.key == UNIT_KEY and is_default_unit(value):
            continue
        if value == OTHER:
            raise InventoryError(
                _("„{value}“ ist als Wert nicht erlaubt.").format(value=OTHER), field=field
            )
        if len(value) > limit:
            raise InventoryError(
                _("{label} „{value}“ ist länger als {limit} Zeichen.").format(
                    label=item_field.label, value=value[:30], limit=limit
                ),
                field=field,
            )
        seen.add(value.lower())
        found.append(value)
    if len(found) > MAX_OPTIONS:
        raise InventoryError(
            _("Eine Kategorie kann höchstens {limit} Werte für {label} haben.").format(
                limit=MAX_OPTIONS, label=item_field.label
            ),
            field=field,
        )
    return found


def options_field(key: str) -> str:
    """Names the field of a list in forms, API and errors.

    :param key: Key of the extra field.
    :return: ``size_options`` for the size, ``value_options.<key>`` otherwise.
    """
    return "size_options" if key == SIZE_KEY else f"value_options.{key}"


def set_options(category: InventoryCategory, key: str, values: Iterable[str]) -> list[str]:
    """Sets the values a category lists for a field; items keep their values.

    :param category: The category, loaded with ``category_in_group``.
    :param key: Key of the field.
    :param values: Values in their order, empty for none.
    :return: The values as stored; the caller flushes or commits.
    :raises InventoryError: for a field the area of the category does not list (when values are
        given), a value that is too long or too many values.
    """
    values = list(values)
    item_field = listed_field(category.area, key)
    if item_field is None:
        if any(value.strip() for value in values):
            raise InventoryError(
                _("In diesem Bereich gibt es dieses Feld nicht."), field=options_field(key)
            )
        return []
    checked = check_values(item_field, values, options_field(key))
    if key == SIZE_KEY:
        category.size_options = checked
    else:
        # A new dict, so the change of the JSON column is noticed
        lists = {k: v for k, v in (category.value_options or {}).items() if k != key}
        if checked:
            lists[key] = checked
        category.value_options = lists
    return checked


def check_free_fields(area: str, data: Any) -> list[str]:
    """Checks the keys of the listed fields that allow other values, as API or export send them.

    :param area: Key of the area of the category.
    :param data: List of field keys, e.g. ``["size"]``.
    :return: The keys in form order, each once.
    :raises InventoryError: for no list of texts or a key the area does not list.
    """
    if not isinstance(data, list) or not all(isinstance(key, str) for key in data):
        raise InventoryError(
            _("Die freien Felder müssen eine Liste von Texten sein."), field="free_fields"
        )
    keys = [item_field.key for item_field in listed_fields(area)]
    unknown = next((key for key in data if key not in keys), None)
    if unknown is not None:
        raise InventoryError(
            _("Für das Feld „{field}“ gibt es hier keine Liste.").format(field=unknown[:30]),
            field="free_fields",
        )
    return [key for key in keys if key in data]


def set_free_fields(category: InventoryCategory, keys: Iterable[str]) -> list[str]:
    """Sets the listed fields of a category that allow values outside their list.

    :param category: The category.
    :param keys: Keys of the fields, e.g. ``["size", "colour"]``; empty closes every list.
    :return: The keys as stored, in form order.
    :raises InventoryError: for a key the area of the category does not list.
    """
    checked = check_free_fields(category.area, list(keys))
    category.free_fields = checked
    return checked


def check_value_options(area: str, data: Any) -> dict[str, list[str]]:
    """Checks lists of values by field key as the API or an account export sends them.

    :param area: Key of the area of the category.
    :param data: Lists by key; the size is not part of it (``size_options``).
    :return: The checked lists, only non-empty ones.
    :raises InventoryError: for no object, a key the area does not list, a list that is no list
        of texts, a value that is too long or too many values.
    """
    if not isinstance(data, dict):
        raise InventoryError(_("Die Werte müssen je Feld als Liste kommen."), field="value_options")
    checked: dict[str, list[str]] = {}
    for key, values in data.items():
        item_field = listed_field(area, str(key))
        if item_field is None or key == SIZE_KEY:
            raise InventoryError(
                _("Für das Feld „{field}“ gibt es hier keine Liste.").format(field=str(key)[:30]),
                field="value_options",
            )
        if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
            raise InventoryError(
                _("Die Werte für {label} müssen eine Liste von Texten sein.").format(
                    label=item_field.label
                ),
                field=options_field(item_field.key),
            )
        found = check_values(item_field, values, options_field(item_field.key))
        if found:
            checked[item_field.key] = found
    return checked


def missing_values(
    category: InventoryCategory | None, area: str, details: dict[str, Any]
) -> list[tuple[ItemField, str]]:
    """Finds values of an item that the list of its category does not have yet.

    :param category: The category of the item, ``None`` for none (nothing to add to then).
    :param area: Key of the area.
    :param details: Extra fields of the item; with the unit under ``UNIT_KEY`` when it should be
        looked at too (see ``with_unit``).
    :return: Field and value for each value not in the list, in form order.
    """
    if category is None:
        return []
    missing: list[tuple[ItemField, str]] = []
    for item_field in listed_fields(area):
        value = details.get(item_field.key)
        if (
            isinstance(value, str)
            and value.strip()
            and not (item_field.key == UNIT_KEY and is_default_unit(value))
            and find_option(options_of(category, item_field.key), value) is None
        ):
            missing.append((item_field, value.strip()))
    return missing


def learn_values(
    category: InventoryCategory | None, area: str, details: dict[str, Any]
) -> list[tuple[ItemField, str]]:
    """Adds the values of an item that its category does not list yet to the end of the lists.

    Imports of old lists use it, so no value is refused; a full list (``MAX_OPTIONS``) takes no
    more, the item keeps its value anyway.

    :param category: The category of the item, ``None`` for none.
    :param area: Key of the area.
    :param details: Extra fields of the item, checked already.
    :return: Field and value for each value added.
    """
    added: list[tuple[ItemField, str]] = []
    for item_field, value in missing_values(category, area, details):
        assert category is not None
        options = options_of(category, item_field.key)
        if len(options) >= MAX_OPTIONS or len(value) > item_field.max_length:
            continue
        set_options(category, item_field.key, [*options, value])
        added.append((item_field, value))
    return added


def check_listed(
    category: InventoryCategory | None,
    area: str,
    details: dict[str, str],
    previous: dict[str, Any],
) -> dict[str, str]:
    """Checks the values of listed fields against the list of the category.

    A listed value takes the spelling of the list. A value outside the list is refused when the
    field allows free entry only with the category's permission and the category does not give
    it, unless the item had exactly this value before (old values stay until changed).

    :param category: The category of the item, ``None`` for none.
    :param area: Key of the area.
    :param details: Extra fields as checked by ``service.check_details``.
    :param previous: Extra fields of the item before the change, empty for a new item.
    :return: The details with listed values spelled as in the list.
    :raises InventoryError: at ``details.<key>`` for a value that is not allowed.
    """
    checked = dict(details)
    for item_field in detail_fields(area):
        value = checked.get(item_field.key)
        if value is None:
            continue
        listed = find_option(options_of(category, item_field.key), value)
        if listed is not None:
            checked[item_field.key] = listed
        elif not free_allowed(category, item_field) and value != previous.get(item_field.key):
            if category is None:
                message = _("Für {label} zuerst eine Kategorie wählen.").format(
                    label=item_field.label
                )
            else:
                message = _(
                    "{label} „{value}“ steht nicht in der Liste der Kategorie „{name}“."
                ).format(label=item_field.label, value=value[:30], name=category.name)
            raise InventoryError(message, field=f"details.{item_field.key}")
    return checked


def with_unit(details: dict[str, Any], unit: str | None) -> dict[str, Any]:
    """Adds the unit of an item to its extra fields, for ``missing_values`` and ``learn_values``.

    :param details: Extra fields of the item.
    :param unit: Unit of the item, ``None`` or empty for "Stück".
    :return: A new dict with the unit under ``UNIT_KEY``.
    """
    return {**details, UNIT_KEY: (unit or "").strip()}


def check_unit(category: InventoryCategory | None, value: str | None, previous: str | None) -> str:
    """Checks the unit of an item against the list of its category (#527).

    "Stück" is always allowed. A listed unit takes the spelling of the list. Another unit is
    refused unless the category allows other units or the item had exactly this unit before
    (old units stay until changed).

    :param category: The category of the item, ``None`` for none (only "Stück" then).
    :param value: The unit as entered, ``None`` or empty for "Stück".
    :param previous: The unit of the item before the change, ``None`` for a new item.
    :return: The unit to store.
    :raises InventoryError: at ``unit`` for a unit that is not allowed.
    """
    unit = (value or "").strip()
    if is_default_unit(unit):
        return DEFAULT_UNIT
    listed = find_option(options_of(category, UNIT_KEY), unit)
    if listed is not None:
        return listed
    if free_allowed(category, UNIT_FIELD) or unit == previous:
        return unit
    if category is None:
        raise InventoryError(
            _("Ohne Kategorie gibt es nur die Einheit „{unit}“.").format(unit=named_default_unit()),
            field=UNIT_KEY,
        )
    raise InventoryError(
        _("Einheit „{unit}“ steht nicht in der Liste der Kategorie „{name}“.").format(
            unit=unit[:30], name=category.name
        ),
        field=UNIT_KEY,
    )
