# SPDX-License-Identifier: AGPL-3.0-or-later
"""How the MCP tools of the member records find the person an assistant names (#1092).

One tool of each file that takes a person, against the real API of the test
app. Names are invented.
"""

# ruff: noqa: F811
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
from tutti.config import Settings


@pytest.mark.parametrize(
    "tool",
    [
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
            ("Musterhausen", "404", "Die Person „Musterhausen“"),
            ("Max Beispiel", "409", "„Max Beispiel“ passt auf mehrere Personen, gib die UUID an."),
        ):
            refused = error_text(call_tool(client, token(idp), tool, {**GROUP, "person": wanted}))
            assert status in refused and words in refused
