# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the membership routes of the API (#919): candidates, taking in, removing, the members
of a role and leaving. Web and API share ``tutti.groups.membership`` and ``role_admin``."""

import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_inventory_item, make_user
from tests.test_member_open_loans import lend
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.groups.roles import standard_role
from tutti.models import (
    AccountState,
    Group,
    GroupRole,
    Membership,
    Role,
    RoleAuditEntry,
    RolePermission,
    User,
)
from tutti.modules.inventar.loans import LOAN_KIND as ITEM_KIND

BASE = "/api/v1/g/beispielstadt"


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Connects the app to a fake identity provider.

    :param app: App under test.
    :param settings: Settings of the app.
    :return: The fake IdP.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group with the token user as owner (editor with every standard role).

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispielstadt")
    api_member(db_session, created, Role.EDITOR)
    return created


def role_keys(db: Session, group: Group, user: User) -> set[str]:
    """Names the roles a user holds in the group.

    :param db: Database session.
    :param group: The group.
    :param user: The user.
    :return: Names of the roles, empty without membership.
    """
    membership = db.scalar(
        select(Membership).where(Membership.group_id == group.id, Membership.user_id == user.id)
    )
    db.expire_all()
    return set() if membership is None else {role.name for role in membership.roles}


def keeper_only(db: Session, group: Group) -> None:
    """Turns the token user into a group admin who is not an owner (no ``gruppe.rollen``).

    :param db: Database session.
    :param group: The group.
    """
    keeper = GroupRole(group_id=group.id, name="Mitgliederpflege")
    keeper.permissions = [RolePermission(permission="gruppe.verwalten")]
    db.add(keeper)
    membership = db.scalars(select(Membership).where(Membership.group_id == group.id)).one()
    membership.roles = [keeper]
    db.commit()


def test_candidates_name_users_without_a_membership(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """Users who wait for a group are offered, members are not."""
    newcomer = make_user(db_session, "Nora Neu")

    response = client.get(f"{BASE}/members/candidates", headers=bearer(idp.token()))

    assert response.status_code == 200
    ids = {entry["id"] for entry in response.json()}
    assert str(newcomer.id) in ids
    members = {str(m.user_id) for m in db_session.scalars(select(Membership)).all()}
    assert not ids & members


def test_post_takes_in_as_member_or_with_roles_for_owners(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """Without roles a Mitglied joins, an owner may name roles; the audit log has the entry."""
    plain = make_user(db_session, "Paula Plain")
    chosen = make_user(db_session, "Rolf Rolle")
    inventar = standard_role(db_session, group.id, "inventar")

    first = client.post(
        f"{BASE}/members", headers=bearer(idp.token()), json={"user_id": str(plain.id)}
    )
    second = client.post(
        f"{BASE}/members",
        headers=bearer(idp.token()),
        json={"user_id": str(chosen.id), "role_ids": [str(inventar.id)]},
    )

    assert (first.status_code, second.status_code) == (201, 201)
    assert second.json()["role_ids"] == [str(inventar.id)]
    assert len(role_keys(db_session, group, plain)) == 1
    assert role_keys(db_session, group, chosen) == {inventar.name}
    actions = db_session.scalars(select(RoleAuditEntry.action)).all()
    assert actions.count("member.add") == 2


def test_post_refuses_roles_from_a_caller_without_the_roles_right(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """A group admin who is no owner may take in, but not choose roles (403)."""
    keeper_only(db_session, group)
    newcomer = make_user(db_session, "Nora Neu")
    board = standard_role(db_session, group.id, "board")

    refused = client.post(
        f"{BASE}/members",
        headers=bearer(idp.token()),
        json={"user_id": str(newcomer.id), "role_ids": [str(board.id)]},
    )
    plain = client.post(
        f"{BASE}/members", headers=bearer(idp.token()), json={"user_id": str(newcomer.id)}
    )

    assert refused.status_code == 403
    assert plain.status_code == 201


def test_post_conflicts_and_unknown_ids(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """A user already in the group is 409, an unknown user or a foreign role is 404."""
    other = make_group(db_session, "fremd")
    foreign_role = standard_role(db_session, other.id, "board")
    newcomer = make_user(db_session, "Nora Neu")
    own = db_session.scalars(select(Membership).where(Membership.group_id == group.id)).one()

    again = client.post(
        f"{BASE}/members", headers=bearer(idp.token()), json={"user_id": str(own.user_id)}
    )
    ghost = client.post(
        f"{BASE}/members", headers=bearer(idp.token()), json={"user_id": str(uuid.uuid4())}
    )
    wrong_role = client.post(
        f"{BASE}/members",
        headers=bearer(idp.token()),
        json={"user_id": str(newcomer.id), "role_ids": [str(foreign_role.id)]},
    )

    assert (again.status_code, ghost.status_code, wrong_role.status_code) == (409, 404, 404)
    assert role_keys(db_session, group, newcomer) == set()


def test_delete_removes_a_member_and_protects_the_last_owner(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """A member goes with 204, the last owner is 409, a foreign membership 404."""
    colleague = add_member(db_session, group, make_user(db_session, "Kai"))
    own = db_session.scalars(
        select(Membership).where(Membership.group_id == group.id, Membership.id != colleague.id)
    ).one()
    other = make_group(db_session, "fremd")
    stranger = add_member(db_session, other, make_user(db_session, "Fremd"))

    gone = client.delete(f"{BASE}/members/{colleague.id}", headers=bearer(idp.token()))
    last_owner = client.delete(f"{BASE}/members/{own.id}", headers=bearer(idp.token()))
    foreign = client.delete(f"{BASE}/members/{stranger.id}", headers=bearer(idp.token()))

    assert (gone.status_code, last_owner.status_code, foreign.status_code) == (204, 409, 404)
    assert db_session.get(Membership, colleague.id) is None
    assert db_session.get(Membership, stranger.id) is not None
    assert "member.remove" in db_session.scalars(select(RoleAuditEntry.action)).all()


def test_admin_without_the_roles_right_cannot_remove_an_owner(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """Removing an owner is the business of owners (403)."""
    keeper_only(db_session, group)
    owner = add_member(db_session, group, make_user(db_session, "Olga"), Role.EDITOR)
    holder = GroupRole(group_id=group.id, name="Besitz")
    holder.permissions = [RolePermission(permission="gruppe.rollen")]
    owner.roles = [holder]
    db_session.add(holder)
    db_session.commit()

    response = client.delete(f"{BASE}/members/{owner.id}", headers=bearer(idp.token()))

    assert response.status_code == 403
    assert db_session.get(Membership, owner.id) is not None


def test_put_and_delete_give_and_take_a_role(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """The role of a member is added and taken away, the last role is kept (422)."""
    member = add_member(db_session, group, make_user(db_session, "Kai"))
    inventar = standard_role(db_session, group.id, "inventar")
    url = f"{BASE}/roles/{inventar.id}/members/{member.id}"

    added = client.put(url, headers=bearer(idp.token()))
    again = client.put(url, headers=bearer(idp.token()))
    removed = client.delete(url, headers=bearer(idp.token()))
    gone = client.delete(url, headers=bearer(idp.token()))
    only = standard_role(db_session, group.id, "member")
    last = client.delete(f"{BASE}/roles/{only.id}/members/{member.id}", headers=bearer(idp.token()))

    assert str(inventar.id) in added.json()["role_ids"]
    assert again.status_code == 200 and removed.status_code == 200 and gone.status_code == 200
    assert str(inventar.id) not in removed.json()["role_ids"]
    assert last.status_code == 422


def test_role_members_of_a_foreign_group_are_404(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """A role or a member of another group answers 404."""
    other = make_group(db_session, "fremd")
    foreign_role = standard_role(db_session, other.id, "board")
    foreign_member = add_member(db_session, other, make_user(db_session, "Fremd"))
    own_role = standard_role(db_session, group.id, "inventar")

    wrong_role = client.put(
        f"{BASE}/roles/{foreign_role.id}/members/{foreign_member.id}", headers=bearer(idp.token())
    )
    wrong_member = client.put(
        f"{BASE}/roles/{own_role.id}/members/{foreign_member.id}", headers=bearer(idp.token())
    )

    assert (wrong_role.status_code, wrong_member.status_code) == (404, 404)


def test_leave_removes_the_own_membership(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """With a second owner in the group the member leaves; a second call is 404."""
    add_member(db_session, group, make_user(db_session, "Olga"), Role.EDITOR)

    first = client.post(f"{BASE}/leave", headers=bearer(idp.token()))
    again = client.post(f"{BASE}/leave", headers=bearer(idp.token()))

    assert first.status_code == 200
    assert first.json()["open_loans"]["total"] == 0
    assert db_session.scalars(select(Membership).where(Membership.group_id == group.id)).one()
    assert again.status_code == 404


def test_last_owner_cannot_leave(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """With nobody else holding the owner right leaving answers 409 and keeps the membership."""
    response = client.post(f"{BASE}/leave", headers=bearer(idp.token()))

    assert response.status_code == 409
    assert db_session.scalars(select(Membership).where(Membership.group_id == group.id)).one()


def test_member_without_the_right_gets_403_and_outsider_404(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    """A plain member may read nothing of this, a foreign group answers 404."""
    api_member(db_session, make_group(db_session, "beispielstadt"), Role.MEMBER)
    make_group(db_session, "fremd")
    headers = bearer(idp.token())
    newcomer = make_user(db_session, "Nora Neu")

    candidates = client.get(f"{BASE}/members/candidates", headers=headers)
    add = client.post(f"{BASE}/members", headers=headers, json={"user_id": str(newcomer.id)})
    foreign = client.get("/api/v1/g/fremd/members/candidates", headers=headers)

    assert (candidates.status_code, add.status_code, foreign.status_code) == (403, 403, 404)


def test_post_takes_in_nobody_of_another_account(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """A member of a group of another account is as unknown as an invented id (404)."""
    stranger = make_user(db_session, "Frieda Fremd")
    foreign = make_group(
        db_session,
        "fremd",
        account=create_account(db_session, "Fremd", [make_user(db_session, "F")]),
    )
    add_member(db_session, foreign, stranger)

    response = client.post(
        f"{BASE}/members", headers=bearer(idp.token()), json={"user_id": str(stranger.id)}
    )

    assert response.status_code == 404
    assert db_session.scalars(select(Membership).where(Membership.group_id == group.id)).one()


def test_waiting_users_need_their_address_when_there_are_several_accounts(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """Nobody knows which club they wait for (#1125): hidden, unless the address is named."""
    create_account(db_session, "Fremd", [make_user(db_session, "F")])
    waiting = make_user(db_session, "Nora Neu")
    waiting.email = "nora@example.org"
    db_session.commit()
    headers = bearer(idp.token())
    url = f"{BASE}/members/candidates"

    listed = client.get(url, headers=headers).json()
    found = client.get(url, params={"email": "Nora@example.org"}, headers=headers).json()
    body = {"user_id": str(waiting.id)}
    without = client.post(f"{BASE}/members", headers=headers, json=body)
    body["email"] = "nora@example.org"
    taken = client.post(f"{BASE}/members", headers=headers, json=body)

    assert listed == []
    assert [entry["id"] for entry in found] == [str(waiting.id)]
    assert (without.status_code, taken.status_code) == (404, 201)


def test_read_only_account_refuses_new_members_but_lets_members_leave(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """Taking in is a write (403), leaving works like on the web."""
    newcomer = make_user(db_session, "Nora Neu")
    add_member(db_session, group, make_user(db_session, "Olga"), Role.EDITOR)
    group.account.state = AccountState.READ_ONLY
    db_session.commit()

    taken = client.post(
        f"{BASE}/members", headers=bearer(idp.token()), json={"user_id": str(newcomer.id)}
    )
    left = client.post(f"{BASE}/leave", headers=bearer(idp.token()))

    assert taken.status_code == 403
    assert left.status_code == 200


def test_remove_asks_for_confirmation_while_the_member_has_loans(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """Open loans answer 409 `open_loans`; with `confirm=true` the member goes (204)."""
    group.enabled_modules = [*group.enabled_modules, "inventar"]
    holder = add_member(db_session, group, make_user(db_session, "Hanna Halter"))
    item = make_inventory_item(db_session, group, "Tenorhorn", number="IN-0012")
    lend(db_session, group, ITEM_KIND, item.id, holder.user)
    url = f"{BASE}/members/{holder.id}"

    asked = client.delete(url, headers=bearer(idp.token()))
    forced = client.delete(f"{url}?confirm=true", headers=bearer(idp.token()))

    assert asked.status_code == 409
    assert asked.json()["detail"]["code"] == "open_loans"
    assert asked.json()["detail"]["total"] == 1
    assert forced.status_code == 204
    assert db_session.get(Membership, holder.id) is None
