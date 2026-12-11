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

from sqlalchemy import insert, select
from sqlalchemy.orm import Session

from tutti.calendar_feed.service import hash_token
from tutti.clock import today
from tutti.config import Settings, get_settings
from tutti.db import make_engine
from tutti.filestore import FileStore, file_store
from tutti.forscore import encode_key
from tutti.groups.accounts import create_account
from tutti.groups.roles import (
    COMMITTEE_KEY,
    create_standard_roles,
    set_standard_role,
    standard_role,
)
from tutti.loadtest.identities import Identity, group_slug, identities, identity
from tutti.loans.service import record_confirmation, record_loan
from tutti.loans.slip_settings import store_slip_settings
from tutti.loans.terms import clean_text, store_terms, terms_by_object
from tutti.models import (
    CalendarFeed,
    Group,
    Instrument,
    InventoryItem,
    ItemCondition,
    Loan,
    MaintenanceKind,
    MaintenanceStatus,
    MemberInstrument,
    Membership,
    ObjectEvent,
    OnboardingState,
    Piece,
    PlanningAttachment,
    PlanningBringCategory,
    PlanningBringPledge,
    PlanningBringSlipTemplate,
    PlanningChecklist,
    PlanningChecklistItem,
    PlanningContact,
    PlanningContactLink,
    PlanningDependency,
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
    User,
)
from tutti.models.base import utc_now
from tutti.modules import MODULES
from tutti.modules.inventar.checks import set_checks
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
from tutti.modules.noten.setlists.ordering import piece_key
from tutti.modules.organisation.blueprint import read_project
from tutti.modules.organisation.plan_templates import people_of, save_as_template
from tutti.modules.organisation.service import TASK_KIND
from tutti.musical_keys import KEY_CHOICES, MusicalKey
from tutti.overview_prefs import normalize_prefs
from tutti.purchase import PurchaseValues
from tutti.quotas.reconcile import reconcile_all
from tutti.seed.loans import CLOTHING_TERMS, INSTRUMENT_TERMS
from tutti.seed.samples import forscore_backup, forscore_export, part_pdf
from tutti.storage import planning_file_key, score_file_key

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
# Layouts of the start page of members who arranged it themselves (#672): two tiles of the first
# area swapped and one tile hidden, so the overview of the seed carries a stored layout and not
# only the default (the order of the areas is fixed since #735)
CUSTOM_LAYOUT_TILES = {"music": ["setlists", "scores"]}
CUSTOM_LAYOUT_HIDDEN = ["incomplete-scores"]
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
    :ivar repertoire: Pieces of the repertoire folder of each group (#408), 0 for none.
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
    :ivar reservations: Items each open project reserves for its event day and the day before
        (#453), different items per project, so issuing them in that period is refused; 0 for
        none. Needs ``items``.
    :ivar linked_setlists: Setlists of the group linked to each project (#453); 0 for none.
    :ivar feedback: Feedback entries per project (#620), round the members, categories, statuses
        and importances, part of them linked to a package, task or shift and every
        ``FEEDBACK_MERGE_EVERY``-th merged into the one before; 0 for none.
    :ivar calendar_feeds: Members per group with a calendar subscription of every kind (#604),
        fetched by Locust with ``loadtest_calendar_token``; 0 for none.
    :ivar custom_layouts: Share of the memberships (0 to 1) with an own layout of the start page
        (#672), see ``CUSTOM_LAYOUT_AREAS``; 0 for none.
    """

    groups: int = 300
    members: int = 40
    score_sets: int = 100
    parts: int = 8
    setlists: int = 5
    entries: int = 12
    items: int = 150
    repertoire: int = 60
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
    slip_templates: int = 2
    reservations: int = 6
    linked_setlists: int = 2
    feedback: int = 60
    calendar_feeds: int = 10
    custom_layouts: float = 0.3


class SeedError(Exception):
    """The database is not a load-test database or lacks what the seed needs."""


def check_database(db: Session) -> set[str]:
    """Makes sure the database holds only load-test groups.

    :param db: Database session.
    :return: Slugs of the load-test groups already there.
    :raises SeedError: when another group exists or the instruments are missing.
    """
    slugs = set(db.scalars(select(Group.slug)))
    foreign = sorted(slug for slug in slugs if not slug.startswith(SLUG_PREFIX))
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
    store: FileStore,
    number: int,
    size: SeedSize,
    instruments: list[Instrument],
    pdfs: list[bytes],
) -> None:
    """Creates one group with its account, members, score sets, files and setlists.

    :param db: Database session, committed here.
    :param store: File store for the parts.
    :param number: Number of the group, from 0.
    :param size: Amounts per group.
    :param instruments: Instruments of the parts.
    :param pdfs: One PDF per instrument, same order.
    """
    rng = random.Random(number)
    first = number * size.members
    people = [identity(index, size.members) for index in range(first, first + size.members)]
    users = [ensure_user(db, person) for person in people]
    db.flush()
    editor = users[0]
    account = create_account(db, f"Lastverein {number:03d}", [editor])
    group = Group(slug=group_slug(number), name=f"Lastgruppe {number:03d}", account_id=account.id)
    # Every module, the inventory included, which new groups start without
    group.enabled_modules = [module.key for module in MODULES]
    db.add(group)
    db.flush()
    create_standard_roles(db, group)

    members = []
    for index, (person, user) in enumerate(zip(people, users, strict=True)):
        membership = Membership(user_id=user.id, group_id=group.id)
        # Own random source: drawing from ``rng`` would shift every other value of the group
        if random.Random(f"layout-{number}-{index}").random() < size.custom_layouts:
            membership.overview_prefs = normalize_prefs(CUSTOM_LAYOUT_TILES, CUSTOM_LAYOUT_HIDDEN)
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
    for index in range(size.setlists):
        setlist = Setlist(
            group_id=group.id,
            name=f"Konzert {index + 1}",
            event_date=start + timedelta(weeks=4 * index),
            location="Bürgerhaus",
            kind=SetlistKind.CONCERT if index % 2 == 0 else SetlistKind.REHEARSAL,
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
    if size.repertoire:
        seed_repertoire(db, group, score_sets, size.repertoire, rng)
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
    # After the projects and without random numbers, so no other data changes (#453)
    if size.projects and (size.reservations or size.linked_setlists):
        seed_project_links(db, group, size.reservations, size.linked_setlists)
    # After the shift plan, whose shifts it links, and without random numbers (#620)
    if size.projects and size.feedback:
        seed_feedback(db, group, size.feedback, members)
    # After the projects, through the service and without random numbers (#448)
    if size.projects and size.templates:
        seed_templates(db, group, size.templates)
    # Last and without random numbers, so no other data changes (#604)
    if size.calendar_feeds:
        seed_calendar_feeds(db, users[: size.calendar_feeds])
    db.commit()


def loadtest_calendar_token(user_id: uuid.UUID) -> str:
    """Derives the token of a load-test user's calendar link, so Locust can fetch it (#604).

    The app keeps only the hash; a load test needs the link itself, so the token follows from the
    user id. Only for the load-test database, which never holds real users.

    :param user_id: Id of the user.
    :return: The token.
    """
    return f"lt-{user_id.hex}"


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
) -> None:
    """Creates an alphabetical repertoire folder with its pieces spread over a few categories.

    :param db: Database session, the caller commits.
    :param group: Group of the folder.
    :param score_sets: Score sets of the group with their pieces.
    :param count: Number of pieces, at most the number of score sets.
    :param rng: Random numbers of the seed.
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
    :return: Groups with score sets, files, setlists, inventory items and returned item loans,
        and the users with their group and roles.
    """
    groups = {}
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
    return {"groups": groups, "users": users}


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
    for number in range(size.groups):
        if group_slug(number) in existing:
            continue
        seed_group(db, store, number, size, instruments, pdfs)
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
    args = parser.parse_args(argv)
    if min(args.groups, args.parts) < 1 or args.members < 2:
        # Member 0 runs the scores, member 1 the inventory; both have a Locust user of their own
        parser.error("--groups and --parts must be at least 1, --members at least 2")
    amounts = (args.score_sets, args.setlists, args.entries, args.items, args.repertoire)
    rest = (args.returns, args.reserved, args.stocks, args.projects, args.tasks)
    records = (args.checklist_items, args.notes, args.contacts, args.documents)
    if min(*amounts, *rest, *records) < 0:
        parser.error("amounts must not be negative")
    size = SeedSize(
        args.groups,
        args.members,
        args.score_sets,
        args.parts,
        args.setlists,
        args.entries,
        args.items,
        args.repertoire,
        args.returns,
        args.reserved,
        args.stocks,
        args.projects,
        args.tasks,
        args.checklist_items,
        args.notes,
        args.contacts,
        args.documents,
    )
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
