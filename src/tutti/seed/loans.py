# SPDX-License-Identifier: AGPL-3.0-or-later
"""Demo loan terms (#419), lines to sign (#420) and confirmations in the app (#421).

The texts are short and neutral, written for the demo; they are no sample text for clubs (Tutti
ships none, the club is responsible for its own) and copy no real club's papers. Each has a
heading and a few paragraphs, so the page and the slip show the format. The issued uniform set
and clarinet of the inventory seed print them on their slips. Beispielstadt also prints the lines
to sign with the guardian line, Musterhausen keeps its slips without, so the demo shows both.
In every group the member with the uniform set has confirmed it in the app (in Beispielstadt with
the terms, in Musterhausen without any), the clarinet waits for its confirmation.

The standard role "Mitglied" does not hold ``inventar.eigene``; a group grants it itself. The
demo does that like a group would on the roles page, with an own role "Ausrüstung" for the
members something is issued to. Not on the standard role: ``sync_standard_roles`` sets standard
roles back to the catalog at every start and would take the permission away again.
"""

from datetime import UTC, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.groups.role_admin import Actor, create_role, set_member_roles
from tutti.loans.service import record_confirmation
from tutti.loans.slip_settings import store_slip_settings
from tutti.loans.terms import clean_text, store_terms, terms_by_object
from tutti.models import Group, InventoryItem, Loan, Membership, RecipientKind
from tutti.modules.inventar.access import OWN
from tutti.modules.inventar.loans import LOAN_KIND as ITEM_LOAN_KIND

# Name the page shows as the author of the demo texts
AUTHOR = "Inventarwart (Demo)"

# Paragraphs of each text, joined by blank lines; each starts with a heading line ("# ")
INSTRUMENT_TERMS = "\n\n".join(
    (
        "# Nutzung\n"
        "Das Instrument bleibt Eigentum der Stadtkapelle Beispielstadt. Es ist für Proben,"
        " Auftritte und das Üben zu Hause gedacht und wird nicht an Dritte weitergegeben.",
        "# Pflege\n"
        "Bitte nach dem Spielen trocknen und im Koffer aufbewahren. Schäden oder fehlende Teile"
        " meldest du gleich dem Inventarwart, Reparaturen veranlasst der Verein.",
        "# Rückgabe\n"
        "Gib das Instrument bis zum vereinbarten Tag oder beim Austritt vollständig und gereinigt"
        " zurück.",
    )
)

CLOTHING_TERMS = "\n\n".join(
    (
        "# Tragen und Pflegen\n"
        "Die Uniform wird nur bei Auftritten der Stadtkapelle getragen. Jacke und Hose bitte nur"
        " nach Pflegeetikett reinigen, kleine Änderungen sprichst du vorher mit dem Inventarwart"
        " ab.",
        "# Rückgabe\n"
        "Gib alle Teile gereinigt zurück, sobald der Verein darum bittet oder du austrittst.",
    )
)

TERMS = {"inventar.instrument": INSTRUMENT_TERMS, "inventar.clothing": CLOTHING_TERMS}

# Items of the inventory seed whose issue the member has confirmed in the app; the others wait
CONFIRMED_ITEMS = ("Uniformjacke", "Uniformhose")
# Time of day of the demo confirmations, the evening after the issue
CONFIRMED_AT = time(19, 30)
# Own role with only "Meine Ausrüstung", and who creates it in the audit log of the roles
EQUIPMENT_ROLE = "Ausrüstung"
ROLE_ACTOR = Actor(None, "Vorstand (Demo)")


def seed_loan_terms(db: Session, group: Group) -> None:
    """Stores the demo loan terms of instruments and clothing for a group.

    :param db: Database session, the caller commits.
    :param group: The demo group.
    """
    for scope, text in TERMS.items():
        store_terms(db, group, scope, clean_text(text), None, AUTHOR)


def seed_slip_signatures(group: Group) -> None:
    """Switches on the lines to sign and the guardian line on the slips of a group.

    :param group: The demo group, the caller commits.
    """
    store_slip_settings(group, signatures=True, guardian_line=True)


def seed_confirmations(db: Session, group: Group) -> None:
    """Confirms the issued uniform set of a group in the name of its member, a day after the issue.

    Run after ``seed_loan_terms``, so the copy holds the terms the group keeps (none in a group
    without terms). The clarinet stays unconfirmed, so the demo shows both states.

    :param db: Database session, the caller commits.
    :param group: The demo group, after the inventory seed.
    """
    db.flush()
    loans = db.scalars(
        select(Loan)
        .join(InventoryItem, InventoryItem.id == Loan.object_id)
        .where(
            Loan.group_id == group.id,
            Loan.kind == ITEM_LOAN_KIND.key,
            Loan.returned_on.is_(None),
            Loan.recipient_kind == RecipientKind.MEMBER,
            InventoryItem.name.in_(CONFIRMED_ITEMS),
        )
        .order_by(InventoryItem.number)
    ).all()
    terms = terms_by_object(db, group, ITEM_LOAN_KIND, [loan.object_id for loan in loans])
    for loan in loans:
        day = loan.issued_on + timedelta(days=1)
        record_confirmation(
            db,
            loan,
            terms.get(loan.object_id),
            confirmed_at=datetime.combine(day, CONFIRMED_AT, tzinfo=UTC),
        )


def seed_equipment_role(db: Session, group: Group) -> None:
    """Gives the members something is issued to the own role "Ausrüstung" with ``inventar.eigene``.

    Goes through the services of the roles page, so the audit log shows it like a change there.
    Groups without the inventory get nothing.

    :param db: Database session, the caller commits.
    :param group: The demo group, after the inventory seed.
    """
    if "inventar" not in group.enabled_modules:
        return
    db.flush()
    holders = db.scalars(
        select(Membership)
        .where(
            Membership.id.in_(
                select(Loan.recipient_membership_id).where(
                    Loan.group_id == group.id,
                    Loan.kind == ITEM_LOAN_KIND.key,
                    Loan.returned_on.is_(None),
                    Loan.recipient_kind == RecipientKind.MEMBER,
                )
            )
        )
        .order_by(Membership.id)
    ).all()
    if not holders:
        return
    role = create_role(db, group, EQUIPMENT_ROLE, [OWN], ROLE_ACTOR)
    for membership in holders:
        roles = [held.id for held in membership.roles]
        set_member_roles(db, group, membership, [*roles, role.id], ROLE_ACTOR)
