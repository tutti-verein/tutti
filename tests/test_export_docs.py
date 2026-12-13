# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests that docs/export.md documents every table and column of the table export (#728).

The core and every module with ``table_schemas`` describe their tables as schemas. The German and
the English page must name each table as a ``###`` heading and each column key as a code span
under it, so a new column without documentation fails here. Later module PRs only add schemas and
docs; this test picks them up through the registry.
"""

import re
from pathlib import Path

import pytest

from tutti.groups.core_tables import CORE_TABLE_SCHEMAS
from tutti.groups.table_export import TableSchema
from tutti.i18n import reset_language, set_language
from tutti.modules import MODULES

DOCS = Path(__file__).resolve().parent.parent / "docs"
PAGES = {"de": DOCS / "export.md", "en": DOCS / "en" / "export.md"}


def all_schemas() -> list[tuple[str, TableSchema]]:
    """Lists every table schema with the module it belongs to.

    :return: Pairs of module key (``allgemein`` for the core) and schema.
    """
    pairs = [("allgemein", schema) for schema in CORE_TABLE_SCHEMAS]
    pairs += [(m.key, schema) for m in MODULES for schema in m.table_schemas]
    return pairs


CORE_HEADINGS = {"de": "Allgemein", "en": "General"}


def heading_of(module: str, language: str) -> str:
    """Names the ``##`` heading under which a module's tables are documented.

    The core has fixed headings, every module uses its label in the interface, in the language of
    the page, so later modules need no entry here.

    :param module: Module key, ``allgemein`` for the core.
    :param language: ``de`` or ``en``.
    :return: Heading text.
    """
    if module == "allgemein":
        return CORE_HEADINGS[language]
    spec = next(m for m in MODULES if m.key == module)
    token = set_language(language)  # type: ignore[arg-type]
    try:
        return str(spec.label)
    finally:
        reset_language(token)


def module_section(text: str, heading: str) -> str:
    """Cuts the text under one ``## <heading>`` up to the next heading of level 2.

    :param text: Markdown content.
    :param heading: Heading text of the module.
    :return: The section, empty when the heading is missing.
    """
    start = re.search(r"^## " + re.escape(heading) + r"\s*$", text, re.MULTILINE)
    if start is None:
        return ""
    rest = text[start.end() :]
    stop = re.search(r"^## ", rest, re.MULTILINE)
    return rest[: stop.start()] if stop else rest


def table_sections(text: str) -> dict[str, str]:
    """Splits a text into the parts under each ``### <table>`` heading.

    :param text: Markdown content, usually one module section.
    :return: Table name mapped to its text up to the next heading of level 3.
    """
    found = list(re.finditer(r"^### (\S+)\s*$", text, re.MULTILINE))
    ends = [m.start() for m in found[1:]] + [len(text)]
    return {m.group(1): text[m.end() : end] for m, end in zip(found, ends, strict=True)}


@pytest.mark.parametrize("language", sorted(PAGES))
@pytest.mark.parametrize(
    ("module", "schema"), all_schemas(), ids=lambda v: v if isinstance(v, str) else v.name
)
def test_every_column_is_documented(language: str, module: str, schema: TableSchema) -> None:
    text = PAGES[language].read_text(encoding="utf-8")
    heading = heading_of(module, language)
    section = module_section(text, heading)
    assert section, f"{PAGES[language].name}: no ## {heading} section for module {module}"
    tables = table_sections(section)
    assert schema.name in tables, (
        f"{PAGES[language].name}: table {module}/{schema.name} has no ### heading under {heading}"
    )
    rows = set(re.findall(r"^\| `([a-z0-9_]+)` \|", tables[schema.name], re.MULTILINE))
    keys = {column.key for column in schema.columns}
    assert keys <= rows, f"{module}/{schema.name} lacks in {PAGES[language].name}: {keys - rows}"
    assert rows <= keys, (
        f"{module}/{schema.name} documents unknown {PAGES[language].name}: {rows - keys}"
    )


def test_both_pages_have_the_same_tables() -> None:
    names = {}
    for language, page in PAGES.items():
        text = page.read_text("utf-8")
        names[language] = [
            (module, table)
            for module in dict.fromkeys(m for m, _ in all_schemas())
            for table in table_sections(module_section(text, heading_of(module, language)))
        ]
    assert names["de"] == names["en"]
