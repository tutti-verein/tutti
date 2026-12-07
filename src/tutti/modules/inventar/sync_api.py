# SPDX-License-Identifier: AGPL-3.0-or-later
"""API of the offline sync of the inventory below ``/api/v1/g/{slug}/inventory/changes`` (#208).

The app keeps the items a group sees (own and shared) and the categories of the group offline,
for scanning and checking without a network, and asks only for what changed since its cursor
(``sync.py``). Items come in the form of the item list (``items_api.item_out``), so purchase data,
recipients and ``permissions`` follow the rights of the member. Reading the inventory is enough,
the module registry checks it. Writing stays online with the usual routes.
"""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from tutti.access import ApiGroupAccess
from tutti.db import DbSession
from tutti.i18n import _
from tutti.models import InventoryCategory
from tutti.modules.inventar.events import CATEGORY, ITEM
from tutti.modules.inventar.items_api import (
    CategoryOut,
    ItemOut,
    category_out,
    item_attachments,
    item_codes,
    item_out,
)
from tutti.modules.inventar.loans import open_item_loans
from tutti.modules.inventar.maintenance import check_states
from tutti.modules.inventar.sets import visible_parent_ids, visible_part_ids
from tutti.modules.inventar.sharing import items_by_id
from tutti.modules.inventar.sync import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    CursorExpiredError,
    changes_since,
    purge_deleted,
)

router = APIRouter(prefix="/api/v1/g/{slug}/inventory", tags=["inventar"])

# Code in the error body that tells the app to start a full sync, as for the scores
CURSOR_EXPIRED = "cursor_expired"


class InventoryDeletedOut(BaseModel):
    """An item or category the group no longer sees: deleted, moved or no longer shared."""

    kind: Literal["item", "category"]
    id: uuid.UUID


class InventoryChangesOut(BaseModel):
    """One page of changes of the inventory since a cursor."""

    cursor: str = Field(description="Opaque cursor for the next call, store it after applying")
    has_more: bool = Field(description="Another page follows, call again with `cursor` at once")
    full: bool = Field(
        description="This answer belongs to a full sync: after the last page drop every item and "
        "category the full sync did not list"
    )
    items: list[ItemOut]
    categories: list[CategoryOut]
    deleted: list[InventoryDeletedOut]


@router.get("/changes")
def list_inventory_changes(
    ctx: ApiGroupAccess,
    db: DbSession,
    since: Annotated[str | None, Query(description="Cursor of the previous answer")] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> InventoryChangesOut:
    """Lists items and categories changed, new or gone since the cursor, oldest change first.

    :param ctx: Group context with ``inventar.lesen``.
    :param db: Database session of the request.
    :param since: Cursor from the previous answer; left out starts a full sync.
    :param limit: Entries per page (items, categories and deletions together).
    :return: The page with the cursor for the next call.
    :raises HTTPException: 410 with code ``cursor_expired`` when the cursor is too old, damaged or
        from before a change of rights or grants.
    """
    purge_deleted(db, ctx.group)
    db.commit()
    try:
        page = changes_since(db, ctx.group, since, limit)
    except CursorExpiredError as error:
        raise HTTPException(
            status.HTTP_410_GONE,
            {
                "code": CURSOR_EXPIRED,
                "message": _("Der Stand ist zu alt. Bitte alles neu abgleichen."),
            },
        ) from error
    found = items_by_id(db, ctx.group, page.item_ids)
    visible = [found[i] for i in page.item_ids if i in found]
    item_ids = [v.item.id for v in visible]
    loans = open_item_loans(db, item_ids)
    states = check_states(db, [v.item for v in visible])
    parts = visible_part_ids(db, ctx.group, item_ids)
    parents = visible_parent_ids(db, ctx.group, [v.item for v in visible])
    codes = item_codes(db, ctx.group, visible)
    attachments = item_attachments(db, ctx, visible)
    categories = {
        c.id: c
        for c in db.scalars(
            select(InventoryCategory).where(
                InventoryCategory.id.in_(page.category_ids),
                InventoryCategory.group_id == ctx.group.id,
            )
        )
    }
    # A row the group no longer sees (grant narrowed, item gone meanwhile) is gone for the app
    gone = [(ITEM, i) for i in page.item_ids if i not in found]
    gone += [(CATEGORY, i) for i in page.category_ids if i not in categories]
    return InventoryChangesOut(
        cursor=page.cursor.encode(),
        has_more=page.has_more,
        full=page.full,
        items=[
            item_out(
                ctx,
                v,
                loans.get(v.item.id, []),
                states.get(v.item.id),
                parts.get(v.item.id),
                parents.get(v.item.id),
                codes.get(v.item.id),
                attachments.get(v.item.id, ()),
            )
            for v in visible
        ],
        categories=[category_out(categories[i]) for i in page.category_ids if i in categories],
        deleted=[
            InventoryDeletedOut(kind=kind, id=object_id)
            for kind, object_id in [*page.deleted, *gone]
        ],
    )
