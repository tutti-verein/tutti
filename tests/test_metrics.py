# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the metrics endpoint, the request id and the structured logs."""

import json
import logging
from contextlib import nullcontext

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy.orm import Session
from uvicorn.logging import AccessFormatter

from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.main import create_app
from tutti.models import ImportJob
from tutti.models.base import utc_now
from tutti.observability import (
    HideClientAddress,
    JsonFormatter,
    RequestIdFilter,
    configure_logging,
    request_id_var,
)


@pytest.fixture
def metrics_app(app: FastAPI, settings: Settings) -> FastAPI:
    """Switches the metrics on.

    :param app: App under test.
    :param settings: Test settings.
    :return: The app.
    """
    app.state.settings = settings.model_copy(update={"metrics_enabled": True})
    return app


def test_metrics_are_off_by_default(client: TestClient) -> None:
    assert client.get("/metrics").status_code == 404


def test_metrics_endpoint_serves_the_prometheus_format(
    metrics_app: FastAPI, client: TestClient
) -> None:
    client.get("/health")

    response = client.get("/metrics")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "tutti_http_requests_total" in response.text
    assert "tutti_http_request_duration_seconds_bucket" in response.text
    assert 'route="/health"' in response.text


def test_requests_are_labelled_with_the_route_template_not_the_path(
    metrics_app: FastAPI, client: TestClient, settings: Settings, db_session: Session
) -> None:
    group = make_group(db_session, "geheim-kurzname")
    user = make_user(db_session, "Frau Privat")
    add_member(db_session, group, user)
    log_in(client, user, settings)
    client.get("/g/geheim-kurzname")
    client.get("/g/geheim-kurzname/scores")
    client.get("/dies/gibt/es/nicht/verborgen-xyz")

    text = client.get("/metrics").text

    assert 'route="/g/{slug}"' in text and 'route="/g/{slug}/scores"' in text
    assert 'route="unmatched"' in text
    # Letters only: a path part of digits could turn up by chance in a timestamp of the
    # ``..._created`` series and fail the test without any label leaking it (#249)
    for secret in ("geheim-kurzname", "Frau Privat", user.email, "verborgen-xyz"):
        assert secret not in text


def test_the_token_protects_the_metrics(
    metrics_app: FastAPI, client: TestClient, settings: Settings
) -> None:
    metrics_app.state.settings = settings.model_copy(
        update={"metrics_enabled": True, "metrics_token": SecretStr("geheimes-token")}
    )

    assert client.get("/metrics").status_code == 401
    assert client.get("/metrics", headers={"Authorization": "Bearer falsch"}).status_code == 401
    assert (
        client.get("/metrics", headers={"Authorization": "Bearer geheimes-token"}).status_code
        == 200
    )


def test_import_queue_and_storage_gauges(
    metrics_app: FastAPI,
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tutti import observability

    # The collector opens its own session; let it see the data of the test transaction
    monkeypatch.setattr(observability, "_session_source", lambda: nullcontext(db_session))
    group = make_group(db_session)
    old = ImportJob(
        group_id=group.id,
        filename="a.pdf",
        stored_name="a.pdf",
        sha256="0" * 64,
        size_bytes=10,
        page_count=3,
        created_at=utc_now().replace(year=2020),
    )
    db_session.add(old)
    db_session.commit()

    lines = {
        line.split(" ")[0]: line.split(" ")[1]
        for line in client.get("/metrics").text.splitlines()
        if line and not line.startswith("#")
    }

    assert float(lines['tutti_import_jobs{status="queued"}']) >= 1
    assert float(lines["tutti_import_oldest_queued_age_seconds"]) > 3600
    assert "tutti_storage_bytes" in lines
    assert 'tutti_db_pool_connections{state="size"}' in lines


def test_a_failing_database_read_does_not_break_the_scrape(
    metrics_app: FastAPI, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tutti import observability

    def broken():
        """Stands in for a database that cannot be reached."""
        raise RuntimeError("database away")

    monkeypatch.setattr(observability, "_session_source", broken)

    response = client.get("/metrics")

    assert response.status_code == 200 and "tutti_http_requests_total" in response.text


# --- request id and logs


def test_every_response_carries_a_request_id(client: TestClient) -> None:
    first = client.get("/health").headers["x-request-id"]
    second = client.get("/health").headers["x-request-id"]

    assert len(first) >= 8 and first != second


def test_a_harmless_request_id_from_outside_is_kept_and_a_harmful_one_replaced(
    client: TestClient,
) -> None:
    kept = client.get("/health", headers={"X-Request-Id": "proxy-1234-abcd"})
    replaced = client.get("/health", headers={"X-Request-Id": "evil id\r\nx"})

    assert kept.headers["x-request-id"] == "proxy-1234-abcd"
    assert replaced.headers["x-request-id"] != "evil id\r\nx"


def test_log_lines_carry_the_request_id_as_json() -> None:
    record = logging.LogRecord(
        "tutti.test", logging.WARNING, __file__, 1, "Hallo %s", ("Welt",), None
    )
    token = request_id_var.set("abc12345")
    try:
        RequestIdFilter().filter(record)
        line = JsonFormatter().format(record)
    finally:
        request_id_var.reset(token)

    entry = json.loads(line)
    assert entry["request_id"] == "abc12345" and entry["message"] == "Hallo Welt"
    assert entry["level"] == "WARNING" and entry["logger"] == "tutti.test"


def test_json_log_format_is_switched_on_by_the_setting() -> None:
    from tutti.observability import configure_logging

    logger = logging.getLogger("tutti")
    before = list(logger.handlers)
    propagate = logger.propagate
    level = logger.level
    try:
        configure_logging("text")
        assert logger.handlers == before
        configure_logging("json")
        added = [h for h in logger.handlers if h not in before]
        assert len(added) == 1 and isinstance(added[0].formatter, JsonFormatter)
        assert logger.level == logging.INFO and logger.propagate is False
        configure_logging("json")  # a second call adds nothing
        assert len([h for h in logger.handlers if isinstance(h.formatter, JsonFormatter)]) == 1
    finally:
        logger.handlers = before
        logger.propagate = propagate
        logger.setLevel(level)


def test_the_import_worker_counts_pages_and_failures(
    db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tutti.modules.importer import service
    from tutti.observability import IMPORT_FAILED, IMPORT_PAGES

    group = make_group(db_session)

    def queue(pages: int) -> None:
        db_session.add(
            ImportJob(
                group_id=group.id,
                filename="a.pdf",
                stored_name="a.pdf",
                sha256="0" * 64,
                size_bytes=1,
                page_count=pages,
            )
        )
        db_session.commit()

    pages_before = IMPORT_PAGES._value.get()
    failed_before = IMPORT_FAILED._value.get()
    monkeypatch.setattr(service, "process_job", lambda db, settings, job: None)
    queue(4)
    service.run_one(lambda: nullcontext(db_session), settings)

    def failing(db, settings, job):
        raise RuntimeError("kaputtes PDF")

    monkeypatch.setattr(service, "process_job", failing)
    queue(2)
    service.run_one(lambda: nullcontext(db_session), settings)

    assert IMPORT_PAGES._value.get() == pages_before + 4
    assert IMPORT_FAILED._value.get() == failed_before + 1


def test_a_non_ascii_token_header_is_a_401_not_a_500(
    metrics_app: FastAPI, client: TestClient, settings: Settings
) -> None:
    metrics_app.state.settings = settings.model_copy(
        update={"metrics_enabled": True, "metrics_token": SecretStr("geheim")}
    )

    response = client.get("/metrics", headers={"Authorization": "Bearer ä".encode("latin-1")})

    assert response.status_code == 401


def test_a_request_id_with_a_trailing_newline_is_replaced() -> None:
    from tutti.observability import VALID_REQUEST_ID

    assert VALID_REQUEST_ID.fullmatch("abcdefgh\n") is None
    assert VALID_REQUEST_ID.fullmatch("abcdefgh") is not None


def test_unknown_methods_share_one_label(metrics_app: FastAPI, client: TestClient) -> None:
    client.request("FOOBAR", "/health")

    assert 'method="other"' in client.get("/metrics").text


def test_a_failing_route_is_counted_as_500(
    metrics_app: FastAPI,
) -> None:
    @metrics_app.get("/boom")
    def boom() -> None:
        """Fails on purpose."""
        raise RuntimeError("boom")

    with TestClient(metrics_app, raise_server_exceptions=False) as quiet:
        response = quiet.get("/boom")
        text = quiet.get("/metrics").text

    # The 500 page of an unhandled error is made outside of the middleware, without the header
    assert response.status_code == 500
    assert 'route="/boom",status="500"' in text


def _access_line(address: str) -> logging.LogRecord:
    """Builds a record the way uvicorn logs one request.

    :param address: Client address, ``host:port``.
    :return: The record of the logger ``uvicorn.access``.
    """
    return logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        (address, "GET", "/demo", "1.1", 200),
        None,
    )


def test_access_log_hides_the_client_address() -> None:
    """With the filter the line keeps its format, only the address becomes "-"."""
    record = _access_line("203.0.113.7:51234")

    assert HideClientAddress().filter(record)
    assert record.getMessage() == '- - "GET /demo HTTP/1.1" 200'
    # uvicorn's own formatter unpacks exactly five arguments, the line must still format
    formatted = AccessFormatter(use_colors=False).format(record)
    assert "203.0.113.7" not in formatted
    assert '"GET /demo HTTP/1.1" 200' in formatted


def test_configure_logging_adds_the_filter_once_and_removes_it_again() -> None:
    """``ACCESS_LOG_CLIENT_IPS=false`` installs one filter, ``true`` takes it away."""
    access = logging.getLogger("uvicorn.access")

    def hiding() -> int:
        """Counts the filters that hide the address.

        :return: Number of ``HideClientAddress`` filters on the logger.
        """
        return sum(isinstance(f, HideClientAddress) for f in access.filters)

    try:
        configure_logging("text", client_ips=False)
        configure_logging("text", client_ips=False)
        assert hiding() == 1
        configure_logging("text", client_ips=True)
        assert hiding() == 0
    finally:
        configure_logging("text", client_ips=True)


def test_the_setting_reaches_the_access_log(settings: Settings) -> None:
    """``create_app`` with ``ACCESS_LOG_CLIENT_IPS=false`` puts the filter on ``uvicorn.access``."""
    access = logging.getLogger("uvicorn.access")
    try:
        create_app(settings.model_copy(update={"access_log_client_ips": False}))
        assert any(isinstance(f, HideClientAddress) for f in access.filters)
        create_app(settings)
        assert not any(isinstance(f, HideClientAddress) for f in access.filters)
    finally:
        configure_logging("text", client_ips=True)
