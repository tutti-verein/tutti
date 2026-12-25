# SPDX-License-Identifier: AGPL-3.0-or-later
"""The inventory as tables of the readable export (#728, ``ModuleSpec.table_export``).

Tables ``categories``, ``items`` (all fields including the internal prices, the purchase data and
the extra fields of the area as JSON), ``item_attachments`` (photos and documents, with files),
``maintenance`` (services, repairs, inspections and the damage reports of members), ``shares``
(the grants of the group to other groups of the account), ``counts`` and ``count_entries``
(stocktakings). Loans, the history of the items, short links and the value lists belong to the
core and are in the part "allgemein".

The items are loaded with ``visible_items(shared=False)``, so retired items are in the export and
items other groups shared with this one are not: they belong to the export of their owner. The
purchase data and the documents are exported on purpose: the export is for those who run the
group.
Left out on purpose: ``InventorySyncEntry`` (technical rows of the offline sync, no data of the
club); of the items ``receipt_*`` (unused, receipts are attachments with ``purchase_receipt``) and
``change_seq`` (sync counter); of the attachments ``stored_name``, ``preview_stored_name`` and
``preview_size_bytes`` (names and size of the internal copies, the file itself is exported).
Everything is read in a fixed number of queries, relations are resolved from dicts.
"""

import json
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from tutti.groups.table_export import (
    ColumnKind,
    ExportColumn,
    ExportFile,
    ExportTable,
    ModuleTables,
    TableSchema,
)
from tutti.models import (
    Group,
    Instrument,
    InventoryAttachment,
    InventoryCategory,
    InventoryCount,
    InventoryItem,
    InventoryMaintenance,
    InventoryShare,
    Membership,
    User,
)
from tutti.modules.inventar.access import SHARE
from tutti.modules.inventar.attachment_storage import archive_name, file_key
from tutti.modules.inventar.german import german
from tutti.modules.inventar.maintenance import reporter_of, with_reporter
from tutti.modules.inventar.sharing import visible_items
from tutti.modules.inventar.types import TYPES_BY_KEY

_TEXT, _INT, _DEC, _BOOL, _DATE, _DATETIME, _ID = (
    ColumnKind.TEXT,
    ColumnKind.INT,
    ColumnKind.DECIMAL,
    ColumnKind.BOOL,
    ColumnKind.DATE,
    ColumnKind.DATETIME,
    ColumnKind.ID,
)

CATEGORIES_SCHEMA = TableSchema(
    "categories",
    "Kategorien",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("area", "Bereich (Schlüssel)", _TEXT),
        ExportColumn("area_name", "Bereich", _TEXT),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("number_prefix", "Präfix der Inventarnummern", _TEXT),
        ExportColumn("position", "Position", _INT),
        ExportColumn("check_interval_months", "Prüfintervall (Monate)", _INT),
        ExportColumn("check_kinds", "Prüfarten", _TEXT),
        ExportColumn("check_intervals", "Erlaubte Intervalle (Monate)", _TEXT),
        ExportColumn("size_options", "Größen", _TEXT),
        ExportColumn("free_fields", "Felder mit freien Werten", _TEXT),
        ExportColumn("value_options", "Werte der Listenfelder (JSON)", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
    ),
)

ITEMS_SCHEMA = TableSchema(
    "items",
    "Gegenstände",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("number", "Inventarnummer", _TEXT),
        ExportColumn("name", "Bezeichnung", _TEXT),
        ExportColumn("area", "Bereich (Schlüssel)", _TEXT),
        ExportColumn("area_name", "Bereich", _TEXT),
        ExportColumn("category_id", "ID der Kategorie", _ID),
        ExportColumn("category_name", "Kategorie", _TEXT),
        ExportColumn("parent_id", "ID des Hauptgegenstands", _ID),
        ExportColumn("parent_number", "Inventarnummer des Hauptgegenstands", _TEXT),
        ExportColumn("parent_name", "Hauptgegenstand", _TEXT),
        ExportColumn("manufacturer", "Hersteller", _TEXT),
        ExportColumn("model", "Modell", _TEXT),
        ExportColumn("serial_number", "Seriennummer", _TEXT),
        ExportColumn("quantity", "Anzahl", _INT),
        ExportColumn("unit", "Einheit", _TEXT),
        ExportColumn("condition", "Zustand", _TEXT),
        ExportColumn("location", "Standort", _TEXT),
        ExportColumn("last_checked_on", "Letzte Prüfung", _DATE),
        ExportColumn("check_interval_months", "Prüfintervall (Monate)", _INT),
        ExportColumn("check_kind", "Prüfart", _TEXT),
        ExportColumn("replacement_value", "Wiederbeschaffungswert", _DEC),
        ExportColumn("details", "Weitere Felder des Bereichs (JSON)", _TEXT),
        ExportColumn("instrument_id", "ID des Instruments", _ID),
        ExportColumn("instrument_name", "Instrument", _TEXT),
        ExportColumn("note", "Bemerkungen", _TEXT),
        ExportColumn("retired_on", "Ausgesondert am", _DATE),
        ExportColumn("retired_reason", "Grund der Aussonderung", _TEXT),
        ExportColumn("purchase_date", "Anschaffungsdatum", _DATE),
        ExportColumn("purchase_shop", "Händler", _TEXT),
        ExportColumn("invoice_number", "Rechnungsnummer", _TEXT),
        ExportColumn("purchase_cost", "Anschaffungswert", _DEC),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)

ATTACHMENTS_SCHEMA = TableSchema(
    "item_attachments",
    "Fotos und Dokumente",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("item_id", "ID des Gegenstands", _ID),
        ExportColumn("item_number", "Inventarnummer", _TEXT),
        ExportColumn("item_name", "Gegenstand", _TEXT),
        ExportColumn("maintenance_id", "ID der Wartung", _ID),
        ExportColumn("kind", "Art", _TEXT),
        ExportColumn("title", "Titel", _TEXT),
        ExportColumn("filename", "Dateiname", _TEXT),
        ExportColumn("content_type", "Dateityp", _TEXT),
        ExportColumn("size_bytes", "Größe in Byte", _INT),
        ExportColumn("sha256", "Prüfsumme (SHA-256)", _TEXT),
        ExportColumn("position", "Position", _INT),
        ExportColumn("is_cover", "Titelbild", _BOOL),
        ExportColumn("purchase_receipt", "Beleg des Kaufs", _BOOL),
        ExportColumn("created_by_id", "Benutzer-ID des Hochladenden", _ID),
        ExportColumn("created_by_name", "Hochgeladen von", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
        ExportColumn("file", "Datei im Archiv", _TEXT),
    ),
)

MAINTENANCE_SCHEMA = TableSchema(
    "maintenance",
    "Wartung",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("item_id", "ID des Gegenstands", _ID),
        ExportColumn("item_number", "Inventarnummer", _TEXT),
        ExportColumn("item_name", "Gegenstand", _TEXT),
        ExportColumn("kind", "Art", _TEXT),
        ExportColumn("status", "Stand", _TEXT),
        ExportColumn("description", "Schaden / Arbeit", _TEXT),
        ExportColumn("reported_on", "Gemeldet am", _DATE),
        ExportColumn("done_on", "Erledigt am", _DATE),
        ExportColumn("result", "Ergebnis", _TEXT),
        ExportColumn("provider", "Werkstatt oder Firma", _TEXT),
        ExportColumn("invoice_number", "Rechnungsnummer", _TEXT),
        ExportColumn("cost", "Kosten", _DEC),
        ExportColumn("next_due_on", "Nächste Fälligkeit", _DATE),
        ExportColumn("check_kind", "Prüfart", _TEXT),
        ExportColumn("note", "Bemerkungen", _TEXT),
        ExportColumn("report_kind", "Art der Meldung eines Mitglieds", _TEXT),
        ExportColumn("reported_by_id", "Benutzer-ID des Meldenden", _ID),
        ExportColumn("reported_by_name", "Gemeldet von", _TEXT),
        ExportColumn("report_text", "Text der Meldung", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)

SHARES_SCHEMA = TableSchema(
    "shares",
    "Freigaben",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("recipient_group_id", "ID der Gruppe", _ID),
        ExportColumn("recipient_group_name", "Gruppe", _TEXT),
        ExportColumn("category_id", "ID der Kategorie", _ID),
        ExportColumn("category_name", "Kategorie", _TEXT),
        ExportColumn("level", "Stufe", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
    # The page of the grants needs the right to share (inventar.freigeben)
    requires=SHARE,
)

COUNTS_SCHEMA = TableSchema(
    "counts",
    "Inventuren",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("area", "Bereich (Schlüssel)", _TEXT),
        ExportColumn("area_name", "Bereich", _TEXT),
        ExportColumn("location", "Standort", _TEXT),
        ExportColumn("note", "Bemerkungen", _TEXT),
        ExportColumn("started_at", "Begonnen am", _DATETIME),
        ExportColumn("started_by_id", "Benutzer-ID des Beginnenden", _ID),
        ExportColumn("started_by_name", "Begonnen von", _TEXT),
        ExportColumn("finished_at", "Abgeschlossen am", _DATETIME),
        ExportColumn("finished_by_id", "Benutzer-ID des Abschließenden", _ID),
        ExportColumn("finished_by_name", "Abgeschlossen von", _TEXT),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)

COUNT_ENTRIES_SCHEMA = TableSchema(
    "count_entries",
    "Inventurzeilen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("count_id", "ID der Inventur", _ID),
        ExportColumn("item_id", "ID des Gegenstands", _ID),
        ExportColumn("number", "Inventarnummer", _TEXT),
        ExportColumn("name", "Bezeichnung", _TEXT),
        ExportColumn("unit", "Einheit", _TEXT),
        ExportColumn("single", "Einzelner Gegenstand", _BOOL),
        ExportColumn("listed", "Von Anfang an auf der Liste", _BOOL),
        ExportColumn("expected_quantity", "Soll", _INT),
        ExportColumn("shelf_quantity", "Soll beim Zählen", _INT),
        ExportColumn("counted_quantity", "Gezählt", _INT),
        ExportColumn("condition", "Zustand", _TEXT),
        ExportColumn("note", "Bemerkungen", _TEXT),
        ExportColumn("checked_at", "Geprüft am", _DATETIME),
        ExportColumn("checked_by_id", "Benutzer-ID des Prüfenden", _ID),
        ExportColumn("checked_by_name", "Geprüft von", _TEXT),
    ),
)

INVENTAR_TABLE_SCHEMAS: tuple[TableSchema, ...] = (
    CATEGORIES_SCHEMA,
    ITEMS_SCHEMA,
    ATTACHMENTS_SCHEMA,
    MAINTENANCE_SCHEMA,
    SHARES_SCHEMA,
    COUNTS_SCHEMA,
    COUNT_ENTRIES_SCHEMA,
)


def _json(value: Any) -> str:
    """Writes structured data as one line of JSON for a cell.

    :param value: JSON-compatible data.
    :return: The JSON text, empty for an empty value.
    """
    return json.dumps(value, ensure_ascii=False, sort_keys=True) if value else ""


def _join(values: list[Any] | None) -> str:
    """Joins a list of values for a cell.

    :param values: Texts or numbers, or ``None``.
    :return: The values separated by ``; ``.
    """
    return "; ".join(str(value) for value in values or [])


def _enum(value: Any) -> str:
    """Returns the key of an enum value for a cell.

    :param value: An enum member or ``None``.
    :return: Its value, empty for ``None``.
    """
    return value.value if value is not None else ""


def _area_name(area: str | None) -> str:
    """Names an area in German, as the import of the list reads it.

    :param area: Key of the area.
    :return: The German label, the key itself for an unknown area, empty for none.
    """
    if not area:
        return ""
    item_type = TYPES_BY_KEY.get(area)
    return german(item_type.label) if item_type else area


def _user_names(db: Session, ids: set[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    """Reads the display names of some users in one query.

    :param db: Database session.
    :param ids: User ids, ``None`` is ignored.
    :return: Name by user id.
    """
    wanted = {i for i in ids if i}
    if not wanted:
        return {}
    return dict(db.execute(select(User.id, User.display_name).where(User.id.in_(wanted))).all())


def _category_rows(categories: list[InventoryCategory]) -> list[dict[str, Any]]:
    """Builds the rows of ``categories``.

    :param categories: Categories of the group.
    :return: One row per category.
    """
    return [
        {
            "id": c.id,
            "area": c.area,
            "area_name": _area_name(c.area),
            "name": c.name,
            "number_prefix": c.number_prefix,
            "position": c.position,
            "check_interval_months": c.check_interval_months,
            "check_kinds": _join(c.check_kinds),
            "check_intervals": _join(c.check_intervals),
            "size_options": _join(c.size_options),
            "free_fields": _join(c.free_fields),
            "value_options": _json(c.value_options),
            "created_at": c.created_at,
        }
        for c in categories
    ]


def _item_rows(
    items: list[InventoryItem],
    categories: dict[uuid.UUID, InventoryCategory],
    instruments: dict[uuid.UUID, str],
) -> list[dict[str, Any]]:
    """Builds the rows of ``items``.

    :param items: Own items of the group, retired ones included.
    :param categories: Categories of the group by id.
    :param instruments: Instrument names by id.
    :return: One row per item.
    """
    by_id = {item.id: item for item in items}
    rows = []
    for item in items:
        category = categories.get(item.category_id) if item.category_id else None
        parent = by_id.get(item.parent_id) if item.parent_id else None
        rows.append(
            {
                "id": item.id,
                "number": item.number,
                "name": item.name,
                "area": item.area,
                "area_name": _area_name(item.area),
                "category_id": item.category_id,
                "category_name": category.name if category else "",
                "parent_id": item.parent_id,
                "parent_number": parent.number if parent else "",
                "parent_name": parent.name if parent else "",
                "manufacturer": item.manufacturer,
                "model": item.model,
                "serial_number": item.serial_number,
                "quantity": item.quantity,
                "unit": item.unit,
                "condition": _enum(item.condition),
                "location": item.location,
                "last_checked_on": item.last_checked_on,
                "check_interval_months": item.check_interval_months,
                "check_kind": item.check_kind,
                "replacement_value": item.replacement_value,
                "details": _json(item.details),
                "instrument_id": item.instrument_id,
                "instrument_name": instruments.get(item.instrument_id, "")
                if item.instrument_id
                else "",
                "note": item.note,
                "retired_on": item.retired_on,
                "retired_reason": item.retired_reason,
                "purchase_date": item.purchase_date,
                "purchase_shop": item.purchase_shop,
                "invoice_number": item.invoice_number,
                "purchase_cost": item.purchase_cost,
                "created_at": item.created_at,
                "updated_at": item.updated_at,
            }
        )
    return rows


def _attachment_tables(
    db: Session, group: Group, items: dict[uuid.UUID, InventoryItem]
) -> tuple[ExportTable, list[ExportFile]]:
    """Builds the table of photos and documents and the list of their files.

    :param db: Database session.
    :param group: The group.
    :param items: Own items by id.
    :return: The table and the files; the cell ``file`` holds the relative path.
    """
    attachments = list(
        db.scalars(
            select(InventoryAttachment)
            .where(InventoryAttachment.group_id == group.id)
            .order_by(InventoryAttachment.created_at, InventoryAttachment.position)
        )
    )
    names = _user_names(db, {a.created_by_id for a in attachments})
    members = _members(db, group)
    unnamed = _unnamed_reports(db, group)
    files: list[ExportFile] = []
    rows = []
    for a in attachments:
        item = items.get(a.item_id)
        path = f"inventar/{archive_name(a)}"
        shown = a.created_by_id in members and a.maintenance_id not in unnamed
        creator = a.created_by_id if shown else None
        files.append(ExportFile(file_key(a), path, "item_attachments", "file"))
        rows.append(
            {
                "id": a.id,
                "item_id": a.item_id,
                "item_number": item.number if item else "",
                "item_name": item.name if item else "",
                "maintenance_id": a.maintenance_id,
                "kind": a.kind.value,
                "title": a.title,
                "filename": a.filename,
                "content_type": a.content_type,
                "size_bytes": a.size_bytes,
                "sha256": a.sha256,
                "position": a.position,
                "is_cover": a.is_cover,
                "purchase_receipt": a.purchase_receipt,
                "created_by_id": creator,
                "created_by_name": names.get(creator, "") if creator else "",
                "created_at": a.created_at,
                "updated_at": a.updated_at,
                "file": path,
            }
        )
    return ExportTable.from_schema(ATTACHMENTS_SCHEMA, rows), files


def _members(db: Session, group: Group) -> set[uuid.UUID]:
    """Reads who belongs to the group, the only ones its export names as uploaders (#1074).

    A member of a partner group uploads the photo of a damage report, or any file with a grant
    to edit. The report may be deleted and the photo untied from it later, so the uploader
    decides and not the report.

    :param db: Database session.
    :param group: The group that owns the items.
    :return: Ids of the users.
    """
    return set(db.scalars(select(Membership.user_id).where(Membership.group_id == group.id)))


def _unnamed_reports(db: Session, group: Group) -> set[uuid.UUID]:
    """Finds the reports whose reporter the table ``maintenance`` does not name.

    Somebody in both groups may report through the partner group. Their photo hangs on the
    report, so naming them there would tell what the report keeps back (#1074).

    :param db: Database session.
    :param group: The group that owns the items.
    :return: Ids of the records.
    """
    return set(
        db.scalars(
            select(InventoryMaintenance.id)
            .outerjoin(InventoryMaintenance.reported_by)
            .where(
                InventoryMaintenance.group_id == group.id,
                InventoryMaintenance.report_kind.is_not(None),
                Membership.group_id.is_distinct_from(group.id),
            )
        )
    )


def _maintenance_rows(
    db: Session, group: Group, items: dict[uuid.UUID, InventoryItem]
) -> list[dict[str, Any]]:
    """Builds the rows of ``maintenance``.

    :param db: Database session.
    :param group: The group.
    :param items: Own items by id.
    :return: One row per record, oldest first.
    """
    records = db.scalars(
        select(InventoryMaintenance)
        .where(InventoryMaintenance.group_id == group.id)
        .options(with_reporter())
        .order_by(InventoryMaintenance.reported_on, InventoryMaintenance.created_at)
    )
    rows = []
    for r in records:
        item = items.get(r.item_id)
        reporter = reporter_of(r)
        named = reporter is not None and reporter.name is not None
        rows.append(
            {
                "id": r.id,
                "item_id": r.item_id,
                "item_number": item.number if item else "",
                "item_name": item.name if item else "",
                "kind": r.kind.value,
                "status": r.status.value,
                "description": r.description,
                "reported_on": r.reported_on,
                "done_on": r.done_on,
                "result": r.result,
                "provider": r.provider,
                "invoice_number": r.invoice_number,
                "cost": r.cost,
                "next_due_on": r.next_due_on,
                "check_kind": r.check_kind,
                "note": r.note,
                "report_kind": _enum(r.report_kind),
                "reported_by_id": r.reported_by.user_id if named else None,
                "reported_by_name": (reporter.name or reporter.group_name or "")
                if reporter
                else "",
                "report_text": r.report_text,
                "created_at": r.created_at,
                "updated_at": r.updated_at,
            }
        )
    return rows


def _share_rows(
    db: Session, group: Group, categories: dict[uuid.UUID, InventoryCategory]
) -> list[dict[str, Any]]:
    """Builds the rows of ``shares``, the grants this group gave.

    :param db: Database session.
    :param group: The group.
    :param categories: Categories of the group by id.
    :return: One row per grant; grants received from other groups are not part of it.
    """
    shares = list(
        db.scalars(
            select(InventoryShare)
            .where(InventoryShare.group_id == group.id)
            .order_by(InventoryShare.created_at)
        )
    )
    recipients = (
        dict(
            db.execute(
                select(Group.id, Group.name).where(
                    Group.id.in_({s.recipient_group_id for s in shares})
                )
            ).all()
        )
        if shares
        else {}
    )
    return [
        {
            "id": s.id,
            "recipient_group_id": s.recipient_group_id,
            "recipient_group_name": recipients.get(s.recipient_group_id, ""),
            "category_id": s.category_id,
            "category_name": categories[s.category_id].name if s.category_id in categories else "",
            "level": s.level.value,
            "created_at": s.created_at,
            "updated_at": s.updated_at,
        }
        for s in shares
    ]


def _count_tables(db: Session, group: Group) -> tuple[ExportTable, ExportTable]:
    """Builds the tables of the stocktakings and their lines.

    :param db: Database session.
    :param group: The group.
    :return: The tables ``counts`` and ``count_entries``.
    """
    counts = list(
        db.scalars(
            select(InventoryCount)
            .where(InventoryCount.group_id == group.id)
            .options(selectinload(InventoryCount.entries))
            .order_by(InventoryCount.started_at)
        )
    )
    ids: set[uuid.UUID | None] = set()
    for count in counts:
        ids |= {count.started_by_id, count.finished_by_id}
        ids |= {entry.checked_by_id for entry in count.entries}
    names = _user_names(db, ids)

    def name(user_id: uuid.UUID | None) -> str:
        """Looks up the name of a user in the loaded names.

        :param user_id: The user, may be ``None``.
        :return: The name, empty when unknown.
        """
        return names.get(user_id, "") if user_id else ""

    count_rows = [
        {
            "id": c.id,
            "area": c.area,
            "area_name": _area_name(c.area),
            "location": c.location,
            "note": c.note,
            "started_at": c.started_at,
            "started_by_id": c.started_by_id,
            "started_by_name": name(c.started_by_id),
            "finished_at": c.finished_at,
            "finished_by_id": c.finished_by_id,
            "finished_by_name": name(c.finished_by_id),
            "updated_at": c.updated_at,
        }
        for c in counts
    ]
    entry_rows = [
        {
            "id": e.id,
            "count_id": e.count_id,
            "item_id": e.item_id,
            "number": e.number,
            "name": e.name,
            "unit": e.unit,
            "single": e.single,
            "listed": e.listed,
            "expected_quantity": e.expected_quantity,
            "shelf_quantity": e.shelf_quantity,
            "counted_quantity": e.counted_quantity,
            "condition": _enum(e.condition),
            "note": e.note,
            "checked_at": e.checked_at,
            "checked_by_id": e.checked_by_id,
            "checked_by_name": name(e.checked_by_id),
        }
        for c in counts
        for e in c.entries
    ]
    return (
        ExportTable.from_schema(COUNTS_SCHEMA, count_rows),
        ExportTable.from_schema(COUNT_ENTRIES_SCHEMA, entry_rows),
    )


def inventar_tables(db: Session, group: Group) -> ModuleTables:
    """Describes everything the inventory stores about a group as tables.

    :param db: Database session.
    :param group: The group to export.
    :return: The tables of ``INVENTAR_TABLE_SCHEMAS`` and the files of photos and documents.
    """
    items = [v.item for v in visible_items(db, group, include_retired=True, shared=False)]
    by_id = {item.id: item for item in items}
    categories = list(
        db.scalars(
            select(InventoryCategory)
            .where(InventoryCategory.group_id == group.id)
            .order_by(InventoryCategory.area, InventoryCategory.position, InventoryCategory.name)
        )
    )
    category_by_id = {c.id: c for c in categories}
    instrument_ids = {i.instrument_id for i in items if i.instrument_id}
    instruments = (
        dict(
            db.execute(
                select(Instrument.id, Instrument.name).where(Instrument.id.in_(instrument_ids))
            ).all()
        )
        if instrument_ids
        else {}
    )
    attachments, files = _attachment_tables(db, group, by_id)
    counts, entries = _count_tables(db, group)
    tables = [
        ExportTable.from_schema(CATEGORIES_SCHEMA, _category_rows(categories)),
        ExportTable.from_schema(ITEMS_SCHEMA, _item_rows(items, category_by_id, instruments)),
        attachments,
        ExportTable.from_schema(MAINTENANCE_SCHEMA, _maintenance_rows(db, group, by_id)),
        ExportTable.from_schema(SHARES_SCHEMA, _share_rows(db, group, category_by_id)),
        counts,
        entries,
    ]
    return ModuleTables(tables, files)
