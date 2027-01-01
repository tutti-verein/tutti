# SPDX-License-Identifier: AGPL-3.0-or-later
"""Names and pages of items and grants for the change log of the group (#1458)."""

import uuid
from collections.abc import Collection

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.history.found import FoundObject, FoundObjects, found_rows, short_name
from tutti.history.kinds import HistoryKind
from tutti.models import Group, InventoryShare
from tutti.modules.inventar.types import ITEM_TYPES, TYPES_BY_KEY


def path_of(area: str) -> str:
    """Names an area in the address of an item.

    :param area: Key of the area.
    :return: Its path; that of the first area for one that no longer exists.
    """
    return TYPES_BY_KEY.get(area, ITEM_TYPES[0]).path


def find_items(
    db: Session, ctx: GroupContext, kind: HistoryKind, ids: Collection[uuid.UUID]
) -> FoundObjects:
    """Finds items the group sees: its own and those shared with it.

    :param db: Database session.
    :param ctx: Group context.
    :param kind: The kind.
    :param ids: Their ids.
    :return: The items by id, named by inventory number and name.
    """
    # Here, because the grants record events themselves
    from tutti.modules.inventar.sharing import items_by_id

    return {
        item_id: FoundObject(
            short_name(view.item.number, view.item.name),
            f"/inventory/{path_of(view.item.area)}/{item_id}",
        )
        for item_id, view in items_by_id(db, ctx.group, ids).items()
    }


def find_shares(
    db: Session, ctx: GroupContext, kind: HistoryKind, ids: Collection[uuid.UUID]
) -> FoundObjects:
    """Finds grants the group gave.

    :param db: Database session.
    :param ctx: Group context.
    :param kind: The kind.
    :param ids: Their ids.
    :return: The grants by id, named by the group that receives them.
    """
    query = (
        select(InventoryShare.id, Group.name)
        .join(Group, Group.id == InventoryShare.recipient_group_id)
        .where(InventoryShare.group_id == ctx.group.id, InventoryShare.id.in_(ids))
    )
    return found_rows(db, query, "/inventory/shares")
