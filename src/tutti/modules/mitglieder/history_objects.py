# SPDX-License-Identifier: AGPL-3.0-or-later
"""Names and pages of the people of the card index for the change log of the group (#1458)."""

import uuid
from collections.abc import Collection, Mapping
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.history.found import FoundObjects, found_rows
from tutti.history.kinds import HistoryKind
from tutti.i18n import _
from tutti.models import RegisterPerson


def find_people(
    db: Session, ctx: GroupContext, kind: HistoryKind, ids: Collection[uuid.UUID]
) -> FoundObjects:
    """Finds people of the club.

    :param db: Database session.
    :param ctx: Group context.
    :param kind: The kind.
    :param ids: Their ids.
    :return: The people by id, with the name their record holds now.
    """
    query = select(RegisterPerson.id, RegisterPerson.first_name, RegisterPerson.last_name).where(
        RegisterPerson.account_id == ctx.group.account_id, RegisterPerson.id.in_(ids)
    )
    return found_rows(db, query, "/register/people/{}")


def person_name_in(data: Mapping[str, Any]) -> str:
    """Names a deleted person: the history keeps only the member number.

    :param data: Stored details.
    :return: The number in words, empty without one.
    """
    number = data.get("member_number")
    if isinstance(number, int | str) and number:
        return _("Mitgliedsnummer %(number)s") % {"number": number}
    return ""
