# SPDX-License-Identifier: AGPL-3.0-or-later
"""Limits for the memory of a browser tab (#767).

Runs ``scripts/measure_browser_memory.py`` once: the app with demo data in a real Chromium, fixed
routes in one tab, 50 page changes and 50 htmx swaps of the list filter. The limits are those of
``docs/architektur/browser-speicher.md``; a breach is a bug. Needs Playwright (dependency group
``screenshots``), a Chromium and ``TEST_DATABASE_URL``; where one is missing the tests are
skipped, except in CI (job ``browser``), which has them. Run it locally with
``uv run --group screenshots pytest tests/test_browser_memory.py``.
"""

import argparse
import importlib.util
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent

# The measurement starts the app and a browser and walks 100 steps: more than the default 120 s
pytestmark = pytest.mark.timeout(600)

#: Limits per page of the walk and for the growth over the long runs
MAX_HEAP_MB = 50
MAX_NODES = 40_000
MAX_LISTENERS = 800
MAX_RENDERER_MB = 300
MAX_HEAP_GROWTH_MB = 5
MAX_LISTENER_GROWTH = 20
MAX_NODE_GROWTH = 200


@pytest.fixture(scope="module")
def readings() -> dict[str, list[dict[str, float]]]:
    """Runs the measurement once for all tests of the module.

    :return: The readings by run (``walk``, ``pages``, ``swaps``); skips without Playwright,
        Chromium or a database server.
    """
    if importlib.util.find_spec("playwright") is None:
        pytest.skip("Playwright is not installed (dependency group screenshots)")
    if not os.environ.get("TEST_DATABASE_URL"):
        pytest.skip("no TEST_DATABASE_URL")
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        from build_icons import find_browser

        try:
            find_browser()
        except SystemExit:
            pytest.skip("no Chromium found")
        import measure_browser_memory

        # Every other failure (seed, app start, browser) is a real failure, not a skip
        return measure_browser_memory.measure(
            argparse.Namespace(database_url=os.environ["TEST_DATABASE_URL"])
        )
    finally:
        sys.path.remove(str(ROOT / "scripts"))


def test_every_page_stays_under_the_limits(readings) -> None:  # noqa: ANN001
    """Heap, DOM nodes, listeners and the renderer stay below the fixed limits on each page."""
    for reading in readings["walk"]:
        label = reading["label"]
        assert reading["heap_mb"] < MAX_HEAP_MB, label
        assert reading["nodes"] < MAX_NODES, label
        assert reading["listeners"] < MAX_LISTENERS, label
        assert reading["rss_mb"] < MAX_RENDERER_MB, label


def test_page_changes_do_not_grow_the_tab(readings) -> None:  # noqa: ANN001
    """After the first rounds, more page changes in the same tab add (almost) nothing."""
    pages = readings["pages"]
    # The walk repeats every few steps, so compare readings 10 changes apart that fall in a cycle
    settled = pages[2:]
    assert (
        max(r["heap_mb"] for r in settled) - min(r["heap_mb"] for r in settled) < MAX_HEAP_GROWTH_MB
    )
    assert max(r["rss_mb"] for r in settled) < MAX_RENDERER_MB


def test_htmx_swaps_do_not_leak(readings) -> None:  # noqa: ANN001
    """Fifty swaps of the list filter keep heap, nodes and listeners where ten left them."""
    swaps = readings["swaps"]
    settled, last = swaps[1], swaps[-1]
    assert last["heap_mb"] - settled["heap_mb"] < MAX_HEAP_GROWTH_MB
    assert last["listeners"] - settled["listeners"] <= MAX_LISTENER_GROWTH
    assert last["nodes"] - settled["nodes"] <= MAX_NODE_GROWTH
