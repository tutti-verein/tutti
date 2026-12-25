# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests that refusals of the bookkeeping name their field (#1271).

Wrong requests go to the API and the path of the field is compared, in a list with its place. The
forms of the web read the same errors under names of their own: the input has to be marked there,
and a message without one stands on top. That no refusal of the module is left out is checked by
``test_refused_fields.py`` in the source. All people, clubs and amounts are invented.
"""

import re
import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.accounting_helpers import REASON, YEAR, Books
from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.bank_helpers import Move
from tests.donation_helpers import GIVEN, give, income, make_donation_books, make_donor
from tests.expense_helpers import approve, hand_in, join
from tests.helpers import log_in
from tests.markup import refused_fields
from tests.test_buchhaltung_bank import only
from tests.test_buchhaltung_proposal_pages import wanted
from tests.test_buchhaltung_sources import buy
from tests.test_refused_fields import named
from tests.test_refused_fields_committee import refused_at
from tutti.config import Settings
from tutti.models import (
    AccountingEntry,
    AccountingLedgerGroup,
    AccountingProposal,
    EntryDirection,
    FiscalYearStatus,
    User,
)
from tutti.modules.buchhaltung import proposals
from tutti.modules.buchhaltung.bank_csv import MAX_NAME, CsvMapping, check_mapping
from tutti.modules.buchhaltung.entries import LineValues
from tutti.modules.buchhaltung.errors import AccountingError
from tutti.modules.buchhaltung.setup import settings_of

WEB = "/g/beispiel/accounting"
API = f"/api/v1{WEB}"
GONE = str(uuid.uuid4())
DAY = date(YEAR, 5, 4)


@pytest.fixture
def books(db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Books:
    """Creates books with a bank account, on 20 May.

    :param db_session: Database session of the test.
    :param settings: Settings of the app.
    :param monkeypatch: Moves the clock.
    :return: The books.
    """
    return make_donation_books(db_session, settings, monkeypatch)


@pytest.fixture
def kim(books: Books) -> User:
    """Creates the treasurer, who may also audit the books of others.

    :param books: The books.
    :return: The user.
    """
    return join(books, "Kim Kasse", "kassier")


@pytest.fixture
def api(app: FastAPI, client: TestClient, books: Books, kim: User) -> TestClient:
    """Signs the treasurer in, on the web and with a token for the API.

    :param app: App under test.
    :param client: Client of the test.
    :param books: The books.
    :param kim: The treasurer.
    :return: The client.
    """
    return sign_in(app, client, books, kim)


def sign_in(app: FastAPI, client: TestClient, books: Books, user: User) -> TestClient:
    """Signs somebody in, on the web and with a token for the API.

    :param app: App under test.
    :param client: Client of the test.
    :param books: The books.
    :param user: The user.
    :return: The client.
    """
    idp = FakeIdp()
    use_fake_idp(app, books.settings, idp)
    log_in(client, user, books.settings)
    client.headers.update(bearer(idp.token(sub=user.oidc_subject, email=user.email)))
    return client


def line(books: Books, amount: str = "10.00", **values: Any) -> dict[str, Any]:
    """Builds a line for sheet music.

    :param books: The books.
    :param amount: Its amount.
    :param values: Further or other values.
    :return: The line.
    """
    ledger = str(books.ledger("68200").id)
    return {"ledger_account_id": ledger, "amount": amount, **values}


def expense(books: Books, **values: Any) -> dict[str, Any]:
    """Builds an expense of 20 euros in two lines.

    :param books: The books.
    :param values: Further or other values.
    :return: The body.
    """
    return {
        "booked_on": DAY.isoformat(),
        "direction": "out",
        "amount": "20.00",
        "money_account_id": str(books.bank.id),
        "no_document_reason": REASON,
        "lines": [line(books), line(books)],
        **values,
    }


# --- entries ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"ledger_account_id": GONE}, "ledger_account_id"),
        ({"cost_center_id": GONE}, "cost_center_id"),
        ({"tax_key": "output_standard"}, "tax_key"),
        ({"amount": "0.00"}, "amount"),
        ({"text": "x" * 201}, "text"),
    ],
)
def test_a_line_names_its_place(
    api: TestClient, books: Books, changes: dict[str, Any], field: str
) -> None:
    """An app marks the second line, in a new entry, a change and a recurring entry alike."""
    lines = [line(books), line(books, **changes)]
    entry = books.draft("20.00")
    books.db.commit()

    made = api.post(f"{API}/entries", json=expense(books, lines=lines))
    assert named(made) == [f"lines.1.{field}"]
    changed = api.patch(
        f"{API}/entries/{entry.id}", json={"version": entry.version, "lines": lines}
    )
    assert named(changed) == [f"lines.1.{field}"]
    body = expense(books, lines=lines, name="Miete", rhythm="monthly", next_on=f"{YEAR}-06-01")
    del body["booked_on"]
    assert named(api.post(f"{API}/setup/recurring-entries", json=body)) == [f"lines.1.{field}"]


def test_accounts_that_are_archived_or_hold_money(api: TestClient, books: Books) -> None:
    """The conflict names the account as well."""
    money = line(books, ledger_account_id=str(books.ledger("18000").id))
    refused = api.post(f"{API}/entries", json=expense(books, lines=[money]))
    assert named(refused) == ["lines.0.ledger_account_id"]
    books.ledger("68200").archived = True
    books.festival.archived = True
    books.cash.archived = True
    books.db.commit()

    path = f"{API}/entries"
    assert named(api.post(path, json=expense(books)), 409) == ["lines.0.ledger_account_id"]
    other = line(books, ledger_account_id=str(books.ledger("52002").id))
    lines = [other, other | {"cost_center_id": str(books.festival.id)}]
    refused = api.post(path, json=expense(books, lines=lines))
    assert named(refused, 409) == ["lines.1.cost_center_id"]
    refused = api.post(path, json=expense(books, money_account_id=str(books.cash.id)))
    assert named(refused, 409) == ["money_account_id"]


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"money_account_id": GONE}, "money_account_id"),
        ({"direction": "transfer"}, "transfer_money_account_id"),
        (
            {"direction": "transfer", "transfer_money_account_id": GONE, "lines": []},
            "transfer_money_account_id",
        ),
        ({"document_ids": [GONE]}, "document_ids"),
        ({"book": True, "lines": []}, "lines"),
        ({"book": True, "amount": "21.00"}, "lines"),
    ],
)
def test_an_entry_names_its_field(
    api: TestClient, books: Books, changes: dict[str, Any], field: str
) -> None:
    """What is about the lines together names the list."""
    assert named(api.post(f"{API}/entries", json=expense(books, **changes))) == [field]


def test_a_transfer_has_no_lines(api: TestClient, books: Books) -> None:
    """The list is named, not the direction."""
    body = expense(books, direction="transfer", transfer_money_account_id=str(books.cash.id))
    assert named(api.post(f"{API}/entries", json=body)) == ["lines"]


def test_a_booked_line_needs_its_sphere(api: TestClient, books: Books) -> None:
    """The second line is named, whose account has no usual sphere."""
    other = books.ledger("52002")
    other.sphere = None
    books.db.commit()
    lines = [line(books), line(books, ledger_account_id=str(other.id))]

    refused = api.post(f"{API}/entries", json=expense(books, lines=lines, book=True))

    assert named(refused) == ["lines.1.sphere"]


def test_a_day_without_a_fiscal_year(api: TestClient, books: Books) -> None:
    """Booking and reversing name the day."""
    outside = f"{YEAR + 1}-02-01"
    refused = api.post(f"{API}/entries", json=expense(books, book=True, booked_on=outside))
    assert named(refused, 409) == ["booked_on"]
    entry = books.booked()
    books.db.commit()
    body = {"booked_on": outside, "reason": "Doppelt"}
    assert named(api.post(f"{API}/entries/{entry.id}/reverse", json=body), 409) == ["booked_on"]


def test_a_change_names_the_new_day_only(api: TestClient, books: Books) -> None:
    """A day outside the fiscal year of the number is refused, one that is stored is not named."""
    entry = books.booked()
    books.db.commit()
    path, outside = f"{API}/entries/{entry.id}", f"{YEAR + 1}-02-01"
    moved = api.patch(path, json={"version": entry.version, "booked_on": outside})
    assert named(moved, 409) == ["booked_on"]
    books.year.status = FiscalYearStatus.CLOSED
    books.db.commit()
    changed = api.patch(path, json={"version": entry.version, "text": "Marsch"})
    assert "abgeschlossen" in changed.json()["detail"]["message"]
    assert named(changed, 409) == []


def test_booking_a_draft_names_nothing_that_is_stored(api: TestClient, books: Books) -> None:
    """The request has neither lines nor a day; what is missing there says the message."""
    other = books.ledger("52002")
    other.sphere = None
    ledger = other.id
    empty = books.draft("20.00", lines=())
    uneven = books.draft("20.00", books.line("68200", "10.00"))
    vague = books.draft("20.00", LineValues(ledger, Decimal("20.00")))
    later = books.draft("20.00", booked_on=date(YEAR + 1, 2, 1))
    unproven = books.draft("20.00", no_document_reason="")
    books.db.commit()

    def book(entry: AccountingEntry) -> Any:
        """Books a draft.

        :param entry: The draft.
        :return: The answer.
        """
        return api.post(f"{API}/entries/{entry.id}/book", json={"version": entry.version})

    assert [named(book(entry)) for entry in (empty, uneven, vague)] == [[], [], []]
    assert named(book(later), 409) == []
    assert named(book(unproven)) == ["no_document_reason"]


# --- bank ------------------------------------------------------------------------------------


def test_an_assignment_names_the_entries(api: TestClient, books: Books) -> None:
    """The request has entries, no amount: the sum is theirs."""
    credit = only(books, Move(DAY, "50.00"))
    other, cash = income(books, "20.00"), books.booked("50.00", money_account_id=books.cash.id)
    books.db.commit()
    path = f"{API}/bank-transactions/{credit.id}/match"

    assert named(api.post(path, json={"entry_ids": [str(other.id)]})) == ["entry_ids"]
    assert named(api.post(path, json={"entry_ids": [str(cash.id)]}), 409) == ["entry_ids"]


def test_an_entry_of_a_transaction(api: TestClient, books: Books) -> None:
    """An entry on another money account or with another amount does not fit the bank."""
    paid = only(books, Move(DAY, "-20.00"))
    body = expense(books, bank_transaction_ids=[str(paid.id)])

    refused = api.post(f"{API}/entries", json=body | {"money_account_id": str(books.cash.id)})
    assert named(refused, 409) == ["money_account_id"]
    assert named(api.post(f"{API}/entries", json=body | {"amount": "21.00"})) == ["amount"]


def test_a_rule_from_a_transaction_without_an_iban(api: TestClient, books: Books) -> None:
    """A text to look for is the way out, so its field is named."""
    credit = only(books, Move(DAY, "50.00", iban=""))
    ledger = str(books.ledger("40450").id)

    refused = api.post(
        f"{API}/setup/bank-rules",
        json={"transaction_id": str(credit.id), "ledger_account_id": ledger},
    )

    assert named(refused) == ["search_text"]


@pytest.mark.parametrize(
    ("values", "field"),
    [
        ({"iban": "x" * (MAX_NAME + 1)}, "iban"),
        ({"purpose": ("a", "b", "c", "d")}, "purpose"),
        ({"skip": (("Status", "x" * (MAX_NAME + 1)),)}, "skip"),
    ],
)
def test_a_mapping_that_is_too_long(values: dict[str, Any], field: str) -> None:
    """The limits of the request keep it from here, the form of the web does not."""
    with pytest.raises(AccountingError) as caught:
        check_mapping(CsvMapping(booked_on="Datum", amount="Betrag", **values))
    assert caught.value.field == field


# --- donations, expenses, proposals ----------------------------------------------------------


@pytest.mark.parametrize("field", ["ledger_account_id", "cost_center_id"])
def test_a_donation_from_the_bank(api: TestClient, books: Books, kim: User, field: str) -> None:
    """The line of the entry is made from the request, API and page name the field of that."""
    credit = only(books, Move(GIVEN, "250.00"))
    donor = make_donor(books, kim)
    ledger = str(books.ledger("40450").id)
    body = {"donor_id": str(donor.id), "ledger_account_id": ledger, field: GONE}

    refused = api.post(f"{API}/bank-transactions/{credit.id}/donation", json=body)
    assert named(refused) == [field]
    page = api.post(f"{WEB}/donations", data=body | {"transaction": str(credit.id)})
    assert page.status_code == 422
    assert marked(page.text) == [field]


def test_a_donation_on_an_account_without_a_sphere(
    api: TestClient, books: Books, kim: User
) -> None:
    """The request has no sphere, another account is the way out."""
    credit = only(books, Move(GIVEN, "250.00"))
    ledger = books.ledger("40450")
    ledger.sphere = None
    donor = make_donor(books, kim)
    books.db.commit()
    body = {"donor_id": str(donor.id), "ledger_account_id": str(ledger.id)}

    refused = api.post(f"{API}/bank-transactions/{credit.id}/donation", json=body)
    page = api.post(f"{WEB}/donations", data=body | {"transaction": str(credit.id)})

    assert named(refused) == ["ledger_account_id"]
    assert marked(page.text) == ["ledger_account_id"]


def test_a_donation_names_nothing_of_its_transaction(
    api: TestClient, books: Books, kim: User
) -> None:
    """Money account and day come from the bank, the request has neither."""
    credit = only(books, Move(GIVEN, "250.00"))
    donor = make_donor(books, kim)
    body = {"donor_id": str(donor.id), "ledger_account_id": str(books.ledger("40450").id)}
    path = f"{API}/bank-transactions/{credit.id}/donation"
    books.bank.archived = True
    books.db.commit()
    assert named(api.post(path, json=body), 409) == []
    books.bank.archived = False
    settings_of(books.db, books.group.account_id).locked_until = GIVEN
    books.db.commit()
    assert named(api.post(path, json=body), 409) == []


def test_the_entry_of_a_donation(api: TestClient, books: Books, kim: User) -> None:
    """The donation stays as it is, so the entry that holds too little is named."""
    donor, entry = make_donor(books, kim), income(books, "20.00")
    body = {"donor_id": str(donor.id), "kind": "money", "amount": "50.00"}
    gift = api.post(f"{API}/donations", json=body | {"donated_on": GIVEN.isoformat()}).json()

    refused = api.put(f"{API}/donations/{gift['id']}/entry", json={"entry_id": str(entry.id)})

    assert named(refused) == ["entry_id"]


def test_expenses_that_are_paid(api: TestClient, books: Books, kim: User) -> None:
    """A claim without an IBAN names the list, a locked day the day of the payment."""
    anna = join(books, "Anna Beispiel")
    claim = approve(books, hand_in(books, anna, iban=""), kim)
    body = {
        "expense_ids": [str(claim.id)],
        "money_account_id": str(books.bank.id),
        "execute_on": f"{YEAR}-05-21",
    }
    assert named(api.post(f"{API}/expense-payments", json=body), 409) == ["expense_ids"]

    settings_of(books.db, books.group.account_id).locked_until = DAY
    books.db.commit()
    path = f"/expenses/{claim.id}/pay"
    books.db.refresh(claim)
    paid = {
        "money_account_id": str(books.bank.id),
        "paid_on": DAY.isoformat(),
        "version": claim.change_seq,
    }
    assert named(api.post(f"{API}{path}", json=paid), 409) == ["paid_on"]
    assert refused_at(api.post(f"{WEB}{path}", data=paid)) == "paid_on"
    paid |= {"paid_on": f"{YEAR}-05-12", "money_account_id": GONE}
    assert named(api.post(f"{API}{path}", json=paid)) == ["money_account_id"]


def test_a_payment_names_nothing_of_its_claims(api: TestClient, books: Books, kim: User) -> None:
    """What the treasurer chose before is archived by now; a request to pay has no such field."""
    claim = approve(books, hand_in(books, join(books, "Anna Beispiel")), kim)
    body = {
        "expense_ids": [str(claim.id)],
        "money_account_id": str(books.bank.id),
        "execute_on": f"{YEAR}-05-21",
    }
    payment = api.post(f"{API}/expense-payments", json=body)
    assert payment.status_code == 201, payment.text
    path = f"{API}/expense-payments/{payment.json()['id']}/book"
    books.bank.archived = True
    books.db.commit()
    refused = api.post(path, json={"paid_on": DAY.isoformat()})
    assert "archiviert" in refused.json()["detail"]["message"]
    assert named(refused, 409) == []


def test_paying_a_claim_whose_cost_center_is_archived(
    api: TestClient, books: Books, kim: User
) -> None:
    """The line comes from the claim, the money account from the request."""
    claim = approve(books, hand_in(books, join(books, "Anna Beispiel")), kim)
    proposal = books.db.scalars(select(AccountingProposal)).one()
    proposal.lines[0].cost_center_id = books.festival.id
    books.festival.archived = True
    books.db.commit()
    books.db.refresh(claim)
    body = {
        "money_account_id": str(books.bank.id),
        "paid_on": DAY.isoformat(),
        "version": claim.change_seq,
    }

    refused = api.post(f"{API}/expenses/{claim.id}/pay", json=body)

    assert "archiviert" in refused.json()["detail"]["message"]
    assert named(refused, 409) == []


def test_a_proposal_and_an_entry_the_other_way(api: TestClient, books: Books) -> None:
    """A purchase does not fit money that came in."""
    values = proposals.ProposalValues(EntryDirection.OUT, books.line("68200", "20.00").amount)
    proposal = proposals.propose(books.db, books.group, "noten.set", uuid.uuid4(), values)
    entry = income(books, "20.00")

    refused = api.post(f"{API}/proposals/{proposal.id}/link", json={"entry_id": str(entry.id)})

    assert named(refused) == ["entry_id"]


# --- setup, budget, locking, audit -----------------------------------------------------------


def test_opening_balances_name_their_place(api: TestClient, books: Books) -> None:
    """The place is that of the request, also after an account that is sent twice."""
    rows = [
        {"money_account_id": str(money), "amount": "1.00"}
        for money in (books.bank.id, books.bank.id, GONE)
    ]

    refused = api.put(
        f"{API}/setup/fiscal-years/{books.year.id}/opening-balances", json={"balances": rows}
    )

    assert named(refused) == ["balances.2.money_account_id"]


def test_a_usual_account_names_its_topic(api: TestClient) -> None:
    """The accounts are an object by topic."""
    body = {"accounts": {"repair": GONE}}
    refused = api.patch(f"{API}/setup/proposal-accounts", json=body)
    assert named(refused) == ["accounts.repair"]


def test_a_plan_names_account_or_group(api: TestClient, books: Books) -> None:
    """The page has one select for both and gets the message there."""
    path = f"/setup/fiscal-years/{books.year.id}/budget"
    ledger = str(books.ledger("68200").id)
    group = AccountingLedgerGroup(
        account_id=books.group.account_id,
        name="Sonstiges",
        direction=EntryDirection.OUT,
        position=99,
    )
    books.db.add(group)
    books.db.commit()

    for body, field, status in (
        ({}, "ledger_account_id", 422),
        ({"ledger_account_id": GONE}, "ledger_account_id", 422),
        ({"ledger_group_id": GONE}, "ledger_group_id", 422),
        ({"ledger_account_id": ledger}, "ledger_account_id", 409),
        ({"ledger_group_id": str(group.id)}, "ledger_group_id", 409),
    ):
        body |= {"amount": "10.00"}
        if status == 409:
            assert api.post(f"{API}{path}", json=body).status_code == 201
        assert named(api.post(f"{API}{path}", json=body), status) == [field]
    for target in (f"ledger:{GONE}", f"group:{GONE}", f"ledger:{ledger}"):
        page = api.post(f"{WEB}{path}", data={"target": target, "amount": "10"})
        assert refused_at(page) == "target"


def test_locking_a_day_that_is_not_over(api: TestClient) -> None:
    """The day is ``until`` in the request."""
    assert named(api.post(f"{API}/locking", json={"until": f"{YEAR}-05-31"})) == ["until"]


def test_an_audit_names_its_auditors(app: FastAPI, client: TestClient, books: Books) -> None:
    """The page has two selects, the request one list."""
    books.booked()
    books.db.commit()
    auditor = join(books, "Pia Prüferin", "kassenpruefer")
    sign_in(app, client, books, auditor)
    body = {"fiscal_year_id": str(books.year.id)}

    for ids in ([GONE], [str(auditor.id)] * 2):
        refused = client.post(f"{API}/audits", json=body | {"auditor_ids": ids})
        assert named(refused) == ["auditor_ids"]
    twice = dict.fromkeys(("first_auditor_id", "second_auditor_id"), str(auditor.id))
    assert refused_at(client.post(f"{WEB}/audit", data=body | twice)) == "second_auditor_id"


# --- forms -----------------------------------------------------------------------------------


def marked(page: str) -> list[str]:
    """Reads which inputs of a form are marked, a line by its id with the place.

    :param page: The page; its reason has to stand on top.
    :return: Ids of the inputs in lines, names of the others.
    """
    assert re.search(r'data-nw-refusal="[^"]+"[^>]*>.*?</i> \S', page)
    inputs = re.findall(r'is-invalid[^"]*"[^>]*?\bid="([^"]+)" name="([^"]+)"', page)
    return [found if found.startswith("line-") else name for found, name in inputs]


def typed(books: Books, **values: Any) -> dict[str, Any]:
    """Fills in the form of an expense whose second line was left empty.

    :param books: The books.
    :param values: Further or other fields.
    :return: The fields.
    """
    ledger = str(books.ledger("68200").id)
    return {
        "booked_on": DAY.isoformat(),
        "direction": "out",
        "amount": "20,00",
        "money_account_id": str(books.bank.id),
        "line_ledger": [ledger, "", ledger],
        "line_amount": ["10,00", "", "10,00"],
        "line_center": ["", "", ""],
        "line_tax": ["", "", ""],
        "line_sphere": ["", "", ""],
        "line_text": ["", "", ""],
        **values,
    }


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"line_ledger": ["68200", "", GONE]}, "line-1-ledger"),
        ({"line_center": ["", "", GONE]}, "line-1-center"),
        ({"line_tax": ["", "", "output_standard"]}, "line-1-tax"),
        ({"line_text": ["", "", "x" * 201]}, "line-1-text"),
        ({"line_amount": ["20,00", "", "0"]}, "line-1-amount"),
    ],
)
def test_a_form_marks_the_line(
    api: TestClient, books: Books, changes: dict[str, Any], field: str
) -> None:
    """The page leaves the empty line out as well, so the last one is its second."""
    if "line_ledger" in changes:
        changes = {"line_ledger": [str(books.ledger("68200").id), "", GONE]}
    recurring = {"name": "Miete", "rhythm": "monthly"}
    for path, more in (("/entries", {}), ("/setup/recurring-entries", recurring)):
        page = api.post(f"{WEB}{path}", data=typed(books, **changes, **more))
        assert page.status_code == 422, page.text[:300]
        assert marked(page.text) == [field], path


def test_what_is_about_all_lines_stands_on_top(api: TestClient, books: Books) -> None:
    """Only without any line the first one is the place to start."""
    path, booked = f"{WEB}/entries", {"book": "1", "no_document_reason": REASON}

    page = api.post(path, data=typed(books, **booked, amount="21,00")).text
    assert "Die Aufteilung ergibt" in page
    assert marked(page) == []
    empty = {"line_ledger": [""], "line_amount": [""]}
    page = api.post(path, data=typed(books, **booked, **empty)).text
    assert "mindestens ein Sachkonto" in page
    assert marked(page) == ["line-0-ledger"]


def test_a_form_marks_the_money_account(api: TestClient, books: Books) -> None:
    """An account of the bank that is gone is marked, a receipt that is gone has no input."""
    page = api.post(f"{WEB}/entries", data=typed(books, money_account_id=GONE))
    assert marked(page.text) == ["money_account_id"]
    (message,) = refused_fields(page.text).values()
    assert message in page.text.split('data-nw-refusal="money_account_id-error"')[1]
    page = api.post(f"{WEB}/entries", data=typed(books, document_id=[GONE]))
    assert "Diesen Beleg gibt es nicht." in page.text
    assert marked(page.text) == []


def test_a_missing_receipt_is_told_at_both_fields(api: TestClient, books: Books) -> None:
    """A phone starts at the photo, a desktop shows only the file (#1264)."""
    form = {"amount": "20,00", "spent_on": DAY.isoformat(), "purpose": "Notenpapier"}
    page = api.post(f"{WEB}/my-expenses", data=form)

    message = "Bitte wähle den Beleg aus."
    assert refused_fields(page.text) == {"photo": message, "receipt": message}
    assert page.text.count("data-nw-refusal=") == 1


# --- somebody else was faster ----------------------------------------------------------------


def outdated(api: TestClient, books: Books, kim: User, what: str, **typed: str) -> Any:
    """Sends the form of a dialog that shows an older state of its object.

    :param api: Client of the treasurer.
    :param books: The books.
    :param kim: The treasurer.
    :param what: Object and action, like ``expense/pay``.
    :param typed: Fields with another value.
    :return: The page after the redirect.
    """
    kind, action = what.split("/")
    data = {"version": "99", "question": "Wofür?", "reason": "Doppelt"}
    if kind == "expense":
        path = f"expenses/{hand_in(books, join(books, 'Anna Beispiel')).id}"
        data |= {"ledger_account_id": str(books.ledger("68200").id)}
        data |= {"money_account_id": str(books.bank.id), "paid_on": DAY.isoformat()}
    elif kind == "entry":
        path = f"entries/{(books.draft() if action == 'book' else books.booked()).id}"
        data |= {"no_document_reason": REASON, "booked_on": DAY.isoformat()}
    elif kind == "donation":
        path = f"donations/{give(books, make_donor(books, kim)).id}"
    else:
        path = f"proposals/{wanted(books, buy(books)).id}"
    books.db.commit()
    page = api.post(f"{WEB}/{path}/{action}", data=data | typed)
    assert page.status_code == 200 and "nw-toast-danger" in page.text
    assert "inzwischen" in page.text
    return page


@pytest.mark.parametrize("what", ["expense/approve", "donation/entry"])
def test_the_dialog_of_an_older_state_stays_closed(
    api: TestClient, books: Books, kim: User, what: str
) -> None:
    """The page behind it shows the state of now, and the dialog opened there takes it along.

    Opened again it would hide the page and send the old version once more, refused every time.
    """
    assert "data-nw-refused" not in outdated(api, books, kim, what).text


def test_an_entry_with_a_receipt_has_no_text_to_keep(
    api: TestClient, books: Books, kim: User
) -> None:
    """Its dialog asks for no reason and stays closed like the others."""
    page = outdated(api, books, kim, "entry/book", no_document_reason="").text
    assert "data-nw-refused" not in page and "Dein Text" not in page


@pytest.mark.parametrize(
    "what", ["expense/ask", "expense/reject", "proposal/reject", "entry/book", "entry/reverse"]
)
def test_a_text_for_an_older_state_is_kept_with_the_way_out(
    api: TestClient, books: Books, kim: User, what: str
) -> None:
    """The dialog opens again for the text, and the message says how to go on."""
    page = outdated(api, books, kim, what)
    assert "data-nw-refused" in page.text
    assert "lade die Seite neu" in page.text
