# SPDX-License-Identifier: AGPL-3.0-or-later
"""Roles of a group ordered for choosing them, each with one line about what it allows (#469).

The member list shows roles only as badges; who may assign roles chooses them on a page per
member. With every module bringing a standard role, a flat row of checkboxes grows without end, so
that page groups the roles: base roles of the core, the ready-made roles of the modules and the
group's own roles. The summary names the areas a role reaches, built from the same permission
catalog as the role administration (``tutti.modules.permission_sections``).
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from tutti.groups.roles import BOARD_KEY, COMMITTEE_KEY
from tutti.i18n import _
from tutti.models import Group, GroupRole, Role
from tutti.modules import module_roles, permission_sections

# Keys of the base roles of the core: everybody's role, the board and the committee
BASE_KEYS = (Role.MEMBER.value, BOARD_KEY, COMMITTEE_KEY)
# A role with at most this many permissions is described by their labels, else by its areas
MAX_LISTED = 2


@dataclass(frozen=True)
class RoleChoice:
    """One role on the page that assigns roles.

    :param role: The role of the group.
    :param summary: One line about what the role allows.
    """

    role: GroupRole
    summary: str


@dataclass(frozen=True)
class RoleGroup:
    """Roles of one kind, shown below a heading.

    :param label: Heading, e.g. "Module".
    :param hint: One sentence below the heading.
    :param choices: Roles of this kind, in display order.
    """

    label: str
    hint: str
    choices: tuple[RoleChoice, ...]


def role_summary(group: Group, granted: Iterable[str]) -> str:
    """Describes what a set of permissions allows in one line.

    :param group: Group whose enabled modules decide which areas count.
    :param granted: Permission keys of the role.
    :return: The labels of few permissions, else the areas with "alle" or a count, e.g.
        "Gruppe: alle · Noten: 1 von 3"; "Keine Berechtigungen" for none.
    """
    keys = set(granted)
    sections = permission_sections(group)
    held = [
        (label, [permission for permission in permissions if permission.key in keys], permissions)
        for label, permissions in sections
    ]
    held = [(label, mine, permissions) for label, mine, permissions in held if mine]
    if not held:
        return _("Keine Berechtigungen")
    listed = [str(permission.label) for _label, mine, _all in held for permission in mine]
    if len(listed) <= MAX_LISTED:
        return " · ".join(listed)
    return " · ".join(
        _("{label}: alle").format(label=label)
        if len(mine) == len(permissions)
        else _("{label}: {count} von {total}").format(
            label=label, count=len(mine), total=len(permissions)
        )
        for label, mine, permissions in held
    )


def role_groups(group: Group, roles: Sequence[GroupRole]) -> list[RoleGroup]:
    """Orders the roles of a group for choosing them.

    :param group: The group.
    :param roles: Its roles, e.g. from ``role_admin.list_roles``.
    :return: "Grundrollen" (Mitglied, Vorstand, Ausschuss), "Module" (ready-made roles of the
        modules, in registry order) and "Eigene Rollen" (by name); empty kinds are left out.
    """
    module_keys = list(module_roles())

    def choice(role: GroupRole) -> RoleChoice:
        """Pairs a role with its summary.

        :param role: Role of the group.
        :return: The role with one line about what it allows.
        """
        return RoleChoice(role, role_summary(group, role.permission_keys))

    base = sorted(
        (role for role in roles if role.key in BASE_KEYS), key=lambda r: BASE_KEYS.index(r.key)
    )
    # Standard roles the registry does not know (any more) count as module roles
    modules = sorted(
        (role for role in roles if role.key and role.key not in BASE_KEYS),
        key=lambda r: module_keys.index(r.key) if r.key in module_keys else len(module_keys),
    )
    own = sorted((role for role in roles if role.key is None), key=lambda r: r.name.lower())
    candidates = [
        (
            _("Grundrollen"),
            _(
                "Mitglied liest, Vorstand verwaltet die Gruppe und darf alles,"
                " Ausschuss darf alles in den Modulen."
            ),
            base,
        ),
        (
            _("Module"),
            _("Alle Rechte eines Moduls, z. B. für Notenwart oder Inventarwart."),
            modules,
        ),
        (_("Eigene Rollen"), _("Von der Gruppe zusammengestellt unter „Rollen“."), own),
    ]
    return [
        RoleGroup(label, hint, tuple(choice(role) for role in members))
        for label, hint, members in candidates
        if members
    ]
