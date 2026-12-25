# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for the history of an inventory item (#225).

Both need ``inventar.schreiben``. Only the primary group reads and extends the history: an item of
another group, also one shared with this group, answers 404. The items themselves get their
routes with #202 under the same prefix ``/api/v1/g/{slug}/inventory/items``.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status

from tutti.api.errors import refused_field
from tutti.api.paging import Paging
from tutti.db import DbSession
from tutti.history.service import add_correction, events_page, history_kind_for
from tutti.history.views import (
    CorrectionInput,
    EventOut,
    EventPageOut,
    event_out,
    event_page_out,
    may_see_recipients,
)
from tutti.i18n import _
from tutti.models import InventoryItem
from tutti.modules.inventar.access import ApiInventoryWriteAccess
from tutti.modules.inventar.history import ITEM_KIND
from tutti.modules.inventar.service import item_in_group

router = APIRouter(prefix="/api/v1/g/{slug}/inventory/items/{item_id}", tags=["inventar"])


def get_own_item(item_id: uuid.UUID, ctx: ApiInventoryWriteAccess, db: DbSession) -> InventoryItem:
    """Loads the item of the path, restricted to the primary group.

    :param item_id: Id from the path.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :return: The item.
    :raises HTTPException: 404 for an item of another group, also a shared one.
    """
    try:
        return item_in_group(db, ctx.group, item_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


OwnItem = Annotated[InventoryItem, Depends(get_own_item)]


@router.get("/events")
def list_item_events(
    ctx: ApiInventoryWriteAccess,
    item: OwnItem,
    db: DbSession,
    paging: Paging,
    event: Annotated[str | None, Query(max_length=32, description="Only this event")] = None,
) -> EventPageOut:
    """Returns the history of an item, newest first.

    :param ctx: Group context with ``inventar.schreiben``.
    :param item: Item from the path, already checked against the group.
    :param db: Database session of the request.
    :param paging: Wanted page.
    :param event: Only this event.
    :return: The page.
    """
    kind = history_kind_for(ctx, ITEM_KIND)
    page_data = events_page(
        db,
        ctx.group.id,
        kind.key,
        item.id,
        event=event,
        page=paging.page,
        page_size=paging.per_page,
    )
    return event_page_out(page_data, paging, kind, may_see_recipients(ctx, kind))


@router.post("/events", status_code=status.HTTP_201_CREATED)
def add_item_correction(
    ctx: ApiInventoryWriteAccess, item: OwnItem, db: DbSession, data: CorrectionInput
) -> EventOut:
    """Adds a correction to the history of an item; earlier events stay unchanged.

    :param ctx: Group context with ``inventar.schreiben``.
    :param item: Item from the path, already checked against the group.
    :param db: Database session of the request.
    :param data: Text of the correction.
    :return: The new event.
    :raises HTTPException: 422 for a blank note.
    """
    kind = history_kind_for(ctx, ITEM_KIND, write=True)
    note = data.note.strip()
    if not note:
        raise refused_field("note", _("Bitte eine Notiz angeben."))
    entry = add_correction(db, ctx, kind, item.id, note)
    db.commit()
    return event_out(kind, entry, may_see_recipients(ctx, kind))
