# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the toasts shown after an action (``tutti.flash``)."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.models import Group, Role, User


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel``.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel")


def member_with_role(db: Session, group: Group, role: Role) -> User:
    """Creates a member of the group.

    :param db: Database session of the test.
    :param group: Group to join.
    :param role: Role in the group.
    :return: The member.
    """
    user = make_user(db, "Max")
    add_member(db, group, user, role)
    return user


def test_action_shows_its_message_once_on_the_next_page(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The message comes with the page after the redirect and is gone on the next load."""
    log_in(client, member_with_role(db_session, group, Role.MEMBER), settings)
    client.post(
        "/me/accent",
        data={"accent": "blue", "next": "/g/beispiel/profile"},
        follow_redirects=False,
    )

    first = client.get("/g/beispiel/profile").text
    second = client.get("/g/beispiel/profile").text

    assert "Farbe gespeichert." in first
    assert 'role="status"' in first
    assert "Farbe gespeichert." not in second


def test_page_without_a_message_has_an_empty_region(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Screen readers need the region to exist before a message is added to it."""
    log_in(client, member_with_role(db_session, group, Role.MEMBER), settings)

    page = client.get("/g/beispiel").text

    assert 'class="toast-container nw-toasts"' in page
    assert "nw-toast-success" not in page


def test_message_is_not_shown_to_another_session(
    client: TestClient, settings: Settings, db_session: Session, group: Group, app
) -> None:
    """The queue lives in the session cookie of the person who acted."""
    user = member_with_role(db_session, group, Role.MEMBER)
    log_in(client, user, settings)
    client.post("/me/accent", data={"accent": "red"}, follow_redirects=False)

    with TestClient(app) as other:
        log_in(other, user, settings)
        assert "Farbe gespeichert." not in other.get("/g/beispiel").text


def test_failed_action_shows_no_success_message(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A refused key is an error, not a saved color."""
    log_in(client, member_with_role(db_session, group, Role.MEMBER), settings)
    client.post("/me/accent", data={"accent": "pink"})

    assert "Farbe gespeichert." not in client.get("/g/beispiel").text


def test_message_text_is_escaped(
    client: TestClient, settings: Settings, db_session: Session, group: Group, app
) -> None:
    """Messages may contain user input such as names, so markup must not get through."""
    from fastapi import Request

    from tutti.flash import flash

    @app.get("/_test/flash")
    def queue(request: Request) -> str:
        flash(request, "<script>alert(1)</script>", "danger")
        return "ok"

    log_in(client, member_with_role(db_session, group, Role.MEMBER), settings)
    client.get("/_test/flash")

    page = client.get("/g/beispiel").text
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    # Errors stay until closed and are announced at once
    assert 'role="alert"' in page
    assert 'data-bs-autohide="false"' in page


def test_deleting_a_setlist_confirms_on_the_list(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The redirect after a delete lands on the list, where the toast appears."""
    from tests.factories import make_setlist

    editor = member_with_role(db_session, group, Role.EDITOR)
    setlist = make_setlist(db_session, group)
    log_in(client, editor, settings)

    client.post(f"/g/beispiel/setlists/{setlist.id}/delete", follow_redirects=False)

    assert "Setlist gelöscht." in client.get("/g/beispiel/setlists").text
