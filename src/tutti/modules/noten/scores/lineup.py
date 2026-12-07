# SPDX-License-Identifier: AGPL-3.0-or-later
"""The lineup of a score set and the status calculated from it.

A lineup says which parts a complete score set has: an instrument in a tuning and its parts
(``Klarinette`` in ``B`` with the parts 1, 2, 3 and Solo; #282). With a lineup the status of the
score set (complete, incomplete, missing) follows from the files and is kept up to date whenever
files or lineup change; ``refresh_status`` does that. Without a lineup nothing here changes the
status, an editor sets it by hand as before.

A file counts for a line when instrument and tuning agree (a file or line without tuning agrees
with every tuning, ``tutti.parts.same_tuning``). A file without part counts for every part of
the line (a PDF with all clarinet parts), "1+2" counts for 1 and 2, the same rules the member's
own parts use (``is_own_file``). A line without parts is there as soon as any file of it exists,
whatever part it carries.
"""

import re
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.i18n import _, ngettext
from tutti.models import Instrument, ScoreFile, ScoreSet, ScoreSetLineupEntry, ScoreSetStatus
from tutti.parts import (
    PartError,
    clean_part,
    clean_tuning,
    covered_parts,
    is_number,
    part_sort_key,
    same_tuning,
    tuning_sort_key,
)

MAX_PART_COUNT = 99


class LineupError(ValueError):
    """The lineup is invalid; the message is German and meant for the editor."""


def parts_from_count(count: int) -> list[str]:
    """Turns the part count of API v1 and the older forms into designations.

    :param count: Number of numbered parts, 1 to 99.
    :return: ``[]`` for one part, otherwise "1" to the count.
    """
    return [] if count <= 1 else [str(number) for number in range(1, count + 1)]


def parse_parts(text: str, count: int | None = None) -> list[str]:
    """Reads the parts of a lineup line as typed in the form.

    :param text: Designations separated by commas or semicolons ("1, 2, 3, Solo"); a single
        number means that many numbered parts ("3" is 1, 2 and 3).
    :param count: Part count of older forms, used when ``text`` is empty.
    :return: The designations, ``[]`` for one part; checked later by ``set_lineup``.
    """
    pieces = [piece.strip() for piece in re.split(r"[,;]", text) if piece.strip()]
    if not pieces:
        return parts_from_count(count or 1)
    if len(pieces) == 1 and is_number(pieces[0]):
        return parts_from_count(min(int(pieces[0]), MAX_PART_COUNT + 1))
    return pieces


@dataclass(frozen=True)
class LineupInput:
    """One wanted line of a lineup.

    :param instrument_id: The instrument.
    :param tuning: Its tuning, ``None`` for none (scores never have one).
    :param parts: Part designations, empty for one part.
    """

    instrument_id: uuid.UUID
    tuning: str | None = None
    parts: Sequence[str] = ()


def entry_files(entry: ScoreSetLineupEntry, files: Iterable[ScoreFile]) -> list[ScoreFile]:
    """Picks the files that count for a line of the lineup.

    :param entry: The line.
    :param files: Files of the score set.
    :return: Files of the same instrument whose tuning agrees.
    """
    return [
        f
        for f in files
        if f.instrument_id == entry.instrument_id and same_tuning(f.tuning, entry.tuning)
    ]


@dataclass(frozen=True)
class LineupGap:
    """How well the files fill one line of the lineup.

    :param entry: The line of the lineup.
    :param missing: Parts that are not there yet (``["1"]`` for a missing one-part line).
    """

    entry: ScoreSetLineupEntry
    missing: list[str] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        """Tells whether every part of the line is there.

        :return: ``True`` without missing parts.
        """
        return not self.missing

    @property
    def description(self) -> str:
        """Names what is missing, for the detail page.

        :return: ``""`` when complete, otherwise like ``Stimme 2, Solo fehlen``.
        """
        if self.complete:
            return ""
        if not self.entry.parts:
            return _("fehlt")
        names = ", ".join(self.missing)
        return ngettext("Stimme {names} fehlt", "Stimmen {names} fehlen", len(self.missing)).format(
            names=names
        )


def lineup_gaps(score_set: ScoreSet) -> list[LineupGap]:
    """Compares the lineup with the files of the score set.

    :param score_set: Score set with ``lineup`` and ``files`` loaded.
    :return: One gap per line, in the order of a score (``Instrument.sort_order``, tuning).
    """
    gaps = []
    entries = sorted(
        score_set.lineup,
        key=lambda e: (e.instrument.sort_order, e.instrument.name, tuning_sort_key(e.tuning)),
    )
    for entry in entries:
        files = entry_files(entry, score_set.files)
        if not entry.parts:
            missing = [] if files else ["1"]
        elif any(f.part is None for f in files):
            missing = []
        else:
            present: set[str] = set()
            for score_file in files:
                present |= covered_parts(score_file.part)
            missing = [part for part in entry.parts if part.lower() not in present]
        gaps.append(LineupGap(entry, missing))
    return gaps


def lineup_status(score_set: ScoreSet) -> ScoreSetStatus | None:
    """Calculates the status a lineup gives to a score set.

    :param score_set: Score set with ``lineup`` and ``files`` loaded.
    :return: ``None`` without a lineup, ``COMPLETE`` when every part is there, ``MISSING`` when no
        file of any lineup instrument exists, otherwise ``INCOMPLETE``.
    """
    gaps = lineup_gaps(score_set)
    if not gaps:
        return None
    if all(gap.complete for gap in gaps):
        return ScoreSetStatus.COMPLETE
    wanted = {gap.entry.instrument_id for gap in gaps}
    if not any(f.instrument_id in wanted for f in score_set.files):
        return ScoreSetStatus.MISSING
    return ScoreSetStatus.INCOMPLETE


def refresh_status(db: Session, score_set: ScoreSet) -> None:
    """Brings the status in line with the lineup, if there is one, and commits a change.

    Call it after files or the lineup were committed. The relations are loaded again, so rows
    added in this session count.

    :param db: Database session.
    :param score_set: The score set that changed.
    """
    db.expire(score_set, ["files", "lineup"])
    status = lineup_status(score_set)
    if status is not None and status != score_set.status:
        score_set.status = status
        db.commit()


def _check_line(line: LineupInput, instrument: Instrument) -> tuple[str | None, list[str]]:
    """Checks tuning and parts of one wanted line.

    :param line: The wanted line.
    :param instrument: Its instrument.
    :return: Tuning and parts as stored: none for a score, parts once each in part order.
    :raises LineupError: for a tuning or part that is too long, or more than 99 parts.
    """
    if instrument.is_score:
        return None, []
    try:
        tuning = clean_tuning(line.tuning)
        parts: list[str] = []
        for raw in line.parts:
            part = clean_part(raw)
            if part is not None and part.lower() not in {p.lower() for p in parts}:
                parts.append(part)
    except PartError as error:
        raise LineupError(str(error)) from None
    if len(parts) > MAX_PART_COUNT:
        raise LineupError(
            _("Eine Zeile der Besetzung hat höchstens {max} Stimmen.").format(max=MAX_PART_COUNT)
        )
    # One part called "1" is the same as one unnamed part
    if parts == ["1"]:
        parts = []
    return tuning, sorted(parts, key=part_sort_key)


def set_lineup(db: Session, score_set: ScoreSet, wanted: Iterable[LineupInput]) -> None:
    """Replaces the lineup of a score set, updates the status and commits.

    An empty list removes the lineup, the status then stays as it is and is set by hand again.

    :param db: Database session.
    :param score_set: Score set of the editor's group.
    :param wanted: The new lines. An instrument may appear once per tuning.
    :raises LineupError: For an unknown instrument, an instrument and tuning twice, a tuning or
        part that is too long or more than 99 parts in a line.
    """
    wanted = list(wanted)
    ids = {line.instrument_id for line in wanted}
    instruments = {i.id: i for i in db.scalars(select(Instrument).where(Instrument.id.in_(ids)))}
    lines: list[ScoreSetLineupEntry] = []
    seen: set[tuple[uuid.UUID, str]] = set()
    for line in wanted:
        instrument = instruments.get(line.instrument_id)
        if instrument is None:
            raise LineupError(_("Das Instrument gibt es nicht."))
        tuning, parts = _check_line(line, instrument)
        key = (instrument.id, (tuning or "").lower())
        if key in seen:
            raise LineupError(
                _("Jedes Instrument darf je Stimmung nur einmal in der Besetzung stehen.")
            )
        seen.add(key)
        lines.append(ScoreSetLineupEntry(instrument_id=instrument.id, tuning=tuning, parts=parts))
    score_set.lineup.clear()
    db.flush()  # the unique key must not see old and new rows of an instrument together
    score_set.lineup.extend(lines)
    db.commit()
    refresh_status(db, score_set)


def lineup_from_files(score_set: ScoreSet) -> list[LineupInput]:
    """Derives a lineup from the parts a score set has now.

    One line per instrument and tuning. Numbered parts fill up from 1 to the highest number (a
    gap shows as missing), other designations ("Solo") are taken as they are; files without part
    give a line without parts. Files without instrument are left out.

    :param score_set: Score set with ``files`` loaded.
    :return: Lines in the order of a score.
    """
    found: dict[tuple[uuid.UUID, str], tuple[Instrument, str | None, set[str]]] = {}
    for score_file in score_set.files:
        instrument = score_file.instrument
        if instrument is None:
            continue
        tuning = None if instrument.is_score else score_file.tuning
        key = (instrument.id, (tuning or "").lower())
        entry = found.setdefault(key, (instrument, tuning, set()))
        if not instrument.is_score and score_file.part is not None:
            entry[2].update(
                covered_parts(score_file.part) - {score_file.part.lower()} or {score_file.part}
            )
    lines = []
    for instrument, tuning, raw_parts in found.values():
        # Numbers fill up from 1; one beyond the most a line has stays a name of its own
        numbers = [int(p) for p in raw_parts if is_number(p) and int(p) <= MAX_PART_COUNT]
        words = [p for p in raw_parts if not (is_number(p) and int(p) <= MAX_PART_COUNT)]
        parts = [str(n) for n in range(1, max(numbers) + 1)] if numbers else []
        parts += sorted(words, key=str.lower)
        if parts == ["1"]:
            parts = []
        lines.append((instrument, LineupInput(instrument.id, tuning, parts)))
    lines.sort(key=lambda pair: (pair[0].sort_order, pair[0].name, tuning_sort_key(pair[1].tuning)))
    return [line for _, line in lines]
