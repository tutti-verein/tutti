# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages of the history of an inventory item (#225): the part "Verlauf" and corrections.

The item comes from the group check of the item pages, everything else from the shared helpers of
``tutti.history``. Reading and correcting need ``inventar.schreiben``. Only the primary group
keeps the history: a group that sees the item through a grant gets 404, like for deleting.
"""

from typing import Annotated

from fastapi import APIRouter, Form, Query, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from tutti.access import GroupAccess
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found
from tutti.history.service import add_correction, history_kind_for
from tutti.history.views import render_history
from tutti.i18n import _
from tutti.modules.inventar.history import ITEM_KIND
from tutti.modules.inventar.item_routes import AreaByPath, ItemByPath, item_path
from tutti.modules.inventar.sharing import VisibleItem

router = APIRouter(prefix="/g/{slug}/inventory/{type_path}/{item_id}/history", tags=["history"])


def require_own(visible: VisibleItem) -> None:
    """Keeps the history to the group that owns the item.

    :param visible: Item from the path.
    :raises HTTPException: 404 for an item another group shared.
    """
    if visible.shared:
        raise not_found()


@router.get("", response_class=HTMLResponse)
def item_history(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    area: AreaByPath,
    visible: ItemByPath,
    event: Annotated[str | None, Query(max_length=32)] = None,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    per_page: Annotated[str, Query(max_length=8)] = "",
) -> HTMLResponse:
    """Returns the part "Verlauf" of an item, newest first.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param area: Area from the path.
    :param visible: Item from the path, already checked against the group.
    :param event: Only this event.
    :param page: Page from 1.
    :param per_page: Events per page, one of ``history.views.WEB_PAGE_SIZES`` (#252).
    :return: Rendered part.
    :raises HTTPException: 404 for a shared item, 403 without ``inventar.schreiben``.
    """
    kind = history_kind_for(ctx, ITEM_KIND)
    require_own(visible)
    return render_history(
        request,
        db,
        ctx,
        kind,
        visible.item.id,
        url=f"{item_path(ctx, area, visible.item.id)}/history",
        event=event,
        page=page,
        per_page=per_page,
    )


@router.post("")
def add_item_correction(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    area: AreaByPath,
    visible: ItemByPath,
    note: Annotated[str, Form(max_length=2000)],
) -> Response:
    """Adds a correction to the history of an item; blank notes are ignored.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param area: Area from the path.
    :param visible: Item from the path, already checked against the group.
    :param note: Text of the correction.
    :return: Redirect to the item.
    :raises HTTPException: 404 for a shared item, 403 without ``inventar.schreiben``.
    """
    kind = history_kind_for(ctx, ITEM_KIND, write=True)
    require_own(visible)
    if note.strip():
        add_correction(db, ctx, kind, visible.item.id, note.strip())
        db.commit()
        flash(request, _("Korrektur eingetragen."))
    return RedirectResponse(
        f"{item_path(ctx, area, visible.item.id)}#verlauf", status.HTTP_303_SEE_OTHER
    )
