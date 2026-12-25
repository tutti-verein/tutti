# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of what members owe (#720): payments, returned debits, the account of a person, the books.

The money of a payment comes from the statement or is written down by hand; a closed run proposes
its entry to the books. Clubs, people and amounts are invented.
"""

import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.accounting_helpers import Books, make_books
from tests.bank_helpers import Move, camt
from tests.factories import add_member, make_user
from tests.fee_run_helpers import CLUB_IBAN, CREDITOR, IBAN, TODAY, Club, make_club, stop_clock
from tests.test_register_fee_runs import charges, refused
from tutti.access import GroupContext
from tutti.accounting_sources import watch  # noqa: F401  (registers the session events)
from tutti.accounting_sources.service import state_of, states_of
from tutti.config import Settings
from tutti.groups.accounts import create_account, move_group
from tutti.groups.table_export import restrict
from tutti.models import (
    AccountingBankTransaction,
    AccountingProposal,
    DebitSequence,
    FeeChargeStatus,
    PaymentMethod,
    ProposalStatus,
    RegisterBankAccount,
    RegisterFeeCharge,
    RegisterFeeDebit,
    Role,
)
from tutti.modules.buchhaltung import bank_imports
from tutti.modules.mitglieder import disclosure, fee_charges, fee_preview, fee_runs, fees, people
from tutti.modules.mitglieder.access import FEES, READ
from tutti.modules.mitglieder.fee_accounting import FEE_RUN_KIND
from tutti.modules.mitglieder.fee_charges import ReturnedDebit
from tutti.modules.mitglieder.table_export import register_tables

LATER = date(2027, 3, 20)


@pytest.fixture
def club(db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Club:
    """Creates the club and stops the clock.

    :param db_session: Database session.
    :param settings: Settings of the app.
    :param monkeypatch: Patches the clock.
    :return: The club.
    """
    stop_clock(monkeypatch)
    return make_club(db_session, settings)


# ---- payments ------------------------------------------------------------------------------


def test_a_payment_by_hand_and_back(club: Club) -> None:
    """Transfer and cash settle open charges, a mistake is taken back."""
    kind = club.kind()
    anna = club.person("Anna")
    club.assign(anna, kind)
    club.closed(kind)
    (charge,) = charges(club)
    fee_charges.record_payment(
        club.db, club.ctx, [charge.id], paid_on=date(2027, 2, 27), method=PaymentMethod.CASH
    )
    assert (charge.status, charge.paid_via) == (FeeChargeStatus.PAID, PaymentMethod.CASH)
    with refused() as error:
        fee_charges.record_payment(club.db, club.ctx, [charge.id], paid_on=TODAY)
    assert error.value.api_code == "already_done"
    fee_charges.undo_payment(club.db, club.ctx, charge.id)
    assert charge.status == FeeChargeStatus.OPEN and charge.paid_on is None
    with refused():
        fee_charges.undo_payment(club.db, club.ctx, charge.id)
    for values, code in (
        ({"paid_on": None}, 422),
        ({"paid_on": date(2027, 3, 2)}, 422),
        ({"paid_on": TODAY, "method": PaymentMethod.DIRECT_DEBIT}, 422),
        ({"transaction_id": uuid.uuid4()}, 404),
    ):
        with refused(code):
            fee_charges.record_payment(club.db, club.ctx, [charge.id], **values)
    with refused(422):
        fee_charges.record_payment(club.db, club.ctx, [], paid_on=TODAY)
    with refused(404):
        fee_charges.record_payment(club.db, club.ctx, [charge.id, uuid.uuid4()], paid_on=TODAY)


def test_a_paid_charge_is_not_collected(club: Club) -> None:
    """Who transfers what the next run was to collect is left alone by it."""
    kind = club.kind()
    anna = club.payer("Anna", kind, iban="")
    club.closed(kind)
    (charge,) = charges(club)
    assert charge.to_collect
    fee_charges.record_payment(club.db, club.ctx, [charge.id], paid_on=TODAY)
    club.db.delete(club.db.get_one(RegisterBankAccount, anna.id))
    club.db.flush()
    club.bank(anna)
    assert club.preview(club.draft(kind)).positions == ()
    # Also when the payment is taken back, until somebody asks for it
    fee_charges.undo_payment(club.db, club.ctx, charge.id)
    assert club.preview(club.draft(kind)).positions == ()
    fee_charges.set_to_collect(club.db, club.account_id, charge.id, True)
    assert club.preview(club.draft(kind)).debits.count == 1


def test_a_collected_charge_is_only_opened_by_a_return(club: Club) -> None:
    """Neither a payment nor the button to collect touches what the bank debits."""
    kind = club.kind()
    club.payer("Anna", kind)
    club.closed(kind)
    (charge,) = charges(club)
    for call in (
        lambda: fee_charges.undo_payment(club.db, club.ctx, charge.id),
        lambda: fee_charges.set_to_collect(club.db, club.account_id, charge.id, True),
        lambda: fee_charges.record_payment(club.db, club.ctx, [charge.id], paid_on=TODAY),
    ):
        with refused():
            call()


def test_only_who_pays_by_direct_debit_is_collected(club: Club) -> None:
    """Somebody without that way of paying cannot be put on the list of the next run."""
    kind = club.kind()
    club.assign(club.person("Anna"), kind)
    club.closed(kind)
    (charge,) = charges(club)
    with refused():
        fee_charges.set_to_collect(club.db, club.account_id, charge.id, True)


# ---- returned debits -----------------------------------------------------------------------


def test_a_returned_debit_opens_its_charges(club: Club, monkeypatch: pytest.MonkeyPatch) -> None:
    """The charges are owed again with the fee of the bank, and the next run collects both once."""
    kind = club.kind()
    anna = club.payer("Anna", kind)
    club.assign(club.person("Lena"), kind, payer_person_id=anna.id)
    run = club.closed(kind, due_to=date(2027, 2, 28), collect_on=date(2027, 3, 4))
    (debit,) = fee_runs.run_debits(club.db, run)
    before = club.file(run)
    early = ReturnedDebit(date(2027, 3, 4))
    with refused(422):
        fee_charges.return_debit(club.db, club.ctx, run, debit.id, early)
    stop_clock(monkeypatch, LATER)
    for form in (
        ReturnedDebit(date(2027, 2, 28)),
        ReturnedDebit(date(2027, 3, 21)),
        ReturnedDebit(LATER, charge_fee=True),
        ReturnedDebit(LATER, fee=Decimal("-1")),
        ReturnedDebit(LATER, fee=Decimal("1.234")),
        ReturnedDebit(LATER, reason="x" * 201),
    ):
        with refused(422):
            fee_charges.return_debit(club.db, club.ctx, run, debit.id, form)
    form = ReturnedDebit(
        date(2027, 3, 9), " Konto  erloschen ", Decimal("4.50"), charge_fee=True, collect_again=True
    )
    fee_charges.return_debit(club.db, club.ctx, run, debit.id, form)
    assert (debit.returned_on, debit.return_reason, debit.return_fee) == (
        date(2027, 3, 9),
        "Konto erloschen",
        Decimal("4.50"),
    )
    rows = charges(club)
    assert [(each.amount, each.status, each.to_collect) for each in rows] == [
        (Decimal("30.00"), FeeChargeStatus.OPEN, True),
        (Decimal("30.00"), FeeChargeStatus.OPEN, True),
        (Decimal("4.50"), FeeChargeStatus.OPEN, True),
    ]
    with refused() as error:
        fee_charges.return_debit(club.db, club.ctx, run, debit.id, form)
    assert error.value.api_code == "already_done"
    # The record of the run stays what it was
    assert run.debit_total == Decimal("60.00") and club.file(run) == before

    second = club.closed(kind, collect_on=date(2027, 4, 1))
    (again,) = fee_runs.run_debits(club.db, second)
    assert again.amount == Decimal("64.50") and again.sequence == DebitSequence.RECURRING
    assert club.preview(club.draft(kind)).positions == ()


def test_a_returned_debit_may_just_stay_open(club: Club, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without the wish to try again no run takes the charge."""
    kind = club.kind()
    club.payer("Anna", kind)
    run = club.closed(kind, due_to=date(2027, 2, 28), collect_on=date(2027, 3, 4))
    (debit,) = fee_runs.run_debits(club.db, run)
    stop_clock(monkeypatch, LATER)
    with refused(404):
        fee_charges.return_debit(club.db, club.ctx, run, uuid.uuid4(), ReturnedDebit(LATER))
    fee_charges.return_debit(club.db, club.ctx, run, debit.id, ReturnedDebit(LATER))
    assert club.preview(club.draft(kind)).positions == ()
    (charge,) = charges(club)
    fee_charges.record_payment(club.db, club.ctx, [charge.id], paid_on=LATER)
    assert charge.status == FeeChargeStatus.PAID


def test_a_bank_may_refuse_a_debit_before_it_is_due(
    club: Club, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The file was uploaded and one account is closed: the bank says so days before (#720)."""
    kind = club.kind()
    anna = club.payer("Anna", kind)
    run = club.closed(kind)
    (debit,) = fee_runs.run_debits(club.db, run)
    bank = club.db.get_one(RegisterBankAccount, anna.id)
    assert bank.mandate_last_used == run.collect_on
    day = run.collect_on - timedelta(days=2)
    stop_clock(monkeypatch, day)
    # Whoever has not seen the refusal would let the bank and the next run collect
    with refused() as error:
        again = ReturnedDebit(day, collect_again=True)
        fee_charges.return_debit(club.db, club.ctx, run, debit.id, again)
    assert error.value.api_code == "collection_ahead" and debit.returned_on is None
    form = ReturnedDebit(day, confirm_refused=True)
    fee_charges.return_debit(club.db, club.ctx, run, debit.id, form)
    assert debit.returned_on == day
    (charge,) = charges(club)
    assert charge.status == FeeChargeStatus.OPEN and not charge.to_collect
    # Nothing was collected with the mandate, so the next debit is the first one again
    assert (bank.mandate_first_used, bank.mandate_last_used) == (None, None)
    assert fee_preview.sequence_of(bank) == DebitSequence.FIRST
    with refused() as error:
        fee_runs.cancel_run(club.db, club.ctx, run.id)
    assert error.value.api_code == "already_done"


# ---- the account of a person ---------------------------------------------------------------


def test_the_account_of_a_person(club: Club, monkeypatch: pytest.MonkeyPatch) -> None:
    """By year, with what others pay for them, which does not count as theirs."""
    kind = club.kind()
    anna = club.payer("Anna", kind)
    lena = club.person("Lena")
    club.assign(lena, kind, payer_person_id=anna.id, amount=Decimal("10.00"))
    bernd = club.person("Bernd")
    club.assign(bernd, kind)
    club.closed(kind)
    stop_clock(monkeypatch, date(2028, 2, 28))
    club.closed(kind, due_to=date(2028, 3, 31), collect_on=date(2028, 4, 3))

    years = fee_charges.person_account(club.db, anna)
    assert [(each.year, each.paid, each.open, len(each.charges)) for each in years] == [
        (2028, Decimal("40.00"), Decimal("0.00"), 2),
        (2027, Decimal("40.00"), Decimal("0.00"), 2),
    ]
    assert [(each.paid, len(each.charges)) for each in fee_charges.person_account(club.db, lena)][
        0
    ] == (Decimal("0.00"), 1)
    assert fee_charges.person_account(club.db, bernd)[0].open == Decimal("30.00")
    assert fee_charges.person_account(club.db, club.person("Clara")) == []


def test_the_list_of_charges(club: Club) -> None:
    """It filters by state, run and name, and adds up what it found."""
    kind = club.kind()
    club.payer("Anna", kind)
    for name in ("Bernd", "Clara"):
        club.assign(club.person(name), kind)
    run = club.closed(kind)
    list_charges = fee_charges.list_charges
    rows, total, amount = list_charges(
        club.db, club.account_id, status=FeeChargeStatus.OPEN, limit=1
    )
    assert [each.payer_name for each in rows] == ["Bernd Beispiel"]
    assert (total, amount) == (2, Decimal("60.00"))
    assert list_charges(club.db, club.account_id, search="clara 1")[1] == 1
    assert list_charges(club.db, club.account_id, search="%")[1] == 0
    assert list_charges(club.db, club.account_id, run_id=run.id)[1] == 3
    assert list_charges(club.db, club.account_id, run_id=uuid.uuid4())[1] == 0


# ---- with the bookkeeping ------------------------------------------------------------------


@pytest.fixture
def books(db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Books:
    """Creates books of the year 2026, their group is the one with the card index.

    :param db_session: Database session.
    :param settings: Settings of the app.
    :param monkeypatch: Patches the clock.
    :return: The books.
    """
    stop_clock(monkeypatch, date(2026, 5, 11))
    return make_books(db_session, settings)


@pytest.fixture
def keeper(books: Books) -> Club:
    """Creates the fees of the club of the books, in a second group of it.

    :param books: The books.
    :return: The club; the member keeps the books in the leading group too.
    """
    club = make_club(books.db, books.settings, "jugend", books.group.account)
    add_member(books.db, books.group, club.ctx.user, Role.MEMBER, extra_roles=("kassier",))
    books.db.commit()
    return club


def close_in_may(club: Club, *kinds: object) -> fee_runs.RegisterFeeRun:
    """Closes a run for the first half of 2026.

    :param club: The club.
    :param kinds: The kinds.
    :return: The run.
    """
    return club.closed(*kinds, due_to=date(2026, 4, 30), collect_on=date(2026, 5, 20))


def test_a_run_proposes_its_entry(books: Books, keeper: Club) -> None:
    """One entry of the sum the bank credits, split by kind; taking the run back withdraws it."""
    kind, extra = keeper.kind(), keeper.kind("Zuschlag", "5.00")
    anna = keeper.payer("Anna", kind)
    keeper.assign(anna, extra)
    keeper.payer("Bernd", kind)
    keeper.assign(keeper.person("Clara"), kind)
    run = close_in_may(keeper, kind, extra)
    books.db.commit()
    (proposal,) = books.db.scalars(select(AccountingProposal)).all()
    assert (proposal.source_kind, proposal.source_id) == (FEE_RUN_KIND, run.id)
    assert proposal.amount == Decimal("65.00") and proposal.occurred_on == date(2026, 5, 20)
    assert [(each.text, each.amount) for each in proposal.lines] == [
        ("Jahresbeitrag", Decimal("60.00")),
        ("Zuschlag", Decimal("5.00")),
    ]
    assert {each.ledger_account_id for each in proposal.lines} == {books.ledger("40000").id}
    state = state_of(books.db, keeper.ctx, FEE_RUN_KIND, run.id)
    assert state is not None and state.state.status.value == "open"

    fee_runs.cancel_run(books.db, keeper.ctx, run.id)
    books.db.commit()
    books.db.expire_all()
    left = books.db.scalars(select(AccountingProposal)).all()
    assert [each.status for each in left if each.status == ProposalStatus.OPEN] == []


def test_the_state_of_a_run_is_only_told_to_its_club(books: Books, keeper: Club) -> None:
    """The id of a run of another club is like an unknown one; every group of the club sees it."""
    kind = keeper.kind()
    keeper.payer("Anna", kind)
    run = close_in_may(keeper, kind)
    owner = make_user(books.db, "Vorstand")
    target = create_account(books.db, "Brassband Musterhausen", [owner])
    other = make_club(books.db, books.settings, "musterhausen", target)
    foreign_kind = other.kind()
    other.payer("Berta", foreign_kind)
    foreign = close_in_may(other, foreign_kind)
    books.db.commit()

    wanted = [run.id, foreign.id, uuid.uuid4()]
    found = states_of(books.db, keeper.ctx, FEE_RUN_KIND, wanted)
    assert found is not None and set(found) == {run.id}
    # Made in one group, asked for in the leading one
    run.group_id = books.group.id
    books.db.commit()
    assert set(states_of(books.db, keeper.ctx, FEE_RUN_KIND, wanted) or {}) == {run.id}


def test_a_run_stays_with_the_club_when_its_group_leaves(books: Books, keeper: Club) -> None:
    """The run, what is owed and the proposal belong to the club; nothing comes along (#1041)."""
    kind = keeper.kind()
    keeper.payer("Anna", kind)
    run = close_in_may(keeper, kind)
    books.db.commit()
    club_id = keeper.account_id

    target = create_account(books.db, "Brassband Musterhausen", [make_user(books.db, "Vorstand")])
    move_group(books.db, keeper.group, target)
    books.db.commit()
    books.db.expire_all()

    assert (run.account_id, run.group_id) == (club_id, books.group.id)
    (proposal,) = books.db.scalars(select(AccountingProposal)).all()
    assert (proposal.account_id, proposal.status) == (club_id, ProposalStatus.OPEN)
    assert proposal.group_id in (None, books.group.id)
    assert fee_charges.list_charges(books.db, club_id)[1] == 1
    assert fee_charges.list_charges(books.db, target.id)[1] == 0


def test_a_run_without_books_works_the_same(club: Club) -> None:
    """No proposal, no transactions to pick, and no error."""
    kind = club.kind()
    club.payer("Anna", kind)
    run = club.closed(kind)
    club.db.commit()
    assert club.db.scalars(select(AccountingProposal)).all() == []
    assert state_of(club.db, club.ctx, FEE_RUN_KIND, run.id) is None
    assert fee_charges.matches(club.db, club.ctx) == []


def load(books: Books, *moves: Move) -> list[AccountingBankTransaction]:
    """Imports a statement.

    :param books: The books.
    :param moves: Its transactions.
    :return: The transactions in the order of the file.
    """
    bank_imports.import_statement(
        books.db, books.settings, books.group, books.bank.id, camt(moves, opening=None), "a.xml"
    )
    books.db.commit()
    return list(
        books.db.scalars(
            select(AccountingBankTransaction).order_by(AccountingBankTransaction.position)
        )
    )


def test_transactions_are_suggested_and_picked(books: Books, keeper: Club) -> None:
    """The amount and the name or number have to fit; one transaction pays only once."""
    kind = keeper.kind()
    people = {}
    for name in ("Anna", "Bernd", "Clara"):
        people[name] = keeper.person(name)
        keeper.assign(people[name], kind)
    close_in_may(keeper, kind)
    day = date(2026, 5, 4)
    by_name, by_number, wrong, *_others = load(
        books,
        Move(day, "30.00", "Beispiel, Anna", purpose="Beitrag"),
        Move(day, "30.00", "Oma", purpose=f"Nr. {people['Bernd'].member_number} Jahresbeitrag"),
        Move(day, "29.00", "Clara Beispiel"),
        Move(day, "30.00", "Unbekannt", purpose="Spende"),
        Move(day, "-30.00", "Clara Beispiel"),
    )
    found = fee_charges.matches(keeper.db, keeper.ctx)
    assert {(each.payment.id, each.charges[0].payer_person_id) for each in found} == {
        (by_name.id, people["Anna"].id),
        (by_number.id, people["Bernd"].id),
    }
    of_anna = next(each for each in found if each.payment.id == by_name.id).charges[0]
    fee_charges.record_payment(keeper.db, keeper.ctx, [of_anna.id], transaction_id=by_name.id)
    assert (of_anna.paid_on, of_anna.bank_transaction_id) == (day, by_name.id)
    assert [each.payment.id for each in fee_charges.matches(keeper.db, keeper.ctx)] == [
        by_number.id
    ]
    of_clara = next(each for each in charges(keeper) if each.payer_name == "Clara Beispiel")
    with refused() as error:
        fee_charges.record_payment(keeper.db, keeper.ctx, [of_clara.id], transaction_id=by_name.id)
    assert (error.value.api_code, error.value.field) == ("in_use", "bank_transaction_id")
    with refused(422):
        fee_charges.record_payment(keeper.db, keeper.ctx, [of_clara.id], transaction_id=wrong.id)
    # Without the right to read the books the statement does not exist
    blind = GroupContext(
        keeper.group,
        make_user(keeper.db, "Mitgliederwart"),
        keeper.ctx.membership,
        frozenset({READ, FEES}),
    )
    assert fee_charges.matches(keeper.db, blind) == []
    with refused(404):
        fee_charges.record_payment(keeper.db, blind, [of_clara.id], transaction_id=by_number.id)


def test_everything_a_payer_owes_in_one_transaction(books: Books, keeper: Club) -> None:
    """The sum of all open charges of a payer is recognised."""
    kind = keeper.kind()
    anna = keeper.person("Anna")
    keeper.assign(anna, kind)
    keeper.assign(keeper.person("Lena"), kind, payer_person_id=anna.id)
    close_in_may(keeper, kind)
    load(books, Move(date(2026, 5, 4), "60.00", "Anna Beispiel"))
    (match,) = fee_charges.matches(keeper.db, keeper.ctx)
    assert len(match.charges) == 2
    fee_charges.record_payment(
        keeper.db,
        keeper.ctx,
        [each.id for each in match.charges],
        transaction_id=match.payment.id,
    )
    assert {each.status for each in charges(keeper)} == {FeeChargeStatus.PAID}


def test_the_creditor_account_is_checked(club: Club) -> None:
    """A wrong IBAN is refused, an empty one changes nothing, the holder has a limit."""
    for data in ({"iban": "DE00"}, {"account_holder": "x" * 101}):
        with refused(422):
            fees.set_club_account(club.db, club.settings, club.account_id, data)
    row = fee_runs.lock_fees(club.db, club.account_id)
    fees.set_club_account(club.db, club.settings, club.account_id, {"iban": ""})
    assert row.iban_hint == "DE•• •••• 2051" and row.account_holder


# ---- the person goes, the record stays ----------------------------------------------------


def test_an_erased_or_deleted_person_stays_in_the_records_of_the_money(
    club: Club, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Charges and debits are records of the club, they keep name and number of who paid."""
    kind = club.kind()
    payer = club.payer("Erika", kind)
    run = club.closed(kind)
    club.db.commit()

    people.delete_person(club.db, club.ctx, payer, club.settings)
    club.db.commit()

    (charge,), (debit,) = (
        club.db.scalars(select(model)).all() for model in (RegisterFeeCharge, RegisterFeeDebit)
    )
    assert (charge.payer_person_id, charge.payer_name) == (None, "Erika Beispiel")
    assert (debit.payer_person_id, debit.payer_number) == (None, "101")
    assert debit.mandate_reference == "M-101"
    # A charge without a person is still settled by hand when the debit comes back
    monkeypatch.setattr(fee_charges, "today", lambda: date(2027, 4, 10))
    back = ReturnedDebit(date(2027, 4, 6))
    fee_charges.return_debit(club.db, club.ctx, run, debit.id, back)
    assert charge.status == FeeChargeStatus.OPEN and not charge.to_collect


def test_the_information_lists_charges_and_debits_only_with_the_right(club: Club) -> None:
    kind = club.kind()
    last = {"last_mandate_reference": "M-7", "last_mandate_date": date(2025, 5, 2)}
    payer = club.payer("Erika", kind, **last)
    club.closed(kind)
    club.db.commit()

    def sections(*rights: str) -> dict[str, object]:
        """Gathers the information for a member with some rights.

        :param rights: The rights.
        :return: The sections by key.
        """
        person, found = disclosure.collect(
            club.db, club.group, payer.id, lambda right: right in rights
        )
        return disclosure.as_json(person, found)["sections"]

    assert not {"fee_charges", "fee_debits"} & sections().keys()
    found = sections(FEES)
    assert [row["amount"] for row in found["fee_charges"]] == ["30.00"]
    (debit,) = found["fee_debits"]
    assert (debit["collect_on"], debit["mandate_reference"]) == ("2027-04-01", "M-101")
    (bank,) = found["bank"]
    assert (bank["last_mandate_reference"], bank["last_mandate_date"]) == ("M-7", "2025-05-02")
    assert IBAN not in str(found)


def test_the_table_export_holds_runs_charges_and_debits_without_an_iban(club: Club) -> None:
    kind = club.kind()
    club.payer("Erika", kind, last_mandate_reference="M-7", last_mandate_date=date(2025, 5, 2))
    run = club.closed(kind)
    bernd, draft = club.payer("Bernd", kind), club.draft(kind, title="Nachzügler")
    fee_runs.set_excluded(club.db, club.account_id, draft.id, bernd.id, True)
    club.db.commit()

    exported = register_tables(club.db, club.group)
    tables = {table.name: table for table in exported.tables}
    (bank,) = [
        each
        for each in tables["register_bank_accounts"].rows
        if each["person_name"].startswith("Erika")
    ]
    assert (bank["last_mandate_reference"], bank["last_mandate_date"]) == ("M-7", date(2025, 5, 2))
    row, _draft = tables["register_fee_runs"].rows
    assert (row["reference"], row["debit_total"]) == (run.reference, "30.00")
    assert (row["fee_kind_names"], row["group_name"]) == ("Jahresbeitrag", club.group.name)
    (charge,), (debit,), (link,) = (
        tables[f"register_fee_{name}"].rows for name in ("charges", "debits", "debit_charges")
    )
    assert (link["debit_id"], link["charge_id"]) == (debit["id"], charge["id"])
    assert (charge["status"], charge["paid_via"], debit["sequence"]) == (
        "paid",
        "direct_debit",
        "first",
    )
    assert row["creditor_id"] == CREDITOR
    (covered,), (out,) = (
        tables[f"register_fee_{name}"].rows for name in ("coverage", "run_exclusions")
    )
    assert (covered["charge_id"], covered["person_name"]) == (charge["id"], charge["person_name"])
    assert (covered["period_from"], covered["period_to"]) == (
        date(2027, 1, 1),
        date(2027, 12, 31),
    )
    assert (out["run_id"], out["person_id"]) == (draft.id, bernd.id)
    assert IBAN not in str(exported) and CLUB_IBAN not in str(exported)
    names = {table.name for table in restrict(exported, lambda right: right != FEES).tables}
    assert not [name for name in names if name.startswith("register_fee")]
