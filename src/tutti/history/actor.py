# SPDX-License-Identifier: AGPL-3.0-or-later
"""Who works in a database session and from where, for the events written in it.

Separate from ``service`` so ``tutti.access`` can set the actor without an import cycle.
``anonymous_actor`` hides the actor while an event goes into the history of another group, so
that group never learns the name of a member it does not have. The origin (#1458) belongs to the
request and not to the member: ``get_db`` notes it for every session of a request, so a change
through a public link has one as well. Sessions of the worker and the nightly jobs have none.
"""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import Request
from sqlalchemy.orm import Session

from tutti.models import Group, User
from tutti.models.history import EventOrigin

# Keys in ``Session.info``
ACTOR_KEY = "tutti.history.actor"
ORIGIN_KEY = "tutti.history.origin"
GROUP_KEY = "tutti.history.group"

API_PREFIX = "/api/"


def note_origin(db: Session, request: Request) -> None:
    """Remembers where the changes of this session come from.

    The MCP server calls the API inside its own process and marks its app
    (``app.state.for_assistant``). Nothing in a request can claim an origin.

    :param db: Database session of the request.
    :param request: The request.
    """
    if getattr(request.app.state, "for_assistant", False):
        origin = EventOrigin.ASSISTANT
    elif request.url.path.startswith(API_PREFIX):
        origin = EventOrigin.APP
    else:
        origin = EventOrigin.WEB
    db.info[ORIGIN_KEY] = origin


def set_actor(db: Session, user: User, group: Group | None = None) -> None:
    """Remembers who works in this session, for every event written in it.

    :param db: Database session of the request.
    :param user: The logged-in user.
    :param group: The group they work in; changes of what belongs to the whole club stand in its
        log.
    """
    db.info[ACTOR_KEY] = (user.id, user.display_name)
    if group is not None:
        db.info[GROUP_KEY] = group.id


def origin_of(db: Session) -> EventOrigin | None:
    """Tells where the changes of this session come from.

    :param db: Database session.
    :return: The origin, ``None`` for a job.
    """
    return db.info.get(ORIGIN_KEY)


def group_of_session(db: Session) -> uuid.UUID | None:
    """Tells in which group the changes of this session are made.

    :param db: Database session.
    :return: Id of the group, ``None`` for a job or a page of the whole account.
    """
    return db.info.get(GROUP_KEY)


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
