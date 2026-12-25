# SPDX-License-Identifier: AGPL-3.0-or-later
"""Rules for which PDF files a member sees, how downloads are named and how a file is added."""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import BinaryIO

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tutti.config import Settings
from tutti.file_cleanup import delete_after_rollback
from tutti.filestore import file_store
from tutti.i18n import N_, _
from tutti.models import (
    Group,
    Instrument,
    QuotaMetric,
    ScoreFile,
    ScoreFileRole,
    ScoreSet,
    User,
)
from tutti.parts import OwnPart, clean_part, clean_tuning, covered_parts, same_tuning
from tutti.quotas.usage import ensure_room
from tutti.storage import score_file_key, score_set_key, store_pdf

UNSAFE_FILENAME_CHARACTERS = re.compile(r"[^\w\- .]+")
MAX_FILENAME_STEM_LENGTH = 150

ALREADY_UPLOADED = N_("Diese Datei ist hier schon hochgeladen.")


class DuplicateFileError(Exception):
    """The same PDF is already part of the score set; the message is German."""

    api_code = "already_exists"
    field = "file"


class ScoreSetGoneError(LookupError):
    """The score set was deleted while a change of it or a file for it was being stored."""


@dataclass(frozen=True)
class VisibleFiles:
    """Files shown on the detail page and how many were hidden by the filter."""

    files: Sequence[ScoreFile]
    hidden_count: int
    is_filtered: bool


def is_own_file(score_file: ScoreFile, own_instruments: Iterable[OwnPart]) -> bool:
    """Tells whether a file belongs to one of the member's instruments.

    The instrument must be the same. A missing tuning on either side matches every tuning, a
    missing part every part; a combined part ("1+2") matches each of its numbers (#282).

    :param score_file: File to check.
    :param own_instruments: Instruments the member plays.
    :return: ``True`` when the file is one of the member's parts.
    """
    return any(
        score_file.instrument_id == own.instrument_id
        and same_tuning(own.tuning, score_file.tuning)
        and (
            own.part is None
            or score_file.part is None
            or own.part.lower() in covered_parts(score_file.part)
        )
        for own in own_instruments
    )


def select_visible_files(
    files: Iterable[ScoreFile],
    own_instruments: Sequence[OwnPart],
    *,
    only_own: bool,
) -> VisibleFiles:
    """Sorts the files like a score and optionally keeps only the member's own parts.

    Members without instruments always see all files.

    :param files: Files of a score set.
    :param own_instruments: Instruments the member plays.
    :param only_own: Whether to filter to the member's parts.
    :return: Visible files and the number of hidden ones.
    """
    ordered_files = sorted(files, key=lambda score_file: score_file.sort_key)
    if not only_own or not own_instruments:
        return VisibleFiles(ordered_files, 0, False)

    own_files = [
        score_file for score_file in ordered_files if is_own_file(score_file, own_instruments)
    ]
    return VisibleFiles(own_files, len(ordered_files) - len(own_files), True)


def role_for_instrument(instrument: Instrument | None) -> ScoreFileRole:
    """Derives the file role from the chosen instrument.

    :param instrument: Instrument of the upload, ``None`` for other material.
    :return: Score, part or other.
    """
    if instrument is None:
        return ScoreFileRole.OTHER
    return ScoreFileRole.SCORE if instrument.is_score else ScoreFileRole.PART


def describe_file(
    score_file: ScoreFile, instrument: Instrument | None, tuning: str | None, part: str | None
) -> bool:
    """Gives a stored file another instrument, tuning or part, e.g. after a wrong import (#284).

    The PDF stays as it is, only what it is said to contain changes; the role follows the
    instrument like at the upload, scores and other material carry no tuning and part. The
    caller commits and then calls ``refresh_status``, the history and the sync see the change
    through their listeners.

    :param score_file: File of the editor's score set.
    :param instrument: New instrument, ``None`` for other material.
    :param tuning: Tuning as entered, empty for none.
    :param part: Part designation as entered, empty for none.
    :return: ``True`` when something changed.
    :raises PartError: for a tuning or part that is too long.
    """
    is_part = instrument is not None and not instrument.is_score
    wanted = (
        role_for_instrument(instrument),
        instrument.id if instrument else None,
        clean_tuning(tuning) if is_part else None,
        clean_part(part) if is_part else None,
    )
    current = (score_file.role, score_file.instrument_id, score_file.tuning, score_file.part)
    if wanted == current:
        return False
    score_file.role, score_file.instrument_id, score_file.tuning, score_file.part = wanted
    score_file.instrument = instrument
    return True


def download_filename(score_set: ScoreSet, score_file: ScoreFile) -> str:
    """Builds a safe download name from archive number, title and part.

    :param score_set: Score set the file belongs to.
    :param score_file: File being downloaded.
    :return: File name ending in ``.pdf``.
    """
    parts = [score_set.archive_number, score_set.piece.title, score_file.label]
    stem = "_".join(part for part in parts if part)
    safe_stem = UNSAFE_FILENAME_CHARACTERS.sub("-", stem).strip(" .-")
    return f"{safe_stem[:MAX_FILENAME_STEM_LENGTH]}.pdf"


def add_score_file(
    db: Session,
    settings: Settings,
    group: Group,
    score_set: ScoreSet,
    user: User,
    upload: BinaryIO,
    instrument: Instrument | None,
    part: str | None,
    tuning: str | None,
) -> ScoreFile:
    """Stores an uploaded PDF as a file of the score set.

    Web and API both add files through here (#929). The rate limit and the refresh of the
    status of the score set (``refresh_status``) stay with the route.

    :param db: Database session, committed here.
    :param settings: Settings: upload limit and file store.
    :param group: Group of the score set, its account pays for the storage.
    :param score_set: Score set the file belongs to.
    :param user: Member who uploads.
    :param upload: The PDF.
    :param instrument: Instrument of the part, ``None`` for other material.
    :param part: Cleaned part designation, ignored for scores and other material.
    :param tuning: Cleaned tuning, ignored for scores and other material.
    :return: The new file.
    :raises QuotaExceededError: when the storage of the account is full.
    :raises RejectedUploadError: when the upload is no valid PDF or too big.
    :raises DuplicateFileError: when the same PDF is already part of the score set.
    :raises ScoreSetGoneError: when somebody has deleted the score set in the meantime.
    """
    is_part = instrument is not None and not instrument.is_score
    ensure_room(db, settings, group.account_id, QuotaMetric.STORAGE, score_set.group_id)
    store = file_store(settings)
    max_bytes = settings.max_upload_mb * 1024 * 1024
    stored = store_pdf(upload, settings, score_set_key(score_set.group_id, score_set.id), max_bytes)

    # Kept by itself: after a failed commit the score set cannot be read any more
    score_set_id = score_set.id
    key = score_file_key(score_set.group_id, score_set_id, stored.stored_name)
    is_duplicate = db.scalar(
        select(ScoreFile.id).where(
            ScoreFile.score_set_id == score_set.id, ScoreFile.sha256 == stored.sha256
        )
    )
    if is_duplicate:
        store.delete(key)
        raise DuplicateFileError(_(ALREADY_UPLOADED))

    score_file = ScoreFile(
        score_set_id=score_set.id,
        role=role_for_instrument(instrument),
        instrument_id=instrument.id if instrument else None,
        tuning=tuning if is_part else None,
        part=part if is_part else None,
        stored_name=stored.stored_name,
        sha256=stored.sha256,
        size_bytes=stored.size_bytes,
        page_count=stored.page_count,
        uploaded_by_id=user.id,
    )
    # Whatever refuses the row (a duplicate in the meantime, a character that cannot be stored), the
    # file must not stay behind without it
    delete_after_rollback(db, store, [key])
    db.add(score_file)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        if db.scalar(select(ScoreSet.id).where(ScoreSet.id == score_set_id)) is None:
            raise ScoreSetGoneError from error
        raise DuplicateFileError(_(ALREADY_UPLOADED)) from error
    return score_file
