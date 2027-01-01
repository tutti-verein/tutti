# SPDX-License-Identifier: AGPL-3.0-or-later
"""The part "Noten" of the table export: pieces, score sets, parts, setlists and folders (#728).

Tables ``pieces`` (only the works the group's score sets use), ``score_sets`` (with purchase data
and receipt), ``score_set_lineup`` (the expected parts), ``score_files`` (one row per PDF),
``score_set_comments``, ``setlist_types`` (the kinds of event of the group, #853), ``setlists``
(event programmes with their type and the repertoire folders, told apart by ``kind``) and
``setlist_entries`` (their lines in order), ``setlist_templates`` and ``setlist_template_entries``
(the saved templates for setlists and folders, #854), ``part_requests`` (printed parts musicians
need, #1467).

The PDFs and receipts are named with the same paths as the files the account export already
writes (``score_set_folder`` and friends in ``tutti.groups.account_export``), so the archive holds
every file once. The public share link of a setlist is a secret: only whether it is active and
until when is exported. Not exported: the download jobs of folders (short-lived copies of what the
tables already hold) and the deletion marks of the offline sync (bookkeeping).
Times are the local time of the instance, see ``tutti.groups.table_export``.
"""

import json
from collections import Counter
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
    Membership,
    PartRequest,
    Piece,
    ScoreFile,
    ScoreSet,
    ScoreSetComment,
    ScoreSetLineupEntry,
    Setlist,
    SetlistTemplate,
    SetlistType,
    User,
)
from tutti.storage import receipt_key, score_file_key

_TEXT, _INT, _DECIMAL, _BOOL, _DATE, _DATETIME, _ID = (
    ColumnKind.TEXT,
    ColumnKind.INT,
    ColumnKind.DECIMAL,
    ColumnKind.BOOL,
    ColumnKind.DATE,
    ColumnKind.DATETIME,
    ColumnKind.ID,
)

PIECES_SCHEMA = TableSchema(
    "pieces",
    "Werke",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("title", "Titel", _TEXT),
        ExportColumn("composer", "Komponist", _TEXT),
        ExportColumn("arranger", "Arrangeur", _TEXT),
        ExportColumn("publisher", "Verlag", _TEXT),
        ExportColumn("genre", "Genre", _TEXT),
        ExportColumn("gema_work_number", "GEMA-Werknummer", _TEXT),
        ExportColumn("duration_seconds", "Dauer in Sekunden", _INT),
        ExportColumn("difficulty", "Schwierigkeit", _TEXT),
        ExportColumn("tags", "Schlagworte", _TEXT),
        ExportColumn("tempo_bpm", "Tempo (BPM)", _INT),
        ExportColumn("time_signature", "Taktart", _TEXT),
        ExportColumn("musical_key", "Tonart (Kürzel)", _TEXT),
        ExportColumn("musical_key_name", "Tonart", _TEXT),
        ExportColumn("is_reference", "Aus dem Referenzkatalog", _BOOL),
    ),
)

SCORE_SETS_SCHEMA = TableSchema(
    "score_sets",
    "Notensätze",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("piece_id", "Werk-ID", _ID),
        ExportColumn("piece_title", "Werk", _TEXT),
        ExportColumn("archive_number", "Archivnummer", _TEXT),
        ExportColumn("storage_location", "Lagerort", _TEXT),
        ExportColumn("status", "Status", _TEXT),
        ExportColumn("file_count", "Anzahl Dateien", _INT),
        ExportColumn("purchase_date", "Kaufdatum", _DATE),
        ExportColumn("purchase_shop", "Shop", _TEXT),
        ExportColumn("invoice_number", "Rechnungsnummer", _TEXT),
        ExportColumn("purchase_cost", "Kosten", _DECIMAL),
        ExportColumn("receipt_filename", "Dateiname des Belegs", _TEXT),
        ExportColumn("receipt_content_type", "Dateityp des Belegs", _TEXT),
        ExportColumn("receipt_size_bytes", "Größe des Belegs in Byte", _INT),
        ExportColumn("receipt_file", "Beleg (Datei im Archiv)", _TEXT),
        ExportColumn("publisher_url", "Seite des Verlags", _TEXT),
        ExportColumn("recording_url", "Aufnahme", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
    ),
)

SCORE_SET_LINEUP_SCHEMA = TableSchema(
    "score_set_lineup",
    "Besetzung",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("score_set_id", "Notensatz-ID", _ID),
        ExportColumn("score_set_title", "Notensatz", _TEXT),
        ExportColumn("instrument_id", "Instrument-ID", _ID),
        ExportColumn("instrument_name", "Instrument", _TEXT),
        ExportColumn("tuning", "Stimmung", _TEXT),
        ExportColumn("parts", "Stimmen", _TEXT),
    ),
)

SCORE_FILES_SCHEMA = TableSchema(
    "score_files",
    "Stimmen und Dateien",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("score_set_id", "Notensatz-ID", _ID),
        ExportColumn("score_set_title", "Notensatz", _TEXT),
        ExportColumn("role", "Art der Datei", _TEXT),
        ExportColumn("instrument_id", "Instrument-ID", _ID),
        ExportColumn("instrument_name", "Instrument", _TEXT),
        ExportColumn("tuning", "Stimmung", _TEXT),
        ExportColumn("part", "Stimme", _TEXT),
        ExportColumn("label", "Bezeichnung", _TEXT),
        ExportColumn("page_count", "Seiten", _INT),
        ExportColumn("size_bytes", "Größe in Byte", _INT),
        ExportColumn("sha256", "Prüfsumme (SHA-256)", _TEXT),
        ExportColumn("uploaded_by_id", "Hochgeladen von (ID)", _ID),
        ExportColumn("uploaded_by_name", "Hochgeladen von", _TEXT),
        ExportColumn("created_at", "Hochgeladen am", _DATETIME),
        ExportColumn("file", "Datei im Archiv", _TEXT),
    ),
)

SCORE_SET_COMMENTS_SCHEMA = TableSchema(
    "score_set_comments",
    "Anmerkungen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("score_set_id", "Notensatz-ID", _ID),
        ExportColumn("score_set_title", "Notensatz", _TEXT),
        ExportColumn("author_id", "Autor-ID", _ID),
        ExportColumn("author_name", "Autor", _TEXT),
        ExportColumn("body", "Text", _TEXT),
        ExportColumn("created_at", "Geschrieben am", _DATETIME),
    ),
)

SETLIST_TYPES_SCHEMA = TableSchema(
    "setlist_types",
    "Typen der Setlists",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("position", "Stelle", _INT),
        ExportColumn("setlist_count", "Anzahl Setlists", _INT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
    ),
)

SETLISTS_SCHEMA = TableSchema(
    "setlists",
    "Setlists und Mappen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("kind", "Art", _TEXT),
        ExportColumn("type_id", "Typ-ID", _ID),
        ExportColumn("type_name", "Typ", _TEXT),
        ExportColumn("event_date", "Datum", _DATE),
        ExportColumn("location", "Ort", _TEXT),
        ExportColumn("status", "Status", _TEXT),
        ExportColumn("sort_mode", "Sortierung", _TEXT),
        ExportColumn("entry_count", "Anzahl Einträge", _INT),
        ExportColumn("played_at", "Gespielt am", _DATETIME),
        ExportColumn("played_snapshot", "Stand beim Spielen (JSON)", _TEXT),
        ExportColumn("share_active", "Freigabelink eingerichtet", _BOOL),
        ExportColumn("share_expires_at", "Freigabelink gültig bis", _DATETIME),
        ExportColumn("share_show_recordings", "Freigabelink zeigt Aufnahmen", _BOOL),
        ExportColumn("recordings", "Aufnahmen (JSON)", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
    ),
)

SETLIST_ENTRIES_SCHEMA = TableSchema(
    "setlist_entries",
    "Einträge der Setlists",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("setlist_id", "Setlist-ID", _ID),
        ExportColumn("setlist_name", "Setlist", _TEXT),
        ExportColumn("position", "Stelle", _INT),
        ExportColumn("kind", "Art", _TEXT),
        ExportColumn("score_set_id", "Notensatz-ID", _ID),
        ExportColumn("score_set_title", "Notensatz", _TEXT),
        ExportColumn("text", "Überschrift", _TEXT),
        ExportColumn("added_at", "Hinzugefügt am", _DATETIME),
    ),
)

SETLIST_TEMPLATES_SCHEMA = TableSchema(
    "setlist_templates",
    "Vorlagen für Setlists und Mappen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("kind", "Art", _TEXT),
        ExportColumn("entry_count", "Anzahl Einträge", _INT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
    ),
)

SETLIST_TEMPLATE_ENTRIES_SCHEMA = TableSchema(
    "setlist_template_entries",
    "Einträge der Vorlagen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("template_id", "Vorlage-ID", _ID),
        ExportColumn("template_name", "Vorlage", _TEXT),
        ExportColumn("position", "Stelle", _INT),
        ExportColumn("kind", "Art", _TEXT),
        ExportColumn("score_set_id", "Notensatz-ID", _ID),
        ExportColumn("score_set_title", "Notensatz", _TEXT),
        ExportColumn("text", "Überschrift", _TEXT),
    ),
)

PART_REQUESTS_SCHEMA = TableSchema(
    "part_requests",
    "Fehlende Noten",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("membership_id", "Mitgliedschafts-ID", _ID),
        ExportColumn("person_name", "Person", _TEXT),
        ExportColumn("score_set_id", "Notensatz-ID", _ID),
        ExportColumn("title", "Stück", _TEXT),
        ExportColumn("instrument_id", "Instrument-ID", _ID),
        ExportColumn("instrument_name", "Instrument", _TEXT),
        ExportColumn("tuning", "Stimmung", _TEXT),
        ExportColumn("part", "Stimme", _TEXT),
        ExportColumn("reason", "Grund", _TEXT),
        ExportColumn("note", "Bemerkung", _TEXT),
        ExportColumn("status", "Status", _TEXT),
        ExportColumn("answer", "Nachricht", _TEXT),
        ExportColumn("created_by_id", "Eingetragen von (ID)", _ID),
        ExportColumn("created_by_name", "Eingetragen von", _TEXT),
        ExportColumn("created_at", "Angefragt am", _DATETIME),
        ExportColumn("status_at", "Status seit", _DATETIME),
    ),
)

NOTEN_TABLE_SCHEMAS = (
    PIECES_SCHEMA,
    SCORE_SETS_SCHEMA,
    SCORE_SET_LINEUP_SCHEMA,
    SCORE_FILES_SCHEMA,
    SCORE_SET_COMMENTS_SCHEMA,
    SETLIST_TYPES_SCHEMA,
    SETLISTS_SCHEMA,
    SETLIST_ENTRIES_SCHEMA,
    SETLIST_TEMPLATES_SCHEMA,
    SETLIST_TEMPLATE_ENTRIES_SCHEMA,
    PART_REQUESTS_SCHEMA,
)


def _json(value: Any) -> str:
    """Writes structured data as one line of JSON for a cell.

    :param value: JSON-compatible data or ``None``.
    :return: The JSON text, empty for ``None`` or an empty value.
    """
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str) if value else ""


def _user_names(db: Session, ids: set[Any]) -> dict[Any, str]:
    """Reads the display names of users.

    :param db: Database session.
    :param ids: User ids, ``None`` is ignored.
    :return: Display name by user id.
    """
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return dict(db.execute(select(User.id, User.display_name).where(User.id.in_(ids))).all())


def _score_sets(db: Session, group: Group) -> list[ScoreSet]:
    """Loads the score sets of the group with everything the tables need, in one go.

    The order is the one of the account export (creation), because the folder names of the files
    use the position as a fallback.

    :param db: Database session.
    :param group: The group.
    :return: The score sets.
    """
    # Lazy: the account export imports the module registry, which imports this module
    from tutti.groups.account_export import SCORE_SET_ORDER

    return list(
        db.scalars(
            select(ScoreSet)
            .where(ScoreSet.group_id == group.id)
            .options(
                selectinload(ScoreSet.piece),
                selectinload(ScoreSet.files).selectinload(ScoreFile.instrument),
                selectinload(ScoreSet.lineup).selectinload(ScoreSetLineupEntry.instrument),
                selectinload(ScoreSet.comments).selectinload(ScoreSetComment.author),
            )
            .order_by(*SCORE_SET_ORDER)
        )
    )


def _piece_rows(sets: list[ScoreSet]) -> list[dict[str, Any]]:
    """Builds the rows of the works the score sets use, each once.

    Works of other groups of the account are not listed, only what this group refers to.

    :param sets: Score sets of the group with their pieces loaded.
    :return: One row per piece, by title.
    """
    pieces: dict[Any, Piece] = {s.piece_id: s.piece for s in sets}
    return [
        {
            "id": p.id,
            "title": p.title,
            "composer": p.composer,
            "arranger": p.arranger,
            "publisher": p.publisher,
            "genre": p.genre,
            "gema_work_number": p.gema_work_number,
            "duration_seconds": p.duration_seconds,
            "difficulty": p.difficulty,
            "tags": "; ".join(p.tags or []),
            "tempo_bpm": p.tempo_bpm,
            "time_signature": p.time_signature,
            "musical_key": p.musical_key,
            "musical_key_name": p.musical_key_name,
            "is_reference": p.account_id is None,
        }
        for p in sorted(pieces.values(), key=lambda p: (p.title.lower(), str(p.id)))
    ]


def _score_tables(
    db: Session, group: Group, sets: list[ScoreSet], files: list[ExportFile]
) -> list[ExportTable]:
    """Builds the tables of score sets, their lineup, files and comments, and lists the files.

    :param db: Database session.
    :param group: The group.
    :param sets: Score sets of the group, loaded with ``_score_sets``.
    :param files: Receives the PDFs and receipts to copy into the archive.
    :return: The tables ``pieces`` to ``score_set_comments``.
    """
    # Lazy: the account export imports the module registry, which imports this module
    from tutti.groups.account_export import receipt_file_name, score_file_name, score_set_folders

    names = _user_names(db, {f.uploaded_by_id for s in sets for f in s.files})
    set_rows, lineup_rows, file_rows, comment_rows = [], [], [], []
    folders = score_set_folders(sets)
    for score_set in sets:
        folder = folders[score_set.id]
        title = score_set.piece.title
        receipt_path = ""
        if score_set.receipt_stored_name:
            receipt_path = f"{folder}/{receipt_file_name(score_set)}"
            files.append(
                ExportFile(
                    receipt_key(group.id, score_set.id, score_set.receipt_stored_name),
                    receipt_path,
                    "score_sets",
                    "receipt_file",
                )
            )
        set_rows.append(
            {
                "id": score_set.id,
                "piece_id": score_set.piece_id,
                "piece_title": title,
                "archive_number": score_set.archive_number,
                "storage_location": score_set.storage_location,
                "status": score_set.status.value,
                "file_count": len(score_set.files),
                "purchase_date": score_set.purchase_date,
                "purchase_shop": score_set.purchase_shop,
                "invoice_number": score_set.invoice_number,
                "purchase_cost": score_set.purchase_cost,
                "receipt_filename": score_set.receipt_filename,
                "receipt_content_type": score_set.receipt_content_type,
                "receipt_size_bytes": score_set.receipt_size_bytes,
                "receipt_file": receipt_path,
                "publisher_url": score_set.publisher_url,
                "recording_url": score_set.recording_url,
                "created_at": score_set.created_at,
            }
        )
        for entry in sorted(
            score_set.lineup, key=lambda e: (e.instrument.sort_order, e.tuning or "")
        ):
            lineup_rows.append(
                {
                    "id": entry.id,
                    "score_set_id": score_set.id,
                    "score_set_title": title,
                    "instrument_id": entry.instrument_id,
                    "instrument_name": entry.instrument.name,
                    "tuning": entry.tuning,
                    "parts": "; ".join(entry.parts or []),
                }
            )
        for file in sorted(score_set.files, key=lambda f: f.sort_key):
            path = f"{folder}/{score_file_name(file)}"
            files.append(
                ExportFile(
                    score_file_key(group.id, score_set.id, file.stored_name),
                    path,
                    "score_files",
                    "file",
                )
            )
            file_rows.append(
                {
                    "id": file.id,
                    "score_set_id": score_set.id,
                    "score_set_title": title,
                    "role": file.role.value,
                    "instrument_id": file.instrument_id,
                    "instrument_name": file.instrument.name if file.instrument else "",
                    "tuning": file.tuning,
                    "part": file.part,
                    "label": file.label,
                    "page_count": file.page_count,
                    "size_bytes": file.size_bytes,
                    "sha256": file.sha256,
                    "uploaded_by_id": file.uploaded_by_id,
                    "uploaded_by_name": names.get(file.uploaded_by_id, ""),
                    "created_at": file.created_at,
                    "file": path,
                }
            )
        for comment in score_set.comments:
            comment_rows.append(
                {
                    "id": comment.id,
                    "score_set_id": score_set.id,
                    "score_set_title": title,
                    "author_id": comment.author_id,
                    "author_name": comment.author.display_name if comment.author else "",
                    "body": comment.body,
                    "created_at": comment.created_at,
                }
            )
    return [
        ExportTable.from_schema(PIECES_SCHEMA, _piece_rows(sets)),
        ExportTable.from_schema(SCORE_SETS_SCHEMA, set_rows),
        ExportTable.from_schema(SCORE_SET_LINEUP_SCHEMA, lineup_rows),
        ExportTable.from_schema(SCORE_FILES_SCHEMA, file_rows),
        ExportTable.from_schema(SCORE_SET_COMMENTS_SCHEMA, comment_rows),
    ]


def _setlist_tables(db: Session, group: Group, sets: list[ScoreSet]) -> list[ExportTable]:
    """Builds the tables of setlists (and repertoire folders) with their entries.

    :param db: Database session.
    :param group: The group.
    :param sets: Score sets of the group, to name the entries' sets without further queries.
    :return: The tables ``setlist_types``, ``setlists``, ``setlist_entries``, ``setlist_templates``
        and ``setlist_template_entries``.
    """
    titles = {s.id: s.piece.title for s in sets}
    setlists = db.scalars(
        select(Setlist)
        .where(Setlist.group_id == group.id)
        .options(selectinload(Setlist.entries))
        .order_by(Setlist.created_at, Setlist.id)
    ).all()
    list_rows = [
        {
            "id": s.id,
            "name": s.name,
            "kind": s.kind.value,
            "type_id": s.type_id,
            "type_name": s.type.name if s.type is not None else None,
            "event_date": s.event_date,
            "location": s.location,
            "status": s.status.value,
            "sort_mode": s.sort_mode.value,
            "entry_count": len(s.entries),
            "played_at": s.played_at,
            "played_snapshot": _json(s.played_snapshot),
            "share_active": bool(s.share_token),
            "share_expires_at": s.share_expires_at,
            "share_show_recordings": s.share_show_recordings,
            "recordings": _json(s.recordings),
            "created_at": s.created_at,
        }
        for s in setlists
    ]
    entry_rows = [
        {
            "id": e.id,
            "setlist_id": s.id,
            "setlist_name": s.name,
            "position": e.position,
            "kind": e.kind.value,
            "score_set_id": e.score_set_id,
            "score_set_title": titles.get(e.score_set_id, ""),
            "text": e.text,
            "added_at": e.added_at,
        }
        for s in setlists
        for e in sorted(s.entries, key=lambda e: e.position)
    ]
    uses = Counter(s.type_id for s in setlists)
    type_rows = [
        {
            "id": t.id,
            "name": t.name,
            "position": t.position,
            "setlist_count": uses[t.id],
            "created_at": t.created_at,
        }
        for t in db.scalars(
            select(SetlistType)
            .where(SetlistType.group_id == group.id)
            .order_by(SetlistType.position, SetlistType.name)
        )
    ]
    templates = db.scalars(
        select(SetlistTemplate)
        .where(SetlistTemplate.group_id == group.id)
        .options(selectinload(SetlistTemplate.entries))
        .order_by(SetlistTemplate.created_at, SetlistTemplate.id)
    ).all()
    template_rows = [
        {
            "id": t.id,
            "name": t.name,
            "kind": t.kind.value,
            "entry_count": len(t.entries),
            "created_at": t.created_at,
        }
        for t in templates
    ]
    template_entry_rows = [
        {
            "id": e.id,
            "template_id": t.id,
            "template_name": t.name,
            "position": e.position,
            "kind": e.kind.value,
            "score_set_id": e.score_set_id,
            "score_set_title": e.title or "",
            "text": e.text,
        }
        for t in templates
        for e in sorted(t.entries, key=lambda e: e.position)
    ]
    return [
        ExportTable.from_schema(SETLIST_TYPES_SCHEMA, type_rows),
        ExportTable.from_schema(SETLISTS_SCHEMA, list_rows),
        ExportTable.from_schema(SETLIST_ENTRIES_SCHEMA, entry_rows),
        ExportTable.from_schema(SETLIST_TEMPLATES_SCHEMA, template_rows),
        ExportTable.from_schema(SETLIST_TEMPLATE_ENTRIES_SCHEMA, template_entry_rows),
    ]


def _part_request_table(db: Session, group: Group) -> ExportTable:
    """Builds the table of the requests for printed parts.

    :param db: Database session.
    :param group: The group.
    :return: The table ``part_requests``.
    """
    requests = db.scalars(
        select(PartRequest)
        .where(PartRequest.group_id == group.id)
        .options(
            selectinload(PartRequest.membership).selectinload(Membership.user),
            selectinload(PartRequest.score_set).selectinload(ScoreSet.piece),
            selectinload(PartRequest.instrument),
            selectinload(PartRequest.created_by),
        )
        .order_by(PartRequest.created_at, PartRequest.id)
    ).all()
    rows = [
        {
            "id": r.id,
            "membership_id": r.membership_id,
            "person_name": r.name,
            "score_set_id": r.score_set_id,
            "title": r.piece_title,
            "instrument_id": r.instrument_id,
            "instrument_name": r.instrument.name if r.instrument else "",
            "tuning": r.tuning,
            "part": r.part,
            "reason": r.reason.value,
            "note": r.note,
            "status": r.status.value,
            "answer": r.answer,
            "created_by_id": r.created_by_id,
            "created_by_name": r.created_by.display_name if r.created_by else "",
            "created_at": r.created_at,
            "status_at": r.status_at,
        }
        for r in requests
    ]
    return ExportTable.from_schema(PART_REQUESTS_SCHEMA, rows)


def noten_tables(db: Session, group: Group) -> ModuleTables:
    """Describes everything the score archive stores about a group as tables.

    :param db: Database session.
    :param group: The group to export; nothing of other groups is read.
    :return: Tables of ``NOTEN_TABLE_SCHEMAS`` and the PDFs and receipts they refer to.
    """
    files: list[ExportFile] = []
    sets = _score_sets(db, group)
    tables = _score_tables(db, group, sets, files)
    tables += _setlist_tables(db, group, sets)
    tables.append(_part_request_table(db, group))
    return ModuleTables(tables, files)
