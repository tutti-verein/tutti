# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the MCP settings and ``tutti.mcp_setup`` (#456): list parsing, address, client id.

The settings tests build ``Settings(...)`` so the validator of ``MCP_ASSISTANTS`` runs and need no
database; the profile tests at the end render the page on the test database.
"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, use_fake_idp
from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.db import get_db
from tutti.main import create_app
from tutti.mcp_setup import (
    GUIDE_URL,
    configured_assistants,
    connect_url,
    mcp_enabled,
    mcp_setup_context,
    member_client_id,
    public_url,
)
from tutti.models import Role


def make_settings(tmp_path: Path, **values: object) -> Settings:
    """Builds validated settings with the required fields and the given MCP values.

    :param tmp_path: Directory used as data directory.
    :param values: Further settings, e.g. ``mcp_assistants="claude"``.
    :return: The settings, independent of any local .env file.
    """
    base: dict[str, object] = {
        "_env_file": None,
        "base_url": "https://tutti.example.org",
        "database_url": "postgresql+psycopg://u:p@localhost/none",
        "secret_key": "test-secret-key",
        "data_dir": tmp_path,
        "oidc_issuer": "http://idp.test",
        "oidc_client_id": "tutti",
        "oidc_client_secret": "test-client-secret",
    }
    return Settings(**(base | values))  # type: ignore[arg-type]


def test_assistants_ignore_case_spaces_and_duplicates_and_keep_order(tmp_path: Path) -> None:
    """The list is trimmed, lower-cased, de-duplicated and keeps the order of the operator."""
    settings = make_settings(tmp_path, mcp_assistants=" ChatGPT, claude ,CHATGPT,, gemini ")

    assert settings.mcp_assistants == ["chatgpt", "claude", "gemini"]


def test_assistants_empty_gives_empty_list(tmp_path: Path) -> None:
    """An empty MCP_ASSISTANTS names no assistant."""
    assert make_settings(tmp_path, mcp_assistants="").mcp_assistants == []
    assert make_settings(tmp_path).mcp_assistants == []


def test_unknown_assistant_is_refused_and_named(tmp_path: Path) -> None:
    """A typo fails the start and the message names the unknown key."""
    with pytest.raises(ValidationError, match="clod"):
        make_settings(tmp_path, mcp_assistants="claude,clod")


def test_public_url_defaults_to_base_url_without_slash_plus_mcp(tmp_path: Path) -> None:
    """Without MCP_PUBLIC_URL the address is BASE_URL, no trailing slash, plus /mcp."""
    settings = make_settings(tmp_path, base_url="https://tutti.example.org/")

    assert public_url(settings) == "https://tutti.example.org/mcp"


def test_public_url_prefers_the_explicit_address(tmp_path: Path) -> None:
    """MCP_PUBLIC_URL wins over BASE_URL."""
    settings = make_settings(tmp_path, mcp_public_url="https://mcp.example.org/x")

    assert public_url(settings) == "https://mcp.example.org/x"


def test_mcp_enabled_needs_a_client_id_without_gateway(tmp_path: Path) -> None:
    """The feature is on only with a client id, blanks do not count."""
    assert not mcp_enabled(make_settings(tmp_path))
    assert not mcp_enabled(make_settings(tmp_path, mcp_oidc_client_id="   "))
    assert mcp_enabled(make_settings(tmp_path, mcp_oidc_client_id="tutti-mcp"))


def test_gateway_url_alone_enables_the_section(tmp_path: Path) -> None:
    """Behind a gateway no client id is needed, the gateway holds the client."""
    settings = make_settings(tmp_path, mcp_gateway_url=" https://gateway.example.org/Tutti/mcp ")

    assert mcp_enabled(settings)
    assert connect_url(settings) == "https://gateway.example.org/Tutti/mcp"


def test_gateway_url_replaces_public_url_and_client_id(tmp_path: Path) -> None:
    """With a gateway the internal MCP_PUBLIC_URL and the client id stay off the page."""
    settings = make_settings(
        tmp_path,
        mcp_gateway_url="https://gateway.example.org/Tutti/mcp",
        mcp_public_url="http://mcp:8000/mcp",
        mcp_oidc_client_id="tutti-mcp",
    )

    assert connect_url(settings) == "https://gateway.example.org/Tutti/mcp"
    assert member_client_id(settings) == ""
    assert public_url(settings) == "http://mcp:8000/mcp"


def test_without_gateway_the_address_is_the_server(tmp_path: Path) -> None:
    """Directly, members enter the public address of the server and the client id."""
    settings = make_settings(tmp_path, mcp_oidc_client_id=" tutti-mcp ")

    assert connect_url(settings) == "https://tutti.example.org/mcp"
    assert member_client_id(settings) == "tutti-mcp"


def test_configured_assistants_keep_the_order_with_labels(tmp_path: Path) -> None:
    """The assistants come as objects in the order of MCP_ASSISTANTS."""
    settings = make_settings(tmp_path, mcp_assistants="chatgpt,claude")

    assert [(a.key, a.label) for a in configured_assistants(settings)] == [
        ("chatgpt", "ChatGPT"),
        ("claude", "Claude"),
    ]


def test_setup_context_collects_the_values_of_the_page(tmp_path: Path) -> None:
    """The context holds address, client id, assistants and the link to the guide."""
    settings = make_settings(
        tmp_path, mcp_oidc_client_id="tutti-mcp", mcp_assistants="claude,gemini"
    )

    context = mcp_setup_context(settings)

    assert context["mcp_enabled"] is True
    assert context["mcp_url"] == "https://tutti.example.org/mcp"
    assert context["mcp_client_id"] == "tutti-mcp"
    assert [a.key for a in context["mcp_assistants"]] == ["claude", "gemini"]  # type: ignore[attr-defined]
    assert context["mcp_guide_url"] == GUIDE_URL
    assert context["mcp_gateway"] is False


def test_setup_context_without_client_id(tmp_path: Path) -> None:
    """Without client id the section is off and there is no client id to show."""
    context = mcp_setup_context(make_settings(tmp_path, mcp_assistants="gemini"))

    assert context["mcp_enabled"] is False
    assert context["mcp_client_id"] == ""


# --- profile page ---------------------------------------------------------------------------

CLIENT_ID = "3f2b8c1e-5d4a-4e7b-9a1c-0e6f2d8b7c55"
MCP_URL = "https://tutti.beispielstadt.example/mcp"


def profile_page(settings: Settings, db_session: Session, **changes: object) -> str:
    """Renders the profile page of a plain member with changed settings.

    :param settings: Test settings.
    :param db_session: Session of the test.
    :param changes: Settings to change.
    :return: The HTML of the page.
    """
    group = make_group(db_session, "beispiel", "Beispielstadt")
    member = make_user(db_session, "Mitglied")
    add_member(db_session, group, member, Role.MEMBER)
    with client_with(settings, db_session, **changes) as client:
        log_in(client, member, settings)
        response = client.get("/g/beispiel/profile")
    assert response.status_code == 200
    return response.text


def test_profile_has_no_assistant_section_without_client_id(
    settings: Settings, db_session: Session
) -> None:
    """Without ``MCP_OIDC_CLIENT_ID`` the profile shows nothing about assistants."""
    page = profile_page(settings, db_session, mcp_oidc_client_id="")

    assert "KI-Assistent verbinden" not in page
    assert "copy.js" not in page


def test_profile_shows_address_client_id_assistants_and_the_guide(
    settings: Settings, db_session: Session
) -> None:
    """With a client id the member sees address, client id, icons and the link to the guide."""
    page = profile_page(
        settings,
        db_session,
        mcp_oidc_client_id=CLIENT_ID,
        mcp_public_url=MCP_URL,
        mcp_assistants=["claude", "chatgpt"],
    )

    assert "KI-Assistent verbinden" in page
    assert f">{MCP_URL}</code>" in page
    assert f">{CLIENT_ID}</code>" in page
    assert "Eingerichtet für:" in page
    assert 'class="bi bi-claude"' in page
    assert 'class="bi bi-openai"' in page
    assert f'href="{GUIDE_URL}"' in page
    assert "copy.js" in page


def test_profile_without_assistants_shows_no_icons(settings: Settings, db_session: Session) -> None:
    """No ``MCP_ASSISTANTS``: no icons, address, client id and the guide remain."""
    page = profile_page(settings, db_session, mcp_oidc_client_id=CLIENT_ID)

    assert "KI-Assistent verbinden" in page
    assert "Eingerichtet für:" not in page
    assert f">{CLIENT_ID}</code>" in page
    assert f'href="{GUIDE_URL}"' in page


def test_profile_behind_a_gateway_shows_its_address_and_no_client_id(
    settings: Settings, db_session: Session
) -> None:
    """``MCP_GATEWAY_URL``: the gateway's address, the hint, no client id, no internal address."""
    gateway = "https://gateway.beispielstadt.example/Tutti/mcp"
    page = profile_page(
        settings,
        db_session,
        mcp_gateway_url=gateway,
        mcp_public_url="http://tutti-mcp:8000/mcp",
        mcp_oidc_client_id=CLIENT_ID,
        mcp_assistants=["claude"],
    )

    assert "KI-Assistent verbinden" in page
    assert f">{gateway}</code>" in page
    assert "MCP-Gateway" in page
    assert "Client-ID" in page  # only in the hint that none is needed
    assert CLIENT_ID not in page
    assert "tutti-mcp:8000" not in page
    assert 'class="bi bi-claude"' in page


def client_with(settings: Settings, db_session: Session, **changes: object) -> TestClient:
    """Builds a test client for an app with changed settings on the test session.

    :param settings: Test settings.
    :param db_session: Session of the test.
    :param changes: Settings to change.
    :return: The client (use it as a context manager).
    """
    changed = settings.model_copy(update=changes)
    application = create_app(changed)
    application.dependency_overrides[get_db] = lambda: db_session
    use_fake_idp(application, changed, FakeIdp())
    return TestClient(application)
