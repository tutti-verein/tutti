# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fields of the module "Noten" whose input suggests existing values.

Metadata of pieces come from the catalog the group may see (its account and the reference
catalog), storage locations from the score sets of the group.
"""

from collections.abc import Callable

from sqlalchemy.orm import InstrumentedAttribute, Session

from tutti.access import GroupContext
from tutti.i18n import _l
from tutti.loans.service import recipient_suggestions
from tutti.models import Piece, ScoreSet
from tutti.modules.noten.catalog.service import visible_to
from tutti.suggest.fields import SuggestField, Suggestion, distinct_values

WRITE = "noten.schreiben"
LEND = "noten.ausleihen"


def _piece_values(
    column: InstrumentedAttribute[str | None],
) -> Callable[[Session, GroupContext, str, int], list[Suggestion]]:
    """Builds the query for a text column of the catalog.

    :param column: Column of ``Piece``.
    :return: Query for ``SuggestField``.
    """

    def query(db: Session, ctx: GroupContext, text: str, limit: int) -> list[Suggestion]:
        """Finds values of the column among the pieces the group may see.

        :param db: Database session.
        :param ctx: Group context of the request.
        :param text: Text typed so far.
        :param limit: Most suggestions.
        :return: The suggestions.
        """
        return distinct_values(db, column, [visible_to(ctx.group.account_id)], text, limit)

    return query


def _storage_locations(db: Session, ctx: GroupContext, text: str, limit: int) -> list[Suggestion]:
    """Finds storage locations used by the score sets of the group.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param text: Text typed so far.
    :param limit: Most suggestions.
    :return: The suggestions.
    """
    return distinct_values(
        db, ScoreSet.storage_location, [ScoreSet.group_id == ctx.group.id], text, limit
    )


def _loan_recipients(db: Session, ctx: GroupContext, text: str, limit: int) -> list[Suggestion]:
    """Finds members of the group and earlier recipients of loans.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param text: Text typed so far.
    :param limit: Most suggestions.
    :return: The suggestions.
    """
    return recipient_suggestions(db, ctx.group, text, limit, ctx.can("mitglieder.lesen"))


FIELDS = (
    SuggestField("noten.composer", _l("Komponist"), WRITE, _piece_values(Piece.composer)),
    SuggestField("noten.arranger", _l("Arrangeur"), WRITE, _piece_values(Piece.arranger)),
    SuggestField("noten.publisher", _l("Verlag"), WRITE, _piece_values(Piece.publisher)),
    SuggestField("noten.genre", _l("Genre"), WRITE, _piece_values(Piece.genre)),
    SuggestField("noten.storage_location", _l("Lagerort"), WRITE, _storage_locations),
    SuggestField("noten.loan_recipient", _l("Empfänger"), LEND, _loan_recipients),
)
