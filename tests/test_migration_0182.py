# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0182 (the address book of the committee becomes the one of the group, #1435)."""

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, inspect, text

# The fixture works for any migration, the database it creates is dropped after each test
from tests.test_migration_0176 import A, migration_database  # noqa: F401

BEFORE = "0181"
AFTER = "0182"

LETTER = """
INSERT INTO accounts (id, name, state, created_at) VALUES ('{0}', 'Verein', 'active', now());
INSERT INTO groups (id, account_id, slug, name, print_primary_color, print_accent_color,
    print_font, created_at)
VALUES ('{0}', '{0}', 'beispiel', 'Beispiel', '#000000', '#000000', 'sans', now());
INSERT INTO committee_addresses (id, group_id, name, note, created_at, updated_at)
VALUES ('{0}', '{0}', 'Brassband Musterhausen', 'Nur intern', now(), now());
INSERT INTO committee_letters (id, group_id, subject, written_on, created_at, updated_at)
VALUES ('{0}', '{0}', 'Einladung', current_date, now(), now());
INSERT INTO committee_letter_recipients (id, group_id, letter_id, position, address_id, name,
    created_at, updated_at)
VALUES ('{0}', '{0}', '{0}', 0, '{0}', 'Brassband Musterhausen', now(), now());
"""

RECIPIENTS = "SELECT address_id::text FROM committee_letter_recipients"


def test_entries_and_the_links_of_the_letters_stay(
    migration_database: tuple[Config, Engine],  # noqa: F811
) -> None:
    """Nothing is copied: only names change, there and back, and the foreign key still works."""
    config, engine = migration_database
    command.upgrade(config, BEFORE)
    with engine.begin() as db:
        db.exec_driver_sql(LETTER.format(A))

    command.upgrade(config, AFTER)

    assert not inspect(engine).has_table("committee_addresses")
    with engine.connect() as db:
        entries = db.execute(text("SELECT id::text, name, note FROM addresses")).tuples().all()
        assert entries == [(A, "Brassband Musterhausen", "Nur intern")]
        assert db.scalars(text(RECIPIENTS)).all() == [A]

    command.downgrade(config, BEFORE)
    assert not inspect(engine).has_table("addresses")
    command.upgrade(config, AFTER)

    with engine.begin() as db:
        assert db.scalars(text(RECIPIENTS)).all() == [A]
        db.exec_driver_sql("DELETE FROM addresses")
        assert db.scalars(text(RECIPIENTS)).all() == [None]
