# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the token relay of the MCP server for Microsoft Entra ID (#1379).

The fake provider stands in for Entra: its discovery document names the token endpoint, and
``FakeIdp.forms`` holds what arrives there.
"""

import logging
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI
from sqlalchemy.orm import Session
from starlette.testclient import TestClient

from tests.api_helpers import FakeIdp
from tests.test_mcp_server import HEADERS, MCP_AUDIENCE, PUBLIC_URL, SUBJECT, mcp_client
from tutti.config import Settings
from tutti.mcp_server import entra_relay
from tutti.mcp_server.entra_relay import MAX_BODY_BYTES
from tutti.ratelimit import Limit

TENANT = "https://login.microsoftonline.com/00000000-0000-0000-0000-000000000001/v2.0"
SCOPES = ["openid", "profile", "offline_access", "https://tutti.example/mcp/access"]
METADATA = "/.well-known/oauth-authorization-server/mcp"
RENEWAL = {"grant_type": "refresh_token", "client_id": MCP_AUDIENCE, "refresh_token": "geheim-1"}


@pytest.fixture
def idp() -> FakeIdp:
    """Fake Entra tenant.

    :return: The provider.
    """
    return FakeIdp(TENANT)


@pytest.fixture
def entra(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> Iterator[TestClient]:
    """MCP server of an installation with Entra.

    :param app: Test app.
    :param settings: Settings of the test.
    :param db_session: Session of the test transaction.
    :param idp: Fake Entra tenant.
    :return: Iterator yielding a test client of the MCP app.
    """
    with entra_client(app, settings, db_session, idp) as client:
        yield client


@contextmanager
def entra_client(
    app: FastAPI, settings: Settings, db: Session, idp: FakeIdp, **changes: Any
) -> Iterator[TestClient]:
    """Starts the MCP server with the settings of an installation with Entra.

    :param app: Test app.
    :param settings: Settings of the test.
    :param db: Session of the test transaction.
    :param idp: Fake Entra tenant.
    :param changes: Settings that replace the ones for Entra.
    :return: Context manager yielding a test client of the MCP app.
    """
    names = {
        "oidc_provider": "entra",
        "oidc_issuer": TENANT,
        "oidc_groups_claim": "roles",
        "oidc_api_scopes": SCOPES,
    }
    with mcp_client(app, settings, db, idp, **(names | changes)) as client:
        yield client


def test_entra_metadata_name_this_server_with_its_token_endpoint(entra: TestClient) -> None:
    """Members sign in at Entra, only the token endpoint is the one of the MCP server."""
    resource = entra.get("/.well-known/oauth-protected-resource/mcp").json()
    server = entra.get(METADATA)
    assert resource["authorization_servers"] == [PUBLIC_URL]
    assert server.status_code == 200
    names = server.json()
    assert names["issuer"] == PUBLIC_URL
    assert names["token_endpoint"] == f"{PUBLIC_URL}/token"
    assert names["authorization_endpoint"] == f"{TENANT}/authorize"
    assert names["jwks_uri"] == f"{TENANT}/jwks"
    assert names["code_challenge_methods_supported"] == ["S256"]
    assert names["token_endpoint_auth_methods_supported"] == ["none"]
    assert names["scopes_supported"] == SCOPES
    # The place below /mcp reaches the server through a proxy that knows only the older paths
    assert entra.get("/mcp/.well-known/openid-configuration").json() == names


def test_a_public_address_with_another_path_has_its_own_metadata(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Behind a proxy that serves the server elsewhere the addresses follow MCP_PUBLIC_URL."""
    url = "https://mcp.example/tutti/mcp"
    with entra_client(app, settings, db_session, idp, mcp_public_url=url) as client:
        names = client.get("/.well-known/oauth-authorization-server/tutti/mcp").json()
        renewed = client.post("/tutti/mcp/token", data=RENEWAL)
    assert (names["issuer"], names["token_endpoint"]) == (url, f"{url}/token")
    assert renewed.status_code == 200


def test_a_renewal_without_scopes_gets_the_ones_of_the_server(
    entra: TestClient, idp: FakeIdp
) -> None:
    """Without them Entra answers AADSTS90009; an empty field counts as none."""
    for form in (RENEWAL, RENEWAL | {"scope": ""}):
        answer = entra.post("/mcp/token", data=form)
        assert answer.status_code == 200
        assert answer.json() == {"access_token": "new", "expires_in": 3600}
        assert answer.headers["cache-control"] == "no-store"
    assert idp.forms == [RENEWAL | {"scope": " ".join(SCOPES)}] * 2


def test_other_token_requests_reach_entra_unchanged(entra: TestClient, idp: FakeIdp) -> None:
    """Scopes a client names stay, and so does the exchange of the code; other fields stay out."""
    named = RENEWAL | {"scope": "openid", "resource": PUBLIC_URL}
    code = {
        "grant_type": "authorization_code",
        "client_id": MCP_AUDIENCE,
        "code": "code-1",
        "code_verifier": "x" * 43,
        "redirect_uri": "https://claude.ai/api/mcp/auth_callback",
        "resource": PUBLIC_URL,
    }
    assert entra.post("/mcp/token", data=named).status_code == 200
    assert entra.post("/mcp/token", data=code | {"username": "x"}).status_code == 200
    assert idp.forms == [named, code]


def test_the_client_id_of_the_profile_page_is_taken_too(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """MCP_OIDC_CLIENT_ID may name a client next to the audience."""
    with entra_client(app, settings, db_session, idp, mcp_oidc_client_id="client-2") as client:
        answer = client.post("/mcp/token", data=RENEWAL | {"client_id": "client-2"})
    assert answer.status_code == 200


@pytest.mark.parametrize(
    ("form", "error"),
    [
        (RENEWAL | {"client_id": "fremd"}, "invalid_client"),
        ({"grant_type": "refresh_token", "refresh_token": "geheim-1"}, "invalid_client"),
        (RENEWAL | {"grant_type": "client_credentials"}, "unsupported_grant_type"),
        (RENEWAL | {"grant_type": "password"}, "unsupported_grant_type"),
        ({}, "unsupported_grant_type"),
        (RENEWAL | {"scope": ["openid", "email"]}, "invalid_request"),
        ({f"feld{number}": "1" for number in range(40)}, "invalid_request"),
    ],
)
def test_requests_of_others_never_reach_entra(
    entra: TestClient, idp: FakeIdp, form: dict[str, Any], error: str
) -> None:
    """The relay serves the clients of this installation and the two grants of an assistant."""
    answer = entra.post("/mcp/token", data=form, headers={"Content-Type": FORM})
    assert answer.status_code == 400
    assert answer.json()["error"] == error
    assert idp.forms == []


FORM = "application/x-www-form-urlencoded"


def test_a_body_that_is_no_small_form_is_refused(entra: TestClient, idp: FakeIdp) -> None:
    """JSON, broken text and a huge body stop here; reading ends at the limit."""
    assert entra.post("/mcp/token", json=RENEWAL).status_code == 400
    broken = entra.post("/mcp/token", content=b"\xff\xfe", headers={"Content-Type": FORM})
    huge = entra.post(
        "/mcp/token", content=b"a=" + b"x" * MAX_BODY_BYTES, headers={"Content-Type": FORM}
    )
    assert (broken.status_code, huge.status_code) == (400, 413)
    assert idp.forms == []


def test_a_refusal_of_entra_reaches_the_client(
    entra: TestClient, idp: FakeIdp, caplog: pytest.LogCaptureFixture
) -> None:
    """The client learns that it has to sign in again; the log has the number and no token."""
    refusal = {
        "error": "invalid_grant",
        "error_description": "AADSTS700082: The refresh token of anna@example.org has expired",
        "error_codes": [700082],
    }
    idp.token_answer = httpx2.Response(400, json=refusal)
    with caplog.at_level(logging.DEBUG):
        answer = entra.post("/mcp/token", data=RENEWAL)
    assert (answer.status_code, answer.json()) == (400, refusal)
    assert "700082" in caplog.text
    assert "geheim-1" not in caplog.text
    assert "anna@example.org" not in caplog.text


@pytest.mark.parametrize("failure", ["down", "slow", "busy", "page"])
def test_an_outage_of_entra_keeps_the_sign_in(
    entra: TestClient, idp: FakeIdp, caplog: pytest.LogCaptureFixture, failure: str
) -> None:
    """503 makes the client try again with the same token, whatever is wrong at Entra."""
    assert entra.get(METADATA).status_code == 200
    if failure in ("down", "slow"):
        setattr(idp, failure, True)
    else:
        idp.token_answer = {
            "busy": httpx2.Response(429, json={"error": "busy"}),
            "page": httpx2.Response(200, text="<html>Wartung</html>"),
        }[failure]
    with caplog.at_level(logging.DEBUG):
        answer = entra.post("/mcp/token", data=RENEWAL)
    assert answer.status_code == 503
    assert answer.json()["error"] == "temporarily_unavailable"
    assert int(answer.headers["retry-after"]) > 0
    assert "geheim-1" not in caplog.text


def test_cookies_of_entra_do_not_reach_the_next_member(entra: TestClient, idp: FakeIdp) -> None:
    """All members share one HTTP client, a cookie set for one stays out of the others' requests."""
    idp.token_answer = httpx2.Response(
        200, json={"access_token": "new"}, headers={"Set-Cookie": "sitzung=anna; Path=/"}
    )
    first = entra.post("/mcp/token", data=RENEWAL)
    entra.post("/mcp/token", data=RENEWAL)
    assert "set-cookie" not in first.headers
    assert len(idp.forms) == 2
    assert idp.cookies == [None, None]


def test_a_slow_entra_does_not_take_all_threads(
    entra: TestClient, idp: FakeIdp, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Beyond the limit a renewal gets its 503 at once, and the place is free again afterwards."""
    monkeypatch.setattr(entra_relay, "MAX_FORWARDS", 1)
    waiting, go_on = threading.Event(), threading.Event()
    forward = entra_relay._forward

    def slow(*args: Any) -> Any:
        """Waits like a request to an Entra that does not answer.

        :param args: Arguments of ``_forward``.
        :return: Its answer, once the test lets it go on.
        """
        waiting.set()
        assert go_on.wait(10)
        return forward(*args)

    monkeypatch.setattr(entra_relay, "_forward", slow)
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(entra.post, "/mcp/token", data=RENEWAL)
        assert waiting.wait(10)
        second = entra.post("/mcp/token", data=RENEWAL)
        go_on.set()
        assert first.result(10).status_code == 200
    assert second.status_code == 503
    assert int(second.headers["retry-after"]) > 0
    assert entra.post("/mcp/token", data=RENEWAL).status_code == 200


def test_metadata_wait_for_entra(entra: TestClient, idp: FakeIdp) -> None:
    """Without the document of Entra there is no sign-in to describe."""
    idp.down = True
    assert entra.get(METADATA).status_code == 503
    assert entra.post("/mcp/token", data=RENEWAL).status_code == 503


def test_token_requests_are_limited_per_address(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The endpoint needs no sign-in, so one address cannot send requests without end."""
    with entra_client(app, settings, db_session, idp, rate_limits_enabled=True) as client:
        app.state.rate_limits = app.state.rate_limits | {"mcp_token": Limit(2, 60)}
        answers = [client.post("/mcp/token", data=RENEWAL) for _ in range(3)]
    assert [answer.status_code for answer in answers] == [200, 200, 429]
    assert answers[-1].headers["retry-after"] == "60"
    assert len(idp.forms) == 2


def test_a_renewed_token_opens_the_server(entra: TestClient, idp: FakeIdp) -> None:
    """The tokens are still those of Entra, checked like before."""
    fresh = idp.token(aud=MCP_AUDIENCE, sub=SUBJECT, oid="oid-1", name="Anna")
    idp.token_answer = httpx2.Response(200, json={"access_token": fresh})
    bearer = entra.post("/mcp/token", data=RENEWAL).json()["access_token"]
    listed = entra.post(
        "/mcp",
        headers={**HEADERS, "Authorization": f"Bearer {bearer}"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
    )
    assert listed.status_code == 200


def test_other_providers_have_no_relay(
    app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """Their clients renew tokens at the provider; 404 tells them that nothing is here."""
    with mcp_client(app, settings, db_session, FakeIdp()) as client:
        assert client.get(METADATA).status_code == 404
        assert client.post("/mcp/token", data=RENEWAL).status_code == 404
