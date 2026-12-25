# SPDX-License-Identifier: AGPL-3.0-or-later
"""Inventory in the account export and import: categories, items, maintenance, counts (#293).

``tutti.groups.account_export`` writes what ``export_group`` returns as ``modules.inventar`` of a
group into ``export.json`` (version 3), ``tutti.groups.account_import`` hands it back to
``import_group`` and ``import_shares`` on the new installation (``ACCOUNT_TRANSFER``, the hook
``ModuleSpec.account_transfer``). Loans, history and short links of
items are generic and travel with the core, keyed by the item ids that ``import_group`` maps.

The archive is untrusted: every item goes through ``create_item`` like a form, everything else is
checked the same way the service checks input, and what does not fit is left out with a note for
the person importing. Members are not part of the export, so who started or checked a count is
not taken over, nor who reported damage or loss of an item (#425): the record keeps the kind and
the member's text of the report. Photos and documents of items (#203) travel as files through
``export_files`` and ``import_files``; the import checks and rewrites them like an upload.
"""

import uuid
from collections import Counter
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from tutti.attachment_files import AttachmentFileError
from tutti.config import Settings
from tutti.groups.transfer_kinds import (
    AccountTransfer,
    ArchiveReader,
    ArchiveWriter,
    CsvTable,
    ImportedGroup,
    Objects,
)
from tutti.history.service import jsonable
from tutti.i18n import _
from tutti.models import (
    AttachmentKind,
    Group,
    Instrument,
    InventoryAttachment,
    InventoryCategory,
    InventoryCount,
    InventoryCountEntry,
    InventoryItem,
    InventoryMaintenance,
    InventoryShare,
    ItemCondition,
    MaintenanceKind,
    MaintenanceStatus,
    ReportKind,
    ShareLevel,
)
from tutti.models.base import utc_now
from tutti.modules.inventar import maintenance
from tutti.modules.inventar.attachment_storage import archive_name, file_key
from tutti.modules.inventar.attachments import (
    TITLE_LENGTH,
    add_attachment,
    set_cover,
    set_maintenance,
)
from tutti.modules.inventar.checks import MAX_KIND_LENGTH, learn_checks, set_checks
from tutti.modules.inventar.field_values import (
    SIZE_KEY,
    check_free_fields,
    check_value_options,
    find_option,
    listed_fields,
    missing_values,
    options_of,
    with_unit,
)
from tutti.modules.inventar.german import german
from tutti.modules.inventar.service import (
    CONDITION_LABELS,
    ITEM_LOAN_KIND,
    MAX_LENGTHS,
    MAX_NOTE_LENGTH,
    MAX_QUANTITY,
    InventoryError,
    ItemValues,
    create_category,
    create_item,
    item_type,
)
from tutti.modules.inventar.sharing import SHARE_HISTORY_KIND
from tutti.modules.inventar.sizes import check_options, has_sizes
from tutti.modules.inventar.types import (
    TYPES_BY_KEY,
    ItemField,
    current_key,
    fold_former_details,
)
from tutti.purchase import PurchaseError, parse_purchase


def export_group(db: Session, group: Group) -> dict[str, Any]:
    """Describes the inventory a group owns, with its maintenance, counts and grants.

    :param db: Database session.
    :param group: The primary group.
    :return: JSON-compatible description; ids are those of this installation, the import maps
        them.
    """
    categories = db.scalars(
        select(InventoryCategory)
        .where(InventoryCategory.group_id == group.id)
        .order_by(InventoryCategory.area, InventoryCategory.position, InventoryCategory.name)
    ).all()
    items = db.scalars(
        select(InventoryItem)
        .where(InventoryItem.group_id == group.id)
        .order_by(InventoryItem.created_at, InventoryItem.number, InventoryItem.id)
    ).all()
    instruments = {i.id: i.name for i in db.scalars(select(Instrument))}
    records = db.scalars(
        select(InventoryMaintenance)
        .where(InventoryMaintenance.group_id == group.id)
        .order_by(
            InventoryMaintenance.reported_on,
            InventoryMaintenance.created_at,
            InventoryMaintenance.id,
        )
    ).all()
    counts = db.scalars(
        select(InventoryCount)
        .where(InventoryCount.group_id == group.id)
        .options(selectinload(InventoryCount.entries))
        .order_by(InventoryCount.started_at, InventoryCount.id)
    ).all()
    shares = db.scalars(
        select(InventoryShare)
        .where(InventoryShare.group_id == group.id)
        .order_by(InventoryShare.created_at, InventoryShare.id)
    ).all()
    recipients = {
        g.id: g.slug
        for g in db.scalars(
            select(Group).where(Group.id.in_([share.recipient_group_id for share in shares]))
        )
    }
    return {
        "categories": [
            {
                "id": str(category.id),
                "area": category.area,
                "name": category.name,
                "number_prefix": category.number_prefix,
                "position": category.position,
                "check_interval_months": category.check_interval_months,
                # Since #488; older exports have neither, the import lists their interval
                "check_kinds": list(category.check_kinds or []),
                "check_intervals": list(category.check_intervals or []),
                "size_options": list(category.size_options or []),
                # Since #485; older exports have neither, the import takes the defaults. Every
                # listed field is named, an empty list too, so the import does not put the
                # defaults of the area (#493) back into a list the group emptied
                "value_options": {
                    **{f.key: [] for f in listed_fields(category.area) if f.key != SIZE_KEY},
                    **(category.value_options or {}),
                },
                "free_fields": list(category.free_fields or []),
            }
            for category in categories
        ],
        "items": [
            {
                "id": str(item.id),
                "area": item.area,
                "parent": str(item.parent_id) if item.parent_id else None,
                "category": str(item.category_id) if item.category_id else None,
                "number": item.number,
                "name": item.name,
                "manufacturer": item.manufacturer,
                "model": item.model,
                "serial_number": item.serial_number,
                "quantity": item.quantity,
                "unit": item.unit,
                "condition": item.condition.value if item.condition else None,
                "location": item.location,
                "last_checked_on": jsonable(item.last_checked_on),
                "check_interval_months": item.check_interval_months,
                "check_kind": item.check_kind,
                "replacement_value": jsonable(item.replacement_value),
                "details": dict(item.details or {}),
                "instrument": instruments.get(item.instrument_id) if item.instrument_id else None,
                "note": item.note,
                "retired_on": jsonable(item.retired_on),
                "retired_reason": item.retired_reason,
                "created_at": item.created_at.isoformat(),
                "purchase": {
                    "purchase_date": jsonable(item.purchase_date),
                    "purchase_shop": item.purchase_shop,
                    "invoice_number": item.invoice_number,
                    "purchase_cost": jsonable(item.purchase_cost),
                },
            }
            for item in items
        ],
        "maintenance": [
            {
                "id": str(record.id),
                "item": str(record.item_id),
                "kind": record.kind.value,
                "status": record.status.value,
                "description": record.description,
                "reported_on": jsonable(record.reported_on),
                "done_on": jsonable(record.done_on),
                "result": record.result,
                "provider": record.provider,
                "invoice_number": record.invoice_number,
                "cost": jsonable(record.cost),
                "next_due_on": jsonable(record.next_due_on),
                "note": record.note,
                "check_kind": record.check_kind,
                "report": record.report_kind.value if record.report_kind else None,
                "report_text": record.report_text,
            }
            for record in records
        ],
        "counts": [
            {
                "area": count.area,
                "location": count.location,
                "note": count.note,
                "started_at": count.started_at.isoformat(),
                "finished_at": count.finished_at.isoformat() if count.finished_at else None,
                "entries": [
                    {
                        "item": str(entry.item_id) if entry.item_id else None,
                        "number": entry.number,
                        "name": entry.name,
                        "unit": entry.unit,
                        "single": entry.single,
                        "listed": entry.listed,
                        "expected_quantity": entry.expected_quantity,
                        "shelf_quantity": entry.shelf_quantity,
                        "counted_quantity": entry.counted_quantity,
                        "condition": entry.condition.value if entry.condition else None,
                        "note": entry.note,
                        "checked_at": entry.checked_at.isoformat() if entry.checked_at else None,
                    }
                    for entry in count.entries
                ],
            }
            for count in counts
        ],
        "shares": [
            {
                "id": str(share.id),
                "recipient": recipients.get(share.recipient_group_id),
                "category": str(share.category_id) if share.category_id else None,
                "level": share.level.value,
            }
            for share in shares
        ],
    }


def _text(value: Any, limit: int) -> str | None:
    """Turns a value of the archive into a bounded text.

    :param value: Value from ``export.json``.
    :param limit: Longest text kept.
    :return: The text without surrounding spaces, ``None`` for empty values.
    """
    if value is None:
        return None
    text = str(value).strip()[:limit]
    return text or None


def _day(value: Any) -> date | None:
    """Parses an ISO day of the archive.

    :param value: ``YYYY-MM-DD`` or empty.
    :return: The day, ``None`` when empty.
    :raises ValueError: for anything else.
    """
    return date.fromisoformat(str(value)) if value else None


def _moment(value: Any) -> datetime | None:
    """Parses an ISO timestamp of the archive.

    :param value: Timestamp with zone or empty.
    :return: The timestamp, ``None`` when empty.
    :raises ValueError: for anything else.
    """
    return datetime.fromisoformat(str(value)) if value else None


def _enum(kind: Callable[[str], Any], value: Any) -> Any:
    """Reads an optional enum value of the archive.

    :param kind: Enum class.
    :param value: Its value or empty.
    :return: The member, ``None`` when empty.
    :raises ValueError: for an unknown value.
    """
    return kind(str(value)) if value not in (None, "") else None


def _decimal(value: Any) -> Decimal | None:
    """Reads an optional amount of the archive.

    :param value: Amount as text or number, or empty.
    :return: The amount, ``None`` when empty.
    :raises ArithmeticError: for something that is no number.
    """
    return Decimal(str(value)) if value not in (None, "") else None


def _count(value: Any) -> int | None:
    """Reads an optional whole number of the archive that is not negative.

    :param value: Number or empty.
    :return: The number, ``None`` when empty.
    :raises ValueError: for a negative or broken number, or a number above ``MAX_QUANTITY``.
    """
    if value is None or value == "":
        return None
    number = int(value)
    if not 0 <= number <= MAX_QUANTITY:
        raise ValueError(number)
    return number


def import_group(
    db: Session, group: Group, data: dict[str, Any], objects: Objects, notes: list[str]
) -> dict[str, uuid.UUID]:
    """Creates the inventory of one imported group.

    Every entry is written in a savepoint of its own: one that fails a check leaves nothing
    behind and is named in the notes.

    :param db: Database session, the caller commits.
    :param group: The new group, already flushed.
    :param data: The inventory of the group as written by ``export_group``.
    :param objects: Collects the new ids of the items (kind ``inventar.item``).
    :param notes: Collects what could not be taken over.
    :return: New category ids by the id in the export, for ``import_shares``.
    """
    categories = _import_categories(db, group, _entries(data, "categories"), notes)
    items = _import_items(db, group, _entries(data, "items"), categories, notes)
    for old, item in items.items():
        objects[(ITEM_LOAN_KIND, old)] = item.id
    _link_sets(_entries(data, "items"), items, notes)
    _import_maintenance(db, group, _entries(data, "maintenance"), items, objects, notes)
    _import_counts(db, group, _entries(data, "counts"), items, notes)
    db.flush()
    return categories


def _entries(data: dict[str, Any], key: str) -> list[dict[str, Any]]:
    """Reads a list of entries of the archive, leaving out what is no object.

    :param data: The inventory of a group.
    :param key: Name of the list, e.g. ``items``.
    :return: The entries that are objects.
    """
    value = data.get(key) if isinstance(data, dict) else None
    return [entry for entry in value if isinstance(entry, dict)] if isinstance(value, list) else []


def _ref[T](found: dict[str, T], old: object) -> T | None:
    """Looks up what an id of the archive became, a missing id names nothing.

    :param found: New objects by the id in the export.
    :param old: The id as the archive names it, possibly ``None``.
    :return: The new object, ``None`` for a missing or unknown id.
    """
    return found.get(str(old)) if old is not None else None


# What a broken value of the archive raises while it is read or checked
BROKEN = (LookupError, ValueError, ArithmeticError, TypeError, AttributeError)
# Longest text of a member's report, like the work of a record (#425)
MAX_REPORT_TEXT = maintenance.MAX_LENGTHS["description"]
# Kinds of member reports a maintenance record may carry in the export (#425)
REPORT_VALUES = frozenset(kind.value for kind in ReportKind)
# Kind of maintenance records in ``objects``, so attachments find theirs again (#203)
MAINTENANCE_KIND = "inventar.maintenance"


def _reason(error: Exception) -> str:
    """Words why an entry of the archive was left out.

    :param error: The error of the check.
    :return: The German message of the service, or a general one.
    """
    if isinstance(error, InventoryError | PurchaseError):
        return str(error)
    if isinstance(error, LookupError):
        return _("unbekannter Bereich.")
    return _("ungültige Angaben.")


def _import_categories(
    db: Session, group: Group, data: list[dict[str, Any]], notes: list[str]
) -> dict[str, uuid.UUID]:
    """Creates the categories of a group with their order, interval and sizes.

    :param db: Database session.
    :param group: The new group.
    :param data: Categories as written by the export.
    :param notes: Collects what could not be taken over.
    :return: New ids by the id in the export.
    """
    found: dict[str, uuid.UUID] = {}
    for entry in data:
        name = str(entry.get("name") or "")
        try:
            with db.begin_nested():
                position = _count(entry.get("position")) or 0
                category = create_category(
                    db,
                    group,
                    current_key(str(entry.get("area") or "")),
                    name,
                    prefix=str(entry.get("number_prefix") or "") or None,
                    check_interval_months=_count(entry.get("check_interval_months")),
                )
                if has_sizes(category.area):
                    # Exports before #512 carry a "size_label"; it is ignored
                    options = entry.get("size_options") or []
                    if not isinstance(options, list):
                        raise TypeError(options)
                    category.size_options = check_options(category.area, [str(o) for o in options])
                try:
                    lists = check_value_options(category.area, entry.get("value_options") or {})
                    free = check_free_fields(category.area, entry.get("free_fields") or [])
                except BROKEN as error:
                    # Broken lists cost only the lists (closed, with the defaults of the area
                    # from create_category), the category and its items stay
                    notes.append(
                        _("Wertelisten der Kategorie „{name}“ verworfen: {reason}").format(
                            name=name[:100], reason=_reason(error)
                        )
                    )
                else:
                    # A list the export names replaces the default of the area, also an empty
                    # one; a field it does not name (an export from before the field, #493)
                    # keeps the default
                    named = entry.get("value_options") or {}
                    kept = {
                        key: values
                        for key, values in (category.value_options or {}).items()
                        if key not in named
                    }
                    category.value_options = {**kept, **lists}
                    category.free_fields = free
                try:
                    set_checks(
                        category,
                        entry.get("check_kinds") or [],
                        entry.get("check_intervals") or [],
                        category.check_interval_months,
                        learn_default=True,
                    )
                except BROKEN as error:
                    # Broken lists cost only the lists, as with the values; the default stays
                    notes.append(
                        _(
                            "Prüfarten und -intervalle der Kategorie „{name}“ verworfen: {reason}"
                        ).format(name=name[:100], reason=_reason(error))
                    )
                    set_checks(category, [], [], category.check_interval_months, learn_default=True)
                category.position = position
                db.flush()
        except BROKEN as error:
            notes.append(
                _("Kategorie „{name}“ übersprungen: {reason}").format(
                    name=name[:100], reason=_reason(error)
                )
            )
            continue
        if entry.get("id") is not None:
            found[str(entry["id"])] = category.id
    return found


def _import_items(
    db: Session,
    group: Group,
    data: list[dict[str, Any]],
    categories: dict[str, uuid.UUID],
    notes: list[str],
) -> dict[str, InventoryItem]:
    """Creates the items of a group, each checked like a form, keeping their numbers.

    :param db: Database session.
    :param group: The new group.
    :param data: Items as written by the export.
    :param categories: New category ids by the id in the export.
    :param notes: Collects what could not be taken over.
    :return: New items by the id in the export.
    """
    instruments = {i.name: i.id for i in db.scalars(select(Instrument))}
    found: dict[str, InventoryItem] = {}
    for entry in data:
        number = str(entry.get("number") or "")[:32]
        try:
            with db.begin_nested():
                item, unknown_instrument, added = _create_item(
                    db, group, entry, categories, instruments
                )
        except BROKEN as error:
            notes.append(
                _("Gegenstand {number} übersprungen: {reason}").format(
                    number=number or _("ohne Nummer"), reason=_reason(error)
                )
            )
            continue
        if unknown_instrument:
            notes.append(
                _("Instrument „{name}“ gibt es hier nicht ({number}).").format(
                    name=unknown_instrument[:100], number=number
                )
            )
        for item_field, value, category_name in added:
            notes.append(
                _(
                    "{label} „{value}“ zur Liste der Kategorie „{category}“ hinzugefügt ({number})."
                ).format(
                    label=item_field.label, value=value[:30], category=category_name, number=number
                )
            )
        if entry.get("id") is not None:
            found[str(entry["id"])] = item
    return found


def _create_item(
    db: Session,
    group: Group,
    entry: dict[str, Any],
    categories: dict[str, uuid.UUID],
    instruments: dict[str, uuid.UUID],
) -> tuple[InventoryItem, str | None, list[tuple[ItemField, str, str]]]:
    """Checks one item of the archive and creates it.

    Every value is read before ``create_item`` writes, the caller's savepoint takes back what
    a later check refuses. A size or colour the list of its category does not have is added to
    the list (#485), never refused.

    :param db: Database session.
    :param group: The new group.
    :param entry: The item as written by the export.
    :param categories: New category ids by the id in the export.
    :param instruments: Instruments of this installation by name.
    :return: The new item, the name of an instrument this installation does not know, and the
        values added to lists of the category (field, value, name of the category).
    :raises InventoryError: for a value the inventory cannot take.
    :raises PurchaseError: for wrong purchase data.
    :raises LookupError: for an unknown area.
    :raises ValueError: for broken values; ``TypeError``, ``AttributeError`` and
        ``ArithmeticError`` likewise.
    """
    area = item_type(current_key(str(entry.get("area") or "")))
    purchase = entry.get("purchase") or {}
    details = entry.get("details") or {}
    if not isinstance(purchase, dict) or not isinstance(details, dict):
        raise TypeError(entry.get("id"))
    # Exports from before #466 may carry fields the area no longer has
    details, note = fold_former_details(area, details, _text(entry.get("note"), MAX_NOTE_LENGTH))
    instrument = _text(entry.get("instrument"), 200) if area.key == "instrument" else None
    retired_on = _day(entry.get("retired_on"))
    created_at = _moment(entry.get("created_at"))
    quantity = _count(entry.get("quantity")) or 1
    number = str(entry.get("number") or "")[:32]
    category_id = _ref(categories, entry.get("category"))
    category = db.get(InventoryCategory, category_id) if category_id is not None else None
    added = [
        (item_field, value, category.name)
        # The unit is listed per category too (#527)
        for item_field, value in missing_values(
            category, area.key, with_unit(details, _text(entry.get("unit"), MAX_LENGTHS["unit"]))
        )
        if category is not None
    ]
    item = create_item(
        db,
        group,
        area.key,
        # Moving an account is no new acquisition (#207)
        counted=False,
        extend_lists=True,
        values=ItemValues(
            name=str(entry.get("name") or ""),
            # The number stays, so printed labels keep fitting; only a missing one is new
            number=number or None,
            category_id=category_id,
            manufacturer=_text(entry.get("manufacturer"), MAX_LENGTHS["manufacturer"]),
            model=_text(entry.get("model"), MAX_LENGTHS["model"]),
            serial_number=_text(entry.get("serial_number"), MAX_LENGTHS["serial_number"]),
            quantity=quantity,
            unit=_text(entry.get("unit"), MAX_LENGTHS["unit"]),
            condition=_enum(ItemCondition, entry.get("condition")),
            location=_text(entry.get("location"), MAX_LENGTHS["location"]),
            last_checked_on=_day(entry.get("last_checked_on")),
            check_interval_months=_count(entry.get("check_interval_months")),
            check_kind=_text(entry.get("check_kind"), MAX_KIND_LENGTH),
            replacement_value=_decimal(entry.get("replacement_value")),
            details=details,
            # Only instruments point to the list; an unknown name is left out with a note
            instrument_id=instruments.get(instrument) if instrument else None,
            note=_text(note, MAX_NOTE_LENGTH),
            purchase=parse_purchase(
                _text(purchase.get("purchase_date"), 20),
                _text(purchase.get("purchase_shop"), 1000),
                _text(purchase.get("invoice_number"), 1000),
                _text(purchase.get("purchase_cost"), 20),
            ),
        ),
    )
    item.retired_on = retired_on
    if retired_on is not None:
        item.retired_reason = _text(entry.get("retired_reason"), MAX_LENGTHS["retired_reason"])
    if created_at is not None:
        item.created_at = created_at
    db.flush()
    # A full list takes no more values; only what really landed in it is named
    added = [
        (f, v, name)
        for f, v, name in added
        if find_option(options_of(category, f.key), v) is not None
    ]
    return item, instrument if instrument and item.instrument_id is None else None, added


def _link_sets(
    data: list[dict[str, Any]], items: dict[str, InventoryItem], notes: list[str]
) -> None:
    """Puts parts back into their sets: one level, single items of the same group only.

    :param data: Items as written by the export.
    :param items: New items by the id in the export.
    :param notes: Collects what could not be taken over.
    """
    parents = {
        str(entry["id"]): str(entry["parent"])
        for entry in data
        if entry.get("id") is not None and entry.get("parent") is not None
    }
    for old, parent_old in parents.items():
        part, parent = items.get(old), items.get(parent_old)
        if part is None:
            continue
        # The rules of ``sets.add_part``: one level, single items, never an item in itself
        fits = (
            parent is not None
            and parent is not part
            and parent_old not in parents
            and old not in parents.values()
            and part.quantity == 1
            and parent.quantity == 1
        )
        if not fits:
            notes.append(
                _("{number} kommt ohne Satz, der Satz im Export passt nicht.").format(
                    number=part.number
                )
            )
            continue
        part.parent_id = parent.id


def _import_maintenance(
    db: Session,
    group: Group,
    data: list[dict[str, Any]],
    items: dict[str, InventoryItem],
    objects: Objects,
    notes: list[str],
) -> None:
    """Creates the maintenance records of the imported items, checked like the form.

    The items keep their last inspection from the export, so the records do not change it.

    :param db: Database session.
    :param group: The new group.
    :param data: Records as written by the export.
    :param items: New items by the id in the export.
    :param objects: Collects the new ids of the records (kind ``inventar.maintenance``).
    :param notes: Collects what could not be taken over.
    """
    skipped = 0
    # Records whose item was skipped or is not in the export, reported apart from broken ones
    orphaned = 0
    for entry in data:
        item = _ref(items, entry.get("item"))
        if item is None:
            orphaned += 1
            continue
        record = InventoryMaintenance(group_id=group.id, item_id=item.id)
        try:
            kind = MaintenanceKind(str(entry.get("kind")))
            check_kind = _text(entry.get("check_kind"), MAX_KIND_LENGTH)
            if kind == MaintenanceKind.INSPECTION:
                # Like the items, the import teaches the category a kind it does not list (#488).
                # A kind the list cannot take (no category, full list) stays as an old value:
                # imports never refuse a value, so the record keeps its kind and all its data
                check_kind, _learned = learn_checks(item.category, check_kind, None)
                record.check_kind = check_kind
            # The checks of the form, without ``create_record``: it would add history and move
            # the last inspection, which the item already brings from the export
            maintenance._apply(  # noqa: SLF001
                record,
                maintenance.MaintenanceValues(
                    kind=kind,
                    status=MaintenanceStatus(str(entry.get("status"))),
                    description=str(entry.get("description") or ""),
                    reported_on=_day(entry.get("reported_on")),
                    done_on=_day(entry.get("done_on")),
                    result=_text(entry.get("result"), MAX_NOTE_LENGTH),
                    provider=_text(entry.get("provider"), 200),
                    invoice_number=_text(entry.get("invoice_number"), 200),
                    cost=_decimal(entry.get("cost")),
                    next_due_on=_day(entry.get("next_due_on")),
                    note=_text(entry.get("note"), MAX_NOTE_LENGTH),
                    check_kind=check_kind,
                ),
                item.category,
            )
        except BROKEN:
            skipped += 1
            continue
        # A member's report keeps kind and text; the member is not part of the export (#425).
        # Without its own text the work stands in, both have the same length
        report = entry.get("report")
        if report in REPORT_VALUES:
            record.report_kind = ReportKind(report)
            record.report_text = (
                _text(entry.get("report_text"), MAX_REPORT_TEXT) or record.description
            )
        db.add(record)
        db.flush()
        if entry.get("id"):
            # Attachments name their record by this id (#203)
            objects[(MAINTENANCE_KIND, str(entry["id"]))] = record.id
    if skipped:
        notes.append(
            _("{count} Wartungseintrag/-einträge mit ungültigen Angaben übersprungen.").format(
                count=skipped
            )
        )
    if orphaned:
        notes.append(
            _(
                "{count} Wartungseintrag/-einträge ohne übernommenen Gegenstand übersprungen."
            ).format(count=orphaned)
        )


def _import_counts(
    db: Session,
    group: Group,
    data: list[dict[str, Any]],
    items: dict[str, InventoryItem],
    notes: list[str],
) -> None:
    """Creates the stocktakings of a group with their entries, as they were.

    :param db: Database session.
    :param group: The new group.
    :param data: Counts as written by the export.
    :param items: New items by the id in the export.
    :param notes: Collects what could not be taken over.
    """
    for entry in data:
        try:
            area = _text(entry.get("area"), 32)
            if area is not None:
                area = item_type(current_key(area)).key
            count = InventoryCount(
                group_id=group.id,
                area=area,
                location=_text(entry.get("location"), 200),
                note=_text(entry.get("note"), MAX_NOTE_LENGTH),
                started_at=_moment(entry.get("started_at")) or utc_now(),
                finished_at=_moment(entry.get("finished_at")),
            )
            seen: set[uuid.UUID] = set()
            for line in _entries(entry, "entries"):
                item = _ref(items, line.get("item"))
                if item is not None and item.id in seen:
                    continue
                if item is not None:
                    seen.add(item.id)
                expected = _count(line.get("expected_quantity")) or 0
                listed = line.get("listed")
                count.entries.append(
                    InventoryCountEntry(
                        item_id=item.id if item else None,
                        number=_text(line.get("number"), 32) or "-",
                        name=_text(line.get("name"), 200) or "-",
                        unit=_text(line.get("unit"), 20) or "Stück",
                        single=bool(line.get("single")),
                        # Older exports do not say it, what had a target was on the list (#1148)
                        listed=listed if isinstance(listed, bool) else expected > 0,
                        expected_quantity=expected,
                        shelf_quantity=_count(line.get("shelf_quantity")),
                        counted_quantity=_count(line.get("counted_quantity")),
                        condition=_enum(ItemCondition, line.get("condition")),
                        note=_text(line.get("note"), MAX_NOTE_LENGTH),
                        checked_at=_moment(line.get("checked_at")),
                    )
                )
        except BROKEN:
            notes.append(_("Eine Inventur mit ungültigen Angaben wurde übersprungen."))
            continue
        db.add(count)


def import_shares(
    db: Session, groups: list[ImportedGroup], objects: Objects, notes: list[str]
) -> None:
    """Gives the imported groups their grants to each other, once all of them exist.

    The export names the receiving group by its slug; a slug that several groups of the export
    share (or none has) names no group, and its grants are left out with a note.

    :param db: Database session.
    :param groups: Every imported group, its inventory data and its new category ids as state.
    :param objects: Collects the new ids of the grants (kind ``inventar.share``) for the history.
    :param notes: Collects what could not be taken over.
    """
    slugs = Counter(imported.slug for imported in groups)
    by_slug = {
        imported.slug: imported.group
        for imported in groups
        if imported.slug and slugs[imported.slug] == 1
    }
    for imported in groups:
        owner, categories = imported.group, imported.state or {}
        scopes: set[tuple[uuid.UUID, uuid.UUID | None]] = set()
        for entry in _entries(imported.data, "shares"):
            recipient = by_slug.get(str(entry.get("recipient") or ""))
            category = entry.get("category")
            category_id = categories.get(str(category)) if category else None
            level = _enum(ShareLevel, entry.get("level")) if _known_level(entry) else None
            if (
                recipient is None
                or recipient.id == owner.id
                or level is None
                or (category and category_id is None)
                or (recipient.id, category_id) in scopes
            ):
                notes.append(
                    _("Eine Freigabe des Inventars von „{name}“ wurde übersprungen.").format(
                        name=owner.name
                    )
                )
                continue
            scopes.add((recipient.id, category_id))
            share = InventoryShare(
                group_id=owner.id,
                recipient_group_id=recipient.id,
                category_id=category_id,
                level=level,
            )
            db.add(share)
            db.flush()
            objects[(SHARE_HISTORY_KIND, str(entry.get("id")))] = share.id


def _known_level(entry: dict[str, Any]) -> bool:
    """Tells whether a grant of the archive names a level this installation knows.

    :param entry: The grant as written by the export.
    :return: True for ``read``, ``issue`` and ``write``.
    """
    return entry.get("level") in {level.value for level in ShareLevel}


# Columns of ``metadata/inventar.csv``, the readable list of the inventory
CSV_COLUMNS = (
    "Gruppe",
    "Inventarnummer",
    "Bezeichnung",
    "Bereich",
    "Kategorie",
    "Hersteller",
    "Modell",
    "Seriennummer",
    "Menge",
    "Einheit",
    "Zustand",
    "Standort",
    "Ausgemustert am",
)


def csv_rows(group_name: str, data: dict[str, Any]) -> list[list[Any]]:
    """Lists the items of an exported group for ``metadata/inventar.csv``.

    :param group_name: Name of the group.
    :param data: The inventory of the group as written by ``export_group``.
    :return: One row per item, in the order of ``CSV_COLUMNS``.
    """
    categories = {category["id"]: category["name"] for category in data["categories"]}
    rows = []
    for item in data["items"]:
        area = TYPES_BY_KEY.get(item["area"])
        condition = item["condition"]
        rows.append(
            [
                group_name,
                item["number"],
                item["name"],
                german(area.label) if area else item["area"],
                categories.get(item["category"]),
                item["manufacturer"],
                item["model"],
                item["serial_number"],
                item["quantity"],
                item["unit"],
                german(CONDITION_LABELS.get(condition, condition)) if condition else None,
                item["location"],
                item["retired_on"],
            ]
        )
    return rows


def export_files(db: Session, group: Group, data: dict[str, Any], writer: ArchiveWriter) -> None:
    """Puts the photos and documents of the group's items into the archive (#203).

    Previews are not exported, the import draws them again. The files are named like in the
    readable tables (``archive_name``), so each one lies in the archive once; the import reads the
    path from the entry, archives with older names keep working.

    :param db: Database session.
    :param group: The primary group.
    :param data: The group's part from ``export_group``; gets the list ``attachments``.
    :param writer: Writes the files into the archive.
    """
    entries = []
    for attachment in db.scalars(
        select(InventoryAttachment)
        .where(InventoryAttachment.group_id == group.id)
        .order_by(InventoryAttachment.item_id, InventoryAttachment.position)
    ):
        path = writer.add(file_key(attachment), archive_name(attachment))
        if not path:
            continue
        entries.append(
            {
                "item": str(attachment.item_id),
                "kind": attachment.kind.value,
                "title": attachment.title,
                "filename": attachment.filename,
                "sha256": attachment.sha256,
                "position": attachment.position,
                "is_cover": attachment.is_cover,
                "purchase_receipt": attachment.purchase_receipt,
                "maintenance": str(attachment.maintenance_id)
                if attachment.maintenance_id
                else None,
                "path": path,
            }
        )
    data["attachments"] = entries


def import_files(
    db: Session,
    settings: Settings,
    imported: ImportedGroup,
    objects: Objects,
    reader: ArchiveReader,
    notes: list[str],
) -> None:
    """Stores the photos and documents of the imported items, checked like an upload (#203).

    Every attachment goes into a savepoint of its own; one that fails is left out and counted.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store.
    :param imported: The new group with its part of the archive.
    :param objects: New ids of items and maintenance records by the id in the export.
    :param reader: Reads the files from the archive.
    :param notes: Collects what could not be taken over.
    """
    skipped = 0
    for entry in _entries(imported.data, "attachments"):
        item_id = objects.get((ITEM_LOAN_KIND, str(entry.get("item"))))
        item = db.get(InventoryItem, item_id) if item_id else None
        if item is None or item.group_id != imported.group.id:
            skipped += 1
            continue
        content = reader.read(str(entry.get("path") or ""), _text(entry.get("sha256"), 64))
        if content is None:
            continue
        try:
            with db.begin_nested():
                attachment = add_attachment(
                    db,
                    settings,
                    item,
                    AttachmentKind(str(entry.get("kind"))),
                    content,
                    _text(entry.get("filename"), 255),
                    title=_text(entry.get("title"), TITLE_LENGTH),
                    purchase_receipt=entry.get("purchase_receipt") is True,
                    check_quota=False,
                )
                if entry.get("is_cover") is True and attachment.kind is AttachmentKind.PHOTO:
                    set_cover(db, attachment)
                position = _count(entry.get("position"))
                if position is not None:
                    attachment.position = position
                record = objects.get((MAINTENANCE_KIND, str(entry.get("maintenance"))))
                if record is not None:
                    set_maintenance(db, attachment, record)
        except (*BROKEN, AttachmentFileError, LookupError):
            skipped += 1
    if skipped:
        notes.append(
            _("{count} Foto(s) oder Dokument(e) von Gegenständen übersprungen.").format(
                count=skipped
            )
        )


def list_scope(kind: str, scope: str) -> str | None:
    """Maps the scope of a maker or model list of an export to today's area key (#490).

    :param kind: Kind of the list, ``manufacturer`` or ``model``.
    :param scope: ``<area>`` or ``<area>/<maker>``; the area may be a former key.
    :return: The scope with today's area key, ``None`` for an area the inventory does not have.
    """
    area, _, rest = scope.partition("/")
    area = current_key(area)
    if area not in TYPES_BY_KEY:
        return None
    return area + (f"/{rest}" if rest else "")


ACCOUNT_TRANSFER = AccountTransfer(
    export_group=export_group,
    import_group=import_group,
    import_account=import_shares,
    csv=CsvTable(name="inventar.csv", columns=CSV_COLUMNS, rows=csv_rows),
    export_files=export_files,
    import_files=import_files,
    list_scope=list_scope,
)
