# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the pages that set up the books (#693): reading, changing, refusals, checklist.

The rules themselves are tested on the services in ``test_buchhaltung_setup.py``, the JSON routes in
``test_buchhaltung_setup_api.py``. All names and numbers are invented; the IBAN is the example of
the standard.
"""

import re
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.accounting_helpers import Books, make_books
from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tests.test_buchhaltung_proposal_pages import fields
from tutti import data_crypto
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.models import (
    AccountingCostCenter,
    AccountingFiscalYear,
    AccountingLedgerAccount,
    AccountingMoneyAccount,
    AccountingOpeningBalance,
    AccountingProposalAccount,
    Group,
    ProposalTopic,
    Role,
    VatStatus,
)
from tutti.modules import switch_modules
from tutti.modules.buchhaltung.reading import read_amount
from tutti.modules.buchhaltung.setup import settings_of, vat_status_on
from tutti.modules.buchhaltung.start import checklist

BASE = "/g/beispiel/accounting/setup"
PAGES = ("", "/ledger-accounts", "/money-accounts", "/cost-centers", "/fiscal-years")
IBAN = "DE89 3704 0044 0532 0130 00"


def treasurer(client: TestClient, db: Session, settings: Settings, group: Group) -> None:
    """Logs a treasurer of the group in.

    :param client: Test client.
    :param db: Database session.
    :param settings: Settings of the app.
    :param group: The group.
    """
    user = make_user(db, "Kim Kasse")
    add_member(db, group, user, Role.MEMBER, extra_roles=("kassier",))
    log_in(client, user, settings)


@pytest.fixture
def books(client: TestClient, db_session: Session, settings: Settings) -> Books:
    """Creates books and logs their treasurer in.

    :param client: Test client.
    :param db_session: Database session.
    :param settings: Settings of the app.
    :return: The books, with a key for the IBAN.
    """
    settings.data_encryption_key = SecretStr(data_crypto.new_key())
    result = make_books(db_session, settings)
    treasurer(client, db_session, settings, result.group)
    return result


def test_pages_show_the_books(client: TestClient, books: Books) -> None:
    """Every page opens for the treasurer, with its rows and its forms."""
    texts = {page: client.get(BASE + page).text for page in PAGES}

    assert "Der Verein ist als gemeinnützig anerkannt" in texts[""]
    assert "68200" in texts["/ledger-accounts"]
    assert "Vereinskonto" in texts["/money-accounts"]
    assert "Sommerfest" in texts["/cost-centers"]
    assert "01.01.2026 – 31.12.2026" in texts["/fiscal-years"]
    assert all('method="post"' in text and "btn-primary" in text for text in texts.values())
    year = client.get(f"{BASE}/fiscal-years/{books.year.id}")
    assert year.status_code == 200
    assert "Barkasse" in year.text


def test_an_auditor_reads_but_gets_no_buttons(
    client: TestClient, db_session: Session, settings: Settings
) -> None:
    """The pages open without dialogs, and a change is refused."""
    books = make_books(db_session, settings)
    user = make_user(db_session, "Pia Prüfer")
    add_member(db_session, books.group, user, Role.MEMBER, extra_roles=("kassenpruefer",))
    log_in(client, user, settings)

    for page in (*PAGES, f"/fiscal-years/{books.year.id}"):
        answer = client.get(BASE + page)
        assert answer.status_code == 200
        assert "data-bs-target" not in answer.text.split('class="nw-page-head"')[1]
    assert client.post(f"{BASE}/cost-centers", data={"name": "X", "code": "X"}).status_code == 403


def test_the_start_page_leads_through_the_setup(
    client: TestClient, db_session: Session, settings: Settings
) -> None:
    """A club sets its books up over the pages alone, then the list of steps is gone."""
    group = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    switch_modules(db_session, group, [*group.enabled_modules, "buchhaltung"])
    db_session.commit()
    treasurer(client, db_session, settings, group)
    start = client.get("/g/beispiel/accounting").text
    assert start.count("bi-check-circle-fill") == 0
    assert "Erste Schritte" in start
    assert db_session.scalars(select(AccountingCostCenter.name)).all() == [group.name]

    client.post(f"{BASE}/ledger-accounts/load-chart")
    bank = db_session.scalar(
        select(AccountingLedgerAccount.id).where(AccountingLedgerAccount.number == "18000")
    )
    client.post(
        f"{BASE}/money-accounts",
        data={"name": "Vereinskonto", "kind": "bank", "ledger_account_id": str(bank)},
    )
    client.post(f"{BASE}/fiscal-years", data={"year": str(today().year)})
    assert client.get("/g/beispiel/accounting").text.count("bi-check-circle-fill") == 3
    year = db_session.scalars(select(AccountingFiscalYear)).one()
    money = db_session.scalars(select(AccountingMoneyAccount)).one()
    client.post(
        f"{BASE}/fiscal-years/{year.id}/opening-balances",
        data={"money_account_id": str(money.id), "amount": "1.250,50"},
    )
    client.post(
        f"{BASE}/vat-periods", data={"status": "small_business", "valid_from": "2026-01-01"}
    )

    assert db_session.scalars(select(AccountingOpeningBalance.amount)).all() == [Decimal("1250.50")]
    assert checklist(db_session, group.account_id).complete
    assert "Erste Schritte" not in client.get("/g/beispiel/accounting").text


def test_settings_are_saved(client: TestClient, books: Books) -> None:
    """The form changes every field; an unchecked box counts as no."""
    answer = client.post(
        BASE,
        data={
            "fiscal_year_start_month": "9",
            "tax_number": "12/345/67890",
            "tax_office": "Finanzamt Beispielstadt",
            "datev_consultant_number": "1234567",
            "datev_client_number": "42",
        },
    )

    assert "Gespeichert." in answer.text
    row = settings_of(books.db, books.group.account_id)
    books.db.refresh(row)
    assert (row.fiscal_year_start_month, row.nonprofit) == (9, False)
    assert (row.tax_office, row.datev_client_number) == ("Finanzamt Beispielstadt", "42")


@pytest.mark.parametrize(
    ("path", "data", "field"),
    [
        ("/vat-periods", {"status": "standard", "valid_from": "gestern"}, "valid_from"),
        ("/ledger-accounts", {"number": "123", "name": "Kurz", "kind": "expense"}, "number"),
        ("/ledger-accounts", {"number": "68200", "name": "Doppelt", "kind": "expense"}, "number"),
        ("/cost-centers", {"name": "Fest", "code": "FEST"}, "code"),
        ("/fiscal-years", {"year": "2030"}, "year"),
    ],
)
def test_a_refusal_names_the_field(
    client: TestClient, books: Books, path: str, data: dict[str, str], field: str
) -> None:
    """The toast is marked as refused with its field, so the dialog opens again there."""
    answer = client.post(BASE + path, data=data)

    assert answer.status_code == 200
    toast = re.search(r"<[^>]*data-nw-refused[^>]*>", answer.text)
    assert toast is not None and f'data-field="{field}"' in toast.group()


@pytest.mark.parametrize(
    ("name", "value", "sentence"),
    [
        ("datev_client_number", "x", "Die Nummer besteht aus 1 bis 5 Ziffern"),
        ("second_approval_from", "viel", "Bitte gib einen Betrag"),
        ("fiscal_year_start_month", "13", "Bitte wähle einen Monat."),
    ],
)
def test_refused_settings_keep_everything_that_was_entered(
    client: TestClient, books: Books, name: str, value: str, sentence: str
) -> None:
    """One bad field costs no other entry: the page comes back filled and marks the field."""
    entered = {
        "fiscal_year_start_month": "9",
        "nonprofit": "1",
        "tax_number": "12/345/67890",
        "tax_office": "Finanzamt Beispielstadt",
        "datev_consultant_number": "1234567",
        "datev_client_number": "42",
        "second_approval_from": "250",
        name: value,
    }
    answer = client.post(BASE, data=entered)

    assert answer.status_code == 422
    alert = re.search(rf'<p[^>]*data-nw-refusal="{name}-error"[^>]*>(.*?)</p>', answer.text, re.S)
    assert alert is not None and sentence in alert[1]
    marked = re.findall(r'<[^>]*aria-invalid="true"[^>]*name="(\w+)"[^>]*>', answer.text)
    assert marked == [name]
    shown = fields(answer.text)
    for key in entered.keys() - {"fiscal_year_start_month"}:
        assert shown[key] == entered[key], key
    assert re.search(r'name="nonprofit" value="1" checked', answer.text)
    if name != "fiscal_year_start_month":
        assert '<option value="9" selected>' in answer.text
    # Closed once there are ledger accounts, so the browser never sends it
    assert shown["account_number_length"] == "5"
    row = settings_of(books.db, books.group.account_id)
    books.db.refresh(row)
    assert row.tax_office == ""


@pytest.mark.parametrize("slip", ["zehn", "100.000.000,00", "-100.000.000,00"])
def test_refused_opening_balances_keep_everything_that_was_entered(
    client: TestClient, books: Books, slip: str
) -> None:
    """A slip in one amount does not cost the others and is marked, also one that is too large."""
    page = f"{BASE}/fiscal-years/{books.year.id}"
    accounts = re.findall(r'name="money_account_id" value="([^"]+)"', client.get(page).text)
    assert len(accounts) > 1
    amounts = [f"{index},50" for index in range(len(accounts))]
    amounts[1] = slip
    answer = client.post(
        f"{page}/opening-balances", data={"money_account_id": accounts, "amount": amounts}
    )

    assert answer.status_code == 422
    assert re.findall(r'name="amount"[^>]* value="([^"]*)"', answer.text) == amounts
    marked = re.findall(r'<input[^>]* aria-invalid="true"[^>]* id="balance-([^"]+)"', answer.text)
    assert marked == [accounts[1]]
    assert books.db.scalars(select(AccountingOpeningBalance)).all() == []


def test_ledger_account_from_creation_to_deletion(client: TestClient, books: Books) -> None:
    """Add, change, archive and delete over the page; one with entries stays."""
    path = f"{BASE}/ledger-accounts"
    client.post(path, data={"number": "68999", "name": "Kuchen", "kind": "expense"})
    row = books.ledger("68999")
    client.post(
        f"{path}/{row.id}",
        data={
            "number": "68998",
            "name": "Kuchenbuffet",
            "kind": "expense",
            "sphere": "commercial",
            "default_tax_key": "input_reduced",
            "archived": "1",
        },
    )
    books.db.refresh(row)
    assert (row.number, row.name, row.sphere.value, row.archived) == (
        "68998",
        "Kuchenbuffet",
        "commercial",
        True,
    )
    client.post(f"{path}/{row.id}/delete")
    books.db.expire_all()
    assert books.db.get(AccountingLedgerAccount, row.id) is None

    books.booked("25.00")
    used = books.ledger("68200")
    assert "danger" in client.post(f"{path}/{used.id}/delete").text
    assert books.ledger("68200") is not None


def test_proposal_accounts_are_chosen(client: TestClient, books: Books) -> None:
    """The form sets one account and empties the others."""
    ledger = books.ledger("68200")
    client.post(f"{BASE}/proposal-accounts", data={"score_purchase": str(ledger.id)})

    rows = books.db.execute(
        select(AccountingProposalAccount.topic, AccountingProposalAccount.ledger_account_id)
    ).all()
    assert [tuple(row) for row in rows] == [(ProposalTopic.SCORE_PURCHASE, ledger.id)]


def test_the_iban_is_never_on_the_page(client: TestClient, books: Books) -> None:
    """It goes in, only a hint comes out; an empty field keeps it, the box removes it."""
    data = {
        "name": "Vereinskonto",
        "kind": "bank",
        "ledger_account_id": str(books.bank.ledger_account_id),
    }
    path = f"{BASE}/money-accounts/{books.bank.id}"
    page = client.post(path, data={**data, "iban": IBAN}).text
    assert "DE•• •••• 3000" in page
    # Eight digits, four of them also turn up in an id
    assert "05320130" not in page.replace(" ", "")
    client.post(path, data=data)
    books.db.refresh(books.bank)
    assert books.bank.iban_hint == "DE•• •••• 3000"
    client.post(path, data={**data, "clear_iban": "1"})
    books.db.refresh(books.bank)
    assert (books.bank.iban_hint, books.bank.iban_token) == ("", "")


def test_vat_status_can_be_set_and_taken_back(client: TestClient, books: Books) -> None:
    """A second status starts on its day; deleting it brings the first one back."""
    account_id = books.group.account_id
    day = date(2026, 7, 1)
    client.post(f"{BASE}/vat-periods", data={"status": "standard", "valid_from": day.isoformat()})
    assert vat_status_on(books.db, account_id, day) == VatStatus.STANDARD

    page = client.get(BASE).text
    period = re.findall(rf"{BASE}/vat-periods/([0-9a-f-]+)/delete", page)[0]
    client.post(f"{BASE}/vat-periods/{period}/delete")
    books.db.expire_all()
    assert vat_status_on(books.db, account_id, day) == VatStatus.SMALL_BUSINESS


def test_a_page_of_the_setup_needs_the_leading_group(
    client: TestClient, db_session: Session, settings: Settings
) -> None:
    """Another group of the club answers 404, although the books are those of the club."""
    books = make_books(db_session, settings)
    other = make_group(db_session, "jugend", "Jugendkapelle Beispielstadt")
    treasurer(client, db_session, settings, other)

    assert client.get("/g/jugend/accounting/setup").status_code == 404
    centers = db_session.scalars(
        select(AccountingCostCenter.name).where(
            AccountingCostCenter.account_id == books.group.account_id
        )
    ).all()
    assert "Jugendkapelle Beispielstadt" in centers


def test_forms_refuse_ids_of_another_club(client: TestClient, books: Books) -> None:
    """An id of another club in the path or in a field changes neither club."""
    owner = make_user(books.db, "Fremd")
    foreign = make_books(
        books.db, books.settings, "fremd", create_account(books.db, "Fremdverein", [owner])
    )
    ledger = str(foreign.ledger("68200").id)
    cash = str(foreign.ledger("16100").id)
    for path, form in (
        (f"/ledger-accounts/{ledger}", {"number": "68999", "name": "Neu", "kind": "expense"}),
        (
            f"/money-accounts/{foreign.bank.id}",
            {"name": "Neu", "kind": "cash", "ledger_account_id": cash},
        ),
        (f"/cost-centers/{foreign.band.id}", {"name": "Neu", "code": "NEU"}),
    ):
        assert client.post(f"{BASE}{path}", data=form).status_code == 404
        assert client.post(f"{BASE}{path}/delete").status_code == 404

    def count(model: type) -> int:
        """Counts the rows of a table in both clubs."""
        return books.db.scalar(select(func.count()).select_from(model))

    before = count(AccountingMoneyAccount), count(AccountingOpeningBalance)
    client.post(f"{BASE}/proposal-accounts", data={"repair": ledger})
    form = {"name": "Fremde Kasse", "kind": "cash", "ledger_account_id": cash}
    client.post(f"{BASE}/money-accounts", data=form)
    client.post(
        f"{BASE}/fiscal-years/{books.year.id}/opening-balances",
        data={"money_account_id": str(foreign.bank.id), "amount": "1,00"},
    )
    books.db.expire_all()
    assert (count(AccountingMoneyAccount), count(AccountingOpeningBalance)) == before
    own = books.db.scalars(
        select(AccountingProposalAccount.ledger_account_id).where(
            AccountingProposalAccount.account_id == books.group.account_id
        )
    )
    assert ledger not in {str(row) for row in own}


@pytest.mark.parametrize(
    ("typed", "amount"),
    [
        ("1.000", "1000"),
        ("-12.500", "-12500"),
        ("1.234.567", "1234567"),
        ("1.234,56 €", "1234.56"),
        ("1234.5", "1234.5"),
        ("12.50", "12.50"),
    ],
)
def test_amounts_are_read_as_people_type_them(typed: str, amount: str) -> None:
    """A dot before three digits separates thousands, else it starts the cents."""
    assert read_amount(typed, "amount") == Decimal(amount)
