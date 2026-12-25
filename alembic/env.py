# SPDX-License-Identifier: AGPL-3.0-or-later
"""Alembic environment: runs the migrations online against the configured database.

``Base.metadata`` serves as target, so ``alembic revision --autogenerate`` and the
test that compares models and migrations see every table. A caller may hand in an open
connection as ``config.attributes["connection"]`` (``schema.rebuild_schema``); the migrations then
run inside its transaction, so a failure also rolls back what the caller did before.
"""

import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool

from tutti.db import make_engine, wait_for_database
from tutti.models import Base
from tutti.schema import begin_migration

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


def run_migrations() -> None:
    """Runs the pending migrations in one transaction.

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
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
        with context.begin_transaction():
            begin_migration(connection)
            context.run_migrations()


run_migrations()
