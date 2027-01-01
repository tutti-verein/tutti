# SPDX-License-Identifier: AGPL-3.0-or-later
"""Writing and reading the history of objects.

Modules write events with ``record_event`` in the same session and transaction as the change, so
an event exists exactly when its change does. Who made the change comes from the session:
``set_actor`` puts the user there when the group context of a request is loaded, so services and
mapper events need no user parameter; the origin (web, app, assistant) comes from there too.
Events are only ever added; a mistake is answered with a new ``correction`` event carrying a
note. An event belongs to the group of the request that made
it; the history of an object reads that group only, except for objects of an account shared by
several groups (the card index), whose history passes ``group_ids`` to ``events_page``.
"""

import uuid
from collections.abc import Collection, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from enum import Enum
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import Connection, Text, func, literal, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.history.actor import ACTOR_KEY, ORIGIN_KEY
from tutti.history.anonymous import ANONYMOUS, DELETED_PERSON
from tutti.history.kinds import HistoryKind
from tutti.models import Group, ObjectEvent
from tutti.models.base import utc_now

# Key in ``Session.info``
SUSPENDED_KEY = "tutti.history.suspended"

# Detail of a loan event: the person of the card index a member was (``note_recipient``)
FORMER_PERSON = "recipient_register_person_id"

# Events per page in the API (the web part shows 5, views.WEB_PAGE_SIZE)
PAGE_SIZE = 25
# Sizes the API accepts where it takes a page size (the web part has its own, views.WEB_PAGE_SIZES)
PAGE_SIZES = (10, 25, 50, 100)


@dataclass(frozen=True)
class EventPage:
    """One page of the history of an object.

    :param events: Events of the page, newest first.
    :param total: Number of events matching the filter.
    :param page: Number of the page, from 1.
    :param pages: Number of pages, at least 1.
    """

    events: list[ObjectEvent]
    total: int
    page: int
    pages: int


def is_suspended(db: Session) -> bool:
    """Tells whether automatic events are switched off in this session.

    :param db: Database session.
    :return: ``True`` while ``suspended`` is active.
    """
    return bool(db.info.get(SUSPENDED_KEY))


@contextmanager
def suspended(db: Session) -> Iterator[None]:
    """Switches automatic events off, for the import of an account that brings its own history.

    :param db: Database session.
    :return: Context manager; events written by mapper events are skipped inside it.
    """
    before = db.info.get(SUSPENDED_KEY)
    db.info[SUSPENDED_KEY] = True
    try:
        yield
    finally:
        db.info[SUSPENDED_KEY] = before


def jsonable(value: Any) -> Any:
    """Turns a column value into something JSONB can hold.

    :param value: Value of a column.
    :return: Dates and times of day as ISO text, decimals and ids as text, enums as their
        value, lists and dicts item by item, everything else unchanged.
    """
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    if isinstance(value, Decimal | uuid.UUID):
        return str(value)
    if isinstance(value, list | tuple):
        return [jsonable(item) for item in value]
    if isinstance(value, dict):
        return {key: jsonable(item) for key, item in value.items()}
    return value


def record_event(
    db: Session,
    *,
    group_id: uuid.UUID,
    kind: str,
    object_id: uuid.UUID,
    event: str,
    data: dict[str, Any] | None = None,
    note: str | None = None,
) -> ObjectEvent:
    """Adds one event to the session; it is written with the change it tells about.

    May be called from a ``before_flush`` listener: the new row joins that flush.

    :param db: Database session, the caller commits.
    :param group_id: Group that owns the object.
    :param kind: Kind of the object, ``<module>.<object>``.
    :param object_id: Id of the object.
    :param event: What happened, see ``CORE_EVENTS`` and the events of the kind.
    :param data: Details, made JSON-compatible here.
    :param note: Free text, for corrections and notes of loans.
    :return: The new event.
    """
    actor_id, actor_name = db.info.get(ACTOR_KEY, (None, None))
    entry = ObjectEvent(
        id=uuid.uuid4(),
        group_id=group_id,
        kind=kind,
        object_id=object_id,
        event=event,
        occurred_at=utc_now(),
        actor_id=actor_id,
        actor_name=actor_name,
        origin=db.info.get(ORIGIN_KEY),
        data={key: jsonable(value) for key, value in (data or {}).items()},
        note=note,
    )
    db.add(entry)
    return entry


def history_kind_for(ctx: GroupContext, key: str, *, write: bool = False) -> HistoryKind:
    """Finds a kind with history among the modules the user may use and checks the permission.

    :param ctx: Group context of the request.
    :param key: Kind, ``<module>.<object>``.
    :param write: Check the permission to add a correction instead of the one to read.
    :return: The kind; it hides the values the reader may not see (``HistoryKind.for_reader``).
    :raises HTTPException: 404 when no usable module announces it, 403 without the permission.
    """
    from tutti.modules import usable_modules

    for module in usable_modules(ctx):
        for kind in module.history_kinds:
            if kind.key == key:
                permission = kind.write_permission if write else kind.read_permission
                if not ctx.can(permission):
                    raise HTTPException(status.HTTP_403_FORBIDDEN)
                return kind.for_reader(ctx.can)
    raise HTTPException(status.HTTP_404_NOT_FOUND)


def events_page(
    db: Session,
    group_id: uuid.UUID,
    kind: str,
    object_id: uuid.UUID,
    *,
    event: str | None = None,
    page: int = 1,
    page_size: int = PAGE_SIZE,
    group_ids: Collection[uuid.UUID] | None = None,
) -> EventPage:
    """Reads one page of the history of an object, newest first.

    :param db: Database session.
    :param group_id: Group of the request; events of other groups are never read.
    :param kind: Kind of the object.
    :param object_id: Id of the object.
    :param event: Only this event, ``None`` for all.
    :param page: Page from 1; pages beyond the last show the last.
    :param page_size: Events per page.
    :param group_ids: Groups whose events are read instead of ``group_id`` alone, for objects that
        belong to an account and not to one group (the card index). The caller passes only
        groups of the one account that owns the object.
    :return: The page.
    """
    conditions = [
        ObjectEvent.group_id.in_(group_ids) if group_ids else ObjectEvent.group_id == group_id,
        ObjectEvent.kind == kind,
        ObjectEvent.object_id == object_id,
    ]
    if event:
        conditions.append(ObjectEvent.event == event)
    total = db.scalar(select(func.count()).select_from(ObjectEvent).where(*conditions)) or 0
    pages = max(1, -(-total // page_size))
    page = min(max(1, page), pages)
    events = db.scalars(
        select(ObjectEvent)
        .where(*conditions)
        .order_by(ObjectEvent.occurred_at.desc(), ObjectEvent.seq.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return EventPage(list(events), total, page, pages)


def add_correction(
    db: Session, ctx: GroupContext, kind: HistoryKind, object_id: uuid.UUID, note: str
) -> ObjectEvent:
    """Adds a correction to the history of an object; earlier events stay as they are.

    :param db: Database session, the caller commits.
    :param ctx: Group context; the caller checked that the object belongs to the group.
    :param kind: Kind of the object, already checked with ``history_kind_for(..., write=True)``.
    :param object_id: Id of the object.
    :param note: Text of the correction, not empty.
    :return: The new event.
    """
    return record_event(
        db,
        group_id=ctx.group.id,
        kind=kind.key,
        object_id=object_id,
        event="correction",
        note=note,
    )


def anonymise_recipients(
    connection: Connection, kind: str, object_ids: Collection[uuid.UUID]
) -> None:
    """Removes the names of recipients without an account from the history of some objects.

    Called when the objects are deleted or retired. The events stay, name, contact and the note of
    loans to free-text recipients go, because a note may name the person too; the condition
    stays, it describes the object. Who entered an event stays for good.

    :param connection: Connection of the transaction (also usable during a flush).
    :param kind: Kind of the objects.
    :param object_ids: Their ids.
    """
    table = ObjectEvent.__table__
    connection.execute(
        update(table)
        .where(
            table.c.kind == kind,
            table.c.object_id.in_(list(object_ids)),
            table.c.data["recipient_kind"].astext.in_(("text", "register")),
        )
        .values(
            data=table.c.data.op("||")(
                literal({"recipient_name": ANONYMOUS, "recipient_contact": None}, JSONB)
            ),
            note=None,
        )
    )


def note_recipient(
    connection: Connection, kind: str, object_id: uuid.UUID, people: Mapping[uuid.UUID, uuid.UUID]
) -> None:
    """Notes on the events of loans which person of the card index had the object.

    Called when the object is deleted and its loans go with it: the names of members stay in the
    history, and only these events could still tell whose they are (#1152).

    :param connection: Connection of the transaction (also usable during a flush).
    :param kind: Kind of the object.
    :param object_id: Its id.
    :param people: The person by the id of the loan.
    """
    table = ObjectEvent.__table__
    for loan_id, person_id in people.items():
        connection.execute(
            update(table)
            .where(
                table.c.kind == kind,
                table.c.object_id == object_id,
                table.c.data["loan_id"].astext == str(loan_id),
                table.c.data.has_key("recipient_name"),
            )
            .values(data=table.c.data.op("||")(literal({FORMER_PERSON: str(person_id)}, JSONB)))
        )


def forget_former_recipient(
    db: Session, account_id: uuid.UUID, kinds: Collection[str], person_id: uuid.UUID
) -> None:
    """Removes the name of a person from the events of objects that are gone (``note_recipient``).

    :param db: Database session; flushed, not committed.
    :param account_id: The club; only the history of its groups is touched.
    :param kinds: Kinds of the objects.
    :param person_id: The person of the card index.
    """
    data = ObjectEvent.data
    db.execute(
        update(ObjectEvent)
        .where(
            ObjectEvent.group_id.in_(select(Group.id).where(Group.account_id == account_id)),
            ObjectEvent.kind.in_(list(kinds)),
            data[FORMER_PERSON].astext == str(person_id),
        )
        .values(
            data=data.op("-", return_type=JSONB)(literal(FORMER_PERSON, Text)).op("||")(
                literal({"recipient_name": DELETED_PERSON, "recipient_contact": None}, JSONB)
            )
        )
        .execution_options(synchronize_session=False)
    )


def forget_recipient(db: Session, loans: Mapping[uuid.UUID, uuid.UUID]) -> None:
    """Removes the name and the contact of a recipient from the events of some loans (#1152).

    Called when the data of the recipient are erased. Everything else stays: the event, its note,
    the dates and who entered it.

    :param db: Database session; flushed, not committed.
    :param loans: The object of each loan by the id of the loan.
    """
    if not loans:
        return
    data = ObjectEvent.data
    db.execute(
        update(ObjectEvent)
        .where(
            ObjectEvent.object_id.in_(set(loans.values())),
            data["loan_id"].astext.in_([str(loan_id) for loan_id in loans]),
            # A partner group's event about a shared object never named the recipient
            data.has_key("recipient_name"),
        )
        .values(
            data=data.op("||")(
                literal({"recipient_name": DELETED_PERSON, "recipient_contact": None}, JSONB)
            )
        )
        .execution_options(synchronize_session=False)
    )
