# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of scripts/check_migration.py, the migration of the last release with data (#1215).

Only what needs no second source tree: the choice of the release, the comparison of the rows and
that a finding ends the run. The real run is a CI job of the pull requests to ``main``.
"""

import importlib.util
import io
import sys
import urllib.error
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass
from email.message import Message
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).parent.parent / "scripts" / "check_migration.py"

#: Rows of the old release in these tests
BEFORE = {"alembic_version": 1, "pieces": 12, "setlists": 3, "unused": 0}


@pytest.fixture(scope="module")
def script() -> ModuleType:
    """Loads the script, which is no part of the package.

    :return: The module.
    """
    spec = importlib.util.spec_from_file_location("check_migration", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@dataclass
class Step:
    """A command that ``check`` started.

    :param command: Command line.
    :param env: Environment of the process.
    :param cwd: Working directory.
    """

    command: list[str]
    env: dict[str, str]
    cwd: Path


@pytest.fixture
def run(
    script: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Callable[..., list[Step]]:
    """Prepares ``check`` without a database, a second source tree and an app.

    :return: Function that takes the counts after the seed and after the new migration, runs the
        check with them (old tree ``old``, working folder ``run`` below ``tmp_path``) and returns
        the commands it started.
    """

    def run_with(*counts: dict[str, int]) -> list[Step]:
        """Runs the check with these counts."""
        results = iter(counts)
        steps: list[Step] = []

        def run_step(command: list[str], env: dict[str, str], cwd: Path) -> str:
            """Records the command instead of running it, as it is at this moment."""
            steps.append(Step(command, dict(env), cwd))
            return ""

        monkeypatch.setattr(script, "count_rows", lambda url: next(results))
        monkeypatch.setattr(script, "MIN_FILLED_TABLES", 3)
        monkeypatch.setattr(script.shots, "run_step", run_step)
        monkeypatch.setattr(script.shots, "running_app", lambda *args: nullcontext())
        monkeypatch.setattr(script, "check_ready", lambda port: None)
        script.check(tmp_path / "old", "postgresql+psycopg://db.invalid/x", tmp_path / "run")
        return steps

    return run_with


def test_newest_release_goes_by_number(script: ModuleType) -> None:
    """13 follows 9, a year follows a month, and other tags do not count."""
    tags = ["2026.12.9", "2026.12.13", "2026.11.40", "v9999.12.1", "2099.12.1-rc1", "develop"]

    assert script.newest_release(tags) == "2026.12.13"
    assert script.newest_release([*tags, "2027.01.1"]) == "2027.01.1"


def test_newest_release_prints_only_the_tag(
    script: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The workflow takes the output as it is."""
    monkeypatch.setattr("sys.stdin", io.StringIO("2026.12.9\n2026.12.10\n"))

    assert script.main(["--newest-release"]) == 0
    assert capsys.readouterr().out == "2026.12.10\n"


@pytest.mark.parametrize("tags", [[], ["develop", "v1.0"]])
def test_missing_release_ends_with_the_reason(script: ModuleType, tags: list[str]) -> None:
    """Without a release the check must not pass as if it had migrated something."""
    with pytest.raises(SystemExit, match="No release found"):
        script.newest_release(tags)


def test_more_rows_and_new_tables_are_no_loss(script: ModuleType) -> None:
    """A migration may add tables and rows."""
    after = {**BEFORE, "pieces": 13, "donors": 2}

    assert script.lost_rows(BEFORE, after, {}, {}) == []


def test_every_table_with_fewer_rows_is_named(script: ModuleType) -> None:
    """One missing row is enough, and all tables are named at once."""
    after = {**BEFORE, "pieces": 11, "setlists": 0}

    assert script.lost_rows(BEFORE, after, {}, {}) == [
        "pieces: 12 rows before, 11 after the migration",
        "setlists: 3 rows before, 0 after the migration",
    ]


def test_missing_table_names_where_the_rows_may_be(script: ModuleType) -> None:
    """A renamed or dropped table is a finding, also an empty one, and says what to do."""
    after = {"alembic_version": 1, "works": 12, "drafts": 0, "setlists": 3}

    gone, empty = script.lost_rows(BEFORE, after, {}, {})

    assert gone.startswith("pieces: the table is gone, it had 12 rows.")
    assert "RENAMED" in gone and "MAY_LOSE_ROWS" in gone
    # Only a new table with rows can hold them
    assert gone.endswith("new tables with rows: works")
    assert empty.startswith("unused: the table is gone, it had 0 rows.")


def test_renamed_table_is_compared_under_its_new_name(script: ModuleType) -> None:
    """The entry in RENAMED excuses the name, not the loss of rows."""
    after = {"alembic_version": 1, "works": 12, "setlists": 3, "unused": 0}
    renamed = {"pieces": "works"}

    assert script.lost_rows(BEFORE, after, renamed, {}) == []
    assert script.lost_rows(BEFORE, {**after, "works": 11}, renamed, {}) == [
        "pieces (now works): 12 rows before, 11 after the migration"
    ]


def test_exception_only_covers_its_own_table(script: ModuleType) -> None:
    """MAY_LOSE_ROWS excuses the named table, another one stays a finding."""
    after = {"alembic_version": 1, "setlists": 2, "unused": 0}

    assert script.lost_rows(BEFORE, after, {}, {"pieces": "moved to the archive"}) == [
        "setlists: 3 rows before, 2 after the migration"
    ]


def test_leftover_exceptions_are_named(script: ModuleType) -> None:
    """An entry that no table needs any more is reported, one in use is not."""
    after = {"alembic_version": 1, "works": 12, "setlists": 2, "unused": 0}
    renamed = {"pieces": "works", "songs": "pieces"}
    may_lose_rows = {"setlists": "in use", "unused": "lost nothing", "gone_long_ago": "old"}

    assert script.unused_exceptions(BEFORE, after, renamed, may_lose_rows) == [
        "gone_long_ago",
        "songs",
        "unused",
    ]


def test_check_ends_at_the_first_lost_row(run: Callable[..., list[Step]]) -> None:
    """A loss ends the script with an error, which turns the CI job red."""
    with pytest.raises(SystemExit, match="(?s)loses rows.*setlists: 3 rows before, 2 after"):
        run(BEFORE, {**BEFORE, "setlists": 2})


def test_check_passes_without_a_loss(
    run: Callable[..., list[Step]], capsys: pytest.CaptureFixture[str]
) -> None:
    """The counterpart: the same data on both sides goes through to the start of the app."""
    run(BEFORE, {**BEFORE, "donors": 0})

    output = capsys.readouterr().out
    assert "No rows lost, 1 new tables" in output
    assert output.endswith("/health/ready: ok\n")


def test_old_release_runs_with_its_own_code(
    script: ModuleType, run: Callable[..., list[Step]], tmp_path: Path
) -> None:
    """Migration and seed of the old state use its Python and never see this checkout.

    Otherwise the check would compare the new code with itself and always pass.
    """
    steps = run(BEFORE, BEFORE)
    old = tmp_path / "old"
    old_python = str(old / ".venv" / "bin" / "python")

    assert [(step.command, step.cwd) for step in steps] == [
        ([old_python, "-m", "alembic", "upgrade", "head"], old),
        ([old_python, "-m", "tutti.seed"], tmp_path / "run"),
        ([sys.executable, "-m", "alembic", "upgrade", "head"], script.shots.ROOT),
        ([sys.executable, "-m", "alembic", "check"], script.shots.ROOT),
    ]
    assert not any("PYTHONPATH" in step.env for step in steps)
    # The new code reads what the old one stored: same database, same keys, same files
    assert all(step.env == steps[0].env for step in steps)


def test_check_refuses_an_old_release_with_too_little_data(
    run: Callable[..., list[Step]],
) -> None:
    """A seed that stopped early would make the comparison pass whatever the migration does."""
    seeded = {**BEFORE, "pieces": 0}

    with pytest.raises(SystemExit, match="filled only 2 tables, expected at least 3"):
        run(seeded, seeded)


def test_app_that_is_not_ready_ends_with_its_reason(
    script: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """503 of /health/ready ends the script with the answer, which names what is wrong."""

    def urlopen(url: str, timeout: int) -> None:
        """Answers like an instance whose schema is behind its code."""
        body = io.BytesIO(b'{"status": "unavailable", "reason": "schema"}')
        raise urllib.error.HTTPError(url, 503, "Service Unavailable", Message(), body)

    monkeypatch.setattr(script.urllib.request, "urlopen", urlopen)

    with pytest.raises(SystemExit, match='/health/ready answers 503: .*"reason": "schema"'):
        script.check_ready(8000)


def test_missing_environment_of_the_old_release_says_what_to_do(
    script: ModuleType, tmp_path: Path
) -> None:
    """Without its own packages the old code cannot run; nothing is created before that."""
    with pytest.raises(SystemExit, match="has no .venv: run uv sync"):
        script.main([str(tmp_path), "--database-url", "postgresql+psycopg://db.invalid/x"])
