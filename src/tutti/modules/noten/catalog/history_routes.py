# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages of the history of a score set (#224): the part "Verlauf" and corrections.

The score set comes from the group check of the catalog, everything else from the shared helpers
of ``tutti.history``. Reading and correcting need ``noten.schreiben``.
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
from tutti.modules.noten.catalog.routes import GroupScoreSet
from tutti.modules.noten.catalog.service import SCORE_SET_KIND

router = APIRouter(prefix="/g/{slug}/scores/{score_set_id}/history", tags=["history"])


def history_url(slug: str, score_set_id: object) -> str:
    """Builds the path of the history of a score set.

    :param slug: Slug of the group.
    :param score_set_id: Id of the score set.
    :return: Path below the score set.
    """
    return f"/g/{slug}/scores/{score_set_id}/history"


@router.get("", response_class=HTMLResponse)
def score_set_history(
    request: Request,
    ctx: GroupAccess,
    score_set: GroupScoreSet,
    db: DbSession,
    event: Annotated[str | None, Query(max_length=32)] = None,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    per_page: Annotated[str, Query(max_length=8)] = "",
) -> HTMLResponse:
    """Returns the part "Verlauf" of a score set, newest first.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param score_set: Score set from the path, already checked against the group.
    :param db: Database session of the request.
    :param event: Only this event.
    :param page: Page from 1.
    :param per_page: Events per page, one of ``history.views.WEB_PAGE_SIZES``.
    :return: Rendered part.
    """
    kind = history_kind_for(ctx, SCORE_SET_KIND)
    return render_history(
        request,
        db,
        ctx,
        kind,
        score_set.id,
        url=history_url(ctx.group.slug, score_set.id),
        event=event,
        page=page,
        per_page=per_page,
    )


@router.post("")
def add_score_set_correction(
    request: Request,
    ctx: GroupAccess,
    score_set: GroupScoreSet,
    db: DbSession,
    note: Annotated[str, Form(max_length=2000)],
) -> Response:
    """Adds a correction to the history of a score set; blank notes are ignored.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param score_set: Score set from the path, already checked against the group.
    :param db: Database session of the request.
    :param note: Text of the correction.
    :return: Redirect to the score set.
    """
    kind = history_kind_for(ctx, SCORE_SET_KIND, write=True)
    if note.strip():
        add_correction(db, ctx, kind, score_set.id, note.strip())
        db.commit()
        flash(request, _("Korrektur eingetragen."))
    return RedirectResponse(
        f"/g/{ctx.group.slug}/scores/{score_set.id}#verlauf", status.HTTP_303_SEE_OTHER
    )
