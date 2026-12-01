# SPDX-License-Identifier: AGPL-3.0-or-later
"""Measures the hit rate of the import assistant's part recognition on real PDFs.

Usage, from the repository (the database of the app must be reachable, it holds the instrument
list and the synonyms)::

    uv run python scripts/measure_import.py /path/to/pdfs /path/to/expected.csv

``expected.csv`` has semicolons and the columns ``datei;seiten;instrument;nummer``, one row per
expected part (see ``tutti.modules.importer.evaluation``). The script reads every PDF named in
it with the same text recognition and OCR as the import assistant (Tesseract must be installed for
scans), assigns the pages to parts and prints the hit rate per part and per kind of file, plus the
wrong results that looked sure. Nothing is written and nothing is sent anywhere.

The PDFs and the table are copyrighted or private. Keep them outside of the repository.
"""

import argparse
import sys
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.config import get_settings
from tutti.db import make_engine
from tutti.models import Group
from tutti.modules.importer.assignment import load_candidates
from tutti.modules.importer.evaluation import (
    EvaluationError,
    format_report,
    measure,
    parse_expectations,
)
from tutti.modules.importer.recognition import tesseract_available


def parse_arguments(argv: list[str]) -> argparse.Namespace:
    """Reads the command line.

    :param argv: Arguments without the program name.
    :return: The parsed arguments.
    """
    parser = argparse.ArgumentParser(description="Hit rate of the part recognition")
    parser.add_argument(
        "folder", type=Path, help="folder with the PDFs (outside of the repository)"
    )
    parser.add_argument("expected", type=Path, help="CSV with datei;seiten;instrument;nummer")
    parser.add_argument(
        "--group",
        help="slug of a group: the own synonyms of its account count too (default: standard only)",
    )
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    """Runs the measurement and prints the report.

    :param argv: Arguments without the program name.
    :return: Exit code: 0 on success, 2 for unusable input.
    """
    arguments = parse_arguments(argv)
    try:
        expectations = parse_expectations(arguments.expected.read_text(encoding="utf-8"))
    except (OSError, EvaluationError) as error:
        print(f"Soll-Tabelle nicht lesbar: {error}", file=sys.stderr)
        return 2
    if not tesseract_available():
        print("Hinweis: Tesseract fehlt, Scans werden als unlesbar gezählt.", file=sys.stderr)

    engine = make_engine(get_settings().database_url)
    with Session(engine) as db:
        account_id = None
        if arguments.group:
            account_id = db.scalar(select(Group.account_id).where(Group.slug == arguments.group))
            if account_id is None:
                print(f"Gruppe {arguments.group} gibt es nicht.", file=sys.stderr)
                return 2
        candidates = load_candidates(db, account_id)

    report = measure(
        arguments.folder,
        expectations,
        candidates,
        on_problem=lambda message: print(message, file=sys.stderr),
    )

    print(format_report(report))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
