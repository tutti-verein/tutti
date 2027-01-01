# SPDX-License-Identifier: AGPL-3.0-or-later
"""What a club stores about one person, gathered over all modules (Art. 15 GDPR, #724, #1067).

The card index builds the information file and owns the person. Other modules hold data about the
same person: helper cards, donations, birthdays the committee looks after. Each of them hands its
part over through ``ModuleSpec.disclosure``, so the card index imports none of them. A part also
says what it leaves out and why. The file is meant to be complete, whoever reads it has to see
where it is not.

A module is asked whether or not a group has it switched on: switching off keeps the data.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy.orm import Session

from tutti.clock import to_local
from tutti.i18n import _
from tutti.models import Group

# One entry: (key in the JSON file, label on the pages, text)
Row = tuple[tuple[str, str, str], ...]


@dataclass(frozen=True)
class Subject:
    """The person the information is about.

    :param group: The group the one who asks is in. Their rights hold there and nowhere else, so a
        part that belongs to a group with rights of its own only looks at this one.
    :param person_id: Id in the card index.
    :param user_id: The login of the person, ``None`` without one.
    :param name: First and last name, for modules that only know people by name.
    :param birth_date: Day of birth, ``None`` when unknown.
    :param can: Tells whether the member who asks has a permission; what they may not see in the
        app does not go into the file either.
    """

    group: Group
    person_id: uuid.UUID
    user_id: uuid.UUID | None
    name: str
    birth_date: date | None
    can: Callable[[str], bool]

    @property
    def account_id(self) -> uuid.UUID:
        """The club.

        :return: Id of the account of the group.
        """
        return self.group.account_id


@dataclass(frozen=True)
class Section:
    """One block of the information.

    :param key: Stable key, the name in the JSON file.
    :param title: Title for the pages, translated.
    :param rows: The entries; an empty section is left out.
    """

    key: str
    title: str
    rows: tuple[Row, ...]


@dataclass(frozen=True)
class Missing:
    """Something the file does not hold.

    :param what: The data, translated.
    :param why: The reason, translated. It never says whether there are such data when the one who
        asks may not know that.
    """

    what: str
    why: str


@dataclass(frozen=True)
class Part:
    """What one module adds.

    :param sections: Its blocks.
    :param missing: What it leaves out.
    """

    sections: tuple[Section, ...] = ()
    missing: tuple[Missing, ...] = ()


# The hook of a module, see ``ModuleSpec.disclosure``
DisclosureSource = Callable[[Session, Subject], Part]


def text_of(value: Any) -> str:
    """Writes a stored value as text.

    :param value: A date, time stamp, boolean, number or text.
    :return: Text, a time stamp in local time; empty for ``None``.
    """
    if value is None:
        return ""
    if isinstance(value, datetime):
        return to_local(value).isoformat(timespec="minutes")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bool):
        return _("ja") if value else _("nein")
    return str(value)


def row(*items: tuple[str, str, Any]) -> Row:
    """Builds an entry and drops the empty items.

    :param items: (key, label, value) triples.
    :return: The entry without the items that have no value.
    """
    return tuple((key, label, text_of(value)) for key, label, value in items if text_of(value))


def not_allowed() -> str:
    """Says that the one who asks lacks a permission.

    :return: The reason, the same whether or not there are such data.
    """
    return _("Dir fehlt das Recht dafür. Ob es solche Daten gibt, ist nicht geprüft.")


def parts_of_modules(db: Session, subject: Subject) -> list[Part]:
    """Asks the shared address book and all modules for their part.

    :param db: Database session.
    :param subject: The person.
    :return: The parts, the modules in registry order.
    """
    # Imported here: both import this file
    from tutti.address_book.disclosure import address_book_part
    from tutti.modules import MODULES

    parts = [module.disclosure(db, subject) for module in MODULES if module.disclosure is not None]
    return [*parts, address_book_part(subject)]
