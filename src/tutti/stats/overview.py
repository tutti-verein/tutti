# SPDX-License-Identifier: AGPL-3.0-or-later
"""Current figures and charts for the start page of a module, counted when the page is opened.

Unlike ``stats/read.py``, which only reads the nightly daily table, this asks the module to count
its own tables live (``ModuleSpec.overview_figures``), so the start page shows the state of right
now. The module counts cheap aggregates of one group only; the core decides here what the member
may see: stock figures for everyone with the read right, the rest by the permission each figure
names. Whoever runs the group (``gruppe.verwalten``, the board) sees every figure: the board
always sees everything (decision of 26.11.2026). Charts (``ModuleSpec.overview_charts``, #373)
follow the same rule; the statistics page shows those of every switched-on module and stacks the
cost charts into one.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.display_text import shown
from tutti.i18n import _
from tutti.permissions import GROUP_ADMIN
from tutti.stats.charts import OverviewChart, combine_charts
from tutti.stats.figures import OverviewFigure


def overview_figures(db: Session, ctx: GroupContext, module_key: str) -> list[OverviewFigure]:
    """Counts the current figures of a module that the member may see.

    :param db: Database session.
    :param ctx: Group context of the member looking at the page.
    :param module_key: Key of the module.
    :return: The figures in the order the module returns them; all of them for whoever may run
        the group, empty for a module without figures or one that is not registered.
    """
    from tutti import modules

    spec = next((module for module in modules.MODULES if module.key == module_key), None)
    if spec is None or spec.overview_figures is None:
        return []
    return visible_figures(spec.overview_figures(db, ctx.group), may_see(ctx))


def may_see(ctx: GroupContext) -> Callable[[str], bool]:
    """Builds the check whether the member may see a figure behind a permission.

    A module can hand it to its own counting to skip figures nobody would see (#376).

    :param ctx: Group context of the member looking at the page.
    :return: Function of a permission key; always ``True`` for whoever may run the group.
    """
    sees_all = ctx.can(GROUP_ADMIN)
    return lambda permission: sees_all or ctx.can(permission)


def visible_figures(
    figures: Iterable[OverviewFigure], may: Callable[[str], bool]
) -> list[OverviewFigure]:
    """Keeps the figures the member may see, in their order.

    :param figures: Figures a module counted.
    :param may: Check of a permission (``may_see``).
    :return: Figures without a permission or with one the member holds.
    """
    return [figure for figure in figures if figure.permission is None or may(figure.permission)]


def overview_charts(db: Session, ctx: GroupContext, module_key: str) -> list[OverviewChart]:
    """Draws the current charts of a module that the member may see.

    :param db: Database session.
    :param ctx: Group context of the member looking at the page.
    :param module_key: Key of the module.
    :return: The charts in the order the module returns them, filtered like the figures. The
        module gets the same check, so it does not count what nobody looking may see; the filter
        here stays as the guard.
    """
    from tutti import modules

    spec = next((module for module in modules.MODULES if module.key == module_key), None)
    if spec is None or spec.overview_charts is None:
        return []
    sees_all = ctx.can(GROUP_ADMIN)

    def may(permission: str | None) -> bool:
        """Tells whether the member may see a chart with this permission.

        :param permission: Permission of the chart, ``None`` for the read right of the module.
        :return: ``True`` for the board, charts without permission and held permissions.
        """
        return sees_all or permission is None or ctx.can(permission)

    return [chart for chart in spec.overview_charts(db, ctx.group, may) if may(chart.permission)]


@dataclass(frozen=True)
class ChartSection:
    """The charts of one module on the statistics page.

    :param key: Key of the module, matches the card of the module on the page (#744).
    :param label: Name of the module.
    :param charts: Its charts the member may see.
    """

    key: str
    label: str
    charts: list[OverviewChart]


@dataclass(frozen=True)
class StatsCharts:
    """Charts of the statistics page of a group.

    :param costs: Spending of all switched-on modules stacked into one chart, ``None`` with fewer
        than two cost charts.
    :param sections: The charts per module, in registry order; modules without any are left out.
    """

    costs: OverviewChart | None
    sections: list[ChartSection]


def stats_charts(db: Session, ctx: GroupContext) -> StatsCharts:
    """Draws the charts of every switched-on module for the statistics page.

    :param db: Database session.
    :param ctx: Group context of the member looking at the page.
    :return: The combined spending and the charts per module; only modules the member writes in
        (``modules.stats_module_keys``, #666), all of them for who runs the group.
    """
    from tutti import modules

    keys = modules.stats_module_keys(ctx)
    sections = []
    costs: list[OverviewChart] = []
    cost_labels: list[str] = []
    for spec in modules.MODULES:
        if spec.overview_charts is None or not modules.module_enabled(ctx.group, spec.key):
            continue
        if keys is not None and spec.key not in keys:
            continue
        charts = overview_charts(db, ctx, spec.key)
        if not charts:
            continue
        sections.append(ChartSection(spec.key, shown(spec.label), charts))
        for chart in charts:
            if chart.combine == "costs":
                costs.append(chart)
                cost_labels.append(shown(spec.label))
    combined = combine_charts(costs, "stats.costs", _("Ausgaben aller Bereiche"), cost_labels)
    return StatsCharts(combined, sections)
