# SPDX-License-Identifier: AGPL-3.0-or-later
"""Personal access links of the card index (#713): a way for a person to link their login.

The keeper of the card index (``mitglieder.bearbeiten``) creates a link for a record and hands it
to the person. The person opens ``/register/link/<token>``, signs in and confirms "Du bist <Name>,
Mitglied Nr. <n>?"; ``claim_link`` then links the login to the record (``user_link.attach_user``),
which also joins the groups of the person's areas.

The token is ``secrets.token_urlsafe(32)`` (256 bits). Only its SHA-256 hash is stored, so the
token exists in the clear once, in the answer of ``create_link``. A link is single use, valid for
``LINK_VALID_DAYS`` days and revocable; creating a new link revokes the open ones of the person.
Whoever holds a link that is unknown, expired, used or revoked gets the same answer
(``resolve_link`` returns ``None``), so a guess learns nothing. A claim that is refused (the login
belongs to another record, the record to another login) does not use the link up and names
nobody. When the record gives a role, making and using the link ask for the same right of whoever
makes it (``check_roles(later=True)``, #1263). Time comes from ``clock.now()``. Nothing here
commits; the caller owns the transaction.
"""

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import now as clock_now
from tutti.config import Settings
from tutti.db import lock_row
from tutti.groups.account_lock import stay_in_account
from tutti.groups.role_admin import Actor
from tutti.i18n import _
from tutti.models import RegisterAccessLink, RegisterPerson, User
from tutti.modules.mitglieder.access import account_scope
from tutti.modules.mitglieder.user_link import (
    UserLinkError,
    attach_user,
    check_own_login,
    check_roles,
    hold_link,
)

__all__ = [
    "LINK_VALID_DAYS",
    "claim_link",
    "create_link",
    "hash_token",
    "open_link",
    "person_of",
    "resolve_link",
    "revoke_link",
]

# How long a new link works; a setting per club may replace it later
LINK_VALID_DAYS = 14


def hash_token(token: str) -> str:
    """Hashes a token the way it is stored.

    :param token: The token from the link.
    :return: Hex SHA-256 of the token.
    """
    return hashlib.sha256(token.encode()).hexdigest()


def _is_open(link: RegisterAccessLink, at: datetime) -> bool:
    """Tells whether a link can still be used.

    :param link: The link.
    :param at: The moment to check at.
    :return: ``True`` when it is neither used, revoked nor expired.
    """
    return link.used_at is None and link.revoked_at is None and link.expires_at > at


def open_link(
    db: Session, person: RegisterPerson, at: datetime | None = None
) -> RegisterAccessLink | None:
    """Finds the link of a person that can still be used, to show its expiry on the page.

    The token cannot be recovered, only the fact and the date.

    :param db: Database session.
    :param person: The person.
    :param at: The moment, now (``clock.now()``) when left out.
    :return: The newest open link, ``None`` when there is none.
    """
    moment = at or clock_now()
    return db.scalar(
        select(RegisterAccessLink)
        .where(
            RegisterAccessLink.person_id == person.id,
            RegisterAccessLink.used_at.is_(None),
            RegisterAccessLink.revoked_at.is_(None),
            RegisterAccessLink.expires_at > moment,
        )
        .order_by(RegisterAccessLink.created_at.desc())
        .limit(1)
    )


def create_link(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    at: datetime | None = None,
) -> tuple[RegisterAccessLink, str]:
    """Creates an access link for a person and revokes their open ones.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request; the caller has checked ``mitglieder.bearbeiten``.
    :param person: The record, loaded with ``find_person``.
    :param at: The moment, now (``clock.now()``) when left out.
    :return: The link and the token in the clear; the token is not stored and cannot be shown
        again. The URL is ``/register/link/<token>`` on the public address of the instance.
    :raises UserLinkError: 403 when a function of the record gives a role the keeper may not hand
        out, also for an app admin whom only the token of an app names (#1263), 404
        for a record of another club, 409 when the record is linked to a login already (cut the
        link first).
    :raises ObjectDeletedError: when somebody deleted the record during the wait.
    """
    if person.account_id != account_scope(ctx):
        raise UserLinkError("", 404)
    # The record before the old links, like whoever uses one of them; before that the account, whose
    # deletion waits for the record while the new link refers to the account (#1227)
    stay_in_account(db, person.account_id)
    lock_row(db, person)
    if person.user_id is not None:
        raise UserLinkError(
            _("Diese Person ist schon mit einem Konto verknüpft."), 409, api_code="already_exists"
        )
    check_roles(db, person, ctx.user)
    # The same check as in ``claim_link``: nobody gets a link that is refused when it is used
    check_roles(
        db,
        person,
        ctx.user,
        _(
            "Diese Person hat eine Funktion, mit der eine Rolle verbunden ist. Dass du App-Admin "
            "bist, weiß Tutti gerade nur aus der Anmeldung in dieser App, deshalb würde der Link "
            "beim Einlösen abgelehnt. Bitte melde dich einmal im Browser bei Tutti an und erzeuge "
            "den Link dann noch einmal."
        ),
        later=True,
    )
    moment = at or clock_now()
    db.execute(
        update(RegisterAccessLink)
        .where(
            RegisterAccessLink.person_id == person.id,
            RegisterAccessLink.used_at.is_(None),
            RegisterAccessLink.revoked_at.is_(None),
        )
        .values(revoked_at=moment)
    )
    token = secrets.token_urlsafe(32)
    link = RegisterAccessLink(
        id=uuid.uuid4(),
        account_id=person.account_id,
        person_id=person.id,
        token_hash=hash_token(token),
        created_at=moment,
        created_by_id=ctx.user.id,
        expires_at=moment + timedelta(days=LINK_VALID_DAYS),
    )
    db.add(link)
    db.flush()
    return link, token


def revoke_link(
    db: Session, ctx: GroupContext, person: RegisterPerson, at: datetime | None = None
) -> int:
    """Revokes the open links of a person.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request; the caller has checked ``mitglieder.bearbeiten``.
    :param person: The record, loaded with ``find_person``.
    :param at: The moment, now (``clock.now()``) when left out.
    :return: How many links were revoked, ``0`` when none was open.
    :raises UserLinkError: 404 for a record of another club.
    """
    if person.account_id != account_scope(ctx):
        raise UserLinkError("", 404)
    result = db.execute(
        update(RegisterAccessLink)
        .where(
            RegisterAccessLink.person_id == person.id,
            RegisterAccessLink.used_at.is_(None),
            RegisterAccessLink.revoked_at.is_(None),
            RegisterAccessLink.expires_at > (at or clock_now()),
        )
        .values(revoked_at=at or clock_now())
    )
    db.flush()
    return result.rowcount or 0


def resolve_link(db: Session, token: str, at: datetime | None = None) -> RegisterAccessLink | None:
    """Finds the open link a token belongs to.

    Unknown, expired, used and revoked tokens all give ``None``, so the page answers them alike.

    :param db: Database session.
    :param token: The token from the URL.
    :param at: The moment, now (``clock.now()``) when left out.
    :return: The link, ``None`` when no open link has this token.
    """
    if not token or len(token) > 200:
        return None
    link = db.scalar(
        select(RegisterAccessLink).where(RegisterAccessLink.token_hash == hash_token(token))
    )
    if link is None or not _is_open(link, at or clock_now()):
        return None
    return link


def person_of(db: Session, link: RegisterAccessLink) -> RegisterPerson | None:
    """Loads the record a link belongs to, for the page that asks "Du bist …?".

    :param db: Database session.
    :param link: The link.
    :return: The person, ``None`` when the record was deleted (the link goes with it anyway).
    """
    return db.get(RegisterPerson, link.person_id)


def claim_link(
    db: Session,
    link: RegisterAccessLink,
    user: User,
    at: datetime | None = None,
    settings: Settings | None = None,
) -> RegisterPerson:
    """Links the login of a user to the record of an access link and uses the link up.

    The link is locked while it is checked, so two requests with the same link cannot both win.
    The refusals do not use the link up, so the person can try again with the right login. The
    texts name nobody; the page answers an invalid link with the same 404 page as an unknown one.

    :param db: Database session; flushed, not committed.
    :param link: A link found by ``resolve_link``.
    :param user: The user who is signed in and confirmed.
    :param at: The moment, now (``clock.now()``) when left out.
    :param settings: App settings for the member limit, the process settings when left out.
    :return: The record, now linked to the user (the sync of the memberships has run).
    :raises UserLinkError: 403 when the record gives a role whoever made the link may not hand out
        or when they claim it themselves and the record has bank data they may not see,
        404 when the link is no longer open (used by a request that was faster,
        revoked, expired), 422 for a service user, 409 when the user is linked to another record
        of the club or the record to another login, or the account is at its member limit.
    :raises ObjectDeletedError: when somebody deleted the record during the wait.
    """
    moment = at or clock_now()
    person = db.get(RegisterPerson, link.person_id)
    if person is None:
        raise UserLinkError("", 404)
    # The groups, the record, the link (#1213, #1227); the record as it is after the wait
    held = hold_link(db, person, user)
    lock_row(db, person)
    locked = db.scalar(
        select(RegisterAccessLink)
        .where(RegisterAccessLink.id == link.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None or not _is_open(locked, moment):
        raise UserLinkError("", 404)
    if person.user_id != user.id:
        # The record may have got a function with a role after the link was made (#1047)
        giver = db.get(User, locked.created_by_id) if locked.created_by_id else None
        check_roles(
            db,
            person,
            giver,
            _("Dieser Link reicht nicht mehr aus. Bitte lass dir vom Vorstand einen neuen geben."),
            later=True,
        )
        # Their own link is no way around the refusal of link_user (#1240)
        if locked.created_by_id == user.id:
            check_own_login(db, person, user)
    attach_user(db, person, user, Actor.of(user), settings=settings, held=held)
    locked.used_at = moment
    locked.used_by_id = user.id
    db.flush()
    return person
