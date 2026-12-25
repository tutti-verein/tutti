# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the JSON routes of entries, receipts, ledger and overview (#694).

The life of an entry and a receipt over the API, the statuses 404, 409 and 422, who may read and who
may write, and that nothing of another club can be reached. Names and numbers are invented.
"""

import uuid
from datetime import date
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.accounting_helpers import PDF, REASON, Books, make_books
from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_user
from tutti.clock import now
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.models import Role, User
from tutti.modules.buchhaltung import journal
from tutti.modules.leading import set_leading_group

BASE = "/api/v1/g/beispiel/accounting"


class Api:
    """The test client with the token of one member.

    :param client: Test client.
    :param headers: Header with the token.
    """

    def __init__(self, client: TestClient, headers: dict[str, str]) -> None:
        self.client, self.headers = client, headers

    def __call__(
        self, method: str, path: str, body: Any = None, status: int = 200, **more: Any
    ) -> Any:
        """Sends a request and checks its status.

        :param method: HTTP method.
        :param path: Path below the books.
        :param body: JSON body.
        :param status: Expected status.
        :param more: Further arguments of the client, e.g. ``files``.
        :return: The JSON of the answer, ``None`` without one.
        """
        answer = self.client.request(method, BASE + path, json=body, headers=self.headers, **more)
        assert answer.status_code == status, answer.text
        return answer.json() if answer.content else None

    def upload(self, name: str = "rechnung.pdf", content: bytes = PDF, **data: str) -> Any:
        """Uploads a receipt.

        :param name: File name.
        :param content: The file.
        :param data: Form fields.
        :return: The new receipt.
        """
        files = {"file": (name, content, "application/pdf")}
        return self("POST", "/documents", status=201, files=files, data=data)


@pytest.fixture
def books(db_session: Session, settings: Settings) -> Books:
    """Creates books.

    :param db_session: Database session.
    :param settings: Settings of the app.
    :return: The books.
    """
    return make_books(db_session, settings)


@pytest.fixture
def role() -> str:
    """Names the role of the member; a test may override it.

    :return: Key of the role.
    """
    return "kassier"


@pytest.fixture
def api(app: FastAPI, client: TestClient, settings: Settings, books: Books, role: str) -> Api:
    """Gives a client with the token of a member.

    :param app: The app.
    :param client: Test client.
    :param settings: Settings of the app.
    :param books: The books.
    :param role: Role of the member.
    :return: The client.
    """
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    api_member(books.db, books.group, Role.MEMBER, extra_roles=(role,))
    return Api(client, bearer(idp.token()))


def expense(books: Books, amount: str = "119.00", **values: Any) -> dict[str, Any]:
    """Builds the body of an expense from the bank account.

    :param books: The books.
    :param amount: Amount.
    :param values: Further fields.
    :return: The body.
    """
    line = {"ledger_account_id": str(books.ledger("68200").id), "amount": amount}
    return {
        "booked_on": "2026-05-04",
        "direction": "out",
        "amount": amount,
        "money_account_id": str(books.bank.id),
        "lines": [line],
        **values,
    }


def test_the_life_of_an_entry(api: Api, books: Books) -> None:
    """Upload, draft, change, booking, change again; then it stays."""
    receipt = api.upload(document_date="2026-05-02", amount="119.00", issuer="Notenversand Muster")
    assert receipt["duplicate_of_id"] is None
    draft = api("POST", "/entries", expense(books, document_ids=[receipt["id"]]), 201)
    assert (draft["status"], draft["number"], draft["fiscal_year_id"]) == ("draft", None, None)
    assert draft["documents"][0]["filename"] == "rechnung.pdf"
    path = f"/entries/{draft['id']}"

    changed = api("PATCH", path, {"version": draft["version"], "text": "Noten"})
    assert (changed["text"], changed["amount"]) == ("Noten", "119.00")
    api("PATCH", path, {"version": changed["version"], "amount": None}, 422)
    api("PATCH", path, {"version": draft["version"], "text": "Zu spät"}, 409)
    api("POST", path + "/book", {"version": draft["version"]}, 409)

    booked = api("POST", path + "/book", {"version": changed["version"]})
    assert booked["number"] == "2026-0001"
    api("POST", path + "/book", {}, 409)
    api("DELETE", path, status=409)
    after = api("PATCH", path, {"version": booked["version"], "document_date": "2026-05-02"})
    assert after["document_date"] == "2026-05-02"
    after = api("PATCH", path, {"version": after["version"], "document_date": None})
    assert after["document_date"] is None
    events = [event["event"] for event in api("GET", path + "/events")["items"]]
    assert events[0] == "updated" and "booked" in events


def test_a_draft_can_be_deleted_and_its_receipt_waits_again(api: Api, books: Books) -> None:
    """Only the version the client saw is deleted; the receipt goes back to the inbox."""
    receipt = api.upload()
    draft = api("POST", "/entries", expense(books, document_ids=[receipt["id"]]), 201)
    assert api("GET", "/documents?unlinked=true")["total"] == 0

    api("DELETE", f"/entries/{draft['id']}?version={draft['version'] + 1}", status=409)
    api("DELETE", f"/entries/{draft['id']}?version={draft['version']}", status=204)
    api("GET", f"/entries/{draft['id']}", status=404)
    assert api("GET", "/documents?unlinked=true")["total"] == 1


def test_booking_at_once_saves_nothing_when_it_is_refused(api: Api, books: Books) -> None:
    """Without a receipt it takes a reason, which stays visible."""
    api("POST", "/entries", expense(books, book=True), 422)
    assert api("GET", "/entries")["total"] == 0

    entry = api("POST", "/entries", expense(books, book=True, no_document_reason=REASON), 201)
    assert (entry["number"], entry["no_document_reason"]) == ("2026-0001", REASON)
    api("POST", "/entries", expense(books, amount="-1.00"), 422)
    api("POST", "/entries", expense(books, amount="1.001"), 422)


def test_journal_ledger_and_overview(api: Api, books: Books) -> None:
    """Pages, sums and balances of what was booked; a draft counts nowhere but as a draft."""
    for _count in range(3):
        api("POST", "/entries", expense(books, "10.00", book=True, no_document_reason=REASON), 201)
    api("POST", "/entries", expense(books, "7.00"), 201)

    page = api("GET", "/entries?per_page=2&page=9")
    assert (page["total"], page["page"], page["per_page"], page["items"]) == (4, 9, 2, [])
    assert page["sums"] == {"income": "0.00", "expenses": "30.00", "difference": "-30.00"}
    assert api("GET", "/entries?status=draft")["total"] == 1
    api("GET", "/entries?sphere=unbekannt", status=422)

    ledger = api("GET", f"/money-accounts/{books.bank.id}/ledger")
    assert [row["balance"] for row in ledger["items"]] == ["-10.00", "-20.00", "-30.00"]
    assert (ledger["fiscal_year_name"], ledger["drafts"]) == ("2026", 1)
    api("GET", f"/money-accounts/{uuid.uuid4()}/ledger", status=404)
    year = f"?fiscal_year_id={uuid.uuid4()}"
    api("GET", f"/money-accounts/{books.bank.id}/ledger{year}", status=404)

    found = api("GET", "/overview")
    assert found["total_balance"] == "-30.00"
    tasks = {row["kind"]: row["count"] for row in found["tasks"]}
    assert (tasks["drafts"], tasks["entries_without_document"]) == (1, 3)


def test_the_overview_names_later_days_apart(
    api: Api, books: Books, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The balance is that of today, what is booked ahead has a field of its own."""
    monkeypatch.setattr(journal, "today", lambda: date(2026, 5, 4))
    books.booked("10.00", booked_on=date(2026, 5, 4))
    books.booked("20.00", booked_on=date(2026, 5, 5))
    books.db.commit()

    found = api("GET", "/overview")

    bank = next(row for row in found["balances"] if row["name"] == "Vereinskonto")
    assert (bank["balance"], bank["upcoming"]) == ("-10.00", "-20.00")
    assert (found["total_balance"], found["total_upcoming"]) == ("-10.00", "-20.00")
    # The sums are those of the whole year
    assert found["sums"]["expenses"] == "30.00"


def test_the_life_of_a_receipt(api: Api, books: Books) -> None:
    """The same file twice is allowed but named; a receipt of a booked entry stays."""
    first = api.upload()
    second = api.upload("nochmal.pdf")
    assert second["duplicate_of_id"] == first["id"]
    path = f"/documents/{first['id']}"
    changed = api("PATCH", path, {"amount": "12.50", "issuer": "Musikhaus Muster"})
    assert (changed["amount"], changed["kind"]) == ("12.50", "invoice")
    assert api("PATCH", path, {"amount": None})["amount"] is None
    # What cannot be empty is not cleared either
    api("PATCH", path, {"kind": None}, 422)
    assert api("GET", "/documents?q=musikhaus")["total"] == 1

    file = api.client.get(f"{BASE}{path}/file?download=true", headers=api.headers)
    assert file.content == PDF
    assert file.headers["content-disposition"].startswith("attachment")
    part = api.client.get(f"{BASE}{path}/file", headers={**api.headers, "Range": "bytes=0-3"})
    assert (part.status_code, part.content) == (206, PDF[:4])

    entry = api("POST", "/entries", expense(books, book=True, document_ids=[first["id"]]), 201)
    assert api("GET", path)["entries"][0]["number"] == entry["number"]
    api("DELETE", path, status=409)
    api("DELETE", f"/documents/{second['id']}", status=204)
    api("GET", f"/documents/{second['id']}", status=404)


def test_uploads_are_checked(api: Api) -> None:
    """Other types and empty files are refused."""
    for content in (b"", b"kein Beleg"):
        files = {"file": ("rechnung.pdf", content, "application/pdf")}
        refused = api("POST", "/documents", status=422, files=files)
        assert [error["field"] for error in refused["detail"]["errors"]] == ["file"]


def test_a_locked_entry_stays_as_it_is(api: Api, books: Books) -> None:
    """After the lock neither the entry nor its receipt can be changed."""
    receipt = books.document()
    entry = books.booked(document_ids=[receipt.id])
    entry.locked_at = now()
    books.db.commit()

    api("PATCH", f"/entries/{entry.id}", {"version": entry.version, "text": "Neu"}, 409)
    api("PATCH", f"/documents/{receipt.id}", {"issuer": "Neu"}, 409)


@pytest.mark.parametrize("role", ["kassenpruefer"])
def test_an_auditor_reads_everything_and_changes_nothing(api: Api, books: Books) -> None:
    """Every reading route answers, every write is a 403."""
    receipt = books.document()
    entry = books.draft(document_ids=[receipt.id])
    books.db.commit()
    one, paper = f"/entries/{entry.id}", f"/documents/{receipt.id}"

    for path in (one, paper):
        api("GET", path)
        assert api("GET", f"{path}/events")["items"]
    for path in ("/overview", "/entries", "/documents", f"/money-accounts/{books.bank.id}/ledger"):
        api("GET", path)
    assert api.client.get(f"{BASE}{paper}/file", headers=api.headers).status_code == 200

    api("POST", "/entries", expense(books), 403)
    api("PATCH", one, {"version": entry.version, "text": "Neu"}, 403)
    api("POST", f"{one}/book", {}, 403)
    api("DELETE", one, status=403)
    api("POST", f"{one}/events", {"note": "Falsch"}, 403)
    files = {"file": ("rechnung.pdf", PDF, "application/pdf")}
    api("POST", "/documents", status=403, files=files)
    api("PATCH", paper, {"issuer": "Neu"}, 403)
    api("DELETE", paper, status=403)
    api("POST", f"{paper}/events", {"note": "Falsch"}, 403)


def test_nothing_of_another_club_can_be_reached(api: Api, books: Books) -> None:
    """Entries, receipts and accounts of another club do not exist, neither in a path nor a body."""
    owner = make_user(books.db, "Fremd")
    other = make_books(
        books.db, books.settings, "fremd", create_account(books.db, "Fremdverein", [owner])
    )
    entry, receipt = other.booked("44.00", text="Fremd"), other.document()
    other.db.commit()

    for method, path, body in (
        ("GET", f"/entries/{entry.id}", None),
        ("PATCH", f"/entries/{entry.id}", {"version": 1}),
        ("DELETE", f"/entries/{entry.id}", None),
        ("POST", f"/entries/{entry.id}/book", {}),
        ("GET", f"/entries/{entry.id}/events", None),
        ("POST", f"/entries/{entry.id}/events", {"note": "Fremd"}),
        ("GET", f"/documents/{receipt.id}", None),
        ("PATCH", f"/documents/{receipt.id}", {}),
        ("DELETE", f"/documents/{receipt.id}", None),
        ("GET", f"/documents/{receipt.id}/file", None),
        ("GET", f"/documents/{receipt.id}/events", None),
        ("POST", f"/documents/{receipt.id}/events", {"note": "Fremd"}),
        ("GET", f"/money-accounts/{other.bank.id}/ledger", None),
        ("GET", f"/money-accounts/{books.bank.id}/ledger?fiscal_year_id={other.year.id}", None),
    ):
        api(method, path, body, 404)
    own = books.draft("119.00")
    books.db.commit()
    line = {"ledger_account_id": str(books.ledger("68200").id), "amount": "119.00"}
    for foreign in (
        {"money_account_id": str(other.bank.id)},
        {"document_ids": [str(receipt.id)]},
        {"lines": [{**line, "ledger_account_id": str(other.ledger("68200").id)}]},
        {"lines": [{**line, "cost_center_id": str(other.band.id)}]},
        {"direction": "transfer", "lines": [], "transfer_money_account_id": str(other.cash.id)},
    ):
        api("POST", "/entries", expense(books, **foreign), 422)
        api("PATCH", f"/entries/{own.id}", {"version": own.version, **foreign}, 422)
    assert api("GET", f"/entries/{own.id}")["version"] == own.version
    api("DELETE", f"/entries/{own.id}", status=204)
    assert api("GET", f"/entries?money_account_id={other.bank.id}")["total"] == 0
    assert api("GET", "/entries")["total"] == api("GET", "/documents")["total"] == 0
    assert api("GET", "/overview")["total_balance"] == "0.00"


def test_the_history_moves_along_with_the_books(api: Api, books: Books, settings: Settings) -> None:
    """Another group leads: events of the old one stay readable there, the old group answers 404."""
    entry, receipt = books.booked("25.00"), books.document()
    member = books.db.scalars(select(User)).one()
    other = make_group(books.db, "jugend", account=books.group.account)
    add_member(books.db, other, member, Role.MEMBER, extra_roles=("kassier",))
    paths = (f"/entries/{entry.id}", f"/documents/{receipt.id}")
    before = [api("GET", f"{path}/events")["total"] for path in paths]

    set_leading_group(books.db, settings, books.group.account, "buchhaltung", other)
    books.db.commit()

    for path, total in zip(paths, before, strict=True):
        api("GET", f"{path}/events", status=404)
        moved = f"/api/v1/g/jugend/accounting{path}/events"
        note = api.client.post(moved, json={"note": "Nach dem Wechsel"}, headers=api.headers)
        assert note.status_code == 201
        page = api.client.get(moved, headers=api.headers).json()
        assert total and page["total"] == total + 1
