# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for the upcoming dates and the lists of the member records (#727).

Covers ``tutti.mcp_server.register_overview_tools`` against the real API of the test app: the
upcoming dates, a list of the board, the association report and the refusals (unknown kind, no
right to read). People are invented.
"""

# ruff: noqa: F811
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.test_mcp_committee_tools import run
from tests.test_mcp_register import GROUP, keeper_setup
from tests.test_mcp_register_honours import anna_with_twenty_years
from tests.test_mcp_server import (
    call_tool,
    error_text,
    idp,  # noqa: F401
    mcp_client,
    token,
)
from tests.test_register_erasure import LEFT, leave
from tutti.config import Settings
from tutti.models import Group, RegisterPerson


def test_upcoming_shows_the_parts_the_member_may_see(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The keeper reads the same parts as the start page; the bank part stays empty."""
    keeper_setup(db_session)
    anna_with_twenty_years(db_session)
    with mcp_client(app, settings, db_session, idp) as client:
        upcoming = run(client, idp, "get_register_upcoming", GROUP)
    assert set(upcoming) >= {"occasions", "honours_due", "qualifications", "mandates"}
    assert upcoming["mandates"] == []


def test_lists_and_the_association_report(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """An address list names the person, the report counts, and no bank data appears."""
    keeper_setup(db_session)
    anna_with_twenty_years(db_session)
    with mcp_client(app, settings, db_session, idp) as client:
        address = run(client, idp, "get_register_list", {**GROUP, "kind": "address"})
        report = run(client, idp, "get_register_list", {**GROUP, "kind": "report"})
        searched = run(
            client, idp, "get_register_list", {**GROUP, "kind": "address", "search": "Nobody"}
        )
        birthdays = run(
            client, idp, "get_register_list", {**GROUP, "kind": "round_birthdays", "year": 2031}
        )
    assert birthdays["starts_on"] == "2031-01-01"
    assert address["kind"] == "address"
    assert any("Treu" in " ".join(row) for row in address["rows"])
    assert report["kind"] == "report" and report["rows"]
    assert searched["rows"] == []
    assert "iban" not in str(address).lower()


def test_an_unknown_kind_is_refused(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A kind the lists do not know is refused by the tool before the API is called."""
    keeper_setup(db_session)
    with mcp_client(app, settings, db_session, idp) as client:
        result = call_tool(client, token(idp), "get_register_list", {**GROUP, "kind": "bank"})
    assert "kind" in error_text(result).lower()


def test_privacy_log_lineup_and_history_tools_read_the_api(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The four reading tools answer with the shape of their API route."""
    keeper_setup(db_session)
    anna = anna_with_twenty_years(db_session)
    with mcp_client(app, settings, db_session, idp) as client:
        privacy = run(client, idp, "get_register_privacy", GROUP)
        lineup = run(client, idp, "get_register_lineup", {**GROUP, "on": "2026-06-01"})
        history = run(
            client, idp, "get_register_person_history", {**GROUP, "person_id": str(anna.id)}
        )
    assert "retention" in privacy
    assert lineup["on"] == "2026-06-01"
    assert "items" in history


def test_person_correction_tool_shows_the_note_before_it_writes(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The dry run changes nothing; with dry_run off the note shows in the history."""
    keeper_setup(db_session)
    anna = anna_with_twenty_years(db_session)
    args = {**GROUP, "person_id": str(anna.id), "data": {"note": "Adresse geprüft"}}
    with mcp_client(app, settings, db_session, idp) as client:
        plan = run(client, idp, "add_register_person_correction", args)
        before = run(
            client, idp, "get_register_person_history", {**GROUP, "person_id": str(anna.id)}
        )
        done = run(client, idp, "add_register_person_correction", {**args, "dry_run": False})
        after = run(
            client, idp, "get_register_person_history", {**GROUP, "person_id": str(anna.id)}
        )
    assert plan["dry_run"] is True and plan["would_add"] == {"note": "Adresse geprüft"}
    assert done["written"] is True
    assert after["total"] == before["total"] + 1


def test_privacy_tools_save_the_settings_and_never_erase(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The settings are replaced; a person who is due is named, erasing stays with a person."""
    keeper_setup(db_session)
    group = db_session.scalars(select(Group)).one()
    gone = RegisterPerson(
        account_id=group.account_id, member_number="9", first_name="Gerd", last_name="Gegangen"
    )
    recent = RegisterPerson(
        account_id=group.account_id, member_number="8", first_name="Rita", last_name="Recht"
    )
    undated = RegisterPerson(
        account_id=group.account_id, member_number="7", first_name="Uta", last_name="Ungewiss"
    )
    db_session.add_all([gone, recent, undated])
    db_session.flush()
    leave(db_session, group, gone, "Ausgetreten", LEFT)
    leave(db_session, group, undated, "Ausgetreten", None)
    with mcp_client(app, settings, db_session, idp) as client:
        # Nobody who leaves the chronicle out loses it (#1071)
        new = {"left_months": 12, "deceased_months": None, "keep_chronicle": True}
        before = run(client, idp, "get_register_privacy", GROUP)["retention"]
        planned = run(client, idp, "set_register_privacy", {**GROUP, "left_months": 12})
        assert (planned["written"], planned["would_set"]) == (False, new)
        assert planned["settings"] == before != new
        assert run(client, idp, "get_register_privacy", GROUP)["retention"] == before
        saved = run(
            client, idp, "set_register_privacy", {**GROUP, "left_months": 12, "dry_run": False}
        )
        assert saved["settings"] == new

        privacy = run(client, idp, "get_register_privacy", GROUP)
        assert [row["person_id"] for row in privacy["due"]] == [str(gone.id)]
        # Nobody knows when this one left, so there is no period (#1256)
        unknown = [(row["person_id"], row["status"]) for row in privacy["left_on_unknown"]]
        assert unknown == [(str(undated.id), "Ausgetreten")]
        path = f"/register/privacy/{gone.id}/erase"
        refused = call_tool(
            client,
            token(idp),
            "call_api",
            {**GROUP, "method": "POST", "path": path, "dry_run": False},
        )
        assert "KI-Assistenten" in error_text(refused)
    db_session.expire_all()
    assert db_session.get(RegisterPerson, gone.id).erased_on is None
