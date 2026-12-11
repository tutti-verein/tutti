# SPDX-License-Identifier: AGPL-3.0-or-later
"""Start page of the module "Noten" below ``/g/{slug}/music``.

An information page, no second navigation (#736): the current figures and charts of the module
(``stats.overview_figures``) and the blocks of what needs attention or is coming up
(``attention.attention_blocks``). The pages themselves are in the sidebar. The registry checks the
module switch and the read right before the route runs.
"""

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from tutti.access import GroupAccess
from tutti.db import DbSession
from tutti.modules.noten.attention import attention_blocks
from tutti.stats.overview import overview_charts, overview_figures
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}", tags=["noten"])

# Path of the start page below /g/{slug}; NavEntry and OverviewTile in modules/noten/__init__.py
# repeat it, because the module description must not import the routes
OVERVIEW_PATH = "/music"


@router.get(OVERVIEW_PATH, response_class=HTMLResponse)
def music_index(request: Request, ctx: GroupAccess, db: DbSession) -> HTMLResponse:
    """Shows the start page of the module with its figures, charts and attention blocks.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the module switch and the read permission.
    :param db: Database session of the request.
    :return: Rendered page; figures and charts about loans and money only for those with the
        right, the attention blocks per right as well.
    """
    return templates.TemplateResponse(
        request,
        "music/index.html",
        {
            "ctx": ctx,
            "figures": overview_figures(db, ctx, "noten"),
            "charts": overview_charts(db, ctx, "noten"),
            "blocks": attention_blocks(db, ctx),
        },
    )
