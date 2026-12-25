# SPDX-License-Identifier: AGPL-3.0-or-later
"""The forms of a donation and of a donor (#700).

A donor who is not in the list yet is entered in the form of the donation itself: whoever books a
gift from the bank should not have to leave the page first. A refused form is shown again with what
was typed. ``static/js/donation-form.js`` hides what does not apply; without it the services ignore
those fields.
"""

import uuid
from decimal import Decimal
from typing import Annotated

from fastapi import UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from tutti.models import AccountingDonation, AccountingDonor, DonationKind, DonationOrigin, User
from tutti.modules.buchhaltung.donations import DonationValues
from tutti.modules.buchhaltung.donors import DonorValues, create_donor
from tutti.modules.buchhaltung.reading import (
    read_amount,
    read_choice,
    read_day,
    read_id,
    read_optional,
)

Short = Annotated[str, Field(max_length=100)]
Text = Annotated[str, Field(max_length=1000)]

# Value of the select "Spender" for somebody who is not in the list
NEW_DONOR = "new"


class DonorForm(BaseModel):
    """The fields of a donor as text; the names are those of ``DonorValues``."""

    name: Text = ""
    street: Text = ""
    postal_code: Text = ""
    city: Text = ""
    country: Text = ""
    email: Text = ""
    person_id: Short = ""
    version: Short = ""


class DonationForm(DonorForm):
    """The fields of a donation as text, with those of a new donor.

    ``transaction`` is the credit of the bank the donation is booked from; amount, day and kind are
    fixed then, and ``ledger_account_id`` and ``cost_center_id`` say what it is booked on.
    """

    donor_id: Short = ""
    kind: Short = DonationKind.MONEY.value
    amount: Short = ""
    donated_on: Short = ""
    purpose: Text = ""
    entry_id: Short = ""
    description: Text = ""
    age: Text = ""
    condition: Text = ""
    purchase_price: Short = ""
    origin: Short = ""
    valuation: Text = ""
    document_id: Short = ""
    transaction: Short = ""
    ledger_account_id: Short = ""
    cost_center_id: Short = ""


class DonationUpload(DonationForm):
    """The form with the invoice or report about a thing."""

    document: UploadFile | None = None


def donor_form_of(donor: AccountingDonor) -> DonorForm:
    """Fills the form with a donor.

    :param donor: The donor.
    :return: The form.
    """
    return DonorForm(
        name=donor.name,
        street=donor.street,
        postal_code=donor.postal_code,
        city=donor.city,
        country=donor.country,
        email=donor.email,
        person_id=str(donor.person_id or ""),
        version=str(donor.change_seq),
    )


def read_donor(form: DonorForm) -> DonorValues:
    """Reads the fields of a donor.

    :param form: The form.
    :return: The values, not checked yet.
    :raises AccountingError: When the person was not chosen from the list.
    """
    return DonorValues(
        name=form.name,
        street=form.street,
        postal_code=form.postal_code,
        city=form.city,
        country=form.country,
        email=form.email,
        person_id=read_id(form.person_id, "person_id") if form.person_id else None,
    )


def chosen_donor(db: Session, account_id: uuid.UUID, form: DonationForm, user: User) -> uuid.UUID:
    """Finds the donor of a donation and enters a new one.

    :param db: Database session.
    :param account_id: The account.
    :param form: The form.
    :param user: Who enters it.
    :return: Id of the donor.
    :raises AccountingError: When none was chosen or the new one is refused.
    """
    if form.donor_id == NEW_DONOR:
        return create_donor(db, account_id, read_donor(form), user).id
    return read_id(form.donor_id, "donor_id")


def donation_form_of(donation: AccountingDonation) -> DonationForm:
    """Fills the form with a donation.

    :param donation: The donation.
    :return: The form.
    """
    return DonationForm(
        donor_id=str(donation.donor_id),
        kind=donation.kind.value,
        amount=amount_text(donation.amount),
        donated_on=donation.donated_on.isoformat(),
        purpose=donation.purpose,
        entry_id=str(donation.entry_id or ""),
        description=donation.description,
        age=donation.age,
        condition=donation.condition,
        purchase_price=amount_text(donation.purchase_price),
        origin=donation.origin.value if donation.origin else "",
        valuation=donation.valuation,
        document_id=str(donation.document_id or ""),
        version=str(donation.change_seq),
    )


def amount_text(amount: Decimal | None) -> str:
    """Writes an amount the way a form field shows it.

    :param amount: The amount.
    :return: For example ``1234,50``, without dots between the thousands; empty for none.
    """
    return "" if amount is None else f"{amount:.2f}".replace(".", ",")


def read_donation(form: DonationForm, donor_id: uuid.UUID) -> DonationValues:
    """Reads the fields of a donation.

    :param form: The form.
    :param donor_id: The donor (``chosen_donor``).
    :return: The values, not checked yet.
    :raises AccountingError: When something is no number, no day or not in its list.
    """
    kind = read_choice(DonationKind, form.kind, "kind")
    thing, money = kind == DonationKind.IN_KIND, kind == DonationKind.MONEY
    return DonationValues(
        donor_id=donor_id,
        kind=kind,
        amount=read_amount(form.amount, "amount"),
        donated_on=read_day(form.donated_on, "donated_on"),
        purpose=form.purpose,
        entry_id=read_id(form.entry_id, "entry_id") if money and form.entry_id else None,
        description=form.description,
        age=form.age,
        condition=form.condition,
        purchase_price=(
            read_amount(form.purchase_price, "purchase_price")
            if thing and form.purchase_price.strip()
            else None
        ),
        origin=read_optional(DonationOrigin, form.origin, "origin") if thing else None,
        valuation=form.valuation,
        document_id=read_id(form.document_id, "document_id")
        if thing and form.document_id
        else None,
    )
