# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the MCP tools of the history of setlists, projects, tasks and committee objects (#923).

The tools go through the API of the group, so the checks here cover what the tools add: the dry
run as the default, the object type in the path, and the refusals of the API as tool errors.
"""

# ruff: noqa: F811

import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import make_group
from tests.isolation_samples import build_foreign_objects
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
from tutti.models import ObjectEvent, Role
from tutti.modules import MODULES


@pytest.fixture
def objects(db_session: Session) -> dict[str, str]:
    """Creates a group with every module on, one sample of each object and an editor.

    :param db_session: Database session of the test.
    :return: The ids of the sample objects.
    """
    group = make_group(db_session, "beispielstadt")
    group.enabled_modules = [module.key for module in MODULES]
    member(db_session, group, Role.EDITOR)
    db_session.commit()
    return build_foreign_objects(db_session, group)


def corrections(db: Session) -> list[str]:
    """Reads the notes of all corrections in the history.

    :param db: Database session of the test.
    :return: The notes.
    """
    db.expire_all()
    rows = db.scalars(select(ObjectEvent).where(ObjectEvent.event == "correction"))
    return [str(row.note) for row in rows]


def test_add_history_correction_plans_by_default_and_writes_when_asked(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, objects: dict[str, str]
) -> None:
    """The dry run changes nothing; the real run adds the correction, which the list shows."""
    arguments = {
        "group": "beispielstadt",
        "object_type": "setlist",
        "object_id": objects["setlist_id"],
        "note": "Titel 3 gehört vor Titel 2",
    }
    with mcp_client(app, settings, db_session, idp) as client:
        plan = run(client, idp, "add_history_correction", arguments)
        assert plan["dry_run"] is True
        assert plan["written"] is False
        assert corrections(db_session) == []

        done = run(client, idp, "add_history_correction", {**arguments, "dry_run": False})
        assert done["written"] is True

        listed = run(
            client,
            idp,
            "list_history_events",
            {k: arguments[k] for k in ("group", "object_type", "object_id")},
        )

    assert corrections(db_session) == ["Titel 3 gehört vor Titel 2"]
    assert any(item["event"] == "correction" for item in listed["items"])


def test_a_blank_note_is_refused(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, objects: dict[str, str]
) -> None:
    """A note of blanks never reaches the API, neither as plan nor as write."""
    with mcp_client(app, settings, db_session, idp) as client:
        result = call_tool(
            client,
            token(idp),
            "add_history_correction",
            {
                "group": "beispielstadt",
                "object_type": "setlist",
                "object_id": objects["setlist_id"],
                "note": "   ",
                "dry_run": False,
            },
        )

    assert "422" in error_text(result)
    assert corrections(db_session) == []


def test_an_unknown_object_is_a_404(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, objects: dict[str, str]
) -> None:
    """An id that belongs to no object of the group is refused, also as a dry run."""
    with mcp_client(app, settings, db_session, idp) as client:
        result = call_tool(
            client,
            token(idp),
            "add_history_correction",
            {
                "group": "beispielstadt",
                "object_type": "project",
                "object_id": "00000000-0000-0000-0000-000000000000",
                "note": "Notiz",
            },
        )

    assert "404" in error_text(result)
