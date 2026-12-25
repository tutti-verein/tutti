# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of paying expense claims (#699): payment file, statement of the bank, by hand.

The file is checked against the schema of ISO 20022 in ``iso20022``. Names, IBANs and amounts
are invented.
"""

import io
import re
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree

import pytest
import xmlschema
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.accounting_helpers import PDF, Books, move_clock
from tests.bank_helpers import (
    MEMBER_IBAN,
    OTHER_IBAN,
    OWN_IBAN,
    SHOP_IBAN,
    Move,
    camt,
    details,
    entry,
)
from tests.expense_helpers import (
    TODAY,
    approve,
    approved,
    hand_in,
    join,
    make_expense_books,
)
from tutti import data_crypto
from tutti.clock import to_local
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.models import (
    Account,
    AccountingBankImport,
    AccountingBankTransaction,
    AccountingEntry,
    AccountingExpenseClaim,
    AccountingExpensePayment,
    BankTransactionStatus,
    EntryStatus,
    ObjectEvent,
    User,
)
from tutti.modules.buchhaltung import bank_imports, expense_payments, expenses, expiry, locking
from tutti.modules.buchhaltung.documents import document_file_key
from tutti.modules.buchhaltung.entries import book_entry, delete_draft
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.money_accounts import update_money_account
from tutti.modules.buchhaltung.sepa import NAMESPACE, Transfer, credit_transfer
from tutti.modules.buchhaltung.years import set_opening_balance

SCHEMA = Path(__file__).parent / "iso20022" / "pain.001.001.09.xsd"
NS = {"p": NAMESPACE}
PAID_ON = TODAY


@pytest.fixture(scope="module")
def schema() -> xmlschema.XMLSchema:
    """Reads the schema of the payment file.

    :return: The schema.
    """
    return xmlschema.XMLSchema(SCHEMA)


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
    """Creates a member.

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


def pay(
    books: Books, claims: list[AccountingExpenseClaim], execute_on: date = TODAY
) -> AccountingExpensePayment:
    """Puts claims into a payment file and commits.

    :param books: The books.
    :param claims: The claims.
    :param execute_on: Day the bank is to pay.
    :return: The payment.
    """
    payment = expense_payments.create_payment(
        books.db,
        books.settings,
        books.group,
        [claim.id for claim in claims],
        books.bank.id,
        execute_on,
    )
    books.db.commit()
    return payment


def content_of(books: Books, payment: AccountingExpensePayment) -> bytes:
    """Builds the file of a payment.

    :param books: The books.
    :param payment: The payment.
    :return: The XML.
    """
    return expense_payments.payment_file(
        books.db, books.settings, books.group.account_id, payment.id
    )[1]


def load(books: Books, *moves: Move, content: bytes | None = None) -> bank_imports.ImportRow:
    """Imports a statement and commits.

    :param books: The books.
    :param moves: Its transactions.
    :param content: The file when it is special.
    :return: The import with its counts.
    """
    row = bank_imports.import_statement(
        books.db,
        books.settings,
        books.group,
        books.bank.id,
        content or camt(moves, opening=None),
        "auszug.xml",
    )
    books.db.commit()
    return bank_imports.find_import(books.db, books.group.account_id, row.id)


def states(books: Books, claims: list[AccountingExpenseClaim]) -> list[str]:
    """Reads the states of claims again.

    :param books: The books.
    :param claims: The claims.
    :return: Their states.
    """
    for claim in claims:
        books.db.refresh(claim)
    return [claim.status.value for claim in claims]


# ---- the file ------------------------------------------------------------------------------


def test_three_claims_from_the_file_to_the_statement(
    books: Books, anna: User, kim: User, schema: xmlschema.XMLSchema
) -> None:
    """The way of the issue: a valid file, one debit, three entries with their receipts."""
    paul = join(books, "Paul Müller-Čapek")
    claims = [
        *approved(books, anna, kim, "12.50", "80.00"),
        approve(books, hand_in(books, paul, "7.49", iban=SHOP_IBAN), kim),
    ]
    payment = pay(books, claims)
    assert states(books, claims) == ["handed_over"] * 3
    content = content_of(books, payment)
    schema.validate(io.BytesIO(content))
    assert content_of(books, payment) == content

    root = ElementTree.fromstring(content)
    block = root.find("p:CstmrCdtTrfInitn/p:PmtInf", NS)
    assert block is not None
    assert block.findtext("p:NbOfTxs", namespaces=NS) == "3"
    assert block.findtext("p:CtrlSum", namespaces=NS) == "99.99"
    assert block.findtext("p:BtchBookg", namespaces=NS) == "true"
    assert block.findtext("p:ReqdExctnDt/p:Dt", namespaces=NS) == TODAY.isoformat()
    assert block.findtext("p:DbtrAcct/p:Id/p:IBAN", namespaces=NS) == OWN_IBAN
    rows = block.findall("p:CdtTrfTxInf", NS)
    assert [row.findtext("p:PmtId/p:EndToEndId", namespaces=NS) for row in rows] == [
        "AL-00001",
        "AL-00002",
        "AL-00003",
    ]
    assert rows[2].findtext("p:Cdtr/p:Nm", namespaces=NS) == "Paul Müller-Capek"
    assert rows[2].findtext("p:CdtrAcct/p:Id/p:IBAN", namespaces=NS) == SHOP_IBAN
    purpose = rows[0].findtext("p:RmtInf/p:Ustrd", namespaces=NS)
    assert purpose == "AL-00001 Kaffee für die Probe"

    result = load(
        books,
        Move(PAID_ON, "-99.99", name="", iban="", purpose=f"Sammler {payment.reference}"),
    )
    assert (result.expense_count, result.open_count) == (3, 0)
    assert states(books, claims) == ["reimbursed"] * 3
    [transaction] = books.db.scalars(select(AccountingBankTransaction)).all()
    assert transaction.status == BankTransactionStatus.BOOKED
    entries = books.db.scalars(select(AccountingEntry).order_by(AccountingEntry.amount)).all()
    assert [row.amount for row in entries] == [Decimal("7.49"), Decimal("12.50"), Decimal(80)]
    for row in entries:
        assert (row.status, row.booked_on) == (EntryStatus.DRAFT, PAID_ON)
        assert row.money_account_id == books.bank.id
        [receipt] = row.documents
        assert file_store(books.settings).size(document_file_key(receipt)) == len(PDF)
    # The bank has it now: the file is history
    with pytest.raises(AccountingError) as failed:
        content_of(books, payment)
    assert failed.value.status == 409


def test_what_the_bank_does_not_take_is_replaced(schema: xmlschema.XMLSchema) -> None:
    """Names and purposes only hold the characters and lengths of the rules."""
    content = credit_transfer(
        reference="TUTTI-260520-ABCDEFGH",
        created_at=expense_payments.to_local(expenses.utc_now()).replace(tzinfo=None),
        execute_on=TODAY,
        debtor="Stadtkapelle „Beispielstadt“ & Freunde e. V. " + "x" * 60,
        debtor_iban=OWN_IBAN,
        transfers=[Transfer("AL-00001", "漢字", MEMBER_IBAN, Decimal("1"), "Ža_€ " + "y" * 200)],
    )
    schema.validate(io.BytesIO(content))
    root = ElementTree.fromstring(content)
    names = [node.text or "" for node in root.iter(f"{{{NAMESPACE}}}Nm")]
    assert names[0].startswith("Stadtkapelle Beispielstadt & Freunde e. V.")
    assert (len(names[0]), names[-1]) == (70, "-")
    purpose = root.findtext(".//p:Ustrd", namespaces=NS) or ""
    assert purpose.startswith("Za yyy") and len(purpose) == 140
    assert root.findtext(".//p:InstdAmt", namespaces=NS) == "1.00"
    with pytest.raises(ValueError, match="needs a payment"):
        credit_transfer(
            reference="x",
            created_at=expenses.utc_now(),
            execute_on=TODAY,
            debtor="x",
            debtor_iban=OWN_IBAN,
            transfers=[],
        )


def test_a_file_needs_claims_that_can_be_paid(books: Books, anna: User, kim: User) -> None:
    """No choice, not approved, no IBAN, a bad day or account: each says what is wrong."""
    [good] = approved(books, anna, kim, "10.00")
    fresh = hand_in(books, anna)
    without = approve(books, hand_in(books, anna, iban=""), kim)

    def refused(claims: list, day: date = TODAY, money: object = None) -> AccountingError:
        """Tries to make a file and gives the refusal."""
        with pytest.raises(AccountingError) as failed:
            expense_payments.create_payment(
                books.db,
                books.settings,
                books.group,
                [claim.id for claim in claims],
                (money or books.bank).id,  # type: ignore[attr-defined]
                day,
            )
        books.db.rollback()
        return failed.value

    assert refused([]).field == "claim_id"
    assert refused([good, fresh]).status == 409
    assert without.label in str(refused([good, without]))
    assert refused([good], TODAY - timedelta(days=1)).field == "execute_on"
    assert refused([good], TODAY + timedelta(days=16)).field == "execute_on"
    assert refused([good], money=books.cash).field == "money_account_id"
    assert states(books, [good, fresh, without]) == ["approved", "submitted", "approved"]
    assert pay(books, [good], TODAY + timedelta(days=15)).execute_on > TODAY


def test_a_file_is_given_up_or_loses_a_claim(books: Books, anna: User, kim: User) -> None:
    """What the bank refused goes back into the list; an empty file disappears."""
    account_id = books.group.account_id
    claims = approved(books, anna, kim, "10.00", "20.00")
    payment = pay(books, claims)
    expense_payments.take_out(books.db, account_id, claims[0].id)
    books.db.commit()
    assert states(books, claims) == ["approved", "handed_over"]
    [row] = expense_payments.list_payments(books.db, account_id)
    assert (row.count, row.amount, row.settled) == (1, Decimal("20.00"), 0)
    assert content_of(books, payment).count(b"<CdtTrfTxInf>") == 1
    assert expense_payments.cancel_payment(books.db, account_id, payment.id) == 1
    books.db.commit()
    assert states(books, claims) == ["approved", "approved"]
    assert expense_payments.list_payments(books.db, account_id) == []
    with pytest.raises(UnknownObjectError):
        expense_payments.find_payment(books.db, account_id, payment.id)
    # The same claims go into a new file with a reference of its own
    assert pay(books, claims).reference != payment.reference


def head_of(content: bytes) -> tuple[str, str, str]:
    """Reads what a bank tells two files apart by.

    :param content: The XML.
    :return: Id of the message, id of its block and time.
    """
    root = ElementTree.fromstring(content)
    names = ("GrpHdr/p:MsgId", "PmtInf/p:PmtInfId", "GrpHdr/p:CreDtTm")
    found = [root.findtext(f"p:CstmrCdtTrfInitn/p:{name}", namespaces=NS) or "" for name in names]
    return found[0], found[1], found[2]


def leave(books: Books, *claims: AccountingExpenseClaim) -> None:
    """Takes claims out of their file, one after the other, and commits.

    :param books: The books.
    :param claims: The claims.
    """
    for claim in claims:
        expense_payments.take_out(books.db, books.group.account_id, claim.id)
        books.db.commit()


def debit(amount: str, reference: str) -> Move:
    """Builds the debit of a whole file.

    :param amount: Amount.
    :param reference: Id of the file the bank names.
    :return: The transaction.
    """
    return Move(PAID_ON, amount, name="", iban="", purpose=f"Sammler {reference}")


def test_a_file_that_lost_a_claim_is_a_new_one_for_the_bank(
    books: Books,
    anna: User,
    kim: User,
    schema: xmlschema.XMLSchema,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Another content has another id and time, the same content the same (#1261)."""
    claims = approved(books, anna, kim, "10.00", "20.00", "40.00")
    payment = pay(books, claims)
    first = content_of(books, payment)
    assert content_of(books, payment) == first

    heads = [head_of(first)]
    moments = [datetime(2030, 5, 20, 10, number, tzinfo=UTC) for number in (2, 3)]
    for moment, claim in zip(moments, claims[:2], strict=True):
        monkeypatch.setattr(expense_payments, "utc_now", lambda now=moment: now)
        leave(books, claim)
        content = content_of(books, payment)
        schema.validate(io.BytesIO(content))
        assert content_of(books, payment) == content
        heads.append(head_of(content))

    ids = [head[0] for head in heads]
    assert ids == [ids[0], f"{ids[0]}-2", f"{ids[0]}-3"]
    assert [head[1] for head in heads] == ids
    # Local time of the installation, whatever its zone is
    local = [to_local(moment).replace(tzinfo=None).isoformat() for moment in moments]
    assert [head[2] for head in heads[1:]] == local
    assert heads[0][2] not in heads[1][2]
    # What the rules of the banks allow for an id
    assert all(re.fullmatch(r"[A-Z0-9-]{1,35}", each) for each in ids)
    history = [
        (event.event, event.data.get("reference"))
        for event in books.db.scalars(
            select(ObjectEvent)
            .where(ObjectEvent.object_id == claims[1].id)
            .order_by(ObjectEvent.seq.desc())
            .limit(2)
        )
    ]
    assert history == [("taken_out", ids[1]), ("handed_over", ids[0])]


# ---- statement of the bank -----------------------------------------------------------------


def test_a_single_transfer_is_found_by_the_number(books: Books, anna: User, kim: User) -> None:
    """The treasurer transferred it by hand and named the claim in the purpose."""
    first, second = approved(books, anna, kim, "10.00", "10.00")
    move = Move(PAID_ON, "-10.00", "Anna Beispiel", MEMBER_IBAN, "al 00002 Kaffee")
    assert load(books, move).expense_count == 1
    assert states(books, [first, second]) == ["approved", "reimbursed"]


@pytest.mark.parametrize(
    "move",
    [
        # Another amount than the claim it names
        Move(PAID_ON, "-9.00", "Anna Beispiel", MEMBER_IBAN, "AL-00001"),
        # The right amount, but nothing says what for
        Move(PAID_ON, "-10.00", "Anna Beispiel", MEMBER_IBAN, "Danke"),
        # Money that came in
        Move(PAID_ON, "10.00", "Anna Beispiel", MEMBER_IBAN, "AL-00001"),
    ],
)
def test_a_doubtful_transaction_stays_open(books: Books, anna: User, kim: User, move: Move) -> None:
    """The treasurer decides: the proposal of the claim is there."""
    claims = approved(books, anna, kim, "10.00")
    result = load(books, move)
    assert (result.expense_count, result.open_count) == (0, 1)
    assert states(books, claims) == ["approved"]


@pytest.mark.parametrize(("days", "found"), [(0, 2), (7, 2), (8, 0)])
def test_a_silent_debit_is_the_file_of_these_days(
    books: Books, anna: User, kim: User, days: int, found: int
) -> None:
    """Some banks name nothing: then sum and day have to fit exactly one file."""
    pay(books, approved(books, anna, kim, "10.00", "20.00"))
    move = Move(PAID_ON + timedelta(days=days), "-30.00", name="", iban="", purpose="Sammler")
    assert load(books, move).expense_count == found


def test_a_debit_to_somebody_is_not_the_file(books: Books, anna: User, kim: User) -> None:
    """A direct debit of the same sum names who took it, a batch names nobody."""
    claims = approved(books, anna, kim, "10.00", "20.00")
    pay(books, claims)
    assert load(books, Move(PAID_ON, "-30.00", "Kartenzahlung", iban="")).expense_count == 0
    assert states(books, claims) == ["handed_over"] * 2


def test_one_of_several_does_not_speak_for_all(books: Books, anna: User, kim: User) -> None:
    """The number in the first detail of a batch is that of one transfer, not of the sum."""
    claims = approved(books, anna, kim, "30.00")
    parts = [Move(PAID_ON, "-10.00", "Anna Beispiel"), Move(PAID_ON, "-20.00", "Musikhaus")]
    first, second = (details(each) for each in parts)
    first = first.replace("<TxDtls>", "<TxDtls><Refs><EndToEndId>AL-00001</EndToEndId></Refs>")
    batch = Move(PAID_ON, "-30.00", name="", iban="", purpose="Sammler")
    content = camt([batch], opening=None, entries=entry(batch, parts=first + second))
    assert load(books, content=content).expense_count == 0
    assert states(books, claims) == ["approved"]
    alone = camt([batch], opening=None, number="2", entries=entry(batch, parts=first))
    books.db.query(AccountingBankTransaction).delete()
    books.db.commit()
    assert load(books, content=alone).expense_count == 1


def test_a_second_export_names_the_file(books: Books, anna: User, kim: User) -> None:
    """The first file of the bank said nothing, the next one of the same days has the reference."""
    claims = approved(books, anna, kim, "10.00", "20.00")
    payment = pay(books, claims, execute_on=PAID_ON + timedelta(days=5))
    move = Move(PAID_ON, "-30.00", name="", iban="", purpose="Sammler")
    silent = camt([move], opening=None)
    assert load(books, content=silent).expense_count == 0
    batch = f"<NtryDtls><Btch><PmtInfId>{payment.reference}</PmtInfId></Btch>".encode()
    result = load(books, content=silent.replace(b"<NtryDtls>", batch))
    assert result.bank_import.duplicate_count == 1
    assert states(books, claims) == ["reimbursed"] * 2


def test_a_claim_without_an_iban_stops_the_file(books: Books, anna: User, kim: User) -> None:
    """The message names the claim instead of a file the bank refuses."""
    claims = approved(books, anna, kim, "10.00", "20.00")
    payment = pay(books, claims)
    claims[1].iban_token = ""
    books.db.commit()
    with pytest.raises(AccountingError) as failed:
        content_of(books, payment)
    assert failed.value.status == 409 and "AL-00002" in str(failed.value)


def test_the_file_stays_the_same_when_the_club_changes(books: Books, anna: User, kim: User) -> None:
    """One reference is one file: the bank would not notice another debtor as a repetition."""
    db, account_id = books.db, books.group.account_id
    first = pay(books, approved(books, anna, kim, "10.00"))
    before = content_of(books, first)
    assert OWN_IBAN.encode() in before

    update_money_account(db, books.settings, account_id, books.bank.id, {"iban": OTHER_IBAN})
    db.get_one(Account, account_id).name = "Anderer Verein"
    db.commit()

    assert content_of(books, first) == before
    second = content_of(books, pay(books, approved(books, anna, kim, "20.00")))
    assert OTHER_IBAN.encode() in second and b"Anderer Verein" in second


def test_a_payment_keeps_its_iban_with_the_new_key(books: Books, anna: User, kim: User) -> None:
    """While the key changes the IBAN of the bank account may still have the former one."""
    claim = approve(books, hand_in(books, anna), kim)
    books.settings.data_encryption_key_previous = books.settings.data_encryption_key
    books.settings.data_encryption_key = SecretStr(data_crypto.new_key())
    payment = pay(books, [claim])
    alone = data_crypto.EncryptionKeys(books.settings.data_encryption_key)
    assert data_crypto.decrypt(alone, payment.iban_token) == OWN_IBAN


def test_an_imported_file_without_its_debtor_takes_the_one_of_today(
    books: Books, anna: User, kim: User
) -> None:
    """An older export does not know who paid."""
    payment = pay(books, approved(books, anna, kim, "10.00"))
    before = content_of(books, payment)
    payment.debtor_name = payment.iban_token = payment.iban_hint = ""
    books.db.commit()
    assert content_of(books, payment) == before


def test_the_reference_is_read_from_the_batch(books: Books, anna: User, kim: User) -> None:
    """Other banks put the reference of the file only into the block of the batch."""
    claims = approved(books, anna, kim, "10.00", "20.00")
    payment = pay(books, claims)
    move = Move(PAID_ON, "-30.00", name="", iban="", purpose="SEPA-Sammelueberweisung")
    batch = f"<Btch><PmtInfId>{payment.reference}</PmtInfId><NbOfTxs>2</NbOfTxs></Btch>"
    content = camt([move], opening=None).replace(b"<NtryDtls>", f"<NtryDtls>{batch}".encode())
    assert details(move).encode() in content
    # Far from the day of the file, so only the reference can tell
    payment.execute_on = PAID_ON - timedelta(days=60)
    books.db.commit()
    assert load(books, content=content).expense_count == 2
    assert states(books, claims) == ["reimbursed"] * 2


def test_a_locked_day_does_not_stop_the_import(
    books: Books, anna: User, kim: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What cannot be booked stays open, the statement is imported all the same."""
    claims = approved(books, anna, kim, "10.00")
    move_clock(monkeypatch, date(2027, 2, 1))
    set_opening_balance(books.db, books.year, books.cash, Decimal(0))
    locking.lock_until(books.db, books.settings, books.group, date(2026, 5, 31))
    books.db.commit()
    move = Move(PAID_ON, "-10.00", "Anna Beispiel", MEMBER_IBAN, "AL-00001")
    result = load(books, move)
    assert (result.expense_count, result.open_count) == (0, 1)
    assert states(books, claims) == ["approved"]


def test_a_deleted_draft_opens_the_claim_again(books: Books, anna: User, kim: User) -> None:
    """The claim follows its entry in both directions."""
    claims = approved(books, anna, kim, "10.00", "20.00")
    payment = pay(books, claims)
    assert expense_payments.book_payment(
        books.db, books.settings, books.group, payment.id, PAID_ON, kim
    )
    books.db.commit()
    assert states(books, claims) == ["reimbursed"] * 2
    entry = books.db.scalars(select(AccountingEntry).where(AccountingEntry.amount == 10)).one()
    delete_draft(books.db, books.group, entry)
    books.db.commit()
    assert states(books, claims) == ["handed_over", "reimbursed"]
    row = expense_payments.find_payment(books.db, books.group.account_id, payment.id)
    assert (row.count, row.settled) == (1, 1)
    # Giving the file up leaves the paid one alone
    expense_payments.cancel_payment(books.db, books.group.account_id, payment.id)
    books.db.commit()
    assert states(books, claims) == ["approved", "reimbursed"]


@pytest.mark.parametrize(
    ("version", "amount"),
    [
        # What was in the older files, with the claims that have left them since
        (1, "-70.00"),
        (2, "-60.00"),
        # An older file with the sum of today, and the file of today with another sum
        (1, "-40.00"),
        (2, "-40.00"),
        (3, "-70.00"),
    ],
)
def test_the_debit_of_an_older_file_stays_open(
    books: Books, anna: User, kim: User, version: int, amount: str
) -> None:
    """The bank may have sent a claim back that left the file, so nothing is booked (#1261)."""
    claims = approved(books, anna, kim, "10.00", "20.00", "40.00")
    payment = pay(books, claims)
    references = [payment.reference]
    for claim in claims[:2]:
        leave(books, claim)
        references.append(payment.reference)
    result = load(books, debit(amount, references[version - 1]))
    assert (result.expense_count, result.open_count) == (0, 1)
    assert states(books, claims) == ["approved", "approved", "handed_over"]


def test_the_debit_of_the_new_file_pays_what_is_left(books: Books, anna: User, kim: User) -> None:
    """The way it is meant: the claim that left the file keeps waiting."""
    claims = approved(books, anna, kim, "10.00", "20.00", "40.00")
    payment = pay(books, claims)
    leave(books, claims[0])
    assert load(books, debit("-60.00", payment.reference)).expense_count == 2
    assert states(books, claims) == ["approved", "reimbursed", "reimbursed"]


def test_an_older_file_that_names_its_claims_stays_open(
    books: Books, anna: User, kim: User
) -> None:
    """Also with the numbers of all its claims the one that left is not booked."""
    claims = approved(books, anna, kim, "10.00", "20.00")
    reference = pay(books, claims).reference
    leave(books, claims[0])
    numbers = " ".join(claim.label for claim in claims)
    named = debit("-30.00", f"{reference} {numbers}")
    assert load(books, named, debit("-30.00", numbers)).expense_count == 0
    assert states(books, claims) == ["approved", "handed_over"]


def test_a_transfer_of_the_file_booked_on_its_own_is_found(
    books: Books, anna: User, kim: User
) -> None:
    """Some banks show every transfer with its number and the id of the file."""
    claims = approved(books, anna, kim, "10.00", "20.00")
    payment = pay(books, claims)
    move = debit("-20.00", f"{payment.reference} {claims[1].label}")
    assert load(books, move).expense_count == 1
    assert states(books, claims) == ["handed_over", "reimbursed"]


@pytest.mark.parametrize(
    ("text", "reference", "found"),
    [
        ("Sammler TUTTI-260520-ABCDEFGH", "TUTTI-260520-ABCDEFGH", True),
        ("Sammler tutti-260520-ABC DEFGH", "TUTTI-260520-ABCDEFGH", True),
        ("TUTTI-260520-ABCDEFGH 12 Posten", "TUTTI-260520-ABCDEFGH", True),
        ("TUTTI-260520-ABCDEFGH-12", "TUTTI-260520-ABCDEFGH", False),
        ("TUTTI-260520-ABCDEFGH-12", "TUTTI-260520-ABCDEFGH-12", True),
        ("TUTTI-260520-ABCDEFGH-12 2 Posten", "TUTTI-260520-ABCDEFGH-12", True),
        ("TUTTI-260520-ABCDEFGH-12", "TUTTI-260520-ABCDEFGH-2", False),
        ("TUTTI-260520-ABCDEFGH-12", "TUTTI-260520-ABCDEFGH-13", False),
        ("TUTTI-260520-ABCDEFGH-20", "TUTTI-260520-ABCDEFGH-2", False),
        ("TUTTI-260520-ABCDEFGH-2", "TUTTI-260520-ABCDEFGH-12", False),
        ("TUTTI-260520-ABCDEFGH 2 Posten", "TUTTI-260520-ABCDEFGH-2", False),
    ],
)
def test_two_files_of_an_order_are_not_mixed_up(text: str, reference: str, found: bool) -> None:
    """Every number is a file of its own (#1261)."""
    assert expense_payments._names_file(text, reference) is found


# ---- by hand -------------------------------------------------------------------------------


def test_by_hand_from_any_money_account(books: Books, anna: User, kim: User) -> None:
    """Also a claim without an IBAN: the money went out in another way."""
    claim = approve(books, hand_in(books, anna, "10.00", iban=""), kim)

    def by_hand(day: date) -> None:
        """Books the claim as paid from the bank account."""
        expense_payments.book_by_hand(
            books.db, books.settings, books.group, claim.id, books.bank.id, day, kim
        )

    with pytest.raises(AccountingError) as failed:
        by_hand(TODAY + timedelta(days=1))
    assert failed.value.field == "paid_on"
    books.db.rollback()
    by_hand(TODAY)
    books.db.commit()
    assert states(books, [claim]) == ["reimbursed"]
    [entry] = books.db.scalars(select(AccountingEntry)).all()
    assert (entry.counterparty, entry.external_reference) == ("Anna Beispiel", "AL-00001")
    with pytest.raises(AccountingError) as failed:
        by_hand(TODAY)
    assert failed.value.status == 409


def test_an_old_slip_in_the_day_of_the_receipt_does_not_stop_the_payment(
    books: Books, anna: User, kim: User
) -> None:
    """A receipt from before the rule for days (#1183) is paid by hand and with the file."""
    claims = approved(books, anna, kim, "10.00", "15.00")
    slip = date(26, 5, 4)
    for claim in claims:
        claim.spent_on = slip
    books.db.commit()

    pay_by_hand = (books.db, books.settings, books.group, claims[0].id, books.bank.id, TODAY, kim)
    expense_payments.book_by_hand(*pay_by_hand)
    payment = pay(books, claims[1:])
    expense_payments.book_payment(books.db, books.settings, books.group, payment.id, TODAY, kim)
    books.db.commit()

    assert states(books, claims) == ["reimbursed", "reimbursed"]
    entries = books.db.scalars(select(AccountingEntry)).all()
    assert [(entry.booked_on, entry.document_date) for entry in entries] == [(TODAY, slip)] * 2


def test_claims_go_with_their_fiscal_year(
    books: Books, anna: User, kim: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ten years later the paid claim, its receipt and its file are deleted, an open one stays."""
    paid, waiting = approved(books, anna, kim, "10.00", "20.00")
    payment = pay(books, [paid])
    expense_payments.book_payment(books.db, books.settings, books.group, payment.id, PAID_ON, kim)
    book_entry(books.db, books.group, books.db.scalars(select(AccountingEntry)).one())
    books.db.commit()
    books.db.refresh(paid)
    key, year = paid.storage_key, books.year
    claims = expiry._claims_of(books.db, year)
    assert claims == [paid]
    expiry.allow_deletion(books.db)
    expiry._delete_entries(books.db, books.settings, year)
    expiry._delete_claims(books.db, books.settings, books.group.account_id, claims)
    books.db.commit()
    assert books.db.scalars(select(AccountingExpenseClaim)).all() == [waiting]
    assert books.db.scalars(select(AccountingExpensePayment)).all() == []
    assert file_store(books.settings).size(key) is None
    assert books.db.scalars(select(AccountingBankImport)).all() == []
