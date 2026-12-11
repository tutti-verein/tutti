# SPDX-License-Identifier: AGPL-3.0-or-later
"""Takes the screenshots of ``docs/screenshots/`` (README and website) from the demo data.

Run it with ``make screenshots`` or ``uv run --group screenshots python scripts/screenshots.py``.
The script builds a throwaway database, migrates it, seeds the invented demo clubs, signs in a
fake board member of "Stadtkapelle Beispielstadt" without an identity provider, starts the app
on a free port and takes every motif of ``MOTIFS`` in the requested devices and color schemes.
Server and database are removed at the end, also after an error.

Why Python and not a Node script: seeding, migrations and the session cookie already live in
Python (``tutti.seed``, ``tests.factories``, ``tests.helpers``), so one language drives the whole
run. The Playwright package comes from the dependency group ``screenshots`` (Apache-2.0), so a
Mac needs only uv. The browser is not downloaded: the script uses an installed Chromium, found
like in ``build_icons.py`` (``$CHROMIUM``, ``PATH`` or ``$PLAYWRIGHT_BROWSERS_PATH``).

Color scheme: the app reads the cookie ``tutti_color_mode`` (``light``, ``dark`` or ``system``).
The script sets it explicitly and also the browser preference, so "dark" is dark either way.

Importing the module has no side effects, the tests read ``MOTIFS`` to compare it with the files.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "docs" / "screenshots"
GROUP = "beispielstadt"
USER_NAME = "Max Mustermann"
SESSION_COOKIE = "tutti_session"
COLOR_MODE_COOKIE = "tutti_color_mode"


@dataclass(frozen=True)
class Device:
    """Viewport of a screenshot.

    :param key: Part of the file name (``desktop`` or ``handy``).
    :param width: CSS width in pixels.
    :param height: CSS height in pixels.
    :param scale: Device scale factor; the PNG has ``width * scale`` pixels.
    :param mobile: Whether the browser emulates a phone (touch, mobile viewport).
    """

    key: str
    width: int
    height: int
    scale: int
    mobile: bool


@dataclass(frozen=True)
class Motif:
    """One shown page; one PNG per color scheme.

    :param name: First part of the file name and the name for ``--only``.
    :param path: Page path, ``{setlist}`` is replaced by the id of the demo setlist, ``{project}``
        by the id of the demo festival (#446), ``{project_prev}`` by the id of last year's festival
        with its feedback (#620), ``{item}`` by the id of the demo tuba (repair, returned handover,
        photo).
    :param device: Device key from ``DEVICES``.
    :param schemes: Color schemes, file name suffix ``hell`` or ``dunkel``.
    :param wait_for: CSS selector that must be visible before the shot, empty for none.
    :param scroll_to: CSS selector of an element scrolled to the top of the viewport before the
        shot, empty to stay at the top of the page.
    """

    name: str
    path: str
    device: str
    schemes: tuple[str, ...] = ("hell", "dunkel")
    wait_for: str = "main"
    scroll_to: str = ""


DEVICES = {
    "desktop": Device("desktop", 1280, 760, 1, False),
    "handy": Device("handy", 390, 780, 2, True),
}

# Color scheme of the file name -> value of the cookie and of prefers-color-scheme
SCHEMES = {"hell": "light", "dunkel": "dark"}

# Heading of the entry list on the feedback page, scrolled to so the entries (not only the quick
# entry form) are visible
FEEDBACK_LIST = "#feedback-list-heading"

# Every file in docs/screenshots/ belongs to exactly one entry (tests/test_screenshots.py).
# The website shows them through its screenshots.yaml, the README shows noten-desktop-*.
MOTIFS = (
    Motif("noten", f"/g/{GROUP}/scores", "desktop"),
    Motif("noten", f"/g/{GROUP}/scores", "handy"),
    # Inventory: start page with figures and charts, the clothing list filtered to issued items
    # (the current loans, several uniform parts of one handover), one item with history
    Motif("inventar", f"/g/{GROUP}/inventory", "desktop"),
    Motif("inventar", f"/g/{GROUP}/inventory", "handy"),
    Motif("inventar-gegenstand", f"/g/{GROUP}/inventory/instruments/{{item}}", "desktop"),
    Motif("ausgabe", f"/g/{GROUP}/inventory/clothing?status=issued", "desktop"),
    Motif("setlist", f"/g/{GROUP}/setlists/{{setlist}}", "desktop"),
    Motif("setlist", f"/g/{GROUP}/setlists/{{setlist}}", "handy"),
    Motif("verwaltung", f"/g/{GROUP}/admin/members", "desktop"),
    Motif("druckansicht", f"/g/{GROUP}/setlists/{{setlist}}/print", "desktop", ("hell",)),
    # Projects of the organisation module with progress and next milestone (#443)
    Motif("organisation", f"/g/{GROUP}/organisation/projects", "desktop"),
    # Schedule of the summer festival as Gantt chart (#446), on a phone with the fixed name column
    Motif("zeitplan", f"/g/{GROUP}/organisation/projects/{{project}}/timeline", "desktop"),
    Motif("zeitplan", f"/g/{GROUP}/organisation/projects/{{project}}/timeline", "handy"),
    # Feedback list of last year's festival with entries of every category and status (#620)
    Motif(
        "feedback",
        f"/g/{GROUP}/organisation/projects/{{project_prev}}/feedback",
        "desktop",
        scroll_to=FEEDBACK_LIST,
    ),
    Motif(
        "feedback",
        f"/g/{GROUP}/organisation/projects/{{project_prev}}/feedback",
        "handy",
        scroll_to=FEEDBACK_LIST,
    ),
)

# Demo setlist shown by the setlist motifs (see src/tutti/seed/noten.py)
SETLIST_NAME = "Jahreskonzert"
# Demo project shown by the schedule motifs (see src/tutti/seed/organisation.py)
PROJECT_NAME = "Sommerfest Beispielstadt"
# Demo item shown by the item motif: it has a photo, a returned handover and an open repair
ITEM_NAME = "Tuba"
# Last year's festival, holds the demo feedback (see _feedback in src/tutti/seed/organisation.py)
PREV_PROJECT_NAME = "Sommerfest (Vorjahr)"

# Turns off transitions, toasts and the focus ring so two runs look alike
STABILIZE_CSS = """
*, *::before, *::after { animation: none !important; transition: none !important;
  caret-color: transparent !important; }
:focus, :focus-visible { outline: none !important; box-shadow: none !important; }
.toast, .toast-container { display: none !important; }
"""


def file_name(motif: Motif, scheme: str) -> str:
    """Builds the file name of one screenshot.

    :param motif: The motif.
    :param scheme: ``hell`` or ``dunkel``.
    :return: For example ``noten-desktop-hell.png``.
    """
    return f"{motif.name}-{motif.device}-{scheme}.png"


def expected_files() -> set[str]:
    """Lists every file name the script produces.

    :return: File names of all motifs and color schemes.
    """
    return {file_name(m, scheme) for m in MOTIFS for scheme in m.schemes}


def free_port() -> int:
    """Asks the system for a free TCP port on localhost.

    :return: The port number.
    """
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def admin_url(database_url: str) -> str:
    """Derives the connection string of the ``postgres`` maintenance database.

    :param database_url: SQLAlchemy URL of any database on the server.
    :return: The same server with the database ``postgres``, as a plain libpq-style SQLAlchemy URL.
    """
    parts = urlsplit(database_url)
    return urlunsplit(parts._replace(path="/postgres"))


def with_database(database_url: str, name: str) -> str:
    """Replaces the database name of a URL.

    :param database_url: SQLAlchemy URL.
    :param name: New database name.
    :return: The URL pointing to the database ``name``.
    """
    return urlunsplit(urlsplit(database_url)._replace(path=f"/{name}"))


@contextlib.contextmanager
def throwaway_database(server_url: str) -> Iterator[str]:
    """Creates an empty database and drops it again, also after an error.

    :param server_url: SQLAlchemy URL of a database on the server to use.
    :return: Context manager yielding the URL of the new database.
    """
    from sqlalchemy import create_engine, text

    name = f"tutti_shots_{os.getpid()}"
    engine = create_engine(admin_url(server_url), isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    try:
        yield with_database(server_url, name)
    finally:
        with engine.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        engine.dispose()


def app_environment(database_url: str, data_dir: Path, port: int) -> dict[str, str]:
    """Builds the environment of the throwaway app.

    :param database_url: Database of the run.
    :param data_dir: Directory for uploads and files.
    :param port: Port of the app.
    :return: Environment variables for migration, seed and server, set explicitly and never
        inherited from ``os.environ``. ``Settings`` also reads ``.env`` of the working directory,
        so everything but Alembic (which needs the repository as working directory) runs in the
        empty ``data_dir`` parent instead, see ``run_dir``.
    """
    # Start from PATH and HOME only: nothing from the caller's environment (Valkey, S3, demo mode,
    # metrics, ...) may change what the screenshots show
    env = {key: os.environ[key] for key in ("PATH", "HOME", "LANG", "LC_ALL") if key in os.environ}
    env.update(
        DATABASE_URL=database_url,
        SECRET_KEY=secrets.token_hex(32),
        DATA_DIR=str(data_dir),
        BASE_URL=f"http://127.0.0.1:{port}",
        OIDC_ISSUER="http://127.0.0.1:9",
        OIDC_CLIENT_ID="x",
        OIDC_CLIENT_SECRET="x",
        IMPORT_WORKER="false",
        STORAGE_BACKEND="local",
        VALKEY_URL="",
        DEMO_MODE="false",
        METRICS_ENABLED="false",
        OIDC_PROVIDER="generic",
        TZ="Europe/Berlin",
        PYTHONPATH=str(ROOT),
    )
    return env


def mask_urls(text: str) -> str:
    """Hides credentials of database URLs in a text.

    :param text: Output of a failed command.
    :return: The text with every ``scheme://user:password@host`` URL replaced by ``<url>``.
    """
    return re.sub(r"[a-z+]+://\S+@\S+", "<url>", text)


def tail(text: str, lines: int = 20) -> str:
    """Keeps the last lines of a text with database URLs masked.

    :param text: Command output.
    :param lines: Number of lines to keep.
    :return: The masked tail.
    """
    return mask_urls("\n".join(text.strip().splitlines()[-lines:]))


def run_step(command: list[str], env: dict[str, str], cwd: Path) -> str:
    """Runs one setup command and reports the end of its stderr when it fails.

    :param command: Command line.
    :param env: Environment of the process.
    :param cwd: Working directory.
    :raise SystemExit: When the command fails; the message holds the last stderr lines.
    :return: Standard output of the command.
    """
    result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True)
    if result.returncode != 0:
        name = " ".join(command[:3]) if command[1] != "-c" else "python snippet"
        raise SystemExit(f"{name} failed:\n{tail(result.stderr)}")
    return result.stdout


def prepare_data(env: dict[str, str], run_dir: Path) -> tuple[str, str, str, str, str]:
    """Migrates and seeds the database and creates the signed-in board member.

    :param env: Environment from ``app_environment``.
    :param run_dir: Empty working directory, so ``Settings`` finds no ``.env``.
    :raise SystemExit: When a step fails, with the end of its stderr.
    :return: Value of the session cookie and ids (UUID text) of the demo setlist, this year's
        festival, last year's festival and the demo tuba.
    """
    # Alembic finds its scripts relative to the repository; the URL comes from DATABASE_URL
    run_step([sys.executable, "-m", "alembic", "upgrade", "head"], env, ROOT)
    run_step([sys.executable, "-m", "tutti.seed"], env, run_dir)
    code = (
        "import time\n"
        "from sqlalchemy import create_engine, select\n"
        "from sqlalchemy.orm import Session\n"
        "from tutti.config import get_settings\n"
        "from tutti.models import Group, InventoryItem, PlanningProject, Role, Setlist\n"
        "from tests.factories import add_member, make_user\n"
        "from tests.helpers import sign_session\n"
        "settings = get_settings()\n"
        "with Session(create_engine(settings.database_url)) as db:\n"
        f"    user = make_user(db, {USER_NAME!r})\n"
        f"    group = db.scalar(select(Group).where(Group.slug == {GROUP!r}))\n"
        '    add_member(db, group, user, Role.EDITOR, extra_roles=("board",))\n'
        "    setlist = db.scalar(select(Setlist).where(Setlist.group_id == group.id,\n"
        f"        Setlist.name == {SETLIST_NAME!r}))\n"
        '    session = {"user_id": str(user.id), "csrf_token": "x", "login_at": int(time.time())}\n'
        "    print(sign_session(session, settings))\n"
        "    print(setlist.id)\n"
        "    project = db.scalar(select(PlanningProject).where(\n"
        "        PlanningProject.group_id == group.id,\n"
        f"        PlanningProject.name == {PROJECT_NAME!r}))\n"
        "    print(project.id)\n"
        "    previous = db.scalar(select(PlanningProject).where(\n"
        "        PlanningProject.group_id == group.id,\n"
        f"        PlanningProject.name == {PREV_PROJECT_NAME!r}))\n"
        "    print(previous.id)\n"
        "    item = db.scalar(select(InventoryItem).where(\n"
        "        InventoryItem.group_id == group.id,\n"
        f"        InventoryItem.name == {ITEM_NAME!r}))\n"
        "    print(item.id)\n"
    )
    output = run_step([sys.executable, "-c", code], env, run_dir)
    cookie, setlist_id, project_id, previous_id, item_id = output.split()[-5:]
    return cookie, setlist_id, project_id, previous_id, item_id


@contextlib.contextmanager
def running_app(env: dict[str, str], port: int, run_dir: Path) -> Iterator[None]:
    """Starts uvicorn and stops it again, also after an error.

    :param env: Environment from ``app_environment``.
    :param port: Port to listen on.
    :param run_dir: Empty working directory; the server log is written there.
    :raise SystemExit: When the app exits early or does not answer within 60 seconds, with the end
        of its log.
    :return: Context manager that is active while the server runs.
    """
    log_path = run_dir / "uvicorn.log"
    log = log_path.open("w")
    server = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "tutti.main:create_app",
            "--factory",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        cwd=run_dir,
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    try:
        deadline = time.monotonic() + 60
        while True:
            if server.poll() is not None:
                raise SystemExit(f"The app exited early:\n{tail(log_path.read_text())}")
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2):
                    break
            except (urllib.error.URLError, OSError):
                if time.monotonic() > deadline:
                    raise SystemExit(
                        f"The app did not answer on /health:\n{tail(log_path.read_text())}"
                    ) from None
                time.sleep(0.3)
        yield
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
        log.close()


def take_shot(browser, base: str, cookie: str, motif: Motif, scheme: str, out: Path, path: str):
    """Takes one screenshot in a fresh browser context.

    :param browser: Playwright browser.
    :param base: Base URL of the app.
    :param cookie: Value of the session cookie.
    :param motif: The motif.
    :param scheme: ``hell`` or ``dunkel``.
    :param out: Output directory.
    :param path: Page path with the setlist id filled in.
    :raise RuntimeError: When the page is not the wanted one (login page, error page).
    """
    device = DEVICES[motif.device]
    mode = SCHEMES[scheme]
    context = browser.new_context(
        viewport={"width": device.width, "height": device.height},
        device_scale_factor=device.scale,
        is_mobile=device.mobile,
        has_touch=device.mobile,
        color_scheme=mode,
        reduced_motion="reduce",
        bypass_csp=True,  # the app forbids inline styles, the stabilizing style tag needs this
        locale="de-DE",
        timezone_id="Europe/Berlin",
    )
    try:
        host = {"domain": "127.0.0.1", "path": "/"}
        context.add_cookies(
            [
                {"name": SESSION_COOKIE, "value": cookie, **host},
                {"name": COLOR_MODE_COOKIE, "value": mode, **host},
            ]
        )
        page = context.new_page()
        response = page.goto(base + path, wait_until="load")
        if response is None or response.status != 200 or "/login" in page.url:
            status = response.status if response else "none"
            raise RuntimeError(f"{path}: unexpected answer (status {status}, url {page.url})")
        if motif.wait_for:
            page.wait_for_selector(motif.wait_for, state="visible")
        page.add_style_tag(content=STABILIZE_CSS)
        page.evaluate("document.fonts.ready")
        page.wait_for_load_state("networkidle")
        theme = page.evaluate("document.documentElement.getAttribute('data-bs-theme')")
        if theme is not None and theme != mode:
            raise RuntimeError(f"{path}: expected theme {mode}, page has {theme}")
        if motif.scroll_to:
            page.locator(motif.scroll_to).scroll_into_view_if_needed()
            page.evaluate(
                "selector => document.querySelector(selector).scrollIntoView({block: 'start'})",
                motif.scroll_to,
            )
        else:
            page.evaluate("window.scrollTo(0, 0)")
        page.screenshot(path=str(out / file_name(motif, scheme)), full_page=False)
    finally:
        context.close()


def select_motifs(only: list[str] | None) -> list[Motif]:
    """Filters the motifs by name.

    :param only: Names from ``--only`` or ``None`` for all.
    :raise SystemExit: When a name is not a motif.
    :return: The chosen motifs in the order of ``MOTIFS``.
    """
    names = {m.name for m in MOTIFS}
    unknown = sorted(set(only or []) - names)
    if unknown:
        raise SystemExit(f"Unknown motif {', '.join(unknown)}; known: {', '.join(sorted(names))}")
    return [m for m in MOTIFS if not only or m.name in only]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parses the command line.

    :param argv: Arguments, ``None`` for ``sys.argv``.
    :return: The parsed options.
    """
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--only", action="append", metavar="NAME", help="motif to take, repeatable")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="output directory")
    parser.add_argument(
        "--database-url",
        default=os.environ.get("TEST_DATABASE_URL"),
        help="URL of a Postgres server (default: TEST_DATABASE_URL); a throwaway database is "
        "created on it, DATABASE_URL is never used",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Runs the whole procedure.

    :param argv: Arguments, ``None`` for ``sys.argv``.
    :raise SystemExit: When no database URL or no Chromium is available.
    :return: Exit code 0.
    """
    args = parse_args(argv)
    motifs = select_motifs(args.only)
    if not args.database_url:
        raise SystemExit(
            "No Postgres: pass --database-url or set TEST_DATABASE_URL (make services)"
        )
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise SystemExit(
            "Playwright is missing: run uv run --group screenshots python ..."
        ) from None
    sys.path.insert(0, str(Path(__file__).parent))
    from build_icons import find_browser

    try:
        chromium = find_browser()
    except SystemExit:
        raise SystemExit(
            "No Chromium found for the screenshots. Set CHROMIUM to its path or put chromium on "
            "PATH (or set PLAYWRIGHT_BROWSERS_PATH to a folder with a Playwright Chromium)."
        ) from None
    args.out.mkdir(parents=True, exist_ok=True)
    port = free_port()
    with (
        throwaway_database(args.database_url) as database_url,
        tempfile.TemporaryDirectory(prefix="tutti-shots-") as tmp,
    ):
        env = app_environment(database_url, Path(tmp), port)
        cookie, setlist_id, project_id, previous_id, item_id = prepare_data(env, Path(tmp))
        with running_app(env, port, Path(tmp)), sync_playwright() as pw:
            browser = pw.chromium.launch(
                executable_path=chromium, ignore_default_args=["--hide-scrollbars"]
            )
            try:
                for motif in motifs:
                    path = motif.path.format(
                        setlist=setlist_id,
                        project=project_id,
                        project_prev=previous_id,
                        item=item_id,
                    )
                    for scheme in motif.schemes:
                        take_shot(
                            browser,
                            f"http://127.0.0.1:{port}",
                            cookie,
                            motif,
                            scheme,
                            args.out,
                            path,
                        )
                        print(f"{args.out / file_name(motif, scheme)}")
            finally:
                browser.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
