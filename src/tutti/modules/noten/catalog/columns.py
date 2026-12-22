# SPDX-License-Identifier: AGPL-3.0-or-later
"""Columns of the score list that each user chooses under "Mein Profil".

The choice is a list of field keys stored at the user and valid in every group. Without a choice
the list shows composer and status, as it did before the choice existed. Unknown keys are ignored,
so a key that was removed later never breaks a page.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from tutti.i18n import _, _l
from tutti.models import ScoreSet, User
from tutti.modules.noten.catalog.service import format_duration


@dataclass(frozen=True)
class ScoreColumn:
    """One field of a score set that the list can show next to the title.

    :param key: Stable identifier stored at the user.
    :param label: Text of the column header and the checkbox.
    :param text: Plain text of the field for one score set, empty when it has no value.
    :param nowrap: Keep short values like "As-Dur" on one line in the table.
    """

    key: str
    label: str
    text: Callable[[ScoreSet], str]
    nowrap: bool = False


def _status_text(score_set: ScoreSet) -> str:
    """Plain text of the status; the list renders a badge for it instead.

    :param score_set: Score set to read.
    :return: The status value.
    """
    return score_set.status.value


# The order here is the order of the columns, whatever order the user ticked them in
SCORE_COLUMNS: tuple[ScoreColumn, ...] = (
    ScoreColumn("composer", _l("Komponist"), lambda s: s.piece.composer or ""),
    ScoreColumn("arranger", _l("Arrangeur"), lambda s: s.piece.arranger or ""),
    ScoreColumn("publisher", _l("Verlag"), lambda s: s.piece.publisher or ""),
    ScoreColumn("genre", _l("Genre"), lambda s: s.piece.genre or ""),
    ScoreColumn("difficulty", _l("Schwierigkeit"), lambda s: s.piece.difficulty or ""),
    ScoreColumn(
        "gema_work_number", _l("GEMA-Werknummer"), lambda s: s.piece.gema_work_number or ""
    ),
    ScoreColumn("duration", _l("Dauer"), lambda s: format_duration(s.piece.duration_seconds)),
    ScoreColumn("musical_key", _l("Tonart"), lambda s: s.piece.musical_key_name or "", nowrap=True),
    ScoreColumn(
        "time_signature", _l("Taktart"), lambda s: s.piece.time_signature or "", nowrap=True
    ),
    ScoreColumn("tempo", _l("Tempo"), lambda s: str(s.piece.tempo_bpm or ""), nowrap=True),
    ScoreColumn("status", _l("Status"), _status_text),
    ScoreColumn("archive_number", _l("Archivnummer"), lambda s: s.archive_number or ""),
    ScoreColumn("storage_location", _l("Lagerort"), lambda s: s.storage_location or ""),
)
COLUMN_KEYS = tuple(column.key for column in SCORE_COLUMNS)
DEFAULT_COLUMN_KEYS = ("composer", "status")


def normalize_column_keys(keys: Iterable[str]) -> list[str]:
    """Drops unknown and repeated keys and puts the rest in column order.

    :param keys: Keys as submitted or stored.
    :return: Known keys in the order of ``SCORE_COLUMNS``.
    """
    wanted = set(keys)
    return [key for key in COLUMN_KEYS if key in wanted]


def store_score_columns(user: User, keys: Iterable[str] | None) -> list[str] | None:
    """Stores the fields the user wants in the score list, valid in all groups (#922).

    The caller commits. Unknown keys are dropped. An empty list is a choice (title only).

    :param user: The user.
    :param keys: Keys as submitted, or ``None`` to go back to the default.
    :return: What is stored: the known keys in column order, ``None`` for the default.
    """
    user.score_columns = None if keys is None else normalize_column_keys(keys)
    return user.score_columns


def columns_of(user: User | None) -> list[ScoreColumn]:
    """Returns the columns the list shows for a user.

    :param user: Logged-in user, ``None`` gives the default.
    :return: Columns in display order; none besides the title when the user chose that.
    """
    stored = user.score_columns if user is not None else None
    keys = DEFAULT_COLUMN_KEYS if stored is None else normalize_column_keys(stored)
    return [column for column in SCORE_COLUMNS if column.key in keys]


def cell_text(column: ScoreColumn, score_set: ScoreSet, shown: Iterable[ScoreColumn]) -> str:
    """Returns the text of one cell.

    The composer cell carries the arranger ("Komponist · Arr. Name") as long as the arranger has
    no column of its own, so the default view stays what it was.

    :param column: Column of the cell.
    :param score_set: Score set of the row.
    :param shown: All columns currently shown.
    :return: Text, empty when the field has no value.
    """
    text = column.text(score_set)
    arranger = score_set.piece.arranger
    if column.key == "composer" and arranger and all(c.key != "arranger" for c in shown):
        credit = _("Arr. {name}").format(name=arranger)
        text = f"{text} · {credit}" if text else credit
    return text
