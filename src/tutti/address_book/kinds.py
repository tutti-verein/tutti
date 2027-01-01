# SPDX-License-Identifier: AGPL-3.0-or-later
"""How a module takes part in the shared address book (#1435), see ``ModuleSpec.address_book``."""

from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy.orm import Session

from tutti.models import Address


@dataclass(frozen=True)
class AddressBookUse:
    """The rights of a module on the address book, and what it does when an entry changes.

    :param read: Permission of the module that opens the address book for reading.
    :param write: Permission of the module that lets a member add, change and delete entries.
    :param changed: Called after an entry was changed, in the same transaction and with the lock of
        its group held, so the module can hand the change on to what it took from the entry. Asked
        even while the module is switched off, its data stay. Deleting has no such call: the module
        points at an entry with a foreign key that is set to ``NULL``. ``None`` for a module that
        keeps nothing.
    :param nav_after: Key of the entry (menu and tile) of the module that the address book follows
        while it stands in the menu of this module (``address_book_host``); the end without one.
    """

    read: str
    write: str
    changed: Callable[[Session, Address], None] | None = None
    nav_after: str = ""
