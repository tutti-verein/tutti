# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests that ``/api/v1`` breaks no app that is already installed (#1207).

The first tests compare the real schema with the one of the last release, the others show with a
small schema which changes count as breaking.
"""

import copy
import json
import os
from collections.abc import Callable

import pytest

from tutti.api.contract import (
    KEYWORDS,
    PRELIMINARY,
    RELEASED_FILE,
    TEXTS,
    breaking_changes,
    contract_of,
    frozen_part,
)
from tutti.api.schema import SCHEMA_FILE

CURRENT = contract_of(json.loads(SCHEMA_FILE.read_text(encoding="utf-8")))
# Without the preliminary routes. A route that was frozen before and is put there counts as removed
FROZEN = frozen_part(CURRENT)

NOTE_IN = {
    "type": "object",
    "additionalProperties": False,
    "required": ["title"],
    "properties": {
        "title": {"type": "string", "maxLength": 200, "description": "Title of the note"},
        "count": {"type": "integer", "minimum": 0, "default": 1},
        "due_on": {"anyOf": [{"type": "string", "format": "date"}, {"type": "null"}]},
        "kind": {"$ref": "#/components/schemas/Kind"},
        "tags": {"type": "array", "items": {"type": "string", "maxLength": 20}},
    },
}
NOTE_OUT = {
    "type": "object",
    "required": ["id", "title", "kind"],
    "properties": {
        "id": {"type": "string", "format": "uuid"},
        "title": {"type": "string"},
        "kind": {"$ref": "#/components/schemas/Kind"},
        "parent": {"anyOf": [{"$ref": "#/components/schemas/NoteOut"}, {"type": "null"}]},
        "sums": {"type": "object", "additionalProperties": {"type": "integer"}},
    },
}
ERROR = "#/components/schemas/ErrorOut"
CONFLICT = "#/components/schemas/ConflictOut"
SMALL = {
    "openapi": "3.1.0",
    "info": {"title": "Test", "version": "1"},
    "security": [{"login": []}],
    "paths": {
        "/notes": {
            "get": {
                "operationId": "notes_list",
                "parameters": [{"name": "q", "in": "query", "schema": {"type": "string"}}],
                "responses": {
                    "200": {
                        "description": "The notes",
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "array",
                                    "items": {"$ref": "#/components/schemas/NoteOut"},
                                }
                            }
                        },
                    },
                    "409": {"content": {"application/json": {"schema": {"$ref": CONFLICT}}}},
                    "default": {"content": {"application/json": {"schema": {"$ref": ERROR}}}},
                },
            },
            "post": {
                "operationId": "notes_create",
                "security": [],
                "requestBody": {
                    "content": {
                        "application/json": {"schema": {"$ref": "#/components/schemas/NoteIn"}}
                    }
                },
                "responses": {"201": {"description": "Created"}},
            },
        }
    },
    "components": {
        "schemas": {
            "NoteIn": NOTE_IN,
            "NoteOut": NOTE_OUT,
            "Kind": {"type": "string", "enum": ["song", "march"]},
            "ErrorOut": {
                "type": "object",
                "required": ["detail"],
                "properties": {"detail": {"type": "string"}},
            },
            "ConflictOut": {
                "type": "object",
                "required": ["detail", "version"],
                "properties": {"detail": {"type": "string"}, "version": {"type": "integer"}},
            },
        },
        "securitySchemes": {"login": {"type": "http", "scheme": "bearer"}},
    },
}

type Change = Callable[[dict, dict, dict], object]


def changed(change: Change) -> list[str]:
    """Compares the small schema with a changed copy of it.

    :param change: Changes the copy; gets its routes below ``/notes``, the fields of what an app
        sends and the fields of what it receives.
    :return: What breaks.
    """
    copied = copy.deepcopy(SMALL)
    models = copied["components"]["schemas"]
    routes = copied["paths"]["/notes"]
    change(routes, models["NoteIn"]["properties"], models["NoteOut"]["properties"])
    return breaking_changes(contract_of(SMALL), contract_of(copied))


def test_the_api_breaks_no_installed_app() -> None:
    """Fails on a breaking change since the last release.

    What the release did not contain yet may still change. For everything else there is
    ``/api/v2``, see "Versionierung" in ``docs/api/README.md``.
    """
    released = json.loads(RELEASED_FILE.read_text(encoding="utf-8"))

    assert breaking_changes(released, FROZEN) == []


def test_a_release_takes_the_schema_over() -> None:
    """Fails on a pull request to main until ``make api-freeze`` is run on develop."""
    target = os.environ.get("FORGEJO_BASE_REF") or os.environ.get("GITHUB_BASE_REF")
    if os.environ.get("CI") and not target:
        pytest.fail("the runner no longer names the target branch, this test would never check")
    if target != "main":
        return  # Not a skip: CI counts one as a failure (tests/skip_guard.py)

    assert json.loads(RELEASED_FILE.read_text(encoding="utf-8")) == FROZEN, "run `make api-freeze`"


def test_preliminary_routes_stay_out_of_the_frozen_part() -> None:
    """The path goes with the models only it uses; what a frozen route uses as well stays."""
    more = copy.deepcopy(SMALL)
    note = {"$ref": "#/components/schemas/NoteOut"}
    more["components"]["schemas"]["Draft"] = {"type": "object", "properties": {"note": note}}
    more["components"]["schemas"]["Drafts"] = {
        "type": "array",
        "items": {"$ref": "#/components/schemas/Draft"},
    }
    body = {"application/json": {"schema": {"$ref": "#/components/schemas/Drafts"}}}
    more["paths"]["/drafts"] = {"get": {"responses": {"200": {"content": body}}}}

    assert frozen_part(contract_of(more), {"/drafts"}) == contract_of(SMALL)
    assert breaking_changes(contract_of(more), frozen_part(contract_of(more), {"/drafts"})) == [
        "GET /drafts: route removed"
    ]


def test_the_docs_mark_exactly_the_preliminary_routes() -> None:
    """Whoever builds an app has to see which routes may still change."""
    assert set(CURRENT["paths"]) >= PRELIMINARY
    routes = {
        f"{method.upper()} {path}" for path in PRELIMINARY for method in CURRENT["paths"][path]
    }
    for folder, mark in (("api", "- **Vorläufig:**"), ("en/api", "- **Preliminary:**")):
        docs = SCHEMA_FILE.parents[1] / folder
        sections = (docs / "endpunkte.md").read_text(encoding="utf-8").split("\n### ")[1:]
        marked = {section.split("\n", 1)[0] for section in sections if mark in section}
        assert marked == routes
        basics = (docs / "README.md").read_text(encoding="utf-8")
        assert [route for route in sorted(routes) if f"`{route}`" not in basics] == []


def test_the_comparison_knows_every_keyword_of_the_schema() -> None:
    """A keyword nobody compares could change without anybody noticing."""
    used: set[str] = set()

    def collect(schema: dict) -> None:
        used.update(schema)
        for name in ("properties", "$defs"):
            for field in schema.get(name, {}).values():
                collect(field)
        for name in ("items", "additionalProperties", "propertyNames"):
            if isinstance(schema.get(name), dict):
                collect(schema[name])
        for name in ("anyOf", "oneOf", "allOf"):
            for entry in schema.get(name, []):
                collect(entry)

    for model in CURRENT["components"]["schemas"].values():
        collect(model)
    for methods in CURRENT["paths"].values():
        for operation in methods.values():
            for parameter in operation.get("parameters", []):
                collect(parameter["schema"])
            for body in (operation.get("requestBody", {}), *operation["responses"].values()):
                for content in body.get("content", {}).values():
                    collect(content.get("schema", {}))

    assert used - KEYWORDS == set()


def test_texts_are_no_part_of_the_contract_but_fields_named_like_them_are() -> None:
    contract = contract_of(SMALL)
    fields = contract["components"]["schemas"]["NoteIn"]["properties"]

    assert "title" in fields
    assert TEXTS.isdisjoint(fields["title"])
    assert contract["paths"]["/notes"]["get"]["responses"]["200"].keys() == {"content"}


ALLOWED: dict[str, Change] = {
    "nothing": lambda routes, sent, received: None,
    "new route": lambda routes, sent, received: routes.update(put=routes["get"]),
    "new optional parameter": lambda routes, sent, received: routes["get"]["parameters"].append(
        {"name": "sort", "in": "query", "schema": {"type": "string"}}
    ),
    "new optional field sent": lambda routes, sent, received: sent.update(
        note={"type": "string"}, parent={"$ref": "#/components/schemas/NoteOut"}
    ),
    "new field received": lambda routes, sent, received: received.update(note={"type": "string"}),
    "looser limit": lambda routes, sent, received: sent["title"].update(maxLength=300),
    "limit gone": lambda routes, sent, received: sent["count"].pop("minimum"),
    "any number instead of a whole one": lambda routes, sent, received: sent["count"].update(
        type="number"
    ),
    "null taken as well": lambda routes, sent, received: sent.update(
        tags={"anyOf": [sent["tags"], {"type": "null"}]}
    ),
    "never null any more": lambda routes, sent, received: received.update(
        parent={"$ref": "#/components/schemas/NoteOut"}
    ),
    "limit on what is received": lambda routes, sent, received: received["title"].update(
        maxLength=20
    ),
    "new error with more": lambda routes, sent, received: routes["get"]["responses"].update(
        {"423": routes["get"]["responses"]["409"]}
    ),
    "no token needed any more": lambda routes, sent, received: routes["get"].update(security=[]),
    "required field gets a default": lambda routes, sent, received: sent["title"].update(
        default="Note"
    ),
    "new error": lambda routes, sent, received: routes["get"]["responses"].update({"429": {}}),
    "new file part": lambda routes, sent, received: routes["get"]["responses"].update({"206": {}}),
    "other description": lambda routes, sent, received: sent["title"].update(description="Name"),
}


@pytest.mark.parametrize("change", ALLOWED.values(), ids=ALLOWED)
def test_extensions_are_allowed(change: Change) -> None:
    assert changed(change) == []


def test_an_answer_the_release_gave_unnamed_may_be_named(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the listed code of the listed route may appear later (#1338)."""

    def name_more(routes: dict, sent: dict, received: dict) -> None:
        routes["post"]["responses"].update({"200": {}, "202": {}})

    monkeypatch.setattr("tutti.api.contract.ANSWERED_BEFORE", {"POST /notes": {"200"}})

    assert changed(name_more) == ["POST /notes: new answer 202"]


def test_a_new_enum_value_is_allowed_and_a_removed_one_is_not() -> None:
    """The docs ask every app to expect unknown values."""
    more, fewer = copy.deepcopy(SMALL), copy.deepcopy(SMALL)
    more["components"]["schemas"]["Kind"]["enum"].append("polka")
    fewer["components"]["schemas"]["Kind"]["enum"].remove("march")

    assert breaking_changes(contract_of(SMALL), contract_of(more)) == []
    assert breaking_changes(contract_of(SMALL), contract_of(fewer)) == [
        "model Kind (received): value march removed",
        "model Kind (sent): value march removed",
    ]


def test_a_renamed_value_of_an_answer_is_a_break() -> None:
    """Also for a field no request has: 39 enums of the API are only ever received."""
    before, renamed, fixed = (copy.deepcopy(SMALL) for _ in range(3))
    for schema, values in ((before, ["open", "done"]), (renamed, ["open", "closed"])):
        field = {"type": "string", "enum": values}
        schema["components"]["schemas"]["NoteOut"]["properties"]["state"] = field
    fixed["components"]["schemas"]["NoteOut"]["properties"]["state"] = {
        "type": "string",
        "const": "open",
    }

    removed = ["model NoteOut (received): field state: value done removed"]
    assert breaking_changes(contract_of(before), contract_of(renamed)) == removed
    assert breaking_changes(contract_of(before), contract_of(fixed)) == removed


BREAKING: dict[str, tuple[Change, str]] = {
    "route gone": (lambda routes, sent, received: routes.pop("post"), "POST /notes: route removed"),
    "method renamed": (
        lambda routes, sent, received: routes["get"].update(operationId="notes_all"),
        "GET /notes: operationId notes_list is called notes_all now",
    ),
    "token needed": (
        lambda routes, sent, received: routes["post"].pop("security"),
        "POST /notes: needs a token now",
    ),
    "parameter gone": (
        lambda routes, sent, received: routes["get"].pop("parameters"),
        "GET /notes: parameter q removed",
    ),
    "parameter required": (
        lambda routes, sent, received: routes["get"]["parameters"][0].update(required=True),
        "GET /notes: parameter q is required now",
    ),
    "new required parameter": (
        lambda routes, sent, received: routes["get"]["parameters"].append(
            {"name": "year", "in": "query", "required": True, "schema": {"type": "integer"}}
        ),
        "GET /notes: parameter year is required now",
    ),
    "parameter of another type": (
        lambda routes, sent, received: routes["get"]["parameters"][0]["schema"].update(
            type="integer"
        ),
        "GET /notes: parameter q: type changed (string -> integer)",
    ),
    "body required": (
        lambda routes, sent, received: routes["post"]["requestBody"].update(required=True),
        "POST /notes: body is required now",
    ),
    "body gone": (
        lambda routes, sent, received: routes["post"].pop("requestBody"),
        "POST /notes: body: application/json removed",
    ),
    "other success status": (
        lambda routes, sent, received: routes["post"].update(responses={"202": {}}),
        "POST /notes: new answer 202",
    ),
    "other media type": (
        lambda routes, sent, received: routes["get"]["responses"].update({"200": {}}),
        "GET /notes: answer 200: application/json removed",
    ),
    "sent field gone": (
        lambda routes, sent, received: sent.pop("tags"),
        "model NoteIn (sent): field tags removed",
    ),
    "lower limit": (
        lambda routes, sent, received: sent["title"].update(maxLength=100),
        "model NoteIn (sent): field title: maxLength 200 is 100 now",
    ),
    "higher minimum": (
        lambda routes, sent, received: sent["count"].update(minimum=1),
        "model NoteIn (sent): field count: minimum 0 is 1 now",
    ),
    "new limit in a list": (
        lambda routes, sent, received: sent["tags"].update(maxItems=5),
        "model NoteIn (sent): field tags: maxItems none is 5 now",
    ),
    "lower limit in a list": (
        lambda routes, sent, received: sent["tags"]["items"].update(maxLength=10),
        "model NoteIn (sent): field tags: items: maxLength 20 is 10 now",
    ),
    "pattern": (
        lambda routes, sent, received: sent["title"].update(pattern="^[A-Z]"),
        "model NoteIn (sent): field title: another pattern",
    ),
    "fixed values only": (
        lambda routes, sent, received: sent["title"].update(enum=["a", "b"]),
        "model NoteIn (sent): field title: takes only fixed values now",
    ),
    "other default": (
        lambda routes, sent, received: sent["count"].update(default=2),
        "model NoteIn (sent): field count: default 1 is 2 now",
    ),
    "new default": (
        lambda routes, sent, received: sent["due_on"].update(default="2027-01-01"),
        'model NoteIn (sent): field due_on: default null is "2027-01-01" now',
    ),
    "new default of a parameter": (
        lambda routes, sent, received: routes["get"]["parameters"][0]["schema"].update(default="x"),
        'GET /notes: parameter q: default null is "x" now',
    ),
    "scope needed": (
        lambda routes, sent, received: routes["get"].update(security=[{"login": ["notes"]}]),
        "GET /notes: a token of the release is not enough any more",
    ),
    "error with less": (
        lambda routes, sent, received: routes["get"]["responses"].pop("409"),
        "model ConflictOut (received): field version removed",
    ),
    "error of another shape": (
        lambda routes, sent, received: routes["get"]["responses"].update(
            {
                "423": {
                    "content": {
                        "application/json": {"schema": {"type": "object", "properties": {}}}
                    }
                }
            }
        ),
        "GET /notes: answer 423: field detail removed",
    ),
    "redirect": (
        lambda routes, sent, received: routes["get"]["responses"].update({"307": {}}),
        "GET /notes: new answer 307",
    ),
    "null refused": (
        lambda routes, sent, received: sent.update(due_on={"type": "string", "format": "date"}),
        "model NoteIn (sent): field due_on: type changed (string/date | null -> string/date)",
    ),
    "received field gone": (
        lambda routes, sent, received: received.pop("title"),
        "model NoteOut (received): field title removed",
    ),
    "null received": (
        lambda routes, sent, received: received.update(
            title={"anyOf": [{"type": "string"}, {"type": "null"}]}
        ),
        "model NoteOut (received): field title: type changed (string -> string | null)",
    ),
    "broken numbers received": (
        lambda routes, sent, received: received["sums"]["additionalProperties"].update(
            type="number"
        ),
        "model NoteOut (received): field sums: additionalProperties: "
        "type changed (integer -> number)",
    ),
    "other model": (
        lambda routes, sent, received: received.update(
            parent={"$ref": "#/components/schemas/NoteIn"}
        ),
        "model NoteOut (received): field parent: model NoteOut is NoteIn now",
    ),
}


@pytest.mark.parametrize(("change", "message"), BREAKING.values(), ids=BREAKING)
def test_everything_else_breaks_an_app(change: Change, message: str) -> None:
    assert message in changed(change)


def test_another_way_to_sign_in_breaks_an_app() -> None:
    other = copy.deepcopy(SMALL)
    other["components"]["securitySchemes"]["login"] = {"type": "apiKey"}

    assert breaking_changes(contract_of(SMALL), contract_of(other)) == [
        "another way to sign in: login"
    ]


def test_received_fixed_values_do_not_become_free_text() -> None:
    free = copy.deepcopy(SMALL)
    free["components"]["schemas"]["Kind"].pop("enum")

    assert breaking_changes(contract_of(SMALL), contract_of(free)) == [
        "model Kind (received): no fixed values any more"
    ]


def test_required_fields_are_judged_by_their_direction() -> None:
    """What an app sends may become optional, what it receives may not go missing."""
    sent, received = copy.deepcopy(SMALL), copy.deepcopy(SMALL)
    sent["components"]["schemas"]["NoteIn"]["required"].append("kind")
    received["components"]["schemas"]["NoteOut"]["required"].remove("title")
    looser = copy.deepcopy(SMALL)
    looser["components"]["schemas"]["NoteIn"]["required"] = []

    assert breaking_changes(contract_of(SMALL), contract_of(sent)) == [
        "model NoteIn (sent): field kind is required now"
    ]
    assert breaking_changes(contract_of(SMALL), contract_of(received)) == [
        "model NoteOut (received): field title can be missing now"
    ]
    assert breaking_changes(contract_of(SMALL), contract_of(looser)) == []


def test_unknown_fields_must_not_be_refused_later() -> None:
    """An app may send a field that a route ignored so far."""
    open_schema = copy.deepcopy(SMALL)
    del open_schema["components"]["schemas"]["NoteIn"]["additionalProperties"]

    assert breaking_changes(contract_of(SMALL), contract_of(open_schema)) == []
    assert breaking_changes(contract_of(open_schema), contract_of(SMALL)) == [
        "model NoteIn (sent): additionalProperties no longer allowed"
    ]
