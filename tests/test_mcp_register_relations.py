# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for relations and guardians of the member records (#716).

Covers ``tutti.mcp_server.register_relation_tools`` and the ``person`` argument of the "my entry"
tools against the real API of the test app: dry runs, adding a relation to a person of the club and
to a new external person, removing, and a guardian reading and changing a minor child. Names are
invented.
"""

# ruff: noqa: F811
from datetime import timedelta

from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.test_mcp_committee_tools import run
from tests.test_mcp_register import GROUP, keeper_setup
from tests.test_mcp_server import (
    call_tool,
    error_text,
    idp,  # noqa: F401
    mcp_client,
    token,
)
from tutti.clock import today
from tutti.config import Settings
from tutti.models import Group, Membership, RegisterPerson, RegisterRelation


def make(db: Session, number: str, first: str, **fields) -> RegisterPerson:  # noqa: ANN003
    """Stores a person of the club of the only group.

    :param db: Database session.
    :param number: Member number.
    :param first: First name.
    :param fields: More columns.
    :return: The person.
    """
    person = RegisterPerson(
        account_id=db.scalars(select(Group.account_id)).first(),
        member_number=number,
        first_name=first,
        last_name="Beispiel",
        **fields,
    )
    db.add(person)
    db.commit()
    return person


def test_relation_tools_add_list_and_remove_with_dry_runs(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A relation is added to a known and to a new external person and removed again."""
    keeper_setup(db_session)
    make(db_session, "1", "Maria")
    make(db_session, "2", "Lena")
    with mcp_client(app, settings, db_session, idp) as client:
        args = {
            **GROUP,
            "person": "Lena Beispiel",
            "kind": "Erziehungsberechtigte(r)",
            "other": "Maria Beispiel",
        }
        assert run(client, idp, "add_register_relation", args)["dry_run"] is True
        assert db_session.scalars(select(RegisterRelation)).all() == []
        made = run(client, idp, "add_register_relation", {**args, "dry_run": False})
        assert made["relation"]["label"] == "Erziehungsberechtigte(r)"
        listed = run(client, idp, "list_register_relations", {**GROUP, "person": "Maria Beispiel"})
        assert listed["relations"][0]["label"] == "Kind (erziehungsberechtigt)"

        external = {
            **GROUP,
            "person": "Lena Beispiel",
            "kind": "Erziehungsberechtigte(r)",
            "new_person": {"first_name": "Heinz", "last_name": "Fremd"},
            "dry_run": False,
        }
        added = run(client, idp, "add_register_relation", external)
        assert added["relation"]["other"]["external"] and added["relation"]["guardian"]
        both = call_tool(client, token(idp), "add_register_relation", {**args, **external})
        assert "422" in error_text(both) or "other" in error_text(both).lower()

        rid = made["relation"]["id"]
        removal = {**GROUP, "person": "Lena Beispiel", "relation": rid}
        assert run(client, idp, "remove_register_relation", removal)["dry_run"] is True
        run(client, idp, "remove_register_relation", {**removal, "dry_run": False})
        left = run(client, idp, "list_register_relations", {**GROUP, "person": "Lena Beispiel"})
        assert left["count"] == 1


def test_a_guardian_reads_and_changes_the_child_through_the_person_argument(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """``list_my_register_people`` names the child; the "my entry" tools take it as ``person``."""
    keeper_setup(db_session)
    user_id = db_session.scalars(select(Membership.user_id)).first()
    mother = make(db_session, "1", "Maria", user_id=user_id)
    child = make(
        db_session, "2", "Lena", birth_date=today().replace(year=today().year - 9) - timedelta(30)
    )
    other = make(
        db_session, "3", "Max", birth_date=today().replace(year=today().year - 9) - timedelta(30)
    )
    db_session.add(
        RegisterRelation(
            account_id=mother.account_id,
            person_a_id=mother.id,
            kind_value_id=_kind(db_session),
            person_b_id=child.id,
        )
    )
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as client:
        people = run(client, idp, "list_my_register_people", GROUP)["people"]
        assert [p["id"] for p in people] == [str(mother.id), str(child.id)]
        entry = run(client, idp, "get_my_register_entry", {**GROUP, "person": str(child.id)})
        assert entry["first_name"] == "Lena"
        changed = run(
            client,
            idp,
            "update_my_register_entry",
            {**GROUP, "person": str(child.id), "data": {"city": "Beispielstadt"}},
        )
        assert changed["entry"]["city"] == "Beispielstadt"
        refused = call_tool(
            client, token(idp), "get_my_register_entry", {**GROUP, "person": str(other.id)}
        )
        assert "404" in error_text(refused)
        bad = call_tool(client, token(idp), "get_my_register_entry", {**GROUP, "person": "x"})
        assert "422" in error_text(bad)


def _kind(db: Session):  # noqa: ANN202
    """Finds the id of the relation kind "Erziehungsberechtigte(r)".

    :param db: Database session.
    :return: The id.
    """
    from tutti.models import RegisterValue, ValueKind

    return db.scalars(
        select(RegisterValue.id).where(
            RegisterValue.kind == ValueKind.RELATION,
            RegisterValue.name == "Erziehungsberechtigte(r)",
        )
    ).one()
