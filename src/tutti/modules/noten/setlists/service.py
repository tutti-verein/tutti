# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setlist logic: rows for display and print, saving the edit page, played snapshots, sharing."""

import secrets
import uuid
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import date
from typing import Annotated, Any

from pydantic import StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from tutti.api.models import Shown
from tutti.change_seq import lock_groups
from tutti.clock import end_of_day
from tutti.date_limits import check_days
from tutti.fingerprint import fingerprint
from tutti.forscore.metadata import MAX_TEXT_LENGTH
from tutti.i18n import _
from tutti.input_limits import MAX_NAME_LENGTH, check_count, check_text
from tutti.models import (
    Account,
    AccountState,
    Group,
    ImportJob,
    ScoreSet,
    Setlist,
    SetlistEntry,
    SetlistEntryKind,
    SetlistKind,
    SetlistSortMode,
    SetlistStatus,
    SetlistType,
)
from tutti.models.base import utc_now
from tutti.modules.noten.setlists.hints import HINT_PREFIXES
from tutti.modules.noten.setlists.history import note_entry_changes
from tutti.modules.noten.setlists.ordering import piece_key, sort_entries, sort_in_blocks
from tutti.musical_keys import musical_summary
from tutti.web_links import safe_url


@dataclass(frozen=True)
class SetlistRow:
    """One printed line of a setlist, from live data or from a snapshot."""

    kind: SetlistEntryKind
    text: str | None = None
    entry_id: uuid.UUID | None = None
    number: int | None = None
    title: str | None = None
    composer: str | None = None
    arranger: str | None = None
    publisher: str | None = None
    gema_work_number: str | None = None
    duration_seconds: int | None = None
    archive_number: str | None = None
    # Tempo, time signature and key of the piece (#388); snapshots from before lack them
    tempo_bpm: int | None = None
    time_signature: str | None = None
    musical_key: str | None = None
    # Link to a recording of the score set (#530), offered in the print view; snapshots from before
    # lack it
    recording_url: str | None = None
    # Only known for live rows; the edit mode needs it, the snapshot does not keep it
    score_set_id: uuid.UUID | None = None

    @property
    def musical_summary(self) -> str:
        """Key, time signature and tempo in one line for the print view.

        :return: E.g. ``Es-Dur · 6/8 · 120 BPM``, empty when none is known.
        """
        return musical_summary(self.musical_key, self.time_signature, self.tempo_bpm)


def live_rows(setlist: Setlist) -> list[SetlistRow]:
    """Builds the rows from the current entries, numbering only the pieces.

    :param setlist: Setlist with entries, score sets and pieces loaded.
    :return: Rows in the order of the entries.
    """
    rows = []
    number = 0
    for entry in setlist.entries:
        if entry.kind == SetlistEntryKind.HEADING:
            rows.append(SetlistRow(kind=entry.kind, text=entry.text, entry_id=entry.id))
            continue

        number += 1
        piece = entry.score_set.piece
        rows.append(
            SetlistRow(
                kind=entry.kind,
                text=entry.text,
                entry_id=entry.id,
                number=number,
                title=piece.title,
                composer=piece.composer,
                arranger=piece.arranger,
                publisher=piece.publisher,
                gema_work_number=piece.gema_work_number,
                duration_seconds=piece.duration_seconds,
                archive_number=entry.score_set.archive_number,
                tempo_bpm=piece.tempo_bpm,
                time_signature=piece.time_signature,
                musical_key=piece.musical_key,
                recording_url=entry.score_set.recording_url,
                score_set_id=entry.score_set_id,
            )
        )
    return rows


def serialize_row(row: SetlistRow) -> dict[str, Any]:
    """Converts a row into JSON for the played snapshot.

    :param row: Row to store.
    :return: JSON-compatible values without the entry id.
    """
    values = asdict(row)
    values["kind"] = row.kind.value
    del values["entry_id"]
    del values["score_set_id"]
    return values


def deserialize_row(values: dict[str, Any]) -> SetlistRow:
    """Restores a row from the played snapshot.

    The recording link is checked again (#530): a snapshot can come from an account import, and
    the print view puts the link into an ``href``, so anything but an http or https address is
    dropped.

    :param values: Values as written by ``serialize_row``; snapshots from before #530 lack the
        recording.
    :return: The row.
    """
    return SetlistRow(
        **{
            **values,
            "kind": SetlistEntryKind(values["kind"]),
            "recording_url": safe_url(values.get("recording_url")),
        }
    )


def setlist_rows(setlist: Setlist) -> list[SetlistRow]:
    """Returns the rows to show: the snapshot of a played setlist, otherwise live data.

    :param setlist: Setlist with entries loaded.
    :return: Rows for display and print.
    """
    if setlist.status == SetlistStatus.PLAYED and setlist.played_snapshot is not None:
        return [deserialize_row(row) for row in setlist.played_snapshot["rows"]]
    return live_rows(setlist)


def total_duration(rows: Sequence[SetlistRow]) -> int:
    """Adds up the known durations of the rows.

    :param rows: Rows of a setlist.
    :return: Total in seconds, pieces without duration count as 0.
    """
    return sum(row.duration_seconds or 0 for row in rows)


def count_missing_durations(rows: Sequence[SetlistRow]) -> int:
    """Counts the pieces without duration, so the total can be marked as incomplete.

    :param rows: Rows of a setlist.
    :return: Number of pieces without duration.
    """
    return sum(
        1 for row in rows if row.kind == SetlistEntryKind.PIECE and row.duration_seconds is None
    )


@dataclass(frozen=True)
class SectionDuration:
    """Duration of one section of a setlist, a heading and the pieces up to the next one (#995)."""

    # Position of the heading in the rows, ``None`` for the pieces before the first heading
    row_index: int | None
    # Stored text of the heading, ``None`` for the leading section
    text: str | None
    piece_count: int
    duration_seconds: int
    missing_durations: int


def is_section_heading(row: SetlistRow) -> bool:
    """Tells whether a row starts a section of the setlist.

    Hint lines the forScore import writes into a draft (see ``hints``) are headings too, but they
    mark a piece that could not be placed and do not divide the programme.

    :param row: Row of a setlist.
    :return: ``True`` for a heading that is not a hint line.
    """
    return row.kind == SetlistEntryKind.HEADING and not (row.text or "").startswith(HINT_PREFIXES)


def section_durations(rows: Sequence[SetlistRow]) -> list[SectionDuration]:
    """Adds up the durations per section, so the blocks of an event can be checked one by one.

    A section runs from a heading to the next one. Pieces before the first heading form a leading
    section without heading, listed only when the setlist has a heading at all. Pieces without a
    duration add 0 and are counted in ``missing_durations``, as in ``total_duration``, so the
    durations of all sections add up to the total.

    :param rows: Rows of a setlist.
    :return: One entry per section in order; empty when the setlist has no heading.
    """
    sections: list[SectionDuration] = []
    start: int | None = None
    text: str | None = None
    pieces: list[SetlistRow] = []

    def close() -> None:
        """Appends the section collected so far, unless there is nothing in it."""
        if start is not None or pieces:
            sections.append(
                SectionDuration(
                    row_index=start,
                    text=text,
                    piece_count=len(pieces),
                    duration_seconds=total_duration(pieces),
                    missing_durations=count_missing_durations(pieces),
                )
            )

    for index, row in enumerate(rows):
        if is_section_heading(row):
            close()
            start, text, pieces = index, row.text, []
        elif row.kind == SetlistEntryKind.PIECE:
            pieces.append(row)
    close()
    return sections if any(section.row_index is not None for section in sections) else []


@dataclass(frozen=True)
class EntryDraft:
    """One line of a setlist as sent by the edit form, before it is saved.

    :param kind: Piece or heading.
    :param score_set_id: Score set of a piece, ``None`` for a heading.
    :param text: Text of a heading, ``None`` for a piece.
    """

    kind: SetlistEntryKind
    score_set_id: uuid.UUID | None = None
    text: str | None = None


# Name of a setlist in a form or a request, trimmed before its length counts (#1083)
SetlistName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1), Shown(max_length=MAX_NAME_LENGTH)
]
# Most lines of a setlist, as many as one read from forScore may have (#1233)
MAX_ENTRIES = 1000


class InvalidEntryError(ValueError):
    """An entry of the edit form is incomplete or points outside the group.

    :param message: Text for the user.
    :param field: Name of the field, for an entry the path to it (``entries.2.score_set_id``);
        ``None`` when it is about none.
    """

    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


class KindChangeError(ValueError):
    """A setlist was to become a repertoire folder or the other way round."""

    field = "kind"


class SetlistDayError(ValueError):
    """A day of a setlist lies outside of what the field takes (#1183).

    :param message: Text for the user.
    :param field: ``event_date`` or ``expires_on``.
    """

    def __init__(self, message: str, field: str) -> None:
        super().__init__(message)
        self.field = field


@dataclass(frozen=True)
class SetlistDetails:
    """Details of a setlist as entered in the form or sent to the API.

    :param name: Name, already stripped.
    :param kind: ``event``, or ``repertoire`` for a folder.
    :param event_date: Date of the event; ignored for a folder.
    :param location: Place of the event; ignored for a folder.
    :param sort_mode: Order of the pieces; other setlists than folders stay manual.
    :param type: Type of the event, a type of the group of the setlist (#853); required for an
        event, ignored for a folder.
    """

    name: str
    kind: SetlistKind
    event_date: date | None = None
    location: str | None = None
    sort_mode: SetlistSortMode = SetlistSortMode.MANUAL
    type: SetlistType | None = None


class SetlistChangedError(Exception):
    """Somebody else saved the setlist since the caller read it; the message is German."""

    api_code = "version_conflict"


class SetlistGoneError(Exception):
    """Somebody else deleted the setlist since the caller read it."""


def setlist_version(setlist: Setlist) -> str:
    """Condenses what a save replaces, so that a client notices the save of somebody else (#1083).

    Not ``change_seq``: that also rises when a piece or a type is renamed, which no save of the
    setlist would undo. For the same reason the order inside a block does not count in an
    alphabetical setlist, it follows the titles.

    :param setlist: Setlist with entries loaded.
    :return: A short fingerprint of details, state, entries and recordings.
    """
    entries = sorted(setlist.entries, key=lambda entry: entry.position)
    if setlist.sort_mode == SetlistSortMode.ALPHABETICAL:
        entries = sort_in_blocks(
            entries,
            lambda entry: entry.kind == SetlistEntryKind.HEADING,
            lambda entry: (str(entry.score_set_id),),
        )
    content = [
        setlist.name,
        setlist.kind.value,
        str(setlist.type_id),
        str(setlist.event_date),
        setlist.location,
        setlist.sort_mode.value,
        setlist.status.value,
        setlist.recordings,
        [[entry.kind.value, str(entry.score_set_id), entry.text] for entry in entries],
    ]
    return fingerprint(content)


def lock_setlist(db: Session, setlist: Setlist, version: str | None = None) -> None:
    """Lets one save of a setlist after the other through and reads it as it is by then (#1083).

    Call it before the first change: two saves at the same time would each delete the old entries
    and add their own, and both lists would stay. The lock is the one of the group, which every
    save takes anyway for its change number; locking the setlist first could deadlock with a
    change of a piece, which numbers its setlists while holding the group.

    :param db: Database session; the lock ends with its transaction.
    :param setlist: The setlist, refreshed with its entries.
    :param version: ``setlist_version`` the caller saw, ``None`` to skip the comparison.
    :raises SetlistGoneError: When the setlist is gone.
    :raises SetlistChangedError: When it no longer has this version.
    """
    lock_groups(db, [setlist.group_id])
    found = db.scalar(
        select(Setlist)
        .where(Setlist.id == setlist.id)
        .options(
            selectinload(Setlist.entries)
            .selectinload(SetlistEntry.score_set)
            .selectinload(ScoreSet.piece)
        )
        .execution_options(populate_existing=True)
    )
    if found is None:
        raise SetlistGoneError
    if version is not None and setlist_version(found) != version:
        raise SetlistChangedError(
            _(
                "Die Setlist hat sich inzwischen geändert. Bitte lade sie neu und prüfe deine "
                "Änderungen."
            )
        )


def lock_imports(db: Session, setlist: Setlist) -> None:
    """Locks the imports a setlist waits for, before ``lock_setlist`` and its deletion.

    The deletion empties their link to the setlist. Whoever confirms one holds its row first and
    takes the group afterwards, so the same order here (#1085).

    :param db: Database session; the locks end with its transaction.
    :param setlist: The setlist about to be deleted.
    """
    db.execute(
        select(ImportJob.id)
        .where(ImportJob.setlist_id == setlist.id)
        .order_by(ImportJob.id)
        .with_for_update()
    )


def is_repertoire(setlist: Setlist) -> bool:
    """Tells whether a setlist is a repertoire folder (#408).

    :param setlist: Setlist to look at.
    :return: ``True`` for a folder of the current repertoire.
    """
    return setlist.kind == SetlistKind.REPERTOIRE


def apply_details(setlist: Setlist, details: SetlistDetails) -> None:
    """Writes the details into a setlist without committing.

    A folder has no date or location; an event setlist is always in manual order, since its
    order is the running order of the event. Switching to alphabetical order sorts the entries
    at once, so call this with the entries loaded.

    :param setlist: New setlist, or a planned one; its entries are loaded when not yet there.
    :param details: Details to write.
    :raises KindChangeError: When a saved setlist would become a folder or the other way round;
        a folder lists each piece once and has no running order, so the kind is fixed. Its type
        may change, for as long as the setlist is planned; date, place and entries stay.
    :raises SetlistDayError: When the date of the event is out of range; nothing is written.
    :raises InputLimitError: When name or place are too long; nothing is written.
    :raises ValueError: When an event comes without a type.
    """
    if setlist.kind is not None and (setlist.kind == SetlistKind.REPERTOIRE) != (
        details.kind == SetlistKind.REPERTOIRE
    ):
        raise KindChangeError(_("Eine Mappe bleibt eine Mappe, eine Setlist bleibt eine Setlist."))
    if details.kind == SetlistKind.EVENT and details.type is None:
        raise ValueError("An event setlist needs a type")
    check_text("name", _("Name"), details.name, stored=setlist.name)
    if details.kind != SetlistKind.REPERTOIRE:
        check_text("location", _("Ort"), details.location, stored=setlist.location)
        check_days(SetlistDayError, setlist, event_date=details.event_date)
    setlist.name = details.name
    setlist.kind = details.kind
    if details.kind == SetlistKind.REPERTOIRE:
        setlist.type = None
        setlist.type_id = None
        setlist.event_date = None
        setlist.location = None
        setlist.sort_mode = details.sort_mode
    else:
        setlist.type = details.type
        setlist.event_date = details.event_date
        setlist.location = details.location
        setlist.sort_mode = SetlistSortMode.MANUAL
    if setlist.id is not None:
        sort_entries(setlist)


def parse_entry_drafts(kinds: Sequence[str], values: Sequence[str]) -> list[EntryDraft]:
    """Turns the paired form fields of the edit page into drafts, in their order.

    :param kinds: ``piece`` or ``heading`` per line.
    :param values: Score set id of a piece or the text of a heading, per line.
    :return: Drafts in display order.
    :raises InvalidEntryError: When the lists differ in length, a kind is unknown, a piece has
        no valid id or a heading has no text.
    """
    if len(kinds) != len(values):
        raise InvalidEntryError(_("Die Einträge sind unvollständig."), "entry_value")
    drafts: list[EntryDraft] = []
    for line, (kind, value) in enumerate(zip(kinds, values, strict=True)):
        if kind == SetlistEntryKind.HEADING.value:
            text = value.strip()
            if not text:
                raise InvalidEntryError(
                    _("Eine Überschrift braucht einen Text."), f"entry_value.{line}"
                )
            drafts.append(EntryDraft(SetlistEntryKind.HEADING, text=text))
        elif kind == SetlistEntryKind.PIECE.value:
            try:
                drafts.append(EntryDraft(SetlistEntryKind.PIECE, score_set_id=uuid.UUID(value)))
            except ValueError as error:
                raise InvalidEntryError(
                    _("Ein Stück ist nicht mehr vorhanden."), f"entry_value.{line}"
                ) from error
        else:
            raise InvalidEntryError(_("Unbekannte Art von Eintrag."), f"entry_kind.{line}")
    return drafts


def _entry_key(kind: SetlistEntryKind, score_set_id: uuid.UUID | None, text: str | None) -> tuple:
    """Identifies a line across a save, to keep the date it was added.

    :param kind: Piece or heading.
    :param score_set_id: Score set of a piece.
    :param text: Text of a heading.
    :return: The score set for a piece, the text for a heading.
    """
    if kind == SetlistEntryKind.PIECE:
        return (kind, score_set_id)
    return (kind, text)


def check_entries(setlist: Setlist, drafts: Sequence[EntryDraft]) -> None:
    """Refuses entered lines that are incomplete, too many or too long (#1233).

    Not part of ``replace_entries``: a template or copy takes what is stored already.

    :param setlist: The setlist with its stored entries loaded.
    :param drafts: The lines entered.
    :raises InvalidEntryError: When a heading has no text or a piece no score set.
    :raises InputLimitError: At ``entries`` or the text of one of them.
    """
    for place, draft in enumerate(drafts):
        if draft.kind == SetlistEntryKind.HEADING and not draft.text:
            raise InvalidEntryError(
                _("Eine Überschrift braucht einen Text."), f"entries.{place}.text"
            )
        if draft.kind == SetlistEntryKind.PIECE and draft.score_set_id is None:
            raise InvalidEntryError(
                _("Ein Stück braucht einen Notensatz."), f"entries.{place}.score_set_id"
            )
    check_count("entries", len(drafts), MAX_ENTRIES, stored=len(setlist.entries))
    kept = {entry.text for entry in setlist.entries}
    for place, draft in enumerate(drafts):
        if draft.text not in kept:
            check_text(f"entries.{place}.text", _("Überschrift"), draft.text, MAX_TEXT_LENGTH)


def replace_entries(db: Session, setlist: Setlist, drafts: Sequence[EntryDraft]) -> None:
    """Replaces all entries of a planned setlist with the drafts, without committing.

    The edit page sends the whole setlist on "Speichern", so order, added and removed lines are
    saved together or not at all. A line that was there before keeps the date it was added, so
    an export can offer the pieces new since a date. A folder lists each score set once, and an
    alphabetical setlist is sorted before it is stored.

    :param db: Database session; the caller commits, so everything of a save counts or nothing.
    :param setlist: Planned setlist with entries loaded; an existing one after ``lock_setlist``.
    :param drafts: New entries in display order.
    :raises InvalidEntryError: When a piece points to a score set of another group or to one
        that no longer exists, or a folder would list a score set twice; nothing is changed then.
    """
    piece_ids = [draft.score_set_id for draft in drafts if draft.score_set_id is not None]
    # A piece is not deleted between this look and the save, both hold the group (#1085)
    lock_groups(db, [setlist.group_id])
    if is_repertoire(setlist) and len(piece_ids) != len(set(piece_ids)):
        places = [place for place, draft in enumerate(drafts) if draft.score_set_id is not None]
        again = next(n for n, piece_id in enumerate(piece_ids) if piece_id in piece_ids[:n])
        raise InvalidEntryError(
            _("Jeder Notensatz steht nur einmal in einer Mappe."),
            f"entries.{places[again]}.score_set_id",
        )
    # No autoflush: it would write the field changes of the setlist before the history has been
    # told about the entries, and the save would give two events
    with db.no_autoflush:
        score_sets = {
            score_set.id: score_set
            for score_set in db.scalars(
                select(ScoreSet)
                .where(ScoreSet.id.in_(set(piece_ids)), ScoreSet.group_id == setlist.group_id)
                .options(selectinload(ScoreSet.piece))
            )
        }
    if gone := set(piece_ids) - score_sets.keys():
        place = next(n for n, draft in enumerate(drafts) if draft.score_set_id in gone)
        raise InvalidEntryError(
            _("Ein Stück ist nicht mehr vorhanden."), f"entries.{place}.score_set_id"
        )

    if setlist.sort_mode == SetlistSortMode.ALPHABETICAL:
        drafts = sort_in_blocks(
            drafts,
            lambda draft: draft.kind == SetlistEntryKind.HEADING,
            lambda draft: piece_key(score_sets[draft.score_set_id].piece, draft.score_set_id),
        )

    # The history gets the counted difference; the two flushes below could not compare them
    note_entry_changes(
        db,
        setlist,
        [_entry_key(entry.kind, entry.score_set_id, entry.text) for entry in setlist.entries],
        [_entry_key(draft.kind, draft.score_set_id, draft.text) for draft in drafts],
        ordered=setlist.sort_mode == SetlistSortMode.MANUAL,
    )
    added: dict[tuple, Any] = {}
    for entry in setlist.entries:
        added.setdefault(_entry_key(entry.kind, entry.score_set_id, entry.text), entry.added_at)
        db.delete(entry)
    # The old rows go before the new ones arrive, their positions are taken
    db.flush()
    now = utc_now()
    for position, draft in enumerate(drafts):
        db.add(
            SetlistEntry(
                group_id=setlist.group_id,
                setlist_id=setlist.id,
                position=position,
                kind=draft.kind,
                score_set_id=draft.score_set_id,
                text=draft.text,
                added_at=added.get(_entry_key(draft.kind, draft.score_set_id, draft.text), now),
            )
        )
    db.flush()
    db.expire(setlist, ["entries"])


def draft_rows(db: Session, group_id: uuid.UUID, drafts: Sequence[EntryDraft]) -> list[SetlistRow]:
    """Builds the rows of the edit page from what the form sent, for a save that was refused.

    :param db: Database session.
    :param group_id: Group of the setlist.
    :param drafts: Lines of the form.
    :return: Rows in the order of the drafts; a piece without score set in the group is left out.
    """
    ids = {draft.score_set_id for draft in drafts if draft.score_set_id is not None}
    score_sets = {
        score_set.id: score_set
        for score_set in db.scalars(
            select(ScoreSet)
            .where(ScoreSet.id.in_(ids), ScoreSet.group_id == group_id)
            .options(selectinload(ScoreSet.piece))
        )
    }
    rows = []
    for draft in drafts:
        if draft.kind == SetlistEntryKind.HEADING:
            rows.append(SetlistRow(kind=draft.kind, text=draft.text))
        elif draft.score_set_id in score_sets:
            piece = score_sets[draft.score_set_id].piece
            rows.append(
                SetlistRow(
                    kind=draft.kind,
                    title=piece.title,
                    composer=piece.composer,
                    duration_seconds=piece.duration_seconds,
                    score_set_id=draft.score_set_id,
                )
            )
    return rows


class NotPlayableError(ValueError):
    """A repertoire folder was to be marked as played."""


def mark_played(db: Session, setlist: Setlist) -> None:
    """Marks a setlist as played and freezes its rows in a snapshot.

    :param db: Database session, committed at the end.
    :param setlist: Planned setlist after ``lock_setlist``, so no save slips in behind it.
    :raises NotPlayableError: For a repertoire folder, which belongs to no single event.
    """
    if is_repertoire(setlist):
        raise NotPlayableError(_("Eine Mappe wird nicht gespielt, nur eine Setlist."))
    setlist.played_snapshot = {"rows": [serialize_row(row) for row in live_rows(setlist)]}
    setlist.status = SetlistStatus.PLAYED
    setlist.played_at = utc_now()
    db.commit()


def reopen(db: Session, setlist: Setlist) -> None:
    """Makes a played setlist editable again; the snapshot is replaced when played again.

    :param db: Database session, committed at the end.
    :param setlist: Played setlist.
    """
    setlist.status = SetlistStatus.PLANNED
    db.commit()


def grant_share(
    db: Session, setlist: Setlist, expires_on: date | None, *, show_recordings: bool = False
) -> None:
    """Creates a share link; always a new token, so an old link stops working at once.

    :param db: Database session, committed at the end.
    :param setlist: Setlist to share.
    :param expires_on: Last day the link works, ``None`` for no expiry.
    :param show_recordings: Whether the public page shows the recordings of the setlist (#778);
        off unless chosen, since a recording may be unlisted on the video platform.
    :raises SetlistDayError: When the last day is out of range; the old link stays.
    """
    check_days(SetlistDayError, expires_on=expires_on)
    setlist.share_token = secrets.token_urlsafe(32)
    setlist.share_expires_at = end_of_day(expires_on) if expires_on else None
    setlist.share_show_recordings = show_recordings
    db.commit()


def revoke_share(db: Session, setlist: Setlist) -> None:
    """Removes the share link of a setlist.

    :param db: Database session, committed at the end.
    :param setlist: Shared setlist.
    """
    setlist.share_token = None
    setlist.share_expires_at = None
    setlist.share_show_recordings = False
    db.commit()


def share_link(base_url: str, setlist: Setlist) -> str | None:
    """Builds the public address of the share link of a setlist.

    :param base_url: ``BASE_URL`` of the app.
    :param setlist: The setlist.
    :return: The address, ``None`` while the setlist has no share link.
    """
    if not setlist.share_token:
        return None
    return f"{base_url.rstrip('/')}/s/{setlist.share_token}"


def find_shared_setlist(db: Session, token: str) -> Setlist | None:
    """Looks up the setlist of a share token, as long as it has not expired.

    :param db: Database session.
    :param token: Token from the share link.
    :return: Setlist with entries loaded, or ``None`` when the link is not valid.
    """
    setlist = db.scalar(
        select(Setlist)
        .where(Setlist.share_token == token)
        .options(
            selectinload(Setlist.entries)
            .selectinload(SetlistEntry.score_set)
            .selectinload(ScoreSet.piece)
        )
    )
    if setlist is None:
        return None
    if (
        db.scalar(
            select(Account.state)
            .join(Group, Group.account_id == Account.id)
            .where(Group.id == setlist.group_id)
        )
        == AccountState.DELETION
    ):
        return None
    if setlist.share_expires_at is not None and setlist.share_expires_at <= utc_now():
        return None
    return setlist
