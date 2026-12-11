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


def overview_links(page: str) -> list[str]:
    """Reads the addresses of the tiles on the overview of a group.

    :param page: Rendered HTML.
    :return: Targets of all tiles in order.
    """
    return re.findall(r'<a class="nw-overview-tile" href="([^"]+)"', page)


def overview_areas(page: str) -> list[str]:
    """Reads the headings of the areas on the overview of a group.

    :param page: Rendered HTML.
    :return: Titles in order.
    """
    return re.findall(r'class="nw-overview-area-title"><i[^>]*></i><span>([^<]+)</span>', page)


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


def test_group_overview_shows_tiles_by_role(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The tiles come from the module registry and carry the role of the user."""
    group = make_group(db_session, "beispiel", "Beispiel")
    user = make_user(db_session, "Max")
    add_member(db_session, group, user, Role.MEMBER)
    log_in(client, user, settings)

    page = client.get("/g/beispiel").text

    assert re.search(r'Deine Rolle:</span><span class="nw-badge">Mitglied</span>', page)
    assert overview_areas(page) == ["Für mich", "Noten"]
    assert overview_links(page) == [
        "/g/beispiel/folder",
        "/g/beispiel/music",
        "/g/beispiel/scores",
        "/g/beispiel/setlists",
        "/g/beispiel/repertoire",
        "/g/beispiel/scores?status=incomplete",
    ]


def test_group_overview_groups_the_tiles_of_the_board_by_area(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The board sees the areas of all modules that are on, each with its tiles."""
    group = make_group(db_session, "beispiel", "Beispiel")
    group.enabled_modules = ["noten", "inventar", "organisation"]
    user = make_user(db_session, "Vera")
    add_member(db_session, group, user, Role.EDITOR)
    db_session.commit()
    log_in(client, user, settings)

    page = client.get("/g/beispiel").text

    assert overview_areas(page) == [
        "Für mich",
        "Noten",
        "Inventar",
        "Organisation",
        "Ausleihe",
    ]
    assert "/g/beispiel/inventory" in overview_links(page)
    assert 'aria-hidden="true"' in page

    group.enabled_modules = ["noten"]
    db_session.commit()
    assert overview_areas(client.get("/g/beispiel").text)[:2] == ["Für mich", "Noten"]


def test_group_overview_in_english_translates_areas_and_descriptions(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Area titles and tile descriptions follow the language of the request."""
    group = make_group(db_session, "beispiel", "Beispiel")
    user = make_user(db_session, "Max")
    add_member(db_session, group, user, Role.MEMBER)
    log_in(client, user, settings)

    page = client.get("/g/beispiel", headers={"Accept-Language": "en"}).text

    assert overview_areas(page) == ["For me", "Sheet music"]
    assert "Programmes for concerts and rehearsals." in page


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
