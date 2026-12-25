# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for own roles, their assignment, the owner protection and the audit log (web and API)."""

import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import insert, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.groups.role_admin import (
    Actor,
    RoleError,
    RoleProblem,
    create_role,
    delete_role,
    set_member_roles,
    update_role,
)
from tutti.groups.roles import standard_role
from tutti.models import (
    Group,
    GroupRole,
    Membership,
    Role,
    RoleAuditEntry,
    RolePermission,
    User,
)
from tutti.models.group import membership_roles


def owner_of(db: Session, group: Group) -> tuple[User, Membership]:
    """Creates an owner: a member with the standard editor role.

    :param db: Database session of the test.
    :param group: Group to join.
    :return: The user and their membership.
    """
    user = make_user(db, "Besitzerin")
    return user, add_member(db, group, user, Role.EDITOR)


def actor(user: User) -> Actor:
    """Builds the audit actor of a user.

    :param user: User who acts.
    :return: The actor.
    """
    return Actor.of(user)


def test_own_role_is_created_with_permissions_and_logged(db_session: Session) -> None:
    group = make_group(db_session)
    user, _ = owner_of(db_session, group)

    role = create_role(db_session, group, "  Kasse  ", ["noten.lesen"], actor(user))

    assert role.name == "Kasse"
    assert role.permission_keys == {"noten.lesen"}
    entry = db_session.scalars(select(RoleAuditEntry)).one()
    assert (entry.action, entry.subject, entry.actor_name) == ("role.create", "Kasse", "Besitzerin")


@pytest.mark.parametrize(
    ("name", "permissions", "problem"),
    [
        ("  ", [], RoleProblem.NAME_EMPTY),
        ("x" * 61, [], RoleProblem.NAME_EMPTY),
        ("notenwart", [], RoleProblem.NAME_TAKEN),
        ("Kasse", ["gibt.es.nicht"], RoleProblem.UNKNOWN_PERMISSION),
    ],
)
def test_invalid_roles_are_refused(
    db_session: Session, name: str, permissions: list[str], problem: RoleProblem
) -> None:
    group = make_group(db_session)
    user, _ = owner_of(db_session, group)

    with pytest.raises(RoleError) as error:
        create_role(db_session, group, name, permissions, actor(user))

    assert error.value.problem == problem


def test_standard_roles_cannot_be_changed_or_deleted(db_session: Session) -> None:
    group = make_group(db_session)
    user, _ = owner_of(db_session, group)
    editor = standard_role(db_session, group.id, Role.EDITOR)

    with pytest.raises(RoleError) as update:
        update_role(db_session, group, editor, "Anders", [], actor(user))
    with pytest.raises(RoleError) as delete:
        delete_role(db_session, group, editor, actor(user))

    assert update.value.problem == delete.value.problem == RoleProblem.STANDARD_ROLE


def test_role_in_use_cannot_be_deleted(db_session: Session) -> None:
    group = make_group(db_session)
    user, _ = owner_of(db_session, group)
    role = create_role(db_session, group, "Kasse", [], actor(user))
    member = add_member(db_session, group, make_user(db_session))
    set_member_roles(db_session, group, member, [role.id], actor(user))

    with pytest.raises(RoleError) as error:
        delete_role(db_session, group, role, actor(user))
    set_member_roles(
        db_session,
        group,
        member,
        [standard_role(db_session, group.id, Role.MEMBER).id],
        actor(user),
    )
    delete_role(db_session, group, role, actor(user))

    assert error.value.problem == RoleProblem.ROLE_IN_USE
    assert db_session.get(GroupRole, role.id) is None


def test_member_without_role_is_refused(db_session: Session) -> None:
    group = make_group(db_session)
    user, _ = owner_of(db_session, group)
    member = add_member(db_session, group, make_user(db_session))

    with pytest.raises(RoleError) as error:
        set_member_roles(db_session, group, member, [], actor(user))

    assert error.value.problem == RoleProblem.NO_ROLE


def test_role_of_another_group_is_refused(db_session: Session) -> None:
    group = make_group(db_session, "heimat")
    foreign = make_group(db_session, "fremd")
    user, _ = owner_of(db_session, group)
    member = add_member(db_session, group, make_user(db_session))
    foreign_role = standard_role(db_session, foreign.id, Role.EDITOR)

    with pytest.raises(RoleError) as error:
        set_member_roles(db_session, group, member, [foreign_role.id], actor(user))

    assert error.value.problem == RoleProblem.UNKNOWN_ROLE


def test_last_owner_keeps_their_role(db_session: Session) -> None:
    """The last holder of ``gruppe.rollen`` can neither lose the role nor its permission."""
    group = make_group(db_session)
    user, owner = owner_of(db_session, group)
    member_role = standard_role(db_session, group.id, Role.MEMBER)
    custom = create_role(db_session, group, "Verwalter", ["gruppe.rollen"], actor(user))
    set_member_roles(db_session, group, owner, [custom.id], actor(user))

    with pytest.raises(RoleError) as take_role:
        set_member_roles(db_session, group, owner, [member_role.id], actor(user))
    with pytest.raises(RoleError) as drop_permission:
        update_role(db_session, group, custom, "Verwalter", ["noten.lesen"], actor(user))

    assert take_role.value.problem == drop_permission.value.problem == RoleProblem.LAST_OWNER


def test_a_second_owner_makes_changes_possible(db_session: Session) -> None:
    group = make_group(db_session)
    user, owner = owner_of(db_session, group)
    owner_of(db_session, group)

    set_member_roles(
        db_session, group, owner, [standard_role(db_session, group.id, Role.MEMBER).id], actor(user)
    )

    assert owner.role == Role.MEMBER


def test_default_is_read_only_and_every_write_right_is_granted(db_session: Session) -> None:
    """A plain member reads, a custom role adds exactly the write right it names."""
    group = make_group(db_session)
    user, _ = owner_of(db_session, group)
    member = add_member(db_session, group, make_user(db_session))
    # Besides reading, members tick off their own tasks of organisation and committee (#441, #590)
    assert member.roles[0].permission_keys == {
        "ausschuss.eigene",
        "ausschuss.satzung",
        "buchhaltung.auslagen",
        "mitglieder.selbst",
        "noten.lesen",
        "organisation.lesen",
        "organisation.eigene",
    }

    writer = create_role(db_session, group, "Schreiber", ["noten.schreiben"], actor(user))
    set_member_roles(
        db_session,
        group,
        member,
        [member.roles[0].id, writer.id],
        actor(user),
    )

    assert {key for role in member.roles for key in role.permission_keys} == {
        "ausschuss.eigene",
        "ausschuss.satzung",
        "buchhaltung.auslagen",
        "mitglieder.selbst",
        "noten.lesen",
        "noten.schreiben",
        "organisation.lesen",
        "organisation.eigene",
    }


# --- web


def test_owner_manages_roles_in_the_web(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    group = make_group(db_session, "beispiel")
    user, _ = owner_of(db_session, group)
    log_in(client, user, settings)

    created = client.post(
        "/g/beispiel/admin/roles",
        data={"name": "Kasse", "permission": ["noten.lesen"]},
        follow_redirects=False,
    )
    role = db_session.scalar(select(GroupRole).where(GroupRole.name == "Kasse"))
    saved = client.post(
        f"/g/beispiel/admin/roles/{role.id}",
        data={"name": "Kassenwart", "permission": ["noten.lesen", "noten.schreiben"]},
        follow_redirects=False,
    )
    db_session.refresh(role)
    page = client.get("/g/beispiel/admin/roles").text
    log = client.get("/g/beispiel/admin/roles/log").text
    deleted = client.post(f"/g/beispiel/admin/roles/{role.id}/delete", follow_redirects=False)

    assert created.status_code == saved.status_code == deleted.status_code == 303
    assert role.name == "Kassenwart" and role.permission_keys == {"noten.lesen", "noten.schreiben"}
    assert "Kassenwart" in page and "Standard" in page
    assert "Rolle angelegt" in log and "Rolle geändert" in log and "Besitzerin" in log
    assert "role.create" not in log
    assert db_session.get(GroupRole, role.id) is None


def test_web_shows_the_reason_of_a_refusal(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    group = make_group(db_session, "beispiel")
    user, _ = owner_of(db_session, group)
    log_in(client, user, settings)

    response = client.post("/g/beispiel/admin/roles", data={"name": "Mitglied"})

    assert response.status_code == 400
    assert "schon eine Rolle mit diesem Namen" in response.text


def test_member_assignment_and_owner_protection_in_the_web(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    group = make_group(db_session, "beispiel")
    user, owner = owner_of(db_session, group)
    log_in(client, user, settings)
    member_role = standard_role(db_session, group.id, Role.MEMBER)

    client.post(f"/g/beispiel/admin/members/{owner.id}/roles", data={"role": str(member_role.id)})
    db_session.refresh(owner)
    removal = client.post(f"/g/beispiel/admin/members/{owner.id}/remove")

    assert owner.role == Role.EDITOR
    assert removal.status_code == 400
    assert db_session.get(Membership, owner.id) is not None


def test_removing_a_member_is_logged(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    group = make_group(db_session, "beispiel")
    user, _ = owner_of(db_session, group)
    member = add_member(db_session, group, make_user(db_session, "Neu"))
    log_in(client, user, settings)

    client.post(f"/g/beispiel/admin/members/{member.id}/remove")

    entry = db_session.scalars(select(RoleAuditEntry)).one()
    assert (entry.action, entry.subject) == ("member.remove", "Neu")


def test_group_admin_without_roles_right_cannot_open_the_role_pages(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """``gruppe.verwalten`` alone is not enough: roles are the business of the owners."""
    group = make_group(db_session, "beispiel")
    user = make_user(db_session)
    member = add_member(db_session, group, user)
    owner, _ = owner_of(db_session, group)
    admin_role = create_role(db_session, group, "Verwalter", ["gruppe.verwalten"], actor(owner))
    set_member_roles(db_session, group, member, [admin_role.id], actor(owner))
    db_session.commit()
    log_in(client, user, settings)

    assert client.get("/g/beispiel/admin/members").status_code == 200
    assert client.get("/g/beispiel/admin/roles").status_code == 403
    assert client.get("/g/beispiel/admin/roles/log").status_code == 403


# --- API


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


def headers_of(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the Bearer header of a user who keeps their app-managed memberships.

    :param idp: Fake IdP that signs the token.
    :param user: User the token is for.
    :return: Header for the test client.
    """
    return bearer(idp.token(sub=user.oidc_subject, email=user.email, groups=[]))


def test_api_roles_lifecycle(client: TestClient, idp: FakeIdp, db_session: Session) -> None:
    group = make_group(db_session, "beispiel")
    user, _ = owner_of(db_session, group)
    headers = headers_of(idp, user)

    permissions = client.get("/api/v1/g/beispiel/permissions", headers=headers).json()
    created = client.post(
        "/api/v1/g/beispiel/roles",
        headers=headers,
        json={"name": "Kasse", "permissions": ["noten.lesen"]},
    )
    role_id = created.json()["id"]
    changed = client.put(
        f"/api/v1/g/beispiel/roles/{role_id}",
        headers=headers,
        json={"name": "Kassenwart", "permissions": ["noten.lesen", "noten.schreiben"]},
    )
    roles = client.get("/api/v1/g/beispiel/roles", headers=headers).json()
    log = client.get("/api/v1/g/beispiel/roles/log", headers=headers).json()["items"]
    deleted = client.delete(f"/api/v1/g/beispiel/roles/{role_id}", headers=headers)

    assert {"gruppe.rollen", "noten.schreiben"} <= {p["key"] for p in permissions}
    assert created.status_code == 201 and created.json()["standard"] is False
    assert changed.json()["permissions"] == ["noten.lesen", "noten.schreiben"]
    assert [r["standard"] for r in roles] == [True] * 9 + [False]
    assert {entry["action"] for entry in log} == {"role.create", "role.update"}
    # The API keeps writing the German text, whatever the log stores (#586)
    assert {entry["action"]: entry["detail"] for entry in log} == {
        "role.create": "noten.lesen",
        "role.update": "umbenannt von „Kasse“; hinzu: noten.schreiben",
    }
    assert deleted.status_code == 204


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"name": "Notenwart", "permissions": []}, 409),
        ({"name": "", "permissions": []}, 422),
        ({"name": "Neu", "permissions": ["gibt.es.nicht"]}, 422),
    ],
)
def test_api_refuses_invalid_roles(
    client: TestClient, idp: FakeIdp, db_session: Session, body: dict, code: int
) -> None:
    group = make_group(db_session, "beispiel")
    user, _ = owner_of(db_session, group)

    response = client.post("/api/v1/g/beispiel/roles", headers=headers_of(idp, user), json=body)

    assert response.status_code == code


def test_api_standard_role_is_read_only(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    group = make_group(db_session, "beispiel")
    user, _ = owner_of(db_session, group)
    editor = standard_role(db_session, group.id, Role.EDITOR)
    headers = headers_of(idp, user)

    put = client.put(
        f"/api/v1/g/beispiel/roles/{editor.id}",
        headers=headers,
        json={"name": "X", "permissions": []},
    )
    delete = client.delete(f"/api/v1/g/beispiel/roles/{editor.id}", headers=headers)

    assert put.status_code == delete.status_code == 409


def test_api_assigns_roles_and_protects_the_last_owner(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    group = make_group(db_session, "beispiel")
    user, owner = owner_of(db_session, group)
    member = add_member(db_session, group, make_user(db_session, "Neu"))
    member_role = standard_role(db_session, group.id, Role.MEMBER)
    editor_role = standard_role(db_session, group.id, Role.EDITOR)
    headers = headers_of(idp, user)

    members = client.get("/api/v1/g/beispiel/members", headers=headers).json()
    promoted = client.put(
        f"/api/v1/g/beispiel/members/{member.id}/roles",
        headers=headers,
        json={"role_ids": [str(editor_role.id)]},
    )
    no_role = client.put(
        f"/api/v1/g/beispiel/members/{member.id}/roles", headers=headers, json={"role_ids": []}
    )
    demoted = client.put(
        f"/api/v1/g/beispiel/members/{member.id}/roles",
        headers=headers,
        json={"role_ids": [str(member_role.id)]},
    )
    demote_self = client.put(
        f"/api/v1/g/beispiel/members/{owner.id}/roles",
        headers=headers,
        json={"role_ids": [str(member_role.id)]},
    )

    assert len(members) == 2
    assert promoted.json()["role_ids"] == [str(editor_role.id)]
    assert no_role.status_code == 422
    assert demoted.status_code == 200
    assert demote_self.status_code == 409


def test_api_foreign_ids_answer_404(client: TestClient, idp: FakeIdp, db_session: Session) -> None:
    group = make_group(db_session, "heimat")
    foreign = make_group(db_session, "fremd")
    user, _ = owner_of(db_session, group)
    foreign_owner, foreign_membership = owner_of(db_session, foreign)
    foreign_role = standard_role(db_session, foreign.id, Role.EDITOR)
    headers = headers_of(idp, user)

    role = client.put(
        f"/api/v1/g/heimat/roles/{foreign_role.id}",
        headers=headers,
        json={"name": "X", "permissions": []},
    )
    member = client.put(
        f"/api/v1/g/heimat/members/{foreign_membership.id}/roles",
        headers=headers,
        json={"role_ids": [str(foreign_role.id)]},
    )
    own_member = add_member(db_session, group, make_user(db_session))
    smuggled = client.put(
        f"/api/v1/g/heimat/members/{own_member.id}/roles",
        headers=headers,
        json={"role_ids": [str(foreign_role.id)]},
    )

    assert role.status_code == member.status_code == smuggled.status_code == 404
    assert foreign_owner is not None and uuid.UUID(str(foreign_role.id))


def test_api_needs_the_roles_right(client: TestClient, idp: FakeIdp, db_session: Session) -> None:
    group = make_group(db_session, "beispiel")
    owner_of(db_session, group)
    plain = make_user(db_session)
    add_member(db_session, group, plain)

    response = client.get("/api/v1/g/beispiel/roles", headers=headers_of(idp, plain))

    assert response.status_code == 403


def test_me_lists_the_permissions_per_group(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    group = make_group(db_session, "beispiel")
    plain = make_user(db_session)
    add_member(db_session, group, plain)

    body = client.get("/api/v1/me", headers=headers_of(idp, plain)).json()

    assert body["groups"][0]["permissions"] == [
        "ausschuss.eigene",
        "ausschuss.satzung",
        "buchhaltung.auslagen",
        "mitglieder.selbst",
        "noten.lesen",
        "organisation.eigene",
        "organisation.lesen",
    ]


# --- review findings


def test_group_admin_cannot_remove_an_owner(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Removing an owner needs the roles right, ``gruppe.verwalten`` alone does not suffice."""
    group = make_group(db_session, "beispiel")
    owner, owner_membership = owner_of(db_session, group)
    admin = make_user(db_session, "Verwalter")
    admin_membership = add_member(db_session, group, admin)
    role = create_role(db_session, group, "Verwalter", ["gruppe.verwalten"], actor(owner))
    set_member_roles(db_session, group, admin_membership, [role.id], actor(owner))
    plain = add_member(db_session, group, make_user(db_session, "Neu"))
    db_session.commit()
    log_in(client, admin, settings)

    refused = client.post(f"/g/beispiel/admin/members/{owner_membership.id}/remove")
    allowed = client.post(f"/g/beispiel/admin/members/{plain.id}/remove", follow_redirects=False)

    assert refused.status_code == 403
    assert db_session.get(Membership, owner_membership.id) is not None
    assert allowed.status_code == 303


@pytest.mark.parametrize("per_page", [0, 201])
def test_api_log_page_size_is_validated(
    client: TestClient, idp: FakeIdp, db_session: Session, per_page: int
) -> None:
    group = make_group(db_session, "beispiel")
    user, _ = owner_of(db_session, group)

    response = client.get(
        f"/api/v1/g/beispiel/roles/log?per_page={per_page}", headers=headers_of(idp, user)
    )

    assert response.status_code == 422


def test_group_without_owner_can_still_be_repaired(db_session: Session) -> None:
    """If the IdP removed the last owner, unrelated changes stay possible."""
    group = make_group(db_session)
    actor_user = make_user(db_session)
    member = add_member(db_session, group, make_user(db_session))
    editor = standard_role(db_session, group.id, Role.EDITOR)

    set_member_roles(db_session, group, member, [editor.id], actor(actor_user))

    assert member.role == Role.EDITOR


def test_setting_roles_takes_away_a_role_given_meanwhile(db_session: Session) -> None:
    """Somebody else gave a role after the member was loaded; log and roles agree (#1046)."""
    group = make_group(db_session, "beispiel")
    member = add_member(db_session, group, make_user(db_session, "Kim"), Role.MEMBER)
    plain, editor = (standard_role(db_session, group.id, r) for r in (Role.MEMBER, Role.EDITOR))
    assert [role.id for role in member.roles] == [plain.id]
    # Past the session, as another request does it
    db_session.execute(insert(membership_roles).values(membership_id=member.id, role_id=editor.id))

    set_member_roles(db_session, group, member, [plain.id], Actor(None, "Lena"))
    db_session.commit()
    db_session.expire_all()

    assert [role.id for role in member.roles] == [plain.id]


def test_saving_a_role_takes_away_a_permission_given_meanwhile(db_session: Session) -> None:
    """Somebody else saved the role after it was loaded; the last save counts (#1046)."""
    group = make_group(db_session, "beispiel")
    role = create_role(db_session, group, "Archiv", ["noten.lesen"], Actor(None, "Lena"))
    db_session.commit()
    assert role.permission_keys == {"noten.lesen"}
    # Past the session, as another request does it
    for key in ("noten.ausleihen", "inventar.lesen"):
        db_session.execute(insert(RolePermission).values(role_id=role.id, permission=key))

    update_role(
        db_session, group, role, "Archiv", ["noten.lesen", "inventar.lesen"], Actor(None, "Kim")
    )
    db_session.commit()
    db_session.expire_all()

    assert role.permission_keys == {"noten.lesen", "inventar.lesen"}
    entry = db_session.scalars(
        select(RoleAuditEntry).where(RoleAuditEntry.action == "role.update")
    ).one()
    assert entry.detail_data == {"removed": ["noten.ausleihen"]}
