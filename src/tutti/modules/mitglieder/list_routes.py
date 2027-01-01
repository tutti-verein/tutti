# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages and downloads of the lists of the card index (#723): address, phone, birthdays and more.

``/register/lists`` shows the lists, ``/register/lists/<list_kind>`` one of them as a page with the
filters of the member list, ``<list_kind>.csv`` and ``<list_kind>.pdf`` download it. Reading needs
``mitglieder.lesen`` (the registry checks it with the module switch); consents and sharing levels
decide what a list shows (``lists.py``). An unknown kind answers 404. The fixed ``.csv`` and
``.pdf`` paths come before ``/{list_kind}``. The lists a club makes itself are in
``own_list_routes.py``.
"""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import select

from tutti.access import GroupAccess
from tutti.db import DbSession
from tutti.filestore import content_disposition, file_store
from tutti.groups.routes import not_found
from tutti.i18n import _
from tutti.labels.layouts import LAYOUTS
from tutti.models import Instrument, ValueKind
from tutti.modules.mitglieder import lists
from tutti.modules.mitglieder import people as service
from tutti.modules.mitglieder.access import WRITE, account_scope
from tutti.modules.mitglieder.fee_entities import entities
from tutti.modules.mitglieder.list_pdf import load_sheet, render_list
from tutti.modules.mitglieder.own_lists import all_lists
from tutti.modules.mitglieder.people_routes import choices, parse_day, parse_id
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/register/lists", tags=["register"])


def _parse_year(raw: str) -> int | None:
    """Reads the year of a list from the query.

    :param raw: The year as typed.
    :return: The year, ``None`` for an empty value.
    :raises RegisterPersonError: 422 for something that is no number.
    """
    if not raw.strip():
        return None
    try:
        return int(raw)
    except ValueError as error:
        raise service.RegisterPersonError(
            _("Das Jahr muss eine Zahl sein."), 422, field="year"
        ) from error


def _table(
    db: DbSession,
    ctx: GroupAccess,
    list_kind: str,
    q: str,
    status: str,
    area: str,
    function: str,
    instrument: str,
    on: str,
    first: str,
    last: str,
    year: str,
) -> lists.ListTable:
    """Builds the list a request asks for.

    :param db: Database session.
    :param ctx: Group context.
    :param list_kind: Kind of list from the path.
    :param q: Words of the search.
    :param status: Id of a status.
    :param area: Id of an area.
    :param function: Id of a function.
    :param instrument: Id of an instrument.
    :param on: Reference day (ISO).
    :param first: First day of the period (ISO), for birthdays and anniversaries.
    :param last: Last day of the period (ISO).
    :param year: Calendar year of the round birthdays.
    :return: The table.
    :raises HTTPException: 404 for an unknown kind, 422 for a period out of reach.
    """
    try:
        return lists.build_list(
            db,
            account_scope(ctx),
            list_kind,
            service.PeopleFilter(
                query=q.strip(),
                status_id=parse_id(status),
                area_id=parse_id(area),
                function_id=parse_id(function),
                instrument_id=parse_id(instrument),
                on=parse_day(on),
                sort="name",
            ),
            parse_day(first),
            parse_day(last),
            _parse_year(year),
        )
    except service.RegisterPersonError as error:
        if error.status == 422:
            raise HTTPException(422, str(error)) from error
        raise not_found() from error


def _year_urls(request: Request, year: int | None) -> tuple[str, str]:
    """Writes the links to the year before and after the shown one.

    :param request: Current request, its other filters stay.
    :param year: The shown year, ``None`` for a list without one.
    :return: Both addresses, empty for a list without a year or a year out of reach.
    """

    def link(wanted: int) -> str:
        """Writes the address of a year.

        :param wanted: The year.
        :return: The address, empty when the lists do not reach it.
        """
        if not lists.MIN_YEAR <= wanted <= lists.MAX_YEAR:
            return ""
        return f"?{request.url.include_query_params(year=wanted).query}"

    return ("", "") if year is None else (link(year - 1), link(year + 1))


Params = Annotated[str, Query(max_length=200)]


@router.get("", response_class=HTMLResponse)
def lists_index(request: Request, ctx: GroupAccess, db: DbSession) -> HTMLResponse:
    """Shows the lists to choose from, also the club's own (#1439), and the blank forms (#1429).

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.lesen``.
    :param db: Database session of the request.
    :return: The page.
    """
    return templates.TemplateResponse(
        request,
        "mitglieder/lists.html",
        {
            "ctx": ctx,
            "kinds": lists.KINDS,
            "descriptions": lists.DESCRIPTIONS,
            "base": f"/g/{ctx.group.slug}/register/lists",
            "forms": entities(db, account_scope(ctx)),
            "own_lists": all_lists(db, account_scope(ctx)),
            "can_write": ctx.can(WRITE),
        },
    )


@router.get("/{list_kind}.csv", response_class=Response)
def list_csv(
    ctx: GroupAccess,
    db: DbSession,
    list_kind: str,
    q: Params = "",
    status: Params = "",
    area: Params = "",
    function: Params = "",
    instrument: Params = "",
    on: Params = "",
    first: Params = "",
    last: Params = "",
    year: Params = "",
) -> Response:
    """Sends a list as CSV for spreadsheets and mail merge.

    :param ctx: Group context with ``mitglieder.lesen``.
    :param db: Database session of the request.
    :param list_kind: Kind of list.
    :param q: Words of the search.
    :param status: Id of a status.
    :param area: Id of an area.
    :param function: Id of a function.
    :param instrument: Id of an instrument.
    :param on: Reference day (ISO).
    :param first: First day of the period (ISO).
    :param last: Last day of the period (ISO).
    :param year: Calendar year of the round birthdays.
    :return: The CSV (semicolon, UTF-8 with byte order mark).
    :raises HTTPException: 404 for an unknown kind, 422 for a period out of reach.
    """
    table = _table(db, ctx, list_kind, q, status, area, function, instrument, on, first, last, year)
    return Response(
        lists.to_csv(table).encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": content_disposition("attachment", f"{list_kind}.csv")},
    )


@router.get("/{list_kind}.pdf", response_class=Response)
def list_pdf(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    list_kind: str,
    q: Params = "",
    status: Params = "",
    area: Params = "",
    function: Params = "",
    instrument: Params = "",
    on: Params = "",
    first: Params = "",
    last: Params = "",
    year: Params = "",
) -> Response:
    """Sends a list as PDF in the print design of the group.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.lesen``.
    :param db: Database session of the request.
    :param list_kind: Kind of list.
    :param q: Words of the search.
    :param status: Id of a status.
    :param area: Id of an area.
    :param function: Id of a function.
    :param instrument: Id of an instrument.
    :param on: Reference day (ISO).
    :param first: First day of the period (ISO).
    :param last: Last day of the period (ISO).
    :param year: Calendar year of the round birthdays.
    :return: The PDF.
    :raises HTTPException: 404 for an unknown kind, 422 for a period out of reach.
    """
    table = _table(db, ctx, list_kind, q, status, area, function, instrument, on, first, last, year)
    sheet = load_sheet(ctx.group, file_store(request.app.state.settings), table)
    return Response(
        render_list(sheet),
        media_type="application/pdf",
        headers={"Content-Disposition": content_disposition("attachment", f"{list_kind}.pdf")},
    )


@router.get("/{list_kind}", response_class=HTMLResponse)
def list_page(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    list_kind: str,
    q: Params = "",
    status: Params = "",
    area: Params = "",
    function: Params = "",
    instrument: Params = "",
    on: Params = "",
    first: Params = "",
    last: Params = "",
    year: Params = "",
) -> HTMLResponse:
    """Shows a list with its filters and the downloads.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.lesen``.
    :param db: Database session of the request.
    :param list_kind: Kind of list.
    :param q: Words of the search.
    :param status: Id of a status.
    :param area: Id of an area.
    :param function: Id of a function.
    :param instrument: Id of an instrument.
    :param on: Reference day (ISO).
    :param first: First day of the period (ISO).
    :param last: Last day of the period (ISO).
    :param year: Calendar year of the round birthdays.
    :return: The page.
    :raises HTTPException: 404 for an unknown kind, 422 for a period out of reach.
    """
    table = _table(db, ctx, list_kind, q, status, area, function, instrument, on, first, last, year)
    chosen = {
        "status": parse_id(status),
        "area": parse_id(area),
        "function": parse_id(function),
        "instrument": parse_id(instrument),
    }
    return templates.TemplateResponse(
        request,
        "mitglieder/list.html",
        {
            "ctx": ctx,
            "table": table,
            "kind": list_kind,
            "base": f"/g/{ctx.group.slug}/register/lists",
            "query": request.url.query,
            "q": q.strip(),
            "chosen": chosen,
            "on": table.on,
            "first": table.first,
            "last": table.last,
            "statuses": choices(db, ctx, ValueKind.STATUS, chosen["status"]),
            "areas": choices(db, ctx, ValueKind.AREA, chosen["area"]),
            "functions": choices(db, ctx, ValueKind.FUNCTION, chosen["function"]),
            "instruments": db.scalars(select(Instrument).order_by(Instrument.sort_order)).all(),
            "period": table.first is not None and table.year is None,
            # The same list one year on, with the filters of this one
            "year_urls": _year_urls(request, table.year),
            "years": (lists.MIN_YEAR, lists.MAX_YEAR),
            "label_layouts": LAYOUTS,
            "label_filters": {
                "q": q.strip(),
                "status": status,
                "area": area,
                "function": function,
                "instrument": instrument,
                "on": on,
            },
        },
    )
