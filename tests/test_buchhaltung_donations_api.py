# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the JSON routes and MCP tools of donors, donations and donation receipts (#700).

The rules are tested on the services (``test_buchhaltung_donations.py`` and
``…_donation_receipts.py``); here it is about statuses, rights, other clubs and what an assistant
can and cannot do. Names, addresses and amounts are invented.
"""

import uuid
from datetime import date
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.accounting_helpers import YEAR, Books
from tests.api_helpers import FakeIdp
from tests.bank_helpers import Move
from tests.donation_helpers import (
    ADDRESS,
    GIVEN,
    HORN,
    confirm,
    give,
    income,
    machine_made,
    make_donation_books,
    make_donor,
    make_other_books,
    signature,
    text_of,
)
from tests.expense_helpers import join
from tests.test_buchhaltung_bank import only
from tests.test_buchhaltung_entries_api import BASE, Api
from tests.test_buchhaltung_expenses_api import api_as, refused
from tests.test_mcp_committee_tools import run
from tests.test_mcp_server import idp, mcp_client, member  # noqa: F401
from tutti.config import Settings
from tutti.models import (
    AccountingDonation,
    AccountingDonationReceipt,
    AccountingDonor,
    DonationKind,
    QuotaProfile,
    Role,
    User,
)

DONORS = "/donors"
GIFTS = "/donations"
RECEIPTS = "/donation-receipts"
SETUP = "/setup/donations"
WRITE = {"dry_run": False}
MAIL = "tutti.modules.buchhaltung.donation_receipts.mail_enabled"


@pytest.fixture
def books(db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Books:
    """Creates books of a club that may confirm donations, on 20 May.

    :param db_session: Database session.
    :param settings: Settings of the app.
    :param monkeypatch: Moves the clock.
    :return: The books.
    """
    return make_donation_books(db_session, settings, monkeypatch)


@pytest.fixture
def kim(books: Books) -> User:
    """Creates the treasurer.

    :param books: The books.
    :return: The treasurer.
    """
    return join(books, "Kim Kasse", "kassier")


@pytest.fixture
def api(app: FastAPI, client: TestClient, books: Books) -> Api:
    """Gives a client with the token of a treasurer.

    :param app: The app.
    :param client: Test client.
    :param books: The books.
    :return: The client.
    """
    return api_as(app, client, books, "kassier")


def download(api: Api, path: str, status: int = 200) -> bytes:
    """Loads a file.

    :param api: The client.
    :param path: Path below the books.
    :param status: Expected status.
    :return: The file.
    """
    answer = api.client.get(BASE + path, headers=api.headers)
    assert answer.status_code == status, answer.text
    return answer.content


def test_from_the_donor_to_the_receipt(api: Api, books: Books) -> None:
    """Donor, gift, entry, receipt, download, cancelling and deleting."""
    donor = api("POST", DONORS, {"name": "Erika Beispiel"}, status=201)
    assert donor["address_complete"] is False and donor["donations"] == 0
    body = {"donor_id": donor["id"], "kind": "money", "amount": "50.00"}
    gift = api("POST", GIFTS, body | {"donated_on": GIVEN.isoformat()}, status=201)
    assert (gift["state"], gift["donor_name"]) == ("unbooked", "Erika Beispiel")
    assert gift["blocked"] and gift["simplified"]
    path = f"{GIFTS}/{gift['id']}"
    api("POST", f"{path}/receipt", status=409)
    entry = income(books, "50.00")
    (offered,) = api("GET", f"{GIFTS}/entries?donation_id={gift['id']}")["entries"]
    assert (offered["id"], offered["amount"]) == (str(entry.id), "50.00")
    linked = api("PUT", f"{path}/entry", {"entry_id": offered["id"], "version": gift["version"]})
    assert (linked["state"], linked["entry_id"]) == ("open", offered["id"])
    changed = api("PATCH", f"{DONORS}/{donor['id']}", {**ADDRESS, "version": donor["version"]})
    assert changed["address_complete"] and changed["total"] == "50.00"
    receipt = api("POST", f"{path}/receipt", status=201)
    assert receipt["number"] == f"ZB-{YEAR}-0001" and receipt["donation_ids"] == [gift["id"]]
    assert api("GET", f"{RECEIPTS}/{receipt['id']}") == receipt
    assert receipt["number"] in text_of(download(api, f"{RECEIPTS}/{receipt['id']}/file"))
    assert receipt["number"] in text_of(download(api, f"{RECEIPTS}/file?year={YEAR}"))
    # A confirmed gift neither changes nor goes away
    assert api("GET", path)["receipt_number"] == receipt["number"]
    api("PATCH", path, {"amount": "60.00"}, status=409)
    api("DELETE", path, status=409)
    api("DELETE", f"{DONORS}/{donor['id']}", status=409)
    cancelled = api("POST", f"{RECEIPTS}/{receipt['id']}/cancel", {"reason": "Falscher Name"})
    assert cancelled["cancelled_at"] and cancelled["cancel_reason"] == "Falscher Name"
    api("POST", f"{RECEIPTS}/{receipt['id']}/cancel", {"reason": "Noch mal"}, status=409)
    download(api, f"{RECEIPTS}/file?year={YEAR}", status=404)
    assert api("PATCH", path, {"purpose": "Jugend"})["purpose"] == "Jugend"
    assert len(api("GET", f"{path}/events")["items"]) >= 3


def test_gifts_and_donors_without_a_receipt_are_deleted(api: Api, books: Books, kim: User) -> None:
    """The entry stays; an outdated version is refused."""
    donor = make_donor(books, kim)
    gift = give(books, donor)
    entry = gift.entry_id
    path = f"{GIFTS}/{gift.id}"
    before = api("GET", path)["version"]
    cleared = api("PATCH", path, {"entry_id": None, "version": before})
    assert cleared["entry_id"] is None and cleared["state"] == "unbooked"
    api("PATCH", path, {"amount": "1.00", "version": before}, status=409)
    api("DELETE", path, status=204)
    api("GET", path, status=404)
    api("GET", f"/entries/{entry}")
    api("DELETE", f"{DONORS}/{donor.id}", status=204)
    assert api("GET", DONORS)["total"] == 0


def test_a_thing_needs_its_description(api: Api, books: Books, kim: User) -> None:
    """A missing answer is a 422, a complete one gets the template for things."""
    donor = make_donor(books, kim)
    body = {
        "donor_id": str(donor.id),
        "kind": "in_kind",
        "amount": "1200.00",
        "donated_on": GIVEN.isoformat(),
    }
    api("POST", GIFTS, body, status=422)
    gift = api("POST", GIFTS, body | HORN, status=201)
    assert (gift["state"], gift["origin"]) == ("open", "private")
    assert api("POST", f"{GIFTS}/{gift['id']}/receipt", status=201)["kind"] == "in_kind"


def test_a_year_is_issued_and_mailed(
    api: Api, books: Books, kim: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Three gifts make one collective receipt, what misses something is named."""
    machine_made(books)
    erika = make_donor(books, kim)
    for amount in ("100.00", "20.00"):
        give(books, erika, amount)
    give(books, erika, "30.00")
    otto = make_donor(books, kim, "Otto Muster", street="")
    gift = give(books, otto)
    issued = api("POST", RECEIPTS, {"year": YEAR}, status=201)
    (receipt,) = issued["receipts"]
    assert (receipt["kind"], receipt["amount"]) == ("collective", "150.00")
    assert len(receipt["donation_ids"]) == 3 and receipt["machine_made"]
    stored = books.db.get(AccountingDonationReceipt, uuid.UUID(receipt["id"]))
    period = (stored.period_start.isoformat(), stored.period_end.isoformat())
    assert (receipt["starts_on"], receipt["ends_on"]) == period
    (skipped,) = issued["skipped"]
    assert (skipped["donor_name"], skipped["donation_id"]) == ("Otto Muster", str(gift.id))
    assert skipped["reason"] and issued["remaining"] == 0
    listed = api("GET", f"{RECEIPTS}?year={YEAR}&donor_id={erika.id}")
    assert (listed["total"], listed["items"]) == (1, [receipt])
    path = f"{RECEIPTS}/{receipt['id']}/mail"
    api("POST", path, {}, status=409)
    monkeypatch.setattr(MAIL, lambda _: True)
    sent = api("POST", f"{RECEIPTS}/mail", {"year": YEAR})
    assert sent == {"queued": 1, "without_address": 0}
    again = api("POST", path, {"email": "neu@example.org"})
    assert (again["mail_state"], again["mail_to"]) == ("queued", "neu@example.org")


def test_a_credit_is_booked_as_a_donation(api: Api, books: Books, kim: User) -> None:
    """The usual ledger account is taken when none is named."""
    donor = make_donor(books, kim)
    credit = only(books, Move(GIVEN, "250.00", "Otto Muster", "Spende Jugend"))
    path = f"/bank-transactions/{credit.id}/donation"
    gift = api("POST", path, {"donor_id": str(donor.id), "purpose": "Jugend"}, status=201)
    assert (gift["state"], gift["amount"]) == ("open", "250.00")
    entry = api("GET", f"/entries/{gift['entry_id']}")
    assert entry["lines"][0]["ledger_account_id"] == str(books.ledger("40450").id)
    api("POST", path, {"donor_id": str(donor.id)}, status=409)


def test_lists_are_filtered(api: Api, books: Books, kim: User) -> None:
    """By year, state, kind, donor and entry."""
    erika, otto = make_donor(books, kim), make_donor(books, kim, "Otto Muster")
    first = give(books, erika, "10.00", purpose="Jugend")
    give(books, otto, "20.00", DonationKind.IN_KIND)
    give(books, otto, "40.00", entry_id=None)
    for query, amount in (
        ("", "70.00"),
        (f"?year={YEAR}", "70.00"),
        (f"?year={YEAR - 1}", "0.00"),
        ("?state=open", "30.00"),
        ("?kind=in_kind", "20.00"),
        (f"?donor_id={otto.id}", "60.00"),
        (f"?entry_id={first.entry_id}", "10.00"),
        ("?q=jugend", "10.00"),
    ):
        assert api("GET", GIFTS + query)["amount"] == amount, query
    assert [row["name"] for row in api("GET", f"{DONORS}?q=otto")["items"]] == ["Otto Muster"]


def test_the_setup_is_read_and_changed(api: Api, books: Books) -> None:
    """The settings, the signature and a specimen."""
    now = api("GET", SETUP)
    assert now["notice_valid_until"] == f"{YEAR + 3}-05-03" and now["problems"] == []
    path = f"{SETUP}/signature"
    download(api, path, status=404)
    files = {"file": ("name.png", signature(), "image/png")}
    assert api("PUT", path, files=files)["has_signature"]
    assert download(api, path).startswith(b"\x89PNG")
    broken = {"file": ("name.png", b"kein Bild", "image/png")}
    api("PUT", path, files=broken, status=422)
    changes = {"signer": "Kim Kasse", "machine_reported_on": f"{YEAR - 1}-01-07"}
    assert api("PATCH", SETUP, changes)["machine_ready"]
    assert "MUSTER" in text_of(download(api, f"{SETUP}/sample?kind=in_kind"))
    api("DELETE", path, status=204)
    cleared = api("PATCH", SETUP, {"notice_kind": None})
    assert not cleared["machine_ready"] and cleared["problems"]
    download(api, f"{SETUP}/sample", status=409)


def test_a_full_storage_refuses_the_receipt(api: Api, books: Books, kim: User) -> None:
    """No receipt and no number without room for its PDF."""
    gift = give(books, make_donor(books, kim))
    books.settings.quotas_enabled = True
    profile = QuotaProfile(name="Voll", max_storage_bytes=0)
    books.db.add(profile)
    books.db.flush()
    books.group.account.quota_profile_id = profile.id
    books.db.commit()
    api("POST", f"{GIFTS}/{gift.id}/receipt", status=409)
    assert books.db.scalars(select(AccountingDonationReceipt)).all() == []


def test_rights_and_other_clubs(
    app: FastAPI,
    client: TestClient,
    books: Books,
    kim: User,
) -> None:
    """An auditor reads, a member nothing, and nobody anything of another club."""
    gift = give(books, make_donor(books, kim))
    receipt = confirm(books, gift, kim)
    other = make_other_books(books)
    alien = join(other, "Fremde Kasse", "kassier")
    foreign = give(other, make_donor(other, alien))
    foreign_receipt = confirm(other, foreign, alien)
    auditor = api_as(app, client, books, "kassenpruefer", subject="auditor")
    treasurer = api_as(app, client, books, "kassier", subject="treasurer")
    paths = (DONORS, GIFTS, RECEIPTS, SETUP, f"{GIFTS}/{gift.id}", f"{RECEIPTS}/{receipt.id}/file")
    for path in paths:
        download(auditor, path)
    auditor("PATCH", f"{DONORS}/{gift.donor_id}", {"city": "Musterhausen"}, status=403)
    auditor("DELETE", f"{GIFTS}/{gift.id}", status=403)
    auditor("POST", RECEIPTS, {"year": YEAR}, status=403)
    auditor("POST", f"{RECEIPTS}/{receipt.id}/cancel", {"reason": "Nein"}, status=403)
    download(auditor, f"{SETUP}/signature", status=403)
    auditor("PATCH", SETUP, {"city": "Musterhausen"}, status=403)
    for path in (
        f"{DONORS}/{foreign.donor_id}",
        f"{GIFTS}/{foreign.id}",
        f"{GIFTS}/entries?donation_id={foreign.id}",
        f"{RECEIPTS}/{foreign_receipt.id}",
        f"{RECEIPTS}/{foreign_receipt.id}/file",
    ):
        download(treasurer, path, status=404)
    body = {"kind": "money", "amount": "5.00", "donated_on": GIVEN.isoformat()}
    treasurer("POST", GIFTS, body | {"donor_id": str(foreign.donor_id)}, status=422)
    own = {"donor_id": str(gift.donor_id), "entry_id": str(foreign.entry_id)}
    treasurer("POST", GIFTS, body | own, status=422)
    member_only = api_as(app, client, books, subject="member")
    for path in paths:
        download(member_only, path, status=403)


# ---- assistants ----------------------------------------------------------------------------


@pytest.fixture
def assistant(app: FastAPI, settings: Settings, books: Books, idp: FakeIdp) -> Any:  # noqa: F811
    """Starts the MCP server for a member who keeps and sets up the books.

    :param app: The app.
    :param settings: Settings of the app.
    :param books: The books.
    :param idp: The fake IdP.
    :return: The client.
    """
    member(books.db, books.group, Role.MEMBER, extra_roles=("kassier",))
    with mcp_client(app, settings, books.db, idp) as client:
        yield client


def test_an_assistant_enters_donors_and_gifts(
    assistant: TestClient,
    idp: FakeIdp,  # noqa: F811
    books: Books,
) -> None:
    """Donors by name, entries by number, everything first as a plan."""
    donor = {"name": "Erika Beispiel", **ADDRESS}
    assert run(assistant, idp, "create_accounting_donor", donor)["written"] is False
    assert books.db.scalars(select(AccountingDonor)).all() == []
    run(assistant, idp, "create_accounting_donor", donor | WRITE)
    named = {"donor": "erika beispiel"}
    moved = run(assistant, idp, "update_accounting_donor", named | {"city": "Musterhausen"} | WRITE)
    assert moved["donor"]["city"] == "Musterhausen"
    assert run(assistant, idp, "list_accounting_donor_people", {}) == {"people": []}
    entry = income(books, "50.00")
    gift = named | {"kind": "money", "amount": "50.00", "donated_on": GIVEN.isoformat()}
    assert run(assistant, idp, "create_accounting_donation", gift)["written"] is False
    stored = run(assistant, idp, "create_accounting_donation", gift | WRITE)["donation"]
    chosen = {"donation": stored["id"]}
    (offered,) = run(assistant, idp, "list_accounting_donation_entries", chosen)["entries"]
    link = chosen | {"entry": offered["number"]}
    assert run(assistant, idp, "link_accounting_donation", link)["would_link"] == str(entry.id)
    linked = run(assistant, idp, "link_accounting_donation", link | WRITE)["donation"]
    assert linked["state"] == "open"
    changed = run(
        assistant, idp, "update_accounting_donation", chosen | {"purpose": "Jugend"} | WRITE
    )
    assert changed["donation"]["purpose"] == "Jugend"
    listed = run(assistant, idp, "list_accounting_donations", named | {"state": "open"})
    assert (listed["total"], listed["amount"]) == (1, "50.00")
    told = run(assistant, idp, "get_accounting_donation", chosen | {"with_history": True})
    assert told["events"]
    assert run(assistant, idp, "delete_accounting_donation", chosen)["written"] is False
    run(assistant, idp, "delete_accounting_donation", chosen | WRITE)
    run(assistant, idp, "delete_accounting_donor", named | WRITE)
    assert run(assistant, idp, "list_accounting_donors", {})["total"] == 0
    assert "404" in refused(assistant, idp, "delete_accounting_donor", donor="Otto Muster")


def test_an_assistant_books_a_credit_and_sets_up(
    assistant: TestClient,
    idp: FakeIdp,  # noqa: F811
    books: Books,
    kim: User,
) -> None:
    """The credit becomes a gift with a draft that is booked in a second step, settings change."""
    make_donor(books, kim)
    credit = only(books, Move(GIVEN, "250.00", "Otto Muster", "Spende Jugend"))
    body = {
        "bank_transaction": str(credit.id),
        "donor": "Erika Beispiel",
        "ledger_account": "40450",
    }
    planned = run(assistant, idp, "donate_accounting_bank_transaction", body)
    assert planned["written"] is False and planned["transaction"]["amount"] == "250.00"
    stored = run(assistant, idp, "donate_accounting_bank_transaction", body | WRITE)["donation"]
    assert stored["state"] == "unbooked"
    draft = {"entry": stored["entry_id"]}
    assert run(assistant, idp, "get_accounting_entry", draft)["status"] == "draft"
    run(assistant, idp, "book_accounting_entry", draft | WRITE)
    chosen = {"donation": stored["id"]}
    assert run(assistant, idp, "get_accounting_donation", chosen)["state"] == "open"
    change = {"notice_date": date(YEAR - 1, 2, 1).isoformat()}
    assert run(assistant, idp, "update_accounting_donation_setup", change)["written"] is False
    run(assistant, idp, "update_accounting_donation_setup", change | WRITE)
    now = run(assistant, idp, "get_accounting_donation_setup", {})
    assert now["notice_date"] == change["notice_date"]


def test_receipts_are_for_a_person(
    assistant: TestClient,
    idp: FakeIdp,  # noqa: F811
    books: Books,
    kim: User,
) -> None:
    """An assistant reads them, the routes for issuing, cancelling and sending refuse it."""
    donor = make_donor(books, kim)
    receipt = confirm(books, give(books, donor), kim)
    open_gift = give(books, donor)
    listed = run(assistant, idp, "list_accounting_donation_receipts", {"year": YEAR})
    named = {"receipt": receipt.label.lower()}
    assert listed["items"] == [run(assistant, idp, "get_accounting_donation_receipt", named)]
    unknown = {"receipt": str(uuid.uuid4())}
    assert "404" in refused(assistant, idp, "get_accounting_donation_receipt", **unknown)
    for path, body in (
        (f"{GIFTS}/{open_gift.id}/receipt", None),
        (RECEIPTS, {"year": YEAR}),
        (f"{RECEIPTS}/mail", {"year": YEAR}),
        (f"{RECEIPTS}/{receipt.id}/cancel", {"reason": "Nein"}),
        (f"{RECEIPTS}/{receipt.id}/mail", {}),
    ):
        call = {"method": "POST", "path": f"/accounting{path}", "body": body, **WRITE}
        assert "403" in refused(assistant, idp, "call_api", **call), path
    books.db.expire_all()
    assert receipt.cancelled_at is None
    for method, path, body in (
        ("DELETE", f"{SETUP}/signature", None),
        ("GET", f"{SETUP}/signature", None),
        ("PATCH", SETUP, {"machine_reported_on": GIVEN.isoformat()}),
        ("PATCH", SETUP, {"signer": "Erika Beispiel"}),
    ):
        call = {"method": method, "path": f"/accounting{path}", "body": body}
        call |= {} if method == "GET" else WRITE
        assert "403" in refused(assistant, idp, "call_api", **call), (method, path)
    assert len(books.db.scalars(select(AccountingDonationReceipt)).all()) == 1
    assert len(books.db.scalars(select(AccountingDonation)).all()) == 2
