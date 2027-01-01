# SPDX-License-Identifier: AGPL-3.0-or-later
"""The declaration of joining on paper: its texts for each legal entity of the club (#1429).

A club and its friends' association each hand out their own form: with their name, their fee, their
creditor identifier and their words. The texts stand next to the creditor data of the entity
(``CreditorFields.joining_form``, a JSON object): only what differs from the built-in texts is
stored, so a better built-in text reaches every club that never wrote its own. An empty text leaves
its part out. Texts may hold the placeholders of ``PLACEHOLDERS``, filled when the form is drawn.

The form is drawn by ``joining_form_pdf.py``, pages and routes are ``joining_form_routes.py`` and
``joining_form_api.py``.
"""

import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from tutti.i18n import _, _l, format_money
from tutti.modules.mitglieder import fee_entities
from tutti.modules.mitglieder.fee_entities import Entity
from tutti.modules.mitglieder.fee_periods import RHYTHM_LABELS
from tutti.modules.mitglieder.fees import list_kinds
from tutti.paper_form import tidy_text
from tutti.web_links import InvalidUrlError, clean_url

# Whether the second page with the SEPA mandate belongs to the form
MANDATE = "mandate"
LINK = "link"
# What a text may hold, with what it stands for (shown on the setup page)
PLACEHOLDERS = {
    "verein": _l("Name des Vereins oder Fördervereins"),
    "beitrag": _l("Beiträge aus den Beitragsarten, mit Betrag und Rhythmus"),
}
PLACEHOLDER = re.compile(r"\{(" + "|".join(PLACEHOLDERS) + r")\}")


@dataclass(frozen=True)
class FormText:
    """A text of the form.

    :param key: Key in the JSON object, the web form and the API.
    :param label: Label on the setup page.
    :param default: Built-in text, translated on use.
    :param limit: Most characters.
    :param rows: Height of its field, 1 for a single line.
    :param help: Line below the field.
    """

    key: str
    label: str
    default: str = ""
    limit: int = 1000
    rows: int = 3
    help: str = ""


# In the order of the paper: first page, second page, both pages
TEXTS = (
    FormText(
        "intro",
        _l("Einleitung"),
        _l("Hiermit erkläre ich meinen Beitritt zu: {verein}"),
        help=_l("Oben auf der ersten Seite, über den Feldern zum Ausfüllen."),
    ),
    FormText(
        "note",
        _l("Hinweis unter der Unterschrift"),
        _l("Änderungen von Anschrift, Telefon, E-Mail oder Bankverbindung bitte mitteilen."),
    ),
    FormText(
        "privacy",
        _l("Datenschutz"),
        _l(
            "Die Angaben auf diesem Formular werden gespeichert und verarbeitet, um die "
            "Mitgliedschaft zu verwalten und den Beitrag einzuziehen (Art. 6 Abs. 1 Buchst. b "
            "DSGVO). Weitergegeben werden sie nur, soweit das dafür nötig ist, etwa an die Bank "
            "oder einen Dachverband. Auskunft, Berichtigung und Löschung lassen sich jederzeit "
            "beim Vorstand verlangen."
        ),
        limit=4000,
        rows=6,
        help=_l("Eine Vorlage. Gleiche sie mit eurer Satzung und Datenschutzordnung ab."),
    ),
    FormText(
        LINK,
        _l("Link zu Satzung oder Datenschutzordnung"),
        limit=500,
        rows=1,
        help=_l("Steht neben dem Datenschutztext als QR-Code. Leer: kein QR-Code."),
    ),
    FormText(
        "fee",
        _l("Beitrag"),
        "{beitrag}",
        help=_l("Auf der zweiten Seite. Mit dem Platzhalter stehen dort eure Beitragsarten."),
    ),
    FormText(
        "mandate_note",
        _l("Hinweis unter dem Lastschriftmandat"),
        _l(
            "Die Mandatsreferenz wird vor dem ersten Einzug mitgeteilt.\n"
            "Bitte beide Seiten ausgefüllt beim Vorstand abgeben."
        ),
    ),
    FormText(
        "address",
        _l("Anschrift"),
        limit=300,
        help=_l(
            "Straße, Postleitzahl und Ort, für den Zahlungsempfänger auf der zweiten Seite. Fehlt "
            "sie, steht dort eine Linie zum Eintragen."
        ),
    ),
    FormText(
        "footer",
        _l("Fußzeile"),
        rows=6,
        help=_l(
            "Steht auf jeder Seite, etwa Anschrift, Kontakt und Bankverbindung. Eine Leerzeile "
            "beginnt die nächste Spalte, höchstens drei Spalten mit je sechs Zeilen."
        ),
    ),
    FormText(
        "as_of",
        _l("Stand"),
        limit=40,
        rows=1,
        help=_l("Zum Beispiel „Januar 2027“, damit man alte Formulare erkennt."),
    ),
)
BY_KEY = {text.key: text for text in TEXTS}


class JoiningFormError(ValueError):
    """A change of the form that is refused; the message is for the user."""

    def __init__(self, message: str, status: int = 422, field: str | None = None) -> None:
        """Stores the message and the HTTP status the API answers with.

        :param message: German text for the user, empty for a plain 404.
        :param status: ``404`` for books of another club, else ``422``.
        :param field: Key of the text the message belongs to.
        """
        super().__init__(message)
        self.status = status
        self.field = field


@dataclass(frozen=True)
class JoiningForm:
    """The form of one legal entity.

    :param entity: The legal entity.
    :param texts: Every text by key, with its placeholders.
    :param mandate: Whether the SEPA mandate belongs to it.
    :param own: Keys of what differs from the built-in form.
    """

    entity: Entity
    texts: dict[str, str]
    mandate: bool
    own: frozenset[str]


def find_form_entity(db: Session, account_id: uuid.UUID, books_id: object) -> Entity:
    """Finds the legal entity a form is for.

    :param db: Database session.
    :param account_id: The club.
    :param books_id: Id of its books.
    :return: The entity.
    :raises JoiningFormError: 404 for books of another club.
    """
    entity = fee_entities.find_entity(db, account_id, books_id)
    if entity is None:
        raise JoiningFormError("", 404)
    return entity


def read_form(db: Session, account_id: uuid.UUID, entity: Entity) -> JoiningForm:
    """Reads the form of a legal entity, the built-in texts where it has none of its own.

    :param db: Database session.
    :param account_id: The club.
    :param entity: The entity.
    :return: The form.
    """
    row = fee_entities.creditor_of(db, account_id, entity.id)
    stored = row.joining_form if row is not None else {}
    return JoiningForm(
        entity=entity,
        texts={text.key: str(stored.get(text.key, text.default)) for text in TEXTS},
        mandate=bool(stored.get(MANDATE, True)),
        own=frozenset(stored),
    )


def read_forms(db: Session, account_id: uuid.UUID) -> list[JoiningForm]:
    """Reads the forms of all legal entities.

    :param db: Database session.
    :param account_id: The club.
    :return: That of the club first, the others by name.
    """
    return [read_form(db, account_id, entity) for entity in fee_entities.entities(db, account_id)]


def clean_value(key: str, value: object) -> str | bool:
    """Checks one entry of the form.

    :param key: ``MANDATE`` or the key of a text.
    :param value: As entered.
    :return: The value to store.
    :raises JoiningFormError: For a text that is too long or a link that is none.
    """
    if key == MANDATE:
        return bool(value)
    text, limit = tidy_text(str(value)), BY_KEY[key].limit
    if BY_KEY[key].rows == 1:
        text = " ".join(text.split())
    if len(text) > limit:
        raise JoiningFormError(
            _("Der Text darf höchstens %(max)s Zeichen lang sein.") % {"max": limit}, field=key
        )
    if key == LINK and text:
        try:
            text = clean_url(text) or ""
        except InvalidUrlError as error:
            raise JoiningFormError(str(error), field=key) from error
    return text


def change_form(
    db: Session, account_id: uuid.UUID, entity: Entity, changes: Mapping[str, object]
) -> JoiningForm:
    """Changes the form of a legal entity.

    :param db: Database session; flushed, not committed.
    :param account_id: The club.
    :param entity: The entity.
    :param changes: New values by key; ``None`` brings the built-in one back, an empty text leaves
        its part out and what is missing stays. A text like the built-in one is not stored.
    :return: The form as it is now.
    :raises JoiningFormError: For a text that is too long or a link that is none.
    """
    values = {
        key: None if value is None else clean_value(key, value) for key, value in changes.items()
    }
    row = fee_entities.creditor_for(db, account_id, entity)
    stored = dict(row.joining_form or {})
    for key, value in values.items():
        builtin = True if key == MANDATE else str(BY_KEY[key].default)
        if value is None or value == builtin:
            stored.pop(key, None)
        else:
            stored[key] = value
    row.joining_form = stored
    flag_modified(row, "joining_form")
    db.flush()
    return read_form(db, account_id, entity)


def reset_form(db: Session, account_id: uuid.UUID, entity: Entity) -> JoiningForm:
    """Brings all built-in texts of a form back.

    :param db: Database session; flushed, not committed.
    :param account_id: The club.
    :param entity: The entity.
    :return: The form as it is now.
    """
    return change_form(db, account_id, entity, dict.fromkeys((*BY_KEY, MANDATE)))


def imported_form(raw: object) -> dict[str, Any]:
    """Checks the texts of an export before they are stored again.

    :param raw: The JSON object of the file.
    :return: What is stored.
    :raises ValueError: For anything the setup page would refuse.
    """
    if not isinstance(raw, dict):
        raise ValueError("joining_form")
    for key, value in raw.items():
        wanted = bool if key == MANDATE else str
        if (key != MANDATE and key not in BY_KEY) or not isinstance(value, wanted):
            raise ValueError("joining_form")
    return {key: clean_value(key, value) for key, value in raw.items()}


def fee_lines(db: Session, account_id: uuid.UUID, entity: Entity) -> str:
    """Writes the fees of a legal entity as they stand on its form.

    :param db: Database session.
    :param account_id: The club.
    :param entity: The entity.
    :return: One line for each fee kind in use, without its name when there is only one.
    """
    kinds = [
        kind
        for kind in list_kinds(db, account_id, include_archived=False)
        if kind.books_id == entity.id
    ]
    lines = [f"{format_money(kind.amount)} {RHYTHM_LABELS[kind.rhythm]}" for kind in kinds]
    if len(kinds) == 1:
        return lines[0]
    return "\n".join(f"{kind.name}: {line}" for kind, line in zip(kinds, lines, strict=True))


def fill(text: str, values: Mapping[str, str]) -> str:
    """Fills the placeholders of a text.

    :param text: The text; an unknown name in braces stays as it is.
    :param values: What each placeholder stands for.
    :return: The text for the paper.
    """
    return PLACEHOLDER.sub(lambda match: values[match.group(1)], text)
