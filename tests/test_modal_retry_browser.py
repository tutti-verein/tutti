# SPDX-License-Identifier: AGPL-3.0-or-later
"""Run ``modal-retry.js`` in a real Chromium against static pages and a mocked server (#790).

The pages have the markup of a refusing modal form (toast region, ``#retire-modal`` like the
inventory, the task and topic dialogs of the committee with their real scripts). The POST is
answered by Playwright: a redirect back to the page with or without a refusal toast, or an error
page. The tests check what the user sees afterwards: the dialog is open with the typed values and
the message at the field, nothing reopens after success or on another page, secrets are not kept,
and the mode of a dialog that a script fills per row is set again. Needs Playwright (dependency
group ``screenshots``) and a Chromium; where either is missing the tests are skipped, except in CI.
"""
# ruff: noqa: E501

import html
import importlib.util
import json
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
JS = ROOT / "src/tutti/static/js"
SCRIPTS = {
    "bootstrap.js": ROOT / "src/tutti/static/vendor/bootstrap/bootstrap.bundle.min.js",
    "toasts.js": JS / "toasts.js",
    "modal-retry.js": JS / "modal-retry.js",
    "committee-work.js": JS / "committee-work.js",
    "committee-topics.js": JS / "committee-topics.js",
    "setlist-recordings.js": JS / "setlist-recordings.js",
    "inventory-count.js": JS / "inventory-count.js",
    "register-honour-rule.js": JS / "register-honour-rule.js",
    "dialog-fill.js": JS / "dialog-fill.js",
    "register-admission.js": JS / "register-admission.js",
}
ORIGIN = "https://tutti.test"
TASK = {
    "action": "/save/task/1",
    "title": "Kasse prüfen",
    "note": "",
    "due_on": "",
    "names": "",
    "tentative": False,
    "status": "open",
    "item": "",
    "member": [],
    "seat": [],
    "locked": True,
}
TOPIC = {
    "action": "/save/topic/1",
    "title": "Probenraum",
    "description": "",
    "rubric": "",
    "wanted_meeting": "",
    "wanted_month": "",
    "confidential": False,
}

ROW = '<div class="nw-recording-row" data-recording-row><input type="text" name="label"{ID}><input type="url" name="url"><button type="button" data-recording-remove hidden>x</button></div>'
# The recordings dialog of a setlist (#778): repeated fields label/url, lines the script adds
RECORDINGS_MODAL = (
    '<button id="open-recordings" type="button" data-bs-toggle="modal" data-bs-target="#recordings-modal">Aufnahmen</button>'
    '<div class="modal" id="recordings-modal" tabindex="-1"><div class="modal-dialog"><div class="modal-content">'
    '<form method="post" action="/save/recordings" data-recordings-form data-max-lines="4">'
    '<h2 class="modal-title">Aufnahmen</h2><div class="modal-body"><div data-recording-rows>'
    + ROW.replace("{ID}", "")
    + "</div><template data-recording-template>"
    + ROW.replace("{ID}", ' id="l-__INDEX__"')
    + '</template><button type="button" id="add-line" data-recording-add hidden>Zeile hinzufügen</button>'
    '<p data-recording-limit hidden>Höchstens 4</p></div><div class="modal-footer">'
    '<button type="submit" id="send-recordings">Speichern</button></div></form></div></div></div>'
)
# The dialog of an honour (#1404): only the fields the chosen basis uses are there
HONOUR_MODAL = (
    '<button id="open-honour" type="button" data-bs-toggle="modal" data-bs-target="#honour-modal">Ehrung</button>'
    '<div class="modal" id="honour-modal" tabindex="-1"><div class="modal-dialog"><div class="modal-content">'
    '<form method="post" action="/save/honour"><h2 class="modal-title">Ehrung</h2><div class="modal-body">'
    '<input type="text" name="name" id="honour-name">'
    '<select name="basis" id="honour-basis" data-rule-basis><option value="none">Ohne Regel</option>'
    '<option value="active_years">Aktive Jahre</option><option value="total_years">Gesamt</option></select>'
    '<div data-rule-for="active_years total_years"><input type="number" name="years" id="honour-years"></div>'
    '<div data-rule-for="total_years"><input type="number" name="min_active_years" id="honour-least"></div>'
    '</div><button type="submit" id="send-honour">Speichern</button></form></div></div></div>'
)
# The dialog that takes a signed-in user into the group (#1375): filled per row, a new person on request
ADMISSION_VALUES = {"user_id": "u1", "first_name": "Max", "last_name": "Neu"}
ADMISSION_MODAL = (
    "".join(
        f'<button id="open-{name}" type="button" data-bs-toggle="modal" data-bs-target="#admission-modal" '
        f"data-action=\"/save/admission\" data-values='{json.dumps(ADMISSION_VALUES)}' "
        f"data-texts='{json.dumps({'person': 'Erika Muster'})}' data-parts=\"{part}\">Aufnehmen</button>"
        for name, part in (("newcomer", "choose"), ("known", "linked"))
    )
    + '<div class="modal" id="admission-modal" tabindex="-1" data-nw-fill><div class="modal-dialog"><div class="modal-content">'
    '<form method="post" action="/save/admission"><h2 class="modal-title">Aufnehmen</h2><div class="modal-body">'
    '<input type="hidden" name="user_id"><p data-part="linked" hidden id="linked-person" data-text="person"></p>'
    '<div data-part="choose"><select name="person_id" id="admission-person" required><option value="">Bitte wählen</option>'
    '<option value="new">Neu</option><option value="p1">Erika Muster</option></select>'
    '<div data-nw-new-person hidden><input name="first_name" id="admission-first"><input name="last_name" id="admission-last">'
    '<input type="checkbox" name="confirm_duplicate" value="1" id="admission-duplicate"></div></div>'
    '</div><button type="submit" id="send-admission">Aufnehmen</button></form></div></div></div>'
)


def page_html(toast: dict | None, with_modals: bool = True) -> str:
    """Builds a page like the layout renders it.

    :param toast: Refusal toast to show (``message``, optional ``field``, ``refused``), or ``None``.
    :param with_modals: Whether the page has the dialogs.
    :return: HTML of the page.
    """
    shown = ""
    if toast:
        field = f' data-field="{toast["field"]}"' if toast.get("field") else ""
        marked = " data-nw-refused" if toast.get("refused", True) else ""
        shown = (
            f'<div class="toast show nw-toast nw-toast-danger" role="alert"{field}{marked}>'
            f'<div class="nw-toast-body"><i></i><span>{html.escape(toast["message"])}</span>'
            '<button type="button" class="btn-close" data-bs-dismiss="toast"></button></div></div>'
        )
    modals = ""
    if with_modals:
        modals = f"""
<button id="open-retire" type="button" data-bs-toggle="modal" data-bs-target="#retire-modal">Aussondern</button>
<div class="modal" id="retire-modal" tabindex="-1"><div class="modal-dialog"><div class="modal-content">
<form method="post" action="/save/retire"><div class="modal-header"><h2 class="modal-title">Aussondern</h2></div>
<div class="modal-body">
<input type="hidden" name="csrf_token" value="tok">
<input type="date" name="retired_on" id="retired_on">
<textarea name="reason" id="reason"></textarea>
<input type="password" name="password" id="password">
<input type="text" name="app_secret" id="app_secret">
<input type="checkbox" name="keep" value="1" id="keep">
<input type="file" name="proof" id="proof">
</div><div class="modal-footer"><button type="submit" id="send-retire">Aussondern</button></div></form></div></div></div>

<button id="open-kept" type="button" data-bs-toggle="modal" data-bs-target="#kept-modal">Beleg</button>
<div class="modal" id="kept-modal" tabindex="-1"><div class="modal-dialog"><div class="modal-content">
<form method="post" action="/save/kept" data-nw-files-kept><div class="modal-body">
<input type="file" name="photos" id="photos"><input type="file" name="files" id="files">
</div><button type="submit" id="send-kept">Hochladen</button></form></div></div></div>
{RECORDINGS_MODAL}
{HONOUR_MODAL}
{ADMISSION_MODAL}
<button id="open-task" type="button" data-bs-toggle="modal" data-bs-target="#task-modal" data-return="/page#t" data-task='{json.dumps(TASK)}'>Aufgabe</button>
<div class="modal" id="task-modal" tabindex="-1" data-work-modal="task"><div class="modal-dialog"><div class="modal-content">
<form method="post" action="/save/task" data-work-form><h2 class="modal-title" data-title-edit="Aufgabe ändern" data-title-new="Aufgabe hinzufügen">Aufgabe hinzufügen</h2>
<div class="modal-body">
<input type="hidden" name="return_to" data-field="return_to">
<p data-locked-hint hidden>Titel gesperrt</p>
<input type="text" name="title" id="task-title" data-field="title">
<div data-edit-only hidden><select name="status" data-field="status"><option value="open">offen</option><option value="done">erledigt</option></select></div>
<p data-new-only>Gilt für die nächste Sitzung</p>
</div><div class="modal-footer"><button type="submit" id="send-task">Speichern</button></div></form></div></div></div>

<button id="open-topic" type="button" data-bs-toggle="modal" data-bs-target="#topic-modal" data-return="/page" data-topic='{json.dumps(TOPIC)}'>Thema</button>
<div class="modal" id="topic-modal" tabindex="-1" data-topic-modal><div class="modal-dialog"><div class="modal-content">
<form method="post" action="/save/topic" data-topic-form><h2 class="modal-title" data-title-edit="Thema ändern" data-title-new="Thema hinzufügen">Thema hinzufügen</h2>
<div class="modal-body">
<input type="hidden" name="return_to" data-field="return_to">
<input type="text" name="title" id="topic-title" data-field="title">
<input type="text" name="description" data-field="description">
<input type="text" name="rubric" data-field="rubric">
<select name="wanted_meeting" data-field="wanted_meeting"><option value="">-</option><option value="m1">Sitzung</option></select>
<input type="text" name="wanted_month" id="wanted_month" data-field="wanted_month">
<input type="checkbox" name="confidential" value="1" data-field="confidential">
</div><div class="modal-footer"><button type="submit" id="send-topic">Speichern</button></div></form></div></div></div>

<button id="open-count" type="button" data-bs-toggle="modal" data-bs-target="#count-entry-modal" data-entry-action="/save/entry/1" data-entry-title="Tuba" data-counted="" data-condition="" data-note="" data-found="true">Da</button>
<div class="modal" id="count-entry-modal" tabindex="-1"><div class="modal-dialog"><div class="modal-content">
<form method="post" action="/save/entry"><h2 class="modal-title"></h2>
<div class="modal-body">
<input type="hidden" name="return_to">
<input type="text" name="counted" id="count-counted">
<select name="condition"><option value="">-</option><option value="used">gebraucht</option></select>
<input type="text" name="note" id="count-note">
</div><div class="modal-footer"><button type="submit" name="action" value="save" id="send-count" data-count-save data-label-found="Da und speichern" data-label-save="Speichern">Speichern</button></div></form></div></div></div>"""
    return f"""<!doctype html><html><head><meta charset="utf-8">
<script src="{ORIGIN}/bootstrap.js" defer></script><script src="{ORIGIN}/toasts.js" defer></script><script src="{ORIGIN}/modal-retry.js" defer></script>
<script src="{ORIGIN}/setlist-recordings.js" defer></script><script src="{ORIGIN}/committee-work.js" defer></script><script src="{ORIGIN}/committee-topics.js" defer></script>
<script src="{ORIGIN}/inventory-count.js" defer></script><script src="{ORIGIN}/register-honour-rule.js" defer></script>
<script src="{ORIGIN}/dialog-fill.js" defer></script><script src="{ORIGIN}/register-admission.js" defer></script>
</head><body data-nw-file-again="Datei noch einmal.">
<div class="toast-container nw-toasts" role="region" data-close-label="Meldung schließen">{shown}</div>
{modals}
</body></html>"""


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
    """Opens ``/page`` in a fresh context; ``page.answer`` decides what the next POST gets.

    ``answer`` is a dict: ``toast`` (refusal shown after the redirect, or ``None``), ``to`` (path of
    the redirect, default ``/page``), ``error`` (a message: answer with an error page instead) and
    ``modals`` (whether ``/page`` has the dialogs). ``window.name`` keeps the last value written to the storage, so a test can read it after the navigation.

    :param browser: The browser.
    :return: The page.
    """
    context = browser.new_context()
    tab = context.new_page()
    tab.answer = {"toast": None, "to": "/page", "error": None, "field": None, "modals": True}
    tab.add_init_script(
        "const set = Storage.prototype.setItem;"
        "Storage.prototype.setItem = function (k, v) { window.name = v; return set.call(this, k, v); };"
    )

    def handle(route):  # noqa: ANN001, ANN202
        request = route.request
        path = request.url.removeprefix(ORIGIN)
        name = path.lstrip("/")
        if name in SCRIPTS:
            route.fulfill(
                status=200,
                content_type="text/javascript; charset=utf-8",
                body=SCRIPTS[name].read_text(),
            )
        elif request.method == "POST":
            answer = tab.answer
            if answer["error"]:
                body = (
                    f'<html><head><meta charset="utf-8"><script src="{ORIGIN}/bootstrap.js" defer></script>'
                    f'<script src="{ORIGIN}/toasts.js" defer></script>'
                    f'<script src="{ORIGIN}/modal-retry.js" defer></script></head><body><div class="nw-notice" data-nw-form-error="{html.escape(answer["error"])}"'
                    + (f' data-field="{answer["field"]}"' if answer["field"] else "")
                    + f'>{html.escape(answer["error"])}</div><div class="nw-toasts"></div></body></html>'
                )
                route.fulfill(status=400, content_type="text/html; charset=utf-8", body=body)
            else:
                # A fulfilled redirect is not routed again, so the answer is the target page itself,
                # with the address changed before the scripts run, as after a 303
                document = page_html(answer["toast"], answer["modals"] or answer["to"] == "/other")
                document = document.replace(
                    "<head>",
                    f"<head><script>history.replaceState(null, '', '{answer['to']}')</script>",
                )
                route.fulfill(status=200, content_type="text/html; charset=utf-8", body=document)
        else:
            route.fulfill(
                status=200,
                content_type="text/html; charset=utf-8",
                body=page_html(None, tab.answer["modals"] or path.startswith("/other")),
            )

    context.route(f"{ORIGIN}/**", handle)
    tab.goto(f"{ORIGIN}/page")
    yield tab
    context.close()


def submit(page, button: str, **answer) -> None:  # noqa: ANN001, ANN003
    """Clicks a submit button after setting the answer, and waits until the new page is loaded.

    :param page: The page.
    :param button: CSS selector of the submit button.
    :param answer: Entries of ``page.answer`` to change.
    """
    page.answer.update(answer)
    page.click(button)
    page.wait_for_timeout(600)


def is_open(page, modal: str) -> bool:  # noqa: ANN001
    """Tells whether a dialog is shown.

    :param page: The page.
    :param modal: Id of the dialog.
    :return: ``True`` when Bootstrap has opened it.
    """
    return page.evaluate(f"document.getElementById('{modal}').classList.contains('show')")


def test_refused_entry_reopens_with_values_and_the_message_at_the_field(page) -> None:  # noqa: ANN001
    """Aussondern with a refusal: dialog open, values there, message at the field, toast gone."""
    page.click("#open-retire")
    page.fill("#retired_on", "2026-12-30")
    page.fill("#reason", "Defekt, nicht zu reparieren")
    page.check("#keep")
    submit(
        page,
        "#send-retire",
        toast={"message": "Das Datum liegt in der Zukunft.", "field": "retired_on"},
    )

    assert is_open(page, "retire-modal")
    assert page.input_value("#retired_on") == "2026-12-30"
    assert page.input_value("#reason") == "Defekt, nicht zu reparieren"
    assert page.is_checked("#keep")
    assert page.get_attribute("#retired_on", "aria-invalid") == "true"
    note_id = page.get_attribute("#retired_on", "aria-describedby")
    assert page.inner_text(f"#{note_id}") == "Das Datum liegt in der Zukunft."
    assert page.locator(".nw-toasts .toast").count() == 0
    assert page.evaluate("document.activeElement.id") == "retired_on"


def test_a_dialog_says_that_a_chosen_file_is_gone(page) -> None:  # noqa: ANN001
    """The note stands at the file field until a file is chosen (#1324), and not without need."""
    proof = {"name": "beleg.pdf", "mimeType": "application/pdf", "buffer": b"%PDF"}
    note = page.locator("#proof + [role=status]")
    page.click("#open-retire")
    page.set_input_files("#proof", proof)
    submit(page, "#send-retire", toast={"message": "Zu spät.", "field": "retired_on"})
    assert note.inner_text() == "Datei noch einmal."
    assert page.get_attribute("#proof", "aria-describedby") == note.get_attribute("id")
    page.set_input_files("#proof", proof)
    assert note.count() == 0

    submit(page, "#send-retire", toast={"message": "Kein PDF.", "field": "proof"})
    assert note.count() == 0
    assert page.get_attribute("#proof", "aria-invalid") == "true"

    page.set_input_files("#proof", proof)
    submit(page, "#send-retire", toast={"message": "Zu spät.", "field": "retired_on"})
    assert note.count() == 1
    page.evaluate("bootstrap.Modal.getInstance(document.getElementById('retire-modal')).hide()")
    page.wait_for_timeout(500)
    assert note.count() == 0
    assert page.get_attribute("#proof", "aria-describedby") is None

    page.click("#open-retire")
    submit(page, "#send-retire", toast={"message": "Zu spät.", "field": "retired_on"})
    assert is_open(page, "retire-modal")
    assert note.count() == 0


def test_no_file_is_asked_for_that_the_server_kept(page) -> None:  # noqa: ANN001
    """The inbox of the books stores each file on its own and names the refused ones."""
    page.click("#open-kept")
    page.set_input_files("#photos", {"name": "a.jpg", "mimeType": "image/jpeg", "buffer": b"jpeg"})
    submit(page, "#send-kept", toast={"message": "b.txt: nur PDF.", "field": "files"})
    assert is_open(page, "kept-modal")
    assert page.locator("#photos + [role=status]").count() == 0


def test_what_the_dialog_got_is_removed_when_it_closes_or_the_field_changes(page) -> None:  # noqa: ANN001
    """The alert, ``is-invalid``, ``aria-invalid`` and the id in ``aria-describedby`` do not stay."""
    page.click("#open-retire")
    submit(page, "#send-retire", toast={"message": "Zu spät.", "field": "retired_on"})
    page.fill("#retired_on", "2026-01-02")
    assert page.get_attribute("#retired_on", "aria-invalid") is None
    assert page.get_attribute("#retired_on", "aria-describedby") is None
    assert page.locator("#retire-modal .invalid-feedback").count() == 0

    submit(page, "#send-retire", toast={"message": "Ohne Feld."})
    assert page.locator("#retire-modal .alert-danger").inner_text() == "Ohne Feld."
    page.evaluate("bootstrap.Modal.getInstance(document.getElementById('retire-modal')).hide()")
    page.wait_for_timeout(400)
    assert page.locator("#retire-modal .alert-danger").count() == 0


def test_secrets_are_not_kept(page) -> None:  # noqa: ANN001
    """Password, token and CSRF fields never reach the storage, and are empty again after reopening."""
    page.click("#open-retire")
    page.fill("#password", "geheim-wort")
    page.fill("#app_secret", "noch-geheimer")
    page.fill("#reason", "Grund")
    submit(page, "#send-retire", toast={"message": "Nein."})

    written = page.evaluate("window.name")
    assert "Grund" in written
    assert "geheim-wort" not in written and "noch-geheimer" not in written and "csrf" not in written
    assert page.input_value("#password") == ""
    assert page.input_value("#app_secret") == ""
    assert page.input_value("#reason") == "Grund"
    assert page.input_value("[name=csrf_token]") == "tok"


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param({"toast": None}, id="success"),
        pytest.param(
            {"toast": {"message": "Rot, aber keine Ablehnung.", "refused": False}},
            id="unmarked-danger",
        ),
        pytest.param({"toast": {"message": "Falsche Seite."}, "to": "/other"}, id="other-page"),
    ],
)
def test_nothing_reopens_after_success_or_on_another_page(page, answer) -> None:  # noqa: ANN001
    """Without a marked refusal on the same page the dialog stays closed, the entry is used up."""
    page.click("#open-retire")
    page.fill("#reason", "Text")
    submit(page, "#send-retire", **answer)

    assert not is_open(page, "retire-modal")
    assert page.input_value("#reason") == ""
    assert page.evaluate("sessionStorage.getItem('nw-modal-retry')") is None
    if answer["toast"]:
        assert page.locator(".nw-toasts .toast").count() == 1


def test_error_page_leads_back_and_shows_the_message_at_the_field(page) -> None:  # noqa: ANN001
    """A 400 error page goes back to the form; the dialog opens with the values and the message."""
    page.click("#open-retire")
    page.fill("#reason", "Mein Text")
    page.answer.update({"error": "Bitte ein gültiges Datum eingeben.", "field": "retired_on"})
    page.click("#send-retire")
    page.wait_for_selector("#retire-modal.show")

    assert page.input_value("#reason") == "Mein Text"
    assert page.get_attribute("#retired_on", "aria-invalid") == "true"
    note_id = page.get_attribute("#retired_on", "aria-describedby")
    assert page.inner_text(f"#{note_id}") == "Bitte ein gültiges Datum eingeben."


def test_message_is_not_lost_when_the_page_has_no_dialog(page) -> None:  # noqa: ANN001
    """Back from the error page, but no such dialog there: the message appears as a toast."""
    page.click("#open-retire")
    page.answer.update(
        {"error": "Dieses Stück ist schon ausgesondert.", "field": None, "modals": False}
    )
    page.click("#send-retire")
    page.wait_for_selector(".nw-toasts .toast")

    assert "schon ausgesondert" in page.inner_text(".nw-toasts")


def test_refusal_toast_stays_when_the_dialog_is_missing(page) -> None:  # noqa: ANN001
    """A redirect with a refusal to a page without the dialog keeps its toast."""
    page.click("#open-retire")
    page.answer["modals"] = False
    submit(page, "#send-retire", toast={"message": "Schon weg."}, to="/page")

    assert "Schon weg." in page.inner_text(".nw-toasts")


def test_task_dialog_keeps_its_mode_and_typed_values(page) -> None:  # noqa: ANN001
    """After a refusal the task dialog is the "change" dialog of a locked task, with the chosen status."""
    page.click("#open-task")
    page.wait_for_selector("#task-modal.show")
    assert page.inner_text("#task-modal .modal-title") == "Aufgabe ändern"
    page.select_option("[name=status]", "done")
    submit(page, "#send-task", toast={"message": "Das geht nicht.", "field": "title"})

    assert is_open(page, "task-modal")
    assert page.inner_text("#task-modal .modal-title") == "Aufgabe ändern"
    assert page.input_value("#task-title") == "Kasse prüfen"
    assert page.get_attribute("#task-title", "readonly") is not None
    assert page.is_visible("[data-edit-only]")
    assert page.input_value("[name=status]") == "done"
    assert not page.is_visible("[data-new-only]")
    assert page.get_attribute("#task-modal form", "action").endswith("/save/task/1")
    assert page.get_attribute("#task-title", "aria-invalid") == "true"


def test_topic_dialog_shows_a_field_error_from_the_toast(page) -> None:  # noqa: ANN001
    """A topic with a refused wish: the message stands at the month field, the values stay."""
    page.click("#open-topic")
    page.fill("#topic-title", "Probenraum neu")
    page.fill("#wanted_month", "2027-02")
    submit(
        page,
        "#send-topic",
        toast={
            "message": "Bitte entweder eine Sitzung oder einen Monat wählen.",
            "field": "wanted_month",
        },
    )

    assert is_open(page, "topic-modal")
    assert page.inner_text("#topic-modal .modal-title") == "Thema ändern"
    assert page.input_value("#topic-title") == "Probenraum neu"
    assert page.input_value("#wanted_month") == "2027-02"
    assert page.get_attribute("#wanted_month", "aria-invalid") == "true"


def test_repeated_fields_come_back_in_order_with_the_lines_and_the_faulty_one_marked(page) -> None:  # noqa: ANN001
    """The recordings dialog: three lines typed, the server refuses the third address (``url#2``).
    The dialog opens with three lines, each with its own values, and marks only the third address."""
    page.click("#open-recordings")
    page.wait_for_selector("#recordings-modal.show")
    page.click("#add-line")
    page.click("#add-line")
    labels = page.locator("#recordings-modal [name=label]")
    urls = page.locator("#recordings-modal [name=url]")
    for index, (label, url) in enumerate(
        [
            ("Teil 1", "https://a.example/1"),
            ("", "https://a.example/2"),
            ("Teil 3", "ftp://a.example/3"),
        ]
    ):
        labels.nth(index).fill(label)
        urls.nth(index).fill(url)
    submit(
        page,
        "#send-recordings",
        toast={
            "message": "Bitte eine Webadresse mit http:// oder https:// angeben.",
            "field": "url#2",
        },
    )

    assert is_open(page, "recordings-modal")
    assert page.locator("#recordings-modal [data-recording-row]").count() == 3
    assert [urls.nth(i).input_value() for i in range(3)] == [
        "https://a.example/1",
        "https://a.example/2",
        "ftp://a.example/3",
    ]
    assert [labels.nth(i).input_value() for i in range(3)] == ["Teil 1", "", "Teil 3"]
    assert [urls.nth(i).get_attribute("aria-invalid") for i in range(3)] == [None, None, "true"]
    assert page.evaluate("document.activeElement === document.querySelectorAll('[name=url]')[2]")


def test_lines_removed_before_the_submit_do_not_come_back(page) -> None:  # noqa: ANN001
    """The server renders three saved lines on every load. The user removes the middle one, the
    server refuses the entry: the dialog reopens with exactly the two submitted lines, not with the
    three of the fresh page (the surplus line is removed), each with its own value."""
    page.add_init_script(
        "document.addEventListener('DOMContentLoaded', () => {"
        "const rows = document.querySelector('[data-recording-rows]');"
        "if (!rows) { return; }"
        "for (let i = 0; i < 2; i += 1) { rows.append(rows.firstElementChild.cloneNode(true)); }"
        "});"
    )
    page.goto(f"{ORIGIN}/page")
    page.click("#open-recordings")
    page.wait_for_selector("#recordings-modal.show")
    urls = page.locator("#recordings-modal [name=url]")
    assert urls.count() == 3
    for index, value in enumerate(
        ["https://a.example/1", "https://a.example/2", "https://a.example/3"]
    ):
        urls.nth(index).fill(value)
    page.locator("#recordings-modal [data-recording-remove]").nth(1).click()
    assert page.locator("#recordings-modal [data-recording-row]").count() == 2
    submit(page, "#send-recordings", toast={"message": "Abgelehnt", "field": "url#1"})

    assert is_open(page, "recordings-modal")
    assert page.locator("#recordings-modal [data-recording-row]").count() == 2
    assert [urls.nth(i).input_value() for i in range(2)] == [
        "https://a.example/1",
        "https://a.example/3",
    ]


@pytest.mark.parametrize(
    ("renews", "toast", "sent_next"),
    [
        (True, {"message": "Jemand hat inzwischen gespeichert.", "field": "version"}, "new"),
        (False, {"message": "Jemand hat inzwischen gespeichert.", "field": "version"}, "old"),
        (True, {"message": "Bitte eine Webadresse angeben.", "field": "url#0"}, "old"),
    ],
)
def test_the_version_is_taken_from_the_page_only_after_a_conflict(
    page,  # noqa: ANN001
    renews: bool,
    toast: dict,
    sent_next: str,
) -> None:
    """Told of another save the user may replace it, so a dialog that asks for this sends the version
    of the fresh page. Any other dialog keeps its own, and so does every one after another refusal,
    or a save in between would go unnoticed."""
    page.add_init_script(
        "document.addEventListener('DOMContentLoaded', () => {"
        "const form = document.querySelector('[data-recordings-form]');"
        "if (!form) { return; }"
        f"form.toggleAttribute('data-nw-renew-version', {str(renews).lower()});"
        "const known = window.sessionStorage.getItem('known') ? 'new' : 'old';"
        "window.sessionStorage.setItem('known', '1');"
        "form.insertAdjacentHTML('afterbegin',"
        '`<input type="hidden" name="version" value="${known}">`);'
        "});"
    )
    page.goto(f"{ORIGIN}/page")
    page.click("#open-recordings")
    page.wait_for_selector("#recordings-modal.show")
    page.fill("#recordings-modal [name=url]", "https://a.example/1")
    submit(page, "#send-recordings", toast=toast)

    assert is_open(page, "recordings-modal")
    assert page.input_value("#recordings-modal [name=url]") == "https://a.example/1"
    assert page.input_value("#recordings-modal [name=version]") == sent_next
    assert toast["message"] in page.inner_text("#recordings-modal")


def test_a_skipped_field_of_a_repeated_name_does_not_shift_the_values(page) -> None:  # noqa: ANN001
    """A disabled field between two fields of the same name is not kept; the values still come back
    into their own fields (the slot), and a single field of its name is restored as before."""
    page.evaluate(
        """() => {
          const body = document.querySelector('#retire-modal .modal-body');
          body.insertAdjacentHTML('beforeend',
            '<input type="text" name="note" id="n0"><input type="text" name="note" id="n1" disabled>'
            + '<input type="text" name="note" id="n2">');
        }"""
    )
    page.click("#open-retire")
    page.wait_for_selector("#retire-modal.show")
    page.fill("#n0", "eins")
    page.fill("#n2", "drei")
    page.fill("#reason", "Defekt")
    submit(page, "#send-retire", toast={"message": "Abgelehnt", "field": "reason"})
    # The reloaded page has the extra fields only if they are added again (the page is static)
    assert page.input_value("#reason") == "Defekt"
    stored = json.loads(page.evaluate("window.name"))
    notes = [item for item in stored["values"] if item["name"] == "note"]
    assert [(item["value"], item["slot"]) for item in notes] == [("eins", 0), ("drei", 2)]
    assert all("slot" not in item for item in stored["values"] if item["name"] == "reason")


def test_inventory_count_dialog_keeps_its_action_title_values_and_button(page) -> None:  # noqa: ANN001
    """After a refusal the stocktaking dialog has the entry's action and title, values and "Da und speichern"."""
    page.click("#open-count")
    page.wait_for_selector("#count-entry-modal.show")
    assert page.inner_text("#send-count") == "Da und speichern"
    page.fill("#count-note", "Beule am Schallbecher")
    page.select_option("#count-entry-modal [name=condition]", "used")
    submit(page, "#send-count", toast={"message": "I-1: Das geht nicht.", "field": "note"})

    assert is_open(page, "count-entry-modal")
    assert page.get_attribute("#count-entry-modal form", "action").endswith("/save/entry/1")
    assert page.inner_text("#count-entry-modal .modal-title") == "Tuba"
    assert page.input_value("#count-note") == "Beule am Schallbecher"
    assert page.input_value("#count-entry-modal [name=condition]") == "used"
    assert page.inner_text("#send-count") == "Da und speichern"
    assert page.get_attribute("#send-count", "value") == "found"
    assert page.get_attribute("#count-note", "aria-invalid") == "true"


def test_the_dialog_of_an_honour_shows_the_fields_of_its_basis(page) -> None:  # noqa: ANN001
    """A hidden field is switched off, and a refusal brings back the fields of the chosen basis."""
    page.click("#open-honour")
    assert not page.is_visible("#honour-years") and page.is_disabled("#honour-years")

    page.select_option("#honour-basis", "total_years")
    page.fill("#honour-name", "Treuenadel")
    page.fill("#honour-years", "40")
    page.fill("#honour-least", "30")
    submit(page, "#send-honour", toast={"message": "Den Namen gibt es.", "field": "name"})
    assert is_open(page, "honour-modal")
    assert page.input_value("#honour-years") == "40"
    assert page.is_visible("#honour-least") and page.is_enabled("#honour-least")
    assert page.input_value("#honour-least") == "30"

    page.select_option("#honour-basis", "active_years")
    assert page.is_enabled("#honour-years")
    assert not page.is_visible("#honour-least") and page.is_disabled("#honour-least")


def test_the_dialog_that_takes_in_shows_the_fields_of_a_new_person(page) -> None:  # noqa: ANN001
    """The fields follow the choice, and a refusal brings back what was typed for a new person."""
    page.click("#open-newcomer")
    assert not page.is_visible("#admission-first") and page.is_disabled("#admission-first")
    page.select_option("#admission-person", "p1")
    assert page.is_disabled("#admission-first")
    page.select_option("#admission-person", "new")
    assert page.input_value("#admission-first") == "Max"
    page.fill("#admission-last", "Neumann")
    refusal = {"message": "In der Kartei gibt es schon: Max.", "field": "confirm_duplicate"}
    submit(page, "#send-admission", toast=refusal)

    assert is_open(page, "admission-modal")
    assert page.input_value("#admission-person") == "new"
    assert page.is_visible("#admission-last") and page.is_enabled("#admission-last")
    assert page.input_value("#admission-last") == "Neumann"
    assert page.get_attribute("#admission-duplicate", "aria-invalid") == "true"


def test_the_dialog_that_takes_in_asks_nothing_about_a_known_person(page) -> None:  # noqa: ANN001
    """A login with a person shows that person; the required choice does not block the form."""
    page.click("#open-known")
    assert page.inner_text("#linked-person") == "Erika Muster"
    assert page.is_disabled("#admission-person") and page.is_disabled("#admission-first")
    submit(page, "#send-admission", toast=None)
    assert not is_open(page, "admission-modal")
