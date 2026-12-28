# SPDX-License-Identifier: AGPL-3.0-or-later
"""Changes the personal layout of the tiles of a group: set as a whole, reset (#672).

Used by ``PUT`` and ``DELETE /api/v1/g/{slug}/overview/preferences``. The web has no page for it
since #1365, there a member orders the blocks of the start page (``tutti.home_blocks.service``).
The functions flush but never commit, the caller does. Only a real member has a layout; for an app
admin who is no member nothing can be saved.
"""

from collections.abc import Iterable, Mapping, Sequence

from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.models import Membership
from tutti.overview_prefs import normalize_prefs


class OverviewNotCustomizable(Exception):
    """The user is no member of the group (an app admin looking in), so there is no layout."""


def layout_membership(ctx: GroupContext) -> Membership:
    """Gives the membership that carries the layouts.

    :param ctx: Group context of the request.
    :return: The stored membership.
    :raises OverviewNotCustomizable: For an app admin without membership.
    """
    if not ctx.is_member:
        raise OverviewNotCustomizable
    return ctx.membership


def reset_layout(db: Session, ctx: GroupContext) -> bool:
    """Restores the default: registry order, nothing hidden.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the request.
    :return: ``True`` when a layout was stored before.
    :raises OverviewNotCustomizable: For an app admin without membership.
    """
    membership = layout_membership(ctx)
    changed = membership.overview_prefs is not None
    membership.overview_prefs = None
    db.flush()
    return changed


def save_layout(
    db: Session,
    ctx: GroupContext,
    tiles: Mapping[str, Sequence[str]],
    hidden: Iterable[str],
) -> None:
    """Replaces the whole layout with lists of keys, as the API receives them.

    Well-formed keys that the member does not have (module off, no right) are stored as given and
    skipped when the overview is built, so they work again when the module comes back; rights are
    never touched by this.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the request.
    :param tiles: Tile keys in the wanted order, by area key.
    :param hidden: Keys of the tiles to hide.
    :raises OverviewNotCustomizable: For an app admin without membership.
    :raises InvalidOverviewPrefs: When a key is malformed or a list is too long.
    """
    membership = layout_membership(ctx)
    membership.overview_prefs = normalize_prefs(tiles, hidden)
    db.flush()
