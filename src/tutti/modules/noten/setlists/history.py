# SPDX-License-Identifier: AGPL-3.0-or-later
"""History of setlists and repertoire folders (#853): what changed, written while it is flushed.

A ``before_flush`` listener looks at the setlists of the flush and adds events, so every way of
changing one is recorded the same way: pages, API, MCP and imports through the session.

- ``created`` and ``deleted`` carry the master data (name, kind, type, date, place). Like a score
  set, a deleted setlist keeps its history: the events stay under its id, the last one is
  ``deleted``, and the history page of a gone setlist is not reachable (404). It stays in the
  account export as part of the log.
- ``updated`` carries ``changes`` (``{field: [old, new]}``) for name, type, date, place and sort
  order. The type is stored by its NAME, as text, so the entry survives renaming or deleting the
  type. Changes of the entries come with the same event: ``entries_added`` and
  ``entries_removed`` count pieces and headings, ``entries_reordered`` flags a new order.
- ``played`` and ``reopened`` tell the state change of a setlist.
- A setlist that starts from a template or is a copy (#854) says so in its ``created`` event:
  ``origin`` is ``{"type": "template" | "copy", "name": ...}``, announced with ``note_origin``
  before the first flush and shown as ``origin_text``.

The entries are replaced in two flushes (``replace_entries``), so the listener cannot compare them
itself. ``replace_entries`` hands over the counted difference with ``note_entry_changes`` and the
next flush merges it into the event of the field changes: one event per save.

Like the other history listeners this relies on rows written through the session; bulk
``update()`` and ``delete()`` statements bypass it.
"""

import uuid
from collections import Counter
from collections.abc import Hashable, Mapping, Sequence
from typing import Any

from sqlalchemy import event, inspect
from sqlalchemy.orm import Session

from tutti.history.found import named_in_group
from tutti.history.kinds import HistoryKind
from tutti.history.service import is_suspended, jsonable, record_event
from tutti.i18n import _, _l, ngettext
from tutti.models import Setlist, SetlistSortMode, SetlistStatus, SetlistType
from tutti.stored_text import stored_label

SETLIST_KIND = "noten.setlist"

# Key in ``Session.info``: entry changes announced by ``replace_entries`` for the next flush
PENDING_KEY = "tutti.setlist.entry_changes"

# Key in ``Session.info``: where a new setlist comes from, by the (not yet flushed) setlist object
ORIGIN_KEY = "tutti.setlist.origin"

# Kinds of origin of a new setlist
ORIGIN_TEMPLATE = "template"
ORIGIN_COPY = "copy"

# Columns of the setlist that appear in the history; the type has its own handling
SETLIST_COLUMNS: dict[str, str] = {
    "name": _l("Name"),
    "event_date": _l("Datum"),
    "location": _l("Ort"),
    "sort_mode": _l("Sortierung"),
}
SETLIST_FIELDS: dict[str, str] = {
    "name": SETLIST_COLUMNS["name"],
    "type": _l("Typ"),
    "event_date": SETLIST_COLUMNS["event_date"],
    "location": SETLIST_COLUMNS["location"],
    "sort_mode": SETLIST_COLUMNS["sort_mode"],
}

# Label of a stored sort order, as the pages name it
SORT_LABELS: dict[str, Any] = {
    SetlistSortMode.MANUAL.value: _l("Manuell"),
    SetlistSortMode.ALPHABETICAL.value: _l("Alphabetisch je Kategorie"),
}


def entries_summary(data: Mapping[str, Any]) -> str:
    """Words the counted change of the entries in the language of the request.

    :param data: Stored details with ``entries_added``, ``entries_removed``, ``entries_reordered``.
    :return: E.g. ``3 Einträge hinzugefügt, 1 Eintrag entfernt``, empty without such a change.
    """
    parts: list[str] = []
    added = data.get("entries_added") or 0
    removed = data.get("entries_removed") or 0
    if added:
        parts.append(
            ngettext("%(num)s Eintrag hinzugefügt", "%(num)s Einträge hinzugefügt", added)
            % {"num": added}
        )
    if removed:
        parts.append(
            ngettext("%(num)s Eintrag entfernt", "%(num)s Einträge entfernt", removed)
            % {"num": removed}
        )
    if data.get("entries_reordered"):
        parts.append(_("Reihenfolge geändert"))
    return ", ".join(parts)


def present_setlist_event(event_name: str, data: Mapping[str, Any]) -> dict[str, Any]:
    """Describes the details of an event of a setlist in the language of the request.

    :param event_name: Stored event.
    :param data: Stored details.
    :return: A copy; the sort order named, and ``entries_summary`` as readable text when the
        entries changed.
    """
    result = dict(data)
    changes = data.get("changes")
    if isinstance(changes, dict) and isinstance(changes.get("sort_mode"), list):
        result["changes"] = {
            **changes,
            "sort_mode": [stored_label(value, SORT_LABELS) for value in changes["sort_mode"]],
        }
    summary = entries_summary(data)
    if summary:
        result["entries_summary"] = summary
    origin = data.get("origin")
    if isinstance(origin, dict) and origin.get("name"):
        text = (
            _("Aus Vorlage „%(name)s“")
            if origin.get("type") == ORIGIN_TEMPLATE
            else _("Kopie von „%(name)s“")
        )
        result["origin_text"] = text % {"name": origin["name"]}
    return result


def note_origin(db: Session, setlist: Setlist, origin_type: str, name: str) -> None:
    """Announces where a new setlist comes from, for its ``created`` event.

    :param db: Session that will flush the new setlist.
    :param setlist: The new setlist, not flushed yet.
    :param origin_type: ``ORIGIN_TEMPLATE`` or ``ORIGIN_COPY``.
    :param name: Name of the template or of the copied setlist, as it is now.
    """
    db.info.setdefault(ORIGIN_KEY, {})[setlist] = {"type": origin_type, "name": name}


HISTORY_KIND = HistoryKind(
    key=SETLIST_KIND,
    label=_l("Setlist"),
    read_permission="noten.lesen",
    write_permission="noten.schreiben",
    events={
        "played": _l("Als gespielt markiert"),
        "reopened": _l("Wieder geöffnet"),
    },
    fields=SETLIST_FIELDS,
    present=present_setlist_event,
    # A setlist is never lent, so the loan events stay out of the filter
    core_events=("created", "updated", "deleted", "correction"),
    find_objects=named_in_group(Setlist.name, "/setlists/{}"),
)


def note_entry_changes(
    db: Session,
    setlist: Setlist,
    old: Sequence[Hashable],
    new: Sequence[Hashable],
    *,
    ordered: bool,
) -> None:
    """Announces how the entries of a setlist change, for the event of the next flush.

    :param db: Session that is about to flush the change.
    :param setlist: The setlist whose entries are replaced.
    :param old: Keys of the entries as they were, in order.
    :param new: Keys of the entries as they will be, in order.
    :param ordered: Whether the order counts (a manual list); an alphabetical list sorts itself.
    """
    before, after = Counter(old), Counter(new)
    summary = {
        "entries_added": sum((after - before).values()),
        "entries_removed": sum((before - after).values()),
        "entries_reordered": ordered and before == after and list(old) != list(new),
    }
    if any(summary.values()):
        pending = db.info.setdefault(PENDING_KEY, {})
        pending[setlist.id] = (setlist, {k: v for k, v in summary.items() if v})


def _changes(setlist: Setlist) -> dict[str, list[Any]]:
    """Collects the net changes of the recorded columns of a flushed setlist.

    :param setlist: A persistent setlist of the flush.
    :return: ``{field: [old, new]}`` for every field whose value really changed.
    """
    state = inspect(setlist)
    changed: dict[str, list[Any]] = {}
    for name in SETLIST_COLUMNS:
        history = state.attrs[name].history
        if not history.has_changes():
            continue
        old = history.deleted[0] if history.deleted else None
        new = history.added[0] if history.added else None
        if old != new:
            changed[name] = [jsonable(old), jsonable(new)]
    return changed


def _type_change(session: Session, setlist: Setlist) -> list[str | None] | None:
    """Reads a change of the type, by the names of the types.

    :param session: Session of the flush.
    :param setlist: A persistent setlist of the flush.
    :return: ``[old name, new name]``, ``None`` when the type stays.
    """
    state = inspect(setlist)
    relation = state.attrs["type"].history
    column = state.attrs["type_id"].history
    old: SetlistType | None
    new: SetlistType | None
    if relation.has_changes():
        old = relation.deleted[0] if relation.deleted else None
        new = relation.added[0] if relation.added else None
    elif column.has_changes():
        old = session.get(SetlistType, column.deleted[0]) if column.deleted else None
        new = session.get(SetlistType, column.added[0]) if column.added else None
    else:
        return None
    if getattr(old, "id", None) == getattr(new, "id", None):
        return None
    return [old.name if old else None, new.name if new else None]


def _master_data(session: Session, setlist: Setlist) -> dict[str, Any]:
    """Collects what a created or deleted setlist is remembered by.

    :param session: Session of the flush.
    :param setlist: The setlist.
    :return: Name, kind, type name, date and place.
    """
    setlist_type = setlist.type
    if setlist_type is None and setlist.type_id is not None:
        setlist_type = session.get(SetlistType, setlist.type_id)
    return {
        "name": setlist.name,
        "kind": setlist.kind.value if setlist.kind is not None else None,
        "type": setlist_type.name if setlist_type is not None else None,
        "event_date": setlist.event_date,
        "location": setlist.location,
    }


@event.listens_for(Session, "before_flush")
def record_setlist_history(session: Session, flush_context: object, instances: object) -> None:
    """Adds the history events of the setlists changed in this flush.

    :param session: Session being flushed.
    :param flush_context: Unused.
    :param instances: Unused.
    """
    pending: dict[uuid.UUID, tuple[Setlist, dict[str, Any]]] = session.info.pop(PENDING_KEY, {})
    origins: dict[Setlist, dict[str, str]] = session.info.pop(ORIGIN_KEY, {})
    if is_suspended(session):
        return
    new_sets = {obj for obj in session.new if isinstance(obj, Setlist)}
    deleted_sets = {obj for obj in session.deleted if isinstance(obj, Setlist)}

    for setlist in new_sets:
        if setlist.id is None:
            setlist.id = uuid.uuid4()
        data = _master_data(session, setlist)
        data.update(pending.pop(setlist.id, (None, {}))[1])
        if setlist in origins:
            data["origin"] = origins[setlist]
        record_event(
            session,
            group_id=setlist.group_id,
            kind=SETLIST_KIND,
            object_id=setlist.id,
            event="created",
            data=data,
        )
    for setlist in deleted_sets:
        pending.pop(setlist.id, None)
        record_event(
            session,
            group_id=setlist.group_id,
            kind=SETLIST_KIND,
            object_id=setlist.id,
            event="deleted",
            data=_master_data(session, setlist),
        )

    touched = {
        obj
        for obj in session.dirty
        if isinstance(obj, Setlist) and obj not in new_sets and obj not in deleted_sets
    }
    touched.update(setlist for setlist, _ in pending.values() if setlist not in deleted_sets)
    for setlist in touched:
        data = dict(pending.get(setlist.id, (None, {}))[1])
        changes = _changes(setlist) if setlist in session.dirty else {}
        type_change = _type_change(session, setlist) if setlist in session.dirty else None
        if type_change is not None:
            changes["type"] = type_change
        if changes:
            data = {"changes": changes, **data}
        if data:
            record_event(
                session,
                group_id=setlist.group_id,
                kind=SETLIST_KIND,
                object_id=setlist.id,
                event="updated",
                data=data,
            )
        _record_state_change(session, setlist)


def _record_state_change(session: Session, setlist: Setlist) -> None:
    """Records that a setlist was marked as played or opened again.

    :param session: Session of the flush.
    :param setlist: A persistent setlist of the flush.
    """
    history = inspect(setlist).attrs["status"].history
    if not history.has_changes() or not history.deleted or not history.added:
        return
    old, new = history.deleted[0], history.added[0]
    if old == SetlistStatus.PLANNED and new == SetlistStatus.PLAYED:
        name = "played"
    elif old == SetlistStatus.PLAYED and new == SetlistStatus.PLANNED:
        name = "reopened"
    else:
        return
    record_event(
        session,
        group_id=setlist.group_id,
        kind=SETLIST_KIND,
        object_id=setlist.id,
        event=name,
    )
