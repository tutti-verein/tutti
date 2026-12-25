# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests that docs/api documents the whole API: every endpoint, model, field and enum value.

The native apps build on this documentation, so a change to the API without a change to the docs
fails here. The OpenAPI schema is the source of truth for what exists.
"""

import json
import re
from pathlib import Path

import pytest

DOCS = Path(__file__).resolve().parent.parent / "docs" / "api"
SCHEMA = json.loads((DOCS / "openapi-v1.json").read_text(encoding="utf-8"))
ENDPOINTS = (DOCS / "endpunkte.md").read_text(encoding="utf-8")
MODELS = (DOCS / "modelle.md").read_text(encoding="utf-8")
# Every endpoint can answer with it, so none has to name it
GENERIC_MODELS = {"ErrorOut"}


def sections(text: str, level: str) -> dict[str, str]:
    """Splits a Markdown file into its sections of one heading level.

    :param text: Markdown content.
    :param level: Heading marker, e.g. ``###``.
    :return: Heading text mapped to its text, up to the next heading of its level or higher.
    """
    pattern = re.compile(rf"^{level} (.+)$", re.MULTILINE)
    found = list(pattern.finditer(text))
    result = {}
    for index, match in enumerate(found):
        end = found[index + 1].start() if index + 1 < len(found) else len(text)
        body = text[match.end() : end]
        higher = re.search(rf"^#{{1,{len(level) - 1}}} ", body, re.MULTILINE)
        result[match.group(1).strip()] = body[: higher.start()] if higher else body
    return result


def operations() -> list[tuple[str, str]]:
    """Lists every method and path of the schema.

    :return: Pairs like ``("GET", "/api/v1/me")``.
    """
    return [
        (method.upper(), path) for path, methods in SCHEMA["paths"].items() for method in methods
    ]


@pytest.mark.parametrize(("method", "path"), operations(), ids=lambda v: str(v))
def test_every_endpoint_has_its_own_section(method: str, path: str) -> None:
    headings = sections(ENDPOINTS, "###")

    assert f"{method} {path}" in headings, f"docs/api/endpunkte.md fehlt: ### {method} {path}"


@pytest.mark.parametrize(("method", "path"), operations(), ids=lambda v: str(v))
def test_every_endpoint_is_in_the_overview_table(method: str, path: str) -> None:
    short = path.removeprefix("/api/v1")

    assert f"| `{method} {short}` |" in ENDPOINTS


def test_the_schema_names_no_endpoint_that_does_not_exist() -> None:
    """A description that says "see `GET /…`" names a route of the API (#1065)."""
    known = {(method, re.sub(r"\{[^}]*\}", "{}", path)) for method, path in operations()}
    unknown = []
    schema = json.dumps(SCHEMA, ensure_ascii=False)
    for method, path in re.findall(r"`(GET|POST|PUT|PATCH|DELETE) …?(/[^\s`?]+)", schema):
        short = re.sub(r"\{[^}]*\}", "{}", path).rstrip("/")
        if not any(verb == method and full.endswith(short) for verb, full in known):
            unknown.append(f"{method} {path}")

    assert unknown == []


def test_the_docs_describe_no_endpoint_that_does_not_exist() -> None:
    real = {f"{method} {path}" for method, path in operations()}
    documented = {h for h in sections(ENDPOINTS, "###") if re.match(r"^[A-Z]+ /api/", h)}

    assert documented <= real, f"Gibt es nicht mehr: {sorted(documented - real)}"


def upload_forms() -> set[str]:
    """Names of the models that are the form of an upload.

    Their fields stand at the endpoint, not in a section of their own.

    :return: Schema names that a request body uses as a form.
    """
    return {
        content["schema"]["$ref"].rsplit("/", 1)[1]
        for methods in SCHEMA["paths"].values()
        for operation in methods.values()
        for kind, content in operation.get("requestBody", {}).get("content", {}).items()
        if kind == "multipart/form-data" and "$ref" in content["schema"]
    }


def schema_models() -> list[str]:
    """Names of the models and enums that need their own section.

    :return: Schema names without the forms of the uploads.
    """
    forms = upload_forms()
    return [name for name in SCHEMA["components"]["schemas"] if name not in forms]


def model_text(name: str, seen: frozenset[str] = frozenset()) -> str:
    """Returns the documentation of a model including the models it says it extends.

    :param name: Model name.
    :param seen: Names already followed, protects against loops.
    :return: Text of the section, plus those of the models named in ``alle Felder von [X]``.
    """
    text = sections(MODELS, "###").get(name, "")
    for parent in re.findall(r"alle Felder von \[(\w+)\]", text):
        if parent not in seen:
            text += model_text(parent, seen | {name})
    return text


@pytest.mark.parametrize("name", schema_models())
def test_every_model_is_documented_with_all_fields_or_values(name: str) -> None:
    schema = SCHEMA["components"]["schemas"][name]
    text = model_text(name)

    assert text, f"docs/api/modelle.md fehlt: ### {name}"
    names = schema["enum"] if "enum" in schema else list(schema.get("properties", {}))
    missing = [n for n in names if f"`{n}`" not in text]
    assert not missing, f"{name}: nicht dokumentiert: {missing}"


def test_the_docs_describe_no_model_that_does_not_exist() -> None:
    documented = set(sections(MODELS, "###"))

    assert documented <= set(SCHEMA["components"]["schemas"])


def test_the_uploads_are_known_as_forms() -> None:
    assert len(upload_forms()) > 30


@pytest.mark.parametrize("name", sorted(upload_forms()))
def test_form_fields_are_documented_at_their_endpoint(name: str) -> None:
    for field in SCHEMA["components"]["schemas"][name]["properties"]:
        assert f"`{field}`" in ENDPOINTS, f"Formularfeld {field} ({name}) fehlt in endpunkte.md"


def test_query_parameters_are_documented_at_their_endpoint() -> None:
    headings = sections(ENDPOINTS, "###")
    for path, methods in SCHEMA["paths"].items():
        for method, operation in methods.items():
            text = headings.get(f"{method.upper()} {path}", "")
            for parameter in operation.get("parameters", []):
                if parameter["in"] == "query":
                    assert f"`{parameter['name']}`" in text, (
                        f"{method.upper()} {path}: Parameter {parameter['name']} fehlt"
                    )


def test_every_response_model_is_linked_from_its_endpoint() -> None:
    headings = sections(ENDPOINTS, "###")
    forms = upload_forms()
    for path, methods in SCHEMA["paths"].items():
        for method, operation in methods.items():
            text = headings.get(f"{method.upper()} {path}", "")
            used = {k: v for k, v in operation.items() if k in ("requestBody", "responses")}
            referenced = set(re.findall(r"#/components/schemas/(\w+)", json.dumps(used)))
            for name in referenced - GENERIC_MODELS - forms:
                assert name in text, f"{method.upper()} {path} nennt {name} nicht"


def test_readme_links_all_parts_of_the_documentation() -> None:
    readme = (DOCS / "README.md").read_text(encoding="utf-8")

    for part in ("endpunkte.md", "modelle.md", "ablaeufe.md", "openapi-v1.json"):
        assert part in readme
