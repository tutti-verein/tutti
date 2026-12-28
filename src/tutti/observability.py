# SPDX-License-Identifier: AGPL-3.0-or-later
"""Metrics for operations and request ids for the logs.

``/metrics`` (Prometheus format) is off by default and meant for the internal network. It has
no names, email addresses or group short names in any label: requests are labelled with the route
template (``/g/{slug}/scores``, never the real path), and consumption per customer belongs to the
statistics, not to the monitoring. The request id travels in ``X-Request-Id``, is put on every log
line of the request and, with ``LOG_FORMAT=json``, makes the logs machine readable.
"""

import contextvars
import json
import logging
import re
import time
import uuid
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager

from prometheus_client import CollectorRegistry, Counter, Histogram, generate_latest
from prometheus_client.core import GaugeMetricFamily
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from tutti.models import AccountUsage, ImportJob, ImportJobStatus, QuotaMetric
from tutti.models.base import utc_now

REGISTRY = CollectorRegistry()
REQUEST_ID_HEADER = "x-request-id"
# A request id from outside is only taken when it is short and harmless, else a new one is made
VALID_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{8,64}")
# Other method words are counted together, so a scanner cannot create endless series
KNOWN_METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}

request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")

HTTP_REQUESTS = Counter(
    "tutti_http_requests_total",
    "Requests by method, route template and status",
    ["method", "route", "status"],
    registry=REGISTRY,
)
HTTP_DURATION = Histogram(
    "tutti_http_request_duration_seconds",
    "Time to answer a request by method and route template",
    ["method", "route"],
    registry=REGISTRY,
)
IMPORT_PAGES = Counter(
    "tutti_import_pages_processed_total",
    "Pages of import jobs this process has processed",
    registry=REGISTRY,
)
IMPORT_FAILED = Counter(
    "tutti_import_jobs_failed_total",
    "Import jobs this process has seen fail",
    registry=REGISTRY,
)
IDP_CALLS = Counter(
    "tutti_idp_calls_total",
    "Calls of this process to the identity provider by source, purpose and outcome",
    ["source", "purpose", "outcome"],
    registry=REGISTRY,
)


def count_idp_call(source: str, purpose: str, outcome: str) -> None:
    """Counts one call to the identity provider (#143).

    Only fixed words go into the labels, never a user, token or address.

    :param source: ``api`` (token check) or ``web`` (login).
    :param purpose: ``discovery``, ``jwks``, ``userinfo``, ``token``, ``login`` or ``callback``.
    :param outcome: ``ok``, ``error`` (IdP unreachable or broken answer), ``timeout``,
        ``rejected`` (the IdP answered, but refused the token or the login was wrong) or
        ``skipped`` (not asked during the pause after a failure).
    """
    IDP_CALLS.labels(source, purpose, outcome).inc()


# The session factory of the running app; the collector reads the database through it
_session_source: Callable[[], AbstractContextManager[Session]] | None = None
_pool_source: Callable[[], object] | None = None


def configure(
    session_factory: Callable[[], AbstractContextManager[Session]], pool: Callable[[], object]
) -> None:
    """Tells the collector where to read the database and the pool from.

    :param session_factory: Factory for a short session per scrape.
    :param pool: Returns the connection pool of the app.

    The sources are module globals because the registry is one per process: this holds for one
    app per process (several apps, as in the tests, share the registry and the last one wins).
    """
    global _session_source, _pool_source  # noqa: PLW0603 - one app per process
    _session_source, _pool_source = session_factory, pool


class DatabaseCollector:
    """Collects the gauges that come from the database and the pool at scrape time."""

    def collect(self) -> Iterable[GaugeMetricFamily]:
        """Reads queue, storage and pool figures.

        :return: The metric families; none when the app is not configured yet or a read fails.
        """
        if _session_source is None:
            return
        pool = _pool_source() if _pool_source else None
        if pool is not None and hasattr(pool, "checkedout"):
            checked = GaugeMetricFamily(
                "tutti_db_pool_connections",
                "Connections of the pool by state",
                labels=["state"],
            )
            checked.add_metric(["checked_out"], pool.checkedout())
            checked.add_metric(["overflow"], max(0, pool.overflow()))
            checked.add_metric(["size"], pool.size())
            yield checked
        try:
            with _session_source() as db:
                counts = dict(
                    db.execute(
                        select(ImportJob.status, func.count()).group_by(ImportJob.status)
                    ).all()
                )
                oldest = db.scalar(
                    select(func.min(ImportJob.created_at)).where(
                        ImportJob.status == ImportJobStatus.QUEUED
                    )
                )
                storage = db.scalar(
                    select(func.coalesce(func.sum(AccountUsage.value), 0)).where(
                        AccountUsage.metric == QuotaMetric.STORAGE.value
                    )
                )
        except Exception:  # noqa: BLE001 - a scrape must not fail because the database hiccups
            logging.getLogger(__name__).exception("Reading the metrics from the database failed")
            return
        jobs = GaugeMetricFamily("tutti_import_jobs", "Import jobs by status", labels=["status"])
        for status in ImportJobStatus:
            jobs.add_metric([status.value], counts.get(status, 0))
        yield jobs
        age = GaugeMetricFamily(
            "tutti_import_oldest_queued_age_seconds",
            "Age of the oldest waiting import job, 0 for an empty queue",
        )
        age.add_metric([], (utc_now() - oldest).total_seconds() if oldest else 0)
        yield age
        total = GaugeMetricFamily("tutti_storage_bytes", "Storage booked by all accounts together")
        total.add_metric([], int(storage or 0))
        yield total


REGISTRY.register(DatabaseCollector())


def render_metrics() -> bytes:
    """Renders all metrics in the Prometheus text format.

    :return: The exposition text.
    """
    return generate_latest(REGISTRY)


class RequestMetricsMiddleware:
    """Gives every request an id and records its route, status and duration."""

    def __init__(self, app: ASGIApp) -> None:
        """Wraps the app.

        :param app: The next ASGI app.
        """
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Handles one request.

        :param scope: ASGI scope.
        :param receive: Receive channel.
        :param send: Send channel.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope["headers"])
        incoming = headers.get(REQUEST_ID_HEADER.encode(), b"").decode("latin-1")
        request_id = incoming if VALID_REQUEST_ID.fullmatch(incoming) else uuid.uuid4().hex
        token = request_id_var.set(request_id)
        # For the answer to a crash, which is written outside of this middleware
        scope["request_id"] = request_id
        started = time.perf_counter()
        status_code = 500

        async def send_with_id(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                message.setdefault("headers", []).append(
                    (REQUEST_ID_HEADER.encode(), request_id.encode())
                )
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            route = scope.get("route")
            # Unmatched paths share one label, so scanners cannot create endless series
            template = getattr(route, "path", None) or "unmatched"
            method = scope["method"] if scope["method"] in KNOWN_METHODS else "other"
            HTTP_REQUESTS.labels(method, template, str(status_code)).inc()
            HTTP_DURATION.labels(method, template).observe(time.perf_counter() - started)
            request_id_var.reset(token)


class RequestIdFilter(logging.Filter):
    """Puts the request id of the current request on every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Adds ``request_id`` to the record.

        :param record: The log record.
        :return: Always ``True``, the record is never dropped.
        """
        record.request_id = request_id_var.get()
        return True


class JsonFormatter(logging.Formatter):
    """Writes log records as one JSON object per line, with the request id."""

    def format(self, record: logging.LogRecord) -> str:
        """Formats a record.

        :param record: The log record.
        :return: A JSON line with time, level, logger, message, request id and, if any, the error.
        """
        entry = {
            "time": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", "-"),
        }
        if record.exc_info:
            entry["error"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False)


class HideClientAddress(logging.Filter):
    """Replaces the client address in the access log of uvicorn with ``-``.

    uvicorn logs each request as ``%s - "%s %s HTTP/%s" %d`` with the address
    (``host:port``) as first argument. Only that argument changes, the line keeps its format.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        """Hides the address of one access log line.

        :param record: Record of the logger ``uvicorn.access``.
        :return: Always True, the line is written without the address.
        """
        if isinstance(record.args, tuple) and record.args:
            record.args = ("-", *record.args[1:])
        return True


# Token of a calendar link in a path (#604), e.g. /calendar/<token>.ics
CALENDAR_TOKEN = re.compile(r"(/calendar/)[^/?#\s]+(\.ics)")


def mask_calendar_token(path: str) -> str:
    """Replaces the token of a calendar link in a path with ``***``.

    :param path: Path, possibly with query string.
    :return: The path without the token.
    """
    return CALENDAR_TOKEN.sub(r"\1***\2", path)


class MaskCalendarToken(logging.Filter):
    """Keeps the token of a calendar link out of the access log of uvicorn (#604).

    The link is the only key of a calendar subscription; whoever reads the log must not be able to
    subscribe to someone else's calendar. Only the path argument of the line changes.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        """Masks the token in one access log line.

        :param record: Record of the logger ``uvicorn.access``.
        :return: Always True, the line is written with the token masked.
        """
        if isinstance(record.args, tuple):
            record.args = tuple(
                mask_calendar_token(arg) if isinstance(arg, str) else arg for arg in record.args
            )
        return True


def configure_logging(log_format: str, client_ips: bool = True) -> None:
    """Hides client addresses in the access log and switches to JSON lines when asked.

    The address filter sits on the logger ``uvicorn.access`` and works for every format, next to
    the filter that masks the tokens of calendar links (always on). With
    ``json`` the logger ``tutti`` gets its own handler (level INFO, no passing on to the
    root logger, so nothing is written twice). Any other value leaves the logging as it is: the
    text format has no place for the request id.

    :param log_format: ``json`` for one JSON object per line.
    :param client_ips: False hides the client address in the access log of uvicorn
        (``ACCESS_LOG_CLIENT_IPS``).
    """
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, MaskCalendarToken) for f in access.filters):
        access.addFilter(MaskCalendarToken())
    hiding = [f for f in access.filters if isinstance(f, HideClientAddress)]
    if not client_ips and not hiding:
        access.addFilter(HideClientAddress())
    elif client_ips:
        for found in hiding:
            access.removeFilter(found)
    if log_format != "json":
        return
    logger = logging.getLogger("tutti")
    if any(isinstance(h.formatter, JsonFormatter) for h in logger.handlers):
        return
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    handler.addFilter(RequestIdFilter())
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
