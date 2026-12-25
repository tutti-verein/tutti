# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for setlist templates and copies of setlists (#854).

Covers ``list_setlist_templates``, ``save_setlist_as_template``, ``update_setlist_template``,
``delete_setlist_template`` and ``copy_setlist`` against the real API of the test app: dry runs
write nothing, the 409 and 404 answers are clear, a played setlist can be copied into a planned
one, a plain member gets 403.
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
    rpc,
    token,
)
from tutti.config import Settings
from tutti.models import Role, Setlist, SetlistStatus, SetlistTemplate

GROUP = {"group": "beispielstadt"}


def count(db: Session, model: type) -> int:
    """Counts the rows of a model.

    :param db: Database session.
    :param model: Model class.
    :return: Number of rows of all groups.
    """
    db.expire_all()
    return db.scalar(select(func.count()).select_from(model)) or 0


def test_dry_runs_write_nothing(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Save, rename, delete and copy as a dry run change nothing."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    make_setlist(db_session, group, "Jahreskonzert")
    with mcp_client(app, settings, db_session, idp) as client:
        saved = run(
            client,
            idp,
            "save_setlist_as_template",
            {**GROUP, "setlist": "jahreskonzert", "name": "Std"},
        )
        copied = run(client, idp, "copy_setlist", {**GROUP, "setlist": "Jahreskonzert"})
    assert saved["written"] is False and saved["would_create"]["kind"] == "setlist"
    assert copied["written"] is False and "Kopie von Jahreskonzert" in copied["would_copy"]["name"]
    assert count(db_session, SetlistTemplate) == 0 and count(db_session, Setlist) == 1


def test_template_lifecycle(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A template is saved, listed with the kind filter, renamed (dry run first) and deleted."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    make_setlist(db_session, group, "Jahreskonzert")
    with mcp_client(app, settings, db_session, idp) as client:
        saved = run(
            client,
            idp,
            "save_setlist_as_template",
            {**GROUP, "setlist": "Jahreskonzert", "name": "Std", "dry_run": False},
        )
        assert saved["written"] is True and saved["template"]["kind"] == "setlist"
        both = run(client, idp, "list_setlist_templates", GROUP)
        folders = run(client, idp, "list_setlist_templates", {**GROUP, "kind": "folder"})
        plan = run(
            client, idp, "update_setlist_template", {**GROUP, "template": "std", "name": "Neu"}
        )
        assert plan["would_change"] == {"name": "Neu"}
        renamed = run(
            client,
            idp,
            "update_setlist_template",
            {**GROUP, "template": "std", "name": "Neu", "dry_run": False},
        )
        planned = run(client, idp, "delete_setlist_template", {**GROUP, "template": "Neu"})
        assert planned["written"] is False and count(db_session, SetlistTemplate) == 1
        gone = run(
            client,
            idp,
            "delete_setlist_template",
            {**GROUP, "template": saved["template"]["id"], "dry_run": False},
        )
    assert both["count"] == 1 and folders["count"] == 0
    assert renamed["template"]["name"] == "Neu" and gone["written"] is True
    assert count(db_session, SetlistTemplate) == 0


def test_copy_of_a_played_setlist_is_planned(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Copying a played setlist gives a planned one with the wanted name, date and place."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    played = make_setlist(db_session, group, "Gespielt", status=SetlistStatus.PLAYED)
    with mcp_client(app, settings, db_session, idp) as client:
        result = run(
            client,
            idp,
            "copy_setlist",
            {
                **GROUP,
                "setlist": str(played.id),
                "name": "Neu",
                "event_date": "2027-09-01",
                "location": "Marktplatz",
                "dry_run": False,
            },
        )
    assert result["written"] is True and result["setlist"]["status"] == "planned"
    assert result["setlist"]["name"] == "Neu" and result["setlist"]["location"] == "Marktplatz"
    assert count(db_session, Setlist) == 2


def test_copy_names_the_limit_of_the_api_and_takes_an_empty_name(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A copy has at most 100 characters in its name, and an empty one gives the default (#1233)."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    make_setlist(db_session, group, "Jahreskonzert")
    wanted = {**GROUP, "setlist": "Jahreskonzert", "dry_run": False}
    with mcp_client(app, settings, db_session, idp) as client:
        copied = run(client, idp, "copy_setlist", {**wanted, "name": " "})
        too_long = call_tool(client, token(idp), "copy_setlist", {**wanted, "name": "x" * 101})
        tools = rpc(client, token(idp), "tools/list", {})["tools"]
    assert copied["setlist"]["name"] == "Kopie von Jahreskonzert"
    assert "422" in error_text(too_long)
    schema = next(tool for tool in tools if tool["name"] == "copy_setlist")["inputSchema"]
    assert schema["properties"]["name"]["anyOf"][0]["maxLength"] == 100


def test_conflicts_and_missing_are_clear(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A taken name answers 409, unknown setlists and templates 404, even in a dry run."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    make_setlist(db_session, group, "Jahreskonzert")
    with mcp_client(app, settings, db_session, idp) as client:
        run(
            client,
            idp,
            "save_setlist_as_template",
            {**GROUP, "setlist": "Jahreskonzert", "name": "Std", "dry_run": False},
        )
        taken = call_tool(
            client,
            token(idp),
            "save_setlist_as_template",
            {**GROUP, "setlist": "Jahreskonzert", "name": "STD"},
        )
        no_setlist = call_tool(client, token(idp), "copy_setlist", {**GROUP, "setlist": "Nirgends"})
        no_template = call_tool(
            client, token(idp), "delete_setlist_template", {**GROUP, "template": "Nirgends"}
        )
    assert "409" in error_text(taken) and "404" in error_text(no_setlist)
    assert "404" in error_text(no_template)


def test_plain_member_gets_403(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A member without ``noten.schreiben`` cannot use the template tools."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group)
    make_setlist(db_session, group, "Jahreskonzert")
    with mcp_client(app, settings, db_session, idp) as client:
        listed = call_tool(client, token(idp), "list_setlist_templates", GROUP)
        copied = call_tool(
            client,
            token(idp),
            "copy_setlist",
            {**GROUP, "setlist": "Jahreskonzert", "dry_run": False},
        )
    assert "403" in error_text(listed) and "403" in error_text(copied)
    assert count(db_session, Setlist) == 1
