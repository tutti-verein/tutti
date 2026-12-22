# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the MCP tools of the shared instrument list and its synonyms (#920)."""

# ruff: noqa: F811

import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import make_group
from tests.test_mcp_committee_tools import run
from tests.test_mcp_server import (
    call_tool,
    error_text,
    idp,  # noqa: F401
    mcp_client,
    member,
    token,
)
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.models import Instrument, InstrumentSynonym, Role, User

GROUP = {"group": "beispielstadt"}


@pytest.fixture
def editor(db_session: Session) -> object:
    """Makes the MCP user an editor (writes in the score archive) of a group.

    :param db_session: Database session of the test.
    :return: The group.
    """
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR)
    db_session.commit()
    return group


def names(db: Session) -> list[str]:
    """Lists the instrument names in list order.

    :param db: Database session of the test.
    :return: Names ordered by ``sort_order``.
    """
    db.expire_all()
    return list(db.scalars(select(Instrument.name).order_by(Instrument.sort_order)))


def test_list_instruments_shows_registers_and_synonyms(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, editor: object
) -> None:
    """The list comes in score order with the register and whether the group may change it."""
    with mcp_client(app, settings, db_session, idp) as client:
        answer = run(client, idp, "list_instruments", GROUP)

    assert answer["can_add"] is True
    assert answer["count"] == len(names(db_session))
    assert [item["name"] for item in answer["instruments"]] == names(db_session)
    assert {"id", "name", "section", "synonyms"} <= set(answer["instruments"][0])


def test_add_instrument_plans_by_default_and_writes_with_dry_run_false(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, editor: object
) -> None:
    """The plan changes nothing; the real run adds the instrument at the top."""
    with mcp_client(app, settings, db_session, idp) as client:
        plan = run(client, idp, "add_instrument", {**GROUP, "name": "Alphorn", "after": "start"})
        before = names(db_session)
        done = run(
            client,
            idp,
            "add_instrument",
            {**GROUP, "name": "Alphorn", "section": "blech", "after": "start", "dry_run": False},
        )

    assert plan["dry_run"] is True and plan["written"] is False
    assert "Alphorn" not in before
    assert done["written"] is True and done["instrument"]["section"] == "blech"
    assert names(db_session)[0] == "Alphorn"


def test_add_instrument_refuses_a_name_that_exists(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, editor: object
) -> None:
    """The dry run reports the 400 of the real run for a name the list has."""
    taken = names(db_session)[0]
    with mcp_client(app, settings, db_session, idp) as client:
        result = call_tool(client, token(idp), "add_instrument", {**GROUP, "name": taken.upper()})

    assert "400" in error_text(result)


def test_move_order_and_section_change_the_list(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, editor: object
) -> None:
    """Moving, ordering and sorting into a register work by name, the dry run first plans."""
    first, second, third = names(db_session)[:3]
    with mcp_client(app, settings, db_session, idp) as client:
        planned = run(
            client, idp, "move_instrument", {**GROUP, "instrument": second, "direction": "up"}
        )
        moved = run(
            client,
            idp,
            "move_instrument",
            {**GROUP, "instrument": second, "direction": "up", "dry_run": False},
        )
        ordered = run(
            client,
            idp,
            "order_instruments",
            {**GROUP, "instruments": [third, first], "dry_run": False},
        )
        sorted_into = run(
            client,
            idp,
            "update_instrument",
            {**GROUP, "instrument": third, "section": "holz", "dry_run": False},
        )

    assert planned["written"] is False
    assert moved["order"][0] == second
    assert ordered["order"][:2] == [third, first]
    assert sorted_into["instrument"]["section"] == "holz"


def test_synonyms_are_added_and_removed_in_the_own_account_only(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, editor: object
) -> None:
    """A synonym of the own account goes; a standard synonym is not found (404)."""
    horn = db_session.scalars(select(Instrument).order_by(Instrument.sort_order)).all()[3]
    db_session.add(
        InstrumentSynonym(instrument_id=horn.id, synonym="Standardwort", account_id=None)
    )
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as client:
        added = run(
            client,
            idp,
            "add_instrument_synonym",
            {**GROUP, "instrument": horn.name, "synonym": "Waldhorn-Eigen", "dry_run": False},
        )
        refused = call_tool(
            client,
            token(idp),
            "delete_instrument_synonym",
            {**GROUP, "instrument": horn.name, "synonym": "Standardwort", "dry_run": False},
        )
        removed = run(
            client,
            idp,
            "delete_instrument_synonym",
            {**GROUP, "instrument": horn.name, "synonym": "waldhorn-eigen", "dry_run": False},
        )

    assert any(s["scope"] == "own" for s in added["instrument"]["synonyms"])
    assert "404" in error_text(refused)
    assert removed["deleted"] == "Waldhorn-Eigen"


def test_several_accounts_make_the_list_read_only_for_the_group(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, editor: object
) -> None:
    """With a second account the tools refuse changes of the list itself with 403."""
    create_account(
        db_session, "Zweit", [User(oidc_subject="z", display_name="Z", email="z@example.org")]
    )
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as client:
        listing = run(client, idp, "list_instruments", GROUP)
        refused = call_tool(client, token(idp), "add_instrument", {**GROUP, "name": "Neu"})

    assert listing["can_add"] is False
    assert "403" in error_text(refused)
