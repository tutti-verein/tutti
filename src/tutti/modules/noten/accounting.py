# SPDX-License-Identifier: AGPL-3.0-or-later
"""Bought score sets as a source of the bookkeeping (#697), see ``tutti.accounting_sources``.

A score set with a cost and a day of purchase becomes a proposal for an entry, its receipt the
receipt of that entry. The module knows nothing of the books.
"""

import uuid
from collections.abc import Collection, Iterable, Mapping
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from tutti.accounting_sources.kinds import AccountingSource, SourceFacts, SourceFile, Touch
from tutti.accounting_sources.rows import is_new, matters
from tutti.i18n import _l
from tutti.models import ScoreSet
from tutti.storage import receipt_key

SCORE_SET_SOURCE = "noten.score_set"
RELEVANT = (
    "group_id",
    "purchase_cost",
    "purchase_date",
    "purchase_shop",
    "invoice_number",
    "receipt_stored_name",
)


def _touched(session: Session, row: object) -> Iterable[Touch]:
    """Tells whether a flush changes the purchase of a score set.

    :param session: Session being flushed.
    :param row: The score set.
    :return: The score set or nothing.
    """
    assert isinstance(row, ScoreSet)
    if matters(session, row, RELEVANT) and not (is_new(row) and row.purchase_cost is None):
        yield Touch(row.group_id, row)


def _load(db: Session, ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, SourceFacts]:
    """Looks up what score sets cost.

    :param db: Database session.
    :param ids: Ids of score sets.
    :return: The facts by id.
    """
    return {
        each.id: SourceFacts(
            id=each.id,
            group_id=each.group_id,
            title=each.piece.title,
            path=f"/scores/{each.id}",
            amount=each.purchase_cost,
            occurred_on=each.purchase_date,
            counterparty=each.purchase_shop or "",
            reference=each.invoice_number or "",
            file=SourceFile(
                receipt_key(each.group_id, each.id, each.receipt_stored_name),
                each.receipt_filename or each.receipt_stored_name,
                each.receipt_content_type or "application/octet-stream",
            )
            if each.receipt_stored_name
            else None,
        )
        for each in db.scalars(
            select(ScoreSet)
            .where(ScoreSet.id.in_(ids))
            .options(selectinload(ScoreSet.piece))
            # Somebody else may have changed it since this session read it. The option stays with
            # the object then: a join would keep others from locking its row on a refresh
            .execution_options(populate_existing=True)
        )
    }


def _find(
    db: Session, group_ids: Collection[uuid.UUID], first: date, last: date
) -> Collection[uuid.UUID]:
    """Finds the score sets bought in a period.

    :param db: Database session.
    :param group_ids: Groups to look in.
    :param first: First day.
    :param last: Last day.
    :return: Their ids.
    """
    return db.scalars(
        select(ScoreSet.id).where(
            ScoreSet.group_id.in_(group_ids),
            ScoreSet.purchase_cost > 0,
            ScoreSet.purchase_date.between(first, last),
        )
    ).all()


SCORE_PURCHASES = AccountingSource(
    kind=SCORE_SET_SOURCE,
    topic="score_purchase",
    label=_l("Kauf von Noten"),
    permission="noten.schreiben",
    read_permission="noten.lesen",
    models=(ScoreSet,),
    touched=_touched,
    load=_load,
    find=_find,
)
