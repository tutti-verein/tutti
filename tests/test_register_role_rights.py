# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of who may hand out a role through the card index (#1047).

A function that points at a role gives its holder the rights of that role. Whoever only keeps the
card index may therefore end such a function, but neither give or extend it nor link a login to
its holder; that needs ``gruppe.rollen`` in the group of the role, as giving the role by hand does.
All names are invented.
"""

import uuid
from collections.abc import Callable
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer
from tests.factories import add_member, make_user
from tests.helpers import log_in
from tests.register_link_helpers import keeper_context, make_person
from tests.test_register_function_roles import Setup, idp  # noqa: F401
from tutti.access import ROLES_ADMIN, GroupContext
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.roles import BOARD_KEY, standard_role
from tutti.models import RegisterAccessLink, RegisterFunctionPeriod, RegisterPerson, Role, User
from tutti.modules.mitglieder import periods
from tutti.modules.mitglieder.access_links import claim_link, create_link
from tutti.modules.mitglieder.people import RegisterPersonError
from tutti.modules.mitglieder.user_link import UserLinkError, link_user, unlink_user


@pytest.fixture
def club(db_session: Session) -> Setup:
    """Builds the club whose function "Kassier(in)" gives the role of the board.

    :param db_session: Database session of the test.
    :return: The club with a linked member.
    """
    setup = Setup(db_session)
    setup.function.role_id = standard_role(db_session, setup.group.id, BOARD_KEY).id
    db_session.commit()
    return setup


def owner_context(club: Setup) -> GroupContext:
    """Builds the context of the board member, who may manage roles.

    :param club: The club of the test.
    :return: The context.
    """
    ctx = keeper_context(club.db, club.group)
    return GroupContext(
        club.group, club.owner, club.owner_membership, ctx.permissions | {ROLES_ADMIN}
    )


def refused(club: Setup, action: Callable[[], object]) -> str:
    """Runs an action that has to be refused and checks that the member got no rights.

    :param club: The club of the test.
    :param action: The call of the service.
    :return: The message.
    """
    before = club.roles()
    with pytest.raises((RegisterPersonError, UserLinkError)) as error:
        action()
    assert error.value.status == 403
    club.db.rollback()
    assert club.roles() == before
    return str(error.value)


def test_keeper_cannot_give_a_function_with_a_role(club: Setup) -> None:
    """Neither a new period nor a switch nor a new value on an old period hands out the role."""
    ctx = keeper_context(club.db, club.group)
    plain = club.make_function("Fahnenträger(in)", None)
    old = club.hold(plain)
    club.db.commit()
    add = {"ref_id": club.function.id, "valid_from": today()}
    text = refused(club, lambda: periods.add_period(club.db, ctx, club.person, "functions", **add))
    assert "Vorstand" in text
    refused(
        club,
        lambda: periods.switch_period(
            club.db, ctx, club.person, "functions", ref_id=club.function.id, on=today()
        ),
    )
    refused(
        club,
        lambda: periods.update_period(
            club.db, ctx, club.person, "functions", old, {"ref_id": club.function.id}
        ),
    )
    # A function without a role stays everyday work
    periods.add_period(club.db, ctx, club.person, "functions", ref_id=plain.id, valid_from=today())


def test_keeper_may_end_but_not_extend_such_a_function(club: Setup) -> None:
    """Ending takes rights away and stays with the keeper; reopening or an earlier start gives."""
    ctx = keeper_context(club.db, club.group)
    row = club.hold()
    club.db.commit()
    yesterday = today() - timedelta(days=1)
    change = periods.update_period
    change(club.db, ctx, club.person, "functions", row, {"valid_to": yesterday})
    club.db.commit()
    assert "Vorstand" not in club.roles()
    for longer in (
        {"valid_to": None},
        {"valid_to": today()},
        {"valid_to": today() + timedelta(days=9), "valid_from": today() + timedelta(days=2)},
    ):
        refused(
            club,
            lambda changes=longer: change(club.db, ctx, club.person, "functions", row, changes),
        )
    change(club.db, ctx, club.person, "functions", row, {"remark": "Übergabe erledigt"})
    periods.delete_period(club.db, ctx, club.person, "functions", row)
    club.db.commit()
    assert club.db.get(RegisterFunctionPeriod, row.id) is None


def test_keeper_enters_and_corrects_the_offices_of_the_past(club: Setup) -> None:
    """A period that is over gives nothing but counts for the honours."""
    ctx = keeper_context(club.db, club.group)
    added = periods.add_period(
        club.db,
        ctx,
        club.person,
        "functions",
        ref_id=club.function.id,
        valid_from=date(1995, 1, 1),
        valid_to=date(2003, 12, 31),
    )
    changes = {"valid_from": date(1994, 1, 1), "valid_to": date(2004, 12, 31)}
    row = club.db.get(RegisterFunctionPeriod, added.period.id)
    periods.update_period(club.db, ctx, club.person, "functions", row, changes)
    club.db.commit()
    assert "Vorstand" not in club.roles()


def test_board_gives_the_function_and_the_role_comes_with_it(club: Setup) -> None:
    """Whoever may give the role by hand gives it through the function too."""
    periods.add_period(
        club.db,
        owner_context(club),
        club.person,
        "functions",
        ref_id=club.function.id,
        valid_from=today(),
    )
    club.db.commit()
    assert "Vorstand" in club.roles()


def test_keeper_cannot_link_a_login_to_the_holder_of_a_role(club: Setup) -> None:
    """The link decides who gets the rights, so it needs the same right; also for a later start."""
    ctx = keeper_context(club.db, club.group)
    other = make_person(club.db, club.account, "2")
    login = make_user(club.db, "Otto Login")
    row = club.hold(person=other, valid_from=today() + timedelta(days=5))
    club.db.commit()
    refused(club, lambda: link_user(club.db, ctx, other, login.id))
    refused(club, lambda: create_link(club.db, ctx, other))
    link_user(club.db, owner_context(club), other, login.id)
    club.db.commit()
    # Cutting the link only takes rights away
    unlink_user(club.db, ctx, other)
    row.valid_from = today() - timedelta(days=9)
    row.valid_to = today() - timedelta(days=1)
    club.db.commit()
    link_user(club.db, ctx, other, login.id)
    assert other.user_id == login.id


def test_link_made_before_the_function_does_not_carry_the_role(club: Setup) -> None:
    """The right of whoever made the access link counts on the day it is used."""
    ctx = keeper_context(club.db, club.group)
    other = make_person(club.db, club.account, "2")
    login = make_user(club.db, "Otto Login")
    link, _token = create_link(club.db, ctx, other)
    club.hold(person=other)
    club.db.commit()
    link_id = link.id
    refused(club, lambda: claim_link(club.db, club.db.get(RegisterAccessLink, link_id), login))
    assert club.db.get(RegisterAccessLink, link_id).used_at is None
    link, _token = create_link(club.db, owner_context(club), other)
    club.db.commit()
    claim_link(club.db, link, login)
    assert other.user_id == login.id


def test_form_shows_the_reason_and_saves_nothing(
    club: Setup, client: TestClient, settings: Settings
) -> None:
    """The keeper sees which role is behind the function; the period is not saved."""
    keeper: User = make_user(club.db, "Mia Wart")
    add_member(club.db, club.group, keeper, Role.MEMBER, extra_roles=("mitglieder",))
    log_in(client, keeper, settings)
    sheet = f"/g/kapelle/register/people/{club.person.id}"
    data = {"value_id": str(club.function.id), "valid_from": today().isoformat()}
    page = client.post(f"{sheet}/periods/functions", data=data)
    assert page.status_code == 200
    assert "Mit dieser Funktion ist die Rolle „Vorstand“ verbunden." in page.text
    assert club.db.query(RegisterFunctionPeriod).count() == 0
    assert "Vorstand" not in club.roles()


# --- An app admin the token of an app names, but no login in the browser (#1263) ------------------


def holder_of_the_role(club: Setup) -> str:
    """Adds a person without a login whose function gives the role.

    :param club: The club of the test.
    :return: Path of the access link of the person in the API.
    """
    person = make_person(club.db, club.account, "2")
    club.hold(person=person)
    club.db.commit()
    return f"/api/v1/g/kapelle/register/people/{person.id}/access-link"


def path_id(path: str) -> uuid.UUID:
    """Reads the id of the person from the path of their access link.

    :param path: The path of ``holder_of_the_role``.
    :return: The id.
    """
    return uuid.UUID(path.split("/")[-2])


def test_admin_by_the_token_alone_is_refused_before_the_link_exists(
    club: Setup,
    client: TestClient,
    idp: FakeIdp,  # noqa: F811
    settings: Settings,
) -> None:
    """The answer says what to do; after a login in the browser the link works to the end."""
    path = holder_of_the_role(club)
    admin = make_user(club.db, "Ada Admin")
    open_link, _token = create_link(
        club.db, owner_context(club), club.db.get(RegisterPerson, path_id(path))
    )
    club.db.commit()
    headers = bearer(idp.token(sub=admin.oidc_subject, email=admin.email, groups=["tutti-admins"]))

    answer = client.post(path, headers=headers)

    assert answer.status_code == 403
    assert "im Browser" in answer.json()["detail"]["message"]
    club.db.expire_all()
    # The link somebody else made stays the only one and goes on working
    assert club.db.scalars(select(RegisterAccessLink)).all() == [open_link]
    assert open_link.revoked_at is None

    admin.is_admin = True
    club.db.commit()
    made = client.post(path, headers=headers)
    assert made.status_code == 201
    login = make_user(club.db, "Otto Login")
    log_in(client, login, settings)
    client.post("/register/link/" + made.json()["url"].rsplit("/", 1)[1])
    club.db.expire_all()
    assert club.db.get(RegisterPerson, path_id(path)).user_id == login.id


def test_admin_by_the_token_counts_by_the_roles_and_only_where_a_role_is_given(
    club: Setup,
    client: TestClient,
    idp: FakeIdp,  # noqa: F811
) -> None:
    """A role of their own in the group is enough, and other people need no role at all."""
    path = holder_of_the_role(club)
    plain = make_person(club.db, club.account, "3")
    club.db.commit()
    admin = make_user(club.db, "Ada Admin")
    club.db.commit()
    headers = bearer(idp.token(sub=admin.oidc_subject, email=admin.email, groups=["tutti-admins"]))

    other = path.replace(str(path_id(path)), str(plain.id))
    assert client.post(other, headers=headers).status_code == 201
    assert client.post(path, headers=headers).status_code == 403

    add_member(club.db, club.group, admin, Role.MEMBER, extra_roles=("board",))
    club.db.commit()
    assert client.post(path, headers=headers).status_code == 201


def test_token_without_the_admin_group_does_not_lean_on_the_stored_right(
    club: Setup,
    client: TestClient,
    idp: FakeIdp,  # noqa: F811
) -> None:
    """Both the request and the later use have to allow it."""
    path = holder_of_the_role(club)
    admin = make_user(club.db, "Ada Admin", is_admin=True)
    add_member(club.db, club.group, admin, Role.MEMBER, extra_roles=("mitglieder",))
    club.db.commit()
    headers = bearer(idp.token(sub=admin.oidc_subject, email=admin.email))

    answer = client.post(path, headers=headers)

    assert answer.status_code == 403
    assert "Rollen und Rechte" in answer.json()["detail"]["message"]
    assert club.db.scalar(select(func.count()).select_from(RegisterAccessLink)) == 0


def test_admin_of_the_browser_login_makes_a_link_on_the_page(
    club: Setup, client: TestClient, settings: Settings
) -> None:
    """The app admin still holds every right in every group, also without a role."""
    path = holder_of_the_role(club)
    log_in(client, make_user(club.db, "Ada Admin", is_admin=True), settings)

    page = client.post(f"/g/kapelle/register/people/{path_id(path)}/access-link")

    assert page.status_code == 200
    link = club.db.scalars(select(RegisterAccessLink)).one()
    login = make_user(club.db, "Otto Login")
    claim_link(club.db, link, login)
    assert club.db.get(RegisterPerson, path_id(path)).user_id == login.id
