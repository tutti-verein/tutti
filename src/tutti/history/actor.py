# SPDX-License-Identifier: AGPL-3.0-or-later
"""Who works in a database session, for the events written in it.

Separate from ``service`` so ``tutti.access`` can set the actor without an import cycle.
``anonymous_actor`` hides the actor while an event goes into the history of another group, so
that group never learns the name of a member it does not have.
"""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy.orm import Session

from tutti.models import User

# Key in ``Session.info``
ACTOR_KEY = "tutti.history.actor"


def set_actor(db: Session, user: User) -> None:
    """Remembers who works in this session, for every event written in it.

    :param db: Database session of the request.
    :param user: The logged-in user.
    """
    db.info[ACTOR_KEY] = (user.id, user.display_name)


@contextmanager
def anonymous_actor(db: Session) -> Iterator[None]:
    """Writes the events of the block without actor, then restores the actor of the session.

    For events written into the history of a group other than the one the user acts in (e.g. a
    member of a partner group confirms an item the primary group owns): ``actor_id`` and
    ``actor_name`` stay empty there. Events written by ``before_flush`` listeners read the actor
    at flush time, so flush inside the block when such events have to be anonymous too.

    :param db: Database session of the request.
    :return: A context manager without value.
    """
    saved = db.info.pop(ACTOR_KEY, None)
    try:
        yield
    finally:
        if saved is not None:
            db.info[ACTOR_KEY] = saved
