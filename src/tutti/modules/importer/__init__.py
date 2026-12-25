# SPDX-License-Identifier: AGPL-3.0-or-later
"""Module "Import": the import assistant that turns PDFs into score sets with sorted parts.

Only the description lives here; the routes are imported when the app asks for them. The module
hangs the section "Importe" onto the administration of a group, nothing else shows in the
navigation. New groups start with it switched on, existing groups switch it on in their settings.
"""

from collections.abc import Sequence
from pathlib import Path

from fastapi import APIRouter
from sqlalchemy.orm import Session, sessionmaker

from tutti.background import BackgroundWorker
from tutti.config import Settings
from tutti.i18n import _l
from tutti.modules import ModuleRole, ModuleSpec, NavEntry, OverviewArea, OverviewTile
from tutti.modules.importer.export_tables import IMPORT_TABLE_SCHEMAS, import_tables
from tutti.permissions import Permission


def _load_routers() -> list[APIRouter]:
    """Imports and returns the page routers of the module.

    :return: router below ``/g/{slug}/admin/imports``
    """
    from tutti.modules.importer.routes import router

    return [router]


def _load_api_routers() -> list[APIRouter]:
    """Imports and returns the JSON routers of the module.

    :return: router below ``/api/v1/g/{slug}/imports``
    """
    from tutti.modules.importer.api import router

    return [router]


def _workers(factory: sessionmaker[Session], settings: Settings) -> Sequence[BackgroundWorker]:
    """Names the ``IMPORT_WORKER_THREADS`` threads that process the import jobs.

    :param factory: Session factory of the process.
    :param settings: Settings of the process.
    :return: The workers, not started yet.
    """
    from tutti.modules.importer.service import ImportWorker

    return [
        ImportWorker(factory, settings) for _index in range(max(settings.import_worker_threads, 1))
    ]


def _housekeeping(db: Session, settings: Settings) -> int:
    """Deletes imports nobody confirmed once ``IMPORT_RETENTION_DAYS`` have passed (#357).

    :param db: Database session.
    :param settings: Settings of the app.
    :return: Number of jobs deleted.
    """
    from tutti.modules.importer.service import purge_old_jobs

    return purge_old_jobs(db, settings)


MODULE = ModuleSpec(
    key="import",
    label=_l("Import"),
    description=_l("Import-Assistent: PDFs hochladen, Stimmen erkennen und als Notensatz anlegen."),
    load_routers=_load_routers,
    load_api_routers=_load_api_routers,
    workers=_workers,
    housekeeping=_housekeeping,
    permissions=(Permission("import.verwenden", _l("Import-Assistent benutzen")),),
    # The import fills the score archive, so its right belongs to the role "Notenwart"
    roles=(ModuleRole("editor", "Notenwart"),),
    default_enabled=True,
    # Daily work of the score archive, so its entry is part of the menu "Noten" (#466); the pages
    # keep their paths below /admin
    nav=(
        NavEntry("imports", _l("PDF-Import"), "cloud-upload", "/admin/imports", "import.verwenden"),
    ),
    nav_menu="noten",
    # Own area for a group without the score archive: the sidebar then shows its own menu "Import",
    # and the start page gives it the same place instead of "Weiteres" (#735)
    overview_areas=(OverviewArea("import", _l("Import"), "grid"),),
    # The entry of the menu "Noten" as a tile in the area of the score archive (#735); without that
    # area the tile moves to the area above
    tiles=(
        OverviewTile(
            _l("PDF-Import"),
            "/admin/imports",
            "import.verwenden",
            icon="cloud-upload",
            description=_l("PDFs hochladen, Stimmen erkennen und als Notensatz anlegen."),
            area="music",
            key="pdf-import",
        ),
    ),
    template_dir=Path(__file__).parent / "templates",
    table_export=import_tables,
    # Whoever uses the import assistant may export its jobs (#728)
    export_permission="import.verwenden",
    table_schemas=IMPORT_TABLE_SCHEMAS,
)
