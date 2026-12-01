# SPDX-License-Identifier: AGPL-3.0-or-later
"""Finding the field of a request and asking its module for suggestions."""

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.suggest.fields import SuggestField, Suggestion

# Most suggestions per request; a list that long is already more than anyone reads
MAX_SUGGESTIONS = 10


def field_for(ctx: GroupContext, key: str) -> SuggestField:
    """Finds a field with suggestions among the modules the user may use.

    :param ctx: Group context of the request.
    :param key: Key of the field, ``<module>.<field>``.
    :return: The field.
    :raises HTTPException: 404 when no usable module announces it, 403 without its permission.
    """
    from tutti.modules import usable_modules

    for module in usable_modules(ctx):
        for field in module.suggest_fields:
            if field.key == key:
                if not ctx.can(field.permission):
                    raise HTTPException(status.HTTP_403_FORBIDDEN)
                return field
    raise HTTPException(status.HTTP_404_NOT_FOUND)


def suggest(db: Session, ctx: GroupContext, key: str, text: str) -> list[Suggestion]:
    """Returns the existing values for a field.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param key: Key of the field.
    :param text: Text typed so far, may be empty.
    :return: At most ``MAX_SUGGESTIONS`` values.
    :raises HTTPException: As ``field_for``.
    """
    field = field_for(ctx, key)
    return field.query(db, ctx, text[:200], MAX_SUGGESTIONS)
