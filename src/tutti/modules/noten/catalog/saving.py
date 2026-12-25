# SPDX-License-Identifier: AGPL-3.0-or-later
"""Creating and changing a score set together with its piece, for the pages and the API (#1092).

Both hand over ``ScoreSetValues``: the form its texts, the API numbers and codes its model has
checked already. The rules, the order of the checks and what is written stand here once.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import ObjectDeletedError

from tutti.access import GroupContext
from tutti.fingerprint import fingerprint
from tutti.forscore.metadata import MAX_TEXT_LENGTH
from tutti.i18n import _
from tutti.input_limits import check_texts
from tutti.models import Group, Piece, ScoreSet, ScoreSetStatus
from tutti.modules.noten.access import WRITE
from tutti.modules.noten.catalog.service import (
    SCORE_SET_TEXTS,
    InvalidDurationError,
    check_duration,
    check_piece_texts,
    clean_tags,
    format_duration,
    lock_groups_of_pieces,
    new_piece,
    parse_duration,
    parse_musical_key,
    parse_tempo,
    parse_time_signature,
    piece_for_editing,
)
from tutti.modules.noten.scores.service import ScoreSetGoneError
from tutti.purchase import PURCHASE_FIELDS, apply_purchase, parse_purchase
from tutti.value_lists import shop_checker
from tutti.web_links import InvalidUrlError, clean_url

# What a save of a score set replaces, on the piece and on the score set itself
PIECE_FIELDS = (
    "title",
    "composer",
    "arranger",
    "publisher",
    "genre",
    "gema_work_number",
    "duration_seconds",
    "difficulty",
    "tags",
    "tempo_bpm",
    "time_signature",
    "musical_key",
)
SCORE_SET_FIELDS = (
    "archive_number",
    "storage_location",
    "publisher_url",
    "recording_url",
)


class TitleMissingError(ValueError):
    """A piece was to be stored without a title; the message is German."""

    field = "title"


class ArchiveNumberTakenError(Exception):
    """Another score set of the group has the archive number; the message is German."""

    api_code = "already_exists"
    field = "archive_number"


class ScoreSetChangedError(Exception):
    """Somebody else saved the score set or its piece since the caller read it."""


@dataclass(frozen=True)
class PurchaseEntry:
    """Purchase data as entered, read by ``tutti.purchase.parse_purchase``."""

    purchase_date: str | date | None = None
    purchase_shop: str | None = None
    invoice_number: str | None = None
    purchase_cost: str | Decimal | None = None


@dataclass(frozen=True)
class ScoreSetValues:
    """A score set and its piece as entered; texts may have spaces around them or be empty."""

    title: str
    composer: str | None = None
    arranger: str | None = None
    publisher: str | None = None
    genre: str | None = None
    gema_work_number: str | None = None
    # Minutes and seconds as text, or the number of seconds
    duration: str | int | None = None
    difficulty: str | None = None
    # As entered, with duplicates and blanks
    tags: Sequence[str] = ()
    tempo: str | int | None = None
    time_signature: str | None = None
    # Code of the key (MusicalKey.code)
    musical_key: str | None = None
    archive_number: str | None = None
    storage_location: str | None = None
    publisher_url: str | None = None
    recording_url: str | None = None
    # Counts only without a lineup, with one the status follows from the files
    status: ScoreSetStatus = ScoreSetStatus.COMPLETE
    # Left out, the stored purchase data stay
    purchase: PurchaseEntry | None = None
    # Columns that stay as they are, for a client that does not know them yet (#388, #530): tempo,
    # time signature, key and the two links
    kept: frozenset[str] = frozenset()


def check_title(title: str) -> None:
    """Refuses a piece without a title.

    :param title: The title entered.
    :raises TitleMissingError: When it is empty.
    """
    if not title.strip():
        raise TitleMissingError(_("Bitte einen Titel angeben."))


def score_set_version(score_set: ScoreSet, ctx: GroupContext) -> str:
    """Condenses what a save of a score set replaces, so that a client notices another save.

    Files, comments, loans and the receipt do not count, no save of the fields would undo them.
    Neither does a status that is calculated from the lineup. The purchase data counts only for
    those who see it, or a member could try out prices until the fingerprint fits.

    :param score_set: Score set with piece and lineup loaded.
    :param ctx: Group context of the reader.
    :return: A short fingerprint of piece, fields, purchase data and lineup.
    """
    piece = score_set.piece
    return fingerprint(
        [
            [getattr(piece, name) for name in PIECE_FIELDS],
            [getattr(score_set, name) for name in SCORE_SET_FIELDS],
            [getattr(score_set, name) for name in PURCHASE_FIELDS] if ctx.can(WRITE) else None,
            None if score_set.lineup else score_set.status.value,
            sorted(
                [str(line.instrument_id), line.tuning or "", line.parts or []]
                for line in score_set.lineup
            ),
        ]
    )


def lock_for_change(
    db: Session, ctx: GroupContext, score_set: ScoreSet, version: str | None = None
) -> None:
    """Lets one save of a score set after the other through and reads it as it is by then (#1297).

    Call it before the first change. The groups that share the piece are locked as well, a changed
    piece gives them new numbers.

    :param db: Database session; everything loaded is read anew, the lock ends with its transaction.
    :param ctx: Group context of the caller.
    :param score_set: Score set of the group.
    :param version: ``score_set_version`` the caller saw, ``None`` to skip the comparison.
    :raises ScoreSetGoneError: When the score set is gone.
    :raises ScoreSetChangedError: When it no longer has this version.
    """
    lock_groups_of_pieces(db, ctx.group.id, [score_set.piece_id])
    db.expire_all()
    try:
        current = score_set_version(score_set, ctx)
    except ObjectDeletedError as error:
        raise ScoreSetGoneError from error
    if version is not None and version != current:
        raise ScoreSetChangedError


def _blank_to_none(value: str | None) -> str | None:
    """Turns blank input into ``None``.

    :param value: Text as entered.
    :return: Trimmed text, or ``None`` when it is empty.
    """
    return (value or "").strip() or None


def _duration(entered: str | int | None, stored: int | None) -> int | None:
    """Reads a duration.

    A longer one than is taken now was possible once; unchanged, it stays (#1222).

    :param entered: Text of the form, or seconds.
    :param stored: What the piece has now.
    :return: Duration in seconds.
    :raises InvalidDurationError: When the text is no duration.
    :raises DurationTooLongError: For too many seconds.
    """
    if not isinstance(entered, str):
        return check_duration(entered, stored)
    if entered.strip() == format_duration(stored):
        return stored
    try:
        return parse_duration(entered)
    except InvalidDurationError as error:
        raise InvalidDurationError(
            _("Die Dauer bitte als Minuten:Sekunden angeben, zum Beispiel 3:30.")
        ) from error


def _link(field: str, entered: str | None) -> str | None:
    """Reads a link of the score set.

    :param field: Name of its field.
    :param entered: The address as entered.
    :return: The address, ``None`` when it is empty.
    :raises InvalidUrlError: With the field, when it is no http or https address.
    """
    try:
        return clean_url(entered)
    except InvalidUrlError as error:
        error.field = field
        raise


def _apply_piece(piece: Piece, values: ScoreSetValues) -> None:
    """Writes the fields of the piece.

    :param piece: Piece of the account of the group.
    :param values: What was entered.
    :raises InputLimitError: When a text is too long or there are too many tags.
    :raises InvalidDurationError: When the duration cannot be read.
    :raises DurationTooLongError: When it is too long.
    :raises InvalidMusicalFieldError: When tempo, time signature or key cannot be read.
    """
    tags = clean_tags(values.tags, piece.tags)
    check_piece_texts(piece, values, tags)
    duration = _duration(values.duration, piece.duration_seconds)
    piece.title = values.title.strip()
    piece.composer = _blank_to_none(values.composer)
    piece.arranger = _blank_to_none(values.arranger)
    piece.publisher = _blank_to_none(values.publisher)
    piece.genre = _blank_to_none(values.genre)
    piece.gema_work_number = _blank_to_none(values.gema_work_number)
    piece.duration_seconds = duration
    piece.difficulty = _blank_to_none(values.difficulty)
    piece.tags = tags
    if "tempo_bpm" not in values.kept:
        piece.tempo_bpm = parse_tempo("" if values.tempo is None else str(values.tempo))
    if "time_signature" not in values.kept:
        piece.time_signature = parse_time_signature(values.time_signature or "")
    if "musical_key" not in values.kept:
        piece.musical_key = parse_musical_key(values.musical_key or "", code_only=True)


def _apply_score_set(db: Session, score_set: ScoreSet, values: ScoreSetValues) -> None:
    """Writes the fields of the score set itself.

    :param db: Database session, for the shop list (#490).
    :param score_set: Score set of the group.
    :param values: What was entered.
    :raises InputLimitError: When a text is too long.
    :raises PurchaseError: When the purchase data are wrong or the shop is not in the shop list of
        the group (the shop the score set already has stays allowed).
    :raises InvalidUrlError: When a link is no http or https address.
    """
    check_texts(SCORE_SET_TEXTS, values, score_set, MAX_TEXT_LENGTH)
    if values.purchase is not None:
        given = values.purchase
        checked = parse_purchase(
            given.purchase_date,
            given.purchase_shop,
            given.invoice_number,
            given.purchase_cost,
            shop_checker(db, score_set.group_id, previous=score_set.purchase_shop),
        )
        apply_purchase(score_set, checked)
    score_set.archive_number = _blank_to_none(values.archive_number)
    score_set.storage_location = _blank_to_none(values.storage_location)
    if "publisher_url" not in values.kept:
        score_set.publisher_url = _link("publisher_url", values.publisher_url)
    if "recording_url" not in values.kept:
        score_set.recording_url = _link("recording_url", values.recording_url)
    if not score_set.lineup:
        score_set.status = values.status


def _store(db: Session, score_set: ScoreSet, values: ScoreSetValues) -> None:
    """Writes a score set to the database; its archive number is unique in the group.

    :param db: Database session; after an error the caller rolls back.
    :param score_set: New or stored score set.
    :param values: What was entered.
    :raises ArchiveNumberTakenError: When another score set has the number.
    """
    try:
        # Loading the lineup may flush the new number already
        _apply_score_set(db, score_set, values)
        db.add(score_set)
        db.flush()
    except IntegrityError as error:
        raise ArchiveNumberTakenError(
            _("Diese Archivnummer ist in der Gruppe schon vergeben.")
        ) from error


def create_score_set(
    db: Session, group: Group, values: ScoreSetValues, piece: Piece | None = None
) -> ScoreSet:
    """Creates a score set, with a new piece or an existing one.

    :param db: Database session; flushed, the caller commits, or rolls back after an error.
    :param group: Group of the score set.
    :param values: What was entered.
    :param piece: Existing piece (``piece_for_group``), whose fields in ``values`` are ignored.
    :return: The new score set.
    :raises TitleMissingError: When a new piece has no title.
    :raises InputLimitError: When a text is too long or there are too many tags.
    :raises InvalidDurationError: When the duration cannot be read.
    :raises DurationTooLongError: When it is too long.
    :raises InvalidMusicalFieldError: When tempo, time signature or key cannot be read.
    :raises PurchaseError: When the purchase data are wrong.
    :raises InvalidUrlError: When a link is no http or https address.
    :raises ArchiveNumberTakenError: When another score set has the archive number.
    """
    if piece is None:
        check_title(values.title)
        piece = new_piece(group)
        _apply_piece(piece, values)
    score_set = ScoreSet(group_id=group.id, piece=piece)
    _store(db, score_set, values)
    return score_set


def change_score_set(
    db: Session, group: Group, score_set: ScoreSet, values: ScoreSetValues
) -> None:
    """Replaces the fields of a score set and its piece.

    That the group has a score set of the piece allows it to change the piece; one of the
    reference catalog is copied first (``piece_for_editing``).

    :param db: Database session; flushed, the caller commits and then calls ``refresh_status``,
        or rolls back after an error.
    :param group: Group of the score set.
    :param score_set: Score set to change.
    :param values: What was entered.
    :raises TitleMissingError: Without a title.
    :raises InputLimitError: When a text is too long or there are too many tags.
    :raises InvalidDurationError: When the duration cannot be read.
    :raises DurationTooLongError: When it is too long.
    :raises InvalidMusicalFieldError: When tempo, time signature or key cannot be read.
    :raises PurchaseError: When the purchase data are wrong.
    :raises InvalidUrlError: When a link is no http or https address.
    :raises ArchiveNumberTakenError: When another score set has the archive number.
    """
    check_title(values.title)
    _apply_piece(piece_for_editing(db, group, score_set), values)
    _store(db, score_set, values)
