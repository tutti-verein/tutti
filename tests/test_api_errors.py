# SPDX-License-Identifier: AGPL-3.0-or-later
"""Every failed request below /api/ answers in the one shape of ``ErrorOut`` (#1111)."""

import ast
import asyncio
import json
import re
import uuid
from http import HTTPStatus
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException, Request, status
from fastapi.testclient import TestClient
from sqlalchemy import Connection, event
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import make_group, make_score_set, make_user
from tests.helpers import log_in
from tutti.api.errors import ANY_LINE, ApiError, ErrorOut, error_body, refusal
from tutti.api.schema import SCHEMA_FILE
from tutti.auth.session import CurrentUser
from tutti.config import Settings
from tutti.error_codes import CONFLICT_CODES, coded
from tutti.errors import render_crash
from tutti.models import Group, Role

SOURCE = Path(__file__).resolve().parents[1] / "src" / "tutti"
DOCS = Path(__file__).resolve().parents[1] / "docs"
BASE = "/api/v1/g/beispiel"


@pytest.fixture
def group(db_session: Session) -> Group:
    return make_group(db_session, "beispiel")


@pytest.fixture
def headers(app: FastAPI, settings: Settings, db_session: Session, group: Group) -> dict[str, str]:
    """Token of a member who may write in the score archive."""
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    api_member(db_session, group, Role.EDITOR)
    return bearer(idp.token())


def detail_of(response, code: str) -> dict:
    """Checks the shape of an error and its code, and gives the detail.

    :param response: Answer of the test client.
    :param code: Expected code.
    :return: ``detail``.
    """
    ErrorOut.model_validate(response.json())
    assert response.json()["detail"]["code"] == code, response.text
    return response.json()["detail"]


def test_errors_of_the_framework_have_the_shape(
    client: TestClient, headers: dict[str, str]
) -> None:
    """Unknown path, wrong method, no token, no object: a code and a German text each."""
    assert detail_of(client.get("/api/v1/nirgends"), "not_found")["message"].startswith("Das gibt")
    detail_of(client.delete("/api/v1/me", headers=headers), "method_not_allowed")
    assert "Anmeldung" in detail_of(client.get("/api/v1/me"), "unauthorized")["message"]
    missing = client.get(f"{BASE}/scores/{uuid.uuid4()}", headers=headers)
    assert detail_of(missing, "not_found")["errors"] == []


@pytest.mark.parametrize("language", ["de", "en"])
def test_default_texts_are_in_the_language_of_the_request(
    app: FastAPI, client: TestClient, headers: dict[str, str], language: str
) -> None:
    """Whatever the framework says itself never reaches the user in its own words (#1065)."""
    statuses = [400, 401, 403, 404, 405, 409, 410, 413, 415, 416, 422, 429, 500, 502, 503, 504]

    def refuse(number: int) -> None:
        """Refuses without a word of its own.

        :param number: Status of the answer.
        :raises HTTPException: Always.
        """
        raise HTTPException(number)

    app.router.add_api_route("/api/v1/absage/{number}", refuse)
    app.router.add_api_route("/absage/{number}", refuse)
    chosen = {"Accept-Language": language}
    for number in statuses:
        phrase = HTTPStatus(number).phrase
        detail = client.get(f"/api/v1/absage/{number}", headers=chosen).json()["detail"]
        page = client.get(f"/absage/{number}", headers=chosen).text
        assert detail["message"] and detail["message"] != phrase
        assert phrase not in page, number
    client.headers.update(chosen)
    forbidden = client.get("/api/v1/absage/403").json()["detail"]["message"]
    expected = {"de": "Dafür fehlt dir die Berechtigung.", "en": "You do not have permission"}
    assert forbidden.startswith(expected[language])


def form_route(app: FastAPI) -> None:
    """Adds a page and a route of the API that read the same form.

    :param app: App under test.
    """

    async def read(request: Request) -> None:
        """Reads the form with a small limit for the parts, so the test needs no megabytes."""
        await request.form(max_files=2, max_fields=2, max_part_size=1024)

    app.router.add_api_route("/api/v1/formular", read, methods=["POST"])
    app.router.add_api_route("/formular", read, methods=["POST"])


@pytest.mark.parametrize(
    ("sent", "german", "english"),
    [
        ({"files": {"text": (None, "x" * 2048)}}, "zu viel Text", "too much text"),
        ({"data": {"text": "x" * 2048}}, "zu viel Text", "too much text"),
        ({"files": [("a", ("a.txt", b"x"))] * 3}, "zu viele", "too many"),
        ({"data": {"a": "1", "b": "2", "c": "3"}}, "zu viele", "too many"),
        (
            {"content": b"x", "headers": {"Content-Type": "multipart/form-data"}},
            "nicht lesen",
            "could not read",
        ),
    ],
    ids=["long part", "long field", "many files", "many fields", "no boundary"],
)
def test_a_form_the_framework_refuses_is_explained(
    app: FastAPI,
    client: TestClient,
    settings: Settings,
    db_session: Session,
    sent: dict,
    german: str,
    english: str,
) -> None:
    """The limits of a form come from the framework, in English and in technical words (#1065)."""
    form_route(app)
    log_in(client, make_user(db_session, "Ada Beispiel"), settings)
    for language, words in (("de", german), ("en", english)):
        chosen = {**sent.get("headers", {}), "Accept-Language": language}
        rest = {key: value for key, value in sent.items() if key != "headers"}
        answer = client.post("/api/v1/formular", headers=chosen, **rest)
        page = client.post("/formular", headers=chosen, **rest)
        assert (answer.status_code, page.status_code) == (400, 400), page.text
        assert words in detail_of(answer, "bad_request")["message"]
        assert words in page.text


def test_a_body_the_framework_cannot_decode_is_explained(
    client: TestClient, headers: dict[str, str]
) -> None:
    """Text that is no UTF-8 inside JSON; also tells when FastAPI changes its wording."""
    answer = client.post(
        f"{BASE}/scores",
        content=b'{"title": "\xff"}',
        headers={**headers, "Content-Type": "application/json"},
    )
    assert answer.status_code == 400
    assert "nicht lesen" in detail_of(answer, "bad_request")["message"]


def test_refused_fields_are_named(client: TestClient, headers: dict[str, str]) -> None:
    """The check of the input names field and parameter without the place FastAPI puts first."""
    body = client.post(f"{BASE}/scores", json={"tempo_bpm": "schnell"}, headers=headers)
    assert body.status_code == 422
    assert {e["field"] for e in detail_of(body, "invalid")["errors"]} == {"tempo_bpm"}
    query = client.get(f"{BASE}/scores", params={"page": "x"}, headers=headers)
    assert [e["field"] for e in detail_of(query, "invalid")["errors"]] == ["page"]


def test_a_field_of_a_body_that_may_be_left_out_is_named(
    client: TestClient, headers: dict[str, str]
) -> None:
    """The refusal of a service names its field also when the route takes the body or nothing."""
    answer = client.post(
        "/api/v1/me/calendar", json={"kinds": ["organisation.tasks"] * 101}, headers=headers
    )
    assert answer.status_code == 422
    assert [e["field"] for e in detail_of(answer, "invalid")["errors"]] == ["kinds"]


def test_a_conflict_of_a_service_has_its_code(
    client: TestClient, headers: dict[str, str], db_session: Session, group: Group
) -> None:
    """A taken archive number is ``already_exists``, not only some 409."""
    make_score_set(db_session, group, "Marsch").archive_number = "7"
    db_session.commit()
    taken = client.post(
        f"{BASE}/scores", json={"title": "Polka", "archive_number": "7"}, headers=headers
    )
    assert taken.status_code == 409
    assert "Archivnummer" in detail_of(taken, "already_exists")["message"]


def test_a_crash_has_the_shape(app: FastAPI, headers: dict[str, str]) -> None:
    """A bug answers JSON as well, without a word about the exception."""

    @app.get("/api/v1/kaputt")
    def broken() -> None:
        raise RuntimeError("innen")

    with TestClient(app, raise_server_exceptions=False) as quiet:
        answer = quiet.get("/api/v1/kaputt")
        english = quiet.get(
            "/api/v1/kaputt", headers={"Accept-Language": "en", "X-Request-ID": "abc-12345"}
        )
    assert answer.status_code == 500 and "innen" not in answer.text
    detail_of(answer, "server_error")
    assert answer.headers["Content-Language"] == "de" and answer.headers["X-Request-ID"]
    assert detail_of(english, "server_error")["message"] != answer.json()["detail"]["message"]
    assert english.headers["Content-Language"] == "en"
    assert english.headers["X-Request-ID"] == "abc-12345"


@pytest.mark.parametrize(
    ("language", "words"), [("de", "Fehler aufgetreten"), ("en", "went wrong")]
)
def test_a_crash_of_a_page_shows_the_error_page(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    db_connection: Connection,
    language: str,
    words: str,
) -> None:
    """In the language of the request, with the usual headers and without the database."""
    user = make_user(db_session, "Ada Beispiel")
    asked: list[str] = []

    @app.get("/kaputt")
    def broken(user: CurrentUser) -> None:
        """Crashes after the user is known; from here on nobody asks the database."""
        event.listen(db_connection, "before_cursor_execute", lambda *args: asked.append(args[2]))
        raise RuntimeError("innen")

    with TestClient(app, raise_server_exceptions=False) as quiet:
        log_in(quiet, user, settings)
        answer = quiet.get("/kaputt", headers={"Accept-Language": language})

    assert answer.status_code == 500
    assert words in answer.text and "data-nw-reason" in answer.text
    assert f'<html lang="{language}"' in answer.text
    assert "innen" not in answer.text and "Ada Beispiel" not in answer.text
    assert [query for query in asked if "SELECT" in query] == []
    assert "default-src 'self'" in answer.headers["Content-Security-Policy"]
    assert answer.headers["X-Content-Type-Options"] == "nosniff"
    assert answer.headers["Cache-Control"] == "no-cache"
    assert answer.headers["X-Request-ID"] and answer.headers["Content-Language"] == language


def test_a_crash_before_the_session_still_answers(app: FastAPI) -> None:
    """The error page needs the session; without it a plain text is better than nothing."""
    request = Request({"type": "http", "method": "GET", "path": "/", "headers": [], "app": app})
    answer = asyncio.run(render_crash(request, RuntimeError("innen")))
    assert answer.status_code == 500 and b"innen" not in answer.body


def test_refusal_takes_code_and_field_of_the_service() -> None:
    """A code of a conflict turns the 422 of a helper into the 409 it is."""
    error = coded(ValueError("Den Namen gibt es schon."), "already_exists")
    error.field = "name"  # type: ignore[attr-defined]
    raised = refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error, limit=3)
    assert raised.status_code == 409
    assert raised.detail == {
        "limit": 3,
        "code": "already_exists",
        "message": "Den Namen gibt es schon.",
        "errors": [{"field": "name", "message": "Den Namen gibt es schon."}],
    }
    assert refusal(422, ValueError("Zu lang.")).detail["code"] == "invalid"


def test_fields_only_the_web_form_has_are_left_out() -> None:
    """An app never gets the name of a field its request does not have."""
    detail = ApiError(422, "invalid", "Nein", fields=[("a.0.b", "x"), ("web", "y")]).detail
    body = error_body(422, detail, {"a": "a"})
    assert [entry["field"] for entry in body["detail"]["errors"]] == ["a.0.b"]


def test_a_body_that_is_a_list_names_the_place_of_the_line() -> None:
    """``1.url`` stays where a line has that field; anything else is left out as before."""
    given = ["1.url", "1.starts_at", "1.url.x", "1.web", "url", "1", "1.2.url", "x.url"]
    detail = ApiError(422, "invalid", "Nein", fields=[(name, "x") for name in given]).detail
    lines = {f"{ANY_LINE}url": "url", f"{ANY_LINE}starts_at": "start_time"}

    body = error_body(422, detail, lines)
    no_list = error_body(422, detail, {"url": "url"})

    names = [entry["field"] for entry in body["detail"]["errors"]]
    assert names == ["1.url", "1.start_time", "1.url.x"]
    assert [entry["field"] for entry in no_list["detail"]["errors"]] == ["url"]


def test_every_route_describes_its_errors() -> None:
    """The schema promises ``ErrorOut`` on every operation and nothing of FastAPI's own model."""
    schema = json.loads(SCHEMA_FILE.read_text())
    assert "HTTPValidationError" not in schema["components"]["schemas"]
    for path, operations in schema["paths"].items():
        for method, operation in operations.items():
            answer = operation["responses"]["default"]["content"]["application/json"]["schema"]
            assert answer["$ref"].endswith("/ErrorOut"), (method, path)


# Shared functions that only pages call; their answer is a text
WEB_ONLY = {
    "admin/group_routes.py": {"check_removable"},
    "loans/routes.py": {"_open_loan"},
    "modules/importer/routes.py": {"finished_job"},
    "quotas/guard.py": {"web_error"},
}


def bare_conflicts(tree: ast.AST) -> list[int]:
    """Finds the 409 raised without a code.

    :param tree: Part of a module.
    :return: The lines.
    """
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == HTTPException.__name__:
            given = ast.unparse(node)
            if re.search(r"\b409\b|_400_|\(400\b", given) or "HTTP_409" in given:
                found.append(node.lineno)
    return found


def test_every_conflict_names_a_code() -> None:
    """No route of the API answers a 409 with a bare text, nor a function web and API share."""
    bare = []
    for path in SOURCE.rglob("*.py"):
        relative = path.relative_to(SOURCE).as_posix()
        parts: list[ast.AST] = [ast.parse(path.read_text())]
        if not (relative.startswith("api/") or path.name.endswith("api.py")):
            # The routes of the web may answer with a text, the functions next to them not
            parts = [
                node
                for node in ast.iter_child_nodes(parts[0])
                if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
                and not node.decorator_list
                and node.name not in WEB_ONLY.get(relative, set())
            ]
        bare.extend(f"{relative}:{line}" for part in parts for line in bare_conflicts(part))
    assert not bare, "use ApiError or refusal with a code"


def codes_in_the_source() -> set[str]:
    """Collects the codes given to ``ApiError``, ``coded`` and ``api_code``.

    :return: The codes.
    """
    found: set[str] = set()
    for path in SOURCE.rglob("*.py"):
        text = path.read_text()
        found.update(re.findall(r'api_code(?:: str)? ?= ?"(\w+)"', text))
        for node in ast.walk(ast.parse(text)):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", "")
            if name in ("ApiError", "coded") and len(node.args) > 1:
                code = node.args[1]
                if isinstance(code, ast.Constant):
                    found.add(code.value)
    return found


@pytest.mark.parametrize("readme", ["api/README.md", "en/api/README.md"])
def test_the_documentation_lists_every_code(readme: str) -> None:
    """An app developer finds each code with its meaning."""
    text = (DOCS / readme).read_text()
    missing = {code for code in codes_in_the_source() | CONFLICT_CODES if f"`{code}`" not in text}
    assert not missing
