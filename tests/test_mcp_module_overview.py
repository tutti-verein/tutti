# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for the start pages of the modules (#969).

``get_music_overview``, ``get_inventory_overview`` and ``get_organisation_overview`` read the
routes ``…/overview`` of the group with the rights of the member: figures, charts and attention
blocks as data. Groups and names are invented.
"""

# ruff: noqa: F811
from fastapi import FastAPI
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import make_group, make_inventory_item, make_score_set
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
from tutti.models import Role, ScoreSetStatus

GROUP = {"group": "beispielstadt"}


def group_with_modules(db: Session):  # noqa: ANN201 - the factory's group, only used here
    """Creates the group with the three modules switched on.

    :param db: Database session, committed at the end.
    :return: The group.
    """
    group = make_group(db, "beispielstadt")
    group.enabled_modules = ["noten", "inventar", "organisation"]
    db.commit()
    return group


def test_music_overview_lists_figures_and_gaps(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A member reads the figures and the score sets with gaps of the music start page."""
    group = group_with_modules(db_session)
    make_score_set(db_session, group, "Marsch", status=ScoreSetStatus.INCOMPLETE)
    member(db_session, group)
    with mcp_client(app, settings, db_session, idp) as client:
        overview = run(client, idp, "get_music_overview", GROUP)

    figures = {figure["key"]: figure["value"] for figure in overview["figures"]}
    assert figures["noten.sets"] == 1
    gaps = next(block for block in overview["attention"] if block["key"] == "noten-gaps")
    assert gaps["total"] == 1


def test_inventory_overview_counts_the_items_and_refuses_a_member_without_the_right(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The inventory keeper reads the count per area, a plain member gets 403."""
    group = group_with_modules(db_session)
    make_inventory_item(db_session, group, "Tuba")
    keeper = member(db_session, group, Role.EDITOR)
    with mcp_client(app, settings, db_session, idp) as client:
        overview = run(client, idp, "get_inventory_overview", GROUP)
        assert {f["key"]: f["value"] for f in overview["figures"]}["inventar.area.instrument"] == 1
        db_session.delete(keeper)
        db_session.commit()
        member(db_session, group, Role.MEMBER)
        refused = call_tool(client, token(idp), "get_inventory_overview", GROUP)

    assert "403" in error_text(refused)


def test_organisation_overview_gives_figures_and_charts(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The organisation start page comes as figures and charts without attention blocks."""
    member(db_session, group_with_modules(db_session))
    with mcp_client(app, settings, db_session, idp) as client:
        overview = run(client, idp, "get_organisation_overview", GROUP)

    assert set(overview) == {"figures", "charts", "attention"}
    assert overview["attention"] == []
    assert all(figure["key"].startswith("organisation.") for figure in overview["figures"])
