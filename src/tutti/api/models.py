# SPDX-License-Identifier: AGPL-3.0-or-later
"""Base classes and types of the bodies below ``/api/v1`` (#1111).

They hold the rules an app may rely on for every body, so that no route has to remember them:

- A text that is not set is ``null``, never ``""``. Some columns store it as ``""``; answers use
  ``OptionalText`` for them, and in a request ``null`` and ``""`` mean the same.
- In a change a field left out stays and ``null`` empties it. A field that always has a value is
  ``Omittable``: it may be left out, ``null`` and ``""`` are refused.
- A request with a field the server does not know is refused. An app that is newer than the
  server, or a typo, would otherwise lose data without a word.
- Amounts are text in both directions, a JSON number would pass through binary floating point.
- A time of day is ``HH:MM`` (``ClockTime``) and its name ends with ``_time``; ``_at`` is a moment.
  Some columns are older than this rule: their fields keep the name of the column inside the
  server and get the outer one as ``alias`` (request) or ``serialization_alias`` (answer).
- A day of a request has a year that makes sense (``tutti.date_limits``). The services check it,
  as only they know a day that is stored already; here the schema gets the sentence that says so.
- Every text, list and number of a request names its limit or its fixed values in the schema.
  Where the service checks it, the field carries ``Shown`` (#1233): the service trims first, knows
  what is stored already and answers in the language of the user, a rule of Pydantic would do none
  of it. ``tests/test_input_limits.py`` finds a field without a limit.
"""

import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from functools import cache
from typing import Annotated, Any, TypeVar, get_args

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    GetJsonSchemaHandler,
    PlainSerializer,
    ValidationInfo,
    WithJsonSchema,
    field_validator,
)
from pydantic_core import CoreSchema, PydanticCustomError

from tutti.date_limits import DAY_RULE, HISTORIC_DAY_RULE, HistoricMarker
from tutti.i18n import _
from tutti.input_limits import MAX_INTEGER

DECIMAL = re.compile(r"-?\d+(\.\d+)?")
DECIMAL_SCHEMA = {"type": "string", "format": "decimal", "pattern": f"^{DECIMAL.pattern}$"}
CLOCK = re.compile(r"([01]\d|2[0-3]):[0-5]\d")

T = TypeVar("T")


class _Marker:
    """Marks a field for ``RequestModel``."""


class _NotNull(_Marker):
    """The field may be left out, but not emptied."""


class _BlankText(_Marker):
    """``null`` and ``""`` empty the text; the route sees ``""``, ``None`` only when left out."""


# A field of a change that always has a value
Omittable = Annotated[T | None, _NotNull()]
# A text of a change that may be emptied and is stored as ``""``
BlankText = Annotated[str | None, _BlankText()]


@dataclass(frozen=True)
class Shown:
    """Names in the API schema what a service checks, without checking it here (#1233).

    Stands next to the type it describes, so inside a list or an ``Omittable``:
    ``Omittable[Annotated[str, Shown(max_length=80)]]``.

    :param max_length: Most characters of a text.
    :param max_items: Most entries of a list or of an object with free keys.
    :param minimum: Smallest number.
    :param maximum: Largest number.
    :param pattern: Regular expression a text matches.
    :param one_of: Gives the fixed values of a text. Called when the schema is built, as the lists
        of the modules import the bodies of the API.
    """

    max_length: int | None = None
    max_items: int | None = None
    minimum: int | None = None
    maximum: int | None = None
    pattern: str | None = None
    one_of: Callable[[], Iterable[str]] | None = None

    def __get_pydantic_json_schema__(
        self, core_schema: CoreSchema, handler: GetJsonSchemaHandler
    ) -> dict[str, Any]:
        """Adds the rules to the schema of the type.

        :param core_schema: Schema of the type.
        :param handler: Builds the JSON schema.
        :return: The JSON schema with the rules.
        """
        schema = handler(core_schema)
        return schema | self.rules(schema)

    def rules(self, schema: dict[str, Any]) -> dict[str, Any]:
        """Names the rules as keywords of JSON Schema.

        :param schema: JSON schema of the type.
        :return: The keywords of the rules that are set.
        """
        entries = "maxProperties" if schema.get("type") == "object" else "maxItems"
        rules = {
            "maxLength": self.max_length,
            entries: self.max_items,
            "minimum": self.minimum,
            "maximum": self.maximum,
            "pattern": self.pattern,
            "enum": None if self.one_of is None else list(self.one_of()),
        }
        return {key: value for key, value in rules.items() if value is not None}


# New place of an entry in its list; beyond the end is the end
ListPlace = Annotated[int, Shown(maximum=MAX_INTEGER)]


def _null_when_empty(value: Any) -> Any:
    """Reads an empty text as not set.

    :param value: Value before validation.
    :return: ``None`` for a text of nothing but spaces, everything else unchanged.
    """
    return None if isinstance(value, str) and not value.strip() else value


# A text of an answer that may be unset although its column stores ``""``
OptionalText = Annotated[str | None, BeforeValidator(_null_when_empty)]


def _read_clock(value: Any) -> Any:
    """Reads a time of day.

    :param value: ``HH:MM``, or a time inside the server.
    :return: The time.
    :raises PydanticCustomError: for another form.
    """
    if isinstance(value, time):
        return value
    if isinstance(value, str) and CLOCK.fullmatch(value):
        return time.fromisoformat(value)
    raise PydanticCustomError("clock_time", "{text}", {"text": _("Bitte eine Uhrzeit HH:MM.")})


# Time of day, always with two digits each and without seconds
ClockTime = Annotated[
    time,
    BeforeValidator(_read_clock),
    PlainSerializer(lambda value: value.strftime("%H:%M"), return_type=str, when_used="json"),
    WithJsonSchema({"type": "string", "pattern": rf"^{CLOCK.pattern}$", "examples": ["19:30"]}),
]


def _read_decimal(value: Any) -> Any:
    """Reads a decimal number.

    :param value: Text such as ``12.50``, or a number inside the server.
    :return: The value for the check of the type.
    :raises PydanticCustomError: for a JSON number or another form.
    """
    if isinstance(value, int | float) or (isinstance(value, str) and not DECIMAL.fullmatch(value)):
        raise PydanticCustomError(
            "decimal_text",
            "{text}",
            {"text": _('Bitte die Zahl als Text in der Form "12.50" senden.')},
        )
    return value


# Decimal number of a parameter or form field; the bodies below do the same by themselves
DecimalText = Annotated[Decimal, BeforeValidator(_read_decimal), WithJsonSchema(DECIMAL_SCHEMA)]


def _parts(annotation: Any) -> Iterator[Any]:
    """Walks through a type and the types inside it.

    :param annotation: Type of a field.
    :return: The type and everything it is made of.
    """
    yield annotation
    for each in get_args(annotation):
        yield from _parts(each)


def _has_marker(metadata: list[Any], kind: type[_Marker]) -> bool:
    """Whether a field carries a marker.

    :param metadata: Metadata of the field.
    :param kind: The marker.
    :return: Whether it is there.
    """
    return any(isinstance(each, kind) for each in metadata)


@cache
def _rules(model: type[BaseModel]) -> dict[str, tuple[bool, bool, bool, bool]]:
    """What ``RequestModel`` does with the fields of a model.

    :param model: The model.
    :return: By field: needs a value, ``null`` becomes ``""``, ``""`` becomes ``None``, holds a
        decimal number.
    """
    found = {}
    for name, field in model.model_fields.items():
        takes_none = type(None) in get_args(field.annotation)
        needs_value = _has_marker(field.metadata, _NotNull)
        blank = _has_marker(field.metadata, _BlankText) or (
            field.annotation is str and field.default == ""
        )
        found[name] = (
            needs_value,
            blank,
            takes_none and not blank and not needs_value,
            Decimal in set(_parts(field.annotation)) and str not in set(_parts(field.annotation)),
        )
    return found


@cache
def _day_rules(model: type[BaseModel]) -> dict[str, str]:
    """Which days the date fields of a model take (#1183).

    :param model: The model.
    :return: The sentence for the schema by field, only for fields that hold a day or a moment.
    """
    found = {}
    for name, field in model.model_fields.items():
        parts = [*field.metadata, *_parts(field.annotation)]
        if date in parts or datetime in parts:
            historic = any(isinstance(each, HistoricMarker) for each in parts)
            found[name] = HISTORIC_DAY_RULE if historic else DAY_RULE
    return found


def with_day_rule(text: str | None, rule: str) -> str:
    """Adds the rule for its days to the description of a field.

    :param text: Description of the field, if it has one.
    :param rule: The rule.
    :return: Both, as sentences.
    """
    return f"{text.rstrip('.')}. {rule}" if text else rule


def amounts_as_text(node: Any) -> Any:
    """Describes decimal numbers as the text they are.

    :param node: Part of a JSON schema of a field; changed in place.
    :return: The same part.
    """
    if isinstance(node, list):
        for each in node:
            amounts_as_text(each)
    elif isinstance(node, dict):
        choices = node.get("anyOf", [])
        numbers = [each for each in choices if each.get("type") == "number"]
        texts = [each for each in choices if each.get("type") == "string"]
        if numbers and texts:
            rest = [each for each in choices if each not in numbers and each not in texts]
            if rest:
                node["anyOf"] = [dict(DECIMAL_SCHEMA), *rest]
            else:
                del node["anyOf"]
                node.update(DECIMAL_SCHEMA)
        elif node.get("type") == "string" and "format" not in node:
            node.update(DECIMAL_SCHEMA)
        for each in list(node.values()):
            if isinstance(each, list | dict):
                amounts_as_text(each)
    return node


class ApiModel(BaseModel):
    """What request and answer bodies have in common; use one of the two classes below."""

    @classmethod
    def __get_pydantic_json_schema__(
        cls, core_schema: CoreSchema, handler: GetJsonSchemaHandler
    ) -> dict[str, Any]:
        """Describes in the schema what the classes do.

        :param core_schema: Schema of the model.
        :param handler: Builds the JSON schema.
        :return: The JSON schema.
        """
        schema = handler(core_schema)
        properties = handler.resolve_ref_schema(schema).get("properties", {})
        for name, (never_null, blank, _unused, decimal) in _rules(cls).items():
            field = cls.model_fields[name]
            part = properties.get(field.alias or field.serialization_alias or name)
            if part is None:
                continue
            if decimal:
                amounts_as_text(part)
            if issubclass(cls, RequestModel):
                if never_null:
                    _without_null(part)
                elif blank:
                    _with_null(part)
                if name in _day_rules(cls):
                    part["description"] = with_day_rule(
                        part.get("description"), _day_rules(cls)[name]
                    )
        return schema


def _without_null(part: dict[str, Any]) -> None:
    """Takes ``null`` out of the types of a field.

    :param part: Schema of the field; changed in place.
    """
    rest = [each for each in part.get("anyOf", []) if each.get("type") != "null"]
    if len(rest) == 1:
        del part["anyOf"]
        for key, value in rest[0].items():
            part.setdefault(key, value)
    elif rest:
        part["anyOf"] = rest
    if part.get("default", "") is None:
        del part["default"]


def _with_null(part: dict[str, Any]) -> None:
    """Adds ``null`` to the types of a text.

    :param part: Schema of the field; changed in place.
    """
    if part.get("type") != "string":
        return
    text = {
        key: part.pop(key)
        for key in ("type", "maxLength", "minLength", "pattern", "enum")
        if key in part
    }
    part["anyOf"] = [text, {"type": "null"}]
    if part.get("default") == "":
        part["default"] = None


class RequestModel(ApiModel):
    """Body of a request, or a part of one."""

    model_config = ConfigDict(extra="forbid")

    @field_validator("*", mode="before")
    @classmethod
    def _read_like_every_body(cls, value: Any, info: ValidationInfo) -> Any:
        """Applies the rules for ``null``, empty texts and amounts.

        :param value: Value before validation.
        :param info: Names the field.
        :return: The value the route works with.
        :raises PydanticCustomError: for ``null`` or ``""`` in a field that needs a value, or a JSON
            number as an amount.
        """
        never_null, blank, empty_is_none, decimal = _rules(cls)[info.field_name or ""]
        if never_null and _null_when_empty(value) is None:
            raise PydanticCustomError(
                "value_needed", "{text}", {"text": _("Das Feld braucht einen Wert.")}
            )
        if value is None:
            return "" if blank else None
        if empty_is_none:
            value = _null_when_empty(value)
        return _read_decimal(value) if decimal else value


def iban_changes(changes: dict[str, Any]) -> dict[str, Any]:
    """Translates ``iban: null`` for the services, where an empty IBAN keeps the stored one.

    The forms show only its last digits, so there an empty field must not remove it.

    :param changes: Fields a request sent.
    :return: The same fields, with ``clear_iban`` when the IBAN goes.
    """
    if "iban" in changes and changes["iban"] is None:
        return {**changes, "clear_iban": True}
    return changes


# A default only spares the code that builds an answer from naming the field: the answer always
# has it, so the description must not call it optional (#1275). Answers that inherit the fields
# of a request take this configuration themselves.
ANSWER_CONFIG = ConfigDict(json_schema_serialization_defaults_required=True)


class ResponseModel(ApiModel):
    """Body of an answer, or a part of one; every field is always there."""

    model_config = ANSWER_CONFIG
