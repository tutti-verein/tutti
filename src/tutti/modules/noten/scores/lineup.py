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

``parts_overview`` merges lineup and files into the groups of the detail page (#731): one group per
lineup line with its files, the rest under "Sonstiges".
"""

import re
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.i18n import _, ngettext
from tutti.models import Instrument, ScoreFile, ScoreSet, ScoreSetLineupEntry, ScoreSetStatus
from tutti.modules.noten.scores.service import is_own_file
from tutti.parts import (
    OwnPart,
    PartError,
    clean_part,
    clean_tuning,
    covered_parts,
    describe,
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


@dataclass(frozen=True)
class PartsGroup:
    """One group of the parts overview: a lineup line (or an instrument) with its files.

    :param gap: The lineup line with what is missing, ``None`` for "Sonstiges" and without a lineup.
    :param title: Heading, e.g. ``Klarinette in B`` or ``Sonstiges``.
    :param files: The files of the group in score order.
    :param is_own: Whether the group holds one of the member's parts or instruments.
    :param open: Whether the group is unfolded on first view.
    :param other: ``True`` for the group of files that match no lineup line.
    :param anchor: HTML id of the group, target of "Abgedeckt durch" links.
    :param covered_by: ``(title, anchor)`` of other groups whose files also satisfy this line; only
        set for a line without files of its own (an untuned PDF counts for B and Es alike but is
        shown once).
    """

    gap: LineupGap | None
    title: str
    files: list[ScoreFile]
    is_own: bool
    open: bool
    other: bool = False
    anchor: str = ""
    covered_by: list[tuple[str, str]] = field(default_factory=list)


@dataclass(frozen=True)
class PartsOverview:
    """The parts of a score set grouped for the detail page.

    :param groups: The groups in the order of a score, "Sonstiges" last.
    :param has_lineup: Whether the score set has a lineup.
    :param complete: Whether the lineup is complete (every line has all its parts).
    :param instrument_count: Number of lineup lines.
    :param part_count: Number of parts the lineup asks for (a line without parts counts one).
    """

    groups: list[PartsGroup]
    has_lineup: bool
    complete: bool
    instrument_count: int
    part_count: int


def _entry_is_own(entry: ScoreSetLineupEntry, own_instruments: Iterable[OwnPart]) -> bool:
    """Tells whether a lineup line is an instrument the member plays.

    :param entry: Line of the lineup.
    :param own_instruments: Instruments the member plays.
    :return: ``True`` when instrument and tuning agree with one of them.
    """
    return any(
        own.instrument_id == entry.instrument_id and same_tuning(own.tuning, entry.tuning)
        for own in own_instruments
    )


def _line_for_file(score_file: ScoreFile, entries: Sequence[ScoreSetLineupEntry]) -> int | None:
    """Finds the lineup line a file is shown under; an exact tuning wins over a missing one.

    :param score_file: The file.
    :param entries: Lines in display order.
    :return: Index of the line, ``None`` when no line takes the file.
    """
    matching = [i for i, e in enumerate(entries) if score_file in entry_files(e, [score_file])]
    for index in matching:
        if (entries[index].tuning or "").lower() == (score_file.tuning or "").lower():
            return index
    return matching[0] if matching else None


def parts_overview(
    score_set: ScoreSet,
    files: Iterable[ScoreFile],
    own_instruments: Sequence[OwnPart],
    *,
    only_own: bool = False,
    open_file: uuid.UUID | None = None,
) -> PartsOverview:
    """Groups the files of a score set by lineup line for the detail page.

    With a lineup every line is a group (with its status), files that fit no line form "Sonstiges".
    Without a lineup the files are grouped by instrument and tuning. A group is open when parts
    are missing or when it is one of the member's own; without a lineup and without own
    instruments all groups are open. Each file appears in exactly one group.

    :param score_set: Score set with ``lineup`` and ``files`` loaded (the status uses all files).
    :param files: The files to show, usually the visible ones in score order.
    :param own_instruments: Instruments the member plays.
    :param only_own: Keep only groups with files or lineup lines of the member's own instruments.
    :param open_file: A file whose group must be unfolded (after editing it, so the anchor works).
    :return: The groups and the figures for the summary line.
    """
    shown = sorted(files, key=lambda f: f.sort_key)
    gaps = lineup_gaps(score_set)
    entries = [gap.entry for gap in gaps]
    buckets: list[list[ScoreFile]] = [[] for _gap in gaps]
    rest: list[ScoreFile] = []
    for score_file in shown:
        index = _line_for_file(score_file, entries)
        (rest if index is None else buckets[index]).append(score_file)

    def forced_open(bucket: list[ScoreFile]) -> bool:
        return open_file is not None and any(f.id == open_file for f in bucket)

    groups: list[PartsGroup] = []
    for index, (gap, bucket) in enumerate(zip(gaps, buckets, strict=True)):
        own = _entry_is_own(gap.entry, own_instruments) or any(
            is_own_file(f, own_instruments) for f in bucket
        )
        if only_own and not own:
            continue
        title = describe(gap.entry.instrument.name, gap.entry.tuning)
        covered_by: list[tuple[str, str]] = []
        if not bucket:
            for other_index, other_bucket in enumerate(buckets):
                if other_index != index and any(entry_files(gap.entry, [f]) for f in other_bucket):
                    other_entry = gaps[other_index].entry
                    covered_by.append(
                        (
                            describe(other_entry.instrument.name, other_entry.tuning),
                            f"parts-group-{other_index}",
                        )
                    )
        groups.append(
            PartsGroup(
                gap,
                title,
                bucket,
                own,
                own or not gap.complete or forced_open(bucket),
                anchor=f"parts-group-{index}",
                covered_by=covered_by,
            )
        )

    if gaps:
        if rest:
            own = any(is_own_file(f, own_instruments) for f in rest)
            if own or not only_own:
                groups.append(
                    PartsGroup(
                        None,
                        _("Sonstiges"),
                        rest,
                        own,
                        own or forced_open(rest),
                        other=True,
                        anchor="parts-group-other",
                    )
                )
    else:
        loose: dict[tuple[str, str], list[ScoreFile]] = {}
        for score_file in rest:
            key = (str(score_file.instrument_id or ""), (score_file.tuning or "").lower())
            loose.setdefault(key, []).append(score_file)
        for number, bucket in enumerate(loose.values()):
            first = bucket[0]
            own = any(is_own_file(f, own_instruments) for f in bucket)
            if first.instrument is None:
                title, other = _("Sonstiges"), True
            else:
                title, other = describe(first.instrument.name, first.tuning), False
            groups.append(
                PartsGroup(
                    None,
                    title,
                    bucket,
                    own,
                    own or not own_instruments or forced_open(bucket),
                    other,
                    anchor=f"parts-group-{number}",
                )
            )
        groups.sort(key=lambda g: g.other)  # stable: "Sonstiges" last

    return PartsOverview(
        groups=groups,
        has_lineup=bool(gaps),
        complete=bool(gaps) and all(g.complete for g in gaps),
        instrument_count=len(gaps),
        part_count=sum(max(len(g.entry.parts), 1) for g in gaps),
    )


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
