# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the group switch in the sidebar (#126)."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.models import Role


def sidebar_of(page: str) -> str:
    """Cuts the sidebar out of a rendered page.

    :param page: HTML of a page.
    :return: The ``<aside>`` element.
    """
    start = page.index("<aside")
    return page[start : page.index("</aside>", start)]


def test_switch_lists_all_groups_with_the_active_one_marked(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """With several groups the sidebar names the active one and links to all of them."""
    user = make_user(db_session)
    add_member(
        db_session,
        make_group(db_session, "beispiel", "Musikverein Beispielstadt"),
        user,
        Role.MEMBER,
    )
    add_member(
        db_session, make_group(db_session, "muster", "Brassband Musterhausen"), user, Role.MEMBER
    )
    log_in(client, user, settings)

    sidebar = sidebar_of(client.get("/g/muster").text)

    assert "nw-group-switch" in sidebar
    assert 'aria-label="Gruppe wechseln, aktuell Brassband Musterhausen"' in sidebar
    assert 'href="/g/beispiel"' in sidebar
    assert 'href="/g/muster" aria-current="true"' in sidebar


def test_switch_is_missing_with_a_single_group(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Someone with one group keeps the plain sidebar."""
    user = make_user(db_session)
    add_member(
        db_session,
        make_group(db_session, "beispiel", "Musikverein Beispielstadt"),
        user,
        Role.MEMBER,
    )
    log_in(client, user, settings)

    sidebar = sidebar_of(client.get("/g/beispiel").text)

    assert "Gruppe wechseln" not in sidebar
    assert "Musikverein Beispielstadt" in sidebar


def test_switch_shows_only_own_groups(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Groups the user does not belong to never show up in the switch."""
    user = make_user(db_session)
    add_member(
        db_session,
        make_group(db_session, "beispiel", "Musikverein Beispielstadt"),
        user,
        Role.MEMBER,
    )
    add_member(
        db_session, make_group(db_session, "muster", "Brassband Musterhausen"), user, Role.MEMBER
    )
    make_group(db_session, "fremde", "Fremde Gruppe")
    log_in(client, user, settings)

    sidebar = sidebar_of(client.get("/g/beispiel").text)

    assert "Fremde Gruppe" not in sidebar
