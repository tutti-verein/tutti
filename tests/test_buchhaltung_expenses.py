# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the expense claims of the members (#699): handing in, deciding, bank data.

Paying is tested in ``test_buchhaltung_expense_payments.py``, the mails in
``test_buchhaltung_expense_mail.py``, routes and pages in ``…_expenses_api.py`` and
``…_expense_pages.py``.
"""

import json
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from tests.accounting_helpers import PDF, Books, move_clock
from tests.bank_helpers import MEMBER_IBAN, SHOP_IBAN
from tests.expense_helpers import (
    SPENT,
    TODAY,
    approve,
    ask_twice_from,
    hand_in,
    join,
    make_expense_books,
    upload,
    values,
)
from tests.factories import add_member, make_group, make_project, make_user
from tutti import data_crypto
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.groups.accounts import create_account, move_group
from tutti.models import (
    AccountingExpenseClaim,
    AccountingPayoutDetails,
    AccountingProposal,
    AccountingSettings,
    ExpenseStatus,
    ObjectEvent,
    ProposalStatus,
    QuotaMetric,
    User,
)
from tutti.modules import switch_modules
from tutti.modules.buchhaltung import expenses
from tutti.modules.buchhaltung.cost_centers import create_cost_center
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.quotas.usage import current


@pytest.fixture
def books(db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Books:
    """Creates books that can pay, on 20 May.

    :param db_session: Database session.
    :param settings: Settings of the app.
    :param monkeypatch: Moves the clock.
    :return: The books.
    """
    return make_expense_books(db_session, settings, monkeypatch)


@pytest.fixture
def anna(books: Books) -> User:
    """Creates a member without any special right.

    :param books: The books.
    :return: The member.
    """
    return join(books, "Anna Beispiel")


@pytest.fixture
def kim(books: Books) -> User:
    """Creates the treasurer.

    :param books: The books.
    :return: The treasurer.
    """
    return join(books, "Kim Kasse", "kassier")


def proposals(books: Books) -> list[AccountingProposal]:
    """Reads what waits to be booked.

    :param books: The books.
    :return: The open proposals.
    """
    return list(
        books.db.scalars(
            select(AccountingProposal).where(AccountingProposal.status == ProposalStatus.OPEN)
        )
    )


def events(books: Books, claim: AccountingExpenseClaim) -> list[str]:
    """Reads the history of a claim.

    :param books: The books.
    :param claim: The claim.
    :return: The events, the oldest first.
    """
    rows = books.db.scalars(
        select(ObjectEvent).where(ObjectEvent.object_id == claim.id).order_by(ObjectEvent.id)
    ).all()
    # Whatever happens, no bank data in the history
    assert MEMBER_IBAN not in json.dumps([row.data for row in rows], default=str)
    return sorted(row.event for row in rows)


def change(books: Books, claim: AccountingExpenseClaim, entered: Any, **more: Any) -> None:
    """Changes a claim and commits.

    :param books: The books.
    :param claim: The claim.
    :param entered: The values.
    :param more: Further arguments of ``expenses.change``.
    """
    account_id = books.group.account_id
    expenses.change(books.db, books.settings, account_id, claim.id, entered, **more)
    books.db.commit()
    books.db.refresh(claim)


# ---- hand in -------------------------------------------------------------------------------


def test_a_claim_from_question_to_approval(books: Books, anna: User, kim: User) -> None:
    """The member hands in and answers; only the approval makes a proposal for the books."""
    account_id = books.group.account_id
    claim = hand_in(books, anna, "12.50", cost_center_id=books.band.id)
    assert (claim.label, claim.status) == ("AL-00001", ExpenseStatus.SUBMITTED)
    assert claim.account_holder == "Anna Beispiel"
    assert claim.iban_token and MEMBER_IBAN not in claim.iban_token
    assert claim.iban_hint.endswith("3000")
    assert expenses.iban_of(books.settings, claim) == MEMBER_IBAN
    assert file_store(books.settings).size(claim.storage_key) == len(PDF)
    assert proposals(books) == []

    expenses.ask(books.db, account_id, claim.id, "Für welchen Tag?", None)
    books.db.commit()
    with pytest.raises(AccountingError) as failed:
        change(books, claim, expenses.values_of(claim), member=anna)
    assert failed.value.field == "answer"
    books.db.rollback()
    change(books, claim, expenses.values_of(claim), member=anna, answer="Den 4. Mai")
    assert (claim.status, claim.answer) == (ExpenseStatus.SUBMITTED, "Den 4. Mai")
    assert expenses.iban_of(books.settings, claim) == MEMBER_IBAN

    approve(books, claim, kim)
    assert claim.status == ExpenseStatus.APPROVED
    [proposal] = proposals(books)
    assert (proposal.amount, proposal.occurred_on) == (Decimal("12.50"), TODAY)
    assert (proposal.external_reference, proposal.counterparty) == ("AL-00001", "Anna Beispiel")
    [line] = proposal.lines
    assert line.ledger_account_id == books.ledger("68200").id
    assert line.cost_center_id == books.band.id
    assert proposal.document.document_date == SPENT
    assert events(books, claim) == ["answered", "approved", "asked", "created"]


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"amount": "0"}, "amount"),
        ({"spent_on": TODAY + timedelta(days=1)}, "spent_on"),
        ({"purpose": "  "}, "purpose"),
        ({"iban": "DE89370400440532013001"}, "iban"),
        ({"account_holder": "x" * 71}, "account_holder"),
    ],
)
def test_bad_values_name_their_field(
    books: Books, anna: User, changes: dict[str, Any], field: str
) -> None:
    """The form marks the field, and the message never repeats an IBAN."""
    with pytest.raises(AccountingError) as failed:
        hand_in(books, anna, **changes)
    assert failed.value.field == field
    assert "DE89" not in str(failed.value)


def test_a_receipt_has_to_be_a_receipt(books: Books, anna: User) -> None:
    """Anything but PDF, JPEG and PNG is refused, and leaves no file behind."""
    with pytest.raises(AccountingError) as failed:
        expenses.submit(
            books.db,
            books.settings,
            books.group.account_id,
            anna,
            values(),
            upload("bon.exe", b"MZ"),
            anna,
        )
    assert failed.value.field == "receipt"


def test_without_a_key_only_claims_without_an_iban(books: Books, anna: User) -> None:
    """A server without a key cannot keep an IBAN; doing without the money works."""
    key, books.settings.data_encryption_key = books.settings.data_encryption_key, SecretStr("")
    assert key.get_secret_value()
    with pytest.raises(data_crypto.DataLockedError):
        hand_in(books, anna)
    books.db.rollback()
    claim = hand_in(books, anna, donate=True)
    assert (claim.iban_token, claim.account_holder) == ("", "")


def test_the_bank_data_are_remembered_on_request(books: Books, anna: User) -> None:
    """The next claim takes them without typing, until the member deletes them."""
    account_id = books.group.account_id
    hand_in(books, anna)
    assert expenses.payout_details(books.db, account_id, anna.id) is None
    hand_in(books, anna, remember=True, account_holder="Familie Beispiel")
    third = hand_in(books, anna, iban="", account_holder="Familie Beispiel")
    assert expenses.iban_of(books.settings, third) == MEMBER_IBAN
    expenses.forget_payout_details(books.db, account_id, anna.id)
    books.db.commit()
    assert hand_in(books, anna, iban="").iban_token == ""
    books.db.refresh(third)
    assert third.iban_token


def test_a_remembered_iban_brings_its_holder(books: Books, anna: User) -> None:
    """The bank compares the name with the account, so it is not replaced by that of the member."""
    hand_in(books, anna, remember=True, account_holder="Familie Beispiel")
    assert hand_in(books, anna, iban="").account_holder == "Familie Beispiel"
    assert hand_in(books, anna).account_holder == "Anna Beispiel"


def test_the_treasurer_enters_one_for_a_member_of_any_group(books: Books, kim: User) -> None:
    """The money goes to the member; somebody of another club cannot be chosen."""
    youth = make_group(books.db, "jugend", "Jugendkapelle")
    paul = make_user(books.db, "Paul Jung")
    add_member(books.db, youth, paul)
    claim = hand_in(books, paul, by=kim)
    assert (claim.user_id, claim.created_by_id) == (paul.id, kim.id)
    assert claim.told_at is not None
    stranger = make_user(books.db, "Fremd")
    with pytest.raises(AccountingError) as failed:
        hand_in(books, stranger, by=kim)
    assert failed.value.field == "user_id"


def test_a_member_does_not_see_projects_of_others(books: Books, anna: User) -> None:
    """Names of projects are only offered to who may read the organisation."""
    group = books.group
    switch_modules(books.db, group, [*group.enabled_modules, "organisation"])
    project = make_project(books.db, group, "Geheimes Jubiläum")
    center = create_cost_center(
        books.db, group.account_id, name="Jubiläum", code="JUB", project=project
    )
    books.db.commit()
    account_id = group.account_id
    everything = expenses.center_choices(books.db, account_id, None)
    assert center in everything and books.festival in everything
    assert books.band in expenses.center_choices(books.db, account_id, anna)
    outsider = make_user(books.db, "Außen")
    seen = expenses.center_choices(books.db, account_id, outsider)
    assert center not in seen
    # Nor does it get out when the treasurer puts a claim there
    claim = hand_in(books, anna)
    claim.cost_center_id = center.id
    books.db.commit()
    books.db.refresh(claim)
    assert expenses.hidden_centers(books.db, outsider, [claim]) == {center.id}
    claim.cost_center_id = books.band.id
    books.db.commit()
    books.db.refresh(claim)
    assert not expenses.hidden_centers(books.db, outsider, [claim])


def test_an_old_receipt_is_a_hint(books: Books, anna: User) -> None:
    """Three months are fine to the day, and an older receipt is never refused."""
    claim = hand_in(books, anna)
    claim.created_at = datetime(2026, 8, 4, 12, tzinfo=UTC)
    assert not expenses.is_old(claim)
    claim.created_at = datetime(2026, 8, 5, 12, tzinfo=UTC)
    assert expenses.is_old(claim)
    claim.created_at, claim.spent_on = datetime(2026, 2, 1, 12, tzinfo=UTC), date(2025, 10, 31)
    assert expenses.is_old(claim)


# ---- change, delete ------------------------------------------------------------------------


def test_a_changed_claim_names_what_changed(books: Books, anna: User) -> None:
    """The history says that the bank data changed, not what they are."""
    claim = hand_in(books, anna)
    first = claim.storage_key
    change(
        books,
        claim,
        values("30.00", iban=SHOP_IBAN),
        member=anna,
        upload=upload("neu.pdf"),
    )
    assert (claim.amount, claim.filename) == (Decimal("30.00"), "neu.pdf")
    assert expenses.iban_of(books.settings, claim) == SHOP_IBAN
    assert file_store(books.settings).size(first) is None
    [event] = books.db.scalars(
        select(ObjectEvent).where(ObjectEvent.object_id == claim.id, ObjectEvent.event == "updated")
    )
    assert set(event.data["changes"]) == {"amount", "filename"}
    assert event.data["bank_data"] is True
    assert SHOP_IBAN not in json.dumps(event.data)


def test_nobody_decides_about_something_else_than_seen(books: Books, anna: User, kim: User) -> None:
    """A change while the page of the treasurer was open is a 409."""
    claim = hand_in(books, anna)
    seen = claim.change_seq
    change(books, claim, values("30.00"), member=anna, version=seen)
    with pytest.raises(AccountingError) as failed:
        expenses.approve(
            books.db,
            books.group.account_id,
            claim.id,
            books.ledger("68200").id,
            None,
            kim,
            seen,
        )
    assert failed.value.status == 409


def test_a_claim_belongs_to_its_member(books: Books, anna: User, kim: User) -> None:
    """Another member finds nothing, and an approved one stays as it is."""
    account_id, claim = books.group.account_id, hand_in(books, anna)
    with pytest.raises(UnknownObjectError):
        change(books, claim, values("1.00"), member=kim)
    with pytest.raises(UnknownObjectError):
        expenses.delete_claim(books.db, books.settings, account_id, claim.id, kim)
    approve(books, claim, kim)
    for action in (
        lambda: change(books, claim, values("1.00"), member=anna),
        lambda: expenses.delete_claim(books.db, books.settings, account_id, claim.id, anna),
    ):
        with pytest.raises(AccountingError) as failed:
            action()
        assert failed.value.status == 409
        books.db.rollback()


def test_a_deleted_claim_gives_its_room_back(books: Books, anna: User) -> None:
    """The receipt goes from the store and from the counter."""
    account_id = books.group.account_id
    before = current(books.db, account_id, QuotaMetric.STORAGE)
    claim = hand_in(books, anna)
    assert current(books.db, account_id, QuotaMetric.STORAGE) == before + len(PDF)
    key = claim.storage_key
    expenses.delete_claim(books.db, books.settings, account_id, claim.id, anna)
    books.db.commit()
    assert current(books.db, account_id, QuotaMetric.STORAGE) == before
    assert file_store(books.settings).size(key) is None


def test_the_number_of_a_deleted_claim_is_never_given_again(books: Books, anna: User) -> None:
    """Mails and history name the deleted one, so another claim must not look like it."""
    account_id, paul = books.group.account_id, join(books, "Paul Muster")
    first, second = hand_in(books, anna), hand_in(books, anna)
    for claim in (first, second):
        expenses.delete_claim(books.db, books.settings, account_id, claim.id, anna)
    books.db.commit()
    assert hand_in(books, paul).label == "AL-00003"


def test_the_numbers_go_on_in_books_without_a_counter(books: Books, anna: User) -> None:
    """An older export brings the claims but does not know the counter."""
    hand_in(books, anna)
    books.db.get_one(AccountingSettings, books.group.account_id).last_claim_number = 0
    books.db.commit()
    assert [hand_in(books, anna).number for _index in range(2)] == [2, 3]


# ---- decide --------------------------------------------------------------------------------


def test_a_second_person_from_an_amount_on(books: Books, anna: User, kim: User) -> None:
    """Neither the first approver nor who gets the money is a second person."""
    ask_twice_from(books, "100.00")
    account_id, lea = books.group.account_id, join(books, "Lea Kasse", "kassier")
    small = approve(books, hand_in(books, anna, "99.99"), kim)
    assert small.status == ExpenseStatus.APPROVED
    big = approve(books, hand_in(books, lea, "100.00"), kim)
    assert big.status == ExpenseStatus.SECOND_APPROVAL
    assert len(proposals(books)) == 1
    for user in (kim, lea):
        with pytest.raises(AccountingError) as failed:
            expenses.approve_second(books.db, account_id, big.id, user)
        assert failed.value.status == 409
        books.db.rollback()
    expenses.approve_second(books.db, account_id, big.id, join(books, "Mia Zwei"))
    books.db.commit()
    books.db.refresh(big)
    assert big.status == ExpenseStatus.APPROVED
    assert len(proposals(books)) == 2


def test_an_approval_can_be_taken_back(books: Books, anna: User, kim: User) -> None:
    """The proposal goes with it, and the claim is open again."""
    claim = approve(books, hand_in(books, anna), kim)
    assert len(proposals(books)) == 1
    expenses.take_back(books.db, books.group.account_id, claim.id)
    books.db.commit()
    books.db.refresh(claim)
    assert (claim.status, claim.approved_at) == (ExpenseStatus.SUBMITTED, None)
    assert proposals(books) == []
    approve(books, claim, kim)
    assert len(proposals(books)) == 1


def test_a_rejected_claim_keeps_no_bank_data(books: Books, anna: User) -> None:
    """The member reads the reason and may delete it; the IBAN goes at once."""
    account_id, claim = books.group.account_id, hand_in(books, anna)
    with pytest.raises(AccountingError):
        expenses.reject(books.db, account_id, claim.id, " ", expenses.OPEN)
    books.db.rollback()
    expenses.reject(books.db, account_id, claim.id, "Doppelt eingereicht", expenses.OPEN)
    books.db.commit()
    books.db.refresh(claim)
    assert claim.status == ExpenseStatus.REJECTED
    assert (claim.iban_token, claim.iban_hint, claim.account_holder) == ("", "", "")
    assert claim.reason == "Doppelt eingereicht"
    expenses.delete_claim(books.db, books.settings, account_id, claim.id, anna)
    books.db.commit()
    assert books.db.scalar(select(func.count()).select_from(AccountingExpenseClaim)) == 0


def test_a_donated_claim_makes_no_entry(books: Books, anna: User, kim: User) -> None:
    """The member does without: nothing is owed, nothing is proposed."""
    claim = approve(books, hand_in(books, anna, donate=True), kim)
    assert claim.status == ExpenseStatus.DONATED
    assert claim.done_at is not None
    assert proposals(books) == []


def test_a_donation_of_a_deleted_user_is_not_approved(books: Books, anna: User, kim: User) -> None:
    """Nobody could get a receipt for it, so the treasurer hears of it instead."""
    account_id, zoe = books.group.account_id, join(books, "Zoe Zweite", "kassier")
    ask_twice_from(books, "40.00")
    first = hand_in(books, anna, "10.00", donate=True)
    second = approve(books, hand_in(books, anna, "48.00", donate=True), kim)
    books.db.delete(anna)
    books.db.commit()

    with pytest.raises(AccountingError, match="Anna Beispiel") as failed:
        approve(books, first, kim)
    assert failed.value.status == 409
    books.db.rollback()
    with pytest.raises(AccountingError, match="Anna Beispiel"):
        expenses.approve_second(books.db, account_id, second.id, zoe)
    books.db.rollback()

    books.db.expire_all()
    assert first.status == ExpenseStatus.SUBMITTED
    assert second.status == ExpenseStatus.SECOND_APPROVAL
    # The way the message names
    expenses.reject(books.db, account_id, first.id, "Von Hand eingetragen", expenses.OPEN)
    books.db.commit()


@pytest.mark.parametrize("number", ["42052", "18000"])
def test_a_claim_is_booked_on_a_cost(books: Books, anna: User, kim: User, number: str) -> None:
    """Income and money accounts make no sense for what somebody bought."""
    claim = hand_in(books, anna)
    with pytest.raises(AccountingError) as failed:
        expenses.approve(
            books.db, books.group.account_id, claim.id, books.ledger(number).id, None, kim
        )
    assert failed.value.field == "ledger_account_id"


# ---- bank data go --------------------------------------------------------------------------


def test_the_iban_goes_some_time_after_the_end(
    books: Books, anna: User, kim: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ninety days later the nightly work deletes it, what still waits keeps it."""
    waiting, donated = hand_in(books, anna), hand_in(books, anna)
    donated.status, donated.done_at = ExpenseStatus.REIMBURSED, expenses.utc_now()
    books.db.commit()
    move_clock(monkeypatch, TODAY + timedelta(days=90))
    assert expenses.forget_bank_data(books.db) == 0
    move_clock(monkeypatch, TODAY + timedelta(days=91))
    assert expenses.forget_bank_data(books.db) == 1
    books.db.commit()
    books.db.refresh(donated)
    books.db.refresh(waiting)
    assert (donated.iban_token, bool(donated.iban_hint)) == ("", True)
    assert waiting.iban_token


def test_a_deleted_user_leaves_the_claims(books: Books, anna: User, kim: User) -> None:
    """The name stays for the books, the bank data kept for next time go."""
    claim = hand_in(books, anna, remember=True)
    books.db.delete(anna)
    books.db.commit()
    books.db.refresh(claim)
    assert (claim.user_id, claim.member_name) == (None, "Anna Beispiel")
    assert books.db.scalar(select(func.count()).select_from(AccountingPayoutDetails)) == 0
    assert approve(books, claim, kim).status == ExpenseStatus.APPROVED


def test_the_claims_stay_when_the_leading_group_goes(books: Books, anna: User, kim: User) -> None:
    """They belong to the club: the next leading group finds what it still has to pay."""
    group, claim = books.group, approve(books, hand_in(books, anna), kim)
    old_account_id = group.account_id
    youth = make_group(books.db, "jugend", "Jugendkapelle")
    assert youth.account_id == old_account_id
    move_group(books.db, group, create_account(books.db, "Neu", [make_user(books.db, "owner")]))
    books.db.commit()
    (proposal,) = proposals(books)
    assert (proposal.account_id, proposal.group_id) == (old_account_id, None)
    assert proposal.source_id == claim.id

    switch_modules(books.db, youth, [*youth.enabled_modules, "buchhaltung"])
    claim.purpose = "Kaffee und Tee"
    books.db.commit()
    books.db.expire_all()
    (proposal,) = proposals(books)
    assert (proposal.group_id, proposal.text) == (youth.id, "Kaffee und Tee")


def test_a_new_key_covers_claims_and_details(books: Books, anna: User) -> None:
    """Changing the key of the server reads the IBANs of the expenses as well."""
    claim = hand_in(books, anna, remember=True)
    old = books.settings.data_encryption_key
    details = expenses.payout_details(books.db, books.group.account_id, anna.id)
    assert details is not None and old is not None
    before = (claim.iban_token, details.iban_token)
    books.settings.data_encryption_key = SecretStr(data_crypto.new_key())
    books.settings.data_encryption_key_previous = old
    data_crypto.rekey(books.db, books.settings)
    books.db.commit()
    books.db.refresh(claim)
    books.db.refresh(details)
    assert claim.iban_token != before[0] and details.iban_token != before[1]
    assert expenses.iban_of(books.settings, claim) == MEMBER_IBAN


def change_key(books: Books) -> data_crypto.EncryptionKeys:
    """Gives the server a new key, the one until now becomes the former one.

    :param books: The books.
    :return: The new key alone, as after the end of the change.
    """
    books.settings.data_encryption_key_previous = books.settings.data_encryption_key
    books.settings.data_encryption_key = SecretStr(data_crypto.new_key())
    return data_crypto.EncryptionKeys(books.settings.data_encryption_key)


def test_a_copied_iban_gets_the_new_key(books: Books, anna: User) -> None:
    """While the key changes a claim takes the remembered IBAN and gives its own to be remembered.

    The table a copy ends up in may be through already.
    """
    first = hand_in(books, anna, remember=True)
    details = expenses.payout_details(books.db, books.group.account_id, anna.id)
    assert details is not None
    alone = change_key(books)

    copy = hand_in(books, anna, iban="")
    assert data_crypto.decrypt(alone, copy.iban_token) == MEMBER_IBAN

    expenses.change(
        books.db,
        books.settings,
        books.group.account_id,
        first.id,
        values(iban="", remember=True),
        member=anna,
    )
    books.db.commit()
    assert data_crypto.decrypt(alone, details.iban_token) == MEMBER_IBAN


def test_a_remembered_iban_no_key_fits_does_not_stop_a_claim(books: Books, anna: User) -> None:
    """It is taken as it is, the treasurer asks for the IBAN."""
    hand_in(books, anna, remember=True)
    books.settings.data_encryption_key = SecretStr(data_crypto.new_key())
    claim = hand_in(books, anna, iban="")
    assert claim.iban_token and expenses.iban_of(books.settings, claim) == ""


@pytest.mark.parametrize("again", [False, True])
def test_the_change_of_the_key_looks_for_what_is_left(
    books: Books, anna: User, monkeypatch: pytest.MonkeyPatch, again: bool
) -> None:
    """A value written with the former key behind its back is done as well, or named."""
    claim = hand_in(books, anna, remember=True)
    old = claim.iban_token
    alone = change_key(books)
    real, writes = data_crypto._locked_blocks, []

    def blocks(db: Session, column: Any) -> Iterator[Any]:
        """Goes through a table, then somebody writes to the claims, which are through already.

        :param db: Database session.
        :param column: The column of the table.
        :return: Iterator over the blocks.
        """
        yield from real(db, column)
        if column.class_ is AccountingPayoutDetails and (again or not writes):
            db.execute(update(AccountingExpenseClaim).values(iban_token=old))
            writes.append(column)

    monkeypatch.setattr(data_crypto, "_locked_blocks", blocks)
    if again:
        with pytest.raises(data_crypto.DataLockedError, match="1 value"):
            data_crypto.rekey(books.db, books.settings)
        return
    data_crypto.rekey(books.db, books.settings)
    books.db.refresh(claim)
    assert data_crypto.decrypt(alone, claim.iban_token) == MEMBER_IBAN
