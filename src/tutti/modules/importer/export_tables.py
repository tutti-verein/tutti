# SPDX-License-Identifier: AGPL-3.0-or-later
"""The part "Import" of the table export: uploaded PDFs, their pages and recognised parts (#728).

Tables ``import_jobs`` (one row per upload, with the suggestion and the state), ``import_pages``
(the header text found on each page) and ``import_parts`` (the parts the assignment found). The
uploaded PDFs of jobs that are still waiting are files of the archive. Times are the local time
of the instance, see ``tutti.groups.table_export``.
"""

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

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
    ImportJob,
    ImportPage,
    ImportPart,
    Instrument,
    Piece,
    ScoreSet,
    Setlist,
    User,
)

_TEXT, _INT, _BOOL, _DATETIME, _ID = (
    ColumnKind.TEXT,
    ColumnKind.INT,
    ColumnKind.BOOL,
    ColumnKind.DATETIME,
    ColumnKind.ID,
)
_DECIMAL = ColumnKind.DECIMAL

IMPORT_JOBS_SCHEMA = TableSchema(
    "import_jobs",
    "Importaufträge",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("filename", "Dateiname", _TEXT),
        ExportColumn("sha256", "Prüfsumme (SHA-256)", _TEXT),
        ExportColumn("size_bytes", "Größe in Byte", _INT),
        ExportColumn("page_count", "Seiten", _INT),
        ExportColumn("status", "Status", _TEXT),
        ExportColumn("progress", "Fortschritt in Prozent", _INT),
        ExportColumn("message", "Meldung", _TEXT),
        ExportColumn("attempts", "Versuche", _INT),
        ExportColumn("created_by_id", "Hochgeladen von (ID)", _ID),
        ExportColumn("created_by_name", "Hochgeladen von", _TEXT),
        ExportColumn("created_at", "Hochgeladen am", _DATETIME),
        ExportColumn("started_at", "Gestartet am", _DATETIME),
        ExportColumn("finished_at", "Fertig am", _DATETIME),
        ExportColumn("suggested_title", "Vorgeschlagener Titel", _TEXT),
        ExportColumn("suggested_composer", "Vorgeschlagener Komponist", _TEXT),
        ExportColumn("suggested_arranger", "Vorgeschlagener Arrangeur", _TEXT),
        ExportColumn("suggestion_confidence", "Sicherheit des Vorschlags", _DECIMAL),
        ExportColumn("suggested_piece_id", "Vorgeschlagenes Werk (ID)", _ID),
        ExportColumn("suggested_piece_title", "Vorgeschlagenes Werk", _TEXT),
        ExportColumn("target_score_set_id", "Ziel-Notensatz (ID)", _ID),
        ExportColumn("target_score_set_title", "Ziel-Notensatz", _TEXT),
        ExportColumn("source_metadata", "Angaben aus forScore (JSON)", _TEXT),
        ExportColumn("setlist_id", "Setlist-ID", _ID),
        ExportColumn("setlist_name", "Setlist", _TEXT),
        ExportColumn("setlist_placeholder", "Platzhalter in der Setlist", _TEXT),
        ExportColumn("file", "Datei im Archiv", _TEXT),
    ),
)

IMPORT_PAGES_SCHEMA = TableSchema(
    "import_pages",
    "Seiten der Importe",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("job_id", "Importauftrag-ID", _ID),
        ExportColumn("job_filename", "Importauftrag", _TEXT),
        ExportColumn("page_number", "Seite", _INT),
        ExportColumn("header_text", "Erkannter Kopftext", _TEXT),
        ExportColumn("source", "Herkunft des Textes", _TEXT),
        ExportColumn("rotation", "Drehung in Grad", _INT),
    ),
)

IMPORT_PARTS_SCHEMA = TableSchema(
    "import_parts",
    "Erkannte Stimmen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("job_id", "Importauftrag-ID", _ID),
        ExportColumn("job_filename", "Importauftrag", _TEXT),
        ExportColumn("position", "Stelle", _INT),
        ExportColumn("instrument_id", "Instrument-ID", _ID),
        ExportColumn("instrument_name", "Instrument", _TEXT),
        ExportColumn("tuning", "Stimmung", _TEXT),
        ExportColumn("part", "Stimme", _TEXT),
        ExportColumn("pages", "Seiten", _TEXT),
        ExportColumn("confidence", "Sicherheit", _DECIMAL),
        ExportColumn("uncertain", "Unsicher", _BOOL),
        ExportColumn("vision_suggested", "Von der Bilderkennung vorgeschlagen", _BOOL),
    ),
)

IMPORT_TABLE_SCHEMAS = (IMPORT_JOBS_SCHEMA, IMPORT_PAGES_SCHEMA, IMPORT_PARTS_SCHEMA)


def _titles(db: Session, model: Any, column: Any, ids: set[Any]) -> dict[Any, str]:
    """Reads one text column of the rows with the given ids.

    :param db: Database session.
    :param model: Model with an ``id`` column.
    :param column: Column to read (a title or name).
    :param ids: Row ids, ``None`` is ignored.
    :return: Text by id.
    """
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return dict(db.execute(select(model.id, column).where(model.id.in_(ids))).all())


def import_tables(db: Session, group: Group) -> ModuleTables:
    """Describes everything the import assistant stores about a group as tables.

    :param db: Database session.
    :param group: The group to export; jobs of other groups are not read.
    :return: Tables of ``IMPORT_TABLE_SCHEMAS`` and the PDFs of the jobs.
    """
    # Lazy: the service imports the file store and the worker machinery
    from tutti.groups.account_export import readable
    from tutti.modules.importer.service import import_key

    jobs = db.scalars(
        select(ImportJob)
        .where(ImportJob.group_id == group.id)
        .order_by(ImportJob.created_at, ImportJob.id)
    ).all()
    job_ids = [j.id for j in jobs]
    pages: dict[Any, list[ImportPage]] = {}
    for page in db.scalars(
        select(ImportPage).where(ImportPage.job_id.in_(job_ids)).order_by(ImportPage.page_number)
    ):
        pages.setdefault(page.job_id, []).append(page)
    parts: dict[Any, list[ImportPart]] = {}
    for part in db.scalars(
        select(ImportPart).where(ImportPart.job_id.in_(job_ids)).order_by(ImportPart.position)
    ):
        parts.setdefault(part.job_id, []).append(part)
    users = _titles(db, User, User.display_name, {j.created_by_id for j in jobs})
    pieces = _titles(db, Piece, Piece.title, {j.suggested_piece_id for j in jobs})
    sets = {
        i: t
        for i, t in db.execute(
            select(ScoreSet.id, Piece.title)
            .join(Piece, Piece.id == ScoreSet.piece_id)
            .where(ScoreSet.group_id == group.id)
        )
    }
    setlists = _titles(db, Setlist, Setlist.name, {j.setlist_id for j in jobs})
    instruments = _titles(
        db, Instrument, Instrument.name, {p.instrument_id for ps in parts.values() for p in ps}
    )
    files: list[ExportFile] = []
    job_rows, page_rows, part_rows = [], [], []
    for job in jobs:
        path = f"import/{str(job.id)[:8]}-{readable(job.filename, 'import.pdf')}"
        files.append(
            ExportFile(
                f"{import_key(group.id, job.id)}/{job.stored_name}", path, "import_jobs", "file"
            )
        )
        job_rows.append(
            {
                "id": job.id,
                "filename": job.filename,
                "sha256": job.sha256,
                "size_bytes": job.size_bytes,
                "page_count": job.page_count,
                "status": job.status.value,
                "progress": job.progress,
                "message": job.message,
                "attempts": job.attempts,
                "created_by_id": job.created_by_id,
                "created_by_name": users.get(job.created_by_id, ""),
                "created_at": job.created_at,
                "started_at": job.started_at,
                "finished_at": job.finished_at,
                "suggested_title": job.suggested_title,
                "suggested_composer": job.suggested_composer,
                "suggested_arranger": job.suggested_arranger,
                "suggestion_confidence": job.suggestion_confidence,
                "suggested_piece_id": job.suggested_piece_id,
                "suggested_piece_title": pieces.get(job.suggested_piece_id, ""),
                "target_score_set_id": job.target_score_set_id,
                "target_score_set_title": sets.get(job.target_score_set_id, ""),
                "source_metadata": (
                    json.dumps(job.source_metadata, ensure_ascii=False, sort_keys=True, default=str)
                    if job.source_metadata
                    else ""
                ),
                "setlist_id": job.setlist_id,
                "setlist_name": setlists.get(job.setlist_id, ""),
                "setlist_placeholder": job.setlist_placeholder,
                "file": path,
            }
        )
        page_rows += [
            {
                "id": page.id,
                "job_id": job.id,
                "job_filename": job.filename,
                "page_number": page.page_number,
                "header_text": page.header_text,
                "source": page.source.value,
                "rotation": page.rotation,
            }
            for page in pages.get(job.id, [])
        ]
        part_rows += [_part_row(job, part, instruments) for part in parts.get(job.id, [])]
    return ModuleTables(
        [
            ExportTable.from_schema(IMPORT_JOBS_SCHEMA, job_rows),
            ExportTable.from_schema(IMPORT_PAGES_SCHEMA, page_rows),
            ExportTable.from_schema(IMPORT_PARTS_SCHEMA, part_rows),
        ],
        files,
    )


def _part_row(job: ImportJob, part: ImportPart, instruments: dict[Any, str]) -> dict[str, Any]:
    """Builds the row of one recognised part.

    :param job: Job the part belongs to.
    :param part: The part.
    :param instruments: Instrument names by id.
    :return: Row of ``IMPORT_PARTS_SCHEMA``.
    """
    return {
        "id": part.id,
        "job_id": job.id,
        "job_filename": job.filename,
        "position": part.position,
        "instrument_id": part.instrument_id,
        "instrument_name": instruments.get(part.instrument_id, ""),
        "tuning": part.tuning,
        "part": part.part,
        "pages": "; ".join(str(n) for n in part.pages or []),
        "confidence": part.confidence,
        "uncertain": part.uncertain,
        "vision_suggested": part.vision_suggested,
    }
