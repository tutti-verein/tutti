# SPDX-License-Identifier: AGPL-3.0-or-later
"""Remembers the choices of an import for the next one (#722).

Which column holds what, which value of the club a name stands for, and who a doubtful row is:
the same lists come again, and nobody wants to answer the same questions twice. A person is
remembered by a digest of the row, not by what it says.
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.models import RegisterImportMatch

COLUMN = "column"
PERSON = "person"
SALUTATION = "salutation"
INSTRUMENT = "instrument"
# Length of the column; whoever looks a name up cuts it the same way
MAX_SOURCE = 300


@dataclass(frozen=True)
class Target:
    """What a name of the files stands for.

    :ivar text: ``skip``, the role of a column or a salutation; empty for a row of a table.
    :ivar row_id: Id of the person, value or instrument.
    """

    text: str = ""
    row_id: uuid.UUID | None = None


@dataclass
class Remembered:
    """The choices of earlier imports by kind and source."""

    targets: dict[tuple[str, str], Target] = field(default_factory=dict)

    def texts(self, kind: str) -> dict[str, str]:
        """Lists the remembered texts of a kind.

        :param kind: ``column`` or ``salutation``.
        :return: Text by source.
        """
        return {source: t.text for (k, source), t in self.targets.items() if k == kind}

    def ids(self, kind: str) -> dict[str, str]:
        """Lists the remembered rows of a kind.

        :param kind: ``person``.
        :return: Id as text by source.
        """
        return {
            source: str(t.row_id)
            for (k, source), t in self.targets.items()
            if k == kind and t.row_id is not None
        }


def load(db: Session, account_id: uuid.UUID) -> Remembered:
    """Reads the choices of a club.

    :param db: Database session.
    :param account_id: The club.
    :return: The choices.
    """
    return Remembered(
        {
            (row.kind, row.source): Target(
                row.target, row.person_id or row.value_id or row.instrument_id
            )
            for row in db.scalars(
                select(RegisterImportMatch).where(RegisterImportMatch.account_id == account_id)
            )
        }
    )


def remember(db: Session, account_id: uuid.UUID, choices: Mapping[tuple[str, str], Target]) -> None:
    """Stores the choices of an import, newer ones replace older ones.

    :param db: Database session; flushed, not committed.
    :param account_id: The club.
    :param choices: Target by kind and source.
    """
    known = {
        (row.kind, row.source): row
        for row in db.scalars(
            select(RegisterImportMatch).where(RegisterImportMatch.account_id == account_id)
        )
    }
    for (kind, name), target in choices.items():
        source = name[:MAX_SOURCE]
        row = known.get((kind, source))
        if row is None:
            row = RegisterImportMatch(account_id=account_id, kind=kind, source=source)
            db.add(row)
            known[kind, source] = row
        row.target = target.text
        row.person_id = target.row_id if kind == PERSON else None
        row.instrument_id = target.row_id if kind == INSTRUMENT else None
        row.value_id = target.row_id if kind not in (PERSON, INSTRUMENT) else None
    db.flush()
