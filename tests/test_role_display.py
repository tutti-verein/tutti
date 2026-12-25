# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the names of the own roles on the start page of a group and in /api/v1/me (#535).

The start page showed only the level of ``Membership.role`` (Notenwart or Mitglied), so a member
of the board read "Mitglied". It now lists every role held, "Mitglied" only without another one.
"""

import re

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.groups.roles import held_role_names, standard_role
from tutti.models import GroupRole, Role


def shown_roles(page: str) -> list[str]:
    """Reads the role badges of the page head of a group overview.

    :param page: HTML of ``/g/<slug>``.
    :return: Texts of the badges after "Deine Rolle(n):".
    """
    line = re.search(r"Deine Rollen?:</span>(.*?)</p>", page, re.S)
    assert line, "no role line on the page"
    return re.findall(r'<span class="nw-badge">([^<]+)</span>', line.group(1))


def test_a_plain_member_reads_mitglied(db_session: Session) -> None:
    """A member with only the member role is named „Mitglied“."""
    group = make_group(db_session, "beispielstadt", "Beispielstadt")
    membership = add_member(db_session, group, make_user(db_session, "Max"))

    assert held_role_names(membership.roles) == ["Mitglied"]


def test_the_board_is_named_without_mitglied(db_session: Session) -> None:
    """The board hides the member role it holds as well."""
    group = make_group(db_session, "beispielstadt", "Beispielstadt")
    membership = add_member(
        db_session, group, make_user(db_session, "Vera"), extra_roles=("board",)
    )

    assert held_role_names(membership.roles) == ["Vorstand"]


def test_several_roles_follow_the_order_of_the_role_editor(db_session: Session) -> None:
    """Board, module roles in catalog order, then own roles of the group."""
    group = make_group(db_session, "beispielstadt", "Beispielstadt")
    membership = add_member(
        db_session,
        group,
        make_user(db_session, "Vera"),
        Role.EDITOR,
        extra_roles=("inventar", "board"),
    )
    own = GroupRole(group_id=group.id, name="Zeugwart")
    db_session.add(own)
    membership.roles.append(own)
    db_session.commit()

    assert held_role_names(membership.roles) == [
        "Vorstand",
        "Notenwart",
        "Inventarwart",
        "Zeugwart",
    ]


def test_start_page_names_the_board(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The case of the issue: the board reads „Vorstand“, not „Mitglied“."""
    group = make_group(db_session, "beispielstadt", "Beispielstadt")
    user = make_user(db_session, "Vera")
    add_member(db_session, group, user, extra_roles=("board",))
    log_in(client, user, settings)

    page = client.get("/g/beispielstadt").text

    assert "Deine Rolle:" in page
    assert shown_roles(page) == ["Vorstand"]


def test_start_page_lists_every_role(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Several roles appear as one badge each, under „Deine Rollen“."""
    group = make_group(db_session, "beispielstadt", "Beispielstadt")
    user = make_user(db_session, "Vera")
    add_member(db_session, group, user, Role.EDITOR, extra_roles=("board", "inventar"))
    log_in(client, user, settings)

    page = client.get("/g/beispielstadt").text

    assert "Deine Rollen:" in page
    assert shown_roles(page) == ["Vorstand", "Notenwart", "Inventarwart"]


def test_start_page_of_a_plain_member(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """A plain member still reads „Mitglied“."""
    group = make_group(db_session, "beispielstadt", "Beispielstadt")
    user = make_user(db_session, "Max")
    add_member(db_session, group, user)
    log_in(client, user, settings)

    assert shown_roles(client.get("/g/beispielstadt").text) == ["Mitglied"]


def test_app_admin_outside_the_group_gets_no_role_line(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The app admin without membership keeps the sentence about holding every right."""
    make_group(db_session, "beispielstadt", "Beispielstadt")
    log_in(client, make_user(db_session, "Ada", is_admin=True), settings)

    page = client.get("/g/beispielstadt").text

    assert "Deine Rolle" not in page
    assert "als App-Admin hast du alle Rechte" in page


def test_me_names_the_roles_of_each_group(
    app: FastAPI, client: TestClient, settings: Settings, db_session: Session
) -> None:
    """GET /me lists role_names per group next to the unchanged level in role."""
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    board = make_group(db_session, "beispielstadt", "Beispielstadt")
    plain = make_group(db_session, "musterhausen", "Musterhausen")
    membership = api_member(db_session, board)
    membership.roles.append(standard_role(db_session, board.id, "board"))
    db_session.commit()
    api_member(db_session, plain)

    body = client.get("/api/v1/me", headers=bearer(idp.token())).json()

    assert [(g["slug"], g["role"], g["role_names"]) for g in body["groups"]] == [
        ("beispielstadt", "member", ["Vorstand"]),
        ("musterhausen", "member", ["Mitglied"]),
    ]


def test_start_page_falls_back_to_mitglied_without_any_role(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """A membership that lost every role still shows „Mitglied“ instead of an empty line."""
    group = make_group(db_session, "beispielstadt", "Beispielstadt")
    user = make_user(db_session, "Max")
    membership = add_member(db_session, group, user)
    membership.roles = []
    db_session.commit()
    log_in(client, user, settings)

    page = client.get("/g/beispielstadt").text

    assert "Deine Rolle:" in page
    assert shown_roles(page) == ["Mitglied"]
