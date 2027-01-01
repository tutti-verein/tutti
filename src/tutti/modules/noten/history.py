# SPDX-License-Identifier: AGPL-3.0-or-later
"""History of score sets: what changed, written while the change is flushed.

A ``before_flush`` listener looks at the score sets, pieces, files and lineup lines of the flush
and adds events to it, so every way of changing a score set is recorded the same way: pages, API,
PDF import and stock import. Changed fields carry old and new value, files their part and name,
never their content. A deleted score set leaves an event with its master data, its loans go and
names of free-text recipients are removed from its history (decision of 25.11.2026).

Like the sync events this relies on rows being written through the session; bulk ``update()`` and
``delete()`` statements bypass it.
"""

import uuid
from collections import defaultdict
from collections.abc import Mapping
from typing import Any

from sqlalchemy import event, inspect, select
from sqlalchemy.orm import Session

from tutti.display_text import shown
from tutti.forscore.fields import DIFFICULTY
from tutti.history.found import name_with
from tutti.history.kinds import HistoryKind
from tutti.history.service import is_suspended, jsonable, record_event
from tutti.i18n import _l
from tutti.links.service import forget_links
from tutti.loans.service import forget_object
from tutti.models import Instrument, Piece, ScoreFile, ScoreSet, ScoreSetLineupEntry
from tutti.modules.noten.catalog.service import SCORE_SET_KIND
from tutti.modules.noten.history_objects import find_score_sets
from tutti.parts import describe, parts_text

# Fields of the piece that appear in the history, with their German names
PIECE_FIELDS: dict[str, str] = {
    "title": _l("Titel"),
    "composer": _l("Komponist"),
    "arranger": _l("Arrangeur"),
    "publisher": _l("Verlag"),
    "genre": _l("Gattung"),
    "gema_work_number": _l("GEMA-Werknummer"),
    "duration_seconds": _l("Dauer (Sekunden)"),
    "difficulty": _l("Schwierigkeit"),
    "tags": _l("Schlagwörter"),
    "tempo_bpm": _l("Tempo (BPM)"),
    "time_signature": _l("Taktart"),
    "musical_key": _l("Tonart"),
}

# Fields of the score set that appear in the history; status, change number and file names of
# the receipt are derived or technical
SCORE_SET_FIELDS: dict[str, str] = {
    "archive_number": _l("Archivnummer"),
    "storage_location": _l("Lagerort"),
    "publisher_url": _l("Verlagsseite"),
    "recording_url": _l("Aufnahme"),
    "purchase_date": _l("Kaufdatum"),
    "purchase_shop": _l("Shop"),
    "invoice_number": _l("Rechnungsnummer"),
    "purchase_cost": _l("Kosten"),
    "receipt_filename": _l("Beleg"),
}


def _difficulty(value: Any) -> Any:
    """Names a difficulty: the words of the forScore import in the language of the reader.

    :param value: Stored value, free text of the form.
    :return: ``leicht``, ``mittel`` or ``schwer`` translated, anything else unchanged.
    """
    return shown(value) if value in DIFFICULTY.values() else value


def present_score_set_event(event: str, data: Mapping[str, Any]) -> dict[str, Any]:
    """Describes the details of an event of a score set in the language of the request (#581).

    :param event: Stored event.
    :param data: Stored details.
    :return: A copy; a changed difficulty named in the language of the request.
    """
    result = dict(data)
    changes = data.get("changes")
    if event == "updated" and isinstance(changes, dict):
        values = changes.get("difficulty")
        if isinstance(values, list):
            result["changes"] = {**changes, "difficulty": [_difficulty(v) for v in values]}
    return result


HISTORY_KIND = HistoryKind(
    key=SCORE_SET_KIND,
    label=_l("Notensatz"),
    read_permission="noten.schreiben",
    write_permission="noten.schreiben",
    events={
        "files_added": _l("Stimmen hinzugefügt"),
        "files_removed": _l("Stimmen gelöscht"),
        "files_changed": _l("Stimmen geändert"),
        "lineup_changed": _l("Besetzung geändert"),
    },
    fields={**PIECE_FIELDS, **SCORE_SET_FIELDS},
    amounts=frozenset({"purchase_cost"}),
    present=present_score_set_event,
    find_objects=find_score_sets,
    name_in=name_with("archive_number"),
)


def _changes(target: object, fields: dict[str, str]) -> dict[str, list[Any]]:
    """Collects the net changes of the named columns of a flushed object.

    :param target: A persistent object of the flush.
    :param fields: Column names to look at.
    :return: ``{field: [old, new]}`` for every field whose value really changed.
    """
    state = inspect(target)
    changed: dict[str, list[Any]] = {}
    for name in fields:
        history = state.attrs[name].history
        if not history.has_changes():
            continue
        old = history.deleted[0] if history.deleted else None
        new = history.added[0] if history.added else None
        if old != new:
            changed[name] = [jsonable(old), jsonable(new)]
    return changed


def _piece_values(piece: Piece | None) -> dict[str, Any]:
    """Reads the fields of a piece as they are now.

    :param piece: The piece.
    :return: Values by field, empty without a piece.
    """
    if piece is None:
        return {}
    return {name: jsonable(getattr(piece, name)) for name in PIECE_FIELDS}


def _master_data(score_set: ScoreSet) -> dict[str, Any]:
    """Collects what a created or deleted score set is remembered by.

    :param score_set: The score set.
    :return: Title, composer, archive number and storage location.
    """
    piece = score_set.piece
    return {
        "title": piece.title if piece else None,
        "composer": piece.composer if piece else None,
        "archive_number": score_set.archive_number,
        "storage_location": score_set.storage_location,
    }


def _file_label(session: Session, score_file: ScoreFile) -> str:
    """Names a file for the history: instrument, tuning and part.

    :param session: Session of the flush.
    :param score_file: The file.
    :return: ``Klarinette in B 1``, ``Partitur`` or ``Sonstiges``.
    """
    instrument = score_file.instrument
    if instrument is None and score_file.instrument_id is not None:
        instrument = session.get(Instrument, score_file.instrument_id)
    if instrument is None:
        return "Sonstiges"
    return describe(instrument.name, score_file.tuning, score_file.part)


def _lineup_label(session: Session, entry: ScoreSetLineupEntry) -> str:
    """Names a lineup line for the history.

    :param session: Session of the flush.
    :param entry: The line.
    :return: ``Klarinette in B: 1, 2, 3``, or only the name for a line with one part.
    """
    instrument = entry.instrument
    if instrument is None and entry.instrument_id is not None:
        instrument = session.get(Instrument, entry.instrument_id)
    name = describe(instrument.name if instrument else "?", entry.tuning)
    return f"{name}: {parts_text(entry.parts)}" if entry.parts else name


def _score_set_of(session: Session, child: ScoreFile | ScoreSetLineupEntry) -> ScoreSet | None:
    """Finds the score set of a file or lineup line, also when it is new.

    :param session: Session of the flush.
    :param child: The file or line.
    :return: The score set, ``None`` when it cannot be found.
    """
    if child.score_set is not None:
        return child.score_set
    if child.score_set_id is not None:
        return session.get(ScoreSet, child.score_set_id)
    return None


@event.listens_for(Session, "before_flush")
def record_score_set_history(session: Session, flush_context: object, instances: object) -> None:
    """Adds the history events of the score sets changed in this flush.

    :param session: Session being flushed.
    :param flush_context: Unused.
    :param instances: Unused.
    """
    if is_suspended(session):
        return
    new_sets = {obj for obj in session.new if isinstance(obj, ScoreSet)}
    deleted_sets = {obj for obj in session.deleted if isinstance(obj, ScoreSet)}
    files: dict[ScoreSet, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    lineup: dict[ScoreSet, dict[str, list[Any]]] = defaultdict(lambda: defaultdict(list))

    for obj in session.new:
        if isinstance(obj, ScoreFile):
            score_set = _score_set_of(session, obj)
            if score_set is not None:
                files[score_set]["added"].append(_file_label(session, obj))
        elif isinstance(obj, ScoreSetLineupEntry):
            score_set = _score_set_of(session, obj)
            if score_set is not None and score_set not in new_sets:
                lineup[score_set]["added"].append(_lineup_label(session, obj))
    for obj in session.deleted:
        if isinstance(obj, ScoreFile):
            score_set = _score_set_of(session, obj)
            if score_set is not None and score_set not in deleted_sets:
                files[score_set]["removed"].append(_file_label(session, obj))
        elif isinstance(obj, ScoreSetLineupEntry):
            score_set = _score_set_of(session, obj)
            if score_set is not None and score_set not in deleted_sets:
                lineup[score_set]["removed"].append(_lineup_label(session, obj))

    for score_set in new_sets:
        record_event(
            session,
            group_id=score_set.group_id,
            kind=SCORE_SET_KIND,
            object_id=_ensure_id(score_set),
            event="created",
            data=_master_data(score_set),
        )
    for score_set in deleted_sets:
        record_event(
            session,
            group_id=score_set.group_id,
            kind=SCORE_SET_KIND,
            object_id=score_set.id,
            event="deleted",
            data=_master_data(score_set),
        )
        forget_object(session.connection(), SCORE_SET_KIND, score_set.id)
        forget_links(session.connection(), SCORE_SET_KIND, score_set.id)

    _record_updates(session, new_sets, deleted_sets, files, lineup)

    for score_set, lists in files.items():
        for key, event_name in (("added", "files_added"), ("removed", "files_removed")):
            if lists[key]:
                record_event(
                    session,
                    group_id=score_set.group_id,
                    kind=SCORE_SET_KIND,
                    object_id=_ensure_id(score_set),
                    event=event_name,
                    data={"files": sorted(lists[key])},
                )
    for score_set, lists in lineup.items():
        record_event(
            session,
            group_id=score_set.group_id,
            kind=SCORE_SET_KIND,
            object_id=score_set.id,
            event="lineup_changed",
            data={key: sorted(value) for key, value in lists.items() if value},
        )


def _ensure_id(score_set: ScoreSet) -> uuid.UUID:
    """Returns the id of a score set, giving a new one its id before the flush does.

    :param score_set: The score set.
    :return: Its id.
    """
    if score_set.id is None:
        score_set.id = uuid.uuid4()
    return score_set.id


def _record_updates(
    session: Session,
    new_sets: set[ScoreSet],
    deleted_sets: set[ScoreSet],
    files: dict[ScoreSet, dict[str, list[str]]],
    lineup: dict[ScoreSet, dict[str, list[Any]]],
) -> None:
    """Records changed fields of score sets and pieces, changed files and lineup lines.

    :param session: Session of the flush.
    :param new_sets: Score sets created in this flush, they get no "updated" event.
    :param deleted_sets: Score sets deleted in this flush.
    :param files: Collects file changes per score set.
    :param lineup: Collects lineup changes per score set.
    """
    updates: dict[ScoreSet, dict[str, list[Any]]] = defaultdict(dict)
    for obj in session.dirty:
        if isinstance(obj, ScoreSet) and obj not in new_sets and obj not in deleted_sets:
            changed = _changes(obj, SCORE_SET_FIELDS)
            piece_history = inspect(obj).attrs["piece_id"].history
            if piece_history.deleted and piece_history.added:
                # The score set points to another piece by id. piece_for_editing sets only the
                # relationship, its copy on write shows up in the piece branch below; this one
                # covers code that sets piece_id itself
                old_piece = session.get(Piece, piece_history.deleted[0])
                new_piece = obj.piece or session.get(Piece, piece_history.added[0])
                before, after = _piece_values(old_piece), _piece_values(new_piece)
                for name in PIECE_FIELDS:
                    if before.get(name) != after.get(name):
                        changed[name] = [before.get(name), after.get(name)]
            if changed:
                updates[obj].update(changed)
        elif isinstance(obj, Piece) and session.is_modified(obj, include_collections=False):
            changed = _changes(obj, PIECE_FIELDS)
            if not changed:
                continue
            # A piece of the account may serve several score sets, each gets the event
            for score_set in session.scalars(select(ScoreSet).where(ScoreSet.piece_id == obj.id)):
                if score_set not in new_sets and score_set not in deleted_sets:
                    updates[score_set].update(changed)
        elif isinstance(obj, ScoreFile):
            changed = _changes(obj, {"instrument_id": "", "tuning": "", "part": "", "role": ""})
            score_set = _score_set_of(session, obj)
            if changed and score_set is not None and score_set not in deleted_sets:
                files[score_set]["changed"].append(_file_label(session, obj))
        elif isinstance(obj, ScoreSetLineupEntry):
            changed = _changes(obj, {"tuning": "", "parts": ""})
            score_set = _score_set_of(session, obj)
            if changed and score_set is not None and score_set not in deleted_sets:
                lineup[score_set]["changed"].append(_lineup_label(session, obj))
    for score_set, changed in updates.items():
        record_event(
            session,
            group_id=score_set.group_id,
            kind=SCORE_SET_KIND,
            object_id=score_set.id,
            event="updated",
            data={"changes": changed},
        )
    for score_set, lists in files.items():
        if lists.get("changed"):
            record_event(
                session,
                group_id=score_set.group_id,
                kind=SCORE_SET_KIND,
                object_id=score_set.id,
                event="files_changed",
                data={"files": sorted(lists.pop("changed"))},
            )
