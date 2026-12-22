# SPDX-License-Identifier: AGPL-3.0-or-later
"""Default texts of printed sheets of a group (#607): the page "Druckvorlagen" in the setup.

A group keeps one set of default texts per kind of sheet in ``planning_settings.print_texts``
(JSON, by the key of the kind). Every new project starts with them; a project changes its own
copy on its page (the info sheet in ``info_sheets.py``). A kind the group never saved uses the
built-in texts, translated into the language of the person printing.

Kinds are registered in ``PRINT_KINDS`` with their fields, labels and built-in texts, so later
sheets (labels of the cake buffet, #608) add a section to the page without touching it. Texts may
hold placeholders (``PLACEHOLDERS``) filled per person when a sheet is drawn; an unknown name in
braces stays as it is.
"""

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from tutti.i18n import _, _l
from tutti.models import Group, PlanningSettings
from tutti.modules.organisation.service import PlanningError

# Most characters of one default text, about a third of an A5 page
MAX_TEXT = 2000
# Placeholders a text may hold, with what they stand for (shown on the setup pages)
PLACEHOLDERS = {
    "vorname": _l("Vorname der Person"),
    "name": _l("ganzer Name der Person"),
    "fest": _l("Name des Projekts"),
    "verein": _l("Name der Gruppe"),
    "datum": _l("erster Tag der Veranstaltung"),
}
PLACEHOLDER = re.compile(r"\{([a-z]+)\}")


@dataclass(frozen=True)
class TextField:
    """A text of a kind of sheet.

    :param key: Key in the JSON and the form.
    :param label: Label on the pages.
    :param default: Built-in text, translated on use.
    :param help: Line below the field.
    """

    key: str
    label: str
    default: str
    help: str = ""


@dataclass(frozen=True)
class PrintKind:
    """A kind of printed sheet with default texts.

    :param key: Key in ``planning_settings.print_texts``.
    :param label: Heading of its section on the page "Druckvorlagen".
    :param description: Sentence below the heading.
    :param fields: Its texts.
    """

    key: str
    label: str
    description: str
    fields: tuple[TextField, ...]


INFO_SHEET = "info_sheet"
INFO_SHEET_KIND = PrintKind(
    key=INFO_SHEET,
    label=_l("Infozettel für Helfer"),
    description=_l(
        "Jede Person im Schichtplan bekommt einen Zettel mit ihren Einsätzen. Diese Texte stehen "
        "auf der Vorderseite, jedes neue Projekt beginnt mit ihnen."
    ),
    fields=(
        TextField(
            "intro",
            _l("Begrüßung"),
            _l(
                "Liebe(r) {vorname},\nschön, dass du beim {fest} mithilfst! Ohne euch Helfer "
                "gäbe es kein Fest."
            ),
            _l("Motto und Dank, oben auf der Vorderseite"),
        ),
        TextField(
            "plan_note",
            _l("Zum Einteilungsplan"),
            _l(
                "Wenn du verhindert bist, such bitte selbst einen Ersatz und gib uns Bescheid. "
                "Wer Zeit hat, hilft gern auch außerhalb der eigenen Schicht mit."
            ),
        ),
        TextField(
            "work_note",
            _l("Auf- und Abbau, Verpflegung"),
            _l(
                "Bitte bring zum Auf- und Abbau Arbeitshandschuhe und festes Schuhwerk mit, "
                "Helme werden gestellt. Für Essen und Getränke während der Schicht ist gesorgt."
            ),
        ),
        TextField(
            "closing",
            _l("Dank und Absender"),
            _l("Vielen Dank für deine Hilfe!\n{verein}"),
            _l("unten auf der Vorderseite"),
        ),
    ),
)
# Kinds of sheets in the order of the page; #608 appends its own
PRINT_KINDS: list[PrintKind] = [INFO_SHEET_KIND]


def kind_of(key: str) -> PrintKind:
    """Finds a registered kind of sheet.

    :param key: Key of the kind.
    :return: The kind.
    :raises LookupError: for an unknown key.
    """
    for kind in PRINT_KINDS:
        if kind.key == key:
            return kind
    raise LookupError(key)


def builtin_texts(kind: PrintKind) -> dict[str, str]:
    """Gives the built-in texts of a kind in the language of the request.

    :param kind: The kind.
    :return: Text by key.
    """
    return {each.key: str(each.default) for each in kind.fields}


def clean_text(value: str | None, field: str) -> str | None:
    """Trims a text of several lines and checks its length.

    :param value: Entered text.
    :param field: Form field for the message.
    :return: The text with Unix line ends, ``None`` when empty.
    :raises PlanningError: when it is longer than ``MAX_TEXT``.
    """
    text = "\n".join(line.rstrip() for line in (value or "").replace("\r\n", "\n").split("\n"))
    text = text.strip()
    if len(text) > MAX_TEXT:
        raise PlanningError(
            _("Ein Text darf höchstens {limit} Zeichen lang sein.").format(limit=MAX_TEXT), field
        )
    return text or None


def group_texts(db: Session, group: Group, key: str) -> dict[str, str | None]:
    """Reads the default texts of a group for one kind of sheet.

    :param db: Database session.
    :param group: The group.
    :param key: Key of the kind.
    :return: Text by field; the built-in texts while the group saved none for the kind, an empty
        saved text stays empty (the section is left out).
    """
    kind = kind_of(key)
    settings = db.get(PlanningSettings, group.id)
    saved = (settings.print_texts or {}).get(key) if settings is not None else None
    if not isinstance(saved, dict):
        return dict(builtin_texts(kind))
    return {
        each.key: saved[each.key] if isinstance(saved.get(each.key), str) else None
        for each in kind.fields
    }


def has_group_texts(db: Session, group: Group, key: str) -> bool:
    """Tells whether a group saved its own default texts for a kind of sheet.

    :param db: Database session.
    :param group: The group.
    :param key: Key of the kind.
    :return: ``False`` while the built-in texts apply.
    :raises LookupError: for an unknown key.
    """
    kind_of(key)
    settings = db.get(PlanningSettings, group.id)
    return settings is not None and isinstance((settings.print_texts or {}).get(key), dict)


def set_group_texts(
    db: Session, group: Group, key: str, values: Mapping[str, str | None]
) -> dict[str, str | None]:
    """Saves the default texts of a group for one kind of sheet.

    :param db: Database session, the caller commits.
    :param group: The group.
    :param key: Key of the kind.
    :param values: Text by field; missing fields are saved empty.
    :return: The texts as stored.
    :raises PlanningError: for a text that is too long.
    """
    kind = kind_of(key)
    texts = {each.key: clean_text(values.get(each.key), each.key) for each in kind.fields}
    settings = db.get(PlanningSettings, group.id)
    if settings is None:
        settings = PlanningSettings(group_id=group.id, print_texts={})
        db.add(settings)
    settings.print_texts = {**(settings.print_texts or {}), key: texts}
    flag_modified(settings, "print_texts")
    db.flush()
    return texts


def reset_group_texts(db: Session, group: Group, key: str) -> None:
    """Brings back the built-in texts of one kind of sheet.

    :param db: Database session, the caller commits.
    :param group: The group.
    :param key: Key of the kind.
    """
    kind_of(key)
    settings = db.get(PlanningSettings, group.id)
    if settings is None or key not in (settings.print_texts or {}):
        return
    settings.print_texts = {k: v for k, v in settings.print_texts.items() if k != key}
    flag_modified(settings, "print_texts")
    db.flush()


def fill(text: str | None, values: Mapping[str, str] | Callable[[str], str | None]) -> str:
    """Fills the placeholders of a text, e.g. ``{vorname}``.

    :param text: The text, ``None`` for none.
    :param values: Value by placeholder name, or a function giving it.
    :return: The text; a name without a value stays in braces as written.
    """
    if not text:
        return ""
    lookup = values if callable(values) else values.get

    def replace(match: re.Match[str]) -> str:
        """Gives the value of one placeholder.

        :param match: The placeholder found.
        :return: Its value, or the placeholder itself.
        """
        value = lookup(match.group(1))
        return match.group(0) if value is None else value

    return PLACEHOLDER.sub(replace, text)
