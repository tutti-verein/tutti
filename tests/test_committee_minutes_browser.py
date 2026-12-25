# SPDX-License-Identifier: AGPL-3.0-or-later
"""Run ``committee-minutes.js`` in a real Chromium against a static page and a mocked server (#595).

The page has the markup of ``minutes.html`` for one item. The save route is answered by Playwright,
so the test checks the script alone: typing saves, a dropped network keeps the text in
``localStorage`` and sends it when the network is back, and a 409 shows both versions and writes
nothing until the user chooses. Needs Playwright (dependency group ``screenshots``) and a Chromium;
where either is missing the tests are skipped, except in CI (job ``browser``).
"""
# ruff: noqa: E501

import importlib.util
import json
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
SCRIPT = (ROOT / "src/tutti/static/js/committee-minutes.js").read_text()
ORIGIN = "https://tutti.test"
SAVE_URL = f"{ORIGIN}/g/x/committee/meetings/m/minutes/items/i1"
PAGE = f"""<!doctype html><html><body>
<div data-minutes data-csrf="tok" data-storage-prefix="tutti-minutes:x:u1" data-msg-saved="Gespeichert"
  data-msg-saving="Speichert …" data-msg-pending="Speichert gleich …"
  data-msg-offline="Nicht gespeichert – wird nachgereicht" data-msg-conflict="Konflikt"
  data-msg-locked="Gesperrt" data-msg-failed="Nicht gespeichert">
<p id="minutes-status" data-state="saved"><i></i> <span data-status-text>Gespeichert</span></p>
<a data-jump="i1" href="#item-i1">1</a>
<article data-minute-item data-item-id="i1" data-version="3" id="item-i1">
<small data-item-status></small>
<form method="post" action="{SAVE_URL}" data-minute-form>
<input type="hidden" name="version" value="3" data-version-field>
<textarea name="result" data-result></textarea>
<input type="radio" name="outcome" value="open" data-label="Offen" checked>
<input type="radio" name="outcome" value="done" data-label="Erledigt">
<div data-locked hidden><span>Abgeschlossen</span><button type="button" data-locked-close>Schließen</button></div>
<div data-conflict hidden><p data-conflict-message></p><div data-conflict-server></div><div data-conflict-mine></div>
<button type="button" data-take-other>Andere</button><button type="button" data-take-mine>Meine</button></div>
<button type="submit" data-save>Speichern</button>
</form></article></div>
<script src="{ORIGIN}/committee-minutes.js"></script></body></html>"""


def _chromium() -> str | None:
    """Finds a Chromium the way ``scripts/build_icons.py`` does.

    :return: Path of the executable, ``None`` to let Playwright use its own.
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
    """Starts Chromium once for the module.

    :return: The Playwright browser; skips when Playwright or Chromium is missing.
    """
    if importlib.util.find_spec("playwright") is None:
        pytest.skip("Playwright is not installed (dependency group screenshots)")
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        try:
            launched = pw.chromium.launch(executable_path=_chromium())
        except Exception:  # noqa: BLE001 - no browser installed
            pytest.skip("no Chromium found")
        yield launched
        launched.close()


@pytest.fixture
def page(browser):  # noqa: ANN001, ANN201
    """Opens the test page in a fresh context; the save route answers from ``page.posts``.

    :param browser: The browser.
    :return: The page with a list ``posts`` of the bodies received and ``answer`` to set the reply.
    """
    context = browser.new_context()
    tab = context.new_page()
    tab.posts = []
    tab.reply = {"status": 200, "body": {"ok": True, "version": 4}}

    def handle(route):  # noqa: ANN001, ANN202
        request = route.request
        if request.url.endswith("committee-minutes.js"):
            route.fulfill(status=200, content_type="text/javascript", body=SCRIPT)
        elif request.method == "POST":
            tab.posts.append(request.post_data)
            route.fulfill(
                status=tab.reply["status"],
                content_type="application/json",
                body=json.dumps(tab.reply["body"]),
            )
        else:
            route.fulfill(status=200, content_type="text/html", body=PAGE)

    context.route(f"{ORIGIN}/**", handle)
    tab.goto(f"{ORIGIN}/page")
    yield tab
    context.close()


def status(page) -> str:  # noqa: ANN001
    """Reads the line at the top of the page.

    :param page: The page.
    :return: Its text.
    """
    return page.inner_text("[data-status-text]")


def test_typing_saves_after_a_pause(page) -> None:  # noqa: ANN001
    """Text typed into the result field is posted with the version and ends as "Gespeichert"."""
    page.fill("[data-result]", "Beschlossen.")
    page.wait_for_timeout(1800)
    assert status(page) == "Gespeichert"
    assert len(page.posts) == 1
    assert "result=Beschlossen." in page.posts[0]
    assert "version=3" in page.posts[0]
    assert page.evaluate("document.querySelector('[data-version-field]').value") == "4"
    assert page.evaluate("localStorage.getItem('tutti-minutes:x:u1:i1')") is None
    assert page.get_attribute("[data-jump]", "data-done") is not None


def test_dropped_network_keeps_the_text_and_sends_it_later(page) -> None:  # noqa: ANN001
    """With the network off the text stays in localStorage; back online it is sent and removed."""
    page.context.route(f"{ORIGIN}/g/**", lambda route: route.abort())
    page.fill("[data-result]", "Offline geschrieben")
    page.dispatch_event("[data-result]", "blur")
    page.wait_for_function(
        "document.querySelector('[data-status-text]').textContent.startsWith('Nicht gespeichert')"
    )
    kept = json.loads(page.evaluate("localStorage.getItem('tutti-minutes:x:u1:i1')"))
    assert kept["result"] == "Offline geschrieben"
    assert kept["version"] == 3
    page.context.unroute(f"{ORIGIN}/g/**")
    page.context.set_offline(False)
    page.evaluate("window.dispatchEvent(new Event('online'))")
    page.wait_for_function(
        "document.querySelector('[data-status-text]').textContent === 'Gespeichert'"
    )
    assert "result=Offline+geschrieben" in page.posts[-1]
    assert page.evaluate("localStorage.getItem('tutti-minutes:x:u1:i1')") is None


def test_text_kept_before_a_reload_is_sent_on_the_next_load(page) -> None:  # noqa: ANN001
    """A kept text is put back into the field and sent when the page loads again."""
    page.evaluate(
        "localStorage.setItem('tutti-minutes:x:u1:i1', JSON.stringify({result: 'Von gestern', outcome: 'done', version: 3, saved: Date.now()}))"
    )
    page.reload()
    page.wait_for_function(
        "document.querySelector('[data-status-text]').textContent === 'Gespeichert'"
    )
    assert page.input_value("[data-result]") == "Von gestern"
    assert "outcome=done" in page.posts[-1]
    assert page.evaluate("localStorage.getItem('tutti-minutes:x:u1:i1')") is None


def test_conflict_shows_both_versions_and_waits_for_a_choice(page) -> None:  # noqa: ANN001
    """A 409 shows both versions; keeping mine saves on the new version."""
    page.reply = {
        "status": 409,
        "body": {
            "ok": False,
            "conflict": True,
            "message": "Der Punkt wurde inzwischen geändert.",
            "server": {
                "result": "Text der anderen",
                "outcome": "done",
                "outcome_label": "Erledigt",
                "version": 7,
            },
        },
    }
    page.fill("[data-result]", "Mein Text")
    page.dispatch_event("[data-result]", "blur")
    page.wait_for_selector("[data-conflict]:not([hidden])")
    assert "Text der anderen" in page.inner_text("[data-conflict-server]")
    assert "Mein Text" in page.inner_text("[data-conflict-mine]")
    assert page.is_editable("[data-result]") is False
    assert len(page.posts) == 1
    page.reply = {"status": 200, "body": {"ok": True, "version": 8}}
    page.click("[data-take-mine]")
    page.wait_for_function(
        "document.querySelector('[data-status-text]').textContent === 'Gespeichert'"
    )
    assert "version=7" in page.posts[-1]
    assert "result=Mein+Text" in page.posts[-1]


def test_taking_the_other_version_writes_nothing(page) -> None:  # noqa: ANN001
    """ "Andere übernehmen" puts the server text into the field without a request."""
    page.reply = {
        "status": 409,
        "body": {
            "ok": False,
            "conflict": True,
            "message": "m",
            "server": {
                "result": "Server",
                "outcome": "done",
                "outcome_label": "Erledigt",
                "version": 9,
            },
        },
    }
    page.fill("[data-result]", "Mein Text")
    page.dispatch_event("[data-result]", "blur")
    page.wait_for_selector("[data-conflict]:not([hidden])")
    page.click("[data-take-other]")
    assert page.input_value("[data-result]") == "Server"
    assert len(page.posts) == 1
    assert page.evaluate("localStorage.getItem('tutti-minutes:x:u1:i1')") is None


def test_a_draft_older_than_a_week_is_dropped(page) -> None:  # noqa: ANN001
    """An old draft is neither put back nor sent; it is removed from the storage."""
    page.evaluate(
        "localStorage.setItem('tutti-minutes:x:u1:i1', JSON.stringify({result: 'Uralt', outcome: 'done', version: 3, saved: Date.now() - 8 * 24 * 3600 * 1000}))"
    )
    page.reload()
    page.wait_for_timeout(300)
    assert page.input_value("[data-result]") == ""
    assert page.posts == []
    assert page.evaluate("localStorage.getItem('tutti-minutes:x:u1:i1')") is None


def test_a_draft_of_another_user_is_left_alone(page) -> None:  # noqa: ANN001
    """Only the keys with the own user in the prefix are read; others are not touched or sent."""
    page.evaluate(
        "localStorage.setItem('tutti-minutes:x:u2:i1', JSON.stringify({result: 'Fremd', outcome: 'done', version: 3, saved: Date.now()}))"
    )
    page.reload()
    page.wait_for_timeout(300)
    assert page.input_value("[data-result]") == ""
    assert page.posts == []


def test_a_refusal_is_not_repeated_but_the_text_is_kept(page) -> None:  # noqa: ANN001
    """403, 404 and 422 stop the sending: one request, "Nicht gespeichert", text still stored."""
    page.reply = {"status": 404, "body": {"detail": "Not Found"}}
    page.fill("[data-result]", "Text")
    page.dispatch_event("[data-result]", "blur")
    page.wait_for_function(
        "document.querySelector('[data-status-text]').textContent === 'Nicht gespeichert'"
    )
    page.dispatch_event("[data-result]", "blur")
    page.evaluate("window.dispatchEvent(new Event('online'))")
    page.wait_for_timeout(300)
    assert len(page.posts) == 1
    assert page.evaluate("localStorage.getItem('tutti-minutes:x:u1:i1')") is not None


def test_a_server_error_is_sent_again_later(page) -> None:  # noqa: ANN001
    """A 5xx counts as a dropped network: the text stays and goes out with the next attempt."""
    page.reply = {"status": 503, "body": {}}
    page.fill("[data-result]", "Text")
    page.dispatch_event("[data-result]", "blur")
    page.wait_for_function(
        "document.querySelector('[data-status-text]').textContent.includes('nachgereicht')"
    )
    page.reply = {"status": 200, "body": {"ok": True, "version": 4}}
    page.evaluate("window.dispatchEvent(new Event('online'))")
    page.wait_for_function(
        "document.querySelector('[data-status-text]').textContent === 'Gespeichert'"
    )
    assert len(page.posts) == 2


def test_closed_minutes_keep_the_text_until_the_hint_is_closed(page) -> None:  # noqa: ANN001
    """On "locked" the text stays in the field and in the storage; closing the hint clears it."""
    page.reply = {"status": 409, "body": {"ok": False, "locked": True, "message": "zu"}}
    page.fill("[data-result]", "Wichtiger Text")
    page.dispatch_event("[data-result]", "blur")
    page.wait_for_selector("[data-locked]:not([hidden])")
    assert page.input_value("[data-result]") == "Wichtiger Text"
    assert page.evaluate("localStorage.getItem('tutti-minutes:x:u1:i1')") is not None
    page.click("[data-locked-close]")
    assert page.is_hidden("[data-locked]")
    assert page.evaluate("localStorage.getItem('tutti-minutes:x:u1:i1')") is None


def test_closed_minutes_send_nothing_when_the_hint_takes_the_focus(page) -> None:  # noqa: ANN001
    """Closing the hint leaves the text field; that neither keeps nor sends the text again (#1038)."""
    page.reply = {"status": 409, "body": {"ok": False, "locked": True, "message": "zu"}}
    page.click("[data-result]")
    page.keyboard.type("Wichtiger Text")
    page.wait_for_selector("[data-locked]:not([hidden])")
    page.click("[data-locked-close]")
    page.check("input[name=outcome][value=done]")
    page.click("[data-save]")
    page.wait_for_timeout(1500)
    assert len(page.posts) == 1
    assert page.is_hidden("[data-locked]")
    assert page.evaluate("localStorage.getItem('tutti-minutes:x:u1:i1')") is None


def test_logout_deletes_all_drafts_of_the_minutes(page) -> None:  # noqa: ANN001
    """The logout form (``confirm.js``) clears every ``tutti-minutes:*`` key and nothing else."""
    page.add_script_tag(content=(ROOT / "src/tutti/static/js/confirm.js").read_text())
    page.evaluate(
        """() => {
            localStorage.setItem('tutti-minutes:x:u1:i1', '{}');
            localStorage.setItem('tutti-minutes:y:u2:i9', '{}');
            localStorage.setItem('theme', 'dark');
            const form = document.createElement('form');
            form.method = 'post';
            form.action = '/auth/logout';
            form.id = 'logout';
            document.body.append(form);
            form.addEventListener('submit', (event) => event.preventDefault());
        }"""
    )
    page.evaluate("document.getElementById('logout').requestSubmit()")
    assert page.evaluate("Object.keys(localStorage)") == ["theme"]
