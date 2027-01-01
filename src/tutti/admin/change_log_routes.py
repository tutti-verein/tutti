# SPDX-License-Identifier: AGPL-3.0-or-later
"""The page "Änderungsprotokoll" of the group administration (#1458).

It lists the changes of all modules, newest first. ``history.log`` decides what the reader sees;
``history.log_view`` words the entries for the page and the CSV file. This file reads the filters
from the address, so a filtered list can be passed on as a link.
"""

from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import HTMLResponse

from tutti.access import ChangeLogAccess
from tutti.db import DbSession
from tutti.forms import day_or_none
from tutti.history.log import LogFilter, log_choices, log_page
from tutti.history.log_view import MAX_ROWS, log_csv_answer, shown_entries
from tutti.modules import separate_logs
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/admin/change-log", tags=["admin"])

PAGE_SIZE = 50
Param = Annotated[str, Query(max_length=300)]


def log_filter(
    starts_on: Param = "",
    ends_on: Param = "",
    person: Param = "",
    module: Param = "",
    kind: Param = "",
    event: Param = "",
    origin: Param = "",
) -> LogFilter:
    """Reads the filters from the address; a day that is none is left out.

    :param starts_on: First day.
    :param ends_on: Last day.
    :param person: See ``LogFilter``.
    :param module: Key of a module.
    :param kind: Key of a kind of object; left out when it belongs to another module, which happens
        when only the module was changed in the form.
    :param event: Stored event.
    :param origin: Origin.
    :return: The filters.
    """
    return LogFilter(
        starts_on=day_or_none(starts_on),
        ends_on=day_or_none(ends_on),
        person=person,
        module=module,
        kind=kind if not module or kind.startswith(f"{module}.") else "",
        event=event,
        origin=origin,
    )


WantedLog = Annotated[LogFilter, Depends(log_filter)]


@router.get("", response_class=HTMLResponse)
def change_log_page(
    request: Request,
    ctx: ChangeLogAccess,
    db: DbSession,
    wanted: WantedLog,
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
) -> HTMLResponse:
    """Shows one page of the change log.

    :param request: Current request.
    :param ctx: Group context with ``gruppe.protokoll``.
    :param db: Database session of the request.
    :param wanted: The filters of the address.
    :param page: Page from 1; pages beyond the last show the last.
    :return: Rendered page.
    """
    result = log_page(db, ctx, wanted, offset=(page - 1) * PAGE_SIZE, limit=PAGE_SIZE)
    pages = max(1, -(-result.total // PAGE_SIZE))
    if page > pages:
        page = pages
        result = log_page(db, ctx, wanted, offset=(page - 1) * PAGE_SIZE, limit=PAGE_SIZE)
    return templates.TemplateResponse(
        request,
        "admin/change_log.html",
        {
            "ctx": ctx,
            "entries": shown_entries(ctx, result.entries),
            "total": result.total,
            "page": page,
            "pages": pages,
            "wanted": wanted,
            "more": bool(wanted.kind or wanted.event or wanted.origin),
            "choices": log_choices(db, ctx, wanted),
            "query": filter_query(wanted),
            "max_rows": MAX_ROWS,
            "separate_logs": separate_logs(ctx),
        },
    )


@router.get(".csv", response_class=Response)
def change_log_csv(
    request: Request, ctx: ChangeLogAccess, db: DbSession, wanted: WantedLog
) -> Response:
    """Sends the list as CSV with the filters of the page.

    :param request: Current request.
    :param ctx: Group context with ``gruppe.protokoll``.
    :param db: Database session of the request.
    :param wanted: The filters of the address.
    :return: The file as download.
    """
    return log_csv_answer(request, db, ctx, wanted)


def filter_query(wanted: LogFilter) -> str:
    """Writes the filters for the links to other pages of the list.

    :param wanted: The filters.
    :return: Encoded query without a leading ``?``, empty without filters.
    """
    values = {
        "starts_on": wanted.starts_on.isoformat() if wanted.starts_on else "",
        "ends_on": wanted.ends_on.isoformat() if wanted.ends_on else "",
        "person": wanted.person,
        "module": wanted.module,
        "kind": wanted.kind,
        "event": wanted.event,
        "origin": wanted.origin,
    }
    return urlencode({name: value for name, value in values.items() if value})
