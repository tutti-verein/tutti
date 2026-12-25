# SPDX-License-Identifier: AGPL-3.0-or-later
"""Versions of objects a request replaces as a whole (#1111).

Whoever sends the whole content of an object back overwrites what somebody else saved meanwhile.
Such a request therefore names the ``version`` it is based on, and an older one answers 409
``version_conflict``. Objects with a counter of their own (cash registers, shifts) use that; the
others get a ``fingerprint`` of the content, so that no column is needed and a change which the
request would not undo does not count.
"""

import uuid
from collections.abc import Callable, Collection
from typing import Annotated

from fastapi import status
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import ObjectDeletedError

from tutti.api.errors import ApiError
from tutti.api.models import Shown
from tutti.change_seq import lock_groups
from tutti.i18n import N_, _
from tutti.input_limits import MAX_COUNTER, MAX_TOKEN_LENGTH

STALE = N_("Das wurde inzwischen geändert. Bitte lade es neu und prüfe deine Änderungen.")
# Description of the field in every request and answer, so all of them say the same
SEEN_VERSION = (
    "`version` of the object this change is based on; when somebody else saved since, the answer "
    "is 409 `version_conflict` and nothing is written"
)
# A version in a request: whatever does not match is an older one, so nothing checks the limit
SeenNumber = Annotated[int, Shown(maximum=MAX_COUNTER)]
SeenText = Annotated[str, Shown(max_length=MAX_TOKEN_LENGTH)]


def version_conflict(db: Session) -> ApiError:
    """Refuses a change that is based on an older state; what the session wrote is taken back.

    :param db: Database session of the request.
    :return: 409 with the code ``version_conflict``.
    """
    db.rollback()
    return ApiError(status.HTTP_409_CONFLICT, "version_conflict", _(STALE))


def lock_and_compare(
    db: Session, group_ids: Collection[uuid.UUID], seen: str, current: Callable[[], str]
) -> None:
    """Lets one change after the other through and refuses one based on an older state.

    Call it before the first change. The lock is the one of the group, which changes of numbered
    objects take first anyway.

    :param db: Database session; the lock ends with its transaction.
    :param group_ids: Group of the object, and further ones the change gives new numbers.
    :param seen: Version the request is based on.
    :param current: Computes the version now; the session reads everything anew for it.
    :raises ApiError: 409 when they differ, 404 when the object was deleted meanwhile.
    """
    lock_groups(db, group_ids)
    db.expire_all()
    try:
        now = current()
    except ObjectDeletedError as error:
        db.rollback()
        raise ApiError(status.HTTP_404_NOT_FOUND, "not_found") from error
    if now != seen:
        raise version_conflict(db)
