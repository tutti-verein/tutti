# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for the forms on paper (#1429): the declaration of joining and the sheet
for expenses. The plan comes first and writes nothing; names are invented.
"""

# ruff: noqa: F811
import uuid

from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.fee_run_helpers import Club
from tests.test_mcp_committee_tools import run
from tests.test_mcp_register_fee_entities import friends  # noqa: F401
from tests.test_mcp_register_fee_runs import GROUP, WRITE, club  # noqa: F401
from tests.test_mcp_server import call_tool, error_text, idp, mcp_client, token  # noqa: F401
from tests.test_register_fee_entities import NAME
from tutti.config import Settings
from tutti.models import RegisterCreditor, RegisterSettings

TOOL = "update_register_joining_form"


def test_an_assistant_writes_the_form_of_the_association(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,
    club: Club,
    friends: uuid.UUID,
) -> None:
    """By name, field by field; without a name it is the form of the club."""
    entity = {"legal_entity": NAME}
    stored = select(RegisterCreditor.joining_form)
    with mcp_client(app, settings, db_session, idp) as client:
        shown = run(client, idp, "get_register_joining_forms", GROUP)
        assert [form["books_id"] for form in shown["forms"]] == [
            str(club.account_id),
            str(friends),
        ]
        text = {"note": "Bitte bei Kim abgeben.", "mandate": False}
        plan = run(client, idp, TOOL, GROUP | entity | text)
        assert plan["dry_run"] and plan["form"]["legal_entity"] == NAME
        assert db_session.scalars(stored).one() == {}
        made = run(client, idp, TOOL, WRITE | entity | text)
        assert made["form"]["own"] == ["mandate", "note"]
        back = run(client, idp, TOOL, WRITE | entity | {"use_built_in": ["mandate"]})
        assert back["form"]["own"] == ["note"]

        run(client, idp, TOOL, WRITE | {"as_of": "Januar 2027"})
        db_session.expire_all()
        assert db_session.scalars(stored).one() == {"note": "Bitte bei Kim abgeben."}
        own = db_session.get_one(RegisterSettings, club.account_id)
        assert own.joining_form == {"as_of": "Januar 2027"}

        nothing = call_tool(client, token(idp), TOOL, GROUP)
        assert "nichts zu ändern" in error_text(nothing)
        wrong = call_tool(client, token(idp), TOOL, WRITE | {"use_built_in": ["iban"]})
        assert "422" in error_text(wrong)
