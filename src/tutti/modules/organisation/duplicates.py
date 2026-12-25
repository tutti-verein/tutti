# SPDX-License-Identifier: AGPL-3.0-or-later
"""Turns a duplicate the database refuses into the message a check before it would give.

A service checks first whether a day, a name or a link is taken already. It cannot see what
another request writes at the same moment (a double click, two planners); the unique constraint
catches that. With the group locked before looking (``tutti.change_seq.lock_groups``) nothing can
come in between; that also covers what no constraint knows, such as names that differ only in
upper and lower case, and entries that are skipped instead of refused.
"""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tutti.modules.organisation.service import PlanningError

# SQLSTATE of Postgres for a broken unique constraint
UNIQUE_VIOLATION = "23505"


@contextmanager
def refuse_duplicate(db: Session, refusal: PlanningError) -> Iterator[None]:
    """Writes what the block adds or changes, and refuses it when it exists already.

    The write runs in a savepoint, so the session stays usable after the refusal.

    :param db: Database session, the caller commits.
    :param refusal: What to raise for a duplicate.
    :return: Context manager around the change; it is flushed at the end.
    :raises PlanningError: ``refusal`` when a unique constraint is broken.
    """
    try:
        with db.begin_nested():
            yield
            db.flush()
    except IntegrityError as error:
        if getattr(error.orig, "sqlstate", None) != UNIQUE_VIOLATION:
            raise
        raise refusal from error
