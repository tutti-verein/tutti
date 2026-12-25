# SPDX-License-Identifier: AGPL-3.0-or-later
"""Export of the inventory as CSV or Excel file through the API (#205).

``GET /api/v1/g/{slug}/inventory/export`` takes the query of the item list
(``GET …/inventory/items``) without paging, plus ``format`` and repeated ``id``, and answers with
the same file as the page (``export_routes.export_response``). Unlike the page it refuses unknown
filter values with 422, like the item list of the API does.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import Response

from tutti.access import ApiGroupAccess
from tutti.api.errors import ApiError
from tutti.db import DbSession
from tutti.i18n import _
from tutti.modules.inventar.export_routes import ExportQuery, export_response

router = APIRouter(prefix="/api/v1/g/{slug}/inventory/export", tags=["inventar"])


@router.get(
    "",
    response_class=Response,
    responses={
        200: {
            "description": "The file, as download",
            "content": {
                "text/csv": {},
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": {},
            },
        }
    },
)
def export_items(
    request: Request, ctx: ApiGroupAccess, db: DbSession, query: Annotated[ExportQuery, Depends()]
) -> Response:
    """Downloads the items the group sees, filtered like the item list, as CSV or Excel file.

    :param request: Current request.
    :param ctx: Group context with ``inventar.lesen``.
    :param db: Database session of the request.
    :param query: Format, area, filters, sort order and chosen items.
    :return: The file.
    :raises HTTPException: 422 for an unknown format, area, filter value or sort order, or more
        than ``MAX_EXPORT`` items, 429 above the rate limit ``export``.
    """
    if query.invalid:
        # The category has two names, the one of the request belongs into ``errors``
        sent_as = {} if request.query_params.get("category") else {"category": "category_id"}
        message = _("Unbekannter Wert für: {fields}.").format(fields=", ".join(query.invalid))
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "invalid",
            message,
            fields=[(sent_as.get(name, name), message) for name in query.invalid],
        )
    return export_response(request, db, ctx, query)
