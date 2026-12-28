# SPDX-License-Identifier: AGPL-3.0-or-later
"""Personal layout of the tiles of a group: format, validation and the merge rule (#672).

A member orders the tiles inside each area of the overview of a group and hides single tiles. Only
the API still offers it: the web shows the blocks of "Für mich" on the start page, whose layout is
``tutti.home_blocks.layout`` (#1365), it shares the shape of the keys and the merge rule.
The areas stand in the order of the sidebar and cannot be moved (#735). The setting is stored on the
membership (``Membership.overview_prefs``) as lists of the stable keys of ``OverviewArea`` and
``OverviewTile``::

    {"tiles": {"music": ["setlists", "scores"]},
     "hidden": ["folder"]}

``NULL`` means the default (registry order, nothing hidden). Layouts saved before #735 may still
carry an ``"areas"`` list; it is neither read nor written any more and disappears with the next
change. This module only knows the format; the core applies it in
``tutti.modules.overview_sections`` and changes it in ``tutti.overview_edit``.
Rights are not part of it: a tile the member may not see never shows up, whatever is stored.
"""

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

# Shape of an area or tile key (lower case, digits, hyphen, underscore); anything else is not stored
MAX_KEY_LENGTH = 40
KEY_PATTERN = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
# Upper limits that keep the stored value small: areas with tiles, tiles per area, hidden tiles
MAX_AREAS = 50
MAX_TILES_PER_AREA = 100
MAX_HIDDEN = 500


class InvalidOverviewPrefs(ValueError):
    """The submitted layout is malformed; the message is for the developer or the API client."""

    def __init__(self, message: str, field: str) -> None:
        """Stores the message and the field.

        :param message: What is wrong.
        :param field: ``tiles``, ``blocks`` or ``hidden``, with the way to the key like
            ``tiles.music.2``.
        """
        super().__init__(message)
        self.field = field


@dataclass(frozen=True)
class OverviewPrefs:
    """A layout as the logic reads it.

    :param tiles: tile keys in the member's order, by area key
    :param hidden: keys of the tiles the member hides
    """

    tiles: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    hidden: frozenset[str] = frozenset()


def is_key(value: object) -> bool:
    """Tells whether a value has the shape of a key.

    :param value: Anything read from storage or a request.
    :return: ``True`` for a string matching ``KEY_PATTERN``.
    """
    return isinstance(value, str) and KEY_PATTERN.fullmatch(value) is not None


# Tile keys used before #735 for the counted "Für mich" tiles, now the key of the menu entry
LEGACY_TILE_KEYS = {"my-equipment": "inventory-mine", "my-tasks": "organisation-mine"}


def _unique_keys(values: object) -> tuple[str, ...]:
    """Reads a list of keys leniently: wrong shapes and duplicates drop out, order stays.

    :param values: Value read from storage.
    :return: Valid keys with legacy tile keys renamed (``LEGACY_TILE_KEYS``), first occurrence
        only; empty when ``values`` is no list.
    """
    if not isinstance(values, list):
        return ()
    return tuple(
        dict.fromkeys(LEGACY_TILE_KEYS.get(value, value) for value in values if is_key(value))
    )


def read_prefs(raw: object) -> OverviewPrefs:
    """Reads a stored layout and ignores everything that does not fit.

    Reading never fails: a value written by an older or newer release, or damaged by hand, yields
    the usable part (or the default). Unknown but well-formed keys stay, they are skipped when the
    layout is applied. An area order stored before #735 (``"areas"``) is ignored.

    :param raw: Value of ``Membership.overview_prefs``.
    :return: The layout; the default when ``raw`` is ``None`` or not a mapping.
    """
    if not isinstance(raw, dict):
        return OverviewPrefs()
    raw_tiles = raw.get("tiles")
    tiles = (
        {
            area: _unique_keys(keys)
            for area, keys in raw_tiles.items()
            if is_key(area) and isinstance(keys, list)
        }
        if isinstance(raw_tiles, dict)
        else {}
    )
    return OverviewPrefs(tiles, frozenset(_unique_keys(raw.get("hidden"))))


def checked_keys(values: Iterable[str], limit: int, what: str, path: str) -> list[str]:
    """Validates a list of keys strictly for saving.

    :param values: Keys submitted by the client.
    :param limit: Maximum number of distinct keys.
    :param what: Name of the list for the error message.
    :param path: Path of the list in the request.
    :return: The keys without duplicates, order kept.
    :raises InvalidOverviewPrefs: When a key is malformed or the list is too long.
    """
    given = list(values)
    for place, key in enumerate(given):
        if not is_key(key):
            raise InvalidOverviewPrefs(f"{what}: invalid key {key!r}", f"{path}.{place}")
    keys = list(dict.fromkeys(given))
    if len(keys) > limit:
        raise InvalidOverviewPrefs(f"{what}: more than {limit} entries", path)
    return keys


def normalize_prefs(
    tiles: Mapping[str, Sequence[str]],
    hidden: Iterable[str],
) -> dict[str, Any]:
    """Validates a submitted layout and turns it into the stored form.

    :param tiles: Tile keys in the wanted order, by area key.
    :param hidden: Keys of the tiles to hide.
    :return: Value for ``Membership.overview_prefs``: duplicates removed, order kept, empty lists
        and areas left out of ``tiles``; no area order (#735).
    :raises InvalidOverviewPrefs: When a key is malformed or a list is too long.
    """
    if len(tiles) > MAX_AREAS:
        raise InvalidOverviewPrefs(f"tiles: more than {MAX_AREAS} areas", "tiles")
    checked_tiles: dict[str, list[str]] = {}
    for area, keys in tiles.items():
        if not is_key(area):
            raise InvalidOverviewPrefs(f"tiles: invalid key {area!r}", "tiles")
        if ordered := checked_keys(keys, MAX_TILES_PER_AREA, f"tiles[{area}]", f"tiles.{area}"):
            checked_tiles[area] = ordered
    return {
        "tiles": checked_tiles,
        "hidden": sorted(checked_keys(hidden, MAX_HIDDEN, "hidden", "hidden")),
    }


def merge_order(default: Sequence[str], saved: Sequence[str]) -> list[str]:
    """Orders items by a saved list while newcomers keep their place among their neighbours.

    The merge rule for the tiles of an area: items named in ``saved`` come first, in ``saved``
    order (unknown ones dropped). Each item missing from ``saved`` (a new module, a new tile) is
    put directly behind the item that precedes it in ``default``, or at the very front when it
    leads ``default``. Several newcomers in a row keep their default order. With an empty ``saved``
    the result is ``default``.

    :param default: Keys in the default (registry) order, the items that exist now.
    :param saved: Keys in the member's order, may name items that no longer exist or are repeated.
    :return: Every key of ``default`` exactly once.
    """
    present = set(default)
    result = list(dict.fromkeys(key for key in saved if key in present))
    for index, key in enumerate(default):
        if key in result:
            continue
        result.insert(result.index(default[index - 1]) + 1 if index else 0, key)
    return result
