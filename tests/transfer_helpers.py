# SPDX-License-Identifier: AGPL-3.0-or-later
"""Helpers for the tests of the books in the account export and import (#706)."""

import json
import uuid
import zipfile
from collections.abc import Callable
from dataclasses import fields, is_dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import delete
from sqlalchemy.orm import Session

from tests.factories import make_user
from tests.test_accounts import exported_archive
from tutti.config import Settings
from tutti.db import SETTINGS
from tutti.groups.account_deletion import ACCOUNTING_MODELS
from tutti.groups.retention import allow_deletion, forbid_deletion
from tutti.models import Account, AccountingBooks
from tutti.models.base import Base


def forget_books(db: Session, account_id: uuid.UUID) -> None:
    """Deletes the books of an account, as if they had been on another installation.

    :param db: Database session of the test.
    :param account_id: The account.
    """
    allow_deletion(db)
    # The main books come with every account, also on another installation
    for model in (each for each in ACCOUNTING_MODELS if each is not AccountingBooks):
        db.execute(
            delete(model)
            .where(model.account_id == account_id)
            .execution_options(synchronize_session=False)
        )
    forbid_deletion(db)
    db.commit()
    db.expunge_all()


def export_and_forget(db: Session, settings: Settings, account_id: uuid.UUID) -> Path:
    """Exports an account and deletes its books.

    :param db: Database session of the test.
    :param settings: Settings with the data directory.
    :param account_id: The account.
    :return: Path of the ZIP.
    """
    db.info[SETTINGS] = settings
    account = db.get_one(Account, account_id)
    if not account.owners:
        account.owners.append(make_user(db, "Besitzerin"))
    archive = exported_archive(db, settings, account)
    forget_books(db, account_id)
    return archive


def books_path(archive: zipfile.ZipFile) -> str:
    """Finds the file of the books in an export.

    :param archive: The opened ZIP.
    :return: Path of the entry.
    """
    return next(name for name in archive.namelist() if name.endswith("/buchhaltung.json"))


def books_of(path: Path) -> dict[str, Any]:
    """Reads the books in an export.

    :param path: Path of the ZIP.
    :return: The content of ``buchhaltung.json``.
    """
    with zipfile.ZipFile(path) as archive:
        return json.loads(archive.read(books_path(archive)))


def changed(
    path: Path,
    edit: Callable[[dict[str, Any]], Any],
    without: str = "",
    account: Callable[[dict[str, Any]], Any] | None = None,
) -> Path:
    """Copies an export with other books in it.

    :param path: Path of the ZIP.
    :param edit: Changes the content of ``buchhaltung.json``.
    :param without: Entry to leave out.
    :param account: Changes the content of ``export.json``.
    :return: Path of the copy.
    """
    target = path.with_name(f"{uuid.uuid4()}.zip")
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(target, "w") as copy:
        name = books_path(source)
        for entry in source.namelist():
            if entry == without:
                continue
            content = source.read(entry)
            change = {name: edit, "export.json": account}.get(entry)
            if change is not None:
                data = json.loads(content)
                change(data)
                content = json.dumps(data).encode()
            copy.writestr(entry, content)
    return target


def set_value(data: dict[str, Any], table: str, column: str, value: Any, row: int = 0) -> None:
    """Changes a value of a table in the books of an export.

    :param data: The content of ``buchhaltung.json``.
    :param table: Name of the table.
    :param column: Name of the column.
    :param value: The new value.
    :param row: Number of the row.
    """
    given = data["tables"][table]
    given["rows"][row][given["columns"].index(column)] = value


def values_of(data: dict[str, Any], table: str) -> list[dict[str, Any]]:
    """Reads a table of the books in an export.

    :param data: The content of ``buchhaltung.json``.
    :param table: Name of the table.
    :return: Its rows by column.
    """
    given = data["tables"][table]
    return [dict(zip(given["columns"], row, strict=True)) for row in given["rows"]]


def plain(value: Any) -> Any:
    """Turns a report into something two sets of books can be compared by.

    :param value: A report, a part of it or a value.
    :return: Dicts and lists, with the id in place of a database object.
    """
    if isinstance(value, Base):
        return str(getattr(value, "id", value.__tablename__))
    if is_dataclass(value) and not isinstance(value, type):
        return {field.name: plain(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, dict):
        return {str(plain(key)): plain(each) for key, each in value.items()}
    if isinstance(value, list | tuple | set):
        return [plain(each) for each in value]
    return value


def differences(before: dict[str, Any], after: dict[str, Any]) -> set[str]:
    """Compares two sets of books, both as the export writes them.

    :param before: The books that were exported.
    :param after: The books of the new account.
    :return: ``table.column`` of every column whose values are not the same, ``table`` alone when
        the number of rows differs.
    """
    found = set()
    for table in before["tables"]:
        old, new = values_of(before, table), values_of(after, table)
        if table == "accounting_audit_log":
            # The import adds a row about itself
            new = [row for row in new if row["action"] != "imported"]
        if len(old) != len(new):
            found.add(table)
            continue
        found |= {
            f"{table}.{column}"
            for was, now in zip(old, new, strict=True)
            for column in was
            if was[column] != now[column]
        }
    return found
