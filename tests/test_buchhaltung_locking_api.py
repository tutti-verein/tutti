# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the JSON routes, MCP tools and pages of locking, reversal and audit log (#695).

The rules are tested on the services (``test_buchhaltung_locking.py``); here it is about statuses,
rights, other clubs and what the pages show. The clock stands in 2027. Names are invented.
"""

# ruff: noqa: F811
import re
import uuid
from datetime import date
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from tests.accounting_helpers import YEAR, Books, make_lockable_books, move_clock
from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import make_user
from tests.helpers import log_in
from tests.test_buchhaltung_entries_api import Api
from tests.test_buchhaltung_entry_pages import log_in_as
from tests.test_mcp_accounting_entries import refused
from tests.test_mcp_committee_tools import run
from tests.test_mcp_server import idp, mcp_client, member  # noqa: F401
from tutti.config import Settings
from tutti.models import AccountingAuditLog, AccountingEntry, Role

BASE = "/g/beispiel/accounting"
YEAR_END = f"{YEAR}-12-31"


@pytest.fixture
def books(db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Books:
    """Creates books with opening balances and moves the clock to February 2027.

    :param db_session: Database session.
    :param settings: Settings of the app.
    :param monkeypatch: Patches the clock.
    :return: The books.
    """
    return make_lockable_books(db_session, settings, monkeypatch)


def api_as(app: FastAPI, client: TestClient, books: Books, role: str) -> Api:
    """Gives a client with the token of a new member.

    :param app: The app.
    :param client: Test client.
    :param books: The books.
    :param role: Role of the member.
    :return: The client.
    """
    idp = FakeIdp()
    use_fake_idp(app, books.settings, idp)
    api_member(books.db, books.group, Role.MEMBER, extra_roles=(role,))
    return Api(client, bearer(idp.token()))


@pytest.fixture
def api(app: FastAPI, client: TestClient, books: Books) -> Api:
    """Gives a client with the token of the treasurer.

    :param app: The app.
    :param client: Test client.
    :param books: The books.
    :return: The client.
    """
    return api_as(app, client, books, "kassier")


def tampered(books: Books, entry: AccountingEntry) -> None:
    """Changes a locked entry past the triggers, as somebody with the database could.

    :param books: The books.
    :param entry: The entry.
    """
    books.db.commit()
    books.db.execute(text("SET LOCAL session_replication_role = replica"))
    books.db.execute(
        text("UPDATE accounting_entries SET amount = 1 WHERE id = :id"), {"id": entry.id}
    )
    books.db.execute(text("SET LOCAL session_replication_role = origin"))
    books.db.commit()


# --- API


def test_locking_and_reversing_over_the_api(api: Api, books: Books) -> None:
    """A month is locked, its entry reversed, and the log tells both."""
    entry = books.booked("25.00")
    books.db.commit()
    before = api("GET", "/locking")
    assert (before["locked_until"], before["suggested_until"]) == (None, YEAR_END)
    assert before["overdue_since"] == "2026-05-01"
    assert before["open_months"][4] == {
        "starts_on": "2026-05-01",
        "ends_on": "2026-05-31",
        "entries": 1,
        "drafts": 0,
    }
    assert api("GET", "/overview")["locking_overdue_since"] == "2026-05-01"

    after = api("POST", "/locking", {"until": "2026-05-31"})
    assert (after["locked_entries"], after["locking"]["locked_until"]) == (1, "2026-05-31")
    api("POST", "/locking", {"until": "2026-05-31"}, 409)
    api("POST", "/locking", {"until": "2027-02-01"}, 422)

    path = f"/entries/{entry.id}"
    read = api("GET", path)
    assert read["locked_at"] and read["reversed_by_id"] is None
    api("PATCH", path, {"version": read["version"], "text": "Zu spät"}, 409)
    wrong = {"booked_on": "2026-05-31", "reason": "doppelt"}
    api("POST", path + "/reverse", wrong, 409)
    api("POST", path + "/reverse", {"booked_on": "2026-06-01", "reason": ""}, 422)
    right = {"version": read["version"], "booked_on": "2026-06-01", "reason": "doppelt"}
    reversal = api("POST", path + "/reverse", right, 201)
    assert (reversal["amount"], reversal["reversal_of_number"]) == ("-25.00", read["number"])
    assert api("GET", path)["reversed_by_number"] == reversal["number"]
    api("POST", path + "/reverse", {"booked_on": "2026-06-01", "reason": "doppelt"}, 409)

    log = api("GET", "/audit-log")
    assert [row["action"] for row in log["items"]] == [
        "reversed",
        "booked",
        "period_locked",
        "locked",
        "booked",
    ]
    mine = api("GET", f"/audit-log?object_id={entry.id}")
    assert (mine["total"], mine["items"][0]["label"]) == (3, read["number"])
    beyond = api("GET", "/audit-log?page=99")
    assert (beyond["page"], beyond["items"], beyond["total"]) == (99, [], log["total"])


def test_a_year_from_closing_to_deleting(
    api: Api, books: Books, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Closed over the API, kept for ten years, then deleted with its name typed."""
    books.booked()
    books.db.commit()
    path = f"/setup/fiscal-years/{books.year.id}"
    name = {"confirm_name": str(YEAR)}
    api("POST", path + "/close", status=409)
    api("POST", "/locking", {"until": YEAR_END})
    assert api("GET", "/locking")["fiscal_years"][0]["closable"]
    years = api("POST", path + "/close")["fiscal_years"]
    assert [(row["name"], row["status"]) for row in years] == [("2027", "open"), ("2026", "closed")]
    assert (years[1]["retain_until"], years[1]["deletable"]) == ("2036-12-31", False)
    setup = api("GET", "/setup/fiscal-years")[1]
    assert setup["closed_at"] and setup["retain_until"] == "2036-12-31"
    api("POST", path + "/delete-expired", name, 409)

    move_clock(monkeypatch, date(YEAR + 11, 1, 1))
    assert api("GET", "/overview")["expired_fiscal_years"] == [str(YEAR)]
    api("POST", path + "/delete-expired", {"confirm_name": "2025"}, 422)
    api("POST", path + "/delete-expired", name, 204)
    api("POST", path + "/delete-expired", name, 404)
    assert [row["name"] for row in api("GET", "/locking")["fiscal_years"]] == ["2027"]


def test_the_check_tells_what_was_changed(api: Api, books: Books) -> None:
    """Changed entries and lost files are named; too many checks are refused."""
    document = books.document()
    entry = books.booked(document_ids=[document.id], no_document_reason="")
    books.db.commit()
    api("POST", "/locking", {"until": "2026-05-31"})
    clean = api("POST", "/integrity", {})
    assert clean["ok"] and clean["checked_at"]

    tampered(books, entry)
    (books.settings.data_dir / document.storage_key).unlink()
    found = api("POST", "/integrity", {"fiscal_year_id": str(books.year.id)})
    assert found["ok"] is False
    assert (found["changed_entries"], found["changed_entries_total"]) == (["2026-0001"], 1)
    assert (found["first_bad_log_row"], found["damaged_documents"]) == (None, 1)
    assert api("GET", "/overview")["integrity_ok"] is False
    damaged = api("GET", "/documents?damaged=true")["items"]
    assert [row["id"] for row in damaged] == [str(document.id)] and damaged[0]["file_error_at"]

    api("POST", "/integrity", {"fiscal_year_id": str(uuid.uuid4())}, 404)
    for _index in range(7):
        api("POST", "/integrity", {})
    api("POST", "/integrity", {}, 429)


def test_an_auditor_reads_but_does_not_lock(app: FastAPI, client: TestClient, books: Books) -> None:
    """State, log and check are open to them, locking, closing and reversing are not."""
    entry = books.booked()
    books.db.commit()
    api = api_as(app, client, books, "kassenpruefer")
    assert api("GET", "/locking")["open_months"]
    assert api("GET", "/audit-log")["total"] == 1
    assert api("POST", "/integrity", {})["ok"]
    api("POST", "/locking", {"until": "2026-05-31"}, 403)
    api("POST", f"/entries/{entry.id}/reverse", {"booked_on": "2026-05-04", "reason": "x"}, 403)
    year = f"/setup/fiscal-years/{books.year.id}"
    api("POST", year + "/close", status=403)
    api("POST", year + "/delete-expired", {"confirm_name": str(YEAR)}, 403)


# --- MCP


def test_the_assistant_reads_but_never_locks_or_reverses(
    app: FastAPI, settings: Settings, books: Books, idp: FakeIdp
) -> None:
    """Both are refused although the member may do them, nobody could take them back (#707)."""
    entry = books.booked("25.00")
    books.db.commit()
    member(books.db, books.group, Role.MEMBER, extra_roles=("kassier",))
    with mcp_client(app, settings, books.db, idp) as client:
        state = run(client, idp, "get_accounting_locking", {})
        assert state["overdue_since"] == "2026-05-01"
        year = {"fiscal_year_name": str(YEAR)}
        assert run(client, idp, "check_accounting_integrity", year)["ok"]
        log = run(client, idp, "list_accounting_audit_log", {"object_id": str(entry.id)})
        assert [row["action"] for row in log["items"]] == ["booked"]
        assert run(client, idp, "list_accounting_documents", {"damaged": True})["total"] == 0
        for path, body in (
            ("/accounting/locking", {"until": "2026-05-31"}),
            (f"/accounting/setup/fiscal-years/{books.year.id}/close", None),
            (
                f"/accounting/entries/{entry.id}/reverse",
                {"booked_on": "2026-05-05", "reason": "doppelt"},
            ),
        ):
            message = refused(client, idp, "call_api", method="POST", path=path, body=body)
            assert "403" in message, message


# --- pages


def follow(client: TestClient, path: str, **data: Any) -> str:
    """Sends a form and reads the page it leads to.

    :param client: Test client.
    :param path: Path below the books.
    :param data: Fields.
    :return: The HTML.
    """
    answer = client.post(BASE + path, data=data)
    assert answer.status_code == 200, answer.text
    return answer.text


def test_the_pages_from_locking_to_the_closed_year(client: TestClient, books: Books) -> None:
    """The treasurer locks, reverses and closes in the browser."""
    entry = books.booked("25.00", text="Noten")
    draft = books.draft(booked_on=date(YEAR, 6, 3))
    books.db.commit()
    log_in_as(client, books, "kassier")
    assert "/accounting/locking" in client.get(BASE).text
    page = client.get(f"{BASE}/locking").text
    assert 'value="2026-05-31"' in page and "überfällig" in page and "1 Entwurf" in page
    assert "1 Entwurf" in follow(client, "/locking", day="2026-06-30")
    assert "Festgeschrieben." in follow(client, "/locking", day="2026-05-31")

    page = client.get(f"{BASE}/entries/{entry.id}").text
    assert "Stornieren" in page and f"{BASE}/entries/{entry.id}/edit" not in page
    books.db.refresh(entry)
    form = {"version": entry.version, "booked_on": "2026-06-01", "reason": "doppelt"}
    page = follow(client, f"/entries/{entry.id}/reverse", **form)
    assert "Storniert." in page and "Storno 2026-0002" in page
    page = client.get(f"{BASE}/entries/{entry.id}").text
    assert "storniert" in page and f"correct={entry.id}" in page
    correction = client.get(f"{BASE}/entries/new?correct={entry.id}").text
    assert 'value="25,00"' in correction

    follow(client, f"/entries/{draft.id}/delete", version=draft.version)
    follow(client, "/locking", day=YEAR_END)
    page = client.get(f"{BASE}/locking").text
    assert f"year-close-{books.year.id}" in page
    page = follow(client, f"/locking/fiscal-years/{books.year.id}/close")
    assert "Geschäftsjahr abgeschlossen." in page and "Aufbewahren bis 31.12.2036" in page
    log = client.get(f"{BASE}/locking/log").text
    assert "2026-0001" in log and f"{BASE}/entries/{entry.id}" in log
    assert client.get(f"{BASE}/locking/log?page=99").status_code == 200


def test_the_pages_warn_of_changed_books(client: TestClient, books: Books) -> None:
    """Start page and locking page tell it, with the way to the damaged receipts."""
    document = books.document()
    entry = books.booked(document_ids=[document.id], no_document_reason="")
    books.db.commit()
    log_in_as(client, books, "kassier")
    follow(client, "/locking", day="2026-05-31")
    assert "sind unverändert" in follow(client, "/locking/check")
    tampered(books, entry)
    (books.settings.data_dir / document.storage_key).unlink()

    page = follow(client, "/locking/check", fiscal_year_id=str(books.year.id))
    assert "nicht mehr so" in page and "2026-0001" in page and "documents?damaged=1" in page
    assert "alert-danger" in client.get(BASE).text
    assert document.filename in client.get(f"{BASE}/documents?damaged=1").text
    assert "Datei" in client.get(f"{BASE}/documents/{document.id}").text


def test_deleting_an_expired_year_on_the_page(
    client: TestClient, books: Books, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The start page tells of it, the name has to be typed."""
    entry = books.booked()
    books.db.commit()
    log_in_as(client, books, "kassier")
    follow(client, "/locking", day=YEAR_END)
    follow(client, f"/locking/fiscal-years/{books.year.id}/close")
    move_clock(monkeypatch, date(YEAR + 11, 1, 1))
    assert "/accounting/locking" in client.get(BASE).text
    path = f"/locking/fiscal-years/{books.year.id}/delete"
    assert "stimmt nicht" in follow(client, path, confirm_name="falsch")
    assert "Geschäftsjahr gelöscht." in follow(client, path, confirm_name=str(YEAR))
    # The log still names the entry, without a link to nowhere
    log = client.get(f"{BASE}/locking/log").text
    assert f"entries/{entry.id}" not in log


def test_what_an_auditor_sees(client: TestClient, books: Books) -> None:
    """Pages and check without the buttons, and 403 behind them."""
    entry = books.booked()
    books.db.commit()
    log_in_as(client, books, "kassenpruefer")
    page = client.get(f"{BASE}/locking").text
    assert "lock-modal" not in page and "Jetzt prüfen" in page
    assert "reverse" not in client.get(f"{BASE}/entries/{entry.id}").text
    follow(client, "/locking/check")
    for path in (
        "/locking",
        f"/locking/fiscal-years/{books.year.id}/close",
        f"/locking/fiscal-years/{books.year.id}/delete",
        f"/entries/{entry.id}/reverse",
    ):
        assert client.post(BASE + path).status_code == 403, path


def test_the_admin_lifts_the_retention(client: TestClient, books: Books) -> None:
    """The page of the account tells why it stays; only the typed name lifts it."""
    books.booked()
    books.db.commit()
    admin = make_user(books.db, "Alex Admin", is_admin=True)
    log_in(client, admin, books.settings)
    account = books.group.account
    path = f"/admin/accounts/{account.id}"
    assert "2036" in client.get(path).text
    page = client.post(f"{path}/retention", data={"lifted": "true", "confirm_name": "x"}).text
    assert "stimmt nicht" in page
    books.db.refresh(account)
    assert account.retention_lifted_at is None
    client.post(f"{path}/retention", data={"lifted": "true", "confirm_name": account.name})
    books.db.refresh(account)
    assert account.retention_lifted_at is not None
    # The admin acts outside of the group, the log names them all the same
    log = select(AccountingAuditLog).where(AccountingAuditLog.action == "retention_lifted")
    row = books.db.scalars(log).one()
    assert row.actor_id is not None and row.actor_name
    client.post(f"{path}/retention", data={"lifted": "false"})
    books.db.refresh(account)
    assert account.retention_lifted_at is None

    log_in_as(client, books, "kassier")
    answer = client.post(f"{path}/retention", data={"lifted": "true", "confirm_name": account.name})
    assert answer.status_code in (403, 404)
    assert re.search("2036", client.get("/").text) is None
