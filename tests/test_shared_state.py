# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for Valkey: rate limits across instances, shared caches and an outage of Valkey.

Valkey is replaced by fakeredis in the process; one fake server shared by two apps stands for one
Valkey behind two instances.
"""

from collections.abc import Iterator

import fakeredis
import pytest
import redis
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_user
from tutti import shared_state
from tutti.access import permissions_of
from tutti.config import Settings
from tutti.db import get_db
from tutti.groups.roles import BOARD_KEY, set_standard_role, standard_role
from tutti.main import create_app
from tutti.models import Group, GroupRole, Role, RolePermission
from tutti.permissions import GROUP_ADMIN
from tutti.ratelimit import DEFAULT_LIMITS, Limit, parse_limits
from tutti.shared_state import MemoryBackend, SharedState, connect


@pytest.fixture
def valkey(monkeypatch: pytest.MonkeyPatch) -> Iterator[fakeredis.FakeServer]:
    """Lets every ``VALKEY_URL`` reach one fake Valkey server.

    :param monkeypatch: Replaces the client factory of redis-py.
    :return: Iterator yielding the fake server.
    """
    server = fakeredis.FakeServer()
    monkeypatch.setattr(
        redis.Redis,
        "from_url",
        classmethod(lambda cls, url, **kw: fakeredis.FakeRedis(server=server)),
    )
    yield server


def instance(settings: Settings, db_session: Session, idp: FakeIdp, **changes: object) -> FastAPI:
    """Builds one app instance on the test database with Valkey configured.

    :param settings: Test settings.
    :param db_session: Session of the test.
    :param idp: Fake IdP that signs the tokens.
    :param changes: Further settings.
    :return: The app.
    """
    own = settings.model_copy(update={"valkey_url": "valkey://valkey:6379/0", **changes})
    application = create_app(own)
    application.dependency_overrides[get_db] = lambda: db_session
    use_fake_idp(application, own, idp)
    return application


def test_limit_counts_across_two_instances(
    settings: Settings, db_session: Session, valkey: fakeredis.FakeServer
) -> None:
    idp = FakeIdp()
    token = bearer(idp.token())
    first = instance(settings, db_session, idp, rate_limits="api=3/60")
    second = instance(settings, db_session, idp, rate_limits="api=3/60")

    with TestClient(first) as client_a, TestClient(second) as client_b:
        answers = [
            client_a.get("/api/v1/me", headers=token).status_code,
            client_b.get("/api/v1/me", headers=token).status_code,
            client_a.get("/api/v1/me", headers=token).status_code,
            client_b.get("/api/v1/me", headers=token),
        ]

    assert answers[:3] == [200, 200, 200]
    assert answers[3].status_code == 429
    assert answers[3].headers["retry-after"] == "60"
    assert answers[3].json()["detail"]["message"].startswith("Zu viele Anfragen")


def test_outage_of_valkey_falls_back_to_memory(
    settings: Settings, db_session: Session, valkey: fakeredis.FakeServer
) -> None:
    valkey.connected = False
    idp = FakeIdp()
    token = bearer(idp.token())
    app = instance(settings, db_session, idp, rate_limits="api=2/60")

    with TestClient(app) as client:
        answers = [client.get("/api/v1/me", headers=token).status_code for _ in range(3)]

    # The app keeps answering, the limit still holds within this instance
    assert answers == [200, 200, 429]
    assert app.state.shared.shared is False


def test_state_retries_valkey_after_a_pause(
    valkey: fakeredis.FakeServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = connect("valkey://valkey:6379/0")
    valkey.connected = False
    assert state.hit("k", 60) == 1  # memory
    valkey.connected = True
    assert state.shared is False

    monkeypatch.setattr(shared_state, "RETRY_AFTER_SECONDS", 0)
    state._down_until = 0
    state.set("wert", "1", 60)

    assert state.shared is True
    assert fakeredis.FakeRedis(server=valkey).get("tutti:wert").endswith(b".1")
    assert state.get("wert") == "1"


def test_entries_without_our_signature_are_ignored(valkey: fakeredis.FakeServer) -> None:
    state = connect("valkey://valkey:6379/0", secret="geheim")
    other = connect("valkey://valkey:6379/0", secret="anderes")
    raw = fakeredis.FakeRedis(server=valkey)
    state.set("rechte", "alles", 60)
    raw.set("tutti:gepflanzt", "0" * 64 + ".alles")
    raw.set("tutti:verschoben", raw.get("tutti:rechte"))

    assert state.get("rechte") == "alles"
    assert other.get("rechte") is None
    assert state.get("gepflanzt") is None
    assert state.get("verschoben") is None


def test_signing_keys_are_fetched_once_for_all_instances(
    settings: Settings, db_session: Session, valkey: fakeredis.FakeServer
) -> None:
    idp = FakeIdp()
    first = instance(settings, db_session, idp)
    second = instance(settings, db_session, idp)
    first.state.token_verifier.shared = first.state.shared
    second.state.token_verifier.shared = second.state.shared

    with TestClient(first) as client_a, TestClient(second) as client_b:
        assert client_a.get("/api/v1/me", headers=bearer(idp.token())).status_code == 200
        assert client_b.get("/api/v1/me", headers=bearer(idp.token())).status_code == 200

    assert idp.requests.count("/jwks") == 1


def test_limits_can_be_changed_and_ignore_garbage() -> None:
    limits = parse_limits("login=5/10, api=x/1, unbekannt=1/1, upload=0/5")

    assert limits["login"] == Limit(5, 10)
    assert limits["api"] == DEFAULT_LIMITS["api"]
    assert limits["upload"] == DEFAULT_LIMITS["upload"]
    assert "unbekannt" not in limits


def test_limits_can_be_switched_off(settings: Settings, db_session: Session) -> None:
    idp = FakeIdp()
    own = settings.model_copy(update={"rate_limits_enabled": False, "rate_limits": "api=1/60"})
    app = create_app(own)
    app.dependency_overrides[get_db] = lambda: db_session
    use_fake_idp(app, own, idp)

    with TestClient(app) as client:
        answers = [
            client.get("/api/v1/me", headers=bearer(idp.token())).status_code for _ in range(3)
        ]

    assert answers == [200, 200, 200]


def test_memory_backend_expires_and_stays_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shared_state, "MEMORY_MAX_ENTRIES", 3)
    memory = MemoryBackend()
    for number in range(5):
        memory.set(f"k{number}", "v", 60)
    memory.set("kurz", "v", -1)

    assert memory.get("kurz") is None
    assert len(memory._values) <= 3
    assert memory.hit("zähler", 60) == 1 and memory.hit("zähler", 60) == 2


def test_rights_version_follows_every_change_of_rights(db_session: Session) -> None:
    group = make_group(db_session, "beispiel")
    membership = add_member(db_session, group, make_user(db_session), Role.MEMBER)

    def version() -> int:
        """Reads the rights version of the group.

        :return: Current value.
        """
        return db_session.scalar(select(Group.rights_version).where(Group.id == group.id))

    start = version()
    set_standard_role(db_session, membership, Role.EDITOR)
    db_session.commit()
    after_role = version()
    editor = db_session.scalar(
        select(GroupRole).where(GroupRole.group_id == group.id, GroupRole.key == Role.EDITOR)
    )
    db_session.execute(delete(RolePermission).where(RolePermission.role_id == editor.id))
    db_session.commit()
    after_bulk = version()
    db_session.delete(membership)
    db_session.commit()

    assert start < after_role < after_bulk < version()


def test_cached_permissions_never_outlive_a_change(db_session: Session) -> None:
    group = make_group(db_session, "beispiel")
    membership = add_member(db_session, group, make_user(db_session), Role.MEMBER)
    shared = SharedState(None)

    def current() -> frozenset[str]:
        """Loads the permissions like a request does: group fresh, then the cache.

        :return: Permissions of the membership.
        """
        db_session.refresh(group)
        return permissions_of(db_session, group, membership, shared)

    before = current()
    assert current() == before  # second call from the cache
    membership.roles.append(standard_role(db_session, group.id, BOARD_KEY))
    db_session.commit()

    assert GROUP_ADMIN not in before and GROUP_ADMIN in current()
