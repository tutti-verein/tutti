# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for the lists a club makes for itself (#1439).

Covers ``tutti.mcp_server.register_own_list_tools`` against the real API of the test app: the whole
life of a list with dry runs, an unknown list, and a reader who opens but does not change. People
are invented.
"""

# ruff: noqa: F811
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import make_group
from tests.test_mcp_committee_tools import run
from tests.test_mcp_register import GROUP, keeper_setup
from tests.test_mcp_register_fields import person
from tests.test_mcp_server import (
    call_tool,
    error_text,
    idp,  # noqa: F401
    mcp_client,
    member,
    token,
)
from tutti.config import Settings
from tutti.models import RegisterOwnList, Role
from tutti.modules import switch_modules

DATA = {
    "name": "Teilnehmer",
    "columns": [{"kind": "name"}, {"kind": "blank", "label": "Unterschrift"}],
}
WRITE = {**GROUP, "dry_run": False}


def test_life_of_a_list_with_dry_runs(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Each writing tool answers a plan first and changes nothing; the list is found by name."""
    keeper_setup(db_session)
    person(db_session, "1", "Anna")

    def count() -> int:
        """Counts the stored lists.

        :return: Their number.
        """
        return db_session.scalar(select(func.count()).select_from(RegisterOwnList)) or 0

    with mcp_client(app, settings, db_session, idp) as client:
        planned = run(client, idp, "create_register_own_list", {**GROUP, "data": DATA})
        assert planned["dry_run"] is True and planned["same_name_exists"] == [] and count() == 0
        made = run(client, idp, "create_register_own_list", {**WRITE, "data": DATA})
        assert made["written"] is True and made["list"]["name"] == "Teilnehmer"
        assert run(client, idp, "create_register_own_list", {**GROUP, "data": DATA})[
            "same_name_exists"
        ] == ["Teilnehmer"]
        listed = run(client, idp, "list_register_own_lists", GROUP)
        assert listed == {"count": 1, "lists": [made["list"]]}

        opened = run(client, idp, "get_register_own_list", {**GROUP, "name": "teilnehmer"})
        assert opened["table"]["columns"] == ["Name", "Unterschrift"]
        assert opened["table"]["rows"] == [["Anna Beispiel", ""]]

        named = {"name": made["list"]["id"]}
        change = {**named, "data": {"age_to": 17}}
        planned = run(client, idp, "update_register_own_list", {**GROUP, **change})
        assert planned["would_change"] == {"age_to": 17} and planned["list"]["age_to"] is None
        changed = run(client, idp, "update_register_own_list", {**WRITE, **change})
        assert changed["list"]["age_to"] == 17 and len(changed["list"]["columns"]) == 2

        assert run(client, idp, "copy_register_own_list", {**GROUP, **named})["would_copy"]
        assert count() == 1
        copy = run(client, idp, "copy_register_own_list", {**WRITE, **named})
        assert copy["list"]["name"] == "Kopie von Teilnehmer" and count() == 2

        planned = run(client, idp, "delete_register_own_list", {**GROUP, **named})
        assert planned["would_delete"]["name"] == "Teilnehmer" and count() == 2
        assert run(client, idp, "delete_register_own_list", {**WRITE, **named})["written"]
        assert count() == 1
        gone = call_tool(client, token(idp), "get_register_own_list", {**GROUP, **named})

        # The name as it is written wins, one that fits two lists is asked back
        for name in ("Bläser", "Blaser"):
            run(client, idp, "create_register_own_list", {**WRITE, "data": {**DATA, "name": name}})
        for name in ("Bläser", "Blaser"):
            exact = run(client, idp, "delete_register_own_list", {**GROUP, "name": name})
            assert exact["would_delete"]["name"] == name
        unclear = call_tool(
            client, token(idp), "delete_register_own_list", {**WRITE, "name": "BLASER"}
        )
    assert "404" in error_text(gone)
    assert "„Bläser“" in error_text(unclear) and count() == 3


def test_reader_opens_but_does_not_change(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Without the right to edit the API refuses, the tools add no way around it."""
    group = make_group(db_session, "beispielstadt", "Stadtkapelle Beispielstadt")
    switch_modules(db_session, group, {"mitglieder"})
    member(db_session, group, Role.MEMBER, extra_roles=("committee",))
    with mcp_client(app, settings, db_session, idp) as client:
        assert run(client, idp, "list_register_own_lists", GROUP)["count"] == 0
        refused = call_tool(client, token(idp), "create_register_own_list", {**WRITE, "data": DATA})
    assert "403" in error_text(refused)
