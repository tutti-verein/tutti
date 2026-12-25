# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests that the committed OpenAPI schema matches the code and describes the API contract."""

import json
from collections import Counter

from fastapi import FastAPI

from tutti.api.schema import SCHEMA_FILE, build_schema, render_schema

# What FastAPI writes for a route whose answer it does not know
EMPTY = {"schema": {}}
# Building the schema takes seconds; the first test keeps the file equal to the code
COMMITTED = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))


def test_committed_schema_matches_the_code(app: FastAPI) -> None:
    """Fails after a change to a route or model until ``make api-schema`` is run."""
    committed = SCHEMA_FILE.read_text(encoding="utf-8")

    assert committed == render_schema(build_schema(app)), "run `make api-schema`"


def test_schema_contains_only_api_routes(app: FastAPI) -> None:
    schema = build_schema(app)

    assert schema["paths"], "no API routes found"
    assert all(path.startswith("/api/v1/") for path in schema["paths"])


def test_schema_declares_the_bearer_token(app: FastAPI) -> None:
    schema = build_schema(app)

    assert schema["components"]["securitySchemes"]["bearerAuth"]["scheme"] == "bearer"
    assert schema["security"] == [{"bearerAuth": []}]


def _operations(schema: dict) -> list[tuple[str, dict]]:
    """Lists the operations of the schema.

    :param schema: The OpenAPI document.
    :return: Method with path, and the operation.
    """
    return [
        (f"{method.upper()} {path}", operation)
        for path, item in schema["paths"].items()
        for method, operation in item.items()
    ]


def test_operations_have_short_unique_names() -> None:
    """Generated clients take the names as method names (#1063).

    Two functions of an area with the same name fail here: rename one of them.
    """
    names = Counter(operation["operationId"] for _route, operation in _operations(COMMITTED))

    assert [name for name, count in names.items() if count > 1] == []
    assert [name for name in names if len(name) > 60 or not name.isidentifier()] == []


def test_files_are_described_as_files() -> None:
    """A route that sends a file names its type, else a client finds no way to the bytes.

    A new route with ``Response`` as its answer needs ``responses=file_answer(…)``.
    """
    undescribed = []
    for route, operation in _operations(COMMITTED):
        for code, answer in operation["responses"].items():
            content = answer.get("content", {})
            if code == "200" and (not content or content.get("application/json", {}) == EMPTY):
                undescribed.append(route)
            assert all("schema" in entry for entry in content.values()), route

    assert undescribed == []


def test_ranges_and_revalidation_name_their_headers() -> None:
    """The part of a file and the unchanged one come with the header that asks for them."""
    paths = COMMITTED["paths"]
    part = paths["/api/v1/g/{slug}/scores/{score_set_id}/files/{file_id}"]["get"]
    avatar = paths["/api/v1/me/avatar"]["get"]

    assert part["responses"]["206"]["content"]["application/pdf"]["schema"]["format"] == "binary"
    assert "Range" in {parameter["name"] for parameter in part["parameters"]}
    assert "304" in avatar["responses"]
    assert "If-None-Match" in {parameter["name"] for parameter in avatar["parameters"]}


def test_descriptions_speak_to_clients() -> None:
    """The fields of a docstring stay out, except what the route refuses."""
    texts = {route: operation.get("description", "") for route, operation in _operations(COMMITTED)}

    assert [route for route, text in texts.items() if ":param" in text or ":return" in text] == []
    refused = texts["PUT /api/v1/g/{slug}/setlists/{setlist_id}"]
    assert "Errors: 409 when" in refused and "422 for an invalid entry" in refused


def test_open_routes_ask_for_no_token() -> None:
    """The app reads the server information before anybody has logged in."""
    paths = COMMITTED["paths"]

    assert paths["/api/v1/server"]["get"]["security"] == []
    assert "security" not in paths["/api/v1/me"]["get"]


def test_a_repeated_request_may_answer_200() -> None:
    """Routes with ``client_id`` answer the second request with the first object."""
    answers = COMMITTED["paths"]["/api/v1/g/{slug}/accounting/my-expenses"]["post"]

    assert {"200", "201"} <= answers["responses"].keys()
