# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for the regulations of the committee (#858).

Covers ``list_bylaws``, ``get_bylaw``, ``create_bylaw``, ``update_bylaw``, ``create_bylaw_version``,
``update_bylaw_version``, ``parse_bylaw_text`` and ``diff_bylaw_versions`` against the real API of
the test app, as ``tests/test_mcp_committee_tools.py`` does: dry runs write nothing, the rights of
the API surface as 403, a day finds the version that applied. Groups and texts are invented.
"""

# ruff: noqa: F811
from datetime import timedelta
from typing import Any

from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.test_ausschuss_bylaws import statute_in_force
from tests.test_mcp_committee_tools import committee_group, entries, run
from tests.test_mcp_server import (
    all_tools,
    call_tool,
    error_text,
    idp,  # noqa: F401
    mcp_client,
    member,
    token,
)
from tutti.clock import today
from tutti.config import Settings
from tutti.models import BylawKind, CommitteeBylaw, CommitteeBylawVersion
from tutti.modules.ausschuss import bylaws

GROUP = {"group": "beispielstadt"}


def new_text() -> list[dict[str, Any]]:
    """Gives an outline as the tools take it: § 1 changed, § 2 kept, § 4 new.

    :return: Sections as JSON.
    """
    return [
        {"number": "1", "heading": "Name", "paragraphs": [{"number": "1", "text": "Neuer Name."}]},
        {
            "number": "2",
            "heading": "Zweck",
            "paragraphs": [
                {"number": "1", "text": "Er pflegt die Blasmusik."},
                {"number": "2", "text": "Er ist gemeinnützig."},
            ],
        },
        {"number": "4", "heading": "Neu", "paragraphs": [{"text": "Etwas Neues."}]},
    ]


def test_tools_read_bylaws_and_a_day(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """List, filter, read with draft and look up the version of a day."""
    group = committee_group(db_session)
    member(db_session, group, extra_roles=("committee",))
    bylaw, first = statute_in_force(db_session, group)
    bylaws.create_bylaw(db_session, group, BylawKind.FEES, "Beitragsordnung")
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as client:
        listed = entries(call_tool(client, token(idp), "list_bylaws", GROUP))
        fees = entries(call_tool(client, token(idp), "list_bylaws", {**GROUP, "kind": "fees"}))
        got = run(client, idp, "get_bylaw", {**GROUP, "bylaw": "satzung"})
        old = run(client, idp, "get_bylaw", {**GROUP, "bylaw": "statute", "day": "2021-05-01"})
        before = call_tool(
            client, token(idp), "get_bylaw", {**GROUP, "bylaw": "Satzung", "day": "2019-01-01"}
        )
        unknown = call_tool(client, token(idp), "get_bylaw", {**GROUP, "bylaw": "Nirgends"})
    assert {each["title"] for each in listed} == {"Satzung", "Beitragsordnung"}
    assert [each["title"] for each in fees] == ["Beitragsordnung"]
    assert got["in_force"]["sections"][1]["heading"] == "Zweck"
    assert got["draft"] is None and got["bylaw"]["id"] == str(bylaw.id)
    assert old["version"]["id"] == str(first.id)
    assert "keine Fassung" in error_text(before)
    assert "gibt es nicht" in error_text(unknown) and "Beitragsordnung" in error_text(unknown)


def test_dry_runs_write_nothing_and_real_runs_do(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Create, rename, draft and outline: the dry run shows, ``dry_run=false`` writes."""
    group = committee_group(db_session)
    member(db_session, group, extra_roles=("committee",))
    bylaw, _first = statute_in_force(db_session, group)
    with mcp_client(app, settings, db_session, idp) as client:
        plan = run(
            client,
            idp,
            "create_bylaw",
            {**GROUP, "kind": "youth", "title": "Jugendordnung"},
        )
        assert plan["dry_run"] is True and plan["written"] is False
        assert len(db_session.scalars(select(CommitteeBylaw)).all()) == 1
        second = call_tool(
            client, token(idp), "create_bylaw", {**GROUP, "kind": "statute", "title": "Zweite"}
        )
        assert "422" in error_text(second)
        made = run(
            client,
            idp,
            "create_bylaw",
            {**GROUP, "kind": "youth", "title": "Jugendordnung", "sort": 7, "dry_run": False},
        )
        assert made["written"] is True and made["bylaw"]["title"] == "Jugendordnung"
        youth = db_session.scalars(
            select(CommitteeBylaw).where(CommitteeBylaw.title == "Jugendordnung")
        ).one()
        assert youth.sort == 7

        dry = run(
            client,
            idp,
            "update_bylaw",
            {**GROUP, "bylaw": "Jugendordnung", "title": "Jugendregeln", "sort": 3},
        )
        assert dry["would_change"] == {"title": "Jugendregeln", "sort": 3}
        db_session.expire_all()
        assert (
            db_session.scalars(
                select(CommitteeBylaw).where(CommitteeBylaw.title == "Jugendregeln")
            ).all()
            == []
        )
        run(
            client,
            idp,
            "update_bylaw",
            {
                **GROUP,
                "bylaw": "Jugendordnung",
                "title": "Jugendregeln",
                "sort": 3,
                "dry_run": False,
            },
        )
        db_session.expire_all()
        assert (youth.title, youth.sort) == ("Jugendregeln", 3)

        no_draft = call_tool(
            client,
            token(idp),
            "update_bylaw_version",
            {**GROUP, "bylaw": "statute", "label": "X"},
        )
        assert "create_bylaw_version" in error_text(no_draft)
        versions = len(db_session.scalars(select(CommitteeBylawVersion)).all())
        dry_version = run(
            client, idp, "create_bylaw_version", {**GROUP, "bylaw": "statute", "label": "2027"}
        )
        assert dry_version["written"] is False
        assert len(db_session.scalars(select(CommitteeBylawVersion)).all()) == versions
        draft = run(
            client,
            idp,
            "create_bylaw_version",
            {**GROUP, "bylaw": "statute", "label": "2027", "dry_run": False},
        )["draft"]
        again = call_tool(
            client,
            token(idp),
            "create_bylaw_version",
            {**GROUP, "bylaw": "statute", "dry_run": False},
        )
        assert "Entwurf" in error_text(again)
        assert len(draft["sections"]) == 3

        plan = run(
            client,
            idp,
            "update_bylaw_version",
            {**GROUP, "bylaw": "statute", "sections": new_text(), "label": "Fassung 2027"},
        )
        assert plan["sections"] == {
            "added": ["4"],
            "removed": ["3"],
            "changed": ["1"],
            "unchanged": ["2"],
        }
        assert plan["written"] is False
        stored = bylaws.outline_of(db_session, db_session.get(CommitteeBylawVersion, draft["id"]))
        assert len(stored) == 3 and stored[0].paragraphs[0].text != "Neuer Name."
        written = run(
            client,
            idp,
            "update_bylaw_version",
            {
                **GROUP,
                "bylaw": "statute",
                "sections": new_text(),
                "label": "Fassung 2027",
                "dry_run": False,
            },
        )
        assert written["written"] is True and written["version"]["label"] == "Fassung 2027"
        assert [each["number"] for each in written["version"]["sections"]] == ["1", "2", "4"]

        diff = run(client, idp, "diff_bylaw_versions", {**GROUP, "bylaw": "statute"})
        changes = {each["number"]: each["change"] for each in diff["sections"]}
        assert changes == {"1": "changed", "3": "removed", "4": "added"}
        assert diff["counts"]["unchanged"] == 1
        full = run(
            client,
            idp,
            "diff_bylaw_versions",
            {**GROUP, "bylaw": "statute", "with_unchanged": True},
        )
        assert len(full["sections"]) == 4

        parsed = run(
            client,
            idp,
            "parse_bylaw_text",
            {**GROUP, "bylaw": "statute", "text": "§ 1 Name\n(1) Text eins.\n§ 2 Ziel\nText zwei."},
        )
        assert [each["number"] for each in parsed["sections"]] == ["1", "2"]
        db_session.expire_all()
        assert (
            len(bylaws.outline_of(db_session, db_session.get(CommitteeBylawVersion, draft["id"])))
            == 3
        )


def test_members_without_the_right_to_maintain_get_403(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A plain member reads the regulations in force, but every writing tool answers 403."""
    group = committee_group(db_session)
    member(db_session, group)
    statute_in_force(db_session, group)
    with mcp_client(app, settings, db_session, idp) as client:
        listed = entries(call_tool(client, token(idp), "list_bylaws", GROUP))
        got = run(client, idp, "get_bylaw", {**GROUP, "bylaw": "Satzung"})
        refused = [
            call_tool(client, token(idp), name, {**GROUP, **arguments, "dry_run": False})
            for name, arguments in (
                ("create_bylaw", {"kind": "other", "title": "X"}),
                ("update_bylaw", {"bylaw": "Satzung", "title": "Y"}),
                ("create_bylaw_version", {"bylaw": "Satzung"}),
            )
        ]
    assert listed[0]["draft_version_id"] is None and got["draft"] is None
    for result in refused:
        assert "403" in error_text(result)


def test_tools_say_that_the_module_is_off(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """With the module off the reading tools answer 404 and name the committee."""
    from tests.factories import make_group

    group = make_group(db_session, "beispielstadt")
    member(db_session, group)
    with mcp_client(app, settings, db_session, idp) as client:
        result = call_tool(client, token(idp), "list_bylaws", GROUP)
    assert "404" in error_text(result) and "Ausschuss" in error_text(result)


def test_bylaw_tools_are_listed(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The tools are offered, reading ones read only, and name Satzung in the description."""

    with mcp_client(app, settings, db_session, idp) as client:
        tools = {tool["name"]: tool for tool in all_tools(client, db_session, idp)}
    for name in ("list_bylaws", "get_bylaw", "parse_bylaw_text", "diff_bylaw_versions"):
        assert tools[name]["annotations"]["readOnlyHint"] is True
    for name in (
        "create_bylaw",
        "update_bylaw",
        "create_bylaw_version",
        "update_bylaw_version",
    ):
        assert tools[name]["annotations"]["readOnlyHint"] is False
    for name in tools:
        if "bylaw" in name:
            assert "Satzung" in tools[name]["description"]


def test_a_dry_run_on_a_version_in_force_reports_the_error(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Only a draft can change: the dry run says so too, and a UUID reads the regulation by id."""
    group = committee_group(db_session)
    member(db_session, group, extra_roles=("committee",))
    bylaw, first = statute_in_force(db_session, group)
    with mcp_client(app, settings, db_session, idp) as client:
        dry = call_tool(
            client,
            token(idp),
            "update_bylaw_version",
            {**GROUP, "bylaw": str(bylaw.id), "version_id": str(first.id), "label": "X"},
        )
        got = run(client, idp, "get_bylaw", {**GROUP, "bylaw": str(bylaw.id)})
    assert "409" in error_text(dry) and "nur ein Entwurf" in error_text(dry)
    assert got["bylaw"]["id"] == str(bylaw.id)


def test_a_draft_is_compared_with_the_version_it_copies(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """While a version of a later day waits, it is the base of the draft, not the one of today."""
    group = committee_group(db_session)
    member(db_session, group, extra_roles=("committee",))
    bylaw, first = statute_in_force(db_session, group)
    coming = bylaws.create_version(db_session, bylaw, None, "Nächstes Jahr")
    bylaws.adopt_version(db_session, coming, adopted_on=today(), adopted_by="Versammlung")
    bylaws.put_in_force(db_session, coming, in_force_from=today() + timedelta(days=60))
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as client:
        got = run(client, idp, "get_bylaw", {**GROUP, "bylaw": "statute"})
        plan = run(client, idp, "create_bylaw_version", {**GROUP, "bylaw": "statute"})
        run(
            client,
            idp,
            "create_bylaw_version",
            {**GROUP, "bylaw": "statute", "dry_run": False},
        )
        diff = run(client, idp, "diff_bylaw_versions", {**GROUP, "bylaw": "statute"})

    assert got["bylaw"]["in_force_version_id"] == str(first.id)
    assert plan["copies"] == str(coming.id)
    assert diff["from"]["id"] == str(coming.id)
