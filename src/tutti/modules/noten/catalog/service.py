# SPDX-License-Identifier: AGPL-3.0-or-later
"""Catalog logic: search, filters, duration parsing and removal of score sets.

The search combines substring matches and trigram similarity on ``Piece.search_text``,
which ignores case and accents.
"""

import re
import uuid
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass

from sqlalchemy import ColumnElement, Select, exists, func, or_, select, update
from sqlalchemy.orm import Session, contains_eager

from tutti.change_seq import lock_groups
from tutti.clock import today
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.forscore.metadata import MAX_TEXT_LENGTH
from tutti.i18n import N_, _
from tutti.input_limits import check_count, check_text, check_texts
from tutti.loans.service import open_loan
from tutti.models import (
    Group,
    ImportJob,
    Loan,
    PartRequest,
    Piece,
    ScoreSet,
    ScoreSetStatus,
    Setlist,
    SetlistEntry,
)
from tutti.musical_keys import MusicalKey, check_tempo, clean_time_signature, parse_key
from tutti.pieces import PIECE_TEXTS, copy_piece, matches_search, normalized_search
from tutti.quotas.reconcile import refresh_storage
from tutti.storage import score_set_key

# Choices for entries per page in the score list; small pages keep the page fast on phones
PAGE_SIZES = (10, 25, 50, 100)
PAGE_SIZE = 25
SUGGESTION_LIMIT = 8
# Longest duration of a piece: 999:59 minutes, what the form shows and takes (#1222)
MAX_DURATION_SECONDS = 59_999
# Texts of a score set by their field; as long as forScore's (#1233)
SCORE_SET_TEXTS = {
    "archive_number": N_("Archivnummer"),
    "storage_location": N_("Lagerort"),
}


class InvalidDurationError(ValueError):
    """Duration that is neither ``M:SS`` nor plain minutes."""

    field = "duration"


class DurationTooLongError(ValueError):
    """Duration above ``MAX_DURATION_SECONDS`` in a request; the message is German (#1222)."""

    field = "duration_seconds"


class ScoreSetInUseError(Exception):
    """A score set cannot be deleted: a setlist uses it or it is lent; the message is German."""

    api_code = "in_use"


class InvalidMusicalFieldError(ValueError):
    """Tempo, time signature or key that cannot be read (#388).

    :param message: German message.
    :param field: Name of the field in the form of a score set.
    """

    def __init__(self, message: str, field: str) -> None:
        super().__init__(message)
        self.field = field


INVALID_TEMPO = N_("Das Tempo bitte als Zahl von 1 bis 400 Schlägen pro Minute angeben.")
INVALID_TIME_SIGNATURE = N_("Die Taktart bitte als Bruch angeben, zum Beispiel 2/4 oder 6/8.")
INVALID_KEY = N_("Die Tonart bitte wie „Es-Dur“, „g-Moll“ oder „Eb“ angeben.")


# Kind of score sets in loans and history, as in tutti.modules.noten.history
SCORE_SET_KIND = "noten.score_set"

# A lent score set stays until it is back
LENT_CANNOT_DELETE = N_("Dieser Notensatz ist ausgeliehen. Bitte erst zurücknehmen, dann löschen.")

# Values of the loan filter of the score list
LOAN_FILTERS = ("lent", "overdue")

# Sort orders of the score list
SORTS = ("title", "purchase_date")


# Statuses that need work; the filter value ``gaps`` of the list covers both (#736)
GAPS = (ScoreSetStatus.MISSING, ScoreSetStatus.INCOMPLETE)
GAPS_FILTER = "gaps"


@dataclass(frozen=True)
class ScoreFilters:
    """Filters and page of the score list, as given in the query string."""

    query: str = ""
    composer: str = ""
    genre: str = ""
    status: ScoreSetStatus | None = None
    # Both statuses that need work (missing and incomplete), set by ``status=gaps``
    gaps: bool = False
    # "lent" or "overdue"; open for every role, members see the mark without the name too
    loan: str | None = None
    # "title" (default) or "purchase_date", the latter only for roles with noten.schreiben
    sort: str = "title"
    page: int = 1
    per_page: int = PAGE_SIZE

    @property
    def offset(self) -> int:
        """Number of matches before the first one of the current page.

        :return: Offset for the query.
        """
        return (self.page - 1) * self.per_page


def page_size(value: int | None) -> int:
    """Accepts only the offered page sizes, anything else gives the default.

    :param value: Entries per page from the query string.
    :return: One of ``PAGE_SIZES``.
    """
    return value if value in PAGE_SIZES else PAGE_SIZE


def parse_duration(value: str) -> int | None:
    """Parses a duration; accepts "3:30" and plain minutes like "4".

    :param value: Duration as entered in the form.
    :return: Duration in seconds, ``None`` for empty input.
    :raises InvalidDurationError: When the text is no valid duration.
    """
    text = value.strip()
    if not text:
        return None
    match = re.fullmatch(r"(\d{1,3})(?::([0-5]\d))?", text)
    if match is None:
        raise InvalidDurationError(value)
    return int(match[1]) * 60 + int(match[2] or 0)


def check_duration(seconds: int | None, stored: int | None) -> int | None:
    """Checks a duration a client sends in seconds.

    A longer one was possible once. A client that changes another field sends it back as it is,
    so the stored value always passes.

    :param seconds: The duration, ``None`` for none.
    :param stored: What the piece has now.
    :return: The duration.
    :raises DurationTooLongError: When it is longer than ``MAX_DURATION_SECONDS``.
    """
    if seconds is not None and seconds > MAX_DURATION_SECONDS and seconds != stored:
        raise DurationTooLongError(
            _("Die Dauer darf höchstens {limit} Minuten betragen.").format(
                limit=format_duration(MAX_DURATION_SECONDS)
            )
        )
    return seconds


def parse_tempo(value: str) -> int | None:
    """Reads a tempo in beats per minute as typed in a form or a table.

    :param value: The text, e.g. "120"; empty means none.
    :return: The tempo, ``None`` for empty input.
    :raises InvalidMusicalFieldError: When it is no whole number from 1 to 400.
    """
    text = value.strip()
    if not text:
        return None
    if not (text.isascii() and text.isdigit() and len(text) <= 3):
        raise InvalidMusicalFieldError(_(INVALID_TEMPO), "tempo")
    try:
        return check_tempo(int(text))
    except ValueError as error:
        raise InvalidMusicalFieldError(_(INVALID_TEMPO), "tempo") from error


def parse_time_signature(value: str) -> str | None:
    """Reads a time signature such as "6/8".

    :param value: The text; empty means none.
    :return: The signature without spaces, ``None`` for empty input.
    :raises InvalidMusicalFieldError: When it is no fraction of numbers from 1 to 99.
    """
    try:
        return clean_time_signature(value)
    except ValueError as error:
        raise InvalidMusicalFieldError(_(INVALID_TIME_SIGNATURE), "time_signature") from error


def parse_musical_key(value: str, *, code_only: bool = False) -> str | None:
    """Reads a key and returns its stored form (``MusicalKey.code``).

    :param value: The text, German ("Es-Dur") or a code ("Eb"); empty means none.
    :param code_only: Only accept codes, for the select of the form and the API, where "B"
        means B major and not the German B flat.
    :return: The code, ``None`` for empty input.
    :raises InvalidMusicalFieldError: When the text is no key.
    """
    text = value.strip()
    if not text:
        return None
    try:
        key = MusicalKey.from_code(text) if code_only else parse_key(text)
    except ValueError as error:
        raise InvalidMusicalFieldError(_(INVALID_KEY), "musical_key") from error
    return key.code if key else None


def format_duration(seconds: int | None) -> str:
    """Formats seconds as minutes and seconds.

    :param seconds: Duration in seconds, may be ``None``.
    :return: Text like ``3:30``, empty for ``None``.
    """
    if seconds is None:
        return ""
    return f"{seconds // 60}:{seconds % 60:02d}"


def check_piece_texts(piece: Piece, given: object, tags: Collection[str]) -> None:
    """Refuses texts and tags of a piece that are too long, or too many tags (#1233).

    :param piece: The piece before the change; what it has already is never refused.
    :param given: Form or body with the fields of ``PIECE_TEXTS`` and ``difficulty``.
    :param tags: The tags entered.
    :raises InputLimitError: With the field.
    """
    labels = PIECE_TEXTS | {"difficulty": N_("Schwierigkeit")}
    check_texts(labels, given, piece, MAX_TEXT_LENGTH)
    kept = piece.tags or []
    check_count("tags", len(tags), stored=len(kept))
    for tag in tags:
        if tag not in kept:
            check_text("tags", _("Stichwort"), tag, MAX_TEXT_LENGTH)


def parse_tags(value: str) -> list[str]:
    """Splits a comma separated tag list.

    :param value: Tags as entered, for example in a cell of a table.
    :return: Sorted tags without duplicates and blanks.
    """
    return clean_tags(value.split(","))


def clean_tags(tags: Iterable[str], stored: Collection[str] | None = None) -> list[str]:
    """Brings tags into the form they are stored in (#1312).

    :param tags: Tags as entered.
    :param stored: What the piece has already. Entered just like that, it stays as it is: tags from
        before this rule are no change of somebody who saves something else.
    :return: Sorted tags without duplicates, blanks and spaces around them.
    """
    entered = [tag.strip() for tag in tags if tag.strip()]
    if stored is not None and entered == [tag.strip() for tag in stored if tag.strip()]:
        return list(stored)
    return sorted(set(entered))


def search_score_sets(
    db: Session, group_id: uuid.UUID, filters: ScoreFilters
) -> tuple[Sequence[ScoreSet], int]:
    """Finds the score sets of a group that match the filters, one page at a time.

    With a search term the best matches come first, otherwise the list follows the title.

    :param db: Database session.
    :param group_id: Group whose score sets are searched.
    :param filters: Search term, filters and page.
    :return: Score sets of the page and the total number of matches.
    """
    conditions: list[ColumnElement[bool]] = [ScoreSet.group_id == group_id]
    if filters.query:
        conditions.append(matches_search(filters.query))
    if filters.composer:
        conditions.append(Piece.composer == filters.composer)
    if filters.genre:
        conditions.append(Piece.genre == filters.genre)
    if filters.status:
        conditions.append(ScoreSet.status == filters.status)
    elif filters.gaps:
        conditions.append(ScoreSet.status.in_(GAPS))
    if filters.loan in LOAN_FILTERS:
        open_loan = [
            Loan.kind == SCORE_SET_KIND,
            Loan.object_id == ScoreSet.id,
            Loan.returned_on.is_(None),
        ]
        if filters.loan == "overdue":
            open_loan.append(Loan.due_on < today())
        conditions.append(exists().where(*open_loan))

    total = db.scalar(select(func.count()).select_from(ScoreSet).join(Piece).where(*conditions))
    statement = (
        select(ScoreSet)
        .join(Piece)
        .where(*conditions)
        .options(contains_eager(ScoreSet.piece))
        .limit(filters.per_page)
        .offset(filters.offset)
    )
    if filters.query:
        statement = statement.order_by(
            func.word_similarity(normalized_search(filters.query), Piece.search_text).desc()
        )
    if filters.sort == "purchase_date":
        statement = statement.order_by(ScoreSet.purchase_date.desc().nulls_last())
    statement = statement.order_by(Piece.title.collate("german"), ScoreSet.id)
    return db.scalars(statement).all(), total


def distinct_piece_values(
    db: Session, group_id: uuid.UUID, column: ColumnElement[str | None]
) -> Sequence[str]:
    """Lists the values of a piece column used in a group, for the filter dropdowns.

    :param db: Database session.
    :param group_id: Group whose score sets count.
    :param column: Column of ``Piece``, for example composer or genre.
    :return: Distinct values in German sort order, without ``None``.
    """
    return db.scalars(
        select(column)
        .join(ScoreSet, ScoreSet.piece_id == Piece.id)
        .where(ScoreSet.group_id == group_id, column.is_not(None))
        .group_by(column)
        .order_by(column.collate("german"))
    ).all()


def visible_to(account_id: uuid.UUID) -> ColumnElement[bool]:
    """Builds the condition for the pieces an account may see: its own and the reference pieces.

    :param account_id: Account of the group that asks.
    :return: SQL condition on ``Piece.account_id``.
    """
    return or_(Piece.account_id == account_id, Piece.account_id.is_(None))


def piece_for_group(db: Session, group: Group, piece_id: uuid.UUID | None) -> Piece | None:
    """Loads a piece a group may use: one of its account or a reference piece.

    :param db: Database session.
    :param group: Group that wants to use the piece.
    :param piece_id: Id from a form or request, may be ``None``.
    :return: The piece, ``None`` for no id, an unknown id or a piece of another account.
    """
    if piece_id is None:
        return None
    return db.scalar(select(Piece).where(Piece.id == piece_id, visible_to(group.account_id)))


def new_piece(group: Group) -> Piece:
    """Creates an empty piece for the account of a group.

    :param group: Group that enters the piece.
    :return: The new, not yet stored piece.
    """
    return Piece(account_id=group.account_id)


def piece_for_editing(db: Session, group: Group, score_set: ScoreSet) -> Piece:
    """Returns the piece of a score set in a form that may be changed by the group.

    A reference piece is never changed: the score set gets a copy in the account of the group
    (copy on write) and the original stays as it is for everybody else.

    :param db: Database session.
    :param group: Group that edits.
    :param score_set: Score set of the group.
    :return: The piece to apply the changes to.
    """
    piece = score_set.piece
    if piece.account_id == group.account_id:
        return piece
    # A reference piece, or one left over from another account (the group was moved): never
    # change it, the score set gets its own copy
    copy = copy_piece(piece, group.account_id)
    score_set.piece = copy
    db.flush()
    return copy


def suggest_pieces(db: Session, query: str, account_id: uuid.UUID) -> Sequence[Piece]:
    """Suggests existing pieces while a new score set is entered.

    :param db: Database session.
    :param query: Title typed so far.
    :param account_id: Account of the group, only its pieces and reference pieces are offered.
    :return: Up to ``SUGGESTION_LIMIT`` pieces, none for fewer than two characters.
    """
    if len(query.strip()) < 2:
        return []
    return db.scalars(
        select(Piece)
        .where(matches_search(query), visible_to(account_id))
        .order_by(func.word_similarity(normalized_search(query), Piece.search_text).desc())
        .limit(SUGGESTION_LIMIT)
    ).all()


def lock_score_set(db: Session, score_set_id: uuid.UUID) -> bool:
    """Locks a score set until the end of the transaction, before it is lent or deleted (#1085).

    Nothing in the database ties a loan to its score set, so lending and deleting one at the same
    moment have to wait for each other. The group comes first, as in every change of a score set.

    :param db: Database session.
    :param score_set_id: Id of the score set.
    :return: ``False`` when it is gone, deleted while this request waited.
    """
    group_id = db.scalar(select(ScoreSet.group_id).where(ScoreSet.id == score_set_id))
    if group_id is None:
        return False
    lock_groups(db, [group_id])
    locked = select(ScoreSet.id).where(ScoreSet.id == score_set_id).with_for_update()
    return db.scalar(locked) is not None


def lock_groups_of_pieces(
    db: Session, group_id: uuid.UUID, piece_ids: Collection[uuid.UUID] | Select[tuple[uuid.UUID]]
) -> None:
    """Locks a group together with every group that plays one of its pieces (#1085).

    A changed piece gives each of them a new change number (``setlists.ordering``). Whoever holds
    the own group already and only then takes the others blocks a request of such a group that does
    the same the other way round.

    :param db: Database session, the locks hold until the commit.
    :param group_id: The group that changes the pieces.
    :param piece_ids: The pieces, or a query for them. Those of the reference catalog do not count,
        the group gets a copy of its own (``piece_for_editing``).
    """
    with db.no_autoflush:
        sharing = db.scalars(
            select(ScoreSet.group_id)
            .join(Piece, Piece.id == ScoreSet.piece_id)
            .where(Piece.id.in_(piece_ids), Piece.account_id.is_not(None))
            .distinct()
        ).all()
    lock_groups(db, {group_id, *sharing})


def _lock_for_deletion(db: Session, score_set: ScoreSet) -> bool:
    """Locks everything a deletion touches, before it looks for loans and setlists.

    :param db: Database session.
    :param score_set: Score set to delete.
    :return: ``False`` when somebody else has deleted it already.
    """
    # Deleting them empties the suggestion and the target of these imports. Whoever confirms one
    # holds its row first and takes the group for the numbers of the sync afterwards, so the same
    # order here
    db.execute(
        select(ImportJob.id)
        .where(
            or_(
                ImportJob.suggested_piece_id == score_set.piece_id,
                ImportJob.target_score_set_id == score_set.id,
            )
        )
        .order_by(ImportJob.id)
        .with_for_update()
    )
    return lock_score_set(db, score_set.id)


def delete_score_set(db: Session, score_set: ScoreSet) -> None:
    """Deletes a score set and its piece once no other group uses the piece.

    :param db: Database session, committed at the end.
    :param score_set: Score set to delete, locked by ``_lock_for_deletion``.
    """
    piece = score_set.piece
    # A request for a printed part keeps the title it was last shown with (#1467); the title is
    # no change of the request, so its history says nothing of it
    db.execute(
        update(PartRequest)
        .where(PartRequest.score_set_id == score_set.id)
        .values(title=piece.title[:300])
    )
    db.delete(score_set)
    db.flush()

    still_used = db.scalar(select(ScoreSet.id).where(ScoreSet.piece_id == piece.id).limit(1))
    # Reference pieces belong to the operator and stay
    if still_used is None and piece.account_id is not None:
        db.delete(piece)
    db.commit()


def remove_score_set(db: Session, settings: Settings, group: Group, score_set: ScoreSet) -> None:
    """Deletes a score set with its files, unless a setlist still uses it or it is lent.

    Web and API both delete through here, so the rules stay the same (#929). A score set somebody
    else has deleted in the meantime counts as deleted.

    :param db: Database session, committed at the end.
    :param settings: Settings, for the file store.
    :param group: Group of the score set.
    :param score_set: Score set to delete.
    :raises ScoreSetInUseError: naming the setlists that still contain it, or when it is lent.
    """
    if not _lock_for_deletion(db, score_set):
        return
    # A receipt or another piece may have come while this request waited
    db.refresh(score_set)
    names = db.scalars(
        select(Setlist.name)
        .join(SetlistEntry, SetlistEntry.setlist_id == Setlist.id)
        .where(SetlistEntry.score_set_id == score_set.id)
        .group_by(Setlist.name)
        .order_by(Setlist.name.collate("german"))
    ).all()
    if names:
        raise ScoreSetInUseError(
            _("Dieser Notensatz steht noch auf: {names}.").format(names=", ".join(names))
        )
    if open_loan(db, group.id, SCORE_SET_KIND, score_set.id) is not None:
        raise ScoreSetInUseError(_(LENT_CANNOT_DELETE))

    prefix = score_set_key(score_set.group_id, score_set.id)
    had_receipt = score_set.receipt_stored_name is not None
    delete_score_set(db, score_set)
    store = file_store(settings)
    store.delete_prefix(prefix)
    if had_receipt:
        # No row event sees the receipt, its bytes leave the counter here
        refresh_storage(db, store, group.account_id)
        db.commit()
