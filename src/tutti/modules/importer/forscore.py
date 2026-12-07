# SPDX-License-Identifier: AGPL-3.0-or-later
"""forScore fields in the import assistant (#390): what a PDF from a setlist export brings along.

A forScore setlist export (``.4ss``) holds the PDFs of a setlist with the fields forScore keeps
for each: title (often with the part in it, because forScore lists show no instrument), composer
and arranger, the instrument as label, genre, keywords, duration, difficulty, tempo, time
signature and key. The upload (``forscore_upload``) stores them on the job as JSON; this module
turns them into what the assistant works with:

- ``forscore_parts`` makes the whole PDF one part of the instrument named by label and title,
  where the recognition would have to guess from the page header;
- ``forscore_suggestion`` takes title, composer and arranger as given, the part cut off the title;
- ``apply_piece_metadata`` fills the fields of the piece when confirming, a known piece only
  where it is still empty;
- ``place_in_setlist`` turns the hint line of the draft setlist into the confirmed score set.

Rating, drawings, annotations and page settings are not taken over; libraries are only shown.
Nothing here commits, the callers do.
"""

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.forscore import PART_ABBREVIATIONS, split_part
from tutti.forscore.fields import piece_values, texts
from tutti.i18n import _
from tutti.models import (
    ImportJob,
    ImportPart,
    Piece,
    ScoreSet,
    Setlist,
    SetlistEntry,
    SetlistEntryKind,
    SetlistStatus,
)
from tutti.modules.importer.assignment import (
    AMBIGUITY_PENALTY,
    CONFIDENCE_THRESHOLD,
    Candidate,
    match_text,
)
from tutti.modules.importer.suggestions import Suggestion, find_in_catalog
from tutti.modules.noten.setlists.hints import NO_PDF_PREFIX as NO_PDF_PREFIX
from tutti.modules.noten.setlists.hints import PENDING_PREFIX as PENDING_PREFIX
from tutti.musical_keys import MusicalKey

# Longest hint line in the draft setlist (``forscore_upload``); the prefixes are German and
# translated on display (``noten.setlists.hints``, #581)
MAX_HINT_LENGTH = 600


def _names(candidates: list[Candidate], labels: list[str]) -> list[str]:
    """Collects the words a part in a forScore title may start with.

    :param candidates: Instruments with their synonyms (``load_candidates``).
    :param labels: Labels of the PDF, usually the instrument.
    :return: Instrument names, synonyms, labels and the usual abbreviations.
    """
    names = [*labels, *PART_ABBREVIATIONS]
    for candidate in candidates:
        names.append(candidate.name)
        names.extend(candidate.aliases)
    return names


def piece_and_part(metadata: dict[str, Any], candidates: list[Candidate]) -> tuple[str, str | None]:
    """Splits the forScore title into the name of the piece and the part.

    :param metadata: Stored fields of the job.
    :param candidates: Instruments with their synonyms.
    :return: Title of the piece and the part (``"Horn 2 F"``), or the title and ``None``.
    """
    title = metadata.get("title") or metadata.get("file_path") or ""
    return split_part(str(title), _names(candidates, texts(metadata.get("labels"))))


def forscore_parts(
    job: ImportJob, candidates: list[Candidate], page_count: int
) -> list[ImportPart] | None:
    """Makes the PDF one part of the instrument that label and title name.

    A forScore PDF is the part of one musician, the label names the instrument and the title
    often the part ("Beispielmarsch Horn 2 F"). The match goes through the same rules as a page
    header, so synonyms, numbers and tunings count alike.

    :param job: Job with ``source_metadata``.
    :param candidates: Instruments with their synonyms.
    :param page_count: Pages of the PDF.
    :return: The one part, ``None`` when no instrument fits; the recognition stays then.
    """
    metadata = job.source_metadata or {}
    _title, part_text = piece_and_part(metadata, candidates)
    lines = [text for text in (part_text, *texts(metadata.get("labels"))) if text]
    match = match_text(lines, candidates) if lines else None
    if match is None or page_count < 1:
        return None
    confidence = match.score / 100 * (1 - AMBIGUITY_PENALTY if match.ambiguous else 1)
    is_score = match.candidate.is_score
    return [
        ImportPart(
            job_id=job.id,
            position=0,
            instrument_id=match.candidate.instrument_id,
            tuning=None if is_score else match.tuning,
            part=None if is_score or match.part_number is None else str(match.part_number),
            pages=list(range(1, page_count + 1)),
            confidence=confidence,
            uncertain=confidence < CONFIDENCE_THRESHOLD,
        )
    ]


def keep_tuning(part: ImportPart, recognized: Sequence[ImportPart]) -> None:
    """Takes the tuning from the page header when the forScore title names none.

    Musicians write "Trompete 1" in forScore, the printed part says "Trompete in B 1"; the
    instrument comes from forScore, the tuning from the page when both name the same instrument.

    :param part: The part built from the forScore fields.
    :param recognized: The parts the recognition found on the pages.
    """
    if part.tuning is not None or part.instrument_id is None:
        return
    for other in recognized:
        if other.instrument_id == part.instrument_id and other.tuning:
            part.tuning = other.tuning
            return


def forscore_suggestion(job: ImportJob, candidates: list[Candidate]) -> Suggestion:
    """Takes title, composer and arranger from forScore instead of reading the first page.

    :param job: Job with ``source_metadata``.
    :param candidates: Instruments with their synonyms, to cut the part off the title.
    :return: The suggestion, sure of itself because a person typed the fields.
    """
    metadata = job.source_metadata or {}
    title, _part = piece_and_part(metadata, candidates)
    return Suggestion(
        title=title or None,
        composer=metadata.get("composer") or None,
        arranger=metadata.get("arranger") or None,
        confidence=1.0,
    )


def catalog_piece_id(db: Session, job: ImportJob, account_id: uuid.UUID) -> uuid.UUID | None:
    """Finds the piece of a forScore job again at the review.

    The parts of one piece often come in one export; the first confirmed creates the piece, so
    the others look again instead of trusting what the worker found before.

    :param db: Database session.
    :param job: A job of the group.
    :param account_id: Account of the group.
    :return: The piece to reuse, ``None`` without forScore fields or a hit.
    """
    if job.suggested_piece_id or not job.source_metadata or not job.suggested_title:
        return job.suggested_piece_id
    hit = find_in_catalog(
        db,
        Suggestion(
            title=job.suggested_title,
            composer=job.suggested_composer,
            arranger=job.suggested_arranger,
            confidence=1.0,
        ),
        account_id,
    )
    return hit.piece_id if hit else None


def apply_piece_metadata(
    piece: Piece, metadata: dict[str, Any] | None, account_id: uuid.UUID
) -> None:
    """Fills the fields of the piece from forScore, only where they are still empty.

    A piece of the reference catalog or of another account is left alone, it is not the group's
    to change; a new piece is the account's and gets everything.

    :param piece: The piece the parts go to, new or existing.
    :param metadata: Stored fields of the job, ``None`` for a plain PDF.
    :param account_id: Account of the group.
    """
    if not metadata or piece.account_id != account_id:
        return
    for field, value in piece_values(metadata).items():
        current = getattr(piece, field)
        if current in (None, "", []):
            setattr(piece, field, value)


def place_in_setlist(db: Session, job: ImportJob, score_set: ScoreSet) -> bool:
    """Puts the confirmed score set into the draft setlist, in place of its hint line.

    The line is found by its text, so it survives reordering on the edit page; a piece that
    comes twice in the forScore setlist has the same hint twice and fills both. A line someone
    deleted, a setlist that was played or deleted, or another group's setlist leave the setlist
    as it is.

    :param db: Database session, flushed by the caller's commit.
    :param job: The job being confirmed.
    :param score_set: The score set that got the parts.
    :return: Whether a line was replaced.
    """
    if job.setlist_id is None or not job.setlist_placeholder:
        return False
    setlist = db.scalar(
        select(Setlist).where(Setlist.id == job.setlist_id, Setlist.group_id == job.group_id)
    )
    if setlist is None or setlist.status != SetlistStatus.PLANNED:
        return False
    entries = db.scalars(
        select(SetlistEntry).where(
            SetlistEntry.setlist_id == setlist.id,
            SetlistEntry.kind == SetlistEntryKind.HEADING,
            SetlistEntry.text == job.setlist_placeholder,
        )
    ).all()
    for entry in entries:
        entry.kind = SetlistEntryKind.PIECE
        entry.score_set_id = score_set.id
        entry.text = None
    return bool(entries)


def checked_metadata(metadata: dict[str, Any] | None) -> dict[str, Any] | None:
    """Gives the stored forScore fields checked again, for the API.

    :param metadata: Stored fields of the job, ``None`` for a plain PDF.
    :return: Title, composer, arranger, labels and libraries as stored, the fields of the piece
        as ``apply_piece_metadata`` would take them, ``None`` for a plain PDF.
    """
    if not metadata:
        return None

    def text(key: str) -> str | None:
        value = metadata.get(key)
        return value if isinstance(value, str) and value.strip() else None

    return {
        "title": text("title"),
        "composer": text("composer"),
        "arranger": text("arranger"),
        "labels": texts(metadata.get("labels")),
        "libraries": texts(metadata.get("libraries")),
        **piece_values(metadata),
    }


def review_details(metadata: dict[str, Any] | None) -> list[tuple[str, str]]:
    """Lists what forScore said about the PDF, for the review page and the API.

    Libraries are only shown: they are the musician's folders in forScore, not Tutti's.

    :param metadata: Stored fields of the job, ``None`` for a plain PDF.
    :return: German label and text per field that has a value, in the order of the form.
    """
    if not metadata:
        return []
    values = piece_values(metadata)
    details: list[tuple[str, str]] = []
    if metadata.get("title"):
        details.append((_("Titel in forScore"), str(metadata["title"])))
    labels = texts(metadata.get("labels"))
    if labels:
        details.append((_("Label"), ", ".join(labels)))
    if "musical_key" in values:
        details.append((_("Tonart"), MusicalKey.from_code(values["musical_key"]).german))
    if "time_signature" in values:
        details.append((_("Taktart"), values["time_signature"]))
    if "tempo_bpm" in values:
        details.append((_("Tempo"), _("{bpm} BPM").format(bpm=values["tempo_bpm"])))
    if "duration_seconds" in values:
        minutes, seconds = divmod(values["duration_seconds"], 60)
        details.append((_("Dauer"), f"{minutes}:{seconds:02d}"))
    if "genre" in values:
        details.append((_("Genre"), values["genre"]))
    if "difficulty" in values:
        details.append((_("Schwierigkeit"), values["difficulty"]))
    if "tags" in values:
        details.append((_("Stichwörter"), ", ".join(values["tags"])))
    libraries = texts(metadata.get("libraries"))
    if libraries:
        details.append((_("Bibliotheken"), ", ".join(libraries)))
    return details


def hint_text(prefix: str, title: str, taken: set[str]) -> str:
    """Builds a hint line of the draft setlist that no other line of it has.

    :param prefix: ``PENDING_PREFIX`` or ``NO_PDF_PREFIX``.
    :param title: Title of the forScore line.
    :param taken: Texts already used in this setlist; the new one is added.
    :return: The text, with a number when the title comes twice.
    """
    base = f"{prefix}{title}"[: MAX_HINT_LENGTH - 6]
    text, number = base, 1
    while text in taken:
        number += 1
        text = f"{base} ({number})"
    taken.add(text)
    return text
