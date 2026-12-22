# SPDX-License-Identifier: AGPL-3.0-or-later
"""The parts of the start page of the inventory, shared by the page and the API (#969).

The page (``routes.inventory_index``) and ``GET /api/v1/g/{slug}/inventory/overview`` show the same
figures, charts and attention blocks. Both get them from ``start_page``, so the numbers cannot
differ.
"""

from dataclasses import dataclass

from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.modules.inventar.attention import attention_blocks
from tutti.modules.inventar.sharing import visible_items
from tutti.modules.inventar.stats import area_counts, area_figures, overview_figures
from tutti.stats.attention import AttentionBlock
from tutti.stats.charts import OverviewChart
from tutti.stats.figures import OverviewFigure
from tutti.stats.overview import may_see, overview_charts, visible_figures


@dataclass(frozen=True)
class StartPage:
    """What the start page of the inventory shows.

    :param has_items: Whether the group has any item in use; the page shows an empty state without.
    :param figures: Items per area, then the figures the member may see.
    :param charts: The charts the member may see.
    :param blocks: Overdue loans and inspections as far as the member may see them.
    """

    has_items: bool
    figures: list[OverviewFigure]
    charts: list[OverviewChart]
    blocks: list[AttentionBlock]


def start_page(db: Session, ctx: GroupContext) -> StartPage:
    """Counts and draws the start page of the inventory for a member.

    :param db: Database session.
    :param ctx: Group context; the registry has checked the module switch and the read permission.
    :return: Figures, charts and blocks; figures about condition and money and the blocks only for
        those with the right, the number of items per area for everyone who may read.
    """
    # Figures and blocks share one load of the items, and figures the member may not see are not
    # counted at all: the page was the slowest of the load test (#376)
    everything = visible_items(db, ctx.group, include_retired=True)
    may = may_see(ctx)
    figures = overview_figures(db, ctx.group, items=everything, may=may)
    counts = area_counts(everything)
    return StartPage(
        has_items=any(counts.values()),
        figures=[*area_figures(counts), *visible_figures(figures, may)],
        charts=overview_charts(db, ctx, "inventar"),
        blocks=attention_blocks(db, ctx, everything, may),
    )
