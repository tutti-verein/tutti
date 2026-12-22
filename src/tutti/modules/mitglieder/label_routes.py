# SPDX-License-Identifier: AGPL-3.0-or-later
"""Address labels of the card index as a PDF download (#723).

``GET /g/<slug>/register/lists/labels.pdf`` prints the people the filters of the member list find
on A4 label sheets. Reading needs ``mitglieder.lesen``. The path is a fixed one, so the router
comes before the lists (``/{list_kind}.pdf``).
"""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response

from tutti.access import GroupAccess
from tutti.db import DbSession
from tutti.filestore import content_disposition
from tutti.groups.routes import not_found
from tutti.i18n import _
from tutti.labels.layouts import DEFAULT_LAYOUT, LAYOUTS
from tutti.modules.mitglieder import lists
from tutti.modules.mitglieder import people as service
from tutti.modules.mitglieder.access import account_scope
from tutti.modules.mitglieder.label_pdf import render_address_labels
from tutti.modules.mitglieder.people_routes import parse_day, parse_id

router = APIRouter(prefix="/g/{slug}/register/lists", tags=["register"])

Params = Annotated[str, Query(max_length=200)]


@router.get("/labels.pdf", response_class=Response)
def labels_pdf(
    ctx: GroupAccess,
    db: DbSession,
    layout: Params = DEFAULT_LAYOUT,
    start: Annotated[int, Query(ge=1, le=100)] = 1,
    q: Params = "",
    status: Params = "",
    area: Params = "",
    function: Params = "",
    instrument: Params = "",
    on: Params = "",
) -> Response:
    """Sends address labels for the people of the filters.

    :param ctx: Group context with ``mitglieder.lesen``.
    :param db: Database session of the request.
    :param layout: Key of a label format (``tutti.labels.layouts``).
    :param start: Position of the first label on the first sheet.
    :param q: Words of the search.
    :param status: Id of a status.
    :param area: Id of an area.
    :param function: Id of a function.
    :param instrument: Id of an instrument.
    :param on: Reference day (ISO).
    :return: The PDF.
    :raises HTTPException: 404 for an unknown format or sort, 422 without an address or with a
        start outside the sheet.
    """
    chosen = LAYOUTS.get(layout)
    if chosen is None:
        raise not_found()
    try:
        rows, cut = lists.collect_people(
            db,
            account_scope(ctx),
            service.PeopleFilter(
                query=q.strip(),
                status_id=parse_id(status),
                area_id=parse_id(area),
                function_id=parse_id(function),
                instrument_id=parse_id(instrument),
                on=parse_day(on),
                sort="name",
            ),
        )
    except service.RegisterPersonError as error:
        raise not_found() from error
    if cut:
        raise HTTPException(
            422, _("Höchstens {max} Etiketten auf einmal.").format(max=lists.MAX_PEOPLE)
        )
    try:
        data = render_address_labels([row.person for row in rows], chosen, start)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return Response(
        data,
        media_type="application/pdf",
        headers={"Content-Disposition": content_disposition("attachment", "labels.pdf")},
    )
