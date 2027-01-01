# SPDX-License-Identifier: AGPL-3.0-or-later
"""Module "Buchhaltung" (#691): the books of a club.

Income and expenses with their receipts, reports for the assembly and the tax adviser, and the
audit of the books (milestone "Modul: Buchhaltung", #691 to #707). So far there are the tables
``accounting_*`` with their services (#692, ``models/accounting.py``), the pages that set the
books up (#693, ``setup_routes.py``), entries and receipts (#694, ``entry_routes.py``,
``document_routes.py``), locking, reversals and the audit log (#695, ``locking_routes.py``),
recurring entries (#1004, ``recurring_routes.py``) and the statements of the bank (#696,
``bank_routes.py``), the proposals from purchases of other modules (#697,
``proposal_routes.py``), the expenses of members (#699, ``expense_routes.py`` for the treasurer,
``own_expense_routes.py`` for everybody), donations with their receipts (#700,
``donation_routes.py``, ``donation_receipt_routes.py``, ``donor_routes.py``), the budget with
plan and actual per cost center (#701, ``budget_setup_routes.py``, ``budget_routes.py``), the
reports of a year for the assembly and by tax area (#703, ``report_routes.py``) and the audit of
the books by the auditors of the club (#704, ``audit_routes.py``).
The books belong to the account, exactly one group of it leads the module
(``single_group``), see ``access.py``; a further legal entity of the account has books and a leading
group of its own (#1390, ``books_admin.py``). Only the description lives here; the routes are
imported when the app asks for them.
"""

from collections.abc import Sequence
from pathlib import Path

from fastapi import APIRouter
from sqlalchemy.orm import Session, sessionmaker

from tutti.address_book.kinds import AddressBookUse
from tutti.background import BackgroundWorker
from tutti.config import Settings
from tutti.groups.retention import RetentionSource
from tutti.i18n import N_, _l
from tutti.models import Group
from tutti.modules import (
    AccountPage,
    ModuleRole,
    ModuleSpec,
    NavEntry,
    OverviewArea,
    OverviewTile,
)
from tutti.modules.buchhaltung import (  # noqa: F401
    center_events,  # follows groups and projects
    donor_events,  # follows the member register
    moving,  # keeps the history in the club when the leading group leaves it
)
from tutti.modules.buchhaltung.access import (
    APPROVE,
    AUDIT,
    BUDGET,
    EXPENSES,
    LOCK,
    MODULE_KEY,
    READ,
    SETUP,
    WRITE,
)
from tutti.modules.buchhaltung.books import entity_note, report_name
from tutti.modules.buchhaltung.budget_report import project_budget
from tutti.modules.buchhaltung.cost_centers import project_code, track_project
from tutti.modules.buchhaltung.disclosure import disclosure
from tutti.modules.buchhaltung.expense_drafts import delete_old_drafts
from tutti.modules.buchhaltung.expense_state import EXPENSES_SOURCE
from tutti.modules.buchhaltung.expenses import forget_bank_data
from tutti.modules.buchhaltung.expiry import account_retentions, nightly, note_retention
from tutti.modules.buchhaltung.history import (
    DOCUMENT_HISTORY_KIND,
    DONATION_HISTORY_KIND,
    ENTRY_HISTORY_KIND,
    EXPENSE_HISTORY_KIND,
)
from tutti.modules.buchhaltung.own_tile import HOME_BLOCKS, OWN_EXPENSES_PATH, personal_tiles
from tutti.modules.buchhaltung.recurring import run_due
from tutti.modules.buchhaltung.sources import TARGET
from tutti.modules.buchhaltung.start import only_group_of_books, prepare_books
from tutti.modules.buchhaltung.stats import STAT_FIGURES, overview_figures, stat_snapshot
from tutti.modules.buchhaltung.table_export import TABLE_SCHEMAS, accounting_tables
from tutti.modules.buchhaltung.transfer import ACCOUNT_TRANSFER
from tutti.permissions import Permission
from tutti.project_links.kinds import ProjectCosts

# Pages of the administration that set the books up, below ``/g/{slug}``
SETUP_PATH = "/accounting/setup"
# What members paid for the club: the page of who decides and the one of every member (#699)
EXPENSES_PATH = "/accounting/expenses"
# Donations, their receipts and the donors are tabs of one menu entry (#700)
DONATIONS_PATH = "/accounting/donations"
DONATION_TABS = ("/accounting/donation-receipts", "/accounting/donors")
# Plan and actual, also for who sees the budget but not the books (#701)
BUDGET_PATH = "/accounting/reports/budget"
# Reports of a year, tabs of one menu entry (#703)
ANNUAL_PATH = "/accounting/reports/annual"
SPHERES_PATH = "/accounting/reports/spheres"


def _load_routers() -> list[APIRouter]:
    """Imports and returns the page routers of the module.

    :return: routers below ``/g/{slug}/accounting``
    """
    from tutti.modules.buchhaltung.audit_routes import router as audits_router
    from tutti.modules.buchhaltung.bank_routes import router as bank_router
    from tutti.modules.buchhaltung.books_import.routes import router as import_router
    from tutti.modules.buchhaltung.budget_setup_routes import router as budget_setup_router
    from tutti.modules.buchhaltung.document_routes import router as documents_router
    from tutti.modules.buchhaltung.donation_receipt_routes import router as receipts_router
    from tutti.modules.buchhaltung.donation_routes import router as donations_router
    from tutti.modules.buchhaltung.donation_setup_routes import router as donation_setup_router
    from tutti.modules.buchhaltung.donor_routes import router as donors_router
    from tutti.modules.buchhaltung.entry_routes import router as entries_router
    from tutti.modules.buchhaltung.locking_routes import router as locking_router
    from tutti.modules.buchhaltung.proposal_routes import router as proposals_router
    from tutti.modules.buchhaltung.recurring_routes import router as recurring_router
    from tutti.modules.buchhaltung.report_routes import router as reports_router
    from tutti.modules.buchhaltung.routes import router
    from tutti.modules.buchhaltung.setup_routes import router as setup_router

    return [
        router,
        setup_router,
        import_router,
        budget_setup_router,
        recurring_router,
        entries_router,
        proposals_router,
        documents_router,
        bank_router,
        donations_router,
        receipts_router,
        donors_router,
        donation_setup_router,
        reports_router,
        locking_router,
        audits_router,
    ]


def _load_public_routers() -> list[APIRouter]:
    """Imports and returns the routes about all books of an account, outside of a group path.

    :return: routers below ``/accounts/{account_id}/books`` for pages and API, for owners of the
        account and app admins (#1390)
    """
    from tutti.modules.buchhaltung.books_admin_api import router as api_router
    from tutti.modules.buchhaltung.books_admin_routes import router

    return [router, api_router]


def _page_note(db: Session, group: Group, path: str) -> str | None:
    """Names the legal entity above the pages of the bookkeeping when there are several (#1390).

    :param db: Database session.
    :param group: Group of the page.
    :param path: Path below ``/g/{slug}``.
    :return: The name, ``None`` on other pages and while the account has one set of books only.
    """
    if path != "/accounting" and not path.startswith("/accounting/"):
        return None
    return entity_note(db, group)


def _load_api_routers() -> list[APIRouter]:
    """Imports and returns the JSON routers of the module.

    :return: routers below ``/api/v1/g/{slug}/accounting``
    """
    from tutti.modules.buchhaltung.api import router
    from tutti.modules.buchhaltung.audits_api import router as audits_router
    from tutti.modules.buchhaltung.bank_api import router as bank_router
    from tutti.modules.buchhaltung.books_import.api import router as import_router
    from tutti.modules.buchhaltung.budget_setup_api import router as budget_setup_router
    from tutti.modules.buchhaltung.documents_api import router as documents_router
    from tutti.modules.buchhaltung.donation_receipts_api import router as receipts_router
    from tutti.modules.buchhaltung.donation_setup_api import router as donation_setup_router
    from tutti.modules.buchhaltung.donations_api import router as donations_router
    from tutti.modules.buchhaltung.donors_api import router as donors_router
    from tutti.modules.buchhaltung.entries_api import router as entries_router
    from tutti.modules.buchhaltung.locking_api import router as locking_router
    from tutti.modules.buchhaltung.overview_api import router as overview_router
    from tutti.modules.buchhaltung.proposals_api import router as proposals_router
    from tutti.modules.buchhaltung.recurring_api import router as recurring_router
    from tutti.modules.buchhaltung.report_api import router as reports_router
    from tutti.modules.buchhaltung.setup_api import router as setup_router
    from tutti.modules.buchhaltung.sync_api import router as sync_router

    return [
        router,
        overview_router,
        setup_router,
        import_router,
        budget_setup_router,
        recurring_router,
        entries_router,
        proposals_router,
        documents_router,
        bank_router,
        donations_router,
        receipts_router,
        donors_router,
        donation_setup_router,
        reports_router,
        locking_router,
        audits_router,
        sync_router,
    ]


def _load_personal_routers() -> list[APIRouter]:
    """Imports and returns the pages open without the read permission: expenses and budget.

    :return: routers below ``/g/{slug}/accounting``; every route names its own right
    """
    from tutti.modules.buchhaltung.budget_routes import router as budget_router
    from tutti.modules.buchhaltung.expense_routes import router
    from tutti.modules.buchhaltung.own_draft_routes import router as drafts_router
    from tutti.modules.buchhaltung.own_expense_routes import router as own_router

    # The drafts come first, their path would be taken for the id of a claim
    return [drafts_router, own_router, router, budget_router]


def _load_personal_api_routers() -> list[APIRouter]:
    """Imports and returns the JSON routes open without the read permission: expenses and budget.

    :return: routers below ``/api/v1/g/{slug}/accounting``; every route names its own right
    """
    from tutti.modules.buchhaltung.budget_api import router as budget_router
    from tutti.modules.buchhaltung.expenses_api import router
    from tutti.modules.buchhaltung.own_drafts_api import router as drafts_router
    from tutti.modules.buchhaltung.own_expenses_api import router as own_router
    from tutti.modules.buchhaltung.sync_api import own_router as own_sync_router

    # Sync and drafts come first, their paths would be taken for the id of a claim
    return [own_sync_router, drafts_router, own_router, router, budget_router]


def _workers(factory: sessionmaker[Session], settings: Settings) -> Sequence[BackgroundWorker]:
    """Names the thread that sends the mails about expense claims and donation receipts (#699).

    :param factory: Session factory of the process.
    :param settings: Settings of the process.
    :return: The workers, not started yet.
    """
    from tutti.modules.buchhaltung.expense_mail import ExpenseMailWorker

    return [ExpenseMailWorker(factory, settings)]


def _housekeeping(db: Session, settings: Settings) -> None:
    """Runs what the books need every night: drafts that are due, then the check of the books.

    :param db: Database session, committed after every club.
    :param settings: Settings of the app.
    """
    run_due(db)
    nightly(db, settings)
    # Bank data of claims that were settled months ago (#699)
    forget_bank_data(db)
    # Claims somebody began a year ago and never handed in (#707)
    db.commit()
    delete_old_drafts(db, settings)


MODULE = ModuleSpec(
    key=MODULE_KEY,
    label=_l("Buchhaltung"),
    description=_l(
        "Einnahmen und Ausgaben des Vereins mit Belegen, Auswertungen und Kassenprüfung. "
        "Die Buchhaltung gehört dem ganzen Verein und läuft in genau einer Gruppe, "
        "deren Rollen entscheiden, wer sie sieht."
    ),
    load_routers=_load_routers,
    load_api_routers=_load_api_routers,
    load_public_routers=_load_public_routers,
    page_note=_page_note,
    template_globals={"report_name": report_name},
    account_pages=(
        AccountPage(
            _l("Getrennte Buchhaltung"),
            _l(
                "Eigene Bücher und eine eigene führende Gruppe für jeden Rechtsträger, "
                "z. B. für den Förderverein."
            ),
            "building",
            "/books",
        ),
    ),
    load_personal_routers=_load_personal_routers,
    load_personal_api_routers=_load_personal_api_routers,
    workers=_workers,
    single_group=True,
    roles=(
        # Whoever keeps the books does not audit them, so the audit right is the only one missing
        ModuleRole("kassier", N_("Kassier"), without=frozenset({AUDIT})),
        ModuleRole("kassenpruefer", N_("Kassenprüfer"), only=frozenset({READ, AUDIT})),
        # Who runs projects sees what they cost so far (#701), without seeing the books
        ModuleRole("organisation", N_("Organisation"), only=frozenset({BUDGET})),
    ),
    permissions=(
        Permission(
            READ, _l("Buchungen, Belege und Auswertungen des Vereins ansehen"), for_committee=False
        ),
        Permission(WRITE, _l("Buchungen und Belege anlegen und ändern"), for_committee=False),
        Permission(
            LOCK,
            _l("Buchungen festschreiben und Geschäftsjahre abschließen"),
            for_committee=False,
            assistant_blocked=True,
        ),
        Permission(
            SETUP, _l("Kontenrahmen, Geldkonten und Geschäftsjahre einrichten"), for_committee=False
        ),
        Permission(
            AUDIT, _l("Kasse prüfen: Belege abhaken und Prüfbericht erstellen"), for_committee=False
        ),
        Permission(
            BUDGET,
            _l("Plan und Ist je Kostenstelle als Summen sehen, ohne einzelne Buchungen"),
            for_committee=False,
        ),
        # A second pair of eyes for large expenses, a person's job and not an assistant's
        Permission(
            APPROVE,
            _l("Auslagen als zweite Person freigeben"),
            for_committee=False,
            assistant_blocked=True,
        ),
        # Every member may have paid something for the club, whatever roles they hold
        Permission(
            EXPENSES,
            _l("Eigene Auslagen einreichen und ihren Stand sehen"),
            for_members=True,
            personal=True,
            for_every_role=True,
        ),
    ),
    read_permission=READ,
    nav=(
        # The ledger of a money account opens from the start page
        NavEntry(
            MODULE_KEY,
            _l("Übersicht"),
            "grid",
            "/accounting",
            exact=True,
            also_active=("/accounting/money-accounts",),
        ),
        NavEntry("accounting-search", _l("Suche"), "search", "/accounting/search"),
        NavEntry("accounting-entries", _l("Buchungen"), "journal-text", "/accounting/entries"),
        NavEntry("accounting-proposals", _l("Vorschläge"), "inbox", "/accounting/proposals"),
        # Also for who only gives the second approval
        NavEntry(
            "accounting-expenses",
            _l("Auslagen"),
            "wallet2",
            EXPENSES_PATH,
            permission=READ,
            any_of=(WRITE, APPROVE),
            standalone=True,
        ),
        NavEntry(
            "accounting-donations",
            _l("Spenden"),
            "gift",
            DONATIONS_PATH,
            also_active=DONATION_TABS,
        ),
        NavEntry("accounting-documents", _l("Belege"), "receipt", "/accounting/documents"),
        NavEntry("accounting-bank", _l("Bankabgleich"), "arrow-left-right", "/accounting/bank"),
        NavEntry(
            "accounting-reports",
            _l("Auswertungen"),
            "file-earmark-bar-graph",
            ANNUAL_PATH,
            also_active=(SPHERES_PATH,),
        ),
        # Also for who runs projects and sees no entries
        NavEntry(
            "accounting-budget",
            _l("Budget"),
            "bar-chart-line",
            BUDGET_PATH,
            permission=READ,
            any_of=(BUDGET,),
            standalone=True,
        ),
        NavEntry("accounting-locking", _l("Festschreiben"), "lock", "/accounting/locking"),
        NavEntry("accounting-audit", _l("Kassenprüfung"), "clipboard-check", "/accounting/audit"),
        NavEntry(
            "accounting-my-expenses",
            _l("Meine Auslagen"),
            "wallet2",
            OWN_EXPENSES_PATH,
            permission=EXPENSES,
            mine=True,
            description=_l("Was du für den Verein bezahlt hast, mit Beleg einreichen."),
        ),
    ),
    nav_icon="calculator",
    # Shown to every reader, so the auditors see how the books are set up; the forms need SETUP
    admin_nav=(
        NavEntry(
            "accounting-setup",
            _l("Allgemein"),
            "sliders",
            f"{SETUP_PATH}",
            permission=READ,
            exact=True,
        ),
        NavEntry(
            "accounting-ledger-accounts",
            _l("Kontenplan"),
            "list-columns-reverse",
            f"{SETUP_PATH}/ledger-accounts",
            permission=READ,
            also_active=(f"{SETUP_PATH}/ledger-groups",),
        ),
        NavEntry(
            "accounting-money-accounts",
            _l("Geldkonten"),
            "bank",
            f"{SETUP_PATH}/money-accounts",
            permission=READ,
        ),
        NavEntry(
            "accounting-cost-centers",
            _l("Kostenstellen"),
            "diagram-3",
            f"{SETUP_PATH}/cost-centers",
            permission=READ,
        ),
        NavEntry(
            "accounting-fiscal-years",
            _l("Geschäftsjahre"),
            "calendar-range",
            f"{SETUP_PATH}/fiscal-years",
            permission=READ,
        ),
        NavEntry(
            "accounting-budget-setup",
            _l("Budget planen"),
            "bullseye",
            f"{SETUP_PATH}/budget",
            permission=READ,
        ),
        NavEntry(
            "accounting-recurring-entries",
            _l("Wiederkehrend"),
            "arrow-repeat",
            f"{SETUP_PATH}/recurring-entries",
            permission=READ,
        ),
        NavEntry(
            "accounting-bank-rules",
            _l("Bankregeln"),
            "magic",
            f"{SETUP_PATH}/bank-rules",
            permission=READ,
        ),
        NavEntry(
            "accounting-donation-setup",
            _l("Spendenbescheinigung"),
            "file-earmark-check",
            f"{SETUP_PATH}/donations",
            permission=READ,
        ),
        # Only for who may use it, that takes both rights (``RequireBooksImport``)
        NavEntry(
            "accounting-import",
            _l("Import"),
            "box-arrow-in-down",
            f"{SETUP_PATH}/import",
            permission=SETUP,
            all_of=(WRITE,),
        ),
    ),
    overview_areas=(OverviewArea(MODULE_KEY, _l("Buchhaltung"), "calculator"),),
    tiles=(
        OverviewTile(
            _l("Buchhaltung"),
            "/accounting",
            icon="calculator",
            description=_l("Einnahmen, Ausgaben und Belege des Vereins."),
            area=MODULE_KEY,
            key=MODULE_KEY,
        ),
        # Every menu entry has a tile (#856)
        OverviewTile(
            _l("Suche"),
            "/accounting/search",
            icon="search",
            description=_l("Buchungen, Belege und Spenden aller Jahre auf einmal durchsuchen."),
            area=MODULE_KEY,
            key="buchhaltung-search",
        ),
        OverviewTile(
            _l("Buchungen"),
            "/accounting/entries",
            icon="journal-text",
            description=_l("Alle Buchungen mit Suche, Filtern und Summen."),
            area=MODULE_KEY,
            key="buchhaltung-entries",
        ),
        OverviewTile(
            _l("Vorschläge"),
            "/accounting/proposals",
            icon="inbox",
            description=_l("Käufe, Reparaturen und Kassenabrechnungen anderer Module buchen."),
            area=MODULE_KEY,
            key="buchhaltung-proposals",
        ),
        OverviewTile(
            _l("Auslagen"),
            EXPENSES_PATH,
            icon="wallet2",
            description=_l("Was Mitglieder für den Verein bezahlt haben, freigeben und erstatten."),
            area=MODULE_KEY,
            key="buchhaltung-expenses",
        ),
        OverviewTile(
            _l("Spenden"),
            DONATIONS_PATH,
            icon="gift",
            description=_l("Spenden erfassen und Zuwendungsbestätigungen ausstellen."),
            area=MODULE_KEY,
            key="buchhaltung-donations",
        ),
        OverviewTile(
            _l("Belege"),
            "/accounting/documents",
            icon="receipt",
            description=_l("Rechnungen und Kassenbons hochladen und zuordnen."),
            area=MODULE_KEY,
            key="buchhaltung-documents",
        ),
        OverviewTile(
            _l("Bankabgleich"),
            "/accounting/bank",
            icon="arrow-left-right",
            description=_l("Kontoauszüge einlesen und Umsätze den Buchungen zuordnen."),
            area=MODULE_KEY,
            key="buchhaltung-bank",
        ),
        OverviewTile(
            _l("Auswertungen"),
            ANNUAL_PATH,
            icon="file-earmark-bar-graph",
            description=_l("Kassenbericht für die Versammlung und die Bereiche fürs Finanzamt."),
            area=MODULE_KEY,
            key="buchhaltung-reports",
        ),
        OverviewTile(
            _l("Budget"),
            BUDGET_PATH,
            icon="bar-chart-line",
            description=_l("Plan und Ist je Kostenstelle vergleichen."),
            area=MODULE_KEY,
            key="buchhaltung-budget",
        ),
        OverviewTile(
            _l("Festschreiben"),
            "/accounting/locking",
            icon="lock",
            description=_l("Fertige Monate sperren, Jahre abschließen, Protokoll ansehen."),
            area=MODULE_KEY,
            key="buchhaltung-locking",
        ),
        OverviewTile(
            _l("Kassenprüfung"),
            "/accounting/audit",
            icon="clipboard-check",
            description=_l("Stichproben ziehen, Rückfragen klären, Prüfbericht erstellen."),
            area=MODULE_KEY,
            key="buchhaltung-audit",
        ),
    ),
    template_dir=Path(__file__).parent / "templates",
    on_enable=prepare_books,
    only_group_with_data=only_group_of_books,
    housekeeping=_housekeeping,
    # Who books also writes invoices (#1435); an auditor has no need for other people's addresses
    address_book=AddressBookUse(read=WRITE, write=WRITE),
    # What the module adds to the information about a person's data (#1067)
    disclosure=disclosure,
    retention=RetentionSource(find=account_retentions, note=note_retention),
    # Projects of the organisation can be a cost center, whichever group of the club they are in,
    # and show their budget to who may see it in the leading group (#701)
    project_costs=ProjectCosts(
        code=project_code,
        switch=track_project,
        budget=project_budget,
        budget_permissions=(READ, BUDGET),
        plan_permission=SETUP,
        plan_path=f"{SETUP_PATH}/budget",
    ),
    stat_figures=STAT_FIGURES,
    stat_snapshot=stat_snapshot,
    overview_figures=overview_figures,
    # Where the member's own claims stand, never a figure of the club (#705)
    personal_tiles=personal_tiles,
    home_blocks=HOME_BLOCKS,
    # Purchases and repairs of other modules become proposals for entries (#697)
    accounting_target=TARGET,
    # What members paid themselves becomes a proposal like a purchase (#699)
    accounting_sources=(EXPENSES_SOURCE,),
    account_transfer=ACCOUNT_TRANSFER,
    table_export=accounting_tables,
    table_schemas=TABLE_SCHEMAS,
    export_permission=SETUP,
    # The log that proves the books were not changed after locking (#695)
    separate_logs=(
        NavEntry(
            "accounting-log", _l("Protokoll der Buchhaltung"), "lock", "/accounting/locking/log"
        ),
    ),
    history_kinds=(
        ENTRY_HISTORY_KIND,
        DOCUMENT_HISTORY_KIND,
        EXPENSE_HISTORY_KIND,
        DONATION_HISTORY_KIND,
    ),
)
