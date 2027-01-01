# SPDX-License-Identifier: AGPL-3.0-or-later
"""Export of an account: a ZIP with all PDFs under readable names and the metadata as CSV and JSON.

The archive holds, per group, the score sets with their files
(``files/<group folder>/<set>/<part>.pdf``)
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
(#451). Setlists carry their id, so the planning can point at them again after an import, and their
own recordings (#778) travel under the optional keys ``recordings`` and ``share_show_recordings``.
The types of setlists (#853) travel as the ordered names under ``setlist_types`` of the group and
as ``type`` (the name, ``null`` for a folder) of each setlist; ``kind`` is ``event`` or
``repertoire`` since then, the import still reads the old ``concert``, ``rehearsal`` and ``parade``.
Templates for setlists and folders (#854) travel under ``setlist_templates`` with their entries; a
piece names its score set by id and keeps its title. Requests for printed parts (#1467) travel under
``part_requests`` the same way, with the name of the person only.
Members appear by display name and roles only, never with IdP data such as subject or email. The
job runs in the background; the file lies below ``DATA_DIR/accounts/<account_id>/exports`` and is
removed after ``EXPORT_RETENTION_DAYS`` days.
"""

import csv
import io
import json
import logging
import re
import time
import uuid
import zipfile
from collections.abc import Callable, Sequence
from contextlib import suppress
from datetime import timedelta
from pathlib import Path
from typing import IO, Any

from fastapi import BackgroundTasks
from sqlalchemy import ColumnElement, func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, selectinload, sessionmaker

from tutti.address_book.transfer import export_addresses
from tutti.config import Settings
from tutti.filestore import FileStore, file_store, staging_path
from tutti.groups.core_tables import CORE_KEY, core_tables
from tutti.groups.table_export import (
    ExportFile,
    ModuleTables,
    archive_file_path,
    clear_file_paths,
    resolve_file_paths,
    write_module,
)
from tutti.groups.table_export import safe_cell as _safe_cell
from tutti.history.service import jsonable
from tutti.i18n import _
from tutti.loans.slip_settings import slip_settings
from tutti.models import (
    Account,
    AccountExport,
    AccountingBooks,
    ExportState,
    Group,
    Loan,
    LoanTerms,
    Membership,
    ObjectEvent,
    ObjectLink,
    PartRequest,
    ScoreFile,
    ScoreSet,
    Setlist,
    SetlistTemplate,
    SetlistType,
    User,
    ValueList,
)
from tutti.models.account import EXPORT_INTERRUPTED, EXPORT_SILENCE, UNFINISHED_EXPORTS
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
# they bring no module data. Version 4 (#728) adds the readable tables below ``tables/``; the
# import reads ``export.json`` as before. Version 5 (#1389): an account may have several books, an
# older Tutti would take those of the first group for the only ones
EXPORT_VERSION = 5
READABLE_VERSIONS = (1, 2, 3, 4, 5)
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
    :return: The export records of the whole account; exports of a single module (#728) are
        listed by ``module_export.list_module_exports``.
    """
    return db.scalars(
        select(AccountExport)
        .where(AccountExport.account_id == account.id, AccountExport.module_key.is_(None))
        .order_by(AccountExport.created_at.desc(), AccountExport.id.desc())
    ).all()


def unfinished_exports() -> tuple[ColumnElement[bool], ...]:
    """Selects the exports that wait or are at work, without those that were interrupted.

    :return: Conditions for ``where``.
    """
    last_sign = func.coalesce(AccountExport.heartbeat_at, AccountExport.created_at)
    return (
        AccountExport.state.in_(UNFINISHED_EXPORTS),
        last_sign > utc_now() - EXPORT_SILENCE,
    )


def create_export(db: Session, account: Account, user: User) -> AccountExport:
    """Records a new export job; the caller starts the work with ``run_export``.

    :param db: Database session, the caller commits.
    :param account: Account to export.
    :param user: Who asks.
    :return: The queued export.
    :raises ExportRunningError: when the account already has a queued or running export.
    """
    return queue_export(
        db,
        AccountExport(account_id=account.id, requested_by=user.id),
        (AccountExport.account_id == account.id, AccountExport.module_key.is_(None)),
        _("Für dieses Konto läuft schon ein Export."),
    )


def queue_export(
    db: Session, export: AccountExport, same: Sequence[ColumnElement[bool]], refusal: str
) -> AccountExport:
    """Records a job unless one of the same kind is waiting or at work.

    The account is locked first, so of two requests at the same time only one gets through (#1044).

    :param db: Database session, the caller commits.
    :param export: The new job with its account.
    :param same: Conditions for the jobs that may not run next to it.
    :param refusal: Translated message when there is one.
    :return: The queued export.
    :raises ExportRunningError: when there is such a job.
    """
    db.execute(
        select(Account.id).where(Account.id == export.account_id).with_for_update(key_share=True)
    )
    if db.scalar(select(AccountExport.id).where(*same, *unfinished_exports()).limit(1)) is not None:
        raise ExportRunningError(refusal)
    db.add(export)
    db.flush()
    return export


def start_export(
    db: Session,
    settings: Settings,
    background: BackgroundTasks,
    factory: sessionmaker[Session],
    create: Callable[[], AccountExport],
) -> AccountExport:
    """Starts an export in the background: the one way for account and module, web and API.

    :param db: Database session of the request, committed here.
    :param settings: Settings naming the file store.
    :param background: Runs the job after the response.
    :param factory: Session factory of the app, for the job.
    :param create: Records the job (``create_export`` or ``create_module_export``).
    :return: The queued export.
    :raises ExportRunningError: when such an export is already at work.
    """
    export = create()
    db.commit()
    background.add_task(run_export, factory, settings, export.id)
    return export


class ExportRunningError(Exception):
    """An export of the account is already queued or running; the message is German."""

    api_code = "running"


def archive_key(export: AccountExport) -> str:
    """Names the file of an export, also before it is recorded as finished.

    :param export: The export record.
    :return: Key of the ZIP in the file store.
    """
    return f"{export_directory_key(export.account_id)}/export-{export.id}.zip"


def _discard_archive(settings: Settings, key: str) -> None:
    """Deletes the archive of a failed export, if there is one.

    Called while something already went wrong and at the start of the app: a file store that does
    not answer must neither hide the first error nor keep the app from starting.

    :param settings: Settings naming the file store.
    :param key: Key of the ZIP.
    """
    try:
        file_store(settings).delete(key)
    except Exception:
        logger.exception("The archive %s of a failed export was not deleted", key)


def fail_stale_exports(db: Session, settings: Settings) -> None:
    """Marks interrupted exports as failed.

    Only those without a sign of life for ``EXPORT_SILENCE``: with several instances the restart of
    one says nothing about the exports of the others (#1044). Until then ``current_state`` already
    shows them as failed. A process may have ended between storing the archive and recording it;
    nobody would ever delete that file.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store.
    """
    last_sign = func.coalesce(AccountExport.heartbeat_at, AccountExport.created_at)
    stale = db.scalars(
        select(AccountExport)
        .where(AccountExport.state.in_(UNFINISHED_EXPORTS), last_sign <= utc_now() - EXPORT_SILENCE)
        .with_for_update(skip_locked=True)
    )
    for export in stale:
        export.state = ExportState.FAILED
        export.error = EXPORT_INTERRUPTED
        export.finished_at = utc_now()
        _discard_archive(settings, archive_key(export))


def export_in_account(db: Session, account: Account, export_id: uuid.UUID) -> AccountExport | None:
    """Loads an export of the account.

    :param db: Database session.
    :param account: Account the export must belong to.
    :param export_id: Id of the export.
    :return: The export, ``None`` for another account, an unknown id or the export of a single
        module, which only the people who may export that module download.
    """
    return db.scalar(
        select(AccountExport).where(
            AccountExport.id == export_id,
            AccountExport.account_id == account.id,
            AccountExport.module_key.is_(None),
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
    """Deletes the files of expired and failed exports; the records stay without a file name.

    Runs at the start of the app and every night: the archives hold personal data in plain text
    and would otherwise land in every backup (#1044).

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store.
    """
    expired = db.scalars(
        select(AccountExport)
        .where(AccountExport.expires_at <= utc_now(), AccountExport.file_name.is_not(None))
        .with_for_update(skip_locked=True)
    )
    for export in expired:
        file_store(settings).delete(f"{export_directory_key(export.account_id)}/{export.file_name}")
        export.file_name = None
    # Again for a few days: the file store may have been away when the export failed
    failed = db.scalars(
        select(AccountExport).where(
            AccountExport.state == ExportState.FAILED,
            AccountExport.finished_at > utc_now() - timedelta(days=EXPORT_RETENTION_DAYS),
        )
    )
    for export in failed:
        _discard_archive(settings, archive_key(export))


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


def group_folders(groups: Sequence[Group]) -> dict[uuid.UUID, str]:
    """Names the folder of every group, the same below ``tables/`` and ``files/``.

    Two groups may share a name (compared without regard to case, a ZIP unpacked on Windows or macOS
    would merge them), the short name then keeps their folders apart.

    :param groups: Groups of the account.
    :return: Folder name by group id.
    """
    used: set[str] = set()
    folders: dict[uuid.UUID, str] = {}
    for group in groups:
        folder = readable(group.name, "gruppe")
        if folder.lower() in used:
            folder = f"{folder} [{readable(group.slug, 'gruppe')}]"
        used.add(folder.lower())
        folders[group.id] = folder
    return folders


# Total order of score sets: ``created_at`` alone ties, and the fallback folder number follows it
SCORE_SET_ORDER = (ScoreSet.created_at, ScoreSet.id)


def score_set_folder(score_set: ScoreSet, number: int) -> str:
    """Names the folder of a score set below ``files/<group folder>/``.

    The table export of the score archive names the same files, so both must build the path here.

    :param score_set: The score set, its piece must be loaded.
    :param number: Position of the set in the group (by creation), the fallback name.
    :return: Folder name; the first part of the id keeps two sets with the same title apart.
    """
    title = f"{score_set.archive_number or number} {score_set.piece.title}"
    return readable(f"{title} [{str(score_set.id)[:8]}]", f"satz-{number}")


def score_set_folders(score_sets: list[ScoreSet]) -> dict[Any, str]:
    """Names the folders of all score sets of a group, the one place that decides the numbering.

    Both the account export and the table export of the score archive call this, so the paths in
    the tables are the ones in the archive.

    :param score_sets: Score sets of one group in the order of ``SCORE_SET_ORDER``, pieces loaded.
    :return: Folder name by score set id.
    """
    return {
        score_set.id: score_set_folder(score_set, number)
        for number, score_set in enumerate(score_sets, start=1)
    }


def score_file_name(file: ScoreFile) -> str:
    """Names the PDF of a part inside the folder of its score set.

    :param file: The score file, its instrument must be loaded.
    :return: File name such as ``Posaune 1-1a2b3c4d.pdf``.
    """
    return f"{readable(file.label)}-{file.sha256[:8]}.pdf"


def receipt_file_name(score_set: ScoreSet) -> str:
    """Names the receipt of a score set inside its folder.

    :param score_set: A score set with a receipt.
    :return: File name such as ``beleg-rechnung.pdf``.
    """
    return f"beleg-{readable(score_set.receipt_filename or 'beleg')}"


def _group_data(
    db: Session, settings: Settings, group: Group, archive: zipfile.ZipFile, group_dir: str
) -> dict[str, Any]:
    """Writes the files of one group into the archive and returns its metadata.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param group: Group to export.
    :param archive: Archive to write the PDFs to.
    :param group_dir: Folder of the group in the archive (``group_folders``).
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
        .order_by(*SCORE_SET_ORDER)
    ).all()
    store = file_store(settings)
    folders = score_set_folders(list(score_sets))
    sets = []
    for score_set in score_sets:
        set_dir = folders[score_set.id]
        files = []
        for file in sorted(score_set.files, key=lambda f: f.sort_key):
            key = score_file_key(group.id, score_set.id, file.stored_name)
            entry = f"files/{group_dir}/{set_dir}/{score_file_name(file)}"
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
            entry = f"files/{group_dir}/{set_dir}/{receipt_file_name(score_set)}"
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
        .order_by(Setlist.created_at, Setlist.id)
    ).all()
    templates = db.scalars(
        select(SetlistTemplate)
        .where(SetlistTemplate.group_id == group.id)
        .options(selectinload(SetlistTemplate.entries))
        .order_by(SetlistTemplate.created_at, SetlistTemplate.id)
    ).all()
    part_requests = db.scalars(
        select(PartRequest)
        .where(PartRequest.group_id == group.id)
        .order_by(PartRequest.created_at, PartRequest.id)
    ).all()
    memberships = db.scalars(
        select(Membership)
        .where(Membership.group_id == group.id)
        .options(selectinload(Membership.user), selectinload(Membership.roles))
    ).all()
    return {
        "slug": group.slug,
        "name": group.name,
        # Which of the ``books`` of the account, empty for the main ones (#1389)
        "books": str(group.accounting_books_id) if group.accounting_books_id else None,
        "enabled_modules": list(group.enabled_modules),
        "module_order": list(group.module_order) if group.module_order else None,
        "design": {
            "primary_color": group.print_primary_color,
            "accent_color": group.print_accent_color,
            "font": group.print_font,
        },
        "slip": _slip_data(group),
        "score_sets": sets,
        "setlist_types": [
            setlist_type.name
            for setlist_type in db.scalars(
                select(SetlistType)
                .where(SetlistType.group_id == group.id)
                .order_by(SetlistType.position, SetlistType.name)
            )
        ],
        "setlists": [
            {
                # Since #451: projects of the organisation name the setlists they play by this id
                "id": str(setlist.id),
                "name": setlist.name,
                "event_date": setlist.event_date.isoformat() if setlist.event_date else None,
                "location": setlist.location,
                "kind": setlist.kind.value,
                "type": setlist.type.name if setlist.type is not None else None,
                "status": setlist.status.value,
                "sort_mode": setlist.sort_mode.value,
                "played_at": setlist.played_at.isoformat() if setlist.played_at else None,
                "played_snapshot": setlist.played_snapshot,
                # Since #778: own recordings of the event and whether the share link shows them
                "recordings": setlist.recordings or [],
                "share_show_recordings": setlist.share_show_recordings,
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
        "setlist_templates": [
            {
                "name": template.name,
                "kind": template.kind.value,
                "entries": [
                    {
                        "position": entry.position,
                        "kind": entry.kind.value,
                        "score_set": str(entry.score_set_id) if entry.score_set_id else None,
                        "title": entry.title,
                        "text": entry.text,
                    }
                    for entry in template.entries
                ],
            }
            for template in templates
        ],
        "part_requests": [
            {
                "person": request.name,
                "score_set": str(request.score_set_id) if request.score_set_id else None,
                "title": request.piece_title,
                "instrument": request.instrument.name if request.instrument else None,
                "tuning": request.tuning,
                "part": request.part,
                "reason": request.reason.value,
                "note": request.note,
                "status": request.status.value,
                "answer": request.answer,
                "created_at": request.created_at.isoformat(),
                "status_at": request.status_at.isoformat(),
            }
            for request in part_requests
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
        "addresses": export_addresses(db, group),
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
    :param root: Folder of the group below which a given ``path`` lies (``files/<group>``).
    """

    def __init__(self, archive: zipfile.ZipFile, store: FileStore, folder: str, root: str) -> None:
        """Starts with no entry written."""
        self.archive = archive
        self.store = store
        self.folder = folder
        self.root = root
        self.used: set[str] = set()

    def add(self, key: str, name: str, path: str = "") -> str:
        """Copies a stored file into the archive under a unique readable name.

        :param key: Key of the file in the store.
        :param name: Wanted file name.
        :param path: Path below ``files/<group>/`` instead of the folder of the module; the
            tables of the module name their files the same way (``stored_file_path``), so the
            archive holds each file once.
        :return: Path of the entry, empty when the file is missing in the store.
        """
        if path:
            # The module made the name unique (it holds the id), the table cells repeat it as is
            entry = f"{self.root}/{path}"
        else:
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

    def write(self, name: str, content: bytes) -> str:
        """Writes data of the module as an entry of its own, below its folder.

        :param name: File name, used once per module and group.
        :param content: The content.
        :return: Path of the entry.
        """
        entry = f"{self.folder}/{name}"
        self.archive.writestr(entry, content)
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
        # The core writes the score archive itself, into the group (see _group_data)
        if transfer is None or transfer.export_group is None:
            continue
        part = transfer.export_group(db, group)
        if transfer.export_files is not None:
            writer = _ModuleFiles(
                archive, store, f"files/{group_dir}/{module.key}", f"files/{group_dir}"
            )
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
            "origin": event.origin,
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
        select(Loan)
        .where(Loan.group_id == group.id)
        .order_by(Loan.issued_on, Loan.created_at, Loan.id)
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
        select(ObjectLink)
        .where(ObjectLink.group_id == group.id)
        .order_by(ObjectLink.created_at, ObjectLink.id)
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


def _write_export_files(
    archive: zipfile.ZipFile, store: FileStore, group_dir: str, tables: ModuleTables
) -> list[ExportFile]:
    """Copies the files a module's tables refer to into the archive below ``files/<group folder>/``.

    Entries that already exist (the PDFs written with the group data) are not written twice.

    :param archive: Archive being written.
    :param store: The file store.
    :param group_dir: Folder of the group in the archive.
    :param tables: What the module exports.
    :return: The files that are missing in the store; the caller empties the cells that name them.
    """
    missing: list[ExportFile] = []
    for file in tables.files:
        entry = archive_file_path(group_dir, file.path)
        if entry in archive.NameToInfo:
            continue
        try:
            with store.local_path(file.key) as source:
                archive.write(source, entry)
        except FileNotFoundError:
            logger.warning("File %s of the table export is missing", file.key)
            missing.append(file)
    return missing


def _write_tables(
    db: Session,
    settings: Settings,
    archive: zipfile.ZipFile,
    groups: Sequence[Group],
    folders: dict[uuid.UUID, str],
) -> None:
    """Writes the readable tables of every group: ``tables/<group>/<module>.xlsx`` and CSV files.

    The part "allgemein" comes from the core, every module that has a ``table_export`` and is
    switched on in the group adds its own (#728).

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param archive: Archive being written.
    :param groups: Groups of the account.
    :param folders: Folder of each group, shared with ``files/`` (``group_folders``).
    """
    store = file_store(settings)
    for group in groups:
        folder = folders[group.id]
        parts = [(CORE_KEY, core_tables(db, group))]
        parts += [
            (module.key, module.table_export(db, group))
            for module in MODULES
            if module.table_export is not None and module.key in group.enabled_modules
        ]
        for key, tables in parts:
            write_tables_of_module(archive, store, folder, key, tables)


def write_tables_of_module(
    archive: zipfile.ZipFile, store: FileStore, folder: str, key: str, tables: ModuleTables
) -> None:
    """Writes one module of one group: its files, then its workbook and CSV files.

    Shared by the account export and the export of a single module (#728), so both archives
    have the same layout.

    :param archive: Archive being written.
    :param store: The file store.
    :param folder: Folder of the group in the archive.
    :param key: Key of the module (``allgemein`` for the core).
    :param tables: What the module exports; its cells are changed in place.
    """
    resolve_file_paths(tables, folder)
    # Files first: a cell must not name a file that is not in the archive
    missing = _write_export_files(archive, store, folder, tables)
    clear_file_paths(tables, folder, missing)
    write_module(archive, f"tables/{folder}", key, tables)


class LiveArchive(zipfile.ZipFile):
    """ZIP file to write that gives a sign of life with every entry."""

    def __init__(self, target: Path, beat: Callable[[], None]) -> None:
        """Creates the file.

        :param target: File to write.
        :param beat: Called before every entry.
        """
        self._beat = beat
        super().__init__(target, "w", zipfile.ZIP_DEFLATED)

    def open(self, *args: Any, **options: Any) -> IO[bytes]:
        """Opens an entry, also for ``write`` and ``writestr``.

        :param args: Arguments of ``ZipFile.open``.
        :param options: Options of ``ZipFile.open``.
        :return: The open entry.
        """
        self._beat()
        return super().open(*args, **options)


def no_beat() -> None:
    """Sign of life of an archive that no job builds."""


def build_archive(
    db: Session,
    settings: Settings,
    account: Account,
    target: Path,
    beat: Callable[[], None] = no_beat,
) -> None:
    """Builds the ZIP of an account.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param account: Account to export.
    :param target: File to write.
    :param beat: Called again and again while the archive grows.
    """
    groups = db.scalars(
        select(Group).where(Group.account_id == account.id).order_by(Group.name)
    ).all()
    folders = group_folders(groups)
    with LiveArchive(target, beat) as archive:
        data = {
            "format": EXPORT_FORMAT,
            "version": EXPORT_VERSION,
            "exported_at": utc_now().isoformat(),
            "account": {"name": account.name},
            # Books of further legal entities; what is in them comes with their leading group
            "books": [
                {"id": str(books.id), "name": books.name}
                for books in db.scalars(
                    select(AccountingBooks)
                    .where(
                        AccountingBooks.account_id == account.id, AccountingBooks.id != account.id
                    )
                    .order_by(AccountingBooks.name, AccountingBooks.id)
                )
            ],
            "groups": [
                _group_data(db, settings, group, archive, folders[group.id]) for group in groups
            ],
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
                        setlist["type"] or setlist["kind"],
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
            if module.account_transfer is None:
                continue
            tables = [
                table
                for table in (module.account_transfer.csv, *module.account_transfer.extra_csv)
                if table is not None
            ]
            for table in tables:
                rows = [
                    row
                    for group in data["groups"]
                    for row in table.rows(group["name"], group["modules"][module.key])
                ]
                archive.writestr(f"metadata/{table.name}", csv_bytes(rows, list(table.columns)))
        _write_tables(db, settings, archive, groups, folders)


# A sign of life at most this often, an archive may have thousands of entries
BEAT_SECONDS = 30.0


def _heartbeat(session_factory: sessionmaker[Session], export_id: uuid.UUID) -> Callable[[], None]:
    """Builds the function a job calls while it is at work.

    :param session_factory: Factory for a session of its own, the job reads in another one.
    :param export_id: The running export.
    :return: Function that stores the time, at most every ``BEAT_SECONDS``.
    """
    last = time.monotonic()

    def beat() -> None:
        """Stores a sign of life when the last one is some time ago."""
        nonlocal last
        if time.monotonic() - last < BEAT_SECONDS:
            return
        last = time.monotonic()
        try:
            with session_factory() as db:
                db.execute(
                    update(AccountExport)
                    .where(AccountExport.id == export_id)
                    .values(heartbeat_at=utc_now())
                )
                db.commit()
        except SQLAlchemyError:
            # One missing sign of life is no reason to throw the archive away
            logger.warning("No sign of life stored for export %s", export_id, exc_info=True)

    return beat


def _finish(db: Session, export_id: uuid.UUID, **result: Any) -> bool:
    """Records the result of a job that is still expected.

    :param db: Database session, committed here.
    :param export_id: The export.
    :param result: Columns to set.
    :return: ``False`` when the export was deleted or given up meanwhile.
    """
    export = db.scalar(
        select(AccountExport)
        .where(AccountExport.id == export_id, AccountExport.state == ExportState.RUNNING)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if export is not None:
        for name, value in result.items():
            setattr(export, name, value)
    db.commit()
    return export is not None


def run_export(
    session_factory: sessionmaker[Session], settings: Settings, export_id: uuid.UUID
) -> None:
    """Builds the archive of an export job and records the result, also when it fails.

    Without the database the result cannot be recorded; the export then counts as interrupted
    after ``EXPORT_SILENCE``.

    :param session_factory: Factory for the session of the background job.
    :param settings: Settings naming the file store.
    :param export_id: Export to process.
    """
    with session_factory() as db:
        export = db.get(AccountExport, export_id)
        if export is None:
            return
        export.state, export.heartbeat_at = ExportState.RUNNING, utc_now()
        db.commit()
        key = archive_key(export)
        beat = _heartbeat(session_factory, export_id)
        temporary = staging_path(settings, ".zip")
        try:
            if export.module_key:
                # Imported here: module_export builds on this file
                from tutti.groups.module_export import build_module_archive

                build_module_archive(db, settings, export, temporary, beat)
            else:
                build_archive(db, settings, db.get_one(Account, export.account_id), temporary, beat)
            size = temporary.stat().st_size
            beat()
            file_store(settings).save(key, temporary)
            finished = utc_now()
            expected = _finish(
                db,
                export_id,
                state=ExportState.DONE,
                file_name=Path(key).name,
                size_bytes=size,
                finished_at=finished,
                expires_at=finished + timedelta(days=EXPORT_RETENTION_DAYS),
            )
            if not expected:
                # Nobody would ever delete the file of an export that was given up
                file_store(settings).delete(key)
        except Exception:
            logger.exception("Export %s failed", export_id)
            # After a database error the session refuses everything until then (#1044)
            db.rollback()
            with suppress(OSError):
                temporary.unlink(missing_ok=True)
            failed = _finish(
                db,
                export_id,
                state=ExportState.FAILED,
                error="Der Export ist fehlgeschlagen. Details stehen im Serverprotokoll.",
                finished_at=utc_now(),
            )
            if failed:
                # Perhaps only recording the result failed, then the archive is already stored
                _discard_archive(settings, key)
