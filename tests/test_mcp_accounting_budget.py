# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for budget, account groups (#701) and the reports of a year (#703).

They run against the real API of the test app: a dry run writes nothing, groups are named by their
name, and whoever only holds ``buchhaltung.budget`` still finds years and cost centers. Names are
invented.
"""

# ruff: noqa: F811
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.accounting_helpers import Books, make_books
from tests.api_helpers import FakeIdp
from tests.factories import make_project
from tests.test_buchhaltung_budget import planned
from tests.test_mcp_accounting_setup import WRITE, refused
from tests.test_mcp_committee_tools import run
from tests.test_mcp_server import (
    idp,  # noqa: F401
    mcp_client,
    member,
)
from tutti.config import Settings
from tutti.models import Role
from tutti.modules import switch_modules
from tutti.modules.buchhaltung.cost_centers import track_project

YEAR_2026 = {"fiscal_year_name": "2026"}


@pytest.fixture
def books(db_session: Session, settings: Settings) -> Books:
    """Creates books of a group that also plans projects.

    :param db_session: Database session.
    :param settings: Settings of the app.
    :return: The books.
    """
    books = make_books(db_session, settings)
    switch_modules(db_session, books.group, ["buchhaltung", "organisation"])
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


@pytest.fixture
def treasurer(books: Books) -> None:
    """Makes the member of the tool calls the treasurer.

    :param books: The books.
    """
    member(books.db, books.group, Role.MEMBER, extra_roles=("kassier", "organisation"))


@pytest.mark.usefixtures("treasurer")
def test_groups_are_named_by_name(client: TestClient, idp: FakeIdp) -> None:
    """Create, move, put an account into it, take it out again and delete."""
    new = {"name": "Jugendarbeit", "direction": "out"}
    assert run(client, idp, "create_accounting_ledger_group", new)["would_create"] == new
    before = run(client, idp, "list_accounting_ledger_groups", {})["count"]
    run(client, idp, "create_accounting_ledger_group", new | WRITE)
    assert run(client, idp, "list_accounting_ledger_groups", {})["count"] == before + 1

    change = {"ledger_group": "Jugendarbeit", "position": 1, "name": "Jugend"}
    planned_change = run(client, idp, "update_accounting_ledger_group", change)
    assert planned_change["would_change"] == {"position": 1, "name": "Jugend"}
    group = run(client, idp, "update_accounting_ledger_group", change | WRITE)["ledger_group"]
    assert (group["name"], group["position"]) == ("Jugend", 1)
    account = {"ledger_account": "68200"}
    tool = "update_accounting_ledger_account"
    row = run(client, idp, tool, account | {"ledger_group": "jugend"} | WRITE)["ledger_account"]
    assert row["ledger_group_id"] == group["id"]
    row = run(client, idp, tool, account | {"ledger_group": "none"} | WRITE)["ledger_account"]
    assert row["ledger_group_id"] is None
    made = {"number": "68999", "name": "Lager", "kind": "expense", "ledger_group": "Jugend"}
    row = run(client, idp, "create_accounting_ledger_account", made | WRITE)["ledger_account"]
    assert row["ledger_group_id"] == group["id"]

    gone = {"ledger_group": group["id"]}
    assert run(client, idp, "delete_accounting_ledger_group", gone)["would_delete"]["id"]
    run(client, idp, "delete_accounting_ledger_group", gone | WRITE)
    assert "404" in refused(client, idp, "delete_accounting_ledger_group", ledger_group="Jugend")


@pytest.mark.usefixtures("treasurer")
def test_a_budget_is_planned_and_taken_over(client: TestClient, idp: FakeIdp) -> None:
    """A plan for an account becomes one for a group, the next year starts with it."""
    new = YEAR_2026 | {"ledger_account": "68200", "cost_center": "FEST", "amount": "300.00"}
    assert run(client, idp, "create_accounting_budget_line", new)["written"] is False
    assert run(client, idp, "get_accounting_budget", YEAR_2026)["lines"] == []
    line = run(client, idp, "create_accounting_budget_line", new | WRITE)["budget_line"]
    assert (line["ledger_account_number"], line["direction"]) == ("68200", "out")

    named = YEAR_2026 | {"budget_line_id": line["id"]}
    change = named | {"ledger_group": "Spenden", "cost_center": "none", "note": "Wie immer"}
    shown = run(client, idp, "update_accounting_budget_line", change)
    assert shown["budget_line"]["id"] == line["id"]
    line = run(client, idp, "update_accounting_budget_line", change | WRITE)["budget_line"]
    assert (line["name"], line["cost_center_id"], line["amount"]) == ("Spenden", None, "300.00")
    run(client, idp, "update_accounting_budget_line", named | {"amount": "350"} | WRITE)

    period = YEAR_2026 | {"starts_on": "2026-02-01", "ends_on": "2026-02-28"}
    report = run(client, idp, "get_accounting_budget_report", period)
    assert (report["starts_on"], report["ends_on"]) == ("2026-02-01", "2026-02-28")
    assert (report["detailed"], report["income"]["planned"]) == (True, "350.00")

    run(client, idp, "create_accounting_fiscal_year", WRITE)
    take = {"fiscal_year_name": "2027", "source": "plan"}
    shown = run(client, idp, "take_over_accounting_budget", take)["would_take_over"]
    assert [line["name"] for line in shown["budget_lines"]] == ["Spenden"]
    assert run(client, idp, "take_over_accounting_budget", take | WRITE)["added"] == 1
    assert run(client, idp, "get_accounting_budget", {"fiscal_year_name": "2027"})[
        "planned_income"
    ] == ("350.00")

    assert run(client, idp, "delete_accounting_budget_line", named)["would_delete"]["amount"]
    run(client, idp, "delete_accounting_budget_line", named | WRITE)
    assert "404" in refused(client, idp, "delete_accounting_budget_line", **named)


def test_the_report_for_the_organising_team(client: TestClient, idp: FakeIdp, books: Books) -> None:
    """Year and cost center are found without the setup, which stays closed to the team."""
    member(books.db, books.group, Role.MEMBER, extra_roles=("organisation",))
    planned(books, "68200", "100.00", cost_center_id=books.festival.id)
    books.booked("40.00", books.line("68200", "40.00", cost_center_id=books.festival.id))
    books.booked("7.00", books.line("68200", "7.00"))
    project = make_project(books.db, books.group, "Sommerkonzert")
    books.db.commit()

    tool = "get_accounting_budget_report"
    report = run(client, idp, tool, YEAR_2026 | {"cost_center": "fest"})
    [center] = report["cost_centers"]
    assert (report["detailed"], center["code"], center["rows"]) == (False, "FEST", [])
    assert (report["expenses"]["planned"], report["expenses"]["actual"]) == ("100.00", "40.00")
    assert (
        run(client, idp, tool, YEAR_2026 | {"cost_center": "none"})["expenses"]["actual"] == "7.00"
    )
    assert "403" in refused(client, idp, tool, **YEAR_2026, starts_on="2026-02-01")
    assert "404" in refused(client, idp, tool, fiscal_year_name="1999")
    assert "403" in refused(client, idp, "list_accounting_ledger_groups")

    named = {"project_id": str(project.id)}
    assert run(client, idp, "get_project_budget", named)["tracked"] is False
    track_project(books.db, project, True)
    books.db.commit()
    assert run(client, idp, "get_project_budget", named)["tracked"] is True


def test_the_reports_of_a_year(client: TestClient, idp: FakeIdp, books: Books) -> None:
    """The auditor reads both, a year by its name; an unknown one is a 404."""
    member(books.db, books.group, Role.MEMBER, extra_roles=("kassenpruefer",))
    books.booked("40.00")
    books.db.commit()
    report = run(client, idp, "get_accounting_annual_report", {})
    assert (report["fiscal_year_name"], report["expenses"]["amount"]) == ("2026", "40.00")
    assert run(client, idp, "get_accounting_annual_report", YEAR_2026) == report
    areas = run(client, idp, "get_accounting_sphere_report", YEAR_2026)
    assert (areas["result"], areas["commercial_limit"]["state"]) == ("-40.00", "ok")
    for tool in ("get_accounting_annual_report", "get_accounting_sphere_report"):
        assert "404" in refused(client, idp, tool, fiscal_year_name="1999")


def test_the_reports_need_the_right_to_read(client: TestClient, idp: FakeIdp, books: Books) -> None:
    """The right for the budget alone is not enough."""
    member(books.db, books.group, Role.MEMBER, extra_roles=("organisation",))
    for tool in ("get_accounting_annual_report", "get_accounting_sphere_report"):
        assert "403" in refused(client, idp, tool)
