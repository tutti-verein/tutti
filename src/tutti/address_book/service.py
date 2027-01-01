# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reads and writes the address book of a group (#1433, #1435).

It holds other clubs, companies and authorities with their postal address. The contacts of the
module Organisation stand apart: those are suppliers and people of single projects, without a
postal address and behind another right.

Entries leave no history: they hold data of third persons, a history would outlive them. The last
change wins, there is no ``version``. Every write locks the group first, like those of the modules
that take entries, so a letter never takes an entry that is just being changed. The callers check
the right (``access.py``).
"""

import re
import uuid
from dataclasses import dataclass

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from tutti.change_seq import lock_groups
from tutti.db import read_again
from tutti.i18n import _
from tutti.models import Address, Group
from tutti.paper_form import tidy_text

# As in the columns
MAX_NAME = 200
MAX_ADDRESS = 500
MAX_EMAIL = 254
# Longest note (Markdown)
MAX_NOTE = 50_000
# Lines of an address below the name; the window of an envelope holds no more
MAX_ADDRESS_LINES = 6
# Far more than a club writes to, a bound for what one page and one answer hold
MAX_ADDRESSES = 1000
EMAIL = re.compile(r"[^@\s,;<>?&]+@[^@\s,;<>?&]+\.[^@\s,;<>?&]+")
# What a letter or another paper copies from an entry
COPIED = ("name", "contact_person", "address", "email", "salutation")


class AddressError(ValueError):
    """An entry the address book cannot take, with a German message for who entered it.

    :param message: German message.
    :param field: Name of the form field the message belongs to, ``None`` for the whole entry.
    """

    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


@dataclass(frozen=True)
class AddressValues:
    """What is entered for an entry, or for a recipient that is none.

    :param name: Name of the club or company, first line of the address.
    :param contact_person: Who the paper goes to there.
    :param address: Street, postcode and town as lines.
    :param email: Email address.
    :param salutation: Whole line, e.g. "Liebe Erika,"; empty takes the one of the letter.
    :param note: Note for those who use the address book, never printed.
    """

    name: str
    contact_person: str | None = None
    address: str | None = None
    email: str | None = None
    salutation: str | None = None
    note: str | None = None


def checked_text(value: str | None, field: str, label: str, limit: int = MAX_NAME) -> str | None:
    """Trims a text and checks its length.

    :param value: Entered text.
    :param field: Form field for the message.
    :param label: German name of the field.
    :param limit: Most characters.
    :return: The trimmed text, ``None`` when empty.
    :raises AddressError: when it is too long.
    """
    trimmed = (value or "").strip()
    if len(trimmed) > limit:
        raise AddressError(
            _("{label} darf höchstens {limit} Zeichen lang sein.").format(label=label, limit=limit),
            field,
        )
    return trimmed or None


def checked_note(value: str | None) -> str | None:
    """Trims the note of an entry and checks its length.

    :param value: Entered text.
    :return: The trimmed text, ``None`` when empty.
    :raises AddressError: when it is too long.
    """
    return checked_text(value, "note", _("Die Notiz"), MAX_NOTE)


def checked_lines(value: str | None, field: str = "address") -> str | None:
    """Tidies a postal address and checks that it fits into the window of an envelope.

    :param value: Entered lines.
    :param field: Form field for the message.
    :return: The lines without empty ones, ``None`` for none.
    :raises AddressError: when it is too long or has too many lines.
    """
    lines = [line.strip() for line in tidy_text(value or "").split("\n") if line.strip()]
    if len(lines) > MAX_ADDRESS_LINES:
        raise AddressError(
            _("Die Anschrift darf höchstens {limit} Zeilen haben.").format(limit=MAX_ADDRESS_LINES),
            field,
        )
    return checked_text("\n".join(lines), field, _("Die Anschrift"), MAX_ADDRESS)


def checked_contact(values: AddressValues, prefix: str = "") -> dict[str, str | None]:
    """Checks what an entry and a recipient typed in have in common.

    :param values: Entered values.
    :param prefix: What stands before the names in the request, e.g. ``recipients.2.``.
    :return: The values of ``COPIED`` as stored.
    :raises AddressError: when a value breaks a rule.
    """
    name = checked_text(values.name, f"{prefix}name", _("Der Name"))
    if name is None:
        raise AddressError(_("{label} fehlt.").format(label=_("Der Name")), f"{prefix}name")
    email = checked_text(values.email, f"{prefix}email", _("Die E-Mail-Adresse"), MAX_EMAIL)
    if email is not None and not EMAIL.fullmatch(email):
        raise AddressError(_("Das ist keine E-Mail-Adresse."), f"{prefix}email")
    return {
        "name": name,
        "contact_person": checked_text(
            values.contact_person, f"{prefix}contact_person", _("Die Ansprechperson")
        ),
        "address": checked_lines(values.address, f"{prefix}address"),
        "email": email,
        "salutation": checked_text(values.salutation, f"{prefix}salutation", _("Die Anrede")),
    }


def address_values(address: Address) -> AddressValues:
    """Reads the values of an entry, e.g. to change one field of it.

    :param address: The entry.
    :return: Its values.
    """
    return AddressValues(**{name: getattr(address, name) for name in (*COPIED, "note")})


def address_in_group(db: Session, group: Group, address_id: uuid.UUID) -> Address:
    """Loads an entry of the address book of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param address_id: Id of the entry.
    :return: The entry.
    :raises LookupError: when it does not exist in this group.
    """
    address = db.get(Address, address_id)
    if address is None or address.group_id != group.id:
        raise LookupError(address_id)
    return address


def list_addresses(db: Session, group: Group, query: str = "") -> list[Address]:
    """Lists the address book by name.

    :param db: Database session.
    :param group: The group.
    :param query: Only entries with this text in name, person, address or email.
    :return: The entries.
    """
    statement = select(Address).where(Address.group_id == group.id)
    if wanted := query.strip():
        columns = (Address.name, Address.contact_person, Address.address, Address.email)
        statement = statement.where(
            or_(*(column.icontains(wanted, autoescape=True) for column in columns))
        )
    return list(db.scalars(statement.order_by(func.lower(Address.name), Address.id)))


def create_address(db: Session, group: Group, values: AddressValues) -> Address:
    """Adds an entry.

    :param db: Database session, the caller commits.
    :param group: The group.
    :param values: Entered values.
    :return: The new entry, flushed.
    :raises AddressError: when a value breaks a rule or the book is full.
    """
    stored = {**checked_contact(values), "note": checked_note(values.note)}
    lock_groups(db, [group.id])
    count = db.scalar(select(func.count(Address.id)).where(Address.group_id == group.id))
    if (count or 0) >= MAX_ADDRESSES:
        raise AddressError(_("Mehr als {limit} Einträge gehen nicht.").format(limit=MAX_ADDRESSES))
    address = Address(id=uuid.uuid4(), group_id=group.id, **stored)
    db.add(address)
    db.flush()
    return address


def lock_address(db: Session, address: Address) -> None:
    """Locks the group of an entry, then reads the entry again.

    :param db: Database session; pending changes are flushed.
    :param address: The entry as the request loaded it, updated in place.
    :raises ObjectDeletedError: when it was deleted in the meantime; answers a request with 404.
    """
    lock_groups(db, [address.group_id])
    read_again(db, address)


def update_address(db: Session, address: Address, values: AddressValues) -> Address:
    """Changes an entry and lets the modules hand the change on (``AddressBookUse.changed``).

    :param db: Database session, the caller commits.
    :param address: The entry, loaded with ``address_in_group``.
    :param values: Entered values, all of them.
    :return: The entry, flushed.
    :raises AddressError: when a value breaks a rule.
    :raises ObjectDeletedError: when it was deleted in the meantime.
    """
    # Imported here: the registry imports ``kinds`` of this package
    from tutti.modules import MODULES

    stored = {**checked_contact(values), "note": checked_note(values.note)}
    lock_address(db, address)
    for name, value in stored.items():
        setattr(address, name, value)
    db.flush()
    for module in MODULES:
        if module.address_book is not None and module.address_book.changed is not None:
            module.address_book.changed(db, address)
    return address


def delete_address(db: Session, address: Address) -> None:
    """Deletes an entry; what was taken from it keeps its copy and loses the link.

    :param db: Database session, the caller commits.
    :param address: The entry.
    :raises ObjectDeletedError: when it was deleted in the meantime.
    """
    lock_address(db, address)
    db.delete(address)
    db.flush()
