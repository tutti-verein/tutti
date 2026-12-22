# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON route ``GET /api/v1/g/{slug}/inventory/overview``: the start page of the inventory (#969).

The same figures, charts and attention blocks as the page, from the same function
(``overview.start_page``). The registry checks the module switch and the read permission before
the route runs (404 for a group with the module off and for outsiders, 403 without
``inventar.lesen``).
"""

from fastapi import APIRouter

from tutti.access import ApiGroupAccess
from tutti.db import DbSession
from tutti.modules.inventar.overview import start_page
from tutti.stats.overview_out import ModuleOverviewOut, module_overview_out

router = APIRouter(prefix="/api/v1/g/{slug}/inventory", tags=["inventar"])


@router.get("/overview", response_model=ModuleOverviewOut)
def inventory_overview(ctx: ApiGroupAccess, db: DbSession) -> ModuleOverviewOut:
    """Gives the figures, charts and attention blocks of the start page of the module.

    :param ctx: Group context of the request; the registry has checked module and permission.
    :param db: Database session of the request.
    :return: The number of items per area for everyone who may read; figures about condition and
        money, charts and blocks only with the right they name (overdue loans with
        ``inventar.ausgeben``, inspections with ``inventar.schreiben``).
    """
    page = start_page(db, ctx)
    return module_overview_out(page.figures, page.charts, page.blocks)
