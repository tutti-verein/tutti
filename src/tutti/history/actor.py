# SPDX-License-Identifier: AGPL-3.0-or-later
"""Who works in a database session, for the events written in it.

Separate from ``service`` so ``tutti.access`` can set the actor without an import cycle.
"""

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
