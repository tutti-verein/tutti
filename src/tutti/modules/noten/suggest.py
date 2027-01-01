# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fields of the module "Noten" whose input suggests existing values.

Metadata of pieces come from the catalog the group may see (its account and the reference
catalog), storage locations from the score sets of the group. A request for a printed part (#1467)
suggests the score sets of the group and, to the Notenwart, its members.
"""

from collections.abc import Callable

from sqlalchemy import func, select
from sqlalchemy.orm import InstrumentedAttribute, Session

from tutti.access import GroupContext
from tutti.i18n import _l, lazy_pgettext
from tutti.loans.service import recipient_suggestions
from tutti.models import Membership, Piece, ScoreSet, User
from tutti.modules.noten.catalog.service import visible_to
from tutti.modules.noten.part_requests.service import piece_text
from tutti.suggest.fields import SuggestField, Suggestion, distinct_values

READ = "noten.lesen"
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


def _members(db: Session, ctx: GroupContext, text: str, limit: int) -> list[Suggestion]:
    """Finds members of the group by name.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param text: Text typed so far.
    :param limit: Most suggestions.
    :return: The suggestions by name.
    """
    names = (
        select(User.display_name, func.count())
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.group_id == ctx.group.id)
        .group_by(User.display_name)
        .order_by(func.lower(User.display_name))
        .limit(limit)
    )
    if text.strip():
        names = names.where(User.display_name.icontains(text.strip(), autoescape=True))
    return [Suggestion(name, count) for name, count in db.execute(names)]


def _score_sets(db: Session, ctx: GroupContext, text: str, limit: int) -> list[Suggestion]:
    """Finds score sets of the group by title or archive number.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param text: Text typed so far.
    :param limit: Most suggestions.
    :return: The titles with their archive number, those starting with the text first.
    """
    needle = text.strip()
    query = (
        select(Piece.title, ScoreSet.archive_number)
        .join(ScoreSet, ScoreSet.piece_id == Piece.id)
        .where(ScoreSet.group_id == ctx.group.id)
        .limit(limit)
    )
    if needle:
        query = query.where(
            Piece.title.icontains(needle, autoescape=True)
            | ScoreSet.archive_number.icontains(needle, autoescape=True)
        ).order_by(Piece.title.istartswith(needle, autoescape=True).desc())
    rows = db.execute(query.order_by(func.lower(Piece.title), ScoreSet.archive_number))
    return [Suggestion(value, 1) for value in dict.fromkeys(piece_text(*row) for row in rows)]


FIELDS = (
    SuggestField("noten.composer", _l("Komponist"), WRITE, _piece_values(Piece.composer)),
    SuggestField("noten.arranger", _l("Arrangeur"), WRITE, _piece_values(Piece.arranger)),
    SuggestField("noten.publisher", _l("Verlag"), WRITE, _piece_values(Piece.publisher)),
    SuggestField("noten.genre", _l("Genre"), WRITE, _piece_values(Piece.genre)),
    SuggestField("noten.storage_location", _l("Lagerort"), WRITE, _storage_locations),
    SuggestField("noten.loan_recipient", _l("Empfänger"), LEND, _loan_recipients),
    SuggestField("noten.part_request_person", _l("Musiker"), WRITE, _members),
    SuggestField("noten.part_request_piece", lazy_pgettext("Noten", "Stück"), READ, _score_sets),
)
