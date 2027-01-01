# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for the letters of the committee (#1433).

Covers ``tutti.mcp_server.committee_letter_tools`` against the real API of the test app: a dry run
writes nothing (the database is checked), the real run writes, and the errors of the API (403,
404, 409, 422) come through. Clubs and people are invented.
"""

# ruff: noqa: F811
import uuid
from typing import Any

from fastapi import FastAPI
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.test_mcp_committee_records import GROUP, count
from tests.test_mcp_committee_tools import committee_group, run
from tests.test_mcp_server import (
    call_tool,
    error_text,
    idp,  # noqa: F401
    mcp_client,
    member,
    token,
)
from tutti.config import Settings
from tutti.models import Address, CommitteeLetter, CommitteeLetterTemplate

REAL = {**GROUP, "dry_run": False}


def test_a_letter_from_the_template_to_the_filed_pdf(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Address, template, draft, open placeholder, sent: every step needs its real call."""
    group = committee_group(db_session)
    member(db_session, group, extra_roles=("committee",))
    with mcp_client(app, settings, db_session, idp) as client:

        def do(name: str, **arguments: Any) -> Any:
            """Calls a tool for real and reads its answer."""
            return run(client, idp, name, {**REAL, **arguments})

        def plan(name: str, **arguments: Any) -> Any:
            """Calls a tool as the dry run it is by default and reads its answer."""
            answer = run(client, idp, name, {**GROUP, **arguments})
            assert answer["written"] is False
            return answer

        def fails(name: str, **arguments: Any) -> str:
            """Calls a tool for real and reads its error."""
            return error_text(call_tool(client, token(idp), name, {**REAL, **arguments}))

        club = {"name": "Brassband Musterhausen", "address": "Hauptstraße 1\n12345 Musterhausen"}
        plan("create_address", data=club)
        assert count(db_session, Address) == 0
        address_id = do("create_address", data=club)["address"]["id"]
        texts = {"name": "Einladung", "subject": "Einladung", "body": "Beginn: {uhrzeit}"}
        plan("create_committee_letter_template", data=texts)
        assert count(db_session, CommitteeLetterTemplate) == 0
        made = do("create_committee_letter_template", data=texts)
        template_id = made["letter_template"]["id"]

        data = {"letter_template_id": template_id, "recipients": [{"address_id": address_id}]}
        assert plan("create_committee_letter", data=data)["would_create"] == data
        assert count(db_session, CommitteeLetter) == 0
        letter = do("create_committee_letter", data=data)["letter"]
        letter_id = letter["id"]
        assert letter["body"] == texts["body"]
        assert letter["recipients"][0]["name"] == club["name"]

        shown = plan("mark_committee_letter_sent", letter_id=letter_id)
        assert shown["open_points"] == [{"placeholder": "uhrzeit", "recipient": None}]
        assert shown["recipients"] == [club["name"]]
        assert "422" in fails("mark_committee_letter_sent", letter_id=letter_id)
        patch = {"body": "Beginn: 19 Uhr"}
        shown = plan("update_committee_letter", letter_id=letter_id, data=patch)
        assert shown["would_change"] == patch and shown["letter"]["body"] == texts["body"]
        read = run(client, idp, "get_committee_letter", {**GROUP, "letter_id": letter_id})
        assert read["body"] == texts["body"]
        do("update_committee_letter", letter_id=letter_id, data=patch)
        assert do("mark_committee_letter_sent", letter_id=letter_id)["letter"]["status"] == "sent"

        assert "409" in fails("update_committee_letter", letter_id=letter_id, data=patch)
        for name, arguments in (
            ("update_committee_letter", {"data": patch}),
            ("mark_committee_letter_sent", {}),
        ):
            call = {**GROUP, "letter_id": letter_id, **arguments}
            assert "409" in error_text(call_tool(client, token(idp), name, call))
        plan("copy_committee_letter", letter_id=letter_id)
        assert count(db_session, CommitteeLetter) == 1
        copy = do("copy_committee_letter", letter_id=letter_id)["letter"]
        assert copy["status"] == "draft" and copy["body"] == patch["body"]
        drafts = run(client, idp, "list_committee_letters", {**GROUP, "status": "draft"})
        assert [each["id"] for each in drafts["letters"]] == [copy["id"]]
        found = run(client, idp, "list_committee_letters", {**GROUP, "q": "musterhausen"})
        assert found["count"] == 2

        plan("delete_committee_letter", letter_id=copy["id"])
        assert count(db_session, CommitteeLetter) == 2
        do("delete_committee_letter", letter_id=copy["id"])
        assert count(db_session, CommitteeLetter) == 1
        assert "404" in fails("delete_committee_letter", letter_id=str(uuid.uuid4()))


def test_address_book_templates_and_letterhead_are_kept(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Change and delete an entry and a template; the letterhead keeps the field left out."""
    group = committee_group(db_session)
    db_session.add(Address(group_id=group.id, name="Exampleton Community Band"))
    db_session.add(CommitteeLetterTemplate(group_id=group.id, name="Dank"))
    db_session.commit()
    member(db_session, group, extra_roles=("committee",))
    with mcp_client(app, settings, db_session, idp) as client:
        for tool, kind, listing, key, field in (
            ("address", "address", "list_addresses", "addresses", "address_id"),
            (
                "committee_letter_template",
                "letter_template",
                "list_committee_letter_templates",
                "letter_templates",
                "letter_template_id",
            ),
        ):
            entry = run(client, idp, listing, GROUP)[key][0]
            one = {field: entry["id"]}
            patch = {**one, "data": {"name": "Neuer Name"}}
            dry = run(client, idp, f"update_{tool}", {**GROUP, **patch})
            assert dry["written"] is False and dry[kind]["name"] == entry["name"]
            run(client, idp, f"update_{tool}", {**REAL, **patch})
            assert run(client, idp, listing, GROUP)[key][0]["name"] == "Neuer Name"
            empty = {**GROUP, **one, "data": {}}
            refused = call_tool(client, token(idp), f"update_{tool}", empty)
            assert "Keine Änderung" in error_text(refused)
            dry = run(client, idp, f"delete_{tool}", {**GROUP, **one})
            assert dry["would_delete"] == {"id": entry["id"], "name": "Neuer Name"}
            assert run(client, idp, listing, GROUP)["count"] == 1
            run(client, idp, f"delete_{tool}", {**REAL, **one})
            assert run(client, idp, listing, GROUP)["count"] == 0
            again = call_tool(client, token(idp), f"delete_{tool}", {**GROUP, **one})
            assert "404" in error_text(again)

        sender = {"data": {"sender": "Stadtkapelle Beispielstadt"}}
        run(client, idp, "set_committee_letter_settings", {**REAL, **sender})
        footer = {"data": {"footer": "Vorstand: Anna Beispiel"}}
        dry = run(client, idp, "set_committee_letter_settings", {**GROUP, **footer})
        assert dry["would_set"] == {**sender["data"], **footer["data"]}
        assert run(client, idp, "get_committee_letter_settings", GROUP)["footer"] == ""
        run(client, idp, "set_committee_letter_settings", {**REAL, **footer})
        assert run(client, idp, "get_committee_letter_settings", GROUP) == dry["would_set"]


def test_a_member_without_the_rights_is_refused_in_the_dry_run(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A plain member gets 403 for writing, for reading and for the setup, before any plan."""
    group = committee_group(db_session)
    member(db_session, group)
    some_id = str(uuid.uuid4())
    with mcp_client(app, settings, db_session, idp) as client:
        for name, arguments in (
            ("list_committee_letters", {}),
            ("create_committee_letter", {"data": {"subject": "Brief"}}),
            ("delete_committee_letter", {"letter_id": some_id}),
            ("create_address", {"data": {"name": "Brassband Musterhausen"}}),
            ("create_committee_letter_template", {"data": {"name": "Dank"}}),
            ("set_committee_letter_settings", {"data": {"sender": "Stadtkapelle"}}),
        ):
            answer = call_tool(client, token(idp), name, {**GROUP, **arguments})
            assert "403" in error_text(answer), name
