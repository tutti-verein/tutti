# SPDX-License-Identifier: AGPL-3.0-or-later
"""The tool list of the MCP server holds only what a member can use (#1079)."""

import re
from typing import Any

import pytest
from fastapi import FastAPI
from mcp.server.mcpserver import MCPServer
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import make_group
from tests.test_mcp_api_coverage import COVERED
from tests.test_mcp_server import (  # noqa: F401 - fixture of the fake provider
    all_tools,
    call_tool,
    idp,
    mcp_client,
    member,
    payload,
    rpc,
    token,
)
from tutti.config import Settings
from tutti.mcp_server import tools as mcp_tools
from tutti.mcp_server.gateway import ApiGateway, GatewayError
from tutti.mcp_server.visibility import RIGHT_TOOLS, SHARED_TOOLS, is_open, visible_tools
from tutti.models import Role
from tutti.modules import MODULES

PREFIX = "/api/v1/g/{slug}"


def names_of(tools: list[dict[str, Any]]) -> set[str]:
    """Reads the names of listed tools."""
    return {tool["name"] for tool in tools}


def test_a_member_sees_the_tools_of_their_modules(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,  # noqa: F811
) -> None:
    """Notes only: no books, no meetings, but the general tools; everything can still be called."""
    group = make_group(db_session, "beispielstadt")
    group.enabled_modules = ["noten", "mitglieder"]
    member(db_session, group, Role.MEMBER)
    with mcp_client(app, settings, db_session, idp) as client:
        listed = names_of(rpc(client, token(idp), "tools/list", {})["tools"])
        every = names_of(all_tools(client, db_session, idp))
        hidden = call_tool(client, token(idp), "list_bylaws", {})

    assert {"list_groups", "list_my_tasks", "call_api", "search_score_sets"} <= listed
    assert {"suggest_values", "list_label_layouts", "get_my_register_entry"} <= listed
    closed = {"list_bylaws", "search_inventory", "get_register_person", "erase_register_person"}
    assert not closed & listed
    # One tells the group of a purchase about its booking, also without the books; the other is
    # for owners of an account, whatever their groups have on (#1390)
    assert {name for name in listed if "accounting" in name} == {
        "get_accounting_status",
        "list_accounting_books",
    }
    assert len(listed) < len(every) / 3
    # Hiding is no refusal: the API answers, here because the group has the module off
    assert hidden["isError"] and "404" in hidden["content"][0]["text"]


def test_someone_without_a_group_sees_the_general_tools(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,  # noqa: F811
) -> None:
    """The first call is ``list_groups``, it tells that there is none."""
    with mcp_client(app, settings, db_session, idp) as client:
        listed = names_of(rpc(client, token(idp), "tools/list", {})["tools"])
        groups = payload(call_tool(client, token(idp), "list_groups", {}))["groups"]

    assert groups == [] and "list_groups" in listed
    assert "search_score_sets" not in listed


def test_another_right_of_the_module_opens_its_own_tools() -> None:
    """Who only checks expenses gets those tools, not the whole books."""
    modules = {
        name: "buchhaltung"
        for name in ("approve_accounting_expense", "list_my_expenses", "get_accounting_journal")
    }

    def seen(*rights: str) -> set[str]:
        """Lists the tools for the rights given."""
        groups = [{"modules": [{"key": "buchhaltung"}], "permissions": list(rights)}]
        return visible_tools(modules, modules, groups)

    assert seen() == {"list_my_expenses"}
    assert seen("buchhaltung.auslagen") == {"list_my_expenses", "approve_accounting_expense"}
    assert seen("buchhaltung.lesen") == set(modules)
    assert visible_tools(modules, modules, []) == set()


def test_routes_without_the_read_permission_keep_their_tools() -> None:
    """A tool of a personal route may not vanish for somebody who can use it."""
    general = {"add_history_correction", "list_history_events"}
    missing = {
        tool
        for module in MODULES
        if module.load_personal_api_routers
        for router in module.load_personal_api_routers()
        for route in router.routes
        for method in route.methods
        if (tool := COVERED.get(f"{method} {route.path.removeprefix(PREFIX)}"))
        and not is_open(tool)
    }

    assert missing - general == RIGHT_TOOLS


def route_of(method: str, path: str) -> str:
    """Names a route without the names and types of its parameters."""
    return f"{method} {re.sub(r'{[^}]*}', '{}', path.removeprefix(PREFIX))}"


def test_tools_of_a_module_call_routes_of_that_module(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Loans and shops of the core serve several modules, so no module may hide their tools."""
    noted: list[dict[str, str]] = []
    monkeypatch.setattr(
        mcp_tools, "tool_visibility", lambda modules, groups_of: noted.append(modules)
    )
    mcp_tools.register_tools(MCPServer("test"), ApiGateway(app))
    modules = noted[0]

    routes = {
        (module.key, route_of(method, route.path))
        for module in MODULES
        for load in (module.load_api_routers, module.load_personal_api_routers)
        if load
        for router in load()
        for route in router.routes
        for method in route.methods
    }
    called: dict[str, set[str]] = {}
    for operation, tool in COVERED.items():
        called.setdefault(tool, set()).add(route_of(*operation.split(" ", 1)))
    foreign = {
        tool
        for tool, module in modules.items()
        if tool in called and not any((module, route) in routes for route in called[tool])
    }

    assert foreign == set()
    assert not SHARED_TOOLS & set(modules)


def test_loans_of_sheet_music_do_not_need_the_inventory(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,  # noqa: F811
) -> None:
    """A Notenwart in a group without the inventory still gets the tools for loans and shops."""
    group = make_group(db_session, "beispielstadt")
    group.enabled_modules = ["noten"]
    member(db_session, group, Role.MEMBER, extra_roles=("editor",))
    with mcp_client(app, settings, db_session, idp) as client:
        listed = names_of(rpc(client, token(idp), "tools/list", {})["tools"])

    assert {"get_loan", "batch_loan", "write_off_loan", "set_shops", "set_loan_terms"} <= listed
    assert "search_inventory" not in listed


def test_the_import_needs_its_right() -> None:
    """The import has no read permission, its right decides (role "Notenwart")."""
    modules = {"list_imports": "import"}

    def seen(*rights: str) -> set[str]:
        """Lists the tools for the rights given."""
        groups = [{"modules": [{"key": "import"}], "permissions": list(rights)}]
        return visible_tools(modules, modules, groups)

    assert seen("noten.lesen") == set()
    assert seen("import.verwenden") == {"list_imports"}


def test_the_whole_list_comes_when_the_groups_are_unknown(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A slow or failing API costs the shortening, not the tools."""

    async def fails(self: ApiGateway, user: object) -> None:
        """Stands for an API that does not answer."""
        raise GatewayError("keine Antwort")

    with mcp_client(app, settings, db_session, idp) as client:
        every = names_of(all_tools(client, db_session, idp))
        monkeypatch.setattr(ApiGateway, "me", fails)
        listed = names_of(rpc(client, token(idp), "tools/list", {})["tools"])

    assert listed == every
