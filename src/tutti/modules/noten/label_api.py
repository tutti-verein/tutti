# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON route for labels of score sets (#216): the app sends a selection and gets the PDF.

Same selection as the web page (``modules.noten.labels``): chosen ids or the filters of the score
list, narrowed by a range of archive numbers. Needs ``noten.schreiben``.
"""

import uuid
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import Response
from pydantic import Field

from tutti.api.answers import PDF, file_answer
from tutti.api.errors import ApiError, refused_field
from tutti.api.models import RequestModel
from tutti.db import DbSession
from tutti.i18n import _
from tutti.labels.layouts import DEFAULT_LAYOUT, LAYOUTS, LayoutKey
from tutti.labels.render import MAX_LABELS, render_labels
from tutti.models import ScoreSetStatus
from tutti.modules.noten.access import ApiWriteAccess
from tutti.modules.noten.catalog.service import ScoreFilters
from tutti.modules.noten.labels import LabelSelection, score_set_labels, selected_score_sets
from tutti.ratelimit import enforce

router = APIRouter(prefix="/api/v1/g/{slug}/scores/labels", tags=["noten"])


class LabelInput(RequestModel):
    """Which score sets get a label, in which format."""

    layout: LayoutKey = Field(DEFAULT_LAYOUT, description="Key from GET /api/v1/labels/layouts")
    start: int = Field(1, ge=1, le=100, description="Position of the first label on the sheet")
    score_set_ids: list[uuid.UUID] = Field(
        [], max_length=MAX_LABELS, description="Chosen score sets; when given, filters are ignored"
    )
    q: str = Field("", max_length=200, description="Search term of the score list")
    composer: str = Field("", max_length=200)
    genre: str = Field("", max_length=200)
    status: ScoreSetStatus | None = None
    loan: Literal["lent", "overdue"] | None = None
    archive_from: str = Field(
        "", max_length=64, description="First archive number, inclusive; filters only"
    )
    archive_to: str = Field(
        "", max_length=64, description="Last archive number, inclusive; filters only"
    )


@router.post("", response_class=Response, responses=file_answer(PDF))
def score_set_label_pdf(
    request: Request, ctx: ApiWriteAccess, db: DbSession, data: LabelInput
) -> Response:
    """Draws labels for a selection of score sets, ordered by archive number.

    :param request: Current request.
    :param ctx: Group context with ``noten.schreiben``.
    :param db: Database session of the request.
    :param data: Selection, format and start position.
    :return: The PDF.
    :raises HTTPException: 422 for an unknown format, a start beyond the sheet, an empty
        selection or more than ``MAX_LABELS`` score sets, 429 above the limit.
    """
    # A read-only account is turned away by ApiWriteAccess already, POST is a write
    enforce(request, "labels", str(ctx.user.id))
    layout = LAYOUTS.get(data.layout)
    if layout is None:
        raise refused_field("layout", _("Unbekanntes Etikettenformat."))
    if data.start > layout.per_page:
        raise refused_field(
            "start", _("Die Startposition liegt zwischen 1 und {max}.").format(max=layout.per_page)
        )
    selection = LabelSelection(
        ids=tuple(data.score_set_ids),
        filters=ScoreFilters(
            query=data.q.strip(),
            composer=data.composer,
            genre=data.genre,
            status=data.status,
            loan=data.loan,
        ),
        archive_from=data.archive_from.strip(),
        archive_to=data.archive_to.strip(),
    )
    score_sets = selected_score_sets(db, ctx.group.id, selection)
    if not score_sets:
        message = _("Keine Notensätze in dieser Auswahl.")
        # The filters find nothing only together, none of them is the wrong one
        fields = [("score_set_ids", message)] if data.score_set_ids else []
        raise ApiError(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid", message, fields=fields)
    if len(score_sets) > MAX_LABELS:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            _("Höchstens {max} Etiketten auf einmal.").format(max=MAX_LABELS),
        )
    labels = score_set_labels(db, request.app.state.settings, ctx.group, score_sets)
    db.commit()
    return Response(
        render_labels(labels, layout, data.start),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="etiketten-{ctx.group.slug}.pdf"'},
    )
