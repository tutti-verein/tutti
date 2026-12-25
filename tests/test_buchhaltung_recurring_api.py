# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the JSON routes, MCP tools and pages of recurring entries (#1004).

The rules are tested on the service (``test_buchhaltung_recurring.py``); here it is about statuses,
rights, other clubs and what the pages show. The clock stands on 1 March 2026. Names are invented.
"""

# ruff: noqa: F811
import re
from datetime import date
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.accounting_helpers import YEAR, Books, make_books, move_clock
from tests.api_helpers import FakeIdp
from tests.factories import make_user
from tests.test_buchhaltung_entries_api import Api, expense
from tests.test_buchhaltung_entry_pages import form as entry_form
from tests.test_buchhaltung_entry_pages import log_in_as, only_entry
from tests.test_buchhaltung_locking_api import api_as
from tests.test_mcp_accounting_entries import refused
from tests.test_mcp_committee_tools import run
from tests.test_mcp_server import idp, mcp_client, member  # noqa: F401
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.models import AccountingRecurringEntry, Role
from tutti.modules.buchhaltung import recurring

PATH = "/setup/recurring-entries"
PAGE = f"/g/beispiel/accounting{PATH}"


@pytest.fixture
def books(db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Books:
    """Creates books on the first of March.

    :param db_session: Database session.
    :param settings: Settings of the app.
    :param monkeypatch: Patches the clock.
    :return: The books.
    """
    move_clock(monkeypatch, date(YEAR, 3, 1))
    return make_books(db_session, settings)


@pytest.fixture
def api(app: FastAPI, client: TestClient, books: Books) -> Api:
    """Gives a client with the token of the treasurer.

    :param app: The app.
    :param client: Test client.
    :param books: The books.
    :return: The client.
    """
    return api_as(app, client, books, "kassier")


def rent(books: Books, next_on: str = f"{YEAR}-03-15", **values: Any) -> dict[str, Any]:
    """Builds the body of a monthly rent.

    :param books: The books.
    :param next_on: Next date.
    :param values: Further fields.
    :return: The body.
    """
    body = expense(books, "120.00", text="Miete") | {
        "name": "Miete",
        "rhythm": "monthly",
        "next_on": next_on,
        **values,
    }
    del body["booked_on"]
    return body


def saved(books: Books, name: str = "Miete", **values: Any) -> AccountingRecurringEntry:
    """Stores a monthly template that comes due on 15 March.

    :param books: The books.
    :param name: Its name.
    :param values: Further values of ``EntryValues``.
    :return: The template, committed.
    """
    entry = books.values("120.00", booked_on=date(YEAR, 3, 15), text=name, **values)
    row, _drafts = recurring.create_recurring(
        books.db,
        books.group,
        recurring.RecurringValues(name, recurring.RecurringRhythm.MONTHLY, entry),
    )
    books.db.commit()
    return row


# ---- API -----------------------------------------------------------------------------------


def test_the_life_of_a_recurring_entry(api: Api, books: Books) -> None:
    """Create, read, change, skip and delete; every answer has the lines and the next date."""
    made = api("POST", PATH, rent(books), 201)
    assert (made["next_on"], made["drafts_created"], made["obstacle"]) == ("2026-03-15", 0, None)
    line = made["lines"][0]
    assert (line["ledger_account_number"], line["tax_key"], line["sphere"]) == ("68200", None, None)
    path = f"{PATH}/{made['id']}"
    read = api("GET", path)
    assert "drafts_created" not in read
    assert api("GET", PATH) == [read]

    change = {"rhythm": "yearly", "ends_on": "2030-01-01", "text": "Pacht"}
    after = api("PATCH", path, change)
    assert (after["rhythm"], after["ends_on"], after["amount"]) == (
        "yearly",
        "2030-01-01",
        "120.00",
    )
    api("PATCH", path, {"name": None}, 422)
    after = api("PATCH", path, {"ends_on": None, "paused": True})
    assert (after["ends_on"], after["paused"], after["name"]) == (None, True, "Miete")
    assert api("PATCH", path, {"lines": []})["lines"] == []

    skipped = api("POST", f"{path}/skip", {"next_on": "2026-03-15"})
    assert skipped["next_on"] == "2027-03-15"
    api("POST", f"{path}/skip", {"next_on": "2026-03-15"}, 409)
    api("DELETE", path, status=204)
    api("GET", path, status=404)


def test_a_draft_names_its_template(api: Api, books: Books) -> None:
    """A date of today or before gets its draft at once; the entry knows where it came from."""
    made = api("POST", PATH, rent(books, "2026-02-10"), 201)
    assert (made["drafts_created"], made["next_on"]) == (1, "2026-03-10")
    draft = api("GET", "/entries")["items"][0]
    draft = api("GET", f"/entries/{draft['id']}")
    assert (draft["status"], draft["booked_on"]) == ("draft", "2026-02-10")
    assert draft["recurring_entry_id"] == made["id"]
    assert (draft["recurring_entry_name"], draft["recurring_on"]) == ("Miete", "2026-02-10")


def test_the_overview_counts_what_waits(api: Api, books: Books) -> None:
    """Without a fiscal year for the date there is a reason instead of a draft."""
    made = api("POST", PATH, rent(books, "2025-12-15"), 201)
    assert made["drafts_created"] == 0
    assert "Geschäftsjahr" in made["obstacle"]
    waits = {"kind": "blocked_recurring_entries", "count": 1, "path": f"{PAGE}?blocked=1"}
    assert waits in api("GET", "/overview")["tasks"]
    api("POST", f"{PATH}/{made['id']}/skip", {"next_on": "2025-12-15"})
    kinds = {row["kind"] for row in api("GET", "/overview")["tasks"]}
    assert "blocked_recurring_entries" not in kinds


@pytest.mark.parametrize(
    "wrong",
    [
        {"rhythm": "weekly"},
        {"name": ""},
        {"amount": "0"},
        {"ends_on": "2026-03-14"},
        {"next_on": "2040-01-01"},
    ],
)
def test_wrong_bodies_are_refused(api: Api, books: Books, wrong: dict[str, str]) -> None:
    """Nothing is stored."""
    api("POST", PATH, rent(books) | wrong, 422)
    assert api("GET", PATH) == []


def test_an_auditor_only_reads(app: FastAPI, client: TestClient, books: Books) -> None:
    """The list is part of the books, changing it needs the right to book."""
    row = saved(books)
    api = api_as(app, client, books, "kassenpruefer")
    assert len(api("GET", PATH)) == 1
    api("POST", PATH, rent(books), 403)
    api("PATCH", f"{PATH}/{row.id}", {"paused": True}, 403)
    api("POST", f"{PATH}/{row.id}/skip", {"next_on": "2026-03-15"}, 403)
    api("DELETE", f"{PATH}/{row.id}", status=403)


def test_nothing_of_another_club_can_be_reached(api: Api, books: Books) -> None:
    """A template of another club does not exist, its accounts cannot be named."""
    owner = make_user(books.db, "Fremd")
    account = create_account(books.db, "Fremdverein", [owner])
    other = make_books(books.db, books.settings, "fremd", account)
    foreign = saved(other)
    path = f"{PATH}/{foreign.id}"
    api("GET", path, status=404)
    api("PATCH", path, {"paused": True}, 404)
    api("POST", f"{path}/skip", {"next_on": "2026-03-15"}, 404)
    api("DELETE", path, status=404)
    assert api("GET", PATH) == []

    own = saved(books)
    line = {"ledger_account_id": str(books.ledger("68200").id), "amount": "120.00"}
    for body in (
        {"money_account_id": str(other.bank.id)},
        {"lines": [{**line, "ledger_account_id": str(other.ledger("68200").id)}]},
        {"lines": [{**line, "cost_center_id": str(other.band.id)}]},
        {"direction": "transfer", "lines": [], "transfer_money_account_id": str(other.cash.id)},
    ):
        api("POST", PATH, rent(books) | body, 422)
        api("PATCH", f"{PATH}/{own.id}", body, 422)


# ---- MCP -----------------------------------------------------------------------------------


def test_the_assistant_plans_before_it_writes(
    app: FastAPI, settings: Settings, books: Books, idp: FakeIdp
) -> None:
    """Every tool with names instead of ids; a dry run changes nothing."""
    member(books.db, books.group, Role.MEMBER, extra_roles=("kassier",))
    write = {"dry_run": False}
    new = {
        "name": "Miete",
        "rhythm": "monthly",
        "next_on": "2026-03-15",
        "direction": "out",
        "amount": "120.00",
        "money_account": "vereinskonto",
        "lines": [{"ledger_account": "68200", "cost_center": "fest"}],
    }
    chosen = {"recurring_entry": "miete"}
    with mcp_client(app, settings, books.db, idp) as client:
        planned = run(client, idp, "create_accounting_recurring_entry", new)
        assert planned["would_create"]["lines"][0]["cost_center_id"] == str(books.festival.id)
        assert recurring.list_recurring(books.db, books.group.account_id) == []
        made = run(client, idp, "create_accounting_recurring_entry", new | write)
        assert made["recurring_entry"]["next_on"] == "2026-03-15"

        # A new amount takes the only line along and keeps its cost center
        change = chosen | {"amount": "130.00", "ends_on": "2028-01-01"}
        plan = run(client, idp, "update_accounting_recurring_entry", change)
        assert plan["changes"]["lines"][0]["amount"] == "130.00"
        after = run(client, idp, "update_accounting_recurring_entry", change | write)
        line = after["recurring_entry"]["lines"][0]
        assert (line["amount"], line["cost_center_code"]) == ("130.00", "FEST")
        swap = chosen | {"direction": "transfer", "transfer_to": "Barkasse", "ends_on": "none"}
        after = run(client, idp, "update_accounting_recurring_entry", swap | write)
        assert after["recurring_entry"]["lines"] == []
        assert after["recurring_entry"]["ends_on"] is None
        back = chosen | {"direction": "out", "lines": [{"ledger_account": "68200"}]}
        after = run(client, idp, "update_accounting_recurring_entry", back | write)
        assert after["recurring_entry"]["transfer_money_account_id"] is None

        assert run(client, idp, "skip_accounting_recurring_date", chosen)["would_skip"]
        after = run(client, idp, "skip_accounting_recurring_date", chosen | write)
        assert after["recurring_entry"]["next_on"] == "2026-04-15"
        assert "404" in refused(client, idp, "skip_accounting_recurring_date", recurring_entry="X")
        assert run(client, idp, "delete_accounting_recurring_entry", chosen)["would_delete"]
        listed = run(client, idp, "list_accounting_recurring_entries", {})
        assert listed["name"] == "Miete"
        run(client, idp, "delete_accounting_recurring_entry", chosen | write)
    assert recurring.list_recurring(books.db, books.group.account_id) == []


# ---- pages ---------------------------------------------------------------------------------


def web_form(books: Books, **values: Any) -> dict[str, Any]:
    """Fills in the form of a monthly rent.

    :param books: The books.
    :param values: Further or other fields.
    :return: The fields.
    """
    own = {"name": "Miete", "rhythm": "monthly", "booked_on": "2026-03-15"}
    return entry_form(books, "120,00") | own | values


def test_the_form_creates_changes_and_deletes(client: TestClient, books: Books) -> None:
    """A single line follows the amount; a refused form keeps what was typed."""
    log_in_as(client, books, "kassier")
    page = client.post(PAGE, data=web_form(books, rhythm="", counterparty="Gemeinde"))
    assert page.status_code == 422
    assert "Gemeinde" in page.text
    answer = client.post(PAGE, data=web_form(books), follow_redirects=False)
    assert answer.status_code == 303
    rows = recurring.list_recurring(books.db, books.group.account_id)
    page = client.get(f"{PAGE}/{rows[0].id}").text
    assert 'value="Miete"' in page
    assert re.search(r'name="line_amount"[^>]*value=""', page)

    client.post(f"{PAGE}/{rows[0].id}", data=web_form(books, amount="130,00", paused="1"))
    books.db.expire_all()
    row = recurring.find_recurring(books.db, books.group.account_id, rows[0].id)
    assert (str(row.amount), str(row.lines[0].amount), row.paused) == ("130.00", "130.00", True)
    assert "pausiert</span>" in client.get(PAGE).text
    client.post(f"{PAGE}/{row.id}/skip", data={"next_on": "2026-03-15"})
    books.db.expire_all()
    assert row.next_on == date(YEAR, 4, 15)
    client.post(f"{PAGE}/{row.id}/delete")
    assert recurring.list_recurring(books.db, books.group.account_id) == []


def test_an_old_form_does_not_set_the_date_back(client: TestClient, books: Books) -> None:
    """Somebody skipped the date while the form was open; only a date typed anew counts."""
    log_in_as(client, books, "kassier")
    row = saved(books)
    page = client.get(f"{PAGE}/{row.id}").text
    assert 'name="seen_on" value="2026-03-15"' in page
    client.post(f"{PAGE}/{row.id}/skip", data={"next_on": "2026-03-15"})
    old = web_form(books, name="Pacht", seen_on="2026-03-15")
    client.post(f"{PAGE}/{row.id}", data=old)
    books.db.refresh(row)
    assert (row.name, row.next_on) == ("Pacht", date(YEAR, 4, 15))
    client.post(f"{PAGE}/{row.id}", data=old | {"booked_on": "2026-03-20"})
    books.db.refresh(row)
    assert (row.next_on, row.due_day) == (date(YEAR, 3, 20), 20)


def test_a_template_starts_from_an_entry(client: TestClient, books: Books) -> None:
    """The form continues the entry a month later, and the entry offers it."""
    entry = books.booked("120.00", booked_on=date(YEAR, 1, 31), text="Miete Probelokal")
    books.db.commit()
    log_in_as(client, books, "kassier")
    link = f"{PAGE}/new?entry={entry.id}"
    assert link in client.get(f"/g/beispiel/accounting/entries/{entry.id}").text
    page = client.get(link).text
    assert 'value="Miete Probelokal"' in page
    assert 'value="2026-03-31"' in page


def test_a_blocked_date_shows_on_the_start_page(client: TestClient, books: Books) -> None:
    """With its reason in the list; a draft links back to its template."""
    log_in_as(client, books, "kassier")
    start = "/g/beispiel/accounting"
    assert PAGE not in client.get(start).text.split("<main", 1)[1]
    client.post(PAGE, data=web_form(books, booked_on="2025-12-15"))
    assert PAGE in client.get(start).text.split("<main", 1)[1]
    assert "Geschäftsjahr" in client.get(PAGE).text
    client.post(PAGE, data=web_form(books, name="Strom", booked_on="2026-02-10"))
    # The link of the start page lists what is stuck and nothing else
    stuck = client.get(f"{PAGE}?blocked=1").text.split("<main", 1)[1]
    assert "Miete" in stuck
    assert "Strom" not in stuck
    assert "Strom" in client.get(PAGE).text
    page = client.get(f"{start}/entries/{only_entry(books).id}").text
    assert "Wiederkehrende Buchung" in page
    assert "Strom" in page


def test_an_auditor_sees_the_list_without_actions(client: TestClient, books: Books) -> None:
    """No buttons, no form, no change; templates of another club do not exist."""
    row = saved(books)
    account = create_account(books.db, "Fremdverein", [make_user(books.db, "Fremd")])
    other = make_books(books.db, books.settings, "fremd", account)
    foreign = saved(other)
    log_in_as(client, books, "kassenpruefer")
    page = client.get(PAGE)
    assert page.status_code == 200
    assert "Miete" in page.text
    assert f"{PAGE}/new" not in page.text
    assert client.get(f"{PAGE}/new").status_code == 403
    assert client.get(f"{PAGE}/{row.id}").status_code == 403
    assert client.post(f"{PAGE}/{row.id}/delete").status_code == 403
    entry = other.booked()
    books.db.commit()
    log_in_as(client, books, "kassier")
    assert client.get(f"{PAGE}/new?entry={entry.id}").status_code == 404
    assert client.get(f"{PAGE}/{foreign.id}").status_code == 404
    assert client.post(f"{PAGE}/{foreign.id}", data=web_form(books)).status_code == 404
    skip = client.post(f"{PAGE}/{foreign.id}/skip", data={"next_on": "2026-03-15"})
    assert skip.status_code == 404
    assert client.post(f"{PAGE}/{foreign.id}/delete").status_code == 404
