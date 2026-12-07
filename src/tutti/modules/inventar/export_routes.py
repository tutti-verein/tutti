# SPDX-License-Identifier: AGPL-3.0-or-later
"""Download of the inventory as CSV or Excel file from the item list (#205).

``GET /g/{slug}/inventory/export`` reads the query of an item list (area, search, filters, sort
order, ticked rows ``id``) plus ``format`` and answers with the file. Without ``area`` it takes
all areas, which the start page of the inventory offers. Reading the inventory is enough: the
file holds what the list shows the member (see ``export.py``). The query is shared with the API
(``export_api.py``) through ``ExportQuery``. The router comes before the item routes, so
``/inventory/export`` is not taken for an area.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import Response

from tutti.access import GroupAccess, GroupContext
from tutti.clock import today
from tutti.db import DbSession
from tutti.i18n import _
from tutti.models import ItemCondition
from tutti.modules.inventar.export import (
    FORMATS,
    MAX_EXPORT,
    ExportTooLargeError,
    build_export,
    file_name,
    render,
)
from tutti.modules.inventar.german import german
from tutti.modules.inventar.sharing import ORIGINS, SORTS, STATUSES, ItemFilters
from tutti.modules.inventar.sizes import has_sizes
from tutti.modules.inventar.types import TYPES_BY_KEY, ItemType, has_field
from tutti.ratelimit import enforce

router = APIRouter(prefix="/g/{slug}/inventory/export", tags=["inventar"])


def _uuid_or_none(value: str) -> uuid.UUID | None:
    """Reads an id from the query string, ignoring anything else.

    :param value: The value sent.
    :return: The id, ``None`` when it is empty or no id.
    """
    try:
        return uuid.UUID(value) if value else None
    except ValueError:
        return None


class ExportQuery:
    """The query string of an export, read once as a dependency by the page and the API."""

    def __init__(
        self,
        file_format: Annotated[str, Query(alias="format", max_length=8)] = "xlsx",
        id: Annotated[list[uuid.UUID], Query(max_length=MAX_EXPORT)] = [],  # noqa: A002, B006
        area: Annotated[str, Query(max_length=32)] = "",
        q: Annotated[str, Query(max_length=200)] = "",
        category: Annotated[str, Query(max_length=64)] = "",
        category_id: Annotated[str, Query(max_length=64)] = "",
        condition: Annotated[str, Query(max_length=32)] = "",
        location: Annotated[str, Query(max_length=200)] = "",
        size: Annotated[str, Query(max_length=100)] = "",
        cut: Annotated[str, Query(max_length=100)] = "",
        name: Annotated[str, Query(max_length=200)] = "",
        origin: Annotated[str, Query(max_length=16)] = "",
        status_filter: Annotated[str, Query(alias="status", max_length=32)] = "",
        sort: Annotated[str, Query(max_length=16)] = "",
    ) -> None:
        """Reads the query; unknown filter values are ignored like in the item list.

        :param file_format: ``csv`` or ``xlsx`` (``format``).
        :param id: Ticked rows of the list; when given, only these of the matching items.
        :param area: Key of the area (``instrument``), empty for all areas.
        :param q: Search term of the item list.
        :param category: Id of a category (name of the list form), unknown values are ignored.
        :param category_id: The same under the name of the item list of the API.
        :param condition: Condition, unknown values are ignored.
        :param location: Storage location.
        :param size: Size, only in areas with sizes.
        :param cut: Cut, only in areas with cuts (#493).
        :param name: Exact name.
        :param origin: ``own`` or ``shared``, other values give both.
        :param status_filter: Status filter of the list (``status``), unknown values give the items
            in use.
        :param sort: Sort order of the list, unknown values sort by inventory number.
        """
        category = category or category_id
        # Parameters sent with a value nobody knows: the page ignores them, the API refuses them
        self.invalid = [
            label
            for label, sent, known in (
                ("category", category, _uuid_or_none(category) is not None),
                ("condition", condition, condition in ItemCondition),
                ("origin", origin, origin in ORIGINS),
                ("status", status_filter, status_filter in STATUSES),
                ("sort", sort, sort in SORTS),
            )
            if sent and not known
        ]
        self.file_format = file_format
        self.area_key = area
        self.area: ItemType | None = TYPES_BY_KEY.get(area)
        self.ids = tuple(id)
        self.filters = ItemFilters(
            query=q.strip(),
            category_id=_uuid_or_none(category),
            condition=ItemCondition(condition) if condition in ItemCondition else None,
            location=location.strip(),
            size=size.strip() if self.area is not None and has_sizes(self.area.key) else "",
            cut=cut.strip() if self.area is not None and has_field(self.area.key, "cut") else "",
            name=name.strip(),
            origin=origin if origin in ORIGINS else "",
            status=status_filter if status_filter in STATUSES else "",
            sort=sort if sort in SORTS else "number",
        )


def export_response(
    request: Request, db: DbSession, ctx: GroupContext, query: ExportQuery
) -> Response:
    """Builds the file of an export and answers with it as a download.

    :param request: Current request, for the rate limit.
    :param db: Database session of the request.
    :param ctx: Group context with read access to the inventory.
    :param query: Format, area, filters and ticked rows.
    :return: The file with ``Content-Disposition: attachment``.
    :raises HTTPException: 422 for an unknown format or area or too many items, 429 above the
        rate limit ``export``.
    """
    if query.file_format not in FORMATS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, _("Format: csv oder xlsx."))
    if query.area_key and query.area is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, _("Diesen Bereich gibt es nicht.")
        )
    enforce(request, "export", str(ctx.user.id))
    try:
        export = build_export(db, ctx, query.area, query.filters, query.ids)
    except ExportTooLargeError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error
    sheet = german(query.area.label) if query.area is not None else "Inventar"
    name = file_name(ctx.group.slug, query.area, query.file_format, today())
    return Response(
        render(export, query.file_format, sheet),
        media_type=FORMATS[query.file_format],
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            # Purchase data and names of recipients: never in a shared cache
            "Cache-Control": "private, no-store",
        },
    )


@router.get("", response_class=Response)
def export_page(
    request: Request, ctx: GroupAccess, db: DbSession, query: Annotated[ExportQuery, Depends()]
) -> Response:
    """Downloads the items of a list, or of all areas, as CSV or Excel file.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the module switch and the read permission.
    :param db: Database session of the request.
    :param query: Format, area, filters and ticked rows.
    :return: The file.
    """
    return export_response(request, db, ctx, query)
