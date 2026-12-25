# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests that a refused field is marked and announced the same way in every form (#1264).

``templates/_field_error.html`` is the only place that writes the mark and the message. The search
through all templates makes sure that no form does it by hand again and forgets half of it. What
the pages of the modules show after a refused entry is checked beside their other refusals
(``test_refused_fields_*.py``), what ``modal-retry.js`` does with it in
``test_field_errors_browser.py``.
"""

import re
from pathlib import Path

import pytest

from tests.markup import refused_fields
from tutti.forms import errors_at
from tutti.templating import templates

PACKAGE = Path(__file__).parent.parent / "src" / "tutti"
MACROS = "templates/_field_error.html"

#: Marks written without the macros, by template, each with the reason. Keep it empty if you can.
BY_HAND: dict[str, str] = {}

#: Messages of a refused form on top of a page that ``refusals`` does not write, with the reason
OWN_ALERTS = {
    "templates/admin/settings.html": "belongs to a dialog, which modal-retry.js opens again",
    "modules/ausschuss/templates/ausschuss/_bylaw_refused.html": "says that the text is not saved",
    "modules/buchhaltung/templates/buchhaltung/_entry_audit.html": "the same, above the only field",
    "modules/buchhaltung/templates/buchhaltung/_outdated.html": "has the way to the stored state",
}

#: Names in ``field_attrs`` without a ``field_error`` in the same template, or the other way round,
#: by template, with the reason
SPLIT = {
    "templates/_condition.html": "the caller writes the message below the select",
    "templates/loans/form.html": "_condition.html marks the field",
    "modules/inventar/templates/inventory/scan.html": "_condition.html marks the field",
    "modules/importer/templates/importer/_target_select.html": "review.html has the message",
    "modules/importer/templates/importer/review.html": "_target_select.html marks the field",
    "modules/organisation/templates/organisation/shift_roles.html": "one field for two names",
}

#: Name of a field in a call: a text or an expression, with calls inside it
NAME = r"([^,()]+(?:\([^()]*\))?[^,()]*)"
CONTROL = re.compile(r"<(?:input|select|textarea)\b(?:[^<>{]|\{\{.*?\}\}|\{%.*?%\})*>", re.S)
PAGE_FORM = re.compile(r"(<form\b(?:[^<>{]|\{\{.*?\}\}|\{%.*?%\})*>)((?:(?!</form>).)*)", re.S)
JINJA = re.compile(r"\{\{.*?\}\}|\{%.*?%\}", re.S)
COMMENT = re.compile(r"\{#.*?#\}", re.S)
ALERT = re.compile(
    r"alert-danger[^>]*>(?:(?!</(?:p|div)>).)*?\{\{ *(?:\w*error\w*|message)\b", re.S
)


def sources() -> dict[str, str]:
    """Reads all templates of the core and the modules without their comments.

    :return: Source by path below the package, without the macros themselves.
    """
    found = {
        str(path.relative_to(PACKAGE)): COMMENT.sub("", path.read_text())
        for path in sorted(PACKAGE.rglob("*.html"))
        if "vendor" not in path.parts
    }
    assert MACROS in found and len(found) > 300
    return {path: source for path, source in found.items() if path != MACROS}


def macro(name: str, *args: object, **values: object) -> str:
    """Calls one of the macros.

    :param name: Name of the macro.
    :param args: Its arguments.
    :param values: Its named arguments.
    :return: What it writes.
    """
    module = templates.env.get_template("_field_error.html").module
    return str(getattr(module, name)(*args, **values)).strip()


# --- all templates ---------------------------------------------------------------------------


def test_no_template_marks_a_field_by_hand() -> None:
    """Mark, ``aria-invalid`` and message come from the macros, so none of them is left out."""
    parts = ("is-invalid", "aria-invalid", "invalid-feedback")
    by_hand = {path for path, text in sources().items() if any(part in text for part in parts)}

    assert by_hand == set(BY_HAND)


def test_a_control_has_each_attribute_once() -> None:
    """``field_attrs`` writes class and ``aria-describedby``; a browser ignores a second one."""
    twice = [
        f"{path}: {control[0][:120]}"
        for path, source in sources().items()
        for control in CONTROL.finditer(source)
        if "field_attrs(" in control[0]
        and re.search(r"\s(class|aria-describedby|aria-invalid)=", JINJA.sub(" ", control[0]))
    ]

    assert twice == []


def test_every_marked_field_has_its_message_and_the_other_way_round() -> None:
    """A mark without a message refers to nothing, a message without a mark is not announced."""
    apart = set()
    for path, source in sources().items():
        marks = set(re.findall(rf"field_attrs\((\w+), {NAME}[,)]", source))
        messages = set(re.findall(rf"field_error\((\w+), {NAME}\)", source))
        if marks != messages:
            apart.add(path)

    assert apart == set(SPLIT)


def test_messages_on_top_come_from_the_macro() -> None:
    """``refusals`` tells ``modal-retry.js`` which field a message belongs to."""
    assert {path for path, source in sources().items() if ALERT.search(source)} == set(OWN_ALERTS)


def test_every_form_with_marks_shows_messages_without_a_field_on_top() -> None:
    """A message whose field the form does not have must not get lost.

    Parts of a form (``_…``) leave it to the page that includes them.
    """
    without = {
        path
        for path, source in sources().items()
        if "field_attrs(" in source
        and "refusals(" not in source
        and not Path(path).name.startswith("_")
    }

    # Both only ever refuse the one field of a form, which is always there
    assert without == {
        "templates/admin/loan_terms.html",
        "modules/organisation/templates/organisation/templates.html",
    }


def test_what_the_server_shows_again_is_not_kept_in_the_browser() -> None:
    """A form of a page with marks opts out of ``modal-retry.js``: it may hold an IBAN."""
    kept = [
        f"{path}: {form[1][:100]}"
        for path, source in sources().items()
        for form in PAGE_FORM.finditer(source)
        if 'method="post"' in form[1]
        and "modal-content" not in form[1]
        and "field_attrs(" in form[2]
        and "data-nw-no-retry" not in form[1]
    ]

    assert kept == []


# --- the macros ------------------------------------------------------------------------------


@pytest.mark.parametrize("errors", [None, {}, {"other": "Falsch."}, {"name": None}])
def test_a_field_without_a_message_keeps_its_help(errors: dict[str, str] | None) -> None:
    """Nothing is marked, the hint stays announced."""
    attributes = macro("field_attrs", errors, "name", "form-select", help="name-hint")

    assert attributes == 'class="form-select" aria-describedby="name-hint"'
    assert macro("field_attrs", errors, "name") == 'class="form-control"'
    assert macro("field_error", errors, "name") == ""


def test_a_refused_field_refers_to_help_and_message() -> None:
    """The help comes first, as it stands on the page for a field without an error."""
    errors = {"name": "Der <Name> fehlt."}
    page = (
        f"<label for='n'>Name</label><input id='n' name='name' "
        f"{macro('field_attrs', errors, 'name', help='name-hint')}>"
        f"{macro('field_error', errors, 'name')}<small id='name-hint'>Kurz.</small>"
    )

    assert 'aria-describedby="name-hint name-error"' in page
    assert refused_fields(page) == {"name": "Der <Name> fehlt."}


def test_all_messages_stand_on_top_in_their_order() -> None:
    """Also those without a field; ``besides`` leaves out what the page shows on its own."""
    errors = {"name": "Der Name fehlt.", "form": "Bitte neu laden.", "place": ""}

    shown = macro("refusals", errors)
    assert re.findall(r'data-nw-refusal="([^"]+)"', shown) == ["name-error", "form-error"]
    assert shown.index("Der Name fehlt.") < shown.index("Bitte neu laden.")
    assert "form-error" not in macro("refusals", errors, besides=("form",))
    assert macro("refusals", None) == ""


# --- errors_at -------------------------------------------------------------------------------


class Refused(ValueError):
    """A refusal of a service that names a field.

    :param field: The field.
    """

    def __init__(self, field: str | None) -> None:
        """Sets the message.

        :param field: The field.
        """
        super().__init__("Falsch.")
        self.field = field


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (None, {}),
        ("", {}),
        ("Falsch.", {"form": "Falsch."}),
        (ValueError("Falsch."), {"form": "Falsch."}),
        (Refused(None), {"form": "Falsch."}),
        (Refused("name"), {"name": "Falsch."}),
        (Refused("person_id"), {"person": "Falsch."}),
        (Refused("version"), {"form": "Falsch."}),
    ],
)
def test_a_message_goes_to_the_field_of_the_form(
    error: Exception | str | None, expected: dict[str, str]
) -> None:
    """Fields the form calls differently are translated, those it does not have go on top."""
    assert errors_at(error, {"person_id": "person", "version": ""}) == expected
