# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the JSON routes of the setup of the books (#693).

Every object once through its life, the statuses 404, 409 and 422, who may read and who may write,
and that nothing of another club can be reached. Names and numbers are invented.
"""

import uuid
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy.orm import Session

from tests.accounting_helpers import YEAR, Books, make_books
from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import make_user
from tutti import data_crypto
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.models import EntryDirection, FiscalYearStatus, Role

BASE = "/api/v1/g/beispiel/accounting/setup"
IBAN = "DE89 3704 0044 0532 0130 00"


class Api:
    """The test client with the token of one member.

    :param client: Test client.
    :param headers: Header with the token.
    """

    def __init__(self, client: TestClient, headers: dict[str, str]) -> None:
        self.client, self.headers = client, headers

    def __call__(self, method: str, path: str, body: Any = None, status: int = 200) -> Any:
        """Sends a request and checks its status.

        :param method: HTTP method.
        :param path: Path below the setup.
        :param body: JSON body.
        :param status: Expected status.
        :return: The JSON of the answer, ``None`` without one.
        """
        answer = self.client.request(method, BASE + path, json=body, headers=self.headers)
        assert answer.status_code == status, answer.text
        return answer.json() if answer.content else None


@pytest.fixture
def books(db_session: Session, settings: Settings) -> Books:
    """Creates books, with a key for the IBAN.

    :param db_session: Database session.
    :param settings: Settings of the app.
    :return: The books.
    """
    settings.data_encryption_key = SecretStr(data_crypto.new_key())
    return make_books(db_session, settings)


@pytest.fixture
def api(app: FastAPI, client: TestClient, settings: Settings, books: Books) -> Api:
    """Gives a client with the token of the treasurer.

    :param app: The app.
    :param client: Test client.
    :param settings: Settings of the app.
    :param books: The books.
    :return: The client.
    """
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    api_member(books.db, books.group, Role.MEMBER, extra_roles=("kassier",))
    return Api(client, bearer(idp.token()))


def test_settings_and_checklist(api: Api) -> None:
    """A PATCH changes what it names; the length of the numbers is fixed with a chart."""
    before = api("GET", "/settings")
    after = api("PATCH", "/settings", {"tax_office": "Beispielstadt", "nonprofit": False})

    assert after == {**before, "tax_office": "Beispielstadt", "nonprofit": False}
    assert (before["chart"], before["vat_status"]) == ("skr42", "small_business")
    api("PATCH", "/settings", {"account_number_length": 4}, 409)
    api("PATCH", "/settings", {"fiscal_year_start_month": 0}, 422)
    # The books of the tests stop at a fixed year, the checklist asks for the one of today
    for year in range(YEAR + 1, today().year + 1):
        api("POST", "/fiscal-years", {"year": year}, 201)
    steps = api("GET", "/checklist")
    assert steps["chart"] and steps["money_accounts"] and steps["fiscal_year"]
    assert not steps["opening_balances"] and not steps["vat_status"] and not steps["complete"]


def test_vat_status_and_tax_keys(api: Api, books: Books) -> None:
    """The tax keys follow the status of the day; entries that do not fit any more are counted."""
    # Takings of a festival, taxable once the club leaves the small business
    books.booked("107.00", books.line("42010", "107.00"), direction=EntryDirection.IN)
    books.db.commit()
    keys = {key["key"]: key for key in api("GET", "/tax-keys?day=2026-05-04")["keys"]}
    assert not keys["output_standard"]["available"]

    answer = api("POST", "/vat-periods", {"status": "standard", "valid_from": "2026-01-01"}, 201)
    keys = {key["key"]: key for key in api("GET", "/tax-keys?day=2026-05-04")["keys"]}
    assert keys["output_standard"]["available"]
    assert not keys["small_business"]["available"]
    assert answer["entries_against_status"] == 1
    period = answer["periods"][0]["id"]
    assert api("DELETE", f"/vat-periods/{period}")["periods"] == []
    api("DELETE", f"/vat-periods/{period}", status=404)


def test_ledger_accounts(api: Api, books: Books) -> None:
    """``null`` empties sphere and tax key; one with entries keeps its number and stays."""
    new = {"number": "68999", "name": "Kuchen", "kind": "expense", "sphere": "commercial"}
    row = api("POST", "/ledger-accounts", new, 201)
    path = f"/ledger-accounts/{row['id']}"
    assert (row["in_use"], row["entries"], row["from_chart"]) == (False, 0, False)
    api("POST", "/ledger-accounts", new, 409)
    api("POST", "/ledger-accounts", {**new, "number": "68A99"}, 422)
    assert api("PATCH", path, {"sphere": None})["sphere"] is None
    api("PATCH", path, {"name": None}, 422)
    api("DELETE", path, status=204)
    api("DELETE", path, status=404)

    books.booked("25.00")
    books.db.commit()
    used = f"/ledger-accounts/{books.ledger('68200').id}"
    api("PATCH", used, {"number": "68201"}, 409)
    api("DELETE", used, status=409)
    assert api("PATCH", used, {"archived": True})["archived"]
    assert api("POST", "/ledger-accounts/load-chart", {}) == {
        "added": 0,
        "ledger_accounts": [],
    }


def test_proposal_accounts(api: Api, books: Books) -> None:
    """Only the topics sent change; an account for money is refused."""
    before = {row["topic"]: row["ledger_account_id"] for row in api("GET", "/proposal-accounts")}
    assert before["score_purchase"] == str(books.ledger("68200").id)

    after = {
        row["topic"]: row["ledger_account_id"]
        for row in api("PATCH", "/proposal-accounts", {"accounts": {"repair": None}})
    }
    assert after == {**before, "repair": None}
    bank = str(books.bank.ledger_account_id)
    api("PATCH", "/proposal-accounts", {"accounts": {"repair": bank}}, 422)


def test_money_accounts(api: Api, books: Books) -> None:
    """The IBAN goes in and only a hint comes out; one with entries can only be archived."""
    new = {
        "name": "Tagesgeld",
        "kind": "bank",
        "ledger_account_id": str(books.ledger("18100").id),
        "iban": IBAN,
    }
    row = api("POST", "/money-accounts", new, 201)
    path = f"/money-accounts/{row['id']}"
    assert row["iban_hint"] == "DE•• •••• 3000"
    # Eight digits, four of them also turn up in an id
    assert "37040044" not in str(api("GET", "/money-accounts")).replace(" ", "")
    api("POST", "/money-accounts", new, 409)
    api("PATCH", path, {"iban": "DE00 1234"}, 422)
    assert api("PATCH", path, {"iban": None})["iban_hint"] is None
    # A person may change the kind of one with an IBAN and delete it; an assistant not (#1124)
    api("PATCH", path, {"iban": IBAN})
    assert api("PATCH", path, {"kind": "other"})["iban_hint"] is None
    api("PATCH", path, {"kind": "bank", "iban": IBAN})
    api("DELETE", path, status=204)

    books.booked("25.00")
    books.db.commit()
    api("DELETE", f"/money-accounts/{books.bank.id}", status=409)


def test_without_the_key_an_iban_is_refused(api: Api, books: Books) -> None:
    """409 instead of an IBAN in clear text."""
    books.settings.data_encryption_key = SecretStr("")

    answer = api("PATCH", f"/money-accounts/{books.bank.id}", {"iban": IBAN}, 409)

    assert "DATA_ENCRYPTION_KEY" in answer["detail"]["message"]


def test_cost_centers(api: Api, books: Books) -> None:
    """A custom one can go, the one of a group only be archived."""
    row = api("POST", "/cost-centers", {"name": "Jugend", "code": "JUGEND"}, 201)
    path = f"/cost-centers/{row['id']}"
    assert (row["kind"], row["deletable"]) == ("custom", True)
    api("POST", "/cost-centers", {"name": "Zwei", "code": "JUGEND"}, 409)
    api("POST", "/cost-centers", {"name": "Zwei", "code": "jugend"}, 409)
    path = f"/cost-centers/{row['id']}"
    assert api("PATCH", path, {"code": "Jugend"})["code"] == "Jugend"
    api("PATCH", path, {"code": "JUGEND"})
    assert api("PATCH", path, {"code": "JU"})["code"] == "JU"
    api("DELETE", path, status=204)
    band = f"/cost-centers/{books.band.id}"
    api("DELETE", band, status=409)
    assert api("PATCH", band, {"archived": True})["archived"]


def test_fiscal_years_and_opening_balances(api: Api, books: Books) -> None:
    """The next year is suggested, its balances start with the end of the one before."""
    first = f"/fiscal-years/{books.year.id}/opening-balances"
    bank = str(books.bank.id)
    api("PUT", first, {"balances": [{"money_account_id": bank, "amount": "100.00"}]})
    books.booked("25.00")
    books.db.commit()
    year = api("POST", "/fiscal-years", {}, 201)
    assert (year["name"], year["last_number"]) == ("2027", 0)
    second = f"/fiscal-years/{year['id']}"
    rows = {row["money_account_id"]: row for row in api("GET", f"{second}/opening-balances")}
    assert (rows[bank]["amount"], rows[bank]["suggestion"]) == (None, "75.00")
    api("POST", "/fiscal-years", {"year": 2030}, 409)
    stranger = {"balances": [{"money_account_id": str(uuid.uuid4()), "amount": "1.00"}]}
    api("PUT", f"{second}/opening-balances", stranger, 422)
    api("DELETE", second, status=204)
    api("DELETE", f"/fiscal-years/{books.year.id}", status=409)


def test_auditor_reads_and_member_does_not(
    app: FastAPI, client: TestClient, settings: Settings, books: Books
) -> None:
    """Reading needs ``buchhaltung.lesen``, writing ``buchhaltung.einrichten``."""
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    api_member(books.db, books.group, Role.MEMBER, extra_roles=("kassenpruefer",))
    auditor = Api(client, bearer(idp.token()))

    assert auditor("GET", "/settings")["chart"] == "skr42"
    auditor("PATCH", "/settings", {"nonprofit": False}, 403)
    auditor("POST", "/cost-centers", {"name": "X", "code": "X"}, 403)
    auditor("POST", "/ledger-accounts/load-chart", {}, 403)


def test_objects_of_another_club_are_unknown(api: Api, books: Books) -> None:
    """Every id of another club answers 404, whatever is done with it."""
    owner = make_user(books.db, "Fremd")
    foreign = make_books(
        books.db, books.settings, "fremd", create_account(books.db, "Fremdverein", [owner])
    )
    for path, body in (
        (f"/ledger-accounts/{foreign.ledger('68200').id}", {"name": "Neu"}),
        (f"/money-accounts/{foreign.bank.id}", {"name": "Neu"}),
        (f"/cost-centers/{foreign.band.id}", {"name": "Neu"}),
    ):
        api("PATCH", path, body, 404)
        api("DELETE", path, status=404)
    api("DELETE", f"/fiscal-years/{foreign.year.id}", status=404)
    api("GET", f"/fiscal-years/{foreign.year.id}/opening-balances", status=404)
    body = {"balances": [{"money_account_id": str(foreign.bank.id), "amount": "1.00"}]}
    api("PUT", f"/fiscal-years/{books.year.id}/opening-balances", body, 422)
    api(
        "POST",
        "/money-accounts",
        {"name": "X", "kind": "cash", "ledger_account_id": str(foreign.ledger("16100").id)},
        422,
    )
    accounts = {"accounts": {"repair": str(foreign.ledger("68200").id)}}
    api("PATCH", "/proposal-accounts", accounts, 422)


def test_a_number_with_blanks_is_the_same_number(api: Api, books: Books) -> None:
    """Blanks around the number are dropped, also on an account with entries."""
    books.booked("25.00", books.line("68200", "25.00"))
    path = f"/ledger-accounts/{books.ledger('68200').id}"
    assert api("PATCH", path, {"number": "68200 "})["number"] == "68200"


def test_the_chart_sets_the_proposals_only_once(api: Api, books: Books) -> None:
    """Who wants no account for a topic keeps that when the chart is completed later."""
    api("PATCH", "/proposal-accounts", {"accounts": {"repair": None}})
    api("POST", "/ledger-accounts/load-chart", {})
    rows = {row["topic"]: row["ledger_account_id"] for row in api("GET", "/proposal-accounts")}
    assert rows["repair"] is None and rows["score_purchase"] is not None


def test_a_closed_year_keeps_its_opening_balances(api: Api, books: Books) -> None:
    """Neither a new amount nor deleting the year or the money account changes it."""
    ledger = api(
        "POST", "/ledger-accounts", {"number": "18500", "name": "Sparbuch", "kind": "money"}, 201
    )
    body = {"name": "Sparbuch", "kind": "bank", "ledger_account_id": ledger["id"]}
    savings = api("POST", "/money-accounts", body, 201)["id"]
    path = f"/fiscal-years/{books.year.id}/opening-balances"
    balances = {"balances": [{"money_account_id": savings, "amount": "5000.00"}]}
    api("PUT", path, balances)
    books.db.refresh(books.year)
    books.year.status = FiscalYearStatus.CLOSED
    books.db.commit()

    api("PUT", path, balances, 409)
    api("DELETE", f"/money-accounts/{savings}", status=409)
    api("DELETE", f"/fiscal-years/{books.year.id}", status=409)
