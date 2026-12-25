# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests that what the tools promise not to do is locked in the API as well (#1048, #1078).

``call_api`` reaches every route of the group, so a sentence in the description of a tool protects
nothing by itself. Each test asks for the change through ``call_api`` as a member who may do it in
Tutti, expects 403 and checks that nothing was saved. What concerns a closed cash register and the
IBAN of a money account is tested with their tools (``test_mcp_cash_tools.py``,
``test_mcp_accounting_setup.py``, #1124). All names are invented.
"""

from datetime import timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import make_group, make_user
from tests.test_mcp_committee_meetings import assembly_meeting
from tests.test_mcp_committee_tools import api, run
from tests.test_mcp_committee_write import september
from tests.test_mcp_server import error_text, idp, mcp_client, member  # noqa: F401
from tutti import data_crypto
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.roles import BOARD_KEY, standard_role
from tutti.models import (
    AccountModuleGroup,
    CommitteeMeeting,
    Group,
    RegisterAccessLink,
    RegisterBankAccount,
    RegisterFunctionPeriod,
    RegisterPerson,
    RegisterValue,
    Role,
    ValueKind,
)
from tutti.modules import switch_modules


@pytest.fixture
def anna(db_session: Session) -> RegisterPerson:
    """Creates the group and a person; the member of the token keeps the card index and the roles.

    :param db_session: Database session of the test.
    :return: The person.
    """
    group = make_group(db_session, "beispielstadt", "Stadtkapelle Beispielstadt")
    switch_modules(db_session, group, {"mitglieder"})
    member(db_session, group, Role.MEMBER, extra_roles=("mitglieder", BOARD_KEY))
    person = RegisterPerson(
        account_id=group.account_id, member_number="1", first_name="Anna", last_name="Beispiel"
    )
    db_session.add(person)
    db_session.commit()
    return person


def function(db: Session, name: str, *, with_role: bool) -> RegisterValue:
    """Creates a function of the club of the test.

    :param db: Database session.
    :param name: Its name.
    :param with_role: Whether it gives the role of the board.
    :return: The value.
    """
    group = db.scalars(select(Group)).one()
    value = RegisterValue(account_id=group.account_id, kind=ValueKind.FUNCTION, name=name)
    if with_role:
        value.role_id = standard_role(db, group.id, BOARD_KEY).id
    db.add(value)
    db.commit()
    return value


def refuse(client: TestClient, provider: FakeIdp, method: str, path: str, **body: Any) -> None:
    """Calls a route through ``call_api`` and expects the answer for an assistant.

    :param client: Client of the MCP app.
    :param provider: The fake provider.
    :param method: HTTP method.
    :param path: Path below the group.
    :param body: Body of the request.
    """
    text = error_text(api(client, provider, method, path, **({"body": body} if body else {})))
    assert "403" in text and "KI-Assistenten" in text, text


def test_functions_with_a_role_are_closed(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,  # noqa: F811
    anna: RegisterPerson,
) -> None:
    """An assistant neither gives nor changes nor ends a function that gives a role."""
    board = function(db_session, "Obmann", with_role=True)
    plain = function(db_session, "Fahnenträger", with_role=False)
    held = [
        RegisterFunctionPeriod(
            person_id=anna.id, value_id=value.id, valid_from=today() - timedelta(days=30)
        )
        for value in (board, plain)
    ]
    db_session.add_all(held)
    db_session.commit()
    path = f"/register/people/{anna.id}/functions"
    with mcp_client(app, settings, db_session, idp) as client:
        refuse(client, idp, "POST", path, value_id=str(board.id))
        refuse(
            client, idp, "POST", f"{path}/switch", value_id=str(board.id), period_id=str(held[1].id)
        )
        refuse(
            client, idp, "POST", f"{path}/switch", value_id=str(plain.id), period_id=str(held[0].id)
        )
        refuse(client, idp, "PATCH", f"{path}/{held[0].id}", valid_to=today().isoformat())
        refuse(client, idp, "PATCH", f"{path}/{held[1].id}", value_id=str(board.id))
        refuse(client, idp, "DELETE", f"{path}/{held[0].id}")
        # A function without a role stays open to the assistant
        done = api(
            client,
            idp,
            "PATCH",
            f"{path}/{held[1].id}",
            body={"valid_to": today().isoformat()},
        )
        assert not done["isError"], done
    db_session.expire_all()
    rows = {row.value_id: row for row in db_session.scalars(select(RegisterFunctionPeriod))}
    assert len(rows) == 2 and rows[board.id].valid_to is None
    assert rows[plain.id].valid_to == today()


def test_role_of_a_function_is_closed(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,  # noqa: F811
    anna: RegisterPerson,
) -> None:
    """Every holder would get or lose the role; the name of the function stays open."""
    board = function(db_session, "Obmann", with_role=True)
    plain = function(db_session, "Fahnenträger", with_role=False)
    role = board.role_id
    with mcp_client(app, settings, db_session, idp) as client:
        refuse(client, idp, "PATCH", f"/register/values/{plain.id}", role_id=str(role))
        refuse(client, idp, "PATCH", f"/register/values/{board.id}", role_id=None)
        body = {"kind": "function", "name": "Beirat", "role_id": str(role)}
        refuse(client, idp, "POST", "/register/values", **body)
        done = api(
            client,
            idp,
            "PATCH",
            f"/register/values/{board.id}",
            body={"name": "Vorsitz", "role_id": str(role)},
        )
        assert not done["isError"], done
    db_session.expire_all()
    assert (board.name, board.role_id, plain.role_id) == ("Vorsitz", role, None)


def test_login_of_a_person_with_a_role_is_closed(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,  # noqa: F811
    anna: RegisterPerson,
) -> None:
    """Linking, cutting the link and the access link would give or take the role as well."""
    login = make_user(db_session, "Anna Login")
    board = function(db_session, "Obmann", with_role=True)
    db_session.add(
        RegisterFunctionPeriod(
            person_id=anna.id, value_id=board.id, valid_from=today() + timedelta(days=3)
        )
    )
    db_session.commit()
    path = f"/register/people/{anna.id}"
    with mcp_client(app, settings, db_session, idp) as client:
        refuse(client, idp, "PUT", f"{path}/user", user_id=str(login.id))
        refuse(client, idp, "POST", f"{path}/access-link")
        db_session.expire_all()
        assert anna.user_id is None
        assert db_session.scalars(select(RegisterAccessLink)).all() == []
        anna.user_id = login.id
        db_session.commit()
        refuse(client, idp, "DELETE", f"{path}/user")
    db_session.expire_all()
    assert anna.user_id == login.id


def test_iban_of_a_member_is_closed(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,  # noqa: F811
    anna: RegisterPerson,
) -> None:
    """The IBAN is typed by a person; the other bank data stay open to the assistant."""
    settings.data_encryption_key = SecretStr(data_crypto.new_key())
    path = f"/register/people/{anna.id}/bank"
    with mcp_client(app, settings, db_session, idp) as client:
        refuse(client, idp, "PATCH", path, iban="DE89370400440532013000")
        refuse(client, idp, "PATCH", path, iban=None)
        assert db_session.scalars(select(RegisterBankAccount)).all() == []
        done = api(client, idp, "PATCH", path, body={"payment_method": "transfer"})
        assert not done["isError"], done


def test_day_of_the_announcement_is_closed(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,  # noqa: F811
) -> None:
    """Neither a new nor an existing general meeting gets the day from an assistant."""
    general = assembly_meeting(db_session, september(db_session))
    day = today().isoformat()
    count = len(db_session.scalars(select(CommitteeMeeting)).all())
    with mcp_client(app, settings, db_session, idp) as client:
        refuse(client, idp, "PATCH", f"/committee/meetings/{general.id}", published_on=day)
        refuse(
            client,
            idp,
            "POST",
            "/committee/meetings",
            title="Mitgliederversammlung",
            day=day,
            published_on=day,
        )
    db_session.expire_all()
    assert general.published_on is None
    assert len(db_session.scalars(select(CommitteeMeeting)).all()) == count


def test_access_link_and_deletion_of_a_person_are_closed(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,  # noqa: F811
    anna: RegisterPerson,
) -> None:
    """Also without a role an assistant gets no link that takes a login, and deletes nobody."""
    path = f"/register/people/{anna.id}"
    with mcp_client(app, settings, db_session, idp) as client:
        refuse(client, idp, "POST", f"{path}/access-link")
        refuse(client, idp, "DELETE", path)
        refuse(client, idp, "POST", f"/register/privacy/{anna.id}/erase")
    db_session.expire_all()
    assert db_session.scalars(select(RegisterAccessLink)).all() == []
    assert db_session.get(RegisterPerson, anna.id).erased_on is None


def test_deletion_of_bank_data_is_closed(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,  # noqa: F811
    anna: RegisterPerson,
) -> None:
    """The bank data of a member stay, a person removes them."""
    settings.data_encryption_key = SecretStr(data_crypto.new_key())
    path = f"/register/people/{anna.id}/bank"
    with mcp_client(app, settings, db_session, idp) as client:
        done = api(client, idp, "PATCH", path, body={"payment_method": "transfer"})
        assert not done["isError"], done
        refuse(client, idp, "DELETE", path)
    assert len(db_session.scalars(select(RegisterBankAccount)).all()) == 1


def test_first_switch_on_of_the_bookkeeping_is_closed(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,  # noqa: F811
    anna: RegisterPerson,
) -> None:
    """Which group keeps the books is decided by a person; later the switch is an ordinary one."""
    group = db_session.scalars(select(Group)).one()
    path = "/settings/modules"
    with mcp_client(app, settings, db_session, idp) as client:
        wanted = {"group": "beispielstadt", "modules": ["mitglieder", "buchhaltung"]}
        plan = run(client, idp, "set_group_modules", wanted)
        assert "Buchhaltung" in plan["hint"]
        refuse(client, idp, "PUT", path, modules=["mitglieder", "buchhaltung"])
        assert db_session.scalars(select(AccountModuleGroup)).all() == []
        plain = api(client, idp, "PUT", path, body={"modules": ["mitglieder", "noten"]})
        assert not plain["isError"], plain

        db_session.expire_all()
        switch_modules(db_session, group, ["mitglieder", "buchhaltung"])
        switch_modules(db_session, group, ["mitglieder"])
        db_session.commit()
        again = api(client, idp, "PUT", path, body={"modules": ["mitglieder", "buchhaltung"]})
        assert not again["isError"], again
    db_session.expire_all()
    assert "buchhaltung" in group.enabled_modules
