# SPDX-License-Identifier: AGPL-3.0-or-later
"""Lending score sets: the kind the module announces to the loans of the core (#223).

Only whole score sets are lent, the paper copies; which parts are missing goes into the note. A
loan changes what the app shows offline about a score set, so every new or changed loan of a score
set gives it the next change number (``sync.events.mark_changed``). The group keeps one text of
loan terms for all score sets (#419, scope ``noten``), changed by those who write in the module.
The issue of several score sets at once (#435) finds them by archive number or title
(``find_score_sets``).
"""

import uuid
from collections.abc import Collection

from sqlalchemy import event, select
from sqlalchemy.orm import Session, selectinload

from tutti.i18n import _l, lazy_pgettext
from tutti.loans.kinds import LoanKind, LoanObject, TermsScope
from tutti.models import Loan, ScoreSet
from tutti.modules.noten.access import WRITE
from tutti.modules.noten.catalog.service import (
    SCORE_SET_KIND,
    ScoreFilters,
    lock_score_set,
    search_score_sets,
)
from tutti.modules.noten.sync.events import mark_changed

# Permission to lend score sets and to see who has them
LEND = "noten.ausleihen"
# The one scope of loan terms for score sets (#419); those who write in the module keep its text
TERMS_SCOPE = TermsScope("noten", _l("Noten"), WRITE)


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


def find_score_sets(
    db: Session, group_id: uuid.UUID, text: str, limit: int
) -> dict[uuid.UUID, LoanObject]:
    """Finds score sets of a group by archive number or title, to add them to an issue (#435).

    :param db: Database session.
    :param group_id: The lending group; score sets of other groups are never found.
    :param text: Typed text: the start of an archive number or words of the title.
    :param limit: Most results.
    :return: Label and path by id, archive numbers first, then the best title matches.
    """
    by_number = db.scalars(
        select(ScoreSet.id)
        .where(
            ScoreSet.group_id == group_id,
            ScoreSet.archive_number.istartswith(text, autoescape=True),
        )
        .order_by(ScoreSet.archive_number)
        .limit(limit)
    ).all()
    by_title, _total = search_score_sets(db, group_id, ScoreFilters(query=text, per_page=limit))
    ids = list(dict.fromkeys([*by_number, *(score_set.id for score_set in by_title)]))[:limit]
    shown = describe_score_sets(db, group_id, ids)
    return {object_id: shown[object_id] for object_id in ids if object_id in shown}


LOAN_KIND = LoanKind(
    key=SCORE_SET_KIND,
    label=_l("Notensatz"),
    plural=_l("Notensätze"),
    # Members see the names of their own score sets with the right to read the scores (#424)
    own_permission="noten.lesen",
    permission=LEND,
    describe=describe_score_sets,
    status_note=_l("Ein ausgeliehener Notensatz bleibt im Archiv und ist in Listen markiert."),
    note_placeholder=_l("z. B. Tenorhorn 2 fehlt"),
    terms_scopes=(TERMS_SCOPE,),
    search=find_score_sets,
    lock=lock_score_set,
    # Whole phrases, so English can write "Lend score set" (#580)
    issue_title=_l("Notensatz ausleihen"),
    issue_title_plural=_l("Notensätze ausleihen"),
    label_in_text=lazy_pgettext("in a sentence", "Notensatz"),
    plural_in_text=lazy_pgettext("in a sentence", "Notensätze"),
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
