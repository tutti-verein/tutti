# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of importing statements, assigning transactions and the rules (#696).

Names, IBANs and amounts are invented, see ``bank_helpers.py``.
"""

import uuid
from collections.abc import Sequence
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.accounting_helpers import YEAR, Books, make_books, move_clock
from tests.bank_helpers import (
    MEMBER_IBAN,
    OTHER_IBAN,
    OWN_IBAN,
    SHOP_IBAN,
    Move,
    camt,
    csv_camt,
)
from tests.factories import make_user
from tests.helpers import without_ids
from tutti import data_crypto
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.groups.accounts import create_account
from tutti.models import (
    AccountingAuditLog,
    AccountingBankImport,
    AccountingBankLink,
    AccountingBankRule,
    AccountingBankTransaction,
    AccountingDocument,
    AccountingEntry,
    BankTransactionStatus,
    EntryDirection,
    MoneyAccountKind,
    ObjectEvent,
    ProposalStatus,
)
from tutti.modules.buchhaltung import bank_imports, bank_matching, bank_rules, expiry
from tutti.modules.buchhaltung.bank_csv import CsvMapping, UnknownColumnsError
from tutti.modules.buchhaltung.cost_centers import delete_cost_center, update_cost_center
from tutti.modules.buchhaltung.documents import (
    count_unlinked,
    delete_document,
    link_document,
)
from tutti.modules.buchhaltung.entries import book_entry, delete_draft, update_entry, values_of
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.ledgers import delete_ledger
from tutti.modules.buchhaltung.locking import close_year, lock_until
from tutti.modules.buchhaltung.money_accounts import (
    create_money_account,
    delete_money_account,
    update_money_account,
)
from tutti.modules.buchhaltung.proposals import ProposalValues, propose
from tutti.modules.buchhaltung.reversal import reverse_entry
from tutti.modules.buchhaltung.years import create_fiscal_year, set_opening_balance

DAY = date(YEAR, 5, 4)
NEXT = date(YEAR, 5, 5)
FEE = Move(DAY, "50.00")
STRINGS = Move(NEXT, "-19.90", "Musikhaus Muster", SHOP_IBAN, "Rechnung RE-4711")
OPEN, MATCHED, BOOKED = BankTransactionStatus


@pytest.fixture
def books(db_session: Session, settings: Settings) -> Books:
    """Creates books whose bank account has an IBAN and 100 euros at the start of the year.

    :param db_session: Database session.
    :param settings: Settings of the app, they get a key for the bank data.
    :return: The books.
    """
    settings.data_encryption_key = SecretStr(data_crypto.new_key())
    books = make_books(db_session, settings)
    changes = {"iban": OWN_IBAN}
    update_money_account(db_session, settings, books.group.account_id, books.bank.id, changes)
    set_opening_balance(db_session, books.year, books.bank, Decimal("100.00"))
    db_session.commit()
    return books


def load(books: Books, content: bytes, name: str = "auszug.xml") -> AccountingBankImport:
    """Imports a file into the bank account and commits, so imports have an order.

    :param books: The books.
    :param content: The file.
    :param name: Its name.
    :return: The import.
    """
    row = bank_imports.import_statement(
        books.db, books.settings, books.group, books.bank.id, content, name
    )
    books.db.commit()
    return row


def rows(books: Books, **wanted: object) -> list[AccountingBankTransaction]:
    """Reads the transactions, the oldest first.

    :param books: The books.
    :param wanted: Values of the filter.
    :return: The transactions.
    """
    found = bank_matching.list_transactions(
        books.db, books.group.account_id, bank_matching.TransactionFilter(**wanted)
    )
    return list(reversed(found.rows))


def only(books: Books, move: Move) -> AccountingBankTransaction:
    """Imports a statement with a single transaction.

    :param books: The books.
    :param move: The transaction.
    :return: It.
    """
    row = load(books, camt([move], opening=None, number=uuid.uuid4().hex))
    return rows(books, import_id=row.id)[0]


def match(
    books: Books,
    transactions: Sequence[AccountingBankTransaction],
    entries: Sequence[AccountingEntry],
) -> None:
    """Assigns transactions to entries.

    :param books: The books.
    :param transactions: The transactions.
    :param entries: The entries.
    """
    bank_matching.match(
        books.db, books.group, [row.id for row in transactions], [row.id for row in entries]
    )


# ---- import --------------------------------------------------------------------------------


def test_an_import_keeps_file_transactions_and_balances(books: Books) -> None:
    """The file is a receipt that does not wait in the inbox; the IBAN is stored encrypted."""
    row = load(books, camt([FEE, STRINGS]))
    assert (row.starts_on, row.ends_on, row.transaction_count) == (DAY, NEXT, 2)
    assert (row.opening_balance, row.closing_balance) == (Decimal("100.00"), Decimal("130.10"))
    assert row.turnover == Decimal("30.10")
    paid, spent = rows(books)
    assert (paid.amount, paid.counterparty, paid.status) == (
        Decimal("50.00"),
        "Erika Beispiel",
        OPEN,
    )
    assert MEMBER_IBAN not in paid.iban_token
    assert data_crypto.decrypt(books.settings, paid.iban_token) == MEMBER_IBAN
    assert spent.iban_hint.endswith("6199")
    document = books.db.get(AccountingDocument, row.document_id)
    assert (document.content_type, document.document_date) == ("application/xml", NEXT)
    assert file_store(books.settings).size(document.storage_key) == document.size
    assert count_unlinked(books.db, books.group.account_id) == 0
    with pytest.raises(AccountingError, match="eingelesener Kontoauszug"):
        delete_document(books.db, books.settings, books.group, document)
    assert bank_imports.find_import(books.db, books.group.account_id, row.id).gap == 0


def test_the_same_file_is_refused_an_overlapping_one_is_not(books: Books) -> None:
    """Statements overlap at every download; known transactions are not added again."""
    load(books, camt([FEE, STRINGS]))
    with pytest.raises(AccountingError, match="schon eingelesen"):
        load(books, camt([FEE, STRINGS]))
    later = Move(date(YEAR, 5, 6), "10.00")
    row = load(books, camt([STRINGS, later], opening="150.00", number="2"))
    assert (row.transaction_count, row.duplicate_count) == (2, 1)
    assert len(rows(books)) == 3


def test_two_equal_payments_of_a_day_stay_two(books: Books) -> None:
    """A transaction is recognised once, not as often as it fits."""
    load(books, camt([FEE]))
    row = load(books, camt([FEE, FEE], number="2"))
    assert (row.duplicate_count, len(rows(books))) == (1, 2)


def test_the_same_amount_from_somebody_else_is_no_duplicate(books: Books) -> None:
    """Members pay the same amount with the same purpose on the same day."""
    load(books, camt([FEE]))
    other = Move(DAY, "50.00", "Max Muster", OTHER_IBAN)
    row = load(books, camt([other, FEE], number="2"))
    assert row.duplicate_count == 1
    assert {each.counterparty for each in rows(books)} == {"Erika Beispiel", "Max Muster"}


def test_a_reference_tells_equal_transactions_apart(books: Books) -> None:
    """With a reference of the bank the texts do not decide."""
    load(books, camt([replace(FEE, reference="A1")]))
    moves = [replace(FEE, reference="A2"), replace(FEE, reference="A1", purpose="anders")]
    assert load(books, camt(moves, number="2")).duplicate_count == 1


def test_a_reference_the_bank_repeats_does_not_swallow_a_payment(books: Books) -> None:
    """Somebody else pays the same amount a day later under the same reference."""
    load(books, camt([replace(FEE, reference="4711")]))
    other = Move(DAY + timedelta(days=1), "50.00", "Max Muster", OTHER_IBAN, "Beitrag", "4711")
    row = load(books, camt([other], number="2"))
    assert (row.duplicate_count, len(rows(books))) == (0, 2)
    # Who says nothing about the other side is still recognised
    silent = replace(other, name="", iban="")
    assert load(books, camt([silent], number="3")).duplicate_count == 1


def test_csv_and_camt_of_the_same_days_are_recognised(books: Books) -> None:
    """The formats write the purpose differently; what only one knows is added."""
    short = [
        replace(FEE, iban="", purpose="Beitrag"),
        replace(STRINGS, name="", iban="", purpose="RG"),
    ]
    load(books, csv_camt(short), "umsaetze.csv")
    row = load(books, camt([replace(FEE, reference="A1"), STRINGS]))
    assert row.duplicate_count == 2
    paid, spent = rows(books)
    assert paid.reference == "A1"
    assert paid.iban_hint
    assert spent.counterparty == "Musikhaus Muster"


def test_other_money_accounts_do_not_count_as_known(books: Books) -> None:
    """A cash box has no statement and a file of another account is refused."""
    with pytest.raises(AccountingError, match="Barkasse"):
        bank_imports.import_statement(
            books.db, books.settings, books.group, books.cash.id, camt([FEE])
        )
    with pytest.raises(AccountingError, match="anderen Konto"):
        load(books, camt([FEE], iban=OTHER_IBAN))


def test_without_a_key_only_the_hint_of_an_iban_is_kept(books: Books) -> None:
    """The import works, rules for an IBAN do not; a later file with the key adds it."""
    key = books.settings.data_encryption_key
    books.settings.data_encryption_key = SecretStr("")
    row = only(books, FEE)
    assert (row.iban_token, row.iban_hint[-4:]) == ("", "3000")
    ledger = books.ledger("68200")
    with pytest.raises(AccountingError, match="keine IBAN"):
        bank_rules.remember(books.db, books.settings, row, ledger.id, None)
    books.settings.data_encryption_key = key
    load(books, camt([FEE, STRINGS], number="2"))
    assert rows(books)[0].iban_token


def test_unknown_columns_are_explained_once(books: Books) -> None:
    """The file is kept, the mapping is remembered at the money account."""
    content = b"Tag;Wer;Wert;Notiz\n04.05.2026;Eva;5,00;Spende\n"
    with pytest.raises(UnknownColumnsError):
        load(books, content, "bank.csv")
    books.db.rollback()
    kept = bank_imports.store_file(books.db, books.settings, books.group, content, "bank.csv")
    assert count_unlinked(books.db, books.group.account_id) == 1
    mapping = CsvMapping(booked_on="Tag", amount="Wert", counterparty="Wer", purpose=("Notiz",))
    row = bank_imports.import_stored(
        books.db, books.settings, books.group, books.bank.id, kept.id, mapping
    )
    assert row.document_id == kept.id
    assert kept.document_date == DAY
    assert count_unlinked(books.db, books.group.account_id) == 0
    books.db.commit()
    load(books, content.replace(b"04.05", b"06.05"), "bank2.csv")
    assert [each.counterparty for each in rows(books)] == ["Eva", "Eva"]


def test_an_import_is_deleted_only_while_nothing_relies_on_it(books: Books) -> None:
    """An assigned transaction or a later file that skipped its transactions keeps it."""
    first = load(books, camt([FEE]))
    second = load(books, camt([FEE, STRINGS], number="2"))

    def delete(row: AccountingBankImport) -> None:
        """Deletes an import.

        :param row: The import.
        """
        bank_imports.delete_import(books.db, books.settings, books.group, row.id)

    with pytest.raises(AccountingError, match="überschneidet"):
        delete(first)
    entry = books.booked("19.90")
    match(books, [rows(books)[1]], [entry])
    with pytest.raises(AccountingError, match="schon Umsätze zugeordnet"):
        delete(second)
    bank_matching.release(books.db, books.group, rows(books)[1].id)
    delete(second)
    delete(first)
    for model in (AccountingBankImport, AccountingBankTransaction, AccountingDocument):
        assert books.db.scalar(select(func.count()).select_from(model)) == 0


def test_a_statement_linked_to_an_entry_stays_as_a_receipt(books: Books) -> None:
    """The fees of the bank are proven by the statement."""
    row = load(books, camt([FEE]))
    document = books.db.get(AccountingDocument, row.document_id)
    link_document(books.db, books.group, books.booked(), document)
    bank_imports.delete_import(books.db, books.settings, books.group, row.id)
    assert books.db.get(AccountingDocument, document.id) is not None


def test_a_kept_file_is_explained_once(books: Books) -> None:
    """A second click, also for another account, does not import the same receipt again."""
    content = b"Tag;Wer;Wert\n04.05.2026;Eva;5,00\n"
    db, settings, group = books.db, books.settings, books.group
    kept = bank_imports.store_file(db, settings, group, content, "bank.csv")
    mapping = CsvMapping(booked_on="Tag", amount="Wert", counterparty="Wer")
    bank_imports.import_stored(db, settings, group, books.bank.id, kept.id, mapping)
    paypal = create_money_account(
        db,
        settings,
        group.account_id,
        name="PayPal",
        kind=MoneyAccountKind.PAYPAL,
        ledger_account_id=books.ledger("18100").id,
    )
    db.commit()
    with pytest.raises(AccountingError) as caught:
        bank_imports.import_stored(db, settings, group, paypal.id, kept.id, mapping)
    assert caught.value.status == 409


def test_a_locked_receipt_is_read_without_a_change(
    books: Books, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The database refuses to touch it, its transactions are still wanted."""
    db, settings, group = books.db, books.settings, books.group
    content = b"Tag;Wer;Wert\n04.05.2026;Eva;5,00\n"
    kept = bank_imports.store_file(db, settings, group, content, "bank.csv")
    link_document(db, group, books.booked(booked_on=DAY), kept)
    db.commit()
    before = kept.document_date
    move_clock(monkeypatch, date(YEAR + 1, 2, 1))
    set_opening_balance(db, books.year, books.cash, Decimal(0))
    lock_until(db, settings, group, NEXT)
    mapping = CsvMapping(booked_on="Tag", amount="Wert", counterparty="Wer")
    row = bank_imports.import_stored(db, settings, group, books.bank.id, kept.id, mapping)
    db.commit()
    assert (row.document_id, kept.document_date) == (kept.id, before)
    assert [each.counterparty for each in rows(books)] == ["Eva"]


def test_an_archived_account_takes_no_statement(books: Books) -> None:
    """Checked with the value of the database, not the one read before the lock."""
    changes = {"archived": True}
    update_money_account(books.db, books.settings, books.group.account_id, books.bank.id, changes)
    books.db.commit()
    with pytest.raises(AccountingError, match="archiviert"):
        load(books, camt([FEE]))


def test_a_reference_across_the_edge_of_a_period_keeps_the_import(books: Books) -> None:
    """The later file left the transaction out although its days start after the first one."""
    first = load(books, camt([replace(FEE, reference="A1")]))
    moved = replace(FEE, day=NEXT, reference="A1")
    assert load(books, camt([moved], number="2")).duplicate_count == 1
    with pytest.raises(AccountingError, match="überschneidet"):
        bank_imports.delete_import(books.db, books.settings, books.group, first.id)


def test_a_name_goes_before_a_missing_one(books: Books) -> None:
    """Two equal amounts of a day find their own counterpart, whatever the order."""
    nameless = Move(DAY, "10.00", "", "", "Spende")
    named = Move(DAY, "10.00", "Meier", "", "Beitrag Mai")
    load(books, camt([nameless, named]))
    csv = [replace(named, purpose="SEPA Beitrag"), replace(nameless, name="Huber", purpose="")]
    assert load(books, csv_camt(csv), "umsaetze.csv").duplicate_count == 2
    assert sorted(each.counterparty for each in rows(books)) == ["Huber", "Meier"]


# ---- assign --------------------------------------------------------------------------------


def test_a_transaction_is_assigned_and_released(books: Books) -> None:
    """Both are in the history of the entry and in the audit log, without bank data."""
    row, entry = only(books, STRINGS), books.booked("19.90")
    match(books, [row], [entry])
    assert row.status == MATCHED
    assert [each.id for each in rows(books)[0].entries] == [entry.id]
    with pytest.raises(AccountingError, match="schon zugeordnet"):
        match(books, [row], [entry])
    bank_matching.release(books.db, books.group, row.id)
    assert row.status == OPEN
    with pytest.raises(AccountingError, match="nicht zugeordnet"):
        bank_matching.release(books.db, books.group, row.id)
    events = select(ObjectEvent).where(ObjectEvent.object_id == entry.id)
    found = [each for each in books.db.scalars(events) if each.event.startswith("bank_")]
    assert {each.event for each in found} == {"bank_matched", "bank_released"}
    assert "6199" not in without_ids(str([each.data for each in found]))
    actions = set(books.db.scalars(select(AccountingAuditLog.action)))
    assert {"bank_matched", "bank_released"} <= actions


def test_one_transaction_may_pay_several_entries_and_the_other_way_round(books: Books) -> None:
    """Both sides have to add up to the same amount."""
    whole = only(books, Move(DAY, "-30.00"))
    parts = [books.booked("10.00"), books.booked("20.00")]
    with pytest.raises(AccountingError, match="muss gleich sein"):
        match(books, [whole], parts[:1])
    match(books, [whole], parts)
    rates = [only(books, Move(day, "-5.00", purpose=f"Rate {day}")) for day in (DAY, NEXT)]
    match(books, rates, [books.booked("10.00")])
    assert [each.id for each in bank_matching.assigned_with(books.db, rates[0])] == [rates[1].id]
    bank_matching.release(books.db, books.group, rates[0].id)
    assert [each.status for each in rates] == [OPEN, OPEN]
    assert whole.status == MATCHED


def test_a_transfer_takes_a_transaction_on_each_side(books: Books) -> None:
    """Cash paid in leaves the cash box and arrives at the bank."""
    entry = books.booked(
        "80.00",
        direction=EntryDirection.TRANSFER,
        money_account_id=books.cash.id,
        transfer_money_account_id=books.bank.id,
        lines=(),
    )
    row = only(books, Move(DAY, "80.00", "", "", "Bareinzahlung"))
    assert bank_matching.suggest(books.db, books.group.account_id, [row])[row.id][0].entry is entry
    match(books, [row], [entry])
    assert row.status == MATCHED


def test_only_fitting_entries_can_be_assigned(books: Books) -> None:
    """Other money accounts and amounts, reversed entries and other clubs do not fit."""
    row = only(books, STRINGS)
    for entry in (
        books.booked("19.90", money_account_id=books.cash.id),
        books.booked("19.91"),
    ):
        with pytest.raises(AccountingError):
            match(books, [row], [entry])
    entry = books.booked("19.90")
    reversal = reverse_entry(books.db, books.group, entry, NEXT, "falsch")
    for each in (entry, reversal):
        with pytest.raises(AccountingError, match="passt nicht"):
            match(books, [row], [each])
    account = create_account(books.db, "Exampleton", [make_user(books.db, "Fremd")])
    other = make_books(books.db, books.settings, "exampleton", account)
    with pytest.raises(UnknownObjectError):
        match(books, [row], [other.booked("19.90")])
    with pytest.raises(UnknownObjectError):
        match(other, [row], [other.booked("19.90")])
    with pytest.raises(UnknownObjectError):
        bank_matching.release(books.db, other.group, row.id)


def test_reversing_or_deleting_an_entry_frees_the_transaction(books: Books) -> None:
    """The money still moved, so somebody has to book it again."""
    row, entry = only(books, STRINGS), books.booked("19.90")
    match(books, [row], [entry])
    reverse_entry(books.db, books.group, entry, NEXT, "falsch")
    assert row.status == OPEN
    draft = books.draft("19.90")
    match(books, [row], [draft])
    delete_draft(books.db, books.group, draft)
    assert row.status == OPEN
    assert books.db.scalar(select(func.count()).select_from(AccountingBankLink)) == 0


def test_an_assigned_entry_keeps_its_amount(books: Books) -> None:
    """Text and day may change, amount and money account only after releasing it."""
    row, entry = only(books, STRINGS), books.booked("19.90")
    match(books, [row], [entry])
    update_entry(books.db, books.group, entry, replace(values_of(entry), text="Saiten"))
    with pytest.raises(AccountingError, match="Löse zuerst"):
        update_entry(books.db, books.group, entry, books.values("20.00"))


def test_an_entry_is_made_from_a_transaction_and_a_proposal(books: Books) -> None:
    """The transaction is booked, the proposal accepted; deleting the draft opens both again."""
    row = only(books, STRINGS)
    proposal = propose(
        books.db,
        books.group,
        "noten.score_set",
        uuid.uuid4(),
        ProposalValues(EntryDirection.OUT, Decimal("19.90"), DAY, "Noten", "Musikhaus Muster"),
    )
    books.db.commit()
    best = bank_matching.suggest(books.db, books.group.account_id, [row])[row.id][0]
    assert best.proposal is proposal
    with pytest.raises(AccountingError, match="muss gleich sein"):
        bank_matching.create_entry(
            books.db, books.group, books.values("19.00"), transaction_ids=[row.id]
        )
    books.db.rollback()
    entry = bank_matching.create_entry(
        books.db,
        books.group,
        books.values("19.90"),
        transaction_ids=[row.id],
        proposal_id=proposal.id,
    )
    assert (row.status, proposal.status, proposal.entry_id) == (
        BOOKED,
        ProposalStatus.ACCEPTED,
        entry.id,
    )
    delete_draft(books.db, books.group, entry)
    assert (row.status, proposal.status) == (OPEN, ProposalStatus.OPEN)


# ---- suggestions ---------------------------------------------------------------------------


def test_the_better_suggestion_comes_first(books: Books) -> None:
    """Day, name and invoice number decide between entries with the same amount."""
    row = only(books, STRINGS)
    plain = books.booked("19.90", booked_on=DAY - timedelta(days=30), text="Kabel")
    right = books.booked(
        "19.90",
        booked_on=DAY,
        counterparty="Musikhaus Muster",
        external_reference="RE 4711",
        text="Saiten",
    )
    books.booked("19.90", booked_on=date(YEAR, 1, 5))
    books.booked("19.80")
    found = bank_matching.suggest(books.db, books.group.account_id, [row])[row.id]
    assert [each.entry.id for each in found] == [right.id, plain.id]
    assert [each.level for each in found] == ["sure", "possible"]
    match(books, [row], [right])
    assert bank_matching.suggest(books.db, books.group.account_id, [row]) == {}


def test_the_page_of_a_transaction_offers_everything_near(books: Books) -> None:
    """For an assignment by hand the amount does not matter."""
    row, further = only(books, STRINGS), only(books, FEE)
    near, far = books.booked("5.00"), books.booked("5.00", booked_on=date(YEAR, 1, 5))
    offered = bank_matching.candidates(books.db, row)
    assert [each.id for each in offered.entries] == [near.id]
    assert [each.id for each in offered.transactions] == [further.id]
    assert far.id not in {each.id for each in offered.entries}


# ---- balances ------------------------------------------------------------------------------


def test_the_check_explains_the_difference(books: Books) -> None:
    """Open transactions and entries without one make up the difference to the bank."""
    account_id = books.group.account_id
    before = bank_matching.money_checks(books.db, account_id)
    assert [(each.money.name, each.last_import) for each in before] == [("Vereinskonto", None)]
    load(books, camt([FEE, STRINGS]))
    books.booked("7.00")
    books.booked("9.00", booked_on=date(YEAR, 5, 20))
    check = bank_matching.money_checks(books.db, account_id)[0]
    assert (check.balance, check.balance_on) == (Decimal("130.10"), NEXT)
    assert check.booked == Decimal("93.00")
    assert (check.open_count, check.open_sum) == (2, Decimal("30.10"))
    assert (check.unmatched_count, check.unmatched_sum) == (1, Decimal("-7.00"))
    assert (check.difference, check.unexplained) == (Decimal("37.10"), Decimal(0))
    match(books, [rows(books)[1]], [books.booked("19.90")])
    check = bank_matching.money_checks(books.db, account_id)[0]
    assert (check.difference, check.unexplained) == (Decimal("57.00"), Decimal(0))


def test_the_check_knows_what_is_assigned_but_not_booked(books: Books) -> None:
    """A draft or a later day is no unknown difference."""
    load(books, camt([FEE, STRINGS]))
    paid, spent = rows(books)
    values = books.values("19.90")
    draft = bank_matching.create_entry(books.db, books.group, values, transaction_ids=[spent.id])
    later = books.booked("50.00", direction=EntryDirection.IN, booked_on=NEXT + timedelta(days=2))
    match(books, [paid], [later])
    check = bank_matching.money_checks(books.db, books.group.account_id)[0]
    assert (check.difference, check.assigned_rest) == (Decimal("30.10"), Decimal("30.10"))
    assert (check.unmatched_count, check.unexplained) == (0, Decimal(0))
    book_entry(books.db, books.group, draft)
    check = bank_matching.money_checks(books.db, books.group.account_id)[0]
    assert (check.assigned_rest, check.unexplained) == (Decimal("50.00"), Decimal(0))


# ---- rules ---------------------------------------------------------------------------------


def test_a_rule_is_remembered_and_found_again(books: Books) -> None:
    """The IBAN goes before the text, the same condition again changes the rule."""
    row = only(books, STRINGS)
    notes, other = books.ledger("68200"), books.ledger("64200")
    db, settings, account_id = books.db, books.settings, books.group.account_id
    by_text = bank_rules.remember(db, settings, row, other.id, None, "musikhaus")
    assert bank_rules.rule_for(db, settings, row) is by_text
    by_iban = bank_rules.remember(db, settings, row, other.id, None)
    assert bank_rules.rule_for(db, settings, row) is by_iban
    again = bank_rules.remember(db, settings, row, notes.id, books.festival.id)
    assert again.id == by_iban.id
    assert again.ledger_account_id == notes.id
    assert len(bank_rules.list_rules(db, account_id)) == 2
    assert SHOP_IBAN not in again.iban_token
    # Money back from the same shop is no expense
    back = only(books, replace(STRINGS, amount="19.90"))
    assert bank_rules.rule_for(db, settings, back) is None
    with pytest.raises(AccountingError):
        delete_cost_center(db, account_id, books.festival.id)
    with pytest.raises(AccountingError):
        delete_ledger(db, account_id, notes.id)


def test_a_rule_with_an_archived_cost_center_rests(books: Books) -> None:
    """The entry it fills in would be refused."""
    row = only(books, STRINGS)
    db, settings, account_id = books.db, books.settings, books.group.account_id
    ledger = books.ledger("68200").id
    rule = bank_rules.remember(db, settings, row, ledger, books.festival.id)
    assert bank_rules.rule_for(db, settings, row) is rule
    update_cost_center(db, account_id, books.festival.id, {"archived": True})
    assert bank_rules.rule_for(db, settings, row) is None


def test_a_rule_needs_a_condition(books: Books) -> None:
    """Without IBAN and text it would fit everything."""
    db, settings, account_id = books.db, books.settings, books.group.account_id
    ledger = books.ledger("68200").id
    values = bank_rules.RuleValues(EntryDirection.OUT, ledger, search_text="Strom")
    rule = bank_rules.save_rule(db, settings, account_id, values)
    for changes in (
        {"search_text": ""},
        {"search_text": "a!"},
        {"iban": "DE00"},
        {"direction": EntryDirection.TRANSFER},
        {"ledger_account_id": books.ledger("18000").id},
        {"ledger_account_id": uuid.uuid4()},
        {"cost_center_id": uuid.uuid4()},
    ):
        with pytest.raises(AccountingError):
            bank_rules.change_rule(db, settings, account_id, rule.id, changes)
        db.refresh(rule)
    bank_rules.change_rule(db, settings, account_id, rule.id, {"iban": SHOP_IBAN})
    bank_rules.change_rule(db, settings, account_id, rule.id, {"search_text": ""})
    assert rule.iban_hint
    with pytest.raises(AccountingError):
        changes = {"clear_iban": True}
        bank_rules.change_rule(db, settings, account_id, rule.id, changes)
    bank_rules.delete_rule(db, account_id, rule.id)
    with pytest.raises(UnknownObjectError):
        bank_rules.delete_rule(db, account_id, rule.id)


# ---- the rest of the books -----------------------------------------------------------------


def test_a_money_account_with_statements_stays(books: Books) -> None:
    """It can only be archived."""
    only(books, FEE)
    with pytest.raises(AccountingError, match="Kontoauszüge"):
        delete_money_account(books.db, books.group.account_id, books.bank.id)


def test_a_new_key_covers_transactions_and_rules(books: Books) -> None:
    """After a rotation the former key can go."""
    row = only(books, STRINGS)
    rule = bank_rules.remember(books.db, books.settings, row, books.ledger("68200").id, None)
    books.settings.data_encryption_key_previous = books.settings.data_encryption_key
    books.settings.data_encryption_key = SecretStr(data_crypto.new_key())
    assert data_crypto.rekey(books.db, books.settings) == 3
    books.settings.data_encryption_key_previous = SecretStr("")
    for each in (row, rule):
        assert data_crypto.decrypt(books.settings, each.iban_token) == SHOP_IBAN
    assert isinstance(rule, AccountingBankRule)


def test_a_new_key_goes_through_a_table_in_blocks(
    books: Books, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every row gets the new key, wherever a block ends."""
    moves = [Move(DAY, f"{number}.00", iban=OTHER_IBAN) for number in range(1, 6)]
    load(books, camt(moves))
    old = books.settings.data_encryption_key
    books.settings.data_encryption_key = SecretStr(data_crypto.new_key())
    books.settings.data_encryption_key_previous = old
    monkeypatch.setattr(data_crypto, "REKEY_ROWS", 2)

    # The five transactions and the bank account
    assert data_crypto.rekey(books.db, books.settings) == 6

    books.settings.data_encryption_key_previous = SecretStr("")
    assert {data_crypto.decrypt(books.settings, row.iban_token) for row in rows(books)} == {
        OTHER_IBAN
    }


def test_a_value_of_a_lost_key_is_named_with_its_table(books: Books) -> None:
    """Nothing is changed, and the message says where to look."""
    row = only(books, STRINGS)
    before = row.iban_token
    # Both keys are strangers to what is stored
    books.settings.data_encryption_key = SecretStr(data_crypto.new_key())
    books.settings.data_encryption_key_previous = SecretStr(data_crypto.new_key())

    with pytest.raises(data_crypto.DataLockedError) as refused:
        data_crypto.rekey(books.db, books.settings)

    assert "accounting_bank_transactions: 1" in str(refused.value)
    assert "accounting_money_accounts: 1" in str(refused.value)
    assert row.iban_token == before


def test_a_change_of_the_key_goes_on_after_it_was_cut_off(
    books: Books, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What is done stays done and readable, the next run does the rest."""
    load(books, camt([Move(DAY, f"{number}.00", iban=OTHER_IBAN) for number in range(1, 6)]))
    books.settings.data_encryption_key_previous = books.settings.data_encryption_key
    books.settings.data_encryption_key = SecretStr(data_crypto.new_key())
    alone = data_crypto.EncryptionKeys(books.settings.data_encryption_key)
    monkeypatch.setattr(data_crypto, "REKEY_ROWS", 2)
    real, calls = data_crypto.encrypt, []

    def cut_off(settings: Settings, text: str) -> str:
        """Encrypts the bank account, the first block of transactions and one more, then ends.

        :param settings: Settings of the app.
        :param text: The IBAN.
        :return: The token.
        :raises RuntimeError: From the fifth value on.
        """
        calls.append(text)
        if len(calls) > 4:
            raise RuntimeError("cut off")
        return real(settings, text)

    with monkeypatch.context() as patch:
        patch.setattr(data_crypto, "encrypt", cut_off)
        with pytest.raises(RuntimeError, match="cut off"):
            data_crypto.rekey(books.db, books.settings)
    books.db.rollback()

    assert data_crypto.count_unreadable(books.db, books.settings) == (6, 0)
    assert data_crypto.count_unreadable(books.db, alone) == (6, 3)
    assert data_crypto.rekey(books.db, books.settings) == 3
    assert data_crypto.count_unreadable(books.db, alone) == (6, 0)


def test_statements_go_with_the_fiscal_year(books: Books, monkeypatch: pytest.MonkeyPatch) -> None:
    """After the retention the statements of the year go; one that goes on keeps its later part."""
    db, account_id = books.db, books.group.account_id
    create_fiscal_year(db, account_id, YEAR + 1)
    later = Move(date(YEAR + 1, 1, 4), "5.00")
    load(books, camt([FEE, STRINGS]))
    across = load(books, camt([Move(date(YEAR, 12, 30), "4.00"), later], number="2"))
    set_opening_balance(db, books.year, books.cash, Decimal(0))
    match(books, [rows(books)[1]], [books.booked("19.90")])
    db.commit()
    move_clock(monkeypatch, date(YEAR + 11, 2, 1))
    lock_until(db, books.settings, books.group, date(YEAR, 12, 31))
    close_year(db, books.group, books.year.id)
    expiry.delete_expired_year(db, books.settings, account_id, books.year.id, str(YEAR))
    db.commit()
    assert [each.booked_on for each in rows(books)] == [later.day]
    assert [each.id for each in db.scalars(select(AccountingBankImport))] == [across.id]
    assert [each.id for each in db.scalars(select(AccountingDocument))] == [across.document_id]
