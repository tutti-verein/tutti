# SPDX-License-Identifier: AGPL-3.0-or-later
"""Run ``print.js`` and ``print.css`` of the setlist in a real Chromium (#852).

The two-column print layout depends on measured row heights, which only a browser can give. The
tests build a static page in the markup of ``setlists/print.html`` (invented pieces of the
Stadtkapelle Beispielstadt), load the real script and stylesheet and look at the tables.
They need Playwright (dependency group ``screenshots``) and a Chromium and are skipped where
either is missing, except in CI (job ``browser``). Run them with
``uv run --group screenshots pytest tests/test_setlist_print_columns_browser.py``.

#895 (Safari printed a blank sheet): the layout is computed once per print and held, resize and
fonts are ignored meanwhile, and it is only given back at the first user action after afterprint
(never on a timer). The tests dispatch the events by hand and stub ``window.print``.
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
</head><body><button data-print>Drucken</button><main class="sheet">
<div class="sheet-body" data-fit{width}{columns}>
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

        def load(
            width: int,
            pieces: int,
            headings: set[int],
            two_columns: bool = True,
            fit_width: bool = True,
        ) -> object:
            nonlocal counter
            counter += 1
            file = folder / f"page{counter}.html"
            file.write_text(
                PAGE.format(
                    static=STATIC,
                    width=' data-fit-width="178mm"' if fit_width else "",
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
    page.evaluate("window.dispatchEvent(new Event('pointermove'))")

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


COLUMNS_ARE_SPLIT = f"{COUNT_TABLES} === 2"
SHEET_HTML = "document.querySelector('.sheet-body').innerHTML"


def _fire(page, name: str) -> None:  # noqa: ANN001
    """Dispatch a window event such as ``beforeprint`` in the page.

    @param page the Playwright page
    @param name event name
    """
    page.evaluate(f"window.dispatchEvent(new Event('{name}'))")


OBSERVE = (
    "window.__changes = 0;"
    "new MutationObserver(() => window.__changes++)"
    ".observe(document.querySelector('.sheet-body'),"
    " {childList: true, subtree: true, attributes: true})"
)
RESIZE_AND_FONTS = (
    "window.dispatchEvent(new Event('resize'));"
    "document.fonts.ready.then(() => window.dispatchEvent(new Event('resize')))"
)
CLICK = "document.querySelector('[data-print]').click()"


def _user_action(page, name: str = "pointermove") -> None:  # noqa: ANN001
    """Dispatch a user input event the way the browser delivers it to the page.

    @param page the Playwright page
    @param name event name, such as ``pointermove`` or ``keydown``
    """
    page.evaluate(f"document.body.dispatchEvent(new Event('{name}', {{bubbles: true}}))")


@pytest.mark.parametrize("width", [390, 1000])
def test_resize_and_fonts_during_print_change_nothing(open_page, width: int) -> None:  # noqa: ANN001
    """resize and fonts.ready after beforeprint do not touch the sheet at all (#895)."""
    page = open_page(width, 39, HEADINGS)
    _fire(page, "beforeprint")
    page.evaluate(OBSERVE)
    zoom = page.evaluate(ZOOM)
    html = page.evaluate(SHEET_HTML)

    page.evaluate(RESIZE_AND_FONTS)
    page.wait_for_timeout(100)

    assert page.evaluate("window.__changes") == 0
    assert page.evaluate(COLUMNS_ARE_SPLIT) is True
    assert page.evaluate(ZOOM) == zoom
    assert page.evaluate(SHEET_HTML) == html


def test_second_beforeprint_does_not_compute_again(open_page) -> None:  # noqa: ANN001
    """The arrangement is computed once per print, a repeated beforeprint keeps it (#895)."""
    page = open_page(390, 39, HEADINGS)
    page.evaluate(OBSERVE)
    _fire(page, "beforeprint")
    page.wait_for_timeout(50)
    first = page.evaluate("window.__changes")
    assert first > 0
    _fire(page, "beforeprint")
    page.wait_for_timeout(50)

    assert page.evaluate("window.__changes") == first


def test_phone_layout_returns_only_after_a_user_action(open_page) -> None:  # noqa: ANN001
    """afterprint alone rebuilds nothing; the first user action afterwards does (#895)."""
    page = open_page(390, 39, HEADINGS)
    _fire(page, "beforeprint")
    assert page.evaluate(COUNT_TABLES) == 2

    _fire(page, "afterprint")
    page.wait_for_timeout(1000)
    assert page.evaluate(COUNT_TABLES) == 2

    _user_action(page, "keydown")
    assert page.evaluate(COUNT_TABLES) == 1
    assert page.evaluate(ZOOM) == "1"
    assert page.evaluate(PIECES) == [str(n) for n in range(1, 40)]


def test_beforeprint_after_afterprint_keeps_the_layout(open_page) -> None:  # noqa: ANN001
    """A beforeprint after an early afterprint keeps the layout, release is cancelled (#895)."""
    page = open_page(390, 39, HEADINGS)
    _fire(page, "beforeprint")
    _fire(page, "afterprint")
    _fire(page, "beforeprint")
    page.evaluate(OBSERVE)

    _user_action(page)  # the pending release was cancelled by the new beforeprint
    assert page.evaluate(COUNT_TABLES) == 2
    assert page.evaluate("window.__changes") == 0

    _fire(page, "afterprint")
    _user_action(page, "wheel")
    assert page.evaluate(COUNT_TABLES) == 1


def test_wide_screen_keeps_its_dom_after_the_print(open_page) -> None:  # noqa: ANN001
    """On a wide screen nothing is rebuilt or measured again after the print (#895)."""
    page = open_page(1000, 39, HEADINGS)
    _fire(page, "beforeprint")
    page.evaluate(OBSERVE)
    html = page.evaluate(SHEET_HTML)

    _fire(page, "afterprint")
    page.wait_for_timeout(100)
    _user_action(page)
    page.wait_for_timeout(100)

    assert page.evaluate("window.__changes") == 0
    assert page.evaluate(SHEET_HTML) == html


def test_click_lock_ends_at_the_next_user_action(open_page) -> None:  # noqa: ANN001
    """A second click is ignored; after any user action the button prints again (#895)."""
    page = open_page(390, 39, HEADINGS)
    # The trailing statement keeps evaluate() from calling the stub it just defined
    page.evaluate(
        "window.__prints = 0; window.__tablesAtPrint = 0;"
        "window.print = () => { window.__prints++;"
        f" window.__tablesAtPrint = {COUNT_TABLES}; }}; null"
    )

    page.evaluate(CLICK)
    page.evaluate(CLICK)
    assert page.evaluate("window.__prints") == 1
    assert page.evaluate("window.__tablesAtPrint") == 2

    page.wait_for_timeout(50)  # the release listeners are registered after the click
    _user_action(page, "keydown")
    page.evaluate(CLICK)
    assert page.evaluate("window.__prints") == 2
    assert page.evaluate("window.__tablesAtPrint") == 2


def test_click_lock_ends_at_afterprint(open_page) -> None:  # noqa: ANN001
    """afterprint lifts the click lock, the next click prints again (#895)."""
    page = open_page(1000, 4, set())
    page.evaluate("window.__prints = 0; window.print = () => { window.__prints++; }; null")

    page.evaluate(CLICK)
    _fire(page, "afterprint")
    page.evaluate(CLICK)

    assert page.evaluate("window.__prints") == 2


def test_block_without_width_and_columns_survives_a_print_cycle(open_page) -> None:  # noqa: ANN001
    """A block like the shift plan (no data-fit-width, no data-fit-columns) prints fine (#895)."""
    page = open_page(390, 20, set(), two_columns=False, fit_width=False)
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.evaluate("window.print = () => {}; null")

    page.evaluate(CLICK)
    _fire(page, "beforeprint")
    _fire(page, "afterprint")
    _user_action(page)
    page.evaluate(RESIZE_AND_FONTS)
    page.wait_for_timeout(100)

    assert errors == []
    assert page.evaluate(COUNT_TABLES) == 1


def test_blocked_print_releases_the_hold_at_the_next_user_action(open_page) -> None:  # noqa: ANN001
    """A click without any beforeprint ends the hold at the next user action (#895)."""
    page = open_page(390, 39, HEADINGS)
    page.evaluate("window.print = () => {}; null")

    page.evaluate(CLICK)
    assert page.evaluate(COUNT_TABLES) == 2
    page.wait_for_timeout(50)
    _user_action(page)

    assert page.evaluate(COUNT_TABLES) == 1
    assert page.evaluate(ZOOM) == "1"


def test_click_with_beforeprint_keeps_the_hold_at_a_user_action(open_page) -> None:  # noqa: ANN001
    """When beforeprint came, only the end after afterprint releases the hold (#895)."""
    page = open_page(390, 39, HEADINGS)
    page.evaluate("window.print = () => {}; null")

    page.evaluate(CLICK)
    _fire(page, "beforeprint")
    page.wait_for_timeout(50)
    _user_action(page)
    assert page.evaluate(COUNT_TABLES) == 2
