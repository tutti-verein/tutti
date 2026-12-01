# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages "Meine Ausrüstung" (#210): the items issued to the member asking, list and detail.

A personal router of the module (``ModuleSpec.load_personal_routers``): the registry only checks
that the group has the inventory on, the routes need ``inventar.eigene`` and no read permission.
"""

import uuid

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from tutti.db import DbSession
from tutti.groups.routes import not_found
from tutti.modules.inventar.access import InventoryOwnAccess
from tutti.modules.inventar.mine import my_item, my_items
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/inventory", tags=["inventar"])


@router.get("/mine", response_class=HTMLResponse)
def my_equipment(request: Request, ctx: InventoryOwnAccess, db: DbSession) -> HTMLResponse:
    """Lists the items issued to the member, the next return first.

    :param request: Current request.
    :param ctx: Group context with ``inventar.eigene``.
    :param db: Database session of the request.
    :return: The page, with a notice when nothing is issued.
    """
    return templates.TemplateResponse(
        request, "inventory/mine.html", {"ctx": ctx, "entries": my_items(db, ctx)}
    )


@router.get("/mine/{item_id}", response_class=HTMLResponse)
def my_equipment_item(
    request: Request, ctx: InventoryOwnAccess, db: DbSession, item_id: uuid.UUID
) -> HTMLResponse:
    """Shows one item issued to the member with the fields a member may see.

    :param request: Current request.
    :param ctx: Group context with ``inventar.eigene``.
    :param db: Database session of the request.
    :param item_id: Id of the item.
    :return: The page.
    :raises HTTPException: 404 when the item is not issued to the member.
    """
    try:
        entry = my_item(db, ctx, item_id)
    except LookupError:
        raise not_found() from None
    return templates.TemplateResponse(
        request, "inventory/mine_item.html", {"ctx": ctx, "entry": entry}
    )
