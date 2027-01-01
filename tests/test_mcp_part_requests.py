# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for the printed parts musicians still need (#1467).

Covers ``tutti.mcp_server.part_request_tools`` against the real API of the test app: the way of a
part with dry runs for the Notenwart, and a member who asks and takes back. People are invented.
"""

# ruff: noqa: F811
import uuid

from fastapi import FastAPI
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.part_request_helpers import ask, make_band, stored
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
from tutti.models import Role

GROUP = {"group": "beispiel"}
WRITE = {**GROUP, "dry_run": False}


def test_the_way_of_a_part_with_dry_runs(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Each writing tool answers a plan first and changes nothing."""
    band = make_band(db_session, settings)
    member(db_session, band.group, Role.EDITOR, extra_roles=())
    items = [{"score_set_id": str(band.march.id)}]
    data = {"person_name": "Theo Trompeter", "items": items, "reason": "lost"}
    with mcp_client(app, settings, db_session, idp) as client:
        planned = run(client, idp, "create_part_requests", {**GROUP, "data": data})
        assert planned["would_create"] == data and stored(db_session) == []
        made = run(client, idp, "create_part_requests", {**WRITE, "data": data})
        (row,) = made["requests"]
        assert row["part_label"] == "Trompete in B 2"
        listed = run(client, idp, "list_part_requests", {**GROUP, "q": "theo"})
        assert listed["items"] == [row]
        none = {**GROUP, "membership_id": str(band.nora.id), "score_set_id": str(band.march.id)}
        assert run(client, idp, "list_part_requests", none)["total"] == 0

        change = {"data": {"ids": [row["id"]], "status": "ready", "answer": "Im Schrank"}}
        planned = run(client, idp, "set_part_requests_status", {**GROUP, **change})
        assert planned["requests"] == [row] and stored(db_session)[0][2] == "open"
        done = run(client, idp, "set_part_requests_status", {**WRITE, **change})
        assert done["requests"][0]["answer"] == "Im Schrank"

        one = {"request_id": row["id"]}
        planned = run(client, idp, "delete_part_request", {**GROUP, **one})
        assert planned["would_delete"]["title"] == "Marsch" and len(stored(db_session)) == 1
        assert run(client, idp, "delete_part_request", {**WRITE, **one})["deleted"] == row["id"]
        assert stored(db_session) == []
        gone = call_tool(client, token(idp), "delete_part_request", {**GROUP, **one})
        assert "404" in error_text(gone)


def test_a_member_asks_and_takes_back(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A member reaches only their own requests."""
    band = make_band(db_session, settings)
    member(db_session, band.group)
    (other,) = ask(db_session, band, band.march)
    data = {"items": [{"title": "Alter Walzer"}], "reason": "no_printer"}
    with mcp_client(app, settings, db_session, idp) as client:
        planned = run(client, idp, "create_my_part_requests", {**GROUP, "data": data})
        assert planned["would_create"] == data and len(stored(db_session)) == 1
        (row,) = run(client, idp, "create_my_part_requests", {**WRITE, "data": data})["requests"]
        assert run(client, idp, "list_my_part_requests", GROUP)["items"] == [row]

        for wanted in (str(other.id), str(uuid.uuid4())):
            for arguments in (GROUP, WRITE):
                call = {**arguments, "request_id": wanted}
                refused = call_tool(client, token(idp), "withdraw_my_part_request", call)
                assert "404" in error_text(refused)
        one = {"request_id": row["id"]}
        planned = run(client, idp, "withdraw_my_part_request", {**GROUP, **one})
        assert planned["would_withdraw"] == row and len(stored(db_session)) == 2
        run(client, idp, "withdraw_my_part_request", {**WRITE, **one})
        assert len(stored(db_session)) == 1
        refused = call_tool(client, token(idp), "list_part_requests", GROUP)
        assert "403" in error_text(refused)
