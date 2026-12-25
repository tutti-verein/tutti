# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reads the books of an account export (#706): rows, references, bank data and files.

The archive is untrusted. Every value is read by the type of its column, every reference has to lead
to a row of the same file, and what refers to another module is looked up in what the import
created: nothing can point into another club. ``transfer_import.py`` writes what is read here.
"""

import json
import uuid
from collections.abc import Iterable
from datetime import date, datetime
from typing import Any

from sqlalchemy import Column, select
from sqlalchemy.orm import Session

from tutti import data_crypto
from tutti.config import Settings
from tutti.file_cleanup import delete_after_rollback
from tutti.filestore import file_store
from tutti.groups.transfer_kinds import ImportedGroup, Objects
from tutti.groups.transfer_rows import batches, read_value, target_of
from tutti.i18n import _
from tutti.iban import iban_hint, normalize_iban, valid_iban
from tutti.models import (
    AccountingBankRule,
    AccountingBankTransaction,
    AccountingDocument,
    AccountingExpensePayment,
    AccountingMoneyAccount,
)
from tutti.modules.buchhaltung.documents import STATEMENT_TYPES
from tutti.modules.buchhaltung.transfer_tables import (
    BOOKS_VERSION,
    FOLDERS,
    IBAN,
    columns,
    models,
)
from tutti.modules.mitglieder.history import PERSON_KIND
from tutti.project_links.kinds import PROJECT_KIND
from tutti.purchase import PurchaseError, clean_filename, receipt_type
from tutti.storage import accounting_document_key

Row = dict[str, Any]
MAX_BANK_NUMBER = 64


class NewerBooksError(ValueError):
    """The file was written by a newer Tutti and holds something this one does not know."""


class KnownBooksError(ValueError):
    """The same books are on this installation already."""


def _parents_first(rows: list[Row], reference: str) -> list[Row]:
    """Orders rows that refer to others of the same table.

    :param rows: The rows with their ids.
    :param reference: Column that names the other row.
    :return: The rows, each one after the one it names.
    :raises ValueError: When they refer to each other in a circle.
    """
    children: dict[uuid.UUID | None, list[Row]] = {}
    for row in rows:
        children.setdefault(row[reference], []).append(row)
    result = children.get(None, [])
    # Grows while it is read: behind every row come those that name it
    for row in result:
        result += children.get(row["id"], [])
    if len(result) != len(rows):
        raise ValueError(reference)
    return result


class BooksImport:
    """The import of one set of books."""

    def __init__(
        self,
        db: Session,
        entry: ImportedGroup,
        imported: Iterable[ImportedGroup],
        objects: Objects,
        notes: list[str],
    ) -> None:
        """Opens the file.

        :param db: Database session.
        :param entry: The group the books came with.
        :param imported: All groups of the account.
        :param objects: New ids of what other modules created.
        :param notes: Collects what could not be taken over.
        :raises ValueError: When the file is missing or no JSON.
        :raises NewerBooksError: When a newer Tutti wrote it, also when it has a table more.
        """
        self.db, self.notes, self.objects = db, notes, objects
        self.settings: Settings = entry.state.settings
        self.reader = entry.state.reader
        self.group = entry.group
        self.account_id = entry.group.account_id
        self.slugs = {each.slug: each.group.id for each in imported}
        content = self.reader.read(str(entry.data["books"]))
        if content is None:
            raise ValueError("no file")
        self.data = json.loads(content)
        if type(self.data["version"]) is not int:
            raise ValueError("version")
        if self.data["version"] > BOOKS_VERSION:
            raise NewerBooksError
        if not set(self.data["tables"]) <= {each.__tablename__ for each in models()}:  # type: ignore[attr-defined]
            raise NewerBooksError
        self.origin = uuid.UUID(self.data["account_id"])
        self.exported_at = datetime.fromisoformat(self.data["exported_at"])
        self.rows: dict[type, list[Row]] = {}
        # Ids of the file by table: what a reference may lead to
        self.ids: dict[str, set[uuid.UUID]] = {}
        self.locked_banks, self.intact = False, True
        # Key of the receipt by claim, as id of the file
        self.claim_keys: dict[str, str] = {}
        # Key, checksum and first bytes of a file in another module, read once however often named
        self.shared: dict[tuple[str, str], tuple[str, str, bytes] | None] = {}
        self.seq = 0

    # -- rows

    def _reference(self, column: Column[Any], table: str, value: Any) -> Any:
        """Follows a reference to its row in the new account.

        :param column: The column.
        :param table: The table it refers to.
        :param value: Value in the file.
        :return: Id in the new account, ``None`` for what is not taken over or does not exist.
        :raises ValueError: For a row of the books that is not in the file.
        """
        if value is None or table == "users":
            return None
        if table == "groups":
            return self.slugs.get(str(value))
        if table == "planning_projects":
            return self.objects.get((PROJECT_KIND, str(value)))
        if table == "register_people":
            # A donor keeps name and address in the own row when the card index did not come
            return self.objects.get((PERSON_KIND, str(value)))
        found = read_value(column, value)
        if found not in self.ids.get(table, set()):
            raise ValueError(column.name)
        return found

    def read(self, model: type) -> list[Row]:
        """Reads the rows of a table and remembers their ids.

        :param model: The model.
        :return: The rows with the names of the database columns and the new account.
        :raises NewerBooksError: For a column this Tutti does not know.
        :raises ValueError: For a broken value.
        """
        known, name = columns(model), model.__tablename__  # type: ignore[attr-defined]
        table = self.data["tables"].get(name) or {"columns": [], "rows": []}
        given = table["columns"]
        if len(set(given)) != len(given):
            raise ValueError(name)
        if not set(given) <= set(known):
            raise NewerBooksError
        targets = {each: target_of(known[each]) for each in given}
        # References within the table are checked once all its rows are known
        own = [each for each in given if targets[each] == name]
        rows = []
        for values in table["rows"]:
            row: Row = {"account_id": self.account_id}
            for each, value in zip(given, values, strict=True):
                if each == IBAN:
                    row[IBAN] = value
                elif targets[each] and each not in own:
                    row[each] = self._reference(known[each], targets[each], value)
                else:
                    row[each] = read_value(known[each], value)
            rows.append(row)
        if "id" in known:
            self.ids[name] = {row["id"] for row in rows}
            if len(self.ids[name]) != len(rows):
                raise ValueError(name)
        for each in own:
            if any(row[each] is not None and row[each] not in self.ids[name] for row in rows):
                raise ValueError(each)
            rows = _parents_first(rows, each)
        return rows

    def check_new(self, model: type) -> None:
        """Makes sure that this installation has none of the rows.

        :param model: The model.
        :raises KnownBooksError: When it has one.
        """
        ids = sorted(self.ids.get(model.__tablename__, ()))  # type: ignore[attr-defined]
        for part in batches(ids):
            if self.db.scalar(select(model.id).where(model.id.in_(part)).limit(1)):  # type: ignore[attr-defined]
                raise KnownBooksError

    # -- bank data

    def bank_data(self, model: type, row: Row) -> None:
        """Encrypts the IBAN of a row with the key of this installation.

        :param model: The model.
        :param row: The row, ``iban`` becomes ``iban_token`` and the hint is written anew.
        """
        raw = row.pop(IBAN, None)
        iban = normalize_iban(raw) if isinstance(raw, str) else ""
        # The bank decides what it writes about the other side of a transaction
        checked = model is not AccountingBankTransaction
        fits = valid_iban(iban) if checked else len(iban) <= MAX_BANK_NUMBER and "\0" not in iban
        row["iban_token"] = ""
        if iban and fits:
            if data_crypto.available(self.settings):
                row["iban_token"] = data_crypto.encrypt(self.settings, iban)
                row["iban_hint"] = iban_hint(iban)
                return
            self.locked_banks = True
        if model in (AccountingMoneyAccount, AccountingBankRule, AccountingExpensePayment):
            # Without the number the hint would promise one
            row["iban_hint"] = ""

    # -- files

    def _path(self, model: type, row: Row) -> str:
        """Finds the file of a row in the archive.

        :param model: The model.
        :param row: The row.
        :return: Path in the archive, empty without one.
        """
        entry = self.data["files"].get(FOLDERS[model], {}).get(str(row["id"])) or {}
        return str(entry.get("path") or "")

    def store(self, key: str, content: bytes) -> None:
        """Writes a file that goes again when the import fails.

        :param key: Key in the file store.
        :param content: The content.
        """
        store = file_store(self.settings)
        delete_after_rollback(self.db, store, [key])
        store.write_bytes(key, content)

    def file(self, model: type, row: Row, day: date) -> bool:
        """Takes over the file of a row; one that is missing leaves the row without it.

        :param model: The model.
        :param row: The row, gets the new key and the size.
        :param day: Day the file is filed under.
        :return: Whether there is a file.
        """
        path = self._path(model, row)
        if not path:
            self.notes.append(
                _("Eine Datei der Buchhaltung fehlte schon beim Export: {name}").format(
                    name=row.get("filename") or FOLDERS[model]
                )
            )
        content = self.reader.read(path, row.get("sha256")) if path else None
        # Only the books themselves keep statements of the bank
        declared = row["content_type"] if model is AccountingDocument else ""
        kind, suffix = media_type(content or b"", declared)
        if "content_type" in row:
            row["content_type"] = kind
        if "filename" in row:
            row["filename"] = clean_filename(row["filename"], suffix)
        key = accounting_document_key(self.account_id, day.year, f"{uuid.uuid4()}{suffix}")
        row["storage_key"] = key
        if content is None:
            return False
        row["size"] = len(content)
        self.store(key, content)
        return True


def media_type(content: bytes, declared: str) -> tuple[str, str]:
    """Decides what a file is; the name and the type of an archive are only claims.

    :param content: The file.
    :param declared: Media type in the export, empty where only a receipt can be.
    :return: Media type and suffix. The browser shows a PDF or a picture, all else is a download.
    """
    try:
        return receipt_type(content[:16])
    except PurchaseError:
        pass
    for suffix, media_type in STATEMENT_TYPES.items():
        if media_type == declared:
            return media_type, f".{suffix}"
    return "application/octet-stream", ""
