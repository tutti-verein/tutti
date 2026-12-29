# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0176 (the books as a level of their own, #1388)."""

from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

from tests.conftest import REPOSITORY_ROOT, recreate_database

BEFORE = "0175"
AFTER = "0176"

A, B, FRIENDS = (f"00000000-0000-0000-0000-0000000000{end}" for end in ("aa", "bb", "ff"))
# Books with a closed year and entries up to its end locked, as a club has them after some years
CLUB = """
INSERT INTO accounts (id, name, state, created_at) VALUES ('{0}', 'Verein', 'active', now());
INSERT INTO accounting_settings (account_id, created_at, updated_at) VALUES ('{0}', now(), now());
INSERT INTO accounting_ledger_accounts (id, account_id, number, name, kind, created_at, updated_at)
VALUES ('{0}', '{0}', '18000', 'Bank', 'money', now(), now());
INSERT INTO accounting_money_accounts (id, account_id, ledger_account_id, name, kind, created_at,
    updated_at)
VALUES ('{0}', '{0}', '{0}', 'Vereinskonto', 'bank', now(), now());
INSERT INTO accounting_fiscal_years (id, account_id, name, starts_on, ends_on, created_at,
    updated_at)
VALUES ('{0}', '{0}', '2025', '2025-01-01', '2025-12-31', now(), now());
INSERT INTO accounting_opening_balances (id, account_id, fiscal_year_id, money_account_id, amount,
    created_at, updated_at)
VALUES ('{0}', '{0}', '{0}', '{0}', 100, now(), now());
"""
ENTRY = """
INSERT INTO accounting_entries (id, account_id, fiscal_year_id, number, status, booked_on, text,
    money_account_id, direction, amount, created_at, updated_at)
VALUES (gen_random_uuid(), '{0}', '{0}', {1}, 'booked', '2025-0{1}-01', 'Beitrag', '{0}', 'in', 10,
    now(), now());
"""
LOG = """
INSERT INTO accounting_audit_log (id, account_id, occurred_at, action, object_kind, data)
VALUES (gen_random_uuid(), '{0}', now(), 'locked', 'fiscal_year', '{{"until": "2025-12-31"}}');
"""
LOCK = """
UPDATE accounting_settings SET locked_until = '2025-12-31' WHERE account_id = '{0}';
UPDATE accounting_entries SET locked_at = now() WHERE account_id = '{0}';
UPDATE accounting_fiscal_years SET status = 'closed', closed_at = now() WHERE account_id = '{0}';
"""
BROKEN_ROWS = """
SELECT count(*) FROM accounting_audit_log
WHERE hash <> accounting_audit_hash(prev_hash, {0}, seq, occurred_at, actor_id, actor_name, action,
    object_kind, object_id, label, data)
"""


@pytest.fixture
def migration_database(database_url: str) -> Iterator[tuple[Config, Engine]]:
    """Creates an empty database for the migration test and drops it afterwards.

    :param database_url: URL of the shared test database; the new one gets a suffix.
    :return: Iterator yielding the Alembic config and an engine of the new database.
    """
    url = make_url(database_url)
    own = url.set(database=f"{url.database}_m0176").render_as_string(hide_password=False)
    recreate_database(own)
    config = Config(REPOSITORY_ROOT / "alembic.ini")
    config.set_main_option("script_location", str(REPOSITORY_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", own.replace("%", "%%"))
    engine = create_engine(own)
    yield config, engine
    engine.dispose()
    maintenance = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with maintenance.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{make_url(own).database}" WITH (FORCE)'))
    maintenance.dispose()


def tables_of(db: Connection) -> list[str]:
    """Lists the tables that hang on the books.

    :param db: Connection to the migrated database.
    :return: Their names.
    """
    query = (
        "SELECT table_name FROM information_schema.columns WHERE column_name = 'books_id' "
        "AND table_name LIKE 'accounting_%' ORDER BY table_name"
    )
    return list(db.execute(text(query)).scalars())


def test_locked_books_come_along_and_go_on(migration_database: tuple[Config, Engine]) -> None:
    """Every row gets the main books, the lock and the log hold, both versions of the app write."""
    config, engine = migration_database
    command.upgrade(config, BEFORE)
    with engine.begin() as db:
        for club in (A, B):
            db.exec_driver_sql(CLUB.format(club))
            for number in (1, 2):
                db.exec_driver_sql(ENTRY.format(club, number))
                db.exec_driver_sql(LOG.format(club))
            db.exec_driver_sql(LOCK.format(club))

    command.upgrade(config, AFTER)

    with engine.begin() as db:
        accounts = db.execute(text("SELECT id FROM accounts")).scalars().all()
        assert set(db.execute(text("SELECT id FROM accounting_books")).scalars()) == set(accounts)
        tables = tables_of(db)
        assert len(tables) == 36
        for table in tables:
            wrong = f"SELECT count(*) FROM {table} WHERE books_id <> account_id"
            assert db.scalar(text(wrong)) == 0, table
        assert db.scalar(text("SELECT count(*) FROM accounting_entries")) == 4
        assert db.scalar(text(BROKEN_ROWS.format("books_id"))) == 0

        # An instance of the version before names only the account, the new one only the books
        db.exec_driver_sql(LOG.format(A))
        db.exec_driver_sql(LOG.format(A).replace("account_id", "books_id"))
        rows = db.execute(
            text(
                f"SELECT seq, account_id = books_id FROM accounting_audit_log "
                f"WHERE books_id = '{A}' ORDER BY seq"
            )
        )
        assert rows.tuples().all() == [(seq, True) for seq in (1, 2, 3, 4)]
        assert db.scalar(text(BROKEN_ROWS.format("books_id"))) == 0
    for column in ("account_id", "books_id"):
        with pytest.raises(DBAPIError, match="The books are locked"), engine.begin() as db:
            db.exec_driver_sql(ENTRY.format(A, 3).replace("account_id", column, 1))

    # A new account has its books at once
    with engine.begin() as db:
        db.exec_driver_sql(
            "INSERT INTO accounts (id, name, state, created_at) "
            f"VALUES ('{FRIENDS}', 'Neu', 'active', now())"
        )
        assert db.scalar(text(f"SELECT id = account_id FROM accounting_books WHERE id='{FRIENDS}'"))


def test_the_way_back_is_closed_by_further_books(
    migration_database: tuple[Config, Engine],
) -> None:
    """Books of a second legal entity would mix with those of the club, so they have to go first."""
    config, engine = migration_database
    command.upgrade(config, BEFORE)
    with engine.begin() as db:
        db.exec_driver_sql(CLUB.format(A))
        db.exec_driver_sql(LOG.format(A))
    command.upgrade(config, AFTER)
    with engine.begin() as db:
        db.exec_driver_sql(
            "INSERT INTO accounting_books (id, account_id, name, created_at, updated_at) "
            f"VALUES ('{FRIENDS}', '{A}', 'Förderverein', now(), now())"
        )
        # The same number as in the books of the club
        db.exec_driver_sql(
            "INSERT INTO accounting_ledger_accounts (id, books_id, number, name, kind, created_at, "
            f"updated_at) VALUES ('{FRIENDS}', '{FRIENDS}', '18000', 'Bank', 'money', now(), now())"
        )
        owner = "SELECT account_id::text FROM accounting_ledger_accounts WHERE books_id = "
        assert db.scalar(text(f"{owner}'{FRIENDS}'")) == A

    with pytest.raises(RuntimeError, match="1 sets of books"):
        command.downgrade(config, BEFORE)

    with engine.begin() as db:
        db.exec_driver_sql("DELETE FROM accounting_ledger_accounts WHERE books_id <> account_id")
        db.exec_driver_sql("DELETE FROM accounting_books WHERE id <> account_id")
    command.downgrade(config, BEFORE)
    with engine.begin() as db:
        assert tables_of(db) == []
        db.exec_driver_sql(LOG.format(A))
        assert db.scalar(text("SELECT max(seq) FROM accounting_audit_log")) == 2
        assert db.scalar(text(BROKEN_ROWS.format("account_id"))) == 0
    command.upgrade(config, AFTER)
