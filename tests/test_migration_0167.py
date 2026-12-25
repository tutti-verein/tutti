# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0167 (entries of a stocktaking that were on the list from the start, #1148)."""

from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url

from tests.conftest import REPOSITORY_ROOT, recreate_database

BEFORE = "0166"
AFTER = "0167"

A = "00000000-0000-0000-0000-0000000000aa"
# The whole inventory, and a count of one area; both start on 10 January at noon
WHOLE = "00000000-0000-0000-0000-0000000000c1"
AREA = "00000000-0000-0000-0000-0000000000c2"
SETUP = f"""
INSERT INTO accounts (id, name, state, created_at) VALUES ('{A}', 'A', 'active', now());
INSERT INTO groups (id, account_id, slug, name, print_primary_color, print_accent_color,
    print_font, created_at)
VALUES ('{A}', '{A}', 'a', 'A', '#000000', '#000000', 'serif', now());
INSERT INTO inventory_counts (id, group_id, area, started_at, updated_at)
VALUES ('{WHOLE}', '{A}', NULL, '2026-01-10 12:00+00', now()),
    ('{AREA}', '{A}', 'clothing', '2026-01-10 12:00+00', now());
"""
ITEM = f"""
INSERT INTO inventory_items (id, group_id, number, name, area, details, quantity, unit, condition,
    created_at, updated_at)
VALUES (:item, '{A}', :number, :number, 'clothing', '{{}}', :quantity, 'Stück', 'good',
    :created, now())
"""
LOAN = f"""
INSERT INTO loans (id, group_id, kind, object_id, recipient_kind, recipient_name, issued_on,
    returned_on, quantity, stock, created_at)
VALUES (gen_random_uuid(), '{A}', 'inventar.item', :item, 'text', 'Max Muster', :issued,
    :returned, :quantity, true, now())
"""
ENTRY = """
INSERT INTO inventory_count_entries (id, count_id, item_id, number, name, unit, single,
    expected_quantity)
VALUES (gen_random_uuid(), :count, :item, :number, :number, 'Stück', :single, :expected)
"""


@pytest.fixture
def migration_database(database_url: str) -> Iterator[tuple[Config, Engine]]:
    """Creates an empty database for the migration test and drops it afterwards.

    :param database_url: URL of the shared test database; the new one gets a suffix.
    :return: Iterator yielding the Alembic config and an engine of the new database.
    """
    url = make_url(database_url)
    own = url.set(database=f"{url.database}_m0167").render_as_string(hide_password=False)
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


def test_entries_without_a_target_are_told_apart(
    migration_database: tuple[Config, Engine],
) -> None:
    """A stock that was out completely was on the list, an item found on top was not."""
    config, engine = migration_database
    command.upgrade(config, BEFORE)
    # Number, count, quantity, item created, single, target, loans (issued, returned, units)
    before, after = "2026-01-01", "2026-01-11"
    entries: list[
        tuple[str, str, int, str | None, bool, int, list[tuple[str, str | None, int]]]
    ] = [
        ("with a target", AREA, 5, before, False, 5, []),
        ("still out", AREA, 5, before, False, 0, [("2026-01-02", None, 5)]),
        # Three units came back after the start as a loan of their own
        (
            "back in parts",
            AREA,
            5,
            before,
            False,
            0,
            [("2026-01-02", None, 2), ("2026-01-02", after, 3)],
        ),
        ("back before", AREA, 5, before, False, 0, [("2026-01-02", "2026-01-05", 5)]),
        ("partly out", AREA, 5, before, False, 0, [("2026-01-02", None, 4)]),
        ("issued later", AREA, 5, before, False, 0, [(after, None, 5)]),
        ("single", AREA, 1, before, True, 0, [("2026-01-02", None, 1)]),
        ("deleted", AREA, 5, None, False, 0, []),
        ("whole inventory", WHOLE, 5, before, False, 0, []),
        ("bought later", WHOLE, 5, after, False, 0, []),
    ]
    with engine.begin() as db:
        db.exec_driver_sql(SETUP)
        for number, count, quantity, created, single, expected, loans in entries:
            item = db.scalar(text("SELECT gen_random_uuid()")) if created else None
            if created:
                values = {"item": item, "number": number, "quantity": quantity, "created": created}
                db.execute(text(ITEM), values)
            for issued, returned, units in loans:
                values = {"item": item, "issued": issued, "returned": returned, "quantity": units}
                db.execute(text(LOAN), values)
            values = {"count": count, "item": item, "number": number}
            db.execute(text(ENTRY), {**values, "single": single, "expected": expected})

    command.upgrade(config, AFTER)

    with engine.begin() as db:
        listed = db.execute(text("SELECT number FROM inventory_count_entries WHERE listed"))
        assert set(listed.scalars()) == {
            "with a target",
            "still out",
            "back in parts",
            "whole inventory",
        }
    command.downgrade(config, BEFORE)
