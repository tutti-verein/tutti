# SPDX-License-Identifier: AGPL-3.0-or-later
"""What happens to the birthdays of a person whose data the card index erases (#1152).

The entry of the committee goes as a whole. It has no link to the card index and is found like for
the disclosure, by name and day (``birthdays.of_person``), here in all groups of the club. Without
a date of birth in the card index nothing is found.
"""

from collections.abc import Collection, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.disclosure import Subject
from tutti.erasure import ErasureSource, Found, shown_details
from tutti.i18n import _, format_day, ngettext
from tutti.models import CommitteeBirthday, Group
from tutti.modules.ausschuss.access import READ
from tutti.modules.ausschuss.birthdays import delete_birthday, of_person

BIRTHDAYS = "birthdays"


def _entries(db: Session, subject: Subject) -> list[CommitteeBirthday]:
    """Reads the birthdays of a person as they are now.

    :param db: Database session.
    :param subject: The person.
    :return: The entries of all groups of the club, in a fixed order.
    """
    if subject.birth_date is None:
        return []
    groups = select(Group.id).where(Group.account_id == subject.account_id)
    return list(
        db.scalars(
            select(CommitteeBirthday)
            .where(
                CommitteeBirthday.group_id.in_(groups),
                of_person(subject.name, subject.birth_date),
            )
            .order_by(CommitteeBirthday.day, CommitteeBirthday.id)
        )
    )


def _find(db: Session, subject: Subject) -> Sequence[Found]:
    """Looks for the birthdays of a person.

    :param db: Database session.
    :param subject: The person.
    :return: The entries, named only for who may read the committee of the group.
    """
    entries = _entries(db, subject)
    mine = [each for each in entries if each.group_id == subject.group.id and subject.can(READ)]
    names = [f"{each.name}, {format_day(each.day)}" for each in mine]
    return [
        Found(
            BIRTHDAYS,
            len(entries),
            _("Der Eintrag im Ausschuss wird gelöscht."),
            details=shown_details(names, len(entries)),
        )
    ]


def _clear(db: Session, subject: Subject, remove: Collection[str]) -> None:
    """Deletes the birthdays of a person.

    :param db: Database session, the groups are locked.
    :param subject: The person.
    :param remove: Unused, the entries always go.
    """
    for entry in _entries(db, subject):
        delete_birthday(db, entry)


def _counted(key: str, count: int) -> str:
    """Names a number of birthdays.

    :param key: ``birthdays``.
    :param count: The number.
    :return: Text in the language of the request.
    """
    return ngettext("%(count)s Geburtstag", "%(count)s Geburtstage", count) % {"count": count}


ERASURE = ErasureSource(_find, _clear, _counted)
