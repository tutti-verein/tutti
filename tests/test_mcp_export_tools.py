# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the MCP tools of the export of a single module of a group (#924)."""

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
from tutti.models import AccountExport, ExportState, Role
from tutti.modules import MODULES

GROUP = {"group": "beispielstadt"}


@pytest.fixture
def editor(db_session: Session) -> object:
    """Makes the MCP user an editor of a group that has every module on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    group = make_group(db_session, "beispielstadt")
    group.enabled_modules = [module.key for module in MODULES]
    member(db_session, group, Role.EDITOR)
    db_session.commit()
    return group


def test_the_parts_list_holds_what_the_editor_may_export(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, editor: object
) -> None:
    """The editor holds every standard role, so the core and the modules are on the list."""
    with mcp_client(app, settings, db_session, idp) as client:
        parts = run(client, idp, "list_export_parts", GROUP)

    keys = [part["key"] for part in parts["parts"]]
    assert keys[0] == "allgemein"
    assert {"noten", "inventar", "organisation", "ausschuss"} <= set(keys)


def test_start_module_export_plans_by_default_and_queues_when_asked(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, editor: object
) -> None:
    """The dry run changes nothing; the real run queues one export that the list shows."""
    with mcp_client(app, settings, db_session, idp) as client:
        planned = run(client, idp, "start_module_export", {**GROUP, "part": "noten"})
        assert planned["dry_run"] is True
        assert db_session.scalars(select(AccountExport)).all() == []

        started = run(
            client, idp, "start_module_export", {**GROUP, "part": "noten", "dry_run": False}
        )
        listed = run(client, idp, "list_module_exports", {**GROUP, "part": "noten"})

    assert started["written"] is True
    assert listed["count"] == 1


def test_a_running_export_makes_the_dry_run_fail_with_409(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, editor: object
) -> None:
    """The dry run reports what the real start would refuse."""
    db_session.add(
        AccountExport(
            account_id=editor.account_id,
            group_id=editor.id,
            module_key="noten",
            state=ExportState.RUNNING,
        )
    )
    db_session.commit()

    with mcp_client(app, settings, db_session, idp) as client:
        result = call_tool(client, token(idp), "start_module_export", {**GROUP, "part": "noten"})

    assert "409" in error_text(result)


def test_an_unknown_part_is_a_404(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, editor: object
) -> None:
    """A key that names no part is refused by the API."""
    with mcp_client(app, settings, db_session, idp) as client:
        result = call_tool(client, token(idp), "list_module_exports", {**GROUP, "part": "xyz"})

    assert "404" in error_text(result)
