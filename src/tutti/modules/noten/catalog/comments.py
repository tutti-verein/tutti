# SPDX-License-Identifier: AGPL-3.0-or-later
"""Comments of the members on a score set, for the pages and the API (#1092)."""

from sqlalchemy.orm import Session

from tutti.i18n import _
from tutti.models import ScoreSet, ScoreSetComment, User


class EmptyCommentError(ValueError):
    """A comment without text; the message is German."""

    field = "body"


def write_comment(db: Session, score_set: ScoreSet, author: User, body: str) -> ScoreSetComment:
    """Adds a comment to a score set; every member may comment.

    :param db: Database session; flushed, the caller commits.
    :param score_set: Score set of the group of the author.
    :param author: Member who writes.
    :param body: Text as entered.
    :return: The new comment.
    :raises EmptyCommentError: When the text is empty. The API answers so, the page ignores it.
    """
    text = body.strip()
    if not text:
        raise EmptyCommentError(_("Der Kommentar ist leer."))
    comment = ScoreSetComment(score_set_id=score_set.id, author_id=author.id, body=text)
    db.add(comment)
    db.flush()
    return comment


def may_delete_comment(comment: ScoreSetComment, user: User, *, can_write: bool) -> bool:
    """Tells whether somebody may delete a comment.

    :param comment: The comment.
    :param user: Member who asks.
    :param can_write: Whether the member may change the score sets (``noten.schreiben``).
    :return: ``True`` for the author and for editors.
    """
    return can_write or comment.author_id == user.id
