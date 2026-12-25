# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the handling of short database outages (#142).

Covers the classification of database errors (``is_database_outage``), the 503 answer and the one
repeat of reading requests through the app, the 404 for a row deleted while a request ran, and the
connection options of ``tutti.db``.
"""

import contextlib
import logging
import uuid
from collections.abc import Iterator

import psycopg
import psycopg.errors
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
from sqlalchemy import insert, inspect
from sqlalchemy.exc import DBAPIError, IntegrityError, InternalError, OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import ObjectDeletedError, StaleDataError

from tests.factories import make_user
from tests.helpers import log_in
from tutti import db_outage
from tutti.auth.session import CurrentUser
from tutti.config import Settings
from tutti.db import CONNECTION_DEFAULTS, DbSession, connect_args, engine_url, get_db, make_engine
from tutti.db_outage import MESSAGE, NO_RETRY_PREFIXES, is_database_outage, is_deleted_meanwhile
from tutti.models import Membership, User

MARKER = "x-tutti-database-unavailable"


def outage_error() -> DBAPIError:
    """Builds the error of a connection that broke in the middle of a request.

    :return: An invalidated ``OperationalError``.
    """
    return OperationalError(
        "SELECT 1",
        {},
        psycopg.errors.ConnectionFailure("server closed"),
        connection_invalidated=True,
    )


class FlakyRoute:
    """Route body that raises a given error for its first calls and counts every call."""

    def __init__(self, error: Exception | None, failures: int) -> None:
        """Prepares the route.

        :param error: Error to raise, or ``None`` to never fail.
        :param failures: How many calls fail before the route succeeds.
        """
        self.error = error
        self.failures = failures
        self.calls = 0

    def __call__(self) -> dict[str, bool]:
        """Handles one request.

        :return: A marker when the call succeeds.
        :raises Exception: The configured error while failures are left.
        """
        self.calls += 1
        if self.error is not None and self.calls <= self.failures:
            raise self.error
        return {"ok": True}


@pytest.fixture(autouse=True)
def no_retry_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    """Removes the pause before the repeat of a reading request.

    :param monkeypatch: Pytest monkeypatch fixture.
    """
    monkeypatch.setattr(db_outage, "READ_RETRY_DELAY_SECONDS", 0)


def add_route(app: FastAPI, method: str, path: str, route: FlakyRoute) -> None:
    """Adds a test route to the app.

    :param app: App under test, reset by the fixture after the test.
    :param method: HTTP method.
    :param path: Route path.
    :param route: Route body.
    """
    app.add_api_route(path, route, methods=[method])


@pytest.mark.parametrize(
    "error",
    [
        outage_error(),
        OperationalError("SELECT 1", {}, psycopg.errors.ConnectionException("gone")),
        OperationalError("SELECT 1", {}, psycopg.errors.AdminShutdown("shutting down")),
        InternalError("INSERT", {}, psycopg.errors.ReadOnlySqlTransaction("read-only")),
    ],
    ids=["invalidated", "sqlstate-08", "sqlstate-57P01", "sqlstate-25006"],
)
def test_outage_errors_are_recognised(error: DBAPIError) -> None:
    """A broken connection, a shut-down server and a read-only database count as outage."""
    assert is_database_outage(error) is True


def test_other_errors_are_no_outage() -> None:
    """A constraint violation and a non-database error are no outage."""
    violation = IntegrityError("INSERT", {}, psycopg.errors.UniqueViolation("duplicate"))

    assert is_database_outage(violation) is False
    assert is_database_outage(ValueError("boom")) is False


def foreign_key_error(statement: str) -> IntegrityError:
    """Builds the error of a broken foreign key.

    :param statement: The statement Postgres refused.
    :return: The error.
    """
    return IntegrityError(statement, {}, psycopg.errors.ForeignKeyViolation("not present"))


def test_a_row_deleted_meanwhile_is_recognised() -> None:
    """A written row that needs a deleted one; not a row that others still name (#1181)."""
    unique = IntegrityError("INSERT", {}, psycopg.errors.UniqueViolation("duplicate"))

    assert is_deleted_meanwhile(foreign_key_error("INSERT INTO planning_notes"))
    assert is_deleted_meanwhile(foreign_key_error("UPDATE planning_tasks"))
    assert is_deleted_meanwhile(StaleDataError("0 were matched"))
    assert is_deleted_meanwhile(ObjectDeletedError(inspect(User())))
    assert not is_deleted_meanwhile(foreign_key_error("DELETE FROM planning_projects"))
    assert not is_deleted_meanwhile(unique)
    assert not is_deleted_meanwhile(ValueError("boom"))


@pytest.mark.parametrize("path", ["/_test/deleted", "/api/v1/_test/deleted"])
@pytest.mark.parametrize(
    "error",
    [
        foreign_key_error("INSERT"),
        StaleDataError("0 were matched"),
        ObjectDeletedError(inspect(User())),
    ],
    ids=["parent", "row", "read again"],
)
def test_a_row_deleted_meanwhile_answers_404(
    app: FastAPI,
    client: TestClient,
    db_session: Session,
    settings: Settings,
    path: str,
    error: Exception,
) -> None:
    """The answer is that of a row that was gone before, as a page or as JSON (#1181)."""
    log_in(client, make_user(db_session, "Max"), settings)
    add_route(app, "POST", path, FlakyRoute(error, failures=99))

    response = client.post(path)

    assert response.status_code == 404
    if path.startswith("/api/"):
        assert response.json()["detail"]["code"] == "not_found"
    else:
        assert "Diese Seite gibt es nicht." in response.text


def test_the_log_names_what_was_missing_without_values(
    app: FastAPI,
    client: TestClient,
    db_session: Session,
    settings: Settings,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A wrong id looks like a deleted row: the log names the constraint, never a value (#1181)."""
    user, missing = make_user(db_session, "Max"), uuid.uuid4()
    with pytest.raises(IntegrityError) as refused, db_session.begin_nested():
        db_session.execute(insert(Membership).values(user_id=user.id, group_id=missing))
    error = refused.value
    assert str(missing) in error.orig.diag.message_detail
    add_route(app, "POST", "/api/v1/_test/deleted", FlakyRoute(error, failures=99))

    with caplog.at_level(logging.DEBUG):
        response = client.post("/api/v1/_test/deleted")

    assert response.status_code == 404
    assert (
        "IntegrityError (SQLSTATE 23503, table memberships, "
        "constraint fk_memberships_group_id_groups)" in caplog.text
    )
    assert str(missing) not in caplog.text
    assert str(user.id) not in caplog.text


def test_get_is_repeated_once_and_then_succeeds(app: FastAPI, client: TestClient) -> None:
    """A reading request that hits an outage once is answered 200 after the repeat."""
    route = FlakyRoute(outage_error(), failures=1)
    add_route(app, "GET", "/_test/flaky", route)

    response = client.get("/_test/flaky")

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert route.calls == 2
    assert MARKER not in response.headers


def test_get_web_page_answers_503_after_two_failures(app: FastAPI, client: TestClient) -> None:
    """A web page that fails twice shows the error page with 503 and Retry-After."""
    route = FlakyRoute(outage_error(), failures=99)
    add_route(app, "GET", "/_test/down", route)

    response = client.get("/_test/down")

    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"
    assert MARKER not in response.headers
    assert "text/html" in response.headers["content-type"]
    assert MESSAGE in response.text
    assert route.calls == 2


def test_get_api_answers_503_json_after_two_failures(app: FastAPI, client: TestClient) -> None:
    """An API route that fails twice answers JSON with the message as detail."""
    route = FlakyRoute(outage_error(), failures=99)
    add_route(app, "GET", "/api/v1/_test/down", route)

    response = client.get("/api/v1/_test/down")

    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"
    assert MARKER not in response.headers
    assert response.json()["detail"]["message"] == MESSAGE
    assert route.calls == 2


def test_post_is_never_repeated(app: FastAPI, client: TestClient) -> None:
    """A writing request that hits an outage answers 503 and runs exactly once."""
    route = FlakyRoute(outage_error(), failures=99)
    add_route(app, "POST", "/api/v1/_test/write", route)

    response = client.post("/api/v1/_test/write")

    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"
    assert MARKER not in response.headers
    assert response.json()["detail"]["message"] == MESSAGE
    assert route.calls == 1


def test_database_error_without_outage_stays_a_500(app: FastAPI) -> None:
    """An IntegrityError is no outage: no repeat, no 503, the request ends with 500."""
    violation = IntegrityError("INSERT", {}, psycopg.errors.UniqueViolation("duplicate"))
    route = FlakyRoute(violation, failures=99)
    add_route(app, "GET", "/_test/conflict", route)

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/_test/conflict")

    assert response.status_code == 500
    assert "retry-after" not in response.headers
    assert MARKER not in response.headers
    assert route.calls == 1


@pytest.mark.parametrize(
    "plain", ["postgresql://u:p@db-rw:5432/tutti", "postgres://u:p@db-rw:5432/tutti"]
)
def test_plain_libpq_uris_get_the_psycopg_driver(plain: str) -> None:
    """The URI of an operator secret (CloudNativePG ``uri``) works without editing.

    :param plain: URI without a driver.
    """
    url = engine_url(plain)

    assert url.drivername == "postgresql+psycopg"
    assert (url.host, url.port, url.database, url.username) == ("db-rw", 5432, "tutti", "u")


def test_urls_with_a_driver_stay_as_they_are() -> None:
    """A URL that names its driver is not touched."""
    assert engine_url("postgresql+psycopg://u:p@db/tutti").drivername == "postgresql+psycopg"
    assert engine_url("sqlite://").drivername == "sqlite"


def test_make_engine_accepts_a_plain_uri() -> None:
    """The engine of a plain URI uses psycopg and keeps the options of the query."""
    engine = make_engine("postgresql://u:p@db/tutti?connect_timeout=10")

    assert engine.dialect.driver == "psycopg"
    assert engine.url.query["connect_timeout"] == "10"
    engine.dispose()


def test_connect_args_set_defaults_for_a_plain_url() -> None:
    """A URL without options gets every default."""
    assert connect_args("postgresql+psycopg://u:p@db/tutti") == CONNECTION_DEFAULTS


def test_connect_args_keep_what_the_url_sets() -> None:
    """A key in the URL query is left to the URL and not added again."""
    args = connect_args("postgresql+psycopg://u:p@db/tutti?connect_timeout=10")

    assert "connect_timeout" not in args
    assert args["keepalives"] == CONNECTION_DEFAULTS["keepalives"]


def test_connect_args_include_tcp_user_timeout_by_default() -> None:
    """A plain URL gets ``tcp_user_timeout``, so a query to a vanished server ends in time."""
    args = connect_args("postgresql+psycopg://u:p@db/tutti")

    assert args["tcp_user_timeout"] == 30000


def test_protocol_violation_is_no_outage() -> None:
    """SQLSTATE 08P01 is in class 08 but a bug that a repeat would hit again: no outage."""
    orig = psycopg.errors.ProtocolViolation("bad message")
    assert orig.sqlstate == "08P01"

    assert is_database_outage(OperationalError("SELECT 1", {}, orig)) is False


def test_operational_error_without_sqlstate_and_statement_is_an_outage() -> None:
    """psycopg fails to connect without SQLSTATE and without statement: that is an outage."""
    error = OperationalError(None, None, psycopg.OperationalError("connection refused"))

    assert is_database_outage(error) is True


def test_operational_error_without_sqlstate_but_with_statement_is_no_outage() -> None:
    """psycopg's own check of a statement (e.g. parameter count) is an error, not an outage."""
    error = DBAPIError.instance(
        "SELECT 1", {}, psycopg.OperationalError("number of parameters must match"), DBAPIError
    )

    assert is_database_outage(error) is False


def test_head_is_repeated_once(app: FastAPI, client: TestClient) -> None:
    """A HEAD request that hits an outage once is answered 200 after the repeat."""
    route = FlakyRoute(outage_error(), failures=1)
    app.add_api_route("/_test/head", route, methods=["HEAD"])

    response = client.head("/_test/head")

    assert response.status_code == 200
    assert route.calls == 2
    assert MARKER not in response.headers


def test_health_path_is_never_repeated_and_answers_json(app: FastAPI, client: TestClient) -> None:
    """A reading route below ``/health`` answers 503 JSON after one attempt, no repeat."""
    route = FlakyRoute(outage_error(), failures=99)
    add_route(app, "GET", "/health/test-outage", route)

    response = client.get("/health/test-outage")

    assert response.status_code == 503
    assert response.json()["detail"]["message"] == MESSAGE
    assert response.headers["retry-after"] == "5"
    assert MARKER not in response.headers
    assert route.calls == 1


def test_no_retry_prefixes_cover_login_callback_and_health() -> None:
    """The one-time login code and the health checks are on the list of never repeated paths."""
    assert "/auth/callback" in NO_RETRY_PREFIXES
    assert "/health" in NO_RETRY_PREFIXES


def test_stream_failing_after_the_start_is_not_repeated(app: FastAPI) -> None:
    """An outage while a streamed answer is running must not start a second attempt."""
    calls = 0

    def stream() -> StreamingResponse:
        """Streams one chunk, then breaks like a connection that dies mid-answer."""
        nonlocal calls
        calls += 1

        def chunks() -> Iterator[bytes]:
            """Yields one chunk and raises the outage."""
            yield b"first"
            raise outage_error()

        return StreamingResponse(chunks())

    app.add_api_route("/_test/stream", stream, methods=["GET"])

    # the broken stream may surface in the client
    with TestClient(app, raise_server_exceptions=False) as client, contextlib.suppress(Exception):
        client.get("/_test/stream")

    assert calls == 1


@pytest.fixture
def detaching_db(app: FastAPI, db_session: Session) -> None:
    """Makes ``get_db`` end a request like production: objects expired, session emptied.

    The test session must live on for the test transaction, so it is not closed; expiring and
    expunging every object has the same effect on objects that a template touches afterwards.

    :param app: App under test, its overrides are reset after the test.
    :param db_session: Session of the test transaction.
    """

    def detach() -> Iterator[Session]:
        """Yields the test session and detaches everything once the route is done."""
        try:
            yield db_session
        finally:
            db_session.expire_all()
            db_session.expunge_all()

    app.dependency_overrides[get_db] = detach


def add_commit_route(app: FastAPI, method: str, path: str, calls: list[str]) -> None:
    """Adds a route for a signed-in user whose commit hits an outage.

    :param app: App under test.
    :param method: HTTP method.
    :param path: Route path.
    :param calls: List that receives one entry per call.
    """

    def route(user: CurrentUser, db: DbSession) -> dict[str, bool]:
        """Changes the user and fails at the commit with an outage error."""
        calls.append(path)
        user.display_name = "Changed"
        db.flush()
        raise outage_error()

    app.add_api_route(path, route, methods=[method])


@pytest.mark.usefixtures("detaching_db")
def test_signed_in_get_with_detached_session_answers_503_page(
    app: FastAPI, client: TestClient, db_session: Session, settings: Settings
) -> None:
    """The error page of a signed-in user renders with 503 although the user is detached."""
    user = make_user(db_session, "Max", is_admin=True)
    log_in(client, user, settings)
    calls: list[str] = []
    add_commit_route(app, "GET", "/_test/commit", calls)

    response = client.get("/_test/commit")

    assert response.status_code == 503
    assert "text/html" in response.headers["content-type"]
    assert MESSAGE in response.text
    assert MARKER not in response.headers
    assert len(calls) == 2


@pytest.mark.usefixtures("detaching_db")
def test_signed_in_post_with_detached_session_answers_503_page(
    app: FastAPI, client: TestClient, db_session: Session, settings: Settings
) -> None:
    """A signed-in POST that hits an outage answers 503 once, as a page, without repeat."""
    user = make_user(db_session, "Max", is_admin=True)
    log_in(client, user, settings)
    calls: list[str] = []
    add_commit_route(app, "POST", "/_test/commit-post", calls)

    response = client.post("/_test/commit-post")

    assert response.status_code == 503
    assert "text/html" in response.headers["content-type"]
    assert MESSAGE in response.text
    assert len(calls) == 1


@pytest.mark.usefixtures("detaching_db")
def test_signed_in_post_not_found_after_a_rollback_answers_404_page(
    app: FastAPI, client: TestClient, db_session: Session, settings: Settings
) -> None:
    """A page that rolls back and then answers 404 shows it, not an error (#1200)."""
    user = make_user(db_session, "Max", is_admin=True)
    log_in(client, user, settings)

    def route(user: CurrentUser, db: DbSession) -> None:
        """Finds nothing to change.

        :param user: The signed-in user.
        :param db: Database session of the request.
        :raises HTTPException: Always 404.
        """
        db.rollback()
        raise HTTPException(404)

    app.add_api_route("/_test/gone-post", route, methods=["POST"])

    response = client.post("/_test/gone-post")

    assert response.status_code == 404
    assert "text/html" in response.headers["content-type"]


def test_warning_log_has_no_statement_parameters(
    app: FastAPI, client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """The warning names the error class but never the parameters of the statement."""
    error = OperationalError(
        "SELECT * FROM users WHERE email = %(email)s",
        {"email": "someone@example.org"},
        psycopg.errors.ConnectionFailure("server closed"),
        connection_invalidated=True,
    )
    add_route(app, "POST", "/api/v1/_test/log", FlakyRoute(error, failures=99))

    with caplog.at_level(logging.DEBUG):
        response = client.post("/api/v1/_test/log")

    assert response.status_code == 503
    assert "ConnectionFailure" in caplog.text
    assert "someone@example.org" not in caplog.text


def test_outage_logs_mask_the_token_of_a_calendar_link(
    app: FastAPI, client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """Repeat and warning of a failed feed fetch show ``***`` in place of the token (#604)."""
    add_route(app, "GET", "/_test/calendar/SecretToken123.ics", FlakyRoute(outage_error(), 99))

    with caplog.at_level(logging.DEBUG):
        response = client.get("/_test/calendar/SecretToken123.ics")

    assert response.status_code == 503
    assert "Repeating GET /_test/calendar/***.ics" in caplog.text
    assert "Database unavailable during GET /_test/calendar/***.ics" in caplog.text
    # The test client (httpx) logs the URL it asked for itself; only the logs of the app count
    app_lines = [r.getMessage() for r in caplog.records if r.name.startswith("tutti")]
    assert app_lines
    assert not [line for line in app_lines if "SecretToken123" in line]
