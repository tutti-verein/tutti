# SPDX-License-Identifier: AGPL-3.0-or-later
"""PDF downloads of the master sheets (#723): one person and a collection by the list filters.

Reading needs ``mitglieder.lesen`` (the registry checks it with the module switch). The memo goes
on the page only for ``mitglieder.bearbeiten``, bank data never. The collection takes the same
filters as the member list, so "print what I see" works; a person of another club answers 404.
This router comes before ``people_router`` in the module: ``sheets.pdf`` is a fixed path that the
route ``/{person_id}`` must not take for an id.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi.responses import Response

from tutti.access import GroupAccess
from tutti.db import DbSession
from tutti.filestore import content_disposition, file_store
from tutti.groups.routes import not_found
from tutti.modules.mitglieder import people as service
from tutti.modules.mitglieder.access import FEES, WRITE, account_scope
from tutti.modules.mitglieder.people_routes import parse_day, parse_id, parse_incomplete
from tutti.modules.mitglieder.person_pdf import MAX_PEOPLE, load_collection, render_collection

router = APIRouter(prefix="/g/{slug}/register/people", tags=["register"])


def _pdf(data: bytes, name: str) -> Response:
    """Wraps PDF bytes in a download response.

    :param data: The file.
    :param name: File name without the extension.
    :return: The response.
    """
    return Response(
        data,
        media_type="application/pdf",
        headers={"Content-Disposition": content_disposition("attachment", f"{name}.pdf")},
    )


@router.get("/sheets.pdf", response_class=Response)
def sheets_pdf(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    q: Annotated[str, Query(max_length=200)] = "",
    status: Annotated[str, Query(max_length=40)] = "",
    area: Annotated[str, Query(max_length=40)] = "",
    function: Annotated[str, Query(max_length=40)] = "",
    instrument: Annotated[str, Query(max_length=40)] = "",
    on: Annotated[str, Query(max_length=10)] = "",
    sort: Annotated[str, Query(max_length=12)] = "number",
    former: Annotated[str, Query(max_length=1)] = "",
    unguarded: Annotated[str, Query(max_length=1)] = "",
    incomplete: Annotated[str, Query(max_length=10)] = "",
    field: Annotated[str, Query(max_length=40)] = "",
    field_value: Annotated[str, Query(max_length=500)] = "",
) -> Response:
    """Sends the master sheets of the people the list filters find, one page each.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.lesen``.
    :param db: Database session of the request.
    :param q: Words that must all match name, number, city or a contact value.
    :param status: Id of a status.
    :param area: Id of an area.
    :param function: Id of a function.
    :param instrument: Id of an instrument.
    :param on: Reference day (ISO), today when empty or invalid.
    :param sort: Sort key of the list.
    :param former: ``1`` to include people who left or died (#724).
    :param unguarded: ``1`` for minors without a guardian only (#716).
    :param incomplete: Only people who lack something (#722), as in the list.
    :param field: Id of a custom field (#716).
    :param field_value: The wanted value of that field.
    :return: The PDF; at most ``MAX_PEOPLE`` people.
    :raises HTTPException: 404 for an unknown sort key.
    """
    day = parse_day(on)
    flt = service.PeopleFilter(
        query=q.strip(),
        status_id=parse_id(status),
        area_id=parse_id(area),
        function_id=parse_id(function),
        instrument_id=parse_id(instrument),
        on=day,
        former=former == "1",
        unguarded=unguarded == "1",
        incomplete=parse_incomplete(incomplete, sees_fees=ctx.can(FEES)),
        field_id=parse_id(field) if field_value.strip() else None,
        field_value=field_value.strip(),
        sort=sort,
        page=1,
        per_page=100,
    )
    ids: list[uuid.UUID] = []
    try:
        while len(ids) < MAX_PEOPLE:
            page = service.list_people(db, account_scope(ctx), flt, can_edit=ctx.can(WRITE))
            ids += [row.person.id for row in page.rows]
            if page.page * page.per_page >= page.total:
                break
            flt = service.PeopleFilter(**{**flt.__dict__, "page": page.page + 1})
        collection = load_collection(
            db,
            ctx.group,
            file_store(request.app.state.settings),
            account_scope(ctx),
            ids,
            on=day,
            with_memo=ctx.can(WRITE),
        )
    except service.RegisterPersonError as error:
        raise not_found() from error
    return _pdf(render_collection(collection), "stammblaetter")


@router.get("/{person_id}/sheet.pdf", response_class=Response)
def sheet_pdf(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    person_id: uuid.UUID,
    on: Annotated[str, Query(max_length=10)] = "",
) -> Response:
    """Sends the master sheet of one person.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.lesen``.
    :param db: Database session of the request.
    :param person_id: The person.
    :param on: Reference day (ISO), today when empty or invalid.
    :return: The PDF.
    :raises HTTPException: 404 for an unknown person or one of another club.
    """
    try:
        collection = load_collection(
            db,
            ctx.group,
            file_store(request.app.state.settings),
            account_scope(ctx),
            [person_id],
            on=parse_day(on),
            with_memo=ctx.can(WRITE),
        )
    except service.RegisterPersonError as error:
        raise not_found() from error
    return _pdf(render_collection(collection), f"stammblatt-{collection.pages[0].number}")
