# SPDX-License-Identifier: AGPL-3.0-or-later
"""Checks that every source file carries the AGPL SPDX header."""

from pathlib import Path

import pytest

REPOSITORY_ROOT = Path(__file__).parent.parent
SOURCE_DIRECTORIES = ["src", "tests", "alembic", "scripts", "assets", "deploy"]
SOURCE_SUFFIXES = {".py", ".sh", ".html", ".css", ".js", ".mako"}
EXCLUDED_DIRECTORY_NAMES = {"vendor", "__pycache__"}


def source_files() -> list[Path]:
    """Collects all source files that need the header, without vendored files.

    :return: Paths of the files to check.
    """
    return [
        path
        for directory in SOURCE_DIRECTORIES
        for path in sorted((REPOSITORY_ROOT / directory).rglob("*"))
        if path.suffix in SOURCE_SUFFIXES and not EXCLUDED_DIRECTORY_NAMES.intersection(path.parts)
    ]


@pytest.mark.parametrize("path", source_files(), ids=lambda path: path.name)
def test_source_file_has_spdx_header(path: Path) -> None:
    """The header sits within the first three lines, so shebangs and doctypes may precede it.

    :param path: Source file to check.
    """
    first_lines = path.read_text(encoding="utf-8").splitlines()[:3]

    assert any("SPDX-License-Identifier: AGPL-3.0-or-later" in line for line in first_lines)
