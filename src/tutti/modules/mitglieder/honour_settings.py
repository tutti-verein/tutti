# SPDX-License-Identifier: AGPL-3.0-or-later
"""Settings of a club for its honours (#1440, #1442): two rules above the single honour.

Both say when somebody gets no honour although they reach its rule, and both are off until a club
turns them on:

* ``active_covers_supporting``: an awarded honour for active years stands for the steps for
  supporting years and the whole membership of the same issuer, up to the same number of years.
* ``honorary_ends_club_honours``: the honorary membership is the last honour of the club. Honorary
  members get no further honours of the issuer ``verein``, those of the association and the
  district still fall due.

They live in ``register_settings`` (one row per club) and are read by ``honours.py``. The page
"Ehrungskatalog", the API and the assistant write them through ``set_honour_settings``.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session

from tutti.models import RegisterSettings


@dataclass(frozen=True)
class HonourSettings:
    """The rules of a club that stand above the single honour, both off by default.

    :param active_covers_supporting: An active honour stands for the supporting steps below it.
    :param honorary_ends_club_honours: Honorary members get no further honours of the club.
    """

    active_covers_supporting: bool = False
    honorary_ends_club_honours: bool = False


def honour_settings(db: Session, account_id: uuid.UUID) -> HonourSettings:
    """Reads the settings of a club for its honours.

    :param db: Database session.
    :param account_id: The club.
    :return: The settings, the defaults for a club that never set any.
    """
    row = db.get(RegisterSettings, account_id)
    if row is None:
        return HonourSettings()
    return HonourSettings(row.active_covers_supporting, row.honorary_ends_club_honours)


def set_honour_settings(
    db: Session,
    account_id: uuid.UUID,
    *,
    active_covers_supporting: bool | None = None,
    honorary_ends_club_honours: bool | None = None,
) -> HonourSettings:
    """Changes the settings of a club for its honours; what is awarded or planned stays.

    :param db: Database session; flushed, not committed.
    :param account_id: The club.
    :param active_covers_supporting: The new value, ``None`` keeps it.
    :param honorary_ends_club_honours: The new value, ``None`` keeps it.
    :return: The stored settings.
    """
    row = db.get(RegisterSettings, account_id)
    if row is None:
        row = RegisterSettings(account_id=account_id)
        db.add(row)
    if active_covers_supporting is not None:
        row.active_covers_supporting = active_covers_supporting
    if honorary_ends_club_honours is not None:
        row.honorary_ends_club_honours = honorary_ends_club_honours
    db.flush()
    return honour_settings(db, account_id)
