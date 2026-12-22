# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the check of a database restored from a backup (#142).

``check_restore`` runs on the rolled-back test session, ``main`` opens its own engine from
``DATABASE_URL`` and therefore only sees committed data, which is why the command line tests
use ``--min-groups 0`` against the migrated test database.
"""

import pytest
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from tests.factories import make_group
from tutti.restore_check import EXIT_OK, EXIT_UNREACHABLE, RestoreReport, check_restore, main


def test_check_restore_reports_schema_and_counts(db_session: Session) -> None:
    """A migrated database with one group reports a good schema, all counts and no problems."""
    make_group(db_session, slug="beispielstadt")

    report = check_restore(db_session)

    assert report.schema_ok is True
    assert set(report.counts) == {"Konten", "Gruppen", "Benutzer", "Notensätze", "Gegenstände"}
    assert report.counts["Gruppen"] >= 1
    assert report.problems(1) == []


def test_problems_names_the_group_shortfall(db_session: Session) -> None:
    """Demanding more groups than the database holds names the shortfall in the message."""
    make_group(db_session, slug="beispielstadt")

    report = check_restore(db_session)
    found = report.problems(report.counts["Gruppen"] + 4)

    assert len(found) == 1
    assert f"Nur {report.counts['Gruppen']} Gruppen" in found[0]
    assert f"mindestens {report.counts['Gruppen'] + 4}" in found[0]


def test_problems_reports_a_broken_schema() -> None:
    """A report with a mismatching schema lists the schema message even without a group minimum."""
    report = RestoreReport(schema_ok=False, counts={"Gruppen": 0}, newest_event=None)

    found = report.problems(0)

    assert found == ["Das Schema passt nicht zu den Migrationen dieses Images."]


def test_main_without_database_url_is_unreachable(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without DATABASE_URL the check exits with 2 and says so on stderr."""
    monkeypatch.delenv("DATABASE_URL", raising=False)

    code = main([])

    assert code == EXIT_UNREACHABLE == 2
    assert "DATABASE_URL fehlt." in capsys.readouterr().err


def test_main_with_missing_database_is_unreachable(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    database_url: str,
    migrated_engine: object,
) -> None:
    """A DATABASE_URL naming a database that does not exist exits with 2, not with a traceback."""
    url = make_url(database_url).set(database="tutti_does_not_exist_142")
    monkeypatch.setenv("DATABASE_URL", url.render_as_string(hide_password=False))

    code = main([])

    assert code == EXIT_UNREACHABLE
    assert "Datenbank nicht prüfbar" in capsys.readouterr().err


def test_main_succeeds_on_the_migrated_database(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    database_url: str,
    migrated_engine: object,
) -> None:
    """With no group minimum the migrated test database passes and the success line is printed."""
    monkeypatch.setenv("DATABASE_URL", database_url)

    code = main(["--min-groups", "0"])

    captured = capsys.readouterr()
    assert code == EXIT_OK
    assert "Wiederherstellung in Ordnung." in captured.out
    assert "Gruppen: " in captured.out
