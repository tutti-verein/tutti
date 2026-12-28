# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the start page, the group overview, the error page and the logout page (U6)."""

import re

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.models import Role


def tile_links(page: str) -> list[str]:
    """Reads the addresses of the tiles of a page.

    :param page: Rendered HTML.
    :return: Targets of all tiles in order.
    """
    return re.findall(r'<a class="nw-tile" href="([^"]+)"', page)


def test_start_page_shows_a_tile_per_group(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Every group of the user is a tile that leads to the group."""
    user = make_user(db_session, "Max")
    add_member(db_session, make_group(db_session, "beispiel", "Beispiel"), user, Role.MEMBER)
    add_member(
        db_session, make_group(db_session, "muster", "Brassband Musterhausen"), user, Role.MEMBER
    )
    log_in(client, user, settings)

    page = client.get("/").text

    assert sorted(tile_links(page)) == ["/g/beispiel", "/g/muster"]
    assert "Du bist noch in keiner Gruppe" not in page


def test_start_page_without_a_group_explains_what_to_do(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """A user without a group sees the hint and no tiles."""
    log_in(client, make_user(db_session, "Max"), settings)

    page = client.get("/").text

    assert "Du bist noch in keiner Gruppe." in page
    assert tile_links(page) == []
    assert "Neue Gruppe anlegen" not in page


def test_only_the_app_admin_gets_the_button_for_a_new_group(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The shortcut to /admin/groups/new is for app admins."""
    log_in(client, make_user(db_session, "Ada", is_admin=True), settings)

    assert 'href="/admin/groups/new"' in client.get("/").text


def test_group_page_shows_the_role_and_speaks_english(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The start page of a group names the own role and follows the language of the request."""
    group = make_group(db_session, "beispiel", "Beispiel")
    user = make_user(db_session, "Max")
    add_member(db_session, group, user, Role.MEMBER)
    log_in(client, user, settings)

    german = client.get("/g/beispiel").text
    english = client.get("/g/beispiel", headers={"Accept-Language": "en"}).text

    assert re.search(r'Deine Rolle:</span><span class="nw-badge">Mitglied</span>', german)
    assert "Für dich ist gerade nichts offen." in german
    assert "Nothing is open for you right now." in english
    assert 'title="For me"' in english


def test_error_page_uses_the_notice_layout_and_links_home(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """An error shows its message as an alert with the way back, status code kept."""
    log_in(client, make_user(db_session, "Max"), settings)

    response = client.get("/g/gibt-es-nicht")

    assert response.status_code == 404
    assert 'role="alert"' in response.text
    assert "Das hat nicht geklappt" in response.text
    assert 'href="/" class="btn btn-primary"' in response.text


def test_logout_page_offers_to_sign_in_again(client: TestClient) -> None:
    """The page after logout works without a session."""
    response = client.get("/auth/logged-out")

    assert response.status_code == 200
    assert "Du bist abgemeldet" in response.text
    assert 'href="/auth/login"' in response.text
