# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the answers of an offline sync depend on besides the change numbers (#1062, #1064, #1120).

A cursor of a sync names the last change the app holds. What the answer says about an object
also depends on who asks: the rights decide about purchase data, confidential items or the
memo of a member. Nothing numbers the objects again when these rights change, so the cursor
carries a fingerprint and the sync starts over when it no longer fits.

The rights come from the request itself. ``groups.rights_version`` does not fit: the rights of an
app admin come from the token and raise no counter, the counter, read after the rights, can already
name a change the answer does not know yet, and it rises with every role of anybody, which would
make every device of the group load all its stocks again.
"""

import hashlib
import json
from typing import Any

from sqlalchemy import String, cast, func, literal_column, select
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.models import Membership


def condensed(*parts: Any) -> str:
    """Condenses what an answer depends on into a short text.

    :param parts: Lists, numbers and texts; anything else counts with its ``str()``.
    :return: 16 hex characters, the same for the same parts.
    """
    return hashlib.sha256(json.dumps(parts, default=str).encode()).hexdigest()[:16]


def view_of(db: Session, ctx: GroupContext) -> str:
    """Names the member, their rights, the club, its modules and who belongs to the group.

    The members stay in it: somebody who joins or leaves can alter names and lists in an answer,
    the database empties the links to them without numbering the objects again. The roles of others
    decide about nothing in an answer. The numbers count per club, so a group that moved to another
    one starts again, and so does one that got other books of its club (#1389); a module switched on
    or off changes what an answer names of its objects.

    :param db: Database session.
    :param ctx: Group context of the request, with the rights it is answered with.
    :return: A short fingerprint for the cursor.
    """
    members = db.scalar(
        select(
            func.md5(
                func.string_agg(
                    cast(Membership.id, String),
                    aggregate_order_by(literal_column("','"), Membership.id),
                )
            )
        ).where(Membership.group_id == ctx.group.id)
    )
    group = ctx.group
    return condensed(
        group.id,
        # The id of the account while the group shares the main books
        group.books_id,
        sorted(group.enabled_modules),
        ctx.user.id,
        sorted(ctx.permissions),
        members,
    )
