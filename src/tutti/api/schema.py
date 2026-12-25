# SPDX-License-Identifier: AGPL-3.0-or-later
"""The OpenAPI schema of the API, as committed in docs/api/openapi-v1.json.

Only routes below /api/v1 belong to it; the web pages are not part of the contract. The version is
the API version, not the app version, so the file changes only when the API does. A test compares
the committed file with the code, ``scripts/export_openapi.py`` writes it again.
"""

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI
from fastapi.openapi.utils import get_openapi
from fastapi.routing import APIRoute

from tutti.api.errors import ErrorOut

API_VERSION = "1"
API_PREFIX = "/api/v1"
# Routes that work without a token
OPEN_PATHS = (f"{API_PREFIX}/server", f"{API_PREFIX}/demo/")
# The one router mounted twice: the own record and, below this path, the one of a child
SECOND_MOUNT = f"{API_PREFIX}/g/{{slug}}/register/me/people/{{person_id}}"
# A docstring goes on with fields for developers; only the errors are worth telling a client, the
# schema describes parameters and answers itself
DOCSTRING_FIELD = re.compile(r"^\s*:(?=(?:param|return|raises|yield)\b)", re.MULTILINE)
RAISES = re.compile(r"raises [\w.]+:\s*(.+)", re.DOTALL)
BINARY = {"type": "string", "format": "binary"}
REQUEST_HEADERS = {
    "206": ("Range", "Asks for a part of the file, e.g. `bytes=0-65535`; the answer is then `206`"),
    "304": ("If-None-Match", "`ETag` of the version the client has; unchanged answers `304`"),
}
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


def operation_name(route: APIRoute) -> str:
    """Names an operation after its area and its function, e.g. ``noten_get_setlist_detail``.

    Generated clients use this as the name of the method, so renaming a route function changes the
    contract. FastAPI's own names repeat the path and are up to 130 characters long.

    :param route: Route of the API.
    :return: The ``operationId``; a test keeps them unique.
    """
    name = route.name.removesuffix("_api")
    if route.path_format.startswith(SECOND_MOUNT):
        name += "_of_person"
    return f"{route.tags[0]}_{name}"


def _client_text(docstring: str) -> str:
    """Turns the docstring of a route into the description of its operation.

    :param docstring: The docstring as FastAPI took it.
    :return: The text before the fields, and one paragraph ``Errors: …`` with what it raises.
    """
    text, *fields = DOCSTRING_FIELD.split(docstring)
    raised = [found[1] for field in fields if (found := RAISES.match(field))]
    paragraphs = [text.strip()]
    if raised:
        paragraphs.append("Errors: " + " ".join(" ".join(entry.split()) for entry in raised))
    return "\n\n".join(filter(None, paragraphs))


def _add_errors(schema: dict[str, Any]) -> None:
    """Describes every failed request as ``default``: all have the one shape of ``ErrorOut``.

    FastAPI lists a ``422`` with its own model on each route, which no answer has any more. A
    route may still describe a status itself, when its ``detail`` carries more keys.

    :param schema: The document, changed in place.
    """
    models = schema["components"]["schemas"]
    for name in ("HTTPValidationError", "ValidationError"):
        models.pop(name, None)
    described = ErrorOut.model_json_schema(ref_template="#/components/schemas/{model}")
    models.update(described.pop("$defs"))
    models["ErrorOut"] = described
    answer = {
        "description": "Failed (status 400 and above); act on `detail.code`",
        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ErrorOut"}}},
    }
    for operations in schema["paths"].values():
        for operation in operations.values():
            answers = operation["responses"]
            content = answers.get("422", {}).get("content", {}).get("application/json", {})
            if content.get("schema", {}).get("$ref", "").endswith("/HTTPValidationError"):
                del answers["422"]
            answers["default"] = answer


def _describe(operation: dict[str, Any]) -> None:
    """Completes what an operation says about itself: text, files and the headers for them.

    :param operation: Operation of the schema, changed in place.
    """
    if "description" in operation:
        operation["description"] = _client_text(operation["description"])
    for code, answer in operation["responses"].items():
        for media_type, content in answer.get("content", {}).items():
            if "json" not in media_type:
                content.setdefault("schema", BINARY)
        if code in REQUEST_HEADERS:
            name, text = REQUEST_HEADERS[code]
            operation.setdefault("parameters", []).append(
                {
                    "name": name,
                    "in": "header",
                    "required": False,
                    "description": text,
                    "schema": {"type": "string"},
                }
            )


def _name_upload_forms(schema: dict[str, Any]) -> dict[str, Any]:
    """Names the forms of the uploads after their operation, e.g. ``noten_upload_receipt_form``.

    :param schema: The document with the final ``operationId`` values.
    :return: The document with the new names.
    """
    names = {}
    for operations in schema["paths"].values():
        for operation in operations.values():
            for content in operation.get("requestBody", {}).get("content", {}).values():
                old = content.get("schema", {}).get("$ref", "").rpartition("/")[2]
                if old.startswith("Body_"):
                    names[old] = f"{operation['operationId']}_form"
    text = json.dumps(schema)
    for old, new in names.items():
        text = text.replace(f'"{old}"', f'"{new}"').replace(f'/{old}"', f'/{new}"')
    return json.loads(text)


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
    for route in routes:
        for method in route.methods:
            operation = schema["paths"][route.path_format].get(method.lower())
            if operation is None:
                continue
            operation["operationId"] = operation_name(route)
            _describe(operation)
            if route.path_format.startswith(OPEN_PATHS):
                operation["security"] = []
    _add_errors(schema)
    # Every other route needs the token; generated clients then send the Authorization header
    schema.setdefault("components", {})["securitySchemes"] = {
        "bearerAuth": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"}
    }
    schema["security"] = [{"bearerAuth": []}]
    return _name_upload_forms(schema)


def render_schema(schema: dict) -> str:
    """Serializes the schema the way it is stored in the repository.

    :param schema: OpenAPI document.
    :return: Stable JSON text: sorted keys, two-space indent, trailing newline.
    """
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
