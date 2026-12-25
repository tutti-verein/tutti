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
cursor belongs to the group the call was made in, a change of the own rights there makes it expire.
"""

from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import Field
from sqlalchemy import select

from tutti.access import ApiGroupAccess
from tutti.api.sync import DeletedOut, Since, SyncPageOut, cursor_expired
from tutti.change_sync import CursorExpiredError
from tutti.clock import today
from tutti.db import DbSession
from tutti.models import RegisterPerson
from tutti.modules.mitglieder import people as service
from tutti.modules.mitglieder.access import WRITE, account_scope
from tutti.modules.mitglieder.people_api import RegisterPersonOut, sheets_out
from tutti.modules.mitglieder.sync import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    PERSON,
    changes_since,
    purge_deleted,
)
from tutti.sync_view import view_of

router = APIRouter(prefix="/api/v1/g/{slug}/register", tags=["register"])


class RegisterSyncOut(SyncPageOut):
    """One page of changes of the card index."""

    people: list[RegisterPersonOut] = Field(
        description="New and changed people as master sheets, without memo and access link"
    )
    deleted: list[DeletedOut] = Field(description="People that are gone, `kind` is always `person`")


@router.get("/sync", response_model=RegisterSyncOut)
def list_register_changes(
    ctx: ApiGroupAccess,
    db: DbSession,
    since: Since = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> RegisterSyncOut:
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
        page = changes_since(db, account_id, view_of(db, ctx), since, limit)
    except CursorExpiredError as error:
        raise cursor_expired() from error
    day = today()
    restricted = ctx.can(WRITE)
    listed = page.ids(PERSON)
    found = {
        person.id: person
        for person in db.scalars(
            select(RegisterPerson).where(
                RegisterPerson.id.in_(listed), RegisterPerson.account_id == account_id
            )
        )
    }
    sheets = service.person_sheets(db, [found[each] for each in listed if each in found], day)
    people = sheets_out(db, sheets, with_memo=False, with_restricted=restricted)
    # A person listed but gone meanwhile (deleted between listing and loading) is gone
    gone = [each for each in listed if each not in found]
    return RegisterSyncOut(
        cursor=page.cursor.encode(),
        has_more=page.has_more,
        full=page.full,
        people=people,
        deleted=[
            DeletedOut(kind=PERSON, id=each)
            for each in [*(each for _kind, each in page.deleted), *gone]
        ],
    )
