# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for round birthdays from the member records (#960, web part of #721).

The tools list what the committee can take over and take one over after a dry run. The database
is checked after each step; the errors of the API (404, 409) come through. People are invented.
"""

# ruff: noqa: F811
from datetime import timedelta

from fastapi import FastAPI
from sqlalchemy import func, select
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
from tests.test_register_birthdays import member as register_member
from tests.test_register_birthdays import turn_day
from tutti.config import Settings
from tutti.models import CommitteeBirthday
from tutti.modules import switch_modules
from tutti.modules.mitglieder.register import ensure_default_values

GROUP = {"group": "beispielstadt"}


def test_register_birthday_tools_list_dry_run_and_take_over(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The list offers the entry, the dry run writes nothing, the real run stores it once."""
    group = make_group(db_session, "beispielstadt", "Stadtkapelle Beispielstadt")
    switch_modules(db_session, group, {"ausschuss", "mitglieder"})
    ensure_default_values(db_session, group.account)
    member(db_session, group, extra_roles=("board",))
    person = register_member(db_session, group, "Rund", 50)
    db_session.commit()
    day = turn_day()
    args = {**GROUP, "person_id": str(person.id), "day": day.isoformat()}

    def stored() -> int:
        db_session.expire_all()
        return db_session.scalar(select(func.count()).select_from(CommitteeBirthday)) or 0

    with mcp_client(app, settings, db_session, idp) as client:
        listed = run(client, idp, "list_committee_register_birthdays", GROUP)
        assert listed["count"] == 1 and listed["birthdays"][0]["name"] == "Erika Rund"
        plan = run(client, idp, "take_committee_birthday_from_register", args)
        assert plan["dry_run"] is True and plan["would_take"]["age"] == 50
        assert stored() == 0
        made = run(client, idp, "take_committee_birthday_from_register", {**args, "dry_run": False})
        assert made["written"] is True and made["birthday"]["name"] == "Erika Rund"
        assert stored() == 1
        again = call_tool(client, token(idp), "take_committee_birthday_from_register", args)
        assert "409" in error_text(again)
        other = {**args, "day": (day + timedelta(days=1)).isoformat()}
        unknown = call_tool(client, token(idp), "take_committee_birthday_from_register", other)
        assert "404" in error_text(unknown)
    assert stored() == 1
