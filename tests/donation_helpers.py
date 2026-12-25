# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sample donors and donations for the tests of #700. Names, addresses and amounts are invented."""

import io
from datetime import date
from decimal import Decimal
from typing import Any

import pymupdf
import pytest
from PIL import Image
from sqlalchemy.orm import Session

from tests.accounting_helpers import YEAR, Books, make_books
from tests.expense_helpers import make_expense_books
from tutti.config import Settings
from tutti.models import (
    Account,
    AccountingDonation,
    AccountingDonationReceipt,
    AccountingDonor,
    AccountingEntry,
    AccountingSettings,
    DonationKind,
    DonationOrigin,
    EntryDirection,
    NoticeKind,
    User,
)
from tutti.modules.buchhaltung import donation_receipts, donation_setup, donations, donors

GIVEN = date(YEAR, 5, 4)
ADDRESS = {"street": "Hauptstraße 5", "postal_code": "12345", "city": "Beispielstadt"}
HORN = {
    "description": "Tenorhorn in B, Seriennummer 4711",
    "age": "12 Jahre",
    "condition": "gut",
    "origin": DonationOrigin.PRIVATE,
    "valuation": "Schätzung eines Musikhauses",
}


def set_up(books: Books, **changes: Any) -> None:
    """Enters what a club needs to confirm donations.

    :param books: The books.
    :param changes: Other settings than the usual ones.
    """
    account_id = books.group.account_id
    row = books.db.get_one(AccountingSettings, account_id)
    row.nonprofit, row.tax_number, row.tax_office = True, "12/345/67890", "Finanzamt Beispielstadt"
    donation_setup.update(
        books.db,
        account_id,
        {
            "club_name": "Stadtkapelle Beispielstadt e. V.",
            "street": "Musterweg 1",
            "postal_code": "12345",
            "city": "Beispielstadt",
            "notice_kind": NoticeKind.EXEMPTION,
            "notice_date": date(YEAR - 2, 5, 3),
            "notice_period": "2021 bis 2023",
            "purposes": "von Kunst und Kultur",
            **changes,
        },
    )
    books.db.commit()


def make_donation_books(
    db: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch, slug: str = "beispiel"
) -> Books:
    """Creates books of a club that may confirm donations, on 20 May.

    :param db: Database session, committed.
    :param settings: Settings of the app.
    :param monkeypatch: Moves the clock.
    :param slug: Slug of the group.
    :return: The books.
    """
    books = make_expense_books(db, settings, monkeypatch, slug)
    set_up(books)
    return books


def make_other_books(books: Books) -> Books:
    """Creates the books of another club that may confirm donations.

    :param books: The first books.
    :return: The books of the other club.
    """
    account = Account(name="Exampleton Community Band")
    books.db.add(account)
    books.db.flush()
    other = make_books(books.db, books.settings, "fremd", account)
    set_up(other)
    return other


def make_donor(
    books: Books, user: User, name: str = "Erika Beispiel", **more: Any
) -> AccountingDonor:
    """Enters a donor with a complete address and commits.

    :param books: The books.
    :param user: The treasurer.
    :param name: Their name.
    :param more: Other values of ``DonorValues``.
    :return: The donor.
    """
    entered = donors.DonorValues(name=name, **{**ADDRESS, "email": "erika@example.org", **more})
    donor = donors.create_donor(books.db, books.group.account_id, entered, user)
    books.db.commit()
    books.db.refresh(donor)
    return donor


def income(books: Books, amount: str, day: date = GIVEN) -> AccountingEntry:
    """Books money that came in as a donation.

    :param books: The books.
    :param amount: Amount.
    :param day: Day of the entry.
    :return: The entry.
    """
    entry = books.booked(
        amount, books.line("40450", amount), direction=EntryDirection.IN, booked_on=day
    )
    books.db.commit()
    return entry


def give(
    books: Books,
    donor: AccountingDonor,
    amount: str = "50.00",
    kind: DonationKind = DonationKind.MONEY,
    day: date = GIVEN,
    **more: Any,
) -> AccountingDonation:
    """Enters a donation and commits; money gets a booked entry unless one is named.

    :param books: The books.
    :param donor: The donor.
    :param amount: Amount.
    :param kind: Kind.
    :param day: Day of the donation.
    :param more: Other values of ``DonationValues``.
    :return: The donation.
    """
    if kind == DonationKind.MONEY and "entry_id" not in more:
        more["entry_id"] = income(books, amount, day).id
    if kind == DonationKind.IN_KIND:
        more = {**HORN, **more}
    values = donations.DonationValues(donor.id, kind, Decimal(amount), day, **more)
    donation = donations.create_donation(books.db, books.group, values)
    books.db.commit()
    books.db.refresh(donation)
    return donation


def confirm(books: Books, donation: AccountingDonation, user: User) -> AccountingDonationReceipt:
    """Issues the receipt for a donation and commits.

    :param books: The books.
    :param donation: The donation.
    :param user: The treasurer.
    :return: The receipt.
    """
    receipt = donation_receipts.issue(books.db, books.settings, books.group, donation.id, user)
    books.db.commit()
    books.db.refresh(donation)
    return donation_receipts.find_receipt(books.db, books.group.account_id, receipt.id)


def signature() -> io.BytesIO:
    """Draws a picture of a signature.

    :return: A PNG as it is sent.
    """
    buffer = io.BytesIO()
    Image.new("RGB", (300, 80), "white").save(buffer, "PNG")
    buffer.seek(0)
    return buffer


def machine_made(books: Books) -> None:
    """Lets the club issue receipts without a signature by hand.

    :param books: The books.
    """
    account_id = books.group.account_id
    changes = {"machine_reported_on": date(YEAR - 1, 1, 7), "signer": "Kim Kasse, Kassier"}
    donation_setup.update(books.db, account_id, changes)
    donation_setup.store_signature(books.db, books.settings, account_id, signature())
    books.db.commit()


def text_of(content: bytes) -> str:
    """Reads the text of a PDF with single spaces, so line breaks do not matter.

    :param content: The PDF.
    :return: Its text.
    """
    with pymupdf.open(stream=content, filetype="pdf") as document:
        return " ".join(" ".join(page.get_text() for page in document).split())
