# SPDX-License-Identifier: AGPL-3.0-or-later
"""The item form of the web pages: its fields, reading it and filling it from an item (#201).

The form sends every value as text. ``read_form`` turns it into ``ItemValues`` for the service
and reports a wrong value as ``InventoryError`` with the name of its field, so the page shows the
message there. The extra fields of all areas are fields of the form (``detail_<key>``); only those
of the area of the item are read, so a field added in ``types.py`` needs no change here.

Maker, model and location are selects of the lists the group maintains (#490, ``maker_choices``,
``location_choice``); the model select follows the maker (htmx, ``…/models``). Listed fields
(size, colour, #485) are a select of the values of the chosen category
(``listed_choices``); where other values are allowed, the option "Andere…" (``OTHER``) and the
text field ``detail_<key>_other`` come with it. The text field wins when it is filled, so the
form works without JavaScript too.

Kind of inspection, interval and "Zuletzt geprüft" (#488, ``check_choices``) follow the category
in the same way: selects of its lists while it inspects, otherwise hidden fields that send the
values the item had, so saving neither shows nor changes them.
"""

import uuid
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from pydantic import BaseModel, create_model
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.display_text import shown_unit
from tutti.forms import errors_at
from tutti.i18n import _
from tutti.models import InventoryCategory, InventoryItem, ItemCondition
from tutti.modules.inventar.checks import intervals_of, kinds_of, months_label
from tutti.modules.inventar.field_values import (
    DEFAULT_UNIT,
    OTHER,
    UNIT_FIELD,
    detail_fields,
    find_option,
    free_allowed,
    is_default_unit,
    options_of,
)
from tutti.modules.inventar.service import InventoryError, ItemValues
from tutti.modules.inventar.types import ITEM_TYPES, ItemField, ItemType
from tutti.purchase import (
    PurchaseError,
    format_cost,
    parse_cost,
    parse_day,
    parse_purchase,
)
from tutti.value_lists import (
    LOCATION,
    MANUFACTURER,
    MODEL,
    ValueChoice,
    build_choice,
    find_value,
    model_scope,
    read_list,
)


class _CommonFields(BaseModel):
    """Fields of the item form every area has, all as entered."""

    number: str = ""
    name: str = ""
    # Id of the main item when the item is created as part of its set (#631); only the form of
    # a new item carries it, as a hidden field
    parent: str = ""
    category_id: str = ""
    manufacturer: str = ""
    model: str = ""
    serial_number: str = ""
    quantity: str = "1"
    unit: str = ""
    # Text of "Andere…" next to the select of the unit (#527); wins when filled
    unit_other: str = ""
    condition: str = ""
    location: str = ""
    last_checked_on: str = ""
    check_interval_months: str = ""
    check_kind: str = ""
    replacement_value: str = ""
    instrument_id: str = ""
    note: str = ""
    purchase_date: str = ""
    purchase_shop: str = ""
    invoice_number: str = ""
    purchase_cost: str = ""


# Extra fields of every area, each once: ``detail_size`` and so on
_DETAIL_KEYS = sorted({field.key for item_type in ITEM_TYPES for field in item_type.fields})
# Listed extra fields of every area, each once; they also get ``detail_<key>_other``
_LISTED_KEYS = sorted(
    {field.key for item_type in ITEM_TYPES for field in item_type.fields if field.listed}
)

ItemForm = create_model(
    "ItemForm",
    __base__=_CommonFields,
    **{f"detail_{key}": (str, "") for key in _DETAIL_KEYS},
    **{f"detail_{key}_other": (str, "") for key in _LISTED_KEYS},
)
"""The item form: the common fields, ``detail_<key>`` for every extra field of any area and
``detail_<key>_other`` for the text "Andere…" of every listed field."""


@dataclass
class ListedChoice:
    """The select of one listed field in the item form (#485).

    :param field: The extra field.
    :param name: Name of the select, ``detail_<key>``.
    :param label: Label shown, for the size what the category's sizes measure.
    :param options: Values offered as value and text; a value outside the list the item has
        comes last with "(nicht in der Liste)".
    :param selected: Value chosen, ``OTHER`` for the text field, empty for none.
    :param free: Whether "Andere…" with the text field is offered.
    :param other: Text of the field "Andere…".
    :param hint: German hint below the select, ``None`` for none.
    :param manage: Whether the hint links to the page "Kategorien".
    """

    field: ItemField
    name: str
    label: str
    options: list[tuple[str, str]]
    selected: str
    free: bool
    other: str
    hint: str | None = None
    manage: bool = False


@dataclass
class ListedFields:
    """The listed fields of the item form for one category.

    :param fields: One select per listed extra field of the area, in form order.
    :param unit: The select of the unit (#527), in the section "Bestand"; ``None`` before
        ``listed_choices`` built it.
    :param area: Key of the area, for the link to its tab on "Kategorien" (#489).
    :param category_id: Id of the chosen category as text, empty for none; the link jumps to it.
    """

    fields: list[ListedChoice] = field(default_factory=list)
    unit: ListedChoice | None = None
    area: str = ""
    category_id: str = ""


def listed_choices(
    area: ItemType,
    category: InventoryCategory | None,
    values: dict[str, Any],
    previous: dict[str, Any],
    *,
    own_category: bool = True,
    previous_unit: str | None = None,
) -> ListedFields:
    """Builds the selects of the listed fields of an area for the chosen category.

    :param area: The area of the item.
    :param category: The chosen category, ``None`` for none.
    :param values: Values of the form (``detail_<key>``, ``detail_<key>_other``, ``unit`` and
        ``unit_other``).
    :param previous: Extra fields of the item before the change, empty for a new one.
    :param own_category: Whether the category belongs to the group editing (only then the hint
        links to its page "Kategorien").
    :param previous_unit: Unit of the item before the change, ``None`` for a new one (#527).
    :return: The selects, the unit separately.
    """
    found = ListedFields(
        area=area.key, category_id=str(category.id) if category is not None else ""
    )
    for item_field in detail_fields(area.key):
        name = f"detail_{item_field.key}"
        found.fields.append(
            _choice(
                item_field,
                name,
                category,
                str(values.get(name) or ""),
                str(values.get(f"{name}_other") or ""),
                previous.get(item_field.key),
                own_category,
            )
        )
    unit = str(values.get("unit") or "")
    found.unit = _choice(
        UNIT_FIELD,
        "unit",
        category,
        # An empty unit is "Stück", the first option (#527)
        DEFAULT_UNIT if is_default_unit(unit) else unit,
        str(values.get("unit_other") or ""),
        previous_unit,
        own_category,
        first=DEFAULT_UNIT,
    )
    return found


def _choice(
    item_field: ItemField,
    name: str,
    category: InventoryCategory | None,
    value: str,
    other: str,
    previous: Any,
    own_category: bool,
    first: str | None = None,
) -> ListedChoice:
    """Builds the select of one listed field.

    :param item_field: The listed field.
    :param name: Name of the select in the form.
    :param category: The chosen category, ``None`` for none.
    :param value: Value chosen in the select.
    :param other: Text of the field "Andere…".
    :param previous: Value of the item before the change, ``None`` for none.
    :param own_category: Whether the hint may link to the page "Kategorien".
    :param first: Value always offered first, outside the list (the unit "Stück", #527); its
        text is translated (``shown_unit``, #579), its value stays as stored. ``None`` for a
        select that starts with "– keine –".
    :return: The select.
    """
    options = options_of(category, item_field.key)
    free = free_allowed(category, item_field)
    value = value.strip()
    other = other.strip()
    offered = [first, *options] if first is not None else options
    choices = [(option, option) for option in options]
    if first is not None:
        # The stored default "Stück" keeps its value, only its text follows the language (#579)
        choices.insert(0, (first, shown_unit(first)))
    selected = ""
    if other and free:
        selected = OTHER
    elif value and value != OTHER:
        listed = find_option(offered, value)
        if listed is not None:
            selected = listed
        elif free and value != previous:
            selected, other = OTHER, value
        else:
            # The value the item has (or a refused one): shown, so saving keeps it
            choices.append((value, _("{value} (nicht in der Liste)").format(value=value)))
            selected = value
    elif value == OTHER and free:
        selected = OTHER
    hint = None
    manage = False
    if not free:
        if category is None:
            hint = (
                _("Ohne Kategorie nur „{value}“.").format(value=shown_unit(first))
                if first is not None
                else _("Erst Kategorie wählen.")
            )
        elif not options:
            if first is None:
                hint = _("Die Kategorie hat noch keine {values}.").format(
                    values=item_field.plural or _("Werte")
                )
            else:
                hint = _("Die Kategorie hat keine weiteren {values}.").format(
                    values=item_field.plural
                )
            manage = own_category
    return ListedChoice(
        item_field, name, str(item_field.label), choices, selected, free, other, hint, manage
    )


@dataclass
class CheckFields:
    """Kind of inspection, interval and last inspection in the item form for one category (#488).

    :param enabled: Whether the category inspects its items; otherwise the form only carries the
        values of the item in hidden fields.
    :param kinds: Kinds offered as value and text; a kind outside the list the item has comes
        last with "(nicht in der Liste)".
    :param kind: Kind chosen, empty for none.
    :param intervals: Intervals offered as value (months as text) and text, likewise.
    :param interval: Interval chosen as text, empty for the default of the category.
    :param default_label: Text of the empty interval option, e.g. "Standard der Kategorie
        (12 Monate)".
    :param last_checked_on: Day of the last inspection as ``YYYY-MM-DD``, empty for none.
    """

    enabled: bool = False
    kinds: list[tuple[str, str]] = field(default_factory=list)
    kind: str = ""
    intervals: list[tuple[str, str]] = field(default_factory=list)
    interval: str = ""
    default_label: str = ""
    last_checked_on: str = ""


def check_choices(
    category: InventoryCategory | None,
    values: dict[str, Any],
    previous: InventoryItem | None,
) -> CheckFields:
    """Builds the inspection fields of the item form for the chosen category (#488).

    :param category: The chosen category, ``None`` for none.
    :param values: Values of the form (``check_kind``, ``check_interval_months``,
        ``last_checked_on``).
    :param previous: The item being changed, ``None`` for a new one.
    :return: The fields; without inspections in the category the values of the item, which the
        form sends back unchanged.
    """
    if not (category is not None and (category.check_kinds or category.check_intervals)):
        if previous is None:
            return CheckFields()
        return CheckFields(
            kind=previous.check_kind or "",
            interval=str(previous.check_interval_months or ""),
            last_checked_on=previous.last_checked_on.isoformat()
            if previous.last_checked_on
            else "",
        )
    kinds = kinds_of(category)
    kind = str(values.get("check_kind") or "").strip()
    kind_options = [(option, option) for option in kinds]
    if kind:
        listed = find_option(kinds, kind)
        if listed is not None:
            kind = listed
        else:
            # The kind the item has (or a refused one): shown, so saving keeps it
            kind_options.append((kind, _("{value} (nicht in der Liste)").format(value=kind)))
    intervals = intervals_of(category)
    interval = str(values.get("check_interval_months") or "").strip()
    interval_options = [(str(months), months_label(months)) for months in intervals]
    if interval and interval not in {value for value, _label in interval_options}:
        text = f"{months_label(int(interval))}" if interval.isdecimal() else interval
        interval_options.append((interval, _("{value} (nicht in der Liste)").format(value=text)))
    default = category.check_interval_months
    default_label = (
        _("Standard der Kategorie ({interval})").format(interval=months_label(default))
        if default is not None
        else _("Standard der Kategorie (kein Intervall)")
    )
    return CheckFields(
        enabled=True,
        kinds=kind_options,
        kind=kind,
        intervals=interval_options,
        interval=interval,
        default_label=default_label,
        last_checked_on=str(values.get("last_checked_on") or ""),
    )


@dataclass
class MakerChoices:
    """The selects of maker and model in the item form (#490).

    :param manufacturer: Select of the makers of the area.
    :param model: Select of the models of the chosen maker.
    """

    manufacturer: ValueChoice
    model: ValueChoice


def maker_choices(
    db: Session,
    list_group_id: uuid.UUID,
    slug: str,
    area: ItemType,
    values: dict[str, Any],
    item: InventoryItem | None,
    *,
    manage: bool,
    drop_foreign_model: bool = False,
) -> MakerChoices:
    """Builds the selects of maker and model for the values of the form.

    A value outside its list that the form holds stays selectable as "(nicht in der Liste)", so
    saving keeps it. When the maker was just changed (``drop_foreign_model``) a model that the
    new maker does not list is dropped instead, unless it is the pair the item already has.

    :param db: Database session.
    :param list_group_id: Group whose lists apply: the owner of the item.
    :param slug: Slug of the group of the user, for the link to the lists.
    :param area: The area of the item.
    :param values: Values of the form (``manufacturer`` and ``model``).
    :param item: The item being changed, ``None`` for a new one.
    :param manage: Whether the hints link to the page of the lists (own lists only).
    :param drop_foreign_model: Drop a model the chosen maker does not list.
    :return: The two selects.
    """
    maker = " ".join(str(values.get("manufacturer") or "").split())
    model = " ".join(str(values.get("model") or "").split())
    makers = read_list(db, list_group_id, MANUFACTURER, area.key)
    models = read_list(db, list_group_id, MODEL, model_scope(area.key, maker)) if maker else []
    if drop_foreign_model and model and find_value(models, model) is None:
        kept = (
            item is not None
            and item.model is not None
            and item.manufacturer is not None
            and find_value([item.manufacturer], maker) is not None
            and find_value([item.model], model) is not None
        )
        if not kept:
            model = ""
    link = f"/g/{slug}/inventory/categories?area={area.key}#makers" if manage else None
    model_hint = _("Erst einen Hersteller wählen.")
    if maker:
        model_hint = _("Für „{maker}“ sind noch keine Modelle angelegt.").format(maker=maker)
    model_choice = build_choice(
        "model",
        _("Modell"),
        models,
        model,
        empty_hint=model_hint,
        manage_url=link if maker else None,
        manage_label=_("Modelle anlegen"),
    )
    return MakerChoices(
        build_choice(
            "manufacturer",
            _("Hersteller"),
            makers,
            maker,
            empty_hint=_("Noch kein Hersteller angelegt."),
            manage_url=link,
            manage_label=_("Hersteller anlegen"),
        ),
        model_choice,
    )


def location_choice(
    db: Session, list_group_id: uuid.UUID, slug: str, current: str | None, *, manage: bool
) -> ValueChoice:
    """Builds the select of the location for the item form.

    :param db: Database session.
    :param list_group_id: Group whose list applies: the owner of the item.
    :param slug: Slug of the group of the user, for the link to the list.
    :param current: The location the form holds.
    :param manage: Whether the hint links to the page "Standorte".
    :return: The choice.
    """
    return build_choice(
        "location",
        _("Standort"),
        read_list(db, list_group_id, LOCATION),
        current,
        empty_hint=_("Noch kein Standort angelegt."),
        manage_url=f"/g/{slug}/inventory/locations" if manage else None,
        manage_label=_("Standorte anlegen"),
    )


def _uuid(value: str, field: str, message: str) -> uuid.UUID | None:
    """Reads an id chosen in a select.

    :param value: The value sent, empty for none.
    :param field: Name of the field for the message.
    :param message: German message for a value that is no id.
    :return: The id, ``None`` when empty.
    :raises InventoryError: for a value that is no id.
    """
    if not value.strip():
        return None
    try:
        return uuid.UUID(value.strip())
    except ValueError:
        raise InventoryError(message, field=field) from None


def form_day(value: str, field: str) -> date | None:
    """Reads a day as ``YYYY-MM-DD`` or ``DD.MM.YYYY``.

    :param value: The value sent.
    :param field: Name of the field the message belongs to.
    :return: The day, ``None`` when empty.
    :raises InventoryError: for no valid day.
    """
    try:
        return parse_day(value)
    except PurchaseError:
        raise InventoryError(_("Bitte ein gültiges Datum eingeben."), field) from None


def parse_interval(value: str) -> int | None:
    """Reads the months between two inspections as entered (#212).

    :param value: The value sent, empty for no interval.
    :return: The months, ``None`` when empty; the range is checked by the service.
    :raises InventoryError: for a value that is no whole number.
    """
    text = value.strip()
    if not text:
        return None
    if not (text.isascii() and text.isdecimal() and len(text) <= 4):
        raise InventoryError(
            _("Das Prüfintervall bitte in ganzen Monaten angeben."), field="check_interval_months"
        )
    return int(text)


def read_form(form: BaseModel, area: ItemType) -> ItemValues:
    """Checks the form of an item and turns it into the values for the service.

    :param form: The sent ``ItemForm``.
    :param area: Area of the item; only its extra fields are read.
    :return: Values for ``create_item`` or ``update_item``.
    :raises InventoryError: for a value that cannot be read, naming its field.
    """
    values = form.model_dump()
    quantity_text = values["quantity"].strip() or "1"
    # isdecimal alone lets other scripts' digits through; the length keeps int() cheap
    if not (quantity_text.isascii() and quantity_text.isdecimal() and len(quantity_text) <= 9):
        raise InventoryError(_("Die Anzahl bitte als ganze Zahl angeben."), field="quantity")
    condition = None
    if values["condition"]:
        try:
            condition = ItemCondition(values["condition"])
        except ValueError:
            raise InventoryError(_("Diesen Zustand gibt es nicht."), field="condition") from None
    try:
        replacement_value = parse_cost(values["replacement_value"])
    except PurchaseError:
        raise InventoryError(
            _("Den Wiederbeschaffungswert bitte als Betrag angeben, zum Beispiel 1.200,00."),
            field="replacement_value",
        ) from None
    last_checked_on = form_day(values["last_checked_on"], "last_checked_on")
    if last_checked_on is not None and last_checked_on > today():
        raise InventoryError(_("Die letzte Prüfung liegt in der Zukunft."), field="last_checked_on")
    try:
        purchase = parse_purchase(
            values["purchase_date"],
            values["purchase_shop"],
            values["invoice_number"],
            values["purchase_cost"],
        )
    except PurchaseError as error:
        raise InventoryError(str(error), field=error.field) from None
    return ItemValues(
        name=values["name"],
        number=values["number"],
        category_id=_uuid(
            values["category_id"], "category_id", _("Diese Kategorie gibt es nicht.")
        ),
        manufacturer=values["manufacturer"],
        model=values["model"],
        serial_number=values["serial_number"],
        quantity=int(quantity_text),
        unit=_unit(values),
        condition=condition,
        location=values["location"],
        last_checked_on=last_checked_on,
        check_interval_months=parse_interval(values["check_interval_months"]),
        check_kind=values["check_kind"].strip() or None,
        replacement_value=replacement_value,
        details={field.key: _detail(values, field) for field in area.fields},
        instrument_id=_uuid(
            values["instrument_id"], "instrument_id", _("Dieses Instrument gibt es nicht.")
        )
        if area.key == "instrument"
        else None,
        note=values["note"],
        purchase=purchase,
    )


def _detail(values: dict[str, Any], item_field: ItemField) -> str:
    """Reads one extra field of the form; for a listed field the text "Andere…" wins.

    :param values: The sent form as a dict.
    :param item_field: The extra field.
    :return: The value as entered, empty for none.
    """
    value = values[f"detail_{item_field.key}"]
    if not item_field.listed:
        return value
    other = values[f"detail_{item_field.key}_other"].strip()
    if other:
        return other
    return "" if value == OTHER else value


def _unit(values: dict[str, Any]) -> str:
    """Reads the unit of the form (#527); the text "Andere…" wins.

    :param values: The sent form as a dict.
    :return: The unit as entered, empty for "Stück".
    """
    other = values["unit_other"].strip()
    if other:
        return other
    return "" if values["unit"] == OTHER else values["unit"]


def form_of(item: InventoryItem) -> BaseModel:
    """Fills the form with the current values of an item.

    :param item: The item.
    :return: An ``ItemForm`` with every value as text.
    """
    return ItemForm(
        number=item.number,
        name=item.name,
        category_id=str(item.category_id or ""),
        manufacturer=item.manufacturer or "",
        model=item.model or "",
        serial_number=item.serial_number or "",
        quantity=str(item.quantity),
        unit=item.unit or "",
        condition=item.condition.value if item.condition else "",
        location=item.location or "",
        last_checked_on=item.last_checked_on.isoformat() if item.last_checked_on else "",
        check_interval_months=str(item.check_interval_months or ""),
        check_kind=item.check_kind or "",
        replacement_value=format_cost(item.replacement_value),
        instrument_id=str(item.instrument_id or ""),
        note=item.note or "",
        purchase_date=item.purchase_date.isoformat() if item.purchase_date else "",
        purchase_shop=item.purchase_shop or "",
        invoice_number=item.invoice_number or "",
        purchase_cost=format_cost(item.purchase_cost),
        **{f"detail_{key}": str(value) for key, value in (item.details or {}).items()},
    )


def form_errors(error: InventoryError | None) -> dict[str, str]:
    """Sorts an error under the field of the form it belongs to (``tutti.forms.errors_at``).

    :param error: Error of the service or of ``read_form``, ``None`` for none.
    :return: The message by the name of its field in the form (``details.size`` is
        ``detail_size`` there), ``form`` for an error about the whole entry.
    """
    if error is None or error.field is None:
        return errors_at(error)
    return errors_at(error, {error.field: error.field.replace("details.", "detail_", 1)})
