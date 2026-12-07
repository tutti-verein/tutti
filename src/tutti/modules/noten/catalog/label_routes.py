# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages for printing labels of score sets (#216): choose, preview, download the PDF.

All three routes read the same query: ``id`` (repeated) for chosen score sets, otherwise the
filters of the score list, plus a range of archive numbers, the format and the start position on
a partly used sheet. They need ``noten.schreiben``, labels are work of the archive. The router
comes before the catalog router, so ``/scores/labels`` is not taken for a score set id.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, Response

from tutti.access import READ_ONLY_MESSAGE
from tutti.db import DbSession
from tutti.i18n import N_, _
from tutti.labels.layouts import DEFAULT_LAYOUT, LAYOUTS
from tutti.labels.render import MAX_LABELS, preview_png, render_labels
from tutti.links.service import may_create_links
from tutti.models import ScoreSetStatus
from tutti.modules.noten.access import WriteAccess
from tutti.modules.noten.catalog.service import LOAN_FILTERS, ScoreFilters
from tutti.modules.noten.labels import LabelSelection, score_set_labels, selected_score_sets
from tutti.ratelimit import enforce
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/scores/labels")

TOO_MANY = N_("Höchstens {max} Etiketten auf einmal, bitte die Auswahl eingrenzen.")
NOTHING = N_("Keine Notensätze in dieser Auswahl.")


def check_drawing(request: Request, ctx: WriteAccess) -> None:
    """Turns away drawing labels in a read-only account and limits how often they are drawn.

    Labels store the missing short links, which a read-only account takes no more; rendering up
    to ``MAX_LABELS`` QR codes is costly, hence the limit.

    :param request: Current request.
    :param ctx: Group context with ``noten.schreiben``.
    :raises HTTPException: 403 in a read-only account, 429 above the limit.
    """
    if not may_create_links(ctx.group):
        raise HTTPException(status.HTTP_403_FORBIDDEN, READ_ONLY_MESSAGE)
    enforce(request, "labels", str(ctx.user.id))


class LabelQuery:
    """The query string shared by the three routes, read once as a dependency."""

    def __init__(
        self,
        id: Annotated[list[uuid.UUID], Query(max_length=MAX_LABELS)] = [],  # noqa: A002, B006
        q: Annotated[str, Query(max_length=200)] = "",
        composer: Annotated[str, Query(max_length=200)] = "",
        genre: Annotated[str, Query(max_length=200)] = "",
        status: Annotated[str, Query(max_length=32)] = "",
        loan: Annotated[str, Query(max_length=16)] = "",
        archive_from: Annotated[str, Query(max_length=64)] = "",
        archive_to: Annotated[str, Query(max_length=64)] = "",
        layout: Annotated[str, Query(max_length=32)] = DEFAULT_LAYOUT,
        start: Annotated[int, Query(ge=1, le=100)] = 1,
    ) -> None:
        """Reads the query.

        :param id: Chosen score sets; when given, filters are ignored.
        :param q: Search term of the score list.
        :param composer: Composer filter.
        :param genre: Genre filter.
        :param status: Status filter, unknown values are ignored.
        :param loan: ``lent`` or ``overdue``, other values are ignored.
        :param archive_from: First archive number of the range.
        :param archive_to: Last archive number of the range.
        :param layout: Key of the label format, unknown keys give the default.
        :param start: Position of the first label on a partly used sheet.
        """
        self.selection = LabelSelection(
            ids=tuple(id),
            filters=ScoreFilters(
                query=q.strip(),
                composer=composer,
                genre=genre,
                status=ScoreSetStatus(status) if status in ScoreSetStatus else None,
                loan=loan if loan in LOAN_FILTERS else None,
            ),
            archive_from=archive_from.strip(),
            archive_to=archive_to.strip(),
        )
        self.layout = LAYOUTS.get(layout, LAYOUTS[DEFAULT_LAYOUT])
        # A start beyond the sheet starts at its first position
        self.start = start if start <= self.layout.per_page else 1
        self.values = {
            "id": [str(score_set_id) for score_set_id in id],
            "q": q,
            "composer": composer,
            "genre": genre,
            "status": status,
            "loan": loan,
            "archive_from": archive_from,
            "archive_to": archive_to,
            "layout": self.layout.key,
            "start": self.start,
        }


@router.get("", response_class=HTMLResponse)
def label_page(
    request: Request, ctx: WriteAccess, db: DbSession, query: Annotated[LabelQuery, Depends()]
) -> HTMLResponse:
    """Shows the choice of format and start position with a preview of the first sheet.

    :param request: Current request.
    :param ctx: Group context with ``noten.schreiben``.
    :param db: Database session of the request.
    :param query: Selection, format and start position.
    :return: The page.
    """
    score_sets = selected_score_sets(db, ctx.group.id, query.selection)
    if not may_create_links(ctx.group):
        error: str | None = READ_ONLY_MESSAGE
    elif len(score_sets) > MAX_LABELS:
        error = _(TOO_MANY).format(max=MAX_LABELS)
    else:
        error = _(NOTHING) if not score_sets else None
    return templates.TemplateResponse(
        request,
        "scores/labels.html",
        {
            "ctx": ctx,
            "score_sets": score_sets[:MAX_LABELS],
            "count": min(len(score_sets), MAX_LABELS),
            "error": error,
            "layouts": LAYOUTS.values(),
            "layout": query.layout,
            "values": query.values,
        },
    )


@router.get("/preview.png", response_class=Response)
def label_preview(
    request: Request, ctx: WriteAccess, db: DbSession, query: Annotated[LabelQuery, Depends()]
) -> Response:
    """Draws the first sheet of the labels with the edges of the cells.

    :param request: Current request.
    :param ctx: Group context with ``noten.schreiben``.
    :param db: Database session of the request.
    :param query: Selection, format and start position.
    :return: The PNG; an empty answer (204) when nothing is selected.
    :raises HTTPException: 403 in a read-only account, 429 above the limit.
    """
    check_drawing(request, ctx)
    score_sets = selected_score_sets(db, ctx.group.id, query.selection)[: query.layout.per_page]
    if not score_sets:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    labels = score_set_labels(db, request.app.state.settings, ctx.group, score_sets)
    db.commit()
    return Response(
        preview_png(labels, query.layout, query.start),
        media_type="image/png",
        headers={"Cache-Control": "private, no-store"},
    )


@router.get(".pdf", response_class=Response)
def label_pdf(
    request: Request, ctx: WriteAccess, db: DbSession, query: Annotated[LabelQuery, Depends()]
) -> Response:
    """Sends the labels as PDF to print.

    :param request: Current request.
    :param ctx: Group context with ``noten.schreiben``.
    :param db: Database session of the request.
    :param query: Selection, format and start position.
    :return: The PDF as download.
    :raises HTTPException: 422 for an empty selection or more than ``MAX_LABELS`` score sets,
        403 in a read-only account, 429 above the limit.
    """
    check_drawing(request, ctx)
    score_sets = selected_score_sets(db, ctx.group.id, query.selection)
    if not score_sets or len(score_sets) > MAX_LABELS:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            _(NOTHING) if not score_sets else _(TOO_MANY).format(max=MAX_LABELS),
        )
    labels = score_set_labels(db, request.app.state.settings, ctx.group, score_sets)
    db.commit()
    return Response(
        render_labels(labels, query.layout, query.start),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="etiketten-{ctx.group.slug}.pdf"',
            "Cache-Control": "private, no-store",
        },
    )
