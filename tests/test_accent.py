# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the accent each user chooses under "Mein Profil"."""

import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_setlist, make_user
from tests.helpers import log_in
from tutti.auth.oidc import sign_in
from tutti.config import Settings
from tutti.models import Group, Role, User
from tutti.palette import ACCENTS


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel``.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel")


def member_of(db: Session, group: Group, name: str) -> User:
    """Creates a plain member of the group.

    :param db: Database session of the test.
    :param group: Group to join.
    :param name: Display name.
    :return: The member.
    """
    user = make_user(db, name)
    add_member(db, group, user, Role.MEMBER)
    return user


def theme_link(page: str) -> str:
    """Finds the address of the accent stylesheet in a page.

    :param page: Rendered HTML.
    :return: The address, for example ``/theme/blue.css``.
    """
    marker = '<link rel="stylesheet" href="/theme/'
    start = page.index(marker) + len(marker)
    return "/theme/" + page[start : page.index('"', start)]


def test_user_without_a_choice_gets_the_default_of_the_installation(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """No choice, no stored key: ACCENT of the installation applies."""
    log_in(client, member_of(db_session, group, "Max"), settings)

    assert theme_link(client.get("/g/beispiel").text) == "/theme/petrol.css"


def test_installation_default_comes_from_the_environment(
    client: TestClient, settings: Settings, db_session: Session, group: Group, app: FastAPI
) -> None:
    """ACCENT changes the default for everybody who has not chosen."""
    app.state.settings = settings.model_copy(update={"accent": "orange"})
    log_in(client, member_of(db_session, group, "Max"), settings)

    assert theme_link(client.get("/g/beispiel").text) == "/theme/orange.css"


def test_chosen_accent_is_stored_and_used_on_every_page(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The choice sits at the user, so it applies in all groups and on all devices."""
    user = member_of(db_session, group, "Max")
    log_in(client, user, settings)

    response = client.post(
        "/me/accent", data={"accent": "blue", "next": "/g/beispiel/profile"}, follow_redirects=False
    )

    db_session.refresh(user)
    assert response.status_code == 303
    assert response.headers["location"] == "/g/beispiel/profile"
    assert user.accent == "blue"
    assert theme_link(client.get("/g/beispiel").text) == "/theme/blue.css"
    assert theme_link(client.get("/").text) == "/theme/blue.css"


def test_choice_of_one_user_does_not_change_another(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Everybody sees their own accent."""
    chooser = member_of(db_session, group, "Ada")
    other = member_of(db_session, group, "Max")
    log_in(client, chooser, settings)
    client.post("/me/accent", data={"accent": "purple"})

    log_in(client, other, settings)

    assert theme_link(client.get("/g/beispiel").text) == "/theme/petrol.css"


@pytest.mark.parametrize(
    ("accent", "status"),
    [("", 422), ("pink", 400), ("../etc/passwd", 400), ("PETROL", 400), ("red ", 400)],
)
def test_key_outside_the_palette_is_refused(
    accent: str,
    status: int,
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
) -> None:
    """Only the six accents of the palette can be stored, an empty value is no form value at all.

    :param accent: Key that is not in the palette.
    :param status: Expected answer.
    """
    user = member_of(db_session, group, "Max")
    log_in(client, user, settings)

    response = client.post("/me/accent", data={"accent": accent})

    db_session.refresh(user)
    assert response.status_code == status
    assert user.accent is None


def test_return_address_must_stay_inside_the_app(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A foreign address in ``next`` leads to the start page, no open redirect."""
    log_in(client, member_of(db_session, group, "Max"), settings)

    response = client.post(
        "/me/accent",
        data={"accent": "red", "next": "https://evil.example/"},
        follow_redirects=False,
    )

    assert response.headers["location"] == "/"


def test_key_that_left_the_palette_falls_back_to_petrol(
    client: TestClient, settings: Settings, db_session: Session, group: Group, app: FastAPI
) -> None:
    """A stored key that no longer exists must not break the page."""
    app.state.settings = settings.model_copy(update={"accent": "red"})
    user = member_of(db_session, group, "Max")
    user.accent = "gone"
    db_session.commit()
    log_in(client, user, settings)

    assert theme_link(client.get("/g/beispiel").text) == "/theme/petrol.css"


def test_anonymous_visitor_cannot_choose(client: TestClient) -> None:
    """Only logged-in users have an accent to store."""
    response = client.post("/me/accent", data={"accent": "red"}, follow_redirects=False)

    assert response.status_code in (303, 403)


def test_login_keeps_the_chosen_accent(db_session: Session, settings: Settings) -> None:
    """The login sync touches name, groups and picture, never the accent."""
    claims = {"sub": "abc", "email": "ada@example.org", "name": "Ada", "groups": []}
    user = sign_in(db_session, claims, settings)
    user.accent = "yellow"
    db_session.commit()

    again = sign_in(db_session, claims, settings)

    assert again.id == user.id
    assert again.accent == "yellow"


def test_swatch_stylesheet_has_every_color_of_the_palette(client: TestClient) -> None:
    """The colors of the choice come from the palette, one rule per accent, with an ETag."""
    response = client.get("/theme/swatches.css")
    again = client.get("/theme/swatches.css", headers={"If-None-Match": response.headers["etag"]})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/css")
    for accent in ACCENTS:
        assert f'.nw-swatch[data-accent="{accent.key}"] {{ background: {accent.color}; }}' in (
            response.text
        )
    assert again.status_code == 304


def test_profile_offers_every_accent_and_marks_the_current_one(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """One radio per accent of the palette, labeled with its name, the current one checked."""
    user = member_of(db_session, group, "Max")
    user.accent = "red"
    db_session.commit()
    log_in(client, user, settings)

    page = client.get("/g/beispiel/profile").text

    assert 'action="/me/accent"' in page
    assert 'href="/theme/swatches.css"' in page
    assert 'name="next" value="/g/beispiel/profile"' in page
    for accent in ACCENTS:
        assert f'id="accent-{accent.key}" value="{accent.key}"' in page
        assert f">{accent.label}</label>" in page
    assert 'value="red" checked' in page
    assert len(re.findall(r'name="accent"[^>]*checked', page)) == 1


def test_print_view_and_share_link_do_not_use_the_user_accent(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The print stylesheet has its own colors, the accent of the interface never reaches it."""
    user = member_of(db_session, group, "Max")
    user.accent = "purple"
    db_session.commit()
    setlist = make_setlist(db_session, group)
    log_in(client, user, settings)

    page = client.get(f"/g/beispiel/setlists/{setlist.id}/print").text

    assert "/theme/" not in page
