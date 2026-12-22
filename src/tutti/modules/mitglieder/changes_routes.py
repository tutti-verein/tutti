# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web page "Geänderte Daten" (#715): what members changed on their own sheets, for the keeper.

Below ``/g/{slug}/register/changes``. Reading the list and ticking a notice off need
``mitglieder.bearbeiten``; the registry has checked ``mitglieder.lesen`` before. A notice names
the person, the part (address, contact, sharing, consent), when and by whom, never the values
(``changes.py``); "Zur Person" leads to the master sheet where the keeper sees the data and the
history. A notice of another club answers 404 like an unknown one.
"""

import uuid

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.modules.mitglieder import changes as service
from tutti.modules.mitglieder.access import RegisterWriteAccess, account_scope
from tutti.modules.mitglieder.people import display_name
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/register/changes", tags=["register"])


@router.get("", response_class=HTMLResponse)
def changes_page(request: Request, ctx: RegisterWriteAccess, db: DbSession) -> HTMLResponse:
    """Lists the open notices of the club.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :return: Rendered page, the oldest notice first.
    """
    rows = service.open_notices(db, account_scope(ctx))
    return templates.TemplateResponse(
        request,
        "mitglieder/changes.html",
        {
            "ctx": ctx,
            "rows": rows,
            "part_labels": service.PART_LABELS,
            "base": f"/g/{ctx.group.slug}/register",
            "name_of": display_name,
        },
    )


@router.post("/{notice_id}/done", response_model=None)
def notice_done(
    request: Request, ctx: RegisterWriteAccess, db: DbSession, notice_id: uuid.UUID
) -> RedirectResponse:
    """Ticks a notice off.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param notice_id: Id from the path.
    :return: Redirect to the list with a toast.
    :raises HTTPException: 404 for an unknown notice or one of another club.
    """
    try:
        service.mark_done(db, account_scope(ctx), notice_id, ctx.user.id)
    except service.ChangeNoticeError as error:
        raise not_found() from error
    db.commit()
    flash(request, _("Als erledigt markiert."))
    return redirect_to(f"/g/{ctx.group.slug}/register/changes")
