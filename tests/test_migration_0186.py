# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0186 (change log of the group, #1458)."""

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

# The fixture works for any migration, the database it creates is dropped after each test
from tests.test_migration_0176 import migration_database  # noqa: F401

BEFORE = "0185"
AFTER = "0186"

GROUP = """
INSERT INTO accounts (id, name, state, created_at)
VALUES ('00000000-0000-0000-0000-000000000001', 'Verein', 'active', now());
INSERT INTO groups (id, slug, name, account_id, print_primary_color, print_accent_color, print_font,
    created_at)
VALUES ('00000000-0000-0000-0000-000000000002', 'kapelle', 'Kapelle',
    '00000000-0000-0000-0000-000000000001', '#000000', '#000000', 'sans', now());
"""
ROLE = """
WITH role AS (
    INSERT INTO roles (id, group_id, name)
    VALUES (gen_random_uuid(), '00000000-0000-0000-0000-000000000002', '{0}') RETURNING id
)
INSERT INTO role_permissions (role_id, permission) SELECT id, '{1}' FROM role
"""
EVENT = """
INSERT INTO object_events (id, group_id, kind, object_id, event, occurred_at, data)
VALUES (gen_random_uuid(), '00000000-0000-0000-0000-000000000002', 'noten.score_set',
    gen_random_uuid(), 'created', now(), '{}')
"""
HOLDERS = (
    "SELECT r.name FROM roles r JOIN role_permissions p ON p.role_id = r.id "
    "WHERE p.permission = 'gruppe.protokoll'"
)


def test_only_roles_that_give_rights_get_the_new_one(
    migration_database: tuple[Config, Engine],  # noqa: F811
) -> None:
    """Older entries stay without an origin, the version before writes on, the way back works."""
    config, engine = migration_database
    command.upgrade(config, BEFORE)
    with engine.begin() as db:
        db.exec_driver_sql(GROUP)
        db.exec_driver_sql(ROLE.format("Geschäftsführung", "gruppe.rollen"))
        db.exec_driver_sql(ROLE.format("Webteam", "gruppe.verwalten"))
        db.exec_driver_sql(EVENT)

    command.upgrade(config, AFTER)

    with engine.begin() as db:
        assert db.scalars(text(HOLDERS)).all() == ["Geschäftsführung"]
        # An instance of the version before does not name the origin
        db.exec_driver_sql(EVENT)
        assert db.scalars(text("SELECT origin FROM object_events")).all() == [None, None]
    with pytest.raises(DBAPIError, match="ck_object_events_origin"), engine.begin() as db:
        db.exec_driver_sql("UPDATE object_events SET origin = 'fax'")

    command.downgrade(config, BEFORE)

    with engine.begin() as db:
        assert db.scalars(text(HOLDERS)).all() == []
        assert db.scalars(text("SELECT count(*) FROM object_events")).one() == 2
