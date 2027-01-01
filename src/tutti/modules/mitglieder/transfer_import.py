# SPDX-License-Identifier: AGPL-3.0-or-later
"""Restores the card index of an account from an export (#1042), see ``transfer.py``.

Every row gets a new id, so a copy can live beside the original. The archive is untrusted: every
value is read by the type of its column, and a reference only leads to a row of the same file or to
what the import created, never into another club. Logins are not taken over; the people have to be
linked again, their memberships follow then. It is all or nothing: a card index without some of its
people or periods would be wrong without anybody noticing, so whatever does not fit leaves it out
with a note and the rest of the account is imported.

Rows are written with bulk statements, so neither notices nor events react and the import numbers
the people for the offline sync itself.
"""

import json
import logging
import traceback
import uuid
from collections.abc import Callable, Iterable
from decimal import InvalidOperation
from typing import Any

from sqlalchemy import Column, delete, insert, select, update
from sqlalchemy.exc import DataError, IntegrityError, ProgrammingError, StatementError
from sqlalchemy.orm import Session

from tutti import data_crypto
from tutti.attachment_files import AttachmentFileError, prepare_file
from tutti.avatars import prepare_upload
from tutti.clock import today
from tutti.config import Settings
from tutti.file_cleanup import delete_after_rollback
from tutti.filestore import file_store
from tutti.groups.transfer_kinds import ImportedGroup, Objects
from tutti.groups.transfer_rows import BOOKS_KIND, batches, read_value, target_of
from tutti.i18n import _
from tutti.iban import iban_hint, normalize_iban, valid_iban
from tutti.models import (
    Account,
    AttachmentKind,
    FeeRunStatus,
    GroupRole,
    Instrument,
    PlanningPerson,
    RegisterBankAccount,
    RegisterCreditor,
    RegisterFeeRun,
    RegisterField,
    RegisterFieldValue,
    RegisterInstrument,
    RegisterOwnList,
    RegisterPerson,
    RegisterPersonHonour,
    RegisterPersonQualification,
    RegisterSettings,
    RegisterValue,
    ValueKind,
)
from tutti.modules import module_enabled
from tutti.modules.mitglieder.access import MODULE_KEY
from tutti.modules.mitglieder.erasure import DECEASED_MONTHS, LEFT_MONTHS
from tutti.modules.mitglieder.fee_accounting import FEE_RUN_KIND
from tutti.modules.mitglieder.fields import normalise
from tutti.modules.mitglieder.history import PERSON_KIND
from tutti.modules.mitglieder.honours import certificate_key
from tutti.modules.mitglieder.joining_form import imported_form
from tutti.modules.mitglieder.own_lists import MAX_AGE, SORTS
from tutti.modules.mitglieder.photos import photo_key_for
from tutti.modules.mitglieder.qualifications import proof_key
from tutti.modules.mitglieder.register import default_meaning
from tutti.modules.mitglieder.reopened import reopen_account
from tutti.modules.mitglieder.transfer_tables import (
    FOLDERS,
    IBAN,
    MODELS,
    REGISTER_VERSION,
    VALUE_KINDS,
    columns,
)
from tutti.storage import RejectedUploadError

logger = logging.getLogger(__name__)

Row = dict[str, Any]
# Kind the organisation gives the people of its card index of helpers in ``objects``
HELPER_KIND = "organisation.person"
# The card index takes every date, a club may note who joined long ago
YEARS = range(1, 10_000)
# What a broken file or value raises while it is read or written
BROKEN = (
    ValueError,
    TypeError,
    KeyError,
    IndexError,
    AttributeError,
    OverflowError,
    RecursionError,
    InvalidOperation,
    DataError,
    IntegrityError,
    ProgrammingError,
    StatementError,
)


class NewerRegisterError(ValueError):
    """The file was written by a newer Tutti and holds something this one does not know."""


class RegisterImport:
    """The import of one card index."""

    def __init__(
        self,
        db: Session,
        entry: ImportedGroup,
        imported: Iterable[ImportedGroup],
        objects: Objects,
    ) -> None:
        """Opens the file.

        :param db: Database session.
        :param entry: The group the card index came with.
        :param imported: All groups of the account.
        :param objects: New ids of what other modules created.
        :raises ValueError: When the file is missing or no JSON.
        :raises NewerRegisterError: When a newer Tutti wrote it, also when it has a table more.
        """
        self.db, self.objects = db, objects
        self.settings: Settings = entry.state.settings
        self.reader = entry.state.reader
        self.account_id = entry.group.account_id
        self.slugs = {each.slug: each.group.id for each in imported}
        content = self.reader.read(str(entry.data["register"]))
        if content is None:
            raise ValueError("no file")
        self.data = json.loads(content)
        if type(self.data["version"]) is not int:
            raise ValueError("version")
        if self.data["version"] > REGISTER_VERSION:
            raise NewerRegisterError
        if not set(self.data["tables"]) <= {each.__tablename__ for each in MODELS}:  # type: ignore[attr-defined]
            raise NewerRegisterError
        self.logins = self.data["logins"]
        if type(self.logins) is not int:
            raise ValueError("logins")
        # New id by id in the file, by table: what a reference may lead to
        self.ids: dict[str, dict[str, uuid.UUID]] = {}
        # List of each value by its new id
        self.kinds: dict[uuid.UUID, ValueKind] = {}
        self.roles = self._roles()
        self.instruments = self._instruments()
        # Custom fields by their new id, they decide which values they take
        self.fields: dict[uuid.UUID, RegisterField] = {}
        # Whether the export is older than the meaning of a status (#1066)
        self.before_meaning = False
        self.locked_banks = False
        self.lost_banks = 0
        self.lost_roles: set[str] = set()
        self.lost_instruments: set[str] = set()
        self.lost_files = 0
        # Titles of the runs whose file the bank may not have yet
        self.runs_without_file: list[str] = []

    def _roles(self) -> dict[str, uuid.UUID]:
        """Finds the standard roles functions give; roles of their own are not imported.

        :return: New id by id in the file.
        """
        found = {
            (role.group_id, role.key): role.id
            for role in self.db.scalars(
                select(GroupRole).where(
                    GroupRole.group_id.in_(self.slugs.values()), GroupRole.key.is_not(None)
                )
            )
        }
        named = {
            old: found.get((self.slugs.get(str(role["group"])), role["key"]))
            for old, role in self.data["roles"].items()
        }
        return {old: new for old, new in named.items() if new is not None}

    def _instruments(self) -> dict[str, uuid.UUID]:
        """Finds the instruments of this installation by name, as the score archive does.

        :return: Id here by id in the file.
        """
        names = {str(name) for name in self.data["instruments"].values()}
        known = {
            name: key
            for part in batches(sorted(names))
            for key, name in self.db.execute(
                select(Instrument.id, Instrument.name).where(Instrument.name.in_(part))
            )
        }
        return {
            old: known[str(name)]
            for old, name in self.data["instruments"].items()
            if str(name) in known
        }

    # -- rows

    def _reference(self, model: type, column: Column[Any], value: Any) -> uuid.UUID | None:
        """Follows a reference to its row in the new account.

        :param model: The model of the row.
        :param column: The column.
        :param value: Value in the file.
        :return: Id in the new account, ``None`` for a group, role or instrument that is not here.
        :raises ValueError: For a row that is not in the file, or a value of another list.
        :raises KeyError: For books that are not in the export.
        """
        if value is None:
            return None
        table = target_of(column)
        if table == "groups":
            return self.slugs.get(str(value))
        if table == "roles":
            return self.roles.get(str(value))
        if table == "accounting_books":
            return self.objects[(BOOKS_KIND, str(value))]
        if table == "instruments":
            found = self.instruments.get(str(value))
            if found is None:
                self.lost_instruments.add(str(self.data["instruments"][value]))
            return found
        found = self.ids.get(table, {}).get(str(value))
        wanted = VALUE_KINDS.get((model, column.name))
        if found is None or (wanted is not None and self.kinds.get(found) is not wanted):
            raise ValueError(column.name)
        return found

    def read(self, model: type) -> list[Row]:
        """Reads the rows of a table and gives them new ids.

        :param model: The model.
        :return: The rows with the names of the database columns.
        :raises NewerRegisterError: For a column this Tutti does not know.
        :raises ValueError: For a broken value.
        """
        known, name = columns(model), model.__tablename__  # type: ignore[attr-defined]
        table = self.data["tables"].get(name) or {"columns": [], "rows": []}
        given = table["columns"]
        if len(set(given)) != len(given):
            raise ValueError(name)
        if not set(given) <= set(known):
            raise NewerRegisterError
        references = {each for each in given if target_of(known[each])}
        whole = "account_id" in model.__table__.c  # type: ignore[attr-defined]
        ids = self.ids.setdefault(name, {})
        rows = []
        for values in table["rows"]:
            row: Row = {"account_id": self.account_id} if whole else {}
            for each, value in zip(given, values, strict=True):
                if each == IBAN:
                    row[IBAN] = value
                elif each in references:
                    row[each] = self._reference(model, known[each], value)
                else:
                    row[each] = read_value(known[each], value, YEARS)
            if "id" in known:
                if str(row["id"]) in ids:
                    raise ValueError(name)
                new = ids[str(row["id"])] = uuid.uuid4()
                row["id"] = new
            if model is RegisterValue:
                self.kinds[row["id"]] = row["kind"]
                if "meaning" not in given:
                    # Exported before the meaning was kept apart from the name (#1066)
                    row["meaning"] = default_meaning(row["kind"], row["name"])
                    self.before_meaning = True
                if row.get("role_id") is None and dict(zip(given, values, strict=True)).get(
                    "role_id"
                ):
                    self.lost_roles.add(row["name"])
            rows.append(row)
        return rows

    def field_values(self, rows: list[Row]) -> None:
        """Checks the values of the custom fields by the kind of their field, as the form does.

        :param rows: The rows, get the stored notation of their value.
        :raises ValueError: For a value its field does not take.
        """
        for row in rows:
            value = normalise(self.fields[row["field_id"]], row["value"])
            if value is None:
                raise ValueError("value")
            row["value"] = value

    def bank_data(self, row: Row) -> None:
        """Encrypts the IBAN of a person or a legal entity with the key of this installation.

        :param row: The row, ``iban`` becomes ``iban_token`` and the hint is written anew.
        """
        raw, hint = row.pop(IBAN, None), row.get("iban_hint")
        iban = normalize_iban(raw) if isinstance(raw, str) else ""
        row["iban_token"], row["iban_hint"] = "", ""
        if not iban or not valid_iban(iban):
            # The old installation had one, but could not read it any more
            self.lost_banks += bool(iban or hint)
            return
        if data_crypto.available(self.settings):
            row["iban_token"] = data_crypto.encrypt(self.settings, iban)
            row["iban_hint"] = iban_hint(iban)
        else:
            self.locked_banks = True

    # -- files

    def files(self, model: type, rows: list[Row], old_ids: dict[uuid.UUID, str]) -> None:
        """Takes over the files of a table; one that is missing or unusable leaves the row without.

        :param model: The model.
        :param rows: The rows, get the new key, the size and the type.
        :param old_ids: Id in the file by new id.
        """
        store = file_store(self.settings)
        paths = self.data["files"][FOLDERS[model]]
        for row in rows:
            path = paths.get(old_ids[row["id"]])
            row.update(NO_FILE[model])
            if path is None:
                continue
            content = self.reader.read(str(path)) if path else None
            try:
                key, prepared, values = PREPARE[model](row, content or b"")
            except (RejectedUploadError, AttachmentFileError):
                self.lost_files += 1
                continue
            delete_after_rollback(self.db, store, [key])
            store.write_bytes(key, prepared)
            row.update(values)


# What the columns of a file hold without one
NO_FILE: dict[type, Row] = {
    RegisterPerson: {"photo_key": None, "photo_size_bytes": 0},
    RegisterPersonHonour: {
        "certificate_key": None,
        "certificate_type": "",
        "certificate_size_bytes": 0,
    },
    RegisterPersonQualification: {"proof_key": None, "proof_type": "", "proof_size_bytes": 0},
}


def _photo(row: Row, content: bytes) -> tuple[str, bytes, Row]:
    """Prepares a portrait like an upload.

    :param row: The person.
    :param content: The file.
    :return: Key in the file store, the bytes for it and the columns of the row.
    :raises RejectedUploadError: For no usable picture.
    """
    prepared, picture_type = prepare_upload(content)
    key = photo_key_for(row["account_id"], row["id"], picture_type)
    return key, prepared, {"photo_key": key, "photo_size_bytes": len(prepared)}


def _document(model: type, name: str, key_of: Callable[[Any, str], str]) -> Callable[..., Any]:
    """Builds the step that prepares a certificate or proof like an upload.

    :param model: The model.
    :param name: Beginning of its columns, ``certificate`` or ``proof``.
    :param key_of: Builds the key in the file store from an entry and a suffix.
    :return: Takes a row and the file, returns key, bytes and columns; raises
        ``AttachmentFileError`` for neither a PDF nor a picture.
    """

    def prepare(row: Row, content: bytes) -> tuple[str, bytes, Row]:
        prepared = prepare_file(content, AttachmentKind.DOCUMENT)
        # Only carries the ids the key is made of, it never joins the session
        entry = model(id=row["id"], account_id=row["account_id"], person_id=row["person_id"])
        key = key_of(entry, prepared.suffix)
        return (
            key,
            prepared.content,
            {
                f"{name}_key": key,
                f"{name}_type": prepared.content_type,
                f"{name}_size_bytes": len(prepared.content),
            },
        )

    return prepare


PREPARE: dict[type, Callable[[Row, bytes], tuple[str, bytes, Row]]] = {
    RegisterPerson: _photo,
    RegisterPersonHonour: _document(RegisterPersonHonour, "certificate", certificate_key),
    RegisterPersonQualification: _document(RegisterPersonQualification, "proof", proof_key),
}


def _clear_prepared(db: Session, account_id: uuid.UUID, lists: bool) -> None:
    """Removes what switching the module on prepared in the new account, above all the value lists.

    :param db: Database session.
    :param account_id: The account.
    :param lists: Whether the value lists go too, because the file brings its own.
    """
    db.flush()
    for model in (RegisterPerson, RegisterValue) if lists else (RegisterPerson,):
        for row in db.scalars(select(model).where(model.account_id == account_id)):
            db.expunge(row)
        db.execute(
            delete(model)
            .where(model.account_id == account_id)
            .execution_options(synchronize_session=False)
        )


def _check_settings(rows: list[Row]) -> None:
    """Checks the retention periods, the overview of the card index counts with them.

    :param rows: The settings, at most one row.
    :raises ValueError: For a period the settings page would refuse.
    """
    for row in rows:
        left, deceased = row.get("retention_left_months"), row.get("retention_deceased_months")
        if left is not None and left not in LEFT_MONTHS:
            raise ValueError("retention_left_months")
        if deceased is not None and deceased not in DECEASED_MONTHS:
            raise ValueError("retention_deceased_months")


def _check_own_lists(rows: list[Row]) -> None:
    """Checks what a list of the club reckons with and the database does not check (#1439).

    :param rows: The lists. One that filters by an instrument this installation does not have keeps
        its name, so it says so and shows nobody.
    :raises ValueError: For an order or an age the form would refuse.
    """
    for row in rows:
        if row.get("sort", "name").removeprefix("-") not in SORTS:
            raise ValueError("sort")
        for key in ("age_from", "age_to"):
            if row.get(key) is not None and not 0 <= row[key] <= MAX_AGE:
                raise ValueError(key)


def _link_helpers(run: RegisterImport) -> None:
    """Links the helpers of the organisation to their person again.

    :param run: The import, its people are written.
    """
    people = run.ids[RegisterPerson.__tablename__]
    linked = {}
    for old, person in run.data["helpers"].items():
        helper = run.objects.get((HELPER_KIND, str(old)))
        if helper is not None and str(person) in people:
            linked[helper] = people[str(person)]
    for part in batches(list(linked)):
        for helper in run.db.scalars(select(PlanningPerson).where(PlanningPerson.id.in_(part))):
            helper.register_person_id = linked[helper.id]


def _restore(run: RegisterImport) -> None:
    """Writes the card index.

    :param run: The import.
    """
    db = run.db
    # A club that never filled its lists keeps the prepared ones
    values = run.data["tables"].get(RegisterValue.__tablename__) or {}
    _clear_prepared(db, run.account_id, lists=bool(values.get("rows")))
    for model in MODELS:
        rows = run.read(model)
        if model is RegisterInstrument:
            # An instrument this installation does not have, it gets a note
            rows = [row for row in rows if row["instrument_id"] is not None]
        if model is RegisterField:
            run.fields = {row["id"]: RegisterField(**row) for row in rows}
        if model is RegisterFieldValue:
            run.field_values(rows)
        if model is RegisterOwnList:
            _check_own_lists(rows)
        if model is RegisterSettings:
            _check_settings(rows)
        if model in (RegisterSettings, RegisterCreditor):
            for row in rows:
                # Missing in an export from before the form on paper (#1429)
                row["joining_form"] = imported_form(row.get("joining_form", {}))
        if model in (RegisterBankAccount, RegisterSettings, RegisterCreditor):
            for row in rows:
                run.bank_data(row)
        if model is RegisterFeeRun:
            run.runs_without_file = [
                row["title"]
                for row in rows
                if row["status"] is FeeRunStatus.CLOSED
                and row["debit_count"]
                and row["collect_on"] >= today()
            ]
        if model is RegisterPerson:
            for number, row in enumerate(rows, start=1):
                row["change_seq"] = number
            db.execute(
                update(Account)
                .where(Account.id == run.account_id)
                .values(register_change_seq=len(rows))
            )
        if model in FOLDERS:
            old_ids = {new: old for old, new in run.ids[model.__tablename__].items()}  # type: ignore[attr-defined]
            run.files(model, rows, old_ids)
        for part in batches(rows):
            db.execute(insert(model), part)
    if run.before_meaning:
        # Back then nobody took the mark of an erasure off a person who got new data (#1067)
        reopen_account(db, run.account_id)
    _link_helpers(run)
    db.flush()


def import_register(
    db: Session, imported: list[ImportedGroup], objects: Objects, notes: list[str]
) -> None:
    """Restores the card index of an account, or leaves it out with a note.

    :param db: Database session.
    :param imported: All groups of the account.
    :param objects: New ids of what other modules created; gets the people.
    :param notes: Collects what could not be taken over.
    """
    entry = next((each for each in imported if each.data.get("register")), None)
    if entry is None:
        if any(module_enabled(each.group, MODULE_KEY) for each in imported):
            notes.append(
                _(
                    "Der Export enthält keine Mitgliederkartei, er stammt aus einer älteren "
                    "Version von Tutti. Bitte aktualisiere dort und exportiere noch einmal."
                )
            )
        return
    try:
        with db.begin_nested():
            run = RegisterImport(db, entry, imported, objects)
            _restore(run)
    except NewerRegisterError:
        notes.append(
            _(
                "Die Mitgliederkartei stammt aus einer neueren Version von Tutti und wurde nicht "
                "übernommen. Bitte aktualisiere Tutti und importiere den Export noch einmal."
            )
        )
        return
    except BROKEN as error:
        # The message may hold personal data, so only kind and place of the error are logged
        place = traceback.extract_tb(error.__traceback__)[-1]
        logger.warning(
            "The card index of an import does not fit: %s in %s, line %s",
            type(error).__name__,
            place.name,
            place.lineno,
        )
        notes.append(_("Die Mitgliederkartei im Export ist beschädigt und wurde nicht übernommen."))
        return
    objects.update(
        {(PERSON_KIND, old): new for old, new in run.ids[RegisterPerson.__tablename__].items()}
        | {(FEE_RUN_KIND, old): new for old, new in run.ids[RegisterFeeRun.__tablename__].items()}
    )
    _tell(run, notes)


def _tell(run: RegisterImport, notes: list[str]) -> None:
    """Notes what of the card index did not come along.

    :param run: The finished import.
    :param notes: Gets the notes.
    """
    if run.logins:
        notes.append(
            _(
                "Mitglieder mit einer Anmeldung in der Kartei: {count}. Anmeldungen ziehen nicht "
                "mit um, verbinde sie auf dem Stammblatt neu oder mit einem Zugangslink."
            ).format(count=run.logins)
        )
    if run.locked_banks:
        notes.append(
            _(
                "Die Bankverbindungen der Mitglieder wurden nicht übernommen, weil auf dieser "
                "Installation DATA_ENCRYPTION_KEY fehlt."
            )
        )
    if run.lost_banks:
        notes.append(
            _(
                "Bankverbindungen, die schon im Export nicht lesbar waren: {count}. Bitte trage "
                "die IBAN neu ein."
            ).format(count=run.lost_banks)
        )
    if run.runs_without_file:
        notes.append(
            _(
                "Die Dateien für die Bank ziehen nicht mit um, damit niemand sie zweimal "
                "einreicht: {titles}. Reiche sie von der alten Installation aus ein oder nimm den "
                "Lauf hier zurück."
            ).format(titles=", ".join(run.runs_without_file))
        )
    if run.lost_roles:
        notes.append(
            _(
                "Funktionen, deren eigene Rolle nicht mit umzieht: {names}. Lege die Rolle neu an "
                "und wähle sie bei der Funktion aus."
            ).format(names=", ".join(sorted(run.lost_roles)))
        )
    if run.lost_instruments:
        notes.append(
            _("Instrumente der Mitglieder, die es hier nicht gibt: {names}.").format(
                names=", ".join(sorted(run.lost_instruments))
            )
        )
    if run.lost_files:
        notes.append(
            _(
                "Fotos, Urkunden oder Nachweise der Mitglieder, die fehlen oder nicht lesbar "
                "sind: {count}."
            ).format(count=run.lost_files)
        )
