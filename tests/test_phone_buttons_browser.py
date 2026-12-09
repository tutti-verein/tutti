# SPDX-License-Identifier: AGPL-3.0-or-later
"""Measure the button widths of ``layout.css`` in a real Chromium (#675).

The text test in ``test_layout_css.py`` cannot see that a browser drops an invalid selector, so
this one lays out a static page with Bootstrap and ``layout.css`` at phone and desktop width and
compares the computed widths. It needs Playwright (dependency group ``screenshots``) and a
Chromium; where either is missing the tests are skipped, as in the CI job, which has neither.
Run it locally with ``uv run --group screenshots pytest tests/test_phone_buttons_browser.py``.
"""

import importlib.util
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
STATIC = ROOT / "src/tutti/static"

#: Test page: one wrapper per case, the buttons carry an id
PAGE = """<!doctype html><html><head>
<link rel="stylesheet" href="file://{static}/vendor/bootstrap/bootstrap.min.css">
<link rel="stylesheet" href="file://{static}/vendor/bootstrap-icons/bootstrap-icons.min.css">
<link rel="stylesheet" href="file://{static}/css/layout.css">
</head><body><div style="padding:16px">
<div class="nw-actions"><button id="single" class="btn btn-primary" type="submit">Speichern</button></div>
<div class="nw-actions"><noscript>x</noscript><input type="hidden" name="a" value="1">
  <button id="single-hidden" class="btn btn-primary">Speichern</button></div>
<div class="nw-actions"><form><input type="hidden" name="a" value="1">
  <button id="in-form" class="btn btn-danger">Löschen</button></form></div>
<div class="nw-actions"><div class="dropdown"><button id="in-dropdown" class="btn btn-outline-secondary">Mehr</button></div></div>
<div class="nw-actions"><button id="icon" class="btn btn-outline-secondary nw-icon-btn" aria-label="Drucken"><i class="bi bi-printer"></i></button></div>
<div class="nw-actions"><button id="icon-aria" class="btn btn-outline-secondary" aria-label="Drucken"><i class="bi bi-printer"></i></button></div>
<div class="nw-actions"><a id="pair-a" class="btn btn-outline-secondary" href="#">Abbrechen</a>
  <button id="pair-b" class="btn btn-primary">OK</button></div>
<div class="nw-actions nw-actions-flat"><button id="flat" class="btn btn-primary">Flach</button></div>
<div class="nw-page-head"><div><h1>Titel</h1></div><a id="head-btn" class="btn btn-outline-secondary" href="#">Export</a></div>
<div class="nw-page-head"><div><h1>Titel</h1></div>
  <button id="head-icon" class="btn btn-outline-secondary" aria-label="Drucken"><i class="bi bi-printer"></i></button>
  <span id="head-badge" class="badge text-bg-secondary">Entwurf</span></div>
<div class="nw-page-head"><div><h1>Titel</h1></div><div class="nw-actions"><button id="head-actions" class="btn btn-primary">Neu</button></div></div>
<p><button id="btn-sm" class="btn btn-sm btn-outline-secondary">Klein</button>
  <button id="btn-lg" class="btn btn-lg btn-primary">Groß</button>
  <select id="select-sm" class="form-select form-select-sm"><option>a</option></select>
  <span class="btn-group"><button id="group-first" class="btn btn-sm btn-primary">A</button>
  <button class="btn btn-sm btn-outline-secondary">B</button></span></p>
</div></body></html>"""  # noqa: E501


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
def measure(tmp_path_factory: pytest.TempPathFactory) -> Iterator[object]:
    """Provide ``measure(width, id, prop)``: the width, or a computed style, of an element.

    @param tmp_path_factory pytest factory for the folder of the static page
    @return generator yielding the measuring function; skips when Playwright or Chromium is missing
    """
    if importlib.util.find_spec("playwright") is None:
        pytest.skip("Playwright is not installed (dependency group screenshots)")
    browser_path = _chromium()
    if browser_path is None:
        pytest.skip("no Chromium found")
    from playwright.sync_api import sync_playwright

    page_file = tmp_path_factory.mktemp("phone-buttons") / "page.html"
    page_file.write_text(PAGE.format(static=STATIC))
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=browser_path)
        page = browser.new_page(viewport={"width": 390, "height": 800})

        def width_of(viewport: int, element: str, prop: str = "") -> float | str:
            page.set_viewport_size({"width": viewport, "height": 800})
            page.goto(f"file://{page_file}")
            if prop:
                return page.evaluate(
                    "([id, p]) => getComputedStyle(document.getElementById(id))[p]",
                    [element, prop],
                )
            return page.evaluate(
                "id => document.getElementById(id).getBoundingClientRect().width", element
            )

        yield width_of
        browser.close()


PHONE_FULL = 358  # 390 px minus 2 x 16 px padding
TOLERANCE = 1.5


@pytest.mark.parametrize(
    "element",
    ["single", "single-hidden", "in-form", "in-dropdown", "head-btn", "head-actions"],
)
def test_buttons_fill_the_content_width_on_a_phone(measure, element: str) -> None:  # noqa: ANN001
    """A lone button, one in a form or dropdown, and a page head button span the content (#675)."""
    assert abs(measure(390, element) - PHONE_FULL) < TOLERANCE


def test_pair_shares_the_row(measure) -> None:  # noqa: ANN001
    """Two buttons take half the width each."""
    assert abs(measure(390, "pair-a") - measure(390, "pair-b")) < TOLERANCE
    assert measure(390, "pair-a") < PHONE_FULL * 0.6


@pytest.mark.parametrize("element", ["icon", "icon-aria", "head-icon", "head-badge", "flat"])
def test_small_things_keep_their_size_on_a_phone(measure, element: str) -> None:  # noqa: ANN001
    """Icon-only buttons, badges and flat rows are not stretched."""
    assert measure(390, element) < 120


@pytest.mark.parametrize("element", ["single", "in-form", "head-btn", "pair-a", "head-actions"])
def test_buttons_keep_natural_width_from_576px(measure, element: str) -> None:  # noqa: ANN001
    """From 576 px on nothing is stretched."""
    assert measure(800, element) < 200


@pytest.mark.parametrize(
    ("element", "corner"),
    [
        ("single", "borderTopLeftRadius"),
        ("btn-sm", "borderTopLeftRadius"),
        ("btn-lg", "borderTopLeftRadius"),
        ("select-sm", "borderTopLeftRadius"),
        ("group-first", "borderTopLeftRadius"),
    ],
)
def test_every_button_size_has_the_same_corner_radius(measure, element: str, corner: str) -> None:  # noqa: ANN001
    """Small and large buttons and fields round like normal ones, 8 px (#675)."""
    assert measure(800, element, corner) == "8px"
