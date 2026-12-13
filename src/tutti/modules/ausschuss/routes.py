# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages of the committee module below ``/g/{slug}/committee``.

The start page (#590, #600: what is coming up) and the search (#600). The other pages of the module
live in the files next to this one. Reading needs the read permission of the module (checked by
the registry), so a plain member gets 403 and a group with the module off 404.
"""

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from tutti.access import GroupAccess
from tutti.db import DbSession
from tutti.modules.ausschuss.access import WRITE
from tutti.modules.ausschuss.appointments import STATUS_LABELS as APPOINTMENT_STATUS_LABELS
from tutti.modules.ausschuss.meetings import MEETING_STATUS_LABELS
from tutti.modules.ausschuss.offices import elections_due
from tutti.modules.ausschuss.overview import overview
from tutti.modules.ausschuss.search import HIT_KIND_LABELS, MAX_QUERY
from tutti.modules.ausschuss.search_views import search_page
from tutti.modules.ausschuss.setup_forms import committee_path
from tutti.modules.ausschuss.topic_views import topic_dialog
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/committee", tags=["committee"])


@router.get("", response_class=HTMLResponse)
def committee_index(request: Request, ctx: GroupAccess, db: DbSession) -> HTMLResponse:
    """Shows the start page of the committee module: what is coming up (#600).

    :param request: Current request.
    :param ctx: Group context; the registry has checked the module switch and the read permission.
    :param db: Database session of the request.
    :return: Rendered page with the next meeting, tasks, invitations, birthdays, minutes and the
        number of elections due (#753, counts only, no names); a
        confidential item is neither listed nor counted without ``ausschuss.vertraulich``.
    """
    return templates.TemplateResponse(
        request,
        "ausschuss/index.html",
        {
            "ctx": ctx,
            "base": committee_path(ctx),
            "view": overview(db, ctx),
            "elections": elections_due(db, ctx.group),
            "dialog": topic_dialog(db, ctx) if ctx.can(WRITE) else None,
            "status_labels": MEETING_STATUS_LABELS,
            "appointment_labels": APPOINTMENT_STATUS_LABELS,
            "max_query": MAX_QUERY,
        },
    )


@router.get("/search", response_class=HTMLResponse)
def committee_search_page(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    q: str = "",
    year: str = "",
    rubric: str = "",
    page: str = "",
) -> HTMLResponse:
    """Shows the search in everything the committee discussed (#600).

    :param request: Current request.
    :param ctx: Group context; the registry has checked the module switch and the read permission.
    :param db: Database session of the request.
    :param q: The text to find; empty shows the empty form.
    :param year: Only meetings of this year.
    :param rubric: Only this rubric (an id).
    :param page: Page of hits, from 1.
    :return: Rendered page; without ``ausschuss.vertraulich`` confidential objects are neither
        found nor counted.
    """
    return templates.TemplateResponse(
        request,
        "ausschuss/search.html",
        {
            "ctx": ctx,
            "base": committee_path(ctx),
            "view": search_page(db, ctx, q, year, rubric, page),
            "status_labels": MEETING_STATUS_LABELS,
            "kind_labels": HIT_KIND_LABELS,
            "max_query": MAX_QUERY,
        },
    )
