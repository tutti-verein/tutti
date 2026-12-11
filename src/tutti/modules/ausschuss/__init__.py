# SPDX-License-Identifier: AGPL-3.0-or-later
"""Module "Ausschuss" (#590): meetings and minutes of the club's committee.

The minutes live in Word files today; open tasks, decisions and postponed topics are scattered
in them and copied to the next meeting by hand. This module gathers them (milestone "Ausschuss").
It is a module of its own and not a part of "Organisation" because its readers differ: every
member sees the projects, the minutes only the committee. This first step brings the
description, the permissions and an empty start page; tables get the prefix
``committee_`` with the issues that need them. Only the description lives here; the routes are
imported when the app asks for them.
"""

from pathlib import Path

from fastapi import APIRouter

from tutti.i18n import _l
from tutti.modules import ModuleSpec, NavEntry, OverviewArea, OverviewTile
from tutti.modules.ausschuss.access import (
    CONFIDENTIAL,
    OWN,
    READ,
    RELEASE,
    TEMPLATES,
    WRITE,
)
from tutti.permissions import Permission


def _load_routers() -> list[APIRouter]:
    """Imports and returns the page routers of the module.

    :return: routers below ``/g/{slug}/committee``
    """
    from tutti.modules.ausschuss.routes import router

    return [router]


def _load_api_routers() -> list[APIRouter]:
    """Imports and returns the JSON routers of the module.

    :return: routers below ``/api/v1/g/{slug}/committee``
    """
    from tutti.modules.ausschuss.api import router

    return [router]


MODULE = ModuleSpec(
    key="ausschuss",
    label=_l("Ausschuss"),
    description=_l(
        "Sitzungen und Protokolle des Vereinsausschusses: Tagesordnung, Beschlüsse und "
        "Aufgaben, die von Sitzung zu Sitzung weiterlaufen."
    ),
    load_routers=_load_routers,
    load_api_routers=_load_api_routers,
    # No module role of its own: the standard role "Ausschuss" of the core (key ``committee``,
    # #658) already holds every module right, releasing and confidential items included, and a
    # second role of the same name is refused (``uq_roles_group_id_name``)
    permissions=(
        Permission(
            READ, _l("Sitzungen, Tagesordnungen, Protokolle, Beschlüsse und Aufgaben ansehen")
        ),
        Permission(WRITE, _l("Sitzungen planen, Themen einreichen und Protokoll führen")),
        Permission(RELEASE, _l("Protokolle abschließen und wieder öffnen, Sitzungen löschen")),
        # Personnel, minors, finances of single persons: not for every reader of the minutes
        Permission(
            CONFIDENTIAL,
            _l(
                "Vertrauliche Punkte (Personal, Minderjährige, Finanzen Einzelner) "
                "sehen und schreiben"
            ),
        ),
        Permission(TEMPLATES, _l("Vorlagen, Rubriken und Besetzung des Ausschusses pflegen")),
        # Tasks also go to musicians outside the committee, who tick them off (11.12.2026)
        Permission(
            OWN,
            _l("Eigene Aufgaben aus Sitzungen sehen und abhaken"),
            for_members=True,
            personal=True,
        ),
    ),
    read_permission=READ,
    # Further entries (meetings, topics, tasks, decisions; administration) come with their pages
    nav=(NavEntry("ausschuss", _l("Übersicht"), "grid", "/committee", exact=True),),
    nav_icon="journal-text",
    overview_areas=(OverviewArea("ausschuss", _l("Ausschuss"), "journal-text"),),
    tiles=(
        OverviewTile(
            _l("Ausschuss"),
            "/committee",
            icon="journal-text",
            description=_l("Sitzungen, Protokolle, Beschlüsse und Aufgaben des Ausschusses."),
            area="ausschuss",
            key="ausschuss",
        ),
    ),
    template_dir=Path(__file__).parent / "templates",
)
