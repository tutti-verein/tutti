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
receipt of a return (#423).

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
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import insert, select
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.config import Settings, get_settings
from tutti.db import make_engine
from tutti.filestore import FileStore, file_store
from tutti.forscore import encode_key
from tutti.groups.accounts import create_account
from tutti.groups.roles import create_standard_roles, set_standard_role, standard_role
from tutti.loadtest.identities import Identity, group_slug, identities, identity
from tutti.loans.service import record_confirmation, record_loan
from tutti.loans.slip_settings import store_slip_settings
from tutti.loans.terms import clean_text, store_terms, terms_by_object
from tutti.models import (
    Group,
    Instrument,
    InventoryItem,
    ItemCondition,
    Loan,
    MaintenanceKind,
    MaintenanceStatus,
    MemberInstrument,
    Membership,
    OnboardingState,
    Piece,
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
from tutti.musical_keys import KEY_CHOICES, MusicalKey
from tutti.purchase import PurchaseValues
from tutti.quotas.reconcile import reconcile_all
from tutti.seed.loans import CLOTHING_TERMS, INSTRUMENT_TERMS
from tutti.seed.samples import forscore_backup, forscore_export, part_pdf
from tutti.storage import score_file_key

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
        set_standard_role(db, membership, Role.EDITOR if person.editor else Role.MEMBER)
        if person.editor:
            # The Notenwart also runs the group, so Locust can open the statistics page (#373)
            membership.roles.append(standard_role(db, group.id, "board"))
        if person.inventory:
            membership.roles.append(standard_role(db, group.id, "inventar"))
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
    db.commit()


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
    args = parser.parse_args(argv)
    if min(args.groups, args.parts) < 1 or args.members < 2:
        # Member 0 runs the scores, member 1 the inventory; both have a Locust user of their own
        parser.error("--groups and --parts must be at least 1, --members at least 2")
    amounts = (args.score_sets, args.setlists, args.entries, args.items, args.repertoire)
    if min(*amounts, args.returns, args.reserved, args.stocks) < 0:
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
