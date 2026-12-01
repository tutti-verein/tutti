# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the API login while the identity provider is down or slow (#143).

The verifier keeps working with the last keys, rests after a failed call, shares discovery and
keys between instances over Valkey and answers 503 (never 401) when it cannot decide. Time is
moved by shifting the timestamps of the verifier, nothing sleeps.
"""

import json
import time

import fakeredis
import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from joserfc.jwk import RSAKey
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.test_shared_state import instance, valkey  # noqa: F401  (fixture)
from tutti.api import tokens
from tutti.api.tokens import TokenVerifier
from tutti.config import Settings
from tutti.models import User
from tutti.observability import REGISTRY


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Connects the app to a fake identity provider.

    :param app: App under test.
    :param settings: Settings of the app.
    :return: The fake IdP that signs tokens.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


def verifier_of(app: FastAPI) -> TokenVerifier:
    """Returns the token verifier of an app.

    :param app: App under test.
    :return: Its verifier.
    """
    return app.state.token_verifier


def idp_calls(purpose: str, outcome: str) -> float:
    """Reads the counter of calls to the IdP from the process-wide registry.

    :param purpose: Label ``purpose``.
    :param outcome: Label ``outcome``.
    :return: Current value, 0 when the series does not exist yet.
    """
    value = REGISTRY.get_sample_value(
        "tutti_idp_calls_total", {"source": "api", "purpose": purpose, "outcome": outcome}
    )
    return value or 0.0


def test_idp_down_from_the_start_is_503_with_retry_after(client: TestClient, idp: FakeIdp) -> None:
    idp.down = True

    response = client.get("/api/v1/me", headers=bearer(idp.token()))

    assert response.status_code == 503
    assert int(response.headers["retry-after"]) > 0
    assert "www-authenticate" not in response.headers


def test_idp_timeout_from_the_start_is_503(client: TestClient, idp: FakeIdp) -> None:
    idp.slow = True

    assert client.get("/api/v1/me", headers=bearer(idp.token())).status_code == 503


def test_known_keys_keep_working_after_their_expiry_during_an_outage(
    client: TestClient, idp: FakeIdp, app: FastAPI
) -> None:
    token = bearer(idp.token())
    assert client.get("/api/v1/me", headers=token).status_code == 200
    idp.down = True
    verifier_of(app)._keys_fetched_at -= tokens.JWKS_TTL_SECONDS + 1

    response = client.get("/api/v1/me", headers=token)

    assert response.status_code == 200
    assert "/jwks" in idp.requests[-1:]  # the refresh was tried and failed


def test_idp_rests_after_a_failure(client: TestClient, idp: FakeIdp, app: FastAPI) -> None:
    token = bearer(idp.token())
    assert client.get("/api/v1/me", headers=token).status_code == 200
    idp.down = True
    verifier_of(app)._keys_fetched_at -= tokens.JWKS_TTL_SECONDS + 1
    client.get("/api/v1/me", headers=token)
    asked = len(idp.requests)

    for _ in range(3):
        assert client.get("/api/v1/me", headers=token).status_code == 200

    assert len(idp.requests) == asked


def test_idp_is_asked_again_after_the_pause(client: TestClient, idp: FakeIdp, app: FastAPI) -> None:
    token = bearer(idp.token())
    assert client.get("/api/v1/me", headers=token).status_code == 200
    idp.down = True
    verifier_of(app)._keys_fetched_at -= tokens.JWKS_TTL_SECONDS + 1
    client.get("/api/v1/me", headers=token)
    asked = len(idp.requests)

    verifier_of(app)._resting_until -= tokens.IDP_BACKOFF_SECONDS + 1
    client.get("/api/v1/me", headers=token)

    assert len(idp.requests) == asked + 1


def test_missing_groups_and_unreachable_userinfo_is_503_and_keeps_the_admin_flag(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    admin = User(
        oidc_subject="sub-api-user", display_name="Api User", email="api@example.org", is_admin=True
    )
    db_session.add(admin)
    db_session.commit()
    # Warm-up with the admin group, so keys and discovery are known and the flag stays set
    warm_up = bearer(idp.token(groups=["tutti-admins"]))
    assert client.get("/api/v1/me", headers=warm_up).status_code == 200
    idp.down = True

    response = client.get("/api/v1/me", headers=bearer(idp.token(groups=None)))

    assert response.status_code == 503
    assert "retry-after" in response.headers
    db_session.expire_all()
    stored = db_session.scalar(select(User).where(User.oidc_subject == "sub-api-user"))
    assert stored is not None and stored.is_admin is True


def test_missing_email_and_unreachable_userinfo_still_logs_in(
    client: TestClient, idp: FakeIdp
) -> None:
    assert client.get("/api/v1/me", headers=bearer(idp.token())).status_code == 200
    idp.down = True

    response = client.get("/api/v1/me", headers=bearer(idp.token(email=None, groups=[])))

    assert response.status_code == 200


def test_userinfo_failure_is_not_cached(
    client: TestClient, idp: FakeIdp, app: FastAPI, db_session: Session
) -> None:
    assert client.get("/api/v1/me", headers=bearer(idp.token())).status_code == 200
    token = idp.token(groups=None)
    idp.userinfo[token] = {"sub": "sub-api-user", "groups": ["tutti-admins"]}
    idp.down = True
    assert client.get("/api/v1/me", headers=bearer(token)).status_code == 503

    idp.down = False
    verifier_of(app)._resting_until = 0.0
    response = client.get("/api/v1/me", headers=bearer(token))

    assert response.status_code == 200
    assert response.json()["is_admin"] is True


def test_restarted_instance_uses_the_old_shared_keys_during_an_outage(
    settings: Settings,
    db_session: Session,
    valkey: fakeredis.FakeServer,  # noqa: F811
) -> None:
    idp = FakeIdp()
    token = bearer(idp.token())
    first = instance(settings, db_session, idp)
    first.state.token_verifier.shared = first.state.shared
    with TestClient(first) as client_a:
        assert client_a.get("/api/v1/me", headers=token).status_code == 200
    # Both shared copies are older than their TTL now
    state = first.state.shared
    for key, ttl in (
        (tokens.JWKS_KEY, tokens.JWKS_TTL_SECONDS),
        (tokens.DISCOVERY_KEY, tokens.DISCOVERY_TTL_SECONDS),
    ):
        entry = json.loads(state.get(key))
        entry["fetched_at"] -= ttl + 1
        state.set(key, json.dumps(entry), tokens.SHARED_KEEP_SECONDS)
    idp.down = True

    restarted = instance(settings, db_session, idp)
    restarted.state.token_verifier.shared = restarted.state.shared
    with TestClient(restarted) as client_b:
        response = client_b.get("/api/v1/me", headers=token)

    assert response.status_code == 200


def test_two_instances_fetch_discovery_and_keys_once(
    settings: Settings,
    db_session: Session,
    valkey: fakeredis.FakeServer,  # noqa: F811
) -> None:
    idp = FakeIdp()
    first = instance(settings, db_session, idp)
    second = instance(settings, db_session, idp)
    first.state.token_verifier.shared = first.state.shared
    second.state.token_verifier.shared = second.state.shared

    with TestClient(first) as client_a, TestClient(second) as client_b:
        assert client_a.get("/api/v1/me", headers=bearer(idp.token())).status_code == 200
        assert client_b.get("/api/v1/me", headers=bearer(idp.token())).status_code == 200

    assert idp.requests.count("/.well-known/openid-configuration") == 1
    assert idp.requests.count("/jwks") == 1


def test_discovery_is_read_again_after_its_ttl(
    client: TestClient, idp: FakeIdp, app: FastAPI
) -> None:
    token = bearer(idp.token())
    assert client.get("/api/v1/me", headers=token).status_code == 200
    assert client.get("/api/v1/me", headers=token).status_code == 200
    assert idp.requests.count("/.well-known/openid-configuration") == 1

    verifier_of(app)._metadata_fetched_at -= tokens.DISCOVERY_TTL_SECONDS + 1
    verifier_of(app)._keys_fetched_at -= tokens.JWKS_TTL_SECONDS + 1
    assert client.get("/api/v1/me", headers=token).status_code == 200

    assert idp.requests.count("/.well-known/openid-configuration") == 2


def test_metric_counts_ok_error_and_skipped_calls(
    client: TestClient, idp: FakeIdp, app: FastAPI
) -> None:
    ok_before = idp_calls("discovery", "ok")
    jwks_ok_before = idp_calls("jwks", "ok")
    error_before = idp_calls("jwks", "error")
    skipped_before = idp_calls("jwks", "skipped")
    token = bearer(idp.token())

    assert client.get("/api/v1/me", headers=token).status_code == 200
    idp.down = True
    for _ in range(2):  # the first fails, the second finds the IdP resting
        verifier_of(app)._keys_fetched_at -= tokens.JWKS_TTL_SECONDS + 1
        client.get("/api/v1/me", headers=token)

    assert idp_calls("discovery", "ok") - ok_before == 1
    assert idp_calls("jwks", "ok") - jwks_ok_before == 1
    assert idp_calls("jwks", "error") - error_before == 1
    assert idp_calls("jwks", "skipped") - skipped_before == 1


def test_busy_userinfo_without_groups_is_503_not_fewer_rights(
    client: TestClient, idp: FakeIdp, app: FastAPI, settings: Settings
) -> None:
    """A 429 of userinfo means "ask later", not "no groups", so no right is lost meanwhile."""

    def busy_userinfo(request: httpx2.Request) -> httpx2.Response:
        if request.url.path.endswith("/userinfo"):
            return httpx2.Response(429)
        return idp.answer(request)

    transport = httpx2.MockTransport(busy_userinfo)
    app.state.token_verifier = TokenVerifier(settings, httpx2.Client(transport=transport))

    response = client.get("/api/v1/me", headers=bearer(idp.token(groups=None)))

    assert response.status_code == 503


def test_unknown_key_during_an_outage_is_503_not_401(
    client: TestClient, idp: FakeIdp, app: FastAPI
) -> None:
    """A token of a rotated key cannot be checked without the IdP; it must not count as invalid."""
    assert client.get("/api/v1/me", headers=bearer(idp.token())).status_code == 200
    idp.key = RSAKey.generate_key(2048, parameters={"kid": "key-2"})
    idp.down = True
    verifier_of(app)._keys_fetched_at -= tokens.JWKS_RETRY_SECONDS + 1

    response = client.get("/api/v1/me", headers=bearer(idp.token()))

    assert response.status_code == 503


@pytest.mark.parametrize(
    "broken",
    [
        httpx2.Response(404),
        httpx2.Response(200, text="<html>maintenance</html>"),
    ],
    ids=["404", "html-with-200"],
)
def test_unusable_jwks_answer_keeps_the_last_keys_and_the_idp_rests(
    client: TestClient, idp: FakeIdp, app: FastAPI, broken: httpx2.Response
) -> None:
    """A JWKS answer without 2xx or without JSON counts as a failure: the old keys go on and the
    IdP is not asked again within the pause."""
    token = bearer(idp.token())
    assert client.get("/api/v1/me", headers=token).status_code == 200
    verifier_of(app)._keys_fetched_at -= tokens.JWKS_TTL_SECONDS + 1
    idp.answers["/jwks"] = broken

    assert client.get("/api/v1/me", headers=token).status_code == 200
    asked = len(idp.requests)
    for _ in range(3):
        assert client.get("/api/v1/me", headers=token).status_code == 200

    assert len(idp.requests) == asked


def test_discovery_without_json_at_the_first_call_is_503_and_the_idp_rests(
    client: TestClient, idp: FakeIdp
) -> None:
    """A 200 without JSON at the very first discovery is 503, then the IdP gets its pause."""
    idp.answers["/.well-known/openid-configuration"] = httpx2.Response(200, text="<html>hi</html>")
    token = bearer(idp.token())

    assert client.get("/api/v1/me", headers=token).status_code == 503
    asked = len(idp.requests)
    assert client.get("/api/v1/me", headers=token).status_code == 503

    assert len(idp.requests) == asked


def test_keys_older_than_the_stale_limit_are_503_during_an_outage(
    client: TestClient, idp: FakeIdp, app: FastAPI
) -> None:
    """Keys that could not be refreshed for more than STALE_KEYS_MAX_SECONDS are not trusted."""
    token = bearer(idp.token())
    assert client.get("/api/v1/me", headers=token).status_code == 200
    idp.down = True
    verifier_of(app)._keys_fetched_at -= tokens.STALE_KEYS_MAX_SECONDS + 1

    response = client.get("/api/v1/me", headers=token)

    assert response.status_code == 503
    assert "retry-after" in response.headers


@pytest.mark.parametrize(
    "entry",
    [
        "not json at all",
        json.dumps({"fetched_at": "yesterday", "document": {"keys": []}}),
        json.dumps({"fetched_at": time.time()}),
        "RAW_JWKS",
    ],
    ids=["garbage", "bad-timestamp", "no-document", "old-format-without-fetched_at"],
)
def test_broken_or_old_format_shared_keys_are_ignored(
    client: TestClient, idp: FakeIdp, app: FastAPI, entry: str
) -> None:
    """A shared entry the verifier cannot read is ignored: it fetches the keys from the IdP."""
    verifier = verifier_of(app)
    verifier.shared = app.state.shared
    if entry == "RAW_JWKS":
        entry = json.dumps({"keys": [idp.key.as_dict(private=False)]})
    verifier.shared.set(tokens.JWKS_KEY, entry, tokens.SHARED_KEEP_SECONDS)

    response = client.get("/api/v1/me", headers=bearer(idp.token()))

    assert response.status_code == 200
    assert "/jwks" in idp.requests


def test_shared_fetch_time_in_the_future_is_capped_at_now(app: FastAPI, idp: FakeIdp) -> None:
    """An instance whose clock runs ahead cannot make an entry younger than now."""
    verifier = verifier_of(app)
    verifier.shared = app.state.shared
    entry = {"fetched_at": time.time() + 10_000, "document": {"keys": []}}
    verifier.shared.set(tokens.JWKS_KEY, json.dumps(entry), tokens.SHARED_KEEP_SECONDS)

    result = verifier._read_shared(tokens.JWKS_KEY)

    assert result is not None
    assert result[0] <= time.time()
    assert result[1] == {"keys": []}


def test_held_lock_answers_with_the_last_keys_without_asking_the_idp(
    client: TestClient, idp: FakeIdp, app: FastAPI
) -> None:
    """While another thread asks the IdP, keys past the TTL but under 24 h serve at once."""
    token = bearer(idp.token())
    assert client.get("/api/v1/me", headers=token).status_code == 200
    verifier = verifier_of(app)
    verifier._keys_fetched_at -= tokens.JWKS_TTL_SECONDS + 1
    asked = len(idp.requests)

    verifier._lock.acquire()
    try:
        claims = verifier.verify(idp.token())
    finally:
        verifier._lock.release()

    assert claims["sub"] == "sub-api-user"
    assert len(idp.requests) == asked


def test_userinfo_401_is_counted_as_rejected(client: TestClient, idp: FakeIdp) -> None:
    """A refused userinfo call (4xx besides 408 and 429) counts as outcome rejected."""
    before = idp_calls("userinfo", "rejected")

    # No groups in the token and no userinfo entry for it: the fake IdP answers 401
    response = client.get("/api/v1/me", headers=bearer(idp.token(groups=None)))

    assert response.status_code == 200
    assert idp_calls("userinfo", "rejected") == before + 1


def test_userinfo_404_without_groups_is_503_and_keeps_the_admin_flag(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    """A 404 of a maintenance proxy is an outage, not a refusal: no group and no right is lost."""
    admin = User(
        oidc_subject="sub-api-user", display_name="Api User", email="api@example.org", is_admin=True
    )
    db_session.add(admin)
    db_session.commit()
    idp.answers["/userinfo"] = httpx2.Response(404)

    response = client.get("/api/v1/me", headers=bearer(idp.token(groups=None)))

    assert response.status_code == 503
    db_session.refresh(admin)
    assert admin.is_admin


@pytest.mark.parametrize("token", ["kein-jwt", "eyJhbGciOiJIUzI1NiJ9.e30.c2ln"])
def test_token_that_can_never_pass_is_401_without_asking_the_idp(
    client: TestClient, idp: FakeIdp, token: str
) -> None:
    """Garbage or a disallowed algorithm (HS256) is refused before keys are fetched."""
    idp.down = True

    response = client.get("/api/v1/me", headers=bearer(token))

    assert response.status_code == 401
    assert idp.requests == []
