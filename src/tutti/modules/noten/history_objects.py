# SPDX-License-Identifier: AGPL-3.0-or-later
"""Names and pages of score sets for the change log of the group (#1458)."""

import uuid
from collections.abc import Collection

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.history.found import FoundObjects, found_rows
from tutti.history.kinds import HistoryKind
from tutti.models import Piece, ScoreSet


def find_score_sets(
    db: Session, ctx: GroupContext, kind: HistoryKind, ids: Collection[uuid.UUID]
) -> FoundObjects:
    """Finds score sets of the group.

    :param db: Database session.
    :param ctx: Group context.
    :param kind: The kind.
    :param ids: Their ids.
    :return: The score sets by id, named by archive number and title.
    """
    query = (
        select(ScoreSet.id, ScoreSet.archive_number, Piece.title)
        .join(Piece, Piece.id == ScoreSet.piece_id)
        .where(ScoreSet.group_id == ctx.group.id, ScoreSet.id.in_(ids))
    )
    return found_rows(db, query, "/scores/{}")
