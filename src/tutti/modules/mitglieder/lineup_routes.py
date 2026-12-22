# SPDX-License-Identifier: AGPL-3.0-or-later
"""Page "Besetzung" of the card index (#721, part 3): people by instrument.

Counts everybody with a running instrument entry, people without a login included. The page has no
menu entry of its own, it is reached from the member list. The registry has checked the module
switch and the read permission of the card index.
"""

from datetime import date

from fastapi import APIRouter, Query, Request
from fastapi.responses import HTMLResponse

from tutti.access import GroupAccess
from tutti.clock import today
from tutti.db import DbSession
from tutti.modules.mitglieder.access import account_scope
from tutti.modules.mitglieder.lineup import lineup
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/register/lineup", tags=["register"])


@router.get("", response_class=HTMLResponse)
def lineup_page(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    on: str = Query("", max_length=10),
) -> HTMLResponse:
    """Shows how many people play each instrument on a day.

    :param request: Current request.
    :param ctx: Group context with the read permission of the module.
    :param db: Database session of the request.
    :param on: Reference day (ISO); today when empty or invalid.
    :return: Rendered page.
    """
    try:
        day = date.fromisoformat(on) if on else today()
    except ValueError:
        day = today()
    rows = lineup(db, account_scope(ctx), day)
    return templates.TemplateResponse(
        request,
        "mitglieder/lineup.html",
        {
            "ctx": ctx,
            "rows": rows,
            "on": day,
            "total": sum(row.total for row in rows),
            "base": f"/g/{ctx.group.slug}/register",
        },
    )
