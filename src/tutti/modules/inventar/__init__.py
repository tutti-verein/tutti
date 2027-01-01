# SPDX-License-Identifier: AGPL-3.0-or-later
"""Module "Inventar": instruments, clothing, equipment and everything else a club owns.

Only the description lives here; the routes are imported when the app asks for them. The module
is meant for the people who look after the inventory (Zeug- und Uniformwarte, Vorstand), plain
members see nothing of it unless a role of their group grants it. Existing groups switch it on in
their settings.
"""

from pathlib import Path

from fastapi import APIRouter

from tutti.history.kinds import HistoryKind
from tutti.i18n import _l
from tutti.loans.erasure import loan_erasure
from tutti.modules import ModuleRole, ModuleSpec, NavEntry, OverviewArea, OverviewTile
from tutti.modules.inventar.access import ISSUE, OWN, READ, SHARE, WRITE
from tutti.modules.inventar.accounting import ITEM_PURCHASES, REPAIRS
from tutti.modules.inventar.history import HISTORY_KIND as ITEM_HISTORY_KIND
from tutti.modules.inventar.history_objects import find_shares
from tutti.modules.inventar.links import LINK_KIND
from tutti.modules.inventar.loans import LOAN_KIND
from tutti.modules.inventar.mine import HOME_BLOCKS, MINE_PATH, personal_tiles
from tutti.modules.inventar.recorded import RECORDED, RECORDED_KINDS
from tutti.modules.inventar.retire_reason import missing_reason_text, shown_reason
from tutti.modules.inventar.sharing import (
    check_group_leaves,
    check_module_off,
    present_share_event,
)
from tutti.modules.inventar.stats import (
    STAT_FIGURES,
    overview_charts,
    overview_figures,
    stat_snapshot,
)
from tutti.modules.inventar.suggest import FIELDS as SUGGEST_FIELDS
from tutti.modules.inventar.tables import INVENTAR_TABLE_SCHEMAS, inventar_tables
from tutti.modules.inventar.transfer import ACCOUNT_TRANSFER
from tutti.modules.inventar.types import ITEM_TYPES
from tutti.permissions import Permission


def _load_routers() -> list[APIRouter]:
    """Imports and returns the page routers of the module.

    :return: routers below ``/g/{slug}/inventory``
    """
    from tutti.modules.inventar.attachment_routes import router as attachment_router
    from tutti.modules.inventar.category_routes import router as category_router
    from tutti.modules.inventar.count_routes import router as count_router
    from tutti.modules.inventar.excel_import.routes import router as import_router
    from tutti.modules.inventar.export_routes import router as export_router
    from tutti.modules.inventar.history_routes import router as history_router
    from tutti.modules.inventar.item_routes import router as item_router
    from tutti.modules.inventar.label_routes import router as label_router
    from tutti.modules.inventar.list_routes import router as list_router
    from tutti.modules.inventar.maintenance_routes import router as maintenance_router
    from tutti.modules.inventar.routes import router
    from tutti.modules.inventar.scan_routes import router as scan_router
    from tutti.modules.inventar.set_routes import router as set_router

    # Fixed paths (start page, shares, categories, import, export, maintenance, counts, labels)
    # before the item routes, whose ``/{type_path}`` would catch them otherwise
    return [
        router,
        category_router,
        list_router,
        import_router,
        export_router,
        maintenance_router,
        count_router,
        history_router,
        label_router,
        scan_router,
        attachment_router,
        set_router,
        item_router,
    ]


def _load_api_routers() -> list[APIRouter]:
    """Imports and returns the JSON routers of the module.

    :return: routers below ``/api/v1/g/{slug}/inventory``: grants, items, categories, the
        history of items, the import, issuing items, maintenance (#212), counts (#241), the
        stock per size (#211), labels (#217), the lists of makers, models and locations (#490),
        the export (#205), the offline sync (#208) and the attachments (#203)
    """
    from tutti.modules.inventar.api import router
    from tutti.modules.inventar.attachments_api import router as attachments_router
    from tutti.modules.inventar.batch_api import router as batch_router
    from tutti.modules.inventar.counts_api import router as counts_router
    from tutti.modules.inventar.excel_import.api import router as import_router
    from tutti.modules.inventar.export_api import router as export_router
    from tutti.modules.inventar.history_api import router as history_router
    from tutti.modules.inventar.items_api import router as items_router
    from tutti.modules.inventar.label_api import router as label_router
    from tutti.modules.inventar.lists_api import router as lists_router
    from tutti.modules.inventar.loans_api import router as loans_router
    from tutti.modules.inventar.maintenance_api import router as maintenance_router
    from tutti.modules.inventar.overview_api import router as overview_router
    from tutti.modules.inventar.sizes_api import router as sizes_router
    from tutti.modules.inventar.sync_api import router as sync_router

    return [
        # The fixed path /overview first, like every route that a later {…} could take
        overview_router,
        router,
        items_router,
        attachments_router,
        history_router,
        import_router,
        batch_router,
        loans_router,
        maintenance_router,
        counts_router,
        sizes_router,
        label_router,
        lists_router,
        export_router,
        sync_router,
    ]


def _load_personal_routers() -> list[APIRouter]:
    """Imports and returns the page routers about the member's own items (#210).

    :return: the router of "Meine Ausrüstung" below ``/g/{slug}/inventory/mine``
    """
    from tutti.modules.inventar.mine_routes import router

    return [router]


def _load_personal_api_routers() -> list[APIRouter]:
    """Imports and returns the JSON routers about the member's own items (#210).

    :return: the router of ``/api/v1/g/{slug}/inventory/mine``
    """
    from tutti.modules.inventar.mine_api import router

    return [router]


MODULE = ModuleSpec(
    key="inventar",
    label=_l("Inventar"),
    description=_l(
        "Inventar des Vereins: Instrumente, Bekleidung, Büromaterial, Technik, Fest & Mobiliar."
    ),
    load_routers=_load_routers,
    load_api_routers=_load_api_routers,
    # "Meine Ausrüstung" (#210): reachable with inventar.eigene alone, no read permission needed
    load_personal_routers=_load_personal_routers,
    load_personal_api_routers=_load_personal_api_routers,
    personal_tiles=personal_tiles,
    home_blocks=HOME_BLOCKS,
    # Not for members by default: the inventory is run by those who look after it
    roles=(ModuleRole("inventar", "Inventarwart"),),
    permissions=(
        Permission(READ, _l("Inventar ansehen")),
        Permission(WRITE, _l("Inventar anlegen, ändern und aussondern")),
        Permission(ISSUE, _l("Inventar ausgeben und zurücknehmen")),
        Permission(SHARE, _l("Inventar für andere Gruppen des Kontos freigeben")),
        Permission(
            OWN,
            _l("Eigene ausgegebene Gegenstände sehen (Meine Ausrüstung)"),
            personal=True,
        ),
    ),
    # Items (#225, written by history.py) and grants to other groups (#227, the key is
    # sharing.SHARE_HISTORY_KIND)
    history_kinds=(
        ITEM_HISTORY_KIND,
        HistoryKind(
            "inventar.share",
            _l("Freigabe"),
            read_permission=SHARE,
            write_permission=SHARE,
            fields={
                "recipient": _l("Gruppe"),
                "category": _l("Umfang"),
                "level": _l("Stufe"),
            },
            # Level and scope are stored as keys, the page names them (#586)
            present=present_share_event,
            find_objects=find_shares,
        ),
        *RECORDED_KINDS,
    ),
    recorded=RECORDED,
    read_permission=READ,
    # Partner groups first take back what they have issued (#1110)
    check_disable=check_module_off,
    check_leave_account=check_group_leaves,
    # The shop of an item comes from the shop list of the group (#490)
    shop_permission=WRITE,
    # Start page plus one entry "Bestand" for all areas (#466): it opens the first area, the list
    # of each area offers the others as tabs; the start page is only active on its own path
    nav=(
        NavEntry("inventory", _l("Übersicht"), "grid", "/inventory", exact=True),
        NavEntry(
            "inventory-stock",
            _l("Bestand"),
            "boxes",
            f"/inventory/{ITEM_TYPES[0].path}",
            also_active=tuple(f"/inventory/{item_type.path}" for item_type in ITEM_TYPES),
        ),
        # Issuing and taking back several items by scan (#219)
        NavEntry(
            "inventory-scan",
            _l("Ausgabe per Scan"),
            "upc-scan",
            "/inventory/scan",
            permission=ISSUE,
        ),
        # Due inspections, repairs and their costs (#212)
        NavEntry(
            "inventory-maintenance",
            _l("Wartung"),
            "wrench",
            "/inventory/maintenance",
            permission=WRITE,
        ),
        # Stocktaking of an area or location (#241)
        NavEntry(
            "inventory-counts",
            _l("Inventur"),
            "clipboard-check",
            "/inventory/counts",
            permission=WRITE,
        ),
        # Items issued to oneself (#210), also for members who may not read the inventory
        NavEntry(
            "inventory-mine",
            _l("Meine Ausrüstung"),
            "person-badge",
            MINE_PATH,
            permission=OWN,
            mine=True,
            description=_l("Was dir die Gruppe ausgegeben hat."),
        ),
    ),
    nav_icon="box-seam",
    # Pages that set the inventory up, in the administration of the group (#466); the issued
    # items are in the menu "Ausleihe" of the core
    admin_nav=(
        NavEntry(
            "inventory-categories",
            _l("Kategorien"),
            "tags",
            "/inventory/categories",
            permission=WRITE,
        ),
        NavEntry(
            "inventory-locations",
            _l("Standorte"),
            "geo-alt",
            "/inventory/locations",
            permission=WRITE,
        ),
        NavEntry(
            "inventory-shares", _l("Freigaben"), "share", "/inventory/shares", permission=SHARE
        ),
        NavEntry(
            "inventory-import",
            _l("Import der Inventarliste"),
            "upload",
            "/inventory/import",
            permission=WRITE,
        ),
    ),
    overview_areas=(OverviewArea("inventory", _l("Inventar"), "box-seam"),),
    tiles=(
        OverviewTile(
            _l("Inventar"),
            "/inventory",
            icon="box-seam",
            description=_l("Instrumente, Uniformen und Material mit Bestand und Ausleihe."),
            area="inventory",
            key="inventory",
        ),
        # The other entries of the menu "Inventar" (#735); "Meine Ausrüstung" is a personal tile
        OverviewTile(
            _l("Bestand"),
            f"/inventory/{ITEM_TYPES[0].path}",
            icon="boxes",
            description=_l("Die Listen aller Bereiche mit Suche und Filtern."),
            area="inventory",
            key="inventory-stock",
        ),
        OverviewTile(
            _l("Ausgabe per Scan"),
            "/inventory/scan",
            ISSUE,
            icon="upc-scan",
            description=_l("Mehrere Gegenstände scannen und ausgeben oder zurücknehmen."),
            area="inventory",
            key="inventory-scan",
        ),
        OverviewTile(
            _l("Wartung"),
            "/inventory/maintenance",
            WRITE,
            icon="wrench",
            description=_l("Fällige Prüfungen, Reparaturen und ihre Kosten."),
            area="inventory",
            key="inventory-maintenance",
        ),
        OverviewTile(
            _l("Inventur"),
            "/inventory/counts",
            WRITE,
            icon="clipboard-check",
            description=_l("Einen Bereich oder Standort zählen und abhaken."),
            area="inventory",
            key="inventory-counts",
        ),
    ),
    template_dir=Path(__file__).parent / "templates",
    # Reason text of a missing count in a stocktaking, in the language of the page (#586)
    template_globals={"count_missing_reason": missing_reason_text},
    # Reason of a retirement, also the one a stocktaking writes (#586)
    template_filters={"retired_reason": shown_reason},
    overview_figures=overview_figures,
    overview_charts=overview_charts,
    suggest_fields=SUGGEST_FIELDS,
    # Issuing single items to members and others (#209), shared ones at the level "issue" too
    loan_kinds=(LOAN_KIND,),
    # Names on the loans go when the card index erases the person (#1152)
    erasure=loan_erasure((LOAN_KIND,)),
    # Short links and QR codes of own items (#217)
    link_kinds=(LINK_KIND,),
    # What items and their repairs cost is proposed to the bookkeeping (#697)
    accounting_sources=(ITEM_PURCHASES, REPAIRS),
    stat_figures=STAT_FIGURES,
    stat_snapshot=stat_snapshot,
    # Categories, items, maintenance, counts and grants move with the account (#293)
    account_transfer=ACCOUNT_TRANSFER,
    # Readable tables for the export (#728); loans, history and short links are in "allgemein"
    table_export=inventar_tables,
    # Whoever maintains the inventory sets it up (#728); the purchase data belongs to the item
    export_permission=WRITE,
    # The grants to other groups need the right to share, the export leaves them out without it
    export_rights=(SHARE,),
    table_schemas=INVENTAR_TABLE_SCHEMAS,
)
