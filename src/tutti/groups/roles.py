# SPDX-License-Identifier: AGPL-3.0-or-later
"""Standard roles of a group: creation, assignment and the match with the permission catalog.

Every group has these ready-made roles:

- "Mitglied" reads (the permissions marked ``for_members``) and ticks off its own organisation
  tasks (``organisation.eigene``, #441),
- "Vorstand" runs the group (settings, members, roles: the permissions of the core) and holds
  every permission of every module as well, so it sees and changes everything,
- "Ausschuss" (#658) holds every permission of every module like the board (but only reading in the
  member records, ``Permission.for_committee``, #708: reading and the own sheet), but none of
  the group administration (``gruppe.*``): no settings, design, members or roles,
- one role per module with every permission of that module (minus ``ModuleRole.without``: the
  "Mitgliederwart" lacks ``mitglieder.beitraege``), e.g. "Notenwart" for the score
  archive and its import, "Inventarwart" for the inventory, "Organisation" for projects and
  events
  (``ModuleSpec.roles``). The bookkeeping has two, "Kassier" and "Kassenprüfer" (#691).

Their permissions are not edited by hand but derived from the catalog of the app, so a module
that adds a permission reaches its role in every group at the next start
(``sync_standard_roles``). Other roles of a group are never touched here. Rights across the whole
installation come from the app admin (``User.is_admin``), who holds every permission in every
group, see ``access.load_group_context``.
"""

import logging
import uuid

from sqlalchemy import ARRAY, String, Uuid, cast, func, insert, select, text
from sqlalchemy.orm import Session

from tutti.display_text import shown
from tutti.i18n import N_
from tutti.models import Group, GroupRole, Membership, Role, RolePermission

logger = logging.getLogger(__name__)

# Arbitrary key of the advisory lock that lets only one starting process run the sync
SYNC_LOCK_KEY = 133_001

# Key of the role that runs the group
BOARD_KEY = "board"
# Key of the committee role: every module permission, no group administration (#658)
COMMITTEE_KEY = "committee"
# The two levels a member holds exactly one of (``set_standard_role``), also the summary of
# ``Membership.role`` for the OIDC sync and the API
LEVEL_KEYS = frozenset({Role.MEMBER.value, Role.EDITOR.value})


def standard_roles() -> dict[str, tuple[str, frozenset[str]]]:
    """Lists the standard roles with the permissions they hold, in display order.

    :return: Name and permission keys by role key: member, board, committee,
        then the roles of the modules.
    """
    # Imported here: the module registry imports ``access``, which imports this package
    from tutti.modules import all_permissions, module_roles
    from tutti.permissions import CORE_PERMISSIONS

    members = frozenset(
        permission.key for permission in all_permissions() if permission.for_members
    )
    # The board may do everything (decisions of 26.11.2026): it runs the group and holds every
    # permission of every module, also of one added later, so it sees and changes all of it
    roles = {
        Role.MEMBER.value: (N_("Mitglied"), members),
        BOARD_KEY: (N_("Vorstand"), frozenset(permission.key for permission in all_permissions())),
        # The committee does everything in the modules, also in one added later, but never runs
        # the group: whatever is not a core permission is a module permission (#658)
        COMMITTEE_KEY: (
            N_("Ausschuss"),
            frozenset(
                permission.key
                for permission in all_permissions()
                if permission.for_committee
                and permission.key not in {core.key for core in CORE_PERMISSIONS}
            ),
        ),
    }
    roles.update(module_roles())
    # Personal rights every linked member needs, whatever level or module role they hold: the
    # editor replaces "Mitglied" (``set_standard_role``), so it must not lose them (#715)
    everyone = frozenset(
        permission.key for permission in all_permissions() if permission.for_every_role
    )
    return {key: (name, held | everyone) for key, (name, held) in roles.items()}


def standard_permissions(key: str) -> frozenset[str]:
    """Derives the permissions a standard role holds from the catalog.

    :param key: Key of the standard role, e.g. ``Role.MEMBER`` or ``"board"``.
    :return: Its permission keys; empty for a key that is no standard role.
    """
    entry = standard_roles().get(str(key))
    return entry[1] if entry else frozenset()


def create_standard_roles(db: Session, group: Group) -> dict[str, GroupRole]:
    """Gives a new group its standard roles.

    :param db: Open database session, the caller commits.
    :param group: Group that is already flushed, so it has an id.
    :return: The created roles by key.
    """
    catalog = standard_roles()
    roles = {
        key: GroupRole(group_id=group.id, key=key, name=name)
        for key, (name, _held) in catalog.items()
    }
    db.add_all(roles.values())
    db.flush()
    # More than two hundred rows: one statement instead of one each, so the trigger on the table
    # raises ``groups.rights_version`` once. ``permissions`` of the roles loads on first use.
    granted = [
        (roles[key].id, permission)
        for key, (_name, held) in catalog.items()
        for permission in sorted(held)
    ]
    db.execute(
        insert(RolePermission).from_select(
            ["role_id", "permission"],
            select(
                func.unnest(cast([role_id for role_id, _ in granted], ARRAY(Uuid))),
                func.unnest(cast([permission for _, permission in granted], ARRAY(String))),
            ),
        )
    )
    return roles


def standard_role(db: Session, group_id: uuid.UUID, key: str) -> GroupRole:
    """Loads a standard role of a group.

    :param db: Database session.
    :param group_id: Group whose role is wanted.
    :param key: Key of the standard role, e.g. ``Role.EDITOR`` or ``"board"``.
    :return: The role.
    :raises LookupError: when the group has no such role, which means it was created without
        ``create_standard_roles``.
    """
    entry = db.scalar(
        select(GroupRole).where(GroupRole.group_id == group_id, GroupRole.key == str(key))
    )
    if entry is None:
        raise LookupError(f"group {group_id} has no standard role {key}")
    return entry


def set_standard_role(db: Session, membership: Membership, role: Role) -> None:
    """Makes a member hold exactly one of the two levels "Mitglied" and "Notenwart".

    Every other role stays, the board and the module roles included.

    :param db: Database session, the caller commits.
    :param membership: Membership with a flushed group.
    :param role: Level to hold from now on.
    :raises LookupError: when the group lacks the standard role.
    """
    wanted = standard_role(db, membership.group_id, role)
    kept = [entry for entry in membership.roles if entry.key not in LEVEL_KEYS]
    membership.roles = [*kept, wanted]


def display_role_name(role: GroupRole) -> str:
    """Names a role for display in the language of the request.

    A standard role keeps the German name it was created with (it is stored); while the stored
    name is still that default, the page shows it translated. A renamed standard role and the
    group's own roles show the name as stored.

    :param role: Role of a group.
    :return: The name to show.
    """
    default = standard_roles().get(role.key) if role.key else None
    if default is not None and role.name == str(default[0]):
        return shown(default[0])
    return role.name


def held_role_names(roles: list[GroupRole]) -> list[str]:
    """Names the roles a member holds, for display, in the order of the role editor.

    "Mitglied" only describes someone without any other role: a member of the board or a
    Notenwart reads anyway, so listing it next to them says nothing (decision on #535). The
    standard roles come in the order of ``standard_roles()`` (board, committee, then the
    modules), the group's own roles after them by name.

    :param roles: Roles of a membership.
    :return: Names to show; the member role alone when nothing else is held, empty only for a
        membership without any role.
    """
    others = [role for role in roles if role.key != Role.MEMBER.value]
    if not others:
        return [display_role_name(role) for role in roles]
    order = {key: index for index, key in enumerate(standard_roles())}
    others.sort(key=lambda role: (order.get(role.key or "", len(order)), role.name.lower()))
    return [display_role_name(role) for role in others]


def free_role_name(name: str, taken: set[str]) -> str:
    """Finds a name for a new standard role that no role of the group uses yet.

    Names are unique per group regardless of case, like in ``role_admin``; a group's own role
    keeps its name, the standard role gets a marked one.

    :param name: Wanted name, e.g. "Vorstand".
    :param taken: Lower-case names of the group's roles.
    :return: ``name`` itself, else "<name> (Standard)", "<name> (Standard 2)" and so on.
    """
    candidate, number = name, 1
    while candidate.lower() in taken:
        candidate = f"{name} (Standard)" if number == 1 else f"{name} (Standard {number})"
        number += 1
    return candidate


def sync_standard_roles(db: Session) -> None:
    """Brings the standard roles of every group in line with the catalog.

    Missing roles are created, permissions a role no longer derives from the catalog are
    removed and missing ones added, so the standard roles always match the catalog (they are
    read-only in the role editor). Run at every start, so a module update needs no data migration.

    :param db: Open database session, the caller commits. Concurrent starts of several processes
        wait for each other through a transaction-bound advisory lock.
    """
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": SYNC_LOCK_KEY})
    roles = standard_roles()
    for group in db.scalars(select(Group)):
        existing = {
            entry.key: entry
            for entry in db.scalars(select(GroupRole).where(GroupRole.group_id == group.id))
            if entry.key in roles
        }
        taken = {
            name.lower()
            for name in db.scalars(select(GroupRole.name).where(GroupRole.group_id == group.id))
        }
        for key, (name, wanted) in roles.items():
            entry = existing.get(key)
            if entry is None:
                name = free_role_name(name, taken)
                if name != roles[key][0]:
                    logger.warning(
                        "Group %s already has a role named %s", group.slug, roles[key][0]
                    )
                taken.add(name.lower())
                entry = GroupRole(group_id=group.id, key=key, name=name)
                db.add(entry)
            for dropped in sorted(entry.permission_keys - wanted):
                logger.info("Removing permission %s from role %s", dropped, entry.name)
            entry.permissions = [
                *(held for held in entry.permissions if held.permission in wanted),
                *(
                    RolePermission(permission=added)
                    for added in sorted(wanted - entry.permission_keys)
                ),
            ]
    db.flush()
