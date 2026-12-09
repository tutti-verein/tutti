# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for the grouping and the one-line summaries of roles on the role page (#469)."""

from sqlalchemy.orm import Session

from tests.factories import make_group, make_user
from tutti.groups.role_admin import Actor, create_role, list_roles
from tutti.groups.role_choices import RoleGroup, role_groups, role_summary
from tutti.models import Group, GroupRole
from tutti.modules import module_roles


def labels(groups: list[RoleGroup]) -> list[str]:
    """Lists the headings of the role groups.

    :param groups: Result of ``role_groups``.
    :return: Their labels in order.
    """
    return [entry.label for entry in groups]


def names(groups: list[RoleGroup], label: str) -> list[str]:
    """Lists the role names below one heading.

    :param groups: Result of ``role_groups``.
    :param label: Heading to look at.
    :return: Names of its roles in display order.
    """
    return [c.role.name for entry in groups if entry.label == label for c in entry.choices]


def own_role(db: Session, group: Group, name: str) -> GroupRole:
    """Creates an own role without permissions.

    :param db: Database session of the test.
    :param group: Group of the role.
    :param name: Name of the role.
    :return: The new role.
    """
    return create_role(db, group, name, [], Actor.of(make_user(db, "Tester")))


def test_roles_are_grouped_into_base_modules_and_own_roles(db_session: Session) -> None:
    """Base roles come first (Mitglied before Vorstand), then module roles in registry order,
    then own roles sorted by name regardless of the order they are passed in."""
    group = make_group(db_session)
    own_role(db_session, group, "zebra")
    own_role(db_session, group, "Anker")
    roles = list(reversed(list_roles(db_session, group)))

    groups = role_groups(group, roles)

    assert labels(groups) == ["Grundrollen", "Module", "Eigene Rollen"]
    assert names(groups, "Grundrollen") == ["Mitglied", "Vorstand", "Ausschuss"]
    expected = [name for name, _held in module_roles().values()]
    assert names(groups, "Module") == expected
    assert names(groups, "Eigene Rollen") == ["Anker", "zebra"]


def test_empty_groups_are_left_out(db_session: Session) -> None:
    """Without own roles there is no heading "Eigene Rollen"; with only a base role no "Module"."""
    group = make_group(db_session)
    roles = list_roles(db_session, group)

    standard_only = role_groups(group, roles)
    member_only = role_groups(group, [r for r in roles if r.key == "member"])

    assert labels(standard_only) == ["Grundrollen", "Module"]
    assert labels(member_only) == ["Grundrollen"]
    assert role_groups(group, []) == []


def test_summary_of_no_permission(db_session: Session) -> None:
    """A role without permissions says so."""
    group = make_group(db_session)

    assert role_summary(group, []) == "Keine Berechtigungen"


def test_summary_lists_labels_of_up_to_two_permissions(db_session: Session) -> None:
    """One or two permissions are named by their labels, in the order of the catalog."""
    group = make_group(db_session)

    one = role_summary(group, ["noten.lesen"])
    two = role_summary(group, ["noten.schreiben", "gruppe.verwalten"])

    assert one == "Noten, Setlists und Mappe ansehen"
    assert two == (
        "Gruppe verwalten (Einstellungen, Mitglieder, Verbrauch)"
        " · Noten und Setlists anlegen, ändern und löschen"
    )


def test_summary_names_areas_with_all_or_a_count(db_session: Session) -> None:
    """More than two permissions are summed up per area: "alle" or "n von m"."""
    group = make_group(db_session)
    board = next(r for r in list_roles(db_session, group) if r.key == "board")

    everything = role_summary(group, board.permission_keys)
    partly = role_summary(group, ["gruppe.verwalten", "noten.lesen", "noten.schreiben"])

    assert everything == "Gruppe: alle · Noten: alle"
    assert partly == "Gruppe: 1 von 2 · Noten: 2 von 3"


def test_summary_counts_only_enabled_modules(db_session: Session) -> None:
    """A module the group has switched off is not mentioned; switched on it is."""
    group = make_group(db_session)
    assert "inventar" not in group.enabled_modules

    off = role_summary(group, ["inventar.lesen"])
    group.enabled_modules = [*group.enabled_modules, "inventar"]
    db_session.commit()
    on = role_summary(group, ["inventar.lesen"])

    assert off == "Keine Berechtigungen"
    assert on == "Inventar ansehen"
