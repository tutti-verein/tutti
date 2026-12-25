# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for roles and permissions stored in the database."""

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tutti.access import load_group_context
from tutti.groups.accounts import default_account
from tutti.groups.roles import (
    create_standard_roles,
    free_role_name,
    set_standard_role,
    standard_permissions,
    standard_role,
    standard_roles,
    sync_standard_roles,
)
from tutti.models import Group, GroupRole, Role, RolePermission
from tutti.modules import MODULES, ModuleSpec, NavEntry, all_permissions
from tutti.permissions import CORE_PERMISSIONS, GROUP_ADMIN, Permission

# Members read the organisation module, tick off their own tasks there and keep their own sheet
# in the member records (#441, #590, #708)
MEMBER_ORGANISATION = {
    "organisation.lesen",
    "organisation.eigene",
    "ausschuss.eigene",
    "ausschuss.satzung",
    "buchhaltung.auslagen",
    "mitglieder.selbst",
}


def context_of(db: Session, group: Group, role: Role):
    """Builds the group context of a new member with a standard role.

    :param db: Database session of the test.
    :param group: Group to join.
    :param role: Standard role of the member.
    :return: Context as a route would get it.
    """
    user = make_user(db)
    add_member(db, group, user, role)
    return load_group_context(group.slug, user, db)


def test_new_groups_have_every_standard_role(db_session: Session) -> None:
    """Every group starts with the base roles and one role per module, named in German."""
    group = make_group(db_session)

    roles = db_session.scalars(select(GroupRole).where(GroupRole.group_id == group.id)).all()

    assert {(role.key, role.name) for role in roles} == {
        ("member", "Mitglied"),
        ("board", "Vorstand"),
        ("committee", "Ausschuss"),
        ("editor", "Notenwart"),
        ("inventar", "Inventarwart"),
        ("organisation", "Organisation"),
        ("mitglieder", "Mitgliederwart"),
        ("kassier", "Kassier"),
        ("kassenpruefer", "Kassenprüfer"),
    }


def test_member_role_only_reads(db_session: Session) -> None:
    """A plain member may read the scores but write nothing and run nothing."""
    ctx = context_of(db_session, make_group(db_session), Role.MEMBER)

    assert ctx.can("noten.lesen")
    assert not ctx.can("noten.schreiben")
    assert not ctx.can("import.verwenden")
    assert not ctx.can(GROUP_ADMIN)


def test_tutti_holds_every_right_of_the_score_archive_and_nothing_else(
    db_session: Session,
) -> None:
    """The Notenwart writes, lends and imports scores, but runs neither group nor inventory."""
    group = make_group(db_session)
    user = make_user(db_session)
    add_member(db_session, group, user, Role.EDITOR, extra_roles=())

    ctx = load_group_context(group.slug, user, db_session)

    score_rights = {"noten.lesen", "noten.schreiben", "noten.ausleihen", "import.verwenden"}
    assert score_rights <= ctx.permissions
    assert not ctx.permissions & {GROUP_ADMIN, "gruppe.rollen", "inventar.schreiben"}
    assert ctx.role == Role.EDITOR


def test_every_module_role_holds_all_permissions_of_its_modules() -> None:
    """A module gives its roles the permissions it declares for them, nothing of others.

    Except the rights every standard role holds (``for_every_role``, ``mitglieder.selbst``).
    """
    for module in MODULES:
        for role in module.roles:
            assert role.granted(module.permissions) <= standard_permissions(role.key)
    everyone = {p.key for module in MODULES for p in module.permissions if p.for_every_role}
    assert standard_permissions("inventar") - everyone == {
        p.key for module in MODULES if module.key == "inventar" for p in module.permissions
    }


def test_board_runs_the_group(db_session: Session) -> None:
    """The board runs the group and may do everything in every module."""
    group = make_group(db_session)
    user = make_user(db_session)
    add_member(db_session, group, user, extra_roles=("board",))

    ctx = load_group_context(group.slug, user, db_session)

    assert ctx.can(GROUP_ADMIN) and ctx.can("gruppe.rollen")
    assert ctx.can("noten.schreiben") and ctx.can("noten.ausleihen")
    assert ctx.can("inventar.schreiben") and ctx.can("inventar.freigeben")
    assert ctx.can("import.verwenden")


def test_all_standard_roles_together_hold_every_permission(db_session: Session) -> None:
    """No permission of the catalog is out of reach of the standard roles."""
    ctx = context_of(db_session, make_group(db_session), Role.EDITOR)

    assert ctx.permissions == {permission.key for permission in all_permissions()}


def test_app_admin_holds_every_permission_without_membership(db_session: Session) -> None:
    """One instance per club: the app admin runs every group, a stand-in membership is used."""
    group = make_group(db_session)
    admin = make_user(db_session, is_admin=True)

    ctx = load_group_context(group.slug, admin, db_session)

    assert ctx.permissions == {permission.key for permission in all_permissions()}
    assert not ctx.is_member
    assert ctx.membership not in db_session


def test_non_admin_without_membership_gets_404(db_session: Session) -> None:
    """Without the admin group a group stays invisible to non-members."""
    group = make_group(db_session)

    with pytest.raises(HTTPException) as raised:
        load_group_context(group.slug, make_user(db_session), db_session)

    assert raised.value.status_code == 404


def test_permissions_of_several_roles_add_up(db_session: Session) -> None:
    """A member with a second role gets the permissions of both."""
    group = make_group(db_session)
    extra = GroupRole(group_id=group.id, name="Kasse")
    extra.permissions = [RolePermission(permission="noten.schreiben")]
    db_session.add(extra)
    user = make_user(db_session)
    membership = add_member(db_session, group, user, Role.MEMBER)
    membership.roles.append(extra)
    db_session.commit()

    ctx = load_group_context(group.slug, user, db_session)

    assert ctx.permissions == {"noten.lesen", "noten.schreiben"} | MEMBER_ORGANISATION
    assert ctx.role == Role.MEMBER


def test_roles_of_another_group_give_nothing(db_session: Session) -> None:
    """Permissions never cross groups: the context only reads the roles of its membership."""
    home = make_group(db_session, "heimat")
    foreign = make_group(db_session, "fremd")
    user = make_user(db_session)
    add_member(db_session, home, user, Role.MEMBER)
    add_member(db_session, foreign, make_user(db_session), Role.EDITOR)

    assert not load_group_context("heimat", user, db_session).can("noten.schreiben")


def test_set_standard_role_swaps_the_standard_role_and_keeps_others(db_session: Session) -> None:
    """Promoting and demoting touches only member and editor, not the group's own roles."""
    group = make_group(db_session)
    extra = GroupRole(group_id=group.id, name="Kasse")
    db_session.add(extra)
    membership = add_member(db_session, group, make_user(db_session), Role.MEMBER)
    membership.roles.append(extra)

    set_standard_role(db_session, membership, Role.EDITOR)
    db_session.commit()
    assert {role.name for role in membership.roles} == {"Notenwart", "Kasse"}
    assert membership.role == Role.EDITOR

    set_standard_role(db_session, membership, Role.MEMBER)
    db_session.commit()
    assert {role.name for role in membership.roles} == {"Mitglied", "Kasse"}


def test_set_standard_role_fails_loudly_for_a_group_without_roles(db_session: Session) -> None:
    """A group created without standard roles must not silently stay without rights."""
    group = Group(slug="ohne-rollen", name="Ohne Rollen", account_id=default_account(db_session).id)
    db_session.add(group)
    db_session.flush()

    with pytest.raises(LookupError):
        standard_role(db_session, group.id, Role.EDITOR)


def test_sync_repairs_standard_roles_to_the_catalog(db_session: Session) -> None:
    """Missing permissions are added, unknown ones removed, missing roles created."""
    group = make_group(db_session)
    editor = standard_role(db_session, group.id, Role.EDITOR)
    editor.permissions = [
        RolePermission(permission="noten.lesen"),
        RolePermission(permission="gibt.es.nicht"),
    ]
    db_session.delete(standard_role(db_session, group.id, Role.MEMBER))
    db_session.commit()

    sync_standard_roles(db_session)
    db_session.commit()
    db_session.expire_all()

    assert standard_role(db_session, group.id, Role.EDITOR).permission_keys == standard_permissions(
        Role.EDITOR
    )
    assert standard_role(db_session, group.id, Role.MEMBER).permission_keys == {
        "noten.lesen",
        *MEMBER_ORGANISATION,
    }


def test_sync_takes_group_and_inventory_rights_from_an_old_tutti(db_session: Session) -> None:
    """Before the module roles Notenwart held everything; the sync narrows it to the scores."""
    group = make_group(db_session)
    editor = standard_role(db_session, group.id, Role.EDITOR)
    editor.permissions = [
        RolePermission(permission=permission.key) for permission in all_permissions()
    ]
    db_session.delete(standard_role(db_session, group.id, "board"))
    db_session.commit()

    sync_standard_roles(db_session)
    db_session.commit()
    db_session.expire_all()

    assert standard_role(db_session, group.id, Role.EDITOR).permission_keys == standard_permissions(
        Role.EDITOR
    )
    assert GROUP_ADMIN not in standard_permissions(Role.EDITOR)
    assert standard_role(db_session, group.id, "board").name == "Vorstand"


def test_sync_renames_a_new_standard_role_whose_name_is_taken(db_session: Session) -> None:
    """A group's own role named "Vorstand" keeps its name, the new standard role is marked."""
    group = make_group(db_session)
    db_session.delete(standard_role(db_session, group.id, "board"))
    db_session.flush()
    db_session.add(GroupRole(group_id=group.id, name="Vorstand"))
    db_session.commit()

    sync_standard_roles(db_session)
    db_session.commit()

    assert standard_role(db_session, group.id, "board").name == "Vorstand (Standard)"


def test_free_role_name_ignores_case_and_counts_up() -> None:
    """A taken name in other case is still taken, a taken marked name gets a number."""
    assert free_role_name("Vorstand", set()) == "Vorstand"
    assert free_role_name("Vorstand", {"vorstand"}) == "Vorstand (Standard)"
    assert (
        free_role_name("Vorstand", {"vorstand", "vorstand (standard)"}) == "Vorstand (Standard 2)"
    )


def test_standard_role_keys_fit_the_column() -> None:
    """``GroupRole.key`` holds at most 16 characters."""
    assert all(len(key) <= 16 for key in standard_roles())


def test_sync_leaves_own_roles_alone(db_session: Session) -> None:
    """Roles without a key belong to the group and are never rewritten."""
    group = make_group(db_session)
    own = GroupRole(group_id=group.id, name="Kasse")
    own.permissions = [RolePermission(permission="noten.schreiben")]
    db_session.add(own)
    db_session.commit()

    sync_standard_roles(db_session)
    db_session.commit()
    db_session.expire_all()

    assert own.permission_keys == {"noten.schreiben"}


def test_create_standard_roles_gives_the_derived_permissions(db_session: Session) -> None:
    """The stored permissions equal what the catalog derives for each standard role."""
    group = Group(slug="neu", name="Neu", account_id=default_account(db_session).id)
    db_session.add(group)
    db_session.flush()

    roles = create_standard_roles(db_session, group)

    assert set(roles) == {
        "member",
        "board",
        "committee",
        "editor",
        "inventar",
        "organisation",
        "mitglieder",
        "kassier",
        "kassenpruefer",
    }
    for key, role in roles.items():
        assert role.permission_keys == standard_permissions(key)


def test_every_permission_used_in_navigation_is_in_the_catalog() -> None:
    """A typo in a permission key would hide an entry for everybody; the catalog catches it."""
    keys = {permission.key for permission in all_permissions()}
    for module in MODULES:
        assert module.read_permission is None or module.read_permission in keys
        for entry in (*module.nav, *module.admin_nav):
            assert isinstance(entry, NavEntry)
            assert entry.permission is None or entry.permission in keys
        assert all(p.key.startswith(f"{module.key}.") for p in module.permissions)


def test_board_holds_every_permission_of_the_catalog() -> None:
    """Core and every module: the board holds the whole catalog."""
    assert standard_permissions("board") == {p.key for p in all_permissions()}


def test_board_gets_every_right_of_a_module_added_later(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A new module reaches the board with all its rights, without a further step."""
    later = ModuleSpec(
        key="later",
        label="Später",
        description="Ein Modul, das erst später dazukommt.",
        load_routers=lambda: [],
        permissions=(
            Permission("later.lesen", "Später ansehen"),
            Permission("later.schreiben", "Später ändern"),
        ),
        read_permission="later.lesen",
    )
    monkeypatch.setattr("tutti.modules.MODULES", (*MODULES, later))

    assert {"later.lesen", "later.schreiben"} <= standard_permissions("board")


def test_sync_gives_an_existing_board_every_module_right(db_session: Session) -> None:
    """A board created before the decision held only the core rights; the start adds the rest."""
    group = make_group(db_session)
    board = standard_role(db_session, group.id, "board")
    board.permissions = [RolePermission(permission=p.key) for p in CORE_PERMISSIONS]
    db_session.commit()

    sync_standard_roles(db_session)
    db_session.commit()
    db_session.expire_all()

    synced = standard_role(db_session, group.id, "board").permission_keys
    assert synced == standard_permissions("board")
    assert {"noten.schreiben", "inventar.schreiben", "import.verwenden"} <= synced
