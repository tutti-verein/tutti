# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the provider presets (OIDC_PROVIDER) and the start checks of the settings.

They build `Settings` directly, so no database is needed. Covered are the defaults of each
provider, that explicit values win over the preset, and the refusals that keep a wrong issuer or
API setup from opening or breaking the login.
"""

from pathlib import Path

import pytest
from pydantic import ValidationError

from tutti.auth.providers import APP_REDIRECT_URI, warn_about_app_login
from tutti.config import Settings

TENANT = "0b5c3f1e-7a2d-4c8e-9f10-123456789abc"
ENTRA_ISSUER = f"https://login.microsoftonline.com/{TENANT}/v2.0"


def build(tmp_path: Path, **overrides: object) -> Settings:
    """Builds settings independent of any .env file, with only the given fields changed.

    :param tmp_path: temporary directory used as data directory
    :param overrides: fields that replace or extend the fixed test values
    :return: the validated settings
    :raises ValidationError: when the values are refused
    """
    values: dict[str, object] = {
        "_env_file": None,
        "database_url": "postgresql://unused",
        "secret_key": "test-secret-key",
        "data_dir": tmp_path / "data",
        "oidc_issuer": "https://idp.example.org",
        "oidc_client_id": "tutti",
        "oidc_client_secret": "test-client-secret",
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def test_pocketid_is_the_default_with_groups_scope(tmp_path: Path) -> None:
    """Without OIDC_PROVIDER the PocketID preset applies: groups scope and claim, userinfo on."""
    settings = build(tmp_path)

    assert settings.oidc_provider == "pocketid"
    assert settings.oidc_scopes == ["openid", "profile", "email", "groups"]
    assert settings.oidc_groups_claim == "groups"
    assert settings.oidc_api_scopes == settings.oidc_scopes
    assert settings.api_userinfo is True


def test_entra_uses_roles_and_no_groups_scope(tmp_path: Path) -> None:
    """Entra: scopes without groups plus User.Read for the photo (#611), roles, no userinfo."""
    settings = build(tmp_path, oidc_provider="entra", oidc_issuer=ENTRA_ISSUER)

    assert settings.oidc_scopes == ["openid", "profile", "email", "User.Read"]
    assert settings.oidc_api_scopes == ["openid", "profile", "email"]
    assert settings.oidc_groups_claim == "roles"
    assert settings.api_userinfo is False


AUTHENTIK_ISSUER = "https://auth.example.org/application/o/tutti/"


def test_authentik_takes_groups_from_the_profile_scope(tmp_path: Path) -> None:
    """Authentik has no groups scope, the groups claim comes with profile."""
    settings = build(tmp_path, oidc_provider="authentik", oidc_issuer=AUTHENTIK_ISSUER)

    assert settings.oidc_scopes == ["openid", "profile", "email"]
    assert settings.oidc_groups_claim == "groups"
    assert settings.api_userinfo is True


def test_authelia_asks_for_the_groups_scope(tmp_path: Path) -> None:
    """Authelia takes the groups scope and claim and may complete API tokens from userinfo."""
    settings = build(tmp_path, oidc_provider="authelia", oidc_issuer="https://auth.example.org")

    assert settings.oidc_scopes == ["openid", "profile", "email", "groups"]
    assert settings.oidc_groups_claim == "groups"
    assert settings.api_userinfo is True


@pytest.mark.parametrize(
    "issuer",
    [
        "https://auth.example.org/application/o/tutti",
        "https://auth.example.org/",
        "https://auth.example.org/application/o/",
        "https://auth.example.org/application/o/tutti/extra/",
    ],
)
def test_authentik_refuses_issuers_that_are_not_one_application(
    tmp_path: Path, issuer: str
) -> None:
    """Only the per-application issuer with its trailing slash matches Authentik's tokens."""
    with pytest.raises(ValidationError):
        build(tmp_path, oidc_provider="authentik", oidc_issuer=issuer)


def test_authentik_checks_the_api_issuer_as_well(tmp_path: Path) -> None:
    """A separate issuer of the native app is held to the same rule."""
    with pytest.raises(ValidationError):
        build(
            tmp_path,
            oidc_provider="authentik",
            oidc_issuer=AUTHENTIK_ISSUER,
            oidc_api_issuer="https://auth.example.org/application/o/tutti-app",
        )


def test_api_issuer_defaults_to_the_login_issuer(tmp_path: Path) -> None:
    """Without OIDC_API_ISSUER the API checks tokens of the login issuer."""
    settings = build(tmp_path)

    assert settings.api_issuer == "https://idp.example.org"


def test_api_issuer_can_name_the_application_of_the_native_app(tmp_path: Path) -> None:
    """OIDC_API_ISSUER names the issuer of the native app's own application."""
    app_issuer = "https://auth.example.org/application/o/tutti-app/"
    settings = build(
        tmp_path,
        oidc_provider="authentik",
        oidc_issuer=AUTHENTIK_ISSUER,
        oidc_api_issuer=app_issuer,
    )

    assert settings.api_issuer == app_issuer


def test_scopes_string_is_split_at_commas_and_spaces(tmp_path: Path) -> None:
    """OIDC_SCOPES given as one string is split at commas and spaces, in order."""
    settings = build(tmp_path, oidc_scopes="openid,profile  email")

    assert settings.oidc_scopes == ["openid", "profile", "email"]


def test_explicit_values_win_over_the_preset(tmp_path: Path) -> None:
    """Explicit groups claim and API scopes are kept, the preset only fills empty values."""
    settings = build(
        tmp_path,
        oidc_groups_claim="memberOf",
        oidc_api_scopes="openid api",
    )

    assert settings.oidc_groups_claim == "memberOf"
    assert settings.oidc_api_scopes == ["openid", "api"]
    assert settings.oidc_scopes == ["openid", "profile", "email", "groups"]


@pytest.mark.parametrize(
    "issuer",
    [
        "https://login.microsoftonline.com/common/v2.0",
        "https://login.microsoftonline.com/organizations/v2.0",
        "https://login.microsoftonline.com/consumers/v2.0",
        "https://login.microsoftonline.com/{tenantid}/v2.0",
        f"https://login.microsoftonline.com/{TENANT}",
        f"http://login.microsoftonline.com/{TENANT}/v2.0",
        f"https://login.microsoftonline.com/{TENANT}/v2.0/",
        "https://login.microsoftonline.com/beispielstadt.onmicrosoft.com/v2.0",
        f"https://sts.windows.net/{TENANT}/",
    ],
)
def test_entra_refuses_issuers_that_are_not_one_tenant(tmp_path: Path, issuer: str) -> None:
    """Entra is refused at start unless the issuer is the https v2.0 issuer of one tenant."""
    with pytest.raises(ValidationError):
        build(tmp_path, oidc_provider="entra", oidc_issuer=issuer)


def test_entra_api_needs_api_scope(tmp_path: Path) -> None:
    """Entra with an API audience but without API scopes is refused, graph tokens never fit."""
    with pytest.raises(ValidationError):
        build(
            tmp_path,
            oidc_provider="entra",
            oidc_issuer=ENTRA_ISSUER,
            oidc_api_audience="api://abc",
        )


def test_entra_api_with_api_scope_is_accepted(tmp_path: Path) -> None:
    """Entra with an audience and the scope of the exposed API starts."""
    settings = build(
        tmp_path,
        oidc_provider="entra",
        oidc_issuer=ENTRA_ISSUER,
        oidc_api_audience="api://abc",
        oidc_api_scopes="api://abc/access_as_user",
    )

    assert settings.oidc_api_scopes == ["api://abc/access_as_user"]


def test_entra_without_api_audience_needs_no_api_scope(tmp_path: Path) -> None:
    """Entra with the API switched off (no audience) starts without API scopes."""
    settings = build(tmp_path, oidc_provider="entra", oidc_issuer=ENTRA_ISSUER)

    assert settings.oidc_api_audience == ""


def test_required_groups_string_is_split_and_cleaned(tmp_path: Path) -> None:
    """OIDC_REQUIRED_GROUPS as "a, b,," becomes the list a, b without empty entries."""
    settings = build(tmp_path, oidc_required_groups="a, b,,")

    assert settings.oidc_required_groups == ["a", "b"]


def test_settings_are_read_from_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Provider, issuer and scopes come from environment variables when not passed in code."""
    monkeypatch.setenv("OIDC_PROVIDER", "entra")
    monkeypatch.setenv("OIDC_ISSUER", ENTRA_ISSUER)
    monkeypatch.setenv("OIDC_SCOPES", "openid profile")
    monkeypatch.setenv("OIDC_REQUIRED_GROUPS", "x, y")

    settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        database_url="postgresql://unused",
        secret_key="test-secret-key",
        data_dir=tmp_path / "data",
        oidc_client_id="tutti",
        oidc_client_secret="test-client-secret",
    )

    assert settings.oidc_provider == "entra"
    assert settings.oidc_issuer == ENTRA_ISSUER
    assert settings.oidc_scopes == ["openid", "profile"]
    assert settings.oidc_groups_claim == "roles"
    assert settings.oidc_required_groups == ["x", "y"]


def test_entra_refuses_an_api_scope_among_the_login_scopes(tmp_path: Path) -> None:
    """An api:// scope in OIDC_SCOPES would take Graph's userinfo away from the web login."""
    with pytest.raises(ValidationError):
        build(
            tmp_path,
            oidc_provider="entra",
            oidc_issuer=ENTRA_ISSUER,
            oidc_scopes="openid profile api://abc/access_as_user",
        )


@pytest.mark.parametrize(
    ("provider", "issuer", "subject"),
    [
        ("pocketid", "https://idp.example.org", "sub"),
        ("generic", "https://idp.example.org", "sub"),
        ("authentik", AUTHENTIK_ISSUER, "sub"),
        ("authelia", "https://auth.example.org", "sub"),
        ("entra", ENTRA_ISSUER, "oid"),
    ],
)
def test_subject_claim_follows_the_provider(
    tmp_path: Path, provider: str, issuer: str, subject: str
) -> None:
    """Each preset names the claim that holds the same identity in ID and access tokens."""
    settings = build(tmp_path, oidc_provider=provider, oidc_issuer=issuer)

    assert settings.subject_claim == subject


@pytest.mark.parametrize(
    ("provider", "issuer", "api_issuer"),
    [
        (
            "entra",
            ENTRA_ISSUER,
            "https://login.microsoftonline.com/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee/v2.0",
        ),
        ("pocketid", "https://idp.example.org", "https://other.example.org"),
        ("authelia", "https://auth.example.org", "https://other.example.org"),
        ("authentik", AUTHENTIK_ISSUER, "https://other.example.org/application/o/tutti-app/"),
    ],
)
def test_api_issuer_refuses_a_foreign_source(
    tmp_path: Path, provider: str, issuer: str, api_issuer: str
) -> None:
    """A separate API issuer is only an Authentik application on the host of the login."""
    with pytest.raises(ValidationError):
        build(tmp_path, oidc_provider=provider, oidc_issuer=issuer, oidc_api_issuer=api_issuer)


def test_api_issuer_equal_to_the_login_issuer_is_fine(tmp_path: Path) -> None:
    """Setting OIDC_API_ISSUER to OIDC_ISSUER changes nothing and is accepted."""
    settings = build(
        tmp_path, oidc_issuer="https://idp.example.org", oidc_api_issuer="https://idp.example.org"
    )

    assert settings.api_issuer == "https://idp.example.org"


def test_authelia_with_api_warns_that_the_apps_cannot_log_in(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Authelia accepts no tutti://oauth redirect, the start warns but does not refuse (#257)."""
    with caplog.at_level("WARNING", logger="tutti.auth.providers"):
        warn_about_app_login("authelia", "tutti-api")

    assert APP_REDIRECT_URI in caplog.text


@pytest.mark.parametrize(
    ("provider", "audience"),
    [
        ("authelia", ""),
        ("pocketid", "tutti-api"),
        ("authentik", "tutti-api"),
        ("entra", "tutti-api"),
    ],
)
def test_no_warning_when_the_apps_can_log_in_or_are_off(
    provider: str, audience: str, caplog: pytest.LogCaptureFixture
) -> None:
    """Without an API audience the apps are off, other providers accept the redirect URI."""
    with caplog.at_level("WARNING", logger="tutti.auth.providers"):
        warn_about_app_login(provider, audience)

    assert caplog.text == ""


def test_settings_with_authelia_and_api_are_accepted(tmp_path: Path) -> None:
    """The settings do not refuse Authelia with an API audience, the web login keeps working."""
    settings = build(tmp_path, oidc_provider="authelia", oidc_api_audience="tutti-api")

    assert settings.oidc_api_audience == "tutti-api"
