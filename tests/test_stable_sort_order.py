# SPDX-License-Identifier: AGPL-3.0-or-later
"""Lists sorted by ``created_at`` keep a fixed order when rows share one timestamp (#811)."""

import uuid
from datetime import UTC, date, datetime

import pytest
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_score_set, make_user
from tutti.access import load_group_context
from tutti.loans.service import group_loans
from tutti.models import ImportJob, Loan, RecipientKind, Role, ScoreSetComment
from tutti.modules.importer.service import claim_next, queue_positions


def test_rows_with_equal_timestamps_are_ordered_by_id(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Comments of one flush with an identical ``created_at`` come back ordered by their id.

    The clock is frozen so every row gets the same microsecond, as happens in a busy flush;
    without the ``id`` tie-breaker Postgres may return them in any order.
    """
    import tutti.models.base as base

    frozen = base.datetime.now(base.UTC)

    class FrozenClock(base.datetime):
        """A ``datetime`` whose ``now`` always answers the same instant."""

        @classmethod
        def now(cls, tz=None):  # noqa: ANN001, ANN206
            """Returns the frozen instant whatever the time zone.

            :param tz: Ignored time zone.
            :return: The instant taken before the clock was frozen.
            """
            return frozen

    monkeypatch.setattr(base, "datetime", FrozenClock)
    score_set = make_score_set(db_session, make_group(db_session))
    ids = [uuid.uuid4() for _ in range(8)]
    for number, comment_id in enumerate(reversed(ids)):
        score_set.comments.append(ScoreSetComment(id=comment_id, body=f"Note {number}"))
    db_session.commit()
    db_session.expire_all()

    assert {comment.created_at for comment in score_set.comments} == {frozen}
    assert [comment.id for comment in score_set.comments] == sorted(ids)


def test_importer_queue_order_is_deterministic_for_equal_timestamps(db_session: Session) -> None:
    """Jobs with one ``created_at`` are served and numbered by id, in the same order."""
    group = make_group(db_session)
    moment = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    ids = [uuid.uuid4() for _ in range(5)]
    for number, job_id in enumerate(reversed(ids)):
        db_session.add(
            ImportJob(
                id=job_id,
                group_id=group.id,
                filename=f"{number}.pdf",
                stored_name=f"{number}.pdf",
                sha256="0" * 64,
                size_bytes=1,
                page_count=1,
                created_at=moment,
            )
        )
    db_session.commit()

    positions = queue_positions(db_session, group.id)
    assert [job_id for job_id, _ in sorted(positions.items(), key=lambda p: p[1])] == sorted(ids)
    claimed = claim_next(db_session)
    assert claimed is not None
    assert claimed.id == sorted(ids)[0]


def test_returned_loans_over_two_pages_show_every_loan_once(db_session: Session) -> None:
    """Returned loans with an equal ``returned_on`` and ``created_at`` are never doubled or lost."""
    group = make_group(db_session)
    group.enabled_modules = [*group.enabled_modules, "inventar"]
    editor = make_user(db_session, "Vera Vorstand")
    add_member(db_session, group, editor, Role.EDITOR)
    moment = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    ids = {uuid.uuid4() for _ in range(7)}
    for loan_id in ids:
        db_session.add(
            Loan(
                id=loan_id,
                group_id=group.id,
                kind="inventar.item",
                object_id=uuid.uuid4(),
                recipient_kind=RecipientKind.TEXT,
                recipient_name="Paul Gast",
                issued_on=date(2025, 12, 1),
                returned_on=date(2026, 1, 1),
                created_at=moment,
            )
        )
    db_session.commit()
    ctx = load_group_context(group.slug, editor, db_session)

    first, total = group_loans(db_session, ctx, returned=True, limit=4, offset=0)
    second, _ = group_loans(db_session, ctx, returned=True, limit=4, offset=4)

    assert total == 7
    seen = [row.loan.id for row in [*first, *second]]
    assert len(seen) == 7
    assert set(seen) == ids
