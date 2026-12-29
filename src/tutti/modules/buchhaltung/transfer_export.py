# SPDX-License-Identifier: AGPL-3.0-or-later
"""Writes the books into the account export (#706), see ``transfer.py``.

``buchhaltung.json`` holds every table of the books as columns and rows, with the ids they have
here: the audit log and the checksums of locked entries name them, so the import keeps them. Groups
are named by their slug, users by their id with a list of names beside it. The IBANs are in clear
text, because the key they are encrypted with stays on this installation; the export is for the
owners of the account only. The files of the receipts lie where the tables of the export expect
them, each once.

The rows are read under the lock of the books, so nobody books in between. The lock is given back
right after, copying the files may take minutes.
"""

import json
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti import data_crypto
from tutti.config import Settings
from tutti.data_crypto import DataLockedError
from tutti.db import settings_of
from tutti.groups.table_helpers import stored_file_path
from tutti.groups.transfer_kinds import ArchiveWriter
from tutti.groups.transfer_rows import target_of
from tutti.history.service import jsonable
from tutti.models import (
    AccountingAudit,
    AccountingAuditLog,
    AccountingDocument,
    AccountingDonationReceipt,
    AccountingDonationSettings,
    AccountingExpenseClaim,
    AccountingSettings,
    AccountModuleGroup,
    Group,
    PlanningCashLine,
    PlanningCashRegister,
    User,
)
from tutti.models.base import utc_now
from tutti.modules.buchhaltung.access import MODULE_KEY
from tutti.modules.buchhaltung.audit_report import file_name
from tutti.modules.buchhaltung.books import account_of
from tutti.modules.buchhaltung.documents import document_file_key
from tutti.modules.buchhaltung.setup import lock_books
from tutti.modules.buchhaltung.transfer_tables import (
    BOOKS_FILE,
    BOOKS_VERSION,
    FOLDERS,
    IBAN,
    SIGNATURE,
    columns,
    models,
)


def _leader_id(db: Session, books_id: uuid.UUID) -> uuid.UUID | None:
    """Finds the group that leads the books, whether or not it has them switched on.

    :param db: Database session.
    :param books_id: The books.
    :return: Id of the group, ``None`` while there is none.
    """
    return db.scalar(
        select(AccountModuleGroup.group_id).where(
            AccountModuleGroup.books_id == books_id,
            AccountModuleGroup.module_key == MODULE_KEY,
        )
    )


def leads(db: Session, group: Group) -> bool:
    """Tells whether a group leads the books of its account.

    :param db: Database session.
    :param group: The group.
    :return: Whether it does.
    """
    return _leader_id(db, group.books_id) == group.id


def carries(db: Session, group: Group, leading: bool) -> bool:
    """Tells whether the books are exported with a group.

    :param db: Database session.
    :param group: The group.
    :param leading: Whether it leads them.
    :return: ``True`` for the leading group and, when that has left the account, for the first one.
    """
    if db.get(AccountingSettings, group.books_id) is None:
        return False
    if leading or _leader_id(db, group.books_id) is not None:
        return leading
    first = select(Group.id).where(Group.books_id == group.books_id)
    return db.scalar(first.order_by(Group.name, Group.id).limit(1)) == group.id


def _clear(settings: Settings, token: str) -> str | None:
    """Decrypts an IBAN for the export.

    :param settings: Settings with the key.
    :param token: The stored token.
    :return: The IBAN, ``None`` without one or when no key fits.
    """
    if not token:
        return None
    try:
        return data_crypto.decrypt(settings, token)
    except DataLockedError:
        return None


def _table(
    db: Session, settings: Settings, model: type, books_id: uuid.UUID, slugs: dict[Any, str]
) -> dict[str, Any]:
    """Reads a table of the books.

    :param db: Database session with the books locked.
    :param settings: Settings with the key of the bank data.
    :param model: The model.
    :param books_id: The books.
    :param slugs: Slug by id of the groups of the account.
    :return: ``columns`` with their names and ``rows`` with the values in that order.
    """
    found, table = columns(model), model.__table__  # type: ignore[attr-defined]
    order = table.c.seq if model is AccountingAuditLog else tuple(table.primary_key.columns)
    query = select(*found.values()).where(table.c.books_id == books_id)
    query = query.order_by(*order) if isinstance(order, tuple) else query.order_by(order)
    names = list(found)
    grouped = {name for name, column in found.items() if target_of(column) == "groups"}

    def shown(name: str, value: Any) -> Any:
        if name == IBAN:
            return _clear(settings, value)
        if name in grouped:
            return slugs.get(value)
        if name == "origin_account_id":
            return str(value or books_id)
        return jsonable(value)

    return {
        "columns": names,
        "rows": [
            [shown(name, value) for name, value in zip(names, row, strict=True)]
            for row in db.execute(query)
        ],
    }


def _people(db: Session, tables: dict[str, dict[str, Any]]) -> dict[str, str]:
    """Names the users the rows refer to.

    :param db: Database session.
    :param tables: The tables of the books.
    :return: Name by id.
    """
    ids: set[str] = set()
    for model in models():
        table = tables[model.__tablename__]  # type: ignore[attr-defined]
        places = [
            table["columns"].index(name)
            for name, column in columns(model).items()
            if target_of(column) == "users"
        ]
        ids |= {row[place] for row in table["rows"] for place in places if row[place]}
    return {
        str(user_id): name
        for user_id, name in db.execute(
            select(User.id, User.display_name).where(User.id.in_(sorted(ids)))
        )
    }


def _registers(db: Session, books_id: uuid.UUID) -> dict[str, dict[str, str]]:
    """Notes what the cash registers of the projects name in the books.

    :param db: Database session.
    :param books_id: The books.
    :return: Money account by register and ledger account by kind of income, as ids.
    """
    register, line = PlanningCashRegister, PlanningCashLine
    groups = select(Group.id).where(Group.books_id == books_id)
    return {
        "money_accounts": {
            str(key): str(value)
            for key, value in db.execute(
                select(register.id, register.money_account_id).where(
                    register.group_id.in_(groups), register.money_account_id.is_not(None)
                )
            )
        },
        "ledger_accounts": {
            str(key): str(value)
            for key, value in db.execute(
                select(line.id, line.ledger_account_id).where(
                    line.group_id.in_(groups), line.ledger_account_id.is_not(None)
                )
            )
        },
    }


def books_data(db: Session, settings: Settings, books_id: uuid.UUID) -> dict[str, Any]:
    """Reads the books of an account as they are at one moment.

    :param db: Database session.
    :param settings: Settings with the key of the bank data.
    :param books_id: The books.
    :return: JSON-compatible content of ``buchhaltung.json``, still without the files.
    """
    # Every group of the account: one that has other books by now is still named by what it booked
    slugs = {
        group_id: slug
        for group_id, slug in db.execute(
            select(Group.id, Group.slug).where(Group.account_id == account_of(db, books_id))
        ).tuples()
    }
    # Going back to the savepoint gives the lock back, only reading happened since
    moment = db.begin_nested()
    try:
        lock_books(db, books_id)
        tables = {
            model.__tablename__: _table(db, settings, model, books_id, slugs)  # type: ignore[attr-defined]
            for model in models()
        }
        return {
            "version": BOOKS_VERSION,
            "exported_at": utc_now().isoformat(),
            "account_id": str(books_id),
            "tables": tables,
            "people": _people(db, tables),
            "cash_registers": _registers(db, books_id),
        }
    finally:
        moment.rollback()


def _file_of(row: Any) -> tuple[str | None, str]:
    """Names the file of a row.

    :param row: Claim, receipt, donation receipt or audit.
    :return: Key in the file store and name in the archive.
    """
    if isinstance(row, AccountingDocument):
        return document_file_key(row), row.filename
    if isinstance(row, AccountingExpenseClaim):
        return row.storage_key, row.filename
    if isinstance(row, AccountingDonationReceipt):
        return row.storage_key, f"{row.label}.pdf"
    assert isinstance(row, AccountingAudit)
    return row.storage_key, file_name(row)


def write_books(db: Session, group: Group, writer: ArchiveWriter) -> str:
    """Writes the books of the account of a group with all their files.

    :param db: Database session.
    :param group: The group they are exported with.
    :param writer: Writes into the archive.
    :return: Path of ``buchhaltung.json``.
    """
    books_id = group.books_id
    data = books_data(db, settings_of(db), books_id)
    files: dict[str, dict[str, Any]] = {}
    for model, folder in FOLDERS.items():
        files[folder] = {}
        table = data["tables"][model.__tablename__]  # type: ignore[attr-defined]
        known = {row[table["columns"].index("id")] for row in table["rows"]}
        for row in db.scalars(select(model).where(model.books_id == books_id)):  # type: ignore[attr-defined]
            key, name = _file_of(row)
            if not key or str(row.id) not in known:
                continue
            path = writer.add(key, name, stored_file_path(MODULE_KEY, folder, row.id, name))
            files[folder][str(row.id)] = {"path": path}
            if isinstance(row, AccountingDocument):
                # A file of another module, the import looks for it there first
                files[folder][str(row.id)]["shared"] = row.storage_key is None
    donations = db.get(AccountingDonationSettings, books_id)
    if donations is not None and donations.signature_key:
        files[SIGNATURE] = {"path": writer.add(donations.signature_key, "unterschrift.png")}
    data["files"] = files
    return writer.write(BOOKS_FILE, json.dumps(data, ensure_ascii=False).encode())
