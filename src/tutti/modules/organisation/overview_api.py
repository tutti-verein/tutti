# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON route ``GET /api/v1/g/{slug}/organisation/overview``: start page of the organisation (#969).

The current figures and charts of the page (``routes.organisation_index``) for the rights of the
reader. The other parts of the page have their own routes: the projects with their progress in
``GET /organisation/projects``, the member's own open tasks in ``GET /organisation/mine``. The
registry checks the module switch and the read permission before the route runs (404 for a
group with the module off and for outsiders, 403 without ``organisation.lesen``).
"""

from fastapi import APIRouter

from tutti.access import ApiGroupAccess
from tutti.db import DbSession
from tutti.stats.overview import overview_charts, overview_figures
from tutti.stats.overview_out import ModuleOverviewOut, module_overview_out

router = APIRouter(prefix="/api/v1/g/{slug}/organisation", tags=["organisation"])


@router.get("/overview", response_model=ModuleOverviewOut)
def organisation_overview(ctx: ApiGroupAccess, db: DbSession) -> ModuleOverviewOut:
    """Gives the figures and charts of the start page of the module.

    :param ctx: Group context of the request; the registry has checked module and permission.
    :param db: Database session of the request.
    :return: Figures and charts the reader may see; the module has no attention blocks.
    """
    return module_overview_out(
        overview_figures(db, ctx, "organisation"), overview_charts(db, ctx, "organisation")
    )
