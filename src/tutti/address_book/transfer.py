# SPDX-License-Identifier: AGPL-3.0-or-later
"""The address book in the account export and import (#1435), key ``addresses`` of a group.

It comes before the parts of the modules, so their papers find the new entries: ``import_addresses``
notes the new ids in the objects of the import under ``ADDRESS_KIND``. The archive is untrusted,
every entry passes the checks of the form and one that does not fit is left out with a note.
"""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session

from tutti.address_book.service import (
    COPIED,
    MAX_ADDRESSES,
    AddressValues,
    checked_contact,
    checked_note,
)
from tutti.groups.transfer_kinds import Objects
from tutti.groups.transfer_rows import read_value
from tutti.history.service import jsonable
from tutti.i18n import _
from tutti.models import Address, Group

# Kind of an entry in the objects of the import
ADDRESS_KIND = "address"
# The same entries in the change log (``history.core_kinds``)
ADDRESS_HISTORY = "gruppe.address"
FIELDS = (*COPIED, "note", "created_at")


def export_addresses(db: Session, group: Group) -> list[dict[str, Any]]:
    """Describes the address book of a group.

    :param db: Database session.
    :param group: The group.
    :return: JSON-compatible entries by name.
    """
    return [
        {"id": str(each.id), **{name: jsonable(getattr(each, name)) for name in FIELDS}}
        for each in db.scalars(
            select(Address).where(Address.group_id == group.id).order_by(Address.name, Address.id)
        )
    ]


def _import_entry(db: Session, group: Group, entry: dict[str, Any]) -> Address:
    """Writes one entry.

    :param db: Database session.
    :param group: The new group.
    :param entry: The entry of the archive.
    :return: The new entry, flushed.
    :raises ValueError: for a value that does not fit.
    """
    columns = Address.__table__.c
    values = {name: read_value(columns[name], entry.get(name)) for name in FIELDS}
    created_at = values.pop("created_at")
    contact = AddressValues(**{**values, "name": values["name"] or ""})
    address = Address(
        id=uuid.uuid4(),
        group_id=group.id,
        note=checked_note(contact.note),
        **checked_contact(contact),
    )
    if created_at is not None:
        address.created_at = created_at
    db.add(address)
    db.flush()
    return address


def import_addresses(
    db: Session, group: Group, entries: object, objects: Objects, notes: list[str]
) -> None:
    """Writes the address book of an imported group.

    :param db: Database session, the caller commits.
    :param group: The new group.
    :param entries: Value of ``addresses`` in the export, missing in older exports.
    :param objects: New ids by kind and old id, filled with the entries.
    :param notes: Collects what could not be taken over.
    """
    if not isinstance(entries, list):
        return
    for entry in [each for each in entries if isinstance(each, dict)][:MAX_ADDRESSES]:
        try:
            with db.begin_nested():
                address = _import_entry(db, group, entry)
        except (ValueError, TypeError, DataError, IntegrityError):
            notes.append(
                _("{label} übersprungen: ungültige Angaben.").format(
                    label=_("Adressbuch {name}").format(
                        name=f"„{str(entry.get('name') or '?')[:80]}“"
                    )
                )
            )
            continue
        if entry.get("id"):
            objects[(ADDRESS_KIND, str(entry["id"]))] = address.id
            objects[(ADDRESS_HISTORY, str(entry["id"]))] = address.id
