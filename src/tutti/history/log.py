# SPDX-License-Identifier: AGPL-3.0-or-later
"""The change log of a group: the events of all its modules in one list, newest first (#1458).

The page in the administration, the API and the MCP server read it here. Three rules hold:

- An entry appears only to whoever may read the history of its object. The kinds the reader may
  read are part of the query, so the number of hits and the choices of the filters never tell of
  the others, and a filter for something hidden answers like one for something unknown.
- An entry shows what the history of its object shows: the same hidden values
  (``HistoryKind.for_reader``), the same names of people (``FoundObject.kind``) and no recipient
  without the permission to lend.
- Everything about the objects is looked up for a whole page, a few queries for each kind on it.

Objects of the whole club (``HistoryKind.of_account``: the card index, the books) have their
events with the group a change was made in, so the log of a group holds the changes made there.

The core adds its own kinds (``core_kinds``). The log of the roles is a table of its own; while the
reader may see it, the query reads both tables as one.
"""

import uuid
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import Any

from sqlalchemy import ColumnElement, exists, false, func, inspect, select, union_all
from sqlalchemy.orm import Session, aliased

from tutti.access import GroupContext
from tutti.clock import end_of_day
from tutti.display_text import shown
from tutti.history.core_kinds import CORE_SOURCE, ROLE_KIND, LogSource, core_kinds, role_events
from tutti.history.found import FoundObject
from tutti.history.kinds import LOAN_EVENTS, HistoryKind
from tutti.i18n import N_, _
from tutti.models import ObjectEvent, User
from tutti.models.history import EventOrigin

# Values of the filter by person besides the id of a user
NOBODY = "none"
FORMER_PREFIX = "name:"
# Value of the filter by origin for entries that hold none
NO_ORIGIN = "none"

ORIGIN_LABELS: dict[EventOrigin, str] = {
    EventOrigin.WEB: N_("Web"),
    EventOrigin.APP: N_("App"),
    EventOrigin.ASSISTANT: N_("Assistent"),
}
# A day beyond would leave the calendar when it is turned into a moment
FIRST_DAY = date(1900, 1, 1)
LAST_DAY = date(9998, 12, 31)
# Events that may name an object that is gone, the best source first. Settings only ever change and
# their row goes with the last value, so ``updated`` counts for them (``history/recorded.py``)
NAMING_EVENTS = ("deleted", "created", "updated")


@dataclass(frozen=True)
class LogFilter:
    """What of the log is wanted; empty text and ``None`` stand for everything.

    :param starts_on: First local day.
    :param ends_on: Last local day.
    :param person: Id of a user, ``name:<name>`` for somebody whose account is gone, or ``none``
        for entries without a person.
    :param module: Key of a module.
    :param kind: Key of a kind of object.
    :param event: Stored event.
    :param origin: ``web``, ``app`` or ``assistant``, ``none`` for entries without one.
    """

    starts_on: date | None = None
    ends_on: date | None = None
    person: str = ""
    module: str = ""
    kind: str = ""
    event: str = ""
    origin: str = ""

    def is_set(self) -> bool:
        """Tells whether anything is filtered.

        :return: ``True`` with at least one filter.
        """
        return self != LogFilter()


@dataclass(frozen=True)
class LogEntry:
    """One entry of the log.

    :param event: The stored event.
    :param module: The module of its object, or the core.
    :param kind: The kind of its object as the reader may see it.
    :param target: The object with its name; without a page when it is gone.
    :param exists: Whether the object still exists for the group.
    """

    event: ObjectEvent
    module: LogSource
    kind: HistoryKind
    target: FoundObject
    exists: bool


@dataclass(frozen=True)
class LogPage:
    """One page of the log.

    :param entries: Its entries, newest first.
    :param total: Number of all matching entries the reader may see.
    """

    entries: list[LogEntry]
    total: int


@dataclass(frozen=True)
class LogChoices:
    """What the filters offer, stored value to label.

    :param modules: Modules with a readable history.
    :param kinds: Kinds of objects by module, those of the chosen module first in the page.
    :param events: Events of the readable kinds.
    :param people: Who made one of the entries the reader may see.
    :param origins: Origins.
    """

    modules: dict[str, str] = field(default_factory=dict)
    kinds: dict[str, dict[str, str]] = field(default_factory=dict)
    events: dict[str, str] = field(default_factory=dict)
    people: dict[str, str] = field(default_factory=dict)
    origins: dict[str, str] = field(default_factory=dict)


type ReadableKinds = dict[str, tuple[LogSource, HistoryKind]]


def readable_kinds(ctx: GroupContext) -> ReadableKinds:
    """Lists the kinds whose history the reader may read.

    :param ctx: Group context of the request.
    :return: Module and kind by the key of the kind, the core first, then the order of the
        registry.
    """
    from tutti.modules import usable_modules

    core: ReadableKinds = {kind.key: (CORE_SOURCE, kind) for kind in core_kinds(ctx)}
    return core | {
        kind.key: (module, kind.for_reader(ctx.can))
        for module in usable_modules(ctx)
        for kind in module.history_kinds
        if ctx.can(kind.read_permission)
    }


def _events_of(ctx: GroupContext, kinds: ReadableKinds) -> Any:
    """Gives the table to query for the events of some kinds.

    :param ctx: Group context.
    :param kinds: The kinds.
    :return: ``ObjectEvent``, with the role log as an alias of both that has the same columns.
    """
    if ROLE_KIND not in kinds:
        return ObjectEvent
    columns = [column.label(column.key) for column in ObjectEvent.__table__.columns]
    of_objects = select(*columns).where(ObjectEvent.group_id == ctx.group.id)
    return aliased(ObjectEvent, union_all(of_objects, role_events(ctx.group.id)).subquery())


def log_page(
    db: Session, ctx: GroupContext, wanted: LogFilter, *, offset: int, limit: int
) -> LogPage:
    """Reads one page of the log of a group.

    :param db: Database session.
    :param ctx: Group context of the request; the caller checked ``permissions.LOG_READ``.
    :param wanted: The filters.
    :param offset: Number of entries to skip.
    :param limit: Number of entries to read.
    :return: The page.
    """
    kinds = readable_kinds(ctx)
    table = _events_of(ctx, _narrowed(kinds, wanted))
    conditions = _conditions(ctx, table, kinds, wanted)
    total = db.scalar(select(func.count()).select_from(table).where(*conditions)) or 0
    keys = [column.key for column in inspect(ObjectEvent).column_attrs]
    rows = db.execute(
        select(*(getattr(table, key) for key in keys))
        .where(*conditions)
        .order_by(table.occurred_at.desc(), table.seq.desc(), table.id)
        .offset(offset)
        .limit(limit)
    )
    # Never added to the session: an entry of the role log is no row of the history
    events = [ObjectEvent(**dict(zip(keys, row, strict=True))) for row in rows]
    return LogPage(_with_objects(db, ctx, kinds, events), total)


def log_choices(db: Session, ctx: GroupContext, wanted: LogFilter) -> LogChoices:
    """Lists what the filters offer to the reader.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param wanted: The filters in use: kinds follow the module, events the module and the kind.
    :return: The choices.
    """
    kinds = readable_kinds(ctx)
    modules: dict[str, str] = {}
    by_module: dict[str, dict[str, str]] = defaultdict(dict)
    for key, (module, kind) in kinds.items():
        modules[module.key] = shown(module.label)
        by_module[module.key][key] = shown(kind.label)
    if wanted.module in modules:
        by_module = defaultdict(dict, {wanted.module: by_module[wanted.module]})
    return LogChoices(
        modules=modules,
        kinds=dict(by_module),
        events=_event_choices(_narrowed(kinds, wanted)),
        people=_people_choices(db, ctx, kinds),
        origins={
            **{origin.value: _(label) for origin, label in ORIGIN_LABELS.items()},
            NO_ORIGIN: _("Ohne Angabe"),
        },
    )


def origin_label(origin: EventOrigin | None) -> str:
    """Names where a change was made.

    :param origin: The origin.
    :return: Its name, empty without one.
    """
    return _(ORIGIN_LABELS[origin]) if origin is not None else ""


def nobody_label(event: ObjectEvent) -> str:
    """Describes who made a change that names no person.

    That is a nightly job or somebody the group does not know: a member of another group or a
    visitor with a public link (``history.actor.anonymous_actor``). Only the second comes from a
    request and has an origin. Entries from before #1458 never have one, so an entry without an
    origin does not claim to be automatic.

    :param event: An event without the name of a person.
    :return: The description.
    """
    if event.origin is None:
        return _("ohne Angabe einer Person")
    return _("andere Gruppe oder öffentlicher Link")


def _narrowed(kinds: ReadableKinds, wanted: LogFilter) -> ReadableKinds:
    """Takes the kinds of the filters by module and kind.

    :param kinds: The readable kinds.
    :param wanted: The filters.
    :return: What is left, nothing for a module or kind that is unknown or not readable.
    """
    return {
        key: (module, kind)
        for key, (module, kind) in kinds.items()
        if wanted.module in ("", module.key) and wanted.kind in ("", key)
    }


def _conditions(
    ctx: GroupContext, table: Any, kinds: ReadableKinds, wanted: LogFilter
) -> list[ColumnElement[bool]]:
    """Builds the conditions of the query.

    :param ctx: Group context.
    :param table: The queried table (``_events_of``).
    :param kinds: The readable kinds.
    :param wanted: The filters.
    :return: Conditions on its columns.
    """
    narrowed = _narrowed(kinds, wanted)
    if not narrowed:
        return [false()]
    conditions = [table.group_id == ctx.group.id, table.kind.in_(list(narrowed))]
    if wanted.starts_on is not None:
        first = datetime.combine(_known_day(wanted.starts_on), time.min).astimezone()
        conditions.append(table.occurred_at >= first)
    if wanted.ends_on is not None:
        conditions.append(table.occurred_at <= end_of_day(_known_day(wanted.ends_on)))
    if wanted.event:
        conditions.append(table.event == wanted.event)
    if wanted.person:
        conditions.append(_of_person(table, wanted.person))
    if wanted.origin == NO_ORIGIN:
        conditions.append(table.origin.is_(None))
    elif wanted.origin:
        known = wanted.origin in list(EventOrigin)
        conditions.append(table.origin == wanted.origin if known else false())
    return conditions


def _known_day(day: date) -> date:
    """Keeps a day within the years a time zone can be applied to.

    :param day: Day of a filter, may be any the calendar knows.
    :return: The day, else the first or last one that works; no entry lies beyond them.
    """
    return min(max(day, FIRST_DAY), LAST_DAY)


def _of_person(table: Any, person: str) -> ColumnElement[bool]:
    """Builds the condition of the filter by person.

    :param table: The queried table.
    :param person: Value of ``LogFilter.person``, not empty.
    :return: The condition; nothing matches an unknown form.
    """
    if person == NOBODY:
        return table.actor_id.is_(None) & table.actor_name.is_(None)
    if person.startswith(FORMER_PREFIX):
        name = person.removeprefix(FORMER_PREFIX)
        return table.actor_id.is_(None) & (table.actor_name == name)
    try:
        return table.actor_id == uuid.UUID(person)
    except ValueError:
        return false()


def _event_choices(kinds: ReadableKinds) -> dict[str, str]:
    """Names the events of some kinds.

    :param kinds: The kinds.
    :return: Stored event to its name; the modules may name one differently, then all names.
    """
    from tutti.modules import MODULES

    lent = {loan_kind.key for module in MODULES for loan_kind in module.loan_kinds}
    labels: dict[str, dict[str, None]] = {}
    for _module, kind in kinds.values():
        for event, label in kind.all_events().items():
            if event not in LOAN_EVENTS or event in kind.events or kind.key in lent:
                labels.setdefault(event, {})[label] = None
    named = {event: " / ".join(names) for event, names in labels.items()}
    return dict(sorted(named.items(), key=lambda item: item[1].casefold()))


def _people_choices(db: Session, ctx: GroupContext, kinds: ReadableKinds) -> dict[str, str]:
    """Names who made one of the entries the reader may see.

    :param db: Database session.
    :param ctx: Group context.
    :param kinds: The readable kinds.
    :return: Value of the filter to the name now, for an account that is gone the name then;
        entries without a person last.
    """
    if not kinds:
        return {}
    table = _events_of(ctx, kinds)
    visible = (table.group_id == ctx.group.id, table.kind.in_(list(kinds)))
    # One look into the index for each user, not a walk through the whole history
    users = db.execute(
        select(User.id, User.display_name).where(
            exists().where(*visible, table.actor_id == User.id)
        )
    ).tuples()
    former = db.scalars(
        select(table.actor_name).where(*visible, table.actor_id.is_(None)).distinct()
    ).all()
    people = {str(user_id): name for user_id, name in users}
    people |= {f"{FORMER_PREFIX}{name}": name for name in former if name}
    people = dict(sorted(people.items(), key=lambda item: item[1].casefold()))
    if None in former:
        people[NOBODY] = _("Ohne Person (automatisch, andere Gruppe, öffentlicher Link)")
    return people


def _with_objects(
    db: Session, ctx: GroupContext, kinds: ReadableKinds, events: Sequence[ObjectEvent]
) -> list[LogEntry]:
    """Looks up the objects of the events of a page.

    :param db: Database session.
    :param ctx: Group context.
    :param kinds: The readable kinds, each event is of one of them.
    :param events: The events.
    :return: The entries in the same order.
    """
    wanted: dict[str, set[uuid.UUID]] = defaultdict(set)
    for event in events:
        wanted[event.kind].add(event.object_id)
    found: dict[str, Mapping[uuid.UUID, FoundObject]] = {}
    for key, ids in wanted.items():
        kind = kinds[key][1]
        found[key] = kind.find_objects(db, ctx, kind, ids) if kind.find_objects else {}
    gone = {
        (key, object_id)
        for key, ids in wanted.items()
        for object_id in ids
        if object_id not in found[key]
    }
    names = _former_names(db, ctx, kinds, gone)
    entries = []
    for event in events:
        module, kind = kinds[event.kind]
        target = found[event.kind].get(event.object_id)
        entries.append(
            LogEntry(
                event=event,
                module=module,
                kind=(target.kind if target is not None else None) or kind,
                target=target or FoundObject(names.get((event.kind, event.object_id), "")),
                exists=target is not None,
            )
        )
    return entries


def _former_names(
    db: Session,
    ctx: GroupContext,
    kinds: ReadableKinds,
    gone: set[tuple[str, uuid.UUID]],
) -> dict[tuple[str, uuid.UUID], str]:
    """Names objects that are gone after their own events.

    :param db: Database session.
    :param ctx: Group context.
    :param kinds: The readable kinds.
    :param gone: Kind and id of the objects.
    :return: The names, only of objects whose history knows one.
    """
    if not gone:
        return {}
    rows = db.execute(
        select(ObjectEvent.kind, ObjectEvent.object_id, ObjectEvent.event, ObjectEvent.data)
        .where(
            ObjectEvent.group_id == ctx.group.id,
            ObjectEvent.kind.in_({key for key, _id in gone}),
            ObjectEvent.object_id.in_({object_id for _key, object_id in gone}),
            ObjectEvent.event.in_(NAMING_EVENTS),
            (ObjectEvent.event != "updated") | ObjectEvent.data.has_key("object_type"),
        )
        .order_by(ObjectEvent.seq)
    ).tuples()
    names: dict[tuple[str, uuid.UUID], str] = {}
    for key, object_id, _event, data in sorted(rows, key=lambda row: NAMING_EVENTS.index(row[2])):
        if not names.get((key, object_id)):
            names[key, object_id] = kinds[key][1].name_in(data or {})
    return names
