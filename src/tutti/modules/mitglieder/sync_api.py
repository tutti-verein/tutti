# SPDX-License-Identifier: AGPL-3.0-or-later
"""API of the offline sync of the card index at ``/api/v1/g/{slug}/register/sync`` (#726).

``GET`` lists the people that are new, changed or gone since a cursor. The answer carries each
changed person as the master sheet (``RegisterPersonOut``) with the rules of the sheet of the
caller, except that the memo and the open access link are never part of it (``memo`` and
``access_link`` are ``null`` even for the keeper): the app keeps no note and no link. Custom
fields with the visibility ``bearbeiten`` and the photo of people who have not shared it come only
for the keeper (``mitglieder.bearbeiten``), as on the sheet. Bank data, fees, honours,
qualifications and relations are no part of the sync. ``age``, ``minor``, ``main_status`` and the
active years refer to the day of the answer (``on``).

The sync belongs to the club: every group of it with the module on lists the same people. The
cursor belongs to the group the call was made in, a change of rights there makes it expire.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field

from tutti.access import ApiGroupAccess
from tutti.clock import today
from tutti.db import DbSession
from tutti.models import RegisterPerson
from tutti.modules.mitglieder import people as service
from tutti.modules.mitglieder.access import WRITE, account_scope
from tutti.modules.mitglieder.people_api import RegisterPersonOut, sheet_out
from tutti.modules.mitglieder.sync import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    CursorExpiredError,
    changes_since,
    purge_deleted,
)

router = APIRouter(prefix="/api/v1/g/{slug}/register", tags=["register"])

CURSOR_EXPIRED = "cursor_expired"


class RegisterChangesOut(BaseModel):
    """One page of changes of the card index."""

    cursor: str = Field(description="Opaque cursor for the next call; keep it as it is")
    has_more: bool = Field(description="Another page follows right away: ask again at once")
    full: bool = Field(description="The page belongs to a full sync (the call had no cursor)")
    people: list[RegisterPersonOut] = Field(
        description="New and changed people as master sheets, without memo and access link"
    )
    deleted: list[uuid.UUID] = Field(description="Ids of people that are gone")


@router.get("/sync", response_model=RegisterChangesOut)
def list_register_changes(
    ctx: ApiGroupAccess,
    db: DbSession,
    since: Annotated[str | None, Query(description="Cursor of the previous answer")] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> RegisterChangesOut:
    """Lists the people of the card index changed, new or gone since the cursor.

    :param ctx: Group context with ``mitglieder.lesen``, checked by the registry.
    :param db: Database session of the request.
    :param since: Cursor from the previous answer; left out starts a full sync.
    :param limit: People and deletions per page.
    :return: The page with the cursor for the next call.
    :raises HTTPException: 410 with code ``cursor_expired`` when the cursor is too old, damaged or
        from before a change of rights.
    """
    account_id = account_scope(ctx)
    purge_deleted(db, account_id)
    db.commit()
    try:
        page = changes_since(db, ctx.group, account_id, since, limit)
    except CursorExpiredError as error:
        raise HTTPException(
            status.HTTP_410_GONE,
            {
                "code": CURSOR_EXPIRED,
                "message": "Der Stand ist zu alt. Bitte alles neu abgleichen.",
            },
        ) from error
    day = today()
    restricted = ctx.can(WRITE)
    people: list[RegisterPersonOut] = []
    gone = []
    for person_id in page.changed:
        # A person listed but gone meanwhile (deleted between listing and loading) is gone
        if db.get(RegisterPerson, person_id) is None:
            gone.append(person_id)
            continue
        sheet = service.person_sheet(db, account_id, person_id, day)
        people.append(sheet_out(db, sheet, with_memo=False, with_restricted=restricted))
    return RegisterChangesOut(
        cursor=page.cursor.encode(),
        has_more=page.has_more,
        full=page.full,
        people=people,
        deleted=[*page.deleted, *gone],
    )
