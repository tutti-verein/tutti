# SPDX-License-Identifier: AGPL-3.0-or-later
"""Hands purchases to the bookkeeping when the transaction that saves them commits (#697).

Listening to the session instead of calling the bookkeeping from every route covers pages, API,
imports and assistants alike. While a flush runs, the changed sources are only noted. Right before
the commit the books of their club are locked and the bookkeeping gets the facts as they are then.
That lock is the last one of the transaction, whatever order the module took its own in: nobody
who holds the books waits for a score set, an item or a group, so the two never block each other.

Two rules decide what an error does. A receipt whose file goes is saved first, and if that fails,
nothing is deleted (``AccountingTarget.keep``). The proposal itself never stands in the way of
saving a score set or an item: an error is logged and the purchase saved all the same, the
treasurer brings its proposal up to date with "Käufe nachholen".

Like the counters of the quotas this relies on rows written through the session, bulk statements
bypass it. Registered by importing the module (``tutti.main``).
"""

import logging
import uuid
from collections.abc import Collection

from sqlalchemy import event, select
from sqlalchemy.orm import Session, SessionTransaction

from tutti.accounting_sources.kinds import AccountingSource, AccountingTarget
from tutti.accounting_sources.service import all_sources, bookkeeping
from tutti.db import settings_of
from tutti.history.service import is_suspended
from tutti.models import Group

logger = logging.getLogger(__name__)

# Keys of ``Session.info``: the noted sources by kind, the clubs whose books they concern and
# whether the bookkeeping is at work
NOTED = "tutti.accounting_sources"
CLUBS = "tutti.accounting_sources.clubs"
BUSY = "tutti.accounting_sources.busy"


def _source_id(source: object) -> uuid.UUID:
    """Reads the id of a noted source, after the flush.

    :param source: The id or the object.
    :return: Its id.
    """
    return source if isinstance(source, uuid.UUID) else source.id  # type: ignore[attr-defined]


@event.listens_for(Session, "before_flush")
def note_sources(session: Session, flush_context: object, instances: object) -> None:
    """Notes the sources a flush changes when their club keeps books.

    :param session: Session being flushed.
    :param flush_context: Unused.
    :param instances: Unused.
    """
    # An imported account brings the proposals of its purchases along (#706)
    if session.info.get(BUSY) or is_suspended(session):
        return
    sources = all_sources()
    models = tuple({model for source in sources for model in source.models})
    rows = [
        row
        for rows in (session.new, session.dirty, session.deleted)
        for row in rows
        if isinstance(row, models)
    ]
    found = [
        (source, touch)
        for row in rows
        for source in sources
        if isinstance(row, source.models)
        for touch in source.touched(session, row)
    ]
    books = bookkeeping()
    if not found or books is None:
        return
    # On the connection: the session is in the middle of a flush
    books_of = dict(
        session.connection()
        .execute(
            select(Group.id, Group.books_id).where(
                Group.id.in_({touch.group_id for _source, touch in found})
            )
        )
        .tuples()
        .all()
    )
    # A source that names its books itself does not depend on those of its group
    wanted = [touch.books_id or books_of.get(touch.group_id) for _source, touch in found]
    kept = set(books[1].keeping(session, {each for each in wanted if each is not None}))
    session.info.setdefault(CLUBS, set()).update(kept)
    noted = session.info.setdefault(NOTED, {})
    for (source, touch), books_id in zip(found, wanted, strict=True):
        if books_id in kept:
            noted.setdefault(source.kind, []).append(touch.source)


@event.listens_for(Session, "before_commit")
def hand_over(session: Session) -> None:
    """Gives the bookkeeping what the transaction changed.

    :param session: Session about to commit; the end of a savepoint is not the end of the change.
    """
    if session.info.get(BUSY) or session.in_nested_transaction():
        return
    # What was not flushed yet would be only after this listener
    session.flush()
    noted, clubs = session.info.pop(NOTED, None), session.info.pop(CLUBS, set())
    books = bookkeeping()
    if not noted or books is None:
        return
    session.info[BUSY] = True
    try:
        books[1].lock(session, clubs)
        for source in all_sources():
            ids = {_source_id(each) for each in noted.get(source.kind, ())}
            if ids:
                _hand_over(session, books[1], source, ids)
    finally:
        session.info[BUSY] = False


def _hand_over(
    session: Session, target: AccountingTarget, source: AccountingSource, ids: Collection[uuid.UUID]
) -> None:
    """Saves the receipts of some sources and brings their proposals up to date.

    :param session: Database session.
    :param target: The bookkeeping.
    :param source: Kind of the sources.
    :param ids: Their ids.
    :raises Exception: When a receipt of the books cannot be saved.
    """
    settings, facts = settings_of(session), source.load(session, ids)
    target.keep(session, settings, source, ids, facts)
    session.flush()
    try:
        with session.begin_nested():
            failed = target.sync(session, settings, source, ids, facts)
    except Exception:  # noqa: BLE001  (saving a purchase never fails because of the books)
        logger.exception("No proposals for %s source(s) of kind %s", len(ids), source.kind)
        return
    if failed:
        logger.error("%s of %s source(s) of kind %s failed", failed, len(ids), source.kind)


@event.listens_for(Session, "after_transaction_end")
def forget_sources(session: Session, transaction: SessionTransaction) -> None:
    """Drops what was noted when a transaction ends, also after a rollback.

    :param session: The session.
    :param transaction: The transaction that ended.
    """
    if transaction.parent is None:
        drop_noted(session)


def drop_noted(session: Session) -> None:
    """Forgets the sources noted so far, so the commit hands none of them to the bookkeeping.

    For demo data beside the books of a real club (#1142).

    :param session: The session.
    """
    session.info.pop(NOTED, None)
    session.info.pop(CLUBS, None)
