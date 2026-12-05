# SPDX-License-Identifier: AGPL-3.0-or-later
# ruff: noqa: E501 (long SQL strings keep the inserts readable)
"""Migration 0062 (kinds and intervals of inspection per inventory category, #488).

The test database is migrated to 0061 only, filled with categories and items that carry
intervals, then upgraded to 0062. It checks ``_learn_intervals``: each category lists its own
default and the intervals of its items once, sorted, intervals out of range are left out, items
without a category keep their interval column. It needs its own database because the shared one
always sits at the newest revision.
"""

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.engine import make_url

from tests.conftest import REPOSITORY_ROOT, recreate_database


@pytest.fixture
def migration_database(database_url: str) -> Iterator[tuple[Config, Engine]]:
    """Creates an empty database for the migration test and drops it afterwards.

    :param database_url: URL of the shared test database; the new one gets a suffix.
    :return: Iterator yielding the Alembic config and an engine of the new database.
    """
    url = make_url(database_url)
    own = url.set(database=f"{url.database}_m0062").render_as_string(hide_password=False)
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


def run(db: Connection, sql: str, **params: Any) -> None:
    """Executes one statement.

    :param db: Connection.
    :param sql: SQL with ``:name`` parameters.
    :param params: Values of the parameters.
    """
    db.execute(text(sql), params)


def insert_item(
    db: Connection, group: uuid.UUID, category: uuid.UUID | None, number: str, months: int | None
) -> None:
    """Inserts a technology item with only the mandatory columns and an interval.

    :param db: Connection to the database at revision 0061.
    :param group: Owning group.
    :param category: Category of the item, ``None`` for none.
    :param number: Inventory number.
    :param months: Own interval of the item, ``None`` for none.
    """
    run(
        db,
        "INSERT INTO inventory_items (id, group_id, area, number, name, category_id, details, "
        "check_interval_months, created_at, updated_at, change_seq) VALUES (:i, :g, 'technology', "
        ":n, :n, :c, '{}'::jsonb, :m, now(), now(), 1)",
        i=uuid.uuid4(), g=group, n=number, c=category, m=months,
    )  # fmt: skip


def migrate_with(
    config: Config, engine: Engine, categories: dict[str, tuple[int | None, list[int | None]]]
) -> tuple[dict[str, tuple[Any, Any, Any]], dict[str, int | None]]:
    """Migrates to 0061, fills categories with items of the given intervals and upgrades to 0062.

    An item without category with interval 6 is added as well.

    :param config: Alembic config of the test database.
    :param engine: Engine of the test database.
    :param categories: Per category name its default interval and the intervals of its items.
    :return: ``check_kinds``, ``check_intervals`` and ``check_interval_months`` by category name,
        and the intervals of the items by number.
    """
    command.upgrade(config, "0061")
    with engine.begin() as db:
        account, group = uuid.uuid4(), uuid.uuid4()
        run(
            db,
            "INSERT INTO accounts (id, name, state, created_at) VALUES (:i, 'Test', 'active', now())",
            i=account,
        )
        run(
            db,
            "INSERT INTO groups (id, slug, name, print_primary_color, print_accent_color, "
            "print_font, created_at, account_id, change_seq, change_floor) VALUES (:i, 'beispielstadt', "
            "'Beispielstadt', '#000000', '#111111', 'x', now(), :a, 1, 1)",
            i=group, a=account,
        )  # fmt: skip
        for name, (default, intervals) in categories.items():
            category = uuid.uuid4()
            run(
                db,
                "INSERT INTO inventory_categories (id, group_id, area, name, number_prefix, position, "
                "created_at, check_interval_months) VALUES (:i, :g, 'technology', :n, 'T', 0, now(), :m)",
                i=category, g=group, n=name, m=default,
            )  # fmt: skip
            for number, months in enumerate(intervals):
                insert_item(db, group, category, f"{name}-{number}", months)
        insert_item(db, group, None, "ohne", 6)
    command.upgrade(config, "0062")
    with engine.connect() as db:
        rows = db.execute(
            text(
                "SELECT name, check_kinds, check_intervals, check_interval_months "
                "FROM inventory_categories"
            )
        ).all()
        items = db.execute(text("SELECT number, check_interval_months FROM inventory_items")).all()
    return (
        {
            row.name: (row.check_kinds, row.check_intervals, row.check_interval_months)
            for row in rows
        },
        {row.number: row.check_interval_months for row in items},
    )


def test_upgrade_lists_the_default_and_the_intervals_of_the_items(
    migration_database: tuple[Config, Engine],
) -> None:
    """Default and item intervals become the sorted list once; kinds start empty."""
    config, engine = migration_database
    stored, items = migrate_with(
        config,
        engine,
        {
            "Licht": (12, [24, 12, None, 6]),
            "Kabel": (None, [3, 3]),
            "Uniform": (None, [None]),
            "Ohne Gegenstände": (24, []),
        },
    )

    assert stored["Licht"] == ([], [6, 12, 24], 12)
    assert stored["Kabel"] == ([], [3], None)
    # A category without any interval stays without checks
    assert stored["Uniform"] == ([], [], None)
    assert stored["Ohne Gegenstände"] == ([], [24], 24)
    assert items["Licht-0"] == 24


def test_upgrade_leaves_out_intervals_out_of_range_and_keeps_items_without_category(
    migration_database: tuple[Config, Engine],
) -> None:
    """An interval over 120 months is not listed but stays at the item, as does an item without category."""
    config, engine = migration_database
    stored, items = migrate_with(config, engine, {"Alt": (None, [240, 12])})

    assert stored["Alt"] == ([], [12], None)
    assert items["Alt-0"] == 240
    assert items["ohne"] == 6
