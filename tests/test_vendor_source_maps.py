# SPDX-License-Identifier: AGPL-3.0-or-later
"""Checks that no static file points to a source map that Tutti does not ship.

Minified libraries under ``static/vendor/`` often end with a ``sourceMappingURL`` comment. Without
the map next to them, the browser asks for it as soon as the developer tools are open, gets a 404
and logs an error that hides real ones (#470). Vendored files are therefore committed without that
comment, or together with their map.
"""

import re
from pathlib import Path

import pytest

STATIC = Path(__file__).parent.parent / "src" / "tutti" / "static"
SOURCE_MAP = re.compile(r"[#@]\s*sourceMappingURL=([^\s*]+)")


def static_scripts_and_styles() -> list[Path]:
    """Lists every JavaScript and CSS file that Tutti serves from ``static/``.

    :return: Paths sorted for stable test ids.
    """
    return sorted(path for path in STATIC.rglob("*") if path.suffix in {".js", ".css"})


@pytest.mark.parametrize(
    "path", static_scripts_and_styles(), ids=lambda path: str(path.relative_to(STATIC))
)
def test_source_map_references_exist(path: Path) -> None:
    """A ``sourceMappingURL`` comment must name a map that lies next to the file.

    Inline maps (``data:`` URLs) need no file and are accepted.

    :param path: Static file to check.
    """
    for target in SOURCE_MAP.findall(path.read_text(errors="replace")):
        if target.startswith("data:"):
            continue
        assert (path.parent / target).is_file(), f"{path.name} points to missing {target}"
