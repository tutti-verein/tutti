# SPDX-License-Identifier: AGPL-3.0-or-later
"""Correcting and deleting a stored file of a score set, for the pages and the API (#1092).

Files are added in ``scores/service.py``. Both functions commit: the status of the score set is
worked out from what is stored, and the PDF may only go once its row is gone.
"""

import uuid

from sqlalchemy.orm import Session

from tutti.config import Settings
from tutti.filestore import file_store
from tutti.models import Instrument, ScoreFile, ScoreSet
from tutti.modules.noten.scores.lineup import refresh_status
from tutti.modules.noten.scores.service import describe_file
from tutti.storage import score_file_key


class UnknownInstrumentError(LookupError):
    """There is no instrument with this id."""


def change_file(
    db: Session,
    score_set: ScoreSet,
    score_file: ScoreFile,
    instrument_id: uuid.UUID | None,
    tuning: str | None,
    part: str | None,
) -> bool:
    """Gives a stored file another instrument, tuning or part, without a new upload (#284).

    :param db: Database session, committed here when something changed.
    :param score_set: Score set of the file.
    :param score_file: File to correct.
    :param instrument_id: New instrument, ``None`` for other material.
    :param tuning: Tuning as entered, empty for none.
    :param part: Part designation as entered, empty for none.
    :return: ``True`` when something changed.
    :raises UnknownInstrumentError: When there is no such instrument.
    :raises PartError: For a tuning or part that is too long.
    """
    instrument = db.get(Instrument, instrument_id) if instrument_id else None
    if instrument_id and instrument is None:
        raise UnknownInstrumentError(str(instrument_id))
    if not describe_file(score_file, instrument, tuning, part):
        return False
    db.commit()
    refresh_status(db, score_set)
    return True


def remove_file(
    db: Session, settings: Settings, score_set: ScoreSet, score_file: ScoreFile
) -> None:
    """Deletes a file from the database and the storage.

    :param db: Database session, committed here.
    :param settings: Settings, for the file store.
    :param score_set: Score set of the file.
    :param score_file: File to delete.
    """
    key = score_file_key(score_set.group_id, score_set.id, score_file.stored_name)
    db.delete(score_file)
    db.commit()
    file_store(settings).delete(key)
    refresh_status(db, score_set)
