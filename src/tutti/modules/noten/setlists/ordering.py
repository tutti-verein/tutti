# SPDX-License-Identifier: AGPL-3.0-or-later
"""Alphabetical order of repertoire folders and other setlists sorted by title (#408).

A setlist with ``sort_mode`` ``alphabetical`` keeps its pieces sorted by title within each block
between two headings; the headings stay where the user put them. The order is stored in the
``position`` of the entries rather than computed when reading, so every reader (print, exports,
the offline sync, the API) sees the same list without knowing about the mode.

Saving a setlist sorts it (``sort_entries``), and a ``before_flush`` listener sorts the setlists
again whose pieces got a new title or whose score set moved to another piece, whatever wrote
the change. Like the sync events this relies on rows being written through the session.
"""

import unicodedata
import uuid
from collections.abc import Callable, Sequence

from sqlalchemy import event, inspect, or_, select
from sqlalchemy.orm import Session, selectinload

from tutti.models import (
    Piece,
    ScoreSet,
    Setlist,
    SetlistEntry,
    SetlistEntryKind,
    SetlistSortMode,
)


def title_sort_key(title: str) -> str:
    """Builds a key that sorts titles the way a German reader expects.

    Case and accents are ignored and ``ß`` counts as ``ss``, so "Ärger" comes next to "Arger"
    and "über" next to "Uber", not after "Z".

    :param title: Title of a piece.
    :return: Key to compare titles with.
    """
    folded = title.strip().casefold().replace("ß", "ss")
    decomposed = unicodedata.normalize("NFKD", folded)
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def sort_in_blocks[T](
    items: Sequence[T],
    is_heading: Callable[[T], bool],
    key: Callable[[T], tuple],
) -> list[T]:
    """Sorts the pieces between two headings, the headings keep their place.

    :param items: Entries or drafts in their current order.
    :param is_heading: Whether an item is a heading.
    :param key: Sort key of a piece.
    :return: The items with every block of pieces sorted.
    """
    result: list[T] = []
    block: list[T] = []
    for item in items:
        if is_heading(item):
            result.extend(sorted(block, key=key))
            block = []
            result.append(item)
        else:
            block.append(item)
    result.extend(sorted(block, key=key))
    return result


def piece_key(piece: Piece, score_set_id: uuid.UUID | None) -> tuple:
    """Sort key of one piece in an alphabetical setlist.

    :param piece: Piece of the entry.
    :param score_set_id: Score set of the entry, the last tie-breaker so the order is stable.
    :return: Title, then composer, then the id.
    """
    return (
        title_sort_key(piece.title),
        title_sort_key(piece.composer or ""),
        str(score_set_id),
    )


def sort_entries(setlist: Setlist) -> None:
    """Renumbers the entries of an alphabetical setlist so their positions follow the titles.

    Only changed positions are written, so an unchanged setlist gets no new change number.

    :param setlist: Setlist with entries, score sets and pieces loaded; manual ones are skipped.
    """
    if setlist.sort_mode != SetlistSortMode.ALPHABETICAL:
        return
    ordered = sort_in_blocks(
        list(setlist.entries),
        lambda entry: entry.kind == SetlistEntryKind.HEADING,
        lambda entry: piece_key(entry.score_set.piece, entry.score_set_id),
    )
    for position, entry in enumerate(ordered):
        if entry.position != position:
            entry.position = position


def _changed_attribute(obj: object, *names: str) -> bool:
    """Tells whether one of the attributes has a pending change.

    :param obj: Mapped object of the flush.
    :param names: Attribute names to look at.
    :return: ``True`` when at least one of them changed.
    """
    attrs = inspect(obj).attrs
    return any(attrs[name].history.has_changes() for name in names)


def _touches_order(session: Session) -> tuple[set[uuid.UUID], set[uuid.UUID]]:
    """Collects what in the flush can change an alphabetical order.

    :param session: Session being flushed.
    :return: Ids of pieces with a new title or composer, and of score sets moved to another
        piece.
    """
    piece_ids: set[uuid.UUID] = set()
    score_set_ids: set[uuid.UUID] = set()
    for obj in session.dirty:
        if isinstance(obj, Piece) and _changed_attribute(obj, "title", "composer"):
            piece_ids.add(obj.id)
        elif isinstance(obj, ScoreSet) and _changed_attribute(obj, "piece_id", "piece"):
            score_set_ids.add(obj.id)
    return piece_ids, score_set_ids


@event.listens_for(Session, "before_flush")
def resort_after_rename(session: Session, flush_context, instances) -> None:  # noqa: ANN001
    """Sorts the alphabetical setlists again whose pieces were renamed in this flush.

    The query runs without autoflush, so it sees the stored piece of a score set; the entries
    then sort by the objects of the session, which carry the new titles. Two renames in the same
    group at the same moment may each sort without the other's title; the next save or rename
    puts the order right again.

    :param session: Session being flushed.
    :param flush_context: Unused.
    :param instances: Unused.
    """
    piece_ids, score_set_ids = _touches_order(session)
    if not piece_ids and not score_set_ids:
        return
    with session.no_autoflush:
        setlists = session.scalars(
            select(Setlist)
            .join(SetlistEntry, SetlistEntry.setlist_id == Setlist.id)
            .join(ScoreSet, ScoreSet.id == SetlistEntry.score_set_id)
            .where(
                or_(ScoreSet.piece_id.in_(piece_ids), ScoreSet.id.in_(score_set_ids)),
                Setlist.sort_mode == SetlistSortMode.ALPHABETICAL,
            )
            .distinct()
            .options(
                selectinload(Setlist.entries)
                .selectinload(SetlistEntry.score_set)
                .selectinload(ScoreSet.piece)
            )
        ).all()
        for setlist in setlists:
            sort_entries(setlist)
