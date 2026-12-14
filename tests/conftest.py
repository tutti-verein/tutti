# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shared fixtures: a migrated Postgres test database, the app and its test client.

The database is rebuilt once per run from the migrations. Every test runs inside a
transaction that is rolled back afterwards, so tests never see each other's data.
``TEST_DATABASE_URL`` overrides the local default. Under pytest-xdist every worker gets
its own database next to it (``<name>_gw0``, ``<name>_gw1``, ...), so workers neither
drop nor migrate each other's data. All of them live in the same Postgres server.

The app is built once per worker and reset before every test (``app``), building it per test
cost about a second each (#348).

Modules marked with ``module_data`` share data that is expensive to build (the world of the route
sweep, the demo seed): it lives in one transaction per module (``module_db_connection``), every
test of the module runs in a savepoint inside it that is rolled back afterwards (#564).
"""

import os
import shutil
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from starlette.routing import BaseRoute

from tutti.config import Settings
from tutti.db import get_db
from tutti.main import apply_settings, create_app

REPOSITORY_ROOT = Path(__file__).parent.parent
DEFAULT_TEST_DATABASE_URL = "postgresql+psycopg://tutti:tutti@localhost:5433/tutti_test"


def recreate_database(database_url: str) -> None:
    """Drops and creates the test database through the ``postgres`` maintenance database.

    The copy comes from ``template0``, not ``template1``: Postgres refuses to copy a template
    whose recorded collation version the server cannot confirm. That happens with a local data
    directory created under glibc that now runs in the Alpine image (musl), see #190.
    ``template0`` is skipped by that check and is never changed, so the test database does not
    depend on what was installed into ``template1`` either. Commits in it do not wait for the
    disk (``synchronous_commit = off``), see #781.

    :param database_url: URL of the test database, its name is recreated.
    """
    url = make_url(database_url)
    maintenance_engine = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with maintenance_engine.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{url.database}" WITH (FORCE)'))
        connection.execute(
            text(f"CREATE DATABASE \"{url.database}\" TEMPLATE template0 ENCODING 'UTF8'")
        )
        # A test database needs no durable commits: without waiting for the WAL flush every
        # commit returns at once. Per database, so no superuser and no other database of a
        # shared server is touched (#781).
        connection.execute(text(f'ALTER DATABASE "{url.database}" SET synchronous_commit = off'))
    maintenance_engine.dispose()


@pytest.fixture(scope="session")
def database_url() -> str:
    """Returns the URL of the test database of this process.

    Without xdist this is the configured database. With xdist the name of the worker
    (``PYTEST_XDIST_WORKER``, e.g. ``gw0``) is appended, so every worker recreates and
    uses its own database. The suffix also keeps the names unique when several runs
    share one Postgres server.

    :return: ``TEST_DATABASE_URL`` or the local default from ``make dev``, with the
        worker suffix under xdist.
    """
    url = make_url(os.environ.get("TEST_DATABASE_URL", DEFAULT_TEST_DATABASE_URL))
    worker = os.environ.get("PYTEST_XDIST_WORKER")
    if worker:
        url = url.set(database=f"{url.database}_{worker}")
    return url.render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def migrated_engine(database_url: str) -> Iterator[Engine]:
    """Recreates the test database once per run and migrates it to the newest revision.

    :param database_url: URL of the test database.
    :return: Iterator yielding the engine, disposed after the run.
    """
    recreate_database(database_url)
    alembic_config = Config(REPOSITORY_ROOT / "alembic.ini")
    alembic_config.set_main_option("script_location", str(REPOSITORY_ROOT / "alembic"))
    alembic_config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    command.upgrade(alembic_config, "head")

    engine = create_engine(database_url)
    yield engine
    engine.dispose()


def open_session(connection: Connection) -> Session:
    """Opens a session whose commits only release savepoints inside the transaction of a connection.

    :param connection: Connection with an open transaction, which the session never ends.
    :return: The session; the caller closes it.
    """
    return Session(
        bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
    )


# Modules whose world is too big for one worker (thousands of parametrized tests): their tests are
# spread over this many xdist groups by a stable hash, so the shared data is built once per group
# (a few times per run) instead of once per worker, and the work still spreads (#781)
SPLIT_MODULE_GROUPS = {"test_api_isolation": 4, "test_tenant_isolation": 4}


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Splits the tests of the huge ``module_data`` modules into xdist groups.

    ``--dist loadgroup`` (pyproject.toml) keeps the tests of one group on one worker. Small
    ``module_data`` modules mark themselves with ``xdist_group`` (one group per module); the modules
    in ``SPLIT_MODULE_GROUPS`` get a group per hash bucket here. The hash of the test id is stable,
    so every worker computes the same groups. Needs pytest-xdist 3.9 with pytest 9: 3.8 wrote the
    group into an attribute pytest 9 no longer reads, so the groups had no effect.

    :param items: The collected tests.
    """
    for item in items:
        module = item.path.stem
        buckets = SPLIT_MODULE_GROUPS.get(module)
        if buckets is not None:
            bucket = zlib.crc32(item.nodeid.encode()) % buckets
            item.add_marker(pytest.mark.xdist_group(f"{module}-{bucket}"))


@pytest.fixture(scope="module")
def module_db_connection(migrated_engine: Engine) -> Iterator[Connection]:
    """Opens a connection with one transaction for a whole module, rolled back at its end.

    Only for modules marked with ``module_data``: their module fixtures build shared data in this
    transaction, and ``db_connection`` runs each of their tests in a savepoint inside it. While it
    is open, the uncommitted rows lock their unique keys, so no test of the same module may use a
    connection of its own; tests that need an empty database belong in another module.

    :param migrated_engine: Engine of the migrated test database.
    :return: Iterator yielding the connection.
    """
    with migrated_engine.connect() as connection:
        transaction = connection.begin()
        yield connection
        transaction.rollback()


@contextmanager
def module_data_session(connection: Connection) -> Iterator[Session]:
    """Opens a session for building the shared data of a module in its transaction.

    :param connection: ``module_db_connection`` of the module.
    :return: Iterator yielding the session, closed afterwards; its commits keep the data in the
        transaction of the module.
    :raises AssertionError: When called inside the savepoint of a test, whose rollback would take
        the data away again (a module fixture requested after a function fixture).
    """
    assert not connection.in_nested_transaction(), "shared data must be built outside a test"
    with open_session(connection) as session:
        yield session


@pytest.fixture
def db_connection(request: pytest.FixtureRequest, migrated_engine: Engine) -> Iterator[Connection]:
    """Opens a connection with a transaction that is rolled back after the test.

    In a module marked with ``module_data`` the test runs instead in a savepoint on the connection
    of the module (``module_db_connection``), so it sees the shared data of the module, and its
    changes, even committed ones, are gone for the next test.

    :param request: Request of the test, tells whether its module shares data.
    :param migrated_engine: Engine of the migrated test database.
    :return: Iterator yielding the connection.
    """
    if request.node.get_closest_marker("module_data") is None:
        with migrated_engine.connect() as connection:
            transaction = connection.begin()
            yield connection
            transaction.rollback()
        return
    connection: Connection = request.getfixturevalue("module_db_connection")
    savepoint = connection.begin_nested()
    yield connection
    # Rolling back to the savepoint also recovers a transaction that a failed statement aborted
    if savepoint.is_active:
        savepoint.rollback()


@pytest.fixture
def db_session(db_connection: Connection) -> Iterator[Session]:
    """Opens a session whose commits only release savepoints inside the test transaction.

    :param db_connection: Connection with the outer test transaction.
    :return: Iterator yielding the session.
    """
    with open_session(db_connection) as session:
        yield session


def build_settings(database_url: str, data_dir: Path) -> Settings:
    """Builds the settings of the test app, independent of any local .env file.

    :param database_url: URL of the test database.
    :param data_dir: Directory for the uploaded files.
    :return: Settings with fixed test values.
    """
    return base_settings(database_url).model_copy(update={"data_dir": data_dir}, deep=True)


@cache
def base_settings(database_url: str) -> Settings:
    """Validates the fixed test settings once per database URL, without a meaningful data dir.

    Building ``Settings`` reads every field through pydantic-settings and took about 20 ms, once
    per test; ``build_settings`` copies this instance and sets the data directory (#781).

    :param database_url: URL of the test database.
    :return: Settings with fixed test values; callers must not change it.
    """
    return Settings(
        _env_file=None,
        base_url="http://testserver",
        database_url=database_url,
        secret_key="test-secret-key",
        data_dir=Path("/nonexistent-test-data"),
        oidc_issuer="http://idp.test",
        oidc_client_id="tutti",
        oidc_client_secret="test-client-secret",
        oidc_admin_groups="tutti-admins",
        oidc_api_audience="tutti-api",
        max_upload_mb=1,
        import_worker=False,
        quota_reconcile=False,
        source_url="https://example.org/tutti",
        # Pinned so a DEFAULT_LANGUAGE in the runner's environment cannot change what tests see
        # (#818); tests of other languages replace it themselves
        default_language="de",
    )


def settings_with_copied_files(database_url: str, source: Path, tmp_path: Path) -> Settings:
    """Builds the settings of a test whose data directory starts as a copy of another one.

    For modules that seed once (``module_data``): the database changes of a test are rolled back,
    its files are not, so every test writes into its own copy of the seeded files.

    :param database_url: URL of the test database.
    :param source: Data directory filled once for the module.
    :param tmp_path: Temporary directory of the test, receives the copy.
    :return: Settings with fixed test values and the copy as data directory.
    """
    data_dir = tmp_path / "data"
    shutil.copytree(source, data_dir)
    return build_settings(database_url, data_dir)


@pytest.fixture
def settings(database_url: str, tmp_path: Path, migrated_engine: Engine) -> Settings:
    """Settings for the test app, with the uploaded files in the directory of the test.

    The settings point to the database of the worker, so they need it migrated: a test that
    starts its own app from them (``create_app`` with the lifespan) may be the first one a
    worker runs (#288).

    :param database_url: URL of the test database
    :param tmp_path: temporary directory of the test, holds the uploaded files
    :param migrated_engine: Engine of the migrated test database, only to have it created
    :return: settings with fixed test values
    """
    return build_settings(database_url, tmp_path / "data")


@dataclass(frozen=True)
class SharedApp:
    """The app built once per worker, with what a test may change on it as it was built.

    :param app: The app.
    :param state: Copy of ``app.state`` right after ``create_app``.
    :param routes: Routes right after ``create_app``, tests may add their own.
    """

    app: FastAPI
    state: dict[str, Any]
    routes: list[BaseRoute]

    @classmethod
    def build(cls, settings: Settings) -> "SharedApp":
        """Builds the app and remembers its state and routes.

        Starlette keeps ``app.state`` in the private ``_state`` dict and offers no public way to
        copy or clear it; check here first after a Starlette update.

        :param settings: Settings of the build.
        :return: The app with copies of its state and routes.
        """
        built = create_app(settings)
        return cls(built, dict(built.state._state), list(built.router.routes))

    def restore(self, settings: Settings) -> FastAPI:
        """Puts state, routes and settings back to the build, without touching the overrides.

        Also used by a client that runs the lifespan outside a test (``module_client``): the
        lifespan then sees the state of the build, not what the previous test left on the
        shared app, such as a dead session factory or settings that start workers (#781).

        :param settings: Settings to apply, neutral ones when no test supplies its own.
        :return: The app.
        """
        app = self.app
        app.state._state.clear()
        app.state._state.update(self.state)
        app.router.routes[:] = self.routes
        app.openapi_schema = None
        apply_settings(app, settings)
        return app

    def reset(self, settings: Settings, db_session: Session) -> FastAPI:
        """Puts the app back to how ``create_app`` left it, with the settings of a test.

        :param settings: Settings of the test, applied with ``apply_settings``.
        :param db_session: Session handed to the routes instead of ``get_db``.
        :return: The app.
        """
        app = self.restore(settings)
        app.dependency_overrides.clear()
        app.dependency_overrides[get_db] = lambda: db_session
        return app


@pytest.fixture(scope="session")
def shared_app(
    database_url: str, tmp_path_factory: pytest.TempPathFactory, migrated_engine: Engine
) -> Iterator[SharedApp]:
    """Builds the app once per worker.

    ``create_app`` resolves the dependencies of about 470 routes, which took about a second;
    built for every test that was most of the run time of the suite (#348).

    :param database_url: URL of the test database.
    :param tmp_path_factory: Factory for the data directory of the build, every test replaces it.
    :param migrated_engine: Engine of the migrated test database, only to have it created.
    :return: Iterator yielding the app with a copy of its state and routes, its engine is
        disposed after the run.
    """
    shared = SharedApp.build(build_settings(database_url, tmp_path_factory.mktemp("data")))
    yield shared
    shared.state["engine"].dispose()


@pytest.fixture
def app(shared_app: SharedApp, settings: Settings, db_session: Session) -> Iterator[FastAPI]:
    """Hands the shared app to a test as if it had been built for it alone.

    State, routes and dependency overrides go back to how ``create_app`` left them, then the
    settings of the test are applied (``SharedApp.reset``): a test may replace settings, session
    factory or token verifier, or add a route, without the next test seeing it. Middleware keeps
    the values of the build, tests that need other ones build an app of their own.

    :param shared_app: The app built once per worker.
    :param settings: Settings of the test.
    :param db_session: Session of the test transaction, handed to the routes instead of
        ``get_db``.
    :return: Iterator yielding the app.
    """
    app = shared_app.reset(settings, db_session)
    yield app
    app.dependency_overrides.clear()


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    """Starts a test client for the app.

    :param app: App under test.
    :return: Iterator yielding the client.
    """
    with TestClient(app) as test_client:
        yield test_client
