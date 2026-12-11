# SPDX-License-Identifier: AGPL-3.0-or-later
"""Export of an account: a ZIP with all PDFs under readable names and the metadata as CSV and JSON.

The archive holds, per group, the score sets with their files (``files/<group>/<set>/<part>.pdf``)
and receipts (``beleg-<name>``), ``export.json`` with everything the import needs, history,
loans, short links and the data of the modules included (``tutti-account-export``, version 3:
``modules`` of every group, #293; version 2: tuning and part of every part, #282) and CSV tables
for people (``metadata/*.csv``). The loan terms of a group (#419) travel under the optional key
``loan_terms`` without a new version: an older import ignores it, a newer one reads exports
without it as a group without terms. The lines to sign on the slip (#420) travel the same way
under ``slip`` (``signatures``, ``guardian_line``). The lists of makers, models, locations and
shops (#490) travel under ``value_lists``; the import reads them before the objects, which then
add what the lists miss. A module adds its part through
``ModuleSpec.account_transfer`` (``groups/transfer_kinds.py``), the inventory for instance in
``tutti.modules.inventar.transfer``, the planning in ``tutti.modules.organisation.transfer``
(#451). Setlists carry their id, so the planning can point at them again after an import.
Members appear by display name and roles only, never with IdP data such as subject or email. The
job runs in the background; the file lies below ``DATA_DIR/accounts/<account_id>/exports`` and is
removed after ``EXPORT_RETENTION_DAYS`` days.
"""

import csv
import io
import json
import logging
import re
import uuid
import zipfile
from collections.abc import Sequence
from contextlib import suppress
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload, sessionmaker

from tutti.config import Settings
from tutti.filestore import FileStore, file_store, staging_path
from tutti.history.service import jsonable
from tutti.i18n import _
from tutti.loans.slip_settings import slip_settings
from tutti.models import (
    Account,
    AccountExport,
    ExportState,
    Group,
    Loan,
    LoanTerms,
    Membership,
    ObjectEvent,
    ObjectLink,
    ScoreSet,
    Setlist,
    User,
    ValueList,
)
from tutti.models.base import utc_now
from tutti.modules import MODULES
from tutti.storage import receipt_key, score_file_key

logger = logging.getLogger(__name__)

EXPORT_FORMAT = "tutti-account-export"
# Name of the format before the project was renamed to Tutti, same content in version 1
LEGACY_EXPORT_FORMATS = ("notenwart-account-export",)
# Version 2 (#282): files carry "tuning" and "part" instead of "part_number", lineup lines
# "tuning" and "parts" instead of "part_count". Version 3 (#293): every group has "modules"
# with the part of each module (today the inventory). The import still reads the older versions,
# they bring no module data
EXPORT_VERSION = 3
READABLE_VERSIONS = (1, 2, 3)
EXPORT_RETENTION_DAYS = 7


def export_directory_key(account_id: uuid.UUID) -> str:
    """Builds the key prefix of the exports of an account.

    :param account_id: The account.
    :return: Key ``accounts/<account_id>/exports``.
    """
    return f"accounts/{account_id}/exports"


def export_directory(data_dir: Path, account_id: uuid.UUID) -> Path:
    """Returns where the local backend keeps the export files of an account.

    :param data_dir: Root directory for uploaded files.
    :param account_id: Account the exports belong to.
    :return: Path ``data_dir/accounts/<account_id>/exports``.
    """
    return data_dir / export_directory_key(account_id)


def readable(name: str, fallback: str = "ohne-name") -> str:
    """Turns a text into a safe, readable file or folder name.

    :param name: Text such as a title.
    :param fallback: Used when nothing is left.
    :return: Name without path separators and control characters, at most 80 characters.
    """
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", name)
    cleaned = " ".join(cleaned.split()).strip(". ")
    return cleaned[:80] or fallback


def list_exports(db: Session, account: Account) -> Sequence[AccountExport]:
    """Lists the exports of an account, newest first.

    :param db: Database session.
    :param account: Account whose exports are listed.
    :return: The export records.
    """
    return db.scalars(
        select(AccountExport)
        .where(AccountExport.account_id == account.id)
        .order_by(AccountExport.created_at.desc())
    ).all()


def create_export(db: Session, account: Account, user: User) -> AccountExport:
    """Records a new export job; the caller starts the work with ``run_export``.

    :param db: Database session, the caller commits.
    :param account: Account to export.
    :param user: Who asks.
    :return: The queued export.
    :raises ExportRunningError: when the account already has a queued or running export.
    """
    running = db.scalar(
        select(AccountExport.id).where(
            AccountExport.account_id == account.id,
            AccountExport.state.in_([ExportState.QUEUED, ExportState.RUNNING]),
        )
    )
    if running is not None:
        raise ExportRunningError(_("Für dieses Konto läuft schon ein Export."))
    export = AccountExport(account_id=account.id, requested_by=user.id)
    db.add(export)
    db.flush()
    return export


class ExportRunningError(Exception):
    """An export of the account is already queued or running; the message is German."""


def fail_stale_exports(db: Session) -> None:
    """Marks exports that a restart interrupted as failed, so a new one can start.

    Run once at app start, when no job of an earlier process can still be running.

    :param db: Database session, the caller commits.
    """
    stale = db.scalars(
        select(AccountExport).where(
            AccountExport.state.in_([ExportState.QUEUED, ExportState.RUNNING])
        )
    )
    for export in stale:
        export.state = ExportState.FAILED
        export.error = "Der Server wurde neu gestartet, bitte den Export neu starten."
        export.finished_at = utc_now()


def export_in_account(db: Session, account: Account, export_id: uuid.UUID) -> AccountExport | None:
    """Loads an export of the account.

    :param db: Database session.
    :param account: Account the export must belong to.
    :param export_id: Id of the export.
    :return: The export, ``None`` for another account or an unknown id.
    """
    return db.scalar(
        select(AccountExport).where(
            AccountExport.id == export_id, AccountExport.account_id == account.id
        )
    )


def export_file(settings: Settings, export: AccountExport) -> str | None:
    """Returns the key of the file of a finished export if it still exists.

    :param settings: Settings naming the file store.
    :param export: The export record.
    :return: Key of the ZIP, ``None`` when the export is not done, expired or removed.
    """
    if export.state != ExportState.DONE or not export.file_name:
        return None
    if export.expires_at is not None and export.expires_at <= utc_now():
        return None
    key = f"{export_directory_key(export.account_id)}/{export.file_name}"
    return key if file_store(settings).size(key) is not None else None


def purge_expired(db: Session, settings: Settings) -> None:
    """Deletes the files of expired exports; the records stay.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store.
    """
    expired = db.scalars(
        select(AccountExport).where(
            AccountExport.state == ExportState.DONE, AccountExport.expires_at <= utc_now()
        )
    )
    for export in expired:
        if export.file_name:
            file_store(settings).delete(
                f"{export_directory_key(export.account_id)}/{export.file_name}"
            )


def _safe_cell(value: Any) -> Any:
    """Defuses a cell that a spreadsheet would run as a formula.

    :param value: Cell value.
    :return: The value, with a quote in front when it is text starting with ``= + - @``, a tab or
        a carriage return.
    """
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value
    return value


def csv_bytes(rows: list[list[Any]], header: list[str]) -> bytes:
    """Renders rows as a CSV file for spreadsheets (semicolon, UTF-8 with BOM).

    :param rows: Data rows.
    :param header: Column names.
    :return: File content.
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow(header)
    writer.writerows([[_safe_cell(cell) for cell in row] for row in rows])
    return b"\xef\xbb\xbf" + buffer.getvalue().encode()


def _group_data(
    db: Session, settings: Settings, group: Group, archive: zipfile.ZipFile
) -> dict[str, Any]:
    """Writes the files of one group into the archive and returns its metadata.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param group: Group to export.
    :param archive: Archive to write the PDFs to.
    :return: JSON-compatible description of the group.
    """
    score_sets = db.scalars(
        select(ScoreSet)
        .where(ScoreSet.group_id == group.id)
        .options(
            selectinload(ScoreSet.piece),
            selectinload(ScoreSet.files),
            selectinload(ScoreSet.lineup),
            selectinload(ScoreSet.comments),
        )
        .order_by(ScoreSet.created_at)
    ).all()
    store = file_store(settings)
    group_dir = readable(group.slug, "gruppe")
    sets = []
    for number, score_set in enumerate(score_sets, start=1):
        # The first part of the id keeps two sets with the same number and title apart
        title = f"{score_set.archive_number or number} {score_set.piece.title}"
        set_dir = readable(f"{title} [{str(score_set.id)[:8]}]", f"satz-{number}")
        files = []
        for file in sorted(score_set.files, key=lambda f: f.sort_key):
            key = score_file_key(group.id, score_set.id, file.stored_name)
            entry = f"files/{group_dir}/{set_dir}/{readable(file.label)}-{file.sha256[:8]}.pdf"
            try:
                with store.local_path(key) as source:
                    archive.write(source, entry)
            except FileNotFoundError:
                logger.warning("File %s of score set %s is missing", file.id, score_set.id)
                entry = ""
            files.append(
                {
                    "path": entry,
                    "role": file.role.value,
                    "instrument": file.instrument.name if file.instrument else None,
                    "tuning": file.tuning,
                    "part": file.part,
                    "sha256": file.sha256,
                    "size_bytes": file.size_bytes,
                    "page_count": file.page_count,
                }
            )
        receipt = None
        if score_set.receipt_stored_name:
            key = receipt_key(group.id, score_set.id, score_set.receipt_stored_name)
            name = readable(score_set.receipt_filename or "beleg")
            entry = f"files/{group_dir}/{set_dir}/beleg-{name}"
            try:
                with store.local_path(key) as source:
                    archive.write(source, entry)
                receipt = {
                    "path": entry,
                    "filename": score_set.receipt_filename,
                    "size_bytes": score_set.receipt_size_bytes,
                }
            except FileNotFoundError:
                logger.warning("Receipt of score set %s is missing", score_set.id)
        piece = score_set.piece
        sets.append(
            {
                "id": str(score_set.id),
                "archive_number": score_set.archive_number,
                "storage_location": score_set.storage_location,
                "publisher_url": score_set.publisher_url,
                "recording_url": score_set.recording_url,
                "status": score_set.status.value,
                "piece": {
                    "title": piece.title,
                    "composer": piece.composer,
                    "arranger": piece.arranger,
                    "publisher": piece.publisher,
                    "genre": piece.genre,
                    "gema_work_number": piece.gema_work_number,
                    "duration_seconds": piece.duration_seconds,
                    "difficulty": piece.difficulty,
                    "tags": list(piece.tags or []),
                    "tempo_bpm": piece.tempo_bpm,
                    "time_signature": piece.time_signature,
                    "musical_key": piece.musical_key,
                },
                "lineup": [
                    {
                        "instrument": entry.instrument.name,
                        "tuning": entry.tuning,
                        "parts": list(entry.parts),
                    }
                    for entry in score_set.lineup
                ],
                "comments": [comment.body for comment in score_set.comments],
                "files": files,
                "purchase": {
                    "purchase_date": jsonable(score_set.purchase_date),
                    "purchase_shop": score_set.purchase_shop,
                    "invoice_number": score_set.invoice_number,
                    "purchase_cost": jsonable(score_set.purchase_cost),
                    "receipt": receipt,
                },
            }
        )
    setlists = db.scalars(
        select(Setlist)
        .where(Setlist.group_id == group.id)
        .options(selectinload(Setlist.entries))
        .order_by(Setlist.created_at)
    ).all()
    memberships = db.scalars(
        select(Membership)
        .where(Membership.group_id == group.id)
        .options(selectinload(Membership.user), selectinload(Membership.roles))
    ).all()
    return {
        "slug": group.slug,
        "name": group.name,
        "enabled_modules": list(group.enabled_modules),
        "module_order": list(group.module_order) if group.module_order else None,
        "design": {
            "primary_color": group.print_primary_color,
            "accent_color": group.print_accent_color,
            "font": group.print_font,
        },
        "slip": _slip_data(group),
        "score_sets": sets,
        "setlists": [
            {
                # Since #451: projects of the organisation name the setlists they play by this id
                "id": str(setlist.id),
                "name": setlist.name,
                "event_date": setlist.event_date.isoformat() if setlist.event_date else None,
                "location": setlist.location,
                "kind": setlist.kind.value,
                "status": setlist.status.value,
                "sort_mode": setlist.sort_mode.value,
                "played_at": setlist.played_at.isoformat() if setlist.played_at else None,
                "played_snapshot": setlist.played_snapshot,
                "entries": [
                    {
                        "position": entry.position,
                        "kind": entry.kind.value,
                        "score_set": str(entry.score_set_id) if entry.score_set_id else None,
                        "text": entry.text,
                        "added_at": entry.added_at.isoformat(),
                    }
                    for entry in setlist.entries
                ],
            }
            for setlist in setlists
        ],
        "members": [
            {
                "display_name": membership.user.display_name,
                "roles": sorted(role.name for role in membership.roles),
            }
            for membership in memberships
        ],
        "history": _history_data(db, group),
        "loans": _loan_data(db, group),
        "links": _link_data(db, group),
        "loan_terms": _terms_data(db, group),
        "value_lists": _value_list_data(db, group),
        "modules": _module_data(db, group, archive, store, group_dir),
    }


def _slip_data(group: Group) -> dict[str, bool]:
    """Writes the lines to sign on the slip of a group (#420) for the export.

    :param group: The group.
    :return: ``signatures`` and ``guardian_line`` as stored.
    """
    settings = slip_settings(group)
    return {"signatures": settings.signatures, "guardian_line": settings.guardian_line}


class _ModuleFiles:
    """Writes the files of one module of one group below ``files/<group>/<module>/``.

    :param archive: Archive being written.
    :param store: The file store.
    :param folder: Folder of the entries in the archive.
    """

    def __init__(self, archive: zipfile.ZipFile, store: FileStore, folder: str) -> None:
        """Starts with no entry written."""
        self.archive = archive
        self.store = store
        self.folder = folder
        self.used: set[str] = set()

    def add(self, key: str, name: str) -> str:
        """Copies a stored file into the archive under a unique readable name.

        :param key: Key of the file in the store.
        :param name: Wanted file name.
        :return: Path of the entry, empty when the file is missing in the store.
        """
        stem, dot, suffix = readable(name, "datei").rpartition(".")
        if not dot:
            stem, suffix = suffix, ""
        entry = f"{self.folder}/{stem}{dot}{suffix}"
        number = 1
        while entry in self.used:
            number += 1
            entry = f"{self.folder}/{stem}-{number}{dot}{suffix}"
        try:
            with self.store.local_path(key) as source:
                self.archive.write(source, entry)
        except FileNotFoundError:
            logger.warning("File %s of a module is missing", key)
            return ""
        self.used.add(entry)
        return entry


def _module_data(
    db: Session, group: Group, archive: zipfile.ZipFile, store: FileStore, group_dir: str
) -> dict[str, Any]:
    """Collects the part of every module of one group, with their files in the archive.

    :param db: Database session.
    :param group: The group.
    :param archive: Archive being written.
    :param store: The file store.
    :param group_dir: Folder of the group in the archive.
    :return: Part by module key.
    """
    parts: dict[str, Any] = {}
    for module in MODULES:
        transfer = module.account_transfer
        if transfer is None:
            continue
        part = transfer.export_group(db, group)
        if transfer.export_files is not None:
            writer = _ModuleFiles(archive, store, f"files/{group_dir}/{module.key}")
            transfer.export_files(db, group, part, writer)
        parts[module.key] = part
    return parts


def _history_data(db: Session, group: Group) -> list[dict[str, Any]]:
    """Describes the history of all objects of a group, oldest event first.

    Objects are named by their id in this export (``object``); the import maps them to the new
    ids and keeps the history of deleted objects under ids of their own.

    :param db: Database session.
    :param group: The group.
    :return: JSON-compatible events.
    """
    events = db.scalars(
        select(ObjectEvent)
        .where(ObjectEvent.group_id == group.id)
        .order_by(ObjectEvent.occurred_at, ObjectEvent.seq)
    )
    return [
        {
            "kind": event.kind,
            "object": str(event.object_id),
            "event": event.event,
            "occurred_at": event.occurred_at.isoformat(),
            "actor_name": event.actor_name,
            "data": event.data,
            "note": event.note,
        }
        for event in events
    ]


def _loan_data(db: Session, group: Group) -> list[dict[str, Any]]:
    """Describes the loans of a group; recipients by name only, confirmations with their text.

    :param db: Database session.
    :param group: The group.
    :return: JSON-compatible loans, oldest first.
    """
    loans = db.scalars(
        select(Loan).where(Loan.group_id == group.id).order_by(Loan.issued_on, Loan.created_at)
    )
    return [
        {
            "kind": loan.kind,
            "object": str(loan.object_id),
            "recipient_name": loan.recipient_name,
            "recipient_contact": loan.recipient_contact,
            "issued_on": jsonable(loan.issued_on),
            "due_on": jsonable(loan.due_on),
            "returned_on": jsonable(loan.returned_on),
            "condition_out": loan.condition_out,
            "condition_in": loan.condition_in,
            "note": loan.note,
            # Part of a stock (#483): units, whether the object counts in units, lost units
            "quantity": loan.quantity,
            "stock": loan.stock,
            "written_off": loan.written_off,
            # Confirmation by the recipient member in the app (#421), with the text confirmed
            "confirmed_at": jsonable(loan.confirmed_at),
            "confirmed_terms": loan.confirmed_terms,
        }
        for loan in loans
    ]


def _link_data(db: Session, group: Group) -> list[dict[str, Any]]:
    """Describes the short links of a group, so printed QR codes keep working after a move.

    :param db: Database session.
    :param group: The group.
    :return: JSON-compatible links, oldest first.
    """
    links = db.scalars(
        select(ObjectLink).where(ObjectLink.group_id == group.id).order_by(ObjectLink.created_at)
    )
    return [{"kind": link.kind, "object": str(link.object_id), "code": link.code} for link in links]


def _value_list_data(db: Session, group: Group) -> list[dict[str, Any]]:
    """Describes the lists of makers, models, locations and shops of a group (#490).

    :param db: Database session.
    :param group: The group.
    :return: JSON-compatible lists: kind, scope and the values in their order.
    """
    rows = db.scalars(
        select(ValueList)
        .where(ValueList.group_id == group.id)
        .order_by(ValueList.kind, ValueList.scope)
    )
    return [
        {"kind": row.kind, "scope": row.scope, "values": list(row.values or [])} for row in rows
    ]


def _terms_data(db: Session, group: Group) -> list[dict[str, Any]]:
    """Describes the loan terms of a group (#419), switched-off modules included.

    :param db: Database session.
    :param group: The group.
    :return: JSON-compatible terms by scope, with the time and name of the last change.
    """
    rows = db.scalars(
        select(LoanTerms).where(LoanTerms.group_id == group.id).order_by(LoanTerms.scope)
    )
    return [
        {
            "scope": row.scope,
            "text": row.text,
            "updated_at": row.updated_at.isoformat(),
            "updated_by_name": row.updated_by_name,
        }
        for row in rows
    ]


def build_archive(db: Session, settings: Settings, account: Account, target: Path) -> None:
    """Builds the ZIP of an account.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param account: Account to export.
    :param target: File to write.
    """
    groups = db.scalars(
        select(Group).where(Group.account_id == account.id).order_by(Group.name)
    ).all()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        data = {
            "format": EXPORT_FORMAT,
            "version": EXPORT_VERSION,
            "exported_at": utc_now().isoformat(),
            "account": {"name": account.name},
            "groups": [_group_data(db, settings, group, archive) for group in groups],
        }
        archive.writestr("export.json", json.dumps(data, ensure_ascii=False, indent=2))
        score_rows, setlist_rows, member_rows = [], [], []
        for group in data["groups"]:
            for score_set in group["score_sets"]:
                piece = score_set["piece"]
                score_rows.append(
                    [
                        group["name"],
                        score_set["archive_number"],
                        piece["title"],
                        piece["composer"],
                        piece["arranger"],
                        piece["publisher"],
                        piece["genre"],
                        piece["gema_work_number"],
                        score_set["status"],
                        score_set["storage_location"],
                        len(score_set["files"]),
                        score_set["purchase"]["purchase_date"],
                        score_set["purchase"]["purchase_shop"],
                        score_set["purchase"]["invoice_number"],
                        score_set["purchase"]["purchase_cost"],
                        score_set["publisher_url"],
                        score_set["recording_url"],
                    ]
                )
            for setlist in group["setlists"]:
                setlist_rows.append(
                    [
                        group["name"],
                        setlist["name"],
                        setlist["event_date"],
                        setlist["location"],
                        setlist["kind"],
                        setlist["status"],
                        len(setlist["entries"]),
                    ]
                )
            for member in group["members"]:
                member_rows.append(
                    [group["name"], member["display_name"], ", ".join(member["roles"])]
                )
        archive.writestr(
            "metadata/noten.csv",
            csv_bytes(
                score_rows,
                [
                    "Gruppe",
                    "Archivnummer",
                    "Titel",
                    "Komponist",
                    "Arrangeur",
                    "Verlag",
                    "Genre",
                    "GEMA-Werknummer",
                    "Status",
                    "Lagerort",
                    "Dateien",
                    "Kaufdatum",
                    "Shop",
                    "Rechnungsnummer",
                    "Kosten",
                    "Verlagsseite",
                    "Aufnahme",
                ],
            ),
        )
        archive.writestr(
            "metadata/setlists.csv",
            csv_bytes(
                setlist_rows,
                ["Gruppe", "Name", "Datum", "Ort", "Art", "Status", "Einträge"],
            ),
        )
        archive.writestr(
            "metadata/mitglieder.csv", csv_bytes(member_rows, ["Gruppe", "Name", "Rollen"])
        )
        for module in MODULES:
            table = module.account_transfer.csv if module.account_transfer else None
            if table is None:
                continue
            rows = [
                row
                for group in data["groups"]
                for row in table.rows(group["name"], group["modules"][module.key])
            ]
            archive.writestr(f"metadata/{table.name}", csv_bytes(rows, list(table.columns)))


def run_export(
    session_factory: sessionmaker[Session], settings: Settings, export_id: uuid.UUID
) -> None:
    """Builds the archive of an export job and records the result; never raises.

    :param session_factory: Factory for the session of the background job.
    :param settings: Settings naming the file store.
    :param export_id: Export to process.
    """
    with session_factory() as db:
        export = db.get(AccountExport, export_id)
        if export is None:
            return
        export.state = ExportState.RUNNING
        db.commit()
        account = db.get(Account, export.account_id)
        file_name = f"export-{export.id}.zip"
        temporary = staging_path(settings, ".zip")
        try:
            build_archive(db, settings, account, temporary)
            size = temporary.stat().st_size
            file_store(settings).save(
                f"{export_directory_key(export.account_id)}/{file_name}", temporary
            )
            export.state = ExportState.DONE
            export.file_name = file_name
            export.size_bytes = size
            export.finished_at = utc_now()
            export.expires_at = export.finished_at + timedelta(days=EXPORT_RETENTION_DAYS)
        except Exception:
            logger.exception("Export %s failed", export_id)
            with suppress(OSError):
                temporary.unlink(missing_ok=True)
            export.state = ExportState.FAILED
            export.error = "Der Export ist fehlgeschlagen. Details stehen im Serverprotokoll."
            export.finished_at = utc_now()
        db.commit()
