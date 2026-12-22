# SPDX-License-Identifier: AGPL-3.0-or-later
"""Import of an account export: moves a customer between installations.

Reads the ZIP written by ``account_export`` (format ``tutti-account-export``, version 1 to 3) and
creates a new account with its groups, score sets, files, setlists and the data of the modules
(version 3, through ``ModuleSpec.account_transfer``, e.g. the inventory and the planning), with
history, loans and short links of all of them, and the loan terms of each group (#419, optional
key ``loan_terms``, checked like the form: known scope, length) with its lines to sign on the slip
(#420, optional key ``slip``, only true switches on, anything else off).
Members are not part of the export, so the importing person names the owners. The archive is
untrusted: only entries named in ``export.json`` below ``files/`` are read, sizes and checksums
are checked and file names inside the app are generated, never taken from the archive.

Version 1 named tuned instruments like "Klarinette in B" and numbered parts; such names are split
into instrument and tuning (``tutti.parts.split_tuned_name``) the way migration 0046 did (#282).
"""

import hashlib
import json
import logging
import shutil
import tempfile
import uuid
import zipfile
from datetime import UTC, date, datetime
from pathlib import Path
from typing import IO, Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.conditions import map_condition
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.groups.account_export import EXPORT_FORMAT, LEGACY_EXPORT_FORMATS, READABLE_VERSIONS
from tutti.groups.accounts import create_account
from tutti.groups.module_order import clean_module_order
from tutti.groups.roles import BOARD_KEY, create_standard_roles
from tutti.groups.service import slug_is_taken, slugify
from tutti.groups.transfer_kinds import ImportedGroup, Objects
from tutti.history.service import suspended
from tutti.i18n import N_, _
from tutti.links.service import normalise_code
from tutti.loans.kinds import Stock
from tutti.loans.slip_settings import store_slip_settings
from tutti.loans.terms import MAX_LENGTH as TERMS_MAX_LENGTH
from tutti.loans.terms import TermsError, clean_text
from tutti.models import (
    Account,
    Group,
    Instrument,
    Loan,
    LoanTerms,
    Membership,
    ObjectEvent,
    ObjectLink,
    Piece,
    RecipientKind,
    Role,
    ScoreFile,
    ScoreFileRole,
    ScoreSet,
    ScoreSetComment,
    ScoreSetLineupEntry,
    ScoreSetStatus,
    Setlist,
    SetlistEntry,
    SetlistEntryKind,
    SetlistKind,
    SetlistSortMode,
    SetlistStatus,
    SetlistTemplate,
    SetlistTemplateEntry,
    SetlistType,
    User,
)
from tutti.models.base import utc_now
from tutti.modules import MODULES, all_terms_scopes, run_enable_hooks
from tutti.modules.noten.catalog.service import SCORE_SET_KIND
from tutti.modules.noten.scores.lineup import MAX_PART_COUNT, parts_from_count
from tutti.modules.noten.setlists.ordering import sort_entries
from tutti.modules.noten.setlists.recordings import safe_recordings
from tutti.modules.noten.setlists.references import REFERENCE_KIND as SETLIST_REFERENCE
from tutti.modules.noten.setlists.service import SetlistDetails, apply_details
from tutti.modules.noten.setlists.types import (
    SetlistTypeError,
    clean_name,
    setlist_types,
    type_by_name,
)
from tutti.musical_keys import MusicalKey, check_tempo, clean_time_signature
from tutti.parts import PartError, clean_part, clean_tuning, part_sort_key, split_tuned_name
from tutti.purchase import (
    MAX_RECEIPT_BYTES,
    PurchaseError,
    StoredReceipt,
    apply_purchase,
    clean_filename,
    parse_purchase,
    receipt_type,
    set_receipt,
)
from tutti.quotas.reconcile import refresh_storage
from tutti.storage import receipt_key, score_file_key
from tutti.value_lists import (
    KINDS,
    MANUFACTURER,
    MAX_SCOPE_LENGTH,
    MODEL,
    ValueListError,
    set_list,
    shop_checker,
)
from tutti.web_links import InvalidUrlError, clean_url

MAX_JSON_BYTES = 64 * 1024 * 1024
MAX_FILE_BYTES = 200 * 1024 * 1024
# Upper bounds for the whole archive, so a crafted ZIP cannot fill disk or memory
MAX_TOTAL_BYTES = 4 * 1024 * 1024 * 1024
MAX_ENTRIES = 50_000
READ_CHUNK = 1024 * 1024
# Marked with N_ and translated where shown, the text is a module constant
IMPORT_FAILED = N_("Der Import ist fehlgeschlagen.")

logger = logging.getLogger(__name__)


class AccountImportError(Exception):
    """The archive cannot be imported; the message is German and for people."""


class _Budget:
    """Counts the bytes written during one import against ``MAX_TOTAL_BYTES``."""

    def __init__(self) -> None:
        """Starts with nothing used."""
        self.used = 0

    def take(self, size: int) -> None:
        """Books bytes.

        :param size: Number of bytes about to be written.
        :raises AccountImportError: when the total limit is exceeded.
        """
        self.used += size
        if self.used > MAX_TOTAL_BYTES:
            raise AccountImportError(_("Der Export ist entpackt zu groß."))


def _read_entry(archive: zipfile.ZipFile, info: zipfile.ZipInfo, budget: _Budget) -> bytes | None:
    """Reads one archive entry in chunks, whatever size the header claims.

    :param archive: Opened archive.
    :param info: Entry to read.
    :param budget: Total budget of the import.
    :return: The content, ``None`` when the entry is larger than ``MAX_FILE_BYTES``.
    :raises AccountImportError: when the total limit is exceeded.
    """
    chunks: list[bytes] = []
    size = 0
    with archive.open(info) as stream:
        while chunk := stream.read(READ_CHUNK):
            size += len(chunk)
            if size > MAX_FILE_BYTES:
                return None
            budget.take(len(chunk))
            chunks.append(chunk)
    return b"".join(chunks)


class _ModuleReader:
    """Reads the files a module named in ``export.json``, with the checks of the score files.

    :param archive: Opened archive.
    :param budget: Total budget of the import.
    :param notes: Collects what could not be read.
    """

    def __init__(self, archive: zipfile.ZipFile, budget: _Budget, notes: list[str]) -> None:
        """Keeps archive, budget and notes."""
        self.archive = archive
        self.budget = budget
        self.notes = notes

    def read(self, path: str, sha256: str | None = None) -> bytes | None:
        """Reads one entry below ``files/``.

        :param path: Path as written by the export.
        :param sha256: Expected checksum, ``None`` to skip that check.
        :return: The bytes, ``None`` with a note for a path outside ``files/``, a missing or too
            large entry or a wrong checksum.
        :raises AccountImportError: when the total limit of the import is exceeded.
        """
        if not path.startswith("files/") or ".." in path.split("/"):
            self.notes.append(
                _("Datei übersprungen: {path}").format(path=path or _("fehlt im Export"))
            )
            return None
        try:
            info = self.archive.getinfo(path)
        except KeyError:
            self.notes.append(_("Datei fehlt im Archiv: {path}").format(path=path))
            return None
        content = _read_entry(self.archive, info, self.budget)
        if content is None:
            self.notes.append(_("Datei zu groß: {path}").format(path=path))
            return None
        if sha256 is not None and hashlib.sha256(content).hexdigest() != sha256:
            self.notes.append(_("Prüfsumme stimmt nicht: {path}").format(path=path))
            return None
        return content


def _read_json(archive: zipfile.ZipFile) -> dict[str, Any]:
    """Reads and checks ``export.json``.

    :param archive: Opened archive.
    :return: The parsed document.
    :raises AccountImportError: when it is missing, too big, not JSON or of another format or
        version.
    """
    try:
        info = archive.getinfo("export.json")
    except KeyError as error:
        raise AccountImportError(_("Das ist kein Tutti-Export (export.json fehlt).")) from error
    if info.file_size > MAX_JSON_BYTES:
        raise AccountImportError(_("export.json ist zu groß."))
    try:
        data = json.loads(_read_entry(archive, info, _Budget()) or b"")
    except ValueError as error:
        raise AccountImportError(_("export.json ist kein gültiges JSON.")) from error
    if not isinstance(data, dict) or data.get("format") not in (
        EXPORT_FORMAT,
        *LEGACY_EXPORT_FORMATS,
    ):
        raise AccountImportError(_("Das ist kein Tutti-Export."))
    if data.get("version") not in READABLE_VERSIONS:
        raise AccountImportError(
            _("Diese Version des Exports kann diese Installation nicht lesen.")
        )
    return data


def _free_slug(db: Session, wanted: str, taken: set[str]) -> str:
    """Finds an unused group slug, adding a number when needed.

    :param db: Database session.
    :param wanted: Slug from the export.
    :param taken: Slugs already used during this import.
    :return: A slug that no group has.
    """
    base = slugify(wanted) or "gruppe"
    candidate, number = base, 1
    while candidate in taken or slug_is_taken(db, candidate):
        number += 1
        candidate = f"{base}-{number}"
    taken.add(candidate)
    return candidate


def _when(value: str | None) -> datetime | None:
    """Parses an ISO timestamp.

    :param value: Text or ``None``.
    :return: The timestamp or ``None``.
    """
    return datetime.fromisoformat(value) if value else None


def import_upload(
    db: Session, settings: Settings, upload: IO[bytes], owners: list[User]
) -> tuple[Account, list[str]]:
    """Creates a new account from an uploaded export; the caller commits.

    The upload is copied to a temporary file first, a ZIP needs to seek. A failure of any kind
    rolls the session back.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param upload: The uploaded ZIP written by an account export.
    :param owners: Owners of the new account, at least one.
    :return: The new account and the notes about what could not be taken over.
    :raises AccountImportError: when the archive is not usable or the import failed otherwise (the
        message is German and says why for an unusable archive).
    """
    with tempfile.NamedTemporaryFile(suffix=".zip") as copy:
        shutil.copyfileobj(upload, copy)
        copy.flush()
        try:
            return import_archive(db, settings, Path(copy.name), owners)
        except AccountImportError:
            db.rollback()
            raise
        except Exception as error:
            db.rollback()
            logger.exception("Account import failed")
            raise AccountImportError(_(IMPORT_FAILED)) from error


def import_archive(
    db: Session,
    settings: Settings,
    source: Path,
    owners: list[User],
) -> tuple[Account, list[str]]:
    """Creates a new account from an export file.

    :param db: Database session, the caller commits (and removes the written files on failure).
    :param settings: Settings naming the file store.
    :param source: The ZIP file.
    :param owners: Owners of the new account, at least one; they become Vorstand and Notenwart
        of every group.
    :return: The new account and notes about what could not be taken over (unknown instruments,
        missing or damaged files).
    :raises AccountImportError: when the archive is not a usable export.
    """
    notes: list[str] = []
    created: list[Group] = []
    try:
        archive = zipfile.ZipFile(source)
    except zipfile.BadZipFile as error:
        raise AccountImportError(_("Die Datei ist kein ZIP-Archiv.")) from error
    try:
        # The archive brings its own history; creating the rows must not add a second one
        with suspended(db):
            return _import(db, settings, archive, owners, notes, created)
    except (ValueError, TypeError, AttributeError, KeyError, OverflowError) as error:
        # Wrong types or values in export.json: refuse with a clear text instead of a 500
        for group in created:
            file_store(settings).delete_prefix(str(group.id))
        raise AccountImportError(_("Der Export enthält ungültige Angaben.")) from error
    except Exception:
        # The caller rolls the database back, the files written so far must go too
        for group in created:
            file_store(settings).delete_prefix(str(group.id))
        raise
    finally:
        archive.close()


def _import(
    db: Session,
    settings: Settings,
    archive: zipfile.ZipFile,
    owners: list[User],
    notes: list[str],
    created: list[Group],
) -> tuple[Account, list[str]]:
    """Does the work of ``import_archive`` with an opened archive.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param archive: Opened archive.
    :param owners: Owners of the new account.
    :param notes: Collects what could not be taken over.
    :param created: Collects the groups created, so the caller can clean up after a failure.
    :return: The new account and the notes.
    :raises AccountImportError: when the archive is not a usable export.
    """
    if len(archive.infolist()) > MAX_ENTRIES:
        raise AccountImportError(_("Der Export enthält zu viele Dateien."))
    budget = _Budget()
    data = _read_json(archive)
    account = create_account(db, str(data.get("account", {}).get("name") or "Import"), owners)
    instruments = {i.name: i for i in db.scalars(select(Instrument))}
    known_modules = {module.key for module in MODULES}
    used_slugs: set[str] = set()
    # New ids by kind and id in the export, for the whole account: a group may lend or record
    # history of an item that another group owns
    objects: Objects = {}
    imported: list[tuple[Group, dict[str, Any]]] = []
    # The modules' part of every group, for the step that links groups (grants)
    transfers = [module for module in MODULES if module.account_transfer is not None]
    by_module: dict[str, list[ImportedGroup]] = {module.key: [] for module in transfers}
    for group_data in data.get("groups", []):
        group = Group(
            account_id=account.id,
            slug=_free_slug(db, str(group_data.get("slug", "")), used_slugs),
            name=str(group_data.get("name") or "Gruppe"),
            enabled_modules=[
                key for key in group_data.get("enabled_modules", []) if key in known_modules
            ],
            module_order=clean_module_order(group_data.get("module_order")),
        )
        design = group_data.get("design") or {}
        group.print_primary_color = design.get("primary_color") or group.print_primary_color
        group.print_accent_color = design.get("accent_color") or group.print_accent_color
        group.print_font = design.get("font") or group.print_font
        _import_slip_settings(group, group_data.get("slip"))
        db.add(group)
        db.flush()
        created.append(group)
        roles = create_standard_roles(db, group)
        # The modules come with the group, so the hooks of a switch-on run here (default values)
        run_enable_hooks(db, group, group.enabled_modules)
        for owner in owners:
            # The owners of the account run the group and its score archive
            db.add(
                Membership(
                    user_id=owner.id,
                    group_id=group.id,
                    roles=[roles[BOARD_KEY], roles[Role.EDITOR]],
                )
            )
        # Before any object: score sets and items add to the lists what these miss (#490)
        _import_value_lists(db, group, group_data.get("value_lists"), notes)
        set_ids: dict[str, uuid.UUID] = {}
        for set_data in group_data.get("score_sets", []):
            score_set = _import_score_set(
                db, settings, archive, group, set_data, instruments, notes, budget
            )
            set_ids[str(set_data.get("id"))] = score_set.id
        types = _import_setlist_types(db, group, group_data.get("setlist_types"))
        setlist_ids = _import_setlists(db, group, group_data.get("setlists", []), set_ids, types)
        _import_setlist_templates(db, group, group_data.get("setlist_templates"), set_ids)
        objects.update({(SCORE_SET_KIND, old): new for old, new in set_ids.items()})
        # Projects of the organisation refer to setlists by their id in the export (#451)
        objects.update({(SETLIST_REFERENCE_KIND, old): new for old, new in setlist_ids.items()})
        modules_data = group_data.get("modules")
        modules_data = modules_data if isinstance(modules_data, dict) else {}
        for module in transfers:
            part = modules_data.get(module.key)
            part = part if isinstance(part, dict) else {}
            state = module.account_transfer.import_group(db, group, part, objects, notes)
            entry = ImportedGroup(group, str(group_data.get("slug") or ""), part, state)
            by_module[module.key].append(entry)
            if module.account_transfer.import_files is not None:
                module.account_transfer.import_files(
                    db, settings, entry, objects, _ModuleReader(archive, budget, notes), notes
                )
        imported.append((group, group_data))
    # Links between groups (grants) wait until every group of the account exists
    for module in transfers:
        if module.account_transfer.import_account is not None:
            module.account_transfer.import_account(db, by_module[module.key], objects, notes)
    # The history also names deleted objects and gives them ids of their own; loans and links
    # only go to objects the import really created
    created_objects = dict(objects)
    # Open loans and codes are unique across the account, not only within a group
    open_objects: set[tuple[str, uuid.UUID]] = set()
    # Units of stocks out so far, across all groups of the account (#483)
    open_units: dict[tuple[str, uuid.UUID], int] = {}
    linked: set[tuple[str, uuid.UUID]] = set()
    for group, group_data in imported:
        _import_history(db, group, group_data.get("history", []), objects)
    for group, group_data in imported:
        loans = group_data.get("loans", [])
        _import_loans(db, group, loans, created_objects, notes, open_objects, open_units)
        _import_links(db, group, group_data.get("links", []), created_objects, notes, linked)
        _import_terms(db, group, group_data.get("loan_terms"), notes)
    db.flush()
    # Receipts pass no row event; the counter is set to what the store really holds
    refresh_storage(db, file_store(settings), account.id)
    return account, notes


def _checked_tempo(value: object) -> int | None:
    """Checks an exported tempo, which must be a whole number in range.

    :param value: The value from ``export.json``.
    :return: The tempo.
    :raises ValueError: When it is no integer or out of range.
    """
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"not a tempo: {value!r}")
    return check_tempo(value)


def _checked_key(value: object) -> str | None:
    """Checks an exported key code such as ``Eb`` or ``F#m``.

    :param value: The value from ``export.json``.
    :return: The normalised code.
    :raises ValueError: When it is no known key.
    """
    if not isinstance(value, str):
        raise ValueError(f"not a key: {value!r}")
    return MusicalKey.from_code(value).code


def _checked_time_signature(value: object) -> str | None:
    """Checks an exported time signature such as ``6/8``.

    :param value: The value from ``export.json``.
    :return: The normalised time signature.
    :raises ValueError: When it is no valid time signature.
    """
    if not isinstance(value, str):
        raise ValueError(f"not a time signature: {value!r}")
    return clean_time_signature(value)


# Kind of setlists in ``objects``, as projects of the organisation name them (#451)
SETLIST_REFERENCE_KIND = SETLIST_REFERENCE.key

# Field, German name for notes and check of the musical fields of a piece (#388)
_MUSICAL_FIELDS = (
    ("tempo_bpm", N_("Tempo"), _checked_tempo),
    ("time_signature", N_("Taktart"), _checked_time_signature),
    ("musical_key", N_("Tonart"), _checked_key),
)


def musical_fields(piece_data: dict[str, Any], notes: list[str]) -> dict[str, Any]:
    """Checks tempo, time signature and key of an exported piece like the form does (#388).

    Exports before #388 have none of them; a value that does not pass is dropped with a note,
    the piece itself is still imported.

    :param piece_data: The piece as written by the export.
    :param notes: Collects what could not be taken over.
    :return: ``tempo_bpm``, ``time_signature`` and ``musical_key`` for the new piece.
    """
    title = piece_data.get("title") or _("Ohne Titel")
    values: dict[str, Any] = {}
    for name, label, check in _MUSICAL_FIELDS:
        value = piece_data.get(name)
        values[name] = None
        if value is None:
            continue
        try:
            values[name] = check(value)
        except ValueError:
            notes.append(
                _("{label} von „{title}“ ist ungültig und wurde übersprungen.").format(
                    label=_(label), title=title
                )
            )
    return values


def _import_score_set(
    db: Session,
    settings: Settings,
    archive: zipfile.ZipFile,
    group: Group,
    set_data: dict[str, Any],
    instruments: dict[str, Instrument],
    notes: list[str],
    budget: _Budget,
) -> ScoreSet:
    """Creates one score set with its piece, lineup, comments and files.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param archive: Opened archive.
    :param group: Group the score set joins.
    :param set_data: The score set as written by the export.
    :param instruments: Instruments of this installation by name.
    :param notes: Collects what could not be taken over.
    :param budget: Total budget of the import.
    :return: The new score set.
    """
    piece_data = set_data.get("piece") or {}
    piece = Piece(
        account_id=group.account_id,
        title=str(piece_data.get("title") or "Ohne Titel"),
        composer=piece_data.get("composer"),
        arranger=piece_data.get("arranger"),
        publisher=piece_data.get("publisher"),
        genre=piece_data.get("genre"),
        gema_work_number=piece_data.get("gema_work_number"),
        duration_seconds=piece_data.get("duration_seconds"),
        difficulty=piece_data.get("difficulty"),
        tags=list(piece_data.get("tags") or []),
        **musical_fields(piece_data, notes),
    )
    score_set = ScoreSet(
        group_id=group.id,
        piece=piece,
        archive_number=set_data.get("archive_number"),
        storage_location=set_data.get("storage_location"),
        publisher_url=_link(set_data.get("publisher_url"), notes),
        recording_url=_link(set_data.get("recording_url"), notes),
        status=ScoreSetStatus(set_data.get("status", ScoreSetStatus.MISSING.value)),
    )
    db.add(score_set)
    db.flush()
    lines: dict[tuple[uuid.UUID, str], ScoreSetLineupEntry] = {}
    for entry in set_data.get("lineup", []):
        instrument, tuning = _instrument_of(entry.get("instrument"), instruments)
        if instrument is None:
            notes.append(
                _("Instrument „{name}“ gibt es hier nicht (Besetzung).").format(
                    name=entry.get("instrument")
                )
            )
            continue
        tuning = None if instrument.is_score else _clean(clean_tuning, entry.get("tuning"), tuning)
        if "parts" in entry:
            raw_parts = [str(part) for part in entry.get("parts") or []]
        else:
            raw_parts = parts_from_count(min(_count(entry.get("part_count")), MAX_PART_COUNT))
        parts = [] if instrument.is_score else _lineup_parts(raw_parts)
        key = (instrument.id, (tuning or "").lower())
        if key in lines:
            # Version 1 had "Trompete in B" and "Trompete in Bb"; both become one line, named
            # parts win over a line with one unnamed part, as in migration 0046
            merged = lines[key]
            merged.parts = _lineup_parts([*merged.parts, *parts])
            continue
        lines[key] = ScoreSetLineupEntry(
            score_set_id=score_set.id, instrument_id=instrument.id, tuning=tuning, parts=parts
        )
    db.add_all(lines.values())
    for body in set_data.get("comments", []):
        db.add(ScoreSetComment(score_set_id=score_set.id, body=str(body)))
    _import_purchase(db, settings, archive, group, score_set, set_data, notes, budget)
    seen: set[str] = set()
    for file_data in set_data.get("files", []):
        path = str(file_data.get("path") or "")
        sha256 = str(file_data.get("sha256") or "")
        if not path.startswith("files/") or ".." in path.split("/") or sha256 in seen:
            notes.append(_("Datei übersprungen: {path}").format(path=path or _("fehlt im Export")))
            continue
        try:
            info = archive.getinfo(path)
        except KeyError:
            notes.append(_("Datei fehlt im Archiv: {path}").format(path=path))
            continue
        content = _read_entry(archive, info, budget)
        if content is None:
            notes.append(_("Datei zu groß: {path}").format(path=path))
            continue
        if not content.startswith(b"%PDF-"):
            notes.append(_("Kein PDF: {path}").format(path=path))
            continue
        if hashlib.sha256(content).hexdigest() != sha256:
            notes.append(_("Prüfsumme stimmt nicht: {path}").format(path=path))
            continue
        seen.add(sha256)
        stored_name = f"{uuid.uuid4()}.pdf"
        file_store(settings).write_bytes(
            score_file_key(group.id, score_set.id, stored_name), content
        )
        instrument, name_tuning = _instrument_of(file_data.get("instrument"), instruments)
        if file_data.get("instrument") and instrument is None:
            notes.append(
                _("Instrument „{name}“ gibt es hier nicht ({path}).").format(
                    name=file_data["instrument"], path=path
                )
            )
        role = ScoreFileRole(file_data.get("role", ScoreFileRole.OTHER.value))
        if role == ScoreFileRole.PART and instrument is None:
            # A part belongs to an instrument; without one it is kept as an "other" file
            role = ScoreFileRole.OTHER
        is_part = instrument is not None and not instrument.is_score
        raw_part = file_data["part"] if "part" in file_data else file_data.get("part_number")
        db.add(
            ScoreFile(
                score_set_id=score_set.id,
                role=role,
                instrument_id=instrument.id if instrument else None,
                tuning=_clean(clean_tuning, file_data.get("tuning"), name_tuning)
                if is_part
                else None,
                part=_clean(clean_part, raw_part) if is_part else None,
                stored_name=stored_name,
                sha256=sha256,
                size_bytes=len(content),
                page_count=int(file_data.get("page_count", 1)),
            )
        )
    return score_set


def _instrument_of(
    name: object, instruments: dict[str, Instrument]
) -> tuple[Instrument | None, str | None]:
    """Finds the instrument of an exported name, splitting a tuned name of version 1.

    :param name: Instrument name from the export.
    :param instruments: Instruments of this installation by name.
    :return: The instrument (``None`` when unknown) and the tuning the name held.
    """
    if not name:
        return None, None
    instrument = instruments.get(str(name))
    if instrument is not None:
        return instrument, None
    split = split_tuned_name(str(name))
    if split is None:
        return None, None
    return instruments.get(split[0]), split[1]


def _clean(check, value: object, fallback: str | None = None) -> str | None:
    """Checks a tuning or part from the export, dropping what does not fit.

    :param check: ``clean_tuning`` or ``clean_part``.
    :param value: Value from the export.
    :param fallback: Value used when the export has none.
    :return: The checked value, ``None`` for an empty or too long one.
    """
    if value in (None, ""):
        value = fallback
    if value is not None and not isinstance(value, str | int):
        return None
    try:
        return check(str(value) if value is not None else None)
    except PartError:
        return None


def _link(value: object, notes: list[str]) -> str | None:
    """Checks a link of a score set from the export (#530), dropping one that is no web address.

    :param value: Value from the export; exports from before #530 have none.
    :param notes: Notes of the import, a dropped link is named there.
    :return: The checked address, ``None`` when it is empty or was dropped.
    """
    if value in (None, ""):
        return None
    try:
        if not isinstance(value, str):
            raise InvalidUrlError(str(value))
        return clean_url(value)
    except InvalidUrlError:
        notes.append(
            _("Link übersprungen, keine Webadresse: {value}").format(value=str(value)[:80])
        )
        return None


def _count(value: object) -> int:
    """Reads the part count of a version 1 lineup line.

    :param value: Value from the export.
    :return: The count, 1 for anything that is not a positive whole number.
    """
    try:
        return max(1, int(value))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 1


def _lineup_parts(raw: list[str]) -> list[str]:
    """Checks the parts of an exported lineup line like ``set_lineup`` does.

    :param raw: Designations from the export.
    :return: Each part once, in part order, at most 99; ``[]`` for one part.
    """
    parts: list[str] = []
    for value in raw:
        part = _clean(clean_part, value)
        if part is not None and part.lower() not in {p.lower() for p in parts}:
            parts.append(part)
    parts = sorted(parts, key=part_sort_key)[:MAX_PART_COUNT]
    return [] if parts == ["1"] else parts


def _import_purchase(
    db: Session,
    settings: Settings,
    archive: zipfile.ZipFile,
    group: Group,
    score_set: ScoreSet,
    set_data: dict[str, Any],
    notes: list[str],
    budget: _Budget,
) -> None:
    """Takes over the purchase data of a score set and its receipt.

    Values are checked like a form; a receipt only counts when its content is a PDF, JPEG or PNG.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param archive: Opened archive.
    :param group: Group of the score set.
    :param score_set: The new score set.
    :param set_data: The score set as written by the export.
    :param notes: Collects what could not be taken over.
    :param budget: Total budget of the import.
    """
    data = set_data.get("purchase") or {}
    try:
        values = parse_purchase(
            data.get("purchase_date"),
            data.get("purchase_shop"),
            data.get("invoice_number"),
            str(data["purchase_cost"]) if data.get("purchase_cost") is not None else None,
            shop_checker(db, group.id, extend=True),
        )
    except PurchaseError as error:
        notes.append(
            _("Kaufdaten übersprungen ({number}): {error}").format(
                number=score_set.archive_number or _("ohne Nummer"), error=error
            )
        )
        values = None
    if values is not None:
        apply_purchase(score_set, values)
    receipt = data.get("receipt") or {}
    path = str(receipt.get("path") or "")
    if not path:
        return
    if not path.startswith("files/") or ".." in path.split("/"):
        notes.append(_("Beleg übersprungen: {path}").format(path=path))
        return
    try:
        info = archive.getinfo(path)
    except KeyError:
        notes.append(_("Beleg fehlt im Archiv: {path}").format(path=path))
        return
    content = _read_entry(archive, info, budget)
    if content is None or len(content) > MAX_RECEIPT_BYTES:
        notes.append(_("Beleg zu groß: {path}").format(path=path))
        return
    try:
        content_type, suffix = receipt_type(content[:16])
    except PurchaseError:
        notes.append(_("Beleg ist kein PDF, JPEG oder PNG: {path}").format(path=path))
        return
    stored_name = f"{uuid.uuid4()}{suffix}"
    file_store(settings).write_bytes(receipt_key(group.id, score_set.id, stored_name), content)
    set_receipt(
        score_set,
        StoredReceipt(
            stored_name=stored_name,
            filename=clean_filename(receipt.get("filename"), suffix),
            content_type=content_type,
            size_bytes=len(content),
        ),
    )


def _object_id(objects: dict[tuple[str, str], uuid.UUID], kind: str, old: str) -> uuid.UUID:
    """Maps an object of the export to its new id; unknown (deleted) objects get one of their own.

    :param objects: New ids by kind and id in the export; extended for unknown objects.
    :param kind: Kind of the object.
    :param old: Its id in the export.
    :return: The id in this installation.
    """
    key = (kind, old)
    if key not in objects:
        objects[key] = uuid.uuid4()
    return objects[key]


def _optional_text(value: Any, limit: int) -> str | None:
    """Turns a value of the archive into a bounded text, so odd values cannot reach the database.

    :param value: Value from ``export.json``.
    :param limit: Longest text kept.
    :return: The text, ``None`` for empty values.
    """
    if value is None or value == "":
        return None
    return str(value)[:limit]


def _import_history(
    db: Session,
    group: Group,
    events: list[dict[str, Any]],
    objects: dict[tuple[str, str], uuid.UUID],
) -> None:
    """Takes over the history of a group as it was, with the names of the actors at the time.

    :param db: Database session.
    :param group: Group the history belongs to.
    :param events: Events as written by the export.
    :param objects: New ids by kind and id in the export.
    """
    for entry in events:
        kind = str(entry.get("kind") or "")[:64]
        event = str(entry.get("event") or "")[:32]
        if not kind or not event:
            continue
        data = entry.get("data")
        db.add(
            ObjectEvent(
                group_id=group.id,
                kind=kind,
                object_id=_object_id(objects, kind, str(entry.get("object"))),
                event=event,
                occurred_at=_when(entry.get("occurred_at")) or utc_now(),
                actor_name=_optional_text(entry.get("actor_name"), 200),
                data=data if isinstance(data, dict) else {},
                note=_optional_text(entry.get("note"), 2000),
            )
        )


def _import_loans(
    db: Session,
    group: Group,
    loans: list[dict[str, Any]],
    objects: Objects,
    notes: list[str],
    open_objects: set[tuple[str, uuid.UUID]],
    open_units: dict[tuple[str, uuid.UUID], int],
) -> None:
    """Takes over the loans of objects that came with the import.

    Members are not taken over, so every recipient becomes a name without account. A confirmation
    by the member (#421) stays with its time and text: it tells what was confirmed back then. Its
    text comes only with its time; a broken time fails the import like a broken date of a loan.
    Loans of a stock (#483, ``stock``) keep their quantity and may be open several times at once;
    archives before #483 have neither field and give single loans of one unit. Like a form, the
    import does not trust the archive: a loan counts as one of a stock only when the module of its
    kind says the new object is a stock (``LoanKind.stocks``), and open units beyond the quantity
    of the stock are skipped with a note.

    :param db: Database session.
    :param group: Group the loans belong to.
    :param loans: Loans as written by the export.
    :param objects: New ids by kind and id in the export.
    :param notes: Collects what could not be taken over.
    :param open_objects: Objects with an open loan so far, across all groups of the account;
        extended here, since an object of one group may be lent by another.
    :param open_units: Units of stocks out so far by kind and object, across all groups of the
        account; extended here.
    """
    stocks = _stocks_of(db, loans, objects)
    for data in loans:
        kind = str(data.get("kind") or "")[:64]
        object_id = objects.get((kind, str(data.get("object"))))
        if object_id is None:
            continue
        issued = data.get("issued_on")
        due = data.get("due_on")
        returned = data.get("returned_on")
        confirmed_at = _confirmed_at(data.get("confirmed_at"))
        found = stocks.get((kind, object_id))
        stock = found is not None
        quantity = _quantity(data.get("quantity")) if stock else 1
        if returned is None and found is not None:
            out = open_units.get((kind, object_id), 0)
            if out + quantity > found.quantity:
                notes.append(
                    _("Eine offene Ausgabe mit mehr Einheiten als der Bestand wurde übersprungen.")
                )
                continue
            open_units[(kind, object_id)] = out + quantity
        elif returned is None:
            if (kind, object_id) in open_objects:
                notes.append(
                    _("Eine zweite offene Ausleihe desselben Eintrags wurde übersprungen.")
                )
                continue
            open_objects.add((kind, object_id))
        db.add(
            Loan(
                group_id=group.id,
                kind=kind,
                object_id=object_id,
                recipient_kind=RecipientKind.TEXT,
                recipient_name=str(data.get("recipient_name") or "Unbekannt")[:200],
                recipient_contact=_optional_text(data.get("recipient_contact"), 200),
                issued_on=date.fromisoformat(issued) if issued else today(),
                due_on=date.fromisoformat(due) if due else None,
                returned_on=date.fromisoformat(returned) if returned else None,
                # Exports from before #492 carry free text: what names no condition stays empty
                condition_out=map_condition(data.get("condition_out")),
                condition_in=map_condition(data.get("condition_in")),
                note=_optional_text(data.get("note"), 2000),
                quantity=quantity,
                stock=stock,
                written_off=data.get("written_off") is True and returned is not None,
                confirmed_at=confirmed_at,
                # A text without the time of its confirmation was never confirmed
                confirmed_terms=(
                    _optional_text(data.get("confirmed_terms"), TERMS_MAX_LENGTH)
                    if confirmed_at is not None
                    else None
                ),
            )
        )


def _stocks_of(
    db: Session, loans: list[dict[str, Any]], objects: Objects
) -> dict[tuple[str, uuid.UUID], Stock]:
    """Asks the modules which objects of some imported loans are stocks (#483).

    :param db: Database session; the new objects are flushed first, so the modules find them.
    :param loans: Loans as written by the export.
    :param objects: New ids by kind and id in the export.
    :return: Stock by kind and new object id; single objects and kinds without stocks are missing.
    """
    wanted: dict[str, set[uuid.UUID]] = {}
    for data in loans:
        kind = str(data.get("kind") or "")[:64]
        object_id = objects.get((kind, str(data.get("object"))))
        if object_id is not None:
            wanted.setdefault(kind, set()).add(object_id)
    if not wanted:
        return {}
    db.flush()
    found: dict[tuple[str, uuid.UUID], Stock] = {}
    for module in MODULES:
        for loan_kind in module.loan_kinds:
            ids = wanted.get(loan_kind.key)
            if ids and loan_kind.stocks is not None:
                for object_id, stock in loan_kind.stocks(db, ids, False).items():
                    found[(loan_kind.key, object_id)] = stock
    return found


def _quantity(value: Any) -> int:
    """Reads the units of a loan of a stock; anything but a positive whole number is one unit.

    :param value: Value from ``export.json``.
    :return: The units, at least 1 and at most what the column holds.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        return 1
    return min(max(value, 1), 2**31 - 1)


def _confirmed_at(value: Any) -> datetime | None:
    """Parses the time of a confirmation; a time without zone counts as UTC, like every stored one.

    :param value: Value from ``export.json``.
    :return: The time, ``None`` when empty.
    :raises ValueError: For a text that is no ISO timestamp, which fails the import like a wrong
        date of the loan does.
    """
    moment = _when(str(value)) if value else None
    if moment is not None and moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment


def _import_links(
    db: Session,
    group: Group,
    links: list[dict[str, Any]],
    objects: Objects,
    notes: list[str],
    linked: set[tuple[str, uuid.UUID]],
) -> None:
    """Takes over the short links with their codes, so printed QR codes keep working.

    A code that already exists on this server (the account was imported before, or a code of
    another account matches) is left out; the object gets a new code when it next needs one.

    :param db: Database session.
    :param group: Group the links belong to.
    :param links: Links as written by the export.
    :param objects: New ids by kind and id in the export.
    :param notes: Collects what could not be taken over.
    :param linked: Objects that have a code so far, across all groups of the account; extended.
    """
    wanted: dict[str, tuple[str, uuid.UUID]] = {}
    for data in links:
        kind = str(data.get("kind") or "")[:64]
        object_id = objects.get((kind, str(data.get("object"))))
        code = normalise_code(str(data.get("code") or ""))
        if object_id is not None and code is not None:
            wanted[code] = (kind, object_id)
    if not wanted:
        return
    taken = set(db.scalars(select(ObjectLink.code).where(ObjectLink.code.in_(list(wanted)))))
    skipped = 0
    for code, (kind, object_id) in wanted.items():
        if code in taken or (kind, object_id) in linked:
            skipped += 1
            continue
        linked.add((kind, object_id))
        db.add(ObjectLink(group_id=group.id, kind=kind, object_id=object_id, code=code))
    if skipped:
        notes.append(
            _(
                "{count} QR-Code(s) gibt es auf diesem Server schon; "
                "diese Etiketten bitte neu drucken."
            ).format(count=skipped)
        )


def _import_slip_settings(group: Group, data: object) -> None:
    """Takes over the lines to sign on the slip of a group (#420).

    Only a JSON ``true`` switches a line on; a missing key (exports before #420), another value
    or a broken ``slip`` leaves it off, as a new group starts.

    :param group: The new group, not yet flushed.
    :param data: Value of ``slip`` in the export.
    """
    values = data if isinstance(data, dict) else {}
    store_slip_settings(
        group,
        signatures=values.get("signatures") is True,
        guardian_line=values.get("guardian_line") is True,
    )


def _import_value_lists(db: Session, group: Group, lists: object, notes: list[str]) -> None:
    """Takes over the lists of makers, models, locations and shops of a group (#490).

    Checked like the pages do; a list of an unknown kind, with wrong values or too many values is
    left out with a note, the objects then add their values to the lists. A former key of an
    area in the scope of makers and models counts as today's key.

    :param db: Database session.
    :param group: Group the lists belong to.
    :param lists: Value of ``value_lists`` in the export, missing in exports before #490.
    :param notes: Collects what could not be taken over.
    """
    if not isinstance(lists, list):
        return
    for data in lists:
        if not isinstance(data, dict):
            continue
        kind = data.get("kind")
        scope = data.get("scope")
        values = data.get("values")
        if (
            kind not in KINDS
            or not isinstance(scope, str)
            or not isinstance(values, list)
            or not all(isinstance(value, str) for value in values)
        ):
            notes.append(_("Eine Liste von Herstellern, Modellen, Standorten oder Shops fehlt."))
            continue
        if kind in (MANUFACTURER, MODEL):
            scope = _module_list_scope(kind, scope)
        if scope is None or len(scope) > MAX_SCOPE_LENGTH:
            notes.append(
                _("Liste {name} übersprungen: unbekannter Bereich.").format(
                    name=_(KINDS[kind].plural)
                )
            )
            continue
        try:
            set_list(db, group.id, kind, scope, values)
        except ValueListError as error:
            notes.append(
                _("Liste {name} übersprungen: {error}").format(
                    name=_(KINDS[kind].plural), error=error
                )
            )


def _module_list_scope(kind: str, scope: str) -> str | None:
    """Lets the modules map the scope of a maker or model list to today's scope (#490).

    The scope names an area of a module, which the core does not know; a module with such
    lists says in ``AccountTransfer.list_scope`` whether the scope is its own.

    :param kind: Kind of the list.
    :param scope: Scope as the export has it.
    :return: Today's scope, ``None`` when no module takes it.
    """
    for module in MODULES:
        if module.account_transfer is None or module.account_transfer.list_scope is None:
            continue
        mapped = module.account_transfer.list_scope(kind, scope)
        if mapped is not None:
            return mapped
    return None


def _import_terms(db: Session, group: Group, terms: object, notes: list[str]) -> None:
    """Takes over the loan terms of a group (#419), checked like the form.

    A scope no module of this installation announces, a text that is not text or is too long,
    and a second text for the same scope are left out with a note. Scopes of modules the group
    has switched off are kept, as they are in the database of a running group.

    :param db: Database session.
    :param group: Group the terms belong to.
    :param terms: Value of ``loan_terms`` in the export, missing in exports before #419.
    :param notes: Collects what could not be taken over.
    """
    if not isinstance(terms, list):
        return
    known = all_terms_scopes()
    taken: set[str] = set()
    for data in terms:
        if not isinstance(data, dict):
            continue
        scope = str(data.get("scope") or "")[:64]
        # A former key (renamed area, #466) counts as today's key
        scope = known[scope].key if scope in known else scope
        raw = data.get("text")
        if scope not in known or scope in taken or not isinstance(raw, str):
            # A known scope (a duplicate, a text that is no string) is named as the page names it
            name = known[scope].label if scope in known else scope or _("ohne Bereich")
            notes.append(_("Leihbedingungen „{name}“ wurden übersprungen.").format(name=name))
            continue
        try:
            text = clean_text(raw)
        except TermsError:
            notes.append(
                _("Leihbedingungen „{name}“ sind zu lang und fehlen.").format(
                    name=known[scope].label
                )
            )
            continue
        if not text:
            continue
        taken.add(scope)
        try:
            updated_at = _when(data.get("updated_at")) or utc_now()
        except (TypeError, ValueError):
            updated_at = utc_now()
        db.add(
            LoanTerms(
                group_id=group.id,
                scope=scope,
                text=text,
                updated_at=updated_at,
                updated_by_name=_optional_text(data.get("updated_by_name"), 200),
            )
        )


# Positions of the types the occasions of exports before #853 become
LEGACY_KIND_POSITIONS = {"concert": 0, "rehearsal": 1, "parade": 2}


def _import_setlist_types(db: Session, group: Group, names: Any) -> list[SetlistType]:
    """Creates the setlist types of an export (#853) in their order.

    :param db: Database session.
    :param group: Group the types join.
    :param names: Names as written under ``setlist_types``; exports from before have none, the
        group then gets the default types.
    :return: The types of the group in their order, never empty.
    """
    if not isinstance(names, list) or not names:
        return setlist_types(db, group)
    types: list[SetlistType] = []
    for name in names:
        try:
            cleaned = clean_name(str(name))
        except SetlistTypeError:
            continue
        if type_by_name(types, cleaned) is None:
            types.append(SetlistType(group_id=group.id, name=cleaned, position=len(types)))
    if not types:
        return setlist_types(db, group)
    db.add_all(types)
    db.flush()
    return types


def _setlist_type_of(
    db: Session, group: Group, types: list[SetlistType], setlist_data: dict[str, Any]
) -> SetlistType:
    """Finds the type of an event setlist of an export.

    :param db: Database session.
    :param group: Group the setlist joins.
    :param types: Types of the group, as ``_import_setlist_types`` returned them.
    :param setlist_data: Setlist as written by the export; ``type`` names the type, the kinds
        ``concert``, ``rehearsal`` and ``parade`` of older exports map to the first three types.
    :return: The type; a name the group does not have is created, an unknown one falls back to
        the first type.
    """
    name = setlist_data.get("type")
    if isinstance(name, str):
        found = type_by_name(types, name)
        if found is not None:
            return found
        try:
            cleaned = clean_name(name)
        except SetlistTypeError:
            return types[0]
        created = SetlistType(group_id=group.id, name=cleaned, position=len(types))
        db.add(created)
        db.flush()
        types.append(created)
        return created
    position = LEGACY_KIND_POSITIONS.get(str(setlist_data.get("kind")), 0)
    return types[position] if position < len(types) else types[0]


def _import_setlists(
    db: Session,
    group: Group,
    setlists: list[dict[str, Any]],
    set_ids: dict[str, uuid.UUID],
    types: list[SetlistType] | None = None,
) -> dict[str, uuid.UUID]:
    """Creates the setlists of a group, pointing their entries at the new score sets.

    :param db: Database session.
    :param group: Group the setlists join.
    :param setlists: Setlists as written by the export.
    :param set_ids: New score set ids by the id in the export.
    :param types: Setlist types of the group, see ``_import_setlist_types``; the group's own
        (the defaults for a group without any) when left out.
    :return: New setlist ids by the id in the export; exports before #451 carry none.
    """
    found: dict[str, uuid.UUID] = {}
    types = setlist_types(db, group) if types is None else types
    for setlist_data in setlists:
        event_date = setlist_data.get("event_date")
        # Exports before #853 name the occasion as the kind: concert, rehearsal or parade
        raw_kind = str(setlist_data.get("kind", SetlistKind.EVENT.value))
        kind = SetlistKind.EVENT if raw_kind in LEGACY_KIND_POSITIONS else SetlistKind(raw_kind)
        setlist = Setlist(group_id=group.id)
        # The same rules as in the app: a folder has no date and is never played, only a folder
        # sorts alphabetically. Exports from before #408 have no sort mode and no entry dates.
        apply_details(
            setlist,
            SetlistDetails(
                name=str(setlist_data.get("name") or "Setlist"),
                kind=kind,
                type=(
                    None
                    if kind == SetlistKind.REPERTOIRE
                    else _setlist_type_of(db, group, types, setlist_data)
                ),
                event_date=date.fromisoformat(event_date) if event_date else None,
                location=setlist_data.get("location"),
                sort_mode=SetlistSortMode(
                    setlist_data.get("sort_mode", SetlistSortMode.MANUAL.value)
                ),
            ),
        )
        if kind != SetlistKind.REPERTOIRE:
            setlist.status = SetlistStatus(setlist_data.get("status", SetlistStatus.PLANNED.value))
            setlist.played_at = _when(setlist_data.get("played_at"))
            setlist.played_snapshot = setlist_data.get("played_snapshot")
        # Since #778; exports from before have none, broken lines are dropped
        setlist.recordings = safe_recordings(setlist_data.get("recordings"))
        setlist.share_show_recordings = setlist_data.get("share_show_recordings") is True
        db.add(setlist)
        db.flush()
        listed: set[uuid.UUID] = set()
        for entry in setlist_data.get("entries", []):
            entry_kind = SetlistEntryKind(entry.get("kind", SetlistEntryKind.HEADING.value))
            score_set_id = set_ids.get(str(entry.get("score_set")))
            if entry_kind == SetlistEntryKind.PIECE and score_set_id is None:
                continue
            if kind == SetlistKind.REPERTOIRE and score_set_id is not None:
                # A folder lists each score set once; a second line is dropped
                if score_set_id in listed:
                    continue
                listed.add(score_set_id)
            db.add(
                SetlistEntry(
                    group_id=group.id,
                    setlist_id=setlist.id,
                    position=int(entry.get("position", 0)),
                    kind=entry_kind,
                    score_set_id=score_set_id,
                    text=entry.get("text"),
                    added_at=_when(entry.get("added_at")) or setlist.created_at,
                )
            )
        if setlist.sort_mode == SetlistSortMode.ALPHABETICAL:
            db.flush()
            db.refresh(setlist, ["entries"])
            sort_entries(setlist)
        if setlist_data.get("id") is not None:
            found[str(setlist_data["id"])] = setlist.id
    return found


def _import_setlist_templates(
    db: Session, group: Group, templates: Any, set_ids: dict[str, uuid.UUID]
) -> None:
    """Creates the setlist and folder templates of a group (#854).

    Exports from before have none. A line whose score set is not in the import keeps its title and
    loses the score set, like a template whose score set was deleted. A name that is empty, too
    long or taken for the kind is skipped.

    :param db: Database session.
    :param group: Group the templates join.
    :param templates: Templates as written under ``setlist_templates``.
    :param set_ids: New score set ids by the id in the export.
    """
    if not isinstance(templates, list):
        return
    taken: set[tuple[SetlistKind, str]] = set()
    for data in templates:
        try:
            kind = SetlistKind(str(data.get("kind")))
            name = clean_name(str(data.get("name") or ""))
        except (ValueError, AttributeError, SetlistTypeError):
            continue
        if (kind, name.lower()) in taken:
            continue
        taken.add((kind, name.lower()))
        template = SetlistTemplate(group_id=group.id, kind=kind, name=name)
        seen: set[uuid.UUID] = set()
        for entry in data.get("entries") or []:
            entry_kind = SetlistEntryKind(entry.get("kind", SetlistEntryKind.HEADING.value))
            score_set_id = set_ids.get(str(entry.get("score_set")))
            if entry_kind == SetlistEntryKind.HEADING:
                score_set_id = None
            elif score_set_id is not None:
                if kind == SetlistKind.REPERTOIRE and score_set_id in seen:
                    continue
                seen.add(score_set_id)
            template.entries.append(
                SetlistTemplateEntry(
                    group_id=group.id,
                    position=int(entry.get("position", len(template.entries))),
                    kind=entry_kind,
                    score_set_id=score_set_id,
                    title=entry.get("title"),
                    text=entry.get("text"),
                )
            )
        db.add(template)
    db.flush()
