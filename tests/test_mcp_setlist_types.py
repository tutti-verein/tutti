# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for the setlist types of a group (#853).

Covers ``list_setlist_types``, ``create_setlist_type``, ``update_setlist_type`` and
``delete_setlist_type`` plus the type filter of ``list_setlists`` against the real API of the test
app: dry runs write nothing, the 409 and 404 answers are clear, a plain member gets 403.
"""

# ruff: noqa: F811
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import make_group, make_setlist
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
from tutti.models import Role, SetlistType
from tutti.modules.noten.setlists.types import setlist_types

GROUP = {"group": "beispielstadt"}


def type_count(db: Session) -> int:
    """Counts the setlist types in the database.

    :param db: Database session.
    :return: Number of types of all groups.
    """
    db.expire_all()
    return db.scalar(select(func.count()).select_from(SetlistType)) or 0


def test_list_and_dry_runs_write_nothing(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The list shows the defaults with counts; dry runs of every write change nothing."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    first = setlist_types(db_session, group)[0]
    db_session.commit()
    before = type_count(db_session)
    with mcp_client(app, settings, db_session, idp) as client:
        listed = run(client, idp, "list_setlist_types", GROUP)
        names = [item["name"] for item in listed["types"]]
        created = run(client, idp, "create_setlist_type", {**GROUP, "name": "Gala"})
        renamed = run(
            client,
            idp,
            "update_setlist_type",
            {**GROUP, "setlist_type": names[-1], "name": "Marsch"},
        )
        deleted = run(client, idp, "delete_setlist_type", {**GROUP, "setlist_type": names[-1]})
    assert listed["count"] == len(names) >= 2 and listed["types"][0]["id"] == str(first.id)
    assert created["dry_run"] is True and created["written"] is False
    assert renamed["would_change"] == {"name": "Marsch"} and renamed["written"] is False
    assert deleted["would_delete"]["name"] == names[-1] and deleted["written"] is False
    assert type_count(db_session) == before
    assert (
        db_session.scalar(
            select(func.count()).select_from(SetlistType).where(SetlistType.name == "Marsch")
        )
        == 0
    )


def test_real_writes_create_rename_move_delete(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """With ``dry_run=false`` a type is created at a place, renamed, moved and deleted."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    setlist_types(db_session, group)
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as client:
        made = run(
            client,
            idp,
            "create_setlist_type",
            {**GROUP, "name": "Gala", "position": 0, "dry_run": False},
        )
        assert made["written"] is True and made["type"]["position"] == 0
        moved = run(
            client,
            idp,
            "update_setlist_type",
            {**GROUP, "setlist_type": "gala", "name": "Galaabend", "position": 1, "dry_run": False},
        )
        assert moved["type"]["name"] == "Galaabend" and moved["type"]["position"] == 1
        gone = run(
            client,
            idp,
            "delete_setlist_type",
            {**GROUP, "setlist_type": made["type"]["id"], "dry_run": False},
        )
        assert gone["written"] is True
        names = [item["name"] for item in run(client, idp, "list_setlist_types", GROUP)["types"]]
    assert "Galaabend" not in names


def test_conflicts_and_missing_types_are_clear(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Name taken, type in use and unknown type answer 409 and 404 even in a dry run."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    used = setlist_types(db_session, group)[0]
    make_setlist(db_session, group, "Jahreskonzert", type=used)
    with mcp_client(app, settings, db_session, idp) as client:
        taken = call_tool(
            client, token(idp), "create_setlist_type", {**GROUP, "name": used.name.upper()}
        )
        rename = call_tool(
            client,
            token(idp),
            "update_setlist_type",
            {
                **GROUP,
                "setlist_type": str(setlist_types(db_session, group)[1].id),
                "name": used.name,
            },
        )
        in_use = call_tool(
            client, token(idp), "delete_setlist_type", {**GROUP, "setlist_type": used.name}
        )
        unknown = call_tool(
            client, token(idp), "delete_setlist_type", {**GROUP, "setlist_type": "Nirgends"}
        )
        nothing = call_tool(
            client, token(idp), "update_setlist_type", {**GROUP, "setlist_type": used.name}
        )
        only = call_tool(
            client,
            token(idp),
            "list_setlists",
            {**GROUP, "type_name": used.name.lower()},
        )
        other = call_tool(client, token(idp), "list_setlists", {**GROUP, "type_name": "Nirgends"})
    assert "409" in error_text(taken) and "409" in error_text(rename)
    assert "409" in error_text(in_use) and "1 Setlist" in error_text(in_use)
    assert "404" in error_text(unknown) and used.name in error_text(unknown)
    assert error_text(nothing)
    assert "Jahreskonzert" in str(only["content"]) and not other["content"]


def test_last_type_cannot_be_deleted(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The last type of a group answers 409."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    for extra in setlist_types(db_session, group)[1:]:
        db_session.delete(extra)
    db_session.commit()
    only = setlist_types(db_session, group)[0]
    with mcp_client(app, settings, db_session, idp) as client:
        result = call_tool(
            client, token(idp), "delete_setlist_type", {**GROUP, "setlist_type": only.name}
        )
    assert "409" in error_text(result) and "letzte" in error_text(result)


def test_plain_member_reads_but_cannot_write(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A member without ``noten.schreiben`` reads the types and gets 403 for a real write."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group)
    setlist_types(db_session, group)
    db_session.commit()
    before = type_count(db_session)
    with mcp_client(app, settings, db_session, idp) as client:
        listed = call_tool(client, token(idp), "list_setlist_types", GROUP)
        created = call_tool(
            client,
            token(idp),
            "create_setlist_type",
            {**GROUP, "name": "Gala", "dry_run": False},
        )
    assert not listed["isError"]
    assert "403" in error_text(created)
    assert type_count(db_session) == before
