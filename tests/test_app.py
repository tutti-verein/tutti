# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the app as a whole: health check, headers and database setup."""

import threading
import time
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import (
    Column,
    Engine,
    PrimaryKeyConstraint,
    Table,
    UniqueConstraint,
    create_engine,
    text,
)
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from tutti import db as database
from tutti.main import resolve_routes
from tutti.models import Base
from tutti.schema import begin_migration

REPOSITORY_ROOT = Path(__file__).parent.parent


def test_health_reports_ok(client: TestClient) -> None:
    """The health check answers ok while the database is reachable."""
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_pages_are_german_without_footer(client: TestClient) -> None:
    """Pages are marked as German; the source link left the footer for the changelog dialog."""
    response = client.get("/auth/logged-out")

    assert response.status_code == 200
    assert '<html lang="de"' in response.text
    assert "<footer" not in response.text


def test_responses_carry_security_headers(client: TestClient) -> None:
    """Every response carries the CSP and nosniff."""
    response = client.get("/auth/logged-out")

    assert "default-src 'self'" in response.headers["content-security-policy"]
    assert "frame-ancestors 'self'" in response.headers["content-security-policy"]
    assert response.headers["x-content-type-options"] == "nosniff"


def test_german_search_helpers_exist(db_session: Session) -> None:
    """The migrations provide the accent-free search function and German sorting."""
    normalized = db_session.scalar(text("SELECT f_unaccent('Märsche für Blasorchester')"))
    sorted_names = db_session.scalars(
        text(
            "SELECT name FROM (VALUES ('Zug'), ('Ärger'), ('Apfel')) AS t(name) "
            'ORDER BY name COLLATE "german"'
        )
    ).all()

    assert normalized == "Marsche fur Blasorchester"
    assert sorted_names == ["Apfel", "Ärger", "Zug"]


def alembic_config(database_url: str) -> Config:
    """Builds the Alembic configuration for the test database.

    :param database_url: URL of the test database.
    :return: The configuration, as the command line would read it.
    """
    config = Config(REPOSITORY_ROOT / "alembic.ini")
    config.set_main_option("script_location", str(REPOSITORY_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    return config


def test_models_match_the_migrations(migrated_engine: Engine, database_url: str) -> None:
    """``alembic check`` finds no difference between the models and the migrated schema."""
    command.check(alembic_config(database_url))


def leads_an_index(table: Table, column: Column) -> bool:
    """Tells whether the database can look up rows by a column alone.

    :param table: Table of the column.
    :param column: The column.
    :return: ``True`` when an index, a unique constraint or the primary key starts with it. A
        partial index counts only when it leaves out nothing but the empty values.
    """
    for constraint in table.constraints:
        keys = isinstance(constraint, (PrimaryKeyConstraint, UniqueConstraint))
        if keys and list(constraint.columns)[:1] == [column]:
            return True
    for index in table.indexes:
        where = index.dialect_options["postgresql"]["where"]
        whole = where is None or str(where) == f"{column.name} IS NOT NULL"
        if whole and index.expressions[0] is column:
            return True
    return False


def test_every_reference_to_a_membership_has_an_index() -> None:
    """The end of a membership finds the rows that name it without reading whole tables (#1262)."""
    references = [
        (table, key.parent)
        for table in Base.metadata.sorted_tables
        for key in table.foreign_keys
        if key.target_fullname == "memberships.id"
    ]

    assert references
    assert [
        f"{table.name}.{column.name}"
        for table, column in references
        if not leads_an_index(table, column)
    ] == []


def test_a_migration_waits_for_the_one_that_runs(
    migrated_engine: Engine, database_url: str
) -> None:
    """Of two containers that start at once the second finds nothing left to do (#1097)."""
    waiting = text(
        "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted "
        "AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
    )
    config = alembic_config(database_url)
    head = ScriptDirectory.from_config(config).get_revision("head")
    revision = text("UPDATE alembic_version SET version_num = :revision")
    failures: list[Exception] = []

    def upgrade() -> None:
        """Migrates like the second container."""
        try:
            command.upgrade(config, "head")
        except Exception as error:  # noqa: BLE001 - shown by the test
            failures.append(error)

    second = threading.Thread(target=upgrade)
    with migrated_engine.begin() as connection:
        connection.execute(revision, {"revision": head.down_revision})
    try:
        with migrated_engine.connect() as first:
            begin_migration(first)
            second.start()
            deadline = time.monotonic() + 10
            while not (seen := first.scalar(waiting)) and time.monotonic() < deadline:
                time.sleep(0.02)
            # What the first one did. Had the second read the revision before it waited, it would
            # now run the last migration again and fail
            first.execute(revision, {"revision": head.revision})
            first.commit()
        second.join(timeout=10)
    finally:
        with migrated_engine.begin() as connection:
            connection.execute(revision, {"revision": head.revision})

    assert seen == 1 and not second.is_alive()
    assert failures == []


def test_a_migration_does_not_wait_long_for_a_table(migrated_engine: Engine) -> None:
    """The limit holds for the transaction of the migration only."""
    with migrated_engine.connect() as connection:
        begin_migration(connection)
        during = connection.scalar(text("SHOW lock_timeout"))
        connection.rollback()
        after = connection.scalar(text("SHOW lock_timeout"))

    assert (during, after) == ("15s", "0")


def refused() -> OperationalError:
    """Builds the error of a database that does not listen yet.

    :return: The error as SQLAlchemy raises it.
    """
    return OperationalError("connect", {}, psycopg.OperationalError("connection refused"))


def test_start_waits_for_the_database(
    migrated_engine: Engine, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A database that comes up after the app does not end the start (#1097)."""
    engine = create_engine(database_url)
    real, calls = engine.connect, []

    def connect() -> object:
        """Refuses the first two connections."""
        calls.append(1)
        if len(calls) < 3:
            raise refused()
        return real()

    monkeypatch.setattr(engine, "connect", connect)
    monkeypatch.setattr(database, "DATABASE_RETRY_SECONDS", 0.0)
    database.wait_for_database(engine)
    engine.dispose()

    assert len(calls) == 3


def test_start_gives_up_without_a_database(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without a database the start ends with the error of the connection."""
    engine = create_engine("postgresql+psycopg://nobody@127.0.0.1:1/none")
    monkeypatch.setattr(database, "DATABASE_RETRY_SECONDS", 0.0)

    with pytest.raises(OperationalError):
        database.wait_for_database(engine, seconds=0.05)


def test_no_request_waits_for_the_building_of_routes(monkeypatch: pytest.MonkeyPatch) -> None:
    """After ``resolve_routes`` no request builds a route, also not one of a nested router."""
    # Private, so a change in FastAPI only breaks this test
    from fastapi.routing import _EffectiveRouteContext

    app, outer, inner = FastAPI(), APIRouter(prefix="/outer"), APIRouter(prefix="/inner")
    for router in (outer, inner):
        router.add_api_route("/page", lambda: "ok")
    outer.include_router(inner)
    app.include_router(outer)
    built: list[object] = []
    real = _EffectiveRouteContext.from_api_route
    monkeypatch.setattr(
        _EffectiveRouteContext,
        "from_api_route",
        lambda **given: built.append(given) or real(**given),
    )

    resolve_routes(app)
    before = len(built)
    client = TestClient(app)

    assert before == 2
    assert client.get("/outer/page").json() == client.get("/outer/inner/page").json() == "ok"
    assert client.get("/unknown").status_code == 404
    assert len(built) == before


def test_start_waits_and_resolves_routes(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    """The lifespan does both before the first request (#1097, #1108)."""
    steps: list[object] = []
    monkeypatch.setattr("tutti.main.wait_for_database", steps.append)
    monkeypatch.setattr("tutti.main.resolve_routes", steps.append)

    with TestClient(app):
        assert steps == [app.state.engine, app]
