# SPDX-License-Identifier: AGPL-3.0-or-later
"""Every address the load test calls has to be a route of the app (#1109).

Locust runs only by hand and counts some refusals as expected answers, so a renamed route or a
typo would go unnoticed. The scenarios are read, not run: every literal address and every name in
the statistics is compared with the routes. What a page delivers (links, tokens) is left out.
For the API the query parameters are compared with its description too: the server ignores one it
does not know, so the scenario would load something else than it says (#1275).
"""

import ast
import json
import re
from collections.abc import Iterator
from itertools import product
from pathlib import Path

from fastapi import FastAPI

from tests.helpers import iter_routes

ROOT = Path(__file__).resolve().parent.parent
LOCUSTFILE = ROOT / "loadtest" / "locustfile.py"
SCHEMA_FILE = ROOT / "docs" / "api" / "openapi-v1.json"
# Stands for a part of an address that is known only while the scenario runs
UNKNOWN = "\0"
METHODS = {"get": "GET", "post": "POST", "put": "PUT", "patch": "PATCH", "delete": "DELETE"}
# Helpers of the scenarios that only read
READERS = {"page": "GET", "sync_pages": "GET"}


def variables(function: ast.AST) -> dict[str, list[ast.expr]]:
    """Collects what the names of a function may stand for.

    :param function: The function.
    :return: Expressions by name, from assignments and from loops over a literal tuple.
    """
    found: dict[str, list[ast.expr]] = {}

    def note(target: ast.expr, value: ast.expr) -> None:
        """Notes one value of a name or of each name of a tuple.

        :param target: Left side.
        :param value: Right side.
        """
        if isinstance(target, ast.Name):
            found.setdefault(target.id, []).append(value)
        elif isinstance(target, ast.Tuple) and isinstance(value, ast.Tuple):
            for each, part in zip(target.elts, value.elts, strict=True):
                note(each, part)

    for node in ast.walk(function):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                note(target, node.value)
        elif isinstance(node, ast.For) and isinstance(node.iter, ast.Tuple | ast.List):
            for item in node.iter.elts:
                note(node.target, item)
    return found


def texts(expression: ast.expr, known: dict[str, list[ast.expr]]) -> set[str]:
    """Works out the texts an expression may have.

    :param expression: The expression.
    :param known: What the names in it may stand for.
    :return: The texts, with ``UNKNOWN`` for the parts nobody can tell.
    """
    match expression:
        case ast.Constant(value=str(text)):
            return {text}
        case ast.JoinedStr(values=parts):
            return {"".join(each) for each in product(*(texts(part, known) for part in parts))}
        case ast.FormattedValue(value=value):
            return texts(value, known)
        case ast.BinOp(left=left, op=ast.Add(), right=right):
            return {a + b for a, b in product(texts(left, known), texts(right, known))}
        case ast.IfExp(body=body, orelse=other):
            return texts(body, known) | texts(other, known)
        case ast.Name(id=name) if name in known:
            rest = {key: values for key, values in known.items() if key != name}
            return set().union(*(texts(value, rest) for value in known[name]))
    return {UNKNOWN}


def calls(tree: ast.Module) -> Iterator[tuple[int, str | None, str]]:
    """Reads the addresses and the names in the statistics from the scenarios.

    :param tree: The scenarios.
    :return: Line, method (``None`` when it is not known) and address of each of them.
    """
    functions = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)]
    for function in functions:
        known = variables(function)
        for call in ast.walk(function):
            if not isinstance(call, ast.Call):
                continue
            called = getattr(call.func, "attr", getattr(call.func, "id", ""))
            method = METHODS.get(called) or READERS.get(called)
            given = [*call.args, *(word.value for word in call.keywords if word.arg == "name")]
            for text in {text for each in given for text in texts(each, known)}:
                verb, _, rest = text.partition(" ")
                address = rest if verb in METHODS.values() else text
                address = re.split(r"[? ]", address)[0]
                # Names write the unknown part as [slug]
                address = re.sub(r"\[[a-z_]+\]", UNKNOWN, address)
                if address.startswith(("/g/", "/api/", "/calendar/", "/auth/")):
                    yield call.lineno, method, address


def names(expression: ast.expr, known: dict[str, list[ast.expr]]) -> set[str]:
    """Reads the names of the query parameters from the ``params`` of a call.

    :param expression: The dictionary or the list of pairs.
    :param known: What the names in it may stand for.
    :return: The names written as text, others are left out.
    """
    match expression:
        case ast.Dict(keys=keys):
            return {key.value for key in keys if isinstance(key, ast.Constant)}
        case ast.List():
            pairs = [node for node in ast.walk(expression) if isinstance(node, ast.Tuple)]
            firsts = [pair.elts[0] for pair in pairs if pair.elts]
            return {first.value for first in firsts if isinstance(first, ast.Constant)}
        case ast.IfExp(body=body, orelse=other):
            return names(body, known) | names(other, known)
        case ast.Name(id=name) if name in known:
            rest = {key: values for key, values in known.items() if key != name}
            return set().union(*(names(value, rest) for value in known[name]))
    return set()


def api_queries(tree: ast.Module) -> Iterator[tuple[int, str | None, str, str]]:
    """Reads the query parameters the scenarios send to the API.

    :param tree: The scenarios.
    :return: Line, method (``None`` when it is not known), address and name of each of them.
    """
    functions = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)]
    for function in functions:
        known = variables(function)
        for call in ast.walk(function):
            if not isinstance(call, ast.Call):
                continue
            called = getattr(call.func, "attr", getattr(call.func, "id", ""))
            given = [word.value for word in call.keywords if word.arg == "params"]
            apart = {name for each in given for name in names(each, known)}
            for text in {text for each in call.args for text in texts(each, known)}:
                address, _, query = text.partition("?")
                if not address.startswith("/api/v1/"):
                    continue
                inside = {part.partition("=")[0] for part in query.split("&") if part}
                for name in sorted(apart | inside):
                    if UNKNOWN not in name:
                        yield call.lineno, METHODS.get(called) or READERS.get(called), address, name


def fits(address: str, route: str) -> bool:
    """Tells whether an address belongs to a route.

    A fixed part may stand for a parameter such as ``{kind}``, but never for an id: a route that
    was renamed would otherwise pass as an unknown object.

    :param address: Address with ``UNKNOWN`` parts.
    :param route: Path of the route.
    :return: Whether they fit.
    """
    ours, theirs = address.split("/"), route.split("/")
    if len(ours) != len(theirs):
        return False
    for mine, its in zip(ours, theirs, strict=True):
        parameter = re.search(r"\{(\w+)", its)
        if parameter is None:
            same = mine == its or UNKNOWN in mine
        else:
            shape = re.sub(r"\\\{.*?\\\}", ".+", re.escape(its))
            free = UNKNOWN in mine or not parameter[1].endswith("id")
            same = free and re.fullmatch(shape, mine, re.DOTALL) is not None
        if not same:
            return False
    return True


def unknown_calls(source: str, routes: set[tuple[str, str]]) -> list[str]:
    """Lists the calls that no route answers.

    :param source: Source of the scenarios.
    :param routes: Method and path of each route.
    :return: Line, method and address of each, sorted.
    """
    return [
        f"{line}: {method or ''} {address.replace(UNKNOWN, '…')}"
        for line, method, address in sorted(set(calls(ast.parse(source))), key=str)
        if not any(method in (None, verb) and fits(address, path) for verb, path in routes)
    ]


def unknown_queries(source: str, parameters: dict[tuple[str, str], set[str]]) -> list[str]:
    """Lists the query parameters that no route of the API takes at the addresses of the call.

    A call in a loop may have several addresses, each with its own parameters. Which belong together
    is not known here, so one address that takes the parameter is enough.

    :param source: Source of the scenarios.
    :param parameters: Names of the query parameters by method and path of the route.
    :return: Line and parameter of each, sorted.
    """
    sent = set(api_queries(ast.parse(source)))
    taken = {
        (line, name)
        for line, method, address, name in sent
        for (verb, path), known in parameters.items()
        if method in (None, verb) and name in known and fits(address, path)
    }
    wrong = {(line, name) for line, _method, _address, name in sent} - taken
    return [f"{line}: {name}" for line, name in sorted(wrong)]


def test_the_scenarios_call_only_routes_of_the_app(app: FastAPI) -> None:
    """A renamed route or a typo fails here and not only in the statistics of a load test."""
    routes = {
        (method, route.path)
        for route in iter_routes(app.router)
        for method in getattr(route, "methods", None) or ()
    }
    source = LOCUSTFILE.read_text()

    assert len(set(calls(ast.parse(source)))) > 200
    assert unknown_calls(source, routes) == []


def test_the_scenarios_send_only_parameters_of_the_api() -> None:
    """A renamed filter would be ignored, and the scenario would load the whole list instead."""
    paths = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))["paths"]
    parameters = {
        (verb.upper(), path): {
            each["name"] for each in operation.get("parameters", []) if each["in"] == "query"
        }
        for path, operations in paths.items()
        for verb, operation in operations.items()
    }
    source = LOCUSTFILE.read_text(encoding="utf-8")

    assert len(set(api_queries(ast.parse(source)))) > 20
    assert unknown_queries(source, parameters) == []


def test_a_wrong_parameter_is_found() -> None:
    """Both in the address and in ``params``, also as pairs and behind a variable."""
    source = """
def task(self):
    base = "/api/v1/g/x/people"
    self.client.get(f"{base}?area_id=1&area=2", name="/api/v1/g/[slug]/people?typo")
    self.client.get(base, params={"area_id": 1, "status": 2})
    pairs = [("area_id", 1), *(("person", each) for each in self.people)]
    self.client.get(base, params=pairs if self.people else {})
    self.client.post(base, params={"area_id": 1})
"""
    parameters = {("GET", "/api/v1/g/{slug}/people"): {"area_id"}}

    assert unknown_queries(source, parameters) == [
        "4: area",
        "5: status",
        "7: person",
        "8: area_id",
    ]


def test_a_wrong_address_is_found() -> None:
    """Both in the address and in the name, also with the wrong method and behind a variable."""
    source = """
def task(self):
    base = f"/api/v1/g/{self.slug}/register"
    self.client.get(f"{base}/people", name="/api/v1/g/[slug]/register/people")
    self.client.post(f"{base}/people", name="/api/v1/g/[slug]/register/people")
    for part in ("people", "persons"):
        self.client.get(f"{base}/{part}", name="x")
    self.client.get(f"{base}/people/bulk", name="POST /g/[slug]/gone (dry run)")
"""
    routes = {
        ("GET", "/api/v1/g/{slug}/register/people"),
        ("GET", "/api/v1/g/{slug}/register/people/{person_id}"),
    }

    assert unknown_calls(source, routes) == [
        "5: POST /api/v1/g/…/register/people",
        "7: GET /api/v1/g/…/register/persons",
        "8: GET /api/v1/g/…/register/people/bulk",
        "8: GET /g/…/gone",
    ]


def test_the_mixed_scenario_starts_every_kind_of_user() -> None:
    """A kind of user that ``run.sh`` leaves out would never run, without any message."""
    script = (LOCUSTFILE.parent / "run.sh").read_text(encoding="utf-8")
    started = {
        name: set(classes.split())
        for name, classes in re.findall(r"^  (\w+)\) classes=\"([^\"]*)\" ;;$", script, re.M)
    }
    weighted = {
        node.name
        for node in ast.parse(LOCUSTFILE.read_text(encoding="utf-8")).body
        if isinstance(node, ast.ClassDef)
        and any(
            isinstance(line, ast.Assign) and ast.unparse(line.targets[0]) == "weight"
            for line in node.body
        )
    }
    assert started["mixed"] == weighted - started["login"]
