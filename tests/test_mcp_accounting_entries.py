# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for entries, receipts, ledger and overview (#694).

They run against the real API of the test app: a dry run writes nothing, a new entry is a draft
until the tool for booking is called, and accounts are named like the lists show them. Names are
invented.
"""

# ruff: noqa: F811
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.accounting_helpers import REASON, Books, make_books
from tests.api_helpers import FakeIdp
from tests.test_mcp_committee_tools import run
from tests.test_mcp_server import (
    call_tool,
    error_text,
    idp,  # noqa: F401
    mcp_client,
    member,
    token,
)
from tutti.config import Settings
from tutti.models import Role

WRITE = {"dry_run": False}
EXPENSE = {
    "booked_on": "2026-05-04",
    "direction": "out",
    "amount": "129.50",
    "money_account": "vereinskonto",
    "counterparty": "Notenversand Muster",
}


@pytest.fixture
def books(db_session: Session, settings: Settings) -> Books:
    """Creates books with their treasurer as the member.

    :param db_session: Database session.
    :param settings: Settings of the app.
    :return: The books.
    """
    books = make_books(db_session, settings)
    member(db_session, books.group, Role.MEMBER, extra_roles=("kassier",))
    return books


@pytest.fixture
def client(app: FastAPI, settings: Settings, books: Books, idp: FakeIdp) -> Any:
    """Starts the MCP server around the test app.

    :param app: The app.
    :param settings: Settings of the app.
    :param books: The books.
    :param idp: The fake IdP.
    :return: The client.
    """
    with mcp_client(app, settings, books.db, idp) as client:
        yield client


def refused(client: TestClient, idp: FakeIdp, name: str, **arguments: Any) -> str:
    """Calls a tool that has to fail.

    :param client: MCP client.
    :param idp: The fake IdP.
    :param name: Name of the tool.
    :param arguments: Its arguments.
    :return: The message.
    """
    return error_text(call_tool(client, token(idp), name, arguments))


def test_an_entry_from_draft_to_booked(client: TestClient, idp: FakeIdp, books: Books) -> None:
    """Numbers, codes and names instead of UUIDs; every step is planned first."""
    lines = [
        {"ledger_account": "68200", "amount": "100.00", "cost_center": "fest"},
        {"ledger_account": "68501", "amount": "29.50"},
    ]
    planned = run(client, idp, "create_accounting_entry", EXPENSE | {"lines": lines})
    assert planned["would_create"]["lines"][0]["cost_center_id"] == str(books.festival.id)
    assert run(client, idp, "list_accounting_entries", {})["total"] == 0

    entry = run(client, idp, "create_accounting_entry", EXPENSE | {"lines": lines} | WRITE)["entry"]
    assert (entry["status"], len(entry["lines"])) == ("draft", 2)
    draft = {"entry": entry["id"]}
    single = {"amount": "30.00", "lines": [{"ledger_account": "68200"}], "document_date": "none"}
    run(client, idp, "update_accounting_entry", draft | single | WRITE)
    assert run(client, idp, "book_accounting_entry", draft)["would_book"]["amount"] == "30.00"
    assert "422" in refused(client, idp, "book_accounting_entry", **draft, **WRITE)
    reason = {"no_document_reason": REASON}
    booked = run(client, idp, "book_accounting_entry", draft | reason | WRITE)["entry"]
    assert booked["number"] == "2026-0001"

    read = run(client, idp, "get_accounting_entry", {"entry": "2026-0001"})
    assert (read["id"], read["lines"][0]["amount"]) == (entry["id"], "30.00")
    events = {"object_type": "accounting_entry", "object_id": entry["id"]}
    assert run(client, idp, "list_history_events", events)["items"]
    assert "409" in refused(client, idp, "delete_accounting_entry", **draft, **WRITE)


def test_a_transfer_and_a_deleted_draft(client: TestClient, idp: FakeIdp, books: Books) -> None:
    """A transfer names its target; turned into an expense it loses it, and back its lines."""
    transfer = {
        "booked_on": "2026-05-04",
        "direction": "transfer",
        "amount": "50.00",
        "money_account": "Barkasse",
        "transfer_to": "Vereinskonto",
    }
    entry = run(client, idp, "create_accounting_entry", transfer | WRITE)["entry"]
    assert entry["transfer_money_account_name"] == "Vereinskonto"
    change = {"entry": entry["id"], "direction": "out"}
    after = run(client, idp, "update_accounting_entry", change | WRITE)["entry"]
    assert after["transfer_money_account_id"] is None
    line = {"lines": [{"ledger_account": "68200"}]}
    run(client, idp, "update_accounting_entry", {"entry": entry["id"]} | line | WRITE)
    back = change | {"direction": "transfer", "transfer_to": "Vereinskonto"}
    after = run(client, idp, "update_accounting_entry", back | WRITE)["entry"]
    assert after["lines"] == []

    draft = {"entry": entry["id"]}
    assert run(client, idp, "delete_accounting_entry", draft)["would_delete"]["id"] == entry["id"]
    run(client, idp, "delete_accounting_entry", draft | WRITE)
    assert "404" in refused(client, idp, "get_accounting_entry", **draft)


def test_wrong_arguments_are_refused(client: TestClient, idp: FakeIdp, books: Books) -> None:
    """Unknown accounts and numbers, and several lines without amounts."""
    lines = [{"ledger_account": "68200"}, {"ledger_account": "68501"}]
    assert "422" in refused(client, idp, "create_accounting_entry", **EXPENSE, lines=lines)
    unknown = [{"ledger_account": "99999"}]
    assert "404" in refused(client, idp, "create_accounting_entry", **EXPENSE, lines=unknown)
    assert "404" in refused(client, idp, "get_accounting_entry", entry="2026-0042")
    assert "404" in refused(client, idp, "get_accounting_ledger", money_account="Sparbuch")


def test_journal_ledger_and_overview(client: TestClient, idp: FakeIdp, books: Books) -> None:
    """The filters take names, the ledger a money account and a year by name."""
    books.booked("25.00", books.line("68200", "25.00", cost_center_id=books.festival.id))
    books.booked("5.00", money_account_id=books.cash.id)
    books.db.commit()

    wanted = {"cost_center": "FEST", "ledger_account": "68200", "money_account": "Vereinskonto"}
    page = run(client, idp, "list_accounting_entries", wanted | {"without_document": True})
    assert (page["total"], page["sums"]["expenses"]) == (1, "25.00")
    ledger = run(
        client,
        idp,
        "get_accounting_ledger",
        {"money_account": "Barkasse", "fiscal_year_name": "2026"},
    )
    assert ledger["closing_balance"] == "-5.00"
    assert run(client, idp, "get_accounting_overview", {})["total_balance"] == "-30.00"
    late = run(client, idp, "list_accounting_entries", {"changeable": True, "search": "~24.50"})
    assert [row["amount"] for row in late["items"]] == ["25.00"]


def test_the_search_finds_every_kind(client: TestClient, idp: FakeIdp, books: Books) -> None:
    """Text, an exact and a rough amount; the overview says what waits."""
    books.booked("25.00", counterparty="Notenhaus Beispiel")
    books.document("notenhaus.pdf")
    books.db.commit()
    found = run(client, idp, "search_accounting", {"search": "notenhaus"})
    assert (found["entries_total"], found["documents_total"], found["donations_total"]) == (1, 1, 0)
    assert run(client, idp, "search_accounting", {"search": "24.50"})["entries"] == []
    near = run(client, idp, "search_accounting", {"search": "~24.50", "limit": 1})
    assert (near["entries_total"], near["amount_to"]) == (1, "25.72")
    tasks = run(client, idp, "get_accounting_overview", {})["tasks"]
    assert {"kind": "unlinked_documents", "count": 1} in [
        {key: row[key] for key in ("kind", "count")} for row in tasks
    ]


def test_receipts(client: TestClient, idp: FakeIdp, books: Books) -> None:
    """Listed, linked with a new entry, changed and deleted, but never uploaded or returned."""
    used, spare = books.document(), books.document("doppelt.pdf")
    books.db.commit()
    waiting = run(client, idp, "list_accounting_documents", {"unlinked": True})
    assert waiting["total"] == 2
    lines = [{"ledger_account": "68200"}]
    link = {"lines": lines, "documents": [str(used.id)]}
    run(client, idp, "create_accounting_entry", EXPENSE | link | WRITE)
    assert run(client, idp, "get_accounting_document", {"document": str(used.id)})["entries"]

    change = {"document": str(spare.id), "amount": "12.50", "issuer": "Musikhaus Muster"}
    assert run(client, idp, "update_accounting_document", change)["document"]["amount"] is None
    changed = run(client, idp, "update_accounting_document", change | WRITE)["document"]
    assert (changed["amount"], changed["issuer"]) == ("12.50", "Musikhaus Muster")
    empty = {"document": str(spare.id), "amount": "none"}
    changed = run(client, idp, "update_accounting_document", empty | WRITE)["document"]
    assert (changed["amount"], changed["issuer"]) == (None, "Musikhaus Muster")

    gone = {"document": str(spare.id)}
    assert run(client, idp, "delete_accounting_document", gone)["would_delete"]
    run(client, idp, "delete_accounting_document", gone | WRITE)
    assert "404" in refused(client, idp, "get_accounting_document", **gone)
