# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for the custom fields and the photo of the member records (#716).

Covers ``tutti.mcp_server.register_field_tools`` against the real API of the test app: list,
create, change, order and delete fields with dry runs, setting values by field name, the filter
arguments of ``search_register_people``, the rights of a reader (the restricted field does not exist
for them) and the photo removal tools. Names are invented.
"""

# ruff: noqa: F811
import io

from fastapi import FastAPI
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import make_group
from tests.test_mcp_committee_tools import run
from tests.test_mcp_register import GROUP, keeper_setup
from tests.test_mcp_server import (
    call_tool,
    error_text,
    idp,  # noqa: F401
    mcp_client,
    member,
    token,
)
from tutti.config import Settings
from tutti.groups.roles import COMMITTEE_KEY, standard_role
from tutti.models import Group, RegisterFieldValue, RegisterPerson, Role
from tutti.modules import switch_modules
from tutti.modules.mitglieder import photos


def person(db: Session, number: str, first: str) -> RegisterPerson:
    """Stores a person of the club of the only group.

    :param db: Database session.
    :param number: Member number.
    :param first: First name.
    :return: The person.
    """
    made = RegisterPerson(
        account_id=db.scalars(select(Group.account_id)).first(),
        member_number=number,
        first_name=first,
        last_name="Beispiel",
    )
    db.add(made)
    db.commit()
    return made


def test_field_tools_create_change_order_and_delete(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Every writing tool answers a plan first; the fields are found by name."""
    keeper_setup(db_session)
    size = {"name": "Größe", "kind": "choice", "choices": ["S", "M"], "visibility": "lesen"}
    key = {"name": "Schlüssel", "kind": "text"}
    with mcp_client(app, settings, db_session, idp) as client:
        plan = run(client, idp, "create_register_field", {**GROUP, "data": size})
        assert plan["dry_run"] is True and plan["same_name_exists"] == []
        assert run(client, idp, "list_register_fields", GROUP)["count"] == 0
        made = run(client, idp, "create_register_field", {**GROUP, "data": size, "dry_run": False})
        assert made["written"] and made["field"]["choices"] == ["S", "M"]
        run(client, idp, "create_register_field", {**GROUP, "data": key, "dry_run": False})
        assert run(client, idp, "create_register_field", {**GROUP, "data": key})["same_name_exists"]
        refused = call_tool(
            client, token(idp), "create_register_field", {**GROUP, "data": key, "dry_run": False}
        )
        assert "409" in error_text(refused)

        plan = run(
            client,
            idp,
            "update_register_field",
            {**GROUP, "field": "größe", "data": {"visibility": "bearbeiten"}},
        )
        assert plan["would_change"] == {"visibility": "bearbeiten"}
        changed = run(
            client,
            idp,
            "update_register_field",
            {**GROUP, "field": "größe", "data": {"name": "Konfektion"}, "dry_run": False},
        )
        assert changed["field"]["name"] == "Konfektion"
        ordered = run(
            client,
            idp,
            "reorder_register_fields",
            {**GROUP, "fields": ["Schlüssel", "Konfektion"], "dry_run": False},
        )
        assert [f["name"] for f in ordered["fields"]] == ["Schlüssel", "Konfektion"]

        plan = run(client, idp, "delete_register_field", {**GROUP, "field": "Schlüssel"})
        assert plan["would_delete"]["name"] == "Schlüssel"
        assert run(client, idp, "list_register_fields", GROUP)["count"] == 2
        run(client, idp, "delete_register_field", {**GROUP, "field": "Schlüssel", "dry_run": False})
        listed = run(client, idp, "list_register_fields", GROUP)
        assert [f["name"] for f in listed["fields"]] == ["Konfektion"]
        unknown = call_tool(client, token(idp), "delete_register_field", {**GROUP, "field": "x"})
        assert "404" in error_text(unknown)


def test_value_tool_sets_values_by_field_name_and_the_search_filters(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Values are set by field name, checked as a whole and found again by the search filter."""
    keeper_setup(db_session)
    anna = person(db_session, "1", "Anna")
    person(db_session, "2", "Bernd")
    with mcp_client(app, settings, db_session, idp) as client:
        for data in (
            {"name": "Größe", "kind": "choice", "choices": ["S", "M"]},
            {"name": "Beitrag", "kind": "number"},
        ):
            run(client, idp, "create_register_field", {**GROUP, "data": data, "dry_run": False})

        args = {**GROUP, "person": "Anna Beispiel", "values": {"Größe": "m", "Beitrag": "12,5"}}
        plan = run(client, idp, "set_register_field_values", args)
        assert plan["would_set"] == {"Größe": "m", "Beitrag": "12,5"}
        assert db_session.scalars(select(RegisterFieldValue)).all() == []
        done = run(client, idp, "set_register_field_values", {**args, "dry_run": False})
        assert {f["name"]: f["value"] for f in done["fields"]} == {"Größe": "M", "Beitrag": "12.5"}
        bad = call_tool(
            client,
            token(idp),
            "set_register_field_values",
            {**GROUP, "person": "1", "values": {"Beitrag": "viel"}, "dry_run": False},
        )
        assert "422" in error_text(bad)
        missing = call_tool(
            client,
            token(idp),
            "set_register_field_values",
            {**GROUP, "person": "1", "values": {"Gibt es nicht": "x"}},
        )
        assert "404" in error_text(missing)

        found = run(
            client, idp, "search_register_people", {**GROUP, "field": "größe", "field_value": "M"}
        )
        assert [p["id"] for p in found["people"]] == [str(anna.id)]
        none = run(
            client, idp, "search_register_people", {**GROUP, "field": "Größe", "field_value": "S"}
        )
        assert none["total"] == 0
        sheet = run(client, idp, "get_register_person", {**GROUP, "person": "1"})
        assert {f["name"] for f in sheet["fields"]} == {"Größe", "Beitrag"}


def test_a_reader_does_not_see_the_restricted_field_and_cannot_set_values(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The restricted field is missing in the list and as a filter for a reader; writing is 403."""
    group = make_group(db_session, "beispielstadt", "Stadtkapelle Beispielstadt")
    switch_modules(db_session, group, {"mitglieder"})
    membership = member(db_session, group, Role.MEMBER, extra_roles=("mitglieder",))
    make_person = person(db_session, "1", "Anna")
    with mcp_client(app, settings, db_session, idp) as client:
        for name, visibility in (("Offen", "lesen"), ("Intern", "bearbeiten")):
            data = {"name": name, "kind": "text", "visibility": visibility}
            run(client, idp, "create_register_field", {**GROUP, "data": data, "dry_run": False})
        assert run(client, idp, "list_register_fields", GROUP)["count"] == 2

        membership.roles = [standard_role(db_session, group.id, COMMITTEE_KEY)]
        db_session.commit()

        listed = run(client, idp, "list_register_fields", GROUP)
        assert [f["name"] for f in listed["fields"]] == ["Offen"]
        hidden = call_tool(
            client,
            token(idp),
            "search_register_people",
            {**GROUP, "field": "Intern", "field_value": "x"},
        )
        assert "404" in error_text(hidden)
        denied = call_tool(
            client,
            token(idp),
            "set_register_field_values",
            {**GROUP, "person": str(make_person.id), "values": {"Offen": "x"}, "dry_run": False},
        )
        assert "403" in error_text(denied)


def test_photo_tools_remove_the_photo_of_a_person_and_the_own_one(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The removal tools plan first, then delete; without a photo the API answers 404."""
    keeper_setup(db_session)
    anna = person(db_session, "1", "Anna")
    buffer = io.BytesIO()
    Image.new("RGB", (40, 40), (10, 120, 60)).save(buffer, "PNG")
    photos.store_photo(db_session, settings, anna, buffer.getvalue())
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as client:
        plan = run(client, idp, "delete_register_person_photo", {**GROUP, "person": "1"})
        assert plan["dry_run"] is True
        db_session.refresh(anna)
        assert anna.photo_key is not None
        done = run(
            client, idp, "delete_register_person_photo", {**GROUP, "person": "1", "dry_run": False}
        )
        assert done["written"]
        db_session.refresh(anna)
        assert anna.photo_key is None
        again = call_tool(
            client,
            token(idp),
            "delete_register_person_photo",
            {**GROUP, "person": "1", "dry_run": False},
        )
        assert "404" in error_text(again)
        own = call_tool(client, token(idp), "delete_my_register_photo", {**GROUP, "dry_run": False})
        assert "404" in error_text(own)
        assert run(client, idp, "delete_my_register_photo", GROUP)["dry_run"] is True
