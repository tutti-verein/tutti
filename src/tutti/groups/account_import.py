# SPDX-License-Identifier: AGPL-3.0-or-later
"""Import of an account export: moves a customer between installations.

Reads the ZIP written by ``account_export`` (format ``tutti-account-export``, version 1 to 3) and
creates a new account with its groups and the data of the modules through
``ModuleSpec.account_transfer`` (score sets, files and setlists since version 1, the others, e.g.
the inventory and the planning, since version 3), with history, loans and short links of all of
them, and the loan terms of each group (#419, optional key ``loan_terms``, checked like the form:
known scope, length) with its lines to sign on the slip (#420, optional key ``slip``, only true
switches on, anything else off).
Members are not part of the export, so the importing person names the owners. The archive is
untrusted: only entries named in ``export.json`` below ``files/`` are read, sizes and checksums
are checked and file names inside the app are generated, never taken from the archive.
"""

import hashlib
import json
import logging
import uuid
import zipfile
from datetime import UTC, date, datetime
from pathlib import Path
from typing import IO, Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.address_book.transfer import import_addresses
from tutti.clock import today
from tutti.conditions import map_condition
from tutti.config import Settings
from tutti.date_limits import any_day
from tutti.filestore import file_store
from tutti.groups.account_export import EXPORT_FORMAT, LEGACY_EXPORT_FORMATS, READABLE_VERSIONS
from tutti.groups.accounts import create_account
from tutti.groups.design import HEX_COLOR, PRINT_FONTS
from tutti.groups.module_order import clean_module_order
from tutti.groups.roles import BOARD_KEY, create_standard_roles
from tutti.groups.service import slug_is_taken, slugify
from tutti.groups.transfer_kinds import ImportedGroup, Objects
from tutti.groups.transfer_rows import BOOKS_KIND
from tutti.history.recorded import match_imported, with_new_owners
from tutti.history.service import suspended
from tutti.i18n import N_, _
from tutti.links.service import normalise_code
from tutti.loans.kinds import Stock
from tutti.loans.slip_settings import store_slip_settings
from tutti.loans.terms import MAX_LENGTH as TERMS_MAX_LENGTH
from tutti.loans.terms import TermsError, clean_text
from tutti.models import (
    Account,
    AccountingBooks,
    Group,
    Loan,
    LoanTerms,
    Membership,
    ObjectEvent,
    ObjectLink,
    RecipientKind,
    Role,
    User,
)
from tutti.models.base import utc_now
from tutti.models.history import EventOrigin
from tutti.modules import MODULES, all_terms_scopes, run_enable_hooks
from tutti.modules.leading import claim_free
from tutti.purchase import (
    MAX_RECEIPT_BYTES,
)
from tutti.quotas.reconcile import refresh_storage
from tutti.value_lists import (
    KINDS,
    MANUFACTURER,
    MAX_SCOPE_LENGTH,
    MODEL,
    ValueListError,
    set_list,
)

MAX_BOOKS_NAME = 200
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

    field = "file"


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
    """Reads the files a module named in ``export.json``, checked as the archive is untrusted.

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

    def read_receipt(self, path: str) -> bytes | None:
        """Reads a receipt below ``files/``, with notes that name it as one.

        :param path: Path as written by the export.
        :return: The bytes, ``None`` with a note for a path outside ``files/``, a missing entry or
            one larger than a receipt may be.
        :raises AccountImportError: when the total limit of the import is exceeded.
        """
        if not path.startswith("files/") or ".." in path.split("/"):
            self.notes.append(_("Beleg übersprungen: {path}").format(path=path))
            return None
        try:
            info = self.archive.getinfo(path)
        except KeyError:
            self.notes.append(_("Beleg fehlt im Archiv: {path}").format(path=path))
            return None
        content = _read_entry(self.archive, info, self.budget)
        if content is None or len(content) > MAX_RECEIPT_BYTES:
            self.notes.append(_("Beleg zu groß: {path}").format(path=path))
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


def _import_design(group: Group, design: dict[str, Any]) -> bool:
    """Takes over colors and font of the printouts; they land in CSS and must be checked (#1045).

    :param group: The new group with the default design.
    :param design: Part ``design`` of the group in the export.
    :return: ``False`` when a value was left out because it is none the settings would accept.
    """
    valid = True
    for column, key, allowed in (
        ("print_primary_color", "primary_color", HEX_COLOR.fullmatch),
        ("print_accent_color", "accent_color", HEX_COLOR.fullmatch),
        ("print_font", "font", PRINT_FONTS.get),
    ):
        value = design.get(key)
        if not value:
            continue
        if isinstance(value, str) and allowed(value):
            setattr(group, column, value)
        else:
            valid = False
    return valid


def import_upload(
    db: Session, settings: Settings, upload: IO[bytes], owners: list[User]
) -> tuple[Account, list[str]]:
    """Creates a new account from an uploaded export; the caller commits.

    A failure of any kind rolls the session back.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param upload: The uploaded ZIP written by an account export; it can seek, as uploads do.
    :param owners: Owners of the new account, at least one.
    :return: The new account and the notes about what could not be taken over.
    :raises AccountImportError: when the archive is not usable or the import failed otherwise (the
        message is German and says why for an unusable archive).
    """
    try:
        return import_archive(db, settings, upload, owners)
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
    source: Path | IO[bytes],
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
        # The archive brings its own history; creating the rows must not add a second one. Its days
        # are what the club has recorded, not an input to be refused
        with suspended(db), any_day():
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
    books = _import_books(db, account, data.get("books"))
    known_modules = {module.key for module in MODULES}
    used_slugs: set[str] = set()
    # New ids by kind and id in the export, for the whole account: a group may lend or record
    # history of an item that another group owns
    objects: Objects = {(BOOKS_KIND, old): new for old, new in books.items()}
    imported: list[tuple[Group, dict[str, Any]]] = []
    # The modules' part of every group, for the step that links groups (grants)
    transfers = [module for module in MODULES if module.account_transfer is not None]
    by_module: dict[str, list[ImportedGroup]] = {module.key: [] for module in transfers}
    for group_data in data.get("groups", []):
        group = Group(
            account_id=account.id,
            slug=_free_slug(db, str(group_data.get("slug", "")), used_slugs),
            name=str(group_data.get("name") or "Gruppe"),
            accounting_books_id=books.get(str(group_data.get("books"))),
            enabled_modules=[],
            module_order=clean_module_order(group_data.get("module_order")),
        )
        design = group_data.get("design") or {}
        if not _import_design(group, design):
            notes.append(
                _("%(group)s: Das Druckdesign war ungültig, es gilt der Standard.")
                % {"group": group.name}
            )
        _import_slip_settings(group, group_data.get("slip"))
        db.add(group)
        db.flush()
        created.append(group)
        wanted = [key for key in group_data.get("enabled_modules", []) if key in known_modules]
        group.enabled_modules = claim_free(db, group, wanted)
        if len(group.enabled_modules) < len(wanted):
            notes.append(
                _("%(group)s: Ein Modul läuft schon in einer anderen Gruppe des Kontos.")
                % {"group": group.name}
            )
        db.flush()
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
        # The papers of the modules point at its entries (#1435)
        import_addresses(db, group, group_data.get("addresses"), objects, notes)
        modules_data = group_data.get("modules")
        modules_data = modules_data if isinstance(modules_data, dict) else {}
        for module in transfers:
            transfer = module.account_transfer
            # Without a part of its own the data of the module stand in the group itself
            whole = transfer.export_group is None
            part = group_data if whole else modules_data.get(module.key)
            part = part if isinstance(part, dict) else {}
            state = None
            if transfer.import_group is not None:
                state = transfer.import_group(db, group, part, objects, notes)
            entry = ImportedGroup(group, str(group_data.get("slug") or ""), part, state)
            by_module[module.key].append(entry)
            if transfer.import_files is not None:
                transfer.import_files(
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
        # Before the history, which tells of their changes as well
        _import_terms(db, group, group_data.get("loan_terms"), notes)
        _import_history(db, group, group_data.get("history", []), objects)
    for module in transfers:
        if module.account_transfer.after_history is not None:
            module.account_transfer.after_history(db, account.id)
    for group, group_data in imported:
        loans = group_data.get("loans", [])
        _import_loans(db, group, loans, created_objects, notes, open_objects, open_units)
        _import_links(db, group, group_data.get("links", []), created_objects, notes, linked)
    db.flush()
    # Receipts pass no row event; the counter is set to what the store really holds
    refresh_storage(db, file_store(settings), account.id)
    return account, notes


def _import_books(db: Session, account: Account, rows: Any) -> dict[str, uuid.UUID]:
    """Creates the books of the further legal entities of an account (#1389).

    :param db: Database session.
    :param account: The new account; it has its main books already.
    :param rows: ``books`` of the export, missing in one from before.
    :return: New id by id in the export.
    """
    found: dict[str, uuid.UUID] = {}
    for row in rows or []:
        books = AccountingBooks(
            id=uuid.uuid4(), account_id=account.id, name=str(row["name"])[:MAX_BOOKS_NAME]
        )
        db.add(books)
        found[str(row["id"])] = books.id
    db.flush()
    return found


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
    match_imported(db, group, events, objects)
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
                data=with_new_owners(kind, data, objects) if isinstance(data, dict) else {},
                note=_optional_text(entry.get("note"), 2000),
                # Missing in an archive from before #1458
                origin=_origin(entry.get("origin")),
            )
        )


def _origin(value: object) -> EventOrigin | None:
    """Reads where a change was made.

    :param value: Value of the archive.
    :return: The origin, ``None`` for a missing or unknown one.
    """
    return next((each for each in EventOrigin if each.value == value), None)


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
