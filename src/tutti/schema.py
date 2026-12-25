# SPDX-License-Identifier: AGPL-3.0-or-later
"""Compares the schema of the database with the migrations this code ships with, and rebuilds it.

With several instances the migrations run once as a step of their own (``scripts/start.sh
migrate``) instead of at every start. The readiness check (``/health/ready``) uses this module to
keep an instance out of the load balancer while the database is behind its code.

A database ahead of the code does not count as a problem (#370): during a rolling update the
migration runs first, and the old instances keep serving until the new ones are ready. That relies
on migrations being backwards compatible (expand/contract, ``docs/architektur/skalierung.md``). A
revision the code does not know cannot be one of its ancestors, so it is taken as newer.
"""

import logging
from functools import lru_cache
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# The migrations lie next to src/ in the repository and in the image (/app/alembic)
MIGRATIONS = Path(__file__).resolve().parents[2] / "alembic"

# Only one process migrates or rebuilds a database at a time; the number is arbitrary, no other
# lock uses it
MIGRATION_LOCK = 0x7475_7474_696D_6967
# ``ALTER TABLE`` waits for running queries and everybody else then waits behind it. Better give up
# (the transaction rolls back, the next start tries again) than hold up all readers for long.
MIGRATION_LOCK_TIMEOUT = "15s"


def take_migration_lock(connection: Connection) -> None:
    """Waits until no other process migrates this database and keeps the others out (#1097).

    :param connection: Connection in a transaction, the lock ends with it.
    """
    connection.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": MIGRATION_LOCK})


def begin_migration(connection: Connection) -> None:
    """Prepares a transaction for migrations; the current revision must be read after this.

    :param connection: Connection in a transaction, lock and timeout end with it.
    """
    take_migration_lock(connection)
    # Not before: waiting for another migration may take as long as that one takes
    connection.execute(
        text("SELECT set_config('lock_timeout', :limit, true)"), {"limit": MIGRATION_LOCK_TIMEOUT}
    )


def _script() -> ScriptDirectory | None:
    """Opens the shipped migrations.

    :return: The script directory, ``None`` when the migrations are not next to the code.
    """
    if not (MIGRATIONS / "versions").is_dir():
        logger.warning("Migrations not found at %s, the schema check is skipped", MIGRATIONS)
        return None
    return ScriptDirectory(str(MIGRATIONS))


@lru_cache
def expected_heads() -> frozenset[str] | None:
    """Reads the newest revisions of the shipped migrations once.

    :return: The head revisions, ``None`` when the migrations are not next to the code.
    """
    script = _script()
    return None if script is None else frozenset(script.get_heads())


@lru_cache
def known_revisions() -> frozenset[str]:
    """Reads every revision of the shipped migrations once.

    :return: All revision ids, empty when the migrations are not next to the code.
    """
    script = _script()
    return frozenset() if script is None else frozenset(r.revision for r in script.walk_revisions())


def schema_problem(db: Session) -> str | None:
    """Tells whether the database is ready for this code.

    Ready means: every revision in ``alembic_version`` is either a head of this code or one it
    does not know (newer, from a later image). A known revision that is not a head means the
    database is behind, and so does a missing head when all revisions are known.

    :param db: Database session.
    :return: ``None`` when it is, otherwise ``schema`` (migrations missing).
    :raises sqlalchemy.exc.OperationalError: When the database cannot be reached.
    """
    heads = expected_heads()
    db.execute(text("SELECT 1"))
    if heads is None:
        return None
    try:
        current = frozenset(db.scalars(text("SELECT version_num FROM alembic_version")))
    except DBAPIError:
        db.rollback()
        return "schema"
    if current == heads:
        return None
    newer = current - known_revisions()
    if newer and current - newer <= heads:
        _report_newer(newer)
        return None
    return "schema"


@lru_cache
def _report_newer(revisions: frozenset[str]) -> None:
    """Logs once per set of revisions that the database is ahead of this code.

    A revision from another branch (a development database after switching branches) looks the
    same as a newer one; the log line tells the operator why the instance is ready anyway.

    :param revisions: Revisions in the database the shipped migrations do not know.
    """
    logger.info(
        "Database has revisions this code does not know (%s), taken as newer; ready",
        ", ".join(sorted(revisions)),
    )


def _alembic_config(database_url: str) -> Config:
    """Builds the configuration of the shipped migrations without alembic.ini.

    No alembic.ini, so the logging of the app stays as it is.

    :param database_url: URL of the database.
    :return: The configuration.
    :raises FileNotFoundError: when the migrations are not next to the code.
    """
    if not MIGRATIONS.is_dir():
        raise FileNotFoundError(MIGRATIONS)
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS))
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    return config


def upgrade_to_head(database_url: str) -> None:
    """Migrates a database to the newest revision, as ``alembic upgrade head`` does.

    :param database_url: URL of the database.
    :raises FileNotFoundError: when the migrations are not next to the code.
    """
    command.upgrade(_alembic_config(database_url), "head")


def rebuild_schema(engine: Engine, database_url: str) -> None:
    """Drops the schema ``public`` with everything in it and builds it again by the migrations.

    Afterwards the database looks like a fresh installation, also for tables, functions and
    extensions added by later migrations. Used by the demo reset (#256) and the factory reset
    (#531). Dropping and migrating share one transaction (``alembic/env.py`` takes the connection
    from ``config.attributes``): if a migration fails, the old schema with its data is still
    there. The database user needs to own the schema ``public`` (the owner of the database
    does), as for the migrations. The pool of the engine is emptied, its connections may still
    know the old tables.

    :param engine: Engine of the database; no connection of it may hold a transaction.
    :param database_url: URL of the same database, for the migrations.
    :raises FileNotFoundError: when the migrations are not next to the code.
    """
    config = _alembic_config(database_url)
    with engine.begin() as connection:
        # Before anything is dropped, so a container that starts meanwhile waits for the result
        take_migration_lock(connection)
        connection.execute(text("DROP SCHEMA public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
    engine.dispose()
