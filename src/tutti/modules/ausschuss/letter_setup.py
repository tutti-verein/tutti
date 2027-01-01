# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the letters of the committee start from (#1433): templates and letterhead.

- Templates (``CommitteeLetterTemplate``) are texts with placeholders (``letter_texts.py``).
- The sender above the address and the footer of the sheet are settings of the group.

Both need ``ausschuss.vorlagen`` to be written (the callers check it). The last change wins, there
is no ``version``. The recipients come from the address book the modules share
(``tutti.address_book``).
"""

import uuid
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.change_seq import lock_groups
from tutti.i18n import _
from tutti.models import (
    CommitteeLetterTemplate,
    CommitteeSettings,
    Group,
)
from tutti.modules.ausschuss.common import (
    MAX_NAME,
    MAX_TEXT,
    CommitteeError,
    required_text,
    text_or_none,
)
from tutti.paper_form import FOOTER_COLUMNS, FOOTER_LINES, footer_columns, tidy_text

# As in the columns
MAX_FOOTER = 1000
MAX_TEMPLATES = 100


@dataclass(frozen=True)
class TemplateValues:
    """What is entered for a template.

    :param name: Name in the list.
    :param subject: Subject with placeholders.
    :param salutation: Salutation for recipients without their own.
    :param body: Markdown with placeholders.
    :param closing: E.g. "Mit musikalischen Grüßen".
    """

    name: str
    subject: str | None = None
    salutation: str | None = None
    body: str | None = None
    closing: str | None = None


@dataclass(frozen=True)
class LetterSettings:
    """Sender and footer of every letter of the group.

    :param sender: Small line above the address: name and address of the group in one line.
    :param footer: Lines at the bottom of every page; a blank line starts the next column.
    """

    sender: str = ""
    footer: str = ""


# --- Templates ---------------------------------------------------------------------------------


def template_values(template: CommitteeLetterTemplate) -> TemplateValues:
    """Reads the values of a template, e.g. to change one field of it.

    :param template: The template.
    :return: Its values.
    """
    return TemplateValues(
        name=template.name,
        subject=template.subject,
        salutation=template.salutation,
        body=template.body,
        closing=template.closing,
    )


def list_letter_templates(db: Session, group: Group) -> list[CommitteeLetterTemplate]:
    """Lists the templates by name.

    :param db: Database session.
    :param group: Group of the committee.
    :return: The templates.
    """
    return list(
        db.scalars(
            select(CommitteeLetterTemplate)
            .where(CommitteeLetterTemplate.group_id == group.id)
            .order_by(func.lower(CommitteeLetterTemplate.name), CommitteeLetterTemplate.id)
        )
    )


def checked_template(values: TemplateValues) -> dict[str, str | None]:
    """Checks the values of a template.

    :param values: Entered values.
    :return: The values as stored.
    :raises CommitteeError: when a value breaks a rule.
    """
    return {
        "name": required_text(values.name, "name", _("Der Name")),
        "subject": text_or_none(values.subject, "subject", _("Der Betreff"), MAX_NAME),
        "salutation": text_or_none(values.salutation, "salutation", _("Die Anrede")),
        "body": text_or_none(values.body, "body", _("Der Text"), MAX_TEXT),
        "closing": text_or_none(values.closing, "closing", _("Der Gruß")),
    }


def create_letter_template(
    db: Session, group: Group, values: TemplateValues
) -> CommitteeLetterTemplate:
    """Adds a template.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param values: Entered values.
    :return: The new template, flushed.
    :raises CommitteeError: when a value breaks a rule or there are too many.
    """
    stored = checked_template(values)
    lock_groups(db, [group.id])
    count = db.scalar(
        select(func.count(CommitteeLetterTemplate.id)).where(
            CommitteeLetterTemplate.group_id == group.id
        )
    )
    if (count or 0) >= MAX_TEMPLATES:
        raise CommitteeError(
            _("Mehr als {limit} Einträge gehen nicht.").format(limit=MAX_TEMPLATES)
        )
    template = CommitteeLetterTemplate(id=uuid.uuid4(), group_id=group.id, **stored)
    db.add(template)
    db.flush()
    return template


def update_letter_template(
    db: Session, template: CommitteeLetterTemplate, values: TemplateValues
) -> CommitteeLetterTemplate:
    """Changes a template; letters written from it stay as they are.

    :param db: Database session, the caller commits.
    :param template: The template, loaded with ``loading.letter_template_in_group``.
    :param values: Entered values, all of them.
    :return: The template, flushed.
    :raises CommitteeError: when a value breaks a rule.
    """
    for name, value in checked_template(values).items():
        setattr(template, name, value)
    db.flush()
    return template


def delete_letter_template(db: Session, template: CommitteeLetterTemplate) -> None:
    """Deletes a template; letters written from it stay as they are.

    :param db: Database session, the caller commits.
    :param template: The template.
    """
    db.delete(template)
    db.flush()


# --- Letterhead --------------------------------------------------------------------------------


def letter_settings(db: Session, group: Group) -> LetterSettings:
    """Reads sender and footer of the group; a missing row means both are empty.

    :param db: Database session.
    :param group: Group of the committee.
    :return: The settings.
    """
    row = db.get(CommitteeSettings, group.id)
    if row is None:
        return LetterSettings()
    return LetterSettings(row.letter_sender, row.letter_footer)


def checked_letterhead(values: LetterSettings) -> LetterSettings:
    """Tidies sender and footer and checks that they fit on the sheet.

    :param values: Entered values.
    :return: The values as stored.
    :raises CommitteeError: when a text is too long or the footer has too many lines.
    """
    sender = text_or_none(" ".join(values.sender.split()), "sender", _("Der Absender"), MAX_NAME)
    footer = text_or_none(tidy_text(values.footer), "footer", _("Die Fußzeile"), MAX_FOOTER)
    columns = footer_columns(footer or "")
    if any(len(column) > FOOTER_LINES for column in columns):
        raise CommitteeError(
            _(
                "Jede der höchstens {columns} Spalten der Fußzeile hat Platz für {lines} Zeilen. "
                "Eine Leerzeile beginnt die nächste Spalte."
            ).format(columns=FOOTER_COLUMNS, lines=FOOTER_LINES),
            "footer",
        )
    return LetterSettings(sender or "", footer or "")


def store_letter_settings(db: Session, group: Group, values: LetterSettings) -> LetterSettings:
    """Writes sender and footer of the group.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param values: The new settings.
    :return: The settings as stored.
    :raises CommitteeError: when a text is too long or the footer has too many lines.
    """
    checked = checked_letterhead(values)
    row = db.get(CommitteeSettings, group.id)
    if row is None:
        row = CommitteeSettings(group_id=group.id)
        db.add(row)
    row.letter_sender = checked.sender
    row.letter_footer = checked.footer
    db.flush()
    return checked
