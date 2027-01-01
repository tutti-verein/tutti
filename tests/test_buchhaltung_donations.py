# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of donors and donations (#700); the receipts are in ``…_donation_receipts.py``."""

from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.accounting_helpers import Books
from tests.bank_helpers import Move, camt
from tests.donation_helpers import GIVEN, confirm, give, income, make_donation_books, make_donor
from tests.expense_helpers import approve, ask_twice_from, hand_in, join
from tests.factories import make_user
from tests.register_link_helpers import make_person
from tests.test_buchhaltung_bank import only
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.models import (
    AccountingBankTransaction,
    AccountingDonation,
    AccountingDonor,
    BankTransactionStatus,
    DonationKind,
    DonationOrigin,
    EntryDirection,
    EntryStatus,
    ExpenseStatus,
    ObjectEvent,
    RegisterPerson,
    User,
)
from tutti.modules import switch_modules
from tutti.modules.buchhaltung import bank_imports, donations, donors, entries, expenses
from tutti.modules.buchhaltung.documents import count_unlinked, delete_document
from tutti.modules.buchhaltung.donations import DonationState
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.reversal import reverse_entry

MONEY, IN_KIND, WAIVER = DonationKind.MONEY, DonationKind.IN_KIND, DonationKind.EXPENSE_WAIVER


@pytest.fixture
def books(db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Books:
    """Creates books of a club that may confirm donations.

    :param db_session: Database session.
    :param settings: Settings of the app.
    :param monkeypatch: Moves the clock.
    :return: The books.
    """
    return make_donation_books(db_session, settings, monkeypatch)


@pytest.fixture
def kim(books: Books) -> User:
    """Creates the treasurer; the standard role also reads the member register.

    :param books: The books.
    :return: The treasurer.
    """
    switch_modules(books.db, books.group, [*books.group.enabled_modules, "mitglieder"])
    return join(books, "Kim Kasse", "kassier")


def person(books: Books, user: User | None = None, number: str = "1") -> RegisterPerson:
    """Creates a person of the register with an address.

    :param books: The books.
    :param user: Their login.
    :param number: Member number.
    :return: The person.
    """
    row = make_person(books.db, books.group.account, number, "Muster", user)
    row.street, row.postal_code, row.city = "Gasse 3", "54321", "Musterhausen"
    books.db.commit()
    return row


def state_of(books: Books, donation: AccountingDonation) -> DonationState:
    """Reads the state of a donation.

    :param books: The books.
    :param donation: The donation.
    :return: The state.
    """
    return donations.find_donation(books.db, books.group.books_id, donation.id).state


# ---- donors --------------------------------------------------------------------------------


def test_a_donor_follows_the_register(books: Books, kim: User) -> None:
    """Name and address come from there and change with it; an erasure leaves the copy alone."""
    db, books_id = books.db, books.group.books_id
    erika = person(books)
    assert donors.register_people(db, books_id, kim) == [erika]

    donor = make_donor(books, kim, "wird ersetzt", person_id=erika.id)
    assert (donor.name, donor.street, donor.city) == ("Erika Muster", "Gasse 3", "Musterhausen")
    assert donor.email == "erika@example.org"
    assert donors.register_people(db, books_id, kim) == []
    before = donor.change_seq

    erika.street = "Gasse 4"
    db.commit()
    db.refresh(donor)
    assert donor.street == "Gasse 4" and donor.change_seq > before

    erika.first_name, erika.last_name, erika.street = "", "", ""
    erika.erased_on = date(2026, 5, 19)
    db.commit()
    db.refresh(donor)
    assert (donor.name, donor.street) == ("Erika Muster", "Gasse 4")

    # Back in the club (#1067): only what is entered anew reaches the donor
    erika.first_name, erika.last_name, erika.erased_on = "Erika", "Neu", None
    erika.memo = "Wieder dabei"
    db.commit()
    db.refresh(donor)
    assert (donor.name, donor.street, donor.city) == ("Erika Neu", "Gasse 4", "Musterhausen")
    erika.street, erika.city = "Neuweg 2", "Beispielstadt"
    db.commit()
    db.refresh(donor)
    assert (donor.street, donor.city) == ("Neuweg 2", "Beispielstadt")


def test_linking_needs_the_right_to_read_the_register(books: Books, kim: User) -> None:
    """Whoever lacks it gets the answer of an unknown person, as for one of another club."""
    erika, plain = person(books), join(books, "Pia Plan")
    assert donors.register_people(books.db, books.group.books_id, plain) == []
    with pytest.raises(AccountingError) as failed:
        make_donor(books, plain, person_id=erika.id)
    assert failed.value.field == "person_id"
    make_donor(books, kim, person_id=erika.id)
    with pytest.raises(AccountingError, match="schon als Spender"):
        make_donor(books, kim, person_id=erika.id)


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"name": "  "}, "name"),
        ({"email": "keine"}, "email"),
        ({"email": "a@example.org, b@example.org"}, "email"),
        ({"city": "x" * 121}, "city"),
    ],
)
def test_bad_donors_are_refused(
    books: Books, kim: User, changes: dict[str, Any], field: str
) -> None:
    """The error names the field."""
    with pytest.raises(AccountingError) as failed:
        make_donor(books, kim, **changes)
    assert failed.value.field == field


def test_a_donor_with_donations_stays(books: Books, kim: User) -> None:
    """Without any they can be deleted; the list sums what they gave."""
    db, books_id = books.db, books.group.books_id
    donor, other = make_donor(books, kim), make_donor(books, kim, "Olga Ohne", email="")
    give(books, donor, "50.00")
    give(books, donor, "20.00", day=date(2026, 5, 5))
    page = donors.list_donors(db, books_id, text="erika")
    assert [(row.donations, row.total, row.last_on) for row in page.rows] == [
        (2, Decimal("70.00"), date(2026, 5, 5))
    ]
    with pytest.raises(AccountingError, match="Spenden"):
        donors.delete_donor(db, books_id, donor.id)
    with pytest.raises(AccountingError, match="inzwischen geändert"):
        donors.delete_donor(db, books_id, other.id, other.change_seq - 1)
    donors.delete_donor(db, books_id, other.id, other.change_seq)
    db.commit()
    assert donors.all_donors(db, books_id) == [donor]


def test_donors_of_another_club_are_unknown(books: Books, kim: User) -> None:
    """The other club gets the answer of an unknown id."""
    donor = make_donor(books, kim)
    other = create_account(books.db, "Brassband Musterhausen", [make_user(books.db, "Olivia")])
    with pytest.raises(UnknownObjectError):
        donors.find_donor(books.db, other.id, donor.id)


# ---- donations -----------------------------------------------------------------------------


def test_money_needs_a_booked_entry(books: Books, kim: User) -> None:
    """Without one it waits; once linked it can be confirmed; after a reversal it waits again."""
    db, group = books.db, books.group
    donor = make_donor(books, kim)
    donation = give(books, donor, "50.00", entry_id=None)
    assert state_of(books, donation) == DonationState.UNBOOKED

    entry = income(books, "80.00")
    assert donations.linkable_entries(db, group.books_id, donation) == [entry]
    donations.link_entry(db, group, donation.id, entry.id, donation.change_seq)
    db.commit()
    assert state_of(books, donation) == DonationState.OPEN
    assert donations.free_amount(db, entry) == Decimal("30.00")

    with pytest.raises(AccountingError, match="nur noch 30,00"):
        give(books, donor, "30.01", entry_id=entry.id)
    give(books, donor, "30.00", entry_id=entry.id)
    assert donations.linkable_entries(db, group.books_id) == []

    reverse_entry(db, group, entry, date(2026, 5, 20), "zurückgegeben")
    db.commit()
    assert state_of(books, donation) == DonationState.UNBOOKED


def test_an_expense_is_no_donation(books: Books, kim: User) -> None:
    """Only income that stands holds one."""
    entry = books.booked()
    with pytest.raises(AccountingError) as failed:
        give(books, make_donor(books, kim), entry_id=entry.id)
    assert failed.value.field == "entry_id"


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"description": " "}, "description"),
        ({"condition": ""}, "condition"),
        ({"origin": None}, "origin"),
        ({"valuation": ""}, "valuation"),
        ({"purchase_price": Decimal("-1")}, "purchase_price"),
        ({"day": date(2026, 5, 21)}, "donated_on"),
    ],
)
def test_a_thing_needs_its_details(
    books: Books, kim: User, changes: dict[str, Any], field: str
) -> None:
    """The receipt has to name them, so they cannot be missing."""
    with pytest.raises(AccountingError) as failed:
        give(books, make_donor(books, kim), "750.00", IN_KIND, **changes)
    assert failed.value.field == field


def test_a_thing_keeps_its_document_and_money_no_details(books: Books, kim: User) -> None:
    """The document leaves the inbox and cannot be deleted; other kinds drop these fields."""
    db, donor, document = books.db, make_donor(books, kim), books.document()
    db.commit()
    assert count_unlinked(db, books.group.books_id) == 1
    give(books, donor, "750.00", IN_KIND, document_id=document.id)
    assert count_unlinked(db, books.group.books_id) == 0
    with pytest.raises(AccountingError, match="Sachspende"):
        delete_document(db, books.settings, books.group, document)
    money = give(books, donor, description="Horn", origin=DonationOrigin.PRIVATE)
    assert (money.description, money.origin) == ("", None)


def test_a_confirmed_donation_is_frozen(books: Books, kim: User) -> None:
    """Neither changed nor deleted; the entry may be exchanged but not removed."""
    db, group, donor = books.db, books.group, make_donor(books, kim)
    donation = give(books, donor)
    confirm(books, donation, kim)
    values = donations.DonationValues(donor.id, MONEY, Decimal("60.00"), GIVEN)
    for refused in (
        lambda: donations.update_donation(db, group, donation.id, values),
        lambda: donations.delete_donation(db, group, donation.id),
        lambda: donations.link_entry(db, group, donation.id, None),
    ):
        with pytest.raises(AccountingError):
            refused()
    reverse_entry(db, group, donation.entry, date(2026, 5, 20), "falsches Konto")
    db.commit()
    assert state_of(books, donation) == DonationState.REVERSED
    donations.link_entry(db, group, donation.id, income(books, "50.00").id)
    db.commit()
    assert state_of(books, donation) == DonationState.CONFIRMED


def test_changes_are_recorded(books: Books, kim: User) -> None:
    """The history shows old and new values, an outdated form is refused."""
    db, donor = books.db, make_donor(books, kim)
    donation = give(books, donor, "50.00", WAIVER)
    seen = donation.change_seq
    values = donations.DonationValues(donor.id, WAIVER, Decimal("60.00"), GIVEN, purpose="Reise")
    donations.update_donation(db, books.group, donation.id, values, seen)
    db.commit()
    event = db.scalars(
        select(ObjectEvent).where(
            ObjectEvent.event == "updated", ObjectEvent.object_id == donation.id
        )
    ).one()
    assert event.data["changes"] == {"amount": ["50.00", "60.00"], "purpose": ["", "Reise"]}
    with pytest.raises(AccountingError, match="inzwischen geändert"):
        donations.update_donation(db, books.group, donation.id, values, seen)
    donations.delete_donation(db, books.group, donation.id)
    db.commit()
    assert db.get(AccountingDonation, donation.id) is None


def test_the_list_filters_and_sums(books: Books, kim: User) -> None:
    """By year, state, kind and text; the sum covers all matching ones, not only the page."""
    db, books_id = books.db, books.group.books_id
    erika, olga = make_donor(books, kim), make_donor(books, kim, "Olga Beispiel")
    give(books, erika, "50.00")
    give(books, erika, "20.00", WAIVER, date(2025, 12, 31))
    horn = give(books, olga, "750.00", IN_KIND)
    confirm(books, horn, kim)
    waiting = give(books, olga, "5.00", entry_id=None)

    def found(**wanted: Any) -> tuple[int, Decimal]:
        """Reads number and sum of the matching donations."""
        page = donations.list_donations(db, books_id, page_size=1, **wanted)
        return page.total, page.amount

    assert found() == (4, Decimal("825.00"))
    assert found(year=2025) == (1, Decimal("20.00"))
    assert found(state=DonationState.OPEN) == (2, Decimal("70.00"))
    assert found(state=DonationState.CONFIRMED) == (1, Decimal("750.00"))
    assert found(state=DonationState.UNBOOKED) == (1, Decimal("5.00"))
    assert found(kind=IN_KIND, text="tenorhorn") == (1, Decimal("750.00"))
    assert found(donor_id=erika.id) == (2, Decimal("70.00"))
    assert donations.years(db, books_id) == [2026, 2025]
    row = donations.find_donation(db, books_id, waiting.id)
    assert row.simplified and not donations.find_donation(db, books_id, horn.id).simplified


# ---- from the bank and from expenses -------------------------------------------------------


def test_a_transaction_becomes_a_booked_donation(books: Books, kim: User) -> None:
    """Entry, assignment and donation in one step; a second time is refused."""
    db, group = books.db, books.group
    content = camt([Move(GIVEN, "150.00", "Erika Beispiel")], opening=None)
    bank_imports.import_statement(db, books.settings, group, books.bank.id, content, "a.xml")
    db.commit()
    transaction = db.scalars(select(AccountingBankTransaction)).one()
    donor, ledger = make_donor(books, kim), books.ledger("40450").id
    assert donations.usual_ledger(db, group.books_id) == ledger

    args = (transaction.id, donor.id, "Neue Noten", ledger)
    donation = donations.donate_transaction(db, group, *args, user=kim)
    db.commit()
    db.refresh(transaction)
    assert transaction.status != BankTransactionStatus.OPEN
    entry = donation.entry
    assert entry is not None and entry.status == EntryStatus.BOOKED
    assert (donation.amount, entry.text) == (
        Decimal("150.00"),
        "Spende von Erika Beispiel: Neue Noten",
    )
    assert state_of(books, donation) == DonationState.OPEN
    with pytest.raises(AccountingError, match="schon zugeordnet"):
        donations.donate_transaction(db, group, *args, user=kim)


def test_a_transaction_with_an_odd_day_becomes_a_donation(books: Books, kim: User) -> None:
    """The day comes from the statement, nobody enters it (#1183)."""
    db, group = books.db, books.group
    content = camt([Move(GIVEN, "150.00", "Erika Beispiel")], opening=None)
    bank_imports.import_statement(db, books.settings, group, books.bank.id, content, "a.xml")
    transaction = db.scalars(select(AccountingBankTransaction)).one()
    transaction.booked_on = date(26, 5, 10)
    db.commit()
    donor, ledger = make_donor(books, kim), books.ledger("40450").id

    donation = donations.donate_transaction(
        db, group, transaction.id, donor.id, "", ledger, user=kim, book=False
    )

    assert donation.donated_on == donation.entry.booked_on == date(26, 5, 10)


def test_a_draft_with_a_donation_stays_until_the_donation_goes(books: Books, kim: User) -> None:
    """Else the credit were open again and could be entered as a donation a second time."""
    db, group = books.db, books.group
    credit = only(books, Move(GIVEN, "150.00", "Erika Beispiel"))
    args = (credit.id, make_donor(books, kim).id, "", books.ledger("40450").id)
    donation = donations.donate_transaction(db, group, *args, user=kim, book=False)
    entry = donation.entry
    assert entry is not None and entry.status == EntryStatus.DRAFT
    assert state_of(books, donation) == DonationState.UNBOOKED
    with pytest.raises(AccountingError, match="zuerst die Spende"):
        entries.delete_draft(db, group, entry)
    donations.delete_donation(db, group, donation.id)
    entries.delete_draft(db, group, entry)
    db.commit()
    db.refresh(credit)
    assert credit.status == BankTransactionStatus.OPEN


@pytest.mark.parametrize("second", [False, True])
def test_a_waived_expense_becomes_a_donation(books: Books, kim: User, second: bool) -> None:
    """With the last approval; the donor takes the address from the register."""
    db = books.db
    anna = join(books, "Anna Beispiel")
    person(books, anna)
    if second:
        ask_twice_from(books, "10.00")
    claim = approve(books, hand_in(books, anna, "48.00", donate=True), kim)
    if second:
        assert donations.by_claims(db, [claim.id]) == {}
        other = join(books, "Zoe Zweite", "kassier")
        expenses.approve_second(db, books.group.books_id, claim.id, other)
        db.commit()
        db.refresh(claim)
    assert claim.status == ExpenseStatus.DONATED
    row = donations.find_donation(
        db, books.group.books_id, donations.by_claims(db, [claim.id])[claim.id]
    )
    assert (row.donation.kind, row.donation.amount) == (WAIVER, Decimal("48.00"))
    assert row.donation.donor.city == "Musterhausen" and row.state == DonationState.OPEN
    with pytest.raises(AccountingError) as failed:
        donations.update_donation(
            db,
            books.group,
            row.donation.id,
            donations.DonationValues(row.donation.donor_id, WAIVER, Decimal("49.00"), GIVEN),
        )
    assert failed.value.field == "amount"
    # The next one goes to the same donor
    approve(books, hand_in(books, anna, "5.00", donate=True), kim)
    assert len(db.scalars(select(AccountingDonor)).all()) == 1


def test_an_entry_keeps_the_money_of_its_donations(books: Books, kim: User) -> None:
    """It stays an income of at least what was donated, the rest may change."""
    donor = make_donor(books, kim)
    entry = income(books, "100.00")
    give(books, donor, "60.00", entry_id=entry.id)
    before = entries.values_of(entry)
    for changes, field in (
        ({"amount": Decimal("59.99"), "lines": [books.line("40450", "59.99")]}, "amount"),
        ({"direction": EntryDirection.OUT}, "direction"),
    ):
        with pytest.raises(AccountingError, match="Spenden über 60,00") as failed:
            entries.update_entry(books.db, books.group, entry, replace(before, **changes))
        assert failed.value.field == field
        books.db.rollback()
    less = replace(before, amount=Decimal("60.00"), lines=[books.line("40450", "60.00")])
    assert entries.update_entry(books.db, books.group, entry, less).amount == Decimal("60.00")
