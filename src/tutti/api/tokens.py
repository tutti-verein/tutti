# SPDX-License-Identifier: AGPL-3.0-or-later
"""Verification of OIDC access tokens for the API.

The native app is a public OIDC client (authorization code with PKCE) and sends its access token
as ``Authorization: Bearer``. The token is a JWT signed by the IdP: signature (keys from the JWKS
of the issuer), ``iss``, ``aud`` and ``exp`` are checked here. Groups come from the claim named in
``OIDC_GROUPS_CLAIM`` (``groups``, ``roles`` for Entra); when the token lacks it, the userinfo
endpoint is asked once per token and the answer is cached for a short time, so a changed group
arrives within a minute. Entra's userinfo endpoint belongs to Graph and refuses tokens of other
APIs, so there the token has to carry the claims itself.

Load and outages of the IdP (#143): discovery and keys are cached with an expiry and shared
between the instances over Valkey (``SharedState``), so the number of calls to the IdP does not
grow with the number of instances. When the IdP cannot be reached, the last keys keep working, so
valid tokens go on until they expire; only a token that needs the IdP right now (no keys yet,
groups only in userinfo) fails, with ``IdpUnavailableError`` (503), never as an invalid token.
After a failed call the IdP gets a short rest (``IDP_BACKOFF_SECONDS``) instead of one slow call
per request.

Nothing here decides rights. The claims go through the same code as the web login
(``tutti.auth.oidc.apply_claims``) and ``access.py`` does the rest.
"""

import base64
import hashlib
import json
import logging
import threading
import time
from http.cookiejar import DefaultCookiePolicy
from typing import Any

import httpx2
from joserfc import jwt
from joserfc.errors import JoseError
from joserfc.jwk import KeySet

from tutti.auth.oidc import PartialClaims
from tutti.config import Settings
from tutti.observability import count_idp_call
from tutti.shared_state import SharedState

logger = logging.getLogger(__name__)

# Discovery rarely changes; read again once a day
DISCOVERY_TTL_SECONDS = 24 * 3600
JWKS_TTL_SECONDS = 3600
# An unknown key id may mean the IdP rotated its keys, but must not let anybody hammer the IdP
JWKS_RETRY_SECONDS = 60
USERINFO_TTL_SECONDS = 60
# How long keys stay in use when they cannot be refreshed. Long enough to bridge an outage of the
# IdP, short enough that a key the IdP withdrew does not live on for long (#143)
STALE_KEYS_MAX_SECONDS = 24 * 3600
# How long the shared copies of discovery and keys are kept. Longer than their TTL on purpose:
# an instance that starts while the IdP is down still finds the last keys and can check tokens.
SHARED_KEEP_SECONDS = STALE_KEYS_MAX_SECONDS
# Pause after a failed call to the IdP, so an outage costs one timeout per pause, not per request
IDP_BACKOFF_SECONDS = 10
# Answers that say the IdP is busy or down, not that the token is wrong
UNAVAILABLE_STATUSES = frozenset({408, 429})
# The only answers of userinfo that mean "this token gets no claims here" and may be cached
REFUSED_STATUSES = frozenset({401, 403})
# Keys of the shared state; the values carry the time of the fetch next to the document
DISCOVERY_KEY = "oidc:discovery"
JWKS_KEY = "oidc:jwks"
HTTP_TIMEOUT_SECONDS = 5.0
ALLOWED_ALGORITHMS = ["RS256", "RS384", "RS512", "ES256", "ES384", "PS256", "EdDSA"]
# Issuer of Entra access tokens in version 1, which never matches the v2.0 issuer of the login
ENTRA_V1_ISSUER = "https://sts.windows.net/"


def _header_of(token: str) -> dict[str, Any] | None:
    """Reads the header of a compact JWT without trusting anything in it.

    :param token: Compact JWT.
    :return: The header, or ``None`` when it is missing or malformed.
    """
    try:
        header = json.loads(base64.urlsafe_b64decode(token.split(".")[0] + "=="))
    except (ValueError, IndexError):
        return None
    return header if isinstance(header, dict) else None


def _key_id_of(token: str) -> str | None:
    """Reads the ``kid`` from the header of a compact JWT without trusting anything else.

    :param token: Compact JWT.
    :return: The key id, or ``None`` when the header is missing, malformed or has none.
    """
    kid = (_header_of(token) or {}).get("kid")
    return kid if isinstance(kid, str) else None


def _knows(keys: KeySet, key_id: str | None) -> bool:
    """Tells whether a key set holds the key a token names.

    :param keys: Key set of the issuer.
    :param key_id: ``kid`` of the token header, ``None`` matches any set.
    :return: True when the key is there or the token names none.
    """
    return key_id is None or any(key.get("kid") == key_id for key in keys.as_dict()["keys"])


class InvalidTokenError(Exception):
    """The token cannot be used; the message is for the log, the client only learns 401."""


class IdpUnavailableError(Exception):
    """The IdP could not be asked, so the token can be neither accepted nor refused (503)."""


class TokenVerifier:
    """Checks access tokens against one issuer and caches its keys and userinfo answers."""

    def __init__(
        self,
        settings: Settings,
        client: httpx2.Client | None = None,
        shared: SharedState | None = None,
    ) -> None:
        """Remembers the settings; nothing is fetched before the first token.

        :param settings: Settings with issuer and audience.
        :param client: HTTP client for discovery, JWKS and userinfo, tests pass a fake transport.
        :param shared: State shared with the other instances (Valkey); discovery, keys and
            userinfo answers one instance fetched serve the others too. ``None`` keeps them in
            this process.
        """
        self.settings = settings
        self.client = client or httpx2.Client(timeout=HTTP_TIMEOUT_SECONDS)
        # One client serves all members: a cookie the IdP sets for one must not go out with the
        # requests of the next (#1379)
        self.client.cookies.jar.set_policy(DefaultCookiePolicy(allowed_domains=()))
        self.shared = shared
        self._lock = threading.Lock()
        self._metadata: dict[str, Any] | None = None
        self._metadata_fetched_at = 0.0
        self._keys: KeySet | None = None
        # Wall clock time of the fetch, so copies from other instances keep their real age
        self._keys_fetched_at = 0.0
        self._resting_until = 0.0
        self._userinfo: dict[str, tuple[float, dict[str, Any]]] = {}

    def _failed(self, purpose: str, outcome: str = "error") -> None:
        """Counts a failed call to the IdP and lets it rest for ``IDP_BACKOFF_SECONDS``.

        :param purpose: ``discovery``, ``jwks`` or ``userinfo``, the label of the metric.
        :param outcome: ``error`` or ``timeout``.
        """
        count_idp_call("api", purpose, outcome)
        self._resting_until = time.monotonic() + IDP_BACKOFF_SECONDS

    def _get(self, url: str, purpose: str, **kwargs: Any) -> httpx2.Response:
        """Calls the IdP and rests after it could not be reached.

        :param url: Address at the IdP.
        :param purpose: ``discovery``, ``jwks`` or ``userinfo``, the label of the metric.
        :param kwargs: Further arguments for the HTTP client (headers).
        :return: The response; other answers with status 4xx are returned, the caller decides
            and counts.
        :raises IdpUnavailableError: When the IdP rests after a failure, cannot be reached, times
            out or answers with a server error, 408 or 429.
        """
        if time.monotonic() < self._resting_until:
            count_idp_call("api", purpose, "skipped")
            raise IdpUnavailableError(f"{purpose}: the IdP rests after a failure")
        try:
            response = self.client.get(url, **kwargs)
            if response.status_code >= 500 or response.status_code in UNAVAILABLE_STATUSES:
                response.raise_for_status()
        except httpx2.HTTPError as error:
            timeout = isinstance(error, httpx2.TimeoutException)
            self._failed(purpose, "timeout" if timeout else "error")
            raise IdpUnavailableError(f"{purpose} failed: {error!r}") from error
        return response

    def _fetch_json(self, url: str, purpose: str) -> Any:
        """Fetches a document of the IdP (discovery, JWKS); any failure lets the IdP rest.

        :param url: Address at the IdP.
        :param purpose: ``discovery`` or ``jwks``.
        :return: The parsed JSON document.
        :raises IdpUnavailableError: When the IdP cannot be reached or answers with anything but
            JSON and status 2xx (a proxy's error page, a 404 during maintenance).
        """
        response = self._get(url, purpose)
        try:
            response.raise_for_status()
            document = response.json()
        except (httpx2.HTTPError, ValueError) as error:
            self._failed(purpose)
            raise IdpUnavailableError(f"{purpose} failed: {error!r}") from error
        return document

    def _read_shared(self, key: str) -> tuple[float, Any] | None:
        """Reads a document another instance stored with the time it was fetched.

        :param key: ``DISCOVERY_KEY`` or ``JWKS_KEY``.
        :return: Time of the fetch and the document, ``None`` without shared state or entry.
        """
        if self.shared is None:
            return None
        stored = self.shared.get(key)
        if stored is None:
            return None
        try:
            entry = json.loads(stored)
            # Never younger than now, so an instance whose clock runs ahead cannot stretch the TTL
            return min(float(entry["fetched_at"]), time.time()), entry["document"]
        except (ValueError, KeyError, TypeError):
            return None

    def _write_shared(self, key: str, fetched_at: float, document: Any) -> None:
        """Stores a fetched document for the other instances.

        :param key: ``DISCOVERY_KEY`` or ``JWKS_KEY``.
        :param fetched_at: Wall clock time of the fetch.
        :param document: The JSON document of the IdP.
        """
        if self.shared is not None:
            entry = json.dumps({"fetched_at": fetched_at, "document": document})
            self.shared.set(key, entry, SHARED_KEEP_SECONDS)

    def discovery(self) -> dict[str, Any]:
        """Returns the discovery document, read again once ``DISCOVERY_TTL_SECONDS`` passed.

        An instance takes a younger copy from the shared state first. When the IdP cannot be
        reached, the last document stays in use.

        :return: Metadata with ``jwks_uri`` and, if offered, ``userinfo_endpoint`` and
            ``token_endpoint``.
        :raises IdpUnavailableError: When there is no document yet and the IdP cannot be reached.
        """
        now = time.time()
        if self._metadata is not None and now - self._metadata_fetched_at < DISCOVERY_TTL_SECONDS:
            return self._metadata
        shared = self._read_shared(DISCOVERY_KEY)
        if (
            shared is not None
            and isinstance(shared[1], dict)
            and shared[0] > self._metadata_fetched_at
        ):
            self._metadata_fetched_at, self._metadata = shared
            if now - self._metadata_fetched_at < DISCOVERY_TTL_SECONDS:
                return self._metadata
        url = f"{self.settings.api_issuer.rstrip('/')}/.well-known/openid-configuration"
        try:
            metadata = self._fetch_json(url, "discovery")
            if not isinstance(metadata, dict) or "jwks_uri" not in metadata:
                self._failed("discovery")
                raise IdpUnavailableError("no jwks_uri in the discovery document")
        except IdpUnavailableError as error:
            if self._metadata is not None:
                logger.warning("Discovery failed, the last document stays in use: %r", error)
                return self._metadata
            raise IdpUnavailableError(f"discovery failed: {error!r}") from error
        count_idp_call("api", "discovery", "ok")
        self._metadata, self._metadata_fetched_at = metadata, now
        self._write_shared(DISCOVERY_KEY, now, metadata)
        return metadata

    def _key_set(self, key_id: str | None) -> KeySet:
        """Returns the signing keys, fetching them again when old or the key id is unknown.

        Only one thread asks the IdP at a time. While it does, the others take the last keys if
        those know the token's key, instead of waiting up to the timeout for a slow IdP.

        :param key_id: ``kid`` of the token header.
        :return: Key set of the issuer.
        :raises IdpUnavailableError: When the IdP cannot be reached and no usable key signed the
            token.
        """
        now = time.time()
        keys = self._keys
        if keys is not None and _knows(keys, key_id):
            age = now - self._keys_fetched_at
            if age < JWKS_TTL_SECONDS:
                return keys
            # Another thread asks the IdP already: the last keys answer without waiting
            blocking = age >= STALE_KEYS_MAX_SECONDS
            if not self._lock.acquire(blocking=blocking):
                return keys
        else:
            self._lock.acquire()
        try:
            return self._refresh_keys(key_id)
        finally:
            self._lock.release()

    def _refresh_keys(self, key_id: str | None) -> KeySet:
        """Brings the keys up to date; the caller holds the lock.

        Order: the keys of this process, a younger copy of another instance, then the IdP. An
        unknown key id asks the IdP at most every ``JWKS_RETRY_SECONDS``. When the IdP cannot be
        reached, keys that know the token's key stay in use for up to ``STALE_KEYS_MAX_SECONDS``
        (also an old shared copy after a restart), so valid tokens go on working.

        :param key_id: ``kid`` of the token header.
        :return: Key set of the issuer.
        :raises IdpUnavailableError: When the IdP cannot be reached and no usable key signed the
            token.
        """
        now = time.time()
        fresh = self._keys is not None and now - self._keys_fetched_at < JWKS_TTL_SECONDS
        if fresh and self._keys is not None and _knows(self._keys, key_id):
            return self._keys
        shared = self._shared_keys()
        if (
            shared is not None
            and now - shared[0] < JWKS_TTL_SECONDS
            and shared[0] > self._keys_fetched_at
            and _knows(shared[1], key_id)
        ):
            self._keys_fetched_at, self._keys = shared
            return shared[1]
        if self._keys is not None and now - self._keys_fetched_at < JWKS_RETRY_SECONDS:
            # Unknown key id, but the keys were only just fetched: the token is refused
            return self._keys
        try:
            document = self._fetch_json(self.discovery()["jwks_uri"], "jwks")
            try:
                keys = KeySet.import_key_set(document)
            except (ValueError, KeyError, TypeError, JoseError) as error:
                self._failed("jwks")
                raise IdpUnavailableError(f"jwks unusable: {error!r}") from error
        except IdpUnavailableError as error:
            if shared is not None and shared[0] > self._keys_fetched_at:
                self._keys_fetched_at, self._keys = shared
            # Only a token signed with a known, not too old key can still be checked; for any
            # other the IdP is needed, so it is not refused as invalid (401) but waits (503)
            usable = self._keys is not None and now - self._keys_fetched_at < STALE_KEYS_MAX_SECONDS
            if usable and self._keys is not None and _knows(self._keys, key_id):
                logger.warning("Signing keys not refreshed, the last ones stay: %r", error)
                return self._keys
            raise
        count_idp_call("api", "jwks", "ok")
        self._keys, self._keys_fetched_at = keys, now
        self._write_shared(JWKS_KEY, now, document)
        return keys

    def _shared_keys(self) -> tuple[float, KeySet] | None:
        """Reads the keys another instance fetched, whatever their age.

        :return: Time of the fetch and the key set, ``None`` without a usable entry.
        """
        shared = self._read_shared(JWKS_KEY)
        if shared is None:
            return None
        try:
            return shared[0], KeySet.import_key_set(shared[1])
        except (ValueError, KeyError, TypeError, JoseError):
            return None

    def verify(self, token: str) -> dict[str, Any]:
        """Checks signature, issuer, audience and expiry of a token.

        :param token: Compact JWT from the Authorization header.
        :return: The claims of the token.
        :raises InvalidTokenError: When the token is malformed, forged, expired or not meant for
            this API.
        :raises IdpUnavailableError: When no keys are known and the IdP cannot be reached.
        """
        # Refused before any key is fetched: such a token can never pass, and must neither cost
        # a call to the IdP nor turn into a 503 while the IdP is down (a demo token, garbage)
        header = _header_of(token)
        if header is None or header.get("alg") not in ALLOWED_ALGORITHMS:
            raise InvalidTokenError("malformed header or algorithm not allowed")
        return self._verify_with_keys(token, _key_id_of(token))

    def _verify_with_keys(self, token: str, key_id: str | None) -> dict[str, Any]:
        """Decodes the token with the keys of the issuer and checks the claims.

        :param token: Compact JWT.
        :param key_id: ``kid`` of the header, used to refresh unknown keys.
        :return: The claims.
        :raises InvalidTokenError: On any failure of the token itself.
        :raises IdpUnavailableError: When no keys are known and the IdP cannot be reached.
        """
        keys = self._key_set(key_id)
        try:
            decoded = jwt.decode(token, keys, algorithms=ALLOWED_ALGORITHMS)
            issuer = decoded.claims.get("iss")
            if isinstance(issuer, str) and issuer.startswith(ENTRA_V1_ISSUER):
                # The most common Entra mistake; the plain issuer mismatch would not say why
                raise InvalidTokenError(
                    "Entra v1 access token; set requestedAccessTokenVersion to 2 in the manifest"
                )
            registry = jwt.JWTClaimsRegistry(
                leeway=30,
                iss={"essential": True, "value": self.settings.api_issuer},
                aud={"essential": True, "value": self.settings.oidc_api_audience},
                exp={"essential": True},
                sub={"essential": True},
            )
            registry.validate(decoded.claims)
        except (JoseError, ValueError) as error:
            raise InvalidTokenError(f"token rejected: {error!r}") from error
        return dict(decoded.claims)

    def with_identity_claims(self, token: str, claims: dict[str, Any]) -> dict[str, Any]:
        """Completes claims that access tokens often lack from the userinfo endpoint.

        Like the web login (``read_claims``), only missing groups are a reason to fail when the
        IdP cannot be asked: going on without them would take the admin flag away. A missing
        email is left out. Failures are not cached, the next request asks again.

        :param token: The access token, sent to the userinfo endpoint.
        :param claims: Verified claims of the token.
        :return: Claims with groups, email and name where the IdP knows them. Without the groups
            claim (``OIDC_GROUPS_CLAIM``) even there the result has none, which counts as "in no
            group". Providers whose userinfo endpoint refuses API tokens (Entra) are not asked,
            their tokens must carry every claim themselves. ``PartialClaims`` whenever userinfo
            added nothing, so a missing email or name does not clear the stored one (#1043).
        :raises IdpUnavailableError: When the token lacks the groups claim and the userinfo
            endpoint cannot be reached.
        """
        if not self.settings.api_userinfo:
            return PartialClaims(claims)
        if {self.settings.oidc_groups_claim, "email"} <= claims.keys():
            return PartialClaims(claims)
        digest = hashlib.sha256(token.encode()).hexdigest()
        try:
            extra = self._cached_userinfo(token, digest, claims["sub"])
        except IdpUnavailableError:
            if self.settings.oidc_groups_claim not in claims:
                raise
            logger.info("Userinfo not available, going on without email")
            return PartialClaims(claims)
        if not extra:
            # Refused or answered for somebody else: nothing was learned about this person
            return PartialClaims(claims)
        return {**extra, **claims}

    def _cached_userinfo(self, token: str, digest: str, subject: str) -> dict[str, Any]:
        """Returns the userinfo answer of a token from a cache or the IdP.

        :param token: Access token to send.
        :param digest: SHA-256 of the token, the only form in which it is used as a key.
        :param subject: ``sub`` the answer has to name.
        :return: Extra claims, empty when the IdP has none for this token.
        :raises IdpUnavailableError: When the IdP cannot be reached; nothing is cached then.
        """
        if self.shared is not None:
            stored = self.shared.get(f"userinfo:{digest}")
            if stored is not None:
                return json.loads(stored)
            extra = self._fetch_userinfo(token, subject)
            self.shared.set(f"userinfo:{digest}", json.dumps(extra), USERINFO_TTL_SECONDS)
            return extra
        cached = self._userinfo.get(digest)
        if cached is not None and time.monotonic() - cached[0] < USERINFO_TTL_SECONDS:
            return cached[1]
        extra = self._fetch_userinfo(token, subject)
        self._userinfo = {
            key: value
            for key, value in self._userinfo.items()
            if time.monotonic() - value[0] < USERINFO_TTL_SECONDS
        }
        self._userinfo[digest] = (time.monotonic(), extra)
        return extra

    def _fetch_userinfo(self, token: str, subject: str) -> dict[str, Any]:
        """Asks the userinfo endpoint.

        :param token: Access token to send.
        :param subject: ``sub`` the answer has to name.
        :return: Claims of the answer; empty without endpoint, when the IdP refuses the token
            (401, 403) or names a foreign subject.
        :raises IdpUnavailableError: When the IdP cannot be reached or answers with any other
            error status or with something that is no JSON.
        """
        endpoint = self.discovery().get("userinfo_endpoint")
        if not endpoint:
            return {}
        response = self._get(endpoint, "userinfo", headers={"Authorization": f"Bearer {token}"})
        if response.status_code in REFUSED_STATUSES:
            count_idp_call("api", "userinfo", "rejected")
            logger.info("Userinfo refused the API token: %s", response.status_code)
            return {}
        if response.is_error:
            # Any other error (a maintenance proxy's 404) says nothing about the token
            self._failed("userinfo")
            raise IdpUnavailableError(f"userinfo answered {response.status_code}")
        try:
            info = response.json()
        except ValueError as error:
            # Garbage instead of claims: not cached, so the next request asks again
            self._failed("userinfo")
            raise IdpUnavailableError(f"userinfo answer is no JSON: {error!r}") from error
        count_idp_call("api", "userinfo", "ok")
        return info if isinstance(info, dict) and info.get("sub") == subject else {}
