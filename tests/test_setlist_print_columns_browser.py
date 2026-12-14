# SPDX-License-Identifier: AGPL-3.0-or-later
"""Run ``print.js`` and ``print.css`` of the setlist in a real Chromium (#852).

The two-column print layout depends on measured row heights, which only a browser can give. The
tests build a static page in the markup of ``setlists/print.html`` (invented pieces of the
Stadtkapelle Beispielstadt), load the real script and stylesheet and look at the tables.
They need Playwright (dependency group ``screenshots``) and a Chromium and are skipped where
either is missing, as in the CI job. Run them with
``uv run --group screenshots pytest tests/test_setlist_print_columns_browser.py``.
"""

import importlib.util
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
STATIC = ROOT / "src/tutti/static"

PAGE = """<!doctype html><html><head>
<link rel="stylesheet" href="file://{static}/css/print.css">
<script src="file://{static}/js/print.js" defer></script>
</head><body><main class="sheet">
<div class="sheet-body" data-fit data-fit-width="178mm"{columns}>
<h1>Frühjahrskonzert der Stadtkapelle Beispielstadt</h1>
<table><thead><tr><th class="number">Nr.</th><th>Titel</th></tr></thead>
<tbody>{rows}</tbody></table>
</div></main></body></html>"""


def _rows(pieces: int, heading_before: set[int]) -> str:
    """Build table rows: numbered pieces, a heading row before each piece number in the set.

    @param pieces number of piece rows
    @param heading_before piece numbers (1-based) that get a heading row in front of them
    @return the HTML of the rows
    """
    rows = []
    for number in range(1, pieces + 1):
        if number in heading_before:
            rows.append(f'<tr class="heading-row"><td colspan="2">Block {number}</td></tr>')
        rows.append(
            f'<tr><td class="number">{number}</td><td><span class="title">Marsch Nr. {number}'
            f"</span></td></tr>"
        )
    return "".join(rows)


def _chromium() -> str | None:
    """Find a Chromium the same way ``scripts/build_icons.py`` does.

    @return path of the executable, or None when there is none
    """
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        from build_icons import find_browser

        return find_browser()
    except SystemExit:
        return None
    finally:
        sys.path.pop(0)


@pytest.fixture(scope="module")
def open_page(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Callable[..., object]]:
    """Provide ``open_page(width, pieces, headings, columns)`` returning the loaded page.

    @param tmp_path_factory pytest factory for the folder of the static pages
    @return generator yielding the function; skips when Playwright or Chromium is missing
    """
    if importlib.util.find_spec("playwright") is None:
        pytest.skip("Playwright is not installed (dependency group screenshots)")
    browser_path = _chromium()
    if browser_path is None:
        pytest.skip("no Chromium found")
    from playwright.sync_api import sync_playwright

    folder = tmp_path_factory.mktemp("setlist-columns")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=browser_path)
        page = browser.new_page()
        counter = 0

        def load(width: int, pieces: int, headings: set[int], two_columns: bool = True) -> object:
            nonlocal counter
            counter += 1
            file = folder / f"page{counter}.html"
            file.write_text(
                PAGE.format(
                    static=STATIC,
                    columns=' data-fit-columns="2"' if two_columns else "",
                    rows=_rows(pieces, headings),
                )
            )
            page.set_viewport_size({"width": width, "height": 900})
            page.goto(f"file://{file}")
            page.evaluate("document.fonts.ready")
            page.wait_for_timeout(100)
            return page

        yield load
        browser.close()


#: Headings inside the list; 20 sits where the balance would cut a 39 piece list in half
HEADINGS = {1, 10, 20, 30}

COUNT_TABLES = "document.querySelectorAll('.sheet-body table').length"
PIECES = "[...document.querySelectorAll('.sheet-body td.number')].map(td => td.textContent)"
LAST_OF_FIRST = (
    "document.querySelector('.sheet-body table tbody').lastElementChild"
    ".classList.contains('heading-row')"
)
ZOOM = "document.querySelector('.sheet-body').style.getPropertyValue('--fit-zoom')"


def test_long_list_is_split_in_two_tables_on_a_wide_screen(open_page) -> None:  # noqa: ANN001
    """Two tables, no column ends on a heading, all pieces in order (#852)."""
    page = open_page(1000, 39, HEADINGS)

    assert page.evaluate(COUNT_TABLES) == 2
    assert page.evaluate(LAST_OF_FIRST) is False
    assert page.evaluate(PIECES) == [str(n) for n in range(1, 40)]
    assert page.evaluate("document.querySelectorAll('.sheet-body thead').length") == 2


def test_phone_shows_one_column_after_the_print_cycle(open_page) -> None:  # noqa: ANN001
    """Printing splits the list on a phone, afterprint puts it back (#852)."""
    page = open_page(390, 39, HEADINGS)
    assert page.evaluate(COUNT_TABLES) == 1

    page.evaluate("window.dispatchEvent(new Event('beforeprint'))")
    assert page.evaluate(COUNT_TABLES) == 2
    page.evaluate("window.dispatchEvent(new Event('afterprint'))")

    assert page.evaluate(COUNT_TABLES) == 1
    assert page.evaluate(ZOOM) == "1"
    assert page.evaluate(PIECES) == [str(n) for n in range(1, 40)]


def test_wide_variant_stays_in_one_table(open_page) -> None:  # noqa: ANN001
    """Without data-fit-columns (variant Organisation) the list is only scaled (#852)."""
    page = open_page(1000, 39, HEADINGS, two_columns=False)

    assert page.evaluate(COUNT_TABLES) == 1


def test_short_list_stays_one_column_at_full_size(open_page) -> None:  # noqa: ANN001
    """A list that fits is neither split nor scaled (#852)."""
    page = open_page(1000, 4, set())

    assert page.evaluate(COUNT_TABLES) == 1
    assert page.evaluate(ZOOM) == "1"
