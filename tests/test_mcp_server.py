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
import logging
import re
import threading
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date, timedelta
from decimal import Decimal
from functools import cache
from typing import Any
from unittest.mock import patch

import httpx2
import pytest
from fastapi import FastAPI
from sqlalchemy import Engine, func, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from starlette.testclient import TestClient

from tests.api_helpers import FakeIdp, use_fake_idp
from tests.factories import (
    add_member,
    make_group,
    make_inventory_item,
    make_project,
    make_score_set,
    make_setlist,
    make_task,
    make_user,
)
from tests.test_account_deletion import make_account
from tutti.api.schema import SCHEMA_FILE
from tutti.clock import today
from tutti.config import Settings
from tutti.db import make_engine
from tutti.mcp_server import gateway as gateway_module
from tutti.mcp_server import server as server_module
from tutti.mcp_server import tools as tools_module
from tutti.mcp_server.gateway import (
    CURRENT_USER,
    INTERNAL_BASE_URL,
    ApiGateway,
    GatewayError,
    McpUser,
    install_overrides,
    limit_statements,
)
from tutti.mcp_server.people import match_members
from tutti.mcp_server.server import McpConfigError, build_server, mcp_settings, metadata_url
from tutti.models import (
    AccountState,
    Group,
    InventoryMaintenance,
    Loan,
    Membership,
    ObjectEvent,
    PlanningChecklistItem,
    PlanningPackage,
    PlanningProject,
    PlanningTask,
    Role,
    ScoreSetStatus,
    Setlist,
    SetlistKind,
    TaskStatus,
    User,
)
from tutti.modules import MODULES
from tutti.modules.noten.setlists.service import mark_played
from tutti.modules.organisation.checklists import ChecklistValues, ItemValues, create_checklist
from tutti.modules.organisation.plan_templates import save_as_template
from tutti.modules.organisation.service import PackageValues, create_package

MCP_AUDIENCE = "tutti-mcp"
PUBLIC_URL = "https://tutti.example/mcp"
SUBJECT = "sub-mitglied"
OTHER_SUBJECT = "sub-zweites-mitglied"
HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
NEW_SETLIST = {
    "method": "POST",
    "path": "/setlists",
    "group": "beispielstadt",
    "body": {"name": "Konzert", "kind": "event"},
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
def mcp_client(
    app: FastAPI, settings: Settings, db: Session, idp: FakeIdp, **changes: Any
) -> Iterator[TestClient]:
    """Starts the MCP app around the test app, with the API taking the tokens of the MCP server.

    :param app: Test app, its API runs in the test transaction.
    :param settings: Settings of the test.
    :param db: Session of the test transaction.
    :param idp: Fake provider that answers the token verifier.
    :param changes: Further settings of the MCP server.
    :return: Context manager yielding a test client of the MCP app. At the end no tool may have
        sent a query parameter or a body field the route does not have: the API ignores the
        parameter, so a filter would do nothing without a word, and refuses the field (#1275).
    """
    unknown: set[tuple[str, str]] = set()
    send = ApiGateway._send

    async def watched(
        self: ApiGateway, user: McpUser, verb: str, path: str, params: Any, body: Any
    ) -> Any:
        """Notes the parameters and fields the route does not know and sends the request."""
        sent = {key for key, value in (params or {}).items() if value is not None}
        wrong = sent - known_parameters(verb, path) | unknown_fields(body_schema(verb, path), body)
        unknown.update((f"{verb} {path}", key) for key in wrong)
        return await send(self, user, verb, path, params, body)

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
            **changes,
        }
    )
    app.state.settings = mcp
    use_fake_idp(app, mcp, idp)
    app.state.session_factory = session
    mcp_app, _ = build_server(mcp, api_app=app)
    with patch.object(ApiGateway, "_send", watched), TestClient(mcp_app) as test_client:
        yield test_client
    assert unknown == set()


@cache
def routes() -> list[tuple[re.Pattern[str], dict[str, Any]]]:
    """Reads the routes of the API description.

    :return: Pattern of the path and the operations, fixed paths before those with an id.
    """
    paths = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))["paths"]
    return [
        (re.compile(re.sub(r"\\{\w+\\}", "[^/]+", re.escape(path))), paths[path])
        for path in sorted(paths, key=lambda path: path.count("{"))
    ]


def operation(verb: str, path: str) -> dict[str, Any]:
    """Looks up the description of a route.

    :param verb: HTTP method in capitals.
    :param path: Path of the request.
    :return: The operation, empty for an unknown route.
    """
    for pattern, operations in routes():
        if verb.lower() in operations and pattern.fullmatch(path):
            return operations[verb.lower()]
    return {}


def known_parameters(verb: str, path: str) -> set[str]:
    """Looks up the query parameters a route takes.

    :param verb: HTTP method in capitals.
    :param path: Path of the request.
    :return: Their names, empty for an unknown route.
    """
    parameters = operation(verb, path).get("parameters", [])
    return {each["name"] for each in parameters if each["in"] == "query"}


def body_schema(verb: str, path: str) -> dict[str, Any]:
    """Looks up the schema of the JSON body of a route.

    :param verb: HTTP method in capitals.
    :param path: Path of the request.
    :return: The schema, empty for a route without a JSON body.
    """
    content = operation(verb, path).get("requestBody", {}).get("content", {})
    return content.get("application/json", {}).get("schema", {})


@cache
def models() -> dict[str, dict[str, Any]]:
    """Reads the models of the API description.

    :return: Schema of each model by its name.
    """
    return json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))["components"]["schemas"]


def unknown_fields(schema: dict[str, Any], value: Any) -> set[str]:
    """Lists the fields of a body its schema does not have, also inside lists and objects.

    :param schema: Schema of the value.
    :param value: The value as it is sent.
    :return: Names of the fields, those of an inner object with the outer one (``items.sort``).
    """
    if "$ref" in schema:
        return unknown_fields(models()[schema["$ref"].rpartition("/")[2]], value)
    if choices := schema.get("anyOf") or schema.get("oneOf"):
        kind = {dict: "object", list: "array"}.get(type(value))
        fitting = [
            unknown_fields(each, value)
            for each in choices
            if kind is None or "$ref" in each or each.get("type") == kind
        ]
        return min(fitting, key=len, default=set())
    if isinstance(value, list):
        return {key for each in value for key in unknown_fields(schema.get("items", {}), each)}
    # Free objects have no fixed fields
    if not isinstance(value, dict) or "properties" not in schema:
        return set()
    known = schema["properties"]
    return {key for key in value if key not in known} | {
        f"{key}.{inner}"
        for key, part in value.items()
        for inner in unknown_fields(known.get(key, {}), part)
    }


def all_tools(test_client: TestClient, db: Session, idp: FakeIdp) -> list[dict[str, Any]]:
    """Lists every tool, as a member with all rights in a group with all modules sees them.

    :param test_client: Client of the MCP app.
    :param db: Session of the test transaction; the member and the group are added.
    :param idp: The fake provider.
    :return: The tools of ``tools/list``.
    """
    group = make_group(db, "alle-module")
    group.enabled_modules = [module.key for module in MODULES]
    member(db, group, Role.EDITOR, subject="alle-rechte")
    return rpc(test_client, token(idp, "alle-rechte"), "tools/list", {})["tools"]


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


def test_a_wrong_body_field_is_found() -> None:
    """The guard of ``mcp_client`` sees a field the route does not have, also inside a list."""
    base = "/api/v1/g/beispielstadt/committee"
    bylaw = body_schema("PATCH", f"{base}/bylaws/{uuid.uuid4()}")
    task = body_schema("POST", f"{base}/tasks")

    assert unknown_fields(bylaw, {"title": "Satzung", "position": 3}) == set()
    assert unknown_fields(bylaw, {"title": "Satzung", "sort": 3}) == {"sort"}
    assert unknown_fields(task, {"assignees": [{"name": "Max"}, {"person": "Max"}]}) == {
        "assignees.person"
    }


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


def test_hanging_health_check_holds_up_no_other_request(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """While the database hangs in ``/health``, the metadata still answer at once (#382)."""
    asked = threading.Event()
    released = threading.Event()

    def hang() -> Session:
        """Stands in for the session factory of a database that neither answers nor refuses."""
        asked.set()
        released.wait(30)
        raise OperationalError("SELECT 1", {}, Exception("timeout expired"))

    with (
        mcp_client(app, settings, db_session, idp) as test_client,
        ThreadPoolExecutor(max_workers=2) as pool,
    ):
        monkeypatch.setattr(app.state, "session_factory", hang)
        try:
            health = pool.submit(test_client.get, "/health")
            assert asked.wait(10)
            metadata = pool.submit(test_client.get, "/.well-known/oauth-protected-resource")
            assert metadata.result(timeout=5).status_code == 200
            assert not health.done()
        finally:
            released.set()
        assert health.result(timeout=10).status_code == 503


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


def test_editor_sets_the_recordings_of_a_played_setlist(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """``set_setlist_recordings`` replaces the list of a played setlist, ``get_setlist`` shows it"""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    setlist = make_setlist(db_session, group, "Jahreskonzert")
    mark_played(db_session, setlist)
    lines = [
        {"label": "Teil 1", "url": "https://video.example/watch?v=eins"},
        {"url": "https://video.example/watch?v=zwei"},
    ]
    with mcp_client(app, settings, db_session, idp) as test_client:
        planned = payload(
            call_tool(
                test_client,
                token(idp),
                "set_setlist_recordings",
                {"setlist_id": str(setlist.id), "recordings": lines},
            )
        )
        db_session.expire_all()
        untouched = setlist.recordings
        saved = call_tool(
            test_client,
            token(idp),
            "set_setlist_recordings",
            {"setlist_id": str(setlist.id), "recordings": lines, "dry_run": False},
        )
        read = payload(
            call_tool(test_client, token(idp), "get_setlist", {"setlist_id": str(setlist.id)})
        )
        refused = call_tool(
            test_client,
            token(idp),
            "set_setlist_recordings",
            {"setlist_id": str(setlist.id), "recordings": [{"url": "javascript:alert(1)"}]},
        )
        cleared = call_tool(
            test_client,
            token(idp),
            "set_setlist_recordings",
            {"setlist_id": str(setlist.id), "recordings": [], "dry_run": False},
        )
    assert planned["written"] is False
    assert (planned["setlist"], len(planned["would_set"])) == ("Jahreskonzert", 2)
    assert not untouched
    assert payload(saved)["setlist"]["status"] == "played"
    assert read["recordings"] == [
        {"label": "Teil 1", "url": "https://video.example/watch?v=eins"},
        {"label": None, "url": "https://video.example/watch?v=zwei"},
    ]
    assert refused["isError"]
    assert payload(cleared)["setlist"]["recordings"] == []


def test_the_dry_run_of_the_recordings_refuses_like_the_write(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A folder has no recordings and a reader may not set them, both known before (#1080)."""
    band, youth = make_group(db_session, "beispielstadt"), make_group(db_session, "jugend")
    member(db_session, band, Role.EDITOR, extra_roles=())
    member(db_session, youth, Role.MEMBER)
    folder = Setlist(group_id=band.id, name="Repertoire", kind=SetlistKind.REPERTOIRE)
    db_session.add(folder)
    db_session.commit()
    concert = make_setlist(db_session, youth, "Jahreskonzert")

    def attempt(client: TestClient, group: Group, setlist: Setlist) -> dict[str, Any]:
        """Calls the tool as dry run."""
        lines = [{"url": "https://video.example/watch?v=eins"}]
        arguments = {"group": group.slug, "setlist_id": str(setlist.id), "recordings": lines}
        return call_tool(client, token(idp), "set_setlist_recordings", arguments)

    with mcp_client(app, settings, db_session, idp) as test_client:
        for_folder = attempt(test_client, band, folder)
        for_reader = attempt(test_client, youth, concert)

    assert for_folder["isError"] and "422" in for_folder["content"][0]["text"]
    assert for_reader["isError"] and "403" in for_reader["content"][0]["text"]


def test_set_setlist_recordings_does_not_overwrite_concurrent_detail_changes(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The tool sends only the recordings, so a rename that happened before it stays."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    setlist = make_setlist(db_session, group, "Jahreskonzert")
    with mcp_client(app, settings, db_session, idp) as test_client:
        setlist.name = "Umbenannt"
        db_session.commit()
        call_tool(
            test_client,
            token(idp),
            "set_setlist_recordings",
            {
                "setlist_id": str(setlist.id),
                "recordings": [{"url": "https://video.example/a"}],
                "dry_run": False,
            },
        )
    db_session.refresh(setlist)
    assert (setlist.name, setlist.recordings) == (
        "Umbenannt",
        [{"label": None, "url": "https://video.example/a"}],
    )


def test_the_recordings_of_a_setlist_read_before_a_change_are_refused(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """With the version read the tool replaces no list nobody has seen, in the dry run neither."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    setlist = make_setlist(db_session, group, "Jahreskonzert")
    arguments = {
        "setlist_id": str(setlist.id),
        "recordings": [{"url": "https://video.example/neu"}],
    }
    with mcp_client(app, settings, db_session, idp) as test_client:

        def call(tool: str, **more: Any) -> dict[str, Any]:
            """Calls a tool as the member."""
            return call_tool(test_client, token(idp), tool, more)

        old = payload(call("get_setlist", setlist_id=str(setlist.id)))["version"]
        setlist.recordings = [{"label": None, "url": "https://video.example/andere"}]
        db_session.commit()
        for dry_run in (True, False):
            late = call("set_setlist_recordings", **arguments, version=old, dry_run=dry_run)
            assert late["isError"] and "409" in late["content"][0]["text"]
        db_session.refresh(setlist)
        assert setlist.recordings[0]["url"] == "https://video.example/andere"
        now = payload(call("set_setlist_recordings", **arguments))["version"]
        saved = call("set_setlist_recordings", **arguments, version=now, dry_run=False)
    assert payload(saved)["setlist"]["recordings"][0]["url"] == "https://video.example/neu"


def test_lending_is_recorded_under_the_member(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A loan made through the MCP server is issued by the member, the history names them."""
    group = make_group(db_session, "beispielstadt")
    membership = member(db_session, group, Role.EDITOR, extra_roles=())
    score_set = make_score_set(db_session, group, "Marsch der Probe")
    lend = {"kind": "noten.score_set", "object_id": str(score_set.id), "recipient": "Gast"}
    with mcp_client(app, settings, db_session, idp) as test_client:
        result = call_tool(
            test_client, token(idp), "lend", {"data": lend, "group": group.slug, "dry_run": False}
        )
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
    own = {each.group_id: str(each.id) for each in db_session.scalars(select(Membership))}
    with mcp_client(app, settings, db_session, idp) as test_client:
        listed = payload(call_tool(test_client, token(idp), "list_groups", {}))
    assert listed["member"] == f"Mitglied {SUBJECT}"
    groups = {group["slug"]: group for group in listed["groups"]}
    assert set(groups) == {"beispielstadt", "musterhausen"}
    assert groups["beispielstadt"]["id"] == str(beispielstadt.id)
    assert groups["musterhausen"]["id"] == str(musterhausen.id)
    assert groups["beispielstadt"]["membership_id"] == own[beispielstadt.id]
    assert groups["musterhausen"]["membership_id"] == own[musterhausen.id]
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


@pytest.mark.parametrize(("method", "hint"), [("GET", False), ("POST", True)])
def test_a_statement_that_hangs_is_ended(
    migrated_engine: Engine, monkeypatch: pytest.MonkeyPatch, method: str, hint: bool
) -> None:
    """A synchronous route cannot be cancelled, so Postgres ends the statement it waits for."""
    engine = make_engine(migrated_engine.url.render_as_string(hide_password=False))
    monkeypatch.setattr(gateway_module, "STATEMENT_TIMEOUT_SECONDS", 0.2)
    limit_statements(engine)
    limit_statements(engine)
    slow = FastAPI()

    @slow.api_route("/api/v1/g/beispielstadt/slow", methods=["GET", "POST"])
    def wait() -> dict[str, bool]:
        """Runs a statement that takes far longer than the limit.

        :return: Never reached.
        """
        with engine.begin() as connection:
            connection.execute(select(func.pg_sleep(20)))
        return {"done": True}

    user = McpUser(uuid.uuid4(), "Mitglied")
    started = time.monotonic()
    with pytest.raises(GatewayError, match="nicht innerhalb") as refused:
        asyncio.run(ApiGateway(slow).call(user, method, "/api/v1/g/beispielstadt/slow"))
    assert time.monotonic() - started < 15
    assert ("trotzdem gespeichert" in str(refused.value)) is hint
    with engine.connect() as connection:
        # The limit ends with the transaction and does not stay on the connection of the pool
        connection.rollback()
        raw = connection.connection.driver_connection
        assert raw is not None
        assert raw.execute("SHOW statement_timeout").fetchone() == ("0",)
    engine.dispose()


def test_the_server_limits_the_statements_of_its_api(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """``build_server`` sets the limit on the engine of the app it serves."""
    with mcp_client(app, settings, db_session, idp), app.state.engine.connect() as connection:
        assert connection.scalar(text("SHOW statement_timeout")) == "110s"


def test_names_searched_for_stay_out_of_the_log(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The requests to the API carry the search text as query, no log line may show it."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group)
    logging.getLogger("httpx2").setLevel(logging.NOTSET)
    with (
        mcp_client(app, settings, db_session, idp) as test_client,
        caplog.at_level(logging.INFO),
    ):
        call_tool(test_client, token(idp), "search_score_sets", {"text": "Mustermann"})
    assert "Mustermann" not in caplog.text


# --- App admin (#1081) ------------------------------------------------------------------------


@pytest.mark.parametrize("groups", [None, [], ["andere"]])
def test_only_a_token_that_names_groups_ends_the_stored_right(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,
    groups: list[str] | None,
) -> None:
    """No call has admin rights; what the web login stored stays while the token says nothing."""
    own = make_group(db_session, "beispielstadt")
    make_group(db_session, "fremd")
    user = member(db_session, own).user
    user.is_admin = True
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as test_client:
        bearer = token(idp, groups=groups)
        refused = call_tool(test_client, bearer, "search_score_sets", {"group": "fremd"})
    assert "404" in error_text(refused)
    stored = db_session.scalar(select(User.stored_admin).where(User.id == user.id))
    assert stored is (groups is None)


def test_the_admin_group_of_the_token_counts_for_the_call_only(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A token with the admin group opens every group, but stores nothing for the browser."""
    user = member(db_session, make_group(db_session, "beispielstadt")).user
    make_group(db_session, "fremd")
    with mcp_client(app, settings, db_session, idp) as test_client:
        found = call_tool(
            test_client,
            token(idp, groups=["tutti-admins"]),
            "search_score_sets",
            {"group": "fremd"},
        )
    assert payload(found)["items"] == []
    assert db_session.scalar(select(User.stored_admin).where(User.id == user.id)) is False


# --- Tools ------------------------------------------------------------------------------------


def test_describe_api_lists_only_routes_below_a_group(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """``describe_api`` shows operations below ``/api/v1/g/{slug}`` and no others."""
    with mcp_client(app, settings, db_session, idp) as test_client:
        described = payload(call_tool(test_client, token(idp), "describe_api", {}))
        broad = payload(call_tool(test_client, token(idp), "describe_api", {"text": "accounting"}))
    assert any(line.startswith("GET /setlists: ") for line in described["routes"])
    paths = [line.split(" ")[1] for line in described["routes"]]
    assert not [path for path in paths if path.startswith(("/me/", "/accounts", "/api/"))]
    # Without a text and for one that matches too much: one line per route, no schemas (#1079)
    assert len(json.dumps(described)) < 80_000
    assert set(broad) == {"hint", "routes"} and len(broad["routes"]) < len(described["routes"])


def test_the_schema_is_built_once_for_calls_at_once(app: FastAPI) -> None:
    """Calls at the same time share one build, several took the memory of the server (#1380)."""
    builds = []

    def slow_build(target: FastAPI) -> dict[str, Any]:
        """Counts the builds and leaves the other calls time to arrive.

        :param target: App whose schema is built.
        :return: A schema.
        """
        builds.append(target)
        time.sleep(0.1)
        return {"paths": {}}

    async def ask_at_once() -> list[dict[str, Any]]:
        """Asks three times at the same time.

        :return: The three answers.
        """
        schema = tools_module.ApiSchema(app)
        return await asyncio.gather(*(schema.get() for _ in range(3)))

    with patch.object(tools_module, "build_schema", slow_build):
        answers = asyncio.run(ask_at_once())
    assert answers == [{"paths": {}}] * 3
    assert builds == [app]


def test_a_failed_build_of_the_schema_is_tried_again(app: FastAPI) -> None:
    """A build that fails neither blocks the next call nor stays as the answer (#1380)."""
    results: list[Any] = [RuntimeError("no memory"), {"paths": {}}]

    async def ask_twice() -> dict[str, Any]:
        """Asks once in vain and then again.

        :return: The second answer.
        """
        schema = tools_module.ApiSchema(app)
        with pytest.raises(RuntimeError):
            await schema.get()
        return await schema.get()

    with patch.object(tools_module, "build_schema", side_effect=results):
        assert asyncio.run(ask_twice()) == {"paths": {}}


# What tells the app that there is an MCP server
MCP_NAMES = ("mcp_oidc_audience", "mcp_public_url", "mcp_oidc_client_id")


@pytest.mark.parametrize("name", MCP_NAMES)
@pytest.mark.parametrize(
    "path", ["/mcp", "/mcp/token", "/.well-known/oauth-protected-resource/mcp"]
)
def test_the_app_answers_503_while_the_mcp_server_is_down(
    client: TestClient, app: FastAPI, path: str, name: str
) -> None:
    """A 404 would make an assistant drop the connection (#1380); without MCP server it stays."""
    nothing = dict.fromkeys(MCP_NAMES, "")
    configured = app.state.settings.model_copy(update=nothing | {name: "https://example.org/mcp"})
    with patch.object(app.state, "settings", configured):
        answers = [client.get(path), client.post(path, json={})]
    assert [answer.status_code for answer in answers] == [503, 503]
    assert all(int(answer.headers["Retry-After"]) > 0 for answer in answers)
    without = app.state.settings.model_copy(update=nothing)
    with patch.object(app.state, "settings", without):
        assert client.get(path).status_code == 404


@pytest.mark.parametrize(
    "path",
    ["/.well-known/oauth-authorization-server/mcp", "/mcp/.well-known/openid-configuration"],
)
def test_the_app_answers_for_the_sign_in_at_entra_while_the_mcp_server_is_down(
    client: TestClient, app: FastAPI, path: str
) -> None:
    """With Entra a 404 would mean "no authorization server" (#1379); others never had one there."""
    names = {"mcp_oidc_audience": "tutti-mcp"}
    statuses = []
    for provider in ("entra", "pocketid"):
        changed = app.state.settings.model_copy(update=names | {"oidc_provider": provider})
        with patch.object(app.state, "settings", changed):
            statuses.append(client.get(path).status_code)
    assert statuses == [503, 404]


def test_describe_api_filters_and_includes_body_schemas(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The text filter narrows the routes and the schema of a body comes with its models."""
    with mcp_client(app, settings, db_session, idp) as test_client:
        filtered = payload(call_tool(test_client, token(idp), "describe_api", {"text": "setlists"}))
    assert filtered["operations"]
    assert all("setlists" in operation["path"] for operation in filtered["operations"])
    assert "name" in filtered["schemas"]["SetlistInput"]["properties"]


@pytest.mark.parametrize(
    "line",
    ["POST /setlists", "POST /organisation/projects", "PATCH /organisation/projects/{project_id}"],
)
def test_describe_api_finds_a_line_of_its_own_list(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, line: str
) -> None:
    """The lines of the short list work as search text and give the schema of that route."""
    with mcp_client(app, settings, db_session, idp) as test_client:
        found = payload(call_tool(test_client, token(idp), "describe_api", {"text": line}))
    described = {
        f"{operation['method']} {operation['path'].removeprefix('/api/v1/g/{slug}')}": operation
        for operation in found["operations"]
    }
    assert described[line]["body"] in found["schemas"]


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
        refused_write = call_tool(
            test_client, token(idp), "record_maintenance", {**arguments, "dry_run": False}
        )
        planned = call_tool(test_client, token(idp, OTHER_SUBJECT), "record_maintenance", arguments)
        assert db_session.scalar(select(func.count()).select_from(InventoryMaintenance)) == 0
        stored = call_tool(
            test_client,
            token(idp, OTHER_SUBJECT),
            "record_maintenance",
            {**arguments, "dry_run": False},
        )
    assert [entry["name"] for entry in payload(found)["items"]] == ["Tuba Beispielstadt"]
    assert "403" in error_text(refused)
    assert "403" in error_text(refused_write)
    assert payload(planned)["dry_run"] is True
    assert payload(planned)["written"] is False
    assert payload(stored)["written"] is True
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


def test_update_score_set_refuses_a_longer_duration(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """An assistant gets the message of the API, an old longer one does not block it (#1222)."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    score_set = make_score_set(db_session, group, "Marsch der Probe")
    known = {"score_set_id": str(score_set.id), "group": group.slug}
    with mcp_client(app, settings, db_session, idp) as test_client:
        longer = known | {"duration_seconds": 60_000}
        refused = call_tool(test_client, token(idp), "update_score_set", longer)
        assert "999:59" in error_text(refused)
        score_set.piece.duration_seconds = 60_000
        db_session.commit()
        change = known | {"genre": "Marsch"}
        changed = call_tool(test_client, token(idp), "update_score_set", change)
    assert not changed["isError"], changed
    db_session.refresh(score_set.piece)
    assert (score_set.piece.genre, score_set.piece.duration_seconds) == ("Marsch", 60_000)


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
        tools = all_tools(test_client, db_session, idp)
    assert "update_score_set" in [tool["name"] for tool in tools]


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


# --- Organisation (#455) ----------------------------------------------------------------------


def organisation_group(db: Session) -> Group:
    """Creates the group ``beispielstadt`` with the module Organisation switched on.

    :param db: Database session, committed at the end.
    :return: The group.
    """
    group = make_group(db, "beispielstadt", "Stadtkapelle Beispielstadt")
    group.enabled_modules = [*group.enabled_modules, "organisation"]
    db.commit()
    return group


def named_member(db: Session, group: Group, name: str) -> Membership:
    """Adds a member with a display name and no further role.

    :param db: Database session, committed at the end.
    :param group: The group.
    :param name: Display name of the new user.
    :return: The membership.
    """
    return add_member(db, group, make_user(db, name))


def sommerfest(db: Session, group: Group) -> PlanningProject:
    """Creates a project with a package, two tasks (one overdue) and a checklist.

    :param db: Database session, committed at the end.
    :param group: The group.
    :return: The project.
    """
    anna = named_member(db, group, "Anna Beispiel")
    project = make_project(db, group, "Sommerfest Beispielstadt")
    drinks = create_package(db, group, project, PackageValues(name="Getränke"))
    late = make_task(
        db,
        project,
        "Getränke bestellen",
        assignee_membership_id=anna.id,
        due_on=today() - timedelta(days=2),
    )
    late.package_id = drinks.id
    make_task(db, project, "Plakate drucken", assignee_name="Erika Gast")
    create_checklist(
        db, group, project, ChecklistValues(name="Ablauf"), [ItemValues(title="Kasse zählen")]
    )
    db.commit()
    return project


def test_organisation_tools_and_prompt_are_listed(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The tools of the organisation module are offered; create_tasks carries the plan steps."""
    with mcp_client(app, settings, db_session, idp) as test_client:
        tools = all_tools(test_client, db_session, idp)
        prompts = rpc(test_client, token(idp), "prompts/list", {})["prompts"]
        prompt = rpc(
            test_client,
            token(idp),
            "prompts/get",
            {"name": "plan_event", "arguments": {"source": "Protokoll der Sitzung"}},
        )
    by_name = {tool["name"]: tool for tool in tools}
    for name in (
        "list_projects",
        "get_project",
        "list_open_tasks",
        "create_tasks",
        "update_task",
        "check_items",
        "plan_from_template",
    ):
        assert name in by_name
    assert "dry_run=true" in by_name["create_tasks"]["description"]
    assert "plan_event" in [entry["name"] for entry in prompts]
    text = prompt["messages"][0]["content"]["text"]
    assert "Protokoll der Sitzung" in text
    assert "create_tasks" in text


def test_member_reads_projects_and_open_tasks(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A plain member lists projects, reads one compactly and filters the open tasks."""
    group = organisation_group(db_session)
    member(db_session, group)
    project = sommerfest(db_session, group)
    with mcp_client(app, settings, db_session, idp) as test_client:
        listed = payload(call_tool(test_client, token(idp), "list_projects", {}))
        read = payload(
            call_tool(test_client, token(idp), "get_project", {"project_id": str(project.id)})
        )
        overdue = payload(call_tool(test_client, token(idp), "list_open_tasks", {"overdue": True}))
        erika = payload(
            call_tool(test_client, token(idp), "list_open_tasks", {"assignee": "erika"})
        )
    assert [entry["name"] for entry in listed["projects"]] == ["Sommerfest Beispielstadt"]
    assert read["progress"]["open"] == 2
    assert [task["title"] for task in read["packages"][0]["tasks"]] == ["Getränke bestellen"]
    assert [task["title"] for task in read["tasks_without_package"]] == ["Plakate drucken"]
    assert read["checklists"][0]["items"][0]["title"] == "Kasse zählen"
    assert [task["title"] for task in overdue["tasks"]] == ["Getränke bestellen"]
    assert overdue["tasks"][0]["assignee_name"] == "Anna Beispiel"
    assert [task["title"] for task in erika["tasks"]] == ["Plakate drucken"]


def test_organisation_tools_answer_404_with_the_module_off(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Without the module the tools answer like the API: 404."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR)
    with mcp_client(app, settings, db_session, idp) as test_client:
        listed = call_tool(test_client, token(idp), "list_projects", {})
        tasks = call_tool(test_client, token(idp), "list_open_tasks", {})
    assert "404" in error_text(listed)
    assert "404" in error_text(tasks)


def test_create_tasks_dry_run_writes_nothing_then_writes(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The dry run shows matches and new packages; the second call writes as the member."""
    group = organisation_group(db_session)
    writer = member(db_session, group, extra_roles=("organisation",))
    bernd = named_member(db_session, group, "Bernd Muster")
    project = make_project(db_session, group, "Frühjahrskonzert")
    tasks = [
        {"title": "Plakate drucken", "assignee": "bernd", "package": "Werbung"},
        {"title": "Saal reservieren", "assignee": "Frau Gast", "due_on": "2027-01-15"},
    ]
    arguments = {"project_id": str(project.id), "tasks": tasks}
    with mcp_client(app, settings, db_session, idp) as test_client:
        dry = payload(call_tool(test_client, token(idp), "create_tasks", arguments))
        count_after_dry = db_session.scalar(select(func.count()).select_from(PlanningTask))
        written = payload(
            call_tool(test_client, token(idp), "create_tasks", {**arguments, "dry_run": False})
        )
    assert dry["written"] is False
    assert dry["new_packages"] == ["Werbung"]
    assert dry["tasks"][0]["assignee"]["membership_id"] == str(bernd.id)
    assert dry["tasks"][1]["assignee"] == {
        "membership_id": None,
        "name": "Frau Gast",
        "match": "text",
    }
    assert count_after_dry == 0
    assert written["failed"] == []
    assert written["written"] is True
    assert [entry["name"] for entry in written["packages_created"]] == ["Werbung"]
    stored = {task.title: task for task in db_session.scalars(select(PlanningTask))}
    assert stored["Plakate drucken"].assignee_membership_id == bernd.id
    assert stored["Plakate drucken"].package_id is not None
    assert stored["Saal reservieren"].assignee_name == "Frau Gast"
    created = db_session.scalars(
        select(ObjectEvent).where(ObjectEvent.object_id == stored["Saal reservieren"].id)
    ).first()
    assert created is not None
    assert created.actor_id == writer.user_id


def test_create_tasks_needs_the_write_right_also_for_a_dry_run(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A member who may only read gets 403 already for the dry run."""
    group = organisation_group(db_session)
    member(db_session, group)
    project = make_project(db_session, group, "Frühjahrskonzert")
    arguments = {"project_id": str(project.id), "tasks": [{"title": "Plakate drucken"}]}
    with mcp_client(app, settings, db_session, idp) as test_client:
        result = call_tool(test_client, token(idp), "create_tasks", arguments)
    assert "403" in error_text(result)


def test_ambiguous_name_asks_back_and_writes_nothing(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A name that fits two members returns a question, even with dry_run=false."""
    group = organisation_group(db_session)
    member(db_session, group, extra_roles=("organisation",))
    first = named_member(db_session, group, "Anna Beispiel")
    named_member(db_session, group, "Anna Muster")
    project = make_project(db_session, group, "Frühjahrskonzert")
    arguments = {
        "project_id": str(project.id),
        "tasks": [{"title": "Plakate drucken", "assignee": "Anna"}],
        "dry_run": False,
    }
    with mcp_client(app, settings, db_session, idp) as test_client:
        asked = payload(call_tool(test_client, token(idp), "create_tasks", arguments))
        count_after_question = db_session.scalar(select(func.count()).select_from(PlanningTask))
        arguments["tasks"][0]["assignee_membership_id"] = str(first.id)
        written = payload(call_tool(test_client, token(idp), "create_tasks", arguments))
    assert asked["written"] is False
    assert "Welches Mitglied" in asked["question"]
    assert {entry["name"] for entry in asked["ambiguous"][0]["candidates"]} == {
        "Anna Beispiel",
        "Anna Muster",
    }
    assert count_after_question == 0
    assert written["tasks"][0]["assignee_membership_id"] == str(first.id)


def test_update_task_and_check_items_write_directly(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """update_task ticks off with a person and a note; check_items ticks a checklist item."""
    group = organisation_group(db_session)
    member(db_session, group, extra_roles=("organisation",))
    member(db_session, group, subject=OTHER_SUBJECT)
    project = sommerfest(db_session, group)
    bernd = named_member(db_session, group, "Bernd Muster")
    task = db_session.scalars(
        select(PlanningTask).where(PlanningTask.title == "Plakate drucken")
    ).one()
    item = db_session.scalars(select(PlanningChecklistItem)).one()
    change = {"task_id": str(task.id), "status": "done", "assignee": "Bernd", "note": "Erledigt"}
    check = {"item_ids": [str(item.id)]}
    with mcp_client(app, settings, db_session, idp) as test_client:
        refused_task = call_tool(test_client, token(idp, OTHER_SUBJECT), "update_task", change)
        refused_check = call_tool(test_client, token(idp, OTHER_SUBJECT), "check_items", check)
        changed = payload(call_tool(test_client, token(idp), "update_task", change))
        checked = payload(call_tool(test_client, token(idp), "check_items", check))
    assert "403" in error_text(refused_task)
    assert "403" in error_text(refused_check)
    assert changed["status"] == "done"
    assert changed["assignee_membership_id"] == str(bernd.id)
    assert changed["notes"][0]["note"] == "Erledigt"
    assert checked["items"][0]["checked"] is True
    db_session.refresh(item)
    assert item.checked_at is not None
    assert project.id == task.project_id


def test_plan_from_template_previews_then_creates(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The dry run shows the days and suggestions; dry_run=false creates the project."""
    group = organisation_group(db_session)
    member(db_session, group, extra_roles=("organisation",))
    member(db_session, group, subject=OTHER_SUBJECT)
    source = make_project(
        db_session, group, "Frühjahrskonzert 2026", event_starts_on=date(2026, 4, 18)
    )
    make_task(
        db_session,
        source,
        "Plakate drucken",
        assignee_name="Erika Gast",
        due_on=date(2026, 3, 28),
    )
    save_as_template(
        db_session, group, source, "Frühjahrskonzert", {"n:Erika Gast": "Werbung"}, write_back=True
    )
    db_session.commit()
    arguments = {"template": "frühjahr", "anchor": "2027-04-17"}
    with mcp_client(app, settings, db_session, idp) as test_client:
        refused = call_tool(test_client, token(idp, OTHER_SUBJECT), "plan_from_template", arguments)
        dry = payload(call_tool(test_client, token(idp), "plan_from_template", arguments))
        projects_after_dry = db_session.scalar(select(func.count()).select_from(PlanningProject))
        created = payload(
            call_tool(
                test_client, token(idp), "plan_from_template", {**arguments, "dry_run": False}
            )
        )
    assert "403" in error_text(refused)
    assert dry["written"] is False
    assert dry["name"] == "Frühjahrskonzert 2027"
    assert dry["people"]["Werbung"]["name"] == "Erika Gast"
    assert any(row["name"] == "Plakate drucken" for row in dry["rows"])
    assert projects_after_dry == 1
    assert created["project"]["name"] == "Frühjahrskonzert 2027"
    new_task = db_session.scalars(
        select(PlanningTask).where(PlanningTask.project_id == created["project"]["id"])
    ).one()
    assert (new_task.due_on, new_task.assignee_name) == (date(2027, 3, 27), "Erika Gast")


def test_match_members_prefers_the_whole_name() -> None:
    """The whole name wins; otherwise every word must be a word of the member's name."""
    members = [
        {"membership_id": "1", "name": "Anna Beispiel"},
        {"membership_id": "2", "name": "Anna Muster"},
        {"membership_id": "3", "name": "Annabell Müller"},
    ]
    assert [m["membership_id"] for m in match_members("anna beispiel", members)] == ["1"]
    assert [m["membership_id"] for m in match_members("Anna", members)] == ["1", "2"]
    assert [m["membership_id"] for m in match_members("annabell mueller", members)] == []
    assert [m["membership_id"] for m in match_members("Annabell Muller", members)] == ["3"]


def test_create_tasks_reports_broken_rules_already_in_the_dry_run(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A time without a day or off the quarter hour is named in the dry run; nothing is written."""
    group = organisation_group(db_session)
    member(db_session, group, extra_roles=("organisation",))
    project = make_project(db_session, group, "Frühjahrskonzert")
    tasks = [
        {"title": "Saal reservieren", "due_time": "18:00"},
        {"title": "Plakate drucken", "due_on": "2027-01-15", "due_time": "18:10"},
        {"title": "Proben planen", "starts_on": "2027-02-01", "due_on": "2027-01-15"},
        {"title": "Noten verteilen", "package": "Noten"},
    ]
    arguments = {"project_id": str(project.id), "tasks": tasks}
    with mcp_client(app, settings, db_session, idp) as test_client:
        dry = payload(call_tool(test_client, token(idp), "create_tasks", arguments))
        real = payload(
            call_tool(test_client, token(idp), "create_tasks", {**arguments, "dry_run": False})
        )
    for answer in (dry, real):
        assert answer["written"] is False
        assert [entry["title"] for entry in answer["errors"]] == [
            "Saal reservieren",
            "Plakate drucken",
            "Proben planen",
        ]
    assert "braucht einen Tag" in dry["errors"][0]["error"]
    assert db_session.scalar(select(func.count()).select_from(PlanningTask)) == 0
    assert db_session.scalar(select(func.count()).select_from(PlanningPackage)) == 0


def test_ambiguous_name_in_update_task_writes_nothing(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """update_task asks back for a name that fits two members and changes nothing."""
    group = organisation_group(db_session)
    member(db_session, group, extra_roles=("organisation",))
    named_member(db_session, group, "Anna Beispiel")
    named_member(db_session, group, "Anna Muster")
    project = make_project(db_session, group, "Frühjahrskonzert")
    task = make_task(db_session, project, "Plakate drucken")
    change = {"task_id": str(task.id), "assignee": "Anna", "status": "done", "note": "Fertig"}
    with mcp_client(app, settings, db_session, idp) as test_client:
        asked = payload(call_tool(test_client, token(idp), "update_task", change))
    assert asked["written"] is False
    assert "Welches Mitglied" in asked["question"]
    db_session.refresh(task)
    assert (task.status, task.assignee_membership_id, task.assignee_name) == (
        TaskStatus.OPEN,
        None,
        None,
    )
    notes = select(func.count()).select_from(ObjectEvent).where(ObjectEvent.event == "note")
    assert db_session.scalar(notes) == 0


@pytest.mark.parametrize("given", [{"people": {"Werbung": "Anna"}}, {"lead": "Anna"}])
def test_ambiguous_name_in_plan_from_template_creates_nothing(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, given: dict[str, Any]
) -> None:
    """A person or lead that fits two members returns a question, also with dry_run=false."""
    group = organisation_group(db_session)
    member(db_session, group, extra_roles=("organisation",))
    named_member(db_session, group, "Anna Beispiel")
    named_member(db_session, group, "Anna Muster")
    source = make_project(
        db_session, group, "Frühjahrskonzert 2026", event_starts_on=date(2026, 4, 18)
    )
    make_task(db_session, source, "Plakate drucken", assignee_name="Erika Gast")
    save_as_template(
        db_session, group, source, "Frühjahrskonzert", {"n:Erika Gast": "Werbung"}, write_back=True
    )
    db_session.commit()
    arguments = {"template": "Frühjahrskonzert", "anchor": "2027-04-17", "dry_run": False, **given}
    with mcp_client(app, settings, db_session, idp) as test_client:
        asked = payload(call_tool(test_client, token(idp), "plan_from_template", arguments))
    assert asked["written"] is False
    assert asked["ambiguous"][0]["name"] == "Anna"
    assert db_session.scalar(select(func.count()).select_from(PlanningProject)) == 1


def test_renamed_group_tells_the_assistant_to_reload_the_group_list(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A call below a former slug is not followed; the tool says so instead of an empty success."""
    from tutti.groups.service import rename_group_slug

    group = make_group(db_session, "beispielstadt")
    member(db_session, group)
    rename_group_slug(db_session, group, "neustadt")
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as test_client:
        result = call_tool(
            test_client,
            token(idp),
            "call_api",
            {"method": "GET", "path": "/setlists", "group": "beispielstadt"},
        )
    message = error_text(result)
    assert "umbenannt" in message and "/api/v1/g/neustadt/setlists" in message
    assert "list_groups" in message


def test_loan_tools_plan_by_default_and_write_with_dry_run_false(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """``lend``, ``extend_loan`` and ``return_loan`` only plan until ``dry_run`` is false (#872)."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    score_set = make_score_set(db_session, group, "Marsch der Probe")
    lend = {"kind": "noten.score_set", "object_id": str(score_set.id), "recipient": "Gast"}
    base = {"group": group.slug}
    with mcp_client(app, settings, db_session, idp) as test_client:
        planned = payload(call_tool(test_client, token(idp), "lend", {**base, "data": lend}))
        assert db_session.scalar(select(func.count()).select_from(Loan)) == 0
        lent = payload(
            call_tool(test_client, token(idp), "lend", {**base, "data": lend, "dry_run": False})
        )
        loan_id = lent["loan"]["id"]
        extend = {"loan_id": loan_id, "data": {"due_on": "2031-01-31"}, **base}
        extend_plan = payload(call_tool(test_client, token(idp), "extend_loan", extend))
        assert db_session.scalars(select(Loan)).one().due_on != date(2031, 1, 31)
        extended = payload(
            call_tool(test_client, token(idp), "extend_loan", {**extend, "dry_run": False})
        )
        give_back = {"loan_id": loan_id, "data": {}, **base}
        return_plan = payload(call_tool(test_client, token(idp), "return_loan", give_back))
        assert db_session.scalars(select(Loan)).one().returned_on is None
        returned = payload(
            call_tool(test_client, token(idp), "return_loan", {**give_back, "dry_run": False})
        )
    assert (planned["dry_run"], planned["written"]) == (True, False)
    assert planned["object"]["title"] == "Marsch der Probe"
    assert (lent["dry_run"], lent["written"]) == (False, True)
    assert (extend_plan["written"], extended["written"]) == (False, True)
    assert extended["loan"]["due_on"] == "2031-01-31"
    assert (return_plan["written"], returned["written"]) == (False, True)
    assert db_session.scalars(select(Loan)).one().returned_on is not None


def test_loan_dry_runs_check_kind_and_rights_like_the_write(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The dry run of the loan tools refuses an unknown kind and a member without the right."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group)
    score_set = make_score_set(db_session, group, "Marsch der Probe")
    unknown = {"kind": "other.thing", "object_id": str(score_set.id), "recipient": "Gast"}
    lend = {"kind": "noten.score_set", "object_id": str(score_set.id), "recipient": "Gast"}
    base = {"group": group.slug}
    with mcp_client(app, settings, db_session, idp) as test_client:
        refused_kind = call_tool(test_client, token(idp), "lend", {**base, "data": unknown})
        refused_lend = call_tool(
            test_client, token(idp), "lend", {**base, "data": lend, "dry_run": False}
        )
        refused_extend = call_tool(
            test_client,
            token(idp),
            "extend_loan",
            {**base, "loan_id": str(score_set.id), "data": {"due_on": "2031-01-31"}},
        )
    assert "422" in error_text(refused_kind)
    assert "403" in error_text(refused_lend)
    assert "404" in error_text(refused_extend) or "403" in error_text(refused_extend)
    assert db_session.scalar(select(func.count()).select_from(Loan)) == 0
