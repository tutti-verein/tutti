# SPDX-License-Identifier: AGPL-3.0-or-later
"""Checks a database that was just restored from a backup (#142).

A backup only counts once a restore from it worked. The backup profile of the Compose
(``compose.backup.yaml``, service ``restore-check``) restores the newest backup into a database of
its own and runs ``scripts/start.sh check`` against it, which calls this module:

- the schema has to match the migrations of this image (the same test as ``/health/ready``), so
  the backup is usable by this or a newer release,
- the tables have to hold data (at least ``--min-groups`` groups), so an empty or half restored
  database is not mistaken for a good one,
- the encrypted values (bank details) have to be readable with ``DATA_ENCRYPTION_KEY``: a backup
  without its key brings everything back except them, and that should show before it matters,
- the newest entry of the history shows how recent the restored data is.

The output names counts and a timestamp, never names of people or groups.
"""

import argparse
import os
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.data_crypto import EncryptionKeys, count_unreadable
from tutti.db import make_engine
from tutti.models import (
    Account,
    AccountingEntry,
    Group,
    InventoryItem,
    ObjectEvent,
    RegisterPerson,
    ScoreSet,
    User,
)
from tutti.schema import schema_problem

# Exit codes: 0 good, 1 the restored database is not usable, 2 it could not be checked at all
EXIT_OK = 0
EXIT_BAD = 1
EXIT_UNREACHABLE = 2


@dataclass(frozen=True)
class RestoreReport:
    """What a check of a restored database found.

    :param schema_ok: The schema matches the migrations of this code.
    :param counts: Number of rows of the main tables by German label.
    :param newest_event: Time of the newest entry in the history, ``None`` without any.
    :param unreadable: Encrypted values the given keys do not open.
    """

    schema_ok: bool
    counts: dict[str, int]
    newest_event: datetime | None
    unreadable: int = 0

    def problems(self, min_groups: int) -> list[str]:
        """Lists what makes the restored database unusable.

        :param min_groups: Groups the database has to hold at least.
        :return: German messages, empty when the database is good.
        """
        found = []
        if not self.schema_ok:
            found.append("Das Schema passt nicht zu den Migrationen dieses Images.")
        if self.counts["Gruppen"] < min_groups:
            found.append(f"Nur {self.counts['Gruppen']} Gruppen, erwartet mindestens {min_groups}.")
        if self.unreadable:
            found.append(
                f"{self.unreadable} verschlüsselte Werte (Bankdaten) sind nicht lesbar: "
                "DATA_ENCRYPTION_KEY fehlt oder ist nicht der Schlüssel dieser Sicherung."
            )
        return found


def check_restore(db: Session, keys: EncryptionKeys | None = None) -> RestoreReport:
    """Reads schema state, counts, encrypted values and the newest history entry of a database.

    :param db: Session on the restored database.
    :param keys: Keys of the encrypted values, ``None`` for none.
    :return: The report.
    :raises sqlalchemy.exc.OperationalError: When the database cannot be reached.
    """
    schema_ok = schema_problem(db) is None
    counts: dict[str, int] = {}
    newest = None
    unreadable = 0
    if schema_ok:
        for label, model in (
            ("Konten", Account),
            ("Gruppen", Group),
            ("Benutzer", User),
            ("Notensätze", ScoreSet),
            ("Gegenstände", InventoryItem),
            ("Personen der Kartei", RegisterPerson),
            ("Buchungen", AccountingEntry),
        ):
            counts[label] = db.scalar(select(func.count()).select_from(model)) or 0
        counts["Verschlüsselte Werte"], unreadable = count_unreadable(db, keys or EncryptionKeys())
        newest = db.scalar(select(func.max(ObjectEvent.occurred_at)))
    else:
        counts["Gruppen"] = 0
    return RestoreReport(
        schema_ok=schema_ok, counts=counts, newest_event=newest, unreadable=unreadable
    )


def parse_arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    """Reads the command line.

    :param argv: Arguments without the program name, ``None`` for ``sys.argv``.
    :return: Parsed arguments with ``min_groups``.
    """
    parser = argparse.ArgumentParser(
        prog="python -m tutti.restore_check",
        description="Prüft eine aus der Sicherung wiederhergestellte Datenbank (DATABASE_URL).",
    )
    parser.add_argument(
        "--min-groups",
        type=int,
        default=1,
        help="so viele Gruppen muss die Datenbank mindestens enthalten (Standard 1)",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Checks the database of ``DATABASE_URL`` and prints the result.

    :param argv: Arguments without the program name, ``None`` for ``sys.argv``.
    :return: ``EXIT_OK``, ``EXIT_BAD`` or ``EXIT_UNREACHABLE``.
    """
    arguments = parse_arguments(argv)
    # Only DATABASE_URL and the keys, not the whole settings: the check runs without IdP or
    # secret key
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        print("DATABASE_URL fehlt.", file=sys.stderr)
        return EXIT_UNREACHABLE
    keys = EncryptionKeys(
        SecretStr(os.environ.get("DATA_ENCRYPTION_KEY", "")),
        SecretStr(os.environ.get("DATA_ENCRYPTION_KEY_PREVIOUS", "")),
    )
    engine = make_engine(database_url)
    try:
        with Session(engine) as db:
            report = check_restore(db, keys)
    except Exception as error:  # noqa: BLE001 - every failure means "could not check"
        print(f"Datenbank nicht prüfbar: {type(error).__name__}", file=sys.stderr)
        return EXIT_UNREACHABLE
    finally:
        engine.dispose()

    for label, count in report.counts.items():
        print(f"{label}: {count}")
    if report.newest_event is not None:
        print(f"Neuester Eintrag im Protokoll: {report.newest_event.isoformat()}")
    problems = report.problems(arguments.min_groups)
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        return EXIT_BAD
    print("Wiederherstellung in Ordnung.")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
