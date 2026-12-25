# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools that set up the books and track projects (#693).

They run against the real API of the test app: a dry run writes nothing, names and numbers are
found like the lists show them, and the IBAN has no way in. Names are invented.
"""

# ruff: noqa: F811
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy.orm import Session

from tests.accounting_helpers import Books, make_books
from tests.api_helpers import FakeIdp
from tests.factories import make_project
from tests.test_mcp_committee_tools import run
from tests.test_mcp_server import (
    all_tools,
    call_tool,
    error_text,
    idp,  # noqa: F401
    mcp_client,
    member,
    token,
)
from tutti import data_crypto
from tutti.config import Settings
from tutti.models import MoneyAccountKind, Role
from tutti.modules import switch_modules
from tutti.modules.buchhaltung.money_accounts import update_money_account

WRITE = {"dry_run": False}


@pytest.fixture
def books(db_session: Session, settings: Settings) -> Books:
    """Creates books of a group that also plans projects, with its treasurer as the member.

    :param db_session: Database session.
    :param settings: Settings of the app.
    :return: The books.
    """
    books = make_books(db_session, settings)
    switch_modules(db_session, books.group, ["buchhaltung", "organisation"])
    member(db_session, books.group, Role.MEMBER, extra_roles=("kassier", "organisation"))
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


def test_the_whole_setup_can_be_read_and_changed(client: TestClient, idp: FakeIdp) -> None:
    """Settings and VAT status: a dry run shows the change, only a real one makes it."""
    change = {"tax_office": "Finanzamt Beispielstadt"}
    planned = run(client, idp, "update_accounting_settings", change)
    assert (planned["written"], planned["would_change"]) == (False, change)
    assert run(client, idp, "get_accounting_setup", {})["settings"]["tax_office"] is None

    run(client, idp, "update_accounting_settings", change | WRITE)
    vat = {"status": "standard", "valid_from": "2026-07-01"}
    assert run(client, idp, "set_accounting_vat_status", vat)["would_add"] == vat
    run(client, idp, "set_accounting_vat_status", vat | WRITE)
    setup = run(client, idp, "get_accounting_setup", {})
    assert setup["settings"]["tax_office"] == "Finanzamt Beispielstadt"
    assert setup["vat"]["periods"][0]["status"] == "standard"
    assert setup["checklist"]["vat_status"]
    keys = run(client, idp, "list_accounting_tax_keys", {"day": "2026-08-01"})
    assert keys["vat_status"] == "standard"

    day = {"valid_from": "2026-07-01"}
    assert run(client, idp, "delete_accounting_vat_status", day)["would_delete"]["status"]
    assert run(client, idp, "delete_accounting_vat_status", day | WRITE)["vat"]["periods"] == []
    assert "404" in refused(client, idp, "delete_accounting_vat_status", **day)


def test_ledger_accounts_are_named_by_number(client: TestClient, idp: FakeIdp) -> None:
    """Create, change, use for proposals and delete; ``none`` empties the sphere."""
    new = {"number": "68999", "name": "Kuchen", "kind": "expense", "sphere": "commercial"}
    assert run(client, idp, "create_accounting_ledger_account", new)["would_create"] == new
    before = run(client, idp, "list_accounting_ledger_accounts", {})["count"]
    run(client, idp, "create_accounting_ledger_account", new | WRITE)
    assert run(client, idp, "list_accounting_ledger_accounts", {})["count"] == before + 1

    row = run(
        client,
        idp,
        "update_accounting_ledger_account",
        {"ledger_account": "68999", "sphere": "none", "name": "Kuchenbuffet"} | WRITE,
    )["ledger_account"]
    assert (row["sphere"], row["name"]) == (None, "Kuchenbuffet")
    topic = {"topic": "repair", "ledger_account": "68999"}
    assert run(client, idp, "set_accounting_proposal_account", topic)["would_use"] == row
    rows = run(client, idp, "set_accounting_proposal_account", topic | WRITE)["proposal_accounts"]
    assert {"topic": "repair", "ledger_account_id": row["id"]} in rows
    run(client, idp, "set_accounting_proposal_account", {"topic": "repair"} | WRITE)

    gone = {"ledger_account": row["id"]} | WRITE
    assert run(client, idp, "delete_accounting_ledger_account", gone)["deleted"]["id"] == row["id"]
    assert "404" in refused(client, idp, "delete_accounting_ledger_account", ledger_account="68999")
    assert run(client, idp, "load_accounting_chart", {})["would_load"]["added"] == 0
    # An account of the chart that is gone is named first and only then comes back
    run(client, idp, "delete_accounting_ledger_account", {"ledger_account": "68501"} | WRITE)
    shown = run(client, idp, "load_accounting_chart", {})["would_load"]
    assert [row["number"] for row in shown["ledger_accounts"]] == ["68501"]
    assert run(client, idp, "load_accounting_chart", WRITE)["added"] == 1
    assert run(client, idp, "load_accounting_chart", WRITE)["added"] == 0


def test_money_accounts_have_no_way_in_for_an_iban(
    client: TestClient, books: Books, idp: FakeIdp
) -> None:
    """No tool has an argument for it; everything else can be set."""
    tools = all_tools(client, books.db, idp)
    names = {tool["name"]: tool["inputSchema"]["properties"] for tool in tools}
    assert not any(
        "iban" in names[f"{verb}_accounting_money_account"] for verb in ("create", "update")
    )

    new = {"name": "Tagesgeld", "kind": "bank", "ledger_account": "18100"}
    assert run(client, idp, "create_accounting_money_account", new)["written"] is False
    run(client, idp, "create_accounting_money_account", new | WRITE)
    change = {"money_account": "tagesgeld", "name": "Rücklage", "archived": True}
    row = run(client, idp, "update_accounting_money_account", change | WRITE)["money_account"]
    assert (row["name"], row["archived"], row["kind"]) == ("Rücklage", True, "bank")
    path = "/accounting/setup/money-accounts"
    asked = {"method": "PATCH", "path": f"{path}/{row['id']}"}
    for bank in ({"iban": "DE89370400440532013000"}, {"iban": None}):
        assert "Bankdaten" in refused(client, idp, "call_api", **asked, body=bank)
    body = {"name": "Neu", "kind": "bank", "iban": "DE89370400440532013000"}
    body["ledger_account_id"] = row["ledger_account_id"]
    assert "Bankdaten" in refused(client, idp, "call_api", method="POST", path=path, body=body)
    run(client, idp, "delete_accounting_money_account", {"money_account": "Rücklage"} | WRITE)
    left = run(client, idp, "list_accounting_money_accounts", {})
    assert {row["name"] for row in left["money_accounts"]} == {"Vereinskonto", "Barkasse"}


def test_iban_does_not_go_with_its_money_account(
    client: TestClient, books: Books, idp: FakeIdp
) -> None:
    """Neither deleting the account nor another kind takes the IBAN away (#1124)."""
    settings, account_id = books.settings, books.group.account_id
    settings.data_encryption_key = SecretStr(data_crypto.new_key())
    iban = {"iban": "DE89370400440532013000"}
    update_money_account(books.db, settings, account_id, books.bank.id, iban)
    books.db.commit()
    name = {"money_account": "Vereinskonto"}
    asked = {"path": f"/accounting/setup/money-accounts/{books.bank.id}"} | WRITE
    kind = {"kind": "other"}
    for text in (
        refused(client, idp, "delete_accounting_money_account", **name),
        refused(client, idp, "delete_accounting_money_account", **name, **WRITE),
        refused(client, idp, "call_api", method="DELETE", **asked),
        refused(client, idp, "update_accounting_money_account", **name, **kind),
        refused(client, idp, "update_accounting_money_account", **name, **kind, **WRITE),
        refused(client, idp, "call_api", method="PATCH", body=kind, **asked),
    ):
        assert "403" in text and "KI-Assistenten" in text, text
    books.db.expire_all()
    assert (books.bank.kind, books.bank.iban_hint) == (MoneyAccountKind.BANK, "DE•• •••• 3000")

    # With entries nobody deletes it, so the answer sends to the archive and not to a person
    books.booked()
    books.db.commit()
    for text in (
        refused(client, idp, "delete_accounting_money_account", **name),
        refused(client, idp, "delete_accounting_money_account", **name, **WRITE),
    ):
        assert "409" in text and "Archiviere es" in text, text

    # Everything else stays open, also the kind when it is the one it has
    same = name | {"kind": "bank", "name": "Girokonto"}
    row = run(client, idp, "update_accounting_money_account", same | WRITE)["money_account"]
    assert (row["name"], row["iban_hint"]) == ("Girokonto", "DE•• •••• 3000")
    cash = {"money_account": "Barkasse"}
    assert run(client, idp, "update_accounting_money_account", cash | kind)["written"] is False
    row = run(client, idp, "update_accounting_money_account", cash | kind | WRITE)["money_account"]
    assert row["kind"] == "other"
    assert run(client, idp, "delete_accounting_money_account", cash | WRITE)["written"]


def test_cost_centers_and_projects(client: TestClient, idp: FakeIdp, books: Books) -> None:
    """A custom one by its code, a project through the organisation."""
    new = {"name": "Jugendarbeit", "code": "JUGEND"}
    run(client, idp, "create_accounting_cost_center", new | WRITE)
    change = {"cost_center": "JUGEND", "code": "JU"}
    assert run(client, idp, "update_accounting_cost_center", change)["would_change"] == {
        "code": "JU"
    }
    run(client, idp, "update_accounting_cost_center", change | WRITE)
    run(client, idp, "delete_accounting_cost_center", {"cost_center": "JU"} | WRITE)
    assert run(client, idp, "list_accounting_cost_centers", {})["count"] == 2

    project = {"project_id": str(make_project(books.db, books.group, "Sommerkonzert").id)}
    on = project | {"tracked": True}
    assert run(client, idp, "set_project_cost_center", on)["cost_center"]["tracked"] is False
    run(client, idp, "set_project_cost_center", on | WRITE)
    state = run(client, idp, "get_project_cost_center", project)
    assert state["tracked"] and state["code"]


def test_fiscal_years_and_opening_balances(client: TestClient, idp: FakeIdp) -> None:
    """One balance at a time, the others stay; the year is named as in the list."""
    balance = {"fiscal_year_name": "2026", "money_account": "Barkasse", "amount": "50.00"}
    assert run(client, idp, "set_accounting_opening_balance", balance)["would_set"] == "50.00"
    run(client, idp, "set_accounting_opening_balance", balance | WRITE)
    bank = balance | {"money_account": "Vereinskonto", "amount": "-20.00"}
    run(client, idp, "set_accounting_opening_balance", bank | WRITE)
    rows = run(client, idp, "get_accounting_opening_balances", {"fiscal_year_name": "2026"})
    assert {row["money_account_name"]: row["amount"] for row in rows["opening_balances"]} == {
        "Vereinskonto": "-20.00",
        "Barkasse": "50.00",
    }

    assert run(client, idp, "create_accounting_fiscal_year", {})["written"] is False
    year = run(client, idp, "create_accounting_fiscal_year", WRITE)["fiscal_year"]
    assert year["name"] == "2027"
    run(client, idp, "delete_accounting_fiscal_year", {"fiscal_year_name": "2027"} | WRITE)
    assert run(client, idp, "list_accounting_fiscal_years", {})["count"] == 1
