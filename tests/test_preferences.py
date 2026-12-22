# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the personal settings at the user (#922).

Color mode and language are stored at the account, so they hold on a second device without the
cookie; the cookie stays for pages without a login and is taken over at the first login. The API
(``PATCH /api/v1/me``, the profile routes of a group, the score columns and the recording links
of the folder) calls the same functions as the web pages, so both validate alike.
"""

from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.i18n import LANGUAGE_COOKIE
from tutti.models import Group, Instrument, MemberInstrument, OnboardingState, Role, User
from tutti.preferences import COLOR_MODE_COOKIE, adopt_device_choices

ME = "/api/v1/me"
PROFILE = "/api/v1/g/beispielstadt/profile"
PAGE = "/g/beispielstadt/profile"


def refreshed(db: Session, user: User) -> User:
    """Reloads a user after the app changed it in another session.

    :param db: Database session of the test.
    :param user: The user.
    :return: The user with the stored values.
    """
    db.expire_all()
    return db.get(User, user.id)  # type: ignore[return-value]


def second_device(app: FastAPI, user: User, settings: Settings) -> TestClient:
    """Starts a client without any cookie of the first one, logged in as the same user.

    :param app: App under test.
    :param user: The user.
    :param settings: Settings of the app.
    :return: The client of the second device.
    """
    device = TestClient(app)
    log_in(device, user, settings)
    return device


@pytest.fixture
def member(client: TestClient, settings: Settings, db_session: Session) -> User:
    """Logs a member of the group "beispielstadt" in.

    :param client: First device.
    :param settings: Settings of the app.
    :param db_session: Database session of the test.
    :return: The user.
    """
    group = make_group(db_session, "beispielstadt")
    user = make_user(db_session, "Mia")
    add_member(db_session, group, user, Role.MEMBER)
    log_in(client, user, settings)
    return user


# --- Color mode and language in the web --------------------------------------------------------


def test_color_mode_holds_on_a_second_device(
    app: FastAPI, client: TestClient, settings: Settings, db_session: Session, member: User
) -> None:
    """The choice is at the account: a device without the cookie shows it too."""
    client.post("/color-mode", data={"mode": "dark", "next": PAGE})

    assert refreshed(db_session, member).color_mode == "dark"
    other = second_device(app, member, settings)
    assert 'data-bs-theme="dark" data-nw-color-mode="dark"' in other.get(PAGE).text


def test_own_color_mode_wins_over_the_cookie(
    client: TestClient, db_session: Session, member: User
) -> None:
    """A cookie of the device only counts while the user has no choice."""
    client.cookies.set(COLOR_MODE_COOKIE, "light")
    assert 'data-nw-color-mode="light"' in client.get(PAGE).text

    member.color_mode = "dark"
    db_session.commit()

    assert 'data-nw-color-mode="dark"' in client.get(PAGE).text


def test_pages_without_a_login_still_use_the_cookie(client: TestClient) -> None:
    """The login page and share links have no user, the cookie decides."""
    client.cookies.set(COLOR_MODE_COOKIE, "dark")
    client.cookies.set(LANGUAGE_COOKIE, "en")

    page = client.get("/auth/logged-out").text

    assert 'data-nw-color-mode="dark"' in page
    assert '<html lang="en"' in page


def test_the_cookie_is_written_as_well(client: TestClient, member: User) -> None:
    """The menu keeps the cookie as mirror for the pages without login."""
    response = client.post("/color-mode", data={"mode": "light", "next": PAGE})

    assert client.cookies.get(COLOR_MODE_COOKIE) == "light"
    assert response.status_code == 200


def test_unknown_stored_color_mode_falls_back_to_the_default(
    client: TestClient, db_session: Session, member: User
) -> None:
    """A value that left the list counts as no choice."""
    member.color_mode = "neon"
    db_session.commit()

    assert 'data-nw-color-mode="system"' in client.get(PAGE).text


def test_language_holds_on_a_second_device(
    app: FastAPI, client: TestClient, settings: Settings, db_session: Session, member: User
) -> None:
    """The language at the account decides the pages and ``Content-Language`` of a new device."""
    client.post("/language", data={"language": "en", "next": PAGE})

    assert refreshed(db_session, member).language == "en"
    other = second_device(app, member, settings)
    answer = other.get(PAGE, headers={"Accept-Language": "de-DE"})
    assert '<html lang="en"' in answer.text
    assert answer.headers["content-language"] == "en"


def test_auto_takes_the_language_back(
    app: FastAPI, client: TestClient, settings: Settings, db_session: Session, member: User
) -> None:
    """ "auto" empties the choice, the browser decides again."""
    client.post("/language", data={"language": "en", "next": PAGE})
    client.post("/language", data={"language": "auto", "next": PAGE})

    assert refreshed(db_session, member).language is None
    other = second_device(app, member, settings)
    assert '<html lang="de"' in other.get(PAGE, headers={"Accept-Language": "de-DE"}).text


def test_unknown_stored_language_falls_back_to_the_browser(
    client: TestClient, db_session: Session, member: User
) -> None:
    """A language the installation does not know is ignored."""
    member.language = "fr"
    db_session.commit()

    page = client.get(PAGE, headers={"Accept-Language": "en-US"}).text

    assert '<html lang="en"' in page


def test_the_choice_of_another_user_has_no_effect(
    app: FastAPI, client: TestClient, settings: Settings, db_session: Session, member: User
) -> None:
    """Every user has their own color mode and language."""
    other_user = make_user(db_session, "Ben")
    add_member(db_session, db_session.scalars(select(Group)).one(), other_user, Role.MEMBER)
    client.post("/language", data={"language": "en", "next": PAGE})
    client.post("/color-mode", data={"mode": "dark", "next": PAGE})

    other = second_device(app, other_user, settings)
    page = other.get(PAGE, headers={"Accept-Language": "de-DE"}).text

    assert '<html lang="de"' in page
    assert 'data-nw-color-mode="system"' in page


def test_the_demo_keeps_the_choices_in_the_cookie(
    app: FastAPI, client: TestClient, settings: Settings, db_session: Session, member: User
) -> None:
    """Demo users are shared, so a choice must not reach the next visitor."""
    app.state.settings = settings.model_copy(update={"demo_mode": True})

    client.post("/language", data={"language": "en", "next": PAGE})
    client.post("/color-mode", data={"mode": "dark", "next": PAGE})

    stored = refreshed(db_session, member)
    assert stored.language is None and stored.color_mode is None
    assert client.cookies.get(LANGUAGE_COOKIE) == "en"


def test_the_api_ignores_the_language_at_the_user(
    client: TestClient, settings: Settings, db_session: Session, member: User
) -> None:
    """Apps name their language in Accept-Language, the choice of the web does not change it."""
    member.language = "en"
    db_session.commit()

    answer = client.get("/health", headers={"Accept-Language": "de-DE"})
    # A route of the API that loads the user from the session
    api = client.get("/api/v1/ping", headers={"Accept-Language": "de-DE"})

    assert answer.headers["content-language"] == "de"
    assert api.headers["content-language"] == "de"


# --- Takeover at the login ---------------------------------------------------------------------


def test_the_login_takes_over_the_cookies_into_empty_settings() -> None:
    """A choice made on this device before the login is not lost, an own choice stays."""
    fresh = User(oidc_subject="a", display_name="A")
    chosen = User(oidc_subject="b", display_name="B", color_mode="light", language="de")
    cookies = {COLOR_MODE_COOKIE: "dark", LANGUAGE_COOKIE: "en"}

    assert adopt_device_choices(fresh, cookies) is True
    assert (fresh.color_mode, fresh.language) == ("dark", "en")
    assert adopt_device_choices(chosen, cookies) is False
    assert (chosen.color_mode, chosen.language) == ("light", "de")


def test_unknown_cookie_values_are_not_taken_over() -> None:
    """Only the values of the lists count."""
    user = User(oidc_subject="a", display_name="A")

    assert adopt_device_choices(user, {COLOR_MODE_COOKIE: "neon", LANGUAGE_COOKIE: "fr"}) is False
    assert user.color_mode is None and user.language is None


def test_the_callback_adopts_the_cookies(
    app: FastAPI, client: TestClient, db_session: Session
) -> None:
    """The first login on a device stores its color mode and language at the account."""
    from tests.test_auth import IDP_METADATA

    user = make_user(db_session, "Mia")
    oauth: Any = app.state.oauth.idp
    oauth.load_server_metadata = AsyncMock(return_value=IDP_METADATA)
    oauth.authorize_access_token = AsyncMock(
        return_value={"userinfo": {"sub": user.oidc_subject, "groups": []}}
    )
    client.cookies.set(COLOR_MODE_COOKIE, "dark")
    client.cookies.set(LANGUAGE_COOKIE, "en")

    client.get("/auth/callback", follow_redirects=False)

    stored = refreshed(db_session, user)
    assert (stored.color_mode, stored.language) == ("dark", "en")


# --- PATCH /api/v1/me --------------------------------------------------------------------------


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Connects the app to a fake identity provider.

    :param app: App under test.
    :param settings: Settings of the app.
    :return: The fake IdP.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group with the token user as member.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispielstadt")
    api_member(db_session, created, Role.MEMBER)
    return created


def test_me_shows_the_settings(client: TestClient, idp: FakeIdp, group: Group) -> None:
    """Without a choice color mode, language and start group are empty."""
    body = client.get(ME, headers=bearer(idp.token())).json()

    assert body["color_mode"] is None
    assert body["language"] is None
    assert body["start_group"] is None


def test_patch_me_sets_and_takes_back(
    client: TestClient, idp: FakeIdp, group: Group, db_session: Session
) -> None:
    """Only the sent fields change, ``null`` takes a choice back."""
    headers = bearer(idp.token())

    body = client.patch(
        ME, json={"accent": "red", "color_mode": "dark", "language": "en"}, headers=headers
    ).json()
    assert (body["accent"], body["color_mode"], body["language"]) == ("red", "dark", "en")

    body = client.patch(ME, json={"language": None}, headers=headers).json()
    assert (body["accent"], body["color_mode"], body["language"]) == ("red", "dark", None)

    body = client.patch(ME, json={}, headers=headers).json()
    assert (body["color_mode"], body["language"]) == ("dark", None)


def test_the_web_shows_what_the_api_set(
    app: FastAPI,
    client: TestClient,
    idp: FakeIdp,
    group: Group,
    settings: Settings,
    db_session: Session,
) -> None:
    """One storage: the web page of the same user follows the API."""
    client.patch(ME, json={"color_mode": "dark", "language": "en"}, headers=bearer(idp.token()))
    user = db_session.scalars(select(User).where(User.oidc_subject == "sub-api-user")).one()

    page = second_device(app, user, settings).get(PAGE).text

    assert 'data-nw-color-mode="dark"' in page
    assert '<html lang="en"' in page


@pytest.mark.parametrize(
    "body",
    [
        {"color_mode": "neon"},
        {"language": "fr"},
        {"accent": "nope"},
        {"accent": None},
    ],
)
def test_patch_me_refuses_unknown_values(
    client: TestClient, idp: FakeIdp, group: Group, body: dict[str, Any]
) -> None:
    """Unknown values are 422 and change nothing."""
    headers = bearer(idp.token())

    assert client.patch(ME, json=body, headers=headers).status_code == 422
    assert client.get(ME, headers=headers).json()["color_mode"] is None


def test_patch_me_needs_a_token(client: TestClient) -> None:
    """Without a token there is nobody to change."""
    assert client.patch(ME, json={"language": "en"}).status_code == 401


# --- Start group and own instruments -----------------------------------------------------------


def test_start_group_is_set_and_taken_back(client: TestClient, idp: FakeIdp, group: Group) -> None:
    """``GET /me`` names the start group by slug."""
    headers = bearer(idp.token())

    assert client.put(f"{PROFILE}/start-group", json={"start": True}, headers=headers).json() == {
        "start": True
    }
    assert client.get(ME, headers=headers).json()["start_group"] == "beispielstadt"

    assert client.put(f"{PROFILE}/start-group", json={"start": False}, headers=headers).json() == {
        "start": False
    }
    assert client.get(ME, headers=headers).json()["start_group"] is None


def test_start_group_of_a_foreign_group_is_not_found(
    client: TestClient, idp: FakeIdp, group: Group, db_session: Session
) -> None:
    """A group the user does not belong to does not exist for them."""
    make_group(db_session, "musterhausen")

    answer = client.put(
        "/api/v1/g/musterhausen/profile/start-group",
        json={"start": True},
        headers=bearer(idp.token()),
    )

    assert answer.status_code == 404


def horn(db: Session) -> Instrument:
    """Loads the horn of the base list.

    :param db: Database session of the test.
    :return: The instrument.
    """
    return db.scalars(select(Instrument).where(Instrument.name == "Horn")).one()


def test_own_instruments_are_added_listed_and_removed(
    client: TestClient, idp: FakeIdp, group: Group, db_session: Session
) -> None:
    """An entry exists once, a repeat answers 200, and the owner removes it."""
    headers = bearer(idp.token())
    body = {"instrument_id": str(horn(db_session).id), "tuning": " F ", "part": "2"}

    created = client.post(f"{PROFILE}/instruments", json=body, headers=headers)
    again = client.post(f"{PROFILE}/instruments", json=body, headers=headers)

    assert created.status_code == 201 and again.status_code == 200
    assert again.json()["id"] == created.json()["id"]
    assert created.json()["instrument_name"] == "Horn"
    assert created.json()["part"] == "2"
    listed = client.get(f"{PROFILE}/instruments", headers=headers).json()
    assert [entry["id"] for entry in listed] == [created.json()["id"]]

    assert (
        client.delete(f"{PROFILE}/instruments/{created.json()['id']}", headers=headers).status_code
        == 204
    )
    assert client.get(f"{PROFILE}/instruments", headers=headers).json() == []


def test_the_score_takes_no_tuning_or_part(
    client: TestClient, idp: FakeIdp, group: Group, db_session: Session
) -> None:
    """Tuning and part only apply to real instruments."""
    score = db_session.scalars(select(Instrument).where(Instrument.is_score.is_(True))).first()
    assert score is not None

    answer = client.post(
        f"{PROFILE}/instruments",
        json={"instrument_id": str(score.id), "tuning": "B", "part": "1"},
        headers=bearer(idp.token()),
    )

    assert answer.json()["tuning"] is None and answer.json()["part"] is None


def test_unknown_instrument_is_not_found(client: TestClient, idp: FakeIdp, group: Group) -> None:
    """An id that is no instrument is 404."""
    answer = client.post(
        f"{PROFILE}/instruments",
        json={"instrument_id": "00000000-0000-0000-0000-000000000000"},
        headers=bearer(idp.token()),
    )

    assert answer.status_code == 404


def test_the_first_instrument_finishes_the_onboarding(
    client: TestClient, idp: FakeIdp, group: Group, db_session: Session
) -> None:
    """The API shares the web rule: the instrument is the last step of the profile."""
    user = db_session.scalars(select(User).where(User.oidc_subject == "sub-api-user")).one()
    user.onboarding = OnboardingState.WELCOME
    db_session.commit()
    headers = bearer(idp.token())

    client.post(
        f"{PROFILE}/instruments", json={"instrument_id": str(horn(db_session).id)}, headers=headers
    )

    assert refreshed(db_session, user).onboarding == OnboardingState.DONE


def test_a_foreign_entry_cannot_be_removed(
    client: TestClient, idp: FakeIdp, group: Group, db_session: Session
) -> None:
    """Entries of another member are 404, like unknown ones."""
    other = add_member(db_session, group, make_user(db_session, "Ben"), Role.MEMBER)
    entry = MemberInstrument(membership_id=other.id, instrument_id=horn(db_session).id)
    db_session.add(entry)
    db_session.commit()

    answer = client.delete(f"{PROFILE}/instruments/{entry.id}", headers=bearer(idp.token()))

    assert answer.status_code == 404
    assert db_session.get(MemberInstrument, entry.id) is not None


def test_profile_routes_need_a_membership(
    client: TestClient, idp: FakeIdp, group: Group, db_session: Session
) -> None:
    """Another group is 404 for every route."""
    make_group(db_session, "musterhausen")
    headers = bearer(idp.token())
    foreign = "/api/v1/g/musterhausen/profile"

    assert client.get(f"{foreign}/instruments", headers=headers).status_code == 404
    assert (
        client.post(
            f"{foreign}/instruments",
            json={"instrument_id": str(horn(db_session).id)},
            headers=headers,
        ).status_code
        == 404
    )
    assert (
        client.put(f"{foreign}/columns", json={"columns": []}, headers=headers).status_code == 404
    )
    assert (
        client.put(
            "/api/v1/g/musterhausen/folder/recordings", json={"show": True}, headers=headers
        ).status_code
        == 404
    )


# --- Noten: score columns and recording links --------------------------------------------------


def test_score_columns_are_stored_normalized(
    client: TestClient, idp: FakeIdp, group: Group
) -> None:
    """Unknown keys are dropped, the rest follows the column order, ``null`` is the default."""
    headers = bearer(idp.token())

    stored = client.put(
        f"{PROFILE}/columns", json={"columns": ["status", "nope", "composer"]}, headers=headers
    ).json()
    assert stored == {"columns": ["composer", "status"]}
    assert client.get(ME, headers=headers).json()["score_columns"] == ["composer", "status"]

    assert client.put(f"{PROFILE}/columns", json={"columns": []}, headers=headers).json() == {
        "columns": []
    }
    assert client.put(f"{PROFILE}/columns", json={"columns": None}, headers=headers).json() == {
        "columns": None
    }
    assert client.get(ME, headers=headers).json()["score_columns"] is None


def test_recording_links_in_the_folder(client: TestClient, idp: FakeIdp, group: Group) -> None:
    """The choice belongs to the user and shows in ``GET /me``."""
    headers = bearer(idp.token())
    url = "/api/v1/g/beispielstadt/folder/recordings"

    assert client.put(url, json={"show": True}, headers=headers).json() == {"show": True}
    assert client.get(ME, headers=headers).json()["show_recordings"] is True
    assert client.put(url, json={"show": False}, headers=headers).json() == {"show": False}
    assert client.get(ME, headers=headers).json()["show_recordings"] is False


def test_the_demo_keeps_the_api_choices_off_the_shared_user(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, group: Group
) -> None:
    """``PATCH /me`` in the demo does not store color mode and language at the shared user."""
    app.state.settings = settings.model_copy(update={"demo_mode": True})
    client = TestClient(app)

    client.patch(ME, json={"color_mode": "dark", "language": "en"}, headers=bearer(idp.token()))

    user = db_session.scalars(select(User).where(User.oidc_subject == "sub-api-user")).one()
    assert refreshed(db_session, user).color_mode is None
    assert user.language is None
