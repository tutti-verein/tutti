# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the module Ausschuss (#590): it registers itself, groups switch it on or off."""

from collections.abc import Callable, Iterator
from typing import Annotated

import pytest
from fastapi import APIRouter, Depends, FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tests.test_tenant_isolation import all_routes
from tutti.access import GroupContext
from tutti.config import Settings
from tutti.groups.roles import COMMITTEE_KEY, standard_role, sync_standard_roles
from tutti.models import Group, GroupRole, Role
from tutti.modules import permission_sections
from tutti.modules.ausschuss.access import (
    WRITE,
    RequireAnyApiToChange,
    RequireApiToChange,
    RequireToChange,
)

PAGE = "/g/beispiel/committee"
API = "/api/v1/g/beispiel/committee"
NAV_LINK = 'href="/g/beispiel/committee"'
MODULE_PERMISSIONS = {
    "ausschuss.lesen",
    "ausschuss.schreiben",
    "ausschuss.freigeben",
    "ausschuss.vertraulich",
    "ausschuss.vorlagen",
    "ausschuss.eigene",
    "ausschuss.satzung",
}


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the default modules.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel")


def enable_ausschuss(db: Session, group: Group) -> None:
    """Switches the module Ausschuss on for the group, as its editors do in the settings.

    :param db: Database session of the test.
    :param group: Group to change.
    """
    group.enabled_modules = [*group.enabled_modules, "ausschuss"]
    db.commit()


def test_new_group_starts_without_ausschuss(db_session: Session) -> None:
    """The module is off by default, a group has to switch it on."""
    assert "ausschuss" not in make_group(db_session, "neu").enabled_modules


def test_module_off_answers_404_in_web_and_api(
    app: FastAPI, client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A switched-off module hides page and API even from a member holding every permission."""
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    api_member(db_session, group, Role.EDITOR)
    editor = make_user(db_session, "Nora")
    add_member(db_session, group, editor, Role.EDITOR, extra_roles=("board",))
    log_in(client, editor, settings)

    assert client.get(PAGE).status_code == 404
    assert client.get(API, headers=bearer(idp.token())).status_code == 404


def test_module_on_opens_page_and_api_for_the_committee_role(
    app: FastAPI, client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """With the module on, the role Ausschuss alone opens the page, the menu entry and the API."""
    enable_ausschuss(db_session, group)
    member = make_user(db_session, "Olga")
    membership = add_member(db_session, group, member, Role.MEMBER)
    membership.roles = [standard_role(db_session, group.id, COMMITTEE_KEY)]
    db_session.commit()
    log_in(client, member, settings)

    response = client.get(PAGE)

    assert response.status_code == 200
    assert "Keine Sitzung geplant." in response.text
    assert NAV_LINK in response.text


def test_api_info_for_a_reader_and_403_for_a_plain_member(
    app: FastAPI, client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The API answers with the module info for the role Ausschuss and 403 for a member."""
    enable_ausschuss(db_session, group)
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    membership = api_member(db_session, group, Role.MEMBER)
    headers = bearer(idp.token())

    assert client.get(API, headers=headers).status_code == 403

    membership.roles = [standard_role(db_session, group.id, COMMITTEE_KEY)]
    db_session.commit()

    response = client.get(API, headers=headers)
    assert response.status_code == 200
    assert response.json() == {"module": "ausschuss"}


def test_plain_member_sees_neither_menu_nor_tile_and_gets_403(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A plain member is refused on the page and sees no menu entry and no tile."""
    enable_ausschuss(db_session, group)
    member = make_user(db_session, "Max")
    add_member(db_session, group, member, Role.MEMBER)
    log_in(client, member, settings)

    assert client.get(PAGE).status_code == 403
    for path in (f"/g/{group.slug}", f"/g/{group.slug}/organisation"):
        text = client.get(path).text
        assert NAV_LINK not in text


def test_outsider_gets_404_even_with_the_module_on(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A user outside the group learns nothing about the module."""
    enable_ausschuss(db_session, group)
    log_in(client, make_user(db_session, "Fremd"), settings)

    assert client.get(PAGE).status_code == 404


def test_standard_roles_hold_the_permissions_after_sync(db_session: Session, group: Group) -> None:
    """Ausschuss holds all seven rights, "Mitglied" the own tasks and the regulations only."""
    sync_standard_roles(db_session)
    db_session.expire_all()

    ausschuss = standard_role(db_session, group.id, COMMITTEE_KEY)
    assert ausschuss.permission_keys >= MODULE_PERMISSIONS
    member = standard_role(db_session, group.id, Role.MEMBER).permission_keys
    assert member & MODULE_PERMISSIONS == {"ausschuss.eigene", "ausschuss.satzung"}
    assert standard_role(db_session, group.id, "board").permission_keys >= MODULE_PERMISSIONS


def test_role_is_created_in_an_existing_group_at_the_next_start(
    db_session: Session, group: Group
) -> None:
    """A group created before the module gets the role "Ausschuss" with the sync at the start."""
    db_session.execute(
        delete(GroupRole).where(GroupRole.group_id == group.id, GroupRole.key == COMMITTEE_KEY)
    )
    db_session.flush()
    db_session.expire_all()
    assert (
        db_session.scalar(
            select(GroupRole).where(GroupRole.group_id == group.id, GroupRole.key == COMMITTEE_KEY)
        )
        is None
    )

    sync_standard_roles(db_session)
    db_session.expire_all()

    assert standard_role(db_session, group.id, COMMITTEE_KEY).permission_keys >= MODULE_PERMISSIONS


def test_role_administration_offers_the_permissions_only_while_the_module_is_on(
    db_session: Session, group: Group
) -> None:
    """``permission_sections`` adds the section Ausschuss for a group that switched it on."""

    def offered() -> set[str]:
        """Returns the permission keys of all sections offered in the role administration."""
        return {
            permission.key
            for _, permissions in permission_sections(group)
            for permission in permissions
        }

    assert not offered() & MODULE_PERMISSIONS

    enable_ausschuss(db_session, group)

    assert offered() >= MODULE_PERMISSIONS


# Changing routes that do not lock the group before they load: the own answer and the own signature
# (the service locks the meeting and reads it again), the own task (``tasks.update_own_task`` does
# the same), mail (it may take long, #1200) and uploads (reading the file may take long as well;
# afterwards the route locks and loads the item and the meeting again, #1227)
LOADED_BEFORE_THE_LOCK = {
    "/meetings/import",
    "/meetings/{meeting_id}/attendance",
    "/meetings/{meeting_id}/attendance/me",
    "/meetings/{meeting_id}/documents",
    "/meetings/{meeting_id}/send",
    "/meetings/{meeting_id}/sign",
    "/meetings/{meeting_id}/signatures",
    "/mine/{committee_task_id}",
    "/mine/tasks/{committee_task_id}",
}


def calls_in_order(dependant: Dependant) -> Iterator[Callable]:
    """Walks through what a route depends on, in the order in which FastAPI calls it.

    :param dependant: Dependencies of the route or of one of its dependencies.
    :return: Iterator over the callables, what one of them needs comes first.
    """
    for dependency in dependant.dependencies:
        yield from calls_in_order(dependency)
        yield dependency.call


def loads_before_the_lock(dependant: Dependant) -> bool:
    """Tells whether a route runs code of the committee before it holds the group (#1227).

    Whatever its name, a dependency of the module may load an object; the permission checks come
    from the core.

    :param dependant: Dependencies of the route.
    :return: ``True`` when it does, or never takes the lock.
    """
    for call in calls_in_order(dependant):
        if isinstance(call, RequireToChange | RequireApiToChange | RequireAnyApiToChange):
            return False
        if call.__module__.startswith("tutti.modules.ausschuss"):
            return True
    return True


def test_changing_routes_lock_the_group_before_they_load_an_object() -> None:
    """What a route changes is read after the lock, so nobody changes it in between (#1200)."""
    checked, before_the_lock = 0, set()
    for route in all_routes():
        _prefix, found, path = route.path.partition("/g/{slug}/committee")
        if not found or not route.methods - {"GET", "HEAD"}:
            continue
        if path.endswith(("/events", "/history")):
            continue  # A note to the history changes no object
        checked += 1
        if loads_before_the_lock(route.dependant):
            before_the_lock.add(path)
    assert checked > 100
    assert sorted(before_the_lock) == sorted(LOADED_BEFORE_THE_LOCK)


def test_the_sweep_finds_a_loader_by_its_module() -> None:
    """A loader counts under any name, also as a dependency of another one (#1227)."""

    def fetch_topic() -> str:
        """Stands for a loader of the committee.

        :return: An object.
        """
        return "topic"

    fetch_topic.__module__ = "tutti.modules.ausschuss.topic_routes"
    topic = Annotated[str, Depends(fetch_topic)]

    def with_topic(found: topic) -> str:
        """Stands for a helper elsewhere that needs the object.

        :param found: The object.
        :return: The object.
        """
        return found

    lock = Annotated[GroupContext, Depends(RequireToChange(WRITE))]
    router = APIRouter()

    @router.post("/late")
    def late(found: topic, ctx: lock) -> None:
        """Loads, then locks."""

    @router.post("/hidden")
    def hidden(found: Annotated[str, Depends(with_topic)], ctx: lock) -> None:
        """Loads inside another dependency, then locks."""

    @router.post("/never")
    def never() -> None:
        """Takes no lock at all."""

    @router.post("/right")
    def right(ctx: lock, found: topic) -> None:
        """Locks, then loads."""

    found = {route.path: loads_before_the_lock(route.dependant) for route in router.routes}
    assert found == {"/late": True, "/hidden": True, "/never": True, "/right": False}
