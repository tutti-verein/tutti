# SPDX-License-Identifier: AGPL-3.0-or-later
"""The core imports no module, and no module the inventory (#1092).

What a module offers comes through its ``ModuleSpec``; what several modules need lies in the core.

The core is everything below ``src/tutti`` outside of ``modules/<module>/``. Imports inside of
functions count as well. How the core gets at something of a module: ``docs/architektur/module.md``.
"""

import ast
from collections.abc import Iterator
from pathlib import Path

import pytest

import tutti

SOURCE = Path(tutti.__file__).parent
MODULES = SOURCE / "modules"
KEYS = {path.parent.name for path in MODULES.glob("*/__init__.py")}

# Parts of the core that may import modules, each with its reason. A new entry needs one that
# holds for the whole folder; a single function moves to the core or gets a field of ``ModuleSpec``
EXCEPTIONS = {
    "loadtest": "Fills every module with the data of a load test, through their own functions",
    "mcp_server": "One set of tools for all modules, built on the request models of their API",
    "seed": "Creates the demo data of every module through its own functions, one file each",
}


def module_imports(source: str) -> Iterator[str]:
    """Finds the imports of a module package or of something in it.

    Relative imports are not seen; the code has none.

    :param source: Source code of a file.
    :return: Full names, e.g. ``tutti.modules.noten.stats.overview_figures``.
    """
    for node in ast.walk(ast.parse(source)):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [f"{node.module}.{alias.name}" for alias in node.names]
        for name in names:
            parts = name.split(".")
            if parts[:2] == ["tutti", "modules"] and len(parts) > 2 and parts[2] in KEYS:
                yield name


def core_imports() -> dict[str, list[str]]:
    """Collects the imports of modules in the core.

    :return: Imported names by file, relative to ``src/tutti``, without files that have none.
    """
    found: dict[str, list[str]] = {}
    for path in sorted(SOURCE.rglob("*.py")):
        relative = path.relative_to(SOURCE)
        if relative.parts[0] == "modules" and relative.parts[1] in KEYS:
            continue
        names = list(module_imports(path.read_text(encoding="utf-8")))
        if relative.as_posix() == "modules/__init__.py":
            # The registry collects the descriptions of the modules and nothing else
            names = [name for name in names if name.split(".")[3:] != ["MODULE"]]
        if names:
            found[relative.as_posix()] = names
    return found


def test_the_core_imports_nothing_of_a_module() -> None:
    """Whatever the core needs of a module goes through the registry or moves to the core."""
    offenders = {
        path: names
        for path, names in core_imports().items()
        if path.split("/")[0] not in EXCEPTIONS
    }

    assert offenders == {}


def test_every_exception_is_still_needed() -> None:
    """A folder that no longer imports modules leaves the list."""
    assert {path.split("/")[0] for path in core_imports()} >= set(EXCEPTIONS)


def test_no_module_imports_the_inventory() -> None:
    """What others needed of it, the helpers for uploaded files, is ``tutti.attachment_files``."""
    offenders = {
        path.relative_to(SOURCE).as_posix(): names
        for key in sorted(KEYS - {"inventar"})
        for path in sorted((MODULES / key).rglob("*.py"))
        if (
            names := [
                name
                for name in module_imports(path.read_text(encoding="utf-8"))
                if name.split(".")[2] == "inventar"
            ]
        )
    }

    assert offenders == {}


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("from tutti.modules.noten.stats import a, b", ["noten.stats.a", "noten.stats.b"]),
        ("from tutti.modules import MODULES, noten", ["noten"]),
        ("import tutti.modules.noten.stats as stats", ["noten.stats"]),
        ("def late():\n    from tutti.modules.noten import x", ["noten.x"]),
        ("from tutti.modules.leading import claim\nfrom tutti.modules import MODULES", []),
        ("from tutti.models import Piece\nimport uuid", []),
    ],
)
def test_the_check_sees_every_kind_of_import(source: str, expected: list[str]) -> None:
    """Also late ones and whole packages; registry and leading groups belong to the core.

    :param source: Source code.
    :param expected: Names below ``tutti.modules`` it finds.
    """
    assert list(module_imports(source)) == [f"tutti.modules.{name}" for name in expected]
