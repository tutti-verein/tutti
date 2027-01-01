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

from collections.abc import Sequence
from pathlib import Path

from fastapi import APIRouter
from sqlalchemy.orm import Session, sessionmaker

from tutti.background import BackgroundWorker
from tutti.config import Settings
from tutti.i18n import N_, _l
from tutti.modules import ModuleRole, ModuleSpec, NavEntry, OverviewArea, OverviewTile
from tutti.modules.ausschuss.access import (
    CONFIDENTIAL,
    OWN,
    READ,
    RELEASE,
    SATZUNG,
    TEMPLATES,
    WRITE,
)
from tutti.modules.ausschuss.address_use import ADDRESS_BOOK
from tutti.modules.ausschuss.calendar import CALENDAR_KINDS, calendar_entries
from tutti.modules.ausschuss.disclosure import disclosure
from tutti.modules.ausschuss.erasure import ERASURE
from tutti.modules.ausschuss.export_restrict import restrict_committee
from tutti.modules.ausschuss.history import HISTORY_KINDS
from tutti.modules.ausschuss.personal import (
    HOME_BLOCKS,
    MINE_PATH,
    PERSONAL_TASKS,
    personal_tiles,
)
from tutti.modules.ausschuss.project_links import PROJECT_DISCUSSIONS, PROJECT_LETTERS
from tutti.modules.ausschuss.recorded import RECORDED, RECORDED_KINDS
from tutti.modules.ausschuss.stats import STAT_FIGURES, overview_figures, stat_snapshot
from tutti.modules.ausschuss.table_export import TABLE_SCHEMAS, committee_tables
from tutti.modules.ausschuss.topic_target import TOPIC_TARGET
from tutti.modules.ausschuss.transfer import ACCOUNT_TRANSFER
from tutti.permissions import Permission


def _load_routers() -> list[APIRouter]:
    """Imports and returns the page routers of the module.

    :return: routers below ``/g/{slug}/committee``
    """
    from tutti.modules.ausschuss.appointment_routes import router as appointment_router
    from tutti.modules.ausschuss.assembly_document_routes import router as assembly_document_router
    from tutti.modules.ausschuss.assembly_result_routes import router as assembly_result_router
    from tutti.modules.ausschuss.assembly_routes import router as assembly_router
    from tutti.modules.ausschuss.bylaw_routes import router as bylaw_router
    from tutti.modules.ausschuss.decision_routes import router as decision_router
    from tutti.modules.ausschuss.document_routes import router as document_router
    from tutti.modules.ausschuss.election_routes import router as election_router
    from tutti.modules.ausschuss.import_routes import router as import_router
    from tutti.modules.ausschuss.letter_routes import router as letter_router
    from tutti.modules.ausschuss.letter_setup_routes import router as letter_setup_router
    from tutti.modules.ausschuss.meeting_routes import router as meeting_router
    from tutti.modules.ausschuss.minutes_routes import router as minutes_router
    from tutti.modules.ausschuss.office_routes import router as office_router
    from tutti.modules.ausschuss.pdf_routes import router as pdf_router
    from tutti.modules.ausschuss.project_link_routes import router as project_link_router
    from tutti.modules.ausschuss.quorum_routes import router as quorum_router
    from tutti.modules.ausschuss.reminder_routes import router as reminder_router
    from tutti.modules.ausschuss.routes import router
    from tutti.modules.ausschuss.rubric_routes import router as rubric_router
    from tutti.modules.ausschuss.seat_routes import router as seat_router
    from tutti.modules.ausschuss.signing_routes import (
        settings_router as signing_settings_page_router,
    )
    from tutti.modules.ausschuss.task_routes import router as task_router
    from tutti.modules.ausschuss.template_routes import router as template_router
    from tutti.modules.ausschuss.topic_routes import router as topic_router

    return [
        router,
        # Before the template router: ``/assembly-template`` must not be read as a template id
        assembly_router,
        assembly_result_router,
        assembly_document_router,
        meeting_router,
        minutes_router,
        rubric_router,
        template_router,
        bylaw_router,
        seat_router,
        office_router,
        election_router,
        appointment_router,
        letter_router,
        letter_setup_router,
        task_router,
        decision_router,
        project_link_router,
        topic_router,
        document_router,
        import_router,
        pdf_router,
        quorum_router,
        signing_settings_page_router,
        reminder_router,
    ]


def _load_personal_routers() -> list[APIRouter]:
    """Imports and returns the page routers about the member's own tasks (#597).

    :return: the router below ``/g/{slug}/committee/mine``
    """
    from tutti.modules.ausschuss.assembly_member_routes import router as assembly_member_router
    from tutti.modules.ausschuss.bylaw_read_routes import router as bylaw_read_router
    from tutti.modules.ausschuss.mine_routes import router
    from tutti.modules.ausschuss.signing_routes import router as signing_router

    # The regulations are read by every member (#752): the router names its rights itself; so does
    # the signing of minutes (#756), open to the people asked to sign (``ausschuss.eigene`` alone)
    return [router, bylaw_read_router, assembly_member_router, signing_router]


def _load_personal_api_routers() -> list[APIRouter]:
    """Imports and returns the JSON routers of the member's own things (#597, #752).

    :return: the routers below ``/api/v1/g/{slug}/committee/mine`` and ``…/bylaws``
    """
    from tutti.modules.ausschuss.assembly_document_api import (
        member_router as assembly_document_router,
    )
    from tutti.modules.ausschuss.assembly_member_api import router as assembly_member_router
    from tutti.modules.ausschuss.bylaw_pdf_api import router as bylaw_pdf_router
    from tutti.modules.ausschuss.bylaws_api import router as bylaws_router
    from tutti.modules.ausschuss.mine_api import router
    from tutti.modules.ausschuss.signing_api import personal_router as signing_router

    # The signatures of minutes are asked of people who may hold ``ausschuss.eigene`` alone (#756)
    # The regulations are open to members without ``ausschuss.lesen`` (#752): every route names
    # its right, the registry checks the module switch only
    # The PDF routes come first: ``…/versions/{id}.pdf`` would match ``…/versions/{id}`` otherwise
    # The routes of the documents of a general meeting come before ``…/assemblies/{id}``
    return [
        router,
        signing_router,
        bylaw_pdf_router,
        bylaws_router,
        assembly_document_router,
        assembly_member_router,
    ]


def _load_api_routers() -> list[APIRouter]:
    """Imports and returns the JSON routers of the module.

    :return: routers below ``/api/v1/g/{slug}/committee``
    """
    from tutti.modules.ausschuss.api import router
    from tutti.modules.ausschuss.appointments_api import router as appointments_router
    from tutti.modules.ausschuss.assembly_api import router as assembly_router
    from tutti.modules.ausschuss.assembly_document_api import router as assembly_invitation_router
    from tutti.modules.ausschuss.decisions_api import router as decisions_router
    from tutti.modules.ausschuss.documents_api import router as documents_router
    from tutti.modules.ausschuss.import_api import router as import_api_router
    from tutti.modules.ausschuss.letters_api import router as letters_router
    from tutti.modules.ausschuss.meetings_api import router as meetings_router
    from tutti.modules.ausschuss.minutes_api import router as minutes_router
    from tutti.modules.ausschuss.offices_api import router as offices_router
    from tutti.modules.ausschuss.overview_api import router as overview_router
    from tutti.modules.ausschuss.pdf_api import router as pdf_api_router
    from tutti.modules.ausschuss.project_links_api import router as project_links_router
    from tutti.modules.ausschuss.reminders_api import router as reminders_router
    from tutti.modules.ausschuss.search_api import router as search_router
    from tutti.modules.ausschuss.setup_api import router as setup_router
    from tutti.modules.ausschuss.signing_api import router as signing_settings_router
    from tutti.modules.ausschuss.sync_api import router as sync_router
    from tutti.modules.ausschuss.tasks_api import router as tasks_router
    from tutti.modules.ausschuss.topics_api import router as topics_router

    return [
        router,
        setup_router,
        offices_router,
        meetings_router,
        assembly_router,
        assembly_invitation_router,
        minutes_router,
        appointments_router,
        letters_router,
        tasks_router,
        decisions_router,
        project_links_router,
        topics_router,
        documents_router,
        import_api_router,
        pdf_api_router,
        overview_router,
        search_router,
        sync_router,
        signing_settings_router,
        reminders_router,
    ]


def _workers(factory: sessionmaker[Session], settings: Settings) -> Sequence[BackgroundWorker]:
    """Names the thread that sends the reminders to the responsibles of topics (#842).

    Several of them at once are safe, the record of sent reminders keeps each person to one mail
    per meeting.

    :param factory: Session factory of the process.
    :param settings: Settings of the process.
    :return: The workers, not started yet.
    """
    from tutti.modules.ausschuss.reminders import ReminderWorker

    return [ReminderWorker(factory, settings)]


def _housekeeping(db: Session, settings: Settings) -> int:
    """Deletes birthdays a year after their day (#596), data of third persons.

    :param db: Database session.
    :param settings: Settings of the app.
    :return: Number of birthdays deleted.
    """
    from tutti.clock import today
    from tutti.modules.ausschuss.birthdays import purge_old_birthdays

    deleted = purge_old_birthdays(db, today())
    db.commit()
    return deleted


MODULE = ModuleSpec(
    key="ausschuss",
    label=_l("Ausschuss"),
    description=_l(
        "Sitzungen und Protokolle des Vereinsausschusses: Tagesordnung, Beschlüsse und "
        "Aufgaben, die von Sitzung zu Sitzung weiterlaufen."
    ),
    load_routers=_load_routers,
    load_api_routers=_load_api_routers,
    load_personal_routers=_load_personal_routers,
    load_personal_api_routers=_load_personal_api_routers,
    personal_tiles=personal_tiles,
    personal_tasks=PERSONAL_TASKS,
    home_blocks=HOME_BLOCKS,
    # Own tasks, general meetings (#1223), meetings and accepted dates in the calendar
    # subscription (#604)
    calendar_kinds=CALENDAR_KINDS,
    calendar_entries=calendar_entries,
    # The organisation shows "Besprochen im Ausschuss" at a project (#772)
    project_discussions=PROJECT_DISCUSSIONS,
    # Its letters stand with the documents of the project (#1433)
    project_letters=PROJECT_LETTERS,
    # The card index notes the honours of a year as a topic (#717)
    topic_target=TOPIC_TARGET,
    workers=_workers,
    housekeeping=_housekeeping,
    # No module role of its own: the standard role "Ausschuss" of the core (key ``committee``,
    # #658) already holds every module right, releasing and confidential items included, and a
    # second role of the same name is refused (``uq_roles_group_id_name``). The treasurer always
    # belongs to the committee and may do there what every other member of it may (decision of
    # 30.12.2026, #1435)
    roles=(ModuleRole("kassier", N_("Kassier")),),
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
            # Opt-out for AI assistants (#602): the MCP server delivers to the model provider
            assistant_blocked=True,
        ),
        Permission(TEMPLATES, _l("Vorlagen, Rubriken und Besetzung des Ausschusses pflegen")),
        # The regulations are for every member, the minutes are not (#752, decision of 12.12.2026)
        Permission(
            SATZUNG,
            _l("Satzung und Ordnungen des Vereins lesen (geltende und frühere Fassungen)"),
            for_members=True,
        ),
        # Tasks also go to musicians outside the committee, who tick them off (11.12.2026)
        Permission(
            OWN,
            _l("Eigene Aufgaben aus Sitzungen sehen und abhaken"),
            for_members=True,
            personal=True,
        ),
    ),
    read_permission=READ,
    nav=(
        NavEntry("ausschuss", _l("Übersicht"), "grid", "/committee", exact=True),
        NavEntry("ausschuss-search", _l("Suche"), "search", "/committee/search"),
        NavEntry("ausschuss-meetings", _l("Sitzungen"), "calendar-event", "/committee/meetings"),
        # Birthdays are a tab of the same page, so the entry stays active there (#596)
        NavEntry(
            "ausschuss-appointments",
            _l("Termine"),
            "calendar-check",
            "/committee/appointments",
            also_active=("/committee/birthdays",),
        ),
        NavEntry("ausschuss-topics", _l("Themen"), "bookmarks", "/committee/topics"),
        NavEntry("ausschuss-tasks", _l("Aufgaben"), "list-check", "/committee/tasks"),
        NavEntry("ausschuss-decisions", _l("Beschlüsse"), "journal-check", "/committee/decisions"),
        NavEntry("ausschuss-letters", _l("Schreiben"), "envelope-paper", "/committee/letters"),
        # Elections due and the chronicle of the offices are one area (#753); the chronicle opens
        # from the page of the elections
        NavEntry(
            "ausschuss-elections",
            _l("Wahlen"),
            "person-check",
            "/committee/elections",
            also_active=("/committee/office-history",),
        ),
        # The regulations are for every member, also without the read permission of the module
        # (#752); whoever reads the module or maintains the regulations sees the entry as well
        NavEntry(
            "ausschuss-satzung",
            _l("Satzung"),
            "journal-bookmark",
            "/committee/satzung",
            permission=SATZUNG,
            any_of=(READ, TEMPLATES),
            standalone=True,
        ),
        # The general meetings of the club for members (#755), same rights as the regulations
        NavEntry(
            "ausschuss-assemblies",
            _l("Mitgliederversammlungen"),
            "people",
            "/committee/assemblies",
            permission=SATZUNG,
            any_of=(READ, TEMPLATES),
            standalone=True,
        ),
        # The member's own tasks from the minutes (#597), also for those who may not read them
        NavEntry(
            "ausschuss-mine",
            _l("Sitzungsaufgaben"),
            "check2-square",
            MINE_PATH,
            permission=OWN,
            mine=True,
            description=_l("Aufgaben, die dir im Ausschuss zugeteilt sind."),
        ),
    ),
    # The setup of the committee belongs to the administration (decision of 07.12.2026, #593)
    admin_nav=(
        NavEntry(
            "ausschuss-templates",
            _l("Sitzungsvorlagen"),
            "files",
            "/committee/templates",
            permission=TEMPLATES,
        ),
        NavEntry(
            "ausschuss-letter-templates",
            _l("Briefvorlagen"),
            "envelope-paper",
            "/committee/letter-templates",
            permission=TEMPLATES,
        ),
        NavEntry(
            "ausschuss-rubrics",
            _l("Rubriken"),
            "tags",
            "/committee/rubrics",
            permission=TEMPLATES,
        ),
        NavEntry(
            "ausschuss-bylaws",
            _l("Satzung und Ordnungen"),
            "journal-bookmark",
            "/committee/bylaws",
            permission=TEMPLATES,
        ),
        NavEntry(
            "ausschuss-seats",
            _l("Besetzung"),
            "people",
            "/committee/seats",
            permission=TEMPLATES,
        ),
        NavEntry(
            "ausschuss-offices",
            _l("Ämter"),
            "award",
            "/committee/offices",
            permission=TEMPLATES,
        ),
    ),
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
        OverviewTile(
            _l("Suche"),
            "/committee/search",
            icon="search",
            description=_l("Punkte, Beschlüsse, Aufgaben und Themen durchsuchen."),
            area="ausschuss",
            key="ausschuss-search",
        ),
        OverviewTile(
            _l("Sitzungen"),
            "/committee/meetings",
            icon="calendar-event",
            description=_l("Sitzungen planen, Tagesordnung vorbereiten und Protokoll führen."),
            area="ausschuss",
            key="ausschuss-meetings",
        ),
        OverviewTile(
            _l("Termine"),
            "/committee/appointments",
            icon="calendar-check",
            description=_l("Termine des Ausschusses und Geburtstage bis zur nächsten Sitzung."),
            area="ausschuss",
            key="ausschuss-appointments",
        ),
        OverviewTile(
            _l("Themen"),
            "/committee/topics",
            icon="bookmarks",
            description=_l("Gewünschte und vertagte Themen für kommende Sitzungen."),
            area="ausschuss",
            key="ausschuss-topics",
        ),
        OverviewTile(
            _l("Aufgaben"),
            "/committee/tasks",
            icon="list-check",
            description=_l("Offene Aufgaben aus den Sitzungen und wer sie übernommen hat."),
            area="ausschuss",
            key="ausschuss-tasks",
        ),
        OverviewTile(
            _l("Beschlüsse"),
            "/committee/decisions",
            icon="journal-check",
            description=_l("Beschlüsse des Ausschusses nachschlagen."),
            area="ausschuss",
            key="ausschuss-decisions",
        ),
        OverviewTile(
            _l("Schreiben"),
            "/committee/letters",
            icon="envelope-paper",
            description=_l("Einladungen und Briefe im Design des Vereins."),
            area="ausschuss",
            key="ausschuss-letters",
        ),
        OverviewTile(
            _l("Wahlen"),
            "/committee/elections",
            icon="person-check",
            description=_l("Anstehende Wahlen und die Chronik der Ämter."),
            area="ausschuss",
            key="ausschuss-elections",
        ),
        # The next two follow the menu entries marked ``standalone``: members holding only
        # ``ausschuss.satzung`` see them too (``overview_sections``)
        OverviewTile(
            _l("Satzung"),
            "/committee/satzung",
            icon="journal-bookmark",
            description=_l("Satzung und Ordnungen des Vereins lesen."),
            area="ausschuss",
            key="ausschuss-satzung",
        ),
        OverviewTile(
            _l("Mitgliederversammlungen"),
            "/committee/assemblies",
            icon="people",
            description=_l("Einladungen, Tagesordnung und Ergebnisse der Mitgliederversammlungen."),
            area="ausschuss",
            key="ausschuss-assemblies",
        ),
    ),
    template_dir=Path(__file__).parent / "templates",
    history_kinds=(*HISTORY_KINDS, *RECORDED_KINDS),
    recorded=RECORDED,
    account_transfer=ACCOUNT_TRANSFER,
    # Everything the committee stores as tables for the readable export (#728)
    table_export=committee_tables,
    # The setup right of the committee (#728); without the right for confidential items the
    # export leaves those out, as pages and API do (``export_restrict.py``)
    export_permission=TEMPLATES,
    export_rights=(CONFIDENTIAL,),
    export_restrict=restrict_committee,
    table_schemas=TABLE_SCHEMAS,
    # Letters take their recipients from the shared address book (#1435)
    address_book=ADDRESS_BOOK,
    # What the module adds to the information about a person's data (#1067)
    disclosure=disclosure,
    # Their data go when the card index erases the person (#1152)
    erasure=ERASURE,
    # Counts only, never people and never what is confidential (#600)
    stat_figures=STAT_FIGURES,
    stat_snapshot=stat_snapshot,
    overview_figures=overview_figures,
)
