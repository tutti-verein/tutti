# SPDX-License-Identifier: AGPL-3.0-or-later
"""OIDC client and the mapping of identity provider claims to local users.

The IdP decides who may log in (``OIDC_REQUIRED_GROUPS``) and who is app admin
(``OIDC_ADMIN_GROUPS``), nothing else: memberships and roles are kept in the app. Groups come from
the claim of the provider (``groups``, app roles in ``roles`` for Entra), the same way for every
provider.
"""

import logging
import re
import time
from typing import Any

import httpx2
from authlib.integrations.base_client import OAuthError
from authlib.integrations.starlette_client import OAuth
from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.avatars import refresh_picture
from tutti.config import Settings
from tutti.models import OnboardingState, User
from tutti.models.base import utc_now
from tutti.models.user import SERVICE_SUBJECT_PREFIX

logger = logging.getLogger(__name__)

# Claims that may stand in for a missing "email" with OIDC_EMAIL_FROM_USERNAME, in this order
USERNAME_EMAIL_CLAIMS = ("preferred_username", "upn")
# Something before and after one "@" and a dot in the domain, no blanks; enough to tell a mail
# address from a plain login name, the IdP vouches for the rest
EMAIL_LIKE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
# Entra names guests by their home address mangled into a UPN of the tenant,
# e.g. "ada_example.org#EXT#@tenant.onmicrosoft.com": no mailbox to use
ENTRA_GUEST_MARK = "#EXT#"

# Timeout of every call of the login to the IdP; a slow IdP gives an error page, not a hang
LOGIN_TIMEOUT_SECONDS = 5.0
# Authlib keeps discovery and keys for the life of the process; read them again once a day (#143)
METADATA_TTL_SECONDS = 24 * 3600


def build_oauth(settings: Settings) -> OAuth:
    """Registers the identity provider as OAuth client ``idp`` with PKCE.

    :param settings: Settings with issuer, client id, client secret and the login scopes.
    :return: OAuth registry holding the client.
    """
    oauth = OAuth()
    oauth.register(
        name="idp",
        server_metadata_url=f"{settings.oidc_issuer.rstrip('/')}/.well-known/openid-configuration",
        client_id=settings.oidc_client_id,
        client_secret=settings.oidc_client_secret.get_secret_value(),
        client_kwargs={
            "scope": " ".join(settings.oidc_scopes),
            "code_challenge_method": "S256",
            "timeout": LOGIN_TIMEOUT_SECONDS,
        },
    )
    return oauth


def expire_old_metadata(client: Any, now: float | None = None) -> None:
    """Lets Authlib read discovery and signing keys again once they are a day old.

    Authlib loads the discovery document only while ``_loaded_at`` is missing and keeps the keys
    in ``server_metadata["jwks"]`` without expiry. Dropping both makes the next login fetch them
    again; the other values stay, Authlib only adds to them.

    :param client: Registered OAuth client of the identity provider.
    :param now: Current time, tests pass one.
    """
    metadata = client.server_metadata
    loaded_at = metadata.get("_loaded_at")
    if (
        isinstance(loaded_at, (int, float))
        and (now or time.time()) - loaded_at > METADATA_TTL_SECONDS
    ):
        metadata.pop("_loaded_at", None)
        metadata.pop("jwks", None)


class LoginNotAllowedError(Exception):
    """The identity is valid, but holds none of the groups in ``OIDC_REQUIRED_GROUPS``."""


async def read_claims(
    client: Any,
    token: dict[str, Any],
    *,
    groups_claim: str = "groups",
    want_picture: bool = False,
) -> dict[str, Any]:
    """Collects the claims of the login, asking the userinfo endpoint when the ID token lacks some.

    Only a missing groups claim is a reason to fail when the userinfo endpoint cannot be asked:
    logging in without it would take the admin flag away. Email and picture are
    optional: Entra and Authelia only put ``email`` into the ID token when it is set up, so the
    login goes on without them.

    :param client: Registered OAuth client of the identity provider.
    :param token: Token response of the login, including the parsed ID token.
    :param groups_claim: Claim with the groups or roles (``OIDC_GROUPS_CLAIM``).
    :param want_picture: Whether a missing ``picture`` claim is looked up at the userinfo endpoint.
    :return: Claims with ``sub`` and, if the IdP provides them, email, name, groups and picture.
    :raises OAuthError: When ``sub`` is missing, userinfo names another subject, or the groups
        claim is missing and userinfo cannot be asked.
    """
    id_token_claims = dict(token.get("userinfo") or {})
    if "sub" not in id_token_claims:
        raise OAuthError(error="missing_subject")
    if groups_claim not in id_token_claims:
        userinfo_claims = dict(await client.userinfo(token=token))
        if userinfo_claims.get("sub") != id_token_claims["sub"]:
            raise OAuthError(error="subject_mismatch")
        return {**userinfo_claims, **id_token_claims}

    wanted = {"email", "picture"} if want_picture else {"email"}
    if wanted <= id_token_claims.keys():
        return id_token_claims
    try:
        userinfo_claims = dict(await client.userinfo(token=token))
    except Exception as error:  # email and picture are optional, nothing here may stop the login
        # Authlib raises a KeyError when the IdP names no userinfo endpoint at all
        logger.info("Userinfo not available for email or picture: %r", error)
        return id_token_claims
    if userinfo_claims.get("sub") != id_token_claims["sub"]:
        return id_token_claims
    return {**userinfo_claims, **id_token_claims}


def read_groups(claims: dict[str, Any], claim: str = "groups") -> set[str]:
    """Reads the groups claim, tolerating a single string and ignoring other types.

    :param claims: Claims of the login.
    :param claim: Name of the claim with groups or roles (``OIDC_GROUPS_CLAIM``).
    :return: Group names, empty when the claim is missing or malformed.
    """
    # A missing claim counts as no groups, so that a broken IdP setup grants nothing
    groups = claims.get(claim)
    if isinstance(groups, str):
        return {groups}
    if not isinstance(groups, list):
        return set()
    return {group for group in groups if isinstance(group, str)}


def read_email(claims: dict[str, Any], settings: Settings) -> tuple[str | None, str | None]:
    """Picks the email address of a login and names the claim it came from.

    The ``email`` claim always wins. Only with ``OIDC_EMAIL_FROM_USERNAME`` and without it,
    ``preferred_username`` and then ``upn`` are taken, and only a value that looks like a mail
    address; plain login names and Entra guest names (``#EXT#``) are skipped.

    :param claims: Claims of the identity.
    :param settings: Settings with ``OIDC_EMAIL_FROM_USERNAME``.
    :return: The trimmed, lower-case address and the name of its claim, ``(None, None)`` without
        one.
    """
    names = ("email", *USERNAME_EMAIL_CLAIMS) if settings.oidc_email_from_username else ("email",)
    for name in names:
        value = claims.get(name)
        address = value.strip().lower() if isinstance(value, str) else ""
        if not address:
            continue
        if name == "email":
            return address, name
        if EMAIL_LIKE.fullmatch(address) and ENTRA_GUEST_MARK.lower() not in address:
            return address, name
    return None, None


def apply_claims(db: Session, claims: dict[str, Any], settings: Settings) -> User:
    """Creates or updates the user of a set of claims and sets the admin flag from the groups.

    Web login and API token share this code, so both grant exactly the same rights from the same
    claims. A user created here starts the onboarding (#534). The email address and its claim
    come from ``read_email``. Neither the picture nor the time of the login is touched here.

    :param db: Database session, the caller commits.
    :param claims: Claims of the identity, the subject claim of the provider is required
        (``sub``, ``oid`` for Entra).
    :param settings: Settings with the provider, the groups claim, the required and admin groups.
    :return: The user, flushed so memberships can refer to them.
    :raises LoginNotAllowedError: When the subject claim is missing or starts with
        ``SERVICE_SUBJECT_PREFIX`` (service users of the MCP server), or ``OIDC_REQUIRED_GROUPS``
        is set and the claims hold none of them nor an admin group; no user is created or
        changed then.
    """
    subject_claim = settings.subject_claim
    subject = claims.get(subject_claim)
    if not isinstance(subject, str) or not subject:
        # Entra leaves "oid" out without the profile scope; better no login than a second user
        logger.warning("Claims without the subject claim %r", subject_claim)
        raise LoginNotAllowedError
    if subject.startswith(SERVICE_SUBJECT_PREFIX):
        # Reserved for the service users of the MCP server; an identity provider that hands out
        # such a subject must not take over a client's user and its place in the history
        logger.warning("Login refused: subject with the reserved prefix %r", SERVICE_SUBJECT_PREFIX)
        raise LoginNotAllowedError
    email, email_claim = read_email(claims, settings)
    oidc_groups = read_groups(claims, settings.oidc_groups_claim)
    allowed = {*settings.oidc_required_groups, *settings.oidc_admin_groups}
    if settings.oidc_required_groups and oidc_groups.isdisjoint(allowed):
        raise LoginNotAllowedError

    user = db.scalar(select(User).where(User.oidc_subject == subject))
    if user is None:
        # A first login leads to the profile (#534); users from before start as "done"
        user = User(oidc_subject=subject, onboarding=OnboardingState.WELCOME)
        db.add(user)

    user.email = email
    user.email_claim = email_claim
    user.display_name = claims.get("name") or claims.get("preferred_username") or email or subject
    user.is_admin = not oidc_groups.isdisjoint(settings.oidc_admin_groups)
    db.flush()
    return user


def sign_in(
    db: Session,
    claims: dict[str, Any],
    settings: Settings,
    http_client: httpx2.Client | None = None,
    access_token: str | None = None,
) -> User:
    """Creates or updates the user of a login, with admin flag and picture.

    :param db: Database session, committed at the end.
    :param claims: Claims of the login, ``sub`` is required.
    :param settings: Settings with the OIDC admin groups and the picture setting.
    :param http_client: HTTP client for the profile picture, tests pass one with a fake transport.
    :param access_token: Access token of this login; only used for the Entra photo at Microsoft
        Graph (``OIDC_GRAPH_PHOTO``), neither stored nor logged.
    :return: The logged-in user.
    """
    user = apply_claims(db, claims, settings)
    user.last_login_at = utc_now()
    refresh_picture(user, claims.get("picture"), settings, http_client, access_token)
    # Modules bring their memberships up to date (#713); imported here, the registry imports auth
    from tutti.modules import run_login_hooks

    run_login_hooks(db, user)
    db.commit()
    return user
