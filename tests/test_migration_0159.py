# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0159 (erased and deleted people of the card index, #1067)."""

from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url

from tests.conftest import REPOSITORY_ROOT, recreate_database

BEFORE = "0158"
AFTER = "0159"

A = "00000000-0000-0000-0000-0000000000aa"
# The first person of the card index and one deleted long ago
ONE = "00000000-0000-0000-0000-000000000001"
# One who got new data after the erasure
BACK = "00000000-0000-0000-0000-000000000002"
GONE = "00000000-0000-0000-0000-000000000009"
SETUP = f"""
INSERT INTO accounts (id, name, state, created_at) VALUES ('{A}', 'A', 'active', now());
INSERT INTO groups (id, account_id, slug, name, print_primary_color, print_accent_color,
    print_font, created_at)
VALUES ('{A}', '{A}', 'a', 'A', '#000000', '#000000', 'serif', now());
INSERT INTO users (id, oidc_subject, display_name, is_admin, created_at, last_login_at)
VALUES ('{A}', 's', 'Erika', false, now(), now());
INSERT INTO register_values (id, account_id, kind, name, position, meaning)
VALUES ('{A}', '{A}', 'status', 'Aktiv', 0, 'active');
INSERT INTO register_people (id, account_id, member_number, street, erased_on, user_id,
    created_at, updated_at)
SELECT ('00000000-0000-0000-0000-00000000000' || n)::uuid, '{A}', n, street, '2026-01-01', login,
    now(), now()
FROM (VALUES ('1', '', '{A}'::uuid), ('2', 'Neuweg 2', NULL), ('3', '', NULL), ('4', '', NULL))
    AS v (n, street, login);
INSERT INTO register_contacts (id, person_id, kind, value, scope, sharing, position)
VALUES (gen_random_uuid(), '00000000-0000-0000-0000-000000000003', 'email', 'x@example.org',
    'private', 'intern', 0);
INSERT INTO register_status_periods (id, person_id, value_id, valid_from, counts_for_honours)
VALUES (gen_random_uuid(), '00000000-0000-0000-0000-000000000004', '{A}', '2026-05-01', true);
INSERT INTO object_events (id, group_id, kind, object_id, event, occurred_at, data, note)
SELECT gen_random_uuid(), '{A}', kind, object::uuid, event, now(), data::jsonb, 'Notiz'
FROM (VALUES
  ('mitglieder.person', '{ONE}', 'updated', '{{"city": ["A", "B"], "statuses": ["C", "D"]}}'),
  ('mitglieder.person', '{BACK}', 'updated', '{{"city": ["A", "B"]}}'),
  ('mitglieder.person', '{GONE}', 'updated', '{{"city": ["A", "B"]}}'),
  ('mitglieder.person', '{GONE}', 'deleted', '{{"member_number": "9"}}'),
  ('noten.score_set', '{GONE}', 'updated', '{{"title": ["A", "B"]}}')
) AS v (kind, object, event, data);
"""


@pytest.fixture
def migration_database(database_url: str) -> Iterator[tuple[Config, Engine]]:
    """Creates an empty database for the migration test and drops it afterwards.

    :param database_url: URL of the shared test database; the new one gets a suffix.
    :return: Iterator yielding the Alembic config and an engine of the new database.
    """
    url = make_url(database_url)
    own = url.set(database=f"{url.database}_m0159").render_as_string(hide_password=False)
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


def test_new_data_reopen_and_deleted_people_lose_their_history(
    migration_database: tuple[Config, Engine],
) -> None:
    """Only the person without new data stays erased; they keep the chronicle, others everything."""
    config, engine = migration_database
    command.upgrade(config, BEFORE)
    with engine.begin() as db:
        db.exec_driver_sql(SETUP)

    command.upgrade(config, AFTER)

    with engine.begin() as db:
        people = db.execute(
            text("SELECT member_number, erased_on IS NOT NULL, user_id FROM register_people")
        ).tuples()
        assert {number: (erased, login) for number, erased, login in people} == {
            "1": (True, None),
            "2": (False, None),
            "3": (False, None),
            "4": (False, None),
        }
        events = db.execute(
            text("SELECT kind, right(object_id::text, 1), event, data, note FROM object_events")
        ).tuples()
        assert {(kind, last, event): (data, note) for kind, last, event, data, note in events} == {
            ("mitglieder.person", "1", "updated"): (
                {"city": [None, None], "statuses": ["C", "D"]},
                None,
            ),
            ("mitglieder.person", "2", "updated"): ({"city": ["A", "B"]}, "Notiz"),
            ("mitglieder.person", "9", "updated"): ({"city": [None, None]}, None),
            ("mitglieder.person", "9", "deleted"): ({"member_number": "9"}, None),
            ("noten.score_set", "9", "updated"): ({"title": ["A", "B"]}, "Notiz"),
        }

    command.downgrade(config, BEFORE)
    command.upgrade(config, AFTER)
