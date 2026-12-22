# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the MCP tools of the public setlist link and the return of a handover (#925)."""

# ruff: noqa: F811

import pytest
from fastapi import FastAPI
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import make_group, make_score_set, make_setlist
from tests.test_loan_slip import put_loan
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
from tutti.models import Loan, Role

GROUP = {"group": "beispielstadt"}


@pytest.fixture
def editor(db_session: Session) -> object:
    """Makes the MCP user an editor of a group.

    :param db_session: Database session of the test.
    :return: The group.
    """
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR)
    db_session.commit()
    return group


def test_share_setlist_plans_by_default_and_creates_when_asked(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, editor: object
) -> None:
    """The dry run shows the current link; the real run creates one that can be read and revoked."""
    setlist = make_setlist(db_session, editor, "Frühjahrskonzert")
    arguments = {**GROUP, "setlist_id": str(setlist.id)}
    with mcp_client(app, settings, db_session, idp) as client:
        planned = run(client, idp, "share_setlist", arguments)
        assert planned["dry_run"] is True
        assert planned["current"]["active"] is False

        created = run(client, idp, "share_setlist", {**arguments, "dry_run": False})
        shown = run(client, idp, "get_setlist_share", arguments)
        revoke_plan = run(client, idp, "revoke_setlist_share", arguments)
        revoked = run(client, idp, "revoke_setlist_share", {**arguments, "dry_run": False})
        after = run(client, idp, "get_setlist_share", arguments)

    assert created["share"]["active"] is True and "/s/" in created["share"]["url"]
    assert shown["url"] == created["share"]["url"]
    assert revoke_plan["would_revoke"] is True
    assert revoked["written"] is True
    assert after["active"] is False


def test_return_handover_checks_the_lines_and_takes_back_when_asked(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, editor: object
) -> None:
    """The dry run lists what is out and reports foreign lines; the real run takes back."""
    loans = [
        put_loan(db_session, editor, make_score_set(db_session, editor, f"Marsch {n}").id)
        for n in (1, 2)
    ]
    arguments = {
        **GROUP,
        "loan_id": str(loans[0].id),
        "lines": [{"loan_id": str(loans[0].id), "condition": "good"}],
    }
    with mcp_client(app, settings, db_session, idp) as client:
        out = run(client, idp, "list_handover", {**GROUP, "loan_id": str(loans[0].id)})
        planned = run(client, idp, "return_handover", arguments)
        db_session.expire_all()
        assert loans[0].returned_on is None
        done = run(client, idp, "return_handover", {**arguments, "dry_run": False})

    assert out["count"] == 2
    assert planned["dry_run"] is True and planned["ignored"] == []
    assert done["written"] is True and len(done["loans"]) == 1
    db_session.expire_all()
    assert db_session.get(Loan, loans[0].id).returned_on is not None
    assert db_session.get(Loan, loans[1].id).returned_on is None


def test_a_dry_run_without_an_open_line_is_refused(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, editor: object
) -> None:
    """Lines that name nothing still out are the error the real return would give."""
    loan = put_loan(db_session, editor, make_score_set(db_session, editor, "Marsch").id)
    stranger = "00000000-0000-0000-0000-000000000000"
    with mcp_client(app, settings, db_session, idp) as client:
        result = call_tool(
            client,
            token(idp),
            "return_handover",
            {**GROUP, "loan_id": str(loan.id), "lines": [{"loan_id": stranger}]},
        )

    assert "422" in error_text(result)
