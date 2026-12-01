# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for setting up the native app with a QR code: the public page ``/app``, the code
``/app/qr.svg``, ``setup_context`` and the section "App einrichten" of the profile page.

The routes need no login. What they show depends on ``OIDC_API_AUDIENCE`` (API on or off), the
store links and ``BASE_URL``, so most tests build an app with changed settings.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, use_fake_idp
from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti import app_setup
from tutti.app_setup import setup_context, setup_url
from tutti.config import Settings
from tutti.db import get_db
from tutti.links.qr import qr_svg
from tutti.main import create_app
from tutti.models import Group, Role, User

SERVER = "https://noten.beispielstadt.example"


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


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group the profile tests work in.

    :param db_session: Database session of the test.
    :return: The group ``beispiel``.
    """
    return make_group(db_session, "beispiel", "Beispielstadt")


@pytest.fixture
def member(db_session: Session, group: Group) -> User:
    """Creates a plain member of the group.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The user.
    """
    user = make_user(db_session, "Mitglied")
    add_member(db_session, group, user, Role.MEMBER)
    return user


# --- setup_url and setup_context ------------------------------------------------------------


def test_setup_url_appends_app_to_the_base_url(settings: Settings) -> None:
    """``setup_url`` is ``BASE_URL`` plus ``/app``."""
    assert setup_url(settings.model_copy(update={"base_url": SERVER})) == f"{SERVER}/app"


def test_setup_url_has_no_doubled_slash_for_a_trailing_slash(settings: Settings) -> None:
    """A ``BASE_URL`` ending on ``/`` still gives exactly one slash before ``app``."""
    assert setup_url(settings.model_copy(update={"base_url": SERVER + "/"})) == f"{SERVER}/app"


def test_setup_context_reports_server_url_and_stores(settings: Settings) -> None:
    """The context holds the server address without slash, the setup URL and store links."""
    changed = settings.model_copy(
        update={
            "base_url": SERVER + "/",
            "instance_name": "Noten Beispielstadt",
            "app_store_url": "https://apps.example.org/tutti",
            "play_store_url": "https://play.example.org/tutti",
        }
    )

    context = setup_context(changed)

    assert context["app_enabled"] is True
    assert context["server_url"] == SERVER
    assert context["setup_url"] == f"{SERVER}/app"
    assert context["instance_name"] == "Noten Beispielstadt"
    assert context["app_store_url"] == "https://apps.example.org/tutti"
    assert context["play_store_url"] == "https://play.example.org/tutti"


def test_setup_context_is_disabled_without_api_audience(settings: Settings) -> None:
    """Without ``OIDC_API_AUDIENCE`` the app cannot log in, ``app_enabled`` is false."""
    context = setup_context(settings.model_copy(update={"oidc_api_audience": ""}))

    assert context["app_enabled"] is False
    assert context["app_unsupported"] is False


def test_setup_context_is_unsupported_with_authelia(settings: Settings) -> None:
    """With Authelia and the API on, the apps still cannot log in (#309)."""
    context = setup_context(settings.model_copy(update={"oidc_provider": "authelia"}))

    assert context["app_enabled"] is False
    assert context["app_unsupported"] is True


def test_setup_context_stays_enabled_for_providers_the_apps_support(settings: Settings) -> None:
    """PocketID, Authentik, Entra and generic providers keep the app setup."""
    for provider in ("pocketid", "authentik", "entra", "generic"):
        context = setup_context(settings.model_copy(update={"oidc_provider": provider}))
        assert context["app_enabled"] is True, provider
        assert context["app_unsupported"] is False, provider


# --- GET /app -------------------------------------------------------------------------------


def test_setup_page_is_public_and_shows_steps_and_server_address(
    settings: Settings, db_session: Session
) -> None:
    """Without login ``/app`` answers 200 with steps and server address (no trailing slash)."""
    with client_with(settings, db_session, base_url=SERVER + "/") as client:
        response = client.get("/app")

    assert response.status_code == 200
    assert "So geht's" in response.text
    assert "Serveradresse" in response.text
    assert "<code" in response.text and f">{SERVER}</code>" in response.text
    assert f"{SERVER}/</code>" not in response.text
    assert "nicht eingeschaltet" not in response.text


def test_setup_page_says_the_app_is_off_without_api_audience(
    settings: Settings, db_session: Session
) -> None:
    """Without ``OIDC_API_AUDIENCE`` the page says so and shows neither steps nor address."""
    with client_with(settings, db_session, base_url=SERVER, oidc_api_audience="") as client:
        response = client.get("/app")

    assert response.status_code == 200
    assert "nicht eingeschaltet" in response.text
    assert "So geht's" not in response.text
    assert f">{SERVER}</code>" not in response.text
    assert "qr.svg" not in response.text


def test_setup_page_shows_store_links_only_when_set(
    settings: Settings, db_session: Session
) -> None:
    """Configured store links are shown as links and replace the "erscheint bald" note."""
    with client_with(
        settings,
        db_session,
        app_store_url="https://apps.example.org/tutti",
        play_store_url="https://play.example.org/tutti",
    ) as client:
        text = client.get("/app").text

    assert 'href="https://apps.example.org/tutti"' in text
    assert 'href="https://play.example.org/tutti"' in text
    assert "erscheint bald" not in text


def test_setup_page_shows_only_the_store_that_is_set(
    settings: Settings, db_session: Session
) -> None:
    """With only one store link, the other store gets no button."""
    with client_with(
        settings, db_session, app_store_url="https://apps.example.org/tutti"
    ) as client:
        text = client.get("/app").text

    assert "App Store" in text
    assert "Google Play" not in text
    assert "erscheint bald" not in text


def test_setup_page_says_soon_without_store_links(client: TestClient) -> None:
    """Without store links the page announces the app instead of linking to a store."""
    text = client.get("/app").text

    assert "erscheint bald" in text
    assert "App Store" not in text
    assert "Google Play" not in text


# --- GET /app/qr.svg ------------------------------------------------------------------------


def test_qr_is_public_svg_and_cacheable(client: TestClient) -> None:
    """``/app/qr.svg`` answers without login with an SVG and a public ``Cache-Control``."""
    response = client.get("/app/qr.svg")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/svg+xml")
    assert response.headers["cache-control"].startswith("public")
    assert "<svg" in response.text


def test_qr_holds_the_setup_url(
    settings: Settings, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The code is drawn for ``<BASE_URL>/app``, a trailing slash of ``BASE_URL`` is dropped."""
    drawn: list[str] = []

    def spy(text: str) -> str:
        drawn.append(text)
        return qr_svg(text)

    monkeypatch.setattr(app_setup, "qr_svg", spy)
    # The drawing is cached per address, a cached one would hide the call
    app_setup.setup_svg.cache_clear()
    with client_with(settings, db_session, base_url=SERVER + "/") as client:
        response = client.get("/app/qr.svg")

    assert drawn == [f"{SERVER}/app"]
    assert response.content == qr_svg(f"{SERVER}/app")


def test_qr_differs_between_servers(settings: Settings, db_session: Session) -> None:
    """Two servers get different codes (the code follows ``BASE_URL``)."""
    with client_with(settings, db_session, base_url=SERVER) as first:
        one = first.get("/app/qr.svg").text
    with client_with(settings, db_session, base_url="https://noten.musterhausen.example") as second:
        two = second.get("/app/qr.svg").text

    assert one != two


def test_setup_page_points_to_the_browser_with_authelia(
    settings: Settings, db_session: Session
) -> None:
    """With Authelia ``/app`` names the reason and shows no steps, code or address (#309)."""
    with client_with(settings, db_session, base_url=SERVER, oidc_provider="authelia") as client:
        page = client.get("/app")
        code = client.get("/app/qr.svg")

    assert page.status_code == 200
    assert "Anmeldedienst dieser Installation nicht" in page.text
    assert "So geht's" not in page.text
    assert f">{SERVER}</code>" not in page.text
    assert "nicht eingeschaltet" not in page.text
    assert code.status_code == 404


def test_qr_is_404_while_the_api_is_off(settings: Settings, db_session: Session) -> None:
    """Without the API the app cannot log in here, so there is no setup code."""
    with client_with(settings, db_session, oidc_api_audience="") as client:
        assert client.get("/app/qr.svg").status_code == 404


# --- store links ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value", ["http://apps.example", "javascript:alert(1)", "data:text/html,x"]
)
def test_store_links_must_be_https(settings: Settings, value: str) -> None:
    """The links land in a public page, so anything but https stops the start.

    :param value: Address that is refused.
    """
    with pytest.raises(ValueError, match="https://"):
        Settings.model_validate({**settings.model_dump(), "app_store_url": value})


def test_store_links_accept_https_and_empty(settings: Settings) -> None:
    """An https address and an empty value pass, spaces around it are dropped."""
    checked = Settings.model_validate(
        {**settings.model_dump(), "app_store_url": " https://apps.example/x ", "play_store_url": ""}
    )

    assert checked.app_store_url == "https://apps.example/x"
    assert checked.play_store_url == ""


# --- profile page ---------------------------------------------------------------------------


def test_profile_shows_code_and_server_address_when_the_api_is_on(
    settings: Settings, db_session: Session, member: User
) -> None:
    """A member sees "App einrichten", the code image and the server address on the profile."""
    with client_with(settings, db_session, base_url=SERVER + "/") as client:
        log_in(client, member, settings)
        response = client.get("/g/beispiel/profile")

    assert response.status_code == 200
    assert "App einrichten" in response.text
    assert 'src="/app/qr.svg"' in response.text
    assert f">{SERVER}</code>" in response.text
    assert "nicht eingeschaltet" not in response.text


def test_profile_says_the_app_is_off_without_image(
    settings: Settings, db_session: Session, member: User
) -> None:
    """Without the API the profile shows the note and no code image."""
    with client_with(settings, db_session, oidc_api_audience="") as client:
        log_in(client, member, settings)
        response = client.get("/g/beispiel/profile")

    assert response.status_code == 200
    assert "App einrichten" in response.text
    assert "nicht eingeschaltet" in response.text
    assert "/app/qr.svg" not in response.text
    assert '<img class="nw-qr-img"' not in response.text


def test_profile_points_to_the_browser_with_authelia(
    settings: Settings, db_session: Session, member: User
) -> None:
    """With Authelia the apps cannot log in (#309): no code, a note to use the browser instead."""
    with client_with(settings, db_session, oidc_provider="authelia") as client:
        log_in(client, member, settings)
        response = client.get("/g/beispiel/profile")

    assert response.status_code == 200
    assert "Anmeldedienst dieser Installation nicht" in response.text
    assert "/app/qr.svg" not in response.text
    assert "nicht eingeschaltet" not in response.text


def test_profile_stays_404_for_a_non_member(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The setup section does not open the profile to someone outside the group."""
    outsider = make_user(db_session, "Fremde")
    log_in(client, outsider, settings)

    assert client.get("/g/beispiel/profile").status_code == 404
