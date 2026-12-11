# SPDX-License-Identifier: AGPL-3.0-or-later
"""Figures a module announces for the statistics and for its overview page.

A module lists its figures in ``ModuleSpec.stat_figures`` and, for snapshot figures, provides
``ModuleSpec.stat_snapshot``. The statistics store them in the same daily table as the figures of
the core and show them in a section of their own on the pages, in the CSV and in the API.

The overview page of a module shows current figures instead (``ModuleSpec.overview_figures``,
``OverviewFigure``): counted live from its own tables when the page is opened, each with the
permission that shows it. This file imports nothing of the modules, so the module registry can
use it.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class StatFigure:
    """One figure of a module.

    :param key: Stored name, starts with the module key and a dot (``inventar.items``).
    :param label: German name shown on the pages and in the CSV.
    :param additive: ``True`` for a counting figure the module adds to with ``bump`` (summed over
        the last 30 days on the pages), ``False`` for a snapshot figure the module computes every
        night in ``stat_snapshot``.
    :param row: Optional row of a table on the statistics page (the area of an item type); figures
        with a row and a column are drawn as one table instead of tiles. Empty for a tile.
    :param column: Column of that table (``Gegenstände``), empty for a tile.
    """

    key: str
    label: str
    additive: bool = False
    row: str = ""
    column: str = ""


@dataclass(frozen=True)
class OverviewFigure:
    """One current figure on the overview page of a module.

    Only counts, never who did what. The value is counted when the page is opened, so it is
    always up to date, unlike the nightly snapshot of the statistics.

    :param key: Stable name, starts with the module key and a dot (``noten.sets``).
    :param label: German name shown under the value.
    :param value: The count, or whole euros with ``unit`` ``"€"``.
    :param permission: Permission that shows the figure, ``None`` for everyone who may read the
        module (stock figures). Figures about use, loans and money name the write permission.
    :param path: Page below ``/g/{slug}`` the figure links to, may carry a query string, or
        ``None`` for no link.
    :param unit: Unit shown after the value with a space (``"€"``), empty for a plain count.
    """

    key: str
    label: str
    value: int
    permission: str | None = None
    path: str | None = None
    unit: str = ""
