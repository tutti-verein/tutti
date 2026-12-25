# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pieces of the catalog as far as the core needs them, too.

A piece belongs to an account or, without one, to the shared catalog of the installation. The app
admin keeps that catalog (``admin/reference.py``) and moves groups between accounts
(``groups/accounts.py``), both without the module "Noten", which holds everything else about pieces
(``modules/noten/catalog/service.py``) and uses the functions here.
"""

import uuid

from sqlalchemy import ColumnElement, func, or_

from tutti.i18n import N_
from tutti.models import Piece

SIMILARITY_MATCH_OPERATOR = "%>"
# Texts of a piece by their field; as long as forScore's (#1233)
PIECE_TEXTS = {
    "title": N_("Titel"),
    "composer": N_("Komponist"),
    "arranger": N_("Arrangeur"),
    "publisher": N_("Verlag"),
    "genre": N_("Genre"),
    "gema_work_number": N_("GEMA-Werknummer"),
}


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
