# SPDX-License-Identifier: AGPL-3.0-or-later
"""Management of the roles of a group: own roles, assignment to members and the audit log.

Web and API call the same functions, so the rules hold for both: standard roles are managed by
the app and cannot be changed or deleted, a role in use cannot be deleted, role names are unique
within a group, and a group always keeps at least one owner, a member holding ``gruppe.rollen``.
Every change is written to the audit log. The functions flush but never commit, the caller does.
"""

import uuid
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from tutti.change_seq import loans_of_members, lock_groups, lock_groups_needed
from tutti.db import read_again
from tutti.display_text import shown
from tutti.groups.account_lock import stay_in_account
from tutti.history.actor import origin_of
from tutti.i18n import N_, _
from tutti.input_limits import check_count
from tutti.models import (
    Group,
    GroupRole,
    Membership,
    MembershipSource,
    RoleAuditEntry,
    RolePermission,
    RoleSource,
    User,
    membership_roles,
)
from tutti.permissions import ROLES_ADMIN
from tutti.stored_text import in_source_language, source_text, translated_template

MAX_NAME_LENGTH = 60

# Details of the audit log. New entries keep what changed as values in ``detail_data`` (role names
# and permission keys, #586) and ``log_detail`` writes the text in the language of the reader. The
# API gets the German text. Entries from before hold that German text in ``detail``, written with
# the templates below and read back by them (#581); a role name with a separator in it is only
# partly translated there.
ROLES_DETAIL = N_("Rollen: {names}")
NO_PERMISSIONS = N_("keine Berechtigungen")
UNCHANGED = N_("unverändert")
# A role the card index gave or took away with a function (#714)
ROLE_FROM_FUNCTION = N_("{role} (aus Funktion {function})")
RENAMED = N_("umbenannt von „{name}“")
# The login never was that person (#1152); its loans and helper cards do not count as theirs
WRONG_LINK = N_("Die Verknüpfung war falsch")
ADDED = N_("hinzu: {keys}")
REMOVED = N_("entfernt: {keys}")
# Labels of the actions written to the log (#647). The keys are stored; the page shows the label.
ACTION_LABELS = {
    "role.create": N_("Rolle angelegt"),
    "role.update": N_("Rolle geändert"),
    "role.delete": N_("Rolle gelöscht"),
    "member.add": N_("Mitglied hinzugefügt"),
    "member.roles": N_("Rollen geändert"),
    "member.remove": N_("Mitglied entfernt"),
    # Roles a function of the card index gave or took away (#714)
    "member.role_added": N_("Rolle aus Funktion vergeben"),
    "member.role_removed": N_("Rolle aus Funktion entzogen"),
    # Card index of the club (#713): a login is linked to a record or the link is cut
    "register.link": N_("Anmeldung verknüpft"),
    "register.unlink": N_("Verknüpfung der Anmeldung gelöst"),
}
# Between the changes of one entry of ``role.update``, and between names and keys in a list
CHANGE_SEPARATOR = "; "
LIST_SEPARATOR = ", "


class RoleProblem(StrEnum):
    """Why a change was refused; the interfaces map each to their own answer."""

    NAME_EMPTY = "name_empty"
    NAME_TAKEN = "name_taken"
    UNKNOWN_PERMISSION = "unknown_permission"
    STANDARD_ROLE = "standard_role"
    ROLE_IN_USE = "role_in_use"
    LAST_OWNER = "last_owner"
    NO_ROLE = "no_role"
    UNKNOWN_ROLE = "unknown_role"
    REGISTER_ROLE = "register_role"
    REGISTER_MEMBER = "register_member"
    REGISTER_LEAVE = "register_leave"


MESSAGES = {
    RoleProblem.NAME_EMPTY: N_("Der Name der Rolle fehlt oder ist zu lang."),
    RoleProblem.NAME_TAKEN: N_("Es gibt schon eine Rolle mit diesem Namen."),
    RoleProblem.UNKNOWN_PERMISSION: N_("Unbekannte Berechtigung."),
    RoleProblem.STANDARD_ROLE: N_(
        "Standardrollen verwaltet die App, sie lassen sich nicht ändern."
    ),
    RoleProblem.ROLE_IN_USE: N_("Die Rolle ist noch Mitgliedern zugewiesen."),
    RoleProblem.LAST_OWNER: N_(
        "Die Gruppe braucht mindestens einen Besitzer (Recht „Rollen und Rechte verwalten“)."
    ),
    RoleProblem.NO_ROLE: N_("Ein Mitglied braucht mindestens eine Rolle."),
    RoleProblem.UNKNOWN_ROLE: N_("Unbekannte Rolle."),
    RoleProblem.REGISTER_ROLE: N_(
        "Diese Rolle kommt aus der Mitgliederverwaltung (Funktion). Sie endet mit der Funktion."
    ),
    RoleProblem.REGISTER_MEMBER: N_("Kommt aus der Mitgliederverwaltung."),
    RoleProblem.REGISTER_LEAVE: N_(
        "Deine Mitgliedschaft kommt aus der Mitgliederverwaltung, "
        "bitte wende dich an den Mitgliederwart."
    ),
}


# Refusals an app tells apart (``error_codes``); the others are wrong input
API_CODES = {
    RoleProblem.NAME_TAKEN: "already_exists",
    RoleProblem.STANDARD_ROLE: "managed",
    RoleProblem.ROLE_IN_USE: "in_use",
    RoleProblem.LAST_OWNER: "last_owner",
    RoleProblem.REGISTER_ROLE: "managed",
    RoleProblem.REGISTER_MEMBER: "managed",
    RoleProblem.REGISTER_LEAVE: "managed",
}


class RoleError(Exception):
    """A change to roles that the rules forbid.

    :param problem: Reason, see ``RoleProblem``.
    :param field: Field of the request it is about.
    """

    def __init__(self, problem: RoleProblem, field: str | None = None) -> None:
        """Stores the reason, its German message and the field.

        :param problem: Reason of the refusal.
        :param field: Field the reason is about, ``None`` for the role or member of the path.
        """
        self.message = _(MESSAGES[problem])
        super().__init__(self.message)
        self.problem = problem
        self.field = field
        self.api_code = API_CODES.get(problem, "")


@dataclass(frozen=True)
class Actor:
    """Who makes a change, for the audit log.

    :param id: User id, ``None`` for the system.
    :param name: Display name at the time of the change.
    """

    id: uuid.UUID | None
    name: str

    @classmethod
    def of(cls, user: User) -> "Actor":
        """Builds the actor from a user.

        :param user: User who acts.
        :return: The actor.
        """
        return cls(user.id, user.display_name)


def lock_group(db: Session, group: Group) -> None:
    """Serializes role changes of one group by locking its row until the transaction ends.

    Without it two owners could take each other's rights at the same moment, both pass the owner
    check and leave the group without an owner. Rows that merely refer to the group can still be
    added, whoever adds one may need the group next (#1213).

    :param db: Database session in the transaction of the change.
    :param group: Group whose roles are about to change.
    """
    lock_groups(db, [group.id])


def lock_leaving(db: Session, group: Group, membership: Membership) -> None:
    """Like ``lock_group``, for the end of a membership: its loans come before the group (#1221).

    :param db: Database session in the transaction of the change.
    :param group: Group of the membership.
    :param membership: Membership that is about to end.
    """
    group_id, membership_id = group.id, membership.id
    lock_groups_needed(db, lambda: {group_id}, lambda: loans_of_members(db, [membership_id]))


def log_membership_event(
    db: Session,
    group: Group,
    actor: Actor,
    action: str,
    subject: str,
    detail_data: dict[str, Any] | None = None,
) -> None:
    """Writes a membership event (taking a user in, leaving) to the audit log.

    :param db: Database session, the caller commits.
    :param group: Group concerned.
    :param actor: Who acts.
    :param action: Short key such as ``member.add``.
    :param subject: Name of the person concerned.
    :param detail_data: What happened as values, see ``log_detail``.
    """
    _log(db, group, actor, action, subject, detail_data)


def catalog_keys() -> frozenset[str]:
    """Lists every permission key a role may hold.

    :return: Keys of the core and all modules.
    """
    # Imported here: the module registry imports ``access``, which imports the groups package
    from tutti.modules import all_permissions

    return frozenset(permission.key for permission in all_permissions())


def _log(
    db: Session,
    group: Group,
    actor: Actor,
    action: str,
    subject: str,
    detail_data: dict[str, Any] | None = None,
) -> None:
    """Writes one entry to the audit log.

    :param db: Database session.
    :param group: Group the change belongs to.
    :param actor: Who changed it.
    :param action: Short key such as ``role.create``.
    :param subject: Name of the role or member concerned.
    :param detail_data: What changed as language-neutral values, see ``log_detail``.
    """
    db.add(
        RoleAuditEntry(
            group_id=group.id,
            actor_id=actor.id,
            actor_name=actor.name,
            action=action,
            subject=subject,
            detail_data=detail_data,
            origin=origin_of(db),
        )
    )


def _clean_name(db: Session, group: Group, name: str, own_id: uuid.UUID | None = None) -> str:
    """Checks a role name and returns it trimmed.

    :param db: Database session.
    :param group: Group of the role.
    :param name: Name as entered.
    :param own_id: Role that keeps its name, left out of the duplicate check.
    :return: The trimmed name.
    :raises RoleError: when empty, too long or already used in the group (case-insensitive).
    """
    name = " ".join(name.split())
    if not name or len(name) > MAX_NAME_LENGTH:
        raise RoleError(RoleProblem.NAME_EMPTY, "name")
    taken = db.scalars(
        select(GroupRole.id).where(
            GroupRole.group_id == group.id, func.lower(GroupRole.name) == name.lower()
        )
    ).all()
    if any(role_id != own_id for role_id in taken):
        raise RoleError(RoleProblem.NAME_TAKEN, "name")
    return name


def _checked_permissions(permissions: Iterable[str]) -> list[str]:
    """Validates permission keys against the catalog.

    :param permissions: Keys as sent.
    :return: Sorted unique keys.
    :raises RoleError: when a key is not in the catalog.
    """
    keys = list(permissions)
    catalog = catalog_keys()
    for place, key in enumerate(keys):
        if key not in catalog:
            raise RoleError(RoleProblem.UNKNOWN_PERMISSION, f"permissions.{place}")
    return sorted(set(keys))


def list_roles(db: Session, group: Group) -> Sequence[GroupRole]:
    """Lists the roles of a group, standard roles first.

    :param db: Database session.
    :param group: Group whose roles are listed.
    :return: Roles with their permissions loaded.
    """
    roles = db.scalars(select(GroupRole).where(GroupRole.group_id == group.id)).all()
    return sorted(roles, key=lambda role: (role.key is None, role.name.lower()))


def role_in_group(db: Session, group: Group, role_id: uuid.UUID) -> GroupRole | None:
    """Loads a role of the group.

    :param db: Database session.
    :param group: Group the role must belong to.
    :param role_id: Id of the role.
    :return: The role, ``None`` when it does not exist or belongs to another group.
    """
    return db.scalar(
        select(GroupRole).where(GroupRole.id == role_id, GroupRole.group_id == group.id)
    )


def member_counts(db: Session, group: Group) -> dict[uuid.UUID, int]:
    """Counts the members holding each role of the group.

    :param db: Database session.
    :param group: Group whose roles are counted.
    :return: Role id mapped to the number of holders, roles without holders are missing.
    """
    rows = db.execute(
        select(membership_roles.c.role_id, func.count())
        .join(GroupRole, GroupRole.id == membership_roles.c.role_id)
        .where(GroupRole.group_id == group.id)
        .group_by(membership_roles.c.role_id)
    )
    return {role_id: count for role_id, count in rows}


def owner_count_after(
    db: Session,
    group: Group,
    *,
    role_permissions: dict[uuid.UUID, set[str]] | None = None,
    member_roles: dict[uuid.UUID, set[uuid.UUID]] | None = None,
    removed_members: set[uuid.UUID] | None = None,
    deleted_roles: set[uuid.UUID] | None = None,
) -> int:
    """Counts the owners the group would have after a change, without making it.

    :param db: Database session.
    :param group: Group to count in.
    :param role_permissions: New permission sets by role id.
    :param member_roles: New role id sets by membership id.
    :param removed_members: Memberships that would be removed.
    :param deleted_roles: Roles that would be deleted.
    :return: Number of members holding ``gruppe.rollen`` afterwards.
    """
    role_permissions = role_permissions or {}
    member_roles = member_roles or {}
    removed_members = removed_members or set()
    deleted_roles = deleted_roles or set()
    permissions = {
        role.id: set(role_permissions.get(role.id, role.permission_keys))
        for role in db.scalars(select(GroupRole).where(GroupRole.group_id == group.id))
    }
    owners = 0
    memberships = db.scalars(
        select(Membership)
        .where(Membership.group_id == group.id)
        .options(selectinload(Membership.roles))
    )
    for membership in memberships:
        if membership.id in removed_members:
            continue
        held = member_roles.get(membership.id, {role.id for role in membership.roles})
        if any(ROLES_ADMIN in permissions.get(role_id, set()) for role_id in held - deleted_roles):
            owners += 1
    return owners


def would_lose_last_owner(db: Session, group: Group, **change: object) -> bool:
    """Tells whether a change would take away the last owner the group has.

    A group that has no owner at all (the IdP may have removed the last one) is not blocked from
    unrelated changes, so it can be repaired.

    :param db: Database session.
    :param group: Group to check.
    :param change: Keyword arguments of ``owner_count_after`` describing the change.
    :return: ``True`` when the group has an owner now and would have none afterwards.
    """
    return owner_count_after(db, group) > 0 and owner_count_after(db, group, **change) == 0  # type: ignore[arg-type]


def create_role(
    db: Session, group: Group, name: str, permissions: Iterable[str], actor: Actor
) -> GroupRole:
    """Creates an own role of the group.

    :param db: Database session, the caller commits.
    :param group: Group of the new role.
    :param name: Name as entered.
    :param permissions: Permission keys the role grants.
    :param actor: Who creates it.
    :return: The new role.
    :raises RoleError: for an invalid name or unknown permissions.
    """
    lock_group(db, group)
    clean = _clean_name(db, group, name)
    keys = _checked_permissions(permissions)
    role = GroupRole(group_id=group.id, name=clean)
    role.permissions = [RolePermission(permission=key) for key in keys]
    db.add(role)
    _log(db, group, actor, "role.create", clean, {"permissions": keys})
    db.flush()
    return role


def update_role(
    db: Session,
    group: Group,
    role: GroupRole,
    name: str,
    permissions: Iterable[str],
    actor: Actor,
) -> None:
    """Renames an own role and sets its permissions.

    :param db: Database session, the caller commits.
    :param group: Group of the role.
    :param role: Role to change.
    :param name: New name.
    :param permissions: New permission keys.
    :param actor: Who changes it.
    :raises RoleError: for a standard role, an invalid name, unknown permissions or when the
        change would leave the group without an owner.
    :raises ObjectDeletedError: when somebody else deleted the role meanwhile.
    """
    lock_group(db, group)
    if role.key is not None:
        raise RoleError(RoleProblem.STANDARD_ROLE)
    # Loaded before the lock; somebody else may have saved the role meanwhile (#1046)
    read_again(db, role)
    clean = _clean_name(db, group, name, role.id)
    keys = _checked_permissions(permissions)
    if would_lose_last_owner(db, group, role_permissions={role.id: set(keys)}):
        raise RoleError(RoleProblem.LAST_OWNER, "permissions")
    before = role.permission_keys
    old_name = role.name
    role.name = clean
    role.permissions = [RolePermission(permission=key) for key in keys]
    changes: dict[str, Any] = {}
    if old_name != clean:
        changes["renamed_from"] = old_name
    if added := sorted(set(keys) - before):
        changes["added"] = added
    if removed := sorted(before - set(keys)):
        changes["removed"] = removed
    _log(db, group, actor, "role.update", clean, changes)
    db.flush()


def delete_role(db: Session, group: Group, role: GroupRole, actor: Actor) -> None:
    """Deletes an own role that nobody holds.

    :param db: Database session, the caller commits.
    :param group: Group of the role.
    :param role: Role to delete.
    :param actor: Who deletes it.
    :raises RoleError: for a standard role or a role still assigned to members.
    """
    # Before the group: deleting clears the role of the functions of the card index, and a move
    # locks those before the group (#1100)
    stay_in_account(db, group.account_id)
    lock_group(db, group)
    if role.key is not None:
        raise RoleError(RoleProblem.STANDARD_ROLE)
    if member_counts(db, group).get(role.id):
        raise RoleError(RoleProblem.ROLE_IN_USE)
    _log(db, group, actor, "role.delete", role.name)
    db.delete(role)
    db.flush()


def set_member_roles(
    db: Session,
    group: Group,
    membership: Membership,
    role_ids: Collection[uuid.UUID],
    actor: Actor,
) -> None:
    """Sets the roles of a member; their permissions add up.

    :param db: Database session, the caller commits.
    :param group: Group of the membership.
    :param membership: Member whose roles change.
    :param role_ids: Ids of the roles the member holds from now on.
    :param actor: Who changes it.
    :raises RoleError: for no role at all, a role of another group, a role that comes from a
        function of the card index (it ends with the function), or when the change would leave
        the group without an owner.
    :raises InputLimitError: for too many roles.
    """
    check_count("role_ids", len(role_ids), stored=len(membership.roles))
    # Fresh roles: the change is written against what the member holds, a role somebody else gave
    # them since the page was loaded would else stay without a word in the log (#1046)
    _locked_roles(db, group, membership)
    wanted = set(role_ids)
    if not wanted:
        raise RoleError(RoleProblem.NO_ROLE, "role_ids")
    roles = {role.id: role for role in list_roles(db, group)}
    for place, role_id in enumerate(role_ids):
        if role_id not in roles:
            raise RoleError(RoleProblem.UNKNOWN_ROLE, f"role_ids.{place}")
    # A role a function gave stays until the function ends (#714); the sync would add it back
    if not register_roles_of(db, [membership.id]).get(membership.id, set()) <= wanted:
        raise RoleError(RoleProblem.REGISTER_ROLE, "role_ids")
    if would_lose_last_owner(db, group, member_roles={membership.id: wanted}):
        raise RoleError(RoleProblem.LAST_OWNER, "role_ids")
    membership.roles = [roles[role_id] for role_id in wanted]
    names = sorted(roles[role_id].name for role_id in wanted)
    _log(db, group, actor, "member.roles", membership.user.display_name, {"roles": names})
    db.flush()


def _locked_roles(db: Session, group: Group, membership: Membership) -> set[uuid.UUID]:
    """Locks the group and reads the roles a member holds right now.

    Whoever adds or takes away one role, or sets all of them, starts from what is read under the
    lock: two owners changing the same member at once would otherwise each use a stale list.

    :param db: Database session in the transaction of the change.
    :param group: Group of the membership.
    :param membership: Member whose roles are about to change.
    :return: Ids of the roles held after the lock was taken.
    :raises ObjectDeletedError: when the membership ended meanwhile.
    """
    lock_group(db, group)
    read_again(db, membership)
    return {entry.id for entry in membership.roles}


def add_role_member(
    db: Session, group: Group, role: GroupRole, membership: Membership, actor: Actor
) -> bool:
    """Gives one more member a role, from the page of the role (#469).

    :param db: Database session, the caller commits.
    :param group: Group of role and membership.
    :param role: Role of the group.
    :param membership: Member of the group.
    :param actor: Who changes it.
    :return: ``False`` when the member held the role already, nothing changes then.
    :raises RoleError: like ``set_member_roles``.
    """
    held = _locked_roles(db, group, membership)
    if role.id in held:
        return False
    set_member_roles(db, group, membership, held | {role.id}, actor)
    return True


def remove_role_member(
    db: Session, group: Group, role: GroupRole, membership: Membership, actor: Actor
) -> bool:
    """Takes a role away from one member, from the page of the role (#469).

    :param db: Database session, the caller commits.
    :param group: Group of role and membership.
    :param role: Role of the group.
    :param membership: Member of the group.
    :param actor: Who changes it.
    :return: ``False`` when the member did not hold the role, nothing changes then.
    :raises RoleError: for the last role of the member or the last owner of the group.
    """
    held = _locked_roles(db, group, membership)
    if role.id not in held:
        return False
    set_member_roles(db, group, membership, held - {role.id}, actor)
    return True


def register_roles_of(
    db: Session, membership_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, set[uuid.UUID]]:
    """Finds the roles members hold because of a function of the card index (#714).

    :param db: Database session.
    :param membership_ids: Memberships to look at.
    :return: Role ids with ``source = register`` by membership id; members without one are missing.
    """
    ids = list(membership_ids)
    found: dict[uuid.UUID, set[uuid.UUID]] = {}
    if not ids:
        return found
    rows = db.execute(
        select(membership_roles.c.membership_id, membership_roles.c.role_id).where(
            membership_roles.c.membership_id.in_(ids),
            membership_roles.c.source == RoleSource.REGISTER,
        )
    )
    for membership_id, role_id in rows:
        found.setdefault(membership_id, set()).add(role_id)
    return found


def role_members(db: Session, group: Group, role: GroupRole) -> Sequence[Membership]:
    """Lists the members holding a role, sorted by name.

    :param db: Database session.
    :param group: Group of the role.
    :param role: Role of the group.
    :return: Memberships with their users and roles loaded.
    """
    return db.scalars(
        select(Membership)
        .join(User, User.id == Membership.user_id)
        .join(membership_roles, membership_roles.c.membership_id == Membership.id)
        .where(Membership.group_id == group.id, membership_roles.c.role_id == role.id)
        .options(selectinload(Membership.user), selectinload(Membership.roles))
        .order_by(User.display_name.collate("german"))
    ).all()


def check_manual_leaving(membership: Membership) -> None:
    """Refuses leaving a group whose membership the card index keeps (#714).

    :param membership: Own membership of the user who wants to leave.
    :raises RoleError: for a membership with ``source = register``.
    """
    if membership.source == MembershipSource.REGISTER:
        raise RoleError(RoleProblem.REGISTER_LEAVE)


def check_manual_removal(membership: Membership) -> None:
    """Refuses removing a member the card index keeps (#714).

    In a group with the module "Mitgliederverwaltung" the area periods decide who belongs to the
    group; the sync would take a removed member in again. The way out is the area period.

    :param membership: Member about to be removed by hand.
    :raises RoleError: for a membership with ``source = register``.
    """
    if membership.source == MembershipSource.REGISTER:
        raise RoleError(RoleProblem.REGISTER_MEMBER)


def check_member_removal(db: Session, group: Group, membership: Membership) -> None:
    """Refuses removing the last owner.

    :param db: Database session.
    :param group: Group of the membership.
    :param membership: Member about to be removed.
    :raises RoleError: when the group would be left without an owner.
    """
    lock_leaving(db, group, membership)
    if would_lose_last_owner(db, group, removed_members={membership.id}):
        raise RoleError(RoleProblem.LAST_OWNER)


def log_member_removed(db: Session, group: Group, membership: Membership, actor: Actor) -> None:
    """Writes the removal of a member to the audit log.

    :param db: Database session.
    :param group: Group of the membership.
    :param membership: Member that is removed.
    :param actor: Who removes them.
    """
    _log(db, group, actor, "member.remove", membership.user.display_name)


def recent_log(
    db: Session, group: Group, limit: int = 100, offset: int = 0
) -> Sequence[RoleAuditEntry]:
    """Lists the latest audit entries of a group.

    :param db: Database session.
    :param group: Group whose log is read.
    :param limit: Maximum number of entries.
    :param offset: Entries to skip.
    :return: Entries, newest first.
    """
    return db.scalars(
        select(RoleAuditEntry)
        .where(RoleAuditEntry.group_id == group.id)
        .order_by(RoleAuditEntry.at.desc(), RoleAuditEntry.id)
        .limit(limit)
        .offset(offset)
    ).all()


def count_log(db: Session, group: Group) -> int:
    """Counts the audit entries of a group.

    :param db: Database session.
    :param group: Group whose log is counted.
    :return: The number.
    """
    entry = RoleAuditEntry
    return db.scalar(select(func.count()).select_from(entry).where(entry.group_id == group.id)) or 0


def _role_name(name: str) -> str:
    """Names a role of the log: a standard role under its default name in the request's language.

    :param name: Name stored in the log.
    :return: The translated default name, other names as stored.
    """
    # Imported here: the module registry imports ``access``, which imports the groups package
    from tutti.groups.roles import standard_roles

    for label, _permissions in standard_roles().values():
        if name == source_text(label):
            return shown(label)
    return name


def _change_text(change: str) -> str:
    """Shows one change of ``role.update`` in the language of the request.

    :param change: A part of the stored detail.
    :return: The translated part; unknown text unchanged.
    """
    if change == UNCHANGED:
        return shown(UNCHANGED)
    for template in (RENAMED, ADDED, REMOVED):
        text = translated_template(template, change)
        if text is not None:
            return text
    return change


def _data_text(action: str, data: dict[str, Any]) -> str | None:
    """Writes the detail of an entry from its values, in the language of the request.

    :param action: Action of the entry.
    :param data: ``detail_data`` of the entry: ``roles`` for ``member.add`` and ``member.roles``,
        ``role`` and ``function`` (name) for ``member.role_added`` and ``member.role_removed``,
        ``permissions`` for ``role.create``, ``renamed_from``, ``added`` and ``removed`` for
        ``role.update``, ``wrong_link`` for ``register.unlink``.
    :return: The text, ``None`` for an action without detail or values of the wrong shape.
    """
    if action in ("member.add", "member.roles"):
        names = data.get("roles")
        if not isinstance(names, list):
            return None
        return shown(ROLES_DETAIL).format(
            names=LIST_SEPARATOR.join(_role_name(str(name)) for name in names)
        )
    if action in ("member.role_added", "member.role_removed"):
        role, function = data.get("role"), data.get("function")
        if role is None:
            return None
        return shown(ROLE_FROM_FUNCTION).format(
            role=_role_name(str(role)), function=function if function is not None else ""
        )
    if action == "role.create":
        keys = data.get("permissions")
        if not isinstance(keys, list):
            return None
        return LIST_SEPARATOR.join(str(key) for key in keys) or shown(NO_PERMISSIONS)
    if action == "role.update":
        changes = []
        if data.get("renamed_from") is not None:
            changes.append(shown(RENAMED).format(name=data["renamed_from"]))
        for key, template in (("added", ADDED), ("removed", REMOVED)):
            if data.get(key):
                changes.append(
                    shown(template).format(keys=LIST_SEPARATOR.join(str(k) for k in data[key]))
                )
        return CHANGE_SEPARATOR.join(changes) or shown(UNCHANGED)
    if action == "register.unlink" and data.get("wrong_link"):
        return shown(WRONG_LINK)
    return None


def log_detail(entry: RoleAuditEntry) -> str:
    """Shows the detail of an audit log entry in the language of the request (#581, #586).

    Entries with ``detail_data`` are written from their values, so role names with ``", "`` or
    ``"; "`` in them are no problem. Older entries hold German text: it is split at the
    separators (``"; "`` between changes, ``", "`` between names) and translated as far as it can
    be told, standard roles under their default name are translated, own roles keep their name,
    unknown texts stay as they are.

    :param entry: The entry.
    :return: The detail to show, ``""`` without one.
    """
    if entry.detail_data is not None:
        text = _data_text(entry.action, entry.detail_data)
        if text is not None:
            return text
    detail = entry.detail or ""
    if entry.action in ("member.add", "member.roles"):
        text = translated_template(
            ROLES_DETAIL,
            detail,
            lambda _name, names: LIST_SEPARATOR.join(
                _role_name(name) for name in names.split(LIST_SEPARATOR)
            ),
        )
        return text if text is not None else detail
    if entry.action == "role.create" and detail == NO_PERMISSIONS:
        return shown(NO_PERMISSIONS)
    if entry.action == "role.update":
        return CHANGE_SEPARATOR.join(
            _change_text(change) for change in detail.split(CHANGE_SEPARATOR)
        )
    return detail


def log_action_label(action: str) -> str:
    """Names the action of an audit log entry in the language of the request (#647).

    :param action: Stored action key such as ``member.roles``.
    :return: The translated label; an unknown key (old or future entry) unchanged.
    """
    label = ACTION_LABELS.get(action)
    return shown(label) if label is not None else action


def german_log_detail(entry: RoleAuditEntry) -> str:
    """Gives the detail of an entry in German, as the API reports it.

    :param entry: The entry.
    :return: The detail in the source language, ``""`` without one.
    """
    return in_source_language(lambda: log_detail(entry))
