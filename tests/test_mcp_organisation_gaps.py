# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools that closed the gaps of the organisation module (#926).

Covers ``unmerge_feedback``, ``reset_project_info_sheet`` and the three tools for the default
texts of the printed sheets (``list_print_templates``, ``set_print_template``,
``reset_print_template``). The server runs around the test app like in ``tests/test_mcp_server.py``.
A dry run writes nothing; the tests look at the stored state, not only at the answer.
"""

# ruff: noqa: F811
from datetime import date

from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import make_project
from tests.test_mcp_server import (
    call_tool,
    error_text,
    idp,  # noqa: F401
    mcp_client,
    member,
    organisation_group,
    payload,
    token,
)
from tutti.config import Settings
from tutti.models import PlanningFeedback, PlanningInfoSheet, PlanningProject, PlanningSettings
from tutti.modules.organisation.print_templates import INFO_SHEET

# An event in the past, so the entries are noted after it
PAST = date(2026, 6, 6)


def world(db: Session) -> PlanningProject:
    """Creates the group with a member holding all organisation rights and a past event.

    :param db: Database session, committed at the end.
    :return: The project.
    """
    group = organisation_group(db)
    member(db, group, extra_roles=("organisation",))
    return make_project(db, group, "Sommerfest Beispielstadt", event_starts_on=PAST)


def test_unmerge_feedback_dry_run_names_the_entry_and_the_run_unmerges(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The dry run changes nothing; with ``dry_run=false`` the entry is listed on its own again."""
    project = world(db_session)
    with mcp_client(app, settings, db_session, idp) as test_client:
        arguments = {"project_id": str(project.id)}
        for text in ("Strom fehlte", "Kein Strom am Grill"):
            call_tool(
                test_client,
                token(idp),
                "add_feedback",
                {**arguments, "entries": [{"text": text}], "dry_run": False},
            )
        db_session.expire_all()
        rows = {row.body: row for row in db_session.scalars(select(PlanningFeedback))}
        target, second = rows["Strom fehlte"], rows["Kein Strom am Grill"]
        call_tool(
            test_client,
            token(idp),
            "evaluate_feedback",
            {
                **arguments,
                "merges": [{"target_id": str(target.id), "ids": [str(second.id)]}],
                "dry_run": False,
            },
        )
        db_session.expire_all()
        assert db_session.get(PlanningFeedback, second.id).merged_into_id == target.id

        dry = payload(
            call_tool(test_client, token(idp), "unmerge_feedback", {"feedback_id": str(second.id)})
        )
        db_session.expire_all()
        still_merged = db_session.get(PlanningFeedback, second.id).merged_into_id
        written = payload(
            call_tool(
                test_client,
                token(idp),
                "unmerge_feedback",
                {"feedback_id": str(second.id), "dry_run": False},
            )
        )
        db_session.expire_all()

    assert dry["written"] is False and dry["merged_into"] == str(target.id)
    assert still_merged == target.id
    assert written["written"] is True
    assert db_session.get(PlanningFeedback, second.id).merged_into_id is None


def test_reset_project_info_sheet_drops_the_own_texts(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The dry run shows the own sheet; the run deletes it, so the project uses the defaults."""
    project = world(db_session)
    with mcp_client(app, settings, db_session, idp) as test_client:
        call_tool(
            test_client,
            token(idp),
            "set_project_info_sheet",
            {
                "project_id": str(project.id),
                "data": {"intro": "Hallo Helfer"},
                "dry_run": False,
            },
        )
        dry = payload(
            call_tool(
                test_client, token(idp), "reset_project_info_sheet", {"project_id": str(project.id)}
            )
        )
        db_session.expire_all()
        kept = db_session.get(PlanningInfoSheet, project.id)
        written = payload(
            call_tool(
                test_client,
                token(idp),
                "reset_project_info_sheet",
                {"project_id": str(project.id), "dry_run": False},
            )
        )
        db_session.expire_all()

    assert dry["written"] is False and dry["would_drop"]["intro"] == "Hallo Helfer"
    assert kept is not None
    assert written["written"] is True and written["info_sheet"]["own"] is False
    assert db_session.get(PlanningInfoSheet, project.id) is None


def test_print_template_tools_read_save_and_reset(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The list shows the built-in texts, saving makes them the group's own, reset drops them."""
    project = world(db_session)
    group_id = project.group_id
    with mcp_client(app, settings, db_session, idp) as test_client:
        listed = payload(call_tool(test_client, token(idp), "list_print_templates", {}))
        dry = payload(
            call_tool(
                test_client,
                token(idp),
                "set_print_template",
                {"print_kind": INFO_SHEET, "texts": {"intro": "Willkommen!"}},
            )
        )
        db_session.expire_all()
        after_dry = db_session.get(PlanningSettings, group_id)
        saved = payload(
            call_tool(
                test_client,
                token(idp),
                "set_print_template",
                {"print_kind": INFO_SHEET, "texts": {"intro": "Willkommen!"}, "dry_run": False},
            )
        )
        reset_dry = payload(
            call_tool(test_client, token(idp), "reset_print_template", {"print_kind": INFO_SHEET})
        )
        reset = payload(
            call_tool(
                test_client,
                token(idp),
                "reset_print_template",
                {"print_kind": INFO_SHEET, "dry_run": False},
            )
        )
        unknown = call_tool(
            test_client,
            token(idp),
            "reset_print_template",
            {"print_kind": "etiketten", "dry_run": False},
        )
        unknown_dry = call_tool(
            test_client, token(idp), "set_print_template", {"print_kind": "etiketten", "texts": {}}
        )
        db_session.expire_all()

    assert listed["count"] == 1 and listed["print_templates"][0]["own"] is False
    assert dry["written"] is False and dry["current"]["own"] is False
    assert after_dry is None or INFO_SHEET not in (after_dry.print_texts or {})
    assert saved["written"] is True and saved["print_template"]["own"] is True
    assert reset_dry["written"] is False and reset_dry["would_drop"]["own"] is True
    assert reset["print_template"]["own"] is False
    assert "404" in error_text(unknown) and "404" in error_text(unknown_dry)
    final = db_session.get(PlanningSettings, group_id)
    assert INFO_SHEET not in (final.print_texts or {})
