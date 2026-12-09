# SPDX-License-Identifier: AGPL-3.0-or-later
"""Exporting the inventory as CSV or Excel file (#205), for the insurance, the audit of the
accounts or the annual meeting, and as the way back if the module is no longer used.

The export takes the items of the list with its filters and sort order (``sharing.search_items``)
and writes one row per item. The columns come in the order of the import (#204) and carry
header names the import recognises (``excel_import.service.suggest_columns``), so an exported
file goes back in unchanged. A few columns the import does not read follow at the end: status,
retiring and the owner of shared items.

A member sees in the file exactly what the list and the API show them: purchase data only for
items they may change, who has an item only for items they may issue and only when this group
issued it (``sharing.allowed_permissions``).
"""

import io
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.groups.account_export import csv_bytes
from tutti.history.anonymous import api_recipient
from tutti.i18n import _
from tutti.models import Loan, MaintenanceStatus
from tutti.modules.inventar.access import ISSUE, WRITE
from tutti.modules.inventar.german import german
from tutti.modules.inventar.loans import issued_units, open_item_loans
from tutti.modules.inventar.maintenance import repair_items
from tutti.modules.inventar.retire_reason import shown_reason
from tutti.modules.inventar.service import CONDITION_LABELS
from tutti.modules.inventar.sharing import (
    ItemFilters,
    VisibleItem,
    allowed_permissions,
    search_items,
)
from tutti.modules.inventar.types import ITEM_TYPES, TYPES_BY_KEY, ItemType
from tutti.stored_text import in_source_language

# Formats and their media types
FORMATS = {
    "csv": "text/csv; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
# Most items in one file; a club has far fewer, the limit only guards memory and time
MAX_EXPORT = 20_000

# Columns the import reads, in its order; the names are synonyms of ``ITEM_SYNONYMS``
IMPORT_COLUMNS: tuple[tuple[str, str], ...] = (
    ("number", "Inventarnummer"),
    ("area", "Bereich"),
    ("category", "Kategorie"),
    ("name", "Bezeichnung"),
    ("manufacturer", "Hersteller"),
    ("model", "Modell"),
    ("serial_number", "Seriennummer"),
    ("quantity", "Anzahl"),
    ("unit", "Einheit"),
    ("condition", "Zustand"),
    ("location", "Standort"),
    ("last_checked_on", "Letzte Prüfung"),
    ("check_kind", "Prüfart"),
    ("replacement_value", "Wiederbeschaffungswert"),
    ("purchase_date", "Anschaffungsdatum"),
    ("purchase_cost", "Anschaffungswert"),
    ("purchase_shop", "Händler"),
    ("invoice_number", "Rechnungsnummer"),
    ("assigned_to", "Zugeordnet an"),
    ("issued_on", "Ausgabedatum"),
    ("due_on", "Geplante Rückgabe"),
    ("note", "Bemerkungen"),
)
# Columns only the export writes; the import ignores them
EXTRA_COLUMNS: tuple[tuple[str, str], ...] = (
    ("status", "Status"),
    # Units of a stock out over every group (#483); the import reads "Zugeordnet an" of single
    # items only
    ("issued_quantity", "Ausgegeben (Menge)"),
    ("retired_on", "Ausgesondert am"),
    ("retired_reason", "Grund der Aussonderung"),
    ("owner", "Gehört zu"),
)
# Money columns get a currency format in Excel, date columns a German date format
MONEY = frozenset({"replacement_value", "purchase_cost"})
DAYS = frozenset({"last_checked_on", "purchase_date", "issued_on", "due_on", "retired_on"})

Cell = str | int | Decimal | date | None


class ExportTooLargeError(Exception):
    """More items match than one file takes (``MAX_EXPORT``); the message is German."""


@dataclass(frozen=True)
class Export:
    """Header and rows of an export, ready to be written as CSV or Excel.

    :param keys: Column keys, ``details.<key>`` for the extra fields of an area.
    :param headers: German column names in the same order.
    :param rows: One row per item, values typed (text, number, amount, date or empty).
    """

    keys: list[str]
    headers: list[str]
    rows: list[list[Cell]]


def columns_for(area: ItemType | None) -> list[tuple[str, str]]:
    """Lists the columns of an export of one area or of all areas.

    :param area: The area, ``None`` for all; its extra fields follow the notes, those of all
        areas (each key once) for an export of all areas.
    :return: Column key and German name, in the order of the file.
    """
    areas: Sequence[ItemType] = ITEM_TYPES if area is None else (area,)
    details: dict[str, str] = {}
    for item_type in areas:
        for item_field in item_type.fields:
            details.setdefault(f"details.{item_field.key}", german(item_field.label))
    return [*IMPORT_COLUMNS, *details.items(), *EXTRA_COLUMNS]


def _status(visible: VisibleItem, loans: Sequence[Loan], repair: MaintenanceStatus | None) -> str:
    """Names the state of an item in a word.

    :param visible: The item as the group sees it.
    :param loans: Its open loans, whichever group issued them.
    :param repair: Status of its open repair, ``None`` without one (#654).
    :return: ``Ausgesondert``, ``Ausgegeben``, ``Teilweise ausgegeben`` (a stock with free
        units, #483), ``In Reparatur`` (running repair), ``Reparatur offen`` (only reported),
        ``Leer`` (an emptied stock) or ``Verfügbar``.
    """
    if visible.item.retired_on is not None:
        return "Ausgesondert"
    if loans and issued_units(loans) < visible.item.quantity:
        return "Teilweise ausgegeben"
    if loans:
        return "Ausgegeben"
    if repair is MaintenanceStatus.IN_PROGRESS:
        return "In Reparatur"
    if repair is not None:
        return "Reparatur offen"
    if visible.item.quantity == 0:
        # A stock whose units were all written off (#483): nothing to issue, like on the page
        return "Leer"
    return "Verfügbar"


def _row(
    ctx: GroupContext,
    visible: VisibleItem,
    keys: Sequence[str],
    loans: Sequence[Loan],
    repair: MaintenanceStatus | None,
) -> list[Cell]:
    """Writes one item as a row, leaving out what the member may not see.

    :param ctx: Group context of the request.
    :param visible: The item as the group sees it.
    :param keys: Column keys of the export.
    :param loans: Its open loans, empty when it is not issued; several for a stock (#483).
    :param repair: Status of its open repair, ``None`` without one.
    :return: The values by column; a stock out to several recipients names each with its
        quantity in "Zugeordnet an" and the earliest dates.
    """
    item = visible.item
    allowed = allowed_permissions(visible, ctx.permissions)
    may_buy = WRITE in allowed
    # Names only of own loans and only where the member may issue the item, as in the list
    shown = [found for found in loans if ISSUE in allowed and found.group_id == ctx.group.id]
    shown_loan = shown[0] if shown else None
    stock = any(found.stock for found in loans) or item.quantity != 1
    values: dict[str, Cell] = {
        "number": item.number,
        "area": german(TYPES_BY_KEY[item.area].label) if item.area in TYPES_BY_KEY else item.area,
        "category": item.category.name if item.category is not None else None,
        "name": item.name,
        "manufacturer": item.manufacturer,
        "model": item.model,
        "serial_number": item.serial_number,
        "quantity": item.quantity,
        "unit": item.unit,
        "condition": german(CONDITION_LABELS[item.condition]) if item.condition else None,
        "location": item.location,
        "last_checked_on": item.last_checked_on,
        "check_kind": item.check_kind,
        "replacement_value": item.replacement_value,
        "purchase_date": item.purchase_date if may_buy else None,
        "purchase_cost": item.purchase_cost if may_buy else None,
        "purchase_shop": item.purchase_shop if may_buy else None,
        "invoice_number": item.invoice_number if may_buy else None,
        "assigned_to": "; ".join(
            f"{api_recipient(found.recipient_name)} ({found.quantity})" for found in shown
        )
        if stock and shown
        else (api_recipient(shown_loan.recipient_name) if shown_loan is not None else None),
        "issued_on": shown_loan.issued_on if shown_loan is not None else None,
        "due_on": min((found.due_on for found in shown if found.due_on), default=None),
        "note": item.note,
        "status": _status(visible, loans, repair),
        "issued_quantity": issued_units(loans) if stock else None,
        "retired_on": item.retired_on,
        "retired_reason": in_source_language(lambda: shown_reason(item.retired_reason)),
        "owner": visible.owner_name,
    }
    details = item.details or {}
    for key in keys:
        if key.startswith("details."):
            value = details.get(key.removeprefix("details."))
            values[key] = None if value is None or value == "" else str(value)
    return [values.get(key) for key in keys]


def build_export(
    db: Session,
    ctx: GroupContext,
    area: ItemType | None,
    filters: ItemFilters,
    ids: Sequence[uuid.UUID] = (),
) -> Export:
    """Collects the items of the list with its filters as rows of a file.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param area: Only this area, ``None`` for all areas.
    :param filters: Search, filters and sort order of the list; the page is ignored.
    :param ids: Only these of the matching items (rows ticked in the list), empty for all.
    :return: Header and rows.
    :raises ExportTooLargeError: When more than ``MAX_EXPORT`` items match.
    """
    columns = columns_for(area)
    keys = [key for key, _label in columns]
    found, total = search_items(
        db, ctx.group, area.key if area else None, replace(filters, page=1, per_page=MAX_EXPORT)
    )
    # Also with ticked rows: they are picked from the first MAX_EXPORT matches only
    if total > MAX_EXPORT:
        raise ExportTooLargeError(
            _(
                "Es passen höchstens {limit} Gegenstände in eine Datei, bitte die Liste filtern."
            ).format(limit=f"{MAX_EXPORT:,}".replace(",", "."))
        )
    if ids:
        wanted = set(ids)
        found = [visible for visible in found if visible.item.id in wanted]
    item_ids = [visible.item.id for visible in found]
    loans = open_item_loans(db, item_ids)
    repairs = repair_items(db, item_ids)
    rows = [
        _row(ctx, visible, keys, loans.get(visible.item.id, []), repairs.get(visible.item.id))
        for visible in found
    ]
    return Export(keys=keys, headers=[label for _key, label in columns], rows=rows)


def _csv_cell(key: str, value: Cell) -> str | int:
    """Writes a value the way a German spreadsheet reads it.

    :param key: Column key.
    :param value: Typed value.
    :return: Text (dates ``31.12.2026``, amounts ``1234,50``) or a whole number.
    """
    if value is None:
        return ""
    if isinstance(value, date):
        return value.strftime("%d.%m.%Y")
    if isinstance(value, Decimal):
        return f"{value:.2f}".replace(".", ",")
    return value


def to_csv(export: Export) -> bytes:
    """Writes an export as CSV (semicolon, UTF-8 with BOM, like the other exports of Tutti).

    :param export: Header and rows.
    :return: File content; cells a spreadsheet would run as a formula start with a quote.
    """
    rows = [
        [_csv_cell(key, value) for key, value in zip(export.keys, row, strict=True)]
        for row in export.rows
    ]
    return csv_bytes(rows, export.headers)


def to_xlsx(export: Export, sheet_name: str) -> bytes:
    """Writes an export as Excel file with one sheet.

    Dates and amounts stay dates and numbers, the header is bold, frozen and has a filter. Text
    is always stored as text, so a cell starting with ``=`` never becomes a formula.

    :param export: Header and rows.
    :param sheet_name: Name of the sheet, at most 31 characters are kept.
    :return: File content.
    """
    workbook = Workbook()
    sheet = workbook.active
    # Excel refuses longer names and these characters in sheet names
    sheet.title = "".join(c for c in sheet_name if c not in "[]:*?/\\")[:31] or "Inventar"
    sheet.append(export.headers)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for row_index, row in enumerate(export.rows, start=2):
        for column_index, (key, value) in enumerate(zip(export.keys, row, strict=True), start=1):
            if isinstance(value, str):
                # Control characters (e.g. pasted from a word processor) are not allowed in XML
                value = ILLEGAL_CHARACTERS_RE.sub("", value)
            cell = sheet.cell(row=row_index, column=column_index, value=value)
            if isinstance(value, str):
                cell.data_type = "s"
            elif key in MONEY and value is not None:
                cell.number_format = '#,##0.00 "€"'
            elif key in DAYS and value is not None:
                cell.number_format = "DD.MM.YYYY"
    for column_index, header in enumerate(export.headers, start=1):
        sheet.column_dimensions[get_column_letter(column_index)].width = max(12, len(header) + 2)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def file_name(slug: str, area: ItemType | None, extension: str, day: date) -> str:
    """Names the downloaded file.

    :param slug: Short name of the group.
    :param area: The exported area, ``None`` for all.
    :param extension: ``csv`` or ``xlsx``.
    :param day: Day of the export.
    :return: Name like ``inventar-beispiel-instruments-2026-11-29.xlsx``.
    """
    part = area.path if area is not None else "alle"
    return f"inventar-{slug}-{part}-{day.isoformat()}.{extension}"


def render(export: Export, file_format: str, sheet_name: str) -> bytes:
    """Writes an export in one of ``FORMATS``.

    :param export: Header and rows.
    :param file_format: ``csv`` or ``xlsx``.
    :param sheet_name: Name of the Excel sheet.
    :return: File content.
    :raises ValueError: For an unknown format.
    """
    if file_format == "csv":
        return to_csv(export)
    if file_format == "xlsx":
        return to_xlsx(export, sheet_name)
    raise ValueError(file_format)
