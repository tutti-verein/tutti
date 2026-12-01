# SPDX-License-Identifier: AGPL-3.0-or-later
"""The item form of the web pages: its fields, reading it and filling it from an item (#201).

The form sends every value as text. ``read_form`` turns it into ``ItemValues`` for the service
and reports a wrong value as ``InventoryError`` with the name of its field, so the page shows the
message there. The extra fields of all areas are fields of the form (``detail_<key>``); only those
of the area of the item are read, so a field added in ``types.py`` needs no change here.
"""

import uuid
from datetime import date

from pydantic import BaseModel, create_model

from tutti.clock import today
from tutti.models import InventoryItem, ItemCondition
from tutti.modules.inventar.service import InventoryError, ItemValues
from tutti.modules.inventar.types import ITEM_TYPES, ItemType
from tutti.purchase import PurchaseError, format_cost, parse_cost, parse_day, parse_purchase


class _CommonFields(BaseModel):
    """Fields of the item form every area has, all as entered."""

    number: str = ""
    name: str = ""
    category_id: str = ""
    manufacturer: str = ""
    model: str = ""
    serial_number: str = ""
    quantity: str = "1"
    unit: str = ""
    condition: str = ""
    location: str = ""
    last_checked_on: str = ""
    check_interval_months: str = ""
    replacement_value: str = ""
    instrument_id: str = ""
    note: str = ""
    purchase_date: str = ""
    purchase_shop: str = ""
    invoice_number: str = ""
    purchase_cost: str = ""


# Extra fields of every area, each once: ``detail_size`` and so on
_DETAIL_KEYS = sorted({field.key for item_type in ITEM_TYPES for field in item_type.fields})

ItemForm = create_model(
    "ItemForm",
    __base__=_CommonFields,
    **{f"detail_{key}": (str, "") for key in _DETAIL_KEYS},
)
"""The item form: the common fields and ``detail_<key>`` for every extra field of any area."""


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


def form_day(value: str, field: str, label: str) -> date | None:
    """Reads a day as ``YYYY-MM-DD`` or ``DD.MM.YYYY``.

    :param value: The value sent.
    :param field: Name of the field for the message.
    :param label: German name of the field.
    :return: The day, ``None`` when empty.
    :raises InventoryError: for no valid day.
    """
    try:
        return parse_day(value)
    except PurchaseError:
        raise InventoryError(f"Bitte für „{label}“ ein gültiges Datum angeben.", field) from None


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
            "Das Prüfintervall bitte in ganzen Monaten angeben.", field="check_interval_months"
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
        raise InventoryError("Die Anzahl bitte als ganze Zahl angeben.", field="quantity")
    condition = None
    if values["condition"]:
        try:
            condition = ItemCondition(values["condition"])
        except ValueError:
            raise InventoryError("Diesen Zustand gibt es nicht.", field="condition") from None
    try:
        replacement_value = parse_cost(values["replacement_value"])
    except PurchaseError:
        raise InventoryError(
            "Den Wiederbeschaffungswert bitte als Betrag angeben, zum Beispiel 1.200,00.",
            field="replacement_value",
        ) from None
    last_checked_on = form_day(values["last_checked_on"], "last_checked_on", "Letzte Prüfung")
    if last_checked_on is not None and last_checked_on > today():
        raise InventoryError("Die letzte Prüfung liegt in der Zukunft.", field="last_checked_on")
    try:
        purchase = parse_purchase(
            values["purchase_date"],
            values["purchase_shop"],
            values["invoice_number"],
            values["purchase_cost"],
        )
    except PurchaseError as error:
        raise InventoryError(str(error), field="purchase") from None
    return ItemValues(
        name=values["name"],
        number=values["number"],
        category_id=_uuid(values["category_id"], "category_id", "Diese Kategorie gibt es nicht."),
        manufacturer=values["manufacturer"],
        model=values["model"],
        serial_number=values["serial_number"],
        quantity=int(quantity_text),
        unit=values["unit"],
        condition=condition,
        location=values["location"],
        last_checked_on=last_checked_on,
        check_interval_months=parse_interval(values["check_interval_months"]),
        replacement_value=replacement_value,
        details={field.key: values[f"detail_{field.key}"] for field in area.fields},
        instrument_id=_uuid(
            values["instrument_id"], "instrument_id", "Dieses Instrument gibt es nicht."
        )
        if area.key == "instrument"
        else None,
        note=values["note"],
        purchase=purchase,
    )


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
        replacement_value=format_cost(item.replacement_value),
        instrument_id=str(item.instrument_id or ""),
        note=item.note or "",
        purchase_date=item.purchase_date.isoformat() if item.purchase_date else "",
        purchase_shop=item.purchase_shop or "",
        invoice_number=item.invoice_number or "",
        purchase_cost=format_cost(item.purchase_cost),
        **{f"detail_{key}": str(value) for key, value in (item.details or {}).items()},
    )


def form_field(error: InventoryError) -> str:
    """Names the form field an error belongs to.

    :param error: Error of the service or of ``read_form``.
    :return: Field name as in the form (``details.size`` becomes ``detail_size``), empty for an
        error about the whole entry.
    """
    if error.field is None:
        return ""
    return error.field.replace("details.", "detail_", 1)
