# SPDX-License-Identifier: AGPL-3.0-or-later
"""How the MCP tools of the member records find the person an assistant names (#1092).

One tool of each file that takes a person, against the real API of the test
app. Names are invented.
"""

# ruff: noqa: F811
from datetime import date

import pytest
from fastapi import FastAPI
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.test_mcp_committee_tools import run
from tests.test_mcp_register import GROUP, keeper_setup
from tests.test_mcp_register_relations import make
from tests.test_mcp_server import (
    call_tool,
    error_text,
    idp,  # noqa: F401
    mcp_client,
    token,
)
from tests.test_register_leaving import status_value
from tutti.config import Settings
from tutti.mcp_server import register_common
from tutti.models import RegisterPerson, RegisterStatusPeriod


def end(db: Session, person: RegisterPerson, status: str) -> None:
    """Makes a person a former member.

    :param db: Database session, committed at the end.
    :param person: The person.
    :param status: Name of the status that ends the membership.
    """
    value = status_value(db, person.account_id, status)
    db.add(
        RegisterStatusPeriod(person_id=person.id, value_id=value.id, valid_from=date(2020, 5, 1))
    )
    db.commit()


@pytest.mark.parametrize(
    "tool",
    [
        "get_register_person",
        "list_register_relations",
        "list_register_person_fees",
        "list_register_person_honours",
        "list_register_person_qualifications",
        "delete_register_person_photo",
        "get_register_person_fee_account",
    ],
)
def test_a_person_is_found_by_id_number_or_name(
    tool: str, app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """UUID, member number and name count; nobody answers 404, two of a name 409."""
    keeper_setup(db_session, "kassier")
    person = make(db_session, "A7", "Zoë")
    make(db_session, "8", "Max")
    make(db_session, "9", "Max")
    # A hit of the search in another field is not the person that was named
    make(db_session, "10", "Lena", city="Musterhausen")
    with mcp_client(app, settings, db_session, idp) as client:
        for wanted in (f" {str(person.id).upper()} ", " a7", "zoë BEISPIEL"):
            found = run(client, idp, tool, {**GROUP, "person": wanted})
            # The relations are the only answer that does not repeat whom it is about
            assert str(person.id) in str(found) or tool == "list_register_relations"
        for wanted, status, words in (
            ("Musterhausen", "404", "Ähnliche Treffer: 10 Lena Beispiel."),
            ("Niemand", "404", "Die Person „Niemand“"),
            ("Max Beispiel", "409", "mehrere Personen (8 Max Beispiel; 9 Max Beispiel), gib die"),
        ):
            refused = error_text(call_tool(client, token(idp), tool, {**GROUP, "person": wanted}))
            assert status in refused and words in refused


def test_somebody_who_died_or_shares_a_number_with_a_name_is_found(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Who is no member any more counts as well (#1403), a member number goes before a name."""
    keeper_setup(db_session, "kassier")
    late = make(db_session, "20", "Berta")
    end(db_session, late, "Verstorben")
    end(db_session, make(db_session, "21", "Max"), "Ausgetreten")
    make(db_session, "22", "Max")
    named = make(db_session, "Max Beispiel", "Lena")
    tool = "list_register_person_honours"
    with mcp_client(app, settings, db_session, idp) as client:
        for wanted in ("20", "Berta Beispiel"):
            for each in (tool, "get_register_person"):
                found = run(client, idp, each, {**GROUP, "person": wanted})
                assert str(late.id) in str(found)
        assert str(named.id) in str(run(client, idp, tool, {**GROUP, "person": "Max Beispiel"}))
        named.member_number = "23"
        db_session.commit()
        # One of the two has left: still nobody guesses whom the assistant means
        refused = error_text(
            call_tool(client, token(idp), tool, {**GROUP, "person": "Max Beispiel"})
        )
    assert "409" in refused


def test_a_short_number_is_found_on_a_later_page(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The list finds a number inside others, too, so the person may come after many hits."""
    monkeypatch.setattr(register_common, "PER_PAGE", 2)
    keeper_setup(db_session, "kassier")
    for number in ("10", "11", "12", "13", "14"):
        make(db_session, number, f"Anna {number}")
    wanted = make(db_session, "1", "Zoë")
    with mcp_client(app, settings, db_session, idp) as client:
        found = run(client, idp, "list_register_person_honours", {**GROUP, "person": "1"})
    assert str(wanted.id) in str(found)
