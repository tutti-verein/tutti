# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the MCP tools of the personal settings (#922)."""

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
from tutti.models import MemberInstrument, Role

GROUP = {"group": "beispielstadt"}


@pytest.fixture
def plain_member(db_session: Session) -> object:
    """Makes the MCP user a plain member of a group.

    :param db_session: Database session of the test.
    :return: The group.
    """
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.MEMBER)
    db_session.commit()
    return group


def test_settings_are_read_and_changed_after_a_dry_run(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, plain_member: object
) -> None:
    """The plan changes nothing; ``auto`` takes the language back."""
    with mcp_client(app, settings, db_session, idp) as client:
        before = run(client, idp, "get_my_settings", {})
        plan = run(client, idp, "update_my_settings", {"color_mode": "dark", "language": "en"})
        unchanged = run(client, idp, "get_my_settings", {})
        done = run(
            client,
            idp,
            "update_my_settings",
            {"color_mode": "dark", "language": "en", "dry_run": False},
        )
        back = run(client, idp, "update_my_settings", {"language": "auto", "dry_run": False})

    assert before["color_mode"] is None and before["language"] is None
    assert plan["dry_run"] is True and plan["would_set"] == {"color_mode": "dark", "language": "en"}
    assert unchanged["color_mode"] is None
    assert done["now"]["color_mode"] == "dark" and done["now"]["language"] == "en"
    assert back["now"]["language"] is None and back["now"]["color_mode"] == "dark"


def test_an_unknown_accent_is_refused(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, plain_member: object
) -> None:
    """The API answers 422, the tool passes the status on."""
    with mcp_client(app, settings, db_session, idp) as client:
        result = call_tool(
            client, token(idp), "update_my_settings", {"accent": "nope", "dry_run": False}
        )

    assert "422" in error_text(result)


def test_start_group_and_the_choices_of_the_folder(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, plain_member: object
) -> None:
    """Start group, score columns and recording links are set for the member."""
    with mcp_client(app, settings, db_session, idp) as client:
        planned = run(client, idp, "set_my_start_group", {**GROUP, "start": True})
        start = run(client, idp, "set_my_start_group", {**GROUP, "start": True, "dry_run": False})
        columns = run(
            client,
            idp,
            "set_my_score_columns",
            {**GROUP, "columns": ["status", "nope", "composer"], "dry_run": False},
        )
        recordings = run(
            client, idp, "set_my_folder_recordings", {**GROUP, "show": True, "dry_run": False}
        )
        mine = run(client, idp, "get_my_settings", {})

    assert planned["written"] is False
    assert start["start"] is True
    assert columns["columns"] == ["composer", "status"]
    assert recordings["show"] is True
    assert mine["start_group"] == "beispielstadt"
    assert mine["score_columns"] == ["composer", "status"]
    assert mine["show_recordings"] is True


def test_own_instruments_by_name(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, plain_member: object
) -> None:
    """A member adds an instrument by name without the right to write in the score archive."""
    with mcp_client(app, settings, db_session, idp) as client:
        plan = run(client, idp, "add_my_instrument", {**GROUP, "instrument": "horn", "part": "2"})
        added = run(
            client,
            idp,
            "add_my_instrument",
            {**GROUP, "instrument": "horn", "part": "2", "dry_run": False},
        )
        listed = run(client, idp, "list_my_instruments", GROUP)
        entry_id = added["entry"]["id"]
        removal = run(client, idp, "remove_my_instrument", {**GROUP, "entry_id": entry_id})
        removed = run(
            client, idp, "remove_my_instrument", {**GROUP, "entry_id": entry_id, "dry_run": False}
        )

    assert plan["written"] is False
    assert added["entry"]["instrument_name"] == "Horn" and added["entry"]["part"] == "2"
    assert listed["count"] == 1 and len(listed["options"]) > 5
    assert removal["would_remove"]["id"] == entry_id
    assert removed["removed"] == entry_id
    assert db_session.scalars(select(MemberInstrument)).all() == []


def test_unknown_instrument_and_entry_are_not_found(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, plain_member: object
) -> None:
    """A name or an entry that does not exist is a 404."""
    with mcp_client(app, settings, db_session, idp) as client:
        no_instrument = call_tool(
            client, token(idp), "add_my_instrument", {**GROUP, "instrument": "Sackpfeife"}
        )
        no_entry = call_tool(
            client,
            token(idp),
            "remove_my_instrument",
            {**GROUP, "entry_id": "00000000-0000-0000-0000-000000000000"},
        )

    assert "404" in error_text(no_instrument)
    assert "404" in error_text(no_entry)
