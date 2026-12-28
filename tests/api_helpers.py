# SPDX-License-Identifier: AGPL-3.0-or-later
"""Helpers for API tests: a fake identity provider that signs access tokens and serves its keys."""

import time
from functools import cache
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import httpx2
from fastapi import FastAPI
from fastapi.testclient import TestClient
from joserfc import jwt
from joserfc.jwk import RSAKey
from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.api.tokens import TokenVerifier
from tutti.config import Settings
from tutti.models import Group, Membership, Role, User

ISSUER = "http://idp.test"
AUDIENCE = "tutti-api"


@cache
def default_signing_key() -> RSAKey:
    """Returns the RSA key that ``FakeIdp`` signs with, generated once per process.

    Generating a 2048-bit key took about 0.1 s and every API test built its own IdP, which made it
    a large part of the run time of the route sweeps (#781). The key is a throw-away test key, so
    sharing it between tests changes nothing; tests that need a second key (rotation, foreign
    signer) generate their own with ``RSAKey.generate_key``.

    :return: The shared private key with ``kid`` ``key-1``.
    """
    return RSAKey.generate_key(2048, parameters={"kid": "key-1"})


class FakeIdp:
    """Signs tokens with a shared throw-away RSA key and answers discovery, JWKS and userinfo."""

    def __init__(self, issuer: str = ISSUER) -> None:
        """Creates the signing key and an empty userinfo table.

        :param issuer: Issuer named in discovery and in the tokens, e.g. an Entra issuer whose
            URL carries a path.
        """
        self.issuer = issuer
        self._prefix = urlsplit(issuer).path.rstrip("/")
        self.key = default_signing_key()
        self.userinfo: dict[str, dict[str, Any]] = {}
        self.requests: list[str] = []
        # Forms sent to the token endpoint, which answers with ``token_answer``
        self.forms: list[dict[str, str]] = []
        self.token_answer = httpx2.Response(200, json={"access_token": "new", "expires_in": 3600})
        # The ``Cookie`` header of each of these requests
        self.cookies: list[str | None] = []
        # Outage modes: ``down`` refuses connections, ``slow`` lets every call time out
        self.down = False
        self.slow = False
        # Fixed answers per path (e.g. ``"/jwks"``), served instead of the real endpoint: a 404
        # during maintenance, an HTML error page of a proxy with status 200
        self.answers: dict[str, httpx2.Response] = {}

    def answer(self, request: httpx2.Request) -> httpx2.Response:
        """Serves the endpoints of the fake IdP.

        :param request: Request of the verifier.
        :return: The fixed answer from ``answers`` for the path if there is one, else the
            discovery, JWKS or userinfo response, 404 for everything else.
        :raises httpx2.ConnectError: While ``down`` is set, as if the IdP were unreachable.
        :raises httpx2.ReadTimeout: While ``slow`` is set, as if the IdP did not answer in time.
        """
        path = request.url.path.removeprefix(self._prefix)
        # An unreachable IdP still counts as a call, so tests can see whether it was asked
        self.requests.append(path)
        if self.down:
            raise httpx2.ConnectError("IdP is down", request=request)
        if self.slow:
            raise httpx2.ReadTimeout("IdP is too slow", request=request)
        if path in self.answers:
            return self.answers[path]
        if path == "/.well-known/openid-configuration":
            return httpx2.Response(
                200,
                json={
                    "issuer": self.issuer,
                    "jwks_uri": f"{self.issuer.rstrip('/')}/jwks",
                    "userinfo_endpoint": f"{self.issuer.rstrip('/')}/userinfo",
                    "authorization_endpoint": f"{self.issuer.rstrip('/')}/authorize",
                    "token_endpoint": f"{self.issuer.rstrip('/')}/token",
                },
            )
        if path == "/jwks":
            return httpx2.Response(200, json={"keys": [self.key.as_dict(private=False)]})
        if path == "/token":
            self.forms.append(dict(parse_qsl(request.content.decode())))
            self.cookies.append(request.headers.get("cookie"))
            return self.token_answer
        if path == "/userinfo":
            token = request.headers.get("authorization", "").removeprefix("Bearer ")
            info = self.userinfo.get(token)
            return httpx2.Response(200, json=info) if info else httpx2.Response(401)
        return httpx2.Response(404)

    def token(self, *, key: RSAKey | None = None, **overrides: Any) -> str:
        """Signs an access token.

        :param key: Key to sign with, the key of the IdP by default.
        :param overrides: Claims that replace or (with ``None``) remove the defaults.
        :return: Compact JWT.
        """
        now = int(time.time())
        claims: dict[str, Any] = {
            "iss": self.issuer,
            "aud": AUDIENCE,
            "sub": "sub-api-user",
            "iat": now,
            "exp": now + 600,
            "email": "api@example.org",
            "name": "Api User",
            "groups": [],
        }
        claims.update(overrides)
        claims = {name: value for name, value in claims.items() if value is not None}
        signing_key = key or self.key
        return jwt.encode({"alg": "RS256", "kid": signing_key.kid}, claims, signing_key)


# Subject of the tokens ``FakeIdp.token`` signs unless a test names another one
API_SUBJECT = "sub-api-user"


def api_member(
    db: Session,
    group: Group,
    role: Role = Role.MEMBER,
    *,
    subject: str = API_SUBJECT,
    extra_roles: tuple[str, ...] | None = None,
) -> Membership:
    """Makes the user behind the default token a member of a group, as the app would.

    The IdP grants no memberships, so an API test sets them up in the database first.

    :param db: Database session, committed at the end.
    :param group: Group to join.
    :param role: Level in the group, ``Role.EDITOR`` with every standard role.
    :param subject: Subject of the token the test signs.
    :param extra_roles: Keys of further roles, as in ``factories.add_member``.
    :return: The membership.
    """
    # Imported here: the factories import the app, which the helpers must not load at import
    from tests.factories import add_member

    user = db.scalar(select(User).where(User.oidc_subject == subject))
    if user is None:
        user = User(oidc_subject=subject, display_name="Api User", email=f"{subject}@example.org")
        db.add(user)
        db.commit()
    return add_member(db, group, user, role, extra_roles=extra_roles)


def use_fake_idp(app: FastAPI, settings: Settings, idp: FakeIdp) -> None:
    """Lets the app verify tokens against the fake IdP instead of the network.

    :param app: App under test.
    :param settings: Settings of the app.
    :param idp: Fake IdP that answers the verifier.
    """
    client = httpx2.Client(transport=httpx2.MockTransport(idp.answer))
    app.state.token_verifier = TokenVerifier(settings, client)


def bearer(token: str) -> dict[str, str]:
    """Builds the Authorization header of a token.

    :param token: Compact JWT.
    :return: Header dict for the test client.
    """
    return {"Authorization": f"Bearer {token}"}


def seen(client: TestClient, url: str, headers: dict[str, str]) -> dict[str, Any]:
    """Reads the ``version`` an object has right now, as a client does before it replaces it.

    :param client: Test client of the app.
    :param url: API address of the object.
    :param headers: Authorization header.
    :return: ``{"version": …}`` to merge into the body of the ``PUT``.
    """
    response = client.get(url, headers=headers)
    assert response.status_code == 200, response.text
    return {"version": response.json()["version"]}


def anonymous(client: TestClient) -> TestClient:
    """Returns the client without cookies or default headers, as the native app calls the API.

    :param client: Test client of the app.
    :return: The same client with cookies and the CSRF header removed.
    """
    client.cookies.clear()
    client.headers.pop("X-CSRF-Token", None)
    return client
