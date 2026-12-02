# SPDX-License-Identifier: AGPL-3.0-or-later
"""Demo data of the inventory: items of every area, maintenance, stocktaking, photos and loans.

``seed_inventory`` lays the base (categories, invented items, a repair, an inspection, a
stocktaking under way), ``seed_inventory_extras`` adds what needs members and the file store:
photos and an invoice as attachments, purchase data, a uniform set of jacket and trousers and
items issued to members, among them jacket, trousers and cap in one handover (#435).
``seed_returned_handover`` adds a handover of an instrument and a uniform jacket of which only the
instrument is back, for the receipt of a return (#423). ``seed_share`` lets the second group see the
sound equipment of the first one. ``seed_damage_report`` lets the member with the clarinet report
damage with a photo under "Meine Ausrüstung" (#425), still open, so the page "Wartung" lists it.
"""

import random
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.config import Settings
from tutti.loans.service import record_loan
from tutti.models import (
    AttachmentKind,
    Group,
    InventoryCategory,
    InventoryItem,
    InventoryShare,
    ItemCondition,
    Loan,
    MaintenanceKind,
    MaintenanceStatus,
    Membership,
    ReportKind,
    ShareLevel,
    User,
)
from tutti.modules.inventar.attachments import add_attachment
from tutti.modules.inventar.counts import EntryValues, check_entry, start_count
from tutti.modules.inventar.damage import report
from tutti.modules.inventar.maintenance import MaintenanceValues, create_record
from tutti.modules.inventar.service import (
    ITEM_LOAN_KIND,
    ItemValues,
    categories,
    create_item,
    ensure_default_categories,
)
from tutti.modules.inventar.sets import add_part
from tutti.modules.inventar.sharing import set_grant
from tutti.modules.inventar.sizes import set_sizes
from tutti.purchase import PurchaseValues, apply_purchase
from tutti.seed.samples import photo_jpeg, receipt_pdf

# Invented inventory: area, category, name, maker, condition, location, extra fields, quantity
INVENTORY = [
    (
        "instrument",
        "Blechblasinstrument",
        "Tenorhorn",
        "Blechwerk Beispiel",
        "good",
        "Instrumentenlager",
        {"tuning": "B"},
        1,
    ),
    (
        "instrument",
        "Blechblasinstrument",
        "Tuba",
        "Blechwerk Beispiel",
        "needs_repair",
        "Instrumentenlager",
        {"tuning": "F"},
        1,
    ),
    (
        "instrument",
        "Holzblasinstrument",
        "Klarinette",
        "Holzklang Muster",
        "very_good",
        "Schrank Holz",
        {"tuning": "B"},
        1,
    ),
    ("instrument", "Schlagwerk", "Große Trommel", None, "used", "Schlagzeugraum", {}, 1),
    (
        "uniform",
        "Uniform",
        "Uniformjacke",
        "Trachten Beispiel",
        "good",
        "Uniformlager",
        {"size": "52", "colour": "Dunkelblau"},
        1,
    ),
    (
        "uniform",
        "Uniform",
        "Uniformhose",
        "Trachten Beispiel",
        "new",
        "Uniformlager",
        {"size": "50", "colour": "Schwarz"},
        1,
    ),
    (
        "uniform",
        "Uniform",
        "Uniformjacke",
        "Trachten Beispiel",
        "very_good",
        "Uniformlager",
        {"size": "52", "colour": "Dunkelblau"},
        1,
    ),
    (
        "uniform",
        "Uniform",
        "Uniformjacke",
        "Trachten Beispiel",
        "good",
        "Uniformlager",
        {"size": "48", "colour": "Dunkelblau"},
        1,
    ),
    (
        "sheet_music",
        "Notenmaterial",
        "Marschbuch",
        None,
        "used",
        "Notenarchiv",
        {"kind": "Marschbuch", "title": "Marschbuch Band 1"},
        30,
    ),
    (
        "technology",
        "Beschallung",
        "Aktivlautsprecher",
        "Tonwerk Muster",
        "good",
        "Technikraum",
        {},
        2,
    ),
    ("event", "Bestuhlung", "Festzeltgarnitur", None, "used", "Garage", {}, 20),
    ("other", "Zubehör", "Notenständer", None, "good", "Probenraum", {}, 40),
    # Last, so the numbers of the items above stay; the third part of the uniform handover (#435)
    (
        "uniform",
        "Uniform",
        "Uniformmütze",
        "Trachten Beispiel",
        "new",
        "Uniformlager",
        {"colour": "Dunkelblau"},
        1,
    ),
]

# Invented model and serial number of some instruments, printed below them on the slip (#422)
IDENTIFIERS = {
    "Tenorhorn": ("TH-300", "BW-48213"),
    "Klarinette": ("KL-20", "HM-20417"),
}


def seed_inventory(db: Session, group: Group, without: frozenset[str] = frozenset()) -> None:
    """Gives a demo group its default categories, a few invented items and maintenance records.

    The tuba is in repair and the loudspeakers are due for their yearly inspection (#212), so the
    list "Fällig" has something to show; the clarinet had a paid service this year, so the costs
    of the year are not empty. A stocktaking of the instruments is under way (#241): the
    first one is missing, the last one is still to be checked. The category "Uniform" lists its
    sizes, so the page "Größen" (#211) has jackets in two sizes and one of them twice. Tenor
    horn and clarinet carry model and serial number (``IDENTIFIERS``), so the slip of the issued
    clarinet shows them, the issued uniform set its sizes (#422).

    :param db: Open database session, the caller commits.
    :param group: The new demo group.
    :param without: Names of items the group does not own, it borrows them from a partner.
    """
    ensure_default_categories(db, group)
    for category in categories(db, group, "uniform"):
        set_sizes(category, "Konfektionsgröße", ["44", "46", "48", "50", "52", "54", "56"])
    by_name = {(c.area, c.name): c.id for c in categories(db, group)}
    created = {}
    for area, category, name, maker, condition, location, details, quantity in INVENTORY:
        if name in without:
            continue
        model, serial_number = IDENTIFIERS.get(name, (None, None))
        created[name] = create_item(
            db,
            group,
            area,
            counted=False,
            values=ItemValues(
                name=name,
                category_id=by_name.get((area, category)),
                manufacturer=maker,
                model=model,
                serial_number=serial_number,
                condition=ItemCondition(condition),
                location=location,
                details=details,
                quantity=quantity,
                unit="Stück",
            ),
        )
    now = today()
    create_record(
        db,
        created["Tuba"],
        MaintenanceValues(
            kind=MaintenanceKind.REPAIR,
            status=MaintenanceStatus.IN_PROGRESS,
            description="Ventil klemmt",
            reported_on=now - timedelta(days=10),
            provider="Musikhaus Muster",
            cost=Decimal("180.00"),
        ),
    )
    # Within this year, also early in January
    serviced_on = max(now - timedelta(days=40), date(now.year, 1, 1))
    create_record(
        db,
        created["Klarinette"],
        MaintenanceValues(
            kind=MaintenanceKind.MAINTENANCE,
            status=MaintenanceStatus.DONE,
            description="Polster erneuert",
            reported_on=serviced_on,
            done_on=serviced_on,
            provider="Holzklang Muster",
            cost=Decimal("65.00"),
        ),
    )
    speakers = created.get("Aktivlautsprecher")
    if speakers is not None:
        speakers.check_interval_months = 12
        create_record(
            db,
            speakers,
            MaintenanceValues(
                kind=MaintenanceKind.INSPECTION,
                status=MaintenanceStatus.DONE,
                description="Elektroprüfung",
                reported_on=now - timedelta(days=380),
                done_on=now - timedelta(days=375),
                result="Bestanden",
                provider="Elektro Beispiel",
                cost=Decimal("85.00"),
            ),
        )
    count = start_count(db, group, None, "instrument", None, "Inventur vor dem Jahreskonzert")
    for index, entry in enumerate(count.entries[:-1]):
        counted = 0 if index == 0 else entry.expected_quantity
        check_entry(entry, EntryValues(counted), None)


# Item name and colour of its photo stand-in
PHOTOS = [
    ("Tenorhorn", (214, 170, 60)),
    ("Tuba", (190, 150, 70)),
    ("Klarinette", (70, 70, 80)),
    ("Uniformjacke", (40, 60, 120)),
    ("Aktivlautsprecher", (60, 60, 60)),
]


def item_named(db: Session, group: Group, name: str) -> InventoryItem | None:
    """Finds the first demo item of a name, in the order of its inventory number.

    :param db: Database session.
    :param group: The demo group.
    :param name: Name of the item.
    :return: The item, ``None`` when the group has none of that name.
    """
    return db.scalars(
        select(InventoryItem)
        .where(InventoryItem.group_id == group.id, InventoryItem.name == name)
        .order_by(InventoryItem.number)
    ).first()


# State of each uniform part at its issue (#435)
UNIFORM_STATES = {"Uniformjacke": "gut", "Uniformhose": "neu", "Uniformmütze": "neu, mit Kordel"}


def seed_inventory_extras(
    db: Session,
    settings: Settings,
    group: Group,
    members: list[tuple[Membership, User]],
    rng: random.Random,
) -> None:
    """Adds photos, purchase data with invoice, a uniform set and issued items.

    The first jacket and the trousers form a set, which a member has on loan; the clarinet is
    issued to another member. The tenor horn carries its purchase data and the invoice as a
    document, the documents are seen only by those who may write.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store.
    :param group: The demo group, after ``seed_inventory``.
    :param members: Members of the group, the recipients of issued items.
    :param rng: Random numbers of this group.
    """
    for name, colour in PHOTOS:
        item = item_named(db, group, name)
        if item is None:
            continue
        add_attachment(
            db,
            settings,
            item,
            AttachmentKind.PHOTO,
            photo_jpeg(name, colour),
            f"{name.lower()}.jpg",
            check_quota=False,
        )

    horn = item_named(db, group, "Tenorhorn")
    apply_purchase(
        horn,
        PurchaseValues(
            purchase_date=today() - timedelta(days=400),
            purchase_shop="Musikhaus Muster",
            invoice_number="MM-2025-117",
            purchase_cost=Decimal("2450.00"),
        ),
    )
    add_attachment(
        db,
        settings,
        horn,
        AttachmentKind.DOCUMENT,
        receipt_pdf("Musikhaus Muster", "MM-2025-117", [("Tenorhorn in B", "2.450,00 €")]),
        "Rechnung MM-2025-117.pdf",
        title="Rechnung",
        purchase_receipt=True,
        check_quota=False,
    )

    # Purchases within the year, so the chart of spending shows a course (#373)
    for name, days, cost in (("Klarinette", 250, "1290.00"), ("Aktivlautsprecher", 120, "890.00")):
        item = item_named(db, group, name)
        if item is not None:
            apply_purchase(
                item,
                PurchaseValues(
                    purchase_date=today() - timedelta(days=days),
                    purchase_shop="Musikhaus Muster",
                    purchase_cost=Decimal(cost),
                ),
            )

    jacket = item_named(db, group, "Uniformjacke")
    trousers = item_named(db, group, "Uniformhose")
    add_part(db, jacket, trousers)
    if len(members) < 2:
        return
    issued_on = today() - timedelta(days=rng.randint(20, 90))
    # Back in a few days, so the chart of what falls due has a column this week (#373)
    due_on = today() + timedelta(days=5)
    membership, user = members[1]
    # Three uniform parts in one handover, each with its own state, as the page "Mehrere ausgeben"
    # writes them (#435): one slip, one row each on the page of the person
    cap = item_named(db, group, "Uniformmütze")
    for item in (jacket, trousers, cap):
        if item is None:
            continue
        loan = record_loan(
            db,
            group_id=group.id,
            kind=ITEM_LOAN_KIND,
            object_id=item.id,
            recipient=user.display_name,
            membership_id=membership.id,
            issued_on=issued_on,
            due_on=due_on,
        )
        loan.condition_out = UNIFORM_STATES.get(item.name)
    membership, user = members[2 % len(members)]
    record_loan(
        db,
        group_id=group.id,
        kind=ITEM_LOAN_KIND,
        object_id=item_named(db, group, "Klarinette").id,
        recipient=user.display_name,
        membership_id=membership.id,
        issued_on=today() - timedelta(days=rng.randint(100, 200)),
        due_on=today() + timedelta(days=40),
        note="Leihinstrument für die Ausbildung",
    )


# The handover of a new member, half back: the tuba came back with a sticking valve two days before
# the repair "Ventil klemmt" was reported, the second uniform jacket is still out
RETURNED_HANDOVER = (("Tuba", 0), ("Uniformjacke", 1))
# Days since the tuba came back, before the repair was reported (10 days ago)
RETURNED_DAYS_AGO = 12
RETURNED_STATES = {
    "Tuba": ("gut, mit Koffer und Mundstück", "Ventil klemmt, zur Reparatur"),
    "Uniformjacke": ("sehr gut", None),
}


def item_at(db: Session, group: Group, name: str, position: int) -> InventoryItem | None:
    """Finds a demo item of a name by its place in the order of the inventory numbers.

    :param db: Database session.
    :param group: The demo group.
    :param name: Name of the item.
    :param position: Place among the items of that name, from 0.
    :return: The item, ``None`` when the group has fewer of that name.
    """
    return db.scalars(
        select(InventoryItem)
        .where(InventoryItem.group_id == group.id, InventoryItem.name == name)
        .order_by(InventoryItem.number)
        .offset(position)
        .limit(1)
    ).first()


def seed_returned_handover(
    db: Session, group: Group, members: list[tuple[Membership, User]]
) -> None:
    """Records a handover of a tuba and a uniform jacket of which only the tuba is back (#423).

    Both went to one member on the same day from the first member (the Notenwart the demo logs in
    as), who also took the tuba back, so the receipt of that return lists the tuba with both states
    and names the jacket as still out.

    :param db: Database session, the caller commits.
    :param group: The demo group, after ``seed_inventory_extras``.
    :param members: Members of the group; with fewer than two nothing is recorded.
    """
    if len(members) < 2:
        return
    keeper = members[0][1]
    membership, user = members[3 % len(members)]
    issued_on = today() - timedelta(days=60)
    for name, position in RETURNED_HANDOVER:
        item = item_at(db, group, name, position)
        if item is None:
            continue
        condition_out, condition_in = RETURNED_STATES[name]
        loan = record_loan(
            db,
            group_id=group.id,
            kind=ITEM_LOAN_KIND,
            object_id=item.id,
            recipient=user.display_name,
            membership_id=membership.id,
            issued_on=issued_on,
            due_on=today() + timedelta(days=60),
            returned_on=today() - timedelta(days=RETURNED_DAYS_AGO) if condition_in else None,
            condition_in=condition_in,
            note="Ausstattung für den Einstieg" if name == "Tuba" else None,
            user_id=keeper.id,
        )
        loan.condition_out = condition_out


def seed_share(db: Session, owner: Group, recipient: Group) -> None:
    """Lets a partner group see and issue the sound equipment of the owner, once.

    :param db: Database session, the caller commits.
    :param owner: Group that owns the items.
    :param recipient: Group that may use them, of the same account.
    """
    category = db.scalar(
        select(InventoryCategory).where(
            InventoryCategory.group_id == owner.id, InventoryCategory.name == "Beschallung"
        )
    )
    if category is None:
        return
    exists = db.scalar(
        select(InventoryShare.id).where(
            InventoryShare.group_id == owner.id, InventoryShare.recipient_group_id == recipient.id
        )
    )
    if exists is None:
        set_grant(db, owner, recipient.id, ShareLevel.ISSUE, category.id)


# Report of the member who has the clarinet (#425), invented
DAMAGE_REPORT = "Die Es-Klappe klemmt seit der Probe am Freitag und schließt nicht mehr ganz."


def seed_damage_report(db: Session, settings: Settings, group: Group) -> None:
    """Lets the member with the issued clarinet report damage with a photo, still open (#425).

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store.
    :param group: The demo group, after ``seed_inventory_extras``.
    """
    clarinet = item_named(db, group, "Klarinette")
    if clarinet is None:
        return
    db.flush()
    loan = db.scalar(
        select(Loan).where(
            Loan.group_id == group.id,
            Loan.kind == ITEM_LOAN_KIND,
            Loan.object_id == clarinet.id,
            Loan.returned_on.is_(None),
        )
    )
    if loan is None or loan.recipient_membership_id is None:
        return
    membership = db.get(Membership, loan.recipient_membership_id)
    report(
        db,
        settings,
        clarinet,
        membership,
        ReportKind.DAMAGE,
        DAMAGE_REPORT,
        user=membership.user,
        photo=photo_jpeg("Klarinette, Es-Klappe", (90, 70, 60)),
        filename="klarinette-klappe.jpg",
        check_quota=False,
    )
