# SPDX-License-Identifier: AGPL-3.0-or-later
"""Measure the memory a tab of the web app needs in Chromium (#767).

Starts the app on a throwaway database with the demo data (like ``screenshots.py``), signs in
as the demo board member and walks fixed routes in ONE tab, because a leak only shows when the
tab lives long. After each step it forces a garbage collection and reads the counters of the
Chrome DevTools Protocol: JS heap in use, DOM nodes, event listeners and documents. It then
repeats the htmx list filter and the page changes many times and reports the growth.

Usage (needs Playwright, dependency group ``screenshots``, and a Chromium)::

    uv run --group screenshots python scripts/measure_browser_memory.py [--json out.json]

The same walk, with limits, is ``tests/test_browser_memory.py``. The procedure and the limits are
described in ``docs/architektur/browser-speicher.md``.
"""

import argparse
import json
import os
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import screenshots as shots  # noqa: E402  (shares the app start and the demo data)

MB = 1024 * 1024

#: CDP session of the browser, filled by ``measure`` (one entry) for the resident memory
BROWSER_CDP: list = []

#: Pages of the walk: name and path (``{running}`` etc. as in ``screenshots.py``)
WALK = [
    ("start", "/g/{group}"),
    ("scores", "/g/{group}/scores"),
    ("setlist", "/g/{group}/setlists/{setlist}"),
    ("inventory", "/g/{group}/inventory"),
    ("score-set", "/g/{group}/scores/{bigscore}"),
    ("organisation", "/g/{group}/organisation/projects/{project}"),
    ("minutes", "/g/{group}/committee/meetings/{running}/minutes"),
]

#: Number of page changes in the long run, and of htmx swaps of the filter
PAGE_CHANGES = 50
SWAPS = 50


@dataclass
class Sample:
    """One reading of the counters of a tab.

    :param label: What was just done.
    :param heap_mb: JS heap in use after a forced garbage collection, in MB.
    :param nodes: DOM nodes of all documents of the tab.
    :param listeners: JS event listeners.
    :param documents: Documents (frames and detached ones).
    :param rss_mb: Resident memory of all renderer processes in MB (Linux only, else 0): what the
        activity monitor shows for the tab, including images, layout and fonts.
    """

    label: str
    heap_mb: float
    nodes: int
    listeners: int
    documents: int
    rss_mb: float = 0.0


def renderer_rss_mb(browser_cdp) -> float:
    """Adds up the resident memory of the renderer processes of the browser.

    :param browser_cdp: CDP session of the browser (not of a page).
    :return: Megabytes; 0 where ``/proc`` is not available.
    """
    total = 0
    for process in browser_cdp.send("SystemInfo.getProcessInfo")["processInfo"]:
        if process["type"] != "renderer":
            continue
        try:
            for line in Path(f"/proc/{process['id']}/status").read_text().splitlines():
                if line.startswith("VmRSS:"):
                    total += int(line.split()[1]) * 1024
        except OSError:
            return 0.0
    return round(total / MB, 1)


def sample(cdp, label: str) -> Sample:
    """Collects garbage and reads the counters of the tab.

    :param cdp: CDP session of the page.
    :param label: Name of the reading.
    :return: The reading.
    """
    cdp.send("HeapProfiler.collectGarbage")
    metrics = {m["name"]: m["value"] for m in cdp.send("Performance.getMetrics")["metrics"]}
    return Sample(
        label,
        round(metrics["JSHeapUsedSize"] / MB, 2),
        int(metrics["Nodes"]),
        int(metrics["JSEventListeners"]),
        int(metrics["Documents"]),
        renderer_rss_mb(BROWSER_CDP[0]) if BROWSER_CDP else 0.0,
    )


def walk(page, cdp, base: str, ids: dict[str, str]) -> list[Sample]:
    """Visits every page of the walk once and reads the counters after each.

    :param page: Playwright page.
    :param cdp: CDP session of the page.
    :param base: Base URL of the app.
    :param ids: Values for the placeholders of the paths.
    :return: One reading per page.
    """
    readings = []
    for name, path in WALK:
        page.goto(base + path.format(**ids), wait_until="load")
        readings.append(sample(cdp, name))
    return readings


def long_run(page, cdp, base: str, ids: dict[str, str]) -> dict[str, list[Sample]]:
    """Changes pages and swaps the list filter many times in the same tab.

    :param page: Playwright page.
    :param cdp: CDP session of the page.
    :param base: Base URL of the app.
    :param ids: Values for the placeholders of the paths.
    :return: Readings by run: ``pages`` (every 10th page change) and ``swaps`` (every 10th swap).
    """
    runs: dict[str, list[Sample]] = {"pages": [], "swaps": []}
    paths = [path.format(**ids) for _name, path in WALK]
    page.goto(base + paths[0], wait_until="load")
    runs["pages"].append(sample(cdp, "page change 0"))
    for step in range(1, PAGE_CHANGES + 1):
        page.goto(base + paths[step % len(paths)], wait_until="load")
        if step % 10 == 0:
            runs["pages"].append(sample(cdp, f"page change {step}"))
    page.goto(base + f"/g/{ids['group']}/scores", wait_until="load")
    runs["swaps"].append(sample(cdp, "swap 0"))
    field = page.locator("#q")
    for step in range(1, SWAPS + 1):
        # The filter fires 300 ms after the input; wait for its answer so every swap really happens
        with page.expect_response(lambda r: "/scores" in r.url and "q=" in r.url):
            field.fill("a" if step % 2 else "b")
        page.wait_for_load_state("networkidle")
        if step % 10 == 0:
            runs["swaps"].append(sample(cdp, f"swap {step}"))
    return runs


def measure(args: argparse.Namespace) -> dict[str, object]:
    """Starts the app and the browser and runs the whole measurement.

    :param args: Parsed command line.
    :raise SystemExit: When Playwright, a Chromium or a database server is missing.
    :return: The readings, ready for JSON.
    """
    if not args.database_url:
        raise SystemExit("No Postgres: pass --database-url or set TEST_DATABASE_URL")
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise SystemExit(
            "Playwright is missing: run uv run --group screenshots python ..."
        ) from None
    from build_icons import find_browser

    chromium = find_browser()
    port = shots.free_port()
    with (
        shots.throwaway_database(args.database_url) as database_url,
        tempfile.TemporaryDirectory(prefix="tutti-mem-") as tmp,
    ):
        env = shots.app_environment(database_url, Path(tmp), port)
        cookie, setlist, project, _previous, _item, _meeting, running, *_others = (
            shots.prepare_data(env, Path(tmp))
        )
        bigscore = _others[-1]
        ids = {
            "group": shots.GROUP,
            "setlist": setlist,
            "project": project,
            "running": running,
            "bigscore": bigscore,
        }
        base = f"http://127.0.0.1:{port}"
        with shots.running_app(env, port, Path(tmp)), sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=chromium)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                context.add_cookies(
                    [
                        {
                            "name": shots.SESSION_COOKIE,
                            "value": cookie,
                            "domain": "127.0.0.1",
                            "path": "/",
                        }
                    ]
                )
                page = context.new_page()
                cdp = context.new_cdp_session(page)
                cdp.send("Performance.enable")
                BROWSER_CDP[:] = [browser.new_browser_cdp_session()]
                result: dict[str, object] = {
                    "walk": [asdict(s) for s in walk(page, cdp, base, ids)],
                }
                runs = long_run(page, cdp, base, ids)
                result.update({key: [asdict(s) for s in value] for key, value in runs.items()})
            finally:
                browser.close()
    return result


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parses the command line.

    :param argv: Arguments, ``None`` for ``sys.argv``.
    :return: The parsed options.
    """
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--json", type=Path, help="write the readings to this file")
    parser.add_argument(
        "--database-url",
        default=os.environ.get("TEST_DATABASE_URL"),
        help="URL of a Postgres server (default: TEST_DATABASE_URL); a throwaway database is made",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Measures and prints a table.

    :param argv: Arguments, ``None`` for ``sys.argv``.
    :return: Exit code 0.
    """
    args = parse_args(argv)
    result = measure(args)
    for group, readings in result.items():
        print(f"\n{group}")
        for reading in readings:
            print(
                f"  {reading['label']:<18} heap {reading['heap_mb']:>6} MB"
                f"  nodes {reading['nodes']:>6}"
                f"  listeners {reading['listeners']:>5}  documents {reading['documents']:>3}"
                f"  renderer {reading['rss_mb']:>6} MB"
            )
    if args.json:
        args.json.write_text(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
