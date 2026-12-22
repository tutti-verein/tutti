# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools that closed the gaps of the committee module (#927).

Covers ``add_meeting_section``, ``delete_meeting_section`` and ``order_committee_offices``
against the real API of the test app, as ``tests/test_mcp_committee_meetings.py`` does: a dry run
changes nothing in the database, the real run writes, the errors of the API come through.
Groups and names are invented.
"""

# ruff: noqa: F811
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.test_mcp_committee_meetings import GROUP, args, meeting_row
from tests.test_mcp_committee_tools import run
from tests.test_mcp_committee_write import september
from tests.test_mcp_server import (
    call_tool,
    error_text,
    idp,  # noqa: F401
    mcp_client,
    token,
)
from tutti.config import Settings
from tutti.models import CommitteeOffice, CommitteeSection, MeetingStatus


def section_names(db: Session, data) -> list[str]:  # noqa: ANN001
    """Lists the names of the sections of the meeting of the tests in order.

    :param db: Database session.
    :param data: The meeting of the tests.
    :return: The names.
    """
    db.expire_all()
    return list(
        db.scalars(
            select(CommitteeSection.name)
            .where(CommitteeSection.meeting_id == data.meeting.id)
            .order_by(CommitteeSection.position)
        )
    )


def test_add_and_delete_a_section(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The dry runs write nothing; the real runs add and remove a rubric of the agenda."""
    data = september(db_session)
    before = section_names(db_session, data)
    with mcp_client(app, settings, db_session, idp) as client:
        dry = run(client, idp, "add_meeting_section", args(data, name="Verschiedenes"))
        unchanged = section_names(db_session, data)
        nothing = call_tool(client, token(idp), "add_meeting_section", args(data))
        run(client, idp, "add_meeting_section", args(data, name="Verschiedenes", dry_run=False))
        added = section_names(db_session, data)
        dry_delete = run(client, idp, "delete_meeting_section", args(data, section="verschiedenes"))
        still = section_names(db_session, data)
        run(
            client,
            idp,
            "delete_meeting_section",
            args(data, section="Verschiedenes", dry_run=False),
        )
        removed = section_names(db_session, data)
        full = str(data.items[0].section_id)
        refused = call_tool(client, token(idp), "delete_meeting_section", args(data, section=full))
        unknown = call_tool(
            client,
            token(idp),
            "delete_meeting_section",
            args(data, section="00000000-0000-4000-8000-000000000000"),
        )
    assert dry["written"] is False and dry["would_add"]["name"] == "Verschiedenes"
    assert unchanged == before and added == [*before, "Verschiedenes"]
    assert "422" in error_text(nothing)
    assert dry_delete["would_delete"]["name"] == "Verschiedenes" and still == added
    assert removed == before
    assert "422" in error_text(refused) and "404" in error_text(unknown)


def test_sections_of_closed_minutes_are_refused_in_the_dry_run(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Closed minutes answer 409 already in the dry run."""
    data = september(db_session)
    meeting_row(db_session, data).status = MeetingStatus.FINAL
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as client:
        added = call_tool(client, token(idp), "add_meeting_section", args(data, name="Neu"))
        removed = call_tool(
            client,
            token(idp),
            "delete_meeting_section",
            args(data, section=str(data.items[0].section_id)),
        )
    assert "409" in error_text(added) and "409" in error_text(removed)


def test_order_committee_offices(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The dry run shows the new order, the real run stores it."""
    september(db_session)
    with mcp_client(app, settings, db_session, idp) as client:
        ids = [
            run(
                client,
                idp,
                "create_committee_office",
                {**GROUP, "data": {"name": name}, "dry_run": False},
            )["office"]["id"]
            for name in ("Vorsitz", "Kasse")
        ]
        order = {**GROUP, "ids": [ids[1]]}
        dry = run(client, idp, "order_committee_offices", order)
        unchanged = [
            each.name
            for each in db_session.scalars(
                select(CommitteeOffice).order_by(CommitteeOffice.position)
            )
        ]
        run(client, idp, "order_committee_offices", {**order, "dry_run": False})
        listed = run(client, idp, "list_committee_offices", GROUP)["offices"]
    assert dry["would_order"] == ["Kasse", "Vorsitz"] and unchanged == ["Vorsitz", "Kasse"]
    assert [each["name"] for each in listed] == ["Kasse", "Vorsitz"]
