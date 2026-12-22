# SPDX-License-Identifier: AGPL-3.0-or-later
"""Linking a record of the card index to a login (#713): by hand and as the core of the access link.

A record (``RegisterPerson``) is linked to a login when ``user_id`` is set; a record has at most one
login, and a login has at most one record in a club. Linking never happens by itself: the keeper of
the card index (``mitglieder.bearbeiten``) picks a login from the list of candidates, or the person
confirms an access link (``access_links.py``, which ends in ``attach_user``). Linking writes an
event to the history of the person and an entry to the audit log of a group, and starts the sync of
the memberships (``membership_sync.py``): the login joins the groups whose area the person belongs
to. Unlinking removes the register memberships of the login and leaves the ones made by hand.

The refusals never name another person or login: the page that shows them may be seen by somebody
who is not allowed to learn who is who. Nothing here commits; the caller owns the transaction.
"""

import uuid

from fastapi import status
from sqlalchemy import Select, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.config import Settings
from tutti.groups.role_admin import Actor, log_membership_event
from tutti.history.service import record_event
from tutti.i18n import _
from tutti.models import Account, Group, Membership, RegisterPerson, User
from tutti.models.user import SERVICE_SUBJECT_PREFIX
from tutti.modules.mitglieder.access import account_scope, register_groups
from tutti.modules.mitglieder.history import PERSON_KIND
from tutti.modules.mitglieder.membership_sync import SyncResult, sync_person, sync_user

__all__ = [
    "LINK_ACTION",
    "MAX_CANDIDATES",
    "UNLINK_ACTION",
    "UserLinkError",
    "attach_user",
    "candidate_users",
    "detach_user",
    "link_user",
    "unlink_user",
]

# Actions of the audit log (``role_admin.ACTION_LABELS``)
LINK_ACTION = "register.link"
UNLINK_ACTION = "register.unlink"
# Candidates one request lists at most
MAX_CANDIDATES = 50
MAX_QUERY = 100


class UserLinkError(ValueError):
    """Linking or unlinking is refused; the message is German and meant for the user."""

    def __init__(self, message: str, status: int) -> None:
        """Stores the message and the HTTP status the API answers with.

        :param message: Reason, without the name of another person or login.
        :param status: ``404`` (unknown person, user or link), ``409`` (already linked, nothing to
            unlink) or ``422`` (a user who cannot be linked).
        """
        super().__init__(message)
        self.message = message
        self.status = status


def _members_of_club(account_id: uuid.UUID) -> Select[tuple[uuid.UUID]]:
    """Builds the query for the ids of users who belong to a group of the club.

    :param account_id: The club.
    :return: Select of user ids.
    """
    return (
        select(Membership.user_id)
        .join(Group, Group.id == Membership.group_id)
        .where(Group.account_id == account_id)
    )


def candidate_users(
    db: Session, account_id: uuid.UUID, query: str = "", limit: int = MAX_CANDIDATES
) -> list[User]:
    """Lists the logins a record of the club may be linked to, searched by display name only.

    These are users without a record in this club who are no service users, and who either belong
    to no group at all (they wait after their first login) or to a group of this club; users of
    other clubs stay hidden, so the keeper learns nothing about another tenant. Suggestions only:
    nobody is linked by name or e-mail address automatically.

    :param db: Database session.
    :param account_id: The club.
    :param query: Part of the name to search for, empty for all (never the e-mail address).
    :param limit: How many users to list at most (``MAX_CANDIDATES``).
    :return: Users in German sort order, newest first for equal names.
    """
    linked = select(RegisterPerson.user_id).where(
        RegisterPerson.account_id == account_id, RegisterPerson.user_id.is_not(None)
    )
    statement = (
        select(User)
        .where(User.id.not_in(linked))
        .where(
            User.id.not_in(select(Membership.user_id)) | User.id.in_(_members_of_club(account_id))
        )
        .where(User.oidc_subject.not_like(f"{SERVICE_SUBJECT_PREFIX}%"))
    )
    search = query.strip()[:MAX_QUERY]
    if search:
        # The name only: matching the e-mail address would let a search confirm an address
        statement = statement.where(User.display_name.icontains(search, autoescape=True))
    return list(
        db.scalars(
            statement.order_by(
                User.display_name.collate("german"), User.created_at.desc(), User.id.desc()
            ).limit(max(1, min(limit, MAX_CANDIDATES)))
        )
    )


def _log_group(db: Session, account_id: uuid.UUID, group: Group | None) -> Group | None:
    """Picks the group the history event and the audit entry of a link are written to.

    :param db: Database session.
    :param account_id: The club.
    :param group: The group of the request, ``None`` without one (the person confirmed a link).
    :return: ``group`` or the first group of the club with the module on; ``None`` if there is none.
    """
    if group is not None:
        return group
    groups = register_groups(db, account_id)
    return groups[0] if groups else None


def _record(
    db: Session,
    person: RegisterPerson,
    user: User,
    actor: Actor,
    group: Group | None,
    *,
    linked: bool,
) -> None:
    """Writes the history event of the person and the audit entry of the group.

    :param db: Database session.
    :param person: The person.
    :param user: The login that was linked or unlinked.
    :param actor: Who did it.
    :param group: The group to write to, ``None`` writes nothing.
    :param linked: ``True`` for linking, ``False`` for unlinking.
    """
    if group is None:
        return
    # The history shows only that a login exists, never whose it is
    record_event(
        db,
        group_id=group.id,
        kind=PERSON_KIND,
        object_id=person.id,
        event="updated",
        data={"login": [not linked, linked]},
    )
    log_membership_event(
        db, group, actor, LINK_ACTION if linked else UNLINK_ACTION, user.display_name
    )


def attach_user(
    db: Session,
    person: RegisterPerson,
    user: User,
    actor: Actor,
    group: Group | None = None,
    settings: Settings | None = None,
) -> SyncResult:
    """Links a record to a login and starts the sync; the one place that sets ``user_id``.

    Used for both ways of linking, by hand (``link_user``) and by access link
    (``access_links.claim_link``). A record already linked to this very login stays as it is.

    :param db: Database session; flushed, not committed.
    :param person: The record, of the same club as the user's candidates.
    :param user: The login.
    :param actor: Who links (named in the audit log).
    :param group: Group of the request for history and audit log, the first register group of the
        club when ``None``.
    :param settings: App settings for the member limit, the process settings when left out.
    :return: What the sync of the memberships did.
    :raises UserLinkError: 422 for a service user, 409 when the record has another login or the
        login has another record in the club
        (the text names nobody) or when the member limit of the account keeps the login out of a
        group (the caller rolls back).
    """
    if user.oidc_subject.startswith(SERVICE_SUBJECT_PREFIX):
        raise UserLinkError(_("Dieses Konto lässt sich nicht verknüpfen."), 422)
    # Locked so two requests that link the same record at once queue up and the second one loses
    db.flush()
    db.refresh(person, with_for_update=True)
    if person.user_id == user.id:
        return SyncResult()
    if person.user_id is not None:
        raise UserLinkError(_("Diese Person ist schon mit einem Konto verknüpft."), 409)
    other = db.scalar(
        select(RegisterPerson.id).where(
            RegisterPerson.account_id == person.account_id, RegisterPerson.user_id == user.id
        )
    )
    if other is not None:
        raise UserLinkError(_("Dieses Konto ist schon mit einer anderen Person verknüpft."), 409)
    person.user_id = user.id
    try:
        # A savepoint: a second request that linked the same login a moment ago loses cleanly
        with db.begin_nested():
            db.flush()
    except IntegrityError as error:
        db.refresh(person)
        raise UserLinkError(
            _("Dieses Konto ist schon mit einer anderen Person verknüpft."), 409
        ) from error
    _record(db, person, user, actor, _log_group(db, person.account_id, group), linked=True)
    result = sync_person(db, person, actor=actor, settings=settings)
    if result.skipped:
        raise UserLinkError(
            _("Das Konto hat die Höchstzahl an Mitgliedern erreicht."), status.HTTP_409_CONFLICT
        )
    return result


def detach_user(
    db: Session,
    person: RegisterPerson,
    actor: Actor,
    group: Group | None = None,
) -> SyncResult:
    """Cuts the link of a record to its login and removes the register memberships of the login.

    Memberships the board made by hand stay. The record keeps all its data.

    :param db: Database session; flushed, not committed.
    :param person: The record.
    :param actor: Who unlinks (named in the audit log).
    :param group: Group of the request for history and audit log, the first register group of the
        club when ``None``.
    :return: What the sync did (``ended`` counts the memberships removed).
    :raises UserLinkError: 409 when the record has no login.
    """
    if person.user_id is None:
        raise UserLinkError(_("Diese Person ist mit keinem Konto verknüpft."), 409)
    user = db.get(User, person.user_id)
    # Sync as if the record had no login: nothing wanted, so every register membership goes
    person.user_id = None
    db.flush()
    result = SyncResult()
    if user is not None:
        result = sync_user(db, db.get(Account, person.account_id), user, actor=actor)
        _record(db, person, user, actor, _log_group(db, person.account_id, group), linked=False)
    db.flush()
    return result


def _own_person(ctx: GroupContext, person: RegisterPerson) -> None:
    """Checks that the record belongs to the club of the request.

    :param ctx: Group context of the request.
    :param person: The record.
    :raises UserLinkError: 404 for a record of another club.
    """
    if person.account_id != account_scope(ctx):
        raise UserLinkError("", 404)


def link_user(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    user_id: uuid.UUID,
    settings: Settings | None = None,
) -> SyncResult:
    """Links a record to a login the keeper of the card index picked (``mitglieder.bearbeiten``).

    The login must be one the keeper may see (``candidate_users`` without the filter for records:
    no service user, no user of another club); the user joins the groups of the person's areas.
    Linking the login the record already has changes nothing.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request; the caller has checked the permission.
    :param person: The record, loaded with ``find_person``.
    :param user_id: The login that was picked.
    :param settings: App settings for the member limit, the process settings when left out.
    :return: What the sync of the memberships did.
    :raises UserLinkError: 404 for a record or login of another club or an unknown login, 422 for
        a service user, 409 when the record or the login is linked already or the account is at
        its member limit.
    """
    _own_person(ctx, person)
    user = db.scalar(
        select(User).where(
            User.id == user_id,
            User.id.not_in(select(Membership.user_id))
            | User.id.in_(_members_of_club(person.account_id)),
        )
    )
    if user is None:
        raise UserLinkError("", 404)
    return attach_user(db, person, user, Actor.of(ctx.user), ctx.group, settings)


def unlink_user(db: Session, ctx: GroupContext, person: RegisterPerson) -> SyncResult:
    """Cuts the link of a record to its login by hand (``mitglieder.bearbeiten``).

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request; the caller has checked the permission.
    :param person: The record, loaded with ``find_person``.
    :return: What the sync of the memberships did; ``ended`` counts the register memberships
        removed, memberships made by hand stay.
    :raises UserLinkError: 404 for a record of another club, 409 when it has no login.
    """
    _own_person(ctx, person)
    return detach_user(db, person, Actor.of(ctx.user), ctx.group)
