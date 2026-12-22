# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reference pieces of the shared catalog, kept by the app admin (#921).

A reference piece has no account; the groups copy it into their own catalog. The admin pages and
the API both go through these functions, so the rules (title required, no deletion while a score
set uses the piece) are the same.
"""

import uuid
from collections.abc import Mapping

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from tutti.i18n import N_, _
from tutti.models import ImportJob, Piece, ScoreSet
from tutti.modules.noten.catalog.service import matches_search

# Optional text fields of a piece besides the title, in form order
PIECE_FIELDS = ("composer", "arranger", "publisher", "genre", "gema_work_number")
# Marked with N_ and translated where shown, the texts are module constants
TITLE_REQUIRED = N_("Der Titel fehlt.")
PIECE_IN_USE = N_("Das Stück ist noch in Notensätzen in Gebrauch.")


class ReferencePieceError(Exception):
    """A reference piece cannot be saved or deleted; the message is German."""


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
    """
    if not title.strip():
        raise ReferencePieceError(_(TITLE_REQUIRED))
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
        raise ReferencePieceError(_(PIECE_IN_USE))
    # An import job may only have suggested it; the suggestion just goes away
    db.execute(
        update(ImportJob)
        .where(ImportJob.suggested_piece_id == piece.id)
        .values(suggested_piece_id=None)
    )
    db.delete(piece)


def list_reference_pieces(db: Session, q: str = "", limit: int = 200) -> tuple[list[Piece], int]:
    """Lists the reference pieces by title, narrowed by a search.

    :param db: Database session.
    :param q: Search text, empty for all.
    :param limit: Most pieces to return.
    :return: The pieces and the number of all reference pieces (not only the matches).
    """
    statement = select(Piece).where(Piece.account_id.is_(None))
    if q.strip():
        statement = statement.where(matches_search(q))
    pieces = list(db.scalars(statement.order_by(Piece.title.collate("german")).limit(limit)))
    total = db.scalar(select(func.count()).select_from(Piece).where(Piece.account_id.is_(None)))
    return pieces, total or 0
