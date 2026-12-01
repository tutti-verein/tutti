# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the app as a whole: health check, headers and database setup."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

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


def test_models_match_the_migrations(migrated_engine: Engine, database_url: str) -> None:
    """``alembic check`` finds no difference between the models and the migrated schema."""
    alembic_config = Config(REPOSITORY_ROOT / "alembic.ini")
    alembic_config.set_main_option("script_location", str(REPOSITORY_ROOT / "alembic"))
    alembic_config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))

    command.check(alembic_config)
