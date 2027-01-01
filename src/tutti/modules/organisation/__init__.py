# SPDX-License-Identifier: AGPL-3.0-or-later
"""Module "Organisation" (#441, first named "Planung"): projects and events of a club.

Clubs plan concerts, festivals, anniversaries, contests and trips again and again. This module
gathers tasks, responsibilities, deadlines and checklists that otherwise live in spreadsheets and
messengers (milestone "Organisation: Projekte und Veranstaltungen", #441 to #455). Only the
description lives here; the routes are imported when the app asks for them. Unlike the
inventory, plain members read the plans and see their own tasks (decision of 05.12.2026).
"""

from pathlib import Path

from fastapi import APIRouter

from tutti.i18n import _l
from tutti.modules import ModuleRole, ModuleSpec, NavEntry, OverviewArea, OverviewTile
from tutti.modules.organisation import (
    bring,  # noqa: F401  (registers the list to bring after the shift plan, whose days it uses, #544)
    drink_copies,  # noqa: F401  (registers the drinks after the shift plan, #1005)
    events,  # noqa: F401  (registers the mapper events, #451)
    info_sheets,  # noqa: F401  (registers the info sheet as part of copies and templates, #607)
    shifts,  # noqa: F401  (registers the shift plan as part of copies and templates, #541)
)
from tutti.modules.organisation.access import (
    CASH,
    FEEDBACK,
    HELPERS,
    OWN,
    READ,
    SHIFTS,
    TEMPLATES,
    WRITE,
)
from tutti.modules.organisation.accounting import SOURCES as ACCOUNTING_SOURCES
from tutti.modules.organisation.calendar import CALENDAR_KINDS, calendar_entries
from tutti.modules.organisation.committee_links import PROJECT_LINKS
from tutti.modules.organisation.disclosure import disclosure
from tutti.modules.organisation.erasure import ERASURE
from tutti.modules.organisation.export_restrict import restrict_organisation
from tutti.modules.organisation.history import (
    CASH_HISTORY_KIND,
    DRINKS_HISTORY_KIND,
    PROJECT_HISTORY_KIND,
    REQUEST_HISTORY_KIND,
    TASK_HISTORY_KIND,
)
from tutti.modules.organisation.mine import MINE_PATH, personal_tiles
from tutti.modules.organisation.module_links import RESERVATION_SOURCE
from tutti.modules.organisation.personal import HOME_BLOCKS, PERSONAL_TASKS, TASK_TARGET
from tutti.modules.organisation.recorded import RECORDED, RECORDED_KINDS
from tutti.modules.organisation.stats import (
    STAT_FIGURES,
    overview_charts,
    overview_figures,
    stat_snapshot,
)
from tutti.modules.organisation.suggest import FIELDS as SUGGEST_FIELDS
from tutti.modules.organisation.table_export import TABLE_SCHEMAS, organisation_tables
from tutti.modules.organisation.transfer import ACCOUNT_TRANSFER
from tutti.permissions import Permission


def _load_routers() -> list[APIRouter]:
    """Imports and returns the page routers of the module.

    :return: routers below ``/g/{slug}/organisation``
    """
    from tutti.modules.organisation.bring_routes import router as bring_router
    from tutti.modules.organisation.bring_slip_routes import router as bring_slip_router
    from tutti.modules.organisation.checklist_routes import router as checklist_router
    from tutti.modules.organisation.contact_routes import router as contact_router
    from tutti.modules.organisation.cost_routes import router as cost_router
    from tutti.modules.organisation.document_routes import router as document_router
    from tutti.modules.organisation.drink_routes import router as drink_router
    from tutti.modules.organisation.helper_routes import router as helper_router
    from tutti.modules.organisation.info_sheet_routes import router as info_sheet_router
    from tutti.modules.organisation.link_routes import router as link_router
    from tutti.modules.organisation.milestone_routes import router as milestone_router
    from tutti.modules.organisation.note_routes import router as note_router
    from tutti.modules.organisation.reuse_routes import router as reuse_router
    from tutti.modules.organisation.routes import router
    from tutti.modules.organisation.shift_routes import router as shift_router
    from tutti.modules.organisation.task_routes import router as task_router
    from tutti.modules.organisation.template_routes import router as template_router
    from tutti.modules.organisation.timeline_routes import router as timeline_router

    return [
        router,
        task_router,
        milestone_router,
        checklist_router,
        note_router,
        document_router,
        contact_router,
        helper_router,
        shift_router,
        info_sheet_router,
        bring_router,
        bring_slip_router,
        link_router,
        cost_router,
        drink_router,
        timeline_router,
        template_router,
        reuse_router,
    ]


def _load_api_routers() -> list[APIRouter]:
    """Imports and returns the JSON routers of the module.

    :return: routers below ``/api/v1/g/{slug}/organisation`` (projects since #443, packages and
        tasks since #444, milestones since #445, checklists since #447, notes, documents and
        contacts since #449, the schedule since #446, templates, copies and shifts since #448,
        helpers and their requests since #542, the shift plan since #541, the info sheets since
        #607, the list to bring since #544 with its slips since #608, reserved material and
        setlists since #453, the offline sync since #451, a project as a cost
        center since #693, the drinks since #1005)
    """
    from tutti.modules.organisation.api import router
    from tutti.modules.organisation.bring_api import router as bring_router
    from tutti.modules.organisation.bring_slip_api import router as bring_slip_router
    from tutti.modules.organisation.checklist_api import router as checklist_router
    from tutti.modules.organisation.committee_api import router as committee_router
    from tutti.modules.organisation.contact_api import router as contact_router
    from tutti.modules.organisation.cost_api import router as cost_router
    from tutti.modules.organisation.document_api import router as document_router
    from tutti.modules.organisation.drink_api import router as drink_router
    from tutti.modules.organisation.helper_api import router as helper_router
    from tutti.modules.organisation.info_sheet_api import router as info_sheet_router
    from tutti.modules.organisation.link_api import router as link_router
    from tutti.modules.organisation.milestone_api import router as milestone_router
    from tutti.modules.organisation.note_api import router as note_router
    from tutti.modules.organisation.overview_api import router as overview_router
    from tutti.modules.organisation.shift_api import router as shift_router
    from tutti.modules.organisation.sync_api import router as sync_router
    from tutti.modules.organisation.task_api import router as task_router
    from tutti.modules.organisation.template_api import router as template_router
    from tutti.modules.organisation.timeline_api import router as timeline_router

    return [
        overview_router,
        router,
        task_router,
        milestone_router,
        checklist_router,
        committee_router,
        note_router,
        document_router,
        contact_router,
        helper_router,
        shift_router,
        info_sheet_router,
        bring_router,
        bring_slip_router,
        link_router,
        cost_router,
        drink_router,
        timeline_router,
        template_router,
        sync_router,
    ]


def _load_personal_routers() -> list[APIRouter]:
    """Imports and returns the page routers members reach without reading the plans.

    These are "Meine Aufgaben" (#444), the feedback (#620) and the cash registers (#698). Members
    assigned in a project note feedback, and whoever is responsible for a register counts it, with
    ``organisation.eigene`` alone; the routes check the read permission or the own tasks
    themselves.

    :return: the routers below ``/g/{slug}/organisation/mine``, of the feedback and the registers
    """
    from tutti.modules.organisation.cash_routes import router as cash_router
    from tutti.modules.organisation.feedback_routes import router as feedback_router
    from tutti.modules.organisation.mine_routes import router

    return [router, feedback_router, cash_router]


def _load_personal_api_routers() -> list[APIRouter]:
    """Imports and returns the JSON routers members reach without reading the plans.

    The same as the pages (``_load_personal_routers``): "Meine Aufgaben" (#444), the feedback
    (#620) and the cash registers (#698).

    :return: the routers below ``/api/v1/g/{slug}/organisation/mine``, of the feedback and the
        registers
    """
    from tutti.modules.organisation.cash_api import router as cash_router
    from tutti.modules.organisation.feedback_api import router as feedback_router
    from tutti.modules.organisation.mine_api import router

    return [router, feedback_router, cash_router]


MODULE = ModuleSpec(
    key="organisation",
    label=_l("Organisation"),
    description=_l(
        "Projekte und Veranstaltungen planen: Arbeitspakete, Aufgaben, Meilensteine, "
        "Checklisten, Notizen, Dokumente, Kontakte, Helfer, Schichtpläne, Mitbringlisten und "
        "Kassen, mit Material aus dem Inventar und Setlists aus den Noten."
    ),
    load_routers=_load_routers,
    load_api_routers=_load_api_routers,
    # "Meine Aufgaben" (#444): reachable with organisation.eigene alone, no read permission needed
    load_personal_routers=_load_personal_routers,
    load_personal_api_routers=_load_personal_api_routers,
    personal_tiles=personal_tiles,
    personal_tasks=PERSONAL_TASKS,
    home_blocks=HOME_BLOCKS,
    task_target=TASK_TARGET,
    # The committee links items and decisions to projects and reads their state (#772)
    project_links=PROJECT_LINKS,
    roles=(ModuleRole("organisation", "Organisation"),),
    permissions=(
        Permission(READ, _l("Projekte, Zeitpläne und Checklisten ansehen"), for_members=True),
        Permission(
            WRITE,
            _l(
                "Projekte, Arbeitspakete, Aufgaben, Meilensteine und Checklisten anlegen und ändern"
            ),
        ),
        Permission(TEMPLATES, _l("Vorlagen für wiederkehrende Veranstaltungen pflegen")),
        # Members are often responsible for tasks themselves, so they tick off their own (#444)
        Permission(
            OWN,
            _l("Eigene Aufgaben und Checklistenpunkte sehen und abhaken (Meine Aufgaben)"),
            for_members=True,
            personal=True,
        ),
        # Personal data of third parties (#449, #542, decision of 05.12.2026): only for the role
        # Organisation and the board, never for plain members
        Permission(
            HELPERS,
            _l(
                "Helferkartei, Helfer-Anfragen und Kontakte pflegen, mit Telefonnummern, "
                "E-Mail-Adressen und Notizen"
            ),
        ),
        # The shift plan (#541, decision of 05.12.2026): its own right, independent of writing the
        # project; the role Organisation and the board, not members (no signing up oneself)
        Permission(SHIFTS, _l("Schichtplan einrichten und Helfer in Schichten einteilen")),
        # Evaluating feedback of events (#620, decision of 08.12.2026): with the right to write by
        # default (board and role Organisation); the lead of a project evaluates it without it
        Permission(
            FEEDBACK,
            _l("Feedback zu Projekten auswerten, zusammenführen und in Vorlagen übernehmen"),
        ),
        # Cash registers of events (#698) and their drinks (#1005): the role Organisation and the
        # board, not the committee, which does not see the books either; whoever is responsible
        # for a register counts it without this right
        Permission(
            CASH,
            _l("Kassen und Getränke von Veranstaltungen einrichten, alle sehen und abrechnen"),
            for_committee=False,
        ),
    ),
    read_permission=READ,
    # Projects and tasks keep a history (#442), written by service.py
    history_kinds=(
        PROJECT_HISTORY_KIND,
        TASK_HISTORY_KIND,
        REQUEST_HISTORY_KIND,
        CASH_HISTORY_KIND,
        DRINKS_HISTORY_KIND,
        *RECORDED_KINDS,
    ),
    recorded=RECORDED,
    # Closed cash registers become proposals in the bookkeeping (#698)
    accounting_sources=ACCOUNTING_SOURCES,
    # Places and names of people without an account in the project forms (#443)
    suggest_fields=SUGGEST_FIELDS,
    nav=(
        NavEntry("organisation", _l("Übersicht"), "grid", "/organisation", exact=True),
        NavEntry(
            "organisation-projects", _l("Projekte"), "calendar-event", "/organisation/projects"
        ),
        # Tasks still to do of all projects by person (#444)
        NavEntry("organisation-tasks", _l("Offene Aufgaben"), "list-check", "/organisation/tasks"),
        # Card index of helpers (#542), only for those who maintain it
        NavEntry(
            "organisation-helpers",
            _l("Helfer"),
            "people",
            "/organisation/helpers",
            permission=HELPERS,
        ),
        # The member's own tasks (#444), also for members who may not read the plans
        NavEntry(
            "organisation-mine",
            _l("Meine Aufgaben"),
            "check2-square",
            MINE_PATH,
            permission=OWN,
            mine=True,
            description=_l("Aufgaben, die dir zugeteilt sind."),
        ),
    ),
    # Setup of the module (#572, rule "Einrichtung gehört in die Verwaltung"): the pages keep their
    # paths, so project pages still link to a contact and "Aus Vorlage" stays in the daily work
    admin_nav=(
        # Contacts of the group, suppliers and authorities (#449); the entry is for those who
        # maintain them and see phone and email, members still open a contact from a project
        NavEntry(
            "organisation-contacts",
            _l("Kontakte"),
            "person-lines-fill",
            "/organisation/contacts",
            permission=HELPERS,
        ),
        # Templates for recurring events (#448), only for those who maintain them
        NavEntry(
            "organisation-templates",
            _l("Vorlagen"),
            "files",
            "/organisation/templates",
            permission=TEMPLATES,
        ),
        # Default texts of printed sheets such as the info sheets of helpers (#607), for those who
        # set up the shift plan, and the slip templates of the list to bring (#608), for those who
        # maintain templates
        NavEntry(
            "organisation-print-templates",
            _l("Druckvorlagen"),
            "printer",
            "/organisation/print-templates",
            permission=SHIFTS,
            any_of=(TEMPLATES,),
        ),
    ),
    nav_icon="kanban",
    overview_areas=(OverviewArea("organisation", _l("Organisation"), "kanban"),),
    tiles=(
        OverviewTile(
            _l("Organisation"),
            "/organisation",
            icon="kanban",
            description=_l("Projekte, Aufgaben und Dienste für Feste und Auftritte."),
            area="organisation",
            key="organisation",
        ),
        # The other entries of the menu "Organisation" (#735); "Meine Aufgaben" is a personal tile
        OverviewTile(
            _l("Projekte"),
            "/organisation/projects",
            icon="calendar-event",
            description=_l("Alle Projekte und Veranstaltungen mit ihrem Stand."),
            area="organisation",
            key="organisation-projects",
        ),
        OverviewTile(
            _l("Offene Aufgaben"),
            "/organisation/tasks",
            icon="list-check",
            description=_l("Was noch zu tun ist, nach Person."),
            area="organisation",
            key="organisation-tasks",
        ),
        OverviewTile(
            _l("Helfer"),
            "/organisation/helpers",
            HELPERS,
            icon="people",
            description=_l("Die Kartei der Helferinnen und Helfer."),
            area="organisation",
            key="organisation-helpers",
        ),
    ),
    # Figures and charts of the start page and the statistics (#450): counts only, never people
    stat_figures=STAT_FIGURES,
    stat_snapshot=stat_snapshot,
    overview_figures=overview_figures,
    overview_charts=overview_charts,
    template_dir=Path(__file__).parent / "templates",
    # Projects reserve inventory items for their days (#453); the core then refuses to issue
    # them to others in that period (decision of 05.12.2026)
    reservations=RESERVATION_SOURCE,
    # Projects, helpers, contacts and templates move with the account (#451)
    account_transfer=ACCOUNT_TRANSFER,
    # Own tasks, shifts and event days in the personal calendar subscription (#604)
    calendar_kinds=CALENDAR_KINDS,
    calendar_entries=calendar_entries,
    # The setup right of the module, as for its templates (#728)
    export_permission=TEMPLATES,
    # Rights beyond reading and setting up that the export of this module alone looks at: those
    # of the card index, the shift plan, the feedback and the cash registers, and the read rights
    # of the modules whose objects projects reserve or link (inventory, score archive). Without
    # one, the matching
    # tables, columns, rows and files are left out (``export_restrict.py``)
    export_rights=(HELPERS, SHIFTS, FEEDBACK, CASH, "inventar.lesen", "noten.lesen"),
    export_restrict=restrict_organisation,
    # What the module adds to the information about a person's data (#1067)
    disclosure=disclosure,
    # Their data go when the card index erases the person (#1152)
    erasure=ERASURE,
    # Everything the planning stores as tables for the readable export (#728)
    table_export=organisation_tables,
    table_schemas=TABLE_SCHEMAS,
)
