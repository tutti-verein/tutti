# SPDX-License-Identifier: AGPL-3.0-or-later
"""Current figures of the module "Inventar" for its start page.

Items are loaded only through ``visible_items``, like everywhere in the module, so the figures
never count an item the group does not see. Stock (items per area, shared ones) is for every
reader; condition, retired items and purchase data only for those who may write, and only of the
group's own items, because a shared item belongs to the books of its primary group. An entry
with a quantity (20 chairs) counts as one item. Issued items (#209) are the open loans the group
made, own and shared items alike, for those who may issue; the same counts go into the nightly
snapshot (``stat_snapshot``), issues and returns per day are counted by the loans of the core.
Due and overdue inspections, items in repair and the maintenance costs of the year (#212) count
only own items, for those who may write; the first three go into the snapshot as well. So do
open counts, counts finished this year and the items they did not find (#241). Free clothing
parts (#211, neither issued nor in repair, a stock with its quantity) are for those who may issue:
on the start page all the group sees, in the snapshot its own ones.

The statistics (#207) add the stock of the group's own items as nightly snapshot: items in use
by area and by state (available, issued; in repair is ``repairs_open``), those with photos,
retired items, the sum of purchase prices (by area, whole euros) and of replacement values, and
the items shared by other groups, which count with their primary group and here only as
"freigegeben". Items taken in and retired are counted per day by ``service.create_item`` and
``service.retire_item``; imports do not count.
The areas are fixed (``types.ITEM_TYPES``), so the keys carry no names a group typed in.
"""

import uuid
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.i18n import N_, _, _l
from tutti.links.service import link_figures
from tutti.loans.service import loan_figures, loan_snapshot, open_due_days, undated_note
from tutti.models import Group, InventoryItem, InventoryMaintenance, ItemCondition
from tutti.modules.inventar.access import ISSUE, WRITE
from tutti.modules.inventar.attachments import covers_of, receipts_of
from tutti.modules.inventar.counts import count_figures
from tutti.modules.inventar.german import lazy_format
from tutti.modules.inventar.loans import free_of, open_item_loans
from tutti.modules.inventar.maintenance import CheckState, check_states, costs_of_year
from tutti.modules.inventar.service import ADDED_METRIC, ITEM_LOAN_KIND, RETIRED_METRIC
from tutti.modules.inventar.sharing import VisibleItem, visible_items
from tutti.modules.inventar.sizes import free_parts
from tutti.modules.inventar.types import ITEM_TYPES, TYPES_BY_KEY
from tutti.stats.charts import OverviewChart, cost_chart, due_chart, month_starts
from tutti.stats.figures import OverviewFigure, StatFigure

# Figures of the statistics: issued and overdue items (snapshot), issues and returns per day,
# inspections and repairs (snapshot, #212)
STAT_FIGURES: tuple[StatFigure, ...] = (
    *loan_figures("inventar", N_("Gegenstände"), done=N_("ausgegeben"), out=N_("Ausgaben")),
    StatFigure("inventar.checks_overdue", _l("Prüfungen überfällig")),
    StatFigure("inventar.checks_due", _l("Prüfungen fällig")),
    StatFigure("inventar.repairs_open", _l("Gegenstände in Reparatur")),
    # Stocktaking (#241)
    StatFigure("inventar.counts_open", _l("Inventuren offen")),
    StatFigure("inventar.counts_finished_year", _l("Inventuren abgeschlossen (Jahr)")),
    StatFigure("inventar.count_missing", _l("Bei der Inventur nicht gefunden")),
    # Clothing parts in sizes (#211)
    StatFigure("inventar.sizes_free", _l("Bekleidungsteile frei")),
    # Opened short links (#217)
    *link_figures("inventar"),
    # Stock for the statistics (#207): own items in use, by area and by state
    # (the per-area figures carry row and column, so the page draws them as one table "Je Bereich")
    StatFigure("inventar.items_total", _l("Gegenstände in Benutzung")),
    *(
        StatFigure(
            f"inventar.items_{area.key}",
            lazy_format(N_("Gegenstände: {area}"), area=area.label),
            row=area.label,
            column=_l("Gegenstände"),
        )
        for area in ITEM_TYPES
    ),
    StatFigure("inventar.items_available", _l("Gegenstände verfügbar")),
    StatFigure("inventar.items_issued", _l("Eigene Gegenstände ausgegeben")),
    StatFigure("inventar.items_retired_total", _l("Gegenstände ausgesondert (gesamt)")),
    StatFigure("inventar.items_shared", _l("Gegenstände anderer Gruppen (freigegeben)")),
    # Own items in use with at least one photo (#203), they all have a cover
    StatFigure("inventar.items_with_photos", _l("Gegenstände mit Fotos")),
    # Values of the own items in use, whole euros
    StatFigure("inventar.value_purchase", _l("Anschaffungspreise (Euro)")),
    *(
        StatFigure(
            f"inventar.value_{area.key}",
            lazy_format(N_("Anschaffungspreise: {area} (Euro)"), area=area.label),
            row=area.label,
            column=_l("Anschaffung (€)"),
        )
        for area in ITEM_TYPES
    ),
    StatFigure("inventar.value_replacement", _l("Wiederbeschaffungswert (Euro)")),
    # Counted per day
    StatFigure(ADDED_METRIC, _l("Gegenstände neu aufgenommen"), additive=True),
    StatFigure(RETIRED_METRIC, _l("Gegenstände ausgesondert"), additive=True),
)
# Where the figures of maintenance lead
MAINTENANCE_PATH = "/inventory/maintenance"
# Month a maintenance cost counts in: finished, or reported while still open
MAINTENANCE_DAY = func.coalesce(InventoryMaintenance.done_on, InventoryMaintenance.reported_on)
# Where the figures of stocktaking lead
COUNTS_PATH = "/inventory/counts"
# Where the free clothing parts lead: the list of clothing, only pieces not issued (#211, #491)
FREE_PARTS_PATH = f"/inventory/{TYPES_BY_KEY['clothing'].path}?status=available"

# Conditions that need someone to act: shown as "reparaturbedürftig oder defekt"
NEEDS_ATTENTION = {ItemCondition.NEEDS_REPAIR, ItemCondition.DEFECTIVE}


def maintenance_counts(db: Session, items: list[InventoryItem]) -> dict[str, int]:
    """Counts overdue and due inspections and items in repair.

    :param db: Database session.
    :param items: Own items in use of the group.
    :return: ``inventar.checks_overdue``, ``inventar.checks_due`` and ``inventar.repairs_open``.
    """
    return _maintenance(check_states(db, items))


def _maintenance(states: Mapping[uuid.UUID, CheckState]) -> dict[str, int]:
    """Counts overdue and due inspections and items in repair from worked out states.

    :param states: Inspection and repair state by item id (``check_states``).
    :return: ``inventar.checks_overdue``, ``inventar.checks_due`` and ``inventar.repairs_open``.
    """
    now = today()
    urgencies = Counter(state.due(now) for state in states.values())
    return {
        "inventar.checks_overdue": urgencies["overdue"],
        "inventar.checks_due": urgencies["due"],
        "inventar.repairs_open": sum(1 for state in states.values() if state.in_repair),
    }


def _euros(value: Decimal) -> int:
    """Rounds an amount to whole euros, half a euro up as on an invoice.

    :param value: The amount.
    :return: Whole euros.
    """
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def stock_figures(db: Session, group: Group) -> dict[str, int]:
    """Counts the stock of a group for the statistics (#207).

    Only own items count, an item belongs to the books of its primary group; shared ones are
    only counted as a whole. An entry with a quantity counts as one item, like on the start page.
    Items in repair are ``inventar.repairs_open`` of ``maintenance_counts``, not repeated here.

    :param db: Database session.
    :param group: The group.
    :return: The figures of ``_stock``.
    """
    everything = visible_items(db, group, include_retired=True)
    own_in_use = [
        visible.item
        for visible in everything
        if not visible.shared and visible.item.retired_on is None
    ]
    return _stock(db, everything, check_states(db, own_in_use))


def _stock(
    db: Session, everything: list[VisibleItem], states: Mapping[uuid.UUID, CheckState]
) -> dict[str, int]:
    """Counts the stock from items already loaded, so the snapshot loads them only once.

    The sums are rounded once each: the total may differ by a euro from the sum of the rounded
    areas.

    :param db: Database session.
    :param everything: All items the group sees, retired ones included (``visible_items``).
    :param states: Inspection and repair state of the own items in use.
    :return: Items in use (total, by area, available, issued, with photos), retired and shared
        items, purchase prices (total and by area) and replacement values in whole euros.
    """
    own = [visible.item for visible in everything if not visible.shared]
    in_use = [item for item in own if item.retired_on is None]
    # Entries, not units: a stock counts as issued with one unit out and as available while one
    # unit is free (#483), like the status filter of the lists
    loans = open_item_loans(db, [item.id for item in in_use])
    issued = set(loans)
    in_repair = {item_id for item_id, state in states.items() if state.in_repair}
    areas = Counter(item.area for item in in_use)
    values: dict[str, Decimal] = {area.key: Decimal(0) for area in ITEM_TYPES}
    for item in in_use:
        values[item.area] = values.get(item.area, Decimal(0)) + (item.purchase_cost or 0)
    return {
        "inventar.items_total": len(in_use),
        **{f"inventar.items_{area.key}": areas[area.key] for area in ITEM_TYPES},
        "inventar.items_available": sum(
            1
            for item in in_use
            if free_of(item, loans.get(item.id, [])) > 0 and item.id not in in_repair
        ),
        "inventar.items_issued": len(issued),
        "inventar.items_retired_total": len(own) - len(in_use),
        "inventar.items_shared": sum(
            1 for visible in everything if visible.shared and visible.item.retired_on is None
        ),
        "inventar.items_with_photos": len(covers_of(db, [item.id for item in in_use])),
        "inventar.value_purchase": _euros(sum(values.values(), Decimal(0))),
        **{f"inventar.value_{area.key}": _euros(values[area.key]) for area in ITEM_TYPES},
        "inventar.value_replacement": _euros(
            sum((Decimal(item.replacement_value or 0) for item in in_use), Decimal(0))
        ),
    }


def stat_snapshot(db: Session, group: Group) -> dict[str, int]:
    """Computes the snapshot figures of the module for one group.

    The items and their inspection states are loaded once and shared by all figures.

    :param db: Database session.
    :param group: The group.
    :return: Issued and overdue items, inspections, repairs, counts, free clothing parts and the
        stock (``stock_figures``) by key.
    """
    everything = visible_items(db, group, include_retired=True)
    own_in_use = [
        visible.item
        for visible in everything
        if not visible.shared and visible.item.retired_on is None
    ]
    states = check_states(db, own_in_use)
    return {
        **loan_snapshot(db, group, "inventar", [ITEM_LOAN_KIND]),
        **_maintenance(states),
        **count_figures(db, group),
        "inventar.sizes_free": free_parts(db, group, items=everything),
        **_stock(db, everything, states),
    }


def area_counts(items: Iterable[VisibleItem]) -> Counter[str]:
    """Counts the items in use that the group sees, by area.

    :param items: Everything the group sees (``visible_items``); retired items do not count.
    :return: Number of items by area key; areas without items are missing (``Counter`` gives 0).
    """
    return Counter(visible.item.area for visible in items if visible.item.retired_on is None)


def area_figures(counts: Mapping[str, int]) -> list[OverviewFigure]:
    """Turns the item count of each area into a figure for the start page (#736).

    The figures replace the tiles of the areas: the number of items per area is information, the
    way to the lists is the sidebar (a figure links to its list as well).

    :param counts: Items in use by area key (``area_counts``).
    :return: One figure per area that has items, in the order of ``types.ITEM_TYPES``.
    """
    return [
        OverviewFigure(
            f"inventar.area.{area.key}",
            str(area.label),
            counts[area.key],
            path=f"/inventory/{area.path}",
        )
        for area in ITEM_TYPES
        if counts[area.key]
    ]


def _has_purchase_data(item: InventoryItem, receipts: Collection[uuid.UUID]) -> bool:
    """Tells whether any purchase field of an item is filled.

    :param item: The item.
    :param receipts: Ids of the items with a document marked as invoice (#203).
    :return: ``True`` when date, shop, invoice number, cost or an invoice is there.
    """
    return item.id in receipts or any(
        value is not None
        for value in (
            item.purchase_date,
            item.purchase_shop,
            item.invoice_number,
            item.purchase_cost,
        )
    )


def overview_figures(
    db: Session,
    group: Group,
    *,
    items: list[VisibleItem] | None = None,
    may: Callable[[str], bool] | None = None,
) -> list[OverviewFigure]:
    """Counts the current figures for the start page of the module.

    :param db: Database session.
    :param group: The group.
    :param items: Everything the group sees, retired ones included (``visible_items``), when the
        start page has loaded it already for its tiles; ``None`` loads it here.
    :param may: Tells whether the member holds a permission (``stats.overview.may_see``); figures
        behind a permission they lack are not counted at all (#376). ``None`` counts every figure.
    :return: The figures in display order; the core drops those the member may not see.
    """
    allowed = may or (lambda _permission: True)
    everything = items if items is not None else visible_items(db, group, include_retired=True)
    in_use = [visible for visible in everything if visible.item.retired_on is None]
    figures = [
        OverviewFigure("inventar.items", _("Gegenstände"), len(in_use)),
        OverviewFigure(
            "inventar.shared", _("von anderen Gruppen"), sum(1 for v in in_use if v.shared)
        ),
    ]
    if allowed(ISSUE):
        figures += _issue_figures(db, group, in_use)
    if allowed(WRITE):
        own = [visible.item for visible in everything if not visible.shared]
        figures += _team_figures(db, group, own)
    return figures


def _issue_figures(db: Session, group: Group, in_use: list[VisibleItem]) -> list[OverviewFigure]:
    """Counts the figures of the start page for those who may issue items.

    :param db: Database session.
    :param group: The group.
    :param in_use: Items in use the group sees, own and shared ones.
    :return: Issued and overdue items and free clothing parts.
    """
    loans = loan_snapshot(db, group, "inventar", [ITEM_LOAN_KIND])
    return [
        OverviewFigure(
            "inventar.loans_open",
            _("ausgegeben"),
            loans["inventar.loans_open"],
            permission=ISSUE,
            path="/loans?module=inventar",
        ),
        OverviewFigure(
            "inventar.loans_overdue",
            _("überfällig"),
            loans["inventar.loans_overdue"],
            permission=ISSUE,
            path="/loans?module=inventar&overdue=true",
        ),
        OverviewFigure(
            "inventar.sizes_free",
            _("Bekleidungsteile frei"),
            free_parts(db, group, shared=None, items=in_use),
            permission=ISSUE,
            path=FREE_PARTS_PATH,
        ),
    ]


def _team_figures(db: Session, group: Group, own: list[InventoryItem]) -> list[OverviewFigure]:
    """Counts the figures of the start page for those who may write: condition, counts and money.

    :param db: Database session.
    :param group: The group.
    :param own: The group's own items, retired ones included; shared ones stay in the books of
        their primary group.
    :return: Inspections, repairs, counts, retired items and the money of the year.
    """
    own_in_use = [item for item in own if item.retired_on is None]
    receipts = receipts_of(db, [item.id for item in own_in_use])
    year = today().year
    checks = maintenance_counts(db, own_in_use)
    counts = count_figures(db, group)
    _spent, _by_month, maintenance_cost = costs_of_year(db, group, year)
    spent = sum(
        (item.purchase_cost or 0)
        for item in own
        if item.purchase_date is not None and item.purchase_date.year == year
    )
    return [
        OverviewFigure(
            "inventar.checks_overdue",
            _("Prüfung überfällig"),
            checks["inventar.checks_overdue"],
            permission=WRITE,
            path=MAINTENANCE_PATH,
        ),
        OverviewFigure(
            "inventar.checks_due",
            _("Prüfung fällig"),
            checks["inventar.checks_due"],
            permission=WRITE,
            path=MAINTENANCE_PATH,
        ),
        OverviewFigure(
            "inventar.repairs_open",
            _("in Reparatur"),
            checks["inventar.repairs_open"],
            permission=WRITE,
            path=MAINTENANCE_PATH,
        ),
        OverviewFigure(
            "inventar.counts_open",
            _("Inventur offen"),
            counts["inventar.counts_open"],
            permission=WRITE,
            path=COUNTS_PATH,
        ),
        OverviewFigure(
            "inventar.count_missing",
            _("bei Inventur nicht gefunden"),
            counts["inventar.count_missing"],
            permission=WRITE,
            path=COUNTS_PATH,
        ),
        OverviewFigure(
            "inventar.attention",
            _("reparaturbedürftig oder defekt"),
            sum(1 for item in own_in_use if item.condition in NEEDS_ATTENTION),
            permission=WRITE,
        ),
        OverviewFigure(
            "inventar.retired",
            _("ausgesondert"),
            sum(1 for item in own if item.retired_on is not None),
            permission=WRITE,
        ),
        OverviewFigure(
            "inventar.purchase_cost_year",
            _("Ausgaben {year}").format(year=year),
            round(spent),
            permission=WRITE,
            unit="€",
        ),
        OverviewFigure(
            "inventar.maintenance_cost_year",
            _("Wartung {year}").format(year=year),
            round(maintenance_cost),
            permission=WRITE,
            unit="€",
            path=MAINTENANCE_PATH,
        ),
        OverviewFigure(
            "inventar.without_purchase",
            _("ohne Kaufdaten"),
            sum(1 for item in own_in_use if not _has_purchase_data(item, receipts)),
            permission=WRITE,
        ),
    ]


def overview_charts(
    db: Session, group: Group, may: Callable[[str | None], bool]
) -> list[OverviewChart]:
    """Draws the charts of the module: spending, items falling due for return and inspection.

    Spending of the last 12 months stacks purchases of own items (month of the purchase date,
    retired ones included) and the costs of maintenance and repairs (month finished, an open one
    in the month reported, like ``costs_of_year``). Items come only from ``visible_items``; the
    maintenance records belong to the primary group anyway. Inspections count the own items in
    use with an interval; items never checked are named in the note, they have no day. Only the
    charts the member may see are counted: the start page is the slowest page of the module
    (#376), a member without rights costs no extra query.

    :param db: Database session.
    :param group: The group.
    :param may: Whether the member may see a permission.
    :return: The charts the member may see, in display order.
    """
    charts = []
    if may(WRITE):
        since = month_starts()[0]
        everything = visible_items(db, group, include_retired=True)
        own = [visible.item for visible in everything if not visible.shared]
        maintenance = db.execute(
            select(MAINTENANCE_DAY, InventoryMaintenance.cost).where(
                InventoryMaintenance.group_id == group.id,
                InventoryMaintenance.cost.is_not(None),
                since <= MAINTENANCE_DAY,
            )
        ).all()
        charts.append(
            cost_chart(
                "inventar.costs",
                _("Ausgaben für das Inventar"),
                [
                    (
                        _("Anschaffungen"),
                        [(item.purchase_date, item.purchase_cost) for item in own],
                    ),
                    (_("Wartung und Reparatur"), [(day, cost) for day, cost in maintenance]),
                ],
                permission=WRITE,
                note=_(
                    "Anschaffungen nach Kaufdatum, Wartung nach Erledigung, offene nach Meldung."
                ),
            )
        )
    if may(ISSUE):
        loan_days = open_due_days(db, group, [ITEM_LOAN_KIND])
        charts.append(
            due_chart(
                "inventar.loans_due",
                _("Fällige Rückgaben"),
                loan_days,
                _("Gegenstände"),
                permission=ISSUE,
                path="/loans?module=inventar",
                note=undated_note(loan_days, _("Ausgabe"), _("Ausgaben")),
            )
        )
    if may(WRITE):
        states = check_states(db, [item for item in own if item.retired_on is None])
        never = sum(1 for state in states.values() if state.never_checked)
        charts.append(
            due_chart(
                "inventar.checks_due",
                _("Fällige Prüfungen"),
                [state.next_check_on for state in states.values()],
                _("Gegenstände"),
                permission=WRITE,
                path=MAINTENANCE_PATH,
                note=_("Dazu {count} noch nie geprüft.").format(count=never) if never else "",
            )
        )
    return charts
