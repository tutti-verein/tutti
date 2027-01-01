# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fills a throwaway database with load-test data: python -m tutti.loadtest.seed --out <dir>

Each group gets its own account (the editor owns it), every module switched on, the test users
of ``identities`` as members (member 0 is the Notenwart, member 1 the Inventarwart), invented
pieces with score sets, one small synthetic PDF per part and a few setlists. Members play one
instrument each, so "Meine Mappe" and the own parts filter real files. The inventory holds items
of every area, some of them issued to members, so lists, sizes and the offline sync of the
inventory carry load as well. Part of the score sets and items have purchase data within the
last year, issued items a due day and some items a paid repair, so the charts of the start pages
and the statistics (#373) count real rows. Half of the groups keep loan terms (#419) for scores,
instruments and clothing, so the slips and the page of the terms carry text, and some groups print
lines to sign on their slips (#420), part of them with the guardian line. The Inventarwart has a
few items of their own issued, and part of all issues to members are confirmed in the app (#421),
so "Meine Ausrüstung" shows both states and Locust has something to confirm. Members reported
damage or loss of part of the issued items (#425), open, so the page "Wartung" lists reports and
"Meine Ausrüstung" shows their status; Locust adds more through the API. A few handovers of two
items each are back already, one item of each with a state at return, so Locust can print the
receipt of a return (#423). Every project holds feedback of its members in every category and
status (#620), part of it linked and merged, so the feedback page lists a busy event.

Score files are inserted with one Core statement per group instead of one ORM object per file:
for 300 groups with 100 score sets of 8 parts that saves 240,000 flushes. That bypasses the mapper
events, which the rest of the app must never do: no storage booking, no history event "file
added" and no new ``change_seq``. Here it is harmless: ``reconcile_all`` at the end corrects the
storage counters as it does every night, the score sets are new and carry their own history
event and change number, and every client starts with a full sync anyway.

The seed refuses to run when the database holds groups that are not load-test groups, so it
never touches a real installation. Groups that already exist are skipped, an interrupted run can
be started again. At the end it writes ``data.json`` with what Locust needs (slugs, users, ids),
``forscore.4ss``, an invented forScore setlist export the Notenwart uploads (#390), and
``forscore.4sb``, a backup with the titles of seeded pieces the Notenwart compares with the stock
(#391); Locust's image cannot build the archives itself.
"""

import argparse
import hashlib
import json
import logging
import random
import uuid
from dataclasses import dataclass
from datetime import date, time, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import insert, select, update
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.calendar_feed.service import hash_token
from tutti.clock import now as clock_now
from tutti.clock import today
from tutti.config import Settings, get_settings
from tutti.db import SETTINGS, make_engine, settings_of
from tutti.filestore import FileStore, file_store
from tutti.forscore import encode_key
from tutti.groups.accounts import create_account
from tutti.groups.roles import (
    COMMITTEE_KEY,
    create_standard_roles,
    set_standard_role,
    standard_role,
)
from tutti.home_blocks.layout import normalize_home_prefs
from tutti.loadtest.accounting import seed_accounting, seed_friends
from tutti.loadtest.identities import (
    FRIENDS_PREFIX,
    Identity,
    group_slug,
    identities,
    identity,
)
from tutti.loans.service import record_confirmation, record_loan
from tutti.loans.slip_settings import store_slip_settings
from tutti.loans.terms import clean_text, store_terms, terms_by_object
from tutti.models import (
    Account,
    AccountingBooks,
    Address,
    CalendarFeed,
    CashCountKind,
    ChangeGroup,
    CommitteeAppointment,
    CommitteeAttendance,
    CommitteeBirthday,
    CommitteeBylaw,
    CommitteeBylawParagraph,
    CommitteeBylawSection,
    CommitteeBylawVersion,
    CommitteeDecision,
    CommitteeDecisionLink,
    CommitteeDocument,
    CommitteeElection,
    CommitteeElectionCandidate,
    CommitteeItem,
    CommitteeItemLink,
    CommitteeLetter,
    CommitteeLetterRecipient,
    CommitteeLetterTemplate,
    CommitteeMeeting,
    CommitteeOffice,
    CommitteeRubric,
    CommitteeRubricResponsible,
    CommitteeSeat,
    CommitteeSection,
    CommitteeSettings,
    CommitteeSignature,
    CommitteeTask,
    CommitteeTaskAssignee,
    CommitteeTemplate,
    CommitteeTemplateSection,
    CommitteeTopic,
    CommitteeTopicResponsible,
    ConsentKind,
    ContactKind,
    ContactScope,
    DrinkContainer,
    FeeChargeStatus,
    FeeRhythm,
    FieldKind,
    FieldVisibility,
    Group,
    HonourBasis,
    HonourIssuer,
    HonourState,
    Instrument,
    InventoryItem,
    ItemCondition,
    ListColumnKind,
    ListGrouping,
    Loan,
    MaintenanceKind,
    MaintenanceStatus,
    MemberInstrument,
    Membership,
    MembershipSource,
    ObjectEvent,
    OnboardingState,
    PartRequest,
    PartRequestReason,
    PartRequestStatus,
    PaymentMethod,
    Piece,
    PlanningAttachment,
    PlanningBringCategory,
    PlanningBringPledge,
    PlanningBringSlipTemplate,
    PlanningCashCount,
    PlanningCashLine,
    PlanningCashRegister,
    PlanningChecklist,
    PlanningChecklistItem,
    PlanningContact,
    PlanningContactLink,
    PlanningDependency,
    PlanningDrinkArticle,
    PlanningDrinkDelivery,
    PlanningDrinkDeliveryItem,
    PlanningFeedback,
    PlanningInfoSheet,
    PlanningMilestone,
    PlanningNote,
    PlanningPackage,
    PlanningPerson,
    PlanningProject,
    PlanningReference,
    PlanningRequest,
    PlanningReservation,
    PlanningShift,
    PlanningShiftArea,
    PlanningShiftAssignment,
    PlanningShiftDay,
    PlanningShiftRole,
    PlanningTask,
    PlanningTemplate,
    RecipientKind,
    RegisterAccessLink,
    RegisterAreaPeriod,
    RegisterBankAccount,
    RegisterChangeNotice,
    RegisterConsent,
    RegisterContact,
    RegisterFeeKind,
    RegisterField,
    RegisterFieldValue,
    RegisterFunctionPeriod,
    RegisterHonour,
    RegisterHonourCondition,
    RegisterHonourOffice,
    RegisterInstrument,
    RegisterMandate,
    RegisterOwnList,
    RegisterOwnListColumn,
    RegisterPerson,
    RegisterPersonFee,
    RegisterPersonHonour,
    RegisterPersonQualification,
    RegisterRelation,
    RegisterStatusPeriod,
    RegisterTeacher,
    RegisterValue,
    ReportKind,
    Role,
    ScoreFile,
    ScoreFileRole,
    ScoreSet,
    ScoreSetStatus,
    Setlist,
    SetlistEntry,
    SetlistEntryKind,
    SetlistKind,
    SetlistSortMode,
    SetlistTemplate,
    SetlistTemplateEntry,
    Sharing,
    SignatureKind,
    SignatureRole,
    User,
    ValueKind,
)
from tutti.models.base import utc_now
from tutti.models.history import EventOrigin
from tutti.modules import MODULES
from tutti.modules.ausschuss.offices import DEFAULT_OFFICES
from tutti.modules.ausschuss.seats import add_years
from tutti.modules.ausschuss.signature_checksum import seal
from tutti.modules.ausschuss.snapshot import closing_snapshot, snapshot_checksum
from tutti.modules.inventar.checks import set_checks
from tutti.modules.inventar.history import ITEM_KIND
from tutti.modules.inventar.loans import LOAN_KIND
from tutti.modules.inventar.maintenance import MaintenanceValues, Report, create_record
from tutti.modules.inventar.service import (
    ITEM_LOAN_KIND,
    ItemValues,
    categories,
    create_item,
    ensure_default_categories,
    item_type,
)
from tutti.modules.inventar.types import CUT_OPTIONS
from tutti.modules.leading import claim_free
from tutti.modules.mitglieder import fee_charges, fee_preview, fee_runs
from tutti.modules.mitglieder.access import FEES, READ
from tutti.modules.mitglieder.honours import DEFAULT_HONOURS, OFFICE_BASES
from tutti.modules.mitglieder.membership_sync import sync_person
from tutti.modules.mitglieder.photos import photo_key_for
from tutti.modules.mitglieder.register import ensure_default_values
from tutti.modules.noten.catalog.service import SCORE_SET_KIND
from tutti.modules.noten.setlists.history import ORIGIN_COPY, note_origin
from tutti.modules.noten.setlists.ordering import piece_key
from tutti.modules.noten.setlists.types import create_type, setlist_types
from tutti.modules.organisation.blueprint import read_project
from tutti.modules.organisation.plan_templates import people_of, save_as_template
from tutti.modules.organisation.service import TASK_KIND
from tutti.musical_keys import KEY_CHOICES, MusicalKey
from tutti.overview_prefs import normalize_prefs
from tutti.purchase import PurchaseValues
from tutti.quotas.reconcile import reconcile_all
from tutti.seed.loans import CLOTHING_TERMS, INSTRUMENT_TERMS
from tutti.seed.samples import forscore_backup, forscore_export, part_pdf, portrait_jpeg
from tutti.storage import (
    committee_file_key,
    committee_letter_file_key,
    planning_file_key,
    score_file_key,
)

logger = logging.getLogger(__name__)

# forScore export for the Editor of Locust, written next to data.json (#390)
FORSCORE_FILE = "forscore.4ss"
FORSCORE_PARTS = [("Trompete", "Trompete in B 1"), ("Posaune", "Posaune 1"), ("Tuba", "Tuba")]
# forScore backup for the comparison with the stock (#391): pieces of the seed, two parts each,
# and pieces of the backup that are in no stock
FORSCORE_BACKUP_FILE = "forscore.4sb"
FORSCORE_BACKUP_PIECES = 200
FORSCORE_BACKUP_UNKNOWN = 20
FORSCORE_BACKUP_LIBRARY = "Lasttest"

# Prefix of every load-test group; anything else in the database stops the seed
SLUG_PREFIX = "lastgruppe-"
# The books of the friends' association hold this part of the entries of the club (#1390)
FRIENDS_SHARE = 4

# Word lists for invented titles and names, so the search has something to tell apart
TITLE_FORMS = ["Marsch", "Polka", "Walzer", "Choral", "Ouvertüre", "Rhapsodie", "Serenade", "Suite"]
TITLE_WORDS = [
    "der Probenmuffel",
    "vom Notenständer",
    "am Dirigentenpult",
    "für Blech und Holz",
    "zur Hauptprobe",
    "im Bürgerhaus",
    "unter der Linde",
    "am Marktplatz",
    "der Taktstöcke",
    "nach Feierabend",
]
COMPOSERS = ["Anna Beispiel", "Bert Muster", "Clara Probe", "Dora Klang", "Emil Takt", "Fritz Ton"]
GENRES = ["Marsch", "Polka", "Walzer", "Konzert", "Choral", "Unterhaltung"]

# Inventory: area, share of the items, invented names, extra fields, whether one item counts
# several things; the shares follow a typical club (many instruments and clothing parts)
INVENTORY_AREAS = [
    ("instrument", 40, ["Trompete", "Tenorhorn", "Tuba", "Klarinette", "Posaune", "Querflöte"], {}),
    # Clothing holds more than the uniform since #494: polo shirts and helmets as well
    ("clothing", 35, ["Uniformjacke", "Uniformhose", "Weste", "Hut", "Poloshirt", "Helm"], {}),
    ("office", 5, ["Drucker", "Laminiergerät", "Ordner"], {"kind": "Bürogerät"}),
    ("technology", 10, ["Aktivlautsprecher", "Mischpult", "Mikrofon", "Notenpultleuchte"], {}),
    ("event", 5, ["Festzeltgarnitur", "Pavillon", "Kabeltrommel"], {}),
    ("other", 5, ["Notenständer", "Instrumentenkoffer", "Reinigungsset"], {}),
]
# Kinds of inspection of the technology categories (#488); the other areas are not inspected
CHECK_KINDS = ["Elektroprüfung (DGUV V3)", "Sichtprüfung"]
# Units of the stocks in turn (#527); those other than "Stück" land in the lists of the categories
UNITS_IN_TURN = ["Stück", "Meter", "Stück", "Rolle"]
# Days since the last inspection of technology items, by item: some overdue, some due, some fine
CHECKED_DAYS_AGO = [30, 200, 340, 380, 500, 720, 800]
TUNINGS = ["B", "Es", "F", "C"]
SIZES = ["44", "46", "48", "50", "52", "54", "56"]
# Cuts of the clothing parts, the default list of every clothing category (#493)
CUTS = list(CUT_OPTIONS)
MAKERS = ["Blechwerk Beispiel", "Holzklang Muster", "Trachten Beispiel", "Tonwerk Muster", None]
# Models and shops the items choose from; the lists of the group grow with them (#490)
MODELS = ["M-100", "M-200", "M-300"]
SHOPS = ["Musikhaus Muster", "Instrumentenbau Beispiel", "Fachhandel Lasttest"]
CONDITIONS = [ItemCondition.NEW, ItemCondition.VERY_GOOD, ItemCondition.GOOD, ItemCondition.USED]
# Share of the single instruments and clothing parts that are issued to a member
ISSUED_SHARE = 0.25
# Share of score sets and items with purchase data, spread over the last year (charts, #373)
PURCHASE_SHARE = 0.4
# Every n-th score set has a recording (#530), every m-th a publisher page; by position, so the
# random numbers of the other data stay the same
RECORDING_EVERY = 2
PUBLISHER_PAGE_EVERY = 3
# Every n-th setlist has an own recording of the event (#778), by position as above
SETLIST_RECORDING_EVERY = 2
# Share of the single items with a paid repair in the last year
REPAIR_SHARE = 0.05
# Days an issue lasts until its due day
ISSUE_DAYS = 120
# Share of the groups with loan terms (#419), and their texts by scope
TERMS_SHARE = 0.5
LOAN_TERMS = {
    "noten": "# Leihe\nNotensätze bitte vollständig und ohne Eintragungen mit Kuli zurückgeben.",
    "inventar.instrument": INSTRUMENT_TERMS,
    "inventar.clothing": CLOTHING_TERMS,
}
# Share of the groups whose slips have lines to sign (#420), and of those the share with the
# guardian line
SIGNATURES_SHARE = 0.4
GUARDIAN_SHARE = 0.5
# Items issued to the Inventarwart (member 1), so the Locust user has own equipment (#421)
KEEPER_ITEMS = 3
# Share of the issues to members that are confirmed in the app; the rest waits for Locust (#421)
CONFIRMED_SHARE = 0.6
# Every how many issues to members one has an open report of damage or loss by the member (#425),
# the first one always, and the share of losses; without photos, a photo would only load the file
# store
REPORT_EVERY = 10
LOSS_SHARE = 0.2
# Every how many members one still has the onboarding open (#534, after "Später"), so the pages of
# the group check its steps; they keep their instrument, so no note shows and "Meine Mappe" works
ONBOARDING_EVERY = 10
# Layouts of the tiles of members who arranged them in an app (#672): two tiles of the first
# area swapped and one tile hidden, so the overview of the seed carries a stored layout and not
# only the default (the order of the areas is fixed since #735)
CUSTOM_LAYOUT_TILES = {"music": ["setlists", "scores"]}
CUSTOM_LAYOUT_HIDDEN = ["incomplete-scores"]
# The same members also arranged the blocks of "Für mich" (#1365)
CUSTOM_HOME_ORDER = ["shifts", "tasks"]
CUSTOM_HOME_HIDDEN = ["folder"]
REPORT_TEXTS = [
    "Delle im Schallbecher nach dem Umzug",
    "Ventil geht schwer",
    "Naht an der Schulter aufgegangen",
    "Knopf abgerissen",
    "Nach dem Auftritt im Bus liegen geblieben",
]
# Items per returned handover (#423) and the days it lasted
RETURNED_ITEMS = 2
RETURNED_DAYS = 30
# Recipients without an account and their items, so the overview "Nach Person" holds people who
# are only known by name and contact; their page goes through the anchor loan (#433)
OUTSIDE_RECIPIENTS = [
    ("Jugendkapelle Musterdorf", "Anna Beispiel, jugend@musterdorf.example"),
    ("Trachtenverein Beispielstadt", None),
]
OUTSIDE_ITEMS = 2


@dataclass(frozen=True)
class SeedSize:
    """How much data the seed creates.

    :ivar groups: Number of groups, each with its own account.
    :ivar members: Members per group, the first one is the Notenwart.
    :ivar score_sets: Score sets per group, each with its own piece.
    :ivar parts: Parts (PDF files) per score set, one per instrument.
    :ivar setlists: Setlists per group.
    :ivar entries: Pieces per setlist.
    :ivar items: Inventory items per group.
    :ivar setlist_templates: Setlist templates per group (#854), saved from the first setlists,
        and one folder template when the group has a folder; the group also gets one setlist
        copied from its first, so the history shows an origin; 0 for none.
    :ivar repertoire: Pieces of the repertoire folder of each group (#408), 0 for none.
    :ivar part_requests: Printed parts members asked for per group (#1467), round the members, score
        sets, reasons and states; 0 for none.
    :ivar returns: Returned handovers of two single items per group (#423), 0 for none; fewer
        when the group has not that many single items that are not issued.
    :ivar reserved: Clothing parts per group, on top of ``items``, that only Locust issues, several
        at once, and takes back again (#435); 0 for none.
    :ivar stocks: Stocks of ``STOCK_UNITS`` ties per group, on top of ``items``, partly out to
        members, of which Locust issues and takes back single units (#483); 0 for none.
    :ivar projects: Planning projects per group (#442), 0 for none.
    :ivar tasks: Tasks per project, spread over three work packages, with a milestone per
        package that waits for the first task of its package (#445).
    :ivar checklist_items: Items of each of the two checklists per project (#447), a packing list
        and the run of the event day on a quarter-hour grid; every third item is ticked off.
    :ivar notes: Notes per project (#449), every other one at a work package; the closed project
        gets a review on top.
    :ivar contacts: Contacts per group (#449); each project links ``CONTACTS_PER_PROJECT`` of
        them with a role.
    :ivar documents: PDF documents per project (#449), stored like the parts.
    :ivar templates: Templates per group (#448), saved from the projects with functions for the
        members; the first project names the first one as origin.
    :ivar helpers: People of the card index per group (#542), round the circles Aktiv, Passiv,
        Extern; every project asks ``HELPER_SHARE`` of them in every state, 0 for none.
    :ivar shifts: Shifts per project in the shift plan (#541), spread over ``SHIFT_DAYS`` days
        and ``SHIFT_AREAS`` areas, filled from the card index (every fourth place "vorläufig",
        some placeholders, some open); 0 for none. Needs ``helpers``.
    :ivar full_day: Helpers on the full festival day the first project of each group gets on top
        (#606): ``FULL_DAY_AREAS`` areas and ``FULL_DAY_BLOCKS`` shift blocks on an extra event day,
        the size the PDF of the shift plan must still put on one A3 sheet; 0 for none. Needs
        ``shifts``.
    :ivar pledges: Pledges per event day of each shift plan in the list to bring (#544), spread
        over the categories of ``BRING_CATEGORIES``; 0 for none. Needs ``shifts``.
    :ivar slip_templates: Slip templates per group (#608), without picture; the first ones go to
        the categories of ``BRING_CATEGORIES`` that have one, whose firm pledges of the first half
        carry numbers as if printed once; 0 for none.
    :ivar cash_registers: Counted cash registers per project (#698), still open; 0 for none.
    :ivar drinks: Drinks sold per project (#1005), round the registers, with ``DRINK_DELIVERIES``
        deliveries of all of them; 0 for none.
    :ivar reservations: Items each open project reserves for its event day and the day before
        (#453), different items per project, so issuing them in that period is refused; 0 for
        none. Needs ``items``.
    :ivar linked_setlists: Setlists of the group linked to each project (#453); 0 for none.
    :ivar feedback: Feedback entries per project (#620), round the members, categories, statuses
        and importances, part of them linked to a package, task or shift and every
        ``FEEDBACK_MERGE_EVERY``-th merged into the one before; 0 for none.
    :ivar calendar_feeds: Members per group with a calendar subscription of every kind (#604),
        fetched by Locust with ``loadtest_calendar_token``; 0 for none.
    :ivar meetings: Meetings of the committee per group (#592), one every two weeks counted back
        from today; the last one is planned, the one before running, the others final. 0 for none.
    :ivar meeting_interval_days: Days between two meetings of the committee (#600): 14 gives
        26 a year; "20 meetings a year for ten years" for the search is ``meetings=200`` with 18.
    :ivar regulation_sections: Sections of the statute of the committee (#752), three paragraphs
        each, in three versions (two superseded, one in force, every seventh paragraph changed
        in each); each fifth agenda item of the committee refers to one of them (``§ 8 Abs. 2``).
        0 for none.
    :ivar office_seats: Seats of the committee per group that belong to an office with a term
        (#753), at most five (as many as the group has committee members): the usual offices are
        written once per group, the seats go round the kinds (elected, appointed, by-election) and
        the terms, so "Wahlen fällig" has due, overdue and vacant entries. 0 for none. Needs
        ``meetings``.
    :ivar assembly_elections: Elections of the one general meeting per group (#755), each with
        four candidates, votes and an elected one, every second one accepted; the meeting is
        planned, published and has the sections of the rubrics. 0 for none. Needs ``meetings``.
    :ivar agenda_items: Agenda items per meeting, round the rubrics of the committee, each third
        with a decision and each second with a task for two members; every ninth confidential.
    :ivar meeting_documents: Documents per meeting (#599): files, every fourth a link; the first at
        the meeting, the others round its items (confidential ones included); the files are one
        small PDF written once per document. 0 for none. Needs ``meetings``.
    :ivar appointments: Appointments and invitations per group (#596), round the statuses and the
        two origins, about every tenth over several days; every ``APPOINTMENT_WEEKEND_EVERY``-th
        pair sits on one weekend (a hint); the block of the rubric "Vorstand" shows the ones ahead.
        0 for none.
    :ivar birthdays: Birthdays per group (#596), spread over the year round the kinds of
        membership and serenade wishes; 0 for none.
    :ivar letters: Letters of the committee per group (#1433), every other one sent with a small
        PDF, each to ``LETTER_RECIPIENTS`` entries of the address book; 0 for none. Needs
        ``addresses``.
    :ivar addresses: Entries of the address book per group (#1433); 0 for none.
    :ivar project_links: Projects each meeting of the committee links (#772): the first agenda items
        of a meeting refer to the projects of the group round the list, and every decision of such
        an item links the same project; 0 for none. Needs ``projects`` and ``meetings``.
    :ivar register: People of the card index per group (#709), the account of each group has its
        own; round the statuses, areas, functions and instruments, each with a running period
        (every seventh has left), ``REGISTER_CONTACTS`` contacts; the first ones are linked to
        the members of the group. Minors have a login member as parent or no guardian and some
        adults a spouse (relations, #716), and a catalogue of honours with some awarded and some
        planned ones (#717). 0 for none.
    :ivar bookings: Entries in the books of each account (#692), spread over about three years,
        every eighth with a receipt, the newest ones drafts; with chart of accounts, money
        accounts and cost centers. Every eighth paid a claim of a member back (#699), twelve more
        claims wait. Every sixth is a donation, every second of them confirmed (#700). A friends'
        association keeps books of its own in every account, with a quarter of them (#1390). 0 for
        none.
    :ivar changes: Older entries in the change log of each group (#1458), round its score sets and
        items, its members and the origins, spread over three years, every fiftieth a deleted
        object; 0 for none.
    :ivar custom_layouts: Share of the memberships (0 to 1) with an own layout of the tiles
        (#672) and of the start page (#1365), see ``CUSTOM_LAYOUT_TILES`` and
        ``CUSTOM_HOME_ORDER``; 0 for none.
    """

    groups: int = 300
    members: int = 40
    score_sets: int = 100
    parts: int = 8
    setlists: int = 5
    entries: int = 12
    items: int = 150
    repertoire: int = 60
    setlist_templates: int = 2
    part_requests: int = 120
    returns: int = 5
    reserved: int = 3
    stocks: int = 2
    projects: int = 3
    tasks: int = 40
    checklist_items: int = 12
    notes: int = 8
    contacts: int = 25
    documents: int = 2
    templates: int = 2
    helpers: int = 300
    shifts: int = 120
    full_day: int = 60
    pledges: int = 60
    cash_registers: int = 3
    drinks: int = 12
    slip_templates: int = 2
    reservations: int = 6
    linked_setlists: int = 2
    feedback: int = 60
    calendar_feeds: int = 10
    meetings: int = 24
    meeting_interval_days: int = 14
    regulation_sections: int = 30
    office_seats: int = 5
    assembly_elections: int = 6
    agenda_items: int = 10
    meeting_documents: int = 4
    project_links: int = 2
    appointments: int = 60
    birthdays: int = 40
    letters: int = 60
    addresses: int = 40
    register: int = 300
    bookings: int = 800
    changes: int = 3000
    custom_layouts: float = 0.3


# Share of deleted objects among the older changes, and the days they are spread over (#1458)
CHANGE_DELETED_EVERY = 50
CHANGE_DAYS = 1095


class SeedError(Exception):
    """The database is not a load-test database or lacks what the seed needs."""


def check_database(db: Session) -> set[str]:
    """Makes sure the database holds only load-test groups.

    :param db: Database session.
    :return: Slugs of the load-test groups already there.
    :raises SeedError: when another group exists or the instruments are missing.
    """
    slugs = set(db.scalars(select(Group.slug)))
    foreign = sorted(slug for slug in slugs if not slug.startswith((SLUG_PREFIX, FRIENDS_PREFIX)))
    if foreign:
        raise SeedError(
            f"Die Datenbank enthält fremde Gruppen ({', '.join(foreign[:3])}), "
            "der Lasttest läuft nur auf einer eigenen, leeren Datenbank."
        )
    return slugs


def part_instruments(db: Session, parts: int) -> list[Instrument]:
    """Picks the instruments the score sets have parts for.

    :param db: Database session.
    :param parts: How many are needed.
    :return: The first ``parts`` instruments of a score that are not the score itself.
    :raises SeedError: when the migrations put in fewer instruments.
    """
    instruments = list(
        db.scalars(
            select(Instrument).where(Instrument.is_score.is_(False)).order_by(Instrument.sort_order)
        )
    )
    if len(instruments) < parts:
        raise SeedError(f"Nur {len(instruments)} Instrumente vorhanden, {parts} gebraucht.")
    return instruments[:parts]


def ensure_user(db: Session, person: Identity) -> User:
    """Creates the user of a test identity as the first login would, or returns it.

    :param db: Database session, the caller commits.
    :param person: Test identity.
    :return: The user with the subject Dex will send.
    """
    user = db.scalar(select(User).where(User.oidc_subject == person.subject))
    if user is None:
        user = User(
            oidc_subject=person.subject,
            email=person.email,
            email_claim="email",
            display_name=person.name,
            # Every second person shows the recording links in "Meine Mappe" (#530)
            show_recordings=person.index % 2 == 0,
        )
        db.add(user)
    return user


def seed_inventory(
    db: Session,
    group: Group,
    count: int,
    members: list[tuple[Membership, User]],
    rng: random.Random,
) -> None:
    """Fills the inventory of a group with items of every area and issues some to members.

    Items go through the service like in the app, so history, sync entries and change numbers
    are there; the issues are written as loans that already happened (``record_loan``). The
    technology categories inspect their items every 12 or 24 months (#488), so the page
    "Wartung" and the figures of due inspections have work; the days of the last inspection
    follow the position of the item, not the random numbers, so the rest of the data stays.

    :param db: Database session, the caller commits.
    :param group: The new group.
    :param count: Number of items.
    :param members: Members with their users, the recipients of the issued items.
    :param rng: Random numbers of this group.
    """
    ensure_default_categories(db, group)
    for category in categories(db, group, "technology"):
        set_checks(category, CHECK_KINDS, [12, 24], 12)
    total_share = sum(share for _, share, _, _ in INVENTORY_AREAS)
    issued_since = date(2026, 9, 1)
    amounts = [max(1, count * share // total_share) for _, share, _, _ in INVENTORY_AREAS]
    # What the rounding leaves goes to the first area, so the group gets ``count`` items
    amounts[0] += max(0, count - sum(amounts))
    for (area, _, names, details), amount in zip(INVENTORY_AREAS, amounts, strict=True):
        area_categories = categories(db, group, area)
        single = area in ("instrument", "clothing")
        checked = area == "technology"
        for index in range(amount):
            extra = dict(details)
            if area == "instrument":
                extra["tuning"] = rng.choice(TUNINGS)
            elif area == "clothing":
                extra["size"] = rng.choice(SIZES)
                extra["cut"] = rng.choice(CUTS)
            item = create_item(
                db,
                group,
                area,
                counted=False,
                # Sizes and colours outside a list are added to it, never refused (#485)
                extend_lists=True,
                values=ItemValues(
                    name=rng.choice(names),
                    category_id=rng.choice(area_categories).id if area_categories else None,
                    manufacturer=(maker := rng.choice(MAKERS)),
                    model=rng.choice(MODELS) if maker else None,
                    purchase=PurchaseValues(purchase_shop=rng.choice(SHOPS)),
                    condition=rng.choice(CONDITIONS),
                    location=f"Lager {rng.randint(1, 4)}",
                    details=extra,
                    quantity=1 if single else rng.choice([1, 2, 10, 20]),
                    # By position, not by random number, so the rest of the data stays
                    unit="Stück" if single else UNITS_IN_TURN[index % len(UNITS_IN_TURN)],
                    check_kind=CHECK_KINDS[index % len(CHECK_KINDS)] if checked else None,
                    last_checked_on=today()
                    - timedelta(days=CHECKED_DAYS_AGO[index % len(CHECKED_DAYS_AGO)])
                    if checked
                    else None,
                ),
            )
            if single and rng.random() < ISSUED_SHARE:
                membership, user = rng.choice(members)
                issued_on = issued_since + timedelta(days=rng.randint(0, 60))
                record_loan(
                    db,
                    group_id=group.id,
                    kind=ITEM_LOAN_KIND,
                    object_id=item.id,
                    recipient=user.display_name,
                    membership_id=membership.id,
                    issued_on=issued_on,
                    due_on=issued_on + timedelta(days=ISSUE_DAYS),
                )
            if rng.random() < PURCHASE_SHARE:
                item.purchase_date = today() - timedelta(days=rng.randint(0, 364))
                item.purchase_cost = Decimal(rng.randint(20, 2500))
            if single and rng.random() < REPAIR_SHARE:
                done = today() - timedelta(days=rng.randint(0, 364))
                create_record(
                    db,
                    item,
                    MaintenanceValues(
                        kind=MaintenanceKind.REPAIR,
                        status=MaintenanceStatus.DONE,
                        description="Reparatur",
                        reported_on=done,
                        done_on=done,
                        cost=Decimal(rng.randint(30, 400)),
                    ),
                )


def seed_group(
    db: Session,
    settings: Settings,
    number: int,
    size: SeedSize,
    instruments: list[Instrument],
    pdfs: list[bytes],
) -> None:
    """Creates one group with its account, members, score sets, files and setlists.

    :param db: Database session, committed here.
    :param settings: App settings, for the file store.
    :param number: Number of the group, from 0.
    :param size: Amounts per group.
    :param instruments: Instruments of the parts.
    :param pdfs: One PDF per instrument, same order.
    """
    store = file_store(settings)
    rng = random.Random(number)
    first = number * size.members
    people = [identity(index, size.members) for index in range(first, first + size.members)]
    users = [ensure_user(db, person) for person in people]
    db.flush()
    editor = users[0]
    account = create_account(db, f"Lastverein {number:03d}", [editor])
    group = Group(slug=group_slug(number), name=f"Lastgruppe {number:03d}", account_id=account.id)
    db.add(group)
    db.flush()
    # Every module, the inventory included, which new groups start without; each group has an
    # account of its own, so it leads the bookkeeping too
    group.enabled_modules = claim_free(db, group, [module.key for module in MODULES])
    db.flush()
    create_standard_roles(db, group)

    members = []
    for index, (person, user) in enumerate(zip(people, users, strict=True)):
        membership = Membership(user_id=user.id, group_id=group.id)
        # Own random source: drawing from ``rng`` would shift every other value of the group
        if random.Random(f"layout-{number}-{index}").random() < size.custom_layouts:
            membership.overview_prefs = normalize_prefs(CUSTOM_LAYOUT_TILES, CUSTOM_LAYOUT_HIDDEN)
            membership.home_prefs = normalize_home_prefs(CUSTOM_HOME_ORDER, CUSTOM_HOME_HIDDEN)
        set_standard_role(db, membership, Role.EDITOR if person.editor else Role.MEMBER)
        if person.editor:
            # The Notenwart also runs the group, so Locust can open the statistics page (#373)
            membership.roles.append(standard_role(db, group.id, "board"))
        if person.inventory:
            membership.roles.append(standard_role(db, group.id, "inventar"))
        if person.committee:
            # Reads the committee module (#590); the board reads it as well, the Notenwart too
            membership.roles.append(standard_role(db, group.id, COMMITTEE_KEY))
        db.add(membership)
        db.flush()
        instrument = instruments[index % len(instruments)]
        db.add(MemberInstrument(membership_id=membership.id, instrument_id=instrument.id))
        if index % ONBOARDING_EVERY == ONBOARDING_EVERY - 1:
            user.onboarding = OnboardingState.OPEN
        members.append((membership, user))

    score_sets = []
    for index in range(size.score_sets):
        piece = Piece(
            account_id=account.id,
            title=f"{rng.choice(TITLE_FORMS)} {rng.choice(TITLE_WORDS)} {index + 1}",
            composer=rng.choice(COMPOSERS),
            genre=rng.choice(GENRES),
            duration_seconds=rng.randint(120, 480),
            # Key, time signature and tempo (#388), as most pieces imported from forScore have them
            musical_key=rng.choice(KEY_CHOICES).code,
            time_signature=rng.choice(("2/4", "3/4", "4/4", "6/8", "2/2")),
            tempo_bpm=rng.randint(60, 180),
        )
        score_set = ScoreSet(
            group_id=group.id,
            piece=piece,
            archive_number=f"L-{index + 1:04d}",
            storage_location=f"Schrank {index // 20 + 1}",
            status=ScoreSetStatus.COMPLETE,
            publisher_url=f"https://verlag.example/lasttest/{index + 1}"
            if index % PUBLISHER_PAGE_EVERY == 0
            else None,
            recording_url=f"https://video.example/watch?v=lasttest-{index + 1}"
            if index % RECORDING_EVERY == 0
            else None,
        )
        if rng.random() < PURCHASE_SHARE:
            score_set.purchase_date = today() - timedelta(days=rng.randint(0, 364))
            score_set.purchase_cost = Decimal(rng.randint(30, 250))
        db.add(score_set)
        score_sets.append(score_set)
    db.flush()

    rows = []
    for score_set in score_sets:
        for instrument, content in zip(instruments, pdfs, strict=True):
            stored_name = f"{uuid.uuid4().hex}.pdf"
            store.write_bytes(score_file_key(group.id, score_set.id, stored_name), content)
            rows.append(
                {
                    "id": uuid.uuid4(),
                    "score_set_id": score_set.id,
                    "role": ScoreFileRole.PART,
                    "instrument_id": instrument.id,
                    "stored_name": stored_name,
                    "sha256": hashlib.sha256(content).hexdigest(),
                    "size_bytes": len(content),
                    "page_count": 2,
                }
            )
    if rows:
        db.execute(insert(ScoreFile), rows)

    start = date(2027, 1, 1)
    types = setlist_types(db, group)
    # One type of the group's own besides the defaults, used by every third setlist (#853)
    own_type = create_type(db, group, "Frühschoppen")
    made: list[Setlist] = []
    for index in range(size.setlists):
        setlist = Setlist(
            group_id=group.id,
            name=f"Konzert {index + 1}",
            event_date=start + timedelta(weeks=4 * index),
            location="Bürgerhaus",
            kind=SetlistKind.EVENT,
            type=own_type if index % 3 == 2 else types[0] if index % 2 == 0 else types[1],
            recordings=(
                [{"label": None, "url": f"https://video.example/watch?v=konzert-{index + 1}"}]
                if index % SETLIST_RECORDING_EVERY == 0
                else []
            ),
        )
        chosen = rng.sample(score_sets, min(size.entries, len(score_sets)))
        setlist.entries = [
            SetlistEntry(
                group_id=group.id,
                position=position,
                kind=SetlistEntryKind.PIECE,
                score_set_id=score_set.id,
            )
            for position, score_set in enumerate(chosen)
        ]
        db.add(setlist)
        made.append(setlist)
    folder = None
    if size.repertoire:
        folder = seed_repertoire(db, group, score_sets, size.repertoire, rng)
    # After the setlists and the folder and without random numbers, so no other data changes (#854)
    if size.setlist_templates:
        seed_setlist_templates(db, group, made, folder, size.setlist_templates)
    # Without random numbers, so no other data changes (#1467)
    if size.part_requests:
        seed_part_requests(db, group, size.part_requests, score_sets, members)
    if size.items:
        seed_inventory(db, group, size.items, members, rng)
    # Drawn last, so the other data of a group stays the same as before the terms came (#419)
    if rng.random() < TERMS_SHARE:
        for scope, text in LOAN_TERMS.items():
            store_terms(db, group, scope, clean_text(text), None, "Lasttest")
    # Drawn after the terms, for the same reason (#420)
    if rng.random() < SIGNATURES_SHARE:
        store_slip_settings(group, signatures=True, guardian_line=rng.random() < GUARDIAN_SHARE)
    # Drawn after the lines to sign, for the same reason (#421)
    if size.items:
        seed_confirmations(db, group, members, rng)
    # Drawn after the confirmations, for the same reason (#425)
    if size.items:
        seed_damage_reports(db, group, rng)
    # Drawn last, for the same reason (#423)
    if size.items and size.returns:
        seed_returns(db, group, size.returns, members, rng)
    # Last and without random numbers, so the other data stays as before (#433)
    if size.items:
        seed_outside_loans(db, group, members)
    # After everything else and without random numbers, so no other data changes (#435)
    if size.items and size.reserved:
        seed_reserved(db, group, size.reserved)
    # After the reserved parts and without random numbers, for the same reason (#483)
    if size.items and size.stocks:
        seed_stocks(db, group, size.stocks, members)
    # Last and without random numbers, so the other data stays as before (#442)
    if size.projects:
        seed_projects(db, group, size.projects, size.tasks, members, size.checklist_items)
    # After the projects and without random numbers, for the same reason (#449)
    if size.projects:
        seed_project_records(db, store, group, size, members, pdfs[0])
    # After the projects and without random numbers, for the same reason (#542)
    if size.projects and size.helpers:
        seed_helpers(db, group, size.helpers, members)
    # After the card index and without random numbers, for the same reason (#541)
    if size.projects and size.helpers and size.shifts:
        seed_shifts(db, group, size.shifts, size.full_day)
    # After the shift plan, whose days it uses, and without random numbers (#544)
    if size.projects and size.helpers and size.shifts and size.pledges:
        seed_bring(db, group, size.pledges, size.slip_templates)
    # After the projects and without random numbers, so no other data changes (#698, #1005)
    if size.projects and (size.cash_registers or size.drinks):
        seed_festival_money(db, group, size.cash_registers, size.drinks)
    # After the projects and without random numbers, so no other data changes (#453)
    if size.projects and (size.reservations or size.linked_setlists):
        seed_project_links(db, group, size.reservations, size.linked_setlists)
    # After the shift plan, whose shifts it links, and without random numbers (#620)
    if size.projects and size.feedback:
        seed_feedback(db, group, size.feedback, members)
    # After the projects, through the service and without random numbers (#448)
    if size.projects and size.templates:
        seed_templates(db, group, size.templates)
    # Without random numbers, so no other data changes (#592)
    if size.meetings:
        seed_committee(
            db,
            group,
            size.meetings,
            size.agenda_items,
            members,
            store,
            pdfs[0] if pdfs else None,
            size.meeting_documents,
            size.meeting_interval_days,
            size.office_seats,
            size.assembly_elections,
            size.project_links if size.projects else 0,
        )
    # After the meetings, without random numbers (#752)
    if size.meetings and size.regulation_sections:
        seed_regulations(db, group, size.regulation_sections)
    # After the meetings, without random numbers (#596)
    if size.appointments or size.birthdays:
        seed_appointments(db, group, size.appointments, size.birthdays)
    # Without random numbers, so no other data changes (#1433)
    if size.addresses:
        seed_letters(db, group, size.letters, size.addresses, store, pdfs[0] if pdfs else None)
    # Without random numbers, so no other data changes (#709)
    if size.register:
        seed_register(db, group, size.register, members, store)
    # Without random numbers, so no other data changes (#692)
    if size.bookings and pdfs:
        seed_accounting(
            db, settings, group, size.bookings, store, pdfs[0], [user for _, user in members]
        )
        # After the books of the club, whose change numbers go on in the second ones (#1390)
        if size.bookings >= FRIENDS_SHARE:
            seed_friends(
                db,
                settings,
                account,
                number,
                size.bookings // FRIENDS_SHARE,
                store,
                pdfs[0],
                editor,
            )
            if size.register:
                _friends_fees(db, account.id)
    # Without random numbers, so no other data changes (#1458)
    if size.changes:
        seed_changes(db, group, size.changes, [user for _, user in members])
    # Last and without random numbers, so no other data changes (#604)
    if size.calendar_feeds:
        seed_calendar_feeds(db, users[: size.calendar_feeds])
    db.commit()


def seed_changes(db: Session, group: Group, count: int, users: list[User]) -> None:
    """Fills the change log of a group with older entries (#1458).

    A plain insert, so nothing else changes. The page of the administration then has to read,
    count and filter what a club gathers over the years.

    :param db: Database session, the caller commits.
    :param group: The group, after its score sets and items.
    :param count: Number of entries.
    :param users: The members, they made the changes in turn.
    """
    objects = [
        *((SCORE_SET_KIND, each) for each in _ids_of(db, ScoreSet, group)),
        *((ITEM_KIND, each) for each in _ids_of(db, InventoryItem, group)),
    ]
    if not objects:
        return
    origins = (*EventOrigin, None)
    now = utc_now()
    step = timedelta(days=CHANGE_DAYS) / count
    rows = []
    for index in range(count):
        kind, object_id = objects[index % len(objects)]
        user = users[index % len(users)]
        # The number of origins shares no factor with it, so everybody works everywhere
        origin = origins[index // len(users) % len(origins)]
        gone = index % CHANGE_DELETED_EVERY == 0
        changes = {"storage_location" if kind == SCORE_SET_KIND else "location": ["A 1", "B 2"]}
        rows.append(
            {
                "id": uuid.uuid4(),
                "group_id": group.id,
                "kind": kind,
                "object_id": uuid.uuid4() if gone else object_id,
                "event": "deleted" if gone else "updated",
                "occurred_at": now - (count - index) * step,
                "actor_id": user.id,
                "actor_name": user.display_name,
                "origin": origin,
                "data": {"title": f"Gelöscht {index}"} if gone else {"changes": changes},
            }
        )
    db.execute(insert(ObjectEvent), rows)


def _ids_of(db: Session, model: type[ScoreSet] | type[InventoryItem], group: Group) -> list:
    """Lists the ids of the objects of a group in a fixed order.

    :param db: Database session.
    :param model: The model.
    :param group: The group.
    :return: The ids.
    """
    return list(db.scalars(select(model.id).where(model.group_id == group.id).order_by(model.id)))


def _friends_fees(db: Session, account_id: uuid.UUID) -> None:
    """Lets part of the members pay a fee to the friends' association too (#1391).

    Every second person with bank data gets its fee and gave it a mandate, so the lists of fees,
    mandates and charges have to tell two legal entities apart.

    :param db: Database session, the caller commits.
    :param account_id: The account; its second books are there already.
    """
    books_id = db.scalars(
        select(AccountingBooks.id).where(
            AccountingBooks.account_id == account_id, AccountingBooks.id != account_id
        )
    ).one()
    kind = RegisterFeeKind(
        account_id=account_id,
        accounting_books_id=books_id,
        name="Förderverein",
        amount=Decimal("24.00"),
        rhythm=FeeRhythm.YEARLY,
        position=3,
    )
    db.add(kind)
    db.flush()
    people = db.scalars(
        select(RegisterBankAccount.person_id)
        .where(RegisterBankAccount.account_id == account_id)
        .order_by(RegisterBankAccount.person_id)
    ).all()
    day = today()
    for person_id in people[::2]:
        db.add(
            RegisterPersonFee(
                account_id=account_id,
                person_id=person_id,
                fee_kind_id=kind.id,
                valid_from=day.replace(month=1, day=1),
            )
        )
        db.add(
            RegisterMandate(
                person_id=person_id,
                books_id=books_id,
                account_id=account_id,
                mandate_reference=f"FV-{person_id.hex[:12]}",
                mandate_date=day - timedelta(days=90),
            )
        )
    db.flush()


def loadtest_calendar_token(user_id: uuid.UUID) -> str:
    """Derives the token of a load-test user's calendar link, so Locust can fetch it (#604).

    The app keeps only the hash; a load test needs the link itself, so the token follows from the
    user id. Only for the load-test database, which never holds real users.

    :param user_id: Id of the user.
    :return: The token.
    """
    return f"lt-{user_id.hex}"


# Rubrics of the committee in the load test, the club's usual ones
COMMITTEE_RUBRICS = (
    "Vorstand",
    "Musik",
    "Jugend",
    "Orga",
    "Finanzen",
    "Marketing",
    "Veranstaltungen",
    "Sonstiges",
)
# Building blocks of the first rubric ("Vorstand"), as the demo seed has them (#596)
COMMITTEE_BLOCKS = ("appointments", "birthdays")
# Clubs each letter of the committee goes to (#1433)
LETTER_RECIPIENTS = 5
# Every how-manyth appointment is an invitation over several days, and every how-manyth date pair
# lies on one weekend
APPOINTMENT_MULTI_DAY_EVERY = 10
APPOINTMENT_WEEKEND_EVERY = 6
# Statuses and kinds of membership the bulk rows go round
APPOINTMENT_STATUSES = ("open", "polling", "accepted", "declined", "accepted", "open")
BIRTHDAY_KINDS = ("active", "supporting", "honorary", None)
BIRTHDAY_SERENADES = ("unknown", "wanted", "unwanted")
# Days between two meetings by default, and every how-manyth item is confidential
MEETING_INTERVAL_DAYS = 14
CONFIDENTIAL_EVERY = 9
# Subjects the minutes talk about, so the search of the committee (#600) has words that some
# meetings share and others do not; Locust searches for them (``data.json``, ``committee_terms``)
COMMITTEE_SUBJECTS = (
    "Dachsanierung",
    "Probenraum",
    "Uniformen",
    "Jahreskonzert",
    "Kassenprüfung",
    "Mitgliedsbeiträge",
    "Jugendarbeit",
    "Dirigentenwahl",
    "Versicherung",
    "Vereinsfest",
    "Instrumentenkauf",
    "Satzungsänderung",
    "Ehrungen",
    "Notenarchiv",
    "Internetauftritt",
    "Bewirtung",
    "Ausflug",
    "Stadtfest",
    "Weihnachtsfeier",
    "Zuschussantrag",
)
# How many of them Locust searches for
COMMITTEE_TERMS = 8


# Days to the next general meeting, and for the first seats of a group how it came about and how
# many days ago it began (#753): the third term ends before the meeting, the second has ended
OFFICE_ASSEMBLY_IN_DAYS = 60
OFFICE_SEAT_TERMS = (
    ("elected", 365),
    ("elected", 760),
    ("elected", 700),
    ("appointed", 300),
    ("by_election", 120),
)


def _office_rows(group: Group, office_seats: int) -> list[dict[str, object]]:
    """Builds the rows of the usual offices of a club for one group (#753).

    :param group: The group.
    :param office_seats: Seats that get an office; 0 builds no office at all.
    :return: One row per office of ``DEFAULT_OFFICES`` in order, empty for 0.
    """
    if office_seats <= 0:
        return []
    return [
        {
            "id": uuid.uuid4(),
            "group_id": group.id,
            "name": default.name,
            "seats_min": default.seats_min,
            "seats_max": default.seats_max,
            "in_committee": default.in_committee,
            "appointment": default.appointment.value,
            "term_years": 2,
            "is_chair": default.is_chair,
            "position": position,
            "bylaw_ref": f"§ {position + 1}",
        }
        for position, default in enumerate(DEFAULT_OFFICES)
    ]


def _seat_term(office_id: object | None, position: int) -> dict[str, object]:
    """Gives a seat its office and term (#753).

    :param office_id: Id of its office, ``None`` for a seat without one (the same columns are
        written, a bulk insert wants the same keys in every row).
    :param position: Place of the seat, picks the kind and how long ago it was elected.
    :return: Columns for the seat row.
    """
    if office_id is None:
        return {"office_id": None, "kind": "elected", "elected_on": None, "elected_until": None}
    kind, days_ago = OFFICE_SEAT_TERMS[position % len(OFFICE_SEAT_TERMS)]
    elected_on = today() - timedelta(days=days_ago)
    return {
        "office_id": office_id,
        "kind": kind,
        "elected_on": elected_on,
        "elected_until": None if kind == "by_election" else add_years(elected_on, 2),
    }


def seed_committee(
    db: Session,
    group: Group,
    meetings: int,
    items_per_meeting: int,
    members: list[tuple[Membership, User]],
    store: FileStore | None = None,
    pdf: bytes | None = None,
    documents_per_meeting: int = 0,
    interval_days: int = MEETING_INTERVAL_DAYS,
    office_seats: int = 0,
    assembly_elections: int = 0,
    project_links: int = 0,
) -> None:
    """Writes the committee of a group in bulk (#592): rubrics, template, seats and meetings.

    Meetings go back in time every ``MEETING_INTERVAL_DAYS``; the last is planned, the one before
    running and the others final. Their sections copy the template, the items go round the
    sections, each third item has a numbered decision and each second a task for two members. The
    snapshot of a final meeting is left empty, the load test reads the minutes and does not close
    them; only the newest three get a snapshot and both signatures (#756).
    Bulk inserts keep change number 0 and write no history, as the other seeds here.

    :param db: Database session, the caller commits.
    :param group: The group.
    :param meetings: Meetings to write.
    :param items_per_meeting: Agenda items per meeting.
    :param members: Memberships and users of the group.
    :param store: File store for the files of the documents (#599).
    :param pdf: Content of every file document.
    :param documents_per_meeting: Documents and links per meeting, 0 for none.
    :param interval_days: Days between two meetings.
    :param office_seats: Seats that belong to an office with a term (#753), 0 for none.
    :param assembly_elections: Elections of the general meeting (#755), 0 for none.
    :param project_links: Items per meeting that link a project of the group (#772), 0 for none.
    """
    if not members:
        return
    projects = db.execute(
        select(PlanningProject.id, PlanningProject.name)
        .where(PlanningProject.group_id == group.id)
        .order_by(PlanningProject.name)
    ).all()
    link_rows: list[dict] = []
    decision_link_rows: list[dict] = []
    rubric_rows = [
        {"id": uuid.uuid4(), "group_id": group.id, "name": name, "position": position}
        for position, name in enumerate(COMMITTEE_RUBRICS)
    ]
    template_id = uuid.uuid4()
    day_zero = today()
    # The topic store (#598): twice as many topics as an agenda has items, going round the
    # statuses, rubrics and wished months; each seventh is confidential. Written before the
    # items, which point at it; ``linked`` below sets the status of a topic an item deals with
    statuses = ("requested", "deferred", "requested", "done", "deferred")
    topic_rows = [
        {
            "id": uuid.uuid4(),
            "group_id": group.id,
            "title": f"Thema {index + 1}",
            "description": "- Angebote einholen\n- Termin klären",
            "rubric_id": rubric_rows[index % len(rubric_rows)]["id"],
            "status": statuses[index % len(statuses)],
            "requested_by_membership_id": members[index % len(members)][0].id,
            "wanted_for": day_zero + timedelta(days=30 * (index % 4)) if index % 3 == 0 else None,
            "confidential": index % 7 == 6,
        }
        for index in range(max(8, items_per_meeting * 2))
    ]
    # Responsibles (#842): every rubric has one or two members, every second topic one of its own
    rubric_responsible_rows = [
        {
            "id": uuid.uuid4(),
            "group_id": group.id,
            "rubric_id": rubric["id"],
            "membership_id": members[(position + offset) % len(members)][0].id,
        }
        for position, rubric in enumerate(rubric_rows)
        for offset in range(min(1 + position % 2, len(members)))
    ]
    topic_responsible_rows = [
        {
            "id": uuid.uuid4(),
            "group_id": group.id,
            "topic_id": topic["id"],
            "membership_id": members[(index + 3) % len(members)][0].id,
        }
        for index, topic in enumerate(topic_rows)
        if index % 2 == 0
    ]
    meeting_rows, attendance_rows, section_rows, item_rows = [], [], [], []
    decision_rows, task_rows, assignee_rows = [], [], []
    document_rows: list[dict] = []
    numbers: dict[int, int] = {}
    previous: uuid.UUID | None = None
    linked = 0
    for number in range(meetings):
        meeting_id = uuid.uuid4()
        day = day_zero - timedelta(days=interval_days * (meetings - 2 - number))
        status = (
            "planned"
            if number == meetings - 1
            else "running"
            if number == meetings - 2
            else "final"
        )
        chair = members[number % len(members)][0]
        meeting_rows.append(
            {
                "id": meeting_id,
                "group_id": group.id,
                "title": f"Ausschusssitzung {number + 1}",
                "day": day,
                "starts_at": time(19, 30),
                "status": status,
                # The oldest meeting stands for minutes taken over from before Tutti (#603)
                "imported": number == 0 and status == "final",
                "chair_membership_id": chair.id,
                "minutes_by_membership_id": members[(number + 1) % len(members)][0].id,
                "template_id": template_id,
                "previous_meeting_id": previous,
                **COMMITTEE_RULES,
            }
        )
        previous = meeting_id
        attendance_rows.extend(
            {
                "id": uuid.uuid4(),
                "group_id": group.id,
                "meeting_id": meeting_id,
                "membership_id": membership.id,
                "status": "present" if index % 4 else "excused",
            }
            for index, (membership, _user) in enumerate(members[:8])
        )
        section_ids = []
        for position, rubric in enumerate(rubric_rows):
            section_id = uuid.uuid4()
            section_ids.append(section_id)
            section_rows.append(
                {
                    "id": section_id,
                    "group_id": group.id,
                    "meeting_id": meeting_id,
                    "rubric_id": rubric["id"],
                    "name": rubric["name"],
                    "position": position,
                    "blocks": list(COMMITTEE_BLOCKS) if position == 0 else [],
                }
            )
        item_ids = [uuid.uuid4() for _ in range(items_per_meeting)]
        for index in range(documents_per_meeting):
            link = index % 4 == 3 or store is None or pdf is None
            stored_name = "" if link else f"{uuid.uuid4().hex}.pdf"
            if not link:
                store.write_bytes(committee_file_key(group.id, meeting_id, stored_name), pdf)
            document_rows.append(
                {
                    "id": uuid.uuid4(),
                    "group_id": group.id,
                    "meeting_id": meeting_id,
                    "item_id": item_ids[(index - 1) % len(item_ids)]
                    if index and item_ids
                    else None,
                    "kind": "document",
                    "title": f"Unterlage {index + 1}",
                    "url": f"https://cloud.example.org/ausschuss/{number + 1}/{index + 1}"
                    if link
                    else None,
                    "filename": f"unterlage-{index + 1}.pdf",
                    "stored_name": stored_name,
                    "content_type": "text/uri-list" if link else "application/pdf",
                    "size_bytes": 0 if link else len(pdf),
                    "preview_size_bytes": 0,
                    "sha256": "" if link else hashlib.sha256(pdf).hexdigest(),
                }
            )
        for index in range(items_per_meeting):
            item_id = item_ids[index]
            subject = COMMITTEE_SUBJECTS[
                (number * items_per_meeting + index) % len(COMMITTEE_SUBJECTS)
            ]
            # Every third item deals with a topic of the store (the course over the meetings)
            topic = None
            outcome = "done" if status == "final" else "open"
            if index % 3 == 1:
                topic = topic_rows[linked % len(topic_rows)]
                linked += 1
                if status != "final":
                    topic["status"] = "scheduled"
                elif linked % 2 == 0:
                    outcome = "deferred"
                    topic["status"] = "deferred"
                else:
                    topic["status"] = "done"
            item_rows.append(
                {
                    "id": item_id,
                    "topic_id": topic["id"] if topic else None,
                    "group_id": group.id,
                    "section_id": section_ids[index % len(section_ids)],
                    "title": f"Punkt {index + 1} der Sitzung {number + 1}: {subject}",
                    "preparation": f"- Angebot zu {subject} prüfen\n- Termin abstimmen"
                    + ("\n- Vertretung nach § 8 Abs. 2" if index % 5 == 4 else ""),
                    "result": f"- {subject} beschlossen\n- Kassier kümmert sich"
                    if status == "final"
                    else None,
                    "confidential": index % CONFIDENTIAL_EVERY == CONFIDENTIAL_EVERY - 1,
                    "position": index // len(section_ids),
                    "outcome": outcome,
                    "version": 0,
                }
            )
            project = (
                projects[index % len(projects)] if projects and index < project_links else None
            )
            if project is not None:
                link_rows.append(
                    {
                        "id": uuid.uuid4(),
                        "group_id": group.id,
                        "item_id": item_id,
                        "kind": "organisation.project",
                        "ref_id": project.id,
                        "label": project.name,
                    }
                )
            if index % 3 == 0:
                serial = numbers.get(day.year, 0) + 1
                numbers[day.year] = serial
                decision_id = uuid.uuid4()
                if project is not None:
                    decision_link_rows.append(
                        {
                            "id": uuid.uuid4(),
                            "group_id": group.id,
                            "decision_id": decision_id,
                            "kind": "organisation.project",
                            "ref_id": project.id,
                            "label": project.name,
                        }
                    )
                decision_rows.append(
                    {
                        "id": decision_id,
                        "group_id": group.id,
                        "meeting_id": meeting_id,
                        "item_id": item_id,
                        "year": day.year,
                        "number": serial,
                        "text": f"Beschluss {serial}: {subject}",
                        "result": "accepted",
                        "votes_yes": 7 if index % 2 else None,
                        # Every fifth vote needed 2/3, every seventh counted vote was a tie that
                        # the chair decided (#754); the taken-over minutes know no quorum
                        "votes_no": 7 if index % 2 and serial % 7 == 0 else None,
                        "majority": "two_thirds" if serial % 5 == 0 else "simple",
                        "casting_vote_used": bool(index % 2 and serial % 7 == 0),
                        "casting_vote_for": "accepted" if index % 2 and serial % 7 == 0 else None,
                        "quorate_at_decision": None if number == 0 else serial % 11 != 0,
                        "amount": Decimal("120.00") if index % 2 == 0 else None,
                    }
                )
            if index % 2 == 0:
                task_id = uuid.uuid4()
                task_rows.append(
                    {
                        "id": task_id,
                        "group_id": group.id,
                        "meeting_id": meeting_id,
                        "item_id": item_id,
                        "title": f"Aufgabe {index + 1} aus Sitzung {number + 1}: {subject}",
                        "due_on": day + timedelta(days=21),
                        "status": "open" if index % 4 == 0 else "done",
                    }
                )
                assignee_rows.extend(
                    {
                        "id": uuid.uuid4(),
                        "group_id": group.id,
                        "task_id": task_id,
                        "membership_id": members[(index + offset) % len(members)][0].id,
                        "tentative": offset == 1,
                    }
                    for offset in range(min(2, len(members)))
                )
    election_rows: list[dict] = []
    candidate_rows: list[dict] = []
    if assembly_elections:
        assembly_id = uuid.uuid4()
        meeting_rows.append(
            {
                "id": assembly_id,
                "group_id": group.id,
                "title": "Ordentliche Mitgliederversammlung",
                "day": day_zero + timedelta(days=10),
                "starts_at": time(19, 0),
                "status": "planned",
                "chair_membership_id": members[0][0].id,
                "minutes_by_membership_id": members[-1][0].id,
                "kind": "general_assembly",
                "notice_days": 14,
                "motion_days": 7,
                "published_on": day_zero - timedelta(days=5),
                **COMMITTEE_RULES,
            }
        )
        section_rows.extend(
            {
                "id": uuid.uuid4(),
                "group_id": group.id,
                "meeting_id": assembly_id,
                "rubric_id": rubric["id"],
                "name": rubric["name"],
                "position": position,
                "blocks": list(COMMITTEE_BLOCKS) if position == 0 else [],
            }
            for position, rubric in enumerate(rubric_rows)
        )
        for index in range(assembly_elections):
            election_id = uuid.uuid4()
            election_rows.append(
                {
                    "id": election_id,
                    "group_id": group.id,
                    "meeting_id": assembly_id,
                    "office_name": f"Amt {index + 1}",
                    "position": index,
                    "accepted": True if index % 2 else None,
                }
            )
            candidate_rows.extend(
                {
                    "id": uuid.uuid4(),
                    "group_id": group.id,
                    "election_id": election_id,
                    "membership_id": members[(index + offset) % len(members)][0].id,
                    "votes": 30 - offset * 5,
                    "elected": offset == 0,
                    "position": offset,
                }
                for offset in range(min(4, len(members)))
            )
    office_rows = _office_rows(group, office_seats)
    # Only the first ``office_seats`` seats belong to an office; all offices exist anyway
    seat_offices = [row["id"] for row in office_rows][:office_seats]
    seat_rows = [
        {
            "id": uuid.uuid4(),
            "group_id": group.id,
            "membership_id": membership.id,
            "short_name": user.display_name.split()[0],
            "position": position,
            **_seat_term(
                seat_offices[position] if position < len(seat_offices) else None, position
            ),
        }
        for position, (membership, user) in enumerate(members[:5])
    ]
    db.execute(insert(CommitteeRubric), rubric_rows)
    db.execute(
        insert(CommitteeTemplate),
        [
            {
                "id": template_id,
                "group_id": group.id,
                "name": "Ausschusssitzung",
                "title": "Ausschusssitzung",
                "starts_at": time(19, 30),
                "is_default": True,
                **COMMITTEE_RULES,
            }
        ],
    )
    db.execute(
        insert(CommitteeTemplateSection),
        [
            {
                "id": uuid.uuid4(),
                "group_id": group.id,
                "template_id": template_id,
                "rubric_id": rubric["id"],
                "position": rubric["position"],
                "blocks": list(COMMITTEE_BLOCKS) if rubric["position"] == 0 else [],
            }
            for rubric in rubric_rows
        ],
    )
    if office_rows:
        db.execute(insert(CommitteeOffice), office_rows)
        db.execute(
            insert(CommitteeSettings),
            [
                {
                    "group_id": group.id,
                    "next_assembly_on": day_zero + timedelta(days=OFFICE_ASSEMBLY_IN_DAYS),
                }
            ],
        )
    db.execute(insert(CommitteeSeat), seat_rows)
    for table, rows in (
        (CommitteeMeeting, meeting_rows),
        (CommitteeAttendance, attendance_rows),
        (CommitteeSection, section_rows),
        (CommitteeTopic, topic_rows),
        (CommitteeRubricResponsible, rubric_responsible_rows),
        (CommitteeTopicResponsible, topic_responsible_rows),
        (CommitteeItem, item_rows),
        (CommitteeDocument, document_rows),
        (CommitteeDecision, decision_rows),
        (CommitteeItemLink, link_rows),
        (CommitteeDecisionLink, decision_link_rows),
        (CommitteeTask, task_rows),
        (CommitteeTaskAssignee, assignee_rows),
        (CommitteeElection, election_rows),
        (CommitteeElectionCandidate, candidate_rows),
    ):
        if rows:
            db.execute(insert(table), rows)
    _sign_recent_minutes(db, group, meeting_rows, members)


# Closed meetings (the newest) whose minutes carry a snapshot and both signatures (#756)
SIGNED_MEETINGS = 3
# A plain invented stroke for every signature
SIGNATURE_DRAWING = (
    "M 30.0 140.0 L 90.0 80.0 L 150.0 150.0 L 220.0 70.0 L 300.0 130.0 L 380.0 100.0"
)


def _sign_recent_minutes(
    db: Session,
    group: Group,
    meeting_rows: list[dict],
    members: list[tuple[Membership, User]],
) -> None:
    """Gives the newest closed meetings a snapshot and the signatures of chair and keeper (#756).

    Only a few meetings: the snapshot is built as closing does, which is slow in bulk, and the
    verification page needs a stored state to compare. The other final meetings keep none.

    :param db: Database session, the caller commits.
    :param group: The group.
    :param meeting_rows: The rows of the meetings written, oldest first.
    :param members: Memberships and users of the group.
    """
    closed = [row for row in meeting_rows if row["status"] == "final" and not row["imported"]]
    user_of = {membership.id: user for membership, user in members}
    rows = []
    for row in closed[-SIGNED_MEETINGS:]:
        db.flush()
        meeting = db.get(CommitteeMeeting, row["id"])
        meeting.snapshot = closing_snapshot(db, meeting)
        checksum = snapshot_checksum(meeting.snapshot)
        for role, key in (
            ("chair", "chair_membership_id"),
            ("minutes", "minutes_by_membership_id"),
        ):
            membership_id = row[key]
            user = user_of[membership_id]
            fields = {
                "id": uuid.uuid4(),
                "group_id": group.id,
                "meeting_id": row["id"],
                "role": SignatureRole(role),
                "membership_id": membership_id,
                "name": None,
                "signed_by_id": user.id,
                "kind": SignatureKind.DRAWN,
                "drawing": SIGNATURE_DRAWING,
                "snapshot_sha256": checksum,
                "signed_at": utc_now(),
            }
            sealed = CommitteeSignature(**fields)
            seal(sealed, user.display_name)
            for name in ("signer_name", "signer_membership_ref", "signer_account_ref"):
                fields[name] = getattr(sealed, name)
            fields["fields_sha256"] = sealed.fields_sha256
            rows.append(fields)
    if rows:
        db.execute(insert(CommitteeSignature), rows)


# Rules of procedure of the template and of every meeting made from it (#754): a half of the
# members make a quorum, online counts, the chair decides a tie and is suggested from the offices
COMMITTEE_RULES = {
    "quorum_mode": "share",
    "quorum_numerator": 1,
    "quorum_denominator": 2,
    "online_counts": True,
    "default_majority": "simple",
    "casting_vote": True,
    "chair_from_offices": True,
    "signature_lines": ["chair", "minutes"],
}

# Days the three versions of the statute came in force on, the oldest first
REGULATION_STARTS = (date(2015, 4, 1), date(2020, 4, 1), date(2024, 4, 1))
# Every n-th paragraph is worded differently in each later version
REGULATION_CHANGE_EVERY = 7
REGULATION_PARAGRAPHS = 3


def seed_regulations(db: Session, group: Group, sections: int) -> None:
    """Writes the statute of a group in bulk (#752): three versions of ``sections`` sections.

    The two older versions are superseded and the newest in force, so a reference of an old
    meeting reads the version of its day. The texts name a subject of the minutes now and then, so
    the search finds them. No random numbers, no history, like the other bulk seeds here.

    :param db: Database session, the caller commits.
    :param group: The group.
    :param sections: Sections per version.
    """
    bylaw_id = uuid.uuid4()
    db.execute(
        insert(CommitteeBylaw),
        [{"id": bylaw_id, "group_id": group.id, "kind": "statute", "title": "Satzung"}],
    )
    version_rows, section_rows, paragraph_rows = [], [], []
    for generation, start in enumerate(REGULATION_STARTS):
        last = generation == len(REGULATION_STARTS) - 1
        version_id = uuid.uuid4()
        version_rows.append(
            {
                "id": version_id,
                "bylaw_id": bylaw_id,
                "group_id": group.id,
                "status": "in_force" if last else "superseded",
                "label": f"Fassung {start.year}",
                "adopted_on": start - timedelta(days=14),
                "adopted_by": "Mitgliederversammlung",
                "in_force_from": start,
            }
        )
        for number in range(1, sections + 1):
            section_id = uuid.uuid4()
            section_rows.append(
                {
                    "id": section_id,
                    "version_id": version_id,
                    "group_id": group.id,
                    "sort": number,
                    "number": str(number),
                    "heading": f"Regelung {number}",
                }
            )
            for place in range(1, REGULATION_PARAGRAPHS + 1):
                changed = (number * REGULATION_PARAGRAPHS + place) % REGULATION_CHANGE_EVERY == 0
                subject = COMMITTEE_SUBJECTS[(number + place) % len(COMMITTEE_SUBJECTS)]
                paragraph_rows.append(
                    {
                        "id": uuid.uuid4(),
                        "section_id": section_id,
                        "group_id": group.id,
                        "sort": place,
                        "number": str(place),
                        "text": f"Der Vorstand regelt {subject} nach Bedarf"
                        + (f" (Stand {start.year})." if changed else "."),
                    }
                )
    db.execute(insert(CommitteeBylawVersion), version_rows)
    db.execute(insert(CommitteeBylawSection), section_rows)
    db.execute(insert(CommitteeBylawParagraph), paragraph_rows)


def seed_appointments(db: Session, group: Group, appointments: int, birthdays: int) -> None:
    """Writes appointments, invitations and birthdays of a group in bulk (#596).

    Dates lie a week apart round today (a third of them in the past), alternate between own dates
    and invitations, go round the statuses an origin allows, and every
    ``APPOINTMENT_WEEKEND_EVERY``-th one lands on the Sunday of the weekend of the one before so
    the hint for close dates shows. Birthdays spread over the year. No random numbers, no history,
    like the other bulk seeds here.

    :param db: Database session, the caller commits.
    :param group: The group.
    :param appointments: Appointments to write.
    :param birthdays: Birthdays to write.
    """
    start = today() - timedelta(weeks=appointments // 3)
    start += timedelta(days=(5 - start.weekday()) % 7)
    appointment_rows = []
    for number in range(appointments):
        invitation = number % 2 == 1
        status = APPOINTMENT_STATUSES[number % len(APPOINTMENT_STATUSES)]
        if not invitation:
            # An own date is accepted, now and then called off
            status = "cancelled" if number % 8 == 0 else "accepted"
        first = start + timedelta(weeks=number)
        if number % APPOINTMENT_WEEKEND_EVERY == APPOINTMENT_WEEKEND_EVERY - 1:
            first = start + timedelta(weeks=number - 1, days=1)
        multi_day = number % APPOINTMENT_MULTI_DAY_EVERY == 0
        timed = not multi_day
        appointment_rows.append(
            {
                "id": uuid.uuid4(),
                "group_id": group.id,
                "title": f"Termin {number + 1}",
                "host": f"Verein {number % 7 + 1}" if invitation else None,
                "location": f"Ort {number % 11 + 1}",
                "starts_on": first,
                "ends_on": first + timedelta(days=3) if multi_day else None,
                "starts_at": time(10 + number % 8, 15 * (number % 4)) if timed else None,
                "meeting_point": "Probelokal" if number % 3 == 0 else None,
                "meeting_at": time(9, 0) if number % 3 == 0 else None,
                "origin": "invitation" if invitation else "own",
                "status": status,
                "reply_sent": invitation and status in ("accepted", "declined") and number % 4 == 1,
                "terms": "Gage 200 Euro" if invitation else None,
            }
        )
    birthday_rows = [
        {
            "id": uuid.uuid4(),
            "group_id": group.id,
            "name": f"Gast {number + 1}",
            "day": today() - timedelta(days=60) + timedelta(days=number * 9 % 365),
            "age": 50 + number % 40,
            "member_kind": BIRTHDAY_KINDS[number % len(BIRTHDAY_KINDS)],
            "gift_amount": Decimal(20 + number % 5 * 10),
            "serenade": BIRTHDAY_SERENADES[number % len(BIRTHDAY_SERENADES)],
            "visitors": "Vorsitz" if number % 2 == 0 else None,
            "done": number % 5 == 0,
        }
        for number in range(birthdays)
    ]
    if appointment_rows:
        db.execute(insert(CommitteeAppointment), appointment_rows)
    if birthday_rows:
        db.execute(insert(CommitteeBirthday), birthday_rows)


def seed_letters(
    db: Session,
    group: Group,
    letters: int,
    addresses: int,
    store: FileStore | None,
    pdf: bytes | None,
) -> None:
    """Writes the address book, a template and the letters of a group in bulk (#1433).

    Letters lie a week apart, back from today, and go round the address book. Every other one is
    sent; its PDF is one small file, so it does not show the text. No history, like the other bulk
    seeds here.

    :param db: Database session, the caller commits.
    :param group: The group.
    :param letters: Letters to write.
    :param addresses: Entries of the address book to write, at least 1.
    :param store: File store for the PDFs, ``None`` leaves every letter a draft.
    :param pdf: The small PDF, ``None`` leaves every letter a draft.
    """
    contacts = [
        {
            "name": f"Verein {number + 1}",
            "contact_person": f"Vorstand {number + 1}" if number % 3 else None,
            "address": f"Musikweg {number + 1}\n12345 Ort {number % 11 + 1}",
            "email": f"verein-{number + 1}@example.org",
            "salutation": f"Lieber Vorstand {number + 1}," if number % 3 == 1 else None,
        }
        for number in range(addresses)
    ]
    address_rows = [{"id": uuid.uuid4(), "group_id": group.id, **each} for each in contacts]
    letter_rows, recipient_rows = [], []
    for number in range(letters):
        letter_id = uuid.uuid4()
        written_on = today() - timedelta(weeks=number)
        sent = number % 2 == 1 and store is not None and pdf is not None
        stored_name = f"{uuid.uuid4().hex}.pdf" if sent else None
        if sent:
            store.write_bytes(committee_letter_file_key(group.id, stored_name), pdf)
        letter_rows.append(
            {
                "id": letter_id,
                "group_id": group.id,
                "subject": f"Einladung {number + 1}",
                "salutation": "Liebe Musikfreunde,",
                "body": "wir laden **{verein}** herzlich ein.\n\n- Mittagstisch\n- Musik\n\n" * 3,
                "place": "Lasttesthausen",
                "written_on": written_on,
                "closing": "Mit musikalischen Grüßen",
                "sent_on": written_on if sent else None,
                "stored_name": stored_name,
                "size_bytes": len(pdf) if sent else 0,
                "sha256": hashlib.sha256(pdf).hexdigest() if sent else None,
            }
        )
        for position in range(min(LETTER_RECIPIENTS, addresses)):
            index = (number + position) % addresses
            recipient_rows.append(
                {
                    "id": uuid.uuid4(),
                    "group_id": group.id,
                    "letter_id": letter_id,
                    "position": position,
                    "address_id": address_rows[index]["id"],
                    **contacts[index],
                }
            )
    db.execute(insert(Address), address_rows)
    db.add(
        CommitteeLetterTemplate(
            group_id=group.id,
            name="Einladung",
            subject="Einladung zum {projekt}",
            body="wir laden **{verein}** herzlich zum {projekt} ein.",
        )
    )
    if letter_rows:
        db.execute(insert(CommitteeLetter), letter_rows)
        db.execute(insert(CommitteeLetterRecipient), recipient_rows)


# Contacts per person of the card index (#709): phone, mobile and email with a level each
REGISTER_CONTACTS = (
    (ContactKind.PHONE, Sharing.INTERN),
    (ContactKind.MOBILE, Sharing.CLUB),
    (ContactKind.EMAIL, Sharing.ASSOCIATION),
)
# Every n-th person of the card index gave the consent "Geburtstag in Listen" (#715)
REGISTER_CONSENT_EVERY = 4
# Every n-th person with a login changed the address and left an open notice (#715)
REGISTER_NOTICE_EVERY = 3
# Every n-th person of the card index has left (an ended status and area, "Ausgetreten" after it)
REGISTER_LEFT_EVERY = 7
# Every n-th person without a login holds an open access link (#713)
REGISTER_LINK_EVERY = 10
# Statuses a person of the card index runs in, the others are "Ausgetreten" and "Verstorben"
REGISTER_RUNNING = ("Aktiv", "Passiv/Fördernd", "Ehrenmitglied", "Extern")
# Every n-th person of the card index has a photo (a stored stand-in file), every second of them
# also the consent "Foto in Tutti" (#716)
REGISTER_PHOTO_EVERY = 25
# The custom fields of the card index: name, kind, options and visibility (#716); a person has a
# value of a field when ``index % n == 0`` with the n of the list below, in this order
REGISTER_FIELDS = (
    ("Schlüsselnummer", FieldKind.TEXT, (), FieldVisibility.READ),
    ("Konfektionsgröße", FieldKind.CHOICE, ("S", "M", "L", "XL"), FieldVisibility.READ),
    ("Eigenes Instrument", FieldKind.BOOL, (), FieldVisibility.READ),
    ("Beitragsgruppe intern", FieldKind.NUMBER, (), FieldVisibility.EDIT),
)
REGISTER_FIELD_EVERY = (2, 3, 4, 5)
# Lists the club made itself (#1439): most clubs keep a handful
REGISTER_OWN_LISTS = 8
# Relations (#716): of the minors without a login (the birth dates start at 12 years), every
# second one has a login member of the group as parent ("Meine Daten" then lists the child), the
# others have no guardian; every n-th adult is also married to the next person
REGISTER_MINOR_YEARS = 6
# Every n-th person got the first honour of the catalogue, the one after seven of them has the
# short one planned for this year (#717), the one after eleven the honorary membership (#1441)
REGISTER_HONOUR_EVERY = 25
# Every n-th person who has not left has a qualification that ends between 40 days ago and 120 days
# ahead (expired, expiring, valid), every n-th one also teacher data (#718)
REGISTER_QUALIFICATION_EVERY = 4
REGISTER_TEACHER_EVERY = 50
# Every n-th person comes from an old list that names no day a status, area or course began (#722)
REGISTER_UNKNOWN_EVERY = 12
# Every n-th person who has not left has a fee, every third of them also bank data (#719)
REGISTER_FEE_EVERY = 2
REGISTER_SPOUSE_EVERY = 20


def seed_register(
    db: Session,
    group: Group,
    count: int,
    members: list[tuple[Membership, User]],
    store: FileStore | None = None,
) -> None:
    """Writes the card index of the group's account in bulk (#709).

    People go round the default statuses, areas, functions and instruments; each has a running
    status and area, every ``REGISTER_LEFT_EVERY``-th has left, every third also holds a function.
    The first people are the members of the group (a login), the rest have none. Invented names
    and numbers only.

    :param db: Database session, the caller commits.
    :param group: The group, its account holds the card index.
    :param count: People to write.
    :param members: Memberships and users of the group, linked to the first people.
    :param store: File store for the stand-in photos (#716); without one no photo is written.
    """
    account = db.get(Account, group.account_id)
    ensure_default_values(db, account)
    values: dict[ValueKind, list[RegisterValue]] = {}
    for value in db.scalars(
        select(RegisterValue)
        .where(RegisterValue.account_id == account.id)
        .order_by(RegisterValue.position)
    ):
        values.setdefault(value.kind, []).append(value)
    statuses = [value for value in values[ValueKind.STATUS] if value.name in REGISTER_RUNNING]
    left = next(value for value in values[ValueKind.STATUS] if value.name == "Ausgetreten")
    areas, functions = values[ValueKind.AREA], values[ValueKind.FUNCTION]
    instruments = list(db.scalars(select(Instrument).order_by(Instrument.name).limit(20)))
    base = today()
    rows: dict[type, list[dict[str, object]]] = {
        model: []
        for model in (
            RegisterPerson,
            RegisterStatusPeriod,
            RegisterAreaPeriod,
            RegisterFunctionPeriod,
            RegisterInstrument,
            RegisterContact,
            RegisterAccessLink,
            RegisterConsent,
            RegisterChangeNotice,
            RegisterField,
            RegisterFieldValue,
            RegisterOwnList,
            RegisterOwnListColumn,
            RegisterRelation,
            RegisterHonour,
            RegisterHonourCondition,
            RegisterHonourOffice,
            RegisterPersonHonour,
            RegisterPersonQualification,
            RegisterTeacher,
            RegisterFeeKind,
            RegisterPersonFee,
            RegisterBankAccount,
        )
    }
    relation_kinds = {value.name: value for value in values[ValueKind.RELATION]}
    qualification_ids = [value.id for value in values[ValueKind.QUALIFICATION]]
    # The fee kinds (#719): the fees below point at them; bank data holds no IBAN, the load test has
    # no key for the bank data
    fee_kind_ids = []
    for position, (fee_name, fee_amount, fee_family) in enumerate(
        (("Aktiv", "36.00", False), ("Jugend", "12.00", False), ("Familie", "48.00", True))
    ):
        fee_kind_ids.append(uuid.uuid4())
        rows[RegisterFeeKind].append(
            {
                "id": fee_kind_ids[-1],
                "account_id": account.id,
                "name": fee_name,
                "amount": Decimal(fee_amount),
                "rhythm": FeeRhythm.YEARLY,
                "due_month": 1,
                "due_day": 1,
                "family": fee_family,
                "archived": False,
                "position": position,
                "created_at": clock_now(),
            }
        )
    # The catalogue of honours (#717): the usual steps, one of each rule for supporting members
    # (#1404), one for several functions together (#1454), the honorary membership with two
    # conditions (#1441) and one short rule, so the people of the load test reach something in the
    # due list. The first step is awarded to every
    # ``REGISTER_HONOUR_EVERY``-th person and the short one planned for some others
    honour_ids = []
    for position, (honour_name, issuer, basis, years) in enumerate(
        (
            *DEFAULT_HONOURS,
            ("Fördernadel Lasttest", HonourIssuer.CLUB, HonourBasis.SUPPORTING_YEARS, 5),
            ("Treuenadel Lasttest", HonourIssuer.CLUB, HonourBasis.TOTAL_YEARS, 10),
            ("Funktionsnadel Lasttest", HonourIssuer.CLUB, HonourBasis.FUNCTION_YEARS, 3),
            ("Ehrenmitgliedschaft Lasttest", HonourIssuer.CLUB, HonourBasis.CONDITIONS, None),
            ("Ehrennadel Lasttest", HonourIssuer.CLUB, HonourBasis.ACTIVE_YEARS, 5),
        )
    ):
        honour_ids.append(uuid.uuid4())
        rows[RegisterHonour].append(
            {
                "id": honour_ids[-1],
                "account_id": account.id,
                "name": honour_name,
                "issuer": issuer,
                "basis": basis,
                "years": years,
                "min_active_years": 5 if basis == HonourBasis.TOTAL_YEARS else 0,
                "max_years_after_end": 5 if basis == HonourBasis.TOTAL_YEARS else None,
                "own_club_only": basis == HonourBasis.ACTIVE_YEARS and issuer == HonourIssuer.CLUB,
                "grants_honorary": basis == HonourBasis.CONDITIONS,
                "position": position,
                "archived": False,
            }
        )
        if basis not in OFFICE_BASES:
            continue
        conditions = ((12, 0), (8, 2)) if basis == HonourBasis.CONDITIONS else ()
        for place, (member_years, office_years) in enumerate(conditions):
            rows[RegisterHonourCondition].append(
                {
                    "id": uuid.uuid4(),
                    "account_id": account.id,
                    "honour_id": honour_ids[-1],
                    "position": place,
                    "member_years": member_years,
                    "office_years": office_years,
                }
            )
        for office in values[ValueKind.FUNCTION][:3]:
            rows[RegisterHonourOffice].append(
                {
                    "honour_id": honour_ids[-1],
                    "value_id": office.id,
                    "account_id": account.id,
                }
            )
    person_ids: list[uuid.UUID] = []
    field_ids = []
    for position, (name, kind, options, visibility) in enumerate(REGISTER_FIELDS):
        field_ids.append(uuid.uuid4())
        rows[RegisterField].append(
            {
                "id": field_ids[-1],
                "account_id": account.id,
                "name": name,
                "kind": kind,
                "choices": list(options),
                "visibility": visibility,
                "position": position,
                "created_at": clock_now(),
            }
        )
    # Every second list filters by an area, every third one groups, each has a column to fill in
    areas = values[ValueKind.AREA]
    for number in range(REGISTER_OWN_LISTS):
        list_id = uuid.uuid4()
        area = areas[number % len(areas)] if number % 2 else None
        rows[RegisterOwnList].append(
            {
                "id": list_id,
                "account_id": account.id,
                "name": f"Liste {number + 1}",
                "area_id": area.id if area else None,
                "area_name": area.name if area else "",
                "group_by": ListGrouping.AREA if number % 3 == 0 else None,
                "created_at": clock_now(),
            }
        )
        for position, (column_kind, field_id, label) in enumerate(
            (
                (ListColumnKind.NAME, None, ""),
                (ListColumnKind.MOBILE, None, ""),
                (ListColumnKind.AREAS, None, ""),
                (ListColumnKind.MEMBER_YEARS, None, ""),
                (ListColumnKind.FIELD, field_ids[0], REGISTER_FIELDS[0][0]),
                (ListColumnKind.BLANK, None, "Unterschrift"),
            )
        ):
            rows[RegisterOwnListColumn].append(
                {
                    "id": uuid.uuid4(),
                    "account_id": account.id,
                    "list_id": list_id,
                    "position": position,
                    "kind": column_kind,
                    "field_id": field_id,
                    "label": label,
                }
            )
    portrait = portrait_jpeg("LT", (120, 150, 190))
    moment = clock_now()
    for index in range(count):
        person_id = uuid.uuid4()
        person_ids.append(person_id)
        photo: dict[str, object] = {"photo_key": None, "photo_size_bytes": 0}
        if store is not None and index % REGISTER_PHOTO_EVERY == 0:
            key = photo_key_for(account.id, person_id, "jpg", f"{index:012x}")
            store.write_bytes(key, portrait)
            photo = {"photo_key": key, "photo_size_bytes": len(portrait)}
        start = base - timedelta(days=400 + index * 9)
        gone = index % REGISTER_LEFT_EVERY == REGISTER_LEFT_EVERY - 1
        end = start + timedelta(days=200) if gone else None
        unknown = index % REGISTER_UNKNOWN_EVERY == REGISTER_UNKNOWN_EVERY - 4
        rows[RegisterPerson].append(
            {
                "id": person_id,
                "account_id": account.id,
                "member_number": str(index + 1),
                "first_name": f"Person{index + 1}",
                "last_name": f"Lasttest{index % 50:02d}",
                "birth_date": base - timedelta(days=365 * (12 + index % 60) + index),
                "street": f"Lasttestweg {index % 90 + 1}",
                "postal_code": "00000",
                "city": "Lastdorf",
                "user_id": members[index][1].id if index < len(members) else None,
                **photo,
            }
        )
        for field_id, every, (_name, kind, options, _visibility) in zip(
            field_ids, REGISTER_FIELD_EVERY, REGISTER_FIELDS, strict=True
        ):
            if index % every == 0:
                value = {
                    FieldKind.TEXT: f"S-{index}",
                    FieldKind.CHOICE: options[index % len(options)] if options else "",
                    FieldKind.BOOL: "1" if index % 8 == 0 else "0",
                    FieldKind.NUMBER: str(index % 4 + 1),
                }[kind]
                rows[RegisterFieldValue].append(
                    {
                        "id": uuid.uuid4(),
                        "person_id": person_id,
                        "field_id": field_id,
                        "value": value,
                    }
                )
        if photo["photo_key"] and index % (2 * REGISTER_PHOTO_EVERY) == 0:
            rows[RegisterConsent].append(
                {
                    "id": uuid.uuid4(),
                    "person_id": person_id,
                    "kind": ConsentKind.PHOTO_TUTTI,
                    "granted": True,
                    "changed_at": moment,
                    "changed_by_id": None,
                }
            )
        rows[RegisterStatusPeriod].append(
            {
                "id": uuid.uuid4(),
                "person_id": person_id,
                "value_id": statuses[index % len(statuses)].id,
                "valid_from": None if unknown else start,
                "valid_to": end,
            }
        )
        if index % REGISTER_HONOUR_EVERY == 0:
            rows[RegisterPersonHonour].append(
                {
                    "id": uuid.uuid4(),
                    "account_id": account.id,
                    "person_id": person_id,
                    "honour_id": honour_ids[0],
                    "state": HonourState.AWARDED,
                    "year": base.year - 1,
                    "awarded_on": base - timedelta(days=200),
                    "occasion": "Jahreskonzert",
                }
            )
        elif index % REGISTER_HONOUR_EVERY == 7:
            rows[RegisterPersonHonour].append(
                {
                    "id": uuid.uuid4(),
                    "account_id": account.id,
                    "person_id": person_id,
                    "honour_id": honour_ids[-1],
                    "state": HonourState.PLANNED,
                    "year": base.year,
                }
            )
        elif index % REGISTER_HONOUR_EVERY == 11:
            # The honour of the honorary membership without the status (#1441)
            rows[RegisterPersonHonour].append(
                {
                    "id": uuid.uuid4(),
                    "account_id": account.id,
                    "person_id": person_id,
                    "honour_id": honour_ids[-2],
                    "state": HonourState.PLANNED,
                    "year": base.year,
                }
            )
        if not gone and index % REGISTER_QUALIFICATION_EVERY == 0:
            rows[RegisterPersonQualification].append(
                {
                    "id": uuid.uuid4(),
                    "account_id": account.id,
                    "person_id": person_id,
                    "kind_value_id": qualification_ids[index % len(qualification_ids)],
                    "obtained_on": None if unknown else base - timedelta(days=400),
                    "valid_to": base + timedelta(days=(index % 5) * 40 - 40),
                    "created_at": moment,
                    "updated_at": moment,
                }
            )
        if not gone and index % REGISTER_TEACHER_EVERY == 0:
            rows[RegisterTeacher].append(
                {
                    "person_id": person_id,
                    "account_id": account.id,
                    "instruments": "Trompete",
                    "students": 1 + index % 8,
                    "updated_at": moment,
                }
            )
        if not gone and index % REGISTER_FEE_EVERY == 0:
            rows[RegisterPersonFee].append(
                {
                    "id": uuid.uuid4(),
                    "account_id": account.id,
                    "person_id": person_id,
                    "fee_kind_id": fee_kind_ids[index % len(fee_kind_ids)],
                    "valid_from": base.replace(month=1, day=1),
                    "exempt": index % 40 == 0,
                    "remark": "",
                    "created_at": moment,
                    "updated_at": moment,
                }
            )
            if index % 3 == 0:
                rows[RegisterBankAccount].append(
                    {
                        "person_id": person_id,
                        "account_id": account.id,
                        "payment_method": PaymentMethod.TRANSFER,
                        "iban_token": "",
                        "iban_hint": "",
                        "bic": "",
                        "holder_name": "",
                        "updated_at": moment,
                    }
                )
        if gone:
            rows[RegisterStatusPeriod].append(
                {
                    "id": uuid.uuid4(),
                    "person_id": person_id,
                    "value_id": left.id,
                    "valid_from": None if unknown else end,
                    "valid_to": None,
                }
            )
        rows[RegisterAreaPeriod].append(
            {
                "id": uuid.uuid4(),
                "person_id": person_id,
                "value_id": areas[index % len(areas)].id,
                "valid_from": None if unknown else start,
                "valid_to": end,
            }
        )
        if index % 3 == 0:
            rows[RegisterFunctionPeriod].append(
                {
                    "id": uuid.uuid4(),
                    "person_id": person_id,
                    "value_id": functions[index % len(functions)].id,
                    "valid_from": start,
                    "valid_to": None if index % 2 or index == 0 else start + timedelta(days=300),
                }
            )
        if index >= len(members) and index % REGISTER_LINK_EVERY == 0 and not gone:
            # An open access link of a person without a login; only the hash exists
            rows[RegisterAccessLink].append(
                {
                    "id": uuid.uuid4(),
                    "account_id": account.id,
                    "person_id": person_id,
                    "token_hash": hashlib.sha256(f"loadtest-link-{person_id}".encode()).hexdigest(),
                    "created_at": moment,
                    "expires_at": moment + timedelta(days=14),
                }
            )
        if index % REGISTER_CONSENT_EVERY == 0:
            rows[RegisterConsent].append(
                {
                    "id": uuid.uuid4(),
                    "person_id": person_id,
                    "kind": ConsentKind.BIRTHDAY,
                    "granted": True,
                    "changed_at": moment,
                    "changed_by_id": members[index][1].id if index < len(members) else None,
                }
            )
        if index < len(members) and index % REGISTER_NOTICE_EVERY == 0:
            rows[RegisterChangeNotice].append(
                {
                    "id": uuid.uuid4(),
                    "account_id": account.id,
                    "person_id": person_id,
                    "part": ChangeGroup.ADDRESS,
                    "changed_at": moment,
                    "changed_by_id": members[index][1].id,
                }
            )
        for rank in (1, 2) if index % 4 == 0 else (1,):
            rows[RegisterInstrument].append(
                {
                    "id": uuid.uuid4(),
                    "person_id": person_id,
                    "instrument_id": instruments[(index + rank) % len(instruments)].id,
                    "rank": rank,
                }
            )
        for position, (kind, sharing) in enumerate(REGISTER_CONTACTS):
            rows[RegisterContact].append(
                {
                    "id": uuid.uuid4(),
                    "person_id": person_id,
                    "kind": kind,
                    "scope": ContactScope.PRIVATE,
                    "value": f"person{index + 1}@lasttest.example"
                    if kind == ContactKind.EMAIL
                    else f"0555 {index:05d}{position}",
                    "sharing": sharing,
                    "position": position,
                }
            )
    parent_kind = relation_kinds.get("Erziehungsberechtigte(r)")
    spouse_kind = relation_kinds.get("Ehepartner(in)/Lebenspartner(in)")
    for index in range(len(members), count):
        if (
            members
            and parent_kind is not None
            and index % 60 < REGISTER_MINOR_YEARS
            and index % 2 == 0
        ):
            # A login member of the group is parent of the minor without a login
            rows[RegisterRelation].append(
                {
                    "id": uuid.uuid4(),
                    "account_id": account.id,
                    "person_a_id": person_ids[(index // 60) % len(members)],
                    "kind_value_id": parent_kind.id,
                    "person_b_id": person_ids[index],
                    "created_at": moment,
                    "created_by_id": None,
                }
            )
        if (
            spouse_kind is not None
            and index % REGISTER_SPOUSE_EVERY == 0
            and index % 60 >= REGISTER_MINOR_YEARS
            and index + 1 < count
        ):
            rows[RegisterRelation].append(
                {
                    "id": uuid.uuid4(),
                    "account_id": account.id,
                    "person_a_id": person_ids[index],
                    "kind_value_id": spouse_kind.id,
                    "person_b_id": person_ids[index + 1],
                    "created_at": moment,
                    "created_by_id": None,
                }
            )
    for model, model_rows in rows.items():
        if model_rows:
            db.execute(insert(model), model_rows)
    _seed_register_roles(db, group, account, functions, members, bool(count))
    _link_helpers_to_register(db, group, account)
    _lend_to_register_person(db, group, account)
    if count and members:
        _seed_fee_runs(db, group, members[0], fee_kind_ids)


def _seed_fee_runs(
    db: Session, group: Group, member: tuple[Membership, User], kind_ids: list[uuid.UUID]
) -> None:
    """Charges the first fee kind of the year and prepares a run for the others (#720).

    The run is closed through the service, every second charge is paid and a few are waived
    (#1225). The draft makes its page
    compute the preview from all people with one of the other fees. There is no key for the bank
    data, so nobody is debited.

    :param db: Database session, the caller commits.
    :param group: The group, its account holds the card index.
    :param member: Membership and user who makes the runs.
    :param kind_ids: The fee kinds.
    """
    membership, user = member
    ctx = GroupContext(group, user, membership, frozenset({READ, FEES}))
    settings, base = settings_of(db), today()
    runs = [
        fee_runs.create_run(
            db,
            ctx,
            fee_runs.RunFields(
                title=title,
                due_to=base,
                collect_on=fee_preview.earliest_collection(),
                kind_ids=kinds,
            ),
        )
        for title, kinds in (("Beiträge", kind_ids[:1]), ("Beiträge, Rest", kind_ids[1:]))
    ]
    preview = fee_preview.build(db, settings, runs[0])
    if not preview.positions:
        return
    fee_runs.close_run(db, settings, ctx, runs[0].id, preview.fingerprint)
    charges, _total, _amount = fee_charges.list_charges(db, group.account_id)
    for charge in charges[::2]:
        charge.status, charge.to_collect = FeeChargeStatus.PAID, False
        charge.paid_on, charge.paid_via = base, PaymentMethod.TRANSFER
    for charge in charges[1::20]:
        charge.status, charge.to_collect = FeeChargeStatus.WAIVED, False
        charge.waived_on, charge.waive_reason = base, "Beschluss des Vorstands"
    db.flush()


def _lend_to_register_person(db: Session, group: Group, account: Account) -> None:
    """Lends one free score set to the first register person without a login (#721).

    Without random numbers, so no other data changes; nothing happens without a free score set or
    a person.

    :param db: Database session, the caller commits.
    :param group: The group.
    :param account: Its account, owner of the register.
    """
    db.flush()
    child = db.scalars(
        select(RegisterPerson)
        .where(RegisterPerson.account_id == account.id, RegisterPerson.user_id.is_(None))
        .order_by(RegisterPerson.member_number)
    ).first()
    lent = select(Loan.object_id).where(Loan.kind == SCORE_SET_KIND, Loan.returned_on.is_(None))
    free = db.scalars(
        select(ScoreSet.id)
        .where(ScoreSet.group_id == group.id, ScoreSet.id.not_in(lent))
        .order_by(ScoreSet.id)
    ).first()
    if child is None or free is None:
        return
    record_loan(
        db,
        group_id=group.id,
        kind=SCORE_SET_KIND,
        object_id=free,
        recipient=f"{child.first_name} {child.last_name}".strip(),
        membership_id=None,
        register_person_id=child.id,
        issued_on=today() - timedelta(days=3),
        due_on=today() + timedelta(days=25),
    )


# Every n-th helper of the card index is linked to a person of the register (#721)
HELPER_REGISTER_EVERY = 5


def _link_helpers_to_register(db: Session, group: Group, account: Account) -> None:
    """Links every ``HELPER_REGISTER_EVERY``-th helper of the group to a register person (#721).

    The card index of helpers is written before the register, so the link follows here; the
    helper keeps its stored name, the pages show the register's.

    :param db: Database session, the caller commits.
    :param group: The group.
    :param account: Its account, owner of the register.
    """
    helpers = list(
        db.scalars(
            select(PlanningPerson.id)
            .where(PlanningPerson.group_id == group.id)
            .order_by(PlanningPerson.last_name, PlanningPerson.first_name, PlanningPerson.id)
        )
    )[::HELPER_REGISTER_EVERY]
    targets = list(
        db.scalars(
            select(RegisterPerson.id)
            .where(RegisterPerson.account_id == account.id)
            .order_by(RegisterPerson.member_number)
            .limit(len(helpers))
        )
    )
    for helper_id, register_id in zip(helpers, targets, strict=False):
        db.execute(
            update(PlanningPerson)
            .where(PlanningPerson.id == helper_id)
            .values(register_person_id=register_id)
        )


def _seed_register_roles(
    db: Session,
    group: Group,
    account: Account,
    functions: list[RegisterValue],
    members: list[tuple[Membership, User]],
    wanted: bool,
) -> None:
    """Lets some functions give a role, so the role sync of the card index runs (#714).

    The areas belong to the group, two functions point at a role of it, and the linked people
    whose area still runs become register members; the sync then adds the roles of their running
    functions. People who have left keep their membership by hand, so the load users stay.

    :param db: Database session, the caller commits.
    :param group: The group, its account holds the card index.
    :param account: The account of the group.
    :param functions: The function values of the card index.
    :param members: Memberships and users of the group, linked to the first people.
    :param wanted: ``False`` when the card index is empty, nothing to do.
    """
    if not wanted or len(functions) < 2:
        return
    db.execute(
        update(RegisterValue)
        .where(RegisterValue.account_id == account.id, RegisterValue.kind == ValueKind.AREA)
        .values(group_id=group.id)
    )
    # Two different functions (the list holds at least two) give a role each, so neither
    # assignment overwrites the other
    functions[0].role_id = standard_role(db, group.id, "inventar").id
    functions[1].role_id = standard_role(db, group.id, Role.EDITOR).id
    db.flush()
    for index, (membership, _user) in enumerate(members):
        if index % REGISTER_LEFT_EVERY == REGISTER_LEFT_EVERY - 1:
            continue
        membership.source = MembershipSource.REGISTER
    db.flush()
    people = db.scalars(
        select(RegisterPerson).where(
            RegisterPerson.account_id == account.id,
            RegisterPerson.user_id.in_([user.id for _membership, user in members]),
        )
    )
    for person in people:
        sync_person(db, person)


def seed_calendar_feeds(db: Session, users: list[User]) -> None:
    """Gives users a calendar subscription with every kind of every module (#604).

    :param db: Database session.
    :param users: The users, a user with a feed already (two groups) keeps it.
    """
    kinds = [kind.key for module in MODULES for kind in module.calendar_kinds]
    for user in users:
        if db.scalar(select(CalendarFeed.id).where(CalendarFeed.user_id == user.id)):
            continue
        db.add(
            CalendarFeed(
                user_id=user.id,
                token_hash=hash_token(loadtest_calendar_token(user.id)),
                kinds=kinds,
            )
        )


def seed_damage_reports(db: Session, group: Group, rng: random.Random) -> None:
    """Lets members report damage or loss of part of the items issued to them, still open (#425).

    :param db: Database session, the caller commits.
    :param group: The new group, after its issues.
    :param rng: Random numbers of this group.
    """
    db.flush()
    rows = db.execute(
        select(Loan, InventoryItem, Membership)
        .join(InventoryItem, InventoryItem.id == Loan.object_id)
        .join(Membership, Membership.id == Loan.recipient_membership_id)
        .where(
            Loan.group_id == group.id,
            Loan.kind == ITEM_LOAN_KIND,
            Loan.returned_on.is_(None),
            Loan.recipient_kind == RecipientKind.MEMBER,
        )
        .order_by(Loan.issued_on, Loan.object_id)
    ).all()
    for index, (loan, item, membership) in enumerate(rows):
        if index % REPORT_EVERY:
            continue
        kind = ReportKind.LOSS if rng.random() < LOSS_SHARE else ReportKind.DAMAGE
        reported_on = loan.issued_on + timedelta(days=rng.randint(0, 30))
        create_record(
            db,
            item,
            MaintenanceValues(
                kind=MaintenanceKind.REPAIR,
                status=MaintenanceStatus.OPEN,
                description=rng.choice(REPORT_TEXTS),
                reported_on=min(reported_on, today()),
            ),
            report=Report(kind, membership),
        )


def seed_confirmations(
    db: Session, group: Group, members: list[tuple[Membership, User]], rng: random.Random
) -> None:
    """Issues a few items to the Inventarwart and confirms part of all issues to members (#421).

    :param db: Database session, the caller commits.
    :param group: The new group, after its inventory and terms.
    :param members: Members with their users; member 1 is the Inventarwart.
    :param rng: Random numbers of this group.
    """
    db.flush()
    if len(members) > 1:
        lent = select(Loan.object_id).where(
            Loan.group_id == group.id, Loan.kind == ITEM_LOAN_KIND, Loan.returned_on.is_(None)
        )
        free = db.scalars(
            select(InventoryItem.id)
            .where(
                InventoryItem.group_id == group.id,
                InventoryItem.area.in_(("instrument", "clothing")),
                InventoryItem.id.not_in(lent),
            )
            .order_by(InventoryItem.number)
            .limit(KEEPER_ITEMS)
        ).all()
        membership, user = members[1]
        for item_id in free:
            issued_on = today() - timedelta(days=rng.randint(1, 30))
            record_loan(
                db,
                group_id=group.id,
                kind=ITEM_LOAN_KIND,
                object_id=item_id,
                recipient=user.display_name,
                membership_id=membership.id,
                issued_on=issued_on,
                # Agreed return like every other issue, the charts count what falls due
                due_on=issued_on + timedelta(days=ISSUE_DAYS),
            )
        db.flush()
    loans = db.scalars(
        select(Loan)
        .where(
            Loan.group_id == group.id,
            Loan.kind == ITEM_LOAN_KIND,
            Loan.returned_on.is_(None),
            Loan.recipient_kind == RecipientKind.MEMBER,
        )
        .order_by(Loan.issued_on, Loan.object_id)
    ).all()
    terms = terms_by_object(db, group, LOAN_KIND, [loan.object_id for loan in loans])
    for loan in loans:
        if rng.random() < CONFIRMED_SHARE:
            record_confirmation(db, loan, terms.get(loan.object_id))


def seed_returns(
    db: Session,
    group: Group,
    count: int,
    members: list[tuple[Membership, User]],
    rng: random.Random,
) -> None:
    """Records handovers of two single items that are back already, for the receipt (#423).

    Each goes from the Inventarwart (member 1) to a member and comes back to him on one day, the
    first item with a state at return. Only items that are not issued are taken.

    :param db: Database session, the caller commits.
    :param group: The group, after its inventory.
    :param count: Number of handovers.
    :param members: Members with their users, member 1 is the Inventarwart.
    :param rng: Random numbers of this group.
    """
    db.flush()
    issued = select(Loan.object_id).where(Loan.group_id == group.id, Loan.returned_on.is_(None))
    free = list(
        db.scalars(
            select(InventoryItem.id)
            .where(
                InventoryItem.group_id == group.id,
                InventoryItem.area.in_(("instrument", "clothing")),
                InventoryItem.id.not_in(issued),
            )
            .order_by(InventoryItem.number)
        )
    )
    keeper = members[1 % len(members)][1]
    for number in range(min(count, len(free) // RETURNED_ITEMS)):
        membership, user = rng.choice(members)
        issued_on = today() - timedelta(days=rng.randint(RETURNED_DAYS + 1, 300))
        returned_on = issued_on + timedelta(days=RETURNED_DAYS)
        start = number * RETURNED_ITEMS
        for position, item_id in enumerate(free[start : start + RETURNED_ITEMS]):
            loan = record_loan(
                db,
                group_id=group.id,
                kind=ITEM_LOAN_KIND,
                object_id=item_id,
                recipient=user.display_name,
                membership_id=membership.id,
                issued_on=issued_on,
                due_on=returned_on,
                returned_on=returned_on,
                condition_in=ItemCondition.USED if position == 0 else None,
                user_id=keeper.id,
            )
            loan.condition_out = ItemCondition.GOOD


def seed_outside_loans(db: Session, group: Group, members: list[tuple[Membership, User]]) -> None:
    """Issues a few items to recipients without an account, by name and contact (#433).

    Only items that were never lent are taken, from the end of the list.

    :param db: Database session, the caller commits.
    :param group: The group, after its inventory and returns.
    :param members: Members with their users, member 1 is the Inventarwart who issues.
    """
    db.flush()
    # Items lent before, also returned ones, keep their history as the other steps left it
    lent = select(Loan.object_id).where(Loan.group_id == group.id)
    free = list(
        db.scalars(
            select(InventoryItem.id)
            .where(
                InventoryItem.group_id == group.id,
                InventoryItem.area.in_(("instrument", "clothing")),
                InventoryItem.id.not_in(lent),
            )
            .order_by(InventoryItem.number.desc())
            .limit(OUTSIDE_ITEMS * len(OUTSIDE_RECIPIENTS))
        )
    )
    keeper = members[1 % len(members)][1]
    issued_on = today() - timedelta(days=10)
    for number, (name, contact) in enumerate(OUTSIDE_RECIPIENTS):
        for item_id in free[number * OUTSIDE_ITEMS : (number + 1) * OUTSIDE_ITEMS]:
            record_loan(
                db,
                group_id=group.id,
                kind=ITEM_LOAN_KIND,
                object_id=item_id,
                recipient=name,
                membership_id=None,
                issued_on=issued_on,
                due_on=issued_on + timedelta(days=RETURNED_DAYS),
                user_id=keeper.id,
                contact=contact,
            )


# Categories of the repertoire folder; a typical folder has a few of them
REPERTOIRE_CATEGORIES = ("Unterhaltung", "Marschbuch", "Kirchennoten")


def seed_repertoire(
    db: Session, group: Group, score_sets: list[ScoreSet], count: int, rng: random.Random
) -> Setlist:
    """Creates an alphabetical repertoire folder with its pieces spread over a few categories.

    :param db: Database session, the caller commits.
    :param group: Group of the folder.
    :param score_sets: Score sets of the group with their pieces.
    :param count: Number of pieces, at most the number of score sets.
    :param rng: Random numbers of the seed.
    :return: The folder.
    """
    chosen = rng.sample(score_sets, min(count, len(score_sets)))
    folder = Setlist(
        group_id=group.id,
        name="Mappe",
        kind=SetlistKind.REPERTOIRE,
        sort_mode=SetlistSortMode.ALPHABETICAL,
    )
    per_category = -(-len(chosen) // len(REPERTOIRE_CATEGORIES))
    lines: list[SetlistEntry] = []
    for index, category in enumerate(REPERTOIRE_CATEGORIES):
        block = sorted(
            chosen[index * per_category : (index + 1) * per_category],
            key=lambda score_set: piece_key(score_set.piece, score_set.id),
        )
        lines.append(SetlistEntry(kind=SetlistEntryKind.HEADING, text=category))
        lines.extend(
            SetlistEntry(kind=SetlistEntryKind.PIECE, score_set_id=score_set.id)
            for score_set in block
        )
    for position, line in enumerate(lines):
        line.group_id = group.id
        line.position = position
    folder.entries = lines
    db.add(folder)
    return folder


def seed_part_requests(
    db: Session,
    group: Group,
    count: int,
    score_sets: list[ScoreSet],
    members: list[tuple[Membership, User]],
) -> None:
    """Writes requests for printed parts in bulk (#1467), a third of them still to be done.

    Nobody waits twice for the same part: the pairs of member and score set never repeat within
    ``members`` times ``score_sets`` rows. No history, like the other bulk seeds here.

    :param db: Database session, the caller commits.
    :param group: The group.
    :param count: Requests to write.
    :param score_sets: The score sets of the group.
    :param members: The members of the group.
    """
    db.flush()
    playing = dict(
        db.execute(
            select(MemberInstrument.membership_id, MemberInstrument.instrument_id).where(
                MemberInstrument.membership_id.in_([each.id for each, _user in members])
            )
        ).all()
    )
    reasons, moment, rows = list(PartRequestReason), clock_now(), []
    states = (
        PartRequestStatus.OPEN,
        PartRequestStatus.HANDED_OVER,
        PartRequestStatus.HANDED_OVER,
        PartRequestStatus.READY,
        PartRequestStatus.HANDED_OVER,
        PartRequestStatus.DECLINED,
    )
    for number in range(min(count, len(members) * len(score_sets))):
        membership, user = members[number % len(members)]
        score_set = score_sets[(number // len(members) + number % len(members)) % len(score_sets)]
        status = states[number % len(states)]
        asked = moment - timedelta(days=number % 300, minutes=number)
        rows.append(
            {
                "id": uuid.uuid4(),
                "group_id": group.id,
                "membership_id": membership.id,
                "person_name": user.display_name,
                "score_set_id": score_set.id,
                "title": score_set.piece.title,
                "instrument_id": playing.get(membership.id),
                "reason": reasons[number % len(reasons)],
                "note": "Beim Auftritt verloren" if number % 4 == 0 else None,
                "status": status,
                "answer": "Nicht mehr im Bestand" if status == PartRequestStatus.DECLINED else None,
                "created_by_id": user.id,
                "created_at": asked,
                "status_at": asked,
            }
        )
    if rows:
        db.execute(insert(PartRequest), rows)


def seed_setlist_templates(
    db: Session, group: Group, setlists: list[Setlist], folder: Setlist | None, count: int
) -> None:
    """Saves templates from the first setlists and the folder and copies the first setlist (#854).

    Built directly from the entries in memory, as ``save_as_template`` would, but without
    loading them again. The copy announces its origin like ``copy_setlist``, so the history of
    the new setlist names the original.

    :param db: Database session, the caller commits.
    :param group: The group.
    :param setlists: Setlists of the group in order, entries in memory.
    :param folder: The repertoire folder, ``None`` for none.
    :param count: Setlist templates, at most the number of setlists.
    """
    sources = [(f"Vorlage {index + 1}", setlist) for index, setlist in enumerate(setlists[:count])]
    if folder is not None:
        sources.append(("Mappenvorlage", folder))
    for name, source in sources:
        template = SetlistTemplate(group_id=group.id, kind=source.kind, name=name)
        template.entries = [
            SetlistTemplateEntry(
                group_id=group.id,
                position=position,
                kind=entry.kind,
                score_set_id=entry.score_set_id,
                title=entry.score_set.piece.title if entry.score_set else None,
                text=entry.text,
            )
            for position, entry in enumerate(source.entries)
        ]
        db.add(template)
    if setlists:
        original = setlists[0]
        copy = Setlist(
            group_id=group.id,
            name=f"Kopie von {original.name}",
            event_date=original.event_date + timedelta(weeks=52),
            location=original.location,
            kind=SetlistKind.EVENT,
            type=original.type,
        )
        copy.entries = [
            SetlistEntry(
                group_id=group.id,
                position=position,
                kind=entry.kind,
                score_set_id=entry.score_set_id,
                text=entry.text,
            )
            for position, entry in enumerate(original.entries)
        ]
        note_origin(db, copy, ORIGIN_COPY, original.name)
        db.add(copy)


# Name of the clothing parts only Locust issues, several at once (#435)
RESERVED_NAME = "Reserveweste"


def seed_reserved(db: Session, group: Group, count: int) -> None:
    """Creates the clothing parts that only Locust issues and takes back (#435).

    Items of their own, so the issue of several at once changes none of the loans the other
    users read, and the rest of the seed stays as it was.

    :param db: Database session, the caller commits.
    :param group: The group, after everything else.
    :param count: How many, ``SeedSize.reserved``.
    """
    for _ in range(count):
        create_item(
            db,
            group,
            "clothing",
            counted=False,
            # Sizes outside a list are added to it, never refused (#485)
            extend_lists=True,
            values=ItemValues(
                name=RESERVED_NAME, unit="Stück", details={"size": SIZES[0], "cut": CUTS[0]}
            ),
        )


STOCK_NAME = "Lasttest-Krawatte"
# Units of every stock, and the units each of the first members has out of it
STOCK_UNITS = 50
STOCK_LOANS = (3, 2, 1)


def seed_stocks(
    db: Session, group: Group, count: int, members: list[tuple[Membership, User]]
) -> None:
    """Creates stocks of ties that are partly out to members, several loans each (#483).

    The free units stay far above what Locust issues at once, so its issues do not fail.

    :param db: Database session, the caller commits.
    :param group: The group, after everything else.
    :param count: How many stocks, ``SeedSize.stocks``.
    :param members: Members with their users, the recipients of the units out.
    """
    issued_on = date(2026, 10, 1)
    for _ in range(count):
        item = create_item(
            db,
            group,
            "clothing",
            counted=False,
            # Sizes outside a list are added to it, never refused (#485)
            extend_lists=True,
            values=ItemValues(
                name=STOCK_NAME,
                quantity=STOCK_UNITS,
                unit="Stück",
                details={"size": SIZES[0], "cut": "Unisex"},
            ),
        )
        for (membership, user), units in zip(members, STOCK_LOANS, strict=False):
            record_loan(
                db,
                group_id=group.id,
                kind=ITEM_LOAN_KIND,
                object_id=item.id,
                recipient=user.display_name,
                membership_id=membership.id,
                issued_on=issued_on,
                due_on=issued_on + timedelta(days=ISSUE_DAYS),
                quantity=units,
                stock=True,
            )


def stock_items(db: Session, group: Group) -> list[uuid.UUID]:
    """Lists the stocks Locust issues single units of (#483).

    :param db: Database session.
    :param group: The group, after the whole seed.
    :return: Ids of the stocks, by inventory number.
    """
    return list(
        db.scalars(
            select(InventoryItem.id)
            .where(InventoryItem.group_id == group.id, InventoryItem.name == STOCK_NAME)
            .order_by(InventoryItem.number)
        )
    )


def reserved_items(db: Session, group: Group, count: int) -> list[uuid.UUID]:
    """Lists the clothing parts only Locust issues, several at once, and takes back (#435).

    :param db: Database session.
    :param group: The group, after the whole seed.
    :param count: How many, ``SeedSize.reserved``.
    :return: Ids of the items, fewer when the group has not that many.
    """
    if count < 1:
        return []
    lent = select(Loan.object_id).where(Loan.kind == ITEM_LOAN_KIND)
    return list(
        db.scalars(
            select(InventoryItem.id)
            .where(
                InventoryItem.group_id == group.id,
                InventoryItem.name == RESERVED_NAME,
                InventoryItem.retired_on.is_(None),
                InventoryItem.id.not_in(lent),
            )
            .order_by(InventoryItem.number)
            .limit(count)
        )
    )


# Work packages of every load-test project
PROJECT_PACKAGES = ("Vorbereitung", "Durchführung", "Nachbereitung")
# Review of the closed project (#449), headings and paragraphs as the app writes them
PROJECT_REVIEW = "# Was gut lief\nAufbau.\n\n# Was wir ändern\nFrüher bestellen."
# Every n-th task carries a note of its responsible member (#444), so lists read notes too
TASK_NOTE_EVERY = 4


def _project_status(number: int, count: int) -> str:
    """Picks the status of a load-test project so several groups of statuses show up (#645).

    The last of several is done, the first of three or more runs, and with four or more the
    second to last is a draft. The draft is a later project, not the second, so the calendar feed
    (``EVENT_STATUSES`` leaves drafts out) still gets most of the events.

    :param number: Position of the project in its group, from 0.
    :param count: Projects of the group.
    :return: The status value.
    """
    if count < 2:
        return "planning"
    if number == count - 1:
        return "done"
    if count > 2 and number == 0:
        return "running"
    if count > 3 and number == count - 2:
        return "draft"
    return "planning"


def seed_projects(
    db: Session,
    group: Group,
    count: int,
    task_count: int,
    members: list[tuple[Membership, User]],
    checklist_items: int = 0,
) -> None:
    """Writes planning projects with packages, tasks, milestones and checklists in bulk (#442).

    Bulk inserts skip the mapper events, so the rows keep change number 0 and write no history
    besides the notes; the load test reads them, it does not sync them. The tasks go round the
    members, so every member finds open tasks under "Meine Aufgaben" (#444), and every
    ``TASK_NOTE_EVERY``-th task carries a note of its member.

    :param db: Database session, the caller commits.
    :param group: The group.
    :param count: Projects of the group.
    :param task_count: Tasks per project.
    :param members: Memberships and users of the group, the responsible people.
    :param checklist_items: Items of each of the two checklists per project (#447), 0 for none.
    """
    start = today()
    projects, packages, tasks, milestones, notes = [], [], [], [], []
    waits: list[tuple[uuid.UUID, int]] = []
    dependencies: list[dict] = []
    checklists: list[dict] = []
    checklist_entries: list[dict] = []
    for number in range(count):
        project_id = uuid.uuid4()
        event_day = start + timedelta(days=30 + 60 * number)
        closed = count > 1 and number == count - 1
        projects.append(
            {
                "id": project_id,
                "group_id": group.id,
                "name": f"Veranstaltung {number + 1}",
                "kind": "event",
                # Mixed statuses for the status filter and colors (#645), see _project_status
                "status": _project_status(number, count),
                "closed_on": start - timedelta(days=1) if closed else None,
                # The closed one has a review (#449), the page of a closed project shows it
                "review": PROJECT_REVIEW if closed else None,
                "starts_on": event_day - timedelta(days=90),
                "event_starts_on": event_day,
                # Three festival days, like the shift plan (#541, #623)
                "event_ends_on": event_day + timedelta(days=2),
                "lead_membership_id": members[0][0].id if members else None,
                "lead_name": members[0][1].display_name if members else None,
            }
        )
        package_ids = [uuid.uuid4() for _ in PROJECT_PACKAGES]
        for position, (package_id, name) in enumerate(
            zip(package_ids, PROJECT_PACKAGES, strict=True)
        ):
            packages.append(
                {
                    "id": package_id,
                    "group_id": group.id,
                    "project_id": project_id,
                    "name": name,
                    "position": position,
                }
            )
            milestone_id = uuid.uuid4()
            # The first milestone lies in the past, reached in every other project and overdue in
            # the rest (#445), so the page shows every state
            first = position == 0
            milestones.append(
                {
                    "id": milestone_id,
                    "group_id": group.id,
                    "project_id": project_id,
                    "package_id": package_id,
                    "name": f"{name} abgeschlossen",
                    "due_on": start - timedelta(days=5)
                    if first
                    else event_day + timedelta(days=7 * (position - 1)),
                    "reached_on": start - timedelta(days=4) if first and number % 2 == 0 else None,
                }
            )
            waits.append((milestone_id, position))
        for index in range(task_count):
            membership, user = members[index % len(members)] if members else (None, None)
            task_id = uuid.uuid4()
            if index % TASK_NOTE_EVERY == 0:
                notes.append(
                    {
                        "id": uuid.uuid4(),
                        "group_id": group.id,
                        "kind": TASK_KIND,
                        "object_id": task_id,
                        "event": "note",
                        "occurred_at": utc_now(),
                        "actor_id": user.id if user else None,
                        "actor_name": user.display_name if user else None,
                        "data": {},
                        "note": f"Stand zu Aufgabe {index + 1}: Angebot angefragt.",
                    }
                )
            tasks.append(
                {
                    "id": task_id,
                    "group_id": group.id,
                    "project_id": project_id,
                    "package_id": package_ids[index % len(package_ids)],
                    "title": f"Aufgabe {index + 1}",
                    "position": index,
                    "assignee_membership_id": membership.id if membership else None,
                    "assignee_name": user.display_name if user else f"Helfer {index + 1}",
                    # A first day one to three weeks before, so the schedule (#446) draws bars
                    "starts_on": event_day - timedelta(days=task_count - index + 7 + index % 15),
                    "due_on": event_day - timedelta(days=task_count - index),
                    "status": ("open", "in_progress", "done")[index % 3],
                    "priority": "normal",
                    # Finished tasks spread over the last year, so the chart of finished tasks per
                    # month (#450) has a column in every month
                    "completed_at": utc_now() - timedelta(days=(index * 7) % 365)
                    if index % 3 == 2
                    else None,
                }
            )
        # Each milestone waits for the first task of its package, tasks go round the packages
        task_ids = [row["id"] for row in tasks[len(tasks) - task_count :]]
        dependencies.extend(
            {
                "id": uuid.uuid4(),
                "group_id": group.id,
                "milestone_id": milestone_id,
                "predecessor_task_id": task_ids[position],
            }
            for milestone_id, position in waits
            if position < len(task_ids)
        )
        waits.clear()
        if checklist_items:
            lists, entries = _checklist_rows(
                group, project_id, package_ids[0], checklist_items, members
            )
            checklists.extend(lists)
            checklist_entries.extend(entries)
    for table, rows in (
        (PlanningProject, projects),
        (PlanningPackage, packages),
        (PlanningTask, tasks),
        (PlanningMilestone, milestones),
        (PlanningDependency, dependencies),
        (PlanningChecklist, checklists),
        (PlanningChecklistItem, checklist_entries),
        (ObjectEvent, notes),
    ):
        if rows:
            db.execute(insert(table), rows)


# Functions the members stand for in the load-test templates (#448), round the members
TEMPLATE_ROLES = ("Vorsitz", "Kassier", "Getränkewart", "Schriftführung")


def seed_templates(db: Session, group: Group, count: int) -> None:
    """Saves projects of the group as templates, going round the projects (#448).

    Saving goes through the service, so the functions land in the projects as well and the
    preview of a template suggests their members. The first project is marked as made from the
    first template, so its page shows the origin.

    :param db: Database session, the caller commits.
    :param group: The group, after its projects.
    :param count: Templates of the group.
    """
    projects = list(
        db.scalars(
            select(PlanningProject)
            .where(PlanningProject.group_id == group.id)
            .order_by(PlanningProject.name)
        )
    )
    if not projects:
        return
    for number in range(count):
        project = projects[number % len(projects)]
        roles = {
            key: TEMPLATE_ROLES[index % len(TEMPLATE_ROLES)]
            for index, (key, _name, _role) in enumerate(people_of(read_project(db, project)))
        }
        template = save_as_template(
            db, group, project, f"Vorlage {number + 1}", roles, lead_role="Vorsitz", write_back=True
        )
        if number == 0:
            projects[0].origin_template_id = template.id
    db.flush()


# Contacts linked to each project (#449), as many as a festival has suppliers and offices
CONTACTS_PER_PROJECT = 5
CONTACT_ROLES = ("Getränke", "Zelt", "Genehmigung", "Bühne", "Grillgut")


def seed_project_records(
    db: Session,
    store: FileStore,
    group: Group,
    size: SeedSize,
    members: list[tuple[Membership, User]],
    pdf: bytes,
) -> None:
    """Writes notes, documents, contacts and the review of the projects in bulk (#449).

    Notes go round the members and every other one hangs at a work package (the review of the
    closed project comes with ``seed_projects``). Documents are the same small PDF under a key of
    their project; the quota is reconciled after the whole seed. Contacts carry invented numbers,
    every project links the first ``CONTACTS_PER_PROJECT`` of them.

    :param db: Database session, the caller commits.
    :param store: File store for the documents.
    :param group: The group, after its projects.
    :param size: Amounts per group.
    :param members: Memberships and users of the group, the authors.
    :param pdf: Content of each document.
    """
    projects = list(
        db.scalars(
            select(PlanningProject.id)
            .where(PlanningProject.group_id == group.id)
            .order_by(PlanningProject.name)
        )
    )
    contacts = [
        {
            "id": uuid.uuid4(),
            "group_id": group.id,
            "name": f"Kontakt {index + 1}",
            "company": f"Firma {index + 1}" if index % 2 == 0 else None,
            "phone": f"0123 {index:06d}",
            "email": f"kontakt{index + 1}@lasttest.example",
        }
        for index in range(size.contacts)
    ]
    notes, links, documents = [], [], []
    for project_id in projects:
        packages = list(
            db.scalars(
                select(PlanningPackage.id)
                .where(PlanningPackage.project_id == project_id)
                .order_by(PlanningPackage.position)
            )
        )
        for index in range(size.notes):
            user = members[index % len(members)][1] if members else None
            notes.append(
                {
                    "id": uuid.uuid4(),
                    "group_id": group.id,
                    "project_id": project_id,
                    "package_id": packages[index % len(packages)]
                    if packages and index % 2
                    else None,
                    "title": f"Besprechung {index + 1}",
                    "body": "# Beschlüsse\nTermin steht.\n\n# Offen\nWer bringt das Zelt?",
                    "noted_on": today() - timedelta(days=index),
                    "author_id": user.id if user else None,
                    "author_name": user.display_name if user else None,
                }
            )
        for index in range(size.documents):
            stored_name = f"{uuid.uuid4().hex}.pdf"
            store.write_bytes(planning_file_key(group.id, project_id, stored_name), pdf)
            documents.append(
                {
                    "id": uuid.uuid4(),
                    "group_id": group.id,
                    "project_id": project_id,
                    "kind": "document",
                    "title": f"Angebot {index + 1}",
                    "filename": f"angebot-{index + 1}.pdf",
                    "stored_name": stored_name,
                    "content_type": "application/pdf",
                    "size_bytes": len(pdf),
                    "sha256": hashlib.sha256(pdf).hexdigest(),
                }
            )
        links.extend(
            {
                "id": uuid.uuid4(),
                "group_id": group.id,
                "project_id": project_id,
                "contact_id": contact["id"],
                "role": CONTACT_ROLES[index % len(CONTACT_ROLES)],
            }
            for index, contact in enumerate(contacts[:CONTACTS_PER_PROJECT])
        )
    for table, rows in (
        (PlanningContact, contacts),
        (PlanningNote, notes),
        (PlanningAttachment, documents),
        (PlanningContactLink, links),
    ):
        if rows:
            db.execute(insert(table), rows)


# Share of the card index every project asks (#542): one in three people
HELPER_SHARE = 3
# Circles of the card index, the preset of every group
HELPER_CIRCLES = ("Aktiv", "Passiv", "Extern")
# Answers the requests go round, so every state of the list has rows
HELPER_ANSWERS = ("open", "asked", "yes", "yes", "no")


def seed_helpers(
    db: Session, group: Group, count: int, members: list[tuple[Membership, User]]
) -> None:
    """Writes the card index of helpers and the request lists of the projects in bulk (#542).

    People carry invented names and numbers and go round the circles; every project asks every
    ``HELPER_SHARE``-th person, shifted per project, with answers round ``HELPER_ANSWERS`` asked
    by the members in turn. Projects in a row follow each other only through the copy of the
    demo, so the column "Vorjahr" stays empty here; it costs one query per page either way.

    :param db: Database session, the caller commits.
    :param group: The group, after its projects.
    :param count: People per group.
    :param members: Memberships and users of the group, the ones who ask.
    """
    people = [
        {
            "id": uuid.uuid4(),
            "group_id": group.id,
            "first_name": f"Helfer{index + 1}",
            "last_name": f"Lasttest{index % 50:02d}",
            "phone": f"0170 {index:07d}" if index % 3 else None,
            "email": f"helfer{index + 1}@lasttest.example" if index % 2 else None,
            "circle": HELPER_CIRCLES[index % len(HELPER_CIRCLES)],
            "affiliation": f"Register {index % 8 + 1}",
            "note": "Kann gut grillen" if index % 10 == 0 else None,
        }
        for index in range(count)
    ]
    projects = list(
        db.scalars(
            select(PlanningProject.id)
            .where(PlanningProject.group_id == group.id)
            .order_by(PlanningProject.name)
        )
    )
    requests = []
    for shift, project_id in enumerate(projects):
        for index, person in enumerate(people[shift % HELPER_SHARE :: HELPER_SHARE]):
            answer = HELPER_ANSWERS[index % len(HELPER_ANSWERS)]
            membership, user = members[index % len(members)] if members else (None, None)
            asked = answer != "open"
            requests.append(
                {
                    "id": uuid.uuid4(),
                    "group_id": group.id,
                    "project_id": project_id,
                    "person_id": person["id"],
                    "status": answer,
                    "requested_by_membership_id": membership.id if asked and membership else None,
                    "requested_by_name": user.display_name if asked and user else None,
                    "requested_on": today() - timedelta(days=index % 30) if asked else None,
                    "shifts": 2 if answer == "yes" else None,
                }
            )
    for table, rows in ((PlanningPerson, people), (PlanningRequest, requests)):
        if rows:
            db.execute(insert(table), rows)


# Days of each shift plan (#541): set-up, three festival days, tear-down
SHIFT_DAYS = (
    ("setup", -1),
    ("event", 0),
    ("event", 1),
    ("event", 2),
    ("teardown", 3),
)
# Areas of each shift plan, as columns
SHIFT_AREAS = ("Kasse", "Ausschank", "Grill", "Kuchen", "Spülen", "Parkplatz")
# The full festival day of the first project (#606): an extra event day two days before the first
# one (the event period starts there), twelve areas (those above and six more) and six blocks of
# two hours from noon, the last until closing; each area has a shift in every other block
FULL_DAY_OFFSET = -2
FULL_DAY_AREAS = (*SHIFT_AREAS, "Einlass", "Bühne", "Garderobe", "Weinlaube", "Info", "Pommes")
FULL_DAY_BLOCKS = 6


def seed_shifts(db: Session, group: Group, count: int, full_day: int = 0) -> None:
    """Writes the shift plans of the projects in bulk (#541).

    Each project gets ``SHIFT_DAYS`` days from its event day (or today), ``SHIFT_AREAS`` areas and
    ``count`` shifts in blocks of three hours from 9:00, the last of a day "bis Schluss". Places
    are filled from the card index in turn, so people have several shifts and some overlap; every
    fourth person is "vorläufig", every seventh shift has a placeholder and every fifth keeps a
    place open. Each area has a responsible person per day, each day a first and a last. Areas
    name a place, every other one a hint, and every project gets an info sheet with own texts and
    a contact (#607). The first project gets the full day of ``full_day_rows`` on top.

    :param db: Database session, the caller commits.
    :param group: The group, after its card index.
    :param count: Shifts per project.
    :param full_day: Helpers on the full day of the first project, 0 for none.
    """
    people = list(
        db.scalars(
            select(PlanningPerson.id)
            .where(PlanningPerson.group_id == group.id)
            .order_by(PlanningPerson.last_name, PlanningPerson.first_name)
        )
    )
    projects = list(
        db.scalars(
            select(PlanningProject)
            .where(PlanningProject.group_id == group.id)
            .order_by(PlanningProject.name)
        )
    )
    if not people:
        return
    rows: dict[type, list[dict]] = {
        PlanningInfoSheet: [],
        PlanningShiftDay: [],
        PlanningShiftArea: [],
        PlanningShift: [],
        PlanningShiftAssignment: [],
        PlanningShiftRole: [],
    }
    turn = 0
    for project in projects:
        first = project.event_starts_on or today()
        base = {"group_id": group.id, "project_id": project.id}
        days = [
            {**base, "id": uuid.uuid4(), "day": first + timedelta(days=offset), "kind": kind}
            for kind, offset in SHIFT_DAYS
        ]
        # Every area names its place and every other one a hint, for the info sheets (#607)
        areas = [
            {
                **base,
                "id": uuid.uuid4(),
                "name": name,
                "position": index,
                "location": f"Stand {index + 1}",
                "hint": "Bitte zehn Minuten vorher da sein." if index % 2 == 0 else None,
            }
            for index, name in enumerate(SHIFT_AREAS)
        ]
        # Own texts and a contact, so the sheets read the project and not the defaults (#607)
        rows[PlanningInfoSheet].append(
            {
                **base,
                "intro": "Liebe(r) {vorname},\ndanke, dass du beim {fest} hilfst!",
                "closing": "Vielen Dank!\n{verein}",
                "contact_name": "Festleitung",
                "contact_phone": "0123 4567890",
            }
        )
        rows[PlanningShiftDay] += days
        rows[PlanningShiftArea] += areas
        per_day = max(count // len(days), 1)
        for number in range(count):
            day = days[min(number // per_day, len(days) - 1)]
            area = areas[number % len(areas)]
            block = (number // len(areas)) % 5
            last = block == 4
            shift_id = uuid.uuid4()
            needed = 2 + number % 3
            rows[PlanningShift].append(
                {
                    **base,
                    "id": shift_id,
                    "day_id": day["id"],
                    "area_id": area["id"],
                    "starts_at": time(9 + 3 * block),
                    "ends_at": None if last else time(12 + 3 * block),
                    "until_close": last,
                    "needed": needed,
                    "version": 0,
                }
            )
            filled = needed - 1 if number % 5 == 0 else needed
            if number % 7 == 0 and filled:
                rows[PlanningShiftAssignment].append(
                    {
                        "id": uuid.uuid4(),
                        "group_id": group.id,
                        "shift_id": shift_id,
                        "placeholder": "Gastkapelle",
                        "places": 1,
                    }
                )
                filled -= 1
            chosen: set[uuid.UUID] = set()
            for _ in range(filled):
                person_id = people[turn % len(people)]
                turn += 1
                if person_id in chosen:
                    continue
                chosen.add(person_id)
                rows[PlanningShiftAssignment].append(
                    {
                        "id": uuid.uuid4(),
                        "group_id": group.id,
                        "shift_id": shift_id,
                        "person_id": person_id,
                        "places": 1,
                        "tentative": turn % 4 == 0,
                    }
                )
        for index, day in enumerate(days):
            for area in areas:
                rows[PlanningShiftRole].append(
                    {
                        **base,
                        "id": uuid.uuid4(),
                        "day_id": day["id"],
                        "area_id": area["id"],
                        "kind": "lead",
                        "person_id": people[(index + area["position"]) % len(people)],
                    }
                )
            for kind in ("first", "last"):
                rows[PlanningShiftRole].append(
                    {
                        **base,
                        "id": uuid.uuid4(),
                        "day_id": day["id"],
                        "kind": kind,
                        "role": "Schlüssel",
                    }
                )
    if full_day and projects:
        full_day_rows(rows, group, projects[0], people, full_day)
    for table, values in rows.items():
        if values:
            db.execute(insert(table), values)


def full_day_rows(
    rows: dict[type, list[dict]],
    group: Group,
    project: PlanningProject,
    people: list[uuid.UUID],
    helpers: int,
) -> None:
    """Adds the full festival day of a project (#606) to the rows of the shift plans.

    ``FULL_DAY_AREAS`` areas (those of the project and the ones it lacks), ``FULL_DAY_BLOCKS``
    blocks; each area has a shift in every other block, and the places add up to ``helpers``,
    each filled by another person of the card index while there are enough.

    :param rows: Rows by table, extended in place.
    :param group: The group.
    :param project: The project.
    :param people: Ids of the card index.
    :param helpers: Places on the day.
    """
    base = {"group_id": group.id, "project_id": project.id}
    first = project.event_starts_on or today()
    day_id = uuid.uuid4()
    rows[PlanningShiftDay].append(
        {
            **base,
            "id": day_id,
            "day": first + timedelta(days=FULL_DAY_OFFSET),
            "kind": "event",
            "title": "Volles Haus",
        }
    )
    # The festival now starts on the full day, so every shift day stays in the event period (#623)
    project.event_starts_on = first + timedelta(days=FULL_DAY_OFFSET)
    known = {
        each["name"]: each["id"]
        for each in rows[PlanningShiftArea]
        if each["project_id"] == project.id
    }
    areas = []
    for index, name in enumerate(FULL_DAY_AREAS):
        if name not in known:
            known[name] = uuid.uuid4()
            rows[PlanningShiftArea].append(
                # The same keys as the areas of seed_shifts, one bulk insert takes them all
                {
                    **base,
                    "id": known[name],
                    "name": name,
                    "position": index,
                    "location": f"Stand {index + 1}",
                    "hint": None,
                }
            )
        areas.append(known[name])
    cells = [
        (area, block)
        for block in range(FULL_DAY_BLOCKS)
        for index, area in enumerate(areas)
        if (index + block) % 2 == 0
    ]
    turn = 0
    for number, (area, block) in enumerate(cells):
        places = helpers // len(cells) + (1 if number < helpers % len(cells) else 0)
        last = block == FULL_DAY_BLOCKS - 1
        shift_id = uuid.uuid4()
        rows[PlanningShift].append(
            {
                **base,
                "id": shift_id,
                "day_id": day_id,
                "area_id": area,
                "starts_at": time(12 + 2 * block),
                "ends_at": None if last else time(14 + 2 * block),
                "until_close": last,
                "needed": max(places, 1),
                "version": 0,
            }
        )
        # Distinct people per shift; a card index smaller than the shift leaves places open
        for person_id in dict.fromkeys(people[(turn + n) % len(people)] for n in range(places)):
            rows[PlanningShiftAssignment].append(
                {
                    "id": uuid.uuid4(),
                    "group_id": group.id,
                    "shift_id": shift_id,
                    "person_id": person_id,
                    "places": 1,
                    "tentative": turn % 6 == 0,
                }
            )
        turn += places


# Categories of the list to bring on each event day (#544): name and need; finger food has none
BRING_CATEGORIES = (("Kuchen", 40), ("Salat", 15), ("Fingerfood", 0))
# Slip of each category (#608): index of the slip template, place and time to hand in; finger
# food has none
BRING_SLIPS = ((0, "Kuchenstand", time(13)), (1, "Küche", time(11)), None)
# Ingredients of the slip templates in bulk, the sort asked for flour and nuts
SLIP_INGREDIENTS = [
    {"name": name, "variety": name in ("Mehl", "Nüsse")}
    for name in ("Eier", "Butter", "Zucker", "Mehl", "Nüsse", "Milch", "Sahne", "Soja", "Sesam")
]
# Hints given round the pledges, ``None`` for none
BRING_HINTS = (None, "glutenfrei", None, "für Kinder", None, "laktosefrei")


def seed_bring(db: Session, group: Group, count: int, slip_templates: int = 0) -> None:
    """Writes the lists to bring of the projects in bulk (#544) with their slips (#608).

    Every event day of a shift plan gets the categories of ``BRING_CATEGORIES`` and ``count``
    pledges round them, from the card index in turn; every fifth pledge is "unsicher", every
    ninth names somebody not in the card index, hints go round ``BRING_HINTS``. With slip
    templates the categories get theirs after ``BRING_SLIPS``, and the firm pledges of the first
    half carry numbers, one per piece, as if printed once.

    :param db: Database session, the caller commits.
    :param group: The group, after its shift plans.
    :param count: Pledges per event day.
    :param slip_templates: Slip templates of the group, 0 for none.
    """
    people = list(
        db.scalars(
            select(PlanningPerson.id)
            .where(PlanningPerson.group_id == group.id)
            .order_by(PlanningPerson.last_name, PlanningPerson.first_name)
        )
    )
    days = db.execute(
        select(PlanningShiftDay.id, PlanningShiftDay.project_id)
        .where(PlanningShiftDay.group_id == group.id, PlanningShiftDay.kind == "event")
        .order_by(PlanningShiftDay.project_id, PlanningShiftDay.day)
    ).all()
    templates = [
        {
            "id": uuid.uuid4(),
            "group_id": group.id,
            "name": f"Zettel {number + 1}",
            "title": "Danke!",
            "body": "Hallo {vorname}, bitte ab {uhrzeit} am {ort} abgeben.\n{verein}",
            "ingredients": SLIP_INGREDIENTS,
        }
        for number in range(slip_templates)
    ]
    if templates:
        db.execute(insert(PlanningBringSlipTemplate), templates)
    if not people or not days:
        return
    categories: list[dict] = []
    pledges: list[dict] = []
    turn = 0
    for day_id, project_id in days:
        ids = []
        for position, (name, needed) in enumerate(BRING_CATEGORIES):
            category_id = uuid.uuid4()
            ids.append(category_id)
            slip = BRING_SLIPS[position]
            template = templates[slip[0]] if slip and slip[0] < len(templates) else None
            categories.append(
                {
                    "id": category_id,
                    "group_id": group.id,
                    "project_id": project_id,
                    "day_id": day_id,
                    "name": name,
                    "needed": needed,
                    "position": position,
                    "slip_template_id": template["id"] if template else None,
                    "drop_off_place": slip[1] if template else None,
                    "drop_off_from": slip[2] if template else None,
                    "next_slip_number": 1,
                }
            )
        for number in range(count):
            free = number % 9 == 8
            quantity = 1 + number % 2
            category = categories[-len(ids) + number % len(ids)]
            numbers: list[int] = []
            if category["slip_template_id"] and number < count // 2 and number % 5 != 4:
                start = category["next_slip_number"]
                numbers = list(range(start, start + quantity))
                category["next_slip_number"] = start + quantity
            pledges.append(
                {
                    "id": uuid.uuid4(),
                    "group_id": group.id,
                    "category_id": ids[number % len(ids)],
                    "person_id": None if free else people[turn % len(people)],
                    "name": "Nachbarin" if free else None,
                    "variety": f"Sorte {number + 1}",
                    "quantity": quantity,
                    "hint": BRING_HINTS[number % len(BRING_HINTS)],
                    "tentative": number % 5 == 4,
                    "slip_numbers": numbers,
                }
            )
            turn += 1
    db.execute(insert(PlanningBringCategory), categories)
    if pledges:
        db.execute(insert(PlanningBringPledge), pledges)


# Deliveries of drinks per project (#1005), each brings every article
DRINK_DELIVERIES = 3


def seed_festival_money(db: Session, group: Group, registers: int, drinks: int) -> None:
    """Writes counted cash registers (#698) and drinks with deliveries (#1005) in bulk.

    Every project gets ``registers`` registers with one kind of income, change and the count at
    the end, and ``drinks`` articles that go round them, each delivered ``DRINK_DELIVERIES`` times.

    :param db: Database session, the caller commits.
    :param group: The group, after its projects.
    :param registers: Registers per project.
    :param drinks: Articles per project.
    """
    rows: dict[type, list[dict]] = {
        model: []
        for model in (
            PlanningCashRegister,
            PlanningCashLine,
            PlanningCashCount,
            PlanningDrinkArticle,
            PlanningDrinkDelivery,
            PlanningDrinkDeliveryItem,
        )
    }
    projects = db.scalars(
        select(PlanningProject.id)
        .where(PlanningProject.group_id == group.id)
        .order_by(PlanningProject.id)
    ).all()
    for project_id in projects:
        of_project = {"group_id": group.id, "project_id": project_id}
        register_ids = [uuid.uuid4() for _number in range(registers)]
        for position, register_id in enumerate(register_ids):
            name = f"Kasse {position + 1}"
            part = {"group_id": group.id, "register_id": register_id}
            rows[PlanningCashRegister].append(
                {"id": register_id, "name": name, "position": position + 1, **of_project}
            )
            rows[PlanningCashLine].append({"position": 1, "text": name, **part})
            rows[PlanningCashCount] += [
                {"kind": kind, "pieces": pieces, "amount": amount, "counted_at": utc_now(), **part}
                for kind, pieces, amount in (
                    (CashCountKind.FLOAT, {"1000": 10}, Decimal(100)),
                    (CashCountKind.FINAL, {"5000": 30}, Decimal(1500)),
                )
            ]
        articles = [
            {
                "id": uuid.uuid4(),
                "position": number,
                "name": f"Getränk {number + 1}",
                "container": list(DrinkContainer)[number % len(DrinkContainer)],
                "portions": Decimal(20),
                "price": Decimal("3.50"),
                "purchase_price": Decimal("18.90"),
                "deposit": Decimal("3.10"),
                "register_id": register_ids[number % registers] if registers else None,
                "returned": 1,
                "leftover": Decimal(number % 7),
                "free": Decimal(number % 4),
                **of_project,
            }
            for number in range(drinks)
        ]
        rows[PlanningDrinkArticle] += articles
        for number in range(DRINK_DELIVERIES if drinks else 0):
            delivery_id = uuid.uuid4()
            rows[PlanningDrinkDelivery].append(
                {
                    "id": delivery_id,
                    "delivered_on": today() - timedelta(days=number),
                    "note": f"Lieferschein {number + 1}",
                    **of_project,
                }
            )
            rows[PlanningDrinkDeliveryItem] += [
                {
                    "group_id": group.id,
                    "delivery_id": delivery_id,
                    "article_id": article["id"],
                    "quantity": 2 + number,
                }
                for article in articles
            ]
    for model, values in rows.items():
        if values:
            db.execute(insert(model), values)


def seed_project_links(db: Session, group: Group, reservations: int, setlists: int) -> None:
    """Reserves items for the open projects and links setlists to every project in bulk (#453).

    Each open project with an event day reserves ``reservations`` items of the group for that day
    and the day before, the next project the following items, one unit each (a stock keeps the
    rest free). Every project links the first ``setlists`` setlists of the group by name.

    :param db: Database session, the caller commits.
    :param group: The group, after its projects, items and setlists.
    :param reservations: Items per open project.
    :param setlists: Setlists per project.
    """
    projects = db.execute(
        select(PlanningProject.id, PlanningProject.event_starts_on, PlanningProject.status)
        .where(PlanningProject.group_id == group.id)
        .order_by(PlanningProject.name)
    ).all()
    items = list(
        db.scalars(
            select(InventoryItem.id)
            .where(InventoryItem.group_id == group.id, InventoryItem.retired_on.is_(None))
            .order_by(InventoryItem.number)
        )
    )
    linked = list(
        db.scalars(
            select(Setlist.id)
            .where(Setlist.group_id == group.id)
            .order_by(Setlist.name)
            .limit(setlists)
        )
    )
    reserved: list[dict] = []
    references: list[dict] = []
    turn = 0
    for project_id, event_day, status in projects:
        if items and event_day is not None and status not in ("done", "cancelled"):
            for _ in range(min(reservations, len(items))):
                reserved.append(
                    {
                        "id": uuid.uuid4(),
                        "group_id": group.id,
                        "project_id": project_id,
                        "kind": ITEM_LOAN_KIND,
                        "object_id": items[turn % len(items)],
                        "quantity": 1,
                        "starts_on": event_day - timedelta(days=1),
                        "ends_on": event_day,
                    }
                )
                turn += 1
        references.extend(
            {
                "id": uuid.uuid4(),
                "group_id": group.id,
                "project_id": project_id,
                "kind": "noten.setlist",
                "object_id": setlist_id,
            }
            for setlist_id in linked
        )
    if reserved:
        db.execute(insert(PlanningReservation), reserved)
    if references:
        db.execute(insert(PlanningReference), references)


# Feedback (#620): texts round the entries, categories with an empty one, statuses, importances
FEEDBACK_TEXTS = (
    "Getränkeausgabe war zu eng.",
    "Strom am Zelt hat gefehlt.",
    "Aufbau hat 30 Minuten länger gedauert.",
    "Zu wenige Leute an der Kasse.",
    "Kuchen waren früh aus.",
    "Schilder zum Parkplatz fehlten.",
)
FEEDBACK_CATEGORIES = ("setup", "technology", "catering", "staff", "process", "other", None)
FEEDBACK_STATUSES = ("new", "new", "adopt", "later", "rejected", "done")
FEEDBACK_IMPORTANCES = (None, "low", "normal", "high")
# Every so many entries one is merged into the entry before it
FEEDBACK_MERGE_EVERY = 10


def seed_feedback(
    db: Session, group: Group, count: int, members: list[tuple[Membership, User]]
) -> None:
    """Writes the feedback of the projects in bulk (#620).

    Entries go round the members as authors, ``FEEDBACK_CATEGORIES``, ``FEEDBACK_STATUSES`` and
    ``FEEDBACK_IMPORTANCES``; every fourth links a task, every fifth a work package and every
    sixth a shift of the project, when it has some. They were noted over the last 30 days, the
    phase follows from the event days as the service derives it; every other one carries a
    ``client_id`` as if captured offline. Bulk inserts keep change number 0, as the other planning
    rows of the seed.

    :param db: Database session, the caller commits.
    :param group: The group, after its projects and shift plans.
    :param count: Entries per project.
    :param members: Memberships and users of the group, the authors.
    """
    if not members:
        return
    projects = list(
        db.scalars(
            select(PlanningProject)
            .where(PlanningProject.group_id == group.id)
            .order_by(PlanningProject.name)
        )
    )
    rows: list[dict] = []
    moment = utc_now()
    for project in projects:

        def ids(model: type, project_id: uuid.UUID = project.id) -> list[uuid.UUID]:
            """Lists the ids of a kind of row of the project.

            :param model: ``PlanningTask``, ``PlanningPackage`` or ``PlanningShift``.
            :param project_id: The project.
            :return: The ids, in a stable order.
            """
            return list(
                db.scalars(
                    select(model.id).where(model.project_id == project_id).order_by(model.id)
                )
            )

        tasks, packages, shifts = ids(PlanningTask), ids(PlanningPackage), ids(PlanningShift)
        first = project.event_starts_on
        last = project.event_ends_on or first
        previous: uuid.UUID | None = None
        for index in range(count):
            _membership, user = members[index % len(members)]
            noted = moment - timedelta(hours=(7 * index) % (24 * 30))
            day = noted.astimezone().date()
            phase = None
            if first is not None:
                phase = "before" if day < first else "after" if day > last else "during"
            entry_id = uuid.uuid4()
            merged = index % FEEDBACK_MERGE_EVERY == FEEDBACK_MERGE_EVERY - 1
            rows.append(
                {
                    "id": entry_id,
                    "group_id": group.id,
                    "project_id": project.id,
                    "client_id": uuid.uuid4() if index % 2 else None,
                    "body": f"{FEEDBACK_TEXTS[index % len(FEEDBACK_TEXTS)]} (Eintrag {index + 1})",
                    "category": FEEDBACK_CATEGORIES[index % len(FEEDBACK_CATEGORIES)],
                    "importance": FEEDBACK_IMPORTANCES[index % len(FEEDBACK_IMPORTANCES)],
                    "status": FEEDBACK_STATUSES[index % len(FEEDBACK_STATUSES)],
                    "phase": phase,
                    "task_id": tasks[index % len(tasks)] if tasks and index % 4 == 0 else None,
                    "package_id": packages[index % len(packages)]
                    if packages and index % 5 == 0
                    else None,
                    "shift_id": shifts[index % len(shifts)] if shifts and index % 6 == 0 else None,
                    "merged_into_id": previous if merged else None,
                    "author_id": user.id,
                    "author_name": user.display_name,
                    "noted_at": noted,
                }
            )
            previous = entry_id
    if rows:
        db.execute(insert(PlanningFeedback), rows)


def _checklist_rows(
    group: Group,
    project_id: uuid.UUID,
    package_id: uuid.UUID,
    count: int,
    members: list[tuple[Membership, User]],
) -> tuple[list[dict], list[dict]]:
    """Builds the rows of the two checklists of a project (#447).

    The packing list hangs at the first package and has no times, the run of the event day starts
    at 10:00 in steps of a quarter of an hour. Items go round the members, so every member finds
    own items under "Meine Aufgaben"; every third item is ticked off by its member.

    :param group: The group.
    :param project_id: The project.
    :param package_id: The first work package of the project.
    :param count: Items per list.
    :param members: Memberships and users of the group.
    :return: Rows of the checklists and of their items.
    """
    lists: list[dict] = []
    entries: list[dict] = []
    for position, (name, timed) in enumerate((("Packliste", False), ("Ablauf am Festtag", True))):
        checklist_id = uuid.uuid4()
        lists.append(
            {
                "id": checklist_id,
                "group_id": group.id,
                "project_id": project_id,
                "package_id": None if timed else package_id,
                "name": name,
                "position": position,
            }
        )
        for index in range(count):
            membership, user = members[index % len(members)] if members else (None, None)
            minutes = 10 * 60 + 15 * index
            checked = index % 3 == 0
            entries.append(
                {
                    "id": uuid.uuid4(),
                    "group_id": group.id,
                    "checklist_id": checklist_id,
                    "title": f"Punkt {index + 1}",
                    "position": index,
                    "assignee_membership_id": membership.id if membership else None,
                    "assignee_name": user.display_name if user else f"Helfer {index + 1}",
                    "at_time": time(minutes // 60 % 24, minutes % 60) if timed else None,
                    "checked_at": utc_now() if checked else None,
                    "checked_by_id": user.id if checked and user else None,
                }
            )
    return lists, entries


def describe_data(db: Session, size: SeedSize) -> dict:
    """Collects what Locust needs to pick realistic requests.

    :param db: Database session.
    :param size: Amounts the run was seeded with.
    :return: Groups with score sets, files, setlists, inventory items and returned item loans and
        the group with the second books of the account, and the users with their group and roles.
    """
    groups = {}
    friends = {
        account_id: slug
        for account_id, slug in db.execute(
            select(Group.account_id, Group.slug).where(Group.slug.startswith(FRIENDS_PREFIX))
        )
    }
    for group in db.scalars(
        select(Group).where(Group.slug.startswith(SLUG_PREFIX)).order_by(Group.slug)
    ):
        files = db.execute(
            select(ScoreFile.score_set_id, ScoreFile.id)
            .join(ScoreSet, ScoreSet.id == ScoreFile.score_set_id)
            .where(ScoreSet.group_id == group.id)
        ).all()
        by_set: dict[str, list[str]] = {}
        for score_set_id, file_id in files:
            by_set.setdefault(str(score_set_id), []).append(str(file_id))
        groups[group.slug] = {
            "friends": friends.get(group.account_id),
            "score_sets": [{"id": key, "files": value} for key, value in sorted(by_set.items())],
            "setlists": [
                str(setlist_id)
                for setlist_id in db.scalars(
                    select(Setlist.id).where(Setlist.group_id == group.id).order_by(Setlist.name)
                )
            ],
            # Only repertoire folders have a table of contents (#408)
            "repertoire": [
                str(setlist_id)
                for setlist_id in db.scalars(
                    select(Setlist.id)
                    .where(Setlist.group_id == group.id, Setlist.kind == SetlistKind.REPERTOIRE)
                    .order_by(Setlist.name)
                )
            ],
            "items": [
                {"id": str(item_id), "path": item_type(area).path}
                for item_id, area in db.execute(
                    select(InventoryItem.id, InventoryItem.area)
                    .where(InventoryItem.group_id == group.id)
                    .order_by(InventoryItem.number)
                )
            ],
            # Never lent by the seed, Locust issues them at once and takes them back (#435)
            "reserved_items": [
                str(item_id) for item_id in reserved_items(db, group, size.reserved)
            ],
            # Stocks partly out, Locust issues and takes back single units (#483)
            "stock_items": [str(item_id) for item_id in stock_items(db, group)],
            # Planning projects (#442), their pages come with #443
            "projects": [
                str(project_id)
                for project_id in db.scalars(
                    select(PlanningProject.id)
                    .where(PlanningProject.group_id == group.id)
                    .order_by(PlanningProject.name)
                )
            ],
            # Checklists of the projects (#447), opened and ticked off on the day itself
            "checklists": [
                str(checklist_id)
                for checklist_id in db.scalars(
                    select(PlanningChecklist.id)
                    .where(PlanningChecklist.group_id == group.id)
                    .order_by(PlanningChecklist.project_id, PlanningChecklist.position)
                )
            ],
            # Templates of the group (#448), opened with a preview by the editors
            "templates": [
                str(template_id)
                for template_id in db.scalars(
                    select(PlanningTemplate.id)
                    .where(PlanningTemplate.group_id == group.id)
                    .order_by(PlanningTemplate.name)
                )
            ],
            # Contacts of the group (#449), opened by the board and listed by everyone
            "contacts": [
                str(contact_id)
                for contact_id in db.scalars(
                    select(PlanningContact.id)
                    .where(PlanningContact.group_id == group.id)
                    .order_by(PlanningContact.name)
                )
            ],
            # Calendar links of members (#604), fetched as a calendar app would
            "calendar_tokens": [
                loadtest_calendar_token(user_id)
                for user_id in db.scalars(
                    select(CalendarFeed.user_id)
                    .join(Membership, Membership.user_id == CalendarFeed.user_id)
                    .where(Membership.group_id == group.id)
                    .order_by(CalendarFeed.user_id)
                )
            ],
            # Card index of helpers (#542), opened and asked by the board
            "helpers": [
                str(person_id)
                for person_id in db.scalars(
                    select(PlanningPerson.id)
                    .where(PlanningPerson.group_id == group.id)
                    .order_by(PlanningPerson.last_name, PlanningPerson.first_name)
                    .limit(50)
                )
            ],
            # Projects with a shift plan (#541), opened, printed and filled by the board
            "shift_projects": [
                str(project_id)
                for project_id in db.scalars(
                    select(PlanningShiftDay.project_id)
                    .where(PlanningShiftDay.group_id == group.id)
                    .distinct()
                    .order_by(PlanningShiftDay.project_id)
                )
            ],
            # Categories of the lists to bring (#544), opened and filled by the board
            "bring_categories": [
                str(category_id)
                for category_id in db.scalars(
                    select(PlanningBringCategory.id)
                    .where(PlanningBringCategory.group_id == group.id)
                    .order_by(PlanningBringCategory.project_id, PlanningBringCategory.id)
                    .limit(30)
                )
            ],
            # Slip templates of the list to bring (#608), opened with their preview by the board
            "slip_templates": [
                str(template_id)
                for template_id in db.scalars(
                    select(PlanningBringSlipTemplate.id)
                    .where(PlanningBringSlipTemplate.group_id == group.id)
                    .order_by(PlanningBringSlipTemplate.name)
                )
            ],
            # Projects with reserved items (#453), whose material and setlists the board opens
            "reserving_projects": [
                str(project_id)
                for project_id in db.scalars(
                    select(PlanningReservation.project_id)
                    .where(PlanningReservation.group_id == group.id)
                    .distinct()
                    .order_by(PlanningReservation.project_id)
                )
            ],
            # Returned item loans, each opens the receipt of its return (#423)
            "returned_loans": [
                str(loan_id)
                for loan_id in db.scalars(
                    select(Loan.id)
                    .where(
                        Loan.group_id == group.id,
                        Loan.kind == ITEM_LOAN_KIND,
                        Loan.returned_on.is_not(None),
                    )
                    .order_by(Loan.id)
                )
            ],
        }
    users = [
        {
            "email": person.email,
            "group": group_slug(person.group),
            "editor": person.editor,
            "inventory": person.inventory,
            "committee": person.committee,
        }
        for person in identities(size.groups, size.members)
        if group_slug(person.group) in groups
    ]
    return {
        "groups": groups,
        "users": users,
        "committee_terms": list(COMMITTEE_SUBJECTS[:COMMITTEE_TERMS]),
    }


def seed(db: Session, settings: Settings, size: SeedSize) -> dict:
    """Creates the missing load-test groups and describes the result.

    :param db: Database session.
    :param settings: App settings, for the file store.
    :param size: Amounts to create.
    :return: The description for ``data.json``.
    :raises SeedError: when the database is not a load-test database.
    """
    existing = check_database(db)
    instruments = part_instruments(db, size.parts)
    pdfs = [part_pdf(f"{instrument.name} 1", "Lasttest") for instrument in instruments]
    store = file_store(settings)
    # What listens on the session needs them too, the bookkeeping keeps receipts (#699)
    db.info[SETTINGS] = settings
    for number in range(size.groups):
        if group_slug(number) in existing:
            continue
        seed_group(db, settings, number, size, instruments, pdfs)
        if (number + 1) % 10 == 0:
            logger.warning("Seeded %s of %s groups", number + 1, size.groups)
    reconcile_all(db, store)
    return describe_data(db, size)


def forscore_sample() -> bytes:
    """Builds the forScore setlist export the Notenwart of Locust uploads (#390).

    A separator and one PDF per instrument of ``FORSCORE_PARTS``, with key, time signature and
    tempo, so an upload creates a setlist and runs the forScore path of the worker.

    :return: The ``.4ss`` file.
    """
    lines = [{"Title": "Lasttest", "FilePath": "", "Identifier": "lt-0", "Placeholder": 1}]
    files = []
    for number, (label, header) in enumerate(FORSCORE_PARTS, start=1):
        path = f"Lasttestmarsch {label} 1.pdf"
        lines.append({"Title": path[:-4], "FilePath": path, "Identifier": f"lt-{number}"})
        fields = {
            "title": path[:-4],
            "composer": "Erika Muster",
            "labels": label,
            "bpm": 112,
            "signature": "2/4",
            "key": encode_key(MusicalKey.from_code("Eb")),
        }
        files.append((path, fields, part_pdf(header, "Lasttestmarsch", pages=2)))
    return forscore_export(lines, files)


def forscore_backup_sample(titles: list[str]) -> bytes:
    """Builds the forScore backup the Notenwart of Locust compares with the stock (#391).

    Per title a trumpet and a trombone part with difficulty, tempo and key, then pieces no group
    has, and one setlist over the first pieces with a separator, so a comparison matches, fills
    fields and drafts a setlist with hint lines.

    :param titles: Titles of seeded pieces, at most ``FORSCORE_BACKUP_PIECES`` are used.
    :return: The ``.4sb`` file.
    """
    names = titles[:FORSCORE_BACKUP_PIECES]
    names += [f"Unbekanntes Lasttestwerk {n + 1}" for n in range(FORSCORE_BACKUP_UNKNOWN)]
    files: dict[str, dict] = {}
    lines = [{"Title": "Lasttest", "FilePath": "", "Identifier": "lb-0", "Placeholder": 1}]
    for number, title in enumerate(names):
        for label in ("Trompete", "Posaune"):
            path = f"{number:04d} {label}.pdf"
            files[path] = {
                "title": f"{title} {label} 1",
                "labels": label,
                "libraries": FORSCORE_BACKUP_LIBRARY,
                "difficulty": number % 3 + 1,
                "bpm": 80 + number % 90,
                "key": encode_key(KEY_CHOICES[number % len(KEY_CHOICES)]),
            }
        if number % 10 == 0:
            path = f"{number:04d} Trompete.pdf"
            lines.append({"Title": files[path]["title"], "FilePath": path, "Identifier": path})
    return forscore_backup(files, {"Lasttest": (FORSCORE_BACKUP_LIBRARY, lines)})


def main(argv: list[str] | None = None) -> int:
    """Seeds the database of the environment and writes ``data.json``.

    :param argv: Command line, see ``--help``.
    :return: Exit code, 1 when the database is not a load-test database.
    """
    defaults = SeedSize()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True, help="directory for data.json")
    parser.add_argument("--groups", type=int, default=defaults.groups)
    parser.add_argument("--members", type=int, default=defaults.members)
    parser.add_argument("--score-sets", type=int, default=defaults.score_sets)
    parser.add_argument("--parts", type=int, default=defaults.parts)
    parser.add_argument("--setlists", type=int, default=defaults.setlists)
    parser.add_argument("--entries", type=int, default=defaults.entries)
    parser.add_argument("--items", type=int, default=defaults.items)
    parser.add_argument("--repertoire", type=int, default=defaults.repertoire)
    parser.add_argument("--returns", type=int, default=defaults.returns)
    parser.add_argument("--reserved", type=int, default=defaults.reserved)
    parser.add_argument("--stocks", type=int, default=defaults.stocks)
    parser.add_argument("--projects", type=int, default=defaults.projects)
    parser.add_argument("--tasks", type=int, default=defaults.tasks)
    parser.add_argument("--checklist-items", type=int, default=defaults.checklist_items)
    parser.add_argument("--notes", type=int, default=defaults.notes)
    parser.add_argument("--contacts", type=int, default=defaults.contacts)
    parser.add_argument("--documents", type=int, default=defaults.documents)
    parser.add_argument("--bookings", type=int, default=defaults.bookings)
    parser.add_argument("--meetings", type=int, default=defaults.meetings)
    parser.add_argument("--meeting-interval-days", type=int, default=defaults.meeting_interval_days)
    args = parser.parse_args(argv)
    if min(args.groups, args.parts) < 1 or args.members < 2:
        # Member 0 runs the scores, member 1 the inventory; both have a Locust user of their own
        parser.error("--groups and --parts must be at least 1, --members at least 2")
    amounts = (args.score_sets, args.setlists, args.entries, args.items, args.repertoire)
    rest = (args.returns, args.reserved, args.stocks, args.projects, args.tasks)
    records = (args.checklist_items, args.notes, args.contacts, args.documents)
    if args.meeting_interval_days < 1:
        parser.error("--meeting-interval-days must be at least 1")
    if min(*amounts, *rest, *records, args.bookings, args.meetings) < 0:
        parser.error("amounts must not be negative")
    # By name: in the order of the options most amounts would end up in the field next to theirs
    size = SeedSize(**{name: value for name, value in vars(args).items() if name != "out"})
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    # The reconciliation reports every account as off, which is expected after the bulk insert
    logging.getLogger("tutti.quotas.reconcile").setLevel(logging.ERROR)
    settings = get_settings()
    engine = make_engine(settings.database_url)
    try:
        with Session(engine) as db:
            data = seed(db, settings, size)
            titles = list(
                db.scalars(select(Piece.title).order_by(Piece.title).limit(FORSCORE_BACKUP_PIECES))
            )
    except SeedError as error:
        print(error)
        return 1
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "data.json").write_text(json.dumps(data))
    (args.out / FORSCORE_FILE).write_bytes(forscore_sample())
    (args.out / FORSCORE_BACKUP_FILE).write_bytes(forscore_backup_sample(titles))
    print(f"Lasttest-Daten: {len(data['groups'])} Gruppen, {len(data['users'])} Benutzer")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
