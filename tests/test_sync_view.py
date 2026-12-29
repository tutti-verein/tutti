# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests that a cursor of an offline sync holds for one member and their rights only (#1120)."""

import base64
import json
import re
import uuid
from dataclasses import replace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from tests.accounting_helpers import make_books
from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_user
from tutti.access import GroupContext
from tutti.config import Settings
from tutti.models import Group, GroupRole, Membership, Role, RolePermission
from tutti.modules import switch_modules
from tutti.sync_view import condensed, view_of

pytestmark = pytest.mark.xdist_group("buchhaltung")

# Sync route of each module below the group and the right that opens it
ROUTES = {
    "inventory/sync": "inventar.lesen",
    "organisation/sync": "organisation.lesen",
    "committee/sync": "ausschuss.lesen",
    "register/sync": "mitglieder.lesen",
    "accounting/sync": "buchhaltung.lesen",
    "accounting/my-expenses/sync": "buchhaltung.auslagen",
}
MODULES = ("inventar", "organisation", "ausschuss", "mitglieder", "buchhaltung")


@pytest.fixture
def club(db_session: Session, settings: Settings) -> Group:
    """Creates a group with every module that has a sync of its own.

    :param db_session: Database session of the test.
    :param settings: Settings of the app.
    :return: The group.
    """
    group = make_books(db_session, settings).group
    switch_modules(db_session, group, {*group.enabled_modules, *MODULES})
    db_session.commit()
    return group


def with_counter(cursor: str, group: Group) -> str:
    """Writes a cursor the way it was before #1120, with the counter of the rights as a number.

    :param cursor: A valid cursor.
    :param group: Its group.
    :return: The same cursor with the number in place of the fingerprint.
    """
    parts = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
    views = [i for i, part in enumerate(parts) if re.fullmatch(r"(.*:)?[0-9a-f]{16}", str(part))]
    assert len(views) == 1, parts
    parts[views[0]] = group.rights_version
    return base64.urlsafe_b64encode(json.dumps(parts).encode()).decode().rstrip("=")


@pytest.mark.parametrize("path", ROUTES)
def test_a_lost_app_admin_syncs_in_full(
    app: FastAPI,
    client: TestClient,
    db_session: Session,
    settings: Settings,
    club: Group,
    path: str,
) -> None:
    """The rights of an app admin come from the token, losing them raises no counter."""
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    role = GroupRole(group_id=club.id, name="Nur lesen")
    role.permissions = [RolePermission(permission=ROUTES[path])]
    db_session.add(role)
    api_member(db_session, club, Role.MEMBER).roles = [role]
    db_session.commit()
    url = f"/api/v1/g/{club.slug}/{path}"
    admin, member = bearer(idp.token(groups=["tutti-admins"])), bearer(idp.token())

    def cursor_of(headers: dict[str, str]) -> str:
        """Syncs in full.

        :param headers: Token header.
        :return: The cursor of the last page.
        """
        answer = client.get(url, headers=headers).json()
        while answer.get("has_more"):
            answer = client.get(url, headers=headers, params={"since": answer["cursor"]}).json()
        return answer["cursor"]

    before = cursor_of(admin)
    assert client.get(url, headers=admin, params={"since": before}).status_code == 200

    refused = client.get(url, headers=member, params={"since": before})
    assert refused.status_code == 410, refused.text
    assert refused.json()["detail"]["code"] == "cursor_expired"
    after = cursor_of(member)
    assert client.get(url, headers=member, params={"since": after}).status_code == 200
    old = client.get(url, headers=member, params={"since": with_counter(after, club)})
    assert old.status_code == 410, old.text
    assert old.json()["detail"]["code"] == "cursor_expired"


@pytest.mark.parametrize("path", ROUTES)
def test_the_rights_of_others_keep_the_cursor(
    app: FastAPI,
    client: TestClient,
    db_session: Session,
    settings: Settings,
    club: Group,
    path: str,
) -> None:
    """A role of somebody else loads nothing again, somebody who leaves does (#1064)."""
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    role, unused = (GroupRole(group_id=club.id, name=name) for name in ("Nur lesen", "Leer"))
    role.permissions = [RolePermission(permission=ROUTES[path])]
    db_session.add_all([role, unused])
    api_member(db_session, club, Role.MEMBER).roles = [role]
    other = add_member(db_session, club, make_user(db_session, "Kim"), Role.MEMBER)
    db_session.commit()
    url, headers = f"/api/v1/g/{club.slug}/{path}", bearer(idp.token())
    cursor = client.get(url, headers=headers, params={"limit": 200}).json()["cursor"]
    before = db_session.scalar(select(Group.rights_version).where(Group.id == club.id))

    other.roles = [unused]
    db_session.commit()
    db_session.expire_all()
    assert db_session.scalar(select(Group.rights_version).where(Group.id == club.id)) > before
    assert client.get(url, headers=headers, params={"since": cursor}).status_code == 200

    db_session.delete(other)
    db_session.commit()
    assert client.get(url, headers=headers, params={"since": cursor}).status_code == 410


def test_the_view_names_group_member_rights_and_members(db_session: Session, club: Group) -> None:
    """Whatever an answer depends on changes the view, the order of the rights does not."""
    user, other = make_user(db_session, "Lena"), make_user(db_session, "Kim")
    ctx = GroupContext(
        group=club,
        user=user,
        membership=Membership(user_id=user.id, group_id=club.id),
        permissions=frozenset({"inventar.lesen", "ausschuss.lesen"}),
    )
    view = view_of(db_session, ctx)
    same = replace(ctx, permissions=frozenset({"ausschuss.lesen", "inventar.lesen"}))

    assert view_of(db_session, same) == view
    assert view_of(db_session, replace(ctx, user=other)) != view
    assert view_of(db_session, replace(ctx, group=make_group(db_session, "nachbar"))) != view
    assert view_of(db_session, replace(ctx, permissions=frozenset({"inventar.lesen"}))) != view

    db_session.execute(
        update(Group).where(Group.id == club.id).values(rights_version=Group.rights_version + 1)
    )
    assert view_of(db_session, ctx) == view
    # A module switched off hides its names in the answers of the others, and back again
    modules = list(club.enabled_modules)
    club.enabled_modules = [key for key in modules if key != "organisation"]
    assert view_of(db_session, ctx) != view
    club.enabled_modules = modules[::-1]
    assert view_of(db_session, ctx) == view
    # The counter of another club says nothing about the cursor of this one
    own_account, club.account_id = club.account_id, uuid.uuid4()
    with db_session.no_autoflush:
        assert view_of(db_session, ctx) != view
    club.account_id = own_account
    # Other books of the same club hold other entries
    club.accounting_books_id = uuid.uuid4()
    with db_session.no_autoflush:
        assert view_of(db_session, ctx) != view
    club.accounting_books_id = None
    add_member(db_session, club, other, Role.MEMBER)
    assert view_of(db_session, ctx) != view


def test_condensed_keeps_parts_apart() -> None:
    """Parts do not run into each other, equal parts give the same text."""
    assert condensed("a", ["b"]) == condensed("a", ["b"])
    assert condensed("ab", "c") != condensed("a", "bc")
    assert len(condensed()) == 16
