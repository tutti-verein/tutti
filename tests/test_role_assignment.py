# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web tests for assigning roles (#469): the page per member, the page per role, the member list
with search and filter, and taking in a newcomer as plain "Mitglied"."""

import re
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.groups.role_admin import Actor, create_role, set_member_roles
from tutti.groups.roles import standard_role
from tutti.models import Group, GroupRole, Membership, Role, RoleAuditEntry, User

BASE = "/g/beispiel/admin"


def role_keys(db: Session, membership: Membership) -> set[str | None]:
    """Reads the keys of the roles a membership holds, fresh from the database.

    :param db: Database session of the test.
    :param membership: Membership to read.
    :return: Role keys; ``None`` stands for an own role.
    """
    db.expire_all()
    return {role.key for role in db.get(Membership, membership.id).roles}


def role_names(db: Session, membership: Membership) -> set[str]:
    """Reads the names of the roles a membership holds, fresh from the database.

    :param db: Database session of the test.
    :param membership: Membership to read.
    :return: Role names.
    """
    db.expire_all()
    return {role.name for role in db.get(Membership, membership.id).roles}


def key_role(db: Session, group: Group, key: str) -> GroupRole:
    """Finds a standard role of a group by its key.

    :param db: Database session of the test.
    :param group: Group of the role.
    :param key: Key such as ``"board"``.
    :return: The role.
    """
    return db.scalar(select(GroupRole).where(GroupRole.group_id == group.id, GroupRole.key == key))


def owner(db: Session, group: Group, name: str = "Besitzerin") -> tuple[User, Membership]:
    """Adds an owner: a member with the board role, which holds ``gruppe.rollen``.

    :param db: Database session of the test.
    :param group: Group to join.
    :param name: Display name.
    :return: User and membership.
    """
    user = make_user(db, name)
    return user, add_member(db, group, user, extra_roles=("board",))


def admin_without_roles_right(db: Session, group: Group) -> User:
    """Adds a member whose only role grants ``gruppe.verwalten``, like a board-like own role.

    :param db: Database session of the test.
    :param group: Group to join; needs an owner already.
    :return: The user.
    """
    boss, _ = owner(db, group, "Chefin")
    user = make_user(db, "Verwalter")
    membership = add_member(db, group, user)
    role = create_role(db, group, "Verwalter", ["gruppe.verwalten"], Actor.of(boss))
    set_member_roles(db, group, membership, [role.id], Actor.of(boss))
    db.commit()
    return user


# --- page of a member


def test_owner_sees_the_roles_of_a_member_grouped(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The owner gets the page with the group headings and the held roles ticked."""
    group = make_group(db_session, "beispiel")
    user, _ = owner(db_session, group)
    member = add_member(db_session, group, make_user(db_session, "Neu"))
    own = create_role(db_session, group, "Kasse", [], Actor.of(user))
    set_member_roles(
        db_session, group, member, [*(r.id for r in member.roles), own.id], Actor.of(user)
    )
    db_session.commit()
    log_in(client, user, settings)

    response = client.get(f"{BASE}/members/{member.id}/roles")

    assert response.status_code == 200
    for heading in ("Grundrollen", "Module", "Eigene Rollen"):
        assert heading in response.text
    member_id = standard_role(db_session, group.id, Role.MEMBER).id
    board_id = key_role(db_session, group, "board").id
    assert f'id="role-{member_id}" name="role" value="{member_id}" checked' in response.text
    assert f'id="role-{own.id}" name="role" value="{own.id}" checked' in response.text
    assert f'value="{board_id}" checked' not in response.text


def test_member_roles_page_is_closed_to_everybody_but_owners(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Group admins without ``gruppe.rollen`` and plain members get 403, outsiders 404, and a
    membership of another group in the path 404."""
    group = make_group(db_session, "beispiel")
    foreign = make_group(db_session, "fremd")
    owner(db_session, group)
    target = add_member(db_session, group, make_user(db_session, "Ziel"))
    foreign_member = add_member(db_session, foreign, make_user(db_session, "Fremd"))
    admin = admin_without_roles_right(db_session, group)
    plain = make_user(db_session, "Schlicht")
    add_member(db_session, group, plain)
    outsider = make_user(db_session, "Draussen")
    path = f"{BASE}/members/{target.id}/roles"

    results = {}
    for name, user in (("admin", admin), ("plain", plain), ("outsider", outsider)):
        log_in(client, user, settings)
        results[name] = client.get(path).status_code
    own_owner = db_session.scalar(select(User).where(User.display_name == "Besitzerin"))
    log_in(client, own_owner, settings)
    crossed = client.get(f"{BASE}/members/{foreign_member.id}/roles").status_code

    assert results == {"admin": 403, "plain": 403, "outsider": 404}
    assert crossed == 404


def test_saving_roles_of_a_member(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Saving sets exactly the ticked roles and leads back to the member list."""
    group = make_group(db_session, "beispiel")
    user, _ = owner(db_session, group)
    member = add_member(db_session, group, make_user(db_session, "Neu"))
    inventar = key_role(db_session, group, "inventar")
    log_in(client, user, settings)

    response = client.post(
        f"{BASE}/members/{member.id}/roles",
        data={"role": [str(standard_role(db_session, group.id, Role.MEMBER).id), str(inventar.id)]},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == f"{BASE}/members"
    assert role_keys(db_session, member) == {"member", "inventar"}


def test_saving_without_any_role_is_refused(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Unticking everything answers 400 with the reason and keeps the stored roles."""
    group = make_group(db_session, "beispiel")
    user, _ = owner(db_session, group)
    member = add_member(db_session, group, make_user(db_session, "Neu"))
    log_in(client, user, settings)

    response = client.post(f"{BASE}/members/{member.id}/roles", data={})

    assert response.status_code == 400
    assert "mindestens eine Rolle" in response.text
    assert role_keys(db_session, member) == {"member"}


def test_last_owner_cannot_be_made_a_plain_member(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The only owner who unticks "Vorstand" gets 400 and stays owner; the page shows the
    submitted choice again ("Mitglied" ticked, "Vorstand" not)."""
    group = make_group(db_session, "beispiel")
    user, membership = owner(db_session, group)
    member_id = standard_role(db_session, group.id, Role.MEMBER).id
    board_id = key_role(db_session, group, "board").id
    log_in(client, user, settings)

    response = client.post(f"{BASE}/members/{membership.id}/roles", data={"role": str(member_id)})

    assert response.status_code == 400
    assert "mindestens einen Besitzer" in response.text
    assert f'id="role-{member_id}" name="role" value="{member_id}" checked' in response.text
    assert f'id="role-{board_id}" name="role" value="{board_id}"' in response.text
    assert f'id="role-{board_id}" name="role" value="{board_id}" checked' not in response.text
    assert "board" in role_keys(db_session, membership)


# --- page of a role


def test_role_page_lists_holders_and_offers_only_the_others(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The role page lists the members with the role; the select offers only those without."""
    group = make_group(db_session, "beispiel")
    user, _ = owner(db_session, group)
    holder = add_member(db_session, group, make_user(db_session, "Hanna Halter"))
    other = add_member(db_session, group, make_user(db_session, "Otto Ohne"))
    role = create_role(db_session, group, "Kasse", [], Actor.of(user))
    set_member_roles(
        db_session, group, holder, [*(r.id for r in holder.roles), role.id], Actor.of(user)
    )
    db_session.commit()
    log_in(client, user, settings)

    response = client.get(f"{BASE}/roles/{role.id}")

    assert response.status_code == 200
    assert "Hanna Halter" in response.text
    assert f'<option value="{other.id}"' in response.text
    assert f'<option value="{holder.id}"' not in response.text


def test_giving_a_role_from_the_role_page(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The member gets the role and the audit log names ``member.roles``; a second request
    changes nothing and says so."""
    group = make_group(db_session, "beispiel")
    user, _ = owner(db_session, group)
    member = add_member(db_session, group, make_user(db_session, "Neu"))
    role = create_role(db_session, group, "Kasse", [], Actor.of(user))
    db_session.commit()
    log_in(client, user, settings)
    path = f"{BASE}/roles/{role.id}/members"

    first = client.post(path, data={"membership_id": str(member.id)}, follow_redirects=True)
    after_first = db_session.scalars(select(RoleAuditEntry)).all()
    second = client.post(path, data={"membership_id": str(member.id)}, follow_redirects=True)

    assert "Neu hat jetzt die Rolle." in first.text
    assert "Neu hatte die Rolle schon." in second.text
    assert role_names(db_session, member) == {"Mitglied", "Kasse"}
    assert [entry.action for entry in after_first].count("member.roles") == 1
    assert len(db_session.scalars(select(RoleAuditEntry)).all()) == len(after_first)


def test_giving_a_role_to_a_foreign_membership_is_404(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """A membership id of another group in the form answers 404 and changes nothing."""
    group = make_group(db_session, "beispiel")
    foreign = make_group(db_session, "fremd")
    user, _ = owner(db_session, group)
    stranger = add_member(db_session, foreign, make_user(db_session, "Fremd"))
    role = create_role(db_session, group, "Kasse", [], Actor.of(user))
    db_session.commit()
    log_in(client, user, settings)

    response = client.post(
        f"{BASE}/roles/{role.id}/members", data={"membership_id": str(stranger.id)}
    )

    assert response.status_code == 404
    assert role_names(db_session, stranger) == {"Mitglied"}


def test_giving_a_role_needs_the_roles_right(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """A group admin without ``gruppe.rollen`` gets 403 and the role is not given."""
    group = make_group(db_session, "beispiel")
    admin = admin_without_roles_right(db_session, group)
    member = add_member(db_session, group, make_user(db_session, "Neu"))
    role = key_role(db_session, group, "inventar")
    log_in(client, admin, settings)

    response = client.post(
        f"{BASE}/roles/{role.id}/members", data={"membership_id": str(member.id)}
    )

    assert response.status_code == 403
    assert role_keys(db_session, member) == {"member"}


def test_removing_a_role_from_the_role_page(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The role is taken away and the member keeps their other roles."""
    group = make_group(db_session, "beispiel")
    user, _ = owner(db_session, group)
    member = add_member(db_session, group, make_user(db_session, "Neu"), extra_roles=("inventar",))
    role = key_role(db_session, group, "inventar")
    log_in(client, user, settings)

    response = client.post(
        f"{BASE}/roles/{role.id}/members/{member.id}/delete", follow_redirects=False
    )

    assert response.status_code == 303
    assert role_keys(db_session, member) == {"member"}


def test_the_only_role_of_a_member_stays(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Removing the single role is refused: the role stays, the reason is shown after the
    redirect to the role page."""
    group = make_group(db_session, "beispiel")
    user, _ = owner(db_session, group)
    member = add_member(db_session, group, make_user(db_session, "Neu"))
    role = standard_role(db_session, group.id, Role.MEMBER)
    log_in(client, user, settings)

    response = client.post(
        f"{BASE}/roles/{role.id}/members/{member.id}/delete", follow_redirects=False
    )
    page = client.get(response.headers["location"])

    assert response.status_code == 303
    assert response.headers["location"] == f"{BASE}/roles/{role.id}"
    assert "mindestens eine Rolle" in page.text
    assert role_keys(db_session, member) == {"member"}


def test_last_owner_keeps_board_when_removed_from_the_role_page(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The last owner cannot lose "Vorstand" here either."""
    group = make_group(db_session, "beispiel")
    user, membership = owner(db_session, group)
    board = key_role(db_session, group, "board")
    log_in(client, user, settings)

    response = client.post(
        f"{BASE}/roles/{board.id}/members/{membership.id}/delete", follow_redirects=False
    )
    page = client.get(response.headers["location"])

    assert response.status_code == 303
    assert "mindestens einen Besitzer" in page.text
    assert "board" in role_keys(db_session, membership)


def test_removing_a_role_needs_the_roles_right(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """A group admin without ``gruppe.rollen`` gets 403 on the delete route; nothing changes."""
    group = make_group(db_session, "beispiel")
    admin = admin_without_roles_right(db_session, group)
    member = add_member(db_session, group, make_user(db_session, "Neu"), extra_roles=("inventar",))
    role = key_role(db_session, group, "inventar")
    entries_before = len(db_session.scalars(select(RoleAuditEntry)).all())
    log_in(client, admin, settings)

    response = client.post(f"{BASE}/roles/{role.id}/members/{member.id}/delete")

    assert response.status_code == 403
    assert role_keys(db_session, member) == {"member", "inventar"}
    assert len(db_session.scalars(select(RoleAuditEntry)).all()) == entries_before


def test_removing_a_role_the_member_does_not_hold_changes_nothing(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Removing a role the person never had redirects back with "hatte die Rolle nicht", keeps
    the roles and writes no audit entry."""
    group = make_group(db_session, "beispiel")
    user, _ = owner(db_session, group)
    member = add_member(db_session, group, make_user(db_session, "Neu"))
    role = key_role(db_session, group, "inventar")
    log_in(client, user, settings)
    entries_before = len(db_session.scalars(select(RoleAuditEntry)).all())

    response = client.post(
        f"{BASE}/roles/{role.id}/members/{member.id}/delete", follow_redirects=False
    )
    page = client.get(response.headers["location"])

    assert response.status_code == 303
    assert response.headers["location"] == f"{BASE}/roles/{role.id}"
    assert "Neu hatte die Rolle nicht." in page.text
    assert role_keys(db_session, member) == {"member"}
    assert len(db_session.scalars(select(RoleAuditEntry)).all()) == entries_before


def test_role_member_routes_are_closed_to_outsiders(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Somebody who is no member of the group gets 404 on both POST routes below
    ``/roles/{role_id}/members`` and nothing changes."""
    group = make_group(db_session, "beispiel")
    owner(db_session, group)
    member = add_member(db_session, group, make_user(db_session, "Neu"), extra_roles=("inventar",))
    role = key_role(db_session, group, "inventar")
    outsider = make_user(db_session, "Draussen")
    db_session.commit()
    log_in(client, outsider, settings)

    added = client.post(f"{BASE}/roles/{role.id}/members", data={"membership_id": str(member.id)})
    removed = client.post(f"{BASE}/roles/{role.id}/members/{member.id}/delete")

    assert (added.status_code, removed.status_code) == (404, 404)
    assert role_keys(db_session, member) == {"member", "inventar"}


def test_removing_a_role_from_a_foreign_membership_is_404(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """A membership of another group in the path answers 404 and changes nothing."""
    group = make_group(db_session, "beispiel")
    foreign = make_group(db_session, "fremd")
    user, _ = owner(db_session, group)
    stranger = add_member(db_session, foreign, make_user(db_session, "Fremd"))
    role = standard_role(db_session, group.id, Role.MEMBER)
    log_in(client, user, settings)

    response = client.post(f"{BASE}/roles/{role.id}/members/{stranger.id}/delete")

    assert response.status_code == 404
    assert role_keys(db_session, stranger) == {"member"}


# --- member list


def test_member_list_shows_badges_and_the_link_only_to_owners(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Roles appear as badges; "Rollen bearbeiten" is offered to owners, not to other admins."""
    group = make_group(db_session, "beispiel")
    boss, _ = owner(db_session, group)
    admin = admin_without_roles_right(db_session, group)

    log_in(client, boss, settings)
    as_owner = client.get(f"{BASE}/members")
    log_in(client, admin, settings)
    as_admin = client.get(f"{BASE}/members")

    assert as_owner.status_code == as_admin.status_code == 200
    assert '<span class="nw-badge">Vorstand</span>' in as_owner.text
    assert "Rollen bearbeiten" in as_owner.text
    assert '<span class="nw-badge">Verwalter</span>' in as_admin.text
    assert "Rollen bearbeiten" not in as_admin.text


def test_member_list_sorts_the_badges_by_role_name(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The badges of one member stand alphabetically by role name, not in the order given."""
    group = make_group(db_session, "beispiel")
    boss, _ = owner(db_session, group)
    member = add_member(db_session, group, make_user(db_session, "Neu"))
    last = create_role(db_session, group, "Zither", [], Actor.of(boss))
    first = create_role(db_session, group, "Archiv", [], Actor.of(boss))
    set_member_roles(
        db_session,
        group,
        member,
        [last.id, *(r.id for r in member.roles), first.id],
        Actor.of(boss),
    )
    db_session.commit()
    log_in(client, boss, settings)

    response = client.get(f"{BASE}/members")

    names = ("Archiv", "Mitglied", "Zither")
    badges = [re.escape(f'<span class="nw-badge">{name}</span>') for name in names]
    assert re.search(r"\s*".join(badges), response.text)


def make_people(db: Session, group: Group) -> User:
    """Creates an owner and members with names that test the search.

    :param db: Database session of the test.
    :param group: Group to join.
    :return: The owner's user.
    """
    boss, _ = owner(db, group)
    for name in ("Anna Muster", "Rabatt 50% Fan", "Rabatt 50x Fan", "Test_User", "TestXUser"):
        add_member(db, group, make_user(db, name))
    return boss


def test_search_matches_part_of_name_or_email(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """``?q=`` finds a part of the name regardless of case, or of the e-mail address, and the
    header says "X von N Mitgliedern"."""
    group = make_group(db_session, "beispiel")
    boss = make_people(db_session, group)
    anna = db_session.scalar(select(User).where(User.display_name == "Anna Muster"))
    log_in(client, boss, settings)

    by_name = client.get(f"{BASE}/members", params={"q": "MUSTER"})
    by_mail = client.get(f"{BASE}/members", params={"q": anna.email})
    unfiltered = client.get(f"{BASE}/members")

    assert "Anna Muster" in by_name.text and "Rabatt" not in by_name.text
    assert "1 von 6 Mitgliedern" in by_name.text
    assert "Anna Muster" in by_mail.text and "Test_User" not in by_mail.text
    assert "6 Mitglieder" in unfiltered.text and " von 6" not in unfiltered.text


def test_search_takes_percent_and_underscore_literally(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """``%`` and ``_`` are no wildcards: "50%" does not find "50x", "t_u" does not find "tXu"."""
    group = make_group(db_session, "beispiel")
    boss = make_people(db_session, group)
    log_in(client, boss, settings)

    percent = client.get(f"{BASE}/members", params={"q": "50%"}).text
    underscore = client.get(f"{BASE}/members", params={"q": "t_u"}).text

    assert "Rabatt 50% Fan" in percent and "Rabatt 50x Fan" not in percent
    assert "Test_User" in underscore and "TestXUser" not in underscore


def test_role_filter_and_ignored_bad_values(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """``?role=<id>`` keeps the holders; an unknown or malformed value is ignored (all members)."""
    group = make_group(db_session, "beispiel")
    boss = make_people(db_session, group)
    add_member(db_session, group, make_user(db_session, "Ina Inventar"), extra_roles=("inventar",))
    role = key_role(db_session, group, "inventar")
    log_in(client, boss, settings)

    filtered = client.get(f"{BASE}/members", params={"role": str(role.id)})
    unknown = client.get(f"{BASE}/members", params={"role": str(uuid.uuid4())})
    broken = client.get(f"{BASE}/members", params={"role": "kaputt"})

    assert "Ina Inventar" in filtered.text and "Anna Muster" not in filtered.text
    assert "1 von 7 Mitgliedern" in filtered.text
    for ignored in (unknown, broken):
        assert ignored.status_code == 200
        assert "Anna Muster" in ignored.text and "Ina Inventar" in ignored.text
        assert " von 7" not in ignored.text


# --- taking in


def test_owner_takes_in_a_newcomer_as_member_and_goes_to_the_role_page(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """With only ``user_id`` the person becomes "Mitglied" and the owner is sent to the role
    page of the new membership."""
    group = make_group(db_session, "beispiel")
    user, _ = owner(db_session, group)
    newcomer = make_user(db_session, "Nora")
    log_in(client, user, settings)

    response = client.post(
        f"{BASE}/members", data={"user_id": str(newcomer.id)}, follow_redirects=False
    )

    created = db_session.scalar(select(Membership).where(Membership.user_id == newcomer.id))
    assert response.status_code == 303
    assert response.headers["location"] == f"{BASE}/members/{created.id}/roles"
    assert role_keys(db_session, created) == {"member"}


def test_group_admin_without_roles_right_is_led_back_to_the_list(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Without ``gruppe.rollen`` the newcomer is a plain "Mitglied" and the redirect goes to
    the member list."""
    group = make_group(db_session, "beispiel")
    admin = admin_without_roles_right(db_session, group)
    newcomer = make_user(db_session, "Nora")
    log_in(client, admin, settings)

    response = client.post(
        f"{BASE}/members", data={"user_id": str(newcomer.id)}, follow_redirects=False
    )

    created = db_session.scalar(select(Membership).where(Membership.user_id == newcomer.id))
    assert response.status_code == 303
    assert response.headers["location"] == f"{BASE}/members"
    assert role_keys(db_session, created) == {"member"}


def test_role_pages_show_no_none_for_members_without_email(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """A member without an email address leaves the line under the heading out (#649)."""
    group = make_group(db_session, "beispiel")
    user, _ = owner(db_session, group)
    member = add_member(db_session, group, make_user(db_session, "Ohne Mail"))
    member.user.email = None
    role = create_role(db_session, group, "Kasse", [], Actor.of(user))
    set_member_roles(
        db_session, group, member, [*(r.id for r in member.roles), role.id], Actor.of(user)
    )
    db_session.commit()
    log_in(client, user, settings)

    roles_page = client.get(f"{BASE}/members/{member.id}/roles").text
    role_page = client.get(f"{BASE}/roles/{role.id}").text

    assert "Ohne Mail" in roles_page
    assert "nw-role-mail" not in roles_page
    assert "Ohne Mail" in role_page
    for text in (roles_page, role_page):
        assert not re.search(r">\s*None\s*<", text)


def test_member_roles_page_shows_the_email_under_the_heading(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """With an email address the line under the heading stays."""
    group = make_group(db_session, "beispiel")
    user, _ = owner(db_session, group)
    member = add_member(db_session, group, make_user(db_session, "Mit Mail"))
    member.user.email = "mit.mail@example.org"
    db_session.commit()
    log_in(client, user, settings)

    text = client.get(f"{BASE}/members/{member.id}/roles").text

    assert 'class="nw-role-mail">mit.mail@example.org<' in text
