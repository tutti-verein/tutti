# SPDX-License-Identifier: AGPL-3.0-or-later
"""History of settings, catalogues and other small tables, written while they are flushed (#1458).

What has no page of its own history (a kind of honour, a contact, the settings of a module) still
belongs into the change log of the group. A module only names such tables (``Recorded`` in
``ModuleSpec.recorded``) and puts them together to a few kinds (``recorded_kind``); a
``before_flush`` listener writes their events, so every way of changing a row is recorded the
same way.

An event holds ``object_type`` (which table), ``name`` and for a change ``changes``
(``{field: [old, new]}``). Three rules keep it small and free of personal data:

- Of a list only what went and what came is stored: ``[[removed], [added]]``.
- ``[null, null]`` tells only that a field changed: references to other rows, long texts, whole
  structures, fields of ``Recorded.quiet`` and everything of a ``personal`` table.
- A ``personal`` table (contacts, helpers) never leaves a name either; the log names its rows as
  long as they exist.

The parts of a new object (the plan of a project made from a template) add no events of their own.
Positions are not recorded: moving something in a list is no change of it.
Like the other listeners this relies on rows written through the session; bulk statements and the
cascades of the database bypass it.
"""

import uuid
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from sqlalchemy import ARRAY, Date, Numeric, Text, Time, Uuid, event, inspect, select
from sqlalchemy import Enum as EnumType
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import InstrumentedAttribute, Session

from tutti.display_text import shown
from tutti.history.actor import group_of_session
from tutti.history.change_text import (
    amount_words,
    change_words,
    day_words,
    label_words,
    names_words,
    time_words,
)
from tutti.history.found import FoundObject, FoundObjects, short_name
from tutti.history.kinds import HistoryKind
from tutti.history.service import is_suspended, jsonable, record_event
from tutti.i18n import _
from tutti.models import Group
from tutti.models.base import Base

if TYPE_CHECKING:
    from tutti.access import GroupContext

# Longer texts are not stored, the event only tells that they changed
MAX_STORED = 200
# A change without its values
ONLY_CHANGED: list[None] = [None, None]
# Keys in ``Session.info``: ids of the objects created since the last commit, and what was already
# said about the parts of an object since then
FRESH_KEY = "tutti.history.fresh"
SAID_KEY = "tutti.history.said"
# Columns the app moves along by itself; a part changed only there did not change for a reader
OWN_COLUMNS = frozenset(
    {"change_seq", "position", "version", "created_at", "updated_at", "next_slip_number"}
)


@dataclass(frozen=True)
class Recorded:
    """One table whose rows have a history without a page of their own.

    :param model: The model.
    :param kind: Key of the kind its events belong to (``mitglieder.setup``).
    :param key: Stored type of the object (``honour``), unique within the kind.
    :param label: What a row is ("Ehrung"), marked with ``_l``.
    :param fields: Recorded columns and their labels, also names of ``parts`` and of lists the
        model holds as a relationship; a change of anything else is not recorded.
    :param name: Column with the name of a row, or several that make it up; ``None`` for a table of
        settings.
    :param names: Labels of the names, for a table named by a stored key; read when needed.
    :param path: Page of a row below ``/g/{slug}``, ``{column}`` stands for a value of the row.
    :param opens_with: Permission this page needs besides the one to see the events.
    :param belongs_to: Column with the id of what the row is a part of, and the column with its
        name; the log names both.
    :param owner_in_path: Column of that owner and what makes the ``{owner}`` in ``path`` of it.
    :param quiet: Fields whose values are never stored; free text (``Text``) never is.
    :param personal: Whether the rows are about people: neither names nor values are stored.
    :param labels: Labels of stored keys by field; read when needed when given as function.
    :param keeps: Columns stored with every event, e.g. the project a part belongs to, and the kind
        in the history of what they lead to.
    :param new_with: Column that leads to the object the row is a part of: created together with
        it, the row adds no event.
    :param parts: Tables whose rows count as a part of a row of this one.
    :param leaves_out: Columns that mark rows with readers of their own: a row with a value in one
        of them adds no event.
    :param only_updates: For what exists once, e.g. settings: tells what changed also when the row
        comes with the first change, and nothing of its creation or deletion.
    """

    model: type[Base]
    kind: str
    key: str
    label: object
    fields: Mapping[str, object]
    name: str | tuple[str, ...] | None = None
    names: Callable[[], Mapping[str, object]] | None = None
    path: str = ""
    opens_with: str | None = None
    belongs_to: "tuple[str, InstrumentedAttribute[str]] | None" = None
    owner_in_path: "tuple[InstrumentedAttribute[Any], Callable[[Any], str]] | None" = None
    quiet: frozenset[str] = frozenset()
    personal: bool = False
    labels: "Mapping[str, Mapping[str, object] | Callable[[], Mapping[str, object]]]" = field(
        default_factory=dict
    )
    keeps: Mapping[str, str] = field(default_factory=dict)
    new_with: str | None = None
    parts: "tuple[Part, ...]" = ()
    leaves_out: tuple[str, ...] = ()
    only_updates: bool = False

    def labels_of(self, name: str) -> Mapping[str, object]:
        """Reads the labels of the stored keys of a field.

        :param name: The field, one in ``labels``.
        :return: Label by key.
        """
        labels = self.labels[name]
        return labels() if callable(labels) else labels

    @property
    def id_column(self) -> str:
        """Gives the name of the column with the id of a row.

        :return: The name, for a table of settings that of the row it belongs to.
        """
        return inspect(self.model).primary_key[0].name

    def name_of(self, row: Any) -> str:
        """Reads the name of a row.

        :param row: The row.
        :return: Its name, empty without one.
        """
        columns = (self.name,) if isinstance(self.name, str) else self.name or ()
        return " ".join(str(value) for column in columns if (value := getattr(row, column)))

    @property
    def of_account(self) -> bool:
        """Tells whether the rows belong to the whole club.

        :return: ``True`` for a table with ``account_id``; a group such a row may name is not the
            one it belongs to.
        """
        return self.model is not Group and hasattr(self.model, "account_id")

    def group_id(self, session: Session, row: Any) -> uuid.UUID | None:
        """Finds the group whose log tells of a row.

        :param session: Session of the flush.
        :param row: The row.
        :return: Its group; the group the request works in when the row belongs to the whole club,
            ``None`` without one.
        """
        if isinstance(row, Group):
            return row.id
        return group_of_session(session) if self.of_account else row.group_id


@dataclass(frozen=True)
class Part:
    """A table whose rows are a part of a recorded object, e.g. the conditions of an honour.

    :param model: The model.
    :param owner: Column with the id of the object.
    :param field: Name under which the object tells that its parts changed; one of its ``fields``.
    :param ignores: Columns besides ``OWN_COLUMNS`` whose change is not worth an event, e.g. that a
        point of a checklist is ticked off.
    """

    model: type[Base]
    owner: str
    field: str
    ignores: frozenset[str] = frozenset()

    def changed(self, session: Session, row: Any) -> bool:
        """Tells whether a row of the flush changed the object it is a part of.

        :param session: Session of the flush.
        :param row: The row, new, deleted or changed.
        :return: ``True`` for every new and deleted row.
        """
        state = inspect(row)
        if not state.persistent or row in session.deleted:
            return True
        return any(
            state.attrs[column.key].history.has_changes()
            for column in state.mapper.column_attrs
            if column.key not in OWN_COLUMNS | self.ignores
        )


@lru_cache
def _registry() -> tuple[dict[type[Base], Recorded], dict[type[Base], tuple[Recorded, Part]]]:
    """Collects what the core and the modules record.

    :return: The recorded tables and the parts by model.
    """
    from tutti.modules import recorded_tables

    tables = recorded_tables()
    return (
        {table.model: table for table in tables},
        {part.model: (table, part) for table in tables for part in table.parts},
    )


def recorded_kind(
    key: str,
    label: object,
    permission: str,
    tables: Iterable[Recorded],
) -> HistoryKind:
    """Makes the kind of some recorded tables.

    :param key: Key of the kind (``mitglieder.setup``).
    :param label: Its name ("Einrichtung").
    :param permission: Permission needed to see its events, that of the pages of the tables.
    :param tables: The tables, all with this ``kind``.
    :return: The kind; its history stays with the club when one of the tables belongs to it.
    """
    by_key = {table.key: table for table in tables}
    return HistoryKind(
        key=key,
        label=label,  # type: ignore[arg-type]
        read_permission=permission,
        write_permission=permission,
        fields={  # type: ignore[arg-type]
            name: text for table in by_key.values() for name, text in table.fields.items()
        },
        core_events=("created", "updated", "deleted"),
        event_text=_lines_of(by_key),
        of_account=any(table.of_account for table in by_key.values()),
        find_objects=_finder_of(by_key),
        name_in=_name_reader_of(by_key),
    )


def _named(table: Recorded, name: object) -> str:
    """Names a row by what it is and its own name.

    :param table: Its table.
    :param name: Its name, empty for settings.
    :return: "Ehrung: Ehrennadel" or "Einstellungen".
    """
    label = shown(table.label)
    if name and table.names is not None:
        name = shown(table.names().get(str(name), name))
    return short_name(f"{label}: {name}" if name else label)


def _lines_of(
    tables: Mapping[str, Recorded],
) -> Callable[[str, Mapping[str, Any]], list[tuple[str, str]]]:
    """Makes the ``event_text`` of a kind.

    :param tables: Its tables by ``object_type``.
    :return: The function.
    """

    def lines(event_name: str, data: Mapping[str, Any]) -> list[tuple[str, str]]:
        """Words the changes of an event.

        :param event_name: Stored event.
        :param data: Stored details, an imported event may hold anything.
        :return: Label and text of each changed field.
        """
        table = tables.get(str(data.get("object_type")))
        changes = data.get("changes")
        if table is None or not isinstance(changes, Mapping):
            return []
        # Several fields may share a label, e.g. the conditions of a list
        return list(
            dict.fromkeys(
                (shown(label), _change_text(table, name, changes[name]))
                for name, label in table.fields.items()
                if name in changes
            )
        )

    return lines


def _change_text(table: Recorded, name: str, values: object) -> str:
    """Words one change.

    :param table: The table.
    :param name: The field.
    :param values: Stored change.
    :return: Readable text.
    """
    if isinstance(values, list) and len(values) == 2 and all(isinstance(v, list) for v in values):
        word = label_words(table.labels_of(name)) if name in table.labels else str
        parts = [
            text.format(names)
            for text, side in ((_("neu: {}"), values[1]), (_("entfernt: {}"), values[0]))
            if side and (names := names_words(side, word))
        ]
        return "; ".join(parts) or _("geändert")
    return change_words(values, _word_for(table, name))


def _word_for(table: Recorded, name: str) -> Callable[[object], str]:
    """Finds the words of the values of a field.

    :param table: The table.
    :param name: The field.
    :return: The function.
    """
    if name in table.labels:
        return label_words(table.labels_of(name))
    column = inspect(table.model).columns.get(name)
    if column is not None:
        for column_type, word in ((Date, day_words), (Time, time_words), (Numeric, amount_words)):
            if isinstance(column.type, column_type):
                return word
    return str


def _finder_of(
    tables: Mapping[str, Recorded],
) -> "Callable[[Session, GroupContext, HistoryKind, Collection[uuid.UUID]], FoundObjects]":
    """Makes the ``find_objects`` of a kind: one query for each of its tables.

    :param tables: Its tables.
    :return: The function.
    """

    def find(
        db: Session, ctx: "GroupContext", kind: HistoryKind, ids: Collection[uuid.UUID]
    ) -> FoundObjects:
        """Finds the rows of the group or its club.

        :param db: Database session.
        :param ctx: Group context.
        :param kind: The kind.
        :param ids: Their ids.
        :return: The rows by id.
        """
        found: FoundObjects = {}
        for table in tables.values():
            model: Any = table.model
            if model is Group:
                own = Group.id == ctx.group.id
            elif table.of_account:
                own = model.account_id == ctx.group.account_id
            else:
                own = model.group_id == ctx.group.id
            key = getattr(model, table.id_column)
            rows = db.scalars(select(model).where(own, key.in_(ids))).all()
            owners = _owners_of(db, table, rows)
            opens = table.path and (table.opens_with is None or ctx.can(table.opens_with))
            for row in rows:
                name, owner = _named(table, table.name_of(row)), ""
                if table.belongs_to is not None:
                    title, owner = owners.get(getattr(row, table.belongs_to[0]), ("", ""))
                    name = short_name(name, title)
                found[getattr(row, table.id_column)] = FoundObject(
                    name, table.path.format_map(_Values(row, owner)) if opens else ""
                )
        return found

    return find


def _owners_of(
    db: Session, table: Recorded, rows: Iterable[Any]
) -> dict[uuid.UUID, tuple[str, str]]:
    """Names what the rows of a table are a part of.

    :param db: Database session.
    :param table: The table.
    :param rows: Its rows.
    :return: The name in brackets and the ``{owner}`` of the path by id, empty without
        ``belongs_to``.
    """
    if table.belongs_to is None:
        return {}
    column, name = table.belongs_to
    owner: Any = name.class_
    ids = {getattr(row, column) for row in rows}
    in_path, word = table.owner_in_path or (owner.id, str)
    found = db.execute(select(owner.id, name, in_path).where(owner.id.in_(ids))).tuples()
    return {owner_id: (f"({title})", word(value)) for owner_id, title, value in found}


class _Values(dict[str, Any]):
    """The columns of a row for ``str.format_map``."""

    def __init__(self, row: Base, owner: str) -> None:
        """Keeps the row.

        :param row: The row.
        :param owner: The ``{owner}`` of the path.
        """
        super().__init__(owner=owner)
        self._row = row

    def __missing__(self, name: str) -> Any:
        """Reads a column.

        :param name: Its name.
        :return: The value.
        """
        return getattr(self._row, name)


def _name_reader_of(tables: Mapping[str, Recorded]) -> Callable[[Mapping[str, Any]], str]:
    """Makes the ``name_in`` of a kind.

    :param tables: Its tables by ``object_type``.
    :return: Names a row that is gone, by its type alone when no name was stored.
    """

    def read(data: Mapping[str, Any]) -> str:
        """Reads type and name from the details of an event.

        :param data: Stored details.
        :return: The name, empty for an unknown type.
        """
        table = tables.get(str(data.get("object_type")))
        name = data.get("name")
        return _named(table, name if isinstance(name, str) else "") if table is not None else ""

    return read


def record(
    db: Session,
    table: Recorded,
    object_id: uuid.UUID,
    group_id: uuid.UUID,
    event_name: str,
    *,
    name: str = "",
    changes: Mapping[str, list[Any]] | None = None,
    keeps: Mapping[str, Any] | None = None,
) -> None:
    """Writes the event of a row; the listener does it for every row that goes through the session.

    :param db: Database session, the caller commits.
    :param table: The table.
    :param object_id: Id of the row.
    :param group_id: The group whose log tells of it.
    :param event_name: ``created``, ``updated`` or ``deleted``.
    :param name: Its name, left out for a ``personal`` table.
    :param changes: Changed fields.
    :param keeps: Further details.
    """
    data: dict[str, Any] = {"object_type": table.key, **(keeps or {})}
    if name and not table.personal:
        data["name"] = short_name(name)
    if changes:
        data["changes"] = dict(changes)
    record_event(
        db, group_id=group_id, kind=table.kind, object_id=object_id, event=event_name, data=data
    )


def _stored_change(table: Recorded, name: str, old: Any, new: Any) -> list[Any]:
    """Decides what of a change is stored.

    :param table: The table.
    :param name: The field.
    :param old: Value before.
    :param new: Value after.
    :return: ``[old, new]``, ``[[removed], [added]]`` for lists or ``ONLY_CHANGED``.
    """
    mapper = inspect(table.model)
    if name in mapper.relationships:
        return list(ONLY_CHANGED)
    column = mapper.columns[name].type
    unnamed = isinstance(column, Uuid | EnumType) and name not in table.labels
    if table.personal or name in table.quiet or unnamed or isinstance(column, Text):
        return list(ONLY_CHANGED)
    if isinstance(column, JSONB | ARRAY):
        before, after = old or [], new or []
        texts = isinstance(before, list) and isinstance(after, list)
        if not texts or not all(isinstance(each, str) for each in [*before, *after]):
            return list(ONLY_CHANGED)
        gone = [each for each in before if each not in after]
        came = [each for each in after if each not in before]
        return [gone, came] if gone or came else list(ONLY_CHANGED)
    if any(isinstance(v, str) and len(v) > MAX_STORED for v in (old, new)):
        return list(ONLY_CHANGED)
    if any(isinstance(v, str) and "\n" in v for v in (old, new)):
        return list(ONLY_CHANGED)
    return [jsonable(old), jsonable(new)]


def _changes(table: Recorded, row: Any) -> dict[str, list[Any]]:
    """Collects the changed fields of a row of the flush.

    :param table: Its table.
    :param row: The row.
    :return: The changes to store.
    """
    state = inspect(row)
    changed: dict[str, list[Any]] = {}
    for name in table.fields:
        if name not in state.attrs:
            continue
        history = state.attrs[name].history
        if not history.has_changes():
            continue
        if name in state.mapper.relationships:
            own = {column.key for column in state.mapper.relationships[name].remote_side}
            if _contents(history.deleted, own) != _contents(history.added, own):
                changed[name] = list(ONLY_CHANGED)
            continue
        old = history.deleted[0] if history.deleted else _stored_value(row, name)
        new = history.added[0] if history.added else None
        if _same(old, new):
            continue
        changed[name] = _stored_change(table, name, old, new)
    return changed


def _contents(rows: Iterable[Any], owner: Collection[str]) -> list[str]:
    """Reads what a list of rows says, so one written anew with the same content is no change.

    :param rows: Rows of a relationship.
    :param owner: Columns that lead to the object, still empty in a new row.
    :return: Their values without ids, positions and times of their own.
    """
    left_out = OWN_COLUMNS | {"id", *owner}
    return sorted(
        repr(
            [
                # A new row has no defaults yet
                getattr(row, column.key) or None
                for column in inspect(row).mapper.column_attrs
                if column.key not in left_out
            ]
        )
        for row in rows
    )


def _first_values(table: Recorded, row: Any) -> dict[str, list[Any]]:
    """Collects the settings a new row brings along, against what counts without a row.

    :param table: Its table, one with ``only_updates``.
    :param row: The new row.
    :return: The changes to store.
    """
    found = {}
    columns = inspect(table.model).columns
    for name in table.fields:
        if name not in columns:
            continue
        default = columns[name].default
        old = default.arg if default is not None and default.is_scalar else None
        new = getattr(row, name)
        if new is not None and not _same(old, new):
            found[name] = _stored_change(table, name, old, new)
    return found


def _stored_value(row: Any, name: str) -> Any:
    """Reads the value before a change the session did not load, e.g. after a commit.

    :param row: The row.
    :param name: The column.
    :return: The value in the database.
    """
    session, state = Session.object_session(row), inspect(row)
    if session is None or state.identity is None:
        return None
    column = getattr(type(row), name)
    keys = zip(state.mapper.primary_key, state.identity, strict=True)
    with session.no_autoflush:
        return session.scalar(select(column).where(*(key == value for key, value in keys)))


def _same(old: Any, new: Any) -> bool:
    """Compares two values as a reader does.

    :param old: Value before.
    :param new: Value after.
    :return: ``True`` for equal values, also for none and an empty text or list.
    """
    empty = (None, "", [], {})
    return old == new or (old in empty and new in empty)


@event.listens_for(Session, "before_flush")
def record_tables(session: Session, flush_context: object, instances: object) -> None:
    """Adds the events of the recorded tables changed in this flush.

    :param session: Session being flushed.
    :param flush_context: Unused.
    :param instances: Unused.
    """
    if is_suspended(session) or not (session.new or session.dirty or session.deleted):
        return
    tables, parts = _registry()
    fresh: set[uuid.UUID] = session.info.setdefault(FRESH_KEY, set())
    new = list(session.new)
    for row in new:
        if hasattr(type(row), "id") and isinstance(getattr(row, "id", None), uuid.UUID):
            fresh.add(row.id)
    leaving = {row.id for row in session.deleted if isinstance(row, Group)}
    updates: dict[uuid.UUID, tuple[Recorded, Any, dict[str, list[Any]]]] = {}
    of_parts: dict[tuple[type[Base], uuid.UUID], set[str]] = defaultdict(set)

    for row in new:
        table = tables.get(type(row))
        if table is None:
            continue
        if not table.only_updates:
            _record_row(session, table, row, "created", fresh, leaving)
        elif table.model is not Group and (found := _first_values(table, row)):
            _record_row(session, table, row, "updated", set(), leaving, found)
    for row in list(session.deleted):
        table = tables.get(type(row))
        if table is not None and not table.only_updates:
            _record_row(session, table, row, "deleted", fresh, leaving)
    for row in list(session.dirty):
        table = tables.get(type(row))
        if table is not None and row not in session.deleted and (found := _changes(table, row)):
            updates[getattr(row, table.id_column)] = (table, row, found)
    for row in [*new, *session.deleted, *session.dirty]:
        if type(row) in parts and parts[type(row)][1].changed(session, row):
            table, part = parts[type(row)]
            owner = getattr(row, part.owner)
            if owner is not None:
                of_parts[table.model, owner].add(part.field)

    gone = {getattr(row, "id", None) for row in session.deleted}
    for (model, owner), names in of_parts.items():
        if owner in fresh or owner in gone:
            continue
        table = tables[model]
        if owner not in updates:
            with session.no_autoflush:
                row = session.get(model, owner)
            if row is None:
                continue
            updates[owner] = (table, row, {})
        # A plan is written step by step; one event for each kind of part and transaction is enough
        said: set[tuple[uuid.UUID, str]] = session.info.setdefault(SAID_KEY, set())
        for name in sorted(names):
            if (owner, name) not in said:
                said.add((owner, name))
                updates[owner][2].setdefault(name, list(ONLY_CHANGED))
    for table, row, found in updates.values():
        if found:
            _record_row(session, table, row, "updated", fresh, leaving, found)


def _record_row(
    session: Session,
    table: Recorded,
    row: Any,
    event_name: str,
    fresh: set[uuid.UUID],
    leaving: set[uuid.UUID],
    changes: Mapping[str, list[Any]] | None = None,
) -> None:
    """Writes the event of one row of the flush.

    :param session: Session of the flush.
    :param table: Its table.
    :param row: The row.
    :param event_name: The event.
    :param fresh: Objects created since the last commit.
    :param leaving: Groups deleted in this flush.
    :param changes: Changed fields of ``updated``.
    """
    if any(getattr(row, name) is not None for name in table.leaves_out):
        return
    # What comes with a new plan, also when it is written in several steps
    new_plan: set[uuid.UUID] = session.info.get(FRESH_KEY, set())
    if event_name != "deleted" and table.new_with and getattr(row, table.new_with) in new_plan:
        return
    if event_name == "created":
        if hasattr(type(row), "id") and row.id is None:
            row.id = uuid.uuid4()
            fresh.add(row.id)
    elif event_name == "updated" and getattr(row, table.id_column) in fresh:
        # The values it starts with, set in a second step
        return
    group_id = table.group_id(session, row)
    object_id = getattr(row, table.id_column)
    if group_id is None or group_id in leaving or object_id is None:
        return
    record(
        session,
        table,
        object_id,
        group_id,
        event_name,
        name=table.name_of(row),
        changes=changes,
        keeps={name.removesuffix("_id"): getattr(row, name) for name in table.keeps},
    )


@event.listens_for(Session, "after_flush")
def _remember_fresh(session: Session, flush_context: object) -> None:
    """Notes the objects that got their id in this flush, their parts often follow in the next.

    :param session: Session being flushed.
    :param flush_context: Unused.
    """
    fresh: set[uuid.UUID] = session.info.setdefault(FRESH_KEY, set())
    fresh.update(row.id for row in session.new if isinstance(getattr(row, "id", None), uuid.UUID))


def match_imported(
    db: Session,
    group: Group,
    events: Iterable[Mapping[str, Any]],
    objects: dict[tuple[str, str], uuid.UUID],
) -> None:
    """Finds the rows the events of an imported account tell about, before the events are written.

    The archive has no ids of most of these rows, so they are found by their name, below the same
    project or meeting. What was deleted before the export, a name that is there twice and rows
    about people, whose events hold no name, are left out: their events stay as of something gone.

    :param db: Database session, everything but the history is imported.
    :param group: The new group.
    :param events: Its events as written by the export.
    :param objects: New ids by kind and id in the export, extended here.
    """
    tables = {(table.kind, table.key): table for table in _registry()[0].values()}
    wanted: dict[tuple[str, str], tuple[Recorded, tuple[Any, ...]]] = {}
    for entry in events:
        key = (str(entry.get("kind")), str(entry.get("object")))
        data = entry.get("data")
        table = tables.get((key[0], str(data.get("object_type")))) if _is_map(data) else None
        if table is None or key in objects:
            continue
        if entry.get("event") == "deleted":
            wanted.pop(key, None)
            continue
        new = with_new_owners(key[0], data, objects)
        owners = (str(new.get(column.removesuffix("_id"))) for column in table.keeps)
        wanted[key] = (table, (str(data.get("name") or ""), *owners))
    used = {table.model: table for table, _name in wanted.values()}
    rows = {model: _ids_by_name(db, group, table) for model, table in used.items()}
    for key, (table, name) in wanted.items():
        if len(found := rows[table.model].get(name, [])) == 1:
            objects[key] = found[0]


def _is_map(value: object) -> bool:
    """Tells whether a value of an archive is an object, it may be anything.

    :param value: The value.
    :return: ``True`` for a mapping.
    """
    return isinstance(value, Mapping)


def _ids_by_name(
    db: Session, group: Group, table: Recorded
) -> dict[tuple[Any, ...], list[uuid.UUID]]:
    """Reads the rows of a table by what an event knows of them.

    :param db: Database session.
    :param group: The group.
    :param table: The table.
    :return: Ids by name and owners, settings under an empty name; none for rows about people.
    """
    if table.personal:
        return {}
    model: Any = table.model
    if model is Group:
        return {("",): [group.id]}
    own = model.account_id == group.account_id if table.of_account else model.group_id == group.id
    found: dict[tuple[Any, ...], list[uuid.UUID]] = defaultdict(list)
    for row in db.scalars(select(model).where(own)):
        owners = (str(getattr(row, column)) for column in table.keeps)
        name = table.name_of(row)
        found[short_name(name) if name else "", *owners].append(getattr(row, table.id_column))
    return found


def with_new_owners(
    kind: str, data: Mapping[str, Any], objects: dict[tuple[str, str], uuid.UUID]
) -> dict[str, Any]:
    """Gives the details of an imported event the new ids of what the row is a part of.

    :param kind: Kind of the event.
    :param data: Its details.
    :param objects: New ids by kind and id in the export; extended for what is gone.
    :return: The details, those of other kinds unchanged.
    """
    result = dict(data)
    for table in _registry()[0].values():
        if table.kind != kind or table.key != data.get("object_type"):
            continue
        for column, owner_kind in table.keeps.items():
            name = column.removesuffix("_id")
            if result.get(name):
                key = (owner_kind, str(result[name]))
                result[name] = str(objects.setdefault(key, uuid.uuid4()))
    return result


@event.listens_for(Session, "after_commit")
@event.listens_for(Session, "after_rollback")
def _forget_fresh(session: Session) -> None:
    """Forgets which objects are new once their transaction is over.

    A savepoint also calls this. Its end leaves the objects new, but what was said in it may be
    gone with it.

    :param session: The session.
    """
    if session.in_nested_transaction():
        session.info.pop(SAID_KEY, None)
        return
    session.info.pop(FRESH_KEY, None)
    session.info.pop(SAID_KEY, None)


__all__ = [
    "Part",
    "Recorded",
    "match_imported",
    "record",
    "recorded_kind",
    "with_new_owners",
]
