# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tool ``get_accounting_info`` for the bookkeeping (#691).

Covers ``tutti.mcp_server.accounting_tools`` against the real API of the test app: the module info,
404 while the module is off and 403 without ``buchhaltung.lesen``. Names are invented.
"""

# ruff: noqa: F811
import pytest
from fastapi import FastAPI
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
from tutti.config import Settings
from tutti.models import Role
from tutti.modules import switch_modules

GROUP = {"group": "beispielstadt"}


def test_reader_gets_the_info(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The treasurer learns that the group leads the books of the club."""
    group = make_group(db_session, "beispielstadt", "Stadtkapelle Beispielstadt")
    switch_modules(db_session, group, ["buchhaltung"])
    member(db_session, group, Role.MEMBER, extra_roles=("kassier",))
    with mcp_client(app, settings, db_session, idp) as client:
        info = run(client, idp, "get_accounting_info", GROUP)
    assert info == {
        "module": "buchhaltung",
        "scope": "account",
        "legal_entity": group.account.name,
        "several_entities": False,
    }


@pytest.mark.parametrize(
    ("enabled", "roles", "code"), [(False, ("kassier",), "404"), (True, (), "403")]
)
def test_refusals(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,
    enabled: bool,
    roles: tuple[str, ...],
    code: str,
) -> None:
    """404 while the module is off, 403 for a member without the read right."""
    group = make_group(db_session, "beispielstadt", "Stadtkapelle Beispielstadt")
    switch_modules(db_session, group, ["buchhaltung"] if enabled else [])
    member(db_session, group, Role.MEMBER, extra_roles=roles)
    with mcp_client(app, settings, db_session, idp) as client:
        result = call_tool(client, token(idp), "get_accounting_info", GROUP)
    assert code in error_text(result)
