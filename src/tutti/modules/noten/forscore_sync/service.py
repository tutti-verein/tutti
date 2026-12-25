# SPDX-License-Identifier: AGPL-3.0-or-later
"""Comparison of a forScore backup or setlist with the score sets of a group (#391).

A musician's forScore knows tempo, key, time signature, genre, keywords, duration, difficulty and
arranger of many pieces the group already has in Tutti, and the setlists the musician played.
``analyze`` works out what would change, without changing anything:

1. Only the PDFs of the chosen library count (``Selection``), plus those the chosen setlists
   point to. A backup holds the libraries of every ensemble the musician plays in.
2. The part is cut off each title (``split_part`` with the instrument names and synonyms of the
   account), the PDFs of one piece (the parts) become one ``Work``; their fields are merged.
3. Each work is looked up among the score sets of the group by similarity of title and composer.
   A clear hit is taken, close hits are offered (``Candidate``), works without any hit are listed
   and left alone: there are no PDFs to make a score set of.
4. Per matched work the fields are compared with the piece: empty fields are filled, differing
   values are kept unless the caller decided to take forScore's (``Decision``). Works that are
   the same score set are compared once, with their values merged.
5. The chosen setlists become draft setlists: separators headings, matched works the score set,
   the others a hint line ("Nicht zugeordnet" with candidates, else "Nicht im Bestand").

A report also says which values it saw (``Report.seen``). Sent along with the decisions made from
it, a value somebody changed in between stays as it is and is marked instead of replaced (#1304).

``apply_sync`` writes all of it in the caller's transaction; pieces are changed through
``piece_for_editing`` (copy on write), so a reference piece is never touched. Nothing here checks
rights, the callers work on the group of a user who may write scores and setlists.
"""

import hashlib
import re
import unicodedata
import uuid
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from rapidfuzz import fuzz, process
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload

from tutti.fingerprint import fingerprint
from tutti.forscore import PART_ABBREVIATIONS, split_part
from tutti.forscore.fields import MAX_NAME_LENGTH, piece_values, text
from tutti.i18n import N_, _
from tutti.models import (
    Group,
    Instrument,
    InstrumentSynonym,
    Piece,
    ScoreSet,
    Setlist,
    SetlistEntry,
    SetlistEntryKind,
    SetlistKind,
    SetlistStatus,
)
from tutti.modules.noten.catalog.service import lock_groups_of_pieces, piece_for_editing
from tutti.modules.noten.forscore_sync.source import Source, SyncFileError
from tutti.modules.noten.setlists.hints import MISSING_PREFIX, UNMATCHED_PREFIX
from tutti.modules.noten.setlists.types import default_setlist_type
from tutti.musical_keys import MusicalKey

# Fields of the piece forScore may fill, in the order of the edit form, with their German label
FIELDS: dict[str, str] = {
    "arranger": N_("Arrangeur"),
    "genre": N_("Genre"),
    "duration_seconds": N_("Dauer"),
    "difficulty": N_("Schwierigkeit"),
    "musical_key": N_("Tonart"),
    "time_signature": N_("Taktart"),
    "tempo_bpm": N_("Tempo"),
    "tags": N_("Stichwörter"),
}

# Similarity (0 to 100) of the titles from which a score set is offered, and from which it is
# taken without asking when no other score set comes close and the composer agrees
CANDIDATE_SIMILARITY = 70
SURE_SIMILARITY = 90
# How far the best hit must be ahead of the next to count as clear
CLEAR_LEAD = 5
# Composers this different make a hit uncertain; forScore and Tutti spell names alike mostly
COMPOSER_SIMILARITY = 70
COMPOSER_PENALTY = 25
MAX_CANDIDATES = 5
# Fields holding several people; "A, B", "A / B" and "A & B" name the same people (#401). The
# comparison takes more separators than the export writes, so lists typed in forScore match too
PERSON_FIELDS = frozenset({"arranger"})
_PERSON_SEPARATOR = re.compile(r"\s*(?:[,;/&]|\bund\b|\band\b)\s*", re.IGNORECASE)

MAX_HINT_LENGTH = 600

# State of the score sets as a report saw them: a fingerprint of each value of ``FIELDS`` by its
# field, by the id of the score set; an empty field is left out. Whether forScore has a value for
# the field does not matter, else a field compared only after another choice looked changed.
Seen = Mapping[uuid.UUID, Mapping[str, str]]

WorkStatus = Literal["matched", "uncertain", "missing"]
ChangeAction = Literal["fill", "keep", "take"]


@dataclass(frozen=True)
class Selection:
    """What of the file is compared.

    :param library: Library whose PDFs count; ``None`` for all PDFs.
    :param setlists: Indexes of the setlists to take over, in the order of the file.
    """

    library: str | None = None
    setlists: tuple[int, ...] = ()


@dataclass(frozen=True)
class Decision:
    """What the user decided for one work.

    :param chosen: ``True`` when ``score_set_id`` was picked; otherwise a clear hit is taken.
    :param score_set_id: Score set the work is, ``None`` for none.
    :param take: Fields whose forScore value replaces a differing one in Tutti.
    """

    chosen: bool = False
    score_set_id: uuid.UUID | None = None
    take: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Candidate:
    """A score set of the group that may be the work.

    :param score_set_id: Its id.
    :param title: Title of its piece.
    :param composer: Composer of its piece.
    :param archive_number: Its archive number, to tell copies apart.
    :param similarity: 0 to 100.
    """

    score_set_id: uuid.UUID
    title: str
    composer: str | None
    archive_number: str | None
    similarity: int

    @property
    def label(self) -> str:
        """Names the score set in a choice.

        :return: Title, composer and archive number as far as known.
        """
        label = self.title
        if self.composer:
            label += f" ({self.composer})"
        if self.archive_number:
            label += ", " + _("Nr. {number}").format(number=self.archive_number)
        return label


@dataclass(frozen=True)
class FieldChange:
    """A field of the piece forScore has a value for.

    :param field: Field of ``Piece``.
    :param label: German name.
    :param current: Value in Tutti as shown, empty when none.
    :param forscore: forScore's value as shown.
    :param value: forScore's value as stored, for tags merged with Tutti's.
    :param action: ``fill`` an empty field, ``keep`` Tutti's value or ``take`` forScore's.
    :param changed: Whether somebody changed Tutti's value since the report the decisions were made
        from; it is kept then, whatever was decided.
    """

    field: str
    label: str
    current: str
    forscore: str
    value: Any
    action: ChangeAction
    changed: bool = False


@dataclass
class Work:
    """One piece of the forScore file, with all its PDFs.

    :param key: Stable short id from title and composer, for decisions in forms and the API.
    :param title: Title without the part.
    :param composer: Composer.
    :param parts: Parts cut off the titles (``"Horn 2 F"``), each once.
    :param files: Number of PDFs.
    :param values: Fields forScore knows, merged over the PDFs.
    :param candidates: Score sets that may be the work, best first.
    :param sure: Whether the best candidate is a clear hit.
    :param score_set_id: The score set the work is, after the decision.
    :param changes: Fields with a forScore value that differs from Tutti or fills a gap.
    :param same_as: Title of another work of the file that is the same score set and carries
        the changes for both, ``None`` otherwise.
    """

    key: str
    title: str
    composer: str | None
    parts: list[str] = field(default_factory=list)
    files: int = 0
    values: dict[str, Any] = field(default_factory=dict)
    candidates: list[Candidate] = field(default_factory=list)
    sure: bool = False
    score_set_id: uuid.UUID | None = None
    changes: list[FieldChange] = field(default_factory=list)
    same_as: str | None = None

    @property
    def status(self) -> WorkStatus:
        """Says how the work stands.

        :return: ``matched`` with a score set, ``uncertain`` with candidates but none chosen,
            ``missing`` without any.
        """
        if self.score_set_id is not None:
            return "matched"
        return "uncertain" if self.candidates else "missing"

    @property
    def match(self) -> Candidate | None:
        """The candidate of the chosen score set.

        :return: It, ``None`` when the work has none.
        """
        return next((c for c in self.candidates if c.score_set_id == self.score_set_id), None)

    @property
    def applied(self) -> list[FieldChange]:
        """The changes that are written.

        :return: Fills and taken values.
        """
        return [change for change in self.changes if change.action != "keep"]

    @property
    def conflicts(self) -> list[FieldChange]:
        """The fields where Tutti and forScore differ.

        :return: Kept and taken values, not the fills.
        """
        return [change for change in self.changes if change.action != "fill"]


@dataclass(frozen=True)
class PlanLine:
    """A line of a draft setlist.

    :param kind: Piece or heading.
    :param text: Heading or hint text; for a piece the title of the work.
    :param score_set_id: Score set of a piece.
    :param work_key: Work the line comes from, ``None`` for a separator.
    """

    kind: SetlistEntryKind
    text: str
    score_set_id: uuid.UUID | None = None
    work_key: str | None = None


@dataclass(frozen=True)
class SetlistPlan:
    """A setlist of the file as it would be created.

    :param index: Its index in the file.
    :param name: Its name.
    :param lines: Its lines.
    """

    index: int
    name: str
    lines: tuple[PlanLine, ...]


@dataclass
class Report:
    """Result of ``analyze``.

    :param selection: What was compared.
    :param works: Works of the selection, uncertain first, then by title.
    :param setlists: The draft setlists.
    :param seen: State of the matched score sets, for the step that writes.
    """

    selection: Selection
    works: list[Work]
    setlists: list[SetlistPlan]
    seen: Seen = field(default_factory=dict)

    def count(self, status: WorkStatus) -> int:
        """Counts the works in one state.

        :param status: ``matched``, ``uncertain`` or ``missing``.
        :return: Their number.
        """
        return sum(1 for work in self.works if work.status == status)

    @property
    def changed_works(self) -> list[Work]:
        """Works whose piece gets at least one value.

        :return: The works.
        """
        return [work for work in self.works if work.applied]

    @property
    def changed_fields(self) -> int:
        """Counts the values that are written.

        :return: Their number over all works.
        """
        return sum(len(work.applied) for work in self.works)

    @property
    def changed_since(self) -> list[tuple[Work, FieldChange]]:
        """Lists the values kept because somebody changed them since the report before.

        :return: Each with its work.
        """
        return [(work, change) for work in self.works for change in work.changes if change.changed]

    @property
    def has_effect(self) -> bool:
        """Tells whether confirming would change anything.

        :return: ``True`` with a value to write or a setlist to create.
        """
        return bool(self.changed_fields or self.setlists)


@dataclass(frozen=True)
class SyncResult:
    """What ``apply_sync`` wrote.

    :param pieces: Number of pieces that got values.
    :param fields: Number of values written.
    :param setlists: The draft setlists created.
    """

    pieces: int
    fields: int
    setlists: list[Setlist]


def normalize(value: str) -> str:
    """Prepares a title or name for comparing: lower case, no accents, words only.

    :param value: Any text.
    :return: The words separated by single spaces.
    """
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    plain = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(re.findall(r"\w+", plain))


def work_key(title: str, composer: str | None) -> str:
    """Derives the stable id of a work, the same for every PDF and every step.

    :param title: Title without the part.
    :param composer: Composer.
    :return: Ten hex characters.
    """
    source = f"{normalize(title)}\n{normalize(composer or '')}"
    return hashlib.sha256(source.encode()).hexdigest()[:10]


def default_selection(source: Source, group_name: str) -> Selection:
    """Guesses what to compare when a file was just uploaded.

    The library named most like the group wins, else the largest; a setlist export brings its
    one setlist, of a backup no setlist is chosen yet.

    :param source: The file.
    :param group_name: Name of the group.
    :return: The selection.
    """
    libraries = source.libraries
    library = None
    if len(libraries) == 1:
        library = libraries[0]
    elif libraries:
        hit = process.extractOne(
            normalize(group_name), {name: normalize(name) for name in libraries}, score_cutoff=60
        )
        library = hit[2] if hit else max(libraries, key=source.library_size)
    setlists = (0,) if source.kind == "setlist" and source.setlists else ()
    return Selection(library=library, setlists=setlists)


def offered_setlists(source: Source, library: str | None) -> list[int]:
    """Lists the setlists that fit a library.

    :param source: The file.
    :param library: Chosen library, ``None`` for all.
    :return: Indexes of the setlists of that library or of none.
    """
    return [
        index
        for index, setlist in enumerate(source.setlists)
        if library is None or setlist.library in (None, library)
    ]


def check_selection(source: Source, selection: Selection) -> Selection:
    """Checks a selection a client sent.

    :param source: The file.
    :param selection: Library and setlists asked for.
    :return: The selection with each setlist once, in the order of the file.
    :raises SyncFileError: For a library or setlist the file does not have or that does not fit.
    """
    if selection.library is not None and selection.library not in source.libraries:
        raise SyncFileError(
            _("Die Bibliothek „{library}“ gibt es in der Datei nicht.").format(
                library=selection.library
            ),
            "library",
        )
    offered = set(offered_setlists(source, selection.library))
    for place, index in enumerate(selection.setlists):
        if index not in offered:
            raise SyncFileError(
                _("Die Setlist {index} gibt es in dieser Bibliothek nicht.").format(index=index),
                f"setlists.{place}",
            )
    return Selection(selection.library, tuple(sorted(set(selection.setlists))))


def instrument_names(db: Session, account_id: uuid.UUID) -> list[str]:
    """Reads the words a part in a forScore title may start with.

    :param db: Database session.
    :param account_id: Account whose own synonyms count besides the standard ones.
    :return: Instrument names and synonyms.
    """
    names = list(db.scalars(select(Instrument.name)))
    names.extend(
        db.scalars(
            select(InstrumentSynonym.synonym).where(
                or_(
                    InstrumentSynonym.account_id.is_(None),
                    InstrumentSynonym.account_id == account_id,
                )
            )
        )
    )
    return names


def analyze(
    db: Session,
    group: Group,
    source: Source,
    selection: Selection,
    decisions: Mapping[str, Decision] | None = None,
    prefer_forscore: bool = False,
    for_writing: bool = False,
    seen: Seen | None = None,
) -> Report:
    """Works out what the comparison would change, without changing anything.

    :param db: Database session.
    :param group: Group whose score sets are compared.
    :param source: The forScore file.
    :param selection: Library and setlists, checked by the caller.
    :param decisions: Choices per work key; works without one take a clear hit and keep Tutti's
        values.
    :param prefer_forscore: Take forScore's value for every differing field.
    :param for_writing: Whether ``apply_sync`` follows. The group is locked first then, as in every
        change of a setlist (#1085): no score set of the report is deleted before it is listed. So
        are the groups that share its pieces, their setlists follow the new values.
    :param seen: ``Report.seen`` of the report the decisions were made from. Values changed since
        are kept. Without it, and for a score set it does not name, the values of now count.
    :return: The report.
    """
    if for_writing:
        lock_groups_of_pieces(
            db, group.id, select(ScoreSet.piece_id).where(ScoreSet.group_id == group.id)
        )
    decisions = decisions or {}
    names = [*instrument_names(db, group.account_id), *PART_ABBREVIATIONS]
    works: dict[str, Work] = {}
    file_work: dict[str, str] = {}
    by_path = {item["file_path"]: item for item in source.files}
    collected: dict[str, list[dict[str, Any]]] = {}

    splits = {
        item["file_path"]: split_part(item["title"], [*item["labels"], *names])
        for item in source.files
    }
    # Parts often lack the composer the score has; a title with exactly one composer gets it
    composers: dict[str, set[str]] = {}
    for item in source.files:
        if item["composer"]:
            composers.setdefault(normalize(splits[item["file_path"]][0]), set()).add(
                item["composer"]
            )

    def add_file(item: dict[str, Any]) -> str:
        if item["file_path"] in file_work:
            return file_work[item["file_path"]]
        title, part = splits[item["file_path"]]
        composer = item["composer"]
        known = composers.get(normalize(title), set())
        if composer is None and len(known) == 1:
            composer = next(iter(known))
        work = _work_for(works, title, composer)
        work.files += 1
        if part and part not in work.parts:
            work.parts.append(part)
        collected.setdefault(work.key, []).append(item)
        file_work[item["file_path"]] = work.key
        return work.key

    for item in source.files:
        if selection.library is None or selection.library in item["libraries"]:
            add_file(item)
    plans: list[tuple[int, list[tuple[str, str | None]]]] = []
    for index in selection.setlists:
        lines: list[tuple[str, str | None]] = []
        for line in source.setlists[index].items:
            if line.heading:
                lines.append((line.title, None))
            elif line.file_path in by_path:
                lines.append((line.title, add_file(by_path[line.file_path])))
            else:
                # A setlist export without PDFs knows only the title of the line
                title, _ = split_part(line.title, names)
                known = composers.get(normalize(title), set())
                composer = next(iter(known)) if len(known) == 1 else None
                lines.append((line.title, _work_for(works, title, composer).key))
        plans.append((index, lines))

    for key, items in collected.items():
        works[key].values = _merged_values(items)
    score_sets = _find_candidates(db, group, works.values())
    for work in works.values():
        _decide(score_sets, work, decisions.get(work.key))
    state = _compare_fields(score_sets, works, collected, decisions, prefer_forscore, seen or {})

    setlists = [
        SetlistPlan(index, source.setlists[index].name, _plan_lines(lines, works))
        for index, lines in plans
    ]
    order = {"uncertain": 0, "matched": 1, "missing": 2}
    ordered = sorted(works.values(), key=lambda w: (order[w.status], normalize(w.title)))
    return Report(selection=selection, works=ordered, setlists=setlists, seen=state)


def _work_for(works: dict[str, Work], title: str, composer: str | None) -> Work:
    """Finds or starts the work of a title.

    :param works: Works so far, by key.
    :param title: Title without the part.
    :param composer: Composer.
    :return: The work.
    """
    key = work_key(title, composer)
    if key not in works:
        works[key] = Work(key=key, title=title, composer=composer)
    return works[key]


def _merged_values(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Merges the fields of the PDFs of one work.

    The parts of one piece mostly agree; where they do not, the most common value wins (the first
    on a tie), keywords are joined.

    :param items: Fields of the PDFs.
    :return: Field of ``Piece`` to value.
    """
    found: dict[str, list[Any]] = {}
    for item in items:
        values = piece_values(item)
        arranger = text(item.get("arranger"))
        if arranger:
            values["arranger"] = arranger[:200]
        for name, value in values.items():
            found.setdefault(name, []).append(value)
    merged: dict[str, Any] = {}
    for name, values in found.items():
        if name == "tags":
            merged[name] = sorted({tag for tags in values for tag in tags}, key=str.casefold)
        else:
            counts = Counter(repr(value) for value in values)
            merged[name] = max(values, key=lambda value: counts[repr(value)])
    return merged


def _find_candidates(db: Session, group: Group, works: Iterable[Work]) -> dict[uuid.UUID, ScoreSet]:
    """Looks up each work among the score sets of the group.

    :param db: Database session.
    :param group: Group whose score sets count.
    :param works: The works; their ``candidates`` and ``sure`` are set.
    :return: All score sets of the group with their pieces, by id.
    """
    score_sets = db.scalars(
        select(ScoreSet).where(ScoreSet.group_id == group.id).options(joinedload(ScoreSet.piece))
    ).all()
    titles = {index: normalize(item.piece.title) for index, item in enumerate(score_sets)}
    for work in works:
        query = normalize(work.title)
        if not query:
            continue
        hits = process.extract(
            query,
            titles,
            scorer=fuzz.token_sort_ratio,
            limit=MAX_CANDIDATES * 3,
            score_cutoff=CANDIDATE_SIMILARITY,
        )
        candidates = []
        for _id, score, index in hits:
            item = score_sets[index]
            similarity = round(max(score, fuzz.ratio(query, titles[index])))
            if work.composer and item.piece.composer:
                agree = fuzz.token_sort_ratio(
                    normalize(work.composer), normalize(item.piece.composer)
                )
                if agree < COMPOSER_SIMILARITY:
                    similarity -= COMPOSER_PENALTY
            if similarity >= CANDIDATE_SIMILARITY:
                candidates.append(
                    Candidate(
                        item.id,
                        item.piece.title,
                        item.piece.composer,
                        item.archive_number,
                        similarity,
                    )
                )
        candidates.sort(key=lambda c: (-c.similarity, normalize(c.title), c.archive_number or ""))
        work.candidates = candidates[:MAX_CANDIDATES]
        best = work.candidates[0].similarity if work.candidates else 0
        runner_up = work.candidates[1].similarity if len(work.candidates) > 1 else 0
        work.sure = best >= SURE_SIMILARITY and best - runner_up >= CLEAR_LEAD
    return {item.id: item for item in score_sets}


def _decide(
    score_sets: Mapping[uuid.UUID, ScoreSet], work: Work, decision: Decision | None
) -> None:
    """Sets the score set of a work: the user's choice, else a clear hit.

    :param score_sets: All score sets of the group, by id.
    :param work: The work with its candidates.
    :param decision: What the user chose, ``None`` for the defaults.
    :raises SyncFileError: When the chosen score set is not one of the group.
    """
    if decision is not None and decision.chosen:
        work.score_set_id = decision.score_set_id
    elif work.sure:
        work.score_set_id = work.candidates[0].score_set_id
    if work.score_set_id is None:
        return
    score_set = score_sets.get(work.score_set_id)
    if score_set is None:
        raise SyncFileError(
            _("Der Notensatz für „{title}“ gehört nicht zu dieser Gruppe.").format(
                title=work.title
            ),
            f"decisions.{work.key}.score_set_id",
        )
    if work.match is None:
        # Chosen by a client outside the offered candidates; shown like one
        work.candidates.append(
            Candidate(
                score_set.id,
                score_set.piece.title,
                score_set.piece.composer,
                score_set.archive_number,
                0,
            )
        )


def _compare_fields(
    score_sets: Mapping[uuid.UUID, ScoreSet],
    works: Mapping[str, Work],
    collected: Mapping[str, list[dict[str, Any]]],
    decisions: Mapping[str, Decision],
    prefer_forscore: bool,
    seen: Seen,
) -> Seen:
    """Works out the field changes once per score set.

    Two works of the file can be the same score set (a title written differently, once with and
    once without composer). Their values are merged and the changes go to the work with the most
    PDFs, so one value is not overwritten by the other and nothing is counted twice; the other
    works name it in ``same_as``.

    :param score_sets: All score sets of the group, by id.
    :param works: The works after ``_decide``, by key.
    :param collected: Fields of the PDFs per work key.
    :param decisions: Choices per work key, for the taken fields.
    :param prefer_forscore: Take forScore's value for every differing field.
    :param seen: State the decisions were made from.
    :return: The state of now.
    """
    state: dict[uuid.UUID, dict[str, str]] = {}
    by_score_set: dict[uuid.UUID, list[Work]] = {}
    for work in works.values():
        if work.score_set_id is not None:
            by_score_set.setdefault(work.score_set_id, []).append(work)
    for score_set_id, group_works in by_score_set.items():
        group_works.sort(key=lambda w: (-w.files, normalize(w.title), w.key))
        first = group_works[0]
        values = first.values
        if len(group_works) > 1:
            values = _merged_values(
                [item for w in group_works for item in collected.get(w.key, [])]
            )
            for other in group_works[1:]:
                other.same_as = first.title
        take = frozenset().union(
            *(d.take for w in group_works if (d := decisions.get(w.key)) is not None)
        )
        piece = score_sets[score_set_id].piece
        current = {
            name: fingerprint(getattr(piece, name))
            for name in FIELDS
            if not _empty(getattr(piece, name))
        }
        # Lines without a PDF bring no values and may name more score sets than the form has room
        # for; those with one stay within MAX_FILES
        if any(work.files for work in group_works):
            state[score_set_id] = current
        before = seen.get(score_set_id, current)
        changed = frozenset(name for name in FIELDS if before.get(name) != current.get(name))
        first.changes = _changes(piece, values, take, prefer_forscore, changed)
    return state


def _changes(
    piece: Piece,
    values: Mapping[str, Any],
    take: frozenset[str],
    prefer_forscore: bool,
    changed: frozenset[str],
) -> list[FieldChange]:
    """Compares forScore's values of a work with its piece.

    :param piece: The piece of the chosen score set.
    :param values: forScore's values, merged over the PDFs.
    :param take: Fields whose forScore value replaces a differing one.
    :param prefer_forscore: Take forScore's value for every differing field.
    :param changed: Fields somebody changed or cleared since the decisions, kept in any case.
    :return: Fills of empty fields, taken and kept differing values.
    """
    changes = []
    for name, label in FIELDS.items():
        if name not in values:
            continue
        new, current = values[name], getattr(piece, name)
        if _empty(current):
            action: ChangeAction = "keep" if name in changed else "fill"
        elif _same(name, current, new):
            continue
        else:
            wanted = (prefer_forscore or name in take) and name not in changed
            action = "take" if wanted else "keep"
            if name == "tags":
                new = sorted({*current, *new}, key=str.casefold)
        changes.append(
            FieldChange(
                name,
                _(label),
                display(name, current),
                display(name, values[name]),
                new,
                action,
                name in changed,
            )
        )
    return changes


def _empty(value: Any) -> bool:
    """Tells an empty field of a piece.

    :param value: The value.
    :return: ``True`` for ``None``, empty text and an empty list.
    """
    return value is None or value == "" or value == []


def _same(name: str, current: Any, new: Any) -> bool:
    """Compares a value of Tutti with forScore's, ignoring case and spaces in texts.

    Lists of people compare without their separators: Tutti's export writes "A, B" as "A / B"
    because forScore splits at commas (#401), and that must not show up as a change.

    :param name: Field of ``Piece``.
    :param current: Value in Tutti.
    :param new: forScore's value.
    :return: ``True`` when nothing would change; for keywords when all of forScore's are there.
    """
    if name == "tags":
        return {normalize(tag) for tag in new} <= {normalize(tag) for tag in current}
    if isinstance(current, str) and isinstance(new, str):
        if name in PERSON_FIELDS:
            return _people(current) == _people(new)
        return current.strip().casefold() == new.strip().casefold()
    return bool(current == new)


def _people(names: str) -> tuple[str, ...]:
    """Splits a list of people for comparing, whatever separates them.

    :param names: Text like ``"Anna Muster, Ben Beispiel"`` or ``"Anna Muster / Ben Beispiel"``.
    :return: The names in their order, folded for comparing.
    """
    return tuple(name.casefold() for name in _PERSON_SEPARATOR.split(names.strip()) if name.strip())


def display(name: str, value: Any) -> str:
    """Shows a value of a piece field in German.

    :param name: Field of ``Piece``.
    :param value: The value.
    :return: The text, empty for no value.
    """
    if _empty(value):
        return ""
    if name == "duration_seconds":
        minutes, seconds = divmod(int(value), 60)
        return f"{minutes}:{seconds:02d}"
    if name == "tempo_bpm":
        return _("{bpm} BPM").format(bpm=value)
    if name == "musical_key":
        try:
            return MusicalKey.from_code(value).german
        except ValueError:
            return str(value)
    if name == "tags":
        return ", ".join(value)
    return str(value)


def _plan_lines(
    lines: list[tuple[str, str | None]], works: dict[str, Work]
) -> tuple[PlanLine, ...]:
    """Turns the lines of a forScore setlist into the lines of the draft.

    A work that comes in several lines in a row (the parts of one piece) becomes one line.

    :param lines: Title and work key per line, ``None`` for a separator.
    :param works: The works by key, with their decision.
    :return: The lines.
    """
    plan: list[PlanLine] = []
    for title, key in lines:
        if key is None:
            plan.append(PlanLine(SetlistEntryKind.HEADING, title[:MAX_HINT_LENGTH]))
            continue
        work = works[key]
        if plan and plan[-1].work_key == key:
            continue
        if work.score_set_id is not None:
            plan.append(PlanLine(SetlistEntryKind.PIECE, work.title, work.score_set_id, key))
        else:
            # German like every hint line, the pages translate it (setlists.hints, #581)
            prefix = UNMATCHED_PREFIX if work.candidates else MISSING_PREFIX
            hint = f"{prefix}{work.title}"[:MAX_HINT_LENGTH]
            plan.append(PlanLine(SetlistEntryKind.HEADING, hint, None, key))
    return tuple(plan)


def apply_sync(db: Session, group: Group, report: Report) -> SyncResult:
    """Writes the values and creates the draft setlists of a report.

    Runs in the caller's transaction and does not commit; the report must come from ``analyze``
    in the same transaction, called with ``for_writing``, so its values are still the current ones.

    :param db: Database session.
    :param group: Group of the report.
    :param report: Result of ``analyze``.
    :return: What was written.
    """
    pieces: set[uuid.UUID] = set()
    written = 0
    for work in report.changed_works:
        score_set = db.scalar(
            select(ScoreSet).where(ScoreSet.id == work.score_set_id, ScoreSet.group_id == group.id)
        )
        if score_set is None:
            continue
        piece = piece_for_editing(db, group, score_set)
        for change in work.applied:
            setattr(piece, change.field, change.value)
            written += 1
        pieces.add(piece.id)

    setlists = []
    for plan in report.setlists:
        setlist = Setlist(
            group_id=group.id,
            name=plan.name[:MAX_NAME_LENGTH],
            kind=SetlistKind.EVENT,
            type=default_setlist_type(db, group),
            status=SetlistStatus.PLANNED,
        )
        db.add(setlist)
        db.flush()
        for position, line in enumerate(plan.lines):
            db.add(
                SetlistEntry(
                    group_id=group.id,
                    setlist_id=setlist.id,
                    position=position,
                    kind=line.kind,
                    score_set_id=line.score_set_id,
                    text=None if line.kind == SetlistEntryKind.PIECE else line.text,
                )
            )
        setlists.append(setlist)
    db.flush()
    return SyncResult(pieces=len(pieces), fields=written, setlists=setlists)
