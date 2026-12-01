# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the start group (#255): the start page opens the only or the chosen group.

The profile of a group sets or clears the start group, ``/?all=1`` always shows the list, and a
start group the user no longer sees is ignored.
"""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.groups.accounts import add_owner
from tutti.models import Role


def test_only_group_opens_at_the_start(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """With one group there is nothing to choose."""
    user = make_user(db_session, "Mia")
    group = make_group(db_session, "beispielstadt", "Stadtkapelle Beispielstadt")
    add_member(db_session, group, user, Role.MEMBER)
    log_in(client, user, settings)

    response = client.get("/", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/g/beispielstadt"


def test_several_groups_show_the_list(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Without a start group the user chooses on the start page."""
    user = make_user(db_session, "Mia")
    for slug in ("beispielstadt", "musterhausen"):
        add_member(db_session, make_group(db_session, slug), user, Role.MEMBER)
    log_in(client, user, settings)

    response = client.get("/", follow_redirects=False)

    assert response.status_code == 200
    assert "/g/beispielstadt" in response.text and "/g/musterhausen" in response.text


def test_no_group_shows_the_hint(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """A new user without a group stays on the start page."""
    user = make_user(db_session, "Neu")
    log_in(client, user, settings)

    response = client.get("/", follow_redirects=False)

    assert response.status_code == 200
    assert "noch in keiner Gruppe" in response.text


def test_owner_of_an_account_keeps_the_list(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The link to the account is on the start page, so one group does not hide it."""
    user = make_user(db_session, "Olga")
    group = make_group(db_session, "beispielstadt")
    add_member(db_session, group, user, Role.EDITOR)
    add_owner(db_session, group.account, user)
    db_session.commit()
    log_in(client, user, settings)

    assert client.get("/", follow_redirects=False).status_code == 200


def test_start_group_from_the_profile_opens_at_the_start(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The profile makes a group the start group and takes it back."""
    user = make_user(db_session, "Mia")
    first = make_group(db_session, "beispielstadt")
    second = make_group(db_session, "musterhausen")
    add_member(db_session, first, user, Role.MEMBER)
    add_member(db_session, second, user, Role.MEMBER)
    log_in(client, user, settings)

    saved = client.post(
        "/g/musterhausen/profile/start-group", data={"start": "true"}, follow_redirects=False
    )
    assert saved.status_code == 303
    assert "beim Start öffnen" not in client.get("/g/musterhausen/profile").text
    response = client.get("/", follow_redirects=False)
    assert response.headers["location"] == "/g/musterhausen"
    assert client.get("/?all=1", follow_redirects=False).status_code == 200

    client.post("/g/musterhausen/profile/start-group", data={"start": "false"})
    assert client.get("/", follow_redirects=False).status_code == 200


def test_clearing_in_another_group_keeps_the_start_group(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Only the profile of the start group itself takes it back."""
    user = make_user(db_session, "Mia")
    add_member(db_session, make_group(db_session, "beispielstadt"), user, Role.MEMBER)
    add_member(db_session, make_group(db_session, "musterhausen"), user, Role.MEMBER)
    log_in(client, user, settings)
    client.post("/g/musterhausen/profile/start-group", data={"start": "true"})

    client.post("/g/beispielstadt/profile/start-group", data={"start": "false"})

    assert client.get("/", follow_redirects=False).headers["location"] == "/g/musterhausen"


def test_start_group_left_is_ignored(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """A start group the user left no longer opens."""
    user = make_user(db_session, "Mia")
    add_member(db_session, make_group(db_session, "beispielstadt"), user, Role.MEMBER)
    gone = make_group(db_session, "musterhausen")
    user.default_group_id = gone.id
    db_session.commit()
    log_in(client, user, settings)

    response = client.get("/", follow_redirects=False)

    # The only group still visible opens instead
    assert response.headers["location"] == "/g/beispielstadt"


def test_start_group_needs_a_membership(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Non-members get 404, as for every profile route."""
    user = make_user(db_session, "Mia")
    make_group(db_session, "beispielstadt")
    log_in(client, user, settings)

    response = client.post("/g/beispielstadt/profile/start-group", data={"start": "true"})

    assert response.status_code == 404
