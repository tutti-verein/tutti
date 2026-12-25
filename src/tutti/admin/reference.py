# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reference pieces of the shared catalog, kept by the app admin (#921).

A reference piece has no account; the groups copy it into their own catalog. The admin pages and
the API both go through these functions, so the rules (title required, no deletion while a score
set uses the piece) are the same.
"""

import uuid
from collections.abc import Mapping

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import Session

from tutti.error_codes import coded
from tutti.forscore.metadata import MAX_TEXT_LENGTH
from tutti.i18n import N_, _
from tutti.input_limits import check_text
from tutti.models import Piece, ScoreSet
from tutti.pieces import PIECE_TEXTS, matches_search

# Optional text fields of a piece besides the title, in form order
PIECE_FIELDS = ("composer", "arranger", "publisher", "genre", "gema_work_number")
# Marked with N_ and translated where shown, the texts are module constants
TITLE_REQUIRED = N_("Der Titel fehlt.")
PIECE_IN_USE = N_("Das Stück ist noch in Notensätzen in Gebrauch.")


class ReferencePieceError(Exception):
    """A reference piece cannot be saved or deleted; the message is German.

    :param message: Translated text.
    :param field: Name of the field, ``None`` when it is about the piece itself.
    """

    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


def get_reference_piece(db: Session, piece_id: uuid.UUID) -> Piece | None:
    """Loads a reference piece.

    :param db: Database session.
    :param piece_id: Id of the piece.
    :return: The piece, ``None`` for an unknown id or a piece that belongs to an account.
    """
    return db.scalar(select(Piece).where(Piece.id == piece_id, Piece.account_id.is_(None)))


def save_reference_piece(
    db: Session, piece: Piece | None, title: str, values: Mapping[str, str | None]
) -> Piece:
    """Adds a reference piece or changes one; copies already made for accounts stay as they are.

    The caller commits.

    :param db: Database session.
    :param piece: Piece to change, ``None`` to add one.
    :param title: Title as entered.
    :param values: Further fields by name (``PIECE_FIELDS``); empty or missing becomes ``None``.
    :return: The piece.
    :raises ReferencePieceError: for an empty title.
    :raises InputLimitError: for a text that is too long, with its field.
    """
    if not title.strip():
        raise ReferencePieceError(_(TITLE_REQUIRED), "title")
    for name, label in PIECE_TEXTS.items():
        text = title if name == "title" else values.get(name)
        check_text(name, _(label), text, MAX_TEXT_LENGTH, stored=getattr(piece, name, None))
    if piece is None:
        piece = Piece(account_id=None, title="")
        db.add(piece)
    piece.title = title.strip()
    for name in PIECE_FIELDS:
        setattr(piece, name, (values.get(name) or "").strip() or None)
    return piece


def delete_reference_piece(db: Session, piece: Piece) -> None:
    """Deletes a reference piece that no score set uses; the caller commits.

    :param db: Database session.
    :param piece: Piece to delete.
    :raises ReferencePieceError: when a score set still uses the piece.
    """
    if db.scalar(select(ScoreSet.id).where(ScoreSet.piece_id == piece.id).limit(1)) is not None:
        raise coded(ReferencePieceError(_(PIECE_IN_USE)), "in_use")
    db.delete(piece)


def _matches(q: str) -> list[ColumnElement[bool]]:
    """Builds the conditions of a search in the reference pieces.

    :param q: Search text, empty for all.
    :return: The conditions.
    """
    return [Piece.account_id.is_(None), *([matches_search(q)] if q.strip() else [])]


def count_reference_pieces(db: Session, q: str = "") -> int:
    """Counts the reference pieces.

    :param db: Database session.
    :param q: Search text, empty for all.
    :return: The number of matches.
    """
    return db.scalar(select(func.count()).select_from(Piece).where(*_matches(q))) or 0


def list_reference_pieces(
    db: Session, q: str = "", limit: int = 200, offset: int = 0
) -> list[Piece]:
    """Lists the reference pieces by title, narrowed by a search.

    :param db: Database session.
    :param q: Search text, empty for all.
    :param limit: Most pieces to return.
    :param offset: Pieces to skip.
    :return: The pieces.
    """
    return list(
        db.scalars(
            select(Piece)
            .where(*_matches(q))
            .order_by(Piece.title.collate("german"), Piece.id)
            .limit(limit)
            .offset(offset)
        )
    )
