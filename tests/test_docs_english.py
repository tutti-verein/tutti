# SPDX-License-Identifier: AGPL-3.0-or-later
"""Checks the English documentation under docs/en/ against the German original (#577).

German is the source language of the docs; every public page has an English copy with the same
relative path, which the website shows as its English reference. A translation cannot be checked
word by word, so these tests check what drifts first: a page without its copy, a section added
on one side only, an API route missing in English, and links or anchors that lead nowhere.
"""

import re
from pathlib import Path

import pytest

from tests.test_public_tree import EXCLUDE_LIST, is_excluded, list_entries

DOCS = Path(__file__).resolve().parent.parent / "docs"
ENGLISH = DOCS / "en"
EXCLUDED = list_entries(EXCLUDE_LIST)
# German only: the architecture notes for developers of Tutti itself. Internal planning pages are
# skipped through the export list, so this file does not have to name them.
GERMAN_ONLY = ("architektur/",)

HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
FENCE = re.compile(r"^\s*(```|~~~)")
# Markdown links [text](target), without images of the screenshots folder
LINK = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")


def public_pages() -> list[str]:
    """Lists the German pages that need an English copy.

    :return: Paths relative to ``docs/``, sorted.
    """
    pages = []
    for path in sorted(DOCS.rglob("*.md")):
        relative = path.relative_to(DOCS).as_posix()
        if relative.startswith("en/") or relative.startswith(GERMAN_ONLY):
            continue
        if is_excluded(f"docs/{relative}", EXCLUDED):
            continue
        pages.append(relative)
    return pages


def prose_lines(text: str) -> list[str]:
    """Returns the lines of a Markdown text outside of code blocks.

    :param text: Markdown text.
    :return: Lines that are not inside a fenced code block.
    """
    lines, fenced = [], False
    for line in text.splitlines():
        if FENCE.match(line):
            fenced = not fenced
            continue
        if not fenced:
            lines.append(line)
    return lines


def headings(text: str) -> list[tuple[int, str]]:
    """Lists the headings of a Markdown text with their level.

    :param text: Markdown text.
    :return: Level and text of each heading, in order.
    """
    found = []
    for line in prose_lines(text):
        match = HEADING.match(line)
        if match:
            found.append((len(match.group(1)), match.group(2)))
    return found


def slug(heading: str) -> str:
    """Builds the anchor GitHub gives a heading.

    :param heading: Text of the heading.
    :return: Lowercase text with punctuation removed and spaces turned into hyphens.
    """
    text = re.sub(r"`([^`]*)`", r"\1", heading)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text).strip().lower()
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


def anchors(text: str) -> set[str]:
    """Collects the anchors of all headings, numbered like GitHub when a heading repeats.

    :param text: Markdown text.
    :return: Anchors without ``#``.
    """
    seen: dict[str, int] = {}
    result = set()
    for _, heading in headings(text):
        base = slug(heading)
        count = seen.get(base, 0)
        result.add(base if count == 0 else f"{base}-{count}")
        seen[base] = count + 1
    return result


@pytest.mark.parametrize("page", public_pages())
def test_every_public_page_has_an_english_copy(page: str) -> None:
    """Each public German page exists under docs/en/ with the same relative path."""
    assert (ENGLISH / page).is_file(), f"docs/en/{page} fehlt"


@pytest.mark.parametrize("page", public_pages())
def test_english_copy_keeps_the_outline(page: str) -> None:
    """The copy has the same headings at the same levels in the same order as the original."""
    english = ENGLISH / page
    if not english.is_file():
        pytest.skip("no copy, reported by the test above")
    original = [level for level, _ in headings((DOCS / page).read_text(encoding="utf-8"))]
    copy = [level for level, _ in headings(english.read_text(encoding="utf-8"))]
    assert copy == original


def test_english_endpoints_name_every_route_of_the_original() -> None:
    """``### METHOD /path`` sections stay untranslated, so both lists of routes are equal."""
    route = re.compile(r"^### (GET|POST|PUT|PATCH|DELETE) (\S+)", re.MULTILINE)
    original = route.findall((DOCS / "api" / "endpunkte.md").read_text(encoding="utf-8"))
    copy = route.findall((ENGLISH / "api" / "endpunkte.md").read_text(encoding="utf-8"))
    assert copy == original


def english_links() -> list[tuple[str, str]]:
    """Lists the relative links of the English pages.

    :return: Page (relative to docs/en/) and link target, for every link that is not a URL.
    """
    links = []
    for path in sorted(ENGLISH.rglob("*.md")):
        text = "\n".join(prose_lines(path.read_text(encoding="utf-8")))
        text = re.sub(r"`[^`\n]*`", "", text)
        for target in LINK.findall(text):
            if re.match(r"[a-z]+:", target):
                continue
            links.append((path.relative_to(ENGLISH).as_posix(), target))
    return links


@pytest.mark.parametrize(("page", "target"), english_links())
def test_links_of_the_english_pages_lead_somewhere(page: str, target: str) -> None:
    """Every relative link reaches a file, and every anchor a heading of its page."""
    file_part, _, anchor = target.partition("#")
    source = ENGLISH / page
    destination = (source.parent / file_part).resolve() if file_part else source
    assert destination.exists(), f"{page}: {target} führt ins Leere"
    if anchor and destination.suffix == ".md":
        assert anchor in anchors(destination.read_text(encoding="utf-8")), (
            f"{page}: Anker #{anchor} fehlt in {destination.name}"
        )


@pytest.mark.parametrize("page", sorted(str(p.relative_to(ENGLISH)) for p in ENGLISH.rglob("*.md")))
def test_every_english_page_has_a_german_original(page: str) -> None:
    """No English page outlives its German original after a rename or removal."""
    assert page in public_pages(), f"docs/en/{page} hat kein deutsches Original"
