# SPDX-License-Identifier: AGPL-3.0-or-later
"""Run ``modal-retry.js`` in a real Chromium on forms that fill a page of their own (#1264).

The pages are written with the macros of ``_field_error.html`` and answered by Playwright, like in
``test_modal_retry_browser.py``, which covers the dialogs: a form the server renders again with its
refusals, a redirect with a refusal toast, an error page and a part of a page htmx swaps in. The
tests check where the focus is, which messages are left and that none gets lost. Needs Playwright
(dependency group ``screenshots``) and a Chromium; where either is missing the tests are skipped,
except in CI.
"""

import html
from collections.abc import Iterator

import pytest

from tests.test_modal_retry_browser import ORIGIN, SCRIPTS, browser  # noqa: F401
from tutti.templating import templates

FILES = SCRIPTS | {
    "htmx.js": SCRIPTS["modal-retry.js"].parent.parent / "vendor" / "htmx.min.js",
}
#: Scripts of every page
LOADED = ("bootstrap.js", "toasts.js", "modal-retry.js", "htmx.js")
FORM = """{% from "_field_error.html" import field_attrs, field_error, refusals %}
{{ refusals(errors) }}
<form method="post" action="/save" id="form" {{ attributes }}>
<input type="hidden" name="version" id="version" value="2">
<input name="iban" id="iban"><input name="account_holder" id="holder">
<input type="hidden" name="person">{{ field_error(errors, "person") }}
<label for="title">Titel</label>
<input {{ field_attrs(errors, "title", help="title-hint") }} id="title" name="title">
{{ field_error(errors, "title") }}
<small id="title-hint">Kurz und klar.</small>
<details id="more"><summary>Weitere Angaben</summary>
<input {{ field_attrs(errors, "place") }} id="place" name="place" aria-label="Ort">
{{ field_error(errors, "place") }}</details>
<div hidden><input {{ field_attrs(errors, "units") }} id="units" name="units">
{{ field_error(errors, "units") }}</div>
<input type="password" name="password" id="password">
<input type="file" name="proof" id="proof">
<button type="submit" id="send">Speichern</button></form>"""


def page_html(
    errors: dict[str, str] | None,
    *,
    around: str = "",
    attributes: str = "",
    posted: bool = False,
) -> str:
    """Builds a page with the form.

    :param errors: The refusals, as a route hands them to its template.
    :param around: Further markup before the form.
    :param attributes: Attributes of the form.
    :param posted: Whether the page answers a POST, as ``base.html`` marks it.
    :return: HTML of the page.
    """
    scripts = "".join(f'<script src="{ORIGIN}/{name}" defer></script>' for name in LOADED)
    form = templates.env.from_string(FORM).render(errors=errors, attributes=attributes)
    return (
        f'<!doctype html><html><head><meta charset="utf-8">{scripts}</head>'
        f"<body data-nw-file-again='Datei noch einmal.'{' data-nw-posted' if posted else ''}>"
        f'<a href="#">Zurück</a><div class="nw-toasts" data-close-label="Schließen"></div>'
        f"{around}<div id='part'>{form}</div></body></html>"
    )


#: A refusal the way ``_toasts.html`` shows it after a redirect
TOAST = (
    '<div class="nw-toasts">'
    '<div class="toast show nw-toast nw-toast-danger" data-field="{field}" data-nw-refused>'
    '<div class="nw-toast-body"><span>{message}</span></div></div></div>'
)


@pytest.fixture
def page(browser) -> Iterator[object]:  # noqa: ANN001, F811
    """Opens the form in a fresh context; ``page.answer`` is the body the next POST gets.

    :param browser: The browser.
    :return: The page; its scripts must not have failed. ``page.form`` is what a GET shows.
    """
    context = browser.new_context()
    tab = context.new_page()
    tab.answer = tab.form = page_html(None)
    tab.failures = []
    tab.on("pageerror", lambda error: tab.failures.append(str(error)))

    def handle(route) -> None:  # noqa: ANN001
        """Answers a request of the page.

        :param route: The request.
        """
        name = route.request.url.removeprefix(f"{ORIGIN}/")
        if name in FILES:
            body, kind = FILES[name].read_text(), "text/javascript"
        else:
            sent = route.request.method == "POST"
            body, kind = tab.answer if sent else tab.form, "text/html"
        route.fulfill(status=200, content_type=f"{kind}; charset=utf-8", body=body)

    context.route(f"{ORIGIN}/**", handle)
    tab.goto(f"{ORIGIN}/page")
    yield tab
    assert tab.failures == []
    context.close()


def send(page, answer: str) -> None:  # noqa: ANN001
    """Sends the form.

    :param page: The page.
    :param answer: What the server answers.
    """
    page.answer = answer
    page.click("#send")
    page.wait_for_timeout(500)


def focused(page) -> str:  # noqa: ANN001
    """Reads where the focus is.

    :param page: The page.
    :return: Id of the element, else its ``data-nw-refusal`` or the name of its tag.
    """
    return page.evaluate(
        "(el => el.id || el.dataset.nwRefusal || el.tagName)(document.activeElement)"
    )


def error_page(message: str, field: str) -> str:
    """Builds the error page of a refused form, as ``error.html`` writes it.

    :param message: The message.
    :param field: Name of the field it belongs to.
    :return: HTML of the page.
    """
    scripts = "".join(f'<script src="{ORIGIN}/{name}" defer></script>' for name in LOADED)
    message = html.escape(message)
    return (
        f"<html><head>{scripts}</head><body data-nw-posted><div class='nw-notice' "
        f"data-field='{field}' data-nw-form-error='{message}'>{message}</div>"
        "<div class='nw-toasts'></div></body></html>"
    )


def kept(page, attributes: str = "", iban: str = "") -> dict[str, str] | None:  # noqa: ANN001
    """Fills and sends the form and reads what the browser kept of it.

    :param page: The page.
    :param attributes: Attributes of the form.
    :param iban: What to enter as IBAN.
    :return: Value by the name of the field, ``None`` when nothing was kept.
    """
    page.form = page_html(None, attributes=attributes)
    page.goto(f"{ORIGIN}/page")
    page.fill("#title", "Sommerfest")
    page.fill("#iban", iban)
    page.fill("#password", "geheim")
    # A page without the scripts, like the one to sign in: nobody takes the entry out
    send(page, "<p>Anmelden</p>")
    entry = page.evaluate("JSON.parse(sessionStorage.getItem('nw-modal-retry'))")
    return entry and {item["name"]: item["value"] for item in entry["values"]}


def on_top(page) -> list[str]:  # noqa: ANN001
    """Lists the messages left on top.

    :param page: The page.
    :return: Their texts.
    """
    return [text.strip() for text in page.locator("[data-nw-refusal]").all_inner_texts()]


def test_the_first_refused_field_has_the_focus(page) -> None:  # noqa: ANN001
    """The message stands at the field only, and the help text is announced before it."""
    send(page, page_html({"title": "Der Titel fehlt.", "place": "Der Ort fehlt."}))

    assert focused(page) == "title"
    assert on_top(page) == []
    assert page.inner_text("#title-error") == "Der Titel fehlt."
    assert page.get_attribute("#title", "aria-describedby") == "title-hint title-error"


def test_the_notice_of_another_save_stays(page) -> None:  # noqa: ANN001
    """The hint of the score set form (#1297) is no refused field: it keeps its place on top."""
    hint = '<p class="alert alert-warning" role="alert" id="conflict">Jemand hat gespeichert.</p>'
    send(page, page_html(None, around=hint))

    assert page.inner_text("#conflict") == "Jemand hat gespeichert."
    assert focused(page) == "BODY"


def test_a_page_without_a_refusal_moves_no_focus(page) -> None:  # noqa: ANN001
    """Nobody is torn away from the start of an ordinary page."""
    assert focused(page) == "BODY"
    assert page.get_attribute("#title", "aria-describedby") == "title-hint"


def test_a_closed_part_opens_for_its_field(page) -> None:  # noqa: ANN001
    """A refused field in closed ``<details>`` would be marked where nobody looks."""
    assert not page.is_visible("#place")

    send(page, page_html({"place": "Der Ort fehlt."}))

    assert page.is_visible("#place-error")
    assert focused(page) == "place"
    assert on_top(page) == []


@pytest.mark.parametrize("name", ["form", "units"], ids=["no field", "hidden field"])
def test_a_message_the_reader_cannot_see_at_a_field_stays_on_top(page, name: str) -> None:  # noqa: ANN001
    """It gets the focus when no field has a message, else the field does."""
    send(page, page_html({name: "Das geht so nicht."}))
    assert on_top(page) == ["Das geht so nicht."]
    assert focused(page) == f"{name}-error"

    page.goto(f"{ORIGIN}/page")
    send(page, page_html({name: "Das geht so nicht.", "title": "Der Titel fehlt."}))
    assert on_top(page) == ["Das geht so nicht."]
    assert focused(page) == "title"


def test_a_toast_after_a_redirect_goes_to_its_field(page) -> None:  # noqa: ANN001
    """The values are back, without the password; the mark goes once the field changes."""
    page.fill("#title", "Sommerfest")
    page.fill("#password", "geheim")
    refusal = TOAST.format(field="title", message="Den Titel gibt es schon.")
    # The address is that of the form again, as after a 303
    back = f"<script>history.replaceState(null, '', '/page')</script>{refusal}"
    send(page, page_html(None, around=back))

    assert page.input_value("#title") == "Sommerfest"
    assert page.input_value("#password") == ""
    assert focused(page) == "title"
    hint, message = page.get_attribute("#title", "aria-describedby").split()
    assert hint == "title-hint"
    assert page.inner_text(f"#{message}") == "Den Titel gibt es schon."
    assert page.locator(".nw-toast-danger").count() == 0

    page.fill("#title", "Herbstfest")
    assert page.get_attribute("#title", "aria-invalid") is None
    assert page.get_attribute("#title", "aria-describedby") == "title-hint"


@pytest.mark.parametrize("field", ["", "units", "gone"], ids=["none", "hidden", "unknown"])
def test_a_toast_without_a_visible_field_stays(page, field: str) -> None:  # noqa: ANN001
    """The page shows the message as before."""
    refusal = TOAST.format(field=field, message="Das geht so nicht.")
    back = f"<script>history.replaceState(null, '', '/page')</script>{refusal}"
    send(page, page_html(None, around=back))

    assert page.locator(".nw-toast-danger").count() == 1
    assert page.locator('[aria-invalid="true"]').count() == 0


@pytest.mark.parametrize("field", ["title", "units"], ids=["seen", "hidden"])
def test_an_error_page_leads_back_to_the_form(page, field: str) -> None:  # noqa: ANN001
    """The values are there again; a message whose field the reader cannot see is a toast."""
    page.fill("#title", "Sommerfest")
    page.answer = error_page("Der Titel ist zu lang.", field)
    page.click("#send")
    page.wait_for_selector("#title[aria-invalid], .nw-toast-danger")

    assert page.input_value("#title") == "Sommerfest"
    if field == "title":
        assert focused(page) == "title"
        assert page.locator(".nw-toast-danger").count() == 0
    else:
        assert "Der Titel ist zu lang." in page.inner_text(".nw-toasts")
        assert page.locator('[aria-invalid="true"]').count() == 0


def test_a_form_of_a_page_says_that_a_chosen_file_is_gone(page) -> None:  # noqa: ANN001
    """A script cannot fill a file field, so the note asks for the file (#1324)."""
    page.set_input_files(
        "#proof", {"name": "beleg.pdf", "mimeType": "application/pdf", "buffer": b"%PDF"}
    )
    send(page, error_page("Zu lang.", "title"))
    page.wait_for_timeout(300)
    assert page.locator("#proof + [role=status]").inner_text() == "Datei noch einmal."


def test_a_page_that_answers_a_post_is_no_way_back(page) -> None:  # noqa: ANN001
    """Its address may know no GET: the error page of a second submit stays."""
    send(page, page_html({"title": "Der Titel fehlt."}, posted=True))
    assert on_top(page) == []

    page.fill("#title", "Sommerfest")
    send(page, error_page("Der Titel ist zu lang.", "title"))

    assert page.url == f"{ORIGIN}/save"
    assert page.inner_text(".nw-notice") == "Der Titel ist zu lang."
    assert page.evaluate("sessionStorage.getItem('nw-modal-retry')") is None


def test_bank_data_is_not_kept(page) -> None:  # noqa: ANN001
    """Nor the rest then: an empty IBAN means "as stored", the user has to see it is gone."""
    values = kept(page)
    assert values["title"] == "Sommerfest"
    assert "password" not in values

    assert kept(page, iban="DE02120300000000202051") == {}


def test_a_form_the_server_shows_again_is_not_kept(page) -> None:  # noqa: ANN001
    """Its values come back from the server, none stay in the browser."""
    assert kept(page, "data-nw-no-retry") is None


def test_a_message_without_a_marked_field_stays_on_top(page) -> None:  # noqa: ANN001
    """The message stands below a name that is no field here: the focus needs the one on top."""
    send(page, page_html({"person": "Mia ist ausgetreten."}))
    assert page.is_visible("#person-error")
    assert on_top(page) == ["Mia ist ausgetreten."]
    assert focused(page) == "person-error"


@pytest.mark.parametrize(
    ("attributes", "field", "version"),
    [
        ("data-nw-renew-version", "version", "2"),
        ("data-nw-renew-version", "title", "1"),
        ("", "version", "1"),
    ],
)
def test_the_version_follows_the_rule_of_the_dialogs(
    page,  # noqa: ANN001
    attributes: str,
    field: str,
    version: str,
) -> None:
    """The old one comes back, or another save would go unnoticed, unless the form renews it."""
    page.form = page_html(None, attributes=attributes)
    page.goto(f"{ORIGIN}/page")
    page.fill("#title", "Sommerfest")
    page.evaluate("document.getElementById('version').value = '1'")
    send(page, error_page("Jemand hat inzwischen gespeichert.", field))

    assert page.input_value("#title") == "Sommerfest"
    assert page.input_value("#version") == version


def test_a_swapped_part_is_treated_like_a_page(page) -> None:  # noqa: ANN001
    """The same for a part htmx puts in; doing it again leaves nothing behind."""
    page.answer = templates.env.from_string(FORM).render(errors={"title": "Der Titel fehlt."})
    for _ in range(3):
        page.evaluate("document.activeElement.blur()")
        page.evaluate("htmx.ajax('POST', '/save', {target: '#part', swap: 'innerHTML'})")
        page.wait_for_timeout(300)
        assert focused(page) == "title"
        assert on_top(page) == []
        assert page.locator("#title-error").count() == 1
