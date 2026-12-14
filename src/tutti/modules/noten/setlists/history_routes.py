# SPDX-License-Identifier: AGPL-3.0-or-later
"""Page part "Verlauf" of a setlist or repertoire folder (#853) and corrections.

The setlist comes from the group check of the setlist routes, everything else from the shared
helpers of ``tutti.history``. Reading needs ``noten.lesen``, a correction ``noten.schreiben``.
"""

from typing import Annotated

from fastapi import APIRouter, Form, Query, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from tutti.access import GroupAccess
from tutti.db import DbSession
from tutti.flash import flash
from tutti.history.service import add_correction, history_kind_for
from tutti.history.views import render_history
from tutti.i18n import _
from tutti.modules.noten.setlists.history import SETLIST_KIND
from tutti.modules.noten.setlists.routes import GroupSetlist

router = APIRouter(prefix="/g/{slug}/setlists/{setlist_id}/history", tags=["history"])


@router.get("", response_class=HTMLResponse)
def setlist_history(
    request: Request,
    ctx: GroupAccess,
    setlist: GroupSetlist,
    db: DbSession,
    event: Annotated[str | None, Query(max_length=32)] = None,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    per_page: Annotated[str, Query(max_length=8)] = "",
) -> HTMLResponse:
    """Returns the part "Verlauf" of a setlist, newest first.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param setlist: Setlist from the path, already checked against the group.
    :param db: Database session of the request.
    :param event: Only this event.
    :param page: Page from 1.
    :param per_page: Events per page, one of ``history.views.WEB_PAGE_SIZES``.
    :return: Rendered part.
    :raises HTTPException: 403 without ``noten.lesen``.
    """
    kind = history_kind_for(ctx, SETLIST_KIND)
    return render_history(
        request,
        db,
        ctx,
        kind,
        setlist.id,
        url=f"/g/{ctx.group.slug}/setlists/{setlist.id}/history",
        event=event,
        page=page,
        per_page=per_page,
    )


@router.post("")
def add_setlist_correction(
    request: Request,
    ctx: GroupAccess,
    setlist: GroupSetlist,
    db: DbSession,
    note: Annotated[str, Form(max_length=2000)],
) -> Response:
    """Adds a correction to the history of a setlist; blank notes are ignored.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param setlist: Setlist from the path, already checked against the group.
    :param db: Database session of the request.
    :param note: Text of the correction.
    :return: Redirect to the setlist.
    :raises HTTPException: 403 without ``noten.schreiben``.
    """
    kind = history_kind_for(ctx, SETLIST_KIND, write=True)
    if note.strip():
        add_correction(db, ctx, kind, setlist.id, note.strip())
        db.commit()
        flash(request, _("Korrektur eingetragen."))
    return RedirectResponse(
        f"/g/{ctx.group.slug}/setlists/{setlist.id}#verlauf", status.HTTP_303_SEE_OTHER
    )
