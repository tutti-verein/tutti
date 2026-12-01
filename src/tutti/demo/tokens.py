# SPDX-License-Identifier: AGPL-3.0-or-later
"""Access tokens of the demo users for the native app (#256).

The app signs in to a demo installation without the IdP: ``POST /api/v1/demo/token`` hands out a
JWT signed with HS256 and a key derived from ``SECRET_KEY``. ``get_api_user`` accepts such a token
only with ``DEMO_MODE``. Tokens of an IdP are always signed asymmetrically
(``tokens.ALLOWED_ALGORITHMS`` has no HS algorithm), so the two can never be confused: a demo token
is refused by the IdP check, and a token of the IdP is no demo token.
"""

import base64
import hashlib
import hmac
import json
import time
from typing import Any

from joserfc import jwt
from joserfc.errors import JoseError
from joserfc.jwk import OctKey

from tutti.api.tokens import InvalidTokenError
from tutti.config import Settings
from tutti.demo.users import SUBJECT_PREFIX, DemoUser

ALGORITHM = "HS256"
# Audience of demo tokens, never one of an IdP
AUDIENCE = "tutti-demo"
# A demo session lasts a working day; the data is reset at night anyway
LIFETIME_SECONDS = 12 * 3600


def _key(settings: Settings) -> OctKey:
    """Derives the signing key from ``SECRET_KEY``, so it is never the session key itself.

    :param settings: Settings with the secret key.
    :return: Symmetric key for HS256.
    """
    secret = settings.secret_key.get_secret_value().encode()
    return OctKey.import_key(hmac.new(secret, b"tutti-demo-token", hashlib.sha256).digest())


def _issuer(settings: Settings) -> str:
    """Names the issuer of demo tokens: this installation.

    :param settings: Settings with the base URL.
    :return: ``<BASE_URL>/demo``.
    """
    return f"{settings.base_url.rstrip('/')}/demo"


def issue_token(settings: Settings, user: DemoUser) -> tuple[str, int]:
    """Signs an access token for a demo user.

    :param settings: Settings with secret key and base URL.
    :param user: The demo user.
    :return: The token and its lifetime in seconds.
    """
    now = int(time.time())
    claims = {
        "iss": _issuer(settings),
        "aud": AUDIENCE,
        "sub": user.subject,
        "name": user.name,
        "iat": now,
        "exp": now + LIFETIME_SECONDS,
    }
    return jwt.encode({"alg": ALGORITHM}, claims, _key(settings), algorithms=[ALGORITHM]), (
        LIFETIME_SECONDS
    )


def is_demo_token(token: str) -> bool:
    """Tells by the header alone whether a token claims to be a demo token.

    :param token: Compact JWT from the Authorization header.
    :return: ``True`` when the header names HS256; the signature is checked by ``verify_token``.
    """
    try:
        header = json.loads(base64.urlsafe_b64decode(token.split(".")[0] + "=="))
    except (ValueError, IndexError):
        return False
    return isinstance(header, dict) and header.get("alg") == ALGORITHM


def verify_token(settings: Settings, token: str) -> dict[str, Any]:
    """Checks a demo token: demo mode, signature, issuer, audience, expiry and subject.

    :param settings: Settings with demo mode, secret key and base URL.
    :param token: Compact JWT.
    :return: The claims; the user is looked up by ``sub``.
    :raises InvalidTokenError: outside the demo mode or for any token that does not pass.

    The prefix ``demo:`` of the subject only keeps a demo token away from real accounts as long
    as no IdP hands out such subjects; that is why a demo never runs next to real data.
    """
    if not settings.demo_mode:
        raise InvalidTokenError("demo token outside the demo mode")
    try:
        decoded = jwt.decode(token, _key(settings), algorithms=[ALGORITHM])
        jwt.JWTClaimsRegistry(
            leeway=30,
            iss={"essential": True, "value": _issuer(settings)},
            aud={"essential": True, "value": AUDIENCE},
            exp={"essential": True},
            sub={"essential": True},
        ).validate(decoded.claims)
    except (JoseError, ValueError) as error:
        raise InvalidTokenError(f"demo token rejected: {error!r}") from error
    claims = dict(decoded.claims)
    if not str(claims["sub"]).startswith(SUBJECT_PREFIX):
        raise InvalidTokenError("demo token for a user that is no demo user")
    return claims
