# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for the drinks of an event (#1005).

Covers ``tutti.mcp_server.drink_tools`` against the real API of the app: a dry run writes nothing,
a festival from the price list to the result, and that the right is asked for.
"""

# ruff: noqa: F811
import pytest
from fastapi import FastAPI
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.cash_helpers import FEST, Festival, make_festival
from tests.drink_helpers import counted_register
from tests.factories import make_project
from tests.test_mcp_cash_tools import Assistant
from tests.test_mcp_server import idp, mcp_client  # noqa: F401
from tutti.config import Settings
from tutti.mcp_server import paging
from tutti.modules.organisation import drinks


@pytest.fixture
def fest(db_session: Session, settings: Settings) -> Festival:
    """Creates a festival with a manager, somebody who counts and a helper.

    :param db_session: Database session of the test.
    :param settings: Settings of the test.
    :return: The festival.
    """
    return make_festival(db_session, settings)


def test_festival_with_an_assistant(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, fest: Festival
) -> None:
    """Every step first as a plan that writes nothing."""
    register = counted_register(fest)
    later = make_project(db_session, fest.group, "Nächstes Fest", event_starts_on=FEST)
    db_session.commit()
    project = {"project_id": str(fest.project.id)}
    values = {"name": "Bier", "container": "crate", "portions": "20", "price": "3.50"}
    with mcp_client(app, settings, db_session, idp) as client:
        ask = Assistant(client, idp, fest.manager)

        def both(tool: str, **arguments: object) -> dict:
            """Plans a step, checks that nothing changed, then does it.

            :param tool: Name of the tool.
            :param arguments: Its arguments.
            :return: The answer of the real call.
            """
            before = ask("get_drinks", **project)
            assert ask(tool, **project, **arguments)["written"] is False
            assert ask("get_drinks", **project) == before
            return ask(tool, **project, **arguments, dry_run=False)

        [article] = both("save_drink_article", **values)["drinks"]["articles"]
        changed = both(
            "save_drink_article",
            article_id=article["id"],
            register_id=str(register.id),
            deposit="3.10",
        )["drinks"]["articles"][0]
        assert (changed["price"], changed["deposit"]) == ("3.50", "3.10")
        assert changed["register_id"] == str(register.id)
        emptied = both("save_drink_article", article_id=article["id"], clear=["deposit", "target"])
        [emptied] = emptied["drinks"]["articles"]
        assert (emptied["deposit"], emptied["register_id"]) == (None, None)
        both("save_drink_article", article_id=article["id"], register_id=str(register.id))
        items = [{"article_id": article["id"], "quantity": 30}]
        came = both("save_drink_delivery", items=items, delivered_on="2026-05-01", note="Nr. 7")
        [delivery] = came["drinks"]["deliveries"]
        items[0]["quantity"] = 28
        came = both("save_drink_delivery", items=items, delivery_id=delivery["id"])
        assert came["drinks"]["deliveries"][0]["note"] == "Nr. 7"
        both("save_drinks_rest", articles=[{"article_id": article["id"], "returned": 1}])
        rest = [{"article_id": article["id"], "free": "4"}]
        now = both("save_drinks_rest", articles=rest)["drinks"]
        assert (now["articles"][0]["returned"], now["total"]["difference"]) == (1, "-26.00")

        events = ask("list_history_events", object_type="drinks", object_id=project["project_id"])
        assert "rest_counted" in str(events)
        target = {"project_id": str(later.id)}
        [source] = ask("list_drink_sources", **target)["projects"]
        copy = target | {"source_project_id": source["project_id"]}
        assert ask("copy_drink_articles", **copy)["would_add"] == ["Bier"]
        assert ask("copy_drink_articles", **copy, dry_run=False)["added"] == 1

        both("delete_drink_delivery", delivery_id=delivery["id"])
        both("delete_drink_article", article_id=article["id"])
    db_session.expire_all()
    assert not drinks.articles_of(db_session, fest.project)


def test_all_sources_are_read(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,
    fest: Festival,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The API gives the other projects in pages, the tool reads them to the end (#1275)."""
    later = make_project(db_session, fest.group, "Nächstes Fest", event_starts_on=FEST)
    last = make_project(db_session, fest.group, "Übernächstes Fest", event_starts_on=FEST)
    values = {"name": "Bier", "container": "crate", "portions": "20", "price": "3.50"}
    monkeypatch.setattr(paging, "MAX_PER_PAGE", 1)
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as client:
        ask = Assistant(client, idp, fest.manager)
        for project in (fest.project, later):
            wanted = {"project_id": str(project.id)} | values
            assert ask("save_drink_article", **wanted, dry_run=False)["written"]
        listed = ask("list_drink_sources", project_id=str(last.id))
    ids = [row["project_id"] for row in listed["projects"]]
    assert sorted(ids) == sorted([str(fest.project.id), str(later.id)])
    assert listed["count"] == 2


def test_what_is_refused(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, fest: Festival
) -> None:
    """Missing values, unknown articles and members without the right."""
    project = {"project_id": str(fest.project.id)}
    unknown = str(fest.project.id)
    items = [{"article_id": unknown, "quantity": 1}]
    with mcp_client(app, settings, db_session, idp) as client:
        ask = Assistant(client, idp, fest.manager)
        assert "container" in ask.refused("save_drink_article", **project, name="Bier")
        for tool, arguments in (
            ("save_drink_article", {"article_id": unknown}),
            ("delete_drink_article", {"article_id": unknown}),
            ("delete_drink_delivery", {"delivery_id": unknown}),
            ("save_drink_delivery", {"items": items, "delivered_on": "2026-05-01"}),
            ("save_drinks_rest", {"articles": [{"article_id": unknown}]}),
        ):
            assert "404" in ask.refused(tool, **project, **arguments), tool
        helper = Assistant(client, idp, fest.helper)
        assert "403" in helper.refused("get_drinks", **project)
        assert "403" in helper.refused("save_drink_article", **project, name="Bier")
