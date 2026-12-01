# SPDX-License-Identifier: AGPL-3.0-or-later
"""The OpenAPI schema of the API, as committed in docs/api/openapi-v1.json.

Only routes below /api/v1 belong to it; the web pages are not part of the contract. The version is
the API version, not the app version, so the file changes only when the API does. A test compares
the committed file with the code, ``scripts/export_openapi.py`` writes it again.
"""

import json
from collections.abc import Iterator
from pathlib import Path

from fastapi import APIRouter, FastAPI
from fastapi.openapi.utils import get_openapi
from fastapi.routing import APIRoute

API_VERSION = "1"
API_PREFIX = "/api/v1"
SCHEMA_FILE = Path(__file__).resolve().parents[3] / "docs" / "api" / "openapi-v1.json"


def iter_api_routes(router: APIRouter | FastAPI) -> Iterator[APIRoute]:
    """Lists the routes of a router or app, looking into routers included in it.

    FastAPI keeps an included router as one entry instead of copying its routes.

    :param router: Router or app to walk.
    :return: Every route, nested ones included.
    """
    for route in router.routes:
        inner = getattr(route, "original_router", None)
        if inner is not None:
            yield from iter_api_routes(inner)
        elif isinstance(route, APIRoute):
            yield route


def build_schema(app: FastAPI) -> dict:
    """Builds the OpenAPI document of the API routes of an app.

    :param app: The app with all routers included.
    :return: The OpenAPI document as a dict.
    """
    routes = [r for r in iter_api_routes(app) if r.path.startswith(API_PREFIX)]
    schema = get_openapi(
        title="Tutti API",
        version=API_VERSION,
        description=(
            "JSON API of Tutti for native apps. Every call carries an OIDC access token as "
            "`Authorization: Bearer`. Breaking changes only come with a new version path."
        ),
        routes=routes,
    )
    # Every route needs the token, so the apps generate their clients with the Authorization header
    schema.setdefault("components", {})["securitySchemes"] = {
        "bearerAuth": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"}
    }
    schema["security"] = [{"bearerAuth": []}]
    return schema


def render_schema(schema: dict) -> str:
    """Serializes the schema the way it is stored in the repository.

    :param schema: OpenAPI document.
    :return: Stable JSON text: sorted keys, two-space indent, trailing newline.
    """
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
