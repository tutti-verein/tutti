# SPDX-License-Identifier: AGPL-3.0-or-later
"""Changes the personal layout of the overview page: hide, move, reset, set as a whole (#672).

Used by the edit mode of the page and by ``PUT /api/v1/g/{slug}/overview/preferences``. Every
operation works on what the member sees right now (``overview_sections`` with hidden tiles
included), changes one thing and stores the complete order, so the result does not depend on how
the registry looks later. The functions flush but never commit, the caller does. Only a real
member has a layout; for an app admin who is no member nothing can be saved.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from typing import Any, Literal

from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.modules import OverviewSection, overview_sections
from tutti.overview_prefs import normalize_prefs, read_prefs

Direction = Literal["up", "down"]


class OverviewNotCustomizable(Exception):
    """The user is no member of the group (an app admin looking in), so there is no layout."""


class UnknownOverviewKey(LookupError):
    """The area or tile is not on the user's overview (unknown, module off, or no right)."""


def _membership(ctx: GroupContext):
    """Gives the membership that carries the layout.

    :param ctx: Group context of the request.
    :return: The stored membership.
    :raises OverviewNotCustomizable: For an app admin without membership.
    """
    if not ctx.is_member:
        raise OverviewNotCustomizable
    return ctx.membership


def _layout(sections: Sequence[OverviewSection]) -> dict[str, Any]:
    """Describes what the member sees as a complete layout value.

    :param sections: Result of ``overview_sections(..., include_hidden=True)``.
    :return: Value for ``Membership.overview_prefs`` with every visible area and keyed tile.
    """
    return normalize_prefs(
        [section.area.key for section in sections],
        {
            section.area.key: [link.key for link in section.tiles if link.key]
            for section in sections
        },
        [link.key for section in sections for link in section.tiles if link.hidden],
    )


def _store(db: Session, ctx: GroupContext, sections: Sequence[OverviewSection]) -> None:
    """Saves the order shown in ``sections`` and keeps hidden tiles that are not visible now.

    Tiles hidden earlier whose module is off or whose right is gone stay hidden, so they are still
    hidden once they come back. Their position is not kept.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the request.
    :param sections: The new order, hidden tiles included.
    """
    membership = _membership(ctx)
    layout = _layout(sections)
    shown = {link.key for section in sections for link in section.tiles}
    kept = sorted(read_prefs(membership.overview_prefs).hidden - shown)
    layout["hidden"] = sorted({*layout["hidden"], *kept})
    membership.overview_prefs = layout
    db.flush()


def _current(db: Session, ctx: GroupContext) -> list[OverviewSection]:
    """Reads the member's overview with the hidden tiles, checking that a layout can exist.

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: The sections as the edit mode shows them.
    :raises OverviewNotCustomizable: For an app admin without membership.
    """
    _membership(ctx)
    return overview_sections(db, ctx, include_hidden=True)


def _swap(items: list, index: int, direction: Direction) -> bool:
    """Moves one list item a step, if there is room.

    :param items: List changed in place.
    :param index: Position of the item.
    :param direction: ``"up"`` towards the front, ``"down"`` towards the end.
    :return: ``False`` at the edge, where nothing moves.
    """
    target = index - 1 if direction == "up" else index + 1
    if not 0 <= target < len(items):
        return False
    items[index], items[target] = items[target], items[index]
    return True


def set_tile_hidden(db: Session, ctx: GroupContext, tile_key: str, hidden: bool) -> bool:
    """Hides or shows one tile.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the request.
    :param tile_key: Key of the tile.
    :param hidden: ``True`` to hide, ``False`` to show again.
    :return: ``True`` when the layout changed.
    :raises OverviewNotCustomizable: For an app admin without membership.
    :raises UnknownOverviewKey: When the member has no such tile.
    """
    sections = _current(db, ctx)
    found = False
    for index, section in enumerate(sections):
        links = list(section.tiles)
        for position, link in enumerate(links):
            if tile_key and link.key == tile_key:
                found = True
                if link.hidden == hidden:
                    return False
                links[position] = replace(link, hidden=hidden)
                sections[index] = OverviewSection(section.area, tuple(links))
    if not found:
        raise UnknownOverviewKey(tile_key)
    _store(db, ctx, sections)
    return True


def move_tile(db: Session, ctx: GroupContext, tile_key: str, direction: Direction) -> bool:
    """Moves a tile one step inside its area, hidden tiles counting as well.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the request.
    :param tile_key: Key of the tile.
    :param direction: ``"up"`` or ``"down"``.
    :return: ``False`` when the tile already sits at that edge (nothing is saved).
    :raises OverviewNotCustomizable: For an app admin without membership.
    :raises UnknownOverviewKey: When the member has no such tile.
    """
    sections = _current(db, ctx)
    for index, section in enumerate(sections):
        links = list(section.tiles)
        position = next(
            (i for i, link in enumerate(links) if tile_key and link.key == tile_key), None
        )
        if position is None:
            continue
        if not _swap(links, position, direction):
            return False
        sections[index] = OverviewSection(section.area, tuple(links))
        _store(db, ctx, sections)
        return True
    raise UnknownOverviewKey(tile_key)


def move_area(db: Session, ctx: GroupContext, area_key: str, direction: Direction) -> bool:
    """Moves an area one step among the areas, areas with only hidden tiles counting as well.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the request.
    :param area_key: Key of the area.
    :param direction: ``"up"`` or ``"down"``.
    :return: ``False`` when the area already sits at that edge (nothing is saved).
    :raises OverviewNotCustomizable: For an app admin without membership.
    :raises UnknownOverviewKey: When the member has no such area.
    """
    sections = _current(db, ctx)
    position = next((i for i, s in enumerate(sections) if s.area.key == area_key), None)
    if position is None:
        raise UnknownOverviewKey(area_key)
    if not _swap(sections, position, direction):
        return False
    _store(db, ctx, sections)
    return True


def reset_layout(db: Session, ctx: GroupContext) -> bool:
    """Restores the default: registry order, nothing hidden.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the request.
    :return: ``True`` when a layout was stored before.
    :raises OverviewNotCustomizable: For an app admin without membership.
    """
    membership = _membership(ctx)
    changed = membership.overview_prefs is not None
    membership.overview_prefs = None
    db.flush()
    return changed


def save_layout(
    db: Session,
    ctx: GroupContext,
    areas: Sequence[str],
    tiles: Mapping[str, Sequence[str]],
    hidden: Iterable[str],
) -> None:
    """Replaces the whole layout with lists of keys, as the API receives them.

    Well-formed keys that the member does not have (module off, no right) are stored as given and
    skipped when the page is built, so they work again when the module comes back; rights are never
    touched by this.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the request.
    :param areas: Area keys in the wanted order.
    :param tiles: Tile keys in the wanted order, by area key.
    :param hidden: Keys of the tiles to hide.
    :raises OverviewNotCustomizable: For an app admin without membership.
    :raises InvalidOverviewPrefs: When a key is malformed or a list is too long.
    """
    membership = _membership(ctx)
    membership.overview_prefs = normalize_prefs(areas, tiles, hidden)
    db.flush()
