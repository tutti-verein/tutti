# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP server (#378, #457): OAuth2 tokens of the members and the tools.

The server is built around the test app (``build_server(..., api_app=app)``), so the tools call
the API inside the test transaction. Tokens come from the fake identity provider of the API tests
(``FakeIdp``), issued for the audience of the MCP server. Requests go through Starlette's test
client to ``/mcp`` as JSON-RPC; the transport is stateless, so ``tools/call`` needs no
``initialize`` first.
"""

import asyncio
import json
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from starlette.testclient import TestClient

from tests.api_helpers import FakeIdp, use_fake_idp
from tests.factories import add_member, make_group, make_inventory_item, make_score_set
from tests.test_account_deletion import make_account
from tutti.config import Settings
from tutti.mcp_server import gateway as gateway_module
from tutti.mcp_server import server as server_module
from tutti.mcp_server.gateway import (
    CURRENT_USER,
    INTERNAL_BASE_URL,
    ApiGateway,
    GatewayError,
    McpUser,
    install_overrides,
)
from tutti.mcp_server.server import McpConfigError, build_server, mcp_settings, metadata_url
from tutti.models import (
    AccountState,
    Group,
    InventoryMaintenance,
    Loan,
    Membership,
    ObjectEvent,
    Role,
    ScoreSetStatus,
    Setlist,
    User,
)

MCP_AUDIENCE = "tutti-mcp"
PUBLIC_URL = "https://tutti.example/mcp"
SUBJECT = "sub-mitglied"
OTHER_SUBJECT = "sub-zweites-mitglied"
HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
NEW_SETLIST = {
    "method": "POST",
    "path": "/setlists",
    "group": "beispielstadt",
    "body": {"name": "Konzert", "kind": "concert"},
}


@pytest.fixture
def idp() -> FakeIdp:
    """Fake identity provider that signs the access tokens of the tests.

    :return: The provider.
    """
    return FakeIdp()


def token(idp: FakeIdp, subject: str = SUBJECT, **claims: Any) -> str:
    """Signs an access token for the MCP server.

    :param idp: The fake provider.
    :param subject: Subject of the member.
    :param claims: Further claims that replace the defaults.
    :return: Compact JWT with the audience of the MCP server.
    """
    return idp.token(aud=MCP_AUDIENCE, sub=subject, name=f"Mitglied {subject}", **claims)


def member(
    db: Session,
    group: Group,
    role: Role = Role.MEMBER,
    *,
    subject: str = SUBJECT,
    extra_roles: tuple[str, ...] | None = None,
) -> Membership:
    """Makes the user of a subject a member of a group, as the app would.

    :param db: Database session, committed at the end.
    :param group: Group to join.
    :param role: Level in the group.
    :param subject: Subject of the tokens of this member.
    :param extra_roles: Further standard roles, see ``add_member``.
    :return: The membership.
    """
    user = db.scalar(select(User).where(User.oidc_subject == subject))
    if user is None:
        user = User(oidc_subject=subject, display_name=f"Mitglied {subject}")
        db.add(user)
        db.commit()
    return add_member(db, group, user, role, extra_roles=extra_roles)


@contextmanager
def mcp_client(app: FastAPI, settings: Settings, db: Session, idp: FakeIdp) -> Iterator[TestClient]:
    """Starts the MCP app around the test app, with the API taking the tokens of the MCP server.

    :param app: Test app, its API runs in the test transaction.
    :param settings: Settings of the test.
    :param db: Session of the test transaction.
    :param idp: Fake provider that answers the token verifier.
    :return: Context manager yielding a test client of the MCP app.
    """

    @contextmanager
    def session() -> Iterator[Session]:
        """Hands out the test session without closing it.

        :return: Iterator yielding the session.
        """
        yield db

    mcp = settings.model_copy(
        update={
            "oidc_api_audience": MCP_AUDIENCE,
            "oidc_api_scopes": ["openid", "profile", "groups"],
            "mcp_public_url": PUBLIC_URL,
        }
    )
    app.state.settings = mcp
    use_fake_idp(app, mcp, idp)
    app.state.session_factory = session
    mcp_app, _ = build_server(mcp, api_app=app)
    with TestClient(mcp_app) as test_client:
        yield test_client


def call_tool(
    test_client: TestClient, bearer: str, name: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    """Calls a tool over JSON-RPC.

    :param test_client: Client of the MCP app.
    :param bearer: Access token of the member.
    :param name: Tool name.
    :param arguments: Arguments of the tool.
    :return: The ``result`` of the answer.
    """
    response = test_client.post(
        "/mcp",
        headers={**HEADERS, "Authorization": f"Bearer {bearer}"},
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["result"]


def rpc(test_client: TestClient, bearer: str, method: str, params: dict[str, Any]) -> Any:
    """Sends a JSON-RPC request to ``/mcp`` that is not a tool call.

    :param test_client: Client of the MCP app.
    :param bearer: Access token of the member.
    :param method: JSON-RPC method, e.g. ``prompts/get``.
    :param params: Parameters of the request.
    :return: The ``result`` of the answer.
    """
    response = test_client.post(
        "/mcp",
        headers={**HEADERS, "Authorization": f"Bearer {bearer}"},
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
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


def error_text(result: dict[str, Any]) -> str:
    """Reads the message of a refused tool call.

    :param result: ``result`` of a tool call that failed.
    :return: The text of the error.
    """
    assert result["isError"], result
    return str(result["content"][0]["text"])


# --- Authentication ---------------------------------------------------------------------------


def test_request_without_token_points_to_the_metadata(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Without a token the answer is 401 with a challenge that names the metadata, no error."""
    with mcp_client(app, settings, db_session, idp) as test_client:
        response = test_client.post("/mcp", headers=HEADERS, json={})
    assert response.status_code == 401
    challenge = response.headers["www-authenticate"]
    assert challenge == (
        'Bearer resource_metadata="https://tutti.example/.well-known/oauth-protected-resource/mcp"'
    )


@pytest.mark.parametrize(
    "claims",
    [
        # Token of the native app: another audience
        {"aud": "tutti-api"},
        {"exp": 1},
        {"iss": "http://other-idp.test"},
    ],
)
def test_token_that_does_not_pass_is_refused(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, claims: dict[str, Any]
) -> None:
    """A token for another audience, an expired one or one of another issuer gets 401."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group)
    refused = idp.token(**{"sub": SUBJECT, "aud": MCP_AUDIENCE, **claims})
    with mcp_client(app, settings, db_session, idp) as test_client:
        response = test_client.post(
            "/mcp", headers={**HEADERS, "Authorization": f"Bearer {refused}"}, json={}
        )
    assert response.status_code == 401
    assert response.headers["www-authenticate"].startswith('Bearer error="invalid_token"')
    assert "resource_metadata=" in response.headers["www-authenticate"]


def test_token_without_admission_is_refused(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """``OIDC_REQUIRED_GROUPS`` applies to the MCP server as to the API."""
    settings = settings.model_copy(update={"oidc_required_groups": ["tutti-mitglieder"]})
    with mcp_client(app, settings, db_session, idp) as test_client:
        refused = test_client.post(
            "/mcp",
            headers={**HEADERS, "Authorization": f"Bearer {token(idp, groups=['andere'])}"},
            json={},
        )
        admitted = rpc(test_client, token(idp, groups=["tutti-mitglieder"]), "tools/list", {})
    assert refused.status_code == 401
    assert admitted["tools"]


def test_metadata_names_resource_provider_and_scopes(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The protected resource metadata answers without a token, also below the resource path."""
    with mcp_client(app, settings, db_session, idp) as test_client:
        plain = test_client.get("/.well-known/oauth-protected-resource")
        below = test_client.get("/.well-known/oauth-protected-resource/mcp")
    assert plain.status_code == below.status_code == 200
    assert plain.json() == below.json()
    assert plain.json()["resource"] == PUBLIC_URL
    assert plain.json()["authorization_servers"] == ["http://idp.test"]
    assert plain.json()["scopes_supported"] == ["openid", "profile", "groups"]
    assert plain.json()["bearer_methods_supported"] == ["header"]


def test_metadata_url_follows_the_path_of_the_resource() -> None:
    """RFC 9728: the well-known part goes between host and path of the resource."""
    assert metadata_url("https://tutti.example/mcp") == (
        "https://tutti.example/.well-known/oauth-protected-resource/mcp"
    )
    assert metadata_url("https://gateway.example/tutti/mcp/") == (
        "https://gateway.example/.well-known/oauth-protected-resource/tutti/mcp"
    )


def test_health_answers_without_a_token(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The health check needs no token and reports a reachable database."""
    with mcp_client(app, settings, db_session, idp) as test_client:
        response = test_client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_first_token_creates_the_user_without_a_group(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A member who never logged in is created like at an API login, and sees no group."""
    make_group(db_session, "beispielstadt")
    with mcp_client(app, settings, db_session, idp) as test_client:
        listed = payload(call_tool(test_client, token(idp, "sub-neu"), "list_groups", {}))
    assert listed["groups"] == []
    user = db_session.scalar(select(User).where(User.oidc_subject == "sub-neu"))
    assert user is not None
    memberships = select(func.count()).select_from(Membership).where(Membership.user_id == user.id)
    assert db_session.scalar(memberships) == 0


# --- Rights of the member ---------------------------------------------------------------------


def test_member_finds_the_score_sets_of_their_group(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A member with the read right finds the score sets of their group."""
    group = make_group(db_session, "beispielstadt", "Stadtkapelle Beispielstadt")
    member(db_session, group)
    make_score_set(db_session, group, "Marsch der Probe")
    with mcp_client(app, settings, db_session, idp) as test_client:
        result = call_tool(test_client, token(idp), "search_score_sets", {"group": group.slug})
    assert [item["piece"]["title"] for item in payload(result)["items"]] == ["Marsch der Probe"]


def test_group_without_membership_is_unknown(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A group the member does not belong to answers 404 like an unknown group."""
    group = make_group(db_session, "beispielstadt")
    other = make_group(db_session, "musterhausen")
    member(db_session, group)
    make_score_set(db_session, other, "Fremder Marsch")
    with mcp_client(app, settings, db_session, idp) as test_client:
        result = call_tool(test_client, token(idp), "search_score_sets", {"group": other.slug})
    assert "404" in error_text(result)


def test_member_without_the_right_cannot_write(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A member with only the read right gets 403 for creating a setlist and for lending."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group)
    score_set = make_score_set(db_session, group, "Marsch der Probe")
    lend = {"kind": "noten.score_set", "object_id": str(score_set.id), "recipient": "Gast"}
    with mcp_client(app, settings, db_session, idp) as test_client:
        created = call_tool(test_client, token(idp), "call_api", NEW_SETLIST)
        lent = call_tool(test_client, token(idp), "lend", {"data": lend})
    assert "403" in error_text(created)
    assert "403" in error_text(lent)
    assert db_session.scalar(select(func.count()).select_from(Setlist)) == 0
    assert db_session.scalar(select(func.count()).select_from(Loan)) == 0


def test_editor_creates_a_setlist(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A Notenwart creates a setlist through ``call_api`` and finds it with ``list_setlists``."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    with mcp_client(app, settings, db_session, idp) as test_client:
        created = call_tool(test_client, token(idp), "call_api", NEW_SETLIST)
        listed = call_tool(test_client, token(idp), "list_setlists", {})
    assert not created["isError"], created
    assert "Konzert" in json.dumps(payload(listed), ensure_ascii=False)
    assert db_session.scalar(select(Setlist.name)) == "Konzert"


def test_lending_is_recorded_under_the_member(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A loan made through the MCP server is issued by the member, the history names them."""
    group = make_group(db_session, "beispielstadt")
    membership = member(db_session, group, Role.EDITOR, extra_roles=())
    score_set = make_score_set(db_session, group, "Marsch der Probe")
    lend = {"kind": "noten.score_set", "object_id": str(score_set.id), "recipient": "Gast"}
    with mcp_client(app, settings, db_session, idp) as test_client:
        result = call_tool(test_client, token(idp), "lend", {"data": lend, "group": group.slug})
    assert not result["isError"], result
    loan = db_session.scalars(select(Loan).where(Loan.object_id == score_set.id)).one()
    assert loan.issued_by_id == membership.user_id
    event = db_session.scalars(
        select(ObjectEvent).where(
            ObjectEvent.object_id == score_set.id, ObjectEvent.event == "loaned"
        )
    ).one()
    assert event.actor_id == membership.user_id
    assert event.actor_name == f"Mitglied {SUBJECT}"
    assert (
        db_session.scalar(
            select(func.count()).select_from(User).where(User.oidc_subject.like("mcp:%"))
        )
        == 0
    )


def test_right_taken_away_in_the_app_applies_at_the_next_call(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Rights come from the database of the app, so a removed membership counts at once."""
    group = make_group(db_session, "beispielstadt")
    membership = member(db_session, group)
    make_score_set(db_session, group, "Marsch der Probe")
    with mcp_client(app, settings, db_session, idp) as test_client:
        before = call_tool(test_client, token(idp), "search_score_sets", {"group": group.slug})
        db_session.delete(membership)
        db_session.commit()
        after = call_tool(test_client, token(idp), "search_score_sets", {"group": group.slug})
    assert len(payload(before)["items"]) == 1
    assert "404" in error_text(after)


def test_read_only_account_allows_reading_and_refuses_writing(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """In a read-only account the member reads as usual and gets 403 with a hint for writing."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    make_score_set(db_session, group, "Marsch der Probe")
    group.account.state = AccountState.READ_ONLY
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as test_client:
        read = call_tool(test_client, token(idp), "search_score_sets", {})
        write = call_tool(test_client, token(idp), "call_api", NEW_SETLIST)
    assert [item["piece"]["title"] for item in payload(read)["items"]] == ["Marsch der Probe"]
    assert "403" in error_text(write)
    assert "nur lesbar" in error_text(write)


def test_account_in_deletion_is_an_unknown_group(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A group of an account marked for deletion answers like an unknown group."""
    account = make_account(db_session, "Konto Musterhausen", AccountState.DELETION)
    group = make_group(db_session, "musterhausen", account=account)
    member(db_session, group)
    with mcp_client(app, settings, db_session, idp) as test_client:
        result = call_tool(test_client, token(idp), "search_score_sets", {"group": group.slug})
    assert "404" in error_text(result)


def test_list_groups_names_the_groups_and_rights_of_the_member(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """``list_groups`` shows the member's groups with roles and permissions, no other group."""
    beispielstadt = make_group(db_session, "beispielstadt", "Stadtkapelle Beispielstadt")
    musterhausen = make_group(db_session, "musterhausen", "Brassband Musterhausen")
    make_group(db_session, "fremd", "Fremde Gruppe")
    member(db_session, beispielstadt)
    member(db_session, musterhausen, Role.EDITOR, extra_roles=())
    with mcp_client(app, settings, db_session, idp) as test_client:
        listed = payload(call_tool(test_client, token(idp), "list_groups", {}))
    assert listed["member"] == f"Mitglied {SUBJECT}"
    groups = {group["slug"]: group for group in listed["groups"]}
    assert set(groups) == {"beispielstadt", "musterhausen"}
    assert "noten.lesen" in groups["beispielstadt"]["permissions"]
    assert "noten.schreiben" not in groups["beispielstadt"]["permissions"]
    assert groups["musterhausen"]["role_names"] == ["Notenwart"]
    assert groups["beispielstadt"]["role_names"] == ["Mitglied"]
    assert "noten.schreiben" in groups["musterhausen"]["permissions"]
    assert groups["musterhausen"]["role"] == "editor"


def test_group_can_be_left_out_only_with_a_single_group(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Without a group argument the member's only group is used; with two the tool asks."""
    group = make_group(db_session, "beispielstadt")
    other = make_group(db_session, "musterhausen")
    make_score_set(db_session, group, "Marsch der Probe")
    member(db_session, group)
    member(db_session, group, subject=OTHER_SUBJECT)
    member(db_session, other, subject=OTHER_SUBJECT)
    with mcp_client(app, settings, db_session, idp) as test_client:
        found = call_tool(test_client, token(idp), "search_score_sets", {})
        asked = call_tool(test_client, token(idp, OTHER_SUBJECT), "search_score_sets", {})
    assert len(payload(found)["items"]) == 1
    assert "Gruppe angeben" in error_text(asked)


@pytest.mark.parametrize(
    ("path", "group"),
    [
        ("/../../me", "beispielstadt"),
        ("/scores/../../../me", "beispielstadt"),
        ("/scores?page=2", "beispielstadt"),
        ("/scores", "beispielstadt/../../me"),
        # Encoded: the transport would decode them behind the check
        ("/%2e%2e/%2e%2e/me", "beispielstadt"),
        ("/scores%2f..%2f..%2fme", "beispielstadt"),
        ("/scores", "beispielstadt%2f..%2fmusterhausen"),
        ("/./scores", "beispielstadt"),
    ],
)
def test_call_api_refuses_paths_outside_a_group(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, path: str, group: str
) -> None:
    """Dot segments, a query in the path and encoded characters are refused before the API."""
    beispielstadt = make_group(db_session, "beispielstadt")
    make_group(db_session, "musterhausen")
    member(db_session, beispielstadt)
    with mcp_client(app, settings, db_session, idp) as test_client:
        result = call_tool(
            test_client, token(idp), "call_api", {"method": "GET", "path": path, "group": group}
        )
    assert "Tutti antwortet" not in error_text(result)


def test_api_inside_answers_only_for_the_member_of_the_call(
    app: FastAPI, db_session: Session
) -> None:
    """With the override installed a group route answers 401 outside a tool call."""
    group = make_group(db_session, "beispielstadt")
    membership = member(db_session, group)
    install_overrides(app)

    async def ask() -> tuple[int, int]:
        """Sends a request without and one with a member.

        :return: Status without member and with the member.
        """
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url=INTERNAL_BASE_URL
        ) as http:
            without = await http.get("/api/v1/g/beispielstadt/setlists")
            reset = CURRENT_USER.set(membership.user_id)
            try:
                with_member = await http.get("/api/v1/g/beispielstadt/setlists")
            finally:
                CURRENT_USER.reset(reset)
        return without.status_code, with_member.status_code

    assert asyncio.run(ask()) == (401, 200)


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
    user = McpUser(__import__("uuid").uuid4(), "Mitglied")

    with pytest.raises(GatewayError, match="nicht innerhalb"):
        asyncio.run(gateway.call(user, "GET", "/api/v1/g/beispielstadt/slow"))


# --- Tools ------------------------------------------------------------------------------------


def test_describe_api_lists_only_routes_below_a_group(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """``describe_api`` shows operations below ``/api/v1/g/{slug}`` and no others."""
    with mcp_client(app, settings, db_session, idp) as test_client:
        described = payload(call_tool(test_client, token(idp), "describe_api", {}))
    paths = {operation["path"] for operation in described["operations"]}
    assert paths
    assert all(path.startswith("/api/v1/g/{slug}") for path in paths)


def test_describe_api_filters_and_includes_body_schemas(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The text filter narrows the routes and the schema of a body comes with its models."""
    with mcp_client(app, settings, db_session, idp) as test_client:
        everything = payload(call_tool(test_client, token(idp), "describe_api", {}))
        filtered = payload(call_tool(test_client, token(idp), "describe_api", {"text": "setlists"}))
    assert 0 < len(filtered["operations"]) < len(everything["operations"])
    assert all("setlists" in operation["path"] for operation in filtered["operations"])
    assert "name" in filtered["schemas"]["SetlistInput"]["properties"]


def test_inventory_search_and_maintenance_follow_the_roles(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A member finds an item; maintenance needs the role Inventarwart and is then stored."""
    group = make_group(db_session, "beispielstadt")
    group.enabled_modules = [*group.enabled_modules, "inventar"]
    db_session.commit()
    member(db_session, group, Role.EDITOR, extra_roles=())
    member(db_session, group, subject=OTHER_SUBJECT, extra_roles=("inventar",))
    item = make_inventory_item(db_session, group, "Tuba Beispielstadt")
    arguments = {
        "item_id": str(item.id),
        "data": {"kind": "repair", "description": "Ventile gefettet"},
    }
    with mcp_client(app, settings, db_session, idp) as test_client:
        found = call_tool(
            test_client, token(idp, OTHER_SUBJECT), "search_inventory", {"query": "Tuba"}
        )
        refused = call_tool(test_client, token(idp), "record_maintenance", arguments)
        stored = call_tool(test_client, token(idp, OTHER_SUBJECT), "record_maintenance", arguments)
    assert [entry["name"] for entry in payload(found)["items"]] == ["Tuba Beispielstadt"]
    assert "403" in error_text(refused)
    assert not stored["isError"], stored
    record = db_session.scalars(select(InventoryMaintenance)).one()
    assert (record.item_id, record.description) == (item.id, "Ventile gefettet")


def test_update_score_set_changes_only_the_given_fields(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Passed fields are stored, empty text clears, everything else incl. purchase data stays."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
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
    arguments = {
        "score_set_id": str(score_set.id),
        "group": group.slug,
        "gema_work_number": "1234567-001",
        "duration_seconds": 270,
        "arranger": "",
    }
    with mcp_client(app, settings, db_session, idp) as test_client:
        result = call_tool(test_client, token(idp), "update_score_set", arguments)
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
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A member with only the read right gets 403 and the score set stays as it was."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group)
    score_set = make_score_set(db_session, group, "Marsch der Probe")
    arguments = {"score_set_id": str(score_set.id), "duration_seconds": 270}
    with mcp_client(app, settings, db_session, idp) as test_client:
        result = call_tool(test_client, token(idp), "update_score_set", arguments)
    assert "403" in error_text(result)
    db_session.refresh(score_set)
    assert score_set.piece.duration_seconds is None


def test_update_score_set_without_fields_is_refused(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Calling the tool without any field answers an error and changes nothing."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    score_set = make_score_set(db_session, group, "Marsch der Probe", composer="Erika Muster")
    with mcp_client(app, settings, db_session, idp) as test_client:
        result = call_tool(
            test_client, token(idp), "update_score_set", {"score_set_id": str(score_set.id)}
        )
    assert "Keine Änderung angegeben." in error_text(result)
    db_session.refresh(score_set)
    assert score_set.piece.composer == "Erika Muster"


def test_tools_list_contains_update_score_set(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """``tools/list`` offers ``update_score_set``."""
    with mcp_client(app, settings, db_session, idp) as test_client:
        result = rpc(test_client, token(idp), "tools/list", {})
    assert "update_score_set" in [tool["name"] for tool in result["tools"]]


def test_research_prompt_is_listed_and_names_the_tools(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The prompt ``research_score_set`` is listed and its text points to the tools and GEMA."""
    score_set_id = "6f1c1d2e-0000-4000-8000-000000000001"
    with mcp_client(app, settings, db_session, idp) as test_client:
        listed = rpc(test_client, token(idp), "prompts/list", {})
        prompt = rpc(
            test_client,
            token(idp),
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


# --- Settings ---------------------------------------------------------------------------------


@pytest.fixture
def app_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    """Sets the required variables of the MCP server, without a local .env file in the way.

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
        "OIDC_API_AUDIENCE": "tutti-api",
        "MCP_OIDC_AUDIENCE": MCP_AUDIENCE,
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


@pytest.mark.usefixtures("app_environment")
def test_mcp_takes_its_own_audience_issuer_and_scopes(monkeypatch: pytest.MonkeyPatch) -> None:
    """The API inside the MCP server checks the values of MCP_OIDC_*, not those of the app."""
    monkeypatch.setenv("MCP_OIDC_SCOPES", "openid profile groups")

    settings = mcp_settings()

    assert settings.oidc_api_audience == MCP_AUDIENCE
    assert settings.api_issuer == "http://idp.test"
    assert settings.oidc_api_scopes == ["openid", "profile", "groups"]


@pytest.mark.usefixtures("app_environment")
def test_mcp_needs_its_audience(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without MCP_OIDC_AUDIENCE the MCP server does not start, the message names the variable."""
    monkeypatch.delenv("MCP_OIDC_AUDIENCE")

    with pytest.raises(McpConfigError, match="MCP_OIDC_AUDIENCE"):
        mcp_settings()


@pytest.mark.usefixtures("app_environment")
def test_mcp_with_entra_needs_the_scope_of_the_exposed_api(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Entra issues tokens for Graph without a scope of the exposed API, so the start refuses."""
    tenant = "https://login.microsoftonline.com/00000000-0000-0000-0000-000000000001/v2.0"
    monkeypatch.setenv("OIDC_PROVIDER", "entra")
    monkeypatch.setenv("OIDC_ISSUER", tenant)
    monkeypatch.setenv("OIDC_API_SCOPES", "api://tutti/access_as_user")

    with pytest.raises(McpConfigError, match="MCP_OIDC_SCOPES") as refused:
        mcp_settings()
    # The example must be one that clients sending resource (RFC 8707) accept (#462)
    assert "https://<host>/mcp/access" in str(refused.value)
    assert "api://<client-id>" not in str(refused.value)
    monkeypatch.setenv("MCP_OIDC_SCOPES", "https://tutti.example.org/mcp/access")
    assert mcp_settings().oidc_api_scopes == ["https://tutti.example.org/mcp/access"]
    monkeypatch.setenv("MCP_OIDC_SCOPES", f"api://{MCP_AUDIENCE}/mcp")
    assert mcp_settings().oidc_api_scopes == [f"api://{MCP_AUDIENCE}/mcp"]


@pytest.mark.usefixtures("app_environment")
def test_mcp_refuses_the_audience_of_the_app(monkeypatch: pytest.MonkeyPatch) -> None:
    """The audience of the native app or the web client would let their tokens in."""
    for audience in ("tutti-api", "tutti"):
        monkeypatch.setenv("MCP_OIDC_AUDIENCE", audience)
        with pytest.raises(McpConfigError, match="client of its own"):
            mcp_settings()


@pytest.mark.usefixtures("app_environment")
def test_mcp_issuer_is_checked_with_the_mcp_variable_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only Authentik takes an issuer of its own, on the host of the login; errors name MCP_*."""
    monkeypatch.setenv("MCP_OIDC_ISSUER", "http://other-idp.test")
    with pytest.raises(McpConfigError, match="MCP_OIDC_ISSUER"):
        mcp_settings()

    monkeypatch.setenv("OIDC_PROVIDER", "authentik")
    monkeypatch.setenv("OIDC_ISSUER", "https://auth.example.org/application/o/tutti/")
    monkeypatch.setenv("MCP_OIDC_ISSUER", "https://auth.example.org/application/o/tutti-mcp/")
    assert mcp_settings().api_issuer == "https://auth.example.org/application/o/tutti-mcp/"

    monkeypatch.setenv("MCP_OIDC_ISSUER", "https://elsewhere.example.org/application/o/tutti-mcp/")
    with pytest.raises(McpConfigError, match="MCP_OIDC_ISSUER"):
        mcp_settings()


@pytest.mark.usefixtures("app_environment")
def test_mcp_never_takes_demo_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    """Demo tokens are signed with SECRET_KEY, which the MCP container shares with the app."""
    monkeypatch.setenv("DEMO_MODE", "true")

    assert mcp_settings().demo_mode is False


@pytest.mark.usefixtures("app_environment")
def test_main_stops_with_exit_78_and_warns_about_old_clients(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing audience stops the start with EX_CONFIG; MCP_CLIENTS only gets a warning."""
    monkeypatch.delenv("MCP_OIDC_AUDIENCE")
    monkeypatch.setenv("MCP_CLIENTS", "assistent")

    assert server_module.main() == server_module.EXIT_CONFIG
    err = capsys.readouterr().err
    assert "MCP_CLIENTS is ignored" in err
    assert "MCP_OIDC_AUDIENCE" in err


@pytest.mark.usefixtures("app_environment")
def test_main_names_a_wrong_setting_without_its_value(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A setting pydantic refuses stops with EX_CONFIG; the message never shows the value."""
    monkeypatch.setenv("DATABASE_URL", "kein-url-mit-geheimnis-123")
    monkeypatch.setenv("MAX_UPLOAD_MB", "viele-geheimnis-456")

    assert server_module.main() == server_module.EXIT_CONFIG
    err = capsys.readouterr().err
    assert "max_upload_mb" in err
    assert "geheimnis" not in err


def test_provider_outage_is_503_with_retry_after(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """While the provider cannot be reached the token is not refused but put off with 503."""
    with mcp_client(app, settings, db_session, idp) as test_client:
        idp.down = True
        response = test_client.post(
            "/mcp", headers={**HEADERS, "Authorization": f"Bearer {token(idp)}"}, json={}
        )
    assert response.status_code == 503
    assert int(response.headers["retry-after"]) > 0
    assert response.json()["error"] == "temporarily_unavailable"
    assert "www-authenticate" not in response.headers


def test_database_outage_during_the_token_check_is_503(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Looking up the member needs the database; without it the answer is 503, not 500."""

    @contextmanager
    def broken() -> Iterator[Session]:
        """Fails like a database that cannot be reached.

        :return: Never yields.
        :raises OperationalError: Always.
        """
        raise OperationalError("SELECT 1", {}, Exception("connection refused"))
        yield db_session  # pragma: no cover - keeps this a generator

    with mcp_client(app, settings, db_session, idp) as test_client:
        app.state.session_factory = broken
        response = test_client.post(
            "/mcp", headers={**HEADERS, "Authorization": f"Bearer {token(idp)}"}, json={}
        )
    assert response.status_code == 503
    assert response.headers["retry-after"] == "30"


def test_only_the_known_metadata_paths_answer_without_a_token(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Other paths below the well-known prefix go through the token check like any request."""
    with mcp_client(app, settings, db_session, idp) as test_client:
        other = test_client.get("/.well-known/oauth-protected-resource/anderes")
        longer = test_client.get("/.well-known/oauth-protected-resourcexyz")
    assert other.status_code == longer.status_code == 401


def test_update_score_set_sets_links_and_keeps_them_otherwise(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The links change only when passed (#530); a script address is refused."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    score_set = make_score_set(db_session, group, "Marsch der Probe")
    score_set.publisher_url = "https://verlag.example/marsch"
    db_session.commit()
    base = {"score_set_id": str(score_set.id), "group": group.slug}
    with mcp_client(app, settings, db_session, idp) as test_client:
        recording = {**base, "recording_url": "https://video.example/watch?v=1"}
        assert not call_tool(test_client, token(idp), "update_score_set", recording)["isError"]
        other = {**base, "duration_seconds": 200}
        assert not call_tool(test_client, token(idp), "update_score_set", other)["isError"]
        script = {**base, "publisher_url": "javascript:alert(1)"}
        refused = call_tool(test_client, token(idp), "update_score_set", script)
    db_session.refresh(score_set)
    assert (score_set.publisher_url, score_set.recording_url) == (
        "https://verlag.example/marsch",
        "https://video.example/watch?v=1",
    )
    assert refused["isError"]
