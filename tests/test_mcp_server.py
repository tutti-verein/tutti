# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP server (#378): tokens, rights from the environment and the tools.

The server is built around the test app (``build_server(..., api_app=app)``), so the tools call
the API inside the test transaction. Requests go through Starlette's test client to ``/mcp`` as
JSON-RPC; the transport is stateless, so ``tools/call`` needs no ``initialize`` first.
"""

import asyncio
import json
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from decimal import Decimal
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.testclient import TestClient

from tests.factories import make_group, make_inventory_item, make_score_set, make_user
from tests.test_account_deletion import make_account
from tutti.config import Settings
from tutti.groups.membership import users_without_membership
from tutti.groups.roles import standard_roles
from tutti.mcp_server import gateway as gateway_module
from tutti.mcp_server.clients import (
    ClientConfigError,
    McpClient,
    client_for_token,
    load_clients,
)
from tutti.mcp_server.gateway import (
    CURRENT_CLIENT,
    INTERNAL_BASE_URL,
    ApiGateway,
    GatewayError,
    ensure_service_users,
    install_overrides,
)
from tutti.mcp_server.server import build_server, mcp_settings
from tutti.models import (
    AccountState,
    InventoryMaintenance,
    Loan,
    ObjectEvent,
    ScoreSetStatus,
    Setlist,
    User,
)

TOKEN = "t" * 40
OTHER_TOKEN = "o" * 40
HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def client_config(
    name: str = "assistent",
    token: str = TOKEN,
    groups: frozenset[str] | None = None,
    permissions: frozenset[str] = frozenset({"noten.lesen"}),
) -> McpClient:
    """Builds a client as ``load_clients`` would.

    :param name: Client name.
    :param token: Bearer token.
    :param groups: Slugs, ``None`` for all groups.
    :param permissions: Permission keys.
    :return: The client.
    """
    return McpClient(name, token, groups, permissions, f"KI-Assistent {name}")


@contextmanager
def mcp_client(app: FastAPI, settings: Settings, db: Session, clients: list[McpClient]):
    """Starts the MCP app around the test app.

    :param app: Test app, its API runs in the test transaction.
    :param settings: Settings of the test.
    :param db: Session of the test transaction.
    :param clients: The configured clients.
    :return: Context manager yielding a test client of the MCP app.
    """

    @contextmanager
    def session() -> Iterator[Session]:
        """Hands out the test session without closing it.

        :return: Iterator yielding the session.
        """
        yield db

    app.state.session_factory = session
    mcp_app, _ = build_server(settings, clients, api_app=app)
    with TestClient(mcp_app) as test_client:
        yield test_client


def call_tool(
    test_client: TestClient, name: str, arguments: dict[str, Any], token: str = TOKEN
) -> dict[str, Any]:
    """Calls a tool over JSON-RPC.

    :param test_client: Client of the MCP app.
    :param name: Tool name.
    :param arguments: Arguments of the tool.
    :param token: Bearer token.
    :return: The ``result`` of the answer.
    """
    response = test_client.post(
        "/mcp",
        headers={**HEADERS, "Authorization": f"Bearer {token}"},
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["result"]


def payload(result: dict[str, Any]) -> Any:
    """Reads the JSON a tool returned.

    :param result: ``result`` of a successful tool call.
    :return: The parsed text content.
    """
    assert not result["isError"], result
    return json.loads(result["content"][0]["text"])


def test_request_without_token_is_refused(
    app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """Without a token the MCP endpoint answers 401 with a Bearer challenge."""
    with mcp_client(app, settings, db_session, [client_config()]) as test_client:
        response = test_client.post("/mcp", headers=HEADERS, json={})
    assert response.status_code == 401
    assert response.headers["www-authenticate"].startswith("Bearer")


def test_search_finds_score_sets_of_the_group(
    app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """A client with the read right finds the score sets of its group."""
    group = make_group(db_session, "beispielstadt", "Stadtkapelle Beispielstadt")
    make_score_set(db_session, group, "Marsch der Probe")
    with mcp_client(app, settings, db_session, [client_config()]) as test_client:
        result = call_tool(test_client, "search_score_sets", {"group": group.slug})
    titles = [item["piece"]["title"] for item in payload(result)["items"]]
    assert titles == ["Marsch der Probe"]


def test_group_outside_the_client_is_unknown(
    app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """A group the client is not configured for answers like an unknown group."""
    make_group(db_session, "beispielstadt")
    other = make_group(db_session, "musterhausen")
    client = client_config(groups=frozenset({"beispielstadt"}))
    with mcp_client(app, settings, db_session, [client]) as test_client:
        result = call_tool(test_client, "search_score_sets", {"group": other.slug})
    assert result["isError"]
    assert "nicht gefunden" in result["content"][0]["text"]


@pytest.mark.parametrize("token", [OTHER_TOKEN, "x"])
def test_wrong_token_is_refused(
    app: FastAPI, settings: Settings, db_session: Session, token: str
) -> None:
    """An unknown token gets 401, also a short one."""
    with mcp_client(app, settings, db_session, [client_config()]) as test_client:
        response = test_client.post(
            "/mcp", headers={**HEADERS, "Authorization": f"Bearer {token}"}, json={}
        )
    assert response.status_code == 401


ROLES = {"member": frozenset({"noten.lesen"}), "editor": frozenset({"noten.schreiben"})}
CATALOG = frozenset({"noten.lesen", "noten.schreiben", "inventar.lesen"})
EDITOR_PERMISSIONS = frozenset(standard_roles()["editor"][1])
NEW_SETLIST = {
    "method": "POST",
    "path": "/setlists",
    "body": {"name": "Konzert", "kind": "concert"},
}


def client_env(**overrides: str) -> dict[str, str]:
    """Builds an environment with the client ``assistent`` and changes single variables.

    :param overrides: Variables to set; keys starting with ``MCP_`` are taken as they are, the
        others (``TOKEN``, ``GROUPS``, ``RIGHTS``) belong to ``assistent``.
    :return: The environment mapping.
    """
    environ = {
        "MCP_CLIENTS": "assistent",
        "MCP_ASSISTENT_TOKEN": TOKEN,
        "MCP_ASSISTENT_GROUPS": "beispielstadt",
        "MCP_ASSISTENT_RIGHTS": "member",
    }
    for key, value in overrides.items():
        environ[key if key.startswith("MCP_") else f"MCP_ASSISTENT_{key}"] = value
    return environ


def load(environ: Mapping[str, str]) -> list[McpClient]:
    """Loads clients with the small role mapping and permission catalog of these tests.

    :param environ: Environment of the clients.
    :return: The clients.
    """
    return load_clients(environ, ROLES, CATALOG)


def test_load_clients_unites_roles_and_permissions() -> None:
    """Roles and single permissions of ``RIGHTS`` add up, the display name has a default."""
    clients = load(client_env(RIGHTS="member, editor, inventar.lesen", GROUPS="a, b"))

    assert len(clients) == 1
    client = clients[0]
    assert client.permissions == {"noten.lesen", "noten.schreiben", "inventar.lesen"}
    assert client.groups == {"a", "b"}
    assert client.display_name == "KI-Assistent assistent"
    assert client.subject == "mcp:assistent"


def test_load_clients_reads_several_clients_and_a_display_name() -> None:
    """Each name in ``MCP_CLIENTS`` reads its own variables, a dash becomes an underscore."""
    environ = client_env(
        MCP_CLIENTS="assistent, kasse-bot",
        MCP_KASSE_BOT_TOKEN=OTHER_TOKEN,
        MCP_KASSE_BOT_GROUPS="musterhausen",
        MCP_KASSE_BOT_RIGHTS="editor",
        MCP_KASSE_BOT_DISPLAY_NAME="Kassenhelfer",
    )

    clients = load(environ)

    assert [client.name for client in clients] == ["assistent", "kasse-bot"]
    assert clients[1].display_name == "Kassenhelfer"
    assert clients[1].permissions == {"noten.schreiben"}


def test_load_clients_star_means_every_group() -> None:
    """``*`` among the groups gives ``None``, so the client reaches every group."""
    client = load(client_env(GROUPS="beispielstadt, *"))[0]

    assert client.groups is None
    assert client.reaches("musterhausen")


@pytest.mark.parametrize(
    ("overrides", "needle"),
    [
        ({"MCP_CLIENTS": ""}, "MCP_CLIENTS"),
        ({"MCP_CLIENTS": "Assistent"}, "MCP_CLIENTS"),
        ({"MCP_CLIENTS": "a_b"}, "MCP_CLIENTS"),
        ({"MCP_CLIENTS": "assistent, assistent"}, "twice"),
        ({"TOKEN": ""}, "MCP_ASSISTENT_TOKEN"),
        ({"TOKEN": "kurz-und-geheim"}, "MCP_ASSISTENT_TOKEN"),
        ({"GROUPS": " , "}, "MCP_ASSISTENT_GROUPS"),
        ({"RIGHTS": ""}, "MCP_ASSISTENT_RIGHTS"),
        ({"RIGHTS": "member, zauberer"}, "zauberer"),
    ],
)
def test_load_clients_refuses_a_wrong_configuration(overrides: dict[str, str], needle: str) -> None:
    """A wrong configuration stops with a message that names the problem and never the token."""
    environ = client_env(**overrides)

    with pytest.raises(ClientConfigError) as error:
        load(environ)

    assert needle in str(error.value)
    for secret in (TOKEN, "kurz-und-geheim"):
        assert secret not in str(error.value)


def test_load_clients_refuses_the_same_token_twice() -> None:
    """Two clients with one token could not be told apart, so the start stops without the token."""
    environ = client_env(
        MCP_CLIENTS="assistent, zweiter",
        MCP_ZWEITER_TOKEN=TOKEN,
        MCP_ZWEITER_GROUPS="beispielstadt",
        MCP_ZWEITER_RIGHTS="member",
    )

    with pytest.raises(ClientConfigError) as error:
        load(environ)

    assert "MCP_ZWEITER_TOKEN" in str(error.value)
    assert TOKEN not in str(error.value)


def test_load_clients_compares_tokens_outside_ascii() -> None:
    """Tokens with umlauts are told apart instead of stopping the start with a TypeError."""
    environ = client_env(
        MCP_CLIENTS="assistent, zweiter",
        MCP_ASSISTENT_TOKEN="ä" * 40,
        MCP_ZWEITER_TOKEN="ö" * 40,
        MCP_ZWEITER_GROUPS="beispielstadt",
        MCP_ZWEITER_RIGHTS="member",
    )
    assert [client.name for client in load(environ)] == ["assistent", "zweiter"]

    with pytest.raises(ClientConfigError):
        load({**environ, "MCP_ZWEITER_TOKEN": "ä" * 40})


def test_gateway_gives_up_on_an_app_that_does_not_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The ASGI transport ignores the timeouts of httpx, so the gateway sets its own deadline."""
    slow = FastAPI()

    @slow.get("/api/v1/g/beispielstadt/slow")
    async def wait() -> dict[str, bool]:
        """Answers too late for the deadline of the test.

        :return: Never reached in time.
        """
        await asyncio.sleep(5)
        return {"done": True}

    monkeypatch.setattr(gateway_module, "API_TIMEOUT_SECONDS", 0.05)
    gateway = ApiGateway(slow)

    with pytest.raises(GatewayError, match="nicht innerhalb"):
        asyncio.run(gateway.call(client_config(), "GET", "/api/v1/g/beispielstadt/slow"))


def test_client_for_token_finds_the_owner_of_a_token() -> None:
    """A token finds its client; an unknown, empty or truncated token finds none."""
    first = client_config("erster", TOKEN)
    second = client_config("zweiter", OTHER_TOKEN)

    assert client_for_token([first, second], OTHER_TOKEN) is second
    assert client_for_token([first, second], TOKEN) is first
    assert client_for_token([first, second], "") is None
    assert client_for_token([first, second], TOKEN[:-1]) is None


def test_read_only_client_cannot_write(
    app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """A client with only the read right gets 403 for creating a setlist and for lending."""
    group = make_group(db_session, "beispielstadt")
    score_set = make_score_set(db_session, group, "Marsch der Probe")
    lend = {
        "kind": "noten.score_set",
        "object_id": str(score_set.id),
        "recipient": "Gast Beispiel",
    }
    with mcp_client(app, settings, db_session, [client_config()]) as test_client:
        created = call_tool(test_client, "call_api", NEW_SETLIST)
        lent = call_tool(test_client, "lend", {"data": lend})
    assert created["isError"]
    assert "403" in created["content"][0]["text"]
    assert lent["isError"]
    assert "403" in lent["content"][0]["text"]
    assert db_session.scalar(select(func.count()).select_from(Setlist)) == 0
    assert db_session.scalar(select(func.count()).select_from(Loan)) == 0


def test_editor_client_creates_a_setlist(
    app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """A client with the permissions of the editor role creates a setlist through ``call_api``."""
    make_group(db_session, "beispielstadt")
    client = client_config(permissions=EDITOR_PERMISSIONS)
    with mcp_client(app, settings, db_session, [client]) as test_client:
        created = call_tool(test_client, "call_api", NEW_SETLIST)
        listed = call_tool(test_client, "list_setlists", {})
    assert not created["isError"], created
    assert "Konzert" in json.dumps(payload(listed), ensure_ascii=False)
    assert db_session.scalar(select(Setlist.name)) == "Konzert"


def test_lending_is_recorded_under_the_service_user(
    app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """A loan made by a client is issued by its service user and the history names the client."""
    group = make_group(db_session, "beispielstadt")
    score_set = make_score_set(db_session, group, "Marsch der Probe")
    client = McpClient("assistent", TOKEN, None, EDITOR_PERMISSIONS, "Assistent Beispielstadt")
    lend = {
        "kind": "noten.score_set",
        "object_id": str(score_set.id),
        "recipient": "Gast Beispiel",
    }
    with mcp_client(app, settings, db_session, [client]) as test_client:
        result = call_tool(test_client, "lend", {"data": lend, "group": group.slug})
    assert not result["isError"], result
    service_user = db_session.scalar(select(User).where(User.oidc_subject == "mcp:assistent"))
    assert service_user is not None
    loan = db_session.scalars(select(Loan).where(Loan.object_id == score_set.id)).one()
    assert loan.recipient_name == "Gast Beispiel"
    assert loan.issued_by_id == service_user.id
    event = db_session.scalars(
        select(ObjectEvent).where(
            ObjectEvent.object_id == score_set.id, ObjectEvent.event == "loaned"
        )
    ).one()
    assert event.actor_name == "Assistent Beispielstadt"
    assert event.actor_id == service_user.id


def test_read_only_account_allows_reading_and_refuses_writing(
    app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """In a read-only account the client reads as usual and gets 403 with a hint for writing."""
    group = make_group(db_session, "beispielstadt")
    make_score_set(db_session, group, "Marsch der Probe")
    group.account.state = AccountState.READ_ONLY
    db_session.commit()
    client = client_config(permissions=EDITOR_PERMISSIONS)
    with mcp_client(app, settings, db_session, [client]) as test_client:
        read = call_tool(test_client, "search_score_sets", {})
        write = call_tool(test_client, "call_api", NEW_SETLIST)
    assert [item["piece"]["title"] for item in payload(read)["items"]] == ["Marsch der Probe"]
    assert write["isError"]
    assert "403" in write["content"][0]["text"]
    assert "nur lesbar" in write["content"][0]["text"]
    assert db_session.scalar(select(func.count()).select_from(Setlist)) == 0


def test_account_in_deletion_is_an_unknown_group(
    app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """A group of an account marked for deletion answers like an unknown group, also for ``*``."""
    account = make_account(db_session, "Konto Musterhausen", AccountState.DELETION)
    group = make_group(db_session, "musterhausen", account=account)
    client = client_config(groups=None)
    with mcp_client(app, settings, db_session, [client]) as test_client:
        result = call_tool(test_client, "search_score_sets", {"group": group.slug})
    assert result["isError"]
    assert "404" in result["content"][0]["text"]


def test_list_groups_names_only_the_groups_of_the_client(
    app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """A client lists its configured groups and its permissions, not other groups."""
    make_group(db_session, "beispielstadt", "Stadtkapelle Beispielstadt")
    make_group(db_session, "musterhausen", "Brassband Musterhausen")
    client = client_config(groups=frozenset({"beispielstadt"}))
    with mcp_client(app, settings, db_session, [client]) as test_client:
        listed = payload(call_tool(test_client, "list_groups", {}))
    assert [group["slug"] for group in listed["groups"]] == ["beispielstadt"]
    assert listed["permissions"] == ["noten.lesen"]


def test_list_groups_with_star_skips_accounts_in_deletion(
    app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """With ``*`` the client lists every group except those of an account in deletion."""
    make_group(db_session, "beispielstadt", "Stadtkapelle Beispielstadt")
    doomed = make_account(db_session, "Konto Musterhausen", AccountState.DELETION)
    make_group(db_session, "musterhausen", "Brassband Musterhausen", account=doomed)
    with mcp_client(app, settings, db_session, [client_config(groups=None)]) as test_client:
        listed = payload(call_tool(test_client, "list_groups", {}))
    assert [group["slug"] for group in listed["groups"]] == ["beispielstadt"]


def test_group_can_be_left_out_only_with_a_single_group(
    app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """Without a group argument the only reachable group is used; with two the tool asks."""
    group = make_group(db_session, "beispielstadt")
    make_score_set(db_session, group, "Marsch der Probe")
    make_group(db_session, "musterhausen")
    single = client_config("einzeln", TOKEN, frozenset({"beispielstadt"}))
    several = client_config("mehrere", OTHER_TOKEN, frozenset({"beispielstadt", "musterhausen"}))
    with mcp_client(app, settings, db_session, [single, several]) as test_client:
        found = call_tool(test_client, "search_score_sets", {})
        asked = call_tool(test_client, "search_score_sets", {}, token=OTHER_TOKEN)
    assert len(payload(found)["items"]) == 1
    assert asked["isError"]
    assert "Gruppe angeben" in asked["content"][0]["text"]


@pytest.mark.parametrize(
    ("path", "group"),
    [
        ("/../../me", "beispielstadt"),
        ("/scores/../../../me", "beispielstadt"),
        ("/scores?page=2", "beispielstadt"),
        ("/scores", "beispielstadt/../../me"),
        ("/scores", "musterhausen"),
        # Encoded: the transport would decode them behind the check
        ("/%2e%2e/%2e%2e/me", "beispielstadt"),
        ("/scores%2f..%2f..%2fme", "beispielstadt"),
        ("/scores", "beispielstadt%2f..%2fmusterhausen"),
        ("/./scores", "beispielstadt"),
    ],
)
def test_call_api_refuses_paths_outside_the_groups_of_the_client(
    app: FastAPI, settings: Settings, db_session: Session, path: str, group: str
) -> None:
    """Dot segments, a query in the path and a foreign group are refused before the API."""
    make_group(db_session, "beispielstadt")
    make_group(db_session, "musterhausen")
    client = client_config(groups=frozenset({"beispielstadt"}))
    with mcp_client(app, settings, db_session, [client]) as test_client:
        result = call_tool(test_client, "call_api", {"method": "GET", "path": path, "group": group})
    assert result["isError"]
    assert "Tutti antwortet" not in result["content"][0]["text"]


def test_routes_outside_a_group_stay_closed(
    app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """With the overrides installed ``/api/v1/me`` answers 404, a group route 401 without client."""
    make_group(db_session, "beispielstadt")
    ids = ensure_service_users(db_session, [client_config()])
    install_overrides(app, ids)

    async def ask() -> tuple[int, int, int]:
        """Sends three requests to the app, two as the client and one without.

        :return: Status of ``/me`` as client, of a group route as client and without client.
        """
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url=INTERNAL_BASE_URL
        ) as http:
            without = await http.get("/api/v1/g/beispielstadt/setlists")
            token = CURRENT_CLIENT.set(client_config())
            try:
                me = await http.get("/api/v1/me")
                group = await http.get("/api/v1/g/beispielstadt/setlists")
            finally:
                CURRENT_CLIENT.reset(token)
        return me.status_code, group.status_code, without.status_code

    assert asyncio.run(ask()) == (404, 200, 401)


def test_describe_api_lists_only_routes_below_a_group(
    app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """``describe_api`` shows operations below ``/api/v1/g/{slug}`` and no others."""
    make_group(db_session, "beispielstadt")
    with mcp_client(app, settings, db_session, [client_config()]) as test_client:
        described = payload(call_tool(test_client, "describe_api", {}))
    paths = {operation["path"] for operation in described["operations"]}
    assert paths
    assert all(path.startswith("/api/v1/g/{slug}") for path in paths)
    assert "/api/v1/me" not in paths


def test_describe_api_filters_and_includes_body_schemas(
    app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """The text filter narrows the routes and the schema of a body comes with its models."""
    make_group(db_session, "beispielstadt")
    with mcp_client(app, settings, db_session, [client_config()]) as test_client:
        everything = payload(call_tool(test_client, "describe_api", {}))
        filtered = payload(call_tool(test_client, "describe_api", {"text": "setlists"}))
    assert 0 < len(filtered["operations"]) < len(everything["operations"])
    assert all("setlists" in operation["path"] for operation in filtered["operations"])
    assert "SetlistInput" in filtered["schemas"]
    assert "name" in filtered["schemas"]["SetlistInput"]["properties"]
    assert "SetlistInput" in {operation["body"] for operation in filtered["operations"]}


def test_health_answers_without_a_token(
    app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """The health check needs no token and reports a reachable database."""
    with mcp_client(app, settings, db_session, [client_config()]) as test_client:
        response = test_client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_service_users_are_created_once_and_renamed(db_session: Session) -> None:
    """Calling ``ensure_service_users`` again keeps the user and takes over a new display name."""
    first = ensure_service_users(db_session, [client_config("assistent")])
    again = ensure_service_users(db_session, [client_config("assistent")])
    renamed = ensure_service_users(
        db_session,
        [McpClient("assistent", TOKEN, None, frozenset({"noten.lesen"}), "Neuer Name")],
    )

    assert first == again == renamed
    users = db_session.scalars(select(User).where(User.oidc_subject == "mcp:assistent")).all()
    assert [(user.display_name, user.email, user.is_admin) for user in users] == [
        ("Neuer Name", None, False)
    ]


def test_service_users_are_not_offered_as_new_members(db_session: Session) -> None:
    """``users_without_membership`` lists waiting users but never a service user."""
    group = make_group(db_session, "beispielstadt")
    make_user(db_session, "Wartet")
    ensure_service_users(db_session, [client_config("assistent")])

    names = {user.display_name for user in users_without_membership(db_session, group)}

    assert "Wartet" in names
    assert "KI-Assistent assistent" not in names


def test_inventory_search_finds_an_item_of_the_group(
    app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """A client with the inventory read right finds an item in a group with the module on."""
    group = make_group(db_session, "beispielstadt")
    group.enabled_modules = [*group.enabled_modules, "inventar"]
    db_session.commit()
    make_inventory_item(db_session, group, "Tuba Beispielstadt")
    client = client_config(permissions=frozenset({"inventar.lesen"}))
    with mcp_client(app, settings, db_session, [client]) as test_client:
        result = call_tool(test_client, "search_inventory", {"query": "Tuba"})
    assert [item["name"] for item in payload(result)["items"]] == ["Tuba Beispielstadt"]


def test_record_maintenance_needs_the_write_right_and_stores_the_record(
    app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """Maintenance is refused with only the read right and stored with the write right."""
    group = make_group(db_session, "beispielstadt")
    group.enabled_modules = [*group.enabled_modules, "inventar"]
    db_session.commit()
    item = make_inventory_item(db_session, group, "Tuba Beispielstadt")
    arguments = {
        "item_id": str(item.id),
        "data": {"kind": "repair", "description": "Ventile gefettet"},
    }
    reader = client_config("leser", TOKEN, permissions=frozenset({"inventar.lesen"}))
    writer = client_config(
        "schreiber", OTHER_TOKEN, permissions=frozenset({"inventar.lesen", "inventar.schreiben"})
    )
    with mcp_client(app, settings, db_session, [reader, writer]) as test_client:
        refused = call_tool(test_client, "record_maintenance", arguments)
        assert db_session.scalar(select(func.count()).select_from(InventoryMaintenance)) == 0
        stored = call_tool(test_client, "record_maintenance", arguments, token=OTHER_TOKEN)
    assert refused["isError"]
    assert "403" in refused["content"][0]["text"]
    assert not stored["isError"], stored
    record = db_session.scalars(select(InventoryMaintenance)).one()
    assert (record.item_id, record.description) == (item.id, "Ventile gefettet")


SCORE_WRITER_PERMISSIONS = frozenset({"noten.lesen", "noten.schreiben"})


def rpc(test_client: TestClient, method: str, params: dict[str, Any]) -> dict[str, Any]:
    """Sends a JSON-RPC request to ``/mcp`` that is not a tool call.

    :param test_client: Client of the MCP app.
    :param method: JSON-RPC method, e.g. ``prompts/get``.
    :param params: Parameters of the request.
    :return: The ``result`` of the answer.
    """
    response = test_client.post(
        "/mcp",
        headers={**HEADERS, "Authorization": f"Bearer {TOKEN}"},
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
    )
    assert response.status_code == 200, response.text
    return response.json()["result"]


def test_update_score_set_changes_only_the_given_fields(
    app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """Passed fields are stored, empty text clears, everything else incl. purchase data stays."""
    group = make_group(db_session, "beispielstadt")
    score_set = make_score_set(
        db_session,
        group,
        "Marsch der Probe",
        composer="Erika Muster",
        arranger="Max Beispiel",
        archive_number="A-17",
    )
    score_set.piece.tags = ["Marsch", "Konzert"]
    # Without a lineup the status is stored, not calculated, and has to survive the PUT
    score_set.status = ScoreSetStatus.INCOMPLETE
    score_set.storage_location = "Schrank 2"
    score_set.purchase_shop = "Notenhaus Musterhausen"
    score_set.purchase_cost = Decimal("42.50")
    db_session.commit()
    client = client_config(permissions=SCORE_WRITER_PERMISSIONS)
    arguments = {
        "score_set_id": str(score_set.id),
        "group": group.slug,
        "gema_work_number": "1234567-001",
        "duration_seconds": 270,
        "arranger": "",
    }
    with mcp_client(app, settings, db_session, [client]) as test_client:
        result = call_tool(test_client, "update_score_set", arguments)
    assert not result["isError"], result
    db_session.refresh(score_set)
    piece = score_set.piece
    assert (piece.gema_work_number, piece.duration_seconds) == ("1234567-001", 270)
    assert piece.arranger is None
    assert (piece.title, piece.composer) == ("Marsch der Probe", "Erika Muster")
    assert piece.tags == ["Marsch", "Konzert"]
    assert score_set.archive_number == "A-17"
    assert (score_set.status, score_set.storage_location) == (
        ScoreSetStatus.INCOMPLETE,
        "Schrank 2",
    )
    assert score_set.purchase_shop == "Notenhaus Musterhausen"
    assert score_set.purchase_cost == Decimal("42.50")


def test_update_score_set_needs_the_write_right(
    app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """A client with only the read right gets 403 and the score set stays as it was."""
    group = make_group(db_session, "beispielstadt")
    score_set = make_score_set(db_session, group, "Marsch der Probe")
    arguments = {"score_set_id": str(score_set.id), "duration_seconds": 270}
    with mcp_client(app, settings, db_session, [client_config()]) as test_client:
        result = call_tool(test_client, "update_score_set", arguments)
    assert result["isError"]
    assert "403" in result["content"][0]["text"]
    db_session.refresh(score_set)
    assert score_set.piece.duration_seconds is None


def test_update_score_set_without_fields_is_refused(
    app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """Calling the tool without any field answers an error and changes nothing."""
    group = make_group(db_session, "beispielstadt")
    score_set = make_score_set(db_session, group, "Marsch der Probe", composer="Erika Muster")
    client = client_config(permissions=SCORE_WRITER_PERMISSIONS)
    with mcp_client(app, settings, db_session, [client]) as test_client:
        result = call_tool(test_client, "update_score_set", {"score_set_id": str(score_set.id)})
    assert result["isError"]
    assert "Keine Änderung angegeben." in result["content"][0]["text"]
    db_session.refresh(score_set)
    assert score_set.piece.composer == "Erika Muster"


def test_update_score_set_of_a_group_outside_the_client_is_unknown(
    app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """A score set in a group the client does not reach answers as unknown, nothing changes."""
    make_group(db_session, "beispielstadt")
    other = make_group(db_session, "musterhausen")
    score_set = make_score_set(db_session, other, "Marsch der Probe")
    client = client_config(
        groups=frozenset({"beispielstadt"}), permissions=SCORE_WRITER_PERMISSIONS
    )
    arguments = {"score_set_id": str(score_set.id), "group": other.slug, "duration_seconds": 270}
    with mcp_client(app, settings, db_session, [client]) as test_client:
        result = call_tool(test_client, "update_score_set", arguments)
    assert result["isError"]
    assert "nicht gefunden" in result["content"][0]["text"]
    db_session.refresh(score_set)
    assert score_set.piece.duration_seconds is None


def test_tools_list_contains_update_score_set(
    app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """``tools/list`` offers ``update_score_set``."""
    with mcp_client(app, settings, db_session, [client_config()]) as test_client:
        result = rpc(test_client, "tools/list", {})
    assert "update_score_set" in [tool["name"] for tool in result["tools"]]


def test_research_prompt_is_listed_and_names_the_tools(
    app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """The prompt ``research_score_set`` is listed and its text points to the tools and GEMA."""
    score_set_id = "6f1c1d2e-0000-4000-8000-000000000001"
    with mcp_client(app, settings, db_session, [client_config()]) as test_client:
        listed = rpc(test_client, "prompts/list", {})
        prompt = rpc(
            test_client,
            "prompts/get",
            {
                "name": "research_score_set",
                "arguments": {"score_set": score_set_id, "group": "beispielstadt"},
            },
        )
    assert "research_score_set" in [item["name"] for item in listed["prompts"]]
    text = "\n".join(message["content"]["text"] for message in prompt["messages"])
    for needle in ("update_score_set", "get_score_set", "online.gema.de", score_set_id):
        assert needle in text
    assert "beispielstadt" in text


@pytest.fixture
def app_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    """Sets the required variables of the app, without a local .env file in the way.

    :param monkeypatch: pytest fixture for the environment.
    :param tmp_path: Empty directory, used as working directory and data directory.
    """
    monkeypatch.chdir(tmp_path)
    for name, value in {
        "DATABASE_URL": "postgresql+psycopg://tutti@localhost/tutti",
        "SECRET_KEY": "test-secret-key",
        "DATA_DIR": str(tmp_path),
        "OIDC_ISSUER": "http://idp.test",
        "OIDC_CLIENT_ID": "tutti",
    }.items():
        monkeypatch.setenv(name, value)


@pytest.mark.usefixtures("app_environment")
def test_mcp_starts_without_the_client_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    """The app needs OIDC_CLIENT_SECRET, the MCP server starts without it."""
    monkeypatch.delenv("OIDC_CLIENT_SECRET", raising=False)

    with pytest.raises(ValueError, match="oidc_client_secret"):
        Settings()
    assert mcp_settings().oidc_client_secret.get_secret_value() == ""


@pytest.mark.usefixtures("app_environment")
def test_mcp_drops_a_client_secret_that_is_set(monkeypatch: pytest.MonkeyPatch) -> None:
    """A client secret in the environment does not reach the settings of the MCP server."""
    monkeypatch.setenv("OIDC_CLIENT_SECRET", "secret-of-the-web-login")

    assert mcp_settings().oidc_client_secret.get_secret_value() == ""
