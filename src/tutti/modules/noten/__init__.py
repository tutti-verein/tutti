# SPDX-License-Identifier: AGPL-3.0-or-later
"""Module "Noten": catalog, score sets and setlists, the first module of Tutti.

Only the description lives here; the routes are imported when the app asks for them, so the
registry can be read without loading the whole module. The mapper events of the offline sync are
the exception: they must be in place before the first write, from wherever it comes. The same
holds for the history of score sets, the loan listener and the alphabetical order of setlists.
"""

from collections.abc import Sequence
from pathlib import Path

from fastapi import APIRouter
from sqlalchemy.orm import Session, sessionmaker

from tutti.background import BackgroundWorker
from tutti.config import Settings
from tutti.i18n import _l
from tutti.loans.erasure import loan_erasure
from tutti.modules import ModuleRole, ModuleSpec, NavEntry, OverviewArea, OverviewTile

# Numbers every change of score sets and setlists for the offline sync, whatever writes them
from tutti.modules.noten import sync  # noqa: F401
from tutti.modules.noten.access import WRITE
from tutti.modules.noten.accounting import SCORE_PURCHASES
from tutti.modules.noten.catalog.columns import SCORE_COLUMNS, cell_text, columns_of
from tutti.modules.noten.catalog.service import format_duration
from tutti.modules.noten.export_tables import NOTEN_TABLE_SCHEMAS, noten_tables
from tutti.modules.noten.history import HISTORY_KIND
from tutti.modules.noten.home import HOME_BLOCKS
from tutti.modules.noten.links import LINK_KIND
from tutti.modules.noten.loans import LEND, LOAN_KIND
from tutti.modules.noten.part_requests.privacy import disclosure, with_requests
from tutti.modules.noten.recorded import RECORDED, REQUEST_HISTORY_KIND, SETUP_HISTORY_KIND

# Keeps alphabetical setlists sorted when a piece is renamed, whatever renames it
from tutti.modules.noten.setlists import ordering  # noqa: F401
from tutti.modules.noten.setlists.hints import heading_text
from tutti.modules.noten.setlists.history import HISTORY_KIND as SETLIST_HISTORY_KIND
from tutti.modules.noten.setlists.references import REFERENCE_KIND as SETLIST_REFERENCE
from tutti.modules.noten.stats import (
    STAT_FIGURES,
    overview_charts,
    overview_figures,
    stat_snapshot,
)
from tutti.modules.noten.suggest import FIELDS as SUGGEST_FIELDS
from tutti.modules.noten.transfer import ACCOUNT_TRANSFER
from tutti.permissions import Permission


def _load_routers() -> list[APIRouter]:
    """Imports and returns the routers of the module.

    :return: routers for the start page, catalog, history, score files, receipts, setlists and
        repertoire folders below the group path
    """
    from tutti.modules.noten.catalog.history_routes import router as history_router
    from tutti.modules.noten.catalog.label_routes import router as label_router
    from tutti.modules.noten.catalog.routes import router as catalog_router
    from tutti.modules.noten.folder.routes import router as folder_router
    from tutti.modules.noten.forscore_sync.routes import router as forscore_sync_router
    from tutti.modules.noten.overview_routes import router as overview_router
    from tutti.modules.noten.part_requests.routes import router as part_requests_router
    from tutti.modules.noten.scores.receipt_routes import router as receipt_router
    from tutti.modules.noten.scores.routes import router as scores_router
    from tutti.modules.noten.setlists.history_routes import router as setlist_history_router
    from tutti.modules.noten.setlists.routes import repertoire_router
    from tutti.modules.noten.setlists.routes import router as setlists_router
    from tutti.modules.noten.setlists.template_routes import (
        admin_router as setlist_templates_router,
    )
    from tutti.modules.noten.setlists.template_routes import setlist_router as setlist_copy_router
    from tutti.modules.noten.setlists.type_routes import router as setlist_types_router
    from tutti.modules.noten.stock_import.routes import router as stock_import_router

    return [
        # Before the catalog, which would take /scores/labels for a score set id
        label_router,
        catalog_router,
        history_router,
        scores_router,
        receipt_router,
        setlists_router,
        setlist_history_router,
        setlist_types_router,
        setlist_templates_router,
        setlist_copy_router,
        repertoire_router,
        folder_router,
        part_requests_router,
        stock_import_router,
        forscore_sync_router,
        overview_router,
    ]


def _load_api_routers() -> list[APIRouter]:
    """Imports and returns the JSON routers of the module.

    :return: the API router below ``/api/v1/g/{slug}``
    """
    from tutti.modules.noten.api import router as api_router
    from tutti.modules.noten.folder.api import router as folder_api_router
    from tutti.modules.noten.forscore_sync.api import router as forscore_sync_api_router
    from tutti.modules.noten.label_api import router as label_api_router
    from tutti.modules.noten.overview_api import router as overview_api_router
    from tutti.modules.noten.part_requests.api import router as part_requests_api_router
    from tutti.modules.noten.records_api import router as records_api_router
    from tutti.modules.noten.stock_import.api import router as stock_import_api_router
    from tutti.modules.noten.sync.api import router as sync_api_router

    return [
        # Before the score routes, which would take /scores/labels for a score set id
        label_api_router,
        overview_api_router,
        api_router,
        records_api_router,
        folder_api_router,
        part_requests_api_router,
        stock_import_api_router,
        forscore_sync_api_router,
        sync_api_router,
    ]


def _load_public_routers() -> list[APIRouter]:
    """Imports and returns the routers outside of a group path.

    :return: the router of the public share link, which checks the group of the setlist itself
    """
    from tutti.modules.noten.setlists.routes import share_router

    return [share_router]


def _workers(factory: sessionmaker[Session], settings: Settings) -> Sequence[BackgroundWorker]:
    """Names the thread that builds large folder downloads (#408).

    One thread is enough, they are rare and mostly wait on the disk.

    :param factory: Session factory of the process.
    :param settings: Settings of the process.
    :return: The workers, not started yet.
    """
    from tutti.modules.noten.folder.jobs import ExportWorker

    return [ExportWorker(factory, settings)]


def _housekeeping(db: Session, settings: Settings) -> int:
    """Deletes old folder downloads (#408) and requests for printed parts done long ago (#1467).

    :param db: Database session.
    :param settings: Settings of the app, with S3 the copies in the bucket go as well.
    :return: Number of rows deleted.
    """
    from tutti.modules.noten.folder.jobs import purge_old_exports
    from tutti.modules.noten.part_requests.service import purge_finished

    return purge_old_exports(db, settings) + purge_finished(db)


MODULE = ModuleSpec(
    key="noten",
    label=_l("Noten"),
    description=_l("Notenarchiv mit PDF-Stimmen sowie Setlists zum Drucken und Teilen."),
    load_routers=_load_routers,
    load_public_routers=_load_public_routers,
    load_api_routers=_load_api_routers,
    workers=_workers,
    housekeeping=_housekeeping,
    default_enabled=True,
    # Ready-made role with every right of the score archive; the import adds its right to it
    roles=(ModuleRole("editor", "Notenwart"),),
    permissions=(
        Permission("noten.lesen", _l("Noten, Setlists und Mappe ansehen"), for_members=True),
        Permission("noten.schreiben", _l("Noten und Setlists anlegen, ändern und löschen")),
        Permission(LEND, _l("Notensätze ausleihen und zurücknehmen")),
    ),
    read_permission="noten.lesen",
    home_blocks=HOME_BLOCKS,
    # The shop of a score set comes from the shop list of the group (#490)
    shop_permission="noten.schreiben",
    nav=(
        # Start page; its tiles lead to the pages below, which have entries of their own
        NavEntry("music", _l("Übersicht"), "grid", "/music", exact=True),
        NavEntry("scores", _l("Notensätze"), "music-note-list", "/scores"),
        NavEntry("setlists", _l("Setlists"), "list-ol", "/setlists"),
        # Folders of the current repertoire (#408), not "Mappen" so they are not mistaken for
        # "Meine Mappe"; their pages share the setlist routes
        NavEntry("repertoire", _l("Repertoire"), "journal-bookmark", "/repertoire"),
        # What musicians still need on paper (#1467), the work of the Notenwart
        NavEntry(
            "part-requests",
            _l("Fehlende Noten"),
            "printer",
            "/part-requests",
            WRITE,
            exact=True,
        ),
        # The member's folder of the current setlist, listed in "Für mich" (#466)
        NavEntry(
            "folder",
            _l("Meine Mappe"),
            "folder2-open",
            "/folder",
            mine=True,
            description=_l("Deine Stimmen für die aktuelle Setlist."),
        ),
        NavEntry(
            "my-part-requests",
            _l("Meine Notenanfragen"),
            "file-earmark-music",
            "/part-requests/mine",
            mine=True,
            description=_l("Noten, die du auf Papier brauchst, und wie weit sie sind."),
        ),
    ),
    nav_icon="file-music",
    overview_areas=(OverviewArea("music", _l("Noten"), "file-music"),),
    tiles=(
        # Like the inventory: the tile of the module leads to its start page
        OverviewTile(
            _l("Noten"),
            "/music",
            icon="file-music",
            description=_l("Notensätze suchen, ansehen und herunterladen."),
            area="music",
            key="scores",
        ),
        # The menu entry "Notensätze"; the tile "Noten" above leads to the start page
        OverviewTile(
            _l("Notensätze"),
            "/scores",
            icon="music-note-list",
            description=_l("Alle Notensätze durchsuchen und filtern."),
            area="music",
            key="score-sets",
        ),
        OverviewTile(
            _l("Setlists"),
            "/setlists",
            icon="list-ol",
            description=_l("Programme für Auftritte und Proben."),
            area="music",
            key="setlists",
        ),
        OverviewTile(
            _l("Repertoire"),
            "/repertoire",
            icon="journal-bookmark",
            description=_l("Die Mappen mit den Stücken, die gerade gespielt werden."),
            area="music",
            key="repertoire",
        ),
        # "Meine Mappe" is a tile of "Für mich", made from its menu entry (#735)
        OverviewTile(
            _l("Unvollständige Notensätze"),
            "/scores?status=incomplete",
            icon="puzzle",
            description=_l("Notensätze, denen noch Stimmen oder Angaben fehlen."),
            area="music",
            key="incomplete-scores",
        ),
        OverviewTile(
            _l("Fehlende Noten"),
            "/part-requests",
            icon="printer",
            description=_l("Welche Noten einzelne Musiker auf Papier brauchen."),
            area="music",
            key="part-requests",
            permission=WRITE,
        ),
    ),
    # Set up in the administration of the group (#466), next to the instruments of the core
    admin_nav=(
        NavEntry(
            "stock-import",
            _l("Bestandsimport"),
            "file-earmark-spreadsheet",
            "/admin/stock-import",
            "noten.schreiben",
        ),
        NavEntry(
            "forscore",
            _l("forScore-Abgleich"),
            "arrow-left-right",
            "/admin/forscore",
            "noten.schreiben",
        ),
        NavEntry(
            "setlist-types",
            _l("Setlist-Typen"),
            "tags",
            "/admin/setlist-types",
            "noten.schreiben",
        ),
        NavEntry(
            "setlist-templates",
            _l("Setlist-Vorlagen"),
            "files",
            "/admin/setlist-templates",
            "noten.schreiben",
        ),
    ),
    template_dir=Path(__file__).parent / "templates",
    template_globals={
        "SCORE_COLUMNS": SCORE_COLUMNS,
        "columns_of": columns_of,
        "cell_text": cell_text,
    },
    template_filters={
        "duration": format_duration,
        # Headings of setlists with the prefix of a hint line translated (#581)
        "setlist_heading": heading_text,
    },
    suggest_fields=SUGGEST_FIELDS,
    history_kinds=(
        HISTORY_KIND,
        SETLIST_HISTORY_KIND,
        SETUP_HISTORY_KIND,
        REQUEST_HISTORY_KIND,
    ),
    recorded=RECORDED,
    loan_kinds=(LOAN_KIND,),
    # Names on the loans and the requests for parts go when the card index erases the person (#1152)
    erasure=with_requests(loan_erasure((LOAN_KIND,))),
    disclosure=disclosure,
    link_kinds=(LINK_KIND,),
    # Projects of the organisation name the setlists of their concerts (#453)
    reference_kinds=(SETLIST_REFERENCE,),
    # What a score set costs is proposed to the bookkeeping (#697)
    accounting_sources=(SCORE_PURCHASES,),
    stat_figures=STAT_FIGURES,
    stat_snapshot=stat_snapshot,
    overview_figures=overview_figures,
    overview_charts=overview_charts,
    account_transfer=ACCOUNT_TRANSFER,
    table_export=noten_tables,
    # Whoever writes in the archive sets it up (#728); nothing in its tables is restricted
    export_permission="noten.schreiben",
    table_schemas=NOTEN_TABLE_SCHEMAS,
)
