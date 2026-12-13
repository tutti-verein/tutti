# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for showing stored keys and German texts in the language of the reader (#581, #586).

New history events, hint lines of setlists and entries of the role log store keys, raw values or
a German template; the display translates them. Events written before keep German labels and
amounts like ``180,00 €``, they must read the same way. Every case is checked in German and
English and with an old German entry. Data is invented.
"""

from collections.abc import Callable
from datetime import date
from decimal import Decimal

import pytest

from tutti.groups.role_admin import german_log_detail, log_detail
from tutti.history.anonymous import ANONYMOUS, LEGACY_ANONYMOUS, shown_recipient
from tutti.i18n import Language, reset_language, set_language
from tutti.loans.terms import terms_scope_label
from tutti.models import RoleAuditEntry
from tutti.modules.inventar import MODULE as INVENTAR
from tutti.modules.inventar.history_text import present_item_event
from tutti.modules.inventar.retire_reason import missing_reason, shown_reason
from tutti.modules.noten.history import present_score_set_event
from tutti.modules.noten.setlists.hints import NO_PDF_PREFIX, PENDING_PREFIX, heading_text
from tutti.stored_text import amount_text, stored_amount, translated_template


def speaking[T](language: Language, call: Callable[[], T]) -> T:
    """Runs a call as a request in the given language would.

    :param language: ``de`` or ``en``.
    :param call: What to run.
    :return: What ``call`` returned.
    """
    token = set_language(language)
    try:
        return call()
    finally:
        reset_language(token)


# --- Amounts and templates --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "german", "english"),
    [
        ("180.00", "180,00 €", "€180.00"),
        (1299, "1299,00 €", "€1,299.00"),
        # Stored formatted before #581
        ("180,00 €", "180,00 €", "€180.00"),
        ("ohne Rechnung", "ohne Rechnung", "ohne Rechnung"),
        ("NaN", "NaN", "NaN"),
    ],
)
def test_amounts_follow_the_language_also_when_stored_formatted(
    value: object, german: str, english: str
) -> None:
    """Decimal text and old German amount text read in the notation of the request."""
    assert speaking("de", lambda: amount_text(value)) == german
    assert speaking("en", lambda: amount_text(value)) == english


def test_stored_amount_reads_old_and_new_text() -> None:
    """Both notations give the same number, text that is no amount none."""
    assert stored_amount("45.50") == stored_amount("45,50 €") == Decimal("45.50")
    assert stored_amount(True) is None
    assert stored_amount("Infinity") is None


def test_translated_template_writes_a_german_text_again_and_leaves_others() -> None:
    """A text written with a German template comes back in English; other text gives None."""
    template = "{counted} von {expected} {unit}"
    assert speaking("en", lambda: translated_template(template, "3 von 5 pcs")) == "3 of 5 pcs"
    assert speaking("en", lambda: translated_template(template, "drei Stück")) is None


# --- History of items -------------------------------------------------------------------------


def test_maintenance_event_with_keys_reads_in_both_languages() -> None:
    """Kind, status, report and cost stored as keys and decimal text are named on display."""
    data = {"kind": "repair", "status": "done", "report": "damage", "cost": "180.00"}

    english = speaking("en", lambda: present_item_event("damage_reported", data))
    german = speaking("de", lambda: present_item_event("damage_reported", data))

    assert (english["kind"], english["status"], english["report"], english["cost"]) == (
        "Repair",
        "Done",
        "Damage",
        "€180.00",
    )
    assert (german["kind"], german["status"], german["report"], german["cost"]) == (
        "Reparatur",
        "Erledigt",
        "Schaden",
        "180,00 €",
    )


def test_old_maintenance_event_with_german_labels_reads_in_english() -> None:
    """An event from before #581 with German labels and amount reads in English as well."""
    data = {
        "kind": "Wartung",
        "status": "In Bearbeitung",
        "description": "Ventile ölen",
        "cost": "180,00 €",
        "changes": {
            "maintenance.status": ["Offen", "Erledigt"],
            "maintenance.cost": [None, "9,50 €"],
        },
    }

    shown = speaking("en", lambda: present_item_event("maintenance_changed", data))

    assert (shown["kind"], shown["status"], shown["cost"]) == (
        "Maintenance",
        "In progress",
        "€180.00",
    )
    assert shown["description"] == "Ventile ölen"
    assert shown["changes"] == {
        "maintenance.status": ["Open", "Done"],
        "maintenance.cost": [None, "€9.50"],
    }


def test_unknown_stored_status_stays_as_it_was() -> None:
    """A text that names no status, e.g. from an old import, is shown unchanged."""
    shown = speaking("en", lambda: present_item_event("maintenance_added", {"status": "Später"}))
    assert shown["status"] == "Später"


def test_changed_condition_is_named_from_key_and_from_old_label() -> None:
    """A condition in the changes of an item reads in English from its key and its old label."""
    new = {"changes": {"condition": [None, "needs_repair"]}}
    old = {"changes": {"condition": ["Gut", "Reparaturbedürftig"]}}

    assert speaking("en", lambda: present_item_event("updated", new))["changes"] == {
        "condition": [None, "Needs repair"]
    }
    assert speaking("en", lambda: present_item_event("updated", old))["changes"] == {
        "condition": ["Good", "Needs repair"]
    }
    assert speaking("de", lambda: present_item_event("updated", new))["changes"] == {
        "condition": [None, "Reparaturbedürftig"]
    }


@pytest.mark.parametrize(
    ("data", "english", "german"),
    [
        (
            {
                "area": "clothing",
                "location": "Schrank 2",
                "counted": 3,
                "expected": 5,
                "unit": "m",
                "single": False,
            },
            ("Clothing · Schrank 2", "3 of 5 m"),
            ("Bekleidung · Schrank 2", "3 von 5 m"),
        ),
        # The default unit is stored as "Stück" and named by the language of the reader (#586)
        (
            {"area": None, "location": None, "counted": 3, "expected": 5, "unit": "Stück"},
            ("Entire inventory", "3 of 5 pcs"),
            ("Gesamtes Inventar", "3 von 5 Stück"),
        ),
        (
            {"area": None, "location": None, "counted": 1, "expected": 1, "single": True},
            ("Entire inventory", "found"),
            ("Gesamtes Inventar", "gefunden"),
        ),
        (
            {"area": "instrument", "location": None, "counted": 0, "expected": 1, "single": True},
            ("Instruments", "missing"),
            ("Instrumente", "fehlt"),
        ),
        # Before #581: scope and result as German text
        (
            {"scope": "Bekleidung · Schrank 2", "result": "3 von 5 Stück"},
            ("Clothing · Schrank 2", "3 of 5 pcs"),
            ("Bekleidung · Schrank 2", "3 von 5 Stück"),
        ),
        (
            {"scope": "Gesamtes Inventar", "result": "2 von 4 m"},
            ("Entire inventory", "2 of 4 m"),
            ("Gesamtes Inventar", "2 von 4 m"),
        ),
        (
            {"scope": "Gesamtes Inventar", "result": "gefunden, nicht auf der Liste"},
            ("Entire inventory", "found, not on the list"),
            ("Gesamtes Inventar", "gefunden, nicht auf der Liste"),
        ),
    ],
)
def test_stocktaking_scope_and_result_read_in_the_language_of_the_reader(
    data: dict[str, object], english: tuple[str, str], german: tuple[str, str]
) -> None:
    """Raw values of a stocktaking and the German text of older events both read in English."""
    shown_en = speaking("en", lambda: present_item_event("counted", data))
    shown_de = speaking("de", lambda: present_item_event("counted", data))
    assert (shown_en["scope"], shown_en["result"]) == english
    assert (shown_de["scope"], shown_de["result"]) == german


def test_stocktaking_condition_reads_from_key_and_old_label() -> None:
    """The condition found in a stocktaking is named from its key and its old German label."""
    for stored in ("good", "Gut"):
        shown = speaking(
            "en",
            lambda stored=stored: present_item_event(
                "counted", {"scope": "Gesamtes Inventar", "result": "gefunden", "condition": stored}
            ),
        )
        assert shown["condition"] == "Good"


def test_confirmed_terms_are_named_from_the_scope_key_and_the_old_label() -> None:
    """Terms stored as scope key (new) or German label (old) read in English; unknown stays."""
    assert speaking("en", lambda: terms_scope_label("inventar.clothing")) == "Clothing"
    assert speaking("en", lambda: terms_scope_label("Bekleidung")) == "Clothing"
    assert speaking("de", lambda: terms_scope_label("inventar.clothing")) == "Bekleidung"
    assert speaking("en", lambda: terms_scope_label("noten")) == "Sheet music"
    assert (
        speaking("en", lambda: terms_scope_label("Sonstiges vom Verein")) == "Sonstiges vom Verein"
    )


# --- History of score sets --------------------------------------------------------------------


def test_difficulty_words_of_the_forscore_import_read_in_english() -> None:
    """``leicht`` and ``mittel`` are translated, a difficulty typed by hand stays."""
    data = {"changes": {"difficulty": ["leicht", "mittel"], "title": ["A", "B"]}}
    typed = {"changes": {"difficulty": [None, "Stufe 3"]}}

    assert speaking("en", lambda: present_score_set_event("updated", data))["changes"] == {
        "difficulty": ["easy", "medium"],
        "title": ["A", "B"],
    }
    assert speaking("de", lambda: present_score_set_event("updated", data)) == data
    assert speaking("en", lambda: present_score_set_event("updated", typed)) == typed


# --- Hint lines of setlists -------------------------------------------------------------------


def test_hint_lines_of_setlists_read_in_the_language_of_the_reader() -> None:
    """The German prefix of a hint line is translated, the title and other headings stay."""
    pending = f"{PENDING_PREFIX}Beispielmarsch"
    no_pdf = f"{NO_PDF_PREFIX}Abendlied"

    assert speaking("en", lambda: heading_text(pending)) == "Not imported yet: Beispielmarsch"
    assert speaking("en", lambda: heading_text(no_pdf)) == "No PDF in the export: Abendlied"
    assert speaking("en", lambda: heading_text("Nicht im Bestand: Polka")) == "Not in stock: Polka"
    assert speaking("de", lambda: heading_text(pending)) == pending
    assert speaking("en", lambda: heading_text("Pause")) == "Pause"
    assert heading_text(None) == ""


# --- Role log ---------------------------------------------------------------------------------


def entry(action: str, detail: str | None, data: dict[str, object] | None = None) -> RoleAuditEntry:
    """Builds an entry of the role log without storing it.

    :param action: Stored action.
    :param detail: Stored German detail, the form before #586.
    :param data: Stored values, the form since #586.
    :return: The entry.
    """
    return RoleAuditEntry(
        action=action, subject="Erika", actor_name="Max", detail=detail, detail_data=data
    )


def test_role_log_names_standard_roles_and_keeps_own_ones() -> None:
    """``Rollen: …`` reads in English, standard roles translated, an own role as named."""
    stored = entry("member.roles", "Rollen: Ausrüstung, Mitglied, Vorstand")

    assert speaking("en", lambda: log_detail(stored)) == "Roles: Ausrüstung, Member, Board"
    assert speaking("de", lambda: log_detail(stored)) == "Rollen: Ausrüstung, Mitglied, Vorstand"


@pytest.mark.parametrize(
    ("action", "detail", "english"),
    [
        ("member.add", "Rollen: Mitglied", "Roles: Member"),
        ("role.create", "keine Berechtigungen", "no permissions"),
        ("role.create", "noten.lesen", "noten.lesen"),
        ("role.update", "unverändert", "unchanged"),
        (
            "role.update",
            "umbenannt von „Technik“; hinzu: noten.lesen; entfernt: inventar.lesen",
            'renamed from "Technik"; added: noten.lesen; removed: inventar.lesen',
        ),
        ("member.remove", None, ""),
        ("member.roles", "Rollen eines anderen Formats", "Rollen eines anderen Formats"),
    ],
)
def test_role_log_details_read_in_english(action: str, detail: str | None, english: str) -> None:
    """Every detail the log writes is translated, unknown text stays."""
    assert speaking("en", lambda: log_detail(entry(action, detail))) == english


@pytest.mark.parametrize(("language", "expected"), [("de", "1234,50 €"), ("en", "€1,234.50")])
def test_money_filter_writes_euros_in_the_page_language(language: str, expected: str) -> None:
    """Costs on pages follow the language, empty without an amount (#581)."""
    from decimal import Decimal

    from tutti.i18n import reset_language, set_language
    from tutti.templating import money

    token = set_language(language)
    try:
        assert money(Decimal("1234.5")) == expected
        assert money(None) == ""
    finally:
        reset_language(token)


@pytest.mark.parametrize(
    ("language", "expected"), [("de", "1.234.567,50 €"), ("en", "€1,234,567.50")]
)
def test_money_grouped_filter_writes_a_thousands_separator(language: str, expected: str) -> None:
    """The amount of a decision is read, so it gets the separator of the language (#597)."""
    from decimal import Decimal

    from tutti.i18n import reset_language, set_language
    from tutti.templating import money_grouped

    token = set_language(language)
    try:
        assert money_grouped(Decimal("1234567.5")) == expected
        assert money_grouped(Decimal("12.5")) == ("12,50 €" if language == "de" else "€12.50")
        assert money_grouped(None) == ""
    finally:
        reset_language(token)


# --- Language-neutral values (#586) -----------------------------------------------------------


def test_role_log_values_keep_names_with_separators_whole() -> None:
    """Role names with ``", "`` and ``"; "`` in them are never split when stored as values."""
    stored = entry("member.roles", None, {"roles": ["Dirigent, Stv.", "Member; Probe", "Vorstand"]})

    assert speaking("en", lambda: log_detail(stored)) == (
        "Roles: Dirigent, Stv., Member; Probe, Board"
    )
    assert speaking("de", lambda: log_detail(stored)) == (
        "Rollen: Dirigent, Stv., Member; Probe, Vorstand"
    )


@pytest.mark.parametrize(
    ("action", "data", "english", "german"),
    [
        ("member.add", {"roles": ["Mitglied"]}, "Roles: Member", "Rollen: Mitglied"),
        ("role.create", {"permissions": []}, "no permissions", "keine Berechtigungen"),
        ("role.create", {"permissions": ["noten.lesen"]}, "noten.lesen", "noten.lesen"),
        ("role.update", {}, "unchanged", "unverändert"),
        (
            "role.update",
            {"renamed_from": "Technik; Licht", "added": ["noten.lesen"], "removed": ["a.b", "c.d"]},
            'renamed from "Technik; Licht"; added: noten.lesen; removed: a.b, c.d',
            "umbenannt von „Technik; Licht“; hinzu: noten.lesen; entfernt: a.b, c.d",
        ),
        # Values of another shape fall back to the stored text
        ("member.roles", {"roles": "Mitglied"}, "Roles: X", "Rollen: X"),
    ],
)
def test_role_log_values_read_in_the_language_of_the_reader(
    action: str, data: dict[str, object], english: str, german: str
) -> None:
    """Every action writes its detail from the values, and the API gets the German text."""
    stored = entry(action, "Rollen: X", data)

    assert speaking("en", lambda: log_detail(stored)) == english
    assert speaking("de", lambda: log_detail(stored)) == german
    assert speaking("en", lambda: german_log_detail(stored)) == german


def share_kind() -> object:
    """Finds the history kind of the grants of the inventory.

    :return: The kind ``inventar.share``.
    """
    return next(kind for kind in INVENTAR.history_kinds if kind.key == "inventar.share")


@pytest.mark.parametrize(
    ("data", "english", "german"),
    [
        (
            {"recipient": "Jugend", "category": None, "level": "issue"},
            ("Entire stock", "View and issue"),
            ("Gesamter Bestand", "Ansehen und ausgeben"),
        ),
        (
            {"recipient": "Jugend", "category": "Technik", "level": "read"},
            ("Technik", "View"),
            ("Technik", "Ansehen"),
        ),
        # Before #586: German texts
        (
            {"recipient": "Jugend", "category": "Gesamter Bestand", "level": "Ansehen"},
            ("Entire stock", "View"),
            ("Gesamter Bestand", "Ansehen"),
        ),
    ],
)
def test_grant_event_names_scope_and_level_in_the_language_of_the_reader(
    data: dict[str, object], english: tuple[str, str], german: tuple[str, str]
) -> None:
    """A grant stores level key and no category for the whole stock; old events read the same."""
    kind = share_kind()

    shown_en = speaking("en", lambda: kind.shown_data("created", data))
    shown_de = speaking("de", lambda: kind.shown_data("created", data))

    assert (shown_en["category"], shown_en["level"]) == english
    assert (shown_de["category"], shown_de["level"]) == german


def test_changed_grant_level_reads_old_and_new_value() -> None:
    """The ``updated`` event of a grant holds both levels, as keys or old German labels."""
    kind = share_kind()

    for levels in (["read", "write"], ["Ansehen", "Ansehen, ausgeben und bearbeiten"]):
        shown = speaking("en", lambda levels=levels: kind.shown_data("updated", {"level": levels}))
        assert shown["level"] == ["View", "View, issue and edit"]
    # Without any details (a grant taken back after its group was gone) nothing is added
    assert speaking("en", lambda: kind.shown_data("deleted", {})) == {}


def test_anonymised_recipient_is_named_in_the_language_of_the_reader() -> None:
    """The stored key and the German text of older entries both read as one word."""
    assert ANONYMOUS != LEGACY_ANONYMOUS
    for stored in (ANONYMOUS, LEGACY_ANONYMOUS):
        assert speaking("en", lambda stored=stored: shown_recipient(stored)) == "Anonymized"
        assert speaking("de", lambda stored=stored: shown_recipient(stored)) == "Anonymisiert"
    assert shown_recipient("Erika Muster") == "Erika Muster"
    assert shown_recipient(None) is None


DAY_DE = "Bei der Inventur am 07.12.2026 nicht gefunden"
DAY_EN = "Not found at stocktaking on Dec 7, 2026"


@pytest.mark.parametrize(
    ("stored", "english", "german"),
    [
        (missing_reason(date(2026, 12, 7)), DAY_EN, DAY_DE),
        (DAY_DE, DAY_EN, DAY_DE),
        ("verkauft", "verkauft", "verkauft"),
        # A day that is none stays as it was
        ("Bei der Inventur am gestern nicht gefunden",) * 3,
        ("inventory-count:morgen",) * 3,
    ],
)
def test_missing_reason_reads_in_the_language_of_the_reader(
    stored: str, english: str, german: str
) -> None:
    """Key and day, and the German sentence of older items, read with the day in the language."""
    assert speaking("en", lambda: shown_reason(stored)) == english
    assert speaking("de", lambda: shown_reason(stored)) == german


def test_missing_reason_is_stored_as_key_and_iso_day() -> None:
    """The stored text holds no language and no notation of the day."""
    assert missing_reason(date(2026, 12, 7)) == "inventory-count:2026-12-07"
    assert shown_reason(None) is None
    assert shown_reason("") == ""


def test_loan_event_names_an_anonymised_recipient_for_every_kind() -> None:
    """The history of any kind shows the key and the old German text as one word (#586)."""
    kind = next(kind for kind in INVENTAR.history_kinds if kind.key == "inventar.item")

    for stored in (ANONYMOUS, LEGACY_ANONYMOUS):
        data = {"recipient_name": stored, "quantity": 1}
        assert (
            speaking("en", lambda data=data: kind.shown_data("loaned", data))["recipient_name"]
            == "Anonymized"
        )
        assert (
            speaking("de", lambda data=data: kind.shown_data("loaned", data))["recipient_name"]
            == "Anonymisiert"
        )
    # Details without a recipient stay as they are
    assert speaking("en", lambda: kind.shown_data("returned", {"quantity": 1})) == {"quantity": 1}
