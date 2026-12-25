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

The picker (#631) finds the items that can join a set (``set_candidates``) and adds several at
once (``add_parts``); both follow the rules of ``check_part``.
"""

import uuid
from collections.abc import Collection, Sequence

from sqlalchemy import ColumnElement, and_, exists, false, func, select
from sqlalchemy.orm import Session, aliased

from tutti.db import read_again
from tutti.error_codes import coded
from tutti.i18n import N_, _
from tutti.loans.many import SkippedLine
from tutti.models import Group, InventoryItem
from tutti.modules.inventar.events import lock_items
from tutti.modules.inventar.service import InventoryConflict, InventoryError
from tutti.modules.inventar.sharing import ItemFilters, VisibleItem, items_by_id, search_items

# Field of the web form and of the API for the number of a new part
PART_FIELD = "part_number"

# Most items one request adds to a set (API and picker)
MAX_PARTS_AT_ONCE = 100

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


def check_part(db: Session, parent: InventoryItem, part: InventoryItem) -> None:
    """Checks the rules for making an item a part of a set, without changing anything.

    This is the one place for the rules of a set. ``add_part`` and ``add_parts`` call it, and
    ``candidate_condition`` states the same rules as SQL for the picker, so ``set_candidates``
    never offers an item that this refuses (``tests/test_inventar_set_picker.py`` compares both).

    :param db: Database session.
    :param parent: The main item, refreshed under the lock of its group.
    :param part: The new part, refreshed likewise.
    :raises InventoryError: at the field ``part_number`` for the item itself, another group,
        a second level, a quantity or a retired item; ``InventoryConflict`` when the item is a
        part of another set already.
    """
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
        raise coded(
            InventoryError(
                _("{number} gehört schon zu diesem Satz.").format(number=part.number), PART_FIELD
            ),
            "already_exists",
        )
    if part.parent_id is not None:
        other = db.get(InventoryItem, part.parent_id)
        raise coded(
            InventoryConflict(
                _("{number} gehört schon zum Satz {other}. Nimm es dort zuerst heraus.").format(
                    number=part.number, other=other.number if other else ""
                ),
                PART_FIELD,
            ),
            "already_exists",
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
            raise coded(
                InventoryError(
                    _("{number} ist ausgesondert.").format(number=item.number), PART_FIELD
                ),
                "conflict",
            )


def add_part(db: Session, parent: InventoryItem, part: InventoryItem) -> InventoryItem:
    """Makes an item a part of a set.

    :param db: Database session, the caller commits.
    :param parent: The main item, loaded in its primary group.
    :param part: The new part, an item of the same primary group.
    :return: The part.
    :raises InventoryError: see ``check_part``; ``InventoryConflict`` when the item is a part
        of another set already.
    :raises ObjectDeletedError: when one of them was deleted meanwhile.
    """
    # One change of a set at a time in a group, so two at once cannot build a second level
    lock_items(db, [parent.id, part.id], [parent.group_id])
    read_again(db, parent)
    read_again(db, part)
    check_part(db, parent, part)
    part.parent_id = parent.id
    db.flush()
    return part


class PartsRefused(InventoryError):
    """``add_parts`` refused some items, nothing was added.

    :param problems: Every refused item, in the order of the request.
    """

    def __init__(self, problems: list[SkippedLine]) -> None:
        super().__init__(_("Nicht alle Gegenstände können Teil des Satzes werden."), "item_ids")
        self.problems = problems


def add_parts(
    db: Session, parent: InventoryItem, item_ids: Sequence[uuid.UUID]
) -> list[InventoryItem]:
    """Makes several items parts of a set, all or none.

    Every item is checked with ``check_part`` before the first one is changed, and each joins
    like with ``add_part`` (the history records ``set_joined`` for each). An id twice counts once.

    :param db: Database session, the caller commits; the caller rolls back on an error.
    :param parent: The main item, loaded in its primary group.
    :param item_ids: Ids of the new parts, items of the same primary group.
    :return: The parts, in the order of the ids.
    :raises PartsRefused: with a message for every id that is unknown (also in another group)
        or refused by ``check_part``; for an empty list at ``item_ids`` as plain
        ``InventoryError``.
    :raises ObjectDeletedError: when the main item was deleted meanwhile.
    """
    ids = list(dict.fromkeys(item_ids))
    if not ids:
        raise InventoryError(_("Bitte mindestens einen Gegenstand angeben."), "item_ids")
    lock_items(db, [parent.id, *ids], [parent.group_id])
    read_again(db, parent)
    found = {
        item.id: item
        for item in db.scalars(
            select(InventoryItem).where(
                InventoryItem.id.in_(ids), InventoryItem.group_id == parent.group_id
            )
        )
    }
    refused: list[SkippedLine] = []
    for item_id in ids:
        part = found.get(item_id)
        if part is None:
            refused.append(
                SkippedLine(item_id, "", _("Diesen Gegenstand gibt es in dieser Gruppe nicht."))
            )
            continue
        read_again(db, part)
        try:
            check_part(db, parent, part)
        except InventoryError as error:
            refused.append(SkippedLine(item_id, part.number, str(error)))
    if refused:
        raise PartsRefused(refused)
    for part in found.values():
        part.parent_id = parent.id
    db.flush()
    return [found[item_id] for item_id in ids]


def candidate_condition(parent: InventoryItem) -> ColumnElement[bool]:
    """States as SQL which items of the group can become parts of a set (rules of ``check_part``).

    A parent that is no main item (itself a part, several units or retired) has no candidates.

    :param parent: The main item.
    :return: Condition over ``InventoryItem``.
    """
    child = aliased(InventoryItem)
    has_children = exists(select(child.id).where(child.parent_id == InventoryItem.id))
    if parent.parent_id is not None or parent.quantity != 1 or parent.retired_on is not None:
        return false()
    return and_(
        InventoryItem.group_id == parent.group_id,
        InventoryItem.id != parent.id,
        InventoryItem.parent_id.is_(None),
        InventoryItem.quantity == 1,
        InventoryItem.retired_on.is_(None),
        ~has_children,
    )


def set_candidates(
    db: Session,
    group: Group,
    parent: InventoryItem,
    area: str | None,
    filters: ItemFilters,
    exclude: Collection[uuid.UUID] = (),
) -> tuple[list[VisibleItem], int]:
    """Finds the items that can become parts of a set, for the picker of the web and the API.

    :param db: Database session.
    :param group: The primary group of the main item.
    :param parent: The main item.
    :param area: Key of the area to look in, ``None`` for all.
    :param filters: Search text, category, page and size (other filters are ignored).
    :param exclude: Ids to leave out, e.g. the items the picker of the web has chosen already.
    :return: One page of candidates by inventory number, and the number of all candidates.
    """
    narrowed = ItemFilters(
        query=filters.query,
        category_id=filters.category_id,
        origin="own",
        page=filters.page,
        per_page=filters.per_page,
    )
    condition = candidate_condition(parent)
    if exclude:
        condition = and_(condition, InventoryItem.id.not_in(list(exclude)))
    return search_items(db, group, area, narrowed, where=condition)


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
    try:
        return add_part(db, parent, item)
    except InventoryError as error:
        # The page types the number of the part, the API names the main item instead
        error.field = "parent_id"
        raise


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
