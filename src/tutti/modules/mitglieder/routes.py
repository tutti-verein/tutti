# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages of the module "Mitgliederverwaltung" below ``/g/{slug}/register``.

The start page (#708, #725) shows the figures, the age chart, the average age per area and what is
coming up. Reading needs the read permission of the module (checked by the registry), so a plain
member gets 403 and a group with the module off 404.
"""

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from tutti.access import GroupAccess
from tutti.clock import today
from tutti.db import DbSession
from tutti.modules.mitglieder.access import account_scope
from tutti.modules.mitglieder.start import ANNIVERSARY_STEP, SOON_DAYS, upcoming
from tutti.modules.mitglieder.stats import area_ages
from tutti.stats.overview import overview_charts, overview_figures
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/register", tags=["register"])


@router.get("", response_class=HTMLResponse)
def register_index(request: Request, ctx: GroupAccess, db: DbSession) -> HTMLResponse:
    """Shows the start page of the member records.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the module switch and the read permission.
    :param db: Database session of the request.
    :return: Rendered page: figures and charts for every reader, then what is coming up; the
        blocks of notices, mandates and retention periods only for who holds the right to them.
    """
    return templates.TemplateResponse(
        request,
        "mitglieder/index.html",
        {
            "ctx": ctx,
            "figures": overview_figures(db, ctx, "mitglieder"),
            "charts": overview_charts(db, ctx, "mitglieder"),
            "areas": area_ages(db, account_scope(ctx), today()),
            "soon": upcoming(db, ctx),
            "soon_days": SOON_DAYS,
            "anniversary_step": ANNIVERSARY_STEP,
        },
    )
