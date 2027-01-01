# SPDX-License-Identifier: AGPL-3.0-or-later
"""Finds changes of the API that break an app which is already installed (#1207).

``/api/v1`` only grows: new routes, new optional input, new fields in answers and new enum values
are allowed, everything else needs ``/api/v2`` ("Versionierung" in ``docs/api/README.md``). The
schema of the last release lies in ``RELEASED_FILE`` without its descriptions;
``tests/test_api_contract.py`` compares the current schema with it. ``make api-freeze`` takes the
current schema over before a release and refuses to do so while something breaks. Routes in
``PRELIMINARY`` stay out of it: they are published, but may still change.

The same model is judged by its direction. What an app sends may only become more tolerant, what
it receives may only stay as narrow as it was.
"""

import json
from collections.abc import Collection

from tutti.api.schema import SCHEMA_FILE

RELEASED_FILE = SCHEMA_FILE.parent / "openapi-v1-released.json"

SENT = "sent"
RECEIVED = "received"

# Text for people, no part of the contract
TEXTS = {"description", "summary", "title", "example", "examples", "tags"}
# Keywords whose keys are names chosen by us, so a field may be called ``title``
NAMED = {"properties", "schemas", "paths", "responses", "content", "headers"}
# Limits of an input: a smaller upper one or a larger lower one refuses what went through before
UPPER = ("maxLength", "maxItems", "maxProperties", "maximum", "exclusiveMaximum")
LOWER = ("minLength", "minItems", "minProperties", "minimum", "exclusiveMinimum")
# Every keyword the comparison understands; a test fails when the schema uses another one
KEYWORDS = {
    *UPPER,
    *LOWER,
    "$ref",
    "additionalProperties",
    "anyOf",
    "const",
    "contentMediaType",
    "default",
    "enum",
    "format",
    "items",
    "pattern",
    "properties",
    "propertyNames",
    "required",
    "type",
}

# Success codes a release answered although its schema did not name them, by route. Naming them
# later breaks no app: the server behaves as before, only the description caught up. An entry can
# go once ``make api-freeze`` has taken the code over.
ANSWERED_BEFORE = {
    # 200 for an instrument the member has already, answered by the release 2026.12.14 (#1338)
    "POST /api/v1/g/{slug}/profile/instruments": {"200"},
}

# Paths that are published but not frozen yet, because no app has proven them. ``docs/api`` marks
# each of their routes as preliminary. A path can only be added before its first freeze: once it is
# in ``RELEASED_FILE``, taking it out counts as a removed route.
_PART_REQUESTS = "/api/v1/g/{slug}/part-requests"
PRELIMINARY: set[str] = {
    # Printed parts musicians still need (#1467), until the apps have a page for them
    _PART_REQUESTS,
    f"{_PART_REQUESTS}/mine",
    f"{_PART_REQUESTS}/mine/{{request_id}}",
    f"{_PART_REQUESTS}/print.pdf",
    f"{_PART_REQUESTS}/status",
    f"{_PART_REQUESTS}/{{request_id}}",
}


def contract_of(schema: dict) -> dict:
    """Reduces a schema to what an app depends on.

    :param schema: The OpenAPI document.
    :return: The document without descriptions, titles and examples.
    """

    def strip(node: object, *, names: bool = False) -> object:
        if isinstance(node, dict):
            return {
                key: strip(value, names=not names and key in NAMED)
                for key, value in node.items()
                if names or key not in TEXTS
            }
        if isinstance(node, list):
            return [strip(value) for value in node]
        return node

    contract = {key: strip(schema[key], names=key in NAMED) for key in ("components", "paths")}
    return {**contract, "security": schema.get("security", [])}


def frozen_part(contract: dict, preliminary: Collection[str] = PRELIMINARY) -> dict:
    """Leaves out what may still change: the preliminary paths and the models only they use.

    :param contract: Result of ``contract_of``.
    :param preliminary: The paths to leave out.
    :return: The contract apps can rely on.
    """
    paths = contract["paths"]
    models = contract["components"].get("schemas", {})
    kept = {path: methods for path, methods in paths.items() if path not in preliminary}
    left_out = {path: methods for path, methods in paths.items() if path in preliminary}
    dropped = _models_of(left_out, models) - _models_of(kept, models)
    schemas = {name: model for name, model in models.items() if name not in dropped}
    return {
        **contract,
        "components": {**contract["components"], "schemas": schemas},
        "paths": kept,
    }


def _models_of(node: object, models: dict) -> set[str]:
    """Collects the models a part of the contract uses, also through other models.

    :param node: Part of a contract.
    :param models: All models by name.
    :return: Names of the models.
    """
    found: set[str] = set()
    waiting = [node]
    while waiting:
        part = waiting.pop()
        if isinstance(part, list):
            waiting.extend(part)
        elif isinstance(part, dict):
            waiting.extend(part.values())
            reference = part.get("$ref")
            if isinstance(reference, str):
                name = reference.rsplit("/", 1)[-1]
                if name not in found:
                    found.add(name)
                    waiting.append(models.get(name))
    return found


def render_contract(contract: dict) -> str:
    """Writes a contract so that Git shows a change line by line.

    :param contract: Result of ``contract_of``.
    :return: JSON text with a line break at the end.
    """
    return json.dumps(contract, ensure_ascii=False, indent=1, sort_keys=True) + "\n"


def breaking_changes(released: dict, current: dict) -> list[str]:
    """Compares two contracts.

    :param released: Contract of the last release.
    :param current: Contract of the code.
    :return: One line for every change that breaks an app, empty when there is none.
    """
    return _Comparison(released, current).run()


class _Comparison:
    """One comparison of two contracts; collects what breaks."""

    def __init__(self, released: dict, current: dict) -> None:
        """Prepares the comparison.

        :param released: Contract of the last release.
        :param current: Contract of the code.
        """
        self.released = released
        self.current = current
        self.found: list[str] = []
        # Models refer to themselves and many routes share one: each pair is compared once
        self.seen: set[tuple[str, str, str]] = set()

    def run(self) -> list[str]:
        """Compares every route of the release.

        :return: One line for every breaking change, without repetitions.
        """
        schemes = (
            c["components"].get("securitySchemes", {}) for c in (self.released, self.current)
        )
        before, after = schemes
        for name, scheme in before.items():
            if after.get(name) != scheme:
                self.found.append(f"another way to sign in: {name}")
        for path, methods in self.released["paths"].items():
            for method, old in methods.items():
                route = f"{method.upper()} {path}"
                new = self.current["paths"].get(path, {}).get(method)
                if new is None:
                    self.found.append(f"{route}: route removed")
                else:
                    self._operation(route, old, new)
        return list(dict.fromkeys(self.found))

    def _operation(self, route: str, old: dict, new: dict) -> None:
        """Compares one route.

        :param route: Method and path, for the message.
        :param old: Operation of the release.
        :param new: Operation of the code.
        """
        if old["operationId"] != new["operationId"]:
            self.found.append(
                f"{route}: operationId {old['operationId']} is called {new['operationId']} now"
            )
        self._security(
            route,
            old.get("security", self.released["security"]),
            new.get("security", self.current["security"]),
        )
        self._parameters(route, old.get("parameters", []), new.get("parameters", []))
        self._body(route, old.get("requestBody"), new.get("requestBody"))
        self._answers(route, old["responses"], new["responses"])

    def _security(self, route: str, old: list[dict], new: list[dict]) -> None:
        """Compares how an app signs in for a route.

        :param route: Method and path, for the message.
        :param old: Alternatives of the release, each with the scopes by scheme; none is open.
        :param new: Alternatives of the code.
        """
        if not new:
            return
        if not old:
            self.found.append(f"{route}: needs a token now")
        for way in old:
            if not any(
                all(name in way and set(scopes) <= set(way[name]) for name, scopes in entry.items())
                for entry in new
            ):
                self.found.append(f"{route}: a token of the release is not enough any more")

    def _parameters(self, route: str, old: list[dict], new: list[dict]) -> None:
        """Compares the parameters of a route.

        :param route: Method and path, for the message.
        :param old: Parameters of the release.
        :param new: Parameters of the code.
        """
        before = {(entry["in"], entry["name"]): entry for entry in old}
        after = {(entry["in"], entry["name"]): entry for entry in new}
        for key, entry in before.items():
            where = f"{route}: parameter {key[1]}"
            if key not in after:
                self.found.append(f"{where} removed")
                continue
            if not entry.get("required"):
                self._default(where, entry["schema"], after[key]["schema"])
            self._schema(where, entry["schema"], after[key]["schema"], SENT)
        for key, entry in after.items():
            if entry.get("required") and not before.get(key, {}).get("required"):
                self.found.append(f"{route}: parameter {key[1]} is required now")

    def _body(self, route: str, old: dict | None, new: dict | None) -> None:
        """Compares what a route takes as its body.

        :param route: Method and path, for the message.
        :param old: Request body of the release, None without one.
        :param new: Request body of the code, None without one.
        """
        if new and new.get("required") and not (old and old.get("required")):
            self.found.append(f"{route}: body is required now")
        if old:
            self._content(f"{route}: body", old, new or {}, SENT)

    def _answers(self, route: str, old: dict, new: dict) -> None:
        """Compares the answers of a route.

        New error codes are allowed, an app treats them like their class. Their body has to hold
        what ``default`` promised, and an error with a model of its own must not fall back to less.
        A new success code or redirect breaks: an app waits for the one it knows. ``206`` and
        ``304`` only come when it asks for them, and ``ANSWERED_BEFORE`` names the codes the
        release answered without saying so.

        :param route: Method and path, for the message.
        :param old: Answers of the release by status.
        :param new: Answers of the code by status.
        """
        for status, answer in old.items():
            if status in new:
                self._content(f"{route}: answer {status}", answer, new[status], RECEIVED)
            elif status[0] in "23":
                self.found.append(f"{route}: answer {status} removed")
            elif status != "default":
                self._content(f"{route}: answer {status}", answer, new.get("default", {}), RECEIVED)
        for status, answer in new.items():
            if status in old or status in ("206", "304", "default"):
                continue
            if status[0] in "23":
                if status not in ANSWERED_BEFORE.get(route, ()):
                    self.found.append(f"{route}: new answer {status}")
            elif "default" in old and answer.get("content"):
                where = f"{route}: answer {status}"
                self._content(where, old["default"], answer, RECEIVED, renamed=True)

    def _content(
        self, where: str, old: dict, new: dict, direction: str, *, renamed: bool = False
    ) -> None:
        """Compares bodies by their media type.

        :param where: Route and part, for the message.
        :param old: Object with ``content`` of the release.
        :param new: Object with ``content`` of the code.
        :param direction: ``SENT`` or ``RECEIVED``.
        :param renamed: Whether the model may have another name, its fields count all the same.
        """
        after = new.get("content", {})
        for media_type, entry in old.get("content", {}).items():
            if media_type not in after:
                self.found.append(f"{where}: {media_type} removed")
            else:
                pair = (entry.get("schema", {}), after[media_type].get("schema", {}))
                self._schema(where, *pair, direction, renamed=renamed)

    def _schema(
        self, where: str, old: dict, new: dict, direction: str, *, renamed: bool = False
    ) -> None:
        """Compares two schemas, following references.

        :param where: Place, for the message.
        :param old: Schema of the release.
        :param new: Schema of the code.
        :param direction: ``SENT`` or ``RECEIVED``.
        :param renamed: Whether the model may have another name.
        """
        before = self._variants(old, self.released)
        after = self._variants(new, self.current)
        # Every value of one side has to fit the other: sent ones the code, received ones the app
        givers, takers = (before, after) if direction == SENT else (after, before)
        for giver in givers:
            fits = [taker for taker in takers if _fits(giver[1], taker[1])]
            if not fits:
                self.found.append(f"{where}: type changed ({_names(before)} -> {_names(after)})")
                return
            # Several of a kind, e.g. two models: the same one, or the one with the same name
            same = [taker for taker in fits if taker == giver]
            named = [taker for taker in fits if taker[0] == giver[0]]
            taker = (same or named or fits)[0]
            pair = (giver, taker) if direction == SENT else (taker, giver)
            self._same_kind(where, *pair, direction, renamed=renamed)

    def _default(self, where: str, old: dict, new: dict) -> None:
        """Reports another default of an optional input: leaving it out would mean something else.

        A default of ``null`` is not in the schema, so a new one is a change as well.

        :param where: Place, for the message.
        :param old: Schema of the release.
        :param new: Schema of the code.
        """
        if old.get("default") != new.get("default"):
            before, after = (
                json.dumps(schema.get("default"), ensure_ascii=False) for schema in (old, new)
            )
            self.found.append(f"{where}: default {before} is {after} now")

    def _variants(self, schema: dict, document: dict) -> list[tuple[str | None, dict]]:
        """Lists the alternatives of a schema.

        :param schema: Schema, maybe a reference or ``anyOf``.
        :param document: Contract its references point into.
        :return: Name of the model (None without one) and the schema of every alternative.
        """
        if "$ref" in schema:
            name = schema["$ref"].rsplit("/", 1)[1]
            resolved = document["components"]["schemas"][name]
            if "anyOf" in resolved or "$ref" in resolved:
                return self._variants(resolved, document)
            return [(name, resolved)]
        if "anyOf" in schema:
            return [
                variant for entry in schema["anyOf"] for variant in self._variants(entry, document)
            ]
        return [(None, schema)]

    def _same_kind(
        self,
        where: str,
        old: tuple[str | None, dict],
        new: tuple[str | None, dict],
        direction: str,
        *,
        renamed: bool = False,
    ) -> None:
        """Compares two alternatives of the same type.

        :param where: Place, for the message.
        :param old: Name and schema of the release.
        :param new: Name and schema of the code.
        :param direction: ``SENT`` or ``RECEIVED``.
        :param renamed: Whether the model may have another name.
        """
        (old_name, before), (new_name, after) = old, new
        if old_name and old_name != new_name and not renamed:
            self.found.append(f"{where}: model {old_name} is {new_name or 'without a name'} now")
        if old_name and new_name:
            if (old_name, new_name, direction) in self.seen:
                return
            self.seen.add((old_name, new_name, direction))
            where = f"model {old_name} ({direction})"
        if direction == SENT:
            self._limits(where, before, after)
        else:
            self._values_received(where, before, after)
        self._object(where, before, after, direction)
        for keyword in ("items", "additionalProperties", "propertyNames"):
            if keyword in before or keyword in after:
                # Left out means anything goes
                pair = (before.get(keyword, True), after.get(keyword, True))
                self._inner(f"{where}: {keyword}", *pair, direction)

    def _inner(self, where: str, old: dict | bool, new: dict | bool, direction: str) -> None:
        """Compares the entries of a list or a map.

        :param where: Place, for the message.
        :param old: Schema of the release, or whether any entries are allowed.
        :param new: Schema of the code, or whether any entries are allowed.
        :param direction: ``SENT`` or ``RECEIVED``.
        """
        if old is False:
            return
        if new is not False:
            self._schema(where, {} if old is True else old, {} if new is True else new, direction)
        elif direction == SENT:
            self.found.append(f"{where} no longer allowed")

    def _values_received(self, where: str, old: dict, new: dict) -> None:
        """Reports fixed values of an answer that are gone.

        A new value is allowed, apps have to expect it. A missing one is reported, although an app
        could live without ever getting it: renaming a value looks just the same, and an app that
        waits for the old name breaks.

        :param where: Place, for the message.
        :param old: Schema of the release.
        :param new: Schema of the code.
        """
        before, after = _fixed_values(old), _fixed_values(new)
        if before is None:
            return
        if after is None:
            self.found.append(f"{where}: no fixed values any more")
            return
        for value in sorted(before - after, key=str):
            self.found.append(f"{where}: value {value} removed")

    def _limits(self, where: str, old: dict, new: dict) -> None:
        """Reports input that went through before and is refused now.

        :param where: Place, for the message.
        :param old: Schema of the release.
        :param new: Schema of the code.
        """
        before, after = _fixed_values(old), _fixed_values(new)
        if after is not None and before is None:
            self.found.append(f"{where}: takes only fixed values now")
        elif after is not None:
            for value in sorted(before - after, key=str):
                self.found.append(f"{where}: value {value} removed")
        for keywords, tighter in ((UPPER, min), (LOWER, max)):
            for keyword in keywords:
                limit = new.get(keyword)
                if limit is None or limit == old.get(keyword):
                    continue
                if keyword not in old or tighter(limit, old[keyword]) == limit:
                    self.found.append(
                        f"{where}: {keyword} {old.get(keyword, 'none')} is {limit} now"
                    )
        if "pattern" in new and new["pattern"] != old.get("pattern"):
            self.found.append(f"{where}: another pattern")

    def _object(self, where: str, old: dict, new: dict, direction: str) -> None:
        """Compares the fields of an object.

        :param where: Place, for the message.
        :param old: Schema of the release.
        :param new: Schema of the code.
        :param direction: ``SENT`` or ``RECEIVED``.
        """
        before, after = old.get("properties", {}), new.get("properties", {})
        old_required, new_required = set(old.get("required", [])), set(new.get("required", []))
        for field, schema in before.items():
            if field not in after:
                self.found.append(f"{where}: field {field} removed")
                continue
            if direction == SENT and field not in old_required:
                self._default(f"{where}: field {field}", schema, after[field])
            self._schema(f"{where}: field {field}", schema, after[field], direction)
        if direction == SENT:
            for field in sorted(new_required - old_required):
                self.found.append(f"{where}: field {field} is required now")
        else:
            for field in sorted((old_required - new_required) & set(after)):
                self.found.append(f"{where}: field {field} can be missing now")


def _fixed_values(schema: dict) -> set | None:
    """Lists the values of an enum.

    :param schema: Schema of a value.
    :return: Its fixed values, None when it takes any of its type.
    """
    if "const" in schema:
        return {schema["const"]}
    return set(schema["enum"]) if "enum" in schema else None


def _fits(giver: dict, taker: dict) -> bool:
    """Tells whether a value of one type can be read as the other type.

    :param giver: Schema the value comes from.
    :param taker: Schema that has to read it.
    :return: True for the same type and format, for an unknown taker and for a whole number where
        any number goes.
    """
    if not taker.get("type"):
        return True
    if (giver.get("type"), taker["type"]) == ("integer", "number"):
        return True
    kind = ("type", "format", "contentMediaType")
    return all(giver.get(keyword) == taker.get(keyword) for keyword in kind)


def _names(variants: list[tuple[str | None, dict]]) -> str:
    """Names the alternatives of a schema for a message.

    :param variants: Result of ``_variants``.
    :return: E.g. ``string/date | null``.
    """
    return " | ".join(
        name or "/".join(filter(None, (schema.get("type", "any"), schema.get("format"))))
        for name, schema in variants
    )
