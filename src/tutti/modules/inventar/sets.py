# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sets of inventory items (#211): a main item with its parts, issued and taken back together.

An instrument with case and mouthpiece, a uniform of jacket, trousers and hat, a tent with poles
and sheets: each part points to its main item (``InventoryItem.parent_id``). A set has one level
only (a part has no parts, a main item is no part), lives in one primary group and consists of
single items (quantity 1), because only those are issued. Sets are changed only here and only
by the primary group; the history of both items records it (``history.py``).

The core lends the parts with the main item (``LoanKind.companions`` in ``loans.py``), each part
keeps its own loan, so a single part can come back on its own or go out alone. Moving a main item
takes its parts along (``sharing.move_item``), moving or deleting a part takes it out of its set,
deleting a main item frees its parts (``service.delete_item``). Retired parts stay in the set but
do not go out.
"""

import uuid
from collections.abc import Collection

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.i18n import N_, _
from tutti.models import Group, InventoryItem
from tutti.modules.inventar.service import InventoryConflict, InventoryError
from tutti.modules.inventar.sharing import items_by_id

# Field of the web form and of the API for the number of a new part
PART_FIELD = "part_number"

# Refusal for a group that sees the item through a grant (web and API answer 403)
ONLY_PRIMARY = N_("Nur die Gruppe, der der Gegenstand gehört, kann seinen Satz ändern.")

ONLY_SINGLE = N_("Ein Satz besteht nur aus Einzelstücken, {number} hat eine Menge.")


def parts_by_parent(
    db: Session, parent_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, list[InventoryItem]]:
    """Loads the parts of several main items at once, by inventory number.

    The caller decides which of them the group sees (``sharing.items_by_id``).

    :param db: Database session.
    :param parent_ids: Ids of the main items.
    :return: Parts by id of the main item; items without parts are missing.
    """
    if not parent_ids:
        return {}
    found: dict[uuid.UUID, list[InventoryItem]] = {}
    query = (
        select(InventoryItem)
        .where(InventoryItem.parent_id.in_(list(parent_ids)))
        .order_by(func.lower(InventoryItem.number))
    )
    for part in db.scalars(query):
        assert part.parent_id is not None
        found.setdefault(part.parent_id, []).append(part)
    return found


def parts_of(db: Session, item: InventoryItem) -> list[InventoryItem]:
    """Loads the parts of a main item, by inventory number.

    :param db: Database session.
    :param item: The main item.
    :return: Its parts, empty for an item without.
    """
    return parts_by_parent(db, [item.id]).get(item.id, [])


def has_parts(db: Session, item_id: uuid.UUID) -> bool:
    """Tells whether an item is the main item of a set.

    :param db: Database session.
    :param item_id: Id of the item.
    :return: ``True`` when at least one part points to it.
    """
    return (
        db.scalar(select(InventoryItem.id).where(InventoryItem.parent_id == item_id).limit(1))
        is not None
    )


def _lock(db: Session, group_id: uuid.UUID) -> None:
    """Serialises changes to the sets of a group, so two at once cannot build a second level.

    :param db: Database session.
    :param group_id: The primary group.
    """
    db.execute(select(Group.id).where(Group.id == group_id).with_for_update())


def add_part(db: Session, parent: InventoryItem, part: InventoryItem) -> InventoryItem:
    """Makes an item a part of a set.

    :param db: Database session, the caller commits.
    :param parent: The main item, loaded in its primary group.
    :param part: The new part, an item of the same primary group.
    :return: The part.
    :raises InventoryError: at the field ``part_number`` for the item itself, another group,
        a second level, a quantity or a retired item; ``InventoryConflict`` when the item is a
        part of another set already.
    """
    _lock(db, parent.group_id)
    db.refresh(parent)
    db.refresh(part)
    if part.id == parent.id:
        raise InventoryError(_("Ein Gegenstand kann nicht Teil von sich selbst sein."), PART_FIELD)
    if part.group_id != parent.group_id:
        raise InventoryError(
            _("Teile eines Satzes gehören zur selben Gruppe wie der Hauptgegenstand."), PART_FIELD
        )
    if parent.parent_id is not None:
        raise InventoryError(
            _("{number} ist selbst Teil eines Satzes. Ein Satz hat nur eine Ebene.").format(
                number=parent.number
            ),
            PART_FIELD,
        )
    if part.parent_id == parent.id:
        raise InventoryError(
            _("{number} gehört schon zu diesem Satz.").format(number=part.number), PART_FIELD
        )
    if part.parent_id is not None:
        other = db.get(InventoryItem, part.parent_id)
        raise InventoryConflict(
            _("{number} gehört schon zum Satz {other}. Nimm es dort zuerst heraus.").format(
                number=part.number, other=other.number if other else ""
            ),
            PART_FIELD,
        )
    if has_parts(db, part.id):
        raise InventoryError(
            _("{number} hat selbst Teile. Ein Satz hat nur eine Ebene.").format(number=part.number),
            PART_FIELD,
        )
    for item in (parent, part):
        if item.quantity != 1:
            raise InventoryError(_(ONLY_SINGLE).format(number=item.number), PART_FIELD)
        if item.retired_on is not None:
            raise InventoryError(
                _("{number} ist ausgesondert.").format(number=item.number), PART_FIELD
            )
    part.parent_id = parent.id
    db.flush()
    return part


def add_part_by_number(db: Session, parent: InventoryItem, number: str) -> InventoryItem:
    """Makes the item with an inventory number of the primary group a part of a set.

    :param db: Database session, the caller commits.
    :param parent: The main item, loaded in its primary group.
    :param number: Inventory number of the new part, whatever the case.
    :return: The part.
    :raises InventoryError: at the field ``part_number`` for an empty or unknown number, and
        for everything ``add_part`` refuses.
    """
    text = number.strip()
    if not text:
        raise InventoryError(_("Bitte die Inventarnummer des Teils angeben."), PART_FIELD)
    part = db.scalar(
        select(InventoryItem).where(
            InventoryItem.group_id == parent.group_id,
            func.lower(InventoryItem.number) == text.lower(),
        )
    )
    if part is None:
        raise InventoryError(
            _("Die Inventarnummer {number} gibt es in dieser Gruppe nicht.").format(number=text),
            PART_FIELD,
        )
    return add_part(db, parent, part)


def remove_part(db: Session, part: InventoryItem) -> InventoryItem:
    """Takes an item out of its set; it stays in the inventory on its own.

    :param db: Database session, the caller commits.
    :param part: The part.
    :return: The part.
    :raises InventoryError: when it is no part of a set.
    """
    if part.parent_id is None:
        raise InventoryError(_("Der Gegenstand gehört zu keinem Satz."))
    part.parent_id = None
    db.flush()
    return part


def set_parent(
    db: Session, group: Group, item: InventoryItem, parent_id: uuid.UUID | None
) -> InventoryItem:
    """Puts an item into a set or takes it out, for the API.

    Like the web, an item in another set is refused: it leaves that set first.

    :param db: Database session, the caller commits.
    :param group: The primary group of the item.
    :param item: The item, loaded in its primary group.
    :param parent_id: Id of the new main item, ``None`` to take it out.
    :return: The item.
    :raises InventoryError: for a main item outside the group (as unknown) and for everything
        ``add_part`` refuses, ``InventoryConflict`` for an item in another set; taking out an
        item without set or setting the same main item again changes nothing.
    """
    if parent_id is None:
        if item.parent_id is not None:
            remove_part(db, item)
        return item
    if item.parent_id == parent_id:
        return item
    parent = db.get(InventoryItem, parent_id)
    if parent is None or parent.group_id != group.id:
        raise InventoryError(
            _("Diesen Hauptgegenstand gibt es in dieser Gruppe nicht."), "parent_id"
        )
    return add_part(db, parent, item)


def visible_parent_ids(
    db: Session, group: Group, items: Collection[InventoryItem]
) -> dict[uuid.UUID, uuid.UUID]:
    """Finds the main items of several items, as far as a group sees them, for the API.

    A partner group may see a part without its main item; it does not learn its id then.

    :param db: Database session.
    :param group: The group looking.
    :param items: The items.
    :return: Id of the main item by id of the item; items without a visible one are missing.
    """
    wanted = {item.id: item.parent_id for item in items if item.parent_id is not None}
    seen = items_by_id(db, group, set(wanted.values()))
    return {item_id: parent_id for item_id, parent_id in wanted.items() if parent_id in seen}


def visible_part_ids(
    db: Session, group: Group, parent_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, list[uuid.UUID]]:
    """Lists the parts of several main items that a group sees, for the API.

    :param db: Database session.
    :param group: The group looking; parts outside its grants are left out.
    :param parent_ids: Ids of the main items.
    :return: Ids of the parts by id of the main item, by inventory number.
    """
    parts = parts_by_parent(db, parent_ids)
    seen = items_by_id(db, group, [part.id for found in parts.values() for part in found])
    return {
        parent_id: [part.id for part in found if part.id in seen]
        for parent_id, found in parts.items()
    }
