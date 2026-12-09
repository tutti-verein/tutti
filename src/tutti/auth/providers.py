# SPDX-License-Identifier: AGPL-3.0-or-later
"""Presets and start checks for the OIDC providers an installation can use (``OIDC_PROVIDER``).

Every installation serves one club and logs in at exactly one provider. All supported providers
speak plain OIDC, so there is a single code path; a preset only fills the defaults that differ
(scopes, the claim that carries groups or roles, the claim that identifies a user, whether the
userinfo endpoint can complete an API token) and names the mistakes that would open or break the
login. Values set explicitly in the environment always win over the preset. Besides Entra, the
presets cover the common self-hosted providers: PocketID, Authentik and Authelia.
"""

import logging
import re
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

# Redirect URI of the native apps, the same for every installation (own scheme for native apps,
# RFC 8252 section 7.1; decision in #257). Operators register exactly this value at their
# provider, /api/v1/server names it for the apps.
APP_REDIRECT_URI = "tutti://oauth"

# Delegated Microsoft Graph permission that lets the login read the own profile photo (#611); only
# requested with OIDC_PROVIDER=entra and OIDC_GRAPH_PHOTO.
GRAPH_PHOTO_SCOPE = "User.Read"

ProviderName = Literal["pocketid", "authentik", "authelia", "entra", "generic"]

# The tenant of an Entra issuer is always its GUID: the discovery document names the issuer that
# way, and tokens are compared with OIDC_ISSUER literally. "common", "organizations", "consumers"
# or "{tenantid}" would also let accounts of every tenant in.
ENTRA_ISSUER = re.compile(
    r"https://login\.microsoftonline\.(com|us)/"
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}/v2\.0"
)
# Authentik names one issuer per application, with a trailing slash that tokens carry as well.
# The discovery document lives below it, so the global issuer mode (issuer = host root) cannot be
# used: Tutti derives the discovery address from the issuer.
AUTHENTIK_ISSUER = re.compile(r"https?://[^/]+(/[^/]+)*/application/o/[^/]+/")


@dataclass(frozen=True)
class ProviderPreset:
    """Defaults of one provider.

    :param scopes: Scopes of the web login when ``OIDC_SCOPES`` is empty.
    :param groups_claim: Claim with groups or roles when ``OIDC_GROUPS_CLAIM`` is empty.
    :param api_userinfo: Whether the userinfo endpoint accepts an access token of the API, so it
        can complete claims the token lacks.
    :param subject_claim: Claim that identifies the user, the same in ID and access tokens.
    """

    scopes: tuple[str, ...]
    groups_claim: str
    api_userinfo: bool
    subject_claim: str = "sub"


PRESETS: dict[str, ProviderPreset] = {
    "pocketid": ProviderPreset(("openid", "profile", "email", "groups"), "groups", True),
    "generic": ProviderPreset(("openid", "profile", "email", "groups"), "groups", True),
    # Authentik has no "groups" scope: the default "profile" mapping puts the group names into
    # the "groups" claim
    "authentik": ProviderPreset(("openid", "profile", "email"), "groups", True),
    # Authelia keeps groups and email out of the ID token by default; read_claims fetches them
    # from the userinfo endpoint, which also accepts the access tokens of the API
    "authelia": ProviderPreset(("openid", "profile", "email", "groups"), "groups", True),
    # Entra puts group object ids into "groups" and drops the claim above about 200 groups, so
    # rights come from app roles ("roles"). A bare "groups" scope would be read as a Graph
    # permission, and the userinfo endpoint lives at Graph, which refuses tokens of other APIs.
    # Its "sub" is pairwise per application, so web login and native app would see two different
    # users; "oid" is the same immutable object id of the user in every token of the tenant.
    "entra": ProviderPreset(("openid", "profile", "email"), "roles", False, "oid"),
}


def preset_for(provider: str) -> ProviderPreset:
    """Returns the preset of a provider.

    :param provider: Value of ``OIDC_PROVIDER``.
    :return: The preset; unknown names never get here because the setting is a literal.
    """
    return PRESETS[provider]


def check_issuer(provider: str, issuer: str, name: str = "OIDC_ISSUER") -> None:
    """Refuses an issuer that would let foreign accounts in or never match the tokens.

    :param provider: Value of ``OIDC_PROVIDER``.
    :param issuer: Value of ``OIDC_ISSUER`` or ``OIDC_API_ISSUER``.
    :param name: Name of the variable, for the message.
    :raises ValueError: For Entra when the issuer is not the v2.0 issuer of one tenant, written
        with its GUID and without a trailing slash; for Authentik when it is not the issuer of
        one application, ending with a slash.
    """
    if provider == "entra" and not ENTRA_ISSUER.fullmatch(issuer):
        raise ValueError(
            f"{name} must be the v2.0 issuer of one Entra tenant with its GUID, "
            "https://login.microsoftonline.com/<tenant-id>/v2.0 without a trailing slash; "
            "common, organizations, consumers and {tenantid} would let accounts of every "
            "tenant log in"
        )
    if provider == "authentik" and not AUTHENTIK_ISSUER.fullmatch(issuer):
        raise ValueError(
            f"{name} must be the issuer of one Authentik application, "
            "https://<host>/application/o/<slug>/ with the trailing slash "
            "(issuer mode: per provider)"
        )


def check_scopes(provider: str, scopes: list[str]) -> None:
    """Refuses login scopes that would take the userinfo endpoint away from the web login.

    :param provider: Value of ``OIDC_PROVIDER``.
    :param scopes: Value of ``OIDC_SCOPES`` as given, before defaults.
    :raises ValueError: For Entra when a scope of an own API is among the login scopes; the
        access token of the login would then no longer be valid at Graph's userinfo endpoint.
    """
    if provider == "entra" and any(scope.startswith(("api://", "https://")) for scope in scopes):
        raise ValueError(
            "With Entra OIDC_SCOPES must not name an API scope; it belongs in OIDC_API_SCOPES"
        )


def check_api(provider: str, audience: str, api_scopes: list[str]) -> None:
    """Refuses an API setup whose access tokens could never be accepted.

    :param provider: Value of ``OIDC_PROVIDER``.
    :param audience: Value of ``OIDC_API_AUDIENCE``, empty when the API is off.
    :param api_scopes: Value of ``OIDC_API_SCOPES`` as given, before defaults.
    :raises ValueError: When the API is on and the provider cannot issue tokens for it.
    """
    if not audience:
        return
    names_api = any(scope.startswith(("api://", "https://")) for scope in api_scopes)
    if provider == "entra" and not names_api:
        raise ValueError(
            "With Entra the native app needs a scope of the exposed API in OIDC_API_SCOPES, "
            "e.g. api://<client-id>/access_as_user; otherwise Entra issues tokens for Graph"
        )


# Providers whose clients only accept http and https redirect URIs, so the native apps, which
# return to APP_REDIRECT_URI, cannot log in there.
NO_APP_LOGIN: frozenset[str] = frozenset({"authelia"})


def apps_can_log_in(provider: str) -> bool:
    """Tells whether the native apps can log in at this provider.

    The apps return to ``APP_REDIRECT_URI``, an own scheme. Authelia only allows http and https
    redirect URIs and so cannot log them in. The start warning and the app setup (profile page,
    ``/app``) both ask here, so they never disagree.

    :param provider: Value of ``OIDC_PROVIDER``.
    :return: ``False`` for providers in ``NO_APP_LOGIN``, otherwise ``True``.
    """
    return provider not in NO_APP_LOGIN


def warn_about_app_login(provider: str, audience: str) -> None:
    """Warns when the API is on but the provider cannot log in the native apps.

    Only a warning: other clients of the API and the web login still work. Called from the
    lifespan of the app, where the logging is set up.

    :param provider: Value of ``OIDC_PROVIDER``.
    :param audience: Value of ``OIDC_API_AUDIENCE``, empty when the API is off.
    """
    if audience and not apps_can_log_in(provider):
        logger.warning(
            "Authelia allows only http and https redirect URIs, the native apps return to "
            "%s and cannot log in with it; the web login is not affected",
            APP_REDIRECT_URI,
        )


def check_api_issuer(provider: str, issuer: str, api_issuer: str) -> None:
    """Refuses a separate API issuer where it would let a foreign source grant rights.

    Users are known by their subject alone, so an API issuer of another tenant or another
    provider could hand out the rights of anyone. Only Authentik needs a second issuer, one per
    application, and that one lives on the host of the login.

    :param provider: Value of ``OIDC_PROVIDER``.
    :param issuer: Value of ``OIDC_ISSUER``.
    :param api_issuer: Value of ``OIDC_API_ISSUER``, empty when the API uses ``OIDC_ISSUER``.
    :raises ValueError: When the API issuer differs from the login issuer for another provider
        than Authentik, or names another host or is no application issuer with Authentik.
    """
    if not api_issuer or api_issuer == issuer:
        return
    if provider != "authentik":
        raise ValueError(
            "OIDC_API_ISSUER may only differ from OIDC_ISSUER with Authentik, "
            "where the native app is an application of its own"
        )
    check_issuer(provider, api_issuer, "OIDC_API_ISSUER")
    if urlsplit(api_issuer).netloc != urlsplit(issuer).netloc:
        raise ValueError("OIDC_API_ISSUER must be an application on the host of OIDC_ISSUER")
