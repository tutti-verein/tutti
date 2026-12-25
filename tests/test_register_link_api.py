# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the API that links the card index to logins (#713).

Covers ``/api/v1/g/{slug}/register`` access link (create, revoke), candidate users and linking a
login to a person: the token appears only in the answer that creates the link and the database
holds its hash, a new link replaces the old one, people and logins of another club answer 404, a
reader without ``mitglieder.bearbeiten`` gets 404, and the sheet shows the linked login and the
expiry of the open link, never the token. All names are invented.
"""

# ruff: noqa: F811
from datetime import datetime

import pytest
from sqlalchemy import select

from tests.factories import add_member, make_user
from tests.test_register_people_api import PEOPLE, Env, env  # noqa: F401
from tutti.groups.roles import COMMITTEE_KEY
from tutti.models import (
    Membership,
    MembershipSource,
    PlanningPerson,
    RegisterAccessLink,
    RegisterPerson,
    Role,
    User,
)
from tutti.modules.mitglieder.access_links import hash_token

BASE = "/api/v1/g/beispiel/register"


def person_path(person_id: object, tail: str) -> str:
    """Builds the path of a person's link route.

    :param person_id: Id of the person.
    :param tail: ``access-link`` or ``user``.
    :return: The path.
    """
    return f"{PEOPLE}/{person_id}/{tail}"


def make_member(env: Env, name: str) -> User:
    """Creates a login that belongs to the group: with the second club of the test world, users
    without a group are hidden from the keeper (#1125).

    :param env: The test world.
    :param name: Display name of the login.
    :return: The login.
    """
    user = make_user(env.db, name)
    add_member(env.db, env.group, user, Role.MEMBER)
    return user


def test_create_link_returns_the_token_once_and_stores_the_hash(env: Env) -> None:
    """The create answer holds the URL with the token; the sheet and the database never do."""
    person = env.person("1", "Anna", "Beispiel")
    response = env.client.post(person_path(person.id, "access-link"), headers=env.headers)
    assert response.status_code == 201
    body = response.json()
    assert body["url"].startswith(
        env.client.app.state.settings.base_url.rstrip("/") + "/register/link/"
    )
    token = body["url"].rsplit("/", 1)[1]
    assert len(token) >= 43
    stored = env.db.scalars(select(RegisterAccessLink)).all()
    assert [row.token_hash for row in stored] == [hash_token(token)]
    assert token not in stored[0].token_hash

    sheet = env.client.get(f"{PEOPLE}/{person.id}", headers=env.headers)
    shown = sheet.json()["access_link"]
    assert list(shown) == ["expires_at"]
    assert datetime.fromisoformat(shown["expires_at"]) == datetime.fromisoformat(body["expires_at"])
    assert token not in sheet.text


def test_a_new_link_replaces_the_old_one_and_revoking_ends_it(env: Env) -> None:
    """Creating revokes the open link; delete revokes the open one and 404s when none is open."""
    person = env.person("1", "Anna", "Beispiel")
    path = person_path(person.id, "access-link")
    first = env.client.post(path, headers=env.headers).json()["url"].rsplit("/", 1)[1]
    second = env.client.post(path, headers=env.headers).json()["url"].rsplit("/", 1)[1]
    assert first != second
    env.db.expire_all()
    rows = {r.token_hash: r for r in env.db.scalars(select(RegisterAccessLink))}
    assert rows[hash_token(first)].revoked_at is not None
    assert rows[hash_token(second)].revoked_at is None

    assert env.client.delete(path, headers=env.headers).status_code == 204
    assert (
        env.client.get(f"{PEOPLE}/{person.id}", headers=env.headers).json()["access_link"] is None
    )
    assert (
        env.client.delete(path, headers=env.headers).status_code == 204
    )  # nothing open: the same answer


def test_link_and_unlink_a_user(env: Env) -> None:
    """Linking sets the user on the sheet, unlinking cuts it again."""
    person = env.person("1", "Anna", "Beispiel")
    user = make_member(env, "Anna Login")
    env.db.commit()

    candidates = env.client.get(f"{BASE}/users", params={"q": "login"}, headers=env.headers)
    assert candidates.status_code == 200
    assert candidates.json() == [{"id": str(user.id), "display_name": "Anna Login"}]

    response = env.client.put(
        person_path(person.id, "user"), json={"user_id": str(user.id)}, headers=env.headers
    )
    assert response.status_code == 200
    assert response.json()["linked_user"] == {"id": str(user.id), "display_name": "Anna Login"}
    assert response.json()["user_id"] == str(user.id)
    rest = env.client.get(f"{BASE}/users", headers=env.headers).json()
    assert str(user.id) not in [row["id"] for row in rest]

    # A link to a login that is linked already: 409, also for the record
    other = env.person("2", "Bernd", "Muster")
    taken = env.client.put(
        person_path(other.id, "user"), json={"user_id": str(user.id)}, headers=env.headers
    )
    assert taken.status_code == 409
    again = env.client.put(
        person_path(person.id, "user"),
        json={"user_id": str(make_member(env, "X").id)},
        headers=env.headers,
    )
    assert again.status_code == 409

    cut = env.client.delete(person_path(person.id, "user"), headers=env.headers)
    assert cut.status_code == 200 and cut.json()["linked_user"] is None
    assert env.client.delete(person_path(person.id, "user"), headers=env.headers).status_code == 409


def test_unlink_keeps_a_membership_made_by_hand(env: Env) -> None:
    """A membership made by hand stays when the link is cut."""
    person = env.person("1", "Anna", "Beispiel")
    user = make_member(env, "Anna Login")
    env.db.commit()
    link = env.client.put(
        person_path(person.id, "user"), json={"user_id": str(user.id)}, headers=env.headers
    )
    cut = env.client.delete(person_path(person.id, "user"), headers=env.headers)
    assert (link.status_code, cut.status_code) == (200, 200)
    kept = env.db.scalars(select(Membership).where(Membership.user_id == user.id)).all()
    assert [m.source != MembershipSource.REGISTER for m in kept] == [True]


@pytest.mark.parametrize("wrong", [False, True], ids=["left", "wrong"])
def test_unlink_tells_whether_the_link_was_wrong(env: Env, wrong: bool) -> None:
    """The helper card of the login notes the person, unless the link was a mistake (#1152)."""
    user = make_member(env, "Berta Beispiel")
    person = env.person("1", "Anna", "Beispiel")
    person.user_id = user.id
    membership = env.db.scalars(select(Membership).filter_by(user_id=user.id)).one()
    card = PlanningPerson(group_id=env.group.id, last_name="B", membership_id=membership.id)
    env.db.add(card)
    env.db.commit()

    path = person_path(person.id, "user") + ("?wrong_link=true" if wrong else "")
    response = env.client.delete(path, headers=env.headers)

    assert response.status_code == 200 and response.json()["linked_user"] is None
    env.db.expire_all()
    assert card.former_register_person_id == (None if wrong else person.id)


def test_a_waiting_user_is_unknown_with_several_clubs(env: Env) -> None:
    """Nobody knows which club a user without a group waits for: not listed, not linked."""
    person = env.person("1", "Anna", "Beispiel")
    waiting = make_user(env.db, "Anna Wartend")
    env.db.commit()

    listed = env.client.get(f"{BASE}/users", params={"q": "wartend"}, headers=env.headers)
    refused = env.client.put(
        person_path(person.id, "user"), json={"user_id": str(waiting.id)}, headers=env.headers
    )

    assert listed.json() == []
    assert refused.status_code == 404 and "Wartend" not in refused.text


def test_foreign_people_and_users_answer_404(env: Env) -> None:
    """A person of another club and a login who belongs to another club's group are unknown."""
    foreign_person = RegisterPerson(
        account_id=env.foreign.account_id, member_number="1", last_name="Fremd"
    )
    env.db.add(foreign_person)
    foreign_user = make_user(env.db, "Fremder Login")
    add_member(env.db, env.foreign, foreign_user, Role.MEMBER)
    own = env.person("1", "Anna", "Beispiel")
    env.db.commit()

    for method, path in (
        ("post", person_path(foreign_person.id, "access-link")),
        ("delete", person_path(foreign_person.id, "access-link")),
        ("delete", person_path(foreign_person.id, "user")),
    ):
        assert getattr(env.client, method)(path, headers=env.headers).status_code == 404
    put = env.client.put(
        person_path(foreign_person.id, "user"),
        json={"user_id": str(make_member(env, "Y").id)},
        headers=env.headers,
    )
    assert put.status_code == 404
    hidden = env.client.put(
        person_path(own.id, "user"), json={"user_id": str(foreign_user.id)}, headers=env.headers
    )
    assert hidden.status_code == 404 and "Fremd" not in hidden.text
    listed = env.client.get(f"{BASE}/users", params={"q": "Fremder"}, headers=env.headers)
    assert listed.json() == []


def test_without_the_edit_right_the_routes_are_refused(env: Env) -> None:
    """A member who may only read gets 403 on every route, a group with the module off 404."""
    person = env.person("1", "Anna", "Beispiel")
    user = make_member(env, "Anna Login")
    env.db.commit()
    routes = (
        ("post", person_path(person.id, "access-link"), {}),
        ("delete", person_path(person.id, "access-link"), {}),
        ("get", f"{BASE}/users", {}),
        ("put", person_path(person.id, "user"), {"json": {"user_id": str(user.id)}}),
        ("delete", person_path(person.id, "user"), {}),
    )
    env.give(COMMITTEE_KEY)
    for method, path, kwargs in routes:
        response = getattr(env.client, method)(path, headers=env.headers, **kwargs)
        assert response.status_code == 403, (method, path)
    env.give("mitglieder")
    env.group.enabled_modules = []
    env.db.commit()
    for method, path, kwargs in routes:
        response = getattr(env.client, method)(path, headers=env.headers, **kwargs)
        assert response.status_code == 404, (method, path)
    assert env.db.scalars(select(RegisterAccessLink)).all() == []
