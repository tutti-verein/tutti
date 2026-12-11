# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the sidebar: menus, administration, user block and the abbreviated name."""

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


def test_administration_is_one_entry_on_pages_of_the_daily_work(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The way to the administration is a plain entry at the bottom, no folding block (#466)."""
    group = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    open_as(client, settings, db_session, group, Role.EDITOR)

    sidebar = sidebar_of(client.get("/g/beispiel/scores").text)

    assert '<div class="nw-side-admin">' in sidebar
    assert 'href="/g/beispiel/admin/settings" title="Verwaltung"' in sidebar
    assert '<details class="nw-side-group" open>' in sidebar
    assert "Zurück zur Gruppe" not in sidebar


def test_pages_of_the_administration_list_its_sections(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """On its pages the sidebar shows the sections of the administration as folding menus (#742)."""
    group = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    open_as(client, settings, db_session, group, Role.EDITOR)

    sidebar = sidebar_of(client.get("/g/beispiel/admin/members").text)

    assert "Zurück zur Gruppe" in sidebar
    for heading in ("Gruppe", "Noten", "Ausleihe", "Auswertung"):
        assert f'<span class="nw-side-label">{heading}</span>' in sidebar
    # Only the section of the current page is open
    assert sidebar.count('<details class="nw-side-group" open>') == 1
    open_menu = sidebar[sidebar.index('<details class="nw-side-group" open>') :]
    assert "Mitglieder" in open_menu[: open_menu.index("</details>")]
    assert 'href="/g/beispiel/admin/members" title="Mitglieder" aria-current="page"' in sidebar
    assert "nw-side-admin" not in sidebar


def test_the_pdf_import_stays_in_the_menu_of_the_score_archive(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The import pages lie below /admin, but belong to the daily work of "Noten"."""
    group = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    group.enabled_modules = ["noten", "import"]
    open_as(client, settings, db_session, group, Role.EDITOR)

    sidebar = sidebar_of(client.get("/g/beispiel/admin/imports").text)

    assert 'title="PDF-Import" aria-current="page"' in sidebar
    assert "Zurück zur Gruppe" not in sidebar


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
