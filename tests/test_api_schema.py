# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests that the committed OpenAPI schema matches the code and describes the API contract."""

from fastapi import FastAPI

from tutti.api.schema import SCHEMA_FILE, build_schema, render_schema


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
