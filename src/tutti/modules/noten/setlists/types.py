# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setlist types of a group (#853): the list of event kinds a setlist can have.

Every group keeps its own ordered list ("Konzert", "Probe", "Umzug", ...). A group without types
gets the three defaults on first use, so new groups, imports and seeds need no extra step. The
functions only flush; the caller commits, as everywhere in the noten module. The admin page and
the API build on them.
"""

import re
import uuid
from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from tutti.change_seq import lock_groups
from tutti.error_codes import coded
from tutti.i18n import _
from tutti.models import Group, Setlist, SetlistType

# Longest name, as long as the column
MAX_NAME_LENGTH = 100

# Names of the types a group starts with, in their order
DEFAULT_NAMES_DE = ("Konzert", "Probe", "Umzug")
DEFAULT_NAMES_EN = ("Concert", "Rehearsal", "Parade")


class SetlistTypeError(ValueError):
    """A setlist type cannot be created, renamed or deleted; the message is meant for the user.

    :param message: Translated text.
    :param field: Name of the field, ``None`` when it is about the type itself.
    """

    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


def clean_name(name: str) -> str:
    """Strips a type name and collapses the whitespace inside it.

    :param name: Name as entered.
    :return: The tidied name.
    :raises SetlistTypeError: When it is empty or longer than ``MAX_NAME_LENGTH``.
    """
    cleaned = re.sub(r"\s+", " ", name).strip()
    if not cleaned:
        raise SetlistTypeError(_("Der Name darf nicht leer sein."), "name")
    if len(cleaned) > MAX_NAME_LENGTH:
        raise SetlistTypeError(
            _("Der Name darf höchstens %(count)s Zeichen haben.") % {"count": MAX_NAME_LENGTH},
            "name",
        )
    return cleaned


def _ordered(db: Session, group: Group) -> list[SetlistType]:
    """Loads the types of a group in their order, without creating anything.

    :param db: Database session.
    :param group: Group whose types to load.
    :return: Types by position, ties by name.
    """
    return list(
        db.scalars(
            select(SetlistType)
            .where(SetlistType.group_id == group.id)
            .order_by(SetlistType.position, SetlistType.name)
        )
    )


def setlist_types(db: Session, group: Group, *, english: bool = False) -> list[SetlistType]:
    """Returns the types of a group in their order, creating the defaults when it has none.

    A group has no language of its own, so the caller says whether the defaults are English
    (the demo group of the seed does).

    :param db: Database session; new types are flushed, not committed.
    :param group: Group whose types to list.
    :param english: Create ``Concert``, ``Rehearsal`` and ``Parade`` instead of the German names.
    :return: Types by position, never empty.
    """
    types = _ordered(db, group)
    if types:
        return types
    names = DEFAULT_NAMES_EN if english else DEFAULT_NAMES_DE
    # ON CONFLICT DO NOTHING: a concurrent first read may insert the same names between our
    # check and this statement; the unique constraint then decides and we load what is there.
    db.execute(
        pg_insert(SetlistType)
        .values(
            [
                {"id": uuid.uuid4(), "group_id": group.id, "name": name, "position": position}
                for position, name in enumerate(names)
            ]
        )
        .on_conflict_do_nothing(constraint="uq_setlist_types_group_id_name")
    )
    return _ordered(db, group)


def default_setlist_type(db: Session, group: Group, *, english: bool = False) -> SetlistType:
    """Returns the type new setlists start with: the first one of the group.

    :param db: Database session.
    :param group: Group to look in.
    :param english: See ``setlist_types``.
    :return: The first type by position.
    """
    return setlist_types(db, group, english=english)[0]


def type_for_group(db: Session, group: Group, type_id: uuid.UUID | None) -> SetlistType | None:
    """Loads a type of the group by id.

    :param db: Database session.
    :param group: Group the type must belong to.
    :param type_id: Id from a form, the API or an import; may be ``None``.
    :return: The type, or ``None`` when the id is missing, unknown or belongs to another group.
    """
    if type_id is None:
        return None
    setlist_type = db.get(SetlistType, type_id)
    if setlist_type is None or setlist_type.group_id != group.id:
        return None
    return setlist_type


def type_by_name(types: Sequence[SetlistType], name: str) -> SetlistType | None:
    """Finds a type by its name, ignoring case and surrounding whitespace.

    :param types: Types to search, e.g. from ``setlist_types``.
    :param name: Name to look for.
    :return: The type, or ``None``.
    """
    wanted = " ".join(name.split()).casefold()
    return next((item for item in types if item.name.casefold() == wanted), None)


def _check_free(db: Session, group: Group, name: str, own: SetlistType | None = None) -> None:
    """Makes sure no other type of the group has this name, ignoring case.

    :param db: Database session.
    :param group: Group of the types.
    :param name: Cleaned name.
    :param own: The type being renamed, which may keep its name.
    :raises SetlistTypeError: When another type has the name.
    """
    for other in _ordered(db, group):
        if other is not own and other.name.casefold() == name.casefold():
            raise coded(
                SetlistTypeError(
                    _("Es gibt schon einen Typ „%(name)s“.") % {"name": other.name},
                    "name",
                ),
                "already_exists",
            )


def create_type(db: Session, group: Group, name: str) -> SetlistType:
    """Adds a type at the end of the list.

    :param db: Database session; flushed, not committed.
    :param group: Group the type belongs to.
    :param name: Name as entered.
    :return: The new type.
    :raises SetlistTypeError: When the name is empty, too long or taken.
    """
    cleaned = clean_name(name)
    existing = setlist_types(db, group)
    _check_free(db, group, cleaned)
    setlist_type = SetlistType(group_id=group.id, name=cleaned, position=len(existing))
    db.add(setlist_type)
    db.flush()
    return setlist_type


def rename_type(db: Session, setlist_type: SetlistType, name: str) -> SetlistType:
    """Renames a type; its setlists follow because they point at the row.

    :param db: Database session; flushed, not committed.
    :param setlist_type: Type to rename.
    :param name: New name as entered. The whole name may change; a name differing only in case
        counts as the same name (``_check_free``).
    :return: The type.
    :raises SetlistTypeError: When the name is empty, too long or used by another type.
    """
    cleaned = clean_name(name)
    group = db.get(Group, setlist_type.group_id)
    _check_free(db, group, cleaned, own=setlist_type)
    setlist_type.name = cleaned
    db.flush()
    return setlist_type


def _renumber(db: Session, ordered: Sequence[SetlistType]) -> None:
    """Writes positions 0, 1, 2, ... in the given order.

    :param db: Database session; flushed.
    :param ordered: All types of a group in the new order.
    """
    for position, item in enumerate(ordered):
        item.position = position
    db.flush()


def move_type(db: Session, setlist_type: SetlistType, direction: str) -> None:
    """Moves a type one place up or down; at the end of the list nothing happens.

    :param db: Database session; flushed, not committed.
    :param setlist_type: Type to move.
    :param direction: ``up`` or ``down``.
    :raises SetlistTypeError: When the direction is something else.
    """
    if direction not in ("up", "down"):
        raise SetlistTypeError(_("Unbekannte Richtung."), "direction")
    group = db.get(Group, setlist_type.group_id)
    ordered = _ordered(db, group)
    index = ordered.index(setlist_type)
    target = index - 1 if direction == "up" else index + 1
    if 0 <= target < len(ordered):
        ordered[index], ordered[target] = ordered[target], ordered[index]
    _renumber(db, ordered)


def set_type_order(db: Session, group: Group, type_ids: Sequence[uuid.UUID]) -> None:
    """Sets the whole order at once, e.g. after dragging in the admin page.

    :param db: Database session; flushed, not committed.
    :param group: Group of the types.
    :param type_ids: Ids in the new order; types not named follow in their old order.
    :raises SetlistTypeError: When an id is not a type of the group.
    """
    ordered = _ordered(db, group)
    by_id = {item.id: item for item in ordered}
    if any(type_id not in by_id for type_id in type_ids):
        raise SetlistTypeError(_("Unbekannter Typ."), "position")
    named = list(dict.fromkeys(by_id[type_id] for type_id in type_ids))
    _renumber(db, named + [item for item in ordered if item not in named])


def place_type(db: Session, group: Group, setlist_type: SetlistType, position: int) -> None:
    """Moves a type to a place of the list; a place past the end means last.

    :param db: Database session; flushed, the caller commits.
    :param group: The group.
    :param setlist_type: Type to move.
    :param position: Wanted place, counted from 0.
    """
    others = [item.id for item in setlist_types(db, group) if item.id != setlist_type.id]
    others.insert(min(position, len(others)), setlist_type.id)
    set_type_order(db, group, others)


def setlist_count(db: Session, setlist_type: SetlistType) -> int:
    """Counts the setlists of a type.

    :param db: Database session.
    :param setlist_type: Type to count for.
    :return: Number of setlists using it.
    """
    return (
        db.scalar(
            select(func.count()).select_from(Setlist).where(Setlist.type_id == setlist_type.id)
        )
        or 0
    )


def delete_type(db: Session, setlist_type: SetlistType) -> None:
    """Deletes a type that no setlist uses and closes the gap in the order.

    :param db: Database session; flushed, not committed.
    :param setlist_type: Type to delete.
    :raises SetlistTypeError: When setlists still use it, or it is the last type of the group
        (a group without types would get the defaults back on the next use).
    """
    # The group first, as whoever makes a setlist of this type: counted after it (#1085)
    lock_groups(db, [setlist_type.group_id])
    group = db.get(Group, setlist_type.group_id)
    used = setlist_count(db, setlist_type)
    if used:
        raise coded(
            SetlistTypeError(
                _(
                    "Der Typ „%(name)s“ wird noch von %(count)s Setlists benutzt. "
                    "Ändere zuerst deren Typ."
                )
                % {"name": setlist_type.name, "count": used}
            ),
            "in_use",
        )
    remaining = [item for item in _ordered(db, group) if item is not setlist_type]
    if not remaining:
        raise coded(SetlistTypeError(_("Der letzte Typ kann nicht gelöscht werden.")), "in_use")
    db.delete(setlist_type)
    db.flush()
    _renumber(db, remaining)
