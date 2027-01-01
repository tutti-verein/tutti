# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the pages of the letters show (#1433): rows of the list, recipients, open placeholders."""

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from urllib.parse import quote

from tutti.address_book.service import COPIED
from tutti.i18n import _
from tutti.models import CommitteeLetter, CommitteeLetterRecipient
from tutti.modules.ausschuss.letters import OpenPoint, letter_filename, subject_for

# Names of recipients in the list before "und 3 weitere"
NAMES_SHOWN = 3


@dataclass(frozen=True)
class LetterRow:
    """A letter in the list.

    :param letter: The letter.
    :param sent: Whether it is marked as sent.
    :param names: Names of the first recipients.
    :param more: Number of recipients beyond ``names``.
    :param project: Name of the project, ``None`` without one or for a reader who may not see it.
    """

    letter: CommitteeLetter
    sent: bool
    names: str
    more: int
    project: str | None


@dataclass(frozen=True)
class RecipientRow:
    """A recipient on the page of a letter.

    :param row: The recipient.
    :param values: What its dialog holds, by field.
    :param subject: Subject as this recipient reads it.
    :param filename: Name of the PDF for it alone.
    :param mailto: Link that opens a mail to it with the subject, ``None`` without an address.
    """

    row: CommitteeLetterRecipient
    values: dict[str, str]
    subject: str
    filename: str
    mailto: str | None


def letter_rows(
    letters: Sequence[CommitteeLetter],
    addressed: Mapping[uuid.UUID, Sequence[CommitteeLetterRecipient]],
    projects: Mapping[uuid.UUID, str],
) -> list[LetterRow]:
    """Prepares letters for the list.

    :param letters: The letters.
    :param addressed: Their recipients by letter.
    :param projects: Names of the projects the reader may see.
    :return: The rows in the same order.
    """
    rows = []
    for letter in letters:
        names = [each.name for each in addressed.get(letter.id, ())]
        rows.append(
            LetterRow(
                letter=letter,
                sent=letter.sent_on is not None,
                names=", ".join(names[:NAMES_SHOWN]),
                more=max(len(names) - NAMES_SHOWN, 0),
                project=projects.get(letter.link_id) if letter.link_id else None,
            )
        )
    return rows


def recipient_row(letter: CommitteeLetter, row: CommitteeLetterRecipient) -> RecipientRow:
    """Prepares a recipient for the page of a letter.

    :param letter: The letter.
    :param row: The recipient.
    :return: The row.
    """
    subject = subject_for(letter, row)
    mailto = None
    if row.email:
        # The address keeps its @, everything a mail program could read as a separator is escaped
        mailto = f"mailto:{quote(row.email, safe='@')}?subject={quote(subject, safe='')}"
    return RecipientRow(
        row=row,
        values={name: getattr(row, name) or "" for name in COPIED},
        subject=subject,
        filename=letter_filename(letter, row),
        mailto=mailto,
    )


def open_point_texts(points: Sequence[OpenPoint]) -> list[str]:
    """Words the placeholders that have no value yet.

    :param points: The placeholders.
    :return: One text per placeholder, e.g. "{ansprechperson} bei Brassband Musterhausen".
    """
    return [
        f"{{{point.name}}}"
        if point.recipient is None
        else _("{placeholder} bei {name}").format(
            placeholder=f"{{{point.name}}}", name=point.recipient
        )
        for point in points
    ]
