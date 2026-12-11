# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the order of the modules in the settings of a group (#738): move, reset, rights."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.models import Group, Role
from tutti.modules import ordered_modules

BASE = "/g/beispiel/admin/settings/modules/order"
SETTINGS = "/g/beispiel/admin/settings"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with Noten, Import and Inventar switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    group = make_group(db_session, "beispiel")
    group.enabled_modules = ["noten", "import", "inventar"]
    db_session.commit()
    return group


def log_in_as(
    db: Session, client: TestClient, settings: Settings, group: Group, role: Role
) -> None:
    """Logs in a new member with the role.

    :param db: Database session of the test.
    :param client: Test client.
    :param settings: Settings of the app.
    :param group: Group to join.
    :param role: Role in the group.
    """
    user = make_user(db, f"User {role.value}")
    add_member(db, group, user, role)
    log_in(client, user, settings)


def keys(group: Group) -> list[str]:
    """Lists the module keys in display order.

    :param group: Group to ask, reloaded first.
    :return: Keys of the enabled modules in order.
    """
    return [module.key for module in ordered_modules(group)]


def test_move_down_and_up_changes_the_order(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Plain form posts move a module one step and flash the result."""
    log_in_as(db_session, client, settings, group, Role.EDITOR)
    first = keys(group)[0]

    response = client.post(
        f"{BASE}/move", data={"module": first, "direction": "down"}, follow_redirects=False
    )
    assert response.status_code == 303
    db_session.refresh(group)
    assert keys(group)[1] == first
    assert "Reihenfolge gespeichert." in client.get(SETTINGS).text

    client.post(f"{BASE}/move", data={"module": first, "direction": "up"})
    db_session.refresh(group)
    assert keys(group)[0] == first


def test_first_row_has_no_up_and_last_no_down_button(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The edge rows offer only the moves that exist."""
    log_in_as(db_session, client, settings, group, Role.EDITOR)

    page = client.get(SETTINGS).text

    assert page.count('name="direction" value="up"') == 2
    assert page.count('name="direction" value="down"') == 2
    assert "Standardreihenfolge wiederherstellen" not in page


def test_moving_at_the_edge_changes_nothing(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Up on the first module is a no-op, an unknown module or direction stores nothing."""
    log_in_as(db_session, client, settings, group, Role.EDITOR)
    first = keys(group)[0]

    client.post(f"{BASE}/move", data={"module": first, "direction": "up"})
    assert "Reihenfolge gespeichert." not in client.get(SETTINGS).text
    client.post(f"{BASE}/move", data={"module": "gibtsnicht", "direction": "down"})
    client.post(f"{BASE}/move", data={"module": first, "direction": "sideways"})

    db_session.refresh(group)
    assert keys(group)[0] == first
    assert group.module_order is None


def test_reset_returns_to_the_default_order(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The reset button appears with a custom order and removes it."""
    log_in_as(db_session, client, settings, group, Role.EDITOR)
    default = keys(group)
    client.post(f"{BASE}/move", data={"module": default[0], "direction": "down"})
    assert "Standardreihenfolge wiederherstellen" in client.get(SETTINGS).text

    client.post(f"{BASE}/reset")

    db_session.refresh(group)
    assert group.module_order is None
    assert keys(group) == default


def test_member_without_the_right_is_turned_away(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Members cannot change the order, and nothing is stored."""
    log_in_as(db_session, client, settings, group, Role.MEMBER)

    move = client.post(f"{BASE}/move", data={"module": "noten", "direction": "down"})
    reset = client.post(f"{BASE}/reset")

    assert move.status_code == 403
    assert reset.status_code == 403
    db_session.refresh(group)
    assert group.module_order is None


def test_disabled_module_keeps_its_stored_position(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A switched-off module in the middle of the stored order stays where it is."""
    group.module_order = ["noten", "organisation", "import", "inventar"]
    db_session.commit()
    log_in_as(db_session, client, settings, group, Role.EDITOR)

    client.post(f"{BASE}/move", data={"module": "noten", "direction": "down"})

    db_session.refresh(group)
    assert group.module_order == ["import", "organisation", "noten", "inventar"]
