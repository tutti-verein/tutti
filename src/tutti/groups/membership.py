# SPDX-License-Identifier: AGPL-3.0-or-later
"""Membership in the app: taking a user in, leaving.

A user is created at the first login and then waits without any group. Who joins a group is
decided by the group: the board (``gruppe.verwalten``) or the app admin takes a signed-in user in
from the member page, with the roles they get. There are no invitation links and no join
requests, the IdP already decides who may log in at all. The functions flush but never commit,
the caller does.
"""

import uuid
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.config import Settings
from tutti.groups.role_admin import (
    LIST_SEPARATOR,
    ROLES_DETAIL,
    Actor,
    check_member_removal,
    lock_group,
    log_member_removed,
    log_membership_event,
)
from tutti.i18n import _
from tutti.models import AccountState, Group, GroupRole, Membership, QuotaMetric, User
from tutti.models.user import SERVICE_SUBJECT_PREFIX
from tutti.quotas.usage import ensure_room


class MemberAddError(Exception):
    """Taking a user in is not possible; the message is German and shown as it is."""

    def __init__(self, message: str) -> None:
        """Stores the message.

        :param message: Reason for the person who tried.
        """
        super().__init__(message)
        self.message = message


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


def users_without_membership(db: Session, group: Group) -> Sequence[User]:
    """Lists the signed-in users the group may take in, by name.

    These are users without any membership, who wait after their first login, and members of other
    groups of the same account. Members of groups of other accounts stay hidden, so the board learns
    nothing about another tenant. Service users of the MCP server are never offered.

    :param db: Database session.
    :param group: Group the users are not a member of.
    :return: Users in German sort order, the newest logins of equal names first.
    """
    members = select(Membership.user_id).where(Membership.group_id == group.id)
    anywhere = select(Membership.user_id)
    same_account = (
        select(Membership.user_id)
        .join(Group, Group.id == Membership.group_id)
        .where(Group.account_id == group.account_id)
    )
    return db.scalars(
        select(User)
        .where(User.id.not_in(members))
        .where(User.id.not_in(anywhere) | User.id.in_(same_account))
        .where(User.oidc_subject.not_like(f"{SERVICE_SUBJECT_PREFIX}%"))
        .order_by(User.display_name.collate("german"), User.created_at.desc())
    ).all()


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
    :raises MemberAddError: when the account takes no members (read-only), no role is given, a
        role belongs to another group or the user already is a member.
    :raises tutti.quotas.usage.QuotaExceededError: when the account is at its member limit.
    """
    if group.account.state != AccountState.ACTIVE:
        raise MemberAddError(_("Das Konto ist gesperrt, es nimmt keine Mitglieder auf."))
    if not roles:
        raise MemberAddError(_("Ein Mitglied braucht mindestens eine Rolle."))
    # A role sent twice would be stored twice and break the key of ``membership_roles``
    roles = list({role.id: role for role in roles}.values())
    if any(role.group_id != group.id for role in roles):
        raise MemberAddError(_("Unbekannte Rolle."))
    lock_group(db, group)
    exists = db.scalar(
        select(Membership.id).where(Membership.user_id == user.id, Membership.group_id == group.id)
    )
    if exists is not None:
        raise MemberAddError(_("{name} ist schon Mitglied.").format(name=user.display_name))
    ensure_member_room(db, settings, group, user.id)
    membership = Membership(user_id=user.id, group_id=group.id, roles=roles)
    db.add(membership)
    names = LIST_SEPARATOR.join(sorted(role.name for role in roles))
    # German like every detail of the log, the page translates it (role_admin.log_detail, #581)
    detail = ROLES_DETAIL.format(names=names)
    log_membership_event(db, group, actor, "member.add", user.display_name, detail)
    db.flush()
    return membership


def leave_group(db: Session, group: Group, membership: Membership) -> None:
    """Lets a member leave a group they joined in the app.

    :param db: Database session, the caller commits.
    :param group: Group to leave.
    :param membership: Own membership.
    :raises RoleError: when the member is the last owner.
    """
    lock_group(db, group)
    check_member_removal(db, group, membership)
    log_member_removed(db, group, membership, Actor.of(membership.user))
    db.delete(membership)
    db.flush()
