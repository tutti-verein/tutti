# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the module Inventar (#199): it registers itself, each group switches it on or off."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.groups.roles import standard_role, sync_standard_roles
from tutti.models import Group, Role, RolePermission
from tutti.modules import permission_sections
from tutti.seed import seed

PAGE = "/g/beispiel/inventory"
NAV_LINK = 'href="/g/beispiel/inventory"'
INVENTORY_PERMISSIONS = {
    "inventar.lesen",
    "inventar.schreiben",
    "inventar.ausgeben",
    "inventar.freigeben",
    "inventar.eigene",
}


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the default modules.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel")


def enable_inventory(db: Session, group: Group) -> None:
    """Switches the module Inventar on for the group, as its editors do in the settings.

    :param db: Database session of the test.
    :param group: Group to change.
    """
    group.enabled_modules = [*group.enabled_modules, "inventar"]
    db.commit()


def test_new_group_starts_without_inventar(db_session: Session) -> None:
    """Inventar is off by default, a group has to switch it on."""
    created = make_group(db_session, "neu")

    assert "inventar" not in created.enabled_modules


def test_module_off_answers_404_even_with_permission(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A switched-off module hides its page from an editor who holds every permission."""
    editor = make_user(db_session, "Nora")
    add_member(db_session, group, editor, Role.EDITOR)
    log_in(client, editor, settings)

    assert client.get(PAGE).status_code == 404


def test_tutti_sees_the_empty_state_and_the_navigation_entry(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """With the module on, the Notenwart role opens the page, which shows its empty state."""
    enable_inventory(db_session, group)
    editor = make_user(db_session, "Nora")
    add_member(db_session, group, editor, Role.EDITOR)
    log_in(client, editor, settings)

    response = client.get(PAGE)

    assert response.status_code == 200
    assert "Noch keine Gegenstände." in response.text
    assert NAV_LINK in response.text


def test_plain_member_gets_403_and_no_navigation_entry(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Without the read permission a member is refused and the sidebar does not list the module."""
    enable_inventory(db_session, group)
    member = make_user(db_session, "Max")
    add_member(db_session, group, member, Role.MEMBER)
    log_in(client, member, settings)

    assert client.get(PAGE).status_code == 403
    assert NAV_LINK not in client.get("/g/beispiel").text


def test_outsider_gets_404_even_with_the_module_on(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A user outside the group learns nothing about the module."""
    enable_inventory(db_session, group)
    log_in(client, make_user(db_session, "Fremd"), settings)

    assert client.get(PAGE).status_code == 404


def test_standard_roles_hold_the_inventory_permissions_after_sync(
    db_session: Session, group: Group
) -> None:
    """Inventarwart gets all three permissions back from the catalog, Mitglied gets none."""
    keeper = standard_role(db_session, group.id, "inventar")
    keeper.permissions = [
        held for held in keeper.permissions if held.permission not in INVENTORY_PERMISSIONS
    ]
    db_session.flush()
    # A stray grant to Mitglied must be taken away again
    member_role = standard_role(db_session, group.id, Role.MEMBER)
    member_role.permissions.append(RolePermission(permission="inventar.lesen"))
    db_session.flush()

    sync_standard_roles(db_session)
    db_session.expire_all()

    assert standard_role(db_session, group.id, "inventar").permission_keys == INVENTORY_PERMISSIONS
    assert not (
        standard_role(db_session, group.id, Role.EDITOR).permission_keys & INVENTORY_PERMISSIONS
    )
    assert not (
        standard_role(db_session, group.id, Role.MEMBER).permission_keys & INVENTORY_PERMISSIONS
    )


def test_api_profile_lists_inventar_only_when_the_group_switched_it_on(
    app: FastAPI, client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """``GET /api/v1/me`` names the module in the group's modules only while it is on."""
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    api_member(db_session, group)
    headers = bearer(idp.token())

    before = client.get("/api/v1/me", headers=headers).json()["groups"][0]["modules"]
    enable_inventory(db_session, group)
    after = client.get("/api/v1/me", headers=headers).json()["groups"][0]["modules"]

    assert {"key": "inventar", "label": "Inventar"} not in before
    assert {"key": "inventar", "label": "Inventar"} in after


def test_role_administration_offers_the_permissions_only_while_the_module_is_on(
    db_session: Session, group: Group
) -> None:
    """``permission_sections`` adds the section Inventar for a group that switched it on."""

    def offered() -> set[str]:
        """Returns the permission keys of all sections offered in the role administration."""
        return {
            permission.key
            for _, permissions in permission_sections(group)
            for permission in permissions
        }

    assert not offered() & INVENTORY_PERMISSIONS

    enable_inventory(db_session, group)

    assert offered() >= INVENTORY_PERMISSIONS
    assert "Inventar" in [label for label, _ in permission_sections(group)]


def test_seed_switches_inventar_on_for_the_demo_groups(
    db_session: Session, settings: Settings
) -> None:
    """All three demo groups show the new module."""
    seed(db_session, settings)

    groups = db_session.scalars(select(Group)).all()

    assert len(groups) == 3
    assert all("inventar" in demo.enabled_modules for demo in groups)


@pytest.mark.parametrize(
    ("path", "label"),
    [
        ("instruments", "Instrumente"),
        ("clothing", "Bekleidung"),
        ("office-supplies", "Büromaterial"),
        ("technology", "Technik"),
        ("event-equipment", "Fest &amp; Mobiliar"),
        ("other", "Sonstiges"),
    ],
)
def test_each_object_type_has_its_page_tab_and_the_stock_entry(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    path: str,
    label: str,
) -> None:
    """Every object type opens its page, marks its tab and lights "Bestand" in the menu (#466)."""
    enable_inventory(db_session, group)
    editor = make_user(db_session, "Nora")
    add_member(db_session, group, editor, Role.EDITOR)
    log_in(client, editor, settings)

    response = client.get(f"{PAGE}/{path}")

    assert response.status_code == 200
    assert f"<h1>{label}</h1>" in response.text
    assert f'href="{PAGE}/{path}" aria-current="page"' in response.text
    assert f'href="{PAGE}/instruments" title="Bestand" aria-current="page"' in response.text


def test_unknown_object_type_answers_404(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A path segment that names no object type is an unknown page."""
    enable_inventory(db_session, group)
    editor = make_user(db_session, "Nora")
    add_member(db_session, group, editor, Role.EDITOR)
    log_in(client, editor, settings)

    assert client.get(f"{PAGE}/boote").status_code == 404


def test_plain_member_gets_403_on_an_object_type(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The pages of the object types need the read permission like the start page."""
    enable_inventory(db_session, group)
    member = make_user(db_session, "Max")
    add_member(db_session, group, member, Role.MEMBER)
    log_in(client, member, settings)

    assert client.get(f"{PAGE}/instruments").status_code == 403
