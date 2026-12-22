# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON route ``GET /api/v1/g/{slug}/music/overview``: the start page of the module "Noten" (#969).

The same parts as the page (``overview_routes.music_index``): the current figures, the charts
and the blocks of what needs attention or is coming up, each for the rights of the reader. The
registry checks the module switch and the read permission before the route runs (404 for a group
with the module off and for outsiders, 403 without ``noten.lesen``).
"""

from fastapi import APIRouter

from tutti.access import ApiGroupAccess
from tutti.db import DbSession
from tutti.modules.noten.attention import attention_blocks
from tutti.stats.overview import overview_charts, overview_figures
from tutti.stats.overview_out import ModuleOverviewOut, module_overview_out

router = APIRouter(prefix="/api/v1/g/{slug}/music", tags=["noten"])


@router.get("/overview", response_model=ModuleOverviewOut)
def music_overview(ctx: ApiGroupAccess, db: DbSession) -> ModuleOverviewOut:
    """Gives the figures, charts and attention blocks of the start page of the module.

    :param ctx: Group context of the request; the registry has checked module and permission.
    :param db: Database session of the request.
    :return: Figures and charts about loans and money only for those with the right, the blocks
        per right as well (overdue loans only with ``noten.ausleihen``).
    """
    return module_overview_out(
        overview_figures(db, ctx, "noten"),
        overview_charts(db, ctx, "noten"),
        attention_blocks(db, ctx),
    )
