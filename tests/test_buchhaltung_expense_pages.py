# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the pages of the expense claims (#699): "Meine Auslagen" and those of the treasurer.

The rules are tested on the services, the JSON routes in ``test_buchhaltung_expenses_api.py``.
Names, IBANs and amounts are invented.
"""

from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.accounting_helpers import PDF, Books
from tests.bank_helpers import MEMBER_IBAN, Move, camt
from tests.cash_helpers import member_with
from tests.expense_helpers import (
    SPENT,
    TODAY,
    approve,
    approved,
    ask_twice_from,
    hand_in,
    join,
    make_expense_books,
)
from tests.helpers import HTMX, log_in
from tests.test_buchhaltung_proposal_pages import fields, flat
from tutti.config import Settings
from tutti.models import (
    AccountingExpenseClaim,
    AccountingExpensePayment,
    AccountingSettings,
    ExpenseStatus,
    User,
)
from tutti.modules.buchhaltung import expenses
from tutti.modules.buchhaltung.access import APPROVE

BASE = "/g/beispiel/accounting"
MINE = f"{BASE}/my-expenses"
CLUB = f"{BASE}/expenses"
FILE = ("bon.pdf", PDF, "application/pdf")
SPACED = " ".join(MEMBER_IBAN[start : start + 4] for start in range(0, len(MEMBER_IBAN), 4))


@pytest.fixture
def books(
    client: TestClient, db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> Books:
    """Creates books that can pay, on 20 May.

    :param client: Starts the app.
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


def typed(amount: str = "25,00", **values: Any) -> dict[str, Any]:
    """Fills in the form.

    :param amount: Amount as typed.
    :param values: Further or other fields.
    :return: The fields.
    """
    return {
        "amount": amount,
        "spent_on": SPENT.isoformat(),
        "purpose": "Kaffee für die Probe",
        "iban": SPACED,
        **values,
    }


def only_claim(books: Books) -> AccountingExpenseClaim:
    """Reads the only claim, as the request left it.

    :param books: The books.
    :return: The claim.
    """
    books.db.expire_all()
    return books.db.scalars(select(AccountingExpenseClaim)).one()


# ---- the member ----------------------------------------------------------------------------


def test_a_member_hands_in_with_the_phone(client: TestClient, books: Books, anna: User) -> None:
    """The photo of the camera is the receipt; the second time the bank data are there."""
    log_in(client, anna, books.settings)
    assert "Noch keine Auslagen." in client.get(MINE).text
    assert 'capture="environment"' in client.get(f"{MINE}/new").text
    answer = client.post(
        MINE, data=typed(remember="1"), files={"photo": FILE}, follow_redirects=False
    )
    claim = only_claim(books)
    assert answer.headers["location"] == f"{MINE}/{claim.id}"
    page = client.get(f"{MINE}/{claim.id}")
    assert "AL-00001 eingereicht." in page.text and SPACED in page.text
    assert "Der Kassier hat deine Auslage und prüft sie." in page.text
    assert client.get(f"{MINE}/{claim.id}/file").content == PDF

    listed = flat(client.get(MINE).text)
    assert "Kaffee für die Probe" in listed and "Gemerkte Bankverbindung" in listed
    form = client.get(f"{MINE}/new").text
    assert claim.iban_hint in form and MEMBER_IBAN not in form and SPACED not in form
    assert 'value="Anna Beispiel"' in form
    assert "vergessen" in client.post(f"{MINE}/payout-details/forget").text
    assert claim.iban_hint not in client.get(f"{MINE}/new").text


@pytest.mark.parametrize(
    ("changes", "files", "message"),
    [
        ({"amount": "fünf"}, True, "Betrag"),
        ({"iban": "DE12 3456"}, True, "IBAN"),
        ({"spent_on": "2026-05-21"}, True, "Zukunft"),
        ({}, False, "Bitte wähle den Beleg aus."),
    ],
)
def test_a_refused_form_keeps_what_was_typed(
    client: TestClient, books: Books, anna: User, changes: dict[str, str], files: bool, message: str
) -> None:
    """The form comes back with the message; the file has to be chosen again."""
    log_in(client, anna, books.settings)
    sent = {"receipt": FILE} if files else {"receipt": ("", b"")}
    answer = client.post(MINE, data=typed(**{"purpose": "Saiten", **changes}), files=sent)
    assert answer.status_code == 422
    assert message in answer.text
    assert ("Die Datei musst du noch einmal auswählen.</p>" in answer.text) is files
    assert fields(answer.text)["purpose"] == "Saiten"
    assert books.db.scalars(select(AccountingExpenseClaim)).all() == []


def test_a_refused_receipt_is_named_once(client: TestClient, books: Books, anna: User) -> None:
    """The message stands at the file; the hint to choose it again would only repeat it (#1324)."""
    log_in(client, anna, books.settings)
    wrong = {"receipt": ("beleg.txt", b"kein Beleg", "text/plain")}
    answer = client.post(MINE, data=typed(), files=wrong)
    assert answer.status_code == 422 and 'id="receipt-error"' in answer.text
    assert "Die Datei musst du noch einmal auswählen.</p>" not in answer.text


def test_a_question_is_answered(client: TestClient, books: Books, anna: User) -> None:
    """The form shows the question first and keeps everything else; an old form is refused."""
    claim = hand_in(books, anna, "1234.50")
    log_in(client, anna, books.settings)
    old = fields(client.get(f"{MINE}/{claim.id}/edit").text)
    assert old["amount"] == "1234,50"
    expenses.ask(books.db, books.group.account_id, claim.id, "Für welche Probe?", None)
    books.db.commit()
    assert "Der Kassier fragt: Für welche Probe?" in client.get(f"{MINE}/{claim.id}").text
    # The start page brings the question to the member (#1365), until it is answered
    home = client.get("/g/beispiel").text
    assert "1.234,50 € · Für welche Probe?" in home and f'href="{MINE}/{claim.id}"' in home

    late = client.post(f"{MINE}/{claim.id}", data=typed(version=old["version"], answer="Mai"))
    assert late.status_code == 409 and "inzwischen geändert" in late.text
    assert f'href="{MINE}/{claim.id}/edit" target="_blank"' in late.text
    page = client.get(f"{MINE}/{claim.id}/edit").text
    assert "Deine Antwort" in page
    data = typed("1234,50", iban="", version=fields(page)["version"], answer="Die im Mai")
    assert "Gespeichert." in client.post(f"{MINE}/{claim.id}", data=data).text
    claim = only_claim(books)
    assert (claim.status, claim.answer) == (ExpenseStatus.SUBMITTED, "Die im Mai")
    assert "Für welche Probe?" not in client.get("/g/beispiel").text
    assert claim.iban_hint


def test_after_the_approval_a_member_only_reads(
    client: TestClient, books: Books, anna: User, kim: User
) -> None:
    """No buttons, the form leads back, deleting is refused; before that it works."""
    (claim,) = approved(books, anna, kim, "5.00")
    log_in(client, anna, books.settings)
    page = client.get(f"{MINE}/{claim.id}").text
    assert "ist freigegeben" in page and "/edit" not in page and "/delete" not in page
    form = client.get(f"{MINE}/{claim.id}/edit", follow_redirects=False)
    assert form.headers["location"] == f"{MINE}/{claim.id}"
    client.post(f"{MINE}/{claim.id}/delete")
    changed = client.post(f"{MINE}/{claim.id}", data=typed("9,00"))
    assert only_claim(books).amount == 5 and "alert" in changed.text

    other = hand_in(books, anna)
    assert "Auslage gelöscht." in client.post(f"{MINE}/{other.id}/delete").text
    assert only_claim(books).id == claim.id


def test_the_pages_of_the_club_are_not_for_members(
    client: TestClient, books: Books, anna: User, kim: User
) -> None:
    """Neither the lists nor the claims of others."""
    claim = hand_in(books, kim)
    log_in(client, anna, books.settings)
    for path in (CLUB, f"{CLUB}/{claim.id}", f"{CLUB}/{claim.id}/file", f"{CLUB}/new"):
        assert client.get(path).status_code == 403
    for path in (f"{MINE}/{claim.id}", f"{MINE}/{claim.id}/file", f"{MINE}/{claim.id}/edit"):
        assert client.get(path).status_code == 404
    navigation = client.get(MINE).text
    assert f'href="{MINE}"' in navigation and f'href="{CLUB}"' not in navigation


# ---- the treasurer -------------------------------------------------------------------------


def test_the_treasurer_from_paper_to_the_statement(
    client: TestClient, books: Books, anna: User, kim: User
) -> None:
    """Entering, approving, the file for the bank, and the statement that settles it."""
    log_in(client, kim, books.settings)
    assert "Anna Beispiel" in client.get(f"{CLUB}/new").text
    missing = client.post(CLUB, data=typed(user_id=""), files={"receipt": FILE})
    assert missing.status_code == 422
    client.post(CLUB, data=typed(user_id=str(anna.id)), files={"receipt": FILE})
    claim = only_claim(books)
    path = f"{CLUB}/{claim.id}"
    page = client.get(path).text
    assert "Auslage freigeben" in page and "von Kim Kasse" in flat(page)
    assert claim.label in client.get(CLUB).text

    # Without a ledger account the dialog opens again with the message
    version = {"version": str(claim.change_seq)}
    refused = client.post(f"{path}/approve", data=version)
    assert refused.status_code == 200 and only_claim(books).status == ExpenseStatus.SUBMITTED
    decision = version | {"ledger_account_id": str(books.ledger("68200").id)}
    page = client.post(f"{path}/approve", data=decision).text
    assert "Freigegeben." in page and SPACED in page and f'data-copy="{MEMBER_IBAN}"' in page

    listed = client.get(f"{CLUB}?tab=pay").text
    assert f'value="{claim.id}"' in listed and "Zahlungsdatei erstellen" in listed
    order = {
        "claim_id": [str(claim.id)],
        "money_account_id": str(books.bank.id),
        "execute_on": TODAY.isoformat(),
    }
    made = client.post(f"{BASE}/expense-payments", data=order)
    assert "Zahlungsdatei erstellt." in made.text
    payment = books.db.scalars(select(AccountingExpensePayment)).one()
    answer = client.get(f"{BASE}/expense-payments/{payment.id}/file")
    assert answer.headers["content-disposition"].endswith('.xml"')
    assert answer.headers["cache-control"] == "no-store" and MEMBER_IBAN in answer.text

    debit = Move(TODAY, "-25.00", "Anna Beispiel", MEMBER_IBAN, claim.label)
    done = client.post(
        f"{BASE}/bank/imports",
        data={"money_account_id": str(books.bank.id)},
        files={"file": ("auszug.xml", camt([debit], opening=None), "application/xml")},
    )
    assert "1 Auslage ist damit erstattet." in done.text
    claim = only_claim(books)
    assert claim.status == ExpenseStatus.REIMBURSED
    page = client.get(path).text
    assert "/entries/" in page and "Als bezahlt eintragen" not in page
    history = client.get(f"{path}/history", headers=HTMX).text
    assert "Erstattet" in history and MEMBER_IBAN not in history
    assert "Korrektur eingetragen." in client.post(f"{path}/history", data={"note": "Ok"}).text


def test_asking_rejecting_and_taking_back(
    client: TestClient, books: Books, anna: User, kim: User
) -> None:
    """Each from its dialog; an empty reason and an old page are refused with a message."""
    claim = hand_in(books, anna)
    log_in(client, kim, books.settings)
    path, seen = f"{CLUB}/{claim.id}", {"version": str(claim.change_seq)}
    assert (
        "Rückfrage gestellt." in client.post(f"{path}/ask", data=seen | {"question": "Wofür?"}).text
    )
    assert (
        "inzwischen geändert" in client.post(f"{path}/reject", data=seen | {"reason": "Nein"}).text
    )
    approve(books, claim, kim)
    assert "Freigabe zurückgenommen." in client.post(f"{path}/take-back").text
    client.post(f"{path}/reject", data={"reason": " "})
    assert only_claim(books).status == ExpenseStatus.SUBMITTED
    page = client.post(f"{path}/reject", data={"reason": "Schon erstattet"}).text
    assert "Abgelehnt: Schon erstattet" in page and not only_claim(books).iban_token


def test_correcting_and_paying_by_hand(
    client: TestClient, books: Books, anna: User, kim: User
) -> None:
    """The form of the treasurer keeps the IBAN; the transfer is entered with its day."""
    claim = hand_in(books, anna)
    log_in(client, kim, books.settings)
    path = f"{CLUB}/{claim.id}"
    page = client.get(f"{path}/edit").text
    assert claim.iban_hint in page and "Das Mitglied verzichtet" in page
    data = typed("24,00", iban="", version=fields(page)["version"])
    assert "Gespeichert." in client.post(path, data=data).text
    claim = approve(books, only_claim(books), kim)
    assert client.get(f"{path}/edit", follow_redirects=False).headers["location"] == path
    paid = {"money_account_id": str(books.cash.id), "paid_on": TODAY.isoformat()}
    assert "Als bezahlt eingetragen." in client.post(f"{path}/pay", data=paid).text
    assert only_claim(books).status == ExpenseStatus.REIMBURSED


def test_a_payment_file_is_given_up_or_booked(
    client: TestClient, books: Books, anna: User, kim: User
) -> None:
    """From the list; an empty choice makes no file."""
    first, second = approved(books, anna, kim, "5.00", "7.00")
    log_in(client, kim, books.settings)
    target = f"{BASE}/expense-payments"
    order = {"money_account_id": str(books.bank.id), "execute_on": TODAY.isoformat()}
    client.post(target, data=order)
    assert books.db.scalars(select(AccountingExpensePayment)).all() == []

    def make() -> str:
        """Makes a file with both claims and returns its path."""
        client.post(target, data=order | {"claim_id": [str(first.id), str(second.id)]})
        books.db.expire_all()
        rows = books.db.scalars(select(AccountingExpensePayment)).all()
        return f"{target}/{max(rows, key=lambda row: row.created_at).id}"

    assert "Zahlungsdatei verworfen." in client.post(f"{make()}/cancel").text
    path = make()
    # Another file has another id, so the bank would carry out both (#1261)
    assert "Gib die Datei danach nicht mehr frei." in client.get(f"{CLUB}?tab=pay").text
    dialog = client.get(f"{CLUB}/{first.id}").text
    assert "Gib die alte Datei danach nicht mehr frei." in dialog
    assert "lade die neue herunter." in dialog
    assert "Aus der Zahlungsdatei genommen." in client.post(f"{CLUB}/{first.id}/take-out").text
    booked = client.post(f"{path}/book", data={"paid_on": TODAY.isoformat()})
    assert "1 Auslage erstattet." in booked.text
    books.db.expire_all()
    assert (first.status, second.status) == (ExpenseStatus.APPROVED, ExpenseStatus.REIMBURSED)


def test_the_second_person_has_a_list_of_their_own(
    client: TestClient, books: Books, anna: User, kim: User
) -> None:
    """No tabs, no bank data, one button; the first person does not get it."""
    ask_twice_from(books, "20.00")
    claim = approve(books, hand_in(books, anna), kim)
    path = f"{CLUB}/{claim.id}"
    log_in(client, kim, books.settings)
    page = client.get(path).text
    assert "braucht eine zweite Person" in page and "/approve-second" not in page

    lea = member_with(books.db, books.group, "Lea Zweite", APPROVE).user
    log_in(client, lea, books.settings)
    listed = client.get(CLUB).text
    assert claim.label in listed and "?tab=" not in listed
    page = client.get(path).text
    assert "/approve-second" in page and SPACED not in page and "verlauf" not in page
    version = {"version": str(claim.change_seq)}
    assert f"{claim.label} freigegeben." in client.post(f"{path}/approve-second", data=version).text
    assert client.get(path).status_code == 404
    assert "Nichts offen." in client.get(CLUB).text


def test_the_setup_asks_for_the_amount(client: TestClient, books: Books, kim: User) -> None:
    """Off by default; the amount comes back the way it was typed, and can be emptied."""
    log_in(client, kim, books.settings)
    setup = f"{BASE}/setup"
    data = {"fiscal_year_start_month": "1", "nonprofit": "1", "second_approval_from": "1.500,00"}
    for typed_amount, stored in (("1.500,00", Decimal(1500)), ("", None)):
        data["second_approval_from"] = typed_amount
        assert "Gespeichert." in client.post(setup, data=data).text
        books.db.expire_all()
        row = books.db.get_one(AccountingSettings, books.group.account_id)
        assert row.second_approval_from == stored
        shown = 'value="1500,00"' if stored else 'value=""'
        field = client.get(setup).text.split('name="second_approval_from"')[1].split(">")[0]
        assert shown in field
    # Whoever switches it off for a moment is seen
    page = client.get(f"{BASE}/locking/log").text
    assert page.count("Betrag für die zweite Freigabe geändert</") == 2
    assert "Zweite Freigabe ab: nie → 1500,00" in page and "€ → nie" in page
