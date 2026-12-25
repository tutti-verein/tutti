# SPDX-License-Identifier: AGPL-3.0-or-later
"""Try the lock of sent forms and the messages of failed htmx requests in a real Chromium (#1101).

``confirm.js`` and ``toasts.js`` work on the events of the browser and of htmx, a text test sees
none of that. The page is served by Playwright itself, a sent form leaves it open. It needs
Playwright (dependency group ``screenshots``) and a Chromium; where either is missing the tests are
skipped, except in CI (job ``browser``). Run it locally with
``uv run --group screenshots pytest tests/test_feedback_browser.py``.
"""

import importlib.util
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
STATIC = ROOT / "src/tutti/static"
SCRIPTS = {
    "bootstrap.js": STATIC / "vendor/bootstrap/bootstrap.bundle.min.js",
    "htmx.js": STATIC / "vendor/htmx.min.js",
    "toasts.js": STATIC / "js/toasts.js",
    "confirm.js": STATIC / "js/confirm.js",
}
ORIGIN = "https://tutti.test"
PAGE = """<!doctype html><html><head><meta charset="utf-8">
<script src="/bootstrap.js" defer></script><script src="/htmx.js" defer></script>
<script src="/toasts.js" defer></script><script src="/confirm.js" defer></script></head><body>
<div class="toast-container nw-toasts" data-close-label="Schließen" data-error-save="Nicht gespeichert."
 data-error-load="Nicht geladen." data-error-offline="Keine Verbindung."></div>
<form method="post" action="/save"><input name="title" value="a"><button id="send" name="action" value="save">Speichern</button></form>
<form method="post" action="/file" data-nw-download><button id="download">PDF</button></form>
<form method="post" action="/save" data-confirm="Wirklich?"><button id="ask">Löschen</button></form>
<select id="status" name="status" hx-post="/status" hx-swap="none"><option value="open" selected>offen</option><option value="done">erledigt</option></select>
<button id="own" data-nw-own-error hx-post="/status" hx-swap="none">Eigene Meldung</button>
<button id="load" hx-get="/part" hx-swap="none">Laden</button>
<input id="search" name="q" hx-get="/part" hx-trigger="input" hx-swap="none">
</body></html>"""  # noqa: E501


def _chromium() -> str | None:
    """Find a Chromium the same way ``scripts/build_icons.py`` does.

    :return: Path of the executable, ``None`` when there is none.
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
def browser() -> Iterator[object]:
    """Start Chromium once for the module.

    :return: The Playwright browser; skips when Playwright or Chromium is missing.
    """
    if importlib.util.find_spec("playwright") is None:
        pytest.skip("Playwright is not installed (dependency group screenshots)")
    browser_path = _chromium()
    if browser_path is None:
        pytest.skip("no Chromium found")
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        launched = pw.chromium.launch(executable_path=browser_path)
        yield launched
        launched.close()


@pytest.fixture
def page(browser):  # noqa: ANN001, ANN201
    """Open the page; ``page.posts`` lists what was sent.

    ``/save`` answers 204, so the browser stays on the page like before a slow answer, ``/file`` is
    a download. ``page.answer`` is the status and body of every htmx request, status 0 means no
    connection.

    :param browser: The browser.
    :return: The page.
    """
    context = browser.new_context()
    tab = context.new_page()
    tab.posts, tab.answer = [], (500, "")

    def handle(route):  # noqa: ANN001, ANN202
        path = route.request.url.removeprefix(ORIGIN).split("?")[0]
        if path.lstrip("/") in SCRIPTS:
            route.fulfill(content_type="text/javascript", body=SCRIPTS[path[1:]].read_text())
        elif path == "/save":
            tab.posts.append(route.request.post_data)
            route.fulfill(status=204)
        elif path == "/file":
            tab.posts.append(path)
            route.fulfill(
                body="%PDF", headers={"Content-Disposition": "attachment; filename=a.pdf"}
            )
        elif path in ("/status", "/part"):
            status, body = tab.answer
            if status:
                route.fulfill(status=status, content_type="text/html; charset=utf-8", body=body)
            else:
                route.abort()
        else:
            route.fulfill(content_type="text/html; charset=utf-8", body=PAGE)

    context.route(f"{ORIGIN}/**", handle)
    tab.goto(f"{ORIGIN}/page")
    yield tab
    context.close()


def toasts(page) -> list[str]:  # noqa: ANN001
    """Wait for the answer and read the messages shown.

    :param page: The page.
    :return: Texts of the red toasts.
    """
    page.wait_for_timeout(300)
    return page.locator(".nw-toast-danger .nw-toast-body span").all_inner_texts()


def press(page, element: str) -> None:  # noqa: ANN001
    """Click without waiting for the navigation the click starts.

    :param page: The page.
    :param element: Id of the button.
    """
    page.evaluate("id => document.getElementById(id).click()", element)
    page.wait_for_timeout(200)


def test_a_second_click_does_not_send_a_form_twice(page) -> None:  # noqa: ANN001
    """The first click sends the form with the value of its button, the second one nothing."""
    press(page, "send")
    press(page, "send")

    assert len(page.posts) == 1
    assert "action=save" in page.posts[0]


def test_the_sent_button_is_marked_and_free_again_after_going_back(page) -> None:  # noqa: ANN001
    """The button says that it is busy; a page that comes back from the cache has no locks."""
    press(page, "send")
    state = page.evaluate(
        "() => { const busy = () => document.getElementById('send').getAttribute('aria-busy');"
        " const before = busy(); window.dispatchEvent(new Event('pageshow'));"
        " return [before, busy()]; }"
    )

    assert state == ["true", None]
    press(page, "send")
    assert len(page.posts) == 2


def test_a_download_can_be_fetched_again(page) -> None:  # noqa: ANN001
    """The page stays after a download, so its form is not locked."""
    press(page, "download")
    press(page, "download")

    assert page.posts == ["/file", "/file"]


def test_a_question_answered_with_no_leaves_the_form_free(page) -> None:  # noqa: ANN001
    """Whoever refuses the question can send the form afterwards."""
    answers = [False, True]
    page.on("dialog", lambda box: box.accept() if answers.pop(0) else box.dismiss())
    press(page, "ask")
    assert page.posts == []
    press(page, "ask")
    assert len(page.posts) == 1


def test_a_refused_change_is_reported_and_taken_back(page) -> None:  # noqa: ANN001
    """The list falls back to the stored value and the reason of the server is shown once."""
    page.answer = (409, '<p data-nw-reason="Schon erledigt.">Schon erledigt.</p>')
    page.select_option("#status", "done")
    assert toasts(page) == ["Schon erledigt."]
    assert page.input_value("#status") == "open"

    page.select_option("#status", "done")
    assert toasts(page) == ["Schon erledigt."]


@pytest.mark.parametrize(
    ("status", "message"), [(500, "Nicht gespeichert."), (0, "Keine Verbindung.")]
)
def test_every_failure_has_its_message(page, status: int, message: str) -> None:  # noqa: ANN001
    """An error without a reason and a lost connection are told apart."""
    page.answer = (status, "")
    page.select_option("#status", "done")

    assert toasts(page) == [message]


def test_loading_reports_only_what_somebody_asked_for(page) -> None:  # noqa: ANN001
    """A click waits for an answer, a search while typing does not; own messages stay alone."""
    page.fill("#search", "a")
    press(page, "own")
    assert toasts(page) == []
    press(page, "load")
    assert toasts(page) == ["Nicht geladen."]


@pytest.mark.parametrize("refused", [False, True])
def test_leaving_a_refused_form_asks_first(page, refused: bool) -> None:  # noqa: ANN001
    """A form that came back with its input is not saved, although nobody has typed yet (#1297)."""
    mark = " data-unsaved" if refused else ""
    body = (
        '<!doctype html><script src="/confirm.js" defer></script>'
        f'<form method="post" action="/save" data-warn-unsaved{mark}></form><a href="/page">x</a>'
    )
    page.route("**/form", lambda route: route.fulfill(content_type="text/html", body=body))
    page.goto(f"{ORIGIN}/form")
    asked = []
    page.on("dialog", lambda box: (asked.append(box.type), box.accept()))

    page.click("a")
    page.wait_for_url(f"{ORIGIN}/page")

    assert asked == (["beforeunload"] if refused else [])
