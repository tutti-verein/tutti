# SPDX-License-Identifier: AGPL-3.0-or-later
"""Changes of a group since a cursor, for the offline sync of the native app.

Score sets, setlists and deletion records carry a change number of their group (see ``events``).
A page lists them ordered by ``(change_seq, kind, id)`` and ends with a cursor that names the
last entry. The cursor is opaque for the app: base64 of a small JSON object.

Without a cursor the app gets a full sync: every score set and setlist, no deletion records, and
the cursor remembers the number the full sync started at. After the last page the app continues
from that number, so whatever changed or was deleted meanwhile reaches it as a delta. A cursor
from before the newest expired deletion record (``groups.change_floor``) or one ahead of the
group's counter is refused with ``CursorExpiredError``; the app then syncs in full.

The answer also depends on who asks: the rights decide what it says about loans, the member's own
instruments which parts are ``own``. None of that numbers a score set again, so the cursor carries
a fingerprint of it (``view_of``) and is refused when it changed (#1062). The fingerprint names
the group too, a cursor of another group never fits.
"""

import json
import uuid
from collections.abc import Iterable

from sqlalchemy.orm import Session

from tutti.change_sync import (
    DELTA,
    GROUP_NUMBERS,
    ChangePage,
    by_number,
    expired_before,
    numbered,
    opened,
    page_of,
    purge_records,
)
from tutti.models import Group, ScoreSet, Setlist, SyncDeletion
from tutti.modules.noten.sync.events import SCORE_SET, SETLIST
from tutti.parts import OwnPart
from tutti.sync_view import condensed

# Newest field of an answer that apps need for objects nobody changes. Naming it in the fingerprint
# makes every app sync in full once after the update; files it has already are not loaded again.
# Without it the codes of labels printed before would never arrive (#1339).
NEWEST_FIELD = "short_code"


def purge_deleted(db: Session, group: Group) -> None:
    """Drops expired deletion records of a group and raises its floor past them.

    :param db: Database session, the caller commits.
    :param group: The group.
    """
    purge_records(
        db,
        GROUP_NUMBERS,
        group.id,
        SyncDeletion,
        SyncDeletion.group_id == group.id,
        SyncDeletion.deleted_at < expired_before(),
    )


def view_of(group_id: uuid.UUID, rights: Iterable[str], own_parts: Iterable[OwnPart]) -> str:
    """Condenses what an answer depends on besides the change numbers.

    :param group_id: The group.
    :param rights: Permissions the request was answered with. Not ``groups.rights_version``: the
        rights of an app admin come from the token and raise no counter, and read after the
        permissions it could name a change the answer does not know yet.
    :param own_parts: Instruments of the member's profile.
    :return: A short fingerprint, the same for the same group, rights and instruments.
    """
    own = sorted(json.dumps([str(o.instrument_id), o.tuning, o.part]) for o in own_parts)
    return condensed(group_id, sorted(rights), own, NEWEST_FIELD)


def changes_since(
    db: Session,
    group: Group,
    rights: Iterable[str],
    own_parts: Iterable[OwnPart],
    cursor_text: str | None,
    limit: int,
) -> ChangePage:
    """Lists what changed in a group after a cursor, at most ``limit`` entries.

    :param db: Database session.
    :param group: The group, its counters are read fresh.
    :param rights: Permissions of the member who asks, as this request uses them.
    :param own_parts: Instruments of the member who asks, they decide which parts are ``own``.
    :param cursor_text: Cursor of the previous call, empty or ``None`` for a full sync.
    :param limit: Entries per page.
    :return: The page.
    :raises CursorExpiredError: When the cursor is too old, does not fit the group, or the
        member's rights or instruments changed since.
    """
    view = view_of(group.id, rights, own_parts)
    cursor, _current = opened(db, GROUP_NUMBERS, group.id, view, cursor_text, (SCORE_SET, SETLIST))
    parts = [
        numbered(cursor, table.change_seq, kind, table.id, False).where(table.group_id == group.id)
        for kind, table in ((SCORE_SET, ScoreSet), (SETLIST, Setlist))
    ]
    if cursor.mode == DELTA:
        record = SyncDeletion
        parts.append(
            numbered(cursor, record.change_seq, record.kind, record.object_id, True).where(
                record.group_id == group.id
            )
        )
    return page_of(cursor, by_number(db, cursor, limit, *parts), limit)
