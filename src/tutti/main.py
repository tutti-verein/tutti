# SPDX-License-Identifier: AGPL-3.0-or-later
"""Application factory: wires settings, database, middleware, error handlers and routers.

Core routers belong in ``ALL_ROUTERS``, module routers come from ``tutti.modules``. The tenant
isolation test checks all of them.
"""

import hmac
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse, Response
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.orm.exc import ObjectDeletedError, StaleDataError
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from tutti.access import GroupRenamedError
from tutti.accounting_sources import watch  # noqa: F401  (registers the session events, #697)
from tutti.accounting_sources.api import router as api_accounting_status_router
from tutti.address_book.api import router as api_addresses_router
from tutti.address_book.routes import router as addresses_router
from tutti.admin.account_routes import router as account_admin_router
from tutti.admin.account_routes import stats_router as stats_admin_router
from tutti.admin.app_routes import router as app_admin_router
from tutti.admin.catalog_routes import router as catalog_admin_router
from tutti.admin.change_log_routes import router as change_log_router
from tutti.admin.group_routes import router as group_admin_router
from tutti.admin.import_limit import import_limit
from tutti.admin.quota_routes import router as quota_admin_router
from tutti.admin.role_routes import router as role_admin_router
from tutti.api.accounts import router as api_accounts_router
from tutti.api.app_admin import router as api_app_admin_router
from tutti.api.change_log import router as api_change_log_router
from tutti.api.groups import router as api_groups_router
from tutti.api.idempotency import (
    IdempotencyMiddleware,
    RepeatedRequestError,
    send_stored_answer,
)
from tutti.api.instruments import admin_router as api_admin_instruments_router
from tutti.api.instruments import router as api_instruments_router
from tutti.api.module_export import router as api_module_export_router
from tutti.api.profile import router as api_profile_router
from tutti.api.routes import router as api_router
from tutti.api.tokens import TokenVerifier
from tutti.app_setup import router as app_setup_router
from tutti.auth.csrf import origin_of, verify_csrf
from tutti.auth.oidc import build_oauth
from tutti.auth.providers import warn_about_app_login
from tutti.auth.routes import router as auth_router
from tutti.auth.session import LoginRequiredError, redirect_to_login
from tutti.auth.session_middleware import RotatingSessionMiddleware
from tutti.background import BackgroundWorker, stop_workers
from tutti.calendar_feed.api import router as api_calendar_router
from tutti.calendar_feed.routes import feed_router as calendar_feed_router
from tutti.calendar_feed.routes import former_page_router as former_calendar_page_router
from tutti.calendar_feed.routes import page_router as calendar_page_router
from tutti.config import Settings, get_settings
from tutti.data_crypto import warn_about_invalid_keys
from tutti.db import SETTINGS, DbSession, RowGoneError, make_engine, wait_for_database
from tutti.db_outage import RetryReadsMiddleware, database_unavailable, deleted_meanwhile
from tutti.demo.reset import ResetWorker, prepare_demo
from tutti.demo.routes import router as demo_router
from tutti.errors import (
    render_crash,
    render_http_error,
    render_refused_input,
    render_validation_error,
)
from tutti.groups.account_export import fail_stale_exports, purge_expired
from tutti.groups.account_routes import router as account_router
from tutti.groups.module_export_routes import router as module_export_router
from tutti.groups.roles import sync_standard_roles
from tutti.groups.routes import global_router, group_router
from tutti.home_blocks.api import router as api_home_blocks_router
from tutti.i18n import LanguageMiddleware
from tutti.input_limits import InputLimitError
from tutti.labels.api import router as api_labels_router
from tutti.links.api import router as api_links_router
from tutti.links.routes import router as links_router
from tutti.loans.api import router as api_loans_router
from tutti.loans.batch_api import router as api_loan_batch_router
from tutti.loans.batch_routes import router as loan_batch_router
from tutti.loans.people_api import router as api_loan_people_router
from tutti.loans.people_routes import router as loan_people_router
from tutti.loans.routes import router as loans_router
from tutti.loans.slip_settings_api import router as api_slip_settings_router
from tutti.loans.terms_api import router as api_loan_terms_router
from tutti.loans.terms_routes import router as loan_terms_router
from tutti.mcp_setup import MCP_PATH, TOKEN_PATH
from tutti.modules import module_routers, module_workers
from tutti.observability import RequestMetricsMiddleware, configure_logging, render_metrics
from tutti.observability import configure as configure_metrics
from tutti.personal_tasks.routes import api_router as api_personal_tasks_router
from tutti.personal_tasks.routes import page_router as personal_tasks_page_router
from tutti.quotas import events as quota_events  # noqa: F401  (registers the mapper events)
from tutti.quotas.reconcile import ReconcileWorker
from tutti.ratelimit import parse_limits
from tutti.schema import schema_problem
from tutti.security_headers import SecurityHeadersMiddleware
from tutti.shared_state import connect
from tutti.shops_api import router as api_shops_router
from tutti.shops_routes import router as shops_router
from tutti.static_assets import STATIC_DIR, HtmlCacheMiddleware, VersionedStaticFiles
from tutti.suggest.routes import api_router as api_suggest_router
from tutti.suggest.routes import router as suggest_router
from tutti.ui import router as ui_router
from tutti.upload_limit import BodySizeLimitMiddleware

logger = logging.getLogger(__name__)

# Settings that no longer exist: the IdP grants no memberships since migration 0038
RETIRED_SETTINGS = ("MEMBERSHIP_SOURCE", "OIDC_GROUP_PREFIX")


def warn_about_retired_settings() -> None:
    """Tells the operator that a setting from an older version has no effect any more.

    Unknown settings are ignored silently, so without this an operator would keep expecting the
    IdP groups to grant memberships.
    """
    for name in RETIRED_SETTINGS:
        if name in os.environ:
            logger.warning(
                "%s is set but has no effect: memberships and roles are kept in the app, "
                "the IdP only decides who is app admin (OIDC_ADMIN_GROUPS)",
                name,
            )


SESSION_COOKIE_NAME = "tutti_session"
SESSION_MAX_AGE_SECONDS = 30 * 24 * 60 * 60

router = APIRouter()


async def redirect_renamed_group(request: Request, error: GroupRenamedError) -> Response:
    """Sends a request for a former group slug to the same address below the current slug (#830).

    ``load_group_context`` raises the error only for users who may open the group, so the
    redirect tells outsiders nothing. Web (``/g/<slug>/...``) and API (``/api/v1/g/<slug>/...``)
    paths are handled alike; the query string stays. Reading requests get 302, everything else
    307, which keeps method and body. Never permanent: the group may take the old slug back, and
    a cached 301 would then loop.

    :param request: Request with the old slug in the path.
    :param error: Error with the old and the new slug.
    :return: Redirect response.
    """
    old, new = f"/g/{error.old_slug}", f"/g/{error.new_slug}"
    path = request.url.path
    index = path.find(old + "/")
    if index < 0 and path.endswith(old):
        index = len(path) - len(old)
    target = path[:index] + new + path[index + len(old) :] if index >= 0 else path
    if request.url.query:
        target = f"{target}?{request.url.query}"
    code = 302 if request.method in ("GET", "HEAD") else 307
    return RedirectResponse(target, code)


@router.get("/metrics", include_in_schema=False)
def metrics(request: Request) -> Response:
    """Serves the metrics in the Prometheus format.

    Switched off (404) unless ``METRICS_ENABLED``; with ``METRICS_TOKEN`` the Bearer token must
    match. Meant for the internal network, docs/metriken-und-logs.md says how to keep it there.

    :param request: Current request.
    :return: The exposition text.
    :raises HTTPException: 404 when the metrics are off, 401 for a missing or wrong token.
    """
    settings = request.app.state.settings
    if not settings.metrics_enabled:
        raise HTTPException(404)
    expected = settings.metrics_token.get_secret_value()
    if expected:
        given = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        # Bytes, because compare_digest refuses text with characters outside ASCII
        if not hmac.compare_digest(given.encode(), expected.encode()):
            raise HTTPException(401, headers={"WWW-Authenticate": "Bearer"})
    return Response(render_metrics(), media_type="text/plain; version=0.0.4; charset=utf-8")


@router.get("/health")
def health(db: DbSession) -> dict[str, str]:
    """Reports whether the app is up and the database answers (kept for existing checks).

    :param db: Database session of the request.
    :return: ``{"status": "ok"}`` when the database query succeeds.
    :raises sqlalchemy.exc.OperationalError: When the database cannot be reached; the handler in
        ``db_outage`` turns it into 503 with JSON, without repeating the check.
    """
    db.execute(text("SELECT 1"))
    return {"status": "ok"}


@router.get("/health/live")
def health_live() -> dict[str, str]:
    """Reports that the process serves requests, without touching anything else.

    A failing liveness check restarts the container, so a database outage must not fail it.

    :return: ``{"status": "ok"}``.
    """
    return {"status": "ok"}


@router.get("/health/ready")
def health_ready(request: Request) -> Response:
    """Reports whether this instance may get traffic: database reachable, schema up to date.

    Migrations run as a step of their own with several instances, so a new image may start before
    them; it stays out of the load balancer until the schema has caught up with its code. A schema
    ahead of the code (old instances during a rollout or after a rollback) stays ready (#370).

    :param request: Current request, its app holds the session factory.
    :return: ``200`` with ``{"status": "ok"}``, otherwise ``503`` with the reason.
    """
    try:
        with request.app.state.session_factory() as db:
            reason = schema_problem(db)
    except Exception:  # noqa: BLE001 - any failure means "not ready", details go to the log
        logger.exception("Readiness check could not reach the database")
        reason = "database"
    if reason:
        return JSONResponse({"status": "unavailable", "reason": reason}, status_code=503)
    return JSONResponse({"status": "ok"})


# Seconds an assistant should wait when the MCP container restarts (#1380)
MCP_RETRY_SECONDS = 30


def mcp_unavailable(request: Request) -> Response:
    """Answers for the MCP server while its container is down (#1380).

    The reverse proxy routes ``/mcp`` and its metadata to the MCP container only while that runs;
    during a restart or an update the requests arrive here. An assistant takes a 404 for a server
    that does not exist and drops the connection, a 503 makes it try again.

    :param request: Current request, its app holds the settings.
    :return: ``503`` with ``Retry-After``.
    :raises HTTPException: 404 on an installation without an MCP server.
    """
    settings = request.app.state.settings
    # The audience is the one the server cannot run without, the others count where only they reach
    # the app
    named = (settings.mcp_oidc_audience, settings.mcp_public_url, settings.mcp_oidc_client_id)
    if not any(value.strip() for value in named):
        raise HTTPException(404)
    return JSONResponse(
        {
            "error": "temporarily_unavailable",
            "error_description": "The MCP server is restarting, try again shortly.",
        },
        status_code=503,
        headers={"Retry-After": str(MCP_RETRY_SECONDS)},
    )


def mcp_sign_in_unavailable(request: Request) -> Response:
    """Answers for the metadata of the sign-in that the MCP server has with Entra ID (#1379).

    :param request: Current request, its app holds the settings.
    :return: ``503`` with ``Retry-After``.
    :raises HTTPException: 404 with another provider, whose clients look there in vain and go on,
        and on an installation without an MCP server.
    """
    if request.app.state.settings.oidc_provider != "entra":
        raise HTTPException(404)
    return mcp_unavailable(request)


# Plain routes without the dependencies of the app: an assistant sends no CSRF token, and the
# answer neither reads nor changes anything
for _path, _answer in (
    (MCP_PATH, mcp_unavailable),
    (MCP_PATH + TOKEN_PATH, mcp_unavailable),
    ("/.well-known/oauth-protected-resource{rest:path}", mcp_unavailable),
    ("/.well-known/oauth-authorization-server{rest:path}", mcp_sign_in_unavailable),
    (MCP_PATH + "/.well-known/openid-configuration", mcp_sign_in_unavailable),
):
    router.add_route(_path, _answer, methods=["GET", "POST", "DELETE"], include_in_schema=False)


ALL_ROUTERS = [
    router,
    auth_router,
    global_router,
    ui_router,
    group_router,
    group_admin_router,
    # Export of a single module from the administration (#728)
    module_export_router,
    role_admin_router,
    change_log_router,
    app_admin_router,
    account_admin_router,
    stats_admin_router,
    catalog_admin_router,
    quota_admin_router,
    account_router,
    api_router,
    api_groups_router,
    # The changes of all modules of a group in one list (#1458)
    api_change_log_router,
    api_accounts_router,
    # Start group and own instruments of the profile (#922)
    api_profile_router,
    # The app administration for app admins: accounts, groups, quotas, catalog (#921)
    api_app_admin_router,
    # The shared instrument list: the group and the app admin (#920)
    api_instruments_router,
    api_admin_instruments_router,
    # The export of a single module of a group (#924)
    api_module_export_router,
    # What became of purchases in the books of the club (#697)
    api_accounting_status_router,
    suggest_router,
    api_suggest_router,
    # Before the loan routers, whose {loan_id} would read "people" or "batch" as an id (#433,
    # #435)
    loan_people_router,
    api_loan_people_router,
    loan_batch_router,
    api_loan_batch_router,
    loans_router,
    api_loans_router,
    loan_terms_router,
    shops_router,
    api_shops_router,
    # The address book the committee and the bookkeeping share (#1435)
    addresses_router,
    api_addresses_router,
    api_loan_terms_router,
    api_slip_settings_router,
    links_router,
    api_links_router,
    app_setup_router,
    api_labels_router,
    # Calendar subscription (#604): the feed of the secret link, the page and the API of the user
    calendar_feed_router,
    calendar_page_router,
    former_calendar_page_router,
    api_calendar_router,
    # The tasks of all modules in one list (#597)
    personal_tasks_page_router,
    api_personal_tasks_router,
    api_home_blocks_router,
    # Answers 404 outside the demo
    demo_router,
    # Routers of the modules come from the registry, the core imports none of them by name
    *module_routers(),
]


def apply_settings(app: FastAPI, settings: Settings) -> None:
    """Puts the settings and everything built only from them into the state of the app.

    ``create_app`` calls it once. The tests call it for every test on an app they build once per
    worker (#348), so building the routes is not paid again for each test; middleware, engine and
    routers are not touched here and keep the values of ``create_app``.

    :param app: The app.
    :param settings: Settings to use.
    """
    app.state.settings = settings
    app.state.oauth = build_oauth(settings)
    # Rate limits and caches shared by the instances, in Valkey or in this process
    app.state.shared = connect(
        settings.valkey_url,
        settings.valkey_prefix,
        settings.valkey_password.get_secret_value(),
        settings.secret_key.get_secret_value(),
    )
    app.state.rate_limits = parse_limits(settings.rate_limits)
    app.state.token_verifier = TokenVerifier(settings, shared=app.state.shared)


def resolve_routes(app: FastAPI) -> None:
    """Builds every route before the first request comes (#1108).

    FastAPI builds the routes of an included router when a request is compared with it for the first
    time. For all routers of Tutti that takes seconds of computing in the event loop, in which the
    process answers nobody, not even a health check. An address that no route fits is compared with
    all of them.

    :param app: The app with all routers.
    """
    scope = {"type": "http", "method": "GET", "path": "/-/-", "root_path": "", "headers": []}
    for route in app.router.routes:
        route.matches({**scope, "app": app})


def create_app(settings: Settings | None = None) -> FastAPI:
    """Builds the FastAPI app with all middleware, error handlers and routers.

    :param settings: Settings to use, read from the environment when left out.
    :return: Ready-to-serve application.
    """
    app_settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        """Matches the standard roles to the catalog, starts the workers and stops them on exit.

        :param application: The app, its state holds the session factory.
        :return: Iterator that yields while the app serves requests.
        """
        warn_about_retired_settings()
        warn_about_invalid_keys(application.state.settings)
        warn_about_app_login(
            application.state.settings.oidc_provider,
            application.state.settings.oidc_api_audience,
        )
        await run_in_threadpool(wait_for_database, application.state.engine)
        # A module update may bring new permissions, the editors of every group get them here
        with application.state.session_factory() as db:
            sync_standard_roles(db)
            fail_stale_exports(db, application.state.settings)
            db.commit()
            try:
                purge_expired(db, application.state.settings)
                db.commit()
            except Exception:
                # Repeated every night, a file store that is away must not stop the start
                logger.exception("Expired exports were not removed")
        if application.state.settings.demo_mode:
            # The demo seeds itself at the first start and resets every night
            prepare_demo(application.state.engine, application.state.settings)
        settings = application.state.settings
        workers: list[BackgroundWorker] = []
        if settings.import_worker:
            workers += module_workers(application.state.session_factory, settings)
        else:
            # A warning, because the text log shows nothing below; right with a worker process
            logger.warning(
                "IMPORT_WORKER is off: imports, large folder downloads, reminders, mails and the "
                "sync of the card index only run in a worker process (python -m tutti.worker)"
            )
        if settings.demo_mode:
            workers.append(ResetWorker(application.state.engine, settings))
        if settings.quota_reconcile:
            workers.append(ReconcileWorker(application.state.session_factory, settings))
        resolve_routes(application)
        for worker in workers:
            worker.start()
        yield
        # All of them stop taking work at once and share one deadline
        await run_in_threadpool(stop_workers, workers, settings.import_stop_timeout_seconds)

    app = FastAPI(
        title="Tutti",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        dependencies=[Depends(verify_csrf)],
    )
    apply_settings(app, app_settings)
    engine = make_engine(app_settings.database_url)
    app.state.engine = engine
    app.state.session_factory = sessionmaker(
        engine, expire_on_commit=False, info={SETTINGS: app_settings}
    )
    configure_metrics(app.state.session_factory, lambda: engine.pool)
    configure_logging(app_settings.log_format, app_settings.access_log_client_ips)

    # Innermost: stores the answer of a request with an Idempotency-Key before it is sent (#1061)
    app.add_middleware(IdempotencyMiddleware)
    # Around it: the language of the request (#559) is known to routes, templates and error
    # pages. DEFAULT_LANGUAGE is read per request, so tests that swap the settings see theirs.
    app.add_middleware(LanguageMiddleware, default=lambda: app.state.settings.default_language)
    app.add_middleware(
        BodySizeLimitMiddleware,
        max_upload_bytes=app_settings.max_upload_mb * 1024 * 1024,
        larger_limit=import_limit,
    )
    app.add_middleware(
        RotatingSessionMiddleware,
        secret_key=app_settings.secret_key.get_secret_value(),
        # Still accepted while a rotation is under way, sessions are re-signed with SECRET_KEY
        previous_secret_key=app_settings.secret_key_previous.get_secret_value(),
        session_cookie=SESSION_COOKIE_NAME,
        max_age=SESSION_MAX_AGE_SECONDS,
        same_site="lax",
        https_only=app_settings.uses_https,
    )
    app.add_middleware(SecurityHeadersMiddleware, idp_origin=origin_of(app_settings.oidc_issuer))
    # HTML is revalidated, so proxies and browsers see new asset URLs after a deploy (#679)
    app.add_middleware(HtmlCacheMiddleware)
    # Repeats a reading request once after a database outage (#142); inside the metrics, so a
    # request counts once with the answer the client got
    app.add_middleware(RetryReadsMiddleware)
    # Outermost, so every request gets an id and is counted, whatever the other layers answer
    app.add_middleware(RequestMetricsMiddleware)
    app.add_exception_handler(LoginRequiredError, redirect_to_login)
    app.add_exception_handler(GroupRenamedError, redirect_renamed_group)
    app.add_exception_handler(RepeatedRequestError, send_stored_answer)
    app.add_exception_handler(HTTPException, render_http_error)
    app.add_exception_handler(RequestValidationError, render_validation_error)
    app.add_exception_handler(InputLimitError, render_refused_input)
    app.add_exception_handler(DBAPIError, database_unavailable)
    app.add_exception_handler(StaleDataError, deleted_meanwhile)
    app.add_exception_handler(ObjectDeletedError, deleted_meanwhile)
    app.add_exception_handler(RowGoneError, deleted_meanwhile)
    app.add_exception_handler(Exception, render_crash)

    app.mount("/static", VersionedStaticFiles(directory=STATIC_DIR), name="static")
    for included_router in ALL_ROUTERS:
        app.include_router(included_router)
    return app
