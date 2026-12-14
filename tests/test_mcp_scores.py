# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for score sets, their input help and ``delete_setlist`` (#861).

Covers the tools of ``score_tools.py`` against the real API of the app, as
``tests/test_mcp_inventory_tools.py`` does: dry runs write nothing, the real run writes, deleting
takes the two calls, and a member without the right gets the error of the API. Data is invented.
"""

# ruff: noqa: F811
import uuid
from typing import Any

from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import make_group, make_score_set, make_setlist
from tests.test_mcp_committee_tools import run
from tests.test_mcp_server import (
    OTHER_SUBJECT,
    call_tool,
    error_text,
    idp,  # noqa: F401
    mcp_client,
    member,
    token,
)
from tutti.config import Settings
from tutti.models import (
    Instrument,
    Role,
    ScoreFile,
    ScoreFileRole,
    ScoreSet,
    ScoreSetComment,
    Setlist,
    User,
)

GROUP = {"group": "beispielstadt"}


def count(db: Session, model: Any) -> int:
    """Counts the rows of a model.

    :param db: Database session.
    :param model: Model class.
    :return: Number of rows.
    """
    db.expire_all()
    return db.scalar(select(func.count()).select_from(model)) or 0


def add_file(db: Session, score_set: ScoreSet, instrument: str = "Posaune") -> ScoreFile:
    """Gives a score set a stored part (the bytes need not exist for the data tools).

    :param db: Database session, committed at the end.
    :param score_set: The score set.
    :param instrument: Name of an instrument of the seed data.
    :return: The file.
    """
    found = db.scalars(select(Instrument).where(Instrument.name == instrument)).one()
    stored = ScoreFile(
        score_set_id=score_set.id,
        role=ScoreFileRole.PART,
        instrument_id=found.id,
        stored_name=f"{uuid.uuid4()}.pdf",
        sha256="0" * 64,
        size_bytes=1,
        page_count=1,
    )
    db.add(stored)
    db.commit()
    return stored


def test_create_score_set_dry_run_and_write(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A dry run shows the body, the real call creates; a taken archive number is a 409."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    args = {**GROUP, "data": {"title": "Alter Kamerad", "archive_number": "A-1"}}
    with mcp_client(app, settings, db_session, idp) as client:
        plan = run(client, idp, "create_score_set", args)
        assert plan["written"] is False and plan["would_create"]["title"] == "Alter Kamerad"
        assert count(db_session, ScoreSet) == 0
        done = run(client, idp, "create_score_set", {**args, "dry_run": False})
        taken = call_tool(client, token(idp), "create_score_set", {**args, "dry_run": False})
    assert done["written"] is True and done["score_set"]["archive_number"] == "A-1"
    assert count(db_session, ScoreSet) == 1
    assert "409" in error_text(taken)


def test_create_score_set_dry_run_reports_the_api_errors(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The dry run answers like the API: 422 without title, an error for an unknown group, 403."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    member(db_session, group, Role.MEMBER, subject=OTHER_SUBJECT, extra_roles=())
    args = {**GROUP, "data": {"title": "Alter Kamerad"}}
    with mcp_client(app, settings, db_session, idp) as client:
        no_title = call_tool(client, token(idp), "create_score_set", {**GROUP, "data": {}})
        other_group = call_tool(
            client, token(idp), "create_score_set", {**args, "group": "gibt-es-nicht"}
        )
        plain_member = call_tool(client, token(idp, OTHER_SUBJECT), "create_score_set", args)
    assert "422" in error_text(no_title)
    assert other_group["isError"] is True and "422" not in error_text(other_group)
    assert "403" in error_text(plain_member)


def test_delete_score_set_needs_two_calls_and_refuses_a_member(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The dry run names the score set, the second call deletes; a plain member gets 403."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    member(db_session, group, Role.MEMBER, subject=OTHER_SUBJECT, extra_roles=())
    score_set = make_score_set(db_session, group, "Alter Kamerad")
    args = {**GROUP, "score_set_id": str(score_set.id)}
    with mcp_client(app, settings, db_session, idp) as client:
        plan = run(client, idp, "delete_score_set", args)
        assert plan["would_delete"]["title"] == "Alter Kamerad"
        assert count(db_session, ScoreSet) == 1
        refused = call_tool(
            client, token(idp, OTHER_SUBJECT), "delete_score_set", {**args, "dry_run": False}
        )
        done = run(client, idp, "delete_score_set", {**args, "dry_run": False})
    assert "403" in error_text(refused)
    assert done["written"] is True and count(db_session, ScoreSet) == 0


def test_comments_add_and_delete(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A member comments, deletes the own comment but not another one."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.MEMBER, extra_roles=())
    other = User(oidc_subject=OTHER_SUBJECT, display_name="Anna")
    db_session.add(other)
    db_session.commit()
    score_set = make_score_set(db_session, group, "Alter Kamerad")
    foreign = ScoreSetComment(score_set_id=score_set.id, author_id=other.id, body="Von Anna")
    db_session.add(foreign)
    db_session.commit()
    args = {**GROUP, "score_set_id": str(score_set.id)}
    with mcp_client(app, settings, db_session, idp) as client:
        plan = run(client, idp, "add_score_comment", {**args, "data": {"body": "Schön"}})
        assert plan["written"] is False and count(db_session, ScoreSetComment) == 1
        added = run(
            client, idp, "add_score_comment", {**args, "data": {"body": "Schön"}, "dry_run": False}
        )
        own = added["comment"]["id"]
        # The API shares the test session, so its cached comment list would miss the new one
        db_session.expire_all()
        dry = run(client, idp, "delete_score_comment", {**args, "comment_id": own})
        assert dry["would_delete"]["body"] == "Schön" and count(db_session, ScoreSetComment) == 2
        removed = run(
            client, idp, "delete_score_comment", {**args, "comment_id": own, "dry_run": False}
        )
        refused = call_tool(
            client,
            token(idp),
            "delete_score_comment",
            {**args, "comment_id": str(foreign.id), "dry_run": False},
        )
        unknown = call_tool(
            client,
            token(idp),
            "delete_score_comment",
            {**args, "comment_id": str(uuid.uuid4())},
        )
    assert removed["written"] is True and count(db_session, ScoreSetComment) == 1
    assert "403" in error_text(refused)
    assert "404" in error_text(unknown)


def test_events_need_the_right_and_corrections_are_added(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """An editor adds a correction note and reads it back; a member gets 403."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    member(db_session, group, Role.MEMBER, subject=OTHER_SUBJECT, extra_roles=())
    score_set = make_score_set(db_session, group, "Alter Kamerad")
    args = {**GROUP, "score_set_id": str(score_set.id)}
    with mcp_client(app, settings, db_session, idp) as client:
        plan = run(client, idp, "add_score_event", {**args, "data": {"note": "Seite 3 fehlt"}})
        assert plan["written"] is False
        before = run(client, idp, "list_score_events", args)
        assert "Seite 3 fehlt" not in [e.get("note") for e in before["items"]]
        run(
            client,
            idp,
            "add_score_event",
            {**args, "data": {"note": "Seite 3 fehlt"}, "dry_run": False},
        )
        events = run(client, idp, "list_score_events", args)
        refused = call_tool(client, token(idp, OTHER_SUBJECT), "list_score_events", args)
    assert "Seite 3 fehlt" in [e.get("note") for e in events["items"]]
    assert "403" in error_text(refused)


def test_update_and_delete_score_file(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The tuning of a file changes and the file is deleted, each after a dry run."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    score_set = make_score_set(db_session, group, "Alter Kamerad")
    stored = add_file(db_session, score_set)
    args = {**GROUP, "score_set_id": str(score_set.id), "file_id": str(stored.id)}
    with mcp_client(app, settings, db_session, idp) as client:
        plan = run(client, idp, "update_score_file", {**args, "data": {"tuning": "B"}})
        assert plan["would_change"] == {"tuning": "B"}
        db_session.refresh(stored)
        assert stored.tuning is None
        changed = run(
            client, idp, "update_score_file", {**args, "data": {"tuning": "B"}, "dry_run": False}
        )
        assert changed["file"]["tuning"] == "B"
        missing = call_tool(
            client,
            token(idp),
            "update_score_file",
            {**args, "file_id": str(uuid.uuid4()), "data": {"part": "2"}},
        )
        dry = run(client, idp, "delete_score_file", args)
        assert dry["would_delete"]["id"] == str(stored.id) and count(db_session, ScoreFile) == 1
        run(client, idp, "delete_score_file", {**args, "dry_run": False})
    assert "404" in error_text(missing)
    assert count(db_session, ScoreFile) == 0


def test_lineup_set_and_from_files(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The lineup is set from a list and rebuilt from the files; an unknown instrument is 422."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    score_set = make_score_set(db_session, group, "Alter Kamerad")
    add_file(db_session, score_set, "Posaune")
    trumpet = db_session.scalars(select(Instrument).where(Instrument.name == "Trompete")).one()
    args = {**GROUP, "score_set_id": str(score_set.id)}
    lines = {"data": {"lines": [{"instrument_id": str(trumpet.id), "part_count": 2}]}}
    with mcp_client(app, settings, db_session, idp) as client:
        plan = run(client, idp, "set_score_lineup", {**args, **lines})
        assert plan["written"] is False and plan["current_lineup"] == []
        done = run(client, idp, "set_score_lineup", {**args, **lines, "dry_run": False})
        assert [line["instrument"] for line in done["score_set"]["lineup"]] == ["Trompete"]
        dry = run(client, idp, "create_lineup_from_files", args)
        assert dry["would_use_files"] == ["Posaune"]
        rebuilt = run(client, idp, "create_lineup_from_files", {**args, "dry_run": False})
        bad = call_tool(
            client,
            token(idp),
            "set_score_lineup",
            {
                **args,
                "data": {"lines": [{"instrument_id": str(uuid.uuid4())}]},
                "dry_run": False,
            },
        )
    assert [line["instrument"] for line in rebuilt["score_set"]["lineup"]] == ["Posaune"]
    assert "422" in error_text(bad)


def test_delete_receipt_without_receipt_is_404(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A score set without a receipt answers 404; with one the dry run names it."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    score_set = make_score_set(db_session, group, "Alter Kamerad")
    args = {**GROUP, "score_set_id": str(score_set.id)}
    with mcp_client(app, settings, db_session, idp) as client:
        none = call_tool(client, token(idp), "delete_score_receipt", args)
        score_set.receipt_stored_name = "beleg.pdf"
        score_set.receipt_filename = "Rechnung.pdf"
        score_set.receipt_size_bytes = 12
        db_session.commit()
        plan = run(client, idp, "delete_score_receipt", args)
        done = run(client, idp, "delete_score_receipt", {**args, "dry_run": False})
    assert "404" in error_text(none)
    assert plan["would_delete"]["filename"] == "Rechnung.pdf" and plan["written"] is False
    assert done["written"] is True
    db_session.refresh(score_set)
    assert score_set.receipt_stored_name is None


def test_suggestions_and_label_layouts(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Pieces and values are found, a member gets 403 for the editor field, layouts list."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    member(db_session, group, Role.MEMBER, subject=OTHER_SUBJECT, extra_roles=())
    make_score_set(db_session, group, "Alter Kamerad", composer="Carl Teike")
    with mcp_client(app, settings, db_session, idp) as client:
        pieces = run(client, idp, "suggest_pieces", {**GROUP, "title": "Alter Kam"})
        values = run(
            client, idp, "suggest_values", {**GROUP, "field": "noten.composer", "text": "Teik"}
        )
        layouts = run(client, idp, "list_label_layouts", {})
        bad_field = call_tool(client, token(idp), "suggest_values", {**GROUP, "field": "x y"})
        refused = call_tool(
            client,
            token(idp, OTHER_SUBJECT),
            "suggest_values",
            {**GROUP, "field": "noten.composer"},
        )
        unknown_field = call_tool(
            client, token(idp), "suggest_values", {**GROUP, "field": "noten.unbekannt"}
        )
    assert [p["title"] for p in pieces["pieces"]] == ["Alter Kamerad"]
    assert [v["value"] for v in values["values"]] == ["Carl Teike"]
    assert layouts["items"] and layouts["default"]
    assert bad_field["isError"] is True
    assert "403" in error_text(refused)
    assert "404" in error_text(unknown_field)


def test_delete_setlist_dry_run_and_write(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The dry run names the setlist, the second call deletes it; a member gets 403."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    member(db_session, group, Role.MEMBER, subject=OTHER_SUBJECT, extra_roles=())
    make_setlist(db_session, group, "Sommerkonzert")
    args = {**GROUP, "setlist": "Sommerkonzert"}
    with mcp_client(app, settings, db_session, idp) as client:
        plan = run(client, idp, "delete_setlist", args)
        assert plan["would_delete"]["name"] == "Sommerkonzert"
        assert count(db_session, Setlist) == 1
        refused = call_tool(
            client, token(idp, OTHER_SUBJECT), "delete_setlist", {**args, "dry_run": False}
        )
        done = run(client, idp, "delete_setlist", {**args, "dry_run": False})
    assert "403" in error_text(refused)
    assert done["written"] is True and count(db_session, Setlist) == 0
