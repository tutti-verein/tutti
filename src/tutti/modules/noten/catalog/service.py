# SPDX-License-Identifier: AGPL-3.0-or-later
"""Catalog logic: search, filters, duration parsing and removal of score sets.

The search combines substring matches and trigram similarity on ``Piece.search_text``,
which ignores case and accents.
"""

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import ColumnElement, exists, func, or_, select
from sqlalchemy.orm import Session, contains_eager

from tutti.clock import today
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.i18n import N_, _
from tutti.loans.service import open_loan
from tutti.models import (
    Group,
    Loan,
    Piece,
    ScoreSet,
    ScoreSetStatus,
    Setlist,
    SetlistEntry,
)
from tutti.musical_keys import MusicalKey, check_tempo, clean_time_signature, parse_key
from tutti.quotas.reconcile import refresh_storage
from tutti.storage import score_set_key

# Choices for entries per page in the score list; small pages keep the page fast on phones
PAGE_SIZES = (10, 25, 50, 100)
PAGE_SIZE = 25
SUGGESTION_LIMIT = 8
SIMILARITY_MATCH_OPERATOR = "%>"


class InvalidDurationError(ValueError):
    """Duration that is neither ``M:SS`` nor plain minutes."""


class ScoreSetInUseError(Exception):
    """A score set cannot be deleted: a setlist uses it or it is lent; the message is German."""


class InvalidMusicalFieldError(ValueError):
    """Tempo, time signature or key that cannot be read; the message is German (#388)."""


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
        raise InvalidMusicalFieldError(_(INVALID_TEMPO))
    try:
        return check_tempo(int(text))
    except ValueError as error:
        raise InvalidMusicalFieldError(_(INVALID_TEMPO)) from error


def parse_time_signature(value: str) -> str | None:
    """Reads a time signature such as "6/8".

    :param value: The text; empty means none.
    :return: The signature without spaces, ``None`` for empty input.
    :raises InvalidMusicalFieldError: When it is no fraction of numbers from 1 to 99.
    """
    try:
        return clean_time_signature(value)
    except ValueError as error:
        raise InvalidMusicalFieldError(_(INVALID_TIME_SIGNATURE)) from error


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
        raise InvalidMusicalFieldError(_(INVALID_KEY)) from error
    return key.code if key else None


def format_duration(seconds: int | None) -> str:
    """Formats seconds as minutes and seconds.

    :param seconds: Duration in seconds, may be ``None``.
    :return: Text like ``3:30``, empty for ``None``.
    """
    if seconds is None:
        return ""
    return f"{seconds // 60}:{seconds % 60:02d}"


def parse_tags(value: str) -> list[str]:
    """Splits a comma separated tag list.

    :param value: Tags as entered in the form.
    :return: Sorted tags without duplicates and blanks.
    """
    return sorted({tag.strip() for tag in value.split(",") if tag.strip()})


def normalized_search(query: str) -> ColumnElement[str]:
    """Normalizes a search term the same way as ``Piece.search_text``.

    :param query: Search term as entered.
    :return: SQL expression in lower case without accents.
    """
    return func.f_unaccent(func.lower(query))


def matches_search(query: str) -> ColumnElement[bool]:
    """Builds the search condition: substring match or trigram similarity.

    :param query: Search term as entered.
    :return: SQL condition on ``Piece.search_text``.
    """
    normalized = normalized_search(query)
    return or_(
        func.strpos(Piece.search_text, normalized) > 0,
        Piece.search_text.op(SIMILARITY_MATCH_OPERATOR)(normalized),
    )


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


def copy_piece(piece: Piece, account_id: uuid.UUID) -> Piece:
    """Copies a piece into an account.

    :param piece: Piece to copy.
    :param account_id: Account that owns the copy.
    :return: The new, not yet stored piece.
    """
    return Piece(
        account_id=account_id,
        title=piece.title,
        composer=piece.composer,
        arranger=piece.arranger,
        publisher=piece.publisher,
        genre=piece.genre,
        gema_work_number=piece.gema_work_number,
        duration_seconds=piece.duration_seconds,
        difficulty=piece.difficulty,
        tags=list(piece.tags or []),
        tempo_bpm=piece.tempo_bpm,
        time_signature=piece.time_signature,
        musical_key=piece.musical_key,
    )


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


def delete_score_set(db: Session, score_set: ScoreSet) -> None:
    """Deletes a score set and its piece once no other group uses the piece.

    :param db: Database session, committed at the end.
    :param score_set: Score set to delete.
    """
    piece = score_set.piece
    db.delete(score_set)
    db.flush()

    still_used = db.scalar(select(ScoreSet.id).where(ScoreSet.piece_id == piece.id).limit(1))
    # Reference pieces belong to the operator and stay
    if still_used is None and piece.account_id is not None:
        db.delete(piece)
    db.commit()


def remove_score_set(db: Session, settings: Settings, group: Group, score_set: ScoreSet) -> None:
    """Deletes a score set with its files, unless a setlist still uses it or it is lent.

    Web and API both delete through here, so the rules stay the same (#929).

    :param db: Database session, committed at the end.
    :param settings: Settings, for the file store.
    :param group: Group of the score set.
    :param score_set: Score set to delete.
    :raises ScoreSetInUseError: naming the setlists that still contain it, or when it is lent.
    """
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
