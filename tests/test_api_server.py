# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for GET /api/v1/server, the public description the native app reads before its login."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tutti.config import Settings
from tutti.db import get_db
from tutti.main import create_app


def _client(settings: Settings, db_session: Session) -> TestClient:
    """Starts a client of an app with the given settings.

    :param settings: Settings of the app.
    :param db_session: Session every request uses.
    :return: Test client, used as a context manager by the caller.
    """
    app = create_app(settings)
    app.dependency_overrides[get_db] = lambda: db_session
    return TestClient(app)


def test_server_describes_the_login_without_a_token(client: TestClient) -> None:
    response = client.get("/api/v1/server")

    assert response.status_code == 200
    assert response.json() == {
        "name": "Tutti",
        "api_versions": ["v1"],
        "issuer": "http://idp.test",
        "discovery_url": "http://idp.test/.well-known/openid-configuration",
        "client_id": "tutti-api",
        "audience": "tutti-api",
        "scopes": ["openid", "profile", "email", "groups"],
        "deployment_mode": "selfhost",
        "features": [
            "accounting_sync",
            "calendar_feed",
            "committee_sync",
            "group_slug_redirects",
            "idempotency_keys",
            "inventory_sync",
            "organisation_sync",
            "register_sync",
            "score_sync",
            "short_links",
        ],
        "source_url": "https://example.org/tutti",
        "short_link_url": "http://testserver/l/{code}",
        "app_redirect_uri": "tutti://oauth",
        "mcp": None,
        "languages": ["de", "en"],
        "default_language": "de",
    }


def test_server_names_its_own_client_and_switched_on_features(
    settings: Settings, db_session: Session
) -> None:
    custom = settings.model_copy(
        update={
            "oidc_api_client_id": "app-client",
            "instance_name": "Noten Beispielstadt",
            "quotas_enabled": True,
            "oidc_issuer": "https://id.example.org/",
        }
    )
    with _client(custom, db_session) as client:
        body = client.get("/api/v1/server").json()

    assert body["client_id"] == "app-client"
    assert body["audience"] == "tutti-api"
    assert body["name"] == "Noten Beispielstadt"
    assert body["deployment_mode"] == "selfhost"
    assert body["discovery_url"] == "https://id.example.org/.well-known/openid-configuration"
    assert "quotas" in body["features"]


def test_old_deployment_mode_variable_is_ignored(
    settings: Settings, db_session: Session, monkeypatch
) -> None:
    """A former DEPLOYMENT_MODE=public neither breaks the start nor changes the reported mode."""
    monkeypatch.setenv("DEPLOYMENT_MODE", "public")
    reloaded = Settings(**settings.model_dump())
    with _client(reloaded, db_session) as client:
        body = client.get("/api/v1/server").json()

    assert body["deployment_mode"] == "selfhost"


def test_server_scopes_default_to_the_web_login_scopes(client: TestClient) -> None:
    """Without OIDC_API_SCOPES the app is told the scopes of the web login."""
    assert client.get("/api/v1/server").json()["scopes"] == [
        "openid",
        "profile",
        "email",
        "groups",
    ]


def test_server_scopes_follow_oidc_api_scopes(settings: Settings, db_session: Session) -> None:
    """OIDC_API_SCOPES replaces the default scopes in the description of the server."""
    custom = settings.model_copy(update={"oidc_api_scopes": ["openid", "api://abc/access_as_user"]})
    with _client(custom, db_session) as client:
        body = client.get("/api/v1/server").json()

    assert body["scopes"] == ["openid", "api://abc/access_as_user"]


def test_server_holds_no_secret(client: TestClient, settings: Settings) -> None:
    text = client.get("/api/v1/server").text

    for secret in (settings.secret_key, settings.oidc_client_secret):
        assert secret.get_secret_value() not in text
    assert settings.database_url not in text


def test_server_is_404_when_the_api_is_off(settings: Settings, db_session: Session) -> None:
    with _client(settings.model_copy(update={"oidc_api_audience": ""}), db_session) as client:
        assert client.get("/api/v1/server").status_code == 404


def test_server_has_no_mcp_block_without_client_id(settings: Settings, db_session: Session) -> None:
    """Without MCP_OIDC_CLIENT_ID the ``mcp`` key of /server is null (#456)."""
    with _client(settings, db_session) as client:
        body = client.get("/api/v1/server").json()

    assert body["mcp"] is None


def test_server_names_the_mcp_server_and_assistants(
    settings: Settings, db_session: Session
) -> None:
    """With a client id, /server gives url, client id and the assistants in order (#456)."""
    custom = settings.model_copy(
        update={
            "mcp_oidc_client_id": "tutti-mcp",
            "mcp_public_url": "https://mcp.example.org/mcp",
            "mcp_assistants": ["claude", "chatgpt"],
        }
    )
    with _client(custom, db_session) as client:
        body = client.get("/api/v1/server").json()

    assert body["mcp"] == {
        "url": "https://mcp.example.org/mcp",
        "client_id": "tutti-mcp",
        "gateway": False,
        "assistants": [
            {"key": "claude", "label": "Claude"},
            {"key": "chatgpt", "label": "ChatGPT"},
        ],
    }


def test_server_names_the_gateway_address_and_no_client_id(
    settings: Settings, db_session: Session
) -> None:
    """Behind a gateway /server names its address, no client id, and marks the gateway (#456)."""
    custom = settings.model_copy(
        update={
            "mcp_gateway_url": "https://gateway.example.org/Tutti/mcp",
            "mcp_oidc_client_id": "tutti-mcp",
            "mcp_public_url": "http://mcp:8000/mcp",
            "mcp_assistants": ["claude"],
        }
    )
    with _client(custom, db_session) as client:
        body = client.get("/api/v1/server").json()

    assert body["mcp"] == {
        "url": "https://gateway.example.org/Tutti/mcp",
        "client_id": None,
        "gateway": True,
        "assistants": [{"key": "claude", "label": "Claude"}],
    }
