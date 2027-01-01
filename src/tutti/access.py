# SPDX-License-Identifier: AGPL-3.0-or-later
"""The only place that decides who may do what.

Inside a group, rights are permissions (``noten.schreiben``, see ``tutti.permissions``). A
membership holds roles, each role grants permissions, and the permissions of all roles add up;
roles and their permissions live in the database. ``GroupContext.can`` is the question every
route and template asks. App admin comes from the OIDC admin groups and covers the whole app:
creating groups, the global instrument list, and every permission in every group, also without
a membership. Tutti runs as one instance per club, so the admin of the instance is the admin
of the club (on purpose: elsewhere an instance admin gets no rights inside a tenant).

Every route below /g/{slug} depends on GroupAccess, or on ``RequirePermission`` when it needs a
permission. App-wide routes live under /admin and depend on AdminUser; they never carry a group.

The JSON API under /api/v1 has its own entrances with the same rules: ApiUser reads only the
Bearer token (never the session cookie), ApiGroupAccess and ``RequireApiPermission`` mirror
GroupAccess and ``RequirePermission``. A missing or invalid token answers 401, a foreign group
404.
Objects named in a path are loaded through a dependency that filters by the group of this
context, so a foreign id fails with 404 before the route body runs.
"""

import json
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select, update

from tutti.api.idempotency import RepeatedRequestError, claim, content_digest, holds_key
from tutti.api.tokens import IdpUnavailableError, InvalidTokenError
from tutti.auth.oidc import LoginNotAllowedError, apply_claims
from tutti.auth.session import CurrentUser
from tutti.clock import today as local_today
from tutti.db import DbSession
from tutti.demo.tokens import is_demo_token
from tutti.demo.tokens import verify_token as verify_demo_token
from tutti.groups.roles import held_role_names
from tutti.history.actor import set_actor
from tutti.i18n import N_, _, _l
from tutti.models import (
    AccountState,
    Group,
    GroupSlugAlias,
    Membership,
    Role,
    RolePermission,
    User,
    membership_roles,
)
from tutti.permissions import GROUP_ADMIN, LOG_READ, ROLES_ADMIN
from tutti.ratelimit import client_address, enforce
from tutti.shared_state import SharedState

logger = logging.getLogger(__name__)

# Answer of the API while the IdP cannot be reached and a token needs it (#143)
IDP_UNAVAILABLE = N_(
    "Der Anmeldedienst ist gerade nicht erreichbar. Bitte versuche es gleich noch einmal."
)
# Seconds a client waits before it asks again, a little more than the pause of the verifier
API_RETRY_AFTER_SECONDS = 30


@dataclass(frozen=True)
class GroupContext:
    """Group of the current path together with the user and what their roles allow in it."""

    group: Group
    user: User
    membership: Membership
    permissions: frozenset[str]
    # False for an app admin who opens a group without being its member; the membership is then
    # a stand-in that is never stored (no instruments, no roles)
    is_member: bool = True
    # True for a call through the MCP server (an AI assistant acts for the member): the
    # permissions marked ``assistant_blocked`` in the catalog are missing from ``permissions``
    assistant: bool = False

    @property
    def role(self) -> Role:
        """Standard level of the member, for display; rights are decided by ``can``.

        :return: ``Role.EDITOR`` when the member holds the editor role, else ``Role.MEMBER``; an
            app admin without membership holds every right and counts as editor, as in ``/me``.
        """
        return self.membership.role if self.is_member else Role.EDITOR

    @property
    def role_names(self) -> list[str]:
        """Names of the roles the member holds, for display (``held_role_names``).

        Shown on the start page of the group; ``role`` only summarises the two levels and knows
        neither the board nor the module roles (#535).

        :return: Role names in display order; empty for an app admin without membership.
        """
        if not self.is_member:
            return []
        return held_role_names(self.membership.roles)

    def can(self, permission: str) -> bool:
        """Tells whether any role of the member grants a permission.

        :param permission: Key such as ``noten.schreiben``.
        :return: ``True`` when the permission is granted.
        """
        return permission in self.permissions


SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
# Lazy: other modules show it as a page text, ``errors`` turns it into a string for JSON
READ_ONLY_MESSAGE = _l("Das Konto dieser Gruppe ist nur lesbar.")
# Lifetime of cached permissions; a change of rights invalidates them at once anyway
RIGHTS_CACHE_SECONDS = 3600


def mark_seen(db: DbSession, membership: Membership, request: Request | None = None) -> None:
    """Remembers that the member used the group today, to the day.

    Only a date on the membership changes, once a day; what the member did is not recorded. A
    request with an ``Idempotency-Key`` leaves it to the next one: the commit would save the key
    before the change it stands for.

    :param db: Database session of the request.
    :param membership: Membership of the user in the group.
    :param request: Current request, if there is one.
    """
    if request is not None and holds_key(request):
        return
    today = local_today()
    if membership.last_seen_on != today:
        db.execute(
            update(Membership).where(Membership.id == membership.id).values(last_seen_on=today)
        )
        db.commit()


class GroupRenamedError(Exception):
    """Raised when a path names a former slug of a group the user may open (#830)."""

    def __init__(self, old_slug: str, new_slug: str) -> None:
        """Remembers both slugs; ``main.redirect_renamed_group`` builds the redirect.

        :param old_slug: Slug from the path.
        :param new_slug: Current slug of the group.
        """
        super().__init__(old_slug, new_slug)
        self.old_slug = old_slug
        self.new_slug = new_slug


def load_group_context(
    slug: str,
    user: User,
    db: DbSession,
    request: Request | None = None,
    *,
    write_allowed: bool = False,
    assistant: bool = False,
    again: bool = False,
) -> GroupContext:
    """Loads the group of the path and checks that the user is a member or the app admin.

    The state of the account of the group counts too: a group of an account marked for deletion
    does not exist for anybody, and in a read-only account every request that is not a plain
    read is turned away.

    :param slug: Slug of the group from the path.
    :param user: Authenticated user, from the session or from a token.
    :param db: Database session of the request.
    :param request: Current request, decides between reading and writing; without it nothing
        is checked for writing.
    :param write_allowed: Skip the write check for routes that must work in a read-only account,
        such as leaving the group.
    :param assistant: The call comes from an AI assistant through the MCP server: the permissions
        marked ``assistant_blocked`` are taken away, for the app admin too, so everything that asks
        ``ctx.can`` treats the member as one without them (#602).
    :param again: The request has loaded its context before and holds locks by now: nothing is
        committed.
    :return: Context with group, user, membership and permissions.
    :raises HTTPException: 404 when the group does not exist, the user is neither member nor app
        admin or the account is marked for deletion, 403 for writing in a read-only account.
    :raises GroupRenamedError: When the slug is a former one of a group the user may open.
    """
    # Read fresh: rights_version decides whether cached permissions still hold
    group = db.scalar(
        select(Group).where(Group.slug == slug).execution_options(populate_existing=True)
    )
    renamed = False
    if group is None:
        # A former slug (#830): only a user who may open the group learns where it went
        group = db.scalar(
            select(Group)
            .join(GroupSlugAlias, GroupSlugAlias.group_id == Group.id)
            .where(GroupSlugAlias.slug == slug)
            .execution_options(populate_existing=True)
        )
        renamed = group is not None
    if group is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)

    membership = db.scalar(
        select(Membership).where(Membership.user_id == user.id, Membership.group_id == group.id)
    )
    if membership is None and not user.is_admin:
        # Same answer as for an unknown slug: outsiders must not learn that a group exists
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    state = group.account.state
    if state == AccountState.DELETION:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    if renamed:
        # Same checks as above passed, so the redirect shows nothing an outsider could not see
        if request is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND)
        raise GroupRenamedError(slug, group.slug)
    if (
        state == AccountState.READ_ONLY
        and request is not None
        and not write_allowed
        and request.method not in SAFE_METHODS
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, READ_ONLY_MESSAGE)
    set_actor(db, user, group)
    if user.is_admin:
        # The admin of the instance holds every permission in every group
        granted = all_permission_keys()
        if membership is None:
            stand_in = Membership(user_id=user.id, group_id=group.id)
            return GroupContext(
                group, user, stand_in, _for_caller(granted, assistant), False, assistant
            )
        if not again:
            mark_seen(db, membership, request)
        return GroupContext(
            group, user, membership, _for_caller(granted, assistant), True, assistant
        )
    if membership is None:  # pragma: no cover - ruled out above, keeps the type checker sure
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    if not again:
        mark_seen(db, membership, request)
    shared = getattr(request.app.state, "shared", None) if request is not None else None
    granted = permissions_of(db, group, membership, shared)
    return GroupContext(group, user, membership, _for_caller(granted, assistant), True, assistant)


def context_again(request: Request, db: DbSession, ctx: GroupContext) -> GroupContext:
    """Loads the context of a request once more, for a check after waiting for a lock.

    What the caller may do can change while the request waits. Somebody whose right was taken away
    meanwhile is treated like in a request that comes a moment later (#1227, #1241).

    :param request: Current request.
    :param db: Database session of the request.
    :param ctx: Context from the beginning of the request.
    :return: The context as it is now; the caller of this function checks the permission again.
    :raises HTTPException: Like ``load_group_context``.
    """
    group = db.get(Group, ctx.group.id, populate_existing=True)
    if group is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    db.expire(group.account)
    return load_group_context(
        group.slug, ctx.user, db, request, assistant=ctx.assistant, again=True
    )


def may_in_group(
    db: DbSession,
    user: User,
    group: Group,
    permission: str,
    *,
    assistant: bool = False,
    later: bool = False,
) -> bool:
    """Tells whether a user has a permission in a group other than that of the request.

    Unlike ``load_group_context`` this only reads: looking at something there from another group is
    no visit, so the membership is not marked as used today.

    :param db: Database session of the request.
    :param user: The user.
    :param group: The other group.
    :param permission: Key of the permission.
    :param assistant: The call comes from an AI assistant, see ``load_group_context``.
    :param later: The right is needed again after this request (#1263). An app admin whom only the
        token of the request names (``User.decide_admin``) then counts by their roles.
    :return: Whether they have it; ``False`` for somebody who is no member there.
    """
    if group.account.state == AccountState.DELETION:
        return False
    if user.is_admin and (user.stored_admin or not later):
        return permission in _for_caller(all_permission_keys(), assistant)
    membership = db.scalar(
        select(Membership).where(Membership.user_id == user.id, Membership.group_id == group.id)
    )
    if membership is None:
        return False
    return permission in _for_caller(permissions_of(db, group, membership, None), assistant)


def _for_caller(granted: frozenset[str], assistant: bool) -> frozenset[str]:
    """Takes away what an AI assistant never holds (#602), the one place that decides it.

    :param granted: Permissions of the member.
    :param assistant: Whether the call comes through the MCP server.
    :return: ``granted``, without the permissions marked ``assistant_blocked`` for an assistant.
    """
    if not assistant:
        return granted
    # Imported here: the module registry imports this module
    from tutti.modules import all_permissions

    return granted - {p.key for p in all_permissions() if p.assistant_blocked}


def is_assistant_call() -> bool:
    """Tells whether the request comes through the MCP server, for routes without a group context.

    ``False`` in the app users reach. The MCP server replaces this dependency (``gateway.py``), so
    ``GET /me`` there lists the rights an assistant holds, without those marked
    ``assistant_blocked`` (#602). Nothing in a request can set it.

    :return: ``False``.
    """
    return False


def refuse_assistant(ctx: GroupContext, action: str) -> None:
    """Refuses what an AI assistant never does: closing minutes and sending mail (#602).

    Decision of the issue: closing, signing and reopening minutes and sending the agenda or the
    minutes to the committee stay with the member in Tutti itself, so what an assistant prepared is
    read by a person before it becomes final or leaves the house. The check sits in the API, so it
    holds for the tools of the MCP server and for ``call_api`` alike.

    :param ctx: Group context of the request.
    :param action: What was asked, as the message names it (``Das Abschließen des Protokolls``).
    :raises HTTPException: 403 with a message for a call through the MCP server.
    """
    refuse_assistant_call(ctx.assistant, action)


def assistant_refusal(action: str) -> str:
    """Words the refusal of what an AI assistant never does.

    The dry runs of the MCP tools say it before the API does (#1124).

    :param action: What was asked, as the message names it.
    :return: The message in the language of the request.
    """
    return _(
        "{action} ist über einen KI-Assistenten nicht möglich. Bitte direkt in Tutti erledigen."
    ).format(action=action)


def refuse_assistant_call(assistant: bool, action: str) -> None:
    """Does the same for a route without a group context, such as those of an account (#691).

    :param assistant: Whether the call comes through the MCP server (``is_assistant_call``).
    :param action: What was asked, as the message names it.
    :raises HTTPException: 403 with a message for a call through the MCP server.
    """
    if not assistant:
        return
    raise HTTPException(status.HTTP_403_FORBIDDEN, assistant_refusal(action))


def without_assistant_blocked(granted: Iterable[str]) -> list[str]:
    """Takes the permissions an assistant never holds out of a list, for ``GET /me``.

    :param granted: Permission keys.
    :return: The keys without those marked ``assistant_blocked``, sorted.
    """
    return sorted(_for_caller(frozenset(granted), True))


def all_permission_keys() -> frozenset[str]:
    """Lists every permission of the catalog, what the app admin holds in each group.

    :return: Keys of the core and of all modules.
    """
    # Imported here: the module registry imports this module
    from tutti.modules import all_permissions

    return frozenset(permission.key for permission in all_permissions())


def permissions_of(
    db: DbSession, group: Group, membership: Membership, shared: SharedState | None
) -> frozenset[str]:
    """Collects the permissions of a membership, from the shared cache when it is current.

    The cache key holds ``groups.rights_version``, which database triggers raise on every change
    of roles, their permissions or the roles of a membership. A changed right therefore never
    meets an old entry; old entries simply expire. The key also relies on membership ids never
    coming back: they are random UUIDs, so the nightly demo reset, which starts ``rights_version``
    anew, still meets no entry from before (#333).

    :param db: Database session.
    :param group: The group, read fresh in this request.
    :param membership: The membership.
    :param shared: Shared state (Valkey or process memory), ``None`` skips the cache.
    :return: Permission keys of all roles of the membership.
    """
    key = f"rights:{membership.id}:{group.rights_version}"
    cached = shared.get(key) if shared is not None else None
    if cached is not None:
        return frozenset(json.loads(cached))
    permissions = frozenset(
        db.scalars(
            select(RolePermission.permission)
            .join(membership_roles, membership_roles.c.role_id == RolePermission.role_id)
            .where(membership_roles.c.membership_id == membership.id)
        )
    )
    if shared is not None:
        shared.set(key, json.dumps(sorted(permissions)), RIGHTS_CACHE_SECONDS)
    return permissions


def get_group_context(
    request: Request, slug: str, user: CurrentUser, db: DbSession
) -> GroupContext:
    """Group context for a page: the user comes from the session.

    :param request: Current request.
    :param slug: Slug of the group from the path.
    :param user: Logged-in user.
    :param db: Database session of the request.
    :return: Context with group, user, membership and permissions.
    :raises HTTPException: 404 when the group does not exist or the user is no member, 403 for
        writing in a read-only account.
    """
    return load_group_context(slug, user, db, request)


def get_group_context_also_read_only(
    request: Request, slug: str, user: CurrentUser, db: DbSession
) -> GroupContext:
    """Group context that also lets writes through in a read-only account.

    :param request: Current request.
    :param slug: Slug of the group from the path.
    :param user: Logged-in user.
    :param db: Database session of the request.
    :return: Context with group, user, membership and permissions.
    :raises HTTPException: 404 when the group does not exist or the user is no member.
    """
    return load_group_context(slug, user, db, request, write_allowed=True)


GroupAccess = Annotated[GroupContext, Depends(get_group_context)]


def get_member_context(context: GroupAccess) -> GroupContext:
    """Group context for pages of the own membership (profile, instruments).

    :param context: Group context of the request.
    :return: The same context when the user is a member.
    :raises HTTPException: 404 for the app admin outside the group, who has no membership.
    """
    if not context.is_member:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return context


MemberAccess = Annotated[GroupContext, Depends(get_member_context)]
GroupAccessAlsoReadOnly = Annotated[GroupContext, Depends(get_group_context_also_read_only)]


class RequirePermission:
    """Dependency that lets a route through only for members whose roles grant a permission."""

    def __init__(self, permission: str) -> None:
        """Stores the permission a route requires.

        :param permission: Key such as ``noten.schreiben``.
        """
        self.permission = permission

    def __call__(self, context: GroupAccess) -> GroupContext:
        """Checks the permissions of the group context.

        :param context: Group context of the request.
        :return: The same context when the permission is granted.
        :raises HTTPException: 403 when it is not.
        """
        if not context.can(self.permission):
            raise HTTPException(status.HTTP_403_FORBIDDEN)
        return context


class RequireAnyPermission(RequirePermission):
    """Lets a route through for members holding one of several permissions.

    For a page with sections for different rights (#608, "Druckvorlagen"); the page shows each
    section only to its holders. ``permission`` is the first one, so the route sweep of the
    tests treats the route like one with that permission.
    """

    def __init__(self, *permissions: str) -> None:
        """Stores the permissions, any of which opens the route.

        :param permissions: Keys such as ``organisation.schichten``, at least one.
        """
        super().__init__(permissions[0])
        self.permissions = permissions

    def __call__(self, context: GroupAccess) -> GroupContext:
        """Checks the permissions of the group context.

        :param context: Group context of the request.
        :return: The same context when one of the permissions is granted.
        :raises HTTPException: 403 when none is.
        """
        if not any(context.can(each) for each in self.permissions):
            raise HTTPException(status.HTTP_403_FORBIDDEN)
        return context


def require_admin(user: CurrentUser) -> User:
    """Lets only app admins through, for routes outside of a group.

    :param user: Logged-in user.
    :return: The user when they are an app admin.
    :raises HTTPException: 403 for everyone else.
    """
    if not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN)
    return user


class RequireRight(RequirePermission):
    """Lets a route through for members for whom a check on the group context holds.

    For pages whose right is no single permission but a rule over several (#666: the statistics
    open for whoever may write in a module, the instruments follow the score archive). The
    permission handed over is the one a route sweep of the tests treats as the demand of the
    route; the check decides.
    """

    def __init__(self, permission: str, check: Callable[[GroupContext], bool]) -> None:
        """Stores the representative permission and the rule.

        :param permission: Key the route is known by, e.g. ``gruppe.verwalten``.
        :param check: Rule over the group context, ``True`` lets the request through.
        """
        super().__init__(permission)
        self.check = check

    def __call__(self, context: GroupAccess) -> GroupContext:
        """Applies the rule to the group context.

        :param context: Group context of the request.
        :return: The same context when the rule holds.
        :raises HTTPException: 403 when it does not.
        """
        if not self.check(context):
            raise HTTPException(status.HTTP_403_FORBIDDEN)
        return context


GroupAdminAccess = Annotated[GroupContext, Depends(RequirePermission(GROUP_ADMIN))]
RolesAdminAccess = Annotated[GroupContext, Depends(RequirePermission(ROLES_ADMIN))]
# The changes of all modules in one list (#1458)
ChangeLogAccess = Annotated[GroupContext, Depends(RequirePermission(LOG_READ))]
AdminUser = Annotated[User, Depends(require_admin)]


def bearer_challenge() -> dict[str, str]:
    """Header that tells API clients how to authenticate.

    :return: ``WWW-Authenticate`` header for 401 answers.
    """
    return {"WWW-Authenticate": "Bearer"}


def get_api_user(request: Request, db: DbSession) -> User:
    """Authenticates an API request by its Bearer token.

    Only the ``Authorization`` header counts, the session cookie is never looked at, so the API
    needs no CSRF protection. Groups and roles of the token go through the same code as the web
    login, rights come only from claims of the signed token. On a demo installation
    (``DEMO_MODE``) a token issued by ``/api/v1/demo/token`` is checked by ``tutti.demo.tokens``
    instead and names one of the fixed demo users.

    :param request: Current request.
    :param db: Database session of the request.
    :return: The user of the token, created on first use like at a web login.
    :raises HTTPException: 404 when the API is switched off (no ``OIDC_API_AUDIENCE``), 401 when
        the token is missing, malformed, forged, expired or meant for another audience, 429 when
        the user sent too many requests, 503 with ``Retry-After`` when the IdP is needed for the
        token and cannot be reached.
    """
    settings = request.app.state.settings
    if not settings.oidc_api_audience:
        raise HTTPException(status.HTTP_404_NOT_FOUND)

    scheme, _sep, token = request.headers.get("authorization", "").partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, _("Anmeldung erforderlich."), bearer_challenge()
        )

    if settings.demo_mode and is_demo_token(token):
        return demo_api_user(request, db, token)

    verifier = request.app.state.token_verifier
    try:
        claims = verifier.verify(token)
        # Counted per user before the userinfo call, so a runaway client costs the IdP nothing
        enforce(request, "api", str(claims["sub"]))
        claims = verifier.with_identity_claims(token, claims)
    except InvalidTokenError as error:
        logger.info("API token refused: %s", error)
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, _("Token ungültig."), bearer_challenge()
        ) from error
    except IdpUnavailableError as error:
        # Not the token's fault: a 401 would make the app throw away a valid token (#143)
        logger.warning("API token not checked, the IdP cannot be reached: %s", error)
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            _(IDP_UNAVAILABLE),
            {"Retry-After": str(API_RETRY_AFTER_SECONDS)},
        ) from error

    try:
        user = apply_claims(db, claims, settings)
    except LoginNotAllowedError as error:
        logger.info("API token refused, none of the required groups")
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, _("Token ungültig."), bearer_challenge()
        ) from error
    db.commit()
    return user


def demo_api_user(request: Request, db: DbSession, token: str) -> User:
    """Authenticates an API request of the demo by a token from ``POST /api/v1/demo/token``.

    The demo users exist since the last reset; a token issued before it names a user that was
    created again under the same subject, so it keeps working until it expires.

    :param request: Current request.
    :param db: Database session of the request.
    :param token: The Bearer token, its header names HS256.
    :return: The demo user.
    :raises HTTPException: 401 for a token that does not pass or a user that does not exist or
        is an app admin, 429 when the visitor sent too many requests.
    """
    try:
        claims = verify_demo_token(request.app.state.settings, token)
    except InvalidTokenError as error:
        logger.info("Demo token refused: %s", error)
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, _("Token ungültig."), bearer_challenge()
        ) from error
    # All visitors share four subjects; counting per address keeps one of them from locking out
    # the others, the reviewers of the app stores among them
    enforce(request, "api", f"{claims['sub']}@{client_address(request)}")
    user = db.scalar(select(User).where(User.oidc_subject == claims["sub"]))
    if user is None or user.is_admin:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, _("Token ungültig."), bearer_challenge())
    return user


def get_api_caller(
    request: Request,
    user: Annotated[User, Depends(get_api_user)],
    db: DbSession,
    content: Annotated[str | None, Depends(content_digest)],
) -> User:
    """Hands on the user of an API request, and carries a repeated request out only once (#1061).

    A writing request with an ``Idempotency-Key`` that was carried out before ends here with its
    first answer. A user who has left the group since then does not get to see it.

    :param request: Current request.
    :param user: User of the Bearer token.
    :param db: Database session of the request.
    :param content: Hash of the content when the request carries a key.
    :return: The same user.
    :raises RepeatedRequestError: When the request was carried out before.
    :raises HTTPException: 422 or 409 as ``idempotency.claim``, 404 for a group that is no longer
        open to the user.
    """
    if content is None:
        return user
    try:
        claim(request, db, user, content)
    except RepeatedRequestError:
        slug = request.path_params.get("slug")
        if slug is not None:
            load_group_context(slug, user, db, request, write_allowed=True)
        raise
    return user


ApiUser = Annotated[User, Depends(get_api_caller)]


def require_api_admin(user: ApiUser) -> User:
    """Lets only app admins through, for API routes outside of a group.

    :param user: User of the Bearer token.
    :return: The user when they are an app admin.
    :raises HTTPException: 403 for everyone else, like ``require_admin`` of the web interface.
    """
    if not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN)
    return user


ApiAdminUser = Annotated[User, Depends(require_api_admin)]


def get_api_group_context(
    request: Request, slug: str, user: ApiUser, db: DbSession
) -> GroupContext:
    """Group context for an API route: the user comes from the Bearer token.

    :param request: Current request.
    :param slug: Slug of the group from the path.
    :param user: User of the token.
    :param db: Database session of the request.
    :return: Context with group, user, membership and permissions.
    :raises HTTPException: 404 when the group does not exist or the user is no member.
    """
    return load_group_context(slug, user, db, request)


ApiGroupAccess = Annotated[GroupContext, Depends(get_api_group_context)]


def get_api_group_context_also_read_only(
    request: Request, slug: str, user: ApiUser, db: DbSession
) -> GroupContext:
    """Group context of an API route that must also work in a read-only account (#919).

    Leaving a group is allowed there, like on the web (``get_group_context_also_read_only``). The
    MCP gateway overrides this dependency like ``get_api_group_context``.

    :param request: Current request.
    :param slug: Slug of the group from the path.
    :param user: User of the token.
    :param db: Database session of the request.
    :return: Context with group, user, membership and permissions.
    :raises HTTPException: 404 when the group does not exist or the user is no member.
    """
    return load_group_context(slug, user, db, request, write_allowed=True)


ApiGroupAccessAlsoReadOnly = Annotated[GroupContext, Depends(get_api_group_context_also_read_only)]


def get_api_member_context(context: ApiGroupAccess) -> GroupContext:
    """Group context of a real member for API routes that change the own membership (#672).

    Runs before the body is read. An app admin looking into a group has no membership and so no
    layout of their own; like ``get_member_context`` this answers 404.

    :param context: Group context of the Bearer token's user.
    :return: The same context when the user is a member.
    :raises HTTPException: 404 for the app admin without membership.
    """
    if not context.is_member:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return context


ApiMemberAccess = Annotated[GroupContext, Depends(get_api_member_context)]


class RequireApiPermission(RequirePermission):
    """Like ``RequirePermission`` for API routes, the group context comes from the token."""

    def __call__(self, context: ApiGroupAccess) -> GroupContext:  # type: ignore[override]
        """Checks the permissions of the group context.

        :param context: Group context of the API request.
        :return: The same context when the permission is granted.
        :raises HTTPException: 403 when it is not.
        """
        if not context.can(self.permission):
            raise HTTPException(status.HTTP_403_FORBIDDEN)
        return context


class RequireAnyApiPermission(RequireApiPermission):
    """Like ``RequireAnyPermission`` for API routes, the group context comes from the token."""

    def __init__(self, *permissions: str) -> None:
        """Stores the permissions, any of which opens the route.

        :param permissions: Keys such as ``buchhaltung.buchen``, at least one.
        """
        super().__init__(permissions[0])
        self.permissions = permissions

    def __call__(self, context: ApiGroupAccess) -> GroupContext:  # type: ignore[override]
        """Checks the permissions of the group context.

        :param context: Group context of the API request.
        :return: The same context when one of the permissions is granted.
        :raises HTTPException: 403 when none is.
        """
        if not any(context.can(each) for each in self.permissions):
            raise HTTPException(status.HTTP_403_FORBIDDEN)
        return context


class RequireApiRight(RequireApiPermission):
    """Like ``RequireRight`` for API routes, the group context comes from the token."""

    def __init__(self, permission: str, check: Callable[[GroupContext], bool]) -> None:
        """Stores the representative permission and the rule.

        :param permission: Key the route is known by, e.g. ``gruppe.verwalten``.
        :param check: Rule over the group context, ``True`` lets the request through.
        """
        super().__init__(permission)
        self.check = check

    def __call__(self, context: ApiGroupAccess) -> GroupContext:  # type: ignore[override]
        """Applies the rule to the group context.

        :param context: Group context of the API request.
        :return: The same context when the rule holds.
        :raises HTTPException: 403 when it does not.
        """
        if not self.check(context):
            raise HTTPException(status.HTTP_403_FORBIDDEN)
        return context


ApiRolesAdminAccess = Annotated[GroupContext, Depends(RequireApiPermission(ROLES_ADMIN))]
ApiChangeLogAccess = Annotated[GroupContext, Depends(RequireApiPermission(LOG_READ))]
ApiGroupAdminAccess = Annotated[GroupContext, Depends(RequireApiPermission(GROUP_ADMIN))]
