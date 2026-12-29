# SPDX-License-Identifier: AGPL-3.0-or-later
"""Donors of the club (#700): who gave something, and where a receipt is made out to.

A donor is entered by hand or linked to a person of the member register; then name and address come
from there (decision of 22.12.2026) and follow every change (``donor_events.py``). Linking needs the
right to read the register besides ``buchhaltung.buchen``. An expense somebody does not want back
finds its donor by the login of the member, the address comes from the register if there is one.

A person of the register is locked before the books, the order of ``tutti.change_seq``: whoever
deletes the person holds them and then waits for the account (#1259).

Nothing here commits.
"""

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import ColumnElement, exists, func, or_, select
from sqlalchemy.orm import Session

from tutti.i18n import _
from tutti.models import (
    AccountingDonation,
    AccountingDonationReceipt,
    AccountingDonor,
    AccountingExpenseClaim,
    ContactKind,
    Group,
    RegisterContact,
    RegisterPerson,
    Sharing,
    User,
)
from tutti.modules.buchhaltung import events  # noqa: F401  (registers the change numbers)
from tutti.modules.buchhaltung.books import account_of
from tutti.modules.buchhaltung.donor_events import register_values
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.setup import lock_books
from tutti.modules.mitglieder.access import MODULE_KEY as REGISTER_MODULE
from tutti.modules.mitglieder.access import can_read_register
from tutti.modules.mitglieder.events import lock_people

PAGE_SIZE = 50
EMAIL = re.compile(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+")
# Longest texts; the names are those of ``AccountingDonor``
TEXT_LIMITS = {
    "name": 250,
    "street": 200,
    "postal_code": 32,
    "city": 120,
    "country": 120,
    "email": 254,
}
ADDRESS = ("street", "postal_code", "city", "country")
# How a donor from Germany is written, their receipt names no country
HOME = ("", "deutschland", "germany", "de")


@dataclass(frozen=True)
class DonorValues:
    """What a user enters for a donor; the names are those of ``AccountingDonor``.

    :param person_id: Person of the member register; name and address are taken from there then.
    """

    name: str = ""
    street: str = ""
    postal_code: str = ""
    city: str = ""
    country: str = ""
    email: str = ""
    person_id: uuid.UUID | None = None


@dataclass(frozen=True)
class DonorRow:
    """A donor with what they gave.

    :param donor: The donor.
    :param donations: Number of donations.
    :param total: Their sum.
    :param last_on: Day of the last one.
    """

    donor: AccountingDonor
    donations: int = 0
    total: Decimal = Decimal("0.00")
    last_on: date | None = None


@dataclass(frozen=True)
class DonorPage:
    """One page of the donors.

    :param rows: Donors by name.
    :param total: Number of matching donors.
    :param page: Number of the page, from 1.
    :param pages: Number of pages, at least 1.
    """

    rows: Sequence[DonorRow]
    total: int
    page: int
    pages: int


def missing_address(donor: AccountingDonor) -> bool:
    """Tells whether a receipt cannot be made out to a donor yet.

    :param donor: The donor.
    :return: Whether a part of the address is missing.
    """
    return not (donor.name and donor.street and donor.postal_code and donor.city)


# ---- the member register -------------------------------------------------------------------


def register_on(db: Session, books_id: uuid.UUID) -> bool:
    """Tells whether the club uses the member register.

    :param db: Database session.
    :param books_id: The books.
    :return: Whether the module is on in one of its groups.
    """
    return bool(
        db.scalar(
            select(
                exists().where(
                    Group.account_id == account_of(db, books_id),
                    Group.enabled_modules.any(REGISTER_MODULE),
                )
            )
        )
    )


def register_people(db: Session, books_id: uuid.UUID, user: User) -> Sequence[RegisterPerson]:
    """Lists the people of the register who can be linked with a donor.

    :param db: Database session.
    :param books_id: The books.
    :param user: Who chooses; without the right to read the register the list is empty.
    :return: People by last name who are no donor of these books yet.
    """
    if not can_read_register(db, user, account_of(db, books_id)):
        return []
    person, donor = RegisterPerson, AccountingDonor
    return db.scalars(
        select(person)
        .where(
            person.account_id == account_of(db, books_id),
            person.erased_on.is_(None),
            ~exists().where(donor.person_id == person.id, donor.books_id == books_id),
        )
        .order_by(person.last_name, person.first_name, person.id)
    ).all()


def _take_from_register(donor: AccountingDonor, person: RegisterPerson) -> None:
    """Links a donor and copies name and address.

    :param donor: The donor.
    :param person: The person of the register.
    """
    donor.person_id = person.id
    donor.user_id = person.user_id or donor.user_id
    for name, value in register_values(person).items():
        setattr(donor, name, value)


def _shared_email(db: Session, person_id: uuid.UUID) -> str:
    """Finds the email address of a person that the club may see.

    :param db: Database session.
    :param person_id: Person of the register.
    :return: The first address that is not only for the board, empty for none.
    """
    contact = RegisterContact
    return (
        db.scalar(
            select(contact.value)
            .where(
                contact.person_id == person_id,
                contact.kind == ContactKind.EMAIL,
                contact.sharing.in_((Sharing.CLUB, Sharing.ASSOCIATION)),
            )
            .order_by(contact.position, contact.id)
            .limit(1)
        )
        or ""
    )


def _hold_people(db: Session, books_id: uuid.UUID, which: ColumnElement[bool]) -> set[uuid.UUID]:
    """Locks people of the register a donor is, was or will be linked with, before the books.

    :param db: Database session, the books are not locked yet.
    :param books_id: The books.
    :param which: Condition on ``RegisterPerson``.
    :return: Ids of the people.
    """
    person = RegisterPerson
    found = set(
        db.scalars(select(person.id).where(person.account_id == account_of(db, books_id), which))
    )
    lock_people(db, found)
    return found


def hold_member(db: Session, books_id: uuid.UUID, claim_id: uuid.UUID) -> None:
    """Locks the person of the member who handed in a claim, before the claim is approved.

    The approval may make a donor of the member (``donor_of_user``), with the books locked.

    :param db: Database session, the books are not locked yet.
    :param books_id: The books.
    :param claim_id: The claim.
    """
    claim = AccountingExpenseClaim
    member = select(claim.user_id).where(claim.id == claim_id, claim.books_id == books_id)
    _hold_people(db, books_id, RegisterPerson.user_id.in_(member))


def _find_person(
    db: Session, books_id: uuid.UUID, person_id: uuid.UUID, user: User, donor: AccountingDonor
) -> RegisterPerson:
    """Loads the person a donor is linked with.

    :param db: Database session with the person (``_hold_people``) and the books locked.
    :param books_id: The books.
    :param person_id: Id as sent.
    :param user: Who links them.
    :param donor: The donor.
    :return: The person.
    :raises AccountingError: When the user may not see the person, there is none with this id, or
        the person is another donor already.
    """
    person = None
    if can_read_register(db, user, account_of(db, books_id)):
        # Fresh: the person may have changed or gone while this request waited for the lock
        person = db.get(RegisterPerson, person_id, populate_existing=True)
    if (
        person is None
        or person.account_id != account_of(db, books_id)
        or person.erased_on is not None
    ):
        raise AccountingError(
            _("Diese Person steht nicht in der Mitgliederkartei."), field="person_id"
        )
    taken = db.scalar(
        select(AccountingDonor.id).where(
            AccountingDonor.books_id == books_id,
            AccountingDonor.person_id == person.id,
            AccountingDonor.id != donor.id,
        )
    )
    if taken is not None:
        raise AccountingError(
            _("Diese Person ist schon als Spender eingetragen."),
            409,
            "person_id",
            api_code="already_exists",
        )
    return person


def donor_of_user(db: Session, books_id: uuid.UUID, user: User) -> AccountingDonor:
    """Finds the donor a member is, and creates it if needed.

    :param db: Database session with the person (``hold_member``) and the books locked.
    :param books_id: The books.
    :param user: The member.
    :return: The donor, flushed; without a record in the register only the name is known.
    """
    donor, person = AccountingDonor, None
    if register_on(db, books_id):
        person_account = account_of(db, books_id)
        person = db.scalar(
            select(RegisterPerson).where(
                RegisterPerson.account_id == person_account,
                RegisterPerson.user_id == user.id,
                RegisterPerson.erased_on.is_(None),
            )
        )
    own = donor.user_id == user.id
    found = db.scalars(
        select(donor)
        .where(
            donor.books_id == books_id,
            or_(own, donor.person_id == person.id) if person else own,
        )
        .order_by(donor.person_id.is_(None), donor.created_at, donor.id)
    ).first()
    if found is not None:
        found.user_id = user.id
        db.flush()
        return found
    row = AccountingDonor(books_id=books_id, user_id=user.id, name=user.display_name[:250])
    if person is not None and (person.first_name or person.last_name):
        _take_from_register(row, person)
        row.email = _shared_email(db, person.id)
    db.add(row)
    db.flush()
    return row


# ---- list, find, change --------------------------------------------------------------------


def _with_sums(db: Session, donors: Sequence[AccountingDonor]) -> list[DonorRow]:
    """Adds number and sum of the donations.

    :param db: Database session.
    :param donors: The donors.
    :return: The rows in the same order.
    """
    donation = AccountingDonation
    sums = {
        donor_id: (count, total, last)
        for donor_id, count, total, last in db.execute(
            select(
                donation.donor_id,
                func.count(),
                func.sum(donation.amount),
                func.max(donation.donated_on),
            )
            .where(donation.donor_id.in_([donor.id for donor in donors]))
            .group_by(donation.donor_id)
        )
    }
    return [DonorRow(donor, *sums.get(donor.id, ())) for donor in donors]


def list_donors(
    db: Session,
    books_id: uuid.UUID,
    *,
    text: str = "",
    page: int = 1,
    page_size: int = PAGE_SIZE,
) -> DonorPage:
    """Lists the donors of the club.

    :param db: Database session.
    :param books_id: The books.
    :param text: Part of name, city or email address.
    :param page: Page from 1; beyond the last the last is returned.
    :param page_size: Donors per page.
    :return: The page.
    """
    donor = AccountingDonor
    conditions = [donor.books_id == books_id]
    if text := text.strip():
        conditions.append(
            or_(
                *(
                    column.icontains(text, autoescape=True)
                    for column in (donor.name, donor.city, donor.email)
                )
            )
        )
    total = db.scalar(select(func.count()).select_from(donor).where(*conditions)) or 0
    pages = max(1, -(-total // page_size))
    page = min(max(1, page), pages)
    rows = db.scalars(
        select(donor)
        .where(*conditions)
        .order_by(func.lower(donor.name), donor.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return DonorPage(_with_sums(db, rows), total, page, pages)


def all_donors(db: Session, books_id: uuid.UUID) -> Sequence[AccountingDonor]:
    """Lists every donor for the select of a form.

    :param db: Database session.
    :param books_id: The books.
    :return: Donors by name.
    """
    donor = AccountingDonor
    return db.scalars(
        select(donor).where(donor.books_id == books_id).order_by(func.lower(donor.name), donor.id)
    ).all()


def find_donor(db: Session, books_id: uuid.UUID, donor_id: uuid.UUID) -> DonorRow:
    """Loads a donor of the club.

    :param db: Database session.
    :param books_id: The books.
    :param donor_id: Its id.
    :return: The donor, freshly read.
    :raises UnknownObjectError: When the club has none with this id.
    """
    donor = db.get(AccountingDonor, donor_id, populate_existing=True)
    if donor is None or donor.books_id != books_id:
        raise UnknownObjectError
    return _with_sums(db, [donor])[0]


def _fill(
    db: Session, books_id: uuid.UUID, donor: AccountingDonor, values: DonorValues, user: User
) -> None:
    """Checks what was entered and writes it into a donor.

    :param db: Database session.
    :param books_id: The books.
    :param donor: The donor.
    :param values: What was entered; of a linked donor only the email address counts.
    :param user: Who enters it.
    :raises AccountingError: For a missing name, a text that is too long, a bad address or person.
    """
    texts = {name: " ".join(getattr(values, name).split()) for name in TEXT_LIMITS}
    for name, limit in TEXT_LIMITS.items():
        if len(texts[name]) > limit:
            raise AccountingError(
                _("Der Text darf höchstens %(max)s Zeichen lang sein.") % {"max": limit},
                field=name,
            )
    if texts["email"] and not EMAIL.fullmatch(texts["email"]):
        raise AccountingError(_("Die E-Mail-Adresse ist ungültig."), field="email")
    email_before = donor.email or ""
    donor.email = texts["email"]
    if values.person_id is not None:
        if values.person_id != donor.person_id:
            person = _find_person(db, books_id, values.person_id, user, donor)
            _take_from_register(donor, person)
            if not (donor.name or "").strip():
                raise AccountingError(_("Bitte gib einen Namen ein."), field="person_id")
            donor.email = donor.email or email_before or _shared_email(db, person.id)
        return
    donor.person_id = None
    if not texts["name"]:
        raise AccountingError(_("Bitte gib einen Namen ein."), field="name")
    for name in ("name", *ADDRESS):
        setattr(donor, name, texts[name])


def create_donor(
    db: Session, books_id: uuid.UUID, values: DonorValues, user: User
) -> AccountingDonor:
    """Creates a donor.

    :param db: Database session.
    :param books_id: The books.
    :param values: What was entered.
    :param user: Who enters it.
    :return: The donor, flushed.
    :raises AccountingError: See ``_fill``.
    """
    if values.person_id is not None:
        _hold_people(db, books_id, RegisterPerson.id == values.person_id)
    lock_books(db, books_id)
    donor = AccountingDonor(id=uuid.uuid4(), books_id=books_id)
    _fill(db, books_id, donor, values, user)
    db.add(donor)
    db.flush()
    return donor


def lock_donor(
    db: Session,
    books_id: uuid.UUID,
    donor_id: uuid.UUID,
    version: int | None = None,
    person_id: uuid.UUID | None = None,
) -> AccountingDonor:
    """Locks the person of a donor and the books, and loads the donor for a change.

    :param db: Database session.
    :param books_id: The books.
    :param donor_id: Its id.
    :param version: Change number the page showed.
    :param person_id: The person the donor will be linked with, ``None`` for none or the same.
    :return: The donor, freshly read.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When it was changed meanwhile.
    """
    linked = select(AccountingDonor.person_id).where(AccountingDonor.id == donor_id)
    people = or_(RegisterPerson.id.in_(linked), RegisterPerson.id == person_id)
    held = _hold_people(db, books_id, people)
    lock_books(db, books_id)
    donor = find_donor(db, books_id, donor_id).donor
    if (version is not None and version != donor.change_seq) or (
        # Linked with somebody else during the wait: that person would be locked too late
        donor.person_id is not None and donor.person_id not in held
    ):
        raise AccountingError(
            _("Der Spender hat sich inzwischen geändert. Bitte sieh ihn dir noch einmal an."),
            409,
            api_code="version_conflict",
        )
    return donor


def update_donor(
    db: Session,
    books_id: uuid.UUID,
    donor_id: uuid.UUID,
    values: DonorValues,
    user: User,
    version: int | None = None,
) -> AccountingDonor:
    """Changes a donor; receipts issued before keep name and address as they were.

    :param db: Database session.
    :param books_id: The books.
    :param donor_id: Its id.
    :param values: All values, also the unchanged ones; without a person the link goes, name and
        address then are what was entered.
    :param user: Who changes it.
    :param version: Change number the page showed.
    :return: The donor, flushed.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: See ``_fill``.
    """
    donor = lock_donor(db, books_id, donor_id, version, values.person_id)
    _fill(db, books_id, donor, values, user)
    db.flush()
    return donor


def delete_donor(
    db: Session, books_id: uuid.UUID, donor_id: uuid.UUID, version: int | None = None
) -> None:
    """Deletes a donor entered by mistake.

    :param db: Database session.
    :param books_id: The books.
    :param donor_id: Its id.
    :param version: Change number the page showed.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When there are donations or receipts of them.
    """
    donor = lock_donor(db, books_id, donor_id, version)
    used = or_(
        exists().where(AccountingDonation.donor_id == donor.id),
        exists().where(AccountingDonationReceipt.donor_id == donor.id),
    )
    if db.scalar(select(used)):
        raise AccountingError(
            _("Zu diesem Spender gibt es Spenden. Er lässt sich nicht löschen."),
            409,
            api_code="in_use",
        )
    db.delete(donor)
    db.flush()
