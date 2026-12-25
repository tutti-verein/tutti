# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for the cash registers of an event (#698).

Covers ``tutti.mcp_server.cash_tools`` against the real API of the app: a dry run writes nothing,
an evening from the setup to the split, what only the manager may do, and that no assistant
confirms the figures. Groups, people and amounts are invented.
"""

# ruff: noqa: F811
from decimal import Decimal
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.cash_helpers import EVENING, Festival, make_festival, member_with
from tests.test_mcp_server import (
    call_tool,
    error_text,
    idp,  # noqa: F401
    mcp_client,
    payload,
    token,
)
from tutti.config import Settings
from tutti.models import CashRegisterStatus, Membership, PlanningCashRegister, PlanningProject
from tutti.modules.organisation import cash
from tutti.modules.organisation.access import CASH, READ, WRITE


@pytest.fixture
def fest(db_session: Session, settings: Settings) -> Festival:
    """Creates a festival with a manager, somebody who counts and a helper.

    :param db_session: Database session of the test.
    :param settings: Settings of the test.
    :return: The festival.
    """
    return make_festival(db_session, settings)


class Assistant:
    """Calls tools as one member."""

    def __init__(self, client: TestClient, idp: FakeIdp, member: Membership) -> None:
        """Signs a token.

        :param client: Client of the MCP server.
        :param idp: The fake IdP.
        :param member: The member.
        """
        self.client = client
        self.token = token(idp, member.user.oidc_subject)

    def __call__(self, tool: str, **arguments: Any) -> Any:
        """Calls a tool that works.

        :param tool: Its name.
        :param arguments: Its arguments.
        :return: The answer.
        """
        return payload(call_tool(self.client, self.token, tool, arguments))

    def refused(self, tool: str, **arguments: Any) -> str:
        """Calls a tool that is refused.

        :param tool: Its name.
        :param arguments: Its arguments.
        :return: The error.
        """
        return error_text(call_tool(self.client, self.token, tool, arguments))


def test_evening_with_an_assistant(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, fest: Festival
) -> None:
    """Set up, count, spend, split; every step first as a plan that writes nothing."""
    values = {
        "project_id": str(fest.project.id),
        "name": "Kasse Essen",
        "lines": [{"text": "Speisen"}, {"text": "Getränke"}],
        "people": [{"membership_id": str(fest.counter.id)}],
    }
    with mcp_client(app, settings, db_session, idp) as client:
        manager, counter = (Assistant(client, idp, each) for each in (fest.manager, fest.counter))
        assert manager("get_cash_register_choices")["keeps_books"] is False
        assert manager("save_cash_register", **values)["written"] is False
        assert db_session.scalar(select(func.count()).select_from(PlanningCashRegister)) == 0
        made = manager("save_cash_register", **values, dry_run=False)["cash_register"]
        register = made["id"]
        assert counter("list_cash_registers")["count"] == 1
        assert manager("list_cash_registers", project_id=str(fest.project.id))["count"] == 1

        count = {
            "kind": "final",
            "pieces": {"5000": 4, "50": 1},
            "counted_at": EVENING.isoformat(),
            "people": [{"name": "Gast"}],
        }
        planned = counter("save_cash_count", register=register, count=count)
        assert (planned["sum"], planned["written"]) == ("200.5", False)
        # Neither names a coin; ``int`` refuses the first, and the second from 4300 digits on
        for odd in ("²", "9" * 5000):
            odd_count = count | {"pieces": {"5000": 4, odd: 1}}
            planned = counter("save_cash_count", register=register, count=odd_count)
            assert planned["sum"] == "200"
        now = counter("save_cash_count", register=register, count=count, dry_run=False)
        [counted] = now["cash_register"]["counts"]
        count["pieces"] = {"5000": 5}
        now = counter(
            "save_cash_count", register=register, count=count, count_id=counted["id"], dry_run=False
        )
        assert now["cash_register"]["counted"] == "250.00"
        expense = {"register": register, "text": "Eis", "amount": "10"}
        assert counter("save_cash_expense", **expense)["written"] is False
        now = counter("save_cash_expense", **expense, dry_run=False)["cash_register"]
        paid = now["expenses"][0]["id"]
        now = counter(
            "save_cash_expense", **expense | {"amount": "20"}, expense_id=paid, dry_run=False
        )
        assert now["cash_register"]["income"] == "270.00"

        food, drinks = (line["id"] for line in made["lines"])
        split = {"register": register, "shares": {food: "200", drinks: "70"}, "basis": "Liste"}
        assert counter("split_cash_register", **split)["would_split"] == {
            "Speisen": "200",
            "Getränke": "70",
        }
        now = counter("split_cash_register", **split, dry_run=False)["cash_register"]
        assert now["missing"] is None
        assert now["can_confirm"] is False
        path = f"/organisation/cash-registers/{register}/confirm"
        body = {"version": now["version"]}
        answer = manager.refused("call_api", method="POST", path=path, body=body, dry_run=False)
        assert "403" in answer

        assert "404" in counter.refused(
            "delete_cash_register_part", register=register, part_id=str(fest.project.id)
        )
        part = {"register": register, "part_id": paid}
        assert counter("delete_cash_register_part", **part)["would_delete"]["text"] == "Eis"
        now = counter("delete_cash_register_part", **part, dry_run=False)["cash_register"]
        assert now["expenses"] == []


def test_manager_changes_and_deletes_but_does_not_reopen(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, fest: Festival
) -> None:
    """Values left out stay; closing locks, only a person opens again."""
    register = fest.register("Kasse", cash.LineValues("Speisen"))
    line = register.lines[0].id
    wanted = {"register": str(register.id)}
    with mcp_client(app, settings, db_session, idp) as client:
        manager, counter = (Assistant(client, idp, each) for each in (fest.manager, fest.counter))
        assert "403" in counter.refused("save_cash_register", **wanted, name="Bar")
        now = manager("save_cash_register", **wanted, name="Bar", dry_run=False)["cash_register"]
        assert (now["name"], now["lines"][0]["id"]) == ("Bar", str(line))
        assert [each["membership_id"] for each in now["people"]] == [str(fest.counter.id)]

        db_session.expire_all()
        fest.count(register)
        assert fest.confirm(register)
        assert "409" in manager.refused("delete_cash_register", **wanted)
        # Opening again is locked for the assistant (#1078), a person does it in Tutti
        reopen = {
            "path": f"/organisation/cash-registers/{register.id}/reopen",
            "body": {"reason": "Vertauscht"},
        }
        assert "KI-Assistenten" in manager.refused(
            "call_api", method="POST", **reopen, dry_run=False
        )
        db_session.expire_all()
        assert register.status == CashRegisterStatus.CLOSED
        cash.reopen(db_session, settings, register, "Vertauscht")
        db_session.commit()
        events = manager("list_history_events", object_type="cash_register", object_id=now["id"])
        assert "Vertauscht" in str(events)
        assert cash.result_of(register).counted == Decimal("500.00")
        assert manager("delete_cash_register", **wanted)["would_delete"]["name"] == "Bar"
        manager("delete_cash_register", **wanted, dry_run=False)
    assert db_session.scalar(select(func.count()).select_from(PlanningCashRegister)) == 0


def test_project_with_a_closed_register_stays(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, fest: Festival
) -> None:
    """The confirmations of two people do not go with the project; an open register does (#1124)."""
    register = fest.register()
    fest.count(register)
    assert fest.confirm(register)
    planner = member_with(db_session, fest.group, "Berta Beides", READ, WRITE, CASH)
    project = {"project_id": str(fest.project.id)}
    path = f"/organisation/projects/{fest.project.id}"
    with mcp_client(app, settings, db_session, idp) as client:
        assistant = Assistant(client, idp, planner)
        for text in (
            assistant.refused("delete_project", **project),
            assistant.refused("delete_project", **project, dry_run=False),
            assistant.refused("call_api", method="DELETE", path=path, dry_run=False),
        ):
            assert "403" in text and "KI-Assistenten" in text, text
        db_session.expire_all()
        assert register.status == CashRegisterStatus.CLOSED
        assert len(register.confirmations) == 2

        cash.reopen(db_session, settings, register, "Vertauscht")
        db_session.commit()
        assert assistant("delete_project", **project)["would_delete"]["name"] == "Sommerfest"
        assert assistant("delete_project", **project, dry_run=False)["written"]
    assert db_session.scalar(select(func.count()).select_from(PlanningProject)) == 0


def test_plan_to_delete_a_project_without_the_right_for_registers(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, fest: Festival
) -> None:
    """The plan says that registers are not checked; with a closed one the API refuses, without
    any the project goes."""
    register = fest.register()
    fest.count(register)
    assert fest.confirm(register)
    writer = member_with(db_session, fest.group, "Wilma Wort", READ, WRITE)
    planner = member_with(db_session, fest.group, "Berta Beides", READ, WRITE, CASH)
    project = {"project_id": str(fest.project.id)}
    with mcp_client(app, settings, db_session, idp) as client:
        assistant = Assistant(client, idp, writer)
        plan = assistant("delete_project", **project)
        assert plan["written"] is False
        [note] = plan["notes"]
        assert "nicht geprüft" in note and CASH in note
        # The plan must not tell that there is a register, nor its state
        assert "abgeschlossen" not in str(plan)
        assert "403" in assistant.refused("delete_project", **project, dry_run=False)

        db_session.delete(register)
        db_session.commit()
        assert Assistant(client, idp, planner)("delete_project", **project)["notes"] == []
        assert assistant("delete_project", **project, dry_run=False)["written"]


def test_refusal_of_the_plan_speaks_the_language_of_the_installation(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, fest: Festival
) -> None:
    """The dry run refuses with exactly the text of the API, in English too."""
    register = fest.register()
    fest.count(register)
    assert fest.confirm(register)
    planner = member_with(db_session, fest.group, "Berta Beides", READ, WRITE, CASH)
    project = {"project_id": str(fest.project.id)}
    english = settings.model_copy(update={"default_language": "en"})
    with mcp_client(app, english, db_session, idp) as client:
        assistant = Assistant(client, idp, planner)
        planned = assistant.refused("delete_project", **project)
        called = assistant.refused("delete_project", **project, dry_run=False)
    assert planned == called
    assert "Deleting a project with a closed cash register" in planned


def test_others_do_not_find_a_register(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, fest: Festival
) -> None:
    """A member who works at no register gets the 404 of the API."""
    register = fest.register()
    with mcp_client(app, settings, db_session, idp) as client:
        helper = Assistant(client, idp, fest.helper)
        assert helper("list_cash_registers")["count"] == 0
        assert "404" in helper.refused("get_cash_register", register=str(register.id))
