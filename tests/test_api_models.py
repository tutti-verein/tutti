# SPDX-License-Identifier: AGPL-3.0-or-later
"""The rules every body below ``/api/v1`` follows (``tutti.api.models``, #1111).

The first part checks the rules on small models, the second part the schema of the whole API: a new
route that uses a plain ``BaseModel`` fails here.
"""

import json
from collections.abc import Iterable, Iterator
from datetime import time
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from pydantic import Field, ValidationError

from tutti.api.models import (
    BlankText,
    ClockTime,
    Omittable,
    OptionalText,
    RequestModel,
    ResponseModel,
    iban_changes,
)

SCHEMA = json.loads(
    (Path(__file__).parents[1] / "docs/api/openapi-v1.json").read_text(encoding="utf-8")
)
MODELS = SCHEMA["components"]["schemas"]
CLOCK_PATTERN = r"^([01]\d|2[0-3]):[0-5]\d$"
# Values of any kind by the id of a custom field
MIXED_VALUES = {("FieldValuesIn", "values")}
# Sent and answered in the same form (settings, templates, a playlist of forScore, ingredients).
# Pydantic describes such a model once, and a request may leave the fields out (#1275)
BOTH_WAYS = {
    "ChecklistDoc",
    "CommitteeReminderSettingsBody",
    "CommitteeSigningSettingsBody",
    "ForscoreFile",
    "ForscoreSetlist",
    "ForscoreSetlistItem",
    "ItemDoc",
    "LetterSettingsBody",
    "MilestoneDoc",
    "OfficeSettingsBody",
    "PackageDoc",
    "SlipIngredient",
    "TaskDoc",
    "TemplateDocument",
}
# Ids of several objects, repeated (`id=…&id=…`), under another name; the README names them (#1285)
UUID_LISTS = {
    ("/api/v1/g/{slug}/inventory/export", "id"),
}
# Field with ids under another name; the README of the API names it (#1285)
ID_FIELDS = {("CountRetireOut", "retired")}
# What a period, a place in an order and a search term were called before #1275 and #1285
OLD_NAMES = {
    "first",
    "last",
    "first_day",
    "last_day",
    "active_from",
    "active_to",
    "period_start",
    "period_end",
    "period_from",
    "period_to",
    "due_from",
    "due_to",
    "query",
    "order",
    "sort",
    "sort_order",
}


class Change(RequestModel):
    """A change with one field of each kind."""

    name: Omittable[str] = Field(None, max_length=10)
    note: BlankText = Field(None, max_length=10)
    place: str | None = None
    amount: Decimal | None = Field(None, max_digits=10, decimal_places=2)
    begin: ClockTime | None = Field(None, alias="start_time")


class New(RequestModel):
    """A new object with a text that may be left out."""

    remark: str = Field("", max_length=10)
    amounts: list[Decimal] = []


class Answer(ResponseModel):
    """An answer with one field of each kind."""

    note: OptionalText
    amount: Decimal
    begin: ClockTime | None = Field(serialization_alias="start_time")


def refused(body: dict[str, Any], model: type[RequestModel] = Change) -> list[str]:
    """Validates a body that has to be refused.

    :param body: The body.
    :param model: Model of the body.
    :return: Names of the refused fields.
    """
    with pytest.raises(ValidationError) as error:
        model.model_validate(body)
    return [str(each["loc"][0]) for each in error.value.errors()]


def test_a_field_left_out_is_no_change() -> None:
    assert Change.model_validate({}).model_fields_set == set()


@pytest.mark.parametrize("value", [None, "", "  "])
def test_an_empty_value_empties_what_may_be_empty(value: str | None) -> None:
    body = Change.model_validate({"place": value, "amount": value})
    assert (body.place, body.amount) == (None, None)
    assert body.model_fields_set == {"place", "amount"}


@pytest.mark.parametrize("value", [None, ""])
def test_an_empty_text_reaches_the_route_as_text(value: str | None) -> None:
    assert Change.model_validate({"note": value}).note == ""
    assert New.model_validate({"remark": value}).remark == ""


@pytest.mark.parametrize("value", [None, "", "  "])
def test_a_field_with_a_value_cannot_be_emptied(value: str | None) -> None:
    assert refused({"name": value}) == ["name"]


def test_an_unknown_field_is_refused() -> None:
    assert refused({"nmae": "Anna"}) == ["nmae"]


@pytest.mark.parametrize("value", [12.5, 12, "12,50", "1e3", "NaN", "12.505"])
def test_an_amount_is_plain_decimal_text(value: Any) -> None:
    assert refused({"amount": value}) == ["amount"]


def test_an_amount_keeps_its_digits() -> None:
    assert Change.model_validate({"amount": "-12.50"}).amount == Decimal("-12.50")
    answer = Answer(note="", amount=Decimal("12.50"), begin=None)
    assert json.loads(answer.model_dump_json(by_alias=True))["amount"] == "12.50"


@pytest.mark.parametrize("value", ["9:30", "09:30:00", "24:00", "0930", 930])
def test_a_time_of_day_has_one_form(value: Any) -> None:
    assert refused({"start_time": value}) == ["start_time"]


def test_a_time_of_day_has_its_outer_name() -> None:
    assert Change.model_validate({"start_time": "09:30"}).begin == time(9, 30)
    assert refused({"begin": "09:30"}) == ["begin"]
    answer = Answer(note=None, amount=Decimal(1), begin=time(9, 30, 15))
    assert json.loads(answer.model_dump_json(by_alias=True))["start_time"] == "09:30"


def test_an_unset_text_of_an_answer_is_null() -> None:
    assert Answer(note="", amount=Decimal(1), begin=None).note is None


def test_null_removes_a_stored_iban() -> None:
    assert iban_changes({"iban": None}) == {"iban": None, "clear_iban": True}
    assert iban_changes({"bic": ""}) == {"bic": ""}


def test_the_schema_tells_what_a_change_may_empty() -> None:
    fields = Change.model_json_schema()["properties"]
    assert "anyOf" not in fields["name"] and fields["name"]["maxLength"] == 10
    for name in ("note", "place", "amount", "start_time"):
        assert {"type": "null"} in fields[name]["anyOf"], name


def bodies() -> set[str]:
    """Finds the models an app can send, with the models inside them.

    :return: Names of the schemas.
    """
    return models_in(
        media.get("schema")
        for operations in SCHEMA["paths"].values()
        for operation in operations.values()
        for kind, media in operation.get("requestBody", {}).get("content", {}).items()
        if kind == "application/json"
    )


def answers() -> set[str]:
    """Finds the models an app can receive, with the models inside them.

    :return: Names of the schemas.
    """
    return models_in(
        operation.get("responses", {})
        for operations in SCHEMA["paths"].values()
        for operation in operations.values()
    )


def models_in(parts: Iterable[Any]) -> set[str]:
    """Follows the references of parts of the schema.

    :param parts: The parts to start with.
    :return: Names of the schemas in them, with the models inside those.
    """
    pending = list(parts)
    found: set[str] = set()
    while pending:
        for name in references(pending.pop()):
            if name not in found:
                found.add(name)
                pending.append(MODELS[name])
    return found


def references(node: Any) -> Iterator[str]:
    """Walks through a part of the schema.

    :param node: The part.
    :return: Names of the schemas it refers to.
    """
    if isinstance(node, dict):
        if "$ref" in node:
            yield node["$ref"].rpartition("/")[2]
        for each in node.values():
            yield from references(each)
    elif isinstance(node, list):
        for each in node:
            yield from references(each)


def fields() -> Iterator[tuple[str, str, dict[str, Any]]]:
    """Lists all fields of all models.

    :return: Model, field and schema of the field.
    """
    for model, schema in MODELS.items():
        for name, field in schema.get("properties", {}).items():
            yield model, name, field


def parameters() -> Iterator[tuple[str, dict[str, Any]]]:
    """Lists the parameters of all routes.

    :return: Path of the route and the parameter.
    """
    for path, operations in SCHEMA["paths"].items():
        for operation in operations.values():
            for parameter in operation.get("parameters", []):
                yield path, parameter


def test_every_request_refuses_unknown_fields() -> None:
    open_models = {
        name
        for name in bodies()
        if "properties" in MODELS[name] and MODELS[name].get("additionalProperties") is not False
    }
    assert open_models == set()


def test_no_decimal_number_is_a_json_number() -> None:
    numbers = {
        (model, name) for model, name, field in fields() if '"type": "number"' in json.dumps(field)
    }
    assert numbers == MIXED_VALUES and not {name for name, _field in numbers} & answers()
    assert [
        (path, parameter["name"])
        for path, parameter in parameters()
        if '"type": "number"' in json.dumps(parameter)
    ] == []


def test_an_id_in_the_address_is_named_as_one() -> None:
    """``area_id`` takes a UUID, ``area`` would be a text (#1275); ``pledge_ids`` takes several."""
    unnamed = {
        (path, parameter["name"])
        for path, parameter in parameters()
        if '"format": "uuid"' in (schema := json.dumps(parameter))
        and not parameter["name"].endswith("_ids" if '"array"' in schema else "_id")
    }
    assert unnamed == UUID_LISTS


def test_a_field_with_ids_is_named_as_one() -> None:
    """``duplicate_of_id`` holds an id, ``replaces_ids`` a list, ``item_ids`` lists (#1285)."""

    def keyed(kind: dict[str, Any]) -> bool:
        return isinstance(kind.get("additionalProperties"), dict)

    def holds(field: dict[str, Any], *, many: bool) -> bool:
        kinds = [field, *field.get("anyOf", [])]
        if many:
            kinds += [each["additionalProperties"] for each in kinds if keyed(each)]
            kinds = [each.get("items", {}) for each in kinds]
        return any(each.get("format") == "uuid" for each in kinds)

    unnamed = {
        (model, name)
        for model, name, field in fields()
        for many, ending in ((False, "id"), (True, "ids"))
        if holds(field, many=many) and name != ending and not name.endswith(f"_{ending}")
    }
    assert unnamed == ID_FIELDS


def test_the_names_before_v1_are_gone() -> None:
    """One word for one thing: periods, places in an order and the search term (#1275, #1285)."""
    assert {(model, name) for model, name, _field in fields() if name in OLD_NAMES} == set()


def test_an_answer_always_has_all_its_fields() -> None:
    """A field that is always there is described as required (#1275)."""
    optional = {
        name
        for name in answers()
        if set(MODELS[name].get("properties", {})) - set(MODELS[name].get("required", []))
    }
    assert optional == BOTH_WAYS and optional <= bodies()


def test_every_time_of_day_has_the_form_and_the_name() -> None:
    clocks = {
        (model, name) for model, name, field in fields() if CLOCK_PATTERN in patterns_of(field)
    }
    assert clocks and {name for _model, name in clocks if not name.endswith("_time")} == set()
    named = {(model, name) for model, name, _field in fields() if name.endswith("_time")}
    assert named == clocks
    assert '"format": "time"' not in json.dumps(SCHEMA)


def patterns_of(field: dict[str, Any]) -> list[str]:
    """Reads the patterns of a field and its variants.

    :param field: Schema of the field.
    :return: The patterns.
    """
    return [each["pattern"] for each in (field, *field.get("anyOf", [])) if "pattern" in each]


def test_every_day_has_a_format() -> None:
    plain = {
        (model, name)
        for model, name, field in fields()
        if name.endswith("_on")
        and name != "depends_on"
        # The name of a column of the file
        and not model.startswith("CsvMapping")
        and not any(
            each.get("format") == "date" or each.get("type") == "boolean"
            for each in (field, *field.get("anyOf", []))
        )
    }
    assert plain == set()
