# SPDX-License-Identifier: AGPL-3.0-or-later
"""Placeholders in the letters of the committee (#1433).

A template says "Einladung zum {projekt} am {tag}", the letter made from it names the project. Two
kinds of placeholders are told apart by when they are filled:

- those of the project (``PROJECT_PLACEHOLDERS``) become plain text as soon as the letter is linked
  to a project, so the writer sees and corrects what goes out. A project keeps no time of day,
  ``{uhrzeit}`` therefore always waits for the writer.
- those of the recipient (``RECIPIENT_PLACEHOLDERS``) stay in the text and are filled for every
  recipient while the PDF is drawn.

A name in braces that is no placeholder is ordinary text. ``open_in`` finds the placeholders that
would stand on the paper as they are; a letter with one of them cannot be marked as sent.
"""

import re
from collections.abc import Iterable, Mapping

from tutti.i18n import _, _l, weekday_day
from tutti.models import PlanningProject

# What a text may hold, with what it stands for (shown below the texts)
PROJECT_PLACEHOLDERS = {
    "projekt": _l("Name des Projekts"),
    "tag": _l("Tag der Veranstaltung"),
    "ort": _l("Ort des Projekts"),
    "uhrzeit": _l("Uhrzeit, von Hand einzutragen"),
}
RECIPIENT_PLACEHOLDERS = {
    "verein": _l("Name des Empfängers"),
    "ansprechperson": _l("Ansprechperson des Empfängers"),
}
PLACEHOLDERS = {**PROJECT_PLACEHOLDERS, **RECIPIENT_PLACEHOLDERS}
PLACEHOLDER = re.compile(r"\{(" + "|".join(PLACEHOLDERS) + r")\}")
# Characters Markdown reads as marks, escaped in what a recipient puts into the text
MARKS = re.compile(r"([\\`*_\[\]<>#~|])")
# At the start of a line "1. " and "- " begin a list, so a club called "1. Musikverein" would
LIST_START = re.compile(r"^(\d+)([.)])|^([-+])")


def project_values(project: PlanningProject) -> dict[str, str]:
    """Reads what a project gives to the placeholders.

    :param project: The project.
    :return: Value by placeholder; what the project does not say is missing.
    """
    values = {"projekt": project.name}
    first, last = project.event_starts_on, project.event_ends_on
    if first is not None:
        values["tag"] = weekday_day(first)
        if last is not None and last != first:
            values["tag"] = _("{first} bis {last}").format(
                first=values["tag"], last=weekday_day(last)
            )
    if project.location:
        values["ort"] = project.location
    return values


def recipient_values(name: str, contact_person: str | None) -> dict[str, str]:
    """Reads what a recipient gives to the placeholders.

    :param name: Name of the club.
    :param contact_person: Who the letter goes to there.
    :return: Value by placeholder; a missing person is missing.
    """
    values = {"verein": name}
    if contact_person:
        values["ansprechperson"] = contact_person
    return values


def escaped(values: Mapping[str, str]) -> dict[str, str]:
    """Protects values for a Markdown text, so a name with a star does not turn bold.

    :param values: Value by placeholder.
    :return: The values with every mark of Markdown escaped.
    """
    return {
        name: LIST_START.sub(
            lambda match: f"{match[1]}\\{match[2]}" if match[1] else f"\\{match[3]}",
            MARKS.sub(r"\\\1", value),
        )
        for name, value in values.items()
    }


def fill(text: str | None, values: Mapping[str, str]) -> str | None:
    """Fills placeholders of a text.

    :param text: The text, ``None`` for none.
    :param values: Value by placeholder.
    :return: The text; a placeholder without a value stays as it is.
    """
    if not text:
        return text
    return PLACEHOLDER.sub(lambda match: values.get(match.group(1), match.group(0)), text)


def open_in(texts: Iterable[str | None], known: Iterable[str] = ()) -> list[str]:
    """Finds the placeholders that are left in some texts.

    :param texts: The texts.
    :param known: Placeholders that get a value later.
    :return: Names in the order of ``PLACEHOLDERS``, each once.
    """
    found = {name for text in texts if text for name in PLACEHOLDER.findall(text)}
    return [name for name in PLACEHOLDERS if name in found and name not in set(known)]
