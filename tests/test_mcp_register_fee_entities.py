# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for fees with several legal entities (#1391).

An assistant names the friends' association by its name or its books: for a fee kind, the creditor
data, a mandate and the list of open charges. A name the club does not have is refused, and the
IBAN of the association stays out of reach like that of the club. Names are invented.
"""

# ruff: noqa: F811
import uuid

import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.fee_run_helpers import Club
from tests.test_mcp_committee_tools import run
from tests.test_mcp_register_fee_runs import GROUP, WRITE, club  # noqa: F401
from tests.test_mcp_server import call_tool, error_text, idp, mcp_client, token  # noqa: F401
from tests.test_register_fee_entities import NAME, OTHER_CREDITOR, OTHER_IBAN, add_friends
from tutti.config import Settings
from tutti.models import RegisterCreditor, RegisterFeeKind, RegisterMandate, RegisterSettings


@pytest.fixture
def friends(club: Club) -> uuid.UUID:
    """Adds the friends' association.

    :param club: The club.
    :return: Id of its books.
    """
    books_id = add_friends(club.db, club.settings, club.account_id)
    club.db.commit()
    return books_id


def test_an_assistant_sets_up_fees_of_the_association(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,
    club: Club,
    friends: uuid.UUID,
) -> None:
    """Fee kind and creditor data by name, the plan comes first and writes nothing."""
    entity = {"legal_entity": NAME.upper()}
    kind = {"name": "Förderbeitrag", "amount": "24.00", "rhythm": "yearly"}
    with mcp_client(app, settings, db_session, idp) as client:
        shown = run(client, idp, "get_register_fee_settings", GROUP)
        names = {row["name"]: row["creditor_id"] for row in shown["legal_entities"]}
        assert names[NAME] == OTHER_CREDITOR and OTHER_IBAN not in str(shown)

        plan = run(client, idp, "create_register_fee_kind", GROUP | kind | entity)
        assert plan["dry_run"] and str(friends) in str(plan)
        assert db_session.scalars(select(RegisterFeeKind)).all() == []
        made = run(client, idp, "create_register_fee_kind", WRITE | kind | entity)
        assert NAME in str(made)
        row = db_session.scalars(select(RegisterFeeKind)).one()
        assert row.accounting_books_id == friends

        holder = {"account_holder": "Förderverein"}
        run(client, idp, "update_register_fee_settings", WRITE | holder | entity)
        db_session.expire_all()
        assert db_session.scalars(select(RegisterCreditor)).one().account_holder == "Förderverein"

        unknown = call_tool(
            client,
            token(idp),
            "create_register_fee_kind",
            GROUP | kind | {"legal_entity": "Verein Unbekannt"},
        )
        assert "Verein Unbekannt" in error_text(unknown)

        club.group.account.name = NAME.upper()
        db_session.commit()
        twice = call_tool(client, token(idp), "create_register_fee_kind", GROUP | kind | entity)
        assert str(friends) in error_text(twice) and "409" in error_text(twice)


def test_an_assistant_writes_a_mandate_and_filters_charges(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,
    club: Club,
    friends: uuid.UUID,
) -> None:
    """The mandate belongs to the association only; the books find it as well as the name."""
    anna = club.payer("Anna", club.kind())
    clara = club.person("Clara")
    club.assign(clara, club.kind(name="Zweitbeitrag"))
    club.closed(*db_session.scalars(select(RegisterFeeKind)).all())
    db_session.commit()
    who = {"person": str(anna.id), "legal_entity": str(friends)}
    signed = {"mandate_reference": "FV-1", "mandate_date": "2027-01-15"}
    with mcp_client(app, settings, db_session, idp) as client:
        plan = run(client, idp, "update_register_person_mandate", GROUP | who | signed)
        assert plan["dry_run"] and plan["books_id"] == str(friends)
        assert db_session.scalars(select(RegisterMandate)).all() == []
        answer = run(client, idp, "update_register_person_mandate", WRITE | who | signed)
        (mandate,) = answer["bank"]["mandates"]
        assert (mandate["legal_entity"], mandate["mandate_reference"]) == (NAME, "FV-1")
        nothing = call_tool(client, token(idp), "update_register_person_mandate", GROUP | who)
        assert "nichts zu ändern" in error_text(nothing)

        everything = run(client, idp, "list_register_fee_charges", GROUP)
        theirs = run(client, idp, "list_register_fee_charges", GROUP | {"legal_entity": NAME})
        assert everything["total"] == 1 and theirs["total"] == 0


def test_an_assistant_frees_honorary_members(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,
    club: Club,
    friends: uuid.UUID,
) -> None:
    """Per legal entity (#1409); the plan writes nothing and the settings name it."""
    value = {"honorary_exempt": True}
    with mcp_client(app, settings, db_session, idp) as client:
        assert run(client, idp, "update_register_fee_settings", GROUP | value)["dry_run"]
        db_session.expire_all()
        assert not db_session.scalars(select(RegisterSettings)).one().honorary_exempt
        run(client, idp, "update_register_fee_settings", WRITE | value | {"legal_entity": NAME})
        shown = run(client, idp, "get_register_fee_settings", GROUP)
        assert shown["honorary_exempt"] is False
        assert [row["honorary_exempt"] for row in shown["legal_entities"]] == [False, True]
        run(client, idp, "update_register_fee_settings", WRITE | value)
        assert run(client, idp, "get_register_fee_settings", GROUP)["honorary_exempt"] is True
