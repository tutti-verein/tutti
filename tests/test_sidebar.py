# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the sidebar: administration block, user block and the abbreviated name."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.models import Group, Role


def sidebar_of(page: str) -> str:
    """Cuts the sidebar out of a rendered page.

    :param page: HTML of a page.
    :return: The ``<aside>`` element.
    """
    start = page.index("<aside")
    return page[start : page.index("</aside>", start)]


def open_as(
    client: TestClient,
    settings: Settings,
    db: Session,
    group: Group,
    role: Role,
    *,
    name: str = "Max Muster",
    is_admin: bool = False,
) -> None:
    """Creates a member with the given role and logs the client in as them.

    :param client: Test client to log in.
    :param settings: Settings of the app under test.
    :param db: Database session of the test.
    :param group: Group the user joins.
    :param role: Role in the group.
    :param name: Display name of the user.
    :param is_admin: Whether the user is also an app admin.
    """
    user = make_user(db, name, is_admin=is_admin)
    add_member(db, group, user, role)
    log_in(client, user, settings)


def test_member_sees_no_administration_block(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Without the right to administrate, the block does not exist."""
    group = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    open_as(client, settings, db_session, group, Role.MEMBER)

    assert "nw-side-admin" not in sidebar_of(client.get("/g/beispiel").text)


def test_administration_is_folded_on_normal_pages_and_open_on_its_own(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The block sits closed at the bottom, but shows where you are on an administration page."""
    group = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    open_as(client, settings, db_session, group, Role.EDITOR)

    closed = sidebar_of(client.get("/g/beispiel/scores").text)
    opened = sidebar_of(client.get("/g/beispiel/admin/members").text)

    assert '<details class="nw-side-admin">' in closed
    assert '<details class="nw-side-admin" open>' in opened


def test_profile_is_only_in_the_user_block(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """ "Mein Profil" appears once, in the user block, not in the list of areas."""
    group = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    open_as(client, settings, db_session, group, Role.MEMBER)

    sidebar = sidebar_of(client.get("/g/beispiel").text)

    assert sidebar.count("Mein Profil") == 2  # title attribute and label of the one entry
    assert sidebar.index("Mein Profil") > sidebar.index("nw-side-user")


def test_user_block_opens_on_the_profile_page(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The profile page shows the user block open and marks the entry."""
    group = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    open_as(client, settings, db_session, group, Role.MEMBER)

    sidebar = sidebar_of(client.get("/g/beispiel/profile").text)

    assert '<details class="nw-side-user" open>' in sidebar
    assert 'aria-current="page"' in sidebar


def test_long_name_comes_with_an_abbreviation_for_the_script(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The first name becomes an initial with a dot, a single word has nothing to shorten."""
    group = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    open_as(client, settings, db_session, group, Role.MEMBER, name="Maximilian Mustermann")

    sidebar = sidebar_of(client.get("/g/beispiel").text)

    assert 'data-nw-name-full="Maximilian Mustermann"' in sidebar
    assert 'data-nw-name-short="M. Mustermann"' in sidebar


def test_single_word_name_has_no_abbreviation(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """A name without a space is only cut by the stylesheet."""
    group = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    open_as(client, settings, db_session, group, Role.MEMBER, name="Madonna")

    sidebar = sidebar_of(client.get("/g/beispiel").text)

    assert 'data-nw-name-full="Madonna"' in sidebar
    assert "data-nw-name-short" not in sidebar
