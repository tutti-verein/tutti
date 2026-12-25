# SPDX-License-Identifier: AGPL-3.0-or-later
"""Checks that a database of the last release, with data in it, reaches the current state (#1215).

The tests only migrate an empty database, so a migration that fails on existing rows or loses some
would first show up when somebody updates a real installation. This script

1. creates a throwaway database, migrates it with the code of the old release and seeds the demo,
2. migrates it with the code of this checkout and compares the number of rows of every table,
3. lets Alembic compare the migrated schema with the models (``alembic check``),
4. starts the app of this checkout on it and asks ``/health/ready``.

It works on two source trees instead of two images: the same steps run in CI and on a developer's
machine, without Docker and without access to a registry. That the image itself starts and
migrates is checked by ``scripts/check_image.sh``.

    old=$(git tag | uv run python scripts/check_migration.py --newest-release)
    dir=$(mktemp -d) && git archive "$old" | tar -x -C "$dir"
    (cd "$dir" && uv sync --frozen --no-dev)
    uv run python scripts/check_migration.py "$dir"

The database is created on the Postgres of ``TEST_DATABASE_URL`` (or ``--database-url``) and dropped
at the end, also after a failure; ``DATABASE_URL`` is never used. Counting rows finds lost rows, not
changed values: a migration that rewrites data still needs a test of its own.

Exit code 0 when everything fits, 1 with the reason otherwise.
"""

import argparse
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Iterable, Mapping
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import screenshots as shots  # noqa: E402  (shares the throwaway database and the app start)

# Name of the throwaway database; the process id keeps two runs on one server apart
DATABASE_NAME = f"tutti_migration_{os.getpid()}"

# Tables a migration since the last release renamed on purpose, old name to new name. The rows are
# then compared under the new name. Remove the entry after the release
RENAMED: dict[str, str] = {}

# Tables that may have fewer rows afterwards or be gone, with the reason, e.g. a table whose content
# moved somewhere else. Remove the entry after the release, it would hide the next loss
MAY_LOSE_ROWS: dict[str, str] = {}

# Tables the demo data of the old release must fill at least, otherwise the comparison says little.
# 2026.12.13 fills 125 of 138. The distance leaves room for a module that is removed on purpose, but
# a seed that stops early or leaves out a large part of the modules stays below
MIN_FILLED_TABLES = 100

# The scheme of the releases, YYYY.MM.N
RELEASE_TAG = re.compile(r"\d{4}\.\d{2}\.\d+")


def newest_release(tags: Iterable[str]) -> str:
    """Finds the newest release among the tags of the repository.

    By number, not by text: 2026.12.13 is newer than 2026.12.9.

    :param tags: Names of tags in any order, others than releases are ignored.
    :return: The tag of the newest release.
    :raises SystemExit: When there is no release, then there is nothing to migrate from.
    """
    releases = [tag for tag in tags if RELEASE_TAG.fullmatch(tag)]
    if not releases:
        raise SystemExit(
            "No release found: none of the tags has the form YYYY.MM.N, so there is no old state"
            " to migrate from"
        )
    return max(releases, key=lambda tag: [int(part) for part in tag.split(".")])


def count_rows(database_url: str) -> dict[str, int]:
    """Counts the rows of every table.

    :param database_url: SQLAlchemy URL of the database.
    :return: Number of rows by table name.
    """
    # Here, because --newest-release also runs with a bare Python
    from sqlalchemy import create_engine, func, inspect, select, table

    engine = create_engine(database_url)
    with engine.connect() as connection:
        rows = {
            name: connection.scalar(select(func.count()).select_from(table(name))) or 0
            for name in inspect(connection).get_table_names()
        }
    engine.dispose()
    return rows


def lost_rows(
    before: Mapping[str, int],
    after: Mapping[str, int],
    renamed: Mapping[str, str],
    may_lose_rows: Mapping[str, str],
) -> list[str]:
    """Compares the rows of every table before and after the migration.

    New tables and additional rows are fine. A table that is gone is a finding even when it was
    empty: the demo may just not fill it.

    :param before: Rows by table of the old release.
    :param after: Rows by table after the migration.
    :param renamed: Renamed tables, old name to new name.
    :param may_lose_rows: Tables that may lose rows, with the reason.
    :return: One line for each unexpected loss, empty when there is none.
    """
    # Where the rows of a missing table may have gone, to make a rename easy to recognize
    filled = [name for name in sorted(after) if name not in before and after[name]]
    findings = []
    for name, rows in sorted(before.items()):
        if name in may_lose_rows:
            continue
        target = renamed.get(name, name)
        label = name if target == name else f"{name} (now {target})"
        if target not in after:
            hint = f"; new tables with rows: {', '.join(filled)}" if filled else ""
            findings.append(
                f"{label}: the table is gone, it had {rows} rows. Renamed on purpose: add it to"
                f" RENAMED, dropped on purpose: to MAY_LOSE_ROWS{hint}"
            )
        elif after[target] < rows:
            findings.append(f"{label}: {rows} rows before, {after[target]} after the migration")
    return findings


def unused_exceptions(
    before: Mapping[str, int],
    after: Mapping[str, int],
    renamed: Mapping[str, str],
    may_lose_rows: Mapping[str, str],
) -> list[str]:
    """Finds exceptions that no table needs, usually left over from the release before.

    :param before: Rows by table of the old release.
    :param after: Rows by table after the migration.
    :param renamed: Renamed tables, old name to new name.
    :param may_lose_rows: Tables that may lose rows, with the reason.
    :return: Names of the tables whose entry can go.
    """
    return sorted(
        [name for name in renamed if name not in before]
        + [
            name
            for name in may_lose_rows
            if name not in before or after.get(renamed.get(name, name), -1) >= before[name]
        ]
    )


def check_ready(port: int) -> None:
    """Asks the running app whether it would take traffic: database reachable, schema current.

    :param port: Port of the app on this machine.
    :raises SystemExit: When it answers with an error, with the reason it names.
    """
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health/ready", timeout=30):
            pass
    except urllib.error.HTTPError as error:
        raise SystemExit(f"/health/ready answers {error.code}: {error.read().decode()}") from None


def check(old: Path, database_url: str, run_dir: Path) -> None:
    """Runs the whole procedure on an empty database and prints each step.

    :param old: Source tree of the old release with its environment in ``.venv``.
    :param database_url: The empty database.
    :param run_dir: Empty folder for uploads and logs. Seed and app also start in it, so they find
        no ``.env``.
    :raises SystemExit: When a step fails, the old seed filled too few tables or a table lost rows.
    """
    old_python = str(old / ".venv" / "bin" / "python")
    port = shots.free_port()
    # One environment for both: the new code has to read what the old one encrypted and stored
    env = shots.app_environment(database_url, run_dir / "data", port)
    # Leads to this checkout, the old release must only see its own code
    del env["PYTHONPATH"]

    print("== Old release: migration and demo data", flush=True)
    # Alembic finds its scripts relative to the source tree
    shots.run_step([old_python, "-m", "alembic", "upgrade", "head"], env, old)
    print(shots.run_step([old_python, "-m", "tutti.seed"], env, run_dir).strip())
    before = count_rows(database_url)
    filled = sum(map(bool, before.values()))
    print(f"{filled} of {len(before)} tables have rows")
    # Without data the comparison below would pass whatever the migration does
    if filled < MIN_FILLED_TABLES:
        raise SystemExit(
            f"The seed of the old release filled only {filled} tables, expected at least"
            f" {MIN_FILLED_TABLES}: too little to compare"
        )

    print("== This checkout: migration", flush=True)
    started = time.monotonic()
    shots.run_step([sys.executable, "-m", "alembic", "upgrade", "head"], env, shots.ROOT)
    print(f"Migrated in {time.monotonic() - started:.0f} s")

    print("== Rows of every table", flush=True)
    after = count_rows(database_url)
    for name in unused_exceptions(before, after, RENAMED, MAY_LOSE_ROWS):
        print(f"Exception no longer needed, please remove: {name}")
    findings = lost_rows(before, after, RENAMED, MAY_LOSE_ROWS)
    if findings:
        raise SystemExit("The migration loses rows:\n" + "\n".join(findings))
    for name, reason in sorted(MAY_LOSE_ROWS.items()):
        print(f"Not compared: {name} ({reason})")
    print(f"No rows lost, {len(after.keys() - before.keys())} new tables")

    print("== Schema and models", flush=True)
    print(shots.run_step([sys.executable, "-m", "alembic", "check"], env, shots.ROOT).strip())

    print("== App", flush=True)
    with shots.running_app(env, port, run_dir):
        check_ready(port)
    print("/health/ready: ok")


def main(argv: list[str] | None = None) -> int:
    """Checks the migration, or names the newest release of a list of tags.

    :param argv: Arguments without the program name, those of the process when left out.
    :return: Exit code 0, every failure ends with ``SystemExit`` and its message.
    """
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("old", type=Path, nargs="?", help="source tree of the old release")
    parser.add_argument(
        "--newest-release",
        action="store_true",
        help="only read tags from standard input, one per line, and print the newest release",
    )
    parser.add_argument(
        "--database-url",
        default=os.environ.get("TEST_DATABASE_URL"),
        help="URL of a Postgres server (default: TEST_DATABASE_URL), DATABASE_URL is never used",
    )
    options = parser.parse_args(argv)
    if options.newest_release:
        print(newest_release(sys.stdin.read().split()))
        return 0
    if options.old is None:
        parser.error("the source tree of the old release is missing")
    old = options.old.resolve()
    if not (old / ".venv" / "bin" / "python").exists():
        raise SystemExit(f"{old} has no .venv: run uv sync --frozen --no-dev there first")
    if not options.database_url:
        raise SystemExit("No Postgres: pass --database-url or set TEST_DATABASE_URL")
    with (
        shots.throwaway_database(options.database_url, DATABASE_NAME) as database_url,
        tempfile.TemporaryDirectory() as run_dir,
    ):
        check(old, database_url, Path(run_dir))
    return 0


if __name__ == "__main__":
    sys.exit(main())
