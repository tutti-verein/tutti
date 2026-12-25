# SPDX-License-Identifier: AGPL-3.0-or-later
"""Linking a record of the card index to a login (#713): by hand and as the core of the access link.

A record (``RegisterPerson``) is linked to a login when ``user_id`` is set; a record has at most one
login, and a login has at most one record in a club. Linking never happens by itself: the keeper of
the card index (``mitglieder.bearbeiten``) picks a login from the list of candidates, or the person
confirms an access link (``access_links.py``, which ends in ``attach_user``). Linking writes an
event to the history of the person and an entry to the audit log of a group, and starts the sync of
the memberships (``membership_sync.py``): the login joins the groups whose area the person belongs
to. Unlinking removes the register memberships of the login and leaves the ones made by hand.

"Meine Daten" shows a login the bank data of its record, so whoever may not see bank data cannot
link their own login to a record that has some (``check_own_login``, #1240).

The refusals never name another person or login: the page that shows them may be seen by somebody
who is not allowed to learn who is who. Nothing here commits; the caller owns the transaction.
"""

import uuid

from fastapi import status
from sqlalchemy import ColumnElement, Select, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tutti.access import GroupContext, refuse_assistant
from tutti.clock import today
from tutti.config import Settings
from tutti.db import lock_row
from tutti.erasure import forget_tie
from tutti.groups.accounts import accounts_visible
from tutti.groups.role_admin import Actor, log_membership_event
from tutti.history.service import record_event
from tutti.i18n import _
from tutti.models import (
    Account,
    Group,
    GroupRole,
    Membership,
    RegisterFunctionPeriod,
    RegisterPerson,
    RegisterValue,
    User,
)
from tutti.models.user import SERVICE_SUBJECT_PREFIX
from tutti.modules.mitglieder.access import (
    account_scope,
    may_give_role,
    may_manage_fees,
    register_groups,
)
from tutti.modules.mitglieder.fees import get_bank
from tutti.modules.mitglieder.history import PERSON_KIND, WRONG_LINK
from tutti.modules.mitglieder.membership_sync import (
    SyncResult,
    lock_groups_of_people,
    sync_person,
    sync_user,
)
from tutti.modules.mitglieder.moving import group_of_club

__all__ = [
    "LINK_ACTION",
    "MAX_CANDIDATES",
    "UNLINK_ACTION",
    "UserLinkError",
    "attach_user",
    "candidate_users",
    "check_own_login",
    "check_roles",
    "detach_user",
    "hold_link",
    "link_user",
    "refuse_assistant_with_role",
    "unlink_user",
    "waiting_hidden",
]

# Actions of the audit log (``role_admin.ACTION_LABELS``)
LINK_ACTION = "register.link"
UNLINK_ACTION = "register.unlink"
# Candidates one request lists at most
MAX_CANDIDATES = 50
MAX_QUERY = 100


class UserLinkError(ValueError):
    """Linking or unlinking is refused; the message is German and meant for the user."""

    def __init__(
        self, message: str, status: int, field: str | None = None, *, api_code: str = ""
    ) -> None:
        """Stores the message and the HTTP status the API answers with.

        :param message: Reason, without the name of another person or login.
        :param status: ``403`` (the record gives a role or has bank data the user may
            not see), ``404`` (unknown person, user or link), ``409`` (already linked, nothing to
            unlink) or ``422`` (a user who cannot be linked).
        :param field: Field of the request the message belongs to, ``None`` when it is about none.
        :param api_code: Code for an app (``api/errors.py``), empty for the one of the status.
        """
        super().__init__(message)
        self.message = message
        self.status = status
        self.field = field
        self.api_code = api_code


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


def waiting_hidden(db: Session, ctx: GroupContext) -> bool:
    """Tells whether users who wait without a group stay hidden from whoever asks (#1125).

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: ``True`` in an installation with several accounts, except for the app admin.
    """
    return accounts_visible(db) and not ctx.user.is_admin


def _offered(db: Session, ctx: GroupContext) -> ColumnElement[bool]:
    """Builds the condition for the logins the keeper of a club may know of.

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: Members of the groups of the club and, unless hidden, everybody without a group.
    """
    offered = User.id.in_(_members_of_club(account_scope(ctx)))
    if waiting_hidden(db, ctx):
        return offered
    return offered | User.id.not_in(select(Membership.user_id))


def candidate_users(
    db: Session, ctx: GroupContext, query: str = "", limit: int = MAX_CANDIDATES
) -> list[User]:
    """Lists the logins a record of the club may be linked to, searched by display name only.

    These are users without a record in this club who are no service users, and who belong to a
    group of this club or to no group at all (they wait after their first login). The latter only
    in an installation with one account or for the app admin: with several accounts nobody knows
    which club they wait for (#1125), and the access link brings them in. Users of other clubs stay
    hidden, so the keeper learns nothing about another tenant. Suggestions only: nobody is linked
    by name or e-mail address automatically.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param query: Part of the name to search for, empty for all (never the e-mail address).
    :param limit: How many users to list at most (``MAX_CANDIDATES``).
    :return: Users in German sort order, newest first for equal names.
    """
    linked = select(RegisterPerson.user_id).where(
        RegisterPerson.account_id == account_scope(ctx), RegisterPerson.user_id.is_not(None)
    )
    statement = (
        select(User)
        .where(User.id.not_in(linked), _offered(db, ctx))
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
    :return: ``group``, the group that takes over when it has just moved away, or the first group of
        the club with the module on; ``None`` if there is none.
    """
    if group is not None:
        # The audit entry names the login, it goes where the event of the person goes (#1100)
        return group_of_club(db, account_id, group)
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
    wrong_link: bool = False,
) -> None:
    """Writes the history event of the person and the audit entry of the group.

    :param db: Database session.
    :param person: The person.
    :param user: The login that was linked or unlinked.
    :param actor: Who did it.
    :param group: The group to write to, ``None`` writes nothing.
    :param linked: ``True`` for linking, ``False`` for unlinking.
    :param wrong_link: Whether the link that is cut was a mistake (``detach_user``).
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
        data={
            "login": [not linked, linked],
            **({WRONG_LINK: [False, True]} if wrong_link else {}),
        },
    )
    log_membership_event(
        db,
        group,
        actor,
        LINK_ACTION if linked else UNLINK_ACTION,
        user.display_name,
        {WRONG_LINK: True} if wrong_link else None,
    )


def hold_link(db: Session, person: RegisterPerson, user: User | None = None) -> set[uuid.UUID]:
    """Locks what changes when a login is linked or cut, before anything else (#1213).

    First the loans of the login, then the groups it is in or about to join: the loans and the
    helper cards of its memberships note whose they are (``tutti.erasure.on_lost_tie``).

    :param db: Database session, the locks hold until the commit.
    :param person: The record.
    :param user: The login it is about to be linked to, ``None`` to cut the one it has.
    :return: The locked groups, for ``attach_user`` and ``detach_user``.
    """
    return lock_groups_of_people(
        db,
        person.account_id,
        [person.id],
        user_ids=[user.id] if user is not None else (),
        all_groups=True,
    )


def attach_user(
    db: Session,
    person: RegisterPerson,
    user: User,
    actor: Actor,
    group: Group | None = None,
    settings: Settings | None = None,
    held: set[uuid.UUID] | None = None,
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
    :param held: The groups locked already (``hold_link``), locked here when left out.
    :return: What the sync of the memberships did.
    :raises UserLinkError: 422 for a service user, 409 when the record has another login or the
        login has another record in the club
        (the text names nobody) or when the member limit of the account keeps the login out of a
        group (the caller rolls back).
    """
    if user.oidc_subject.startswith(SERVICE_SUBJECT_PREFIX):
        raise UserLinkError(_("Dieses Konto lässt sich nicht verknüpfen."), 422, "user_id")
    if held is None:
        held = hold_link(db, person, user)
    # Locked so two requests that link the same record at once queue up and the second one loses
    lock_row(db, person)
    if person.user_id == user.id:
        return SyncResult()
    if person.user_id is not None:
        raise UserLinkError(
            _("Diese Person ist schon mit einem Konto verknüpft."), 409, api_code="already_exists"
        )
    other = db.scalar(
        select(RegisterPerson.id).where(
            RegisterPerson.account_id == person.account_id, RegisterPerson.user_id == user.id
        )
    )
    if other is not None:
        raise UserLinkError(
            _("Dieses Konto ist schon mit einer anderen Person verknüpft."),
            409,
            "user_id",
            api_code="already_exists",
        )
    person.user_id = user.id
    try:
        # A savepoint: a second request that linked the same login a moment ago loses cleanly
        with db.begin_nested():
            db.flush()
    except IntegrityError as error:
        db.refresh(person)
        raise UserLinkError(
            _("Dieses Konto ist schon mit einer anderen Person verknüpft."),
            409,
            "user_id",
            api_code="already_exists",
        ) from error
    _record(db, person, user, actor, _log_group(db, person.account_id, group), linked=True)
    result = sync_person(db, person, actor=actor, settings=settings, held=held)
    if result.skipped:
        raise UserLinkError(
            _("Das Konto hat die Höchstzahl an Mitgliedern erreicht."),
            status.HTTP_409_CONFLICT,
            api_code="limit_reached",
        )
    return result


def detach_user(
    db: Session,
    person: RegisterPerson,
    actor: Actor,
    group: Group | None = None,
    held: set[uuid.UUID] | None = None,
    *,
    wrong_link: bool = False,
) -> SyncResult:
    """Cuts the link of a record to its login and removes the register memberships of the login.

    Memberships the board made by hand stay. The record keeps all its data. Loans and helper cards
    of all these memberships note the record (``tutti.erasure.on_lost_tie``).

    :param db: Database session; flushed, not committed.
    :param person: The record.
    :param actor: Who unlinks (named in the audit log).
    :param group: Group of the request for history and audit log, the first register group of the
        club when ``None``.
    :param held: The groups locked already, with the loans before them (``hold_link``), locked here
        when left out.
    :param wrong_link: The login never was this person: its loans and helper cards do not note
        the record.
    :return: What the sync did (``ended`` counts the memberships removed).
    :raises UserLinkError: 409 when the record has no login.
    """
    if held is None:
        held = hold_link(db, person)
        if held:
            db.expire(person)
    if person.user_id is None:
        raise UserLinkError(_("Diese Person ist mit keinem Konto verknüpft."), 409)
    user = db.get(User, person.user_id)
    # Sync as if the record had no login: nothing wanted, so every register membership goes
    person.user_id = None
    db.flush()
    result = SyncResult()
    if user is not None:
        if wrong_link:
            # Before the sync: the memberships it ends lead to nobody any more
            forget_tie(db, person.account_id, user.id)
        result = sync_user(db, db.get(Account, person.account_id), user, actor=actor, held=held)
        _record(
            db,
            person,
            user,
            actor,
            _log_group(db, person.account_id, group),
            linked=False,
            wrong_link=wrong_link,
        )
    db.flush()
    return result


def _roles_of_functions(db: Session, person: RegisterPerson) -> list[GroupRole]:
    """Lists the roles a linked login has or will get through the functions of a record.

    :param db: Database session.
    :param person: The record.
    :return: The roles of the functions that run or begin later.
    """
    return list(
        db.scalars(
            select(GroupRole)
            .join(RegisterValue, RegisterValue.role_id == GroupRole.id)
            .join(RegisterFunctionPeriod, RegisterFunctionPeriod.value_id == RegisterValue.id)
            .where(
                RegisterFunctionPeriod.person_id == person.id,
                RegisterFunctionPeriod.valid_to.is_(None)
                | (RegisterFunctionPeriod.valid_to >= today()),
            )
            .distinct()
        )
    )


def check_roles(
    db: Session,
    person: RegisterPerson,
    giver: User | None,
    message: str | None = None,
    *,
    later: bool = False,
) -> None:
    """Refuses a link that would hand a login a role its giver may not hand out (#1047).

    Whoever links a login decides who gets the rights of the record.

    :param db: Database session.
    :param person: The record.
    :param giver: Who picked the login or made the access link, ``None`` when they are gone.
    :param message: Text for whoever asked, the one for the keeper when left out.
    :param later: The right has to hold beyond this request, as for an access link that somebody
        uses days later (#1263).
    :raises UserLinkError: 403 when a function of the record gives such a role.
    """
    roles = _roles_of_functions(db, person)
    if any(giver is None or not may_give_role(db, giver, role, later=later) for role in roles):
        raise UserLinkError(
            message
            or _(
                "Diese Person hat eine Funktion, mit der eine Rolle verbunden ist. Verbinden oder "
                "einen Zugangslink erzeugen darf hier nur, wer Rollen und Rechte verwalten darf."
            ),
            status.HTTP_403_FORBIDDEN,
        )


def check_own_login(db: Session, person: RegisterPerson, user: User) -> None:
    """Refuses to let somebody link themselves to a record whose bank data they may not see (#1240).

    Called when a user links their own login or claims an access link they made. Bank data stored
    after linking are no reason to cut the link; the history of the person names the linking.

    :param db: Database session.
    :param person: The record, not linked to this login yet.
    :param user: The user, who is also the login to link.
    :raises UserLinkError: 403 when bank data are stored and the user lacks
        ``mitglieder.beitraege``.
    """
    if get_bank(db, person) is None or may_manage_fees(db, user, person.account_id):
        return
    raise UserLinkError(
        _(
            "Zu dieser Person sind Bankdaten gespeichert. Dein eigenes Konto darfst du nur mit ihr "
            "verbinden, wenn du auch Beiträge verwalten darfst. Bitte jemand anderen, der die "
            "Mitgliederkartei führt, dich zu verbinden."
        ),
        status.HTTP_403_FORBIDDEN,
    )


def refuse_assistant_with_role(db: Session, ctx: GroupContext, person: RegisterPerson) -> None:
    """Keeps an assistant from giving or taking roles by linking a login (#1048).

    :param db: Database session.
    :param ctx: Group context of the request.
    :param person: The record.
    :raises HTTPException: 403 for a call through the MCP server when a function of the record
        that runs or begins later points at a role.
    """
    if ctx.assistant and _roles_of_functions(db, person):
        refuse_assistant(ctx, _("Das Verbinden einer Person, deren Funktion eine Rolle vergibt,"))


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
    no service user, nobody of another club or who may wait for one); the user joins the groups of
    the person's areas.
    Linking the login the record already has changes nothing.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request; the caller has checked the permission.
    :param person: The record, loaded with ``find_person``.
    :param user_id: The login that was picked.
    :param settings: App settings for the member limit, the process settings when left out.
    :return: What the sync of the memberships did.
    :raises UserLinkError: 403 for a record whose function gives a role the keeper may not hand
        out and for the keeper's own login when the record has bank data they may not see, 404
        for a record or login of another club or an unknown login, 422 for a service user, 409
        when the record or the login is linked already or the account is at its member limit.
    :raises ObjectDeletedError: when somebody else deleted the record during the wait.
    """
    _own_person(ctx, person)
    # The login of the record itself is on its sheet, also when it belongs to no group
    known = _offered(db, ctx) | (User.id == person.user_id)
    user = db.scalar(select(User).where(User.id == user_id, known))
    if user is None:
        raise UserLinkError("", 404)
    held = hold_link(db, person, user)
    # Read again: the login may have been cut during the wait, and this gives it back (#1227)
    lock_row(db, person)
    if person.user_id != user.id:
        if db.scalar(select(User.id).where(User.id == user_id, _offered(db, ctx))) is None:
            raise UserLinkError("", 404)
        refuse_assistant_with_role(db, ctx, person)
        check_roles(db, person, ctx.user)
        if user.id == ctx.user.id:
            check_own_login(db, person, user)
    return attach_user(db, person, user, Actor.of(ctx.user), ctx.group, settings, held)


def unlink_user(
    db: Session, ctx: GroupContext, person: RegisterPerson, *, wrong_link: bool = False
) -> SyncResult:
    """Cuts the link of a record to its login by hand (``mitglieder.bearbeiten``).

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request; the caller has checked the permission.
    :param person: The record, loaded with ``find_person``.
    :param wrong_link: Whether the login never was this person (``detach_user``).
    :return: What the sync of the memberships did; ``ended`` counts the register memberships
        removed, memberships made by hand stay.
    :raises UserLinkError: 404 for a record of another club, 409 when it has no login.
    """
    _own_person(ctx, person)
    if person.user_id is not None:
        refuse_assistant_with_role(db, ctx, person)
    return detach_user(db, person, Actor.of(ctx.user), ctx.group, wrong_link=wrong_link)
