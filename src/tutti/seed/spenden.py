# SPDX-License-Identifier: AGPL-3.0-or-later
"""Demo data of the donations (#700): who gave something to the demo club, and what for.

One donation for each state: the money of a neighbour is confirmed by a receipt that replaces a
cancelled one, a bakery and the donor of a horn wait for theirs, money from the festival has no
entry yet, and the expense a member does without (``auslagen.py``) lacks the address of the donor.
Names, addresses, numbers and amounts are invented.
"""

import uuid
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    AccountingCostCenter,
    AccountingLedgerAccount,
    AccountingMoneyAccount,
    DonationKind,
    DonationOrigin,
    EntryDirection,
    Group,
    Membership,
    MoneyAccountKind,
    NoticeKind,
    User,
)
from tutti.modules.buchhaltung import donation_receipts, donation_setup, donations, donors
from tutti.modules.buchhaltung.entries import EntryValues, LineValues, book_entry, create_entry
from tutti.modules.buchhaltung.setup import update_settings
from tutti.seed.members import SUBJECT_PREFIX

LEDGER = "40450"


def seed_donations(db: Session, settings: Settings, group: Group) -> Decimal:
    """Writes donors, donations and receipts of the demo club.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store.
    :param group: Leading group with its books.
    :return: What came in on the bank account before its statement starts.
    """
    account_id, base = group.account_id, today()
    treasurer = db.scalars(
        select(User)
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.group_id == group.id, User.oidc_subject.startswith(SUBJECT_PREFIX))
        .order_by(User.oidc_subject)
    ).first()
    if treasurer is None:
        return Decimal(0)
    update_settings(
        db,
        account_id,
        {"nonprofit": True, "tax_number": "12/345/67890", "tax_office": "Beispielstadt"},
    )
    donation_setup.update(
        db,
        account_id,
        {
            "club_name": "Stadtkapelle Beispielstadt e. V.",
            "street": "Musterweg 1",
            "postal_code": "12345",
            "city": "Beispielstadt",
            "notice_kind": NoticeKind.EXEMPTION,
            "notice_date": base - timedelta(days=400),
            "notice_period": f"{base.year - 4} bis {base.year - 2}",
            "purposes": "von Kunst und Kultur",
            "signer": "Kim Muster, Kasse",
        },
    )
    ledger_id, bank_id, center_id = (
        db.scalars(query).one()
        for query in (
            select(AccountingLedgerAccount.id).where(
                AccountingLedgerAccount.account_id == account_id,
                AccountingLedgerAccount.number == LEDGER,
            ),
            select(AccountingMoneyAccount.id).where(
                AccountingMoneyAccount.account_id == account_id,
                AccountingMoneyAccount.kind == MoneyAccountKind.BANK,
            ),
            select(AccountingCostCenter.id).where(
                AccountingCostCenter.account_id == account_id,
                AccountingCostCenter.group_id == group.id,
            ),
        )
    )

    def donor(name: str, street: str, email: str = "") -> uuid.UUID:
        """Enters a donor from the town.

        :param name: Name.
        :param street: Street and number.
        :param email: Email address.
        :return: The id.
        """
        values = donors.DonorValues(name, street, "12345", "Beispielstadt", email=email)
        return donors.create_donor(db, account_id, values, treasurer).id

    def money(donor_id: uuid.UUID, name: str, days: int, amount: str, purpose: str) -> uuid.UUID:
        """Books money on the bank account and enters the donation.

        :param donor_id: The donor.
        :param name: Their name.
        :param days: Days before today.
        :param amount: Amount.
        :param purpose: What it is for.
        :return: The id of the donation.
        """
        day: date = base - timedelta(days=days)
        entry = create_entry(
            db,
            group,
            EntryValues(
                booked_on=day,
                direction=EntryDirection.IN,
                amount=Decimal(amount),
                text=f"Spende, {purpose}",
                counterparty=name,
                money_account_id=bank_id,
                no_document_reason="Steht auf dem Kontoauszug",
                lines=(
                    LineValues(
                        ledger_account_id=ledger_id,
                        amount=Decimal(amount),
                        cost_center_id=center_id,
                    ),
                ),
            ),
        )
        book_entry(db, group, entry)
        values = donations.DonationValues(
            donor_id, DonationKind.MONEY, Decimal(amount), day, purpose, entry.id
        )
        return donations.create_donation(db, group, values, treasurer).id

    erika = donor("Erika Beispiel", "Hauptstraße 5", "erika@example.org")
    bakery = donor("Bäckerei Muster GmbH", "Marktplatz 3")
    otto = donor("Otto Muster", "Gartenweg 12")
    first = money(erika, "Erika Beispiel", 47, "350.00", "Neue Notenpulte")
    money(bakery, "Bäckerei Muster GmbH", 43, "500.00", "Jugendarbeit")

    wrong = donation_receipts.issue(db, settings, group, first, treasurer)
    donation_receipts.cancel(db, group, wrong.id, "Hausnummer war falsch", treasurer)
    donation_receipts.issue(db, settings, group, first, treasurer)

    for values in (
        donations.DonationValues(
            otto,
            DonationKind.IN_KIND,
            Decimal("900.00"),
            base - timedelta(days=21),
            "Für die Ausbildung",
            description="Tenorhorn in B mit Koffer, Seriennummer 4711",
            age="12 Jahre",
            condition="gut, frisch überholt",
            purchase_price=Decimal("2150.00"),
            origin=DonationOrigin.PRIVATE,
            valuation="Schätzung eines Musikhauses",
        ),
        donations.DonationValues(
            otto,
            DonationKind.MONEY,
            Decimal("50.00"),
            base - timedelta(days=34),
            "Bar am Sommerfest",
        ),
    ):
        donations.create_donation(db, group, values, treasurer)
    db.flush()
    return Decimal("850.00")
