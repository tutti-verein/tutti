# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the back link at the top left of detail and sub pages (#254).

Detail and sub pages render the ``back_link`` macro as ``<nav class="nw-crumbs">`` pointing one
level up; list pages have no such link because the sidebar already marks the section.
"""

import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.factories import (
    add_member,
    make_group,
    make_inventory_item,
    make_score_set,
    make_setlist,
    make_user,
)
from tests.helpers import log_in
from tutti.config import Settings
from tutti.models import Group, Role

NAV = re.compile(r'<nav class="nw-crumbs" aria-label="Zurück">\s*<a href="([^"]*)"')


@dataclass
class World:
    """Objects shared by the tests: a group and one object of each kind."""

    group: Group
    score_id: uuid.UUID
    setlist_id: uuid.UUID
    item_id: uuid.UUID


@pytest.fixture
def world(client: TestClient, settings: Settings, db_session: Session) -> World:
    """Creates a group with notes and inventory and logs in a member with every right.

    :param client: Test client.
    :param settings: App settings.
    :param db_session: Database session of the test.
    :return: The group and the ids of a score set, a setlist and an inventory item.
    """
    group = make_group(db_session, "beispiel")
    group.enabled_modules = [*group.enabled_modules, "inventar"]
    db_session.commit()
    user = make_user(db_session, "Iris")
    add_member(db_session, group, user, Role.EDITOR)
    log_in(client, user, settings)
    return World(
        group=group,
        score_id=make_score_set(db_session, group).id,
        setlist_id=make_setlist(db_session, group).id,
        item_id=make_inventory_item(db_session, group).id,
    )


def back_href(client: TestClient, path: str) -> str | None:
    """Fetches a page and reads the target of its back link.

    :param client: Logged-in test client.
    :param path: Page address.
    :return: The ``href`` of the back link, ``None`` when the page has none.
    """
    response = client.get(path)
    assert response.status_code == 200, path
    match = NAV.search(response.text)
    return match.group(1) if match else None


# Page and expected target, both built from the world so ids and slug are known.
CASES: dict[str, Callable[[World], tuple[str, str]]] = {
    "score detail": lambda w: (
        f"/g/beispiel/scores/{w.score_id}",
        "/g/beispiel/scores",
    ),
    "score edit": lambda w: (
        f"/g/beispiel/scores/{w.score_id}/edit",
        f"/g/beispiel/scores/{w.score_id}",
    ),
    "setlist detail": lambda w: (
        f"/g/beispiel/setlists/{w.setlist_id}",
        "/g/beispiel/setlists",
    ),
    "setlist edit": lambda w: (
        f"/g/beispiel/setlists/{w.setlist_id}/edit",
        f"/g/beispiel/setlists/{w.setlist_id}",
    ),
    "my folder of a setlist": lambda w: (
        f"/g/beispiel/folder/{w.setlist_id}",
        "/g/beispiel/folder",
    ),
    "inventory edit": lambda w: (
        f"/g/beispiel/inventory/instruments/{w.item_id}/edit",
        f"/g/beispiel/inventory/instruments/{w.item_id}",
    ),
    "inventory detail": lambda w: (
        f"/g/beispiel/inventory/instruments/{w.item_id}",
        "/g/beispiel/inventory/instruments",
    ),
    "loan form of a score set": lambda w: (
        f"/g/beispiel/loans/new?kind=noten.score_set&object_id={w.score_id}",
        f"/g/beispiel/scores/{w.score_id}",
    ),
}


@pytest.mark.parametrize("case", CASES)
def test_sub_page_links_one_level_up(client: TestClient, world: World, case: str) -> None:
    """A detail or sub page shows the back link with the address of the page above.

    :param client: Logged-in test client.
    :param world: Group and objects.
    :param case: Key into ``CASES``.
    """
    path, expected = CASES[case](world)
    assert back_href(client, path) == expected


@pytest.mark.parametrize(
    "path",
    ["/g/beispiel/scores", "/g/beispiel/setlists", "/g/beispiel/folder"],
)
def test_list_pages_have_no_back_link(client: TestClient, world: World, path: str) -> None:
    """A list page has no back link, the sidebar already marks the section.

    :param client: Logged-in test client.
    :param world: Group and objects.
    :param path: List page address.
    """
    assert back_href(client, path) is None
