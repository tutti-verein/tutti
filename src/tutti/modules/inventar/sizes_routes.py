# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web page "Größen": stock of uniform parts per category, part and size (#211).

``/g/{slug}/inventory/sizes`` answers the question of the Zeugwart, "which jacket in size 52 is
free?": every category of the area with its parts and sizes, each with a link to the list of the
area filtered by exact name, category and size (and to the pieces not issued, for those who may
issue; pieces in repair are among them, marked in the list). Every reader sees the stock, free
and issued pieces only those who may issue, pieces in repair those who may issue or write (as the
API). The router comes before the item routes, whose ``/{type_path}`` would catch ``/sizes``
otherwise.
"""

from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Query, Request
from fastapi.responses import HTMLResponse

from tutti.access import GroupAccess, GroupContext
from tutti.db import DbSession
from tutti.groups.routes import not_found
from tutti.modules.inventar.access import ISSUE, WRITE
from tutti.modules.inventar.sizes import SizeGroup, SizeRow, has_sizes, size_overview
from tutti.modules.inventar.types import TYPES_BY_KEY
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/inventory", tags=["inventar"])


def list_link(ctx: GroupContext, area: str, group: SizeGroup, row: SizeRow, free_only: bool) -> str:
    """Builds the link to the list of the area with the items of one part and size.

    :param ctx: Group context.
    :param area: Key of the area.
    :param group: Category of the row.
    :param row: Part and size.
    :param free_only: Only the pieces that are not issued (``status=available``).
    :return: Path with query string.
    """
    query: dict[str, str] = {"name": row.name}
    if group.category_id is not None:
        query["category"] = str(group.category_id)
    if row.size is not None:
        query["size"] = row.size
    if free_only:
        query["status"] = "available"
    return f"/g/{ctx.group.slug}/inventory/{TYPES_BY_KEY[area].path}?{urlencode(query)}"


@router.get("/sizes", response_class=HTMLResponse)
def sizes_page(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    area: Annotated[str, Query(max_length=32)] = "uniform",
) -> HTMLResponse:
    """Shows the stock of an area with sizes per category, part and size.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the module switch and the read permission.
    :param db: Database session of the request.
    :param area: Key of an area whose items carry a size, ``uniform`` by default.
    :return: The page.
    :raises HTTPException: 404 for an area without sizes.
    """
    if not has_sizes(area):
        raise not_found()
    groups = size_overview(db, ctx.group, area)
    may_issue = ctx.can(ISSUE)

    def link(group: SizeGroup, row: SizeRow) -> str:
        """Builds the link of one chip for the template.

        :param group: Category of the row.
        :param row: Part and size.
        :return: The list of the pieces not issued for those who may issue, else of all pieces.
        """
        return list_link(ctx, area, group, row, free_only=may_issue)

    return templates.TemplateResponse(
        request,
        "inventory/sizes.html",
        {
            "ctx": ctx,
            "area": TYPES_BY_KEY[area],
            "groups": groups,
            "link": link,
            "may_issue": may_issue,
            "may_write": ctx.can(WRITE),
            # Pieces in repair: free ones leave them out, so whoever sees free ones sees these
            "may_repair": may_issue or ctx.can(WRITE),
            "list_path": f"/g/{ctx.group.slug}/inventory/{TYPES_BY_KEY[area].path}",
        },
    )
