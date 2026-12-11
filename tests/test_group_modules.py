# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the modules a group switches on and off in its settings."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_setlist, make_user
from tests.helpers import log_in, sent_to_login
from tutti.config import Settings
from tutti.models import Group, Role, User

MODULES_URL = "/g/beispiel/admin/settings/modules"
# Pages and actions of the module Noten below the group path
NOTEN_PAGES = [
    "/g/beispiel/music",
    "/g/beispiel/scores",
    "/g/beispiel/scores/new",
    "/g/beispiel/setlists",
    "/g/beispiel/setlists/new",
]


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel``, which has the default modules.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel")


def member_of(db: Session, group: Group, role: Role, name: str = "Max") -> User:
    """Creates a user with a role in the group.

    :param db: Database session of the test.
    :param group: Group to join.
    :param role: Role in the group.
    :param name: Display name.
    :return: The user.
    """
    user = make_user(db, name)
    add_member(db, group, user, role)
    return user


def switch_off(client: TestClient) -> None:
    """Switches all modules of the group ``beispiel`` off, as an editor does in the settings.

    :param client: Client logged in as an editor of the group.
    """
    client.post(MODULES_URL, follow_redirects=False)


def test_new_groups_use_noten_by_default(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Existing groups keep their pages, so Noten is on without anyone switching it on."""
    log_in(client, member_of(db_session, group, Role.MEMBER), settings)

    assert group.enabled_modules == ["noten"]
    assert client.get("/g/beispiel/scores").status_code == 200
    assert client.get("/g/beispiel/setlists").status_code == 200
    assert 'href="/g/beispiel/scores"' in client.get("/g/beispiel").text


def test_group_overview_tile_of_noten_points_to_the_module_start_page(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The tile "Noten" on the group page opens the start page of the module."""
    log_in(client, member_of(db_session, group, Role.MEMBER), settings)

    overview = client.get("/g/beispiel").text

    assert '<a class="nw-overview-tile" href="/g/beispiel/music">' in overview
    assert '<span class="nw-overview-tile-title">Noten</span>' in overview


def test_group_created_in_the_app_starts_with_the_default_modules(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The registry says which modules a new group starts with."""
    log_in(client, make_user(db_session, "Admin", is_admin=True), settings)

    client.post("/admin/groups", data={"name": "Neue Kapelle"}, follow_redirects=False)

    created = db_session.scalar(select(Group).where(Group.slug == "neue-kapelle"))
    assert created is not None
    assert created.enabled_modules == ["noten", "import"]


def test_editor_switches_noten_off_and_the_pages_disappear(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Navigation, overview and every page of the module are gone for the whole group."""
    log_in(client, member_of(db_session, group, Role.EDITOR), settings)
    switch_off(client)

    for path in NOTEN_PAGES:
        assert client.get(path).status_code == 404, path
    assert client.post("/g/beispiel/setlists", data={"name": "X"}).status_code == 404
    overview = client.get("/g/beispiel").text
    assert 'href="/g/beispiel/scores"' not in overview
    assert 'href="/g/beispiel/setlists"' not in overview
    assert "Hier gibt es noch nichts zu tun." in overview


def test_switching_off_keeps_the_data_and_switching_on_brings_it_back(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Only the visibility changes, nothing is deleted."""
    make_setlist(db_session, group, name="Frühjahrskonzert")
    log_in(client, member_of(db_session, group, Role.EDITOR), settings)

    switch_off(client)
    assert client.get("/g/beispiel/setlists").status_code == 404
    client.post(MODULES_URL, data={"modules": "noten"}, follow_redirects=False)

    assert "Frühjahrskonzert" in client.get("/g/beispiel/setlists").text


def test_share_link_stops_working_while_the_module_is_off(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A public link belongs to the module too, it must not outlive the switch."""
    make_setlist(db_session, group, name="Konzert", share_token="geteilt-123")
    log_in(client, member_of(db_session, group, Role.EDITOR), settings)
    assert client.get("/s/geteilt-123").status_code == 200

    switch_off(client)
    assert client.get("/s/geteilt-123").status_code == 404

    client.post(MODULES_URL, data={"modules": "noten"}, follow_redirects=False)
    assert client.get("/s/geteilt-123").status_code == 200


def test_profile_hides_the_score_columns_while_the_module_is_off(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The profile belongs to the core, the choice of columns to Noten."""
    log_in(client, member_of(db_session, group, Role.EDITOR), settings)
    assert "Spalten der Notenübersicht" in client.get("/g/beispiel/profile").text

    switch_off(client)

    page = client.get("/g/beispiel/profile")
    assert page.status_code == 200
    assert "Spalten der Notenübersicht" not in page.text
    assert client.post("/g/beispiel/profile/columns", data={}).status_code == 404


def test_other_groups_are_not_affected(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The switch is per group."""
    other = make_group(db_session, "musterhausen")
    editor = member_of(db_session, group, Role.EDITOR)
    add_member(db_session, other, editor, Role.EDITOR)
    log_in(client, editor, settings)

    switch_off(client)

    assert client.get("/g/beispiel/scores").status_code == 404
    assert client.get("/g/musterhausen/scores").status_code == 200


def test_member_cannot_switch_modules(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Only the editors of a group run it."""
    log_in(client, member_of(db_session, group, Role.MEMBER), settings)

    response = client.post(MODULES_URL, follow_redirects=False)

    assert response.status_code == 403
    assert group.enabled_modules == ["noten"]


def test_unknown_module_keys_are_ignored(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Only keys of registered modules can be stored."""
    log_in(client, member_of(db_session, group, Role.EDITOR), settings)

    client.post(MODULES_URL, data={"modules": ["noten", "gibt-es-nicht"]}, follow_redirects=False)

    db_session.refresh(group)
    assert group.enabled_modules == ["noten"]


def test_settings_page_shows_the_state_of_each_module(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The checkbox is ticked while the module is on and a toast confirms the change."""
    log_in(client, member_of(db_session, group, Role.EDITOR), settings)
    assert (
        'id="module-noten" value="noten" checked' in client.get("/g/beispiel/admin/settings").text
    )

    client.post(MODULES_URL, follow_redirects=False)
    page = client.get("/g/beispiel/admin/settings").text

    assert "Module gespeichert." in page
    assert 'id="module-noten" value="noten" checked' not in page


def test_visitor_without_login_is_sent_to_the_login_not_told_about_the_switch(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A switched-off module must not tell outsiders anything about the group."""
    group.enabled_modules = []
    db_session.commit()

    response = client.get("/g/beispiel/scores", follow_redirects=False)

    assert sent_to_login(response)


def test_phone_top_bar_of_a_group_page_leads_to_the_group_start_page(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Mark and title of the top bar link to the group start page, not to "/" (#737)."""
    log_in(client, member_of(db_session, group, Role.MEMBER), settings)

    page = client.get("/g/beispiel/scores").text
    topbar = page[page.index('<header class="nw-topbar">') : page.index("</header>")]

    assert '<a href="/g/beispiel" class="nw-brand"' in topbar
    title_link = 'href="/g/beispiel" class="nw-topbar-title-link" aria-label="Zur Startseite von '
    assert title_link in topbar
    # The menu button is a sibling of the links, never inside one
    assert topbar.index("data-nw-drawer-open") < topbar.index("nw-topbar-title-link")
