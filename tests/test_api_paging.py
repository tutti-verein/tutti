# SPDX-License-Identifier: AGPL-3.0-or-later
"""Every list that grows with the years comes in the one shape of ``PageOut`` (#1111)."""

import asyncio
import json
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import make_group, make_setlist
from tutti.api.paging import PageQuery
from tutti.api.schema import SCHEMA_FILE
from tutti.config import Settings
from tutti.mcp_server.paging import read_all
from tutti.models import Group, PlanningContact, Role

SCHEMA = json.loads(SCHEMA_FILE.read_text())
PAGE_FIELDS = {"items", "total", "page", "per_page"}
SETLISTS = "/api/v1/g/beispiel/setlists"


def lists() -> Iterator[tuple[str, dict[str, Any], set[str]]]:
    """Gives every reading route with a JSON answer.

    :return: Path, operation and the fields of the answer, empty for a plain array.
    """
    for path, methods in SCHEMA["paths"].items():
        if "get" not in methods:
            continue
        content = methods["get"]["responses"].get("200", {}).get("content", {})
        answer = content.get("application/json", {}).get("schema", {})
        name = answer.get("$ref", "").rsplit("/", 1)[-1]
        fields = SCHEMA["components"]["schemas"].get(name, {}).get("properties", {})
        yield path, methods["get"], set(fields)


def test_what_takes_a_page_answers_with_one() -> None:
    """``page`` and ``per_page`` belong to the four fields and to the same bounds everywhere."""
    paged = 0
    for path, operation, fields in lists():
        asked = {q["name"]: q["schema"] for q in operation.get("parameters", [])}
        pages = {name for name, _schema in asked.items() if name in {"page", "per_page"}}
        if "/pages/{page}/" in path:
            continue
        assert bool(pages) == (fields >= PAGE_FIELDS), path
        if pages:
            paged += 1
            assert pages == {"page", "per_page"}, path
            assert (asked["per_page"]["default"], asked["per_page"]["maximum"]) == (50, 200), path
    assert paged > 50


def test_no_list_counts_in_a_way_of_its_own() -> None:
    """``offset`` and ``pages`` are gone; ``limit`` is left to the syncs and the short search."""
    for path, operation, fields in lists():
        asked = {q["name"] for q in operation.get("parameters", [])}
        assert "offset" not in asked and not {"pages", "offset", "limit"} & fields, path
        if "limit" in asked:
            assert "since" in asked or path.endswith("/accounting/search"), path


@pytest.fixture
def headers(app: FastAPI, settings: Settings, db_session: Session) -> dict[str, str]:
    """Token of a member of a group with three setlists."""
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    group = make_group(db_session, "beispiel")
    api_member(db_session, group, Role.MEMBER)
    for name in ("Advent", "Herbst", "Ostern"):
        make_setlist(db_session, group, name)
    return bearer(idp.token())


def test_pages_split_a_list_without_gap_or_repetition(
    client: TestClient, headers: dict[str, str]
) -> None:
    """All pages together are the list; beyond the last one ``items`` is empty."""

    def page(number: int) -> dict[str, Any]:
        found = client.get(SETLISTS, headers=headers, params={"page": number, "per_page": 2})
        assert found.status_code == 200, found.text
        return found.json()

    first, second, beyond = page(1), page(2), page(3)

    assert (first["total"], first["page"], first["per_page"]) == (3, 1, 2)
    names = [row["name"] for row in first["items"] + second["items"]]
    assert len(first["items"]) == 2 and sorted(names) == ["Advent", "Herbst", "Ostern"]
    assert (beyond["items"], beyond["total"], beyond["page"]) == ([], 3, 3)


def test_equal_names_keep_their_place_between_two_pages(
    client: TestClient, headers: dict[str, str], db_session: Session
) -> None:
    """Rows with the same name stay in order when one of them changes between two pages."""
    contacts = "/api/v1/g/beispiel/organisation/contacts"
    group = db_session.scalars(select(Group).where(Group.slug == "beispiel")).one()
    group.enabled_modules = [*group.enabled_modules, "organisation"]
    rows = [PlanningContact(group_id=group.id, name="Müller") for _ in range(4)]
    db_session.add_all(rows)
    db_session.commit()
    everyone = {str(row.id) for row in rows}

    def page(number: int) -> list[str]:
        found = client.get(contacts, headers=headers, params={"page": number, "per_page": 2})
        assert found.status_code == 200, found.text
        return [row["id"] for row in found.json()["items"]]

    first = page(1)
    db_session.get_one(PlanningContact, uuid.UUID(first[0])).company = "Muster GmbH"
    db_session.commit()

    assert set(first + page(2)) == everyone
    assert first == sorted(everyone)[:2]


@pytest.mark.parametrize("query", [{"page": 0}, {"per_page": 0}, {"per_page": 201}])
def test_a_page_outside_the_bounds_is_refused(
    client: TestClient, headers: dict[str, str], query: dict[str, int]
) -> None:
    """A size the server does not give is an error and not silently a smaller one."""
    refused = client.get(SETLISTS, headers=headers, params=query)

    assert refused.status_code == 422
    assert refused.json()["detail"]["errors"][0]["field"] == next(iter(query))


def test_a_tool_reads_a_list_to_its_end() -> None:
    """The tools that look something up in a list see more than the first page."""
    rows = list(range(450))
    asked = []

    async def read(params: dict[str, Any]) -> dict[str, Any]:
        asked.append(params)
        query = PageQuery(page=params["page"], per_page=params["per_page"])
        return query.of(query.slice(rows), len(rows))

    assert asyncio.run(read_all(read, {"q": "x"})) == rows
    assert [each["page"] for each in asked] == [1, 2, 3] and asked[0]["q"] == "x"
