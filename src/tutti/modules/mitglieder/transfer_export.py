# SPDX-License-Identifier: AGPL-3.0-or-later
"""Writes the card index into the account export (#1042), see ``transfer.py``.

``mitglieder.json`` holds every table as columns and rows with the ids they have here; the import
gives the rows new ones. Groups are named by their slug, roles and instruments by lists beside the
tables, because they are no part of the card index. Users stay behind, only how many people had a
login is noted. The IBANs are in clear text, because the key they are encrypted with stays on this
installation; the export is for the owners of the account only. The files lie where the tables of
the export expect them, each once.
"""

import json
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti import data_crypto
from tutti.data_crypto import DataLockedError
from tutti.db import settings_of
from tutti.groups.table_helpers import stored_file_path
from tutti.groups.transfer_kinds import ArchiveWriter
from tutti.groups.transfer_rows import target_of
from tutti.history.service import jsonable
from tutti.models import (
    Account,
    Group,
    GroupRole,
    Instrument,
    PlanningPerson,
    RegisterPerson,
    RegisterPersonHonour,
    RegisterPersonQualification,
    RegisterValue,
)
from tutti.models.base import utc_now
from tutti.modules import module_enabled
from tutti.modules.mitglieder.access import MODULE_KEY
from tutti.modules.mitglieder.table_export import archive_name
from tutti.modules.mitglieder.transfer_tables import (
    FOLDERS,
    IBAN,
    MODELS,
    REGISTER_FILE,
    REGISTER_VERSION,
    columns,
)


def carries(db: Session, group: Group) -> bool:
    """Tells whether the card index is exported with a group.

    :param db: Database session.
    :param group: The group.
    :return: ``True`` for the first group of an account that has a card index or uses the module.
    """
    groups = db.scalars(
        select(Group).where(Group.account_id == group.account_id).order_by(Group.name, Group.id)
    ).all()
    if groups[0].id != group.id:
        return False
    if any(module_enabled(each, MODULE_KEY) for each in groups):
        return True
    used = select(RegisterValue.id).where(RegisterValue.account_id == group.account_id)
    return db.scalar(used.limit(1)) is not None


def _clear(db: Session, token: str) -> str | None:
    """Decrypts an IBAN for the export.

    :param db: Database session, its settings hold the key.
    :param token: The stored token.
    :return: The IBAN, ``None`` without one or when no key fits.
    """
    if not token:
        return None
    try:
        return data_crypto.decrypt(settings_of(db), token)
    except DataLockedError:
        return None


def _table(
    db: Session, model: type, account_id: uuid.UUID, slugs: dict[Any, str]
) -> dict[str, Any]:
    """Reads a table of the card index.

    :param db: Database session.
    :param model: The model.
    :param account_id: The account.
    :param slugs: Slug by id of the groups of the account.
    :return: ``columns`` with their names and ``rows`` with the values in that order.
    """
    found, table = columns(model), model.__table__  # type: ignore[attr-defined]
    query = select(*found.values()).order_by(*table.primary_key.columns)
    if "account_id" in table.c:
        query = query.where(table.c.account_id == account_id)
    else:
        people = select(RegisterPerson.id).where(RegisterPerson.account_id == account_id)
        query = query.where(table.c.person_id.in_(people))
    names = list(found)
    grouped = {name for name, column in found.items() if target_of(column) == "groups"}

    def shown(name: str, value: Any) -> Any:
        if name == IBAN:
            return _clear(db, value)
        return slugs.get(value) if name in grouped else jsonable(value)

    return {
        "columns": names,
        "rows": [
            [shown(name, value) for name, value in zip(names, row, strict=True)]
            for row in db.execute(query)
        ],
    }


def _named(tables: dict[str, dict[str, Any]], target: str) -> set[uuid.UUID]:
    """Collects which rows of a table outside the card index its rows refer to.

    :param tables: The tables of the card index.
    :param target: Name of the other table.
    :return: The ids.
    """
    ids: set[uuid.UUID] = set()
    for model in MODELS:
        table = tables[model.__tablename__]  # type: ignore[attr-defined]
        for name, column in columns(model).items():
            if target_of(column) == target:
                place = table["columns"].index(name)
                ids |= {uuid.UUID(row[place]) for row in table["rows"] if row[place]}
    return ids


def register_data(db: Session, account_id: uuid.UUID) -> dict[str, Any]:
    """Reads the card index of an account as it is at one moment.

    :param db: Database session.
    :param account_id: The account.
    :return: JSON-compatible content of ``mitglieder.json``, still without the files.
    """
    slugs = {
        group_id: slug
        for group_id, slug in db.execute(
            select(Group.id, Group.slug).where(Group.account_id == account_id)
        ).tuples()
    }
    # Every row that names the account waits meanwhile, so no person appears between two tables.
    # Going back to the savepoint gives the lock back, only reading happened since.
    moment = db.begin_nested()
    try:
        db.execute(select(Account.id).where(Account.id == account_id).with_for_update())
        tables = {
            model.__tablename__: _table(db, model, account_id, slugs)  # type: ignore[attr-defined]
            for model in MODELS
        }
        roles = select(GroupRole).where(GroupRole.id.in_(_named(tables, "roles")))
        instruments = select(Instrument.id, Instrument.name).where(
            Instrument.id.in_(_named(tables, "instruments"))
        )
        helpers = select(PlanningPerson.id, PlanningPerson.register_person_id).where(
            PlanningPerson.group_id.in_(slugs), PlanningPerson.register_person_id.is_not(None)
        )
        logins = select(func.count(RegisterPerson.user_id)).where(
            RegisterPerson.account_id == account_id
        )
        return {
            "version": REGISTER_VERSION,
            "exported_at": utc_now().isoformat(),
            "tables": tables,
            "roles": {
                str(role.id): {"group": slugs.get(role.group_id), "key": role.key}
                for role in db.scalars(roles)
            },
            "instruments": {str(key): name for key, name in db.execute(instruments)},
            "helpers": {str(key): str(person) for key, person in db.execute(helpers)},
            "logins": db.scalar(logins),
        }
    finally:
        moment.rollback()


def _file_of(row: Any) -> tuple[str | None, str]:
    """Names the file of a row as the table export does.

    :param row: Person, honour or qualification.
    :return: Key in the file store and name in the archive.
    """
    if isinstance(row, RegisterPerson):
        key, name, fallback = row.photo_key, "", "foto"
    elif isinstance(row, RegisterPersonHonour):
        key, name, fallback = row.certificate_key, row.certificate_name, "urkunde"
    else:
        assert isinstance(row, RegisterPersonQualification)
        key, name, fallback = row.proof_key, row.proof_name, "nachweis"
    return key, archive_name(name, key, fallback) if key else ""


def write_register(db: Session, group: Group, writer: ArchiveWriter) -> str:
    """Writes the card index of the account of a group with all its files.

    :param db: Database session.
    :param group: The group it is exported with.
    :param writer: Writes into the archive.
    :return: Path of ``mitglieder.json``.
    """
    account_id = group.account_id
    data = register_data(db, account_id)
    files: dict[str, dict[str, str]] = {}
    for model, folder in FOLDERS.items():
        table = data["tables"][model.__tablename__]  # type: ignore[attr-defined]
        known = {row[table["columns"].index("id")] for row in table["rows"]}
        files[folder] = {}
        for row in db.scalars(select(model).where(model.account_id == account_id)):  # type: ignore[attr-defined]
            key, name = _file_of(row)
            if key and str(row.id) in known:
                path = stored_file_path(MODULE_KEY, folder, row.id, name)
                files[folder][str(row.id)] = writer.add(key, name, path)
    data["files"] = files
    return writer.write(REGISTER_FILE, json.dumps(data, ensure_ascii=False).encode())
