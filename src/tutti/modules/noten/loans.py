# SPDX-License-Identifier: AGPL-3.0-or-later
"""Lending score sets: the kind the module announces to the loans of the core (#223).

Only whole score sets are lent, the paper copies; which parts are missing goes into the note. A
loan changes what the app shows offline about a score set, so every new or changed loan of a score
set gives it the next change number (``sync.events.mark_changed``).
"""

import uuid
from collections.abc import Collection

from sqlalchemy import event, select
from sqlalchemy.orm import Session, selectinload

from tutti.loans.kinds import LoanKind, LoanObject
from tutti.models import Loan, ScoreSet
from tutti.modules.noten.catalog.service import SCORE_SET_KIND
from tutti.modules.noten.sync.events import mark_changed

# Permission to lend score sets and to see who has them
LEND = "noten.ausleihen"


def describe_score_sets(
    db: Session, group_id: uuid.UUID, ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, LoanObject]:
    """Names score sets of a group for the list of loans.

    :param db: Database session.
    :param group_id: The group; score sets of other groups are left out.
    :param ids: Ids of the score sets.
    :return: Label and path by id.
    """
    score_sets = db.scalars(
        select(ScoreSet)
        .where(ScoreSet.group_id == group_id, ScoreSet.id.in_(list(ids)))
        .options(selectinload(ScoreSet.piece))
    )
    return {
        score_set.id: LoanObject(
            label=" ".join(
                part for part in (score_set.archive_number, score_set.piece.title) if part
            ),
            path=f"/scores/{score_set.id}",
        )
        for score_set in score_sets
    }


LOAN_KIND = LoanKind(
    key=SCORE_SET_KIND,
    label="Notensatz",
    permission=LEND,
    describe=describe_score_sets,
    status_note="Ein ausgeliehener Notensatz bleibt im Archiv und ist in Listen markiert.",
    note_placeholder="z. B. Tenorhorn 2 fehlt",
)


@event.listens_for(Loan, "after_insert")
@event.listens_for(Loan, "after_update")
def loan_changes_score_set(mapper, connection, target: Loan) -> None:  # noqa: ANN001
    """Numbers the score set of a new or changed loan for the offline sync.

    :param mapper: Mapper of ``Loan``.
    :param connection: Connection of the flush.
    :param target: The loan.
    """
    if target.kind == SCORE_SET_KIND:
        mark_changed(connection, ScoreSet, target.object_id)
