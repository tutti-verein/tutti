# SPDX-License-Identifier: AGPL-3.0-or-later
"""Membership in the app: taking a user in, removing a member, leaving.

A user is created at the first login and then waits without any group. Who joins a group is
decided by the group: the board (``gruppe.verwalten``) or the app admin takes a signed-in user in
from the member page, with the roles they get. There are no invitation links and no join
requests, the IdP already decides who may log in at all. The functions flush but never commit,
the caller does.
"""

import uuid
from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from tutti.config import Settings
from tutti.db import RowGoneError
from tutti.error_codes import coded
from tutti.groups.accounts import accounts_visible
from tutti.groups.role_admin import (
    Actor,
    check_manual_leaving,
    check_manual_removal,
    check_member_removal,
    lock_group,
    lock_leaving,
    log_member_removed,
    log_membership_event,
)
from tutti.groups.roles import standard_role
from tutti.i18n import _
from tutti.models import AccountState, Group, GroupRole, Membership, QuotaMetric, Role, User
from tutti.models.user import SERVICE_SUBJECT_PREFIX
from tutti.permissions import ROLES_ADMIN
from tutti.quotas.usage import ensure_room

# Longest e-mail address somebody may be searched by
MAX_EMAIL = 254


def membership_of_group(
    db: Session, group_id: uuid.UUID, membership_id: uuid.UUID, *, with_roles: bool = False
) -> Membership | None:
    """Loads a membership of a group, so that an id alone never reaches another group.

    :param db: Database session.
    :param group_id: The group.
    :param membership_id: Id of the membership, e.g. from the path.
    :param with_roles: Load the roles and the user at once.
    :return: The membership, ``None`` when it belongs to another group or does not exist.
    """
    query = select(Membership).where(
        Membership.id == membership_id, Membership.group_id == group_id
    )
    if with_roles:
        query = query.options(selectinload(Membership.roles), selectinload(Membership.user))
    return db.scalar(query)


class MemberAddError(Exception):
    """Taking a user in is not possible; the message is German and shown as it is."""

    def __init__(self, message: str, field: str | None = None) -> None:
        """Stores the message and the field.

        :param message: Reason for the person who tried.
        :param field: Field of the request it is about, ``None`` for the group itself.
        """
        super().__init__(message)
        self.message = message
        self.field = field


def ensure_member_room(
    db: Session, settings: Settings | None, group: Group, user_id: uuid.UUID | None = None
) -> None:
    """Refuses a new member once the account has reached its member limit.

    A person who already belongs to another group of the account does not count again. Existing
    members are never affected.

    :param db: Database session.
    :param settings: App settings, ``None`` skips the check.
    :param group: Group the person would join.
    :param user_id: The person who would join, ``None`` to check the bare limit.
    :raises tutti.quotas.usage.QuotaExceededError: when the limit is reached.
    """
    if settings is None:
        return
    if user_id is not None:
        already = db.scalar(
            select(Membership.id)
            .join(Group, Group.id == Membership.group_id)
            .where(Group.account_id == group.account_id, Membership.user_id == user_id)
            .limit(1)
        )
        if already is not None:
            return
    ensure_room(db, settings, group.account_id, QuotaMetric.MEMBERS)


def ensure_hand_picked_members(group: Group) -> None:
    """Refuses taking members in by hand where a module keeps the memberships (#713).

    In a group with the module "Mitgliederverwaltung" on, memberships come from the card index
    only; the group creator at the start and the sync of the module itself are the exceptions and
    do not use ``add_member``.

    :param group: Group the user would join.
    :raises MemberAddError: when a module of the group manages its members.
    """
    # Imported here: the module registry imports the groups package
    from tutti.modules import members_managed_by

    if members_managed_by(group) is not None:
        raise coded(
            MemberAddError(_("In dieser Gruppe kommen Mitglieder über die Mitgliederverwaltung.")),
            "managed",
        )


def users_without_membership(
    db: Session, group: Group, *, email: str = "", sees_all: bool = False
) -> Sequence[User]:
    """Lists the signed-in users the group may take in, by name.

    These are members of other groups of the same account and users without any membership, who
    wait after their first login. Nobody knows which club somebody waits for: with more than one
    account in the installation a waiting user is only listed for the app admin and for whoever
    names their exact e-mail address (#1125). Members of groups of other accounts stay hidden in
    any case, so the board learns nothing about another tenant. Service users of the MCP server are
    never offered.

    :param db: Database session.
    :param group: Group the users are not a member of.
    :param email: Only users with exactly this address (upper and lower case count the same).
    :param sees_all: Whether the caller is an app admin and sees everybody who waits.
    :return: Users in German sort order, the newest logins of equal names first.
    """
    address = email.strip().lower()
    members = select(Membership.user_id).where(Membership.group_id == group.id)
    anywhere = select(Membership.user_id)
    same_account = (
        select(Membership.user_id)
        .join(Group, Group.id == Membership.group_id)
        .where(Group.account_id == group.account_id)
    )
    offered = User.id.in_(same_account)
    if address or sees_all or not accounts_visible(db):
        offered |= User.id.not_in(anywhere)
    query = (
        select(User)
        .where(User.id.not_in(members), offered)
        .where(User.oidc_subject.not_like(f"{SERVICE_SUBJECT_PREFIX}%"))
        .order_by(User.display_name.collate("german"), User.created_at.desc(), User.id.desc())
    )
    if address:
        query = query.where(func.lower(User.email) == address)
    return db.scalars(query).all()


def find_newcomer(
    db: Session, group: Group, user_id: uuid.UUID, *, email: str = "", sees_all: bool = False
) -> User | None:
    """Loads the user to take in, if the caller may know of them.

    :param db: Database session.
    :param group: Group the user shall join.
    :param user_id: Id of the user.
    :param email: Address the caller named, see ``users_without_membership``.
    :param sees_all: Whether the caller is an app admin.
    :return: The user, also when they are a member already (``add_member`` says so); ``None`` for
        an unknown user and for one the caller is not offered.
    """
    user = db.get(User, user_id)
    if user is None:
        return None
    is_member = select(Membership.id).where(
        Membership.group_id == group.id, Membership.user_id == user.id
    )
    if db.scalar(is_member) is not None:
        return user
    offered = users_without_membership(db, group, email=email, sees_all=sees_all)
    return user if user in offered else None


def add_member(
    db: Session,
    group: Group,
    user: User,
    roles: Sequence[GroupRole],
    actor: Actor,
    settings: Settings | None = None,
) -> Membership:
    """Takes a signed-in user into a group with the given roles.

    :param db: Database session, the caller commits.
    :param group: Group to join.
    :param user: User to take in.
    :param roles: Roles of the group the member holds, at least one.
    :param actor: Who takes them in.
    :param settings: App settings for the member limit, ``None`` skips the check.
    :return: The new membership.
    :raises MemberAddError: when the account takes no members (read-only), a module keeps the
        memberships of the group (#713), no role is given, a role belongs to another group or
        the user already is a member.
    :raises tutti.quotas.usage.QuotaExceededError: when the account is at its member limit.
    """
    ensure_hand_picked_members(group)
    if group.account.state != AccountState.ACTIVE:
        raise coded(
            MemberAddError(_("Das Konto ist gesperrt, es nimmt keine Mitglieder auf.")), "closed"
        )
    if not roles:
        raise MemberAddError(_("Ein Mitglied braucht mindestens eine Rolle."), "role_ids")
    # A role sent twice would be stored twice and break the key of ``membership_roles``
    roles = list({role.id: role for role in roles}.values())
    if any(role.group_id != group.id for role in roles):
        raise MemberAddError(_("Unbekannte Rolle."), "role_ids")
    lock_group(db, group)
    exists = db.scalar(
        select(Membership.id).where(Membership.user_id == user.id, Membership.group_id == group.id)
    )
    if exists is not None:
        raise coded(
            MemberAddError(
                _("{name} ist schon Mitglied.").format(name=user.display_name), "user_id"
            ),
            "already_exists",
        )
    ensure_member_room(db, settings, group, user.id)
    membership = Membership(user_id=user.id, group_id=group.id, roles=roles)
    db.add(membership)
    # Role names as values; the page writes the text in the language of the reader (#586)
    names = sorted(role.name for role in roles)
    log_membership_event(db, group, actor, "member.add", user.display_name, {"roles": names})
    db.flush()
    return membership


def _hold_for_the_end(db: Session, group: Group, membership: Membership) -> None:
    """Locks what the end of a membership needs and reads the membership anew.

    While the request waited, the card index may have taken the membership over or somebody may
    have made the member an owner (#1241).

    :param db: Database session in the transaction of the change.
    :param group: Group of the membership.
    :param membership: Membership that is about to end; afterwards with its present source, roles
        and their permissions.
    :raises tutti.db.RowGoneError: when it has ended meanwhile.
    """
    membership_id = membership.id
    lock_leaving(db, group, membership)
    query = (
        select(Membership)
        .where(Membership.id == membership_id)
        .options(selectinload(Membership.roles).selectinload(GroupRole.permissions))
        .execution_options(populate_existing=True)
    )
    if db.scalar(query) is None:
        raise RowGoneError(membership_id)


def leave_group(db: Session, group: Group, membership: Membership) -> None:
    """Lets a member leave a group they joined in the app.

    :param db: Database session, the caller commits.
    :param group: Group to leave.
    :param membership: Own membership.
    :raises RoleError: when the member is the last owner or the card index keeps the membership.
    :raises tutti.db.RowGoneError: when the membership has ended meanwhile.
    """
    _hold_for_the_end(db, group, membership)
    check_manual_leaving(membership)
    check_member_removal(db, group, membership)
    log_member_removed(db, group, membership, Actor.of(membership.user))
    db.delete(membership)
    db.flush()


class RemovalForbiddenError(PermissionError):
    """A group admin may not remove this member: only an owner removes an owner."""


def take_in(
    db: Session,
    group: Group,
    user: User,
    asked_roles: Sequence[GroupRole],
    *,
    may_choose_roles: bool,
    actor: Actor,
    settings: Settings | None = None,
) -> Membership:
    """Takes a signed-in user into a group, as the board does from the member page.

    A new member starts as "Mitglied". Only owners (``gruppe.rollen``) may name other roles,
    for everybody else the roles asked for are ignored, as any role change is the business of
    owners. The caller commits.

    :param db: Database session.
    :param group: Group to join.
    :param user: User to take in.
    :param asked_roles: Roles of the group the caller asked for, may be empty.
    :param may_choose_roles: Whether the caller is an owner and the roles count.
    :param actor: Who takes them in.
    :param settings: App settings for the member limit, ``None`` skips the check.
    :return: The new membership.
    :raises MemberAddError: like ``add_member``.
    :raises tutti.quotas.usage.QuotaExceededError: when the account is at its member limit.
    """
    roles = list(asked_roles) if may_choose_roles and asked_roles else []
    if not roles:
        roles = [standard_role(db, group.id, Role.MEMBER)]
    return add_member(db, group, user, roles, actor, settings)


def check_removal(db: Session, group: Group, member: Membership, *, may_remove_owner: bool) -> None:
    """Checks that a group admin may take this member out of the group, and holds the member.

    :param db: Database session.
    :param group: Group of the membership.
    :param member: Membership about to be removed.
    :param may_remove_owner: Whether the caller holds ``gruppe.rollen`` themselves. A request asks
        for it after ``lock_leaving``, the right may be taken away during the wait.
    :raises RemovalForbiddenError: when an admin without the roles right removes an owner.
    :raises tutti.db.RowGoneError: when the membership has ended meanwhile.
    :raises tutti.groups.role_admin.RoleError: for the last owner of the group and for a member the
        card index keeps.
    """
    _hold_for_the_end(db, group, member)
    check_manual_removal(member)
    holds_roles_right = any(ROLES_ADMIN in role.permission_keys for role in member.roles)
    if holds_roles_right and not may_remove_owner:
        raise RemovalForbiddenError
    check_member_removal(db, group, member)


def remove_member(db: Session, group: Group, member: Membership, actor: Actor) -> None:
    """Takes a member out of the group and writes the audit log; the caller commits.

    Their loans stay open with the name of the member. Call ``check_removal`` first.

    :param db: Database session.
    :param group: Group of the membership.
    :param member: Membership to remove.
    :param actor: Who removes them.
    """
    log_member_removed(db, group, member, actor)
    db.delete(member)
    db.flush()
