# SPDX-License-Identifier: AGPL-3.0-or-later
"""Alembic environment: runs the migrations online against the configured database.

``Base.metadata`` serves as target, so ``alembic revision --autogenerate`` and the
test that compares models and migrations see every table. A caller may hand in an open
connection as ``config.attributes["connection"]`` (``schema.rebuild_schema``); the migrations then
run inside its transaction, so a failure also rolls back what the caller did before.

An empty database is built with one transaction per migration (#1393): a transaction keeps a lock
on every table and index it creates, and all migrations together would need more of them than
Postgres has room for one day (``max_locks_per_transaction``). A database that has a revision gets
its pending migrations in one transaction, so a failed update leaves it as it was.
"""

import os
from logging.config import fileConfig

from alembic import context
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, pool

from tutti.db import make_engine, wait_for_database
from tutti.models import Base
from tutti.schema import begin_migration, take_migration_lock

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)


def read_database_url() -> str:
    """Finds the database URL: alembic.ini first, then ``DATABASE_URL``, then the settings.

    The settings are imported only when needed, because they require further variables
    that a plain migration run does not have.

    :return: SQLAlchemy URL of the database to migrate.
    """
    configured_url = config.get_main_option("sqlalchemy.url")
    if configured_url:
        return configured_url
    if "DATABASE_URL" in os.environ:
        return os.environ["DATABASE_URL"]

    from tutti.config import get_settings

    return get_settings().database_url


def is_empty(engine: Engine) -> bool:
    """Tells whether no migration has run in the database yet.

    Only the revision counts. In a database with foreign tables a migration may fail later on; the
    ones before it stay then, the foreign tables are not touched.

    :param engine: Engine of the database.
    :return: ``True`` without a revision.
    """
    with engine.connect() as connection:
        return not MigrationContext.configure(connection).get_current_heads()


def build_empty_database(engine: Engine) -> None:
    """Runs the migrations with one transaction each, for a database that holds no data yet.

    A second connection holds the lock against other processes meanwhile, because the one of the
    migrations ends with each of them. It stays in a transaction instead of locking for its session,
    which also works behind a pooler that hands out connections per transaction.

    Whoever waited for the lock finds the database built and has nothing left to do. After an
    interruption the finished migrations stay, the next start runs the rest.

    :param engine: Engine of the database, without a pool.
    """
    with engine.begin() as guard:
        take_migration_lock(guard)
        with engine.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=Base.metadata,
                compare_type=True,
                transaction_per_migration=True,
            )
            with context.begin_transaction():
                context.run_migrations()


def run_migrations() -> None:
    """Runs the pending migrations, in one transaction unless the database is empty.

    Without a connection in ``config.attributes`` it connects to the database of
    ``read_database_url`` and opens the transaction itself. With one (``schema.rebuild_schema``)
    it uses that connection and joins its open transaction, so the caller commits or rolls back
    the migrations together with what it did before.

    Of several processes that start at once the first one migrates, the others wait for it and then
    find nothing left to do (#1097).
    """
    shared = config.attributes.get("connection")
    if shared is not None:
        # The caller's transaction is open, begin_transaction joins it instead of starting one
        context.configure(connection=shared, target_metadata=Base.metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()
        return
    # Same connect timeout and keepalives as the app (#142)
    engine = make_engine(read_database_url(), poolclass=pool.NullPool)
    wait_for_database(engine)
    if is_empty(engine):
        build_empty_database(engine)
        return
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
        with context.begin_transaction():
            begin_migration(connection)
            context.run_migrations()


run_migrations()
