# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for membership in the app: users wait after the first login, the board takes them in."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tests.test_accounts import second_account
from tutti.config import Settings
from tutti.groups.membership import MemberAddError, users_without_membership
from tutti.groups.membership import add_member as take_in
from tutti.groups.role_admin import Actor
from tutti.groups.roles import standard_role
from tutti.models import AccountState, Group, Membership, Role, RoleAuditEntry, User


def is_member(db: Session, group: Group, user: User) -> bool:
    """Tells whether the user has a membership in the group.

    :param db: Database session of the test.
    :param group: Group to check.
    :param user: User to check.
    :return: ``True`` for a member.
    """
    found = db.scalar(
        select(Membership.id).where(Membership.group_id == group.id, Membership.user_id == user.id)
    )
    return found is not None


def roles_of(db: Session, group: Group, user: User) -> set[str]:
    """Lists the keys of the roles a user holds in a group.

    :param db: Database session of the test.
    :param group: Group of the membership.
    :param user: Member.
    :return: Role keys, empty for a non-member.
    """
    db.expire_all()
    membership = db.scalar(
        select(Membership).where(Membership.group_id == group.id, Membership.user_id == user.id)
    )
    return {role.key for role in membership.roles} if membership else set()


def test_user_waits_without_group_after_the_first_login(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """A signed-in user sees no group and is told that the board takes them in."""
    make_group(db_session, "beispiel")
    log_in(client, make_user(db_session, "Neu"), settings)

    page = client.get("/")

    assert "Du bist noch in keiner Gruppe" in page.text
    assert "Vorstand" in page.text
    assert 'href="/join"' not in page.text
    assert client.get("/g/beispiel").status_code == 404


def test_board_sees_and_takes_in_a_new_user_with_roles(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The member page lists users without membership; the owner picks their roles."""
    group = make_group(db_session, "beispiel")
    board = make_user(db_session, "Vorstand")
    add_member(db_session, group, board, extra_roles=("board",))
    newcomer = make_user(db_session, "Nora Neu")
    log_in(client, board, settings)

    page = client.get("/g/beispiel/admin/members").text
    response = client.post(
        "/g/beispiel/admin/members",
        data={
            "user_id": str(newcomer.id),
            "role": [
                str(standard_role(db_session, group.id, Role.MEMBER).id),
                str(standard_role(db_session, group.id, "inventar").id),
            ],
        },
        follow_redirects=False,
    )

    assert "Nora Neu" in page and "Aufnehmen" in page
    assert response.status_code == 303
    assert roles_of(db_session, group, newcomer) == {"member", "inventar"}
    entry = db_session.scalars(select(RoleAuditEntry).where(RoleAuditEntry.action == "member.add"))
    assert entry.one().subject == "Nora Neu"
    assert "Nora Neu" not in client.get("/g/beispiel/admin/members").text.split("Angemeldet")[-1]


def test_admin_without_roles_right_takes_in_as_plain_member(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Picking roles is the business of owners; a group admin without it adds a Mitglied."""
    group = make_group(db_session, "beispiel")
    from tutti.models import GroupRole, RolePermission

    keeper = GroupRole(group_id=group.id, name="Mitgliederpflege")
    keeper.permissions = [RolePermission(permission="gruppe.verwalten")]
    db_session.add(keeper)
    admin = make_user(db_session)
    membership = add_member(db_session, group, admin)
    membership.roles.append(keeper)
    db_session.commit()
    newcomer = make_user(db_session, "Nora")
    log_in(client, admin, settings)

    client.post(
        "/g/beispiel/admin/members",
        data={
            "user_id": str(newcomer.id),
            "role": str(standard_role(db_session, group.id, "board").id),
        },
    )

    assert roles_of(db_session, group, newcomer) == {"member"}


def test_member_cannot_take_anybody_in(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Without ``gruppe.verwalten`` the route answers 403 and nothing changes."""
    group = make_group(db_session, "beispiel")
    member = make_user(db_session)
    add_member(db_session, group, member)
    newcomer = make_user(db_session)
    log_in(client, member, settings)

    response = client.post("/g/beispiel/admin/members", data={"user_id": str(newcomer.id)})

    assert response.status_code == 403
    assert not is_member(db_session, group, newcomer)


def test_role_of_another_group_or_unknown_user_answers_404(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Ids from elsewhere never reach the membership."""
    group = make_group(db_session, "beispiel")
    foreign = make_group(db_session, "fremd")
    board = make_user(db_session)
    add_member(db_session, group, board, Role.EDITOR)
    newcomer = make_user(db_session)
    log_in(client, board, settings)

    foreign_role = client.post(
        "/g/beispiel/admin/members",
        data={
            "user_id": str(newcomer.id),
            "role": str(standard_role(db_session, foreign.id, Role.MEMBER).id),
        },
    )
    unknown_user = client.post(
        "/g/beispiel/admin/members", data={"user_id": "00000000-0000-0000-0000-000000000000"}
    )

    assert foreign_role.status_code == 404
    assert unknown_user.status_code == 404
    assert not is_member(db_session, group, newcomer)


def test_existing_member_cannot_be_taken_in_twice(db_session: Session) -> None:
    """A second take-in is refused with a message, the roles stay as they are."""
    group = make_group(db_session, "beispiel")
    user = make_user(db_session)
    add_member(db_session, group, user, Role.EDITOR, extra_roles=())
    member_role = standard_role(db_session, group.id, Role.MEMBER)

    with pytest.raises(MemberAddError):
        take_in(db_session, group, user, [member_role], Actor.of(user))


def test_take_in_needs_a_role(db_session: Session) -> None:
    """A member without any role would hold nothing, so it is refused."""
    group = make_group(db_session, "beispiel")

    with pytest.raises(MemberAddError):
        take_in(db_session, group, make_user(db_session), [], Actor.of(make_user(db_session)))


def test_locked_account_takes_nobody_in(db_session: Session) -> None:
    """A read-only account may not change, so it gets no new members."""
    group = make_group(db_session, "beispiel")
    group.account.state = AccountState.READ_ONLY
    db_session.commit()

    with pytest.raises(MemberAddError):
        take_in(
            db_session,
            group,
            make_user(db_session),
            [standard_role(db_session, group.id, Role.MEMBER)],
            Actor.of(make_user(db_session)),
        )


def test_users_without_membership_hides_other_accounts(db_session: Session) -> None:
    """Members of the same account are listed, other tenants and whoever may wait for them not."""
    group = make_group(db_session, "beispiel")
    sibling = make_group(db_session, "jugend")
    foreign = make_group(
        db_session, "fremd", account=second_account(db_session, make_user(db_session, "Besitzer"))
    )
    for name, target in (("Drin", group), ("Geschwister", sibling), ("Fremd", foreign)):
        add_member(db_session, target, make_user(db_session, name))
    waiting = make_user(db_session, "Wartet")
    waiting.email = "Wartet.Hier@example.org"
    db_session.flush()

    def names(**asked: Any) -> set[str]:
        """Names of the offered users."""
        return {user.display_name for user in users_without_membership(db_session, group, **asked)}

    assert names() == {"Geschwister"}
    assert names(email=" wartet.hier@EXAMPLE.org ") == {"Wartet"}
    assert names(email="wartet.hier") == names(email="%") == set()
    stranger = db_session.scalars(select(User).where(User.display_name == "Fremd")).one()
    assert names(email=stranger.email or "-") == set()
    assert {"Geschwister", "Wartet", "Besitzer"} <= names(sees_all=True)
    assert not {"Drin", "Fremd"} & names(sees_all=True)


def test_board_takes_in_a_waiting_user_by_address_when_there_are_several_clubs(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The page asks for the address (#1125); the id alone takes nobody in."""
    group = make_group(db_session, "beispiel")
    second_account(db_session, make_user(db_session, "Besitzer"))
    board = make_user(db_session)
    add_member(db_session, group, board, Role.EDITOR)
    newcomer = make_user(db_session, "Nora Neu")
    newcomer.email = "nora@example.org"
    db_session.commit()
    log_in(client, board, settings)
    page = "/g/beispiel/admin/members"

    assert "Nora Neu" not in client.get(page).text
    assert "wartet niemand" in client.get(f"{page}?email=nora@example.com").text
    assert "Nora Neu" in client.get(f"{page}?email=nora@example.org").text
    assert client.post(page, data={"user_id": str(newcomer.id)}).status_code == 404
    assert not is_member(db_session, group, newcomer)
    client.post(page, data={"user_id": str(newcomer.id), "email": "nora@example.org"})
    assert is_member(db_session, group, newcomer)


def test_app_admin_takes_in_a_waiting_user_from_the_list_with_several_clubs(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The app admin knows every club, so the list stays and nobody asks for an address (#1125)."""
    group = make_group(db_session, "beispiel")
    second_account(db_session, make_user(db_session, "Besitzer"))
    newcomer = make_user(db_session, "Nora Neu")
    db_session.commit()
    log_in(client, make_user(db_session, "Admina", is_admin=True), settings)
    page = "/g/beispiel/admin/members"

    shown = client.get(page).text
    assert "Nora Neu" in shown
    assert 'name="email"' not in shown
    client.post(page, data={"user_id": str(newcomer.id)})
    assert is_member(db_session, group, newcomer)


def test_role_sent_twice_is_stored_once(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """A repeated role id would break the key of ``membership_roles``; it counts once."""
    group = make_group(db_session, "beispiel")
    board = make_user(db_session)
    add_member(db_session, group, board, Role.EDITOR)
    newcomer = make_user(db_session)
    member_role = str(standard_role(db_session, group.id, Role.MEMBER).id)
    log_in(client, board, settings)

    response = client.post(
        "/g/beispiel/admin/members",
        data={"user_id": str(newcomer.id), "role": [member_role, member_role]},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert roles_of(db_session, group, newcomer) == {"member"}


def test_refused_take_in_shows_the_reason(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """An existing member gets the message and keeps their roles; an owner naming no role takes
    the newcomer in as plain "Mitglied" and is led to the role page (#469)."""
    group = make_group(db_session, "beispiel")
    board = make_user(db_session)
    add_member(db_session, group, board, Role.EDITOR)
    member = make_user(db_session, "Schon Da")
    add_member(db_session, group, member)
    newcomer = make_user(db_session)
    log_in(client, board, settings)

    member_role = str(standard_role(db_session, group.id, Role.MEMBER).id)
    twice = client.post(
        "/g/beispiel/admin/members", data={"user_id": str(member.id), "role": member_role}
    )
    no_role = client.post(
        "/g/beispiel/admin/members", data={"user_id": str(newcomer.id)}, follow_redirects=False
    )

    assert "Schon Da ist schon Mitglied." in twice.text
    assert roles_of(db_session, group, member) == {"member"}
    assert no_role.status_code == 303
    assert no_role.headers["location"].endswith("/roles")
    assert is_member(db_session, group, newcomer)
    assert roles_of(db_session, group, newcomer) == {"member"}


def test_app_admin_without_membership_takes_in_with_roles(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The app admin needs no membership to take a user in and is named in the audit log."""
    group = make_group(db_session, "beispiel")
    admin = make_user(db_session, "Admina", is_admin=True)
    newcomer = make_user(db_session, "Nora")
    log_in(client, admin, settings)

    client.post(
        "/g/beispiel/admin/members",
        data={
            "user_id": str(newcomer.id),
            "role": str(standard_role(db_session, group.id, "board").id),
        },
    )

    assert roles_of(db_session, group, newcomer) == {"board"}
    assert not is_member(db_session, group, admin)
    entry = db_session.scalars(select(RoleAuditEntry).where(RoleAuditEntry.action == "member.add"))
    assert entry.one().actor_name == "Admina"


def test_outsider_cannot_take_anybody_in(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """A user without membership in the group gets 404 and nobody joins."""
    make_group(db_session, "beispiel")
    group = db_session.scalar(select(Group).where(Group.slug == "beispiel"))
    outsider = make_user(db_session)
    newcomer = make_user(db_session)
    log_in(client, outsider, settings)

    response = client.post("/g/beispiel/admin/members", data={"user_id": str(newcomer.id)})

    assert response.status_code == 404
    assert not is_member(db_session, group, newcomer)


def test_old_join_routes_are_gone(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Invitation links and join requests no longer exist."""
    log_in(client, make_user(db_session), settings)

    assert client.get("/join").status_code == 404
    assert client.get("/join/abc").status_code == 404


def test_member_leaves_the_group(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    group = make_group(db_session, "beispiel")
    user = make_user(db_session)
    add_member(db_session, group, user)
    log_in(client, user, settings)

    response = client.post("/g/beispiel/leave", follow_redirects=False)

    assert response.headers["location"] == "/"
    assert not is_member(db_session, group, user)


def test_last_owner_cannot_leave_but_others_can(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    group = make_group(db_session, "beispiel")
    owner = make_user(db_session)
    add_member(db_session, group, owner, Role.EDITOR)
    log_in(client, owner, settings)

    response = client.post("/g/beispiel/leave", follow_redirects=False)

    assert response.headers["location"] == "/g/beispiel/profile"
    assert is_member(db_session, group, owner)

    other = make_user(db_session)
    add_member(db_session, group, other)
    log_in(client, other, settings)
    client.post("/g/beispiel/leave")
    assert not is_member(db_session, group, other)
