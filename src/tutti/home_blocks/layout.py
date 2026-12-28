# SPDX-License-Identifier: AGPL-3.0-or-later
"""The member's own layout of the start page "Für mich": order and hidden blocks (#1365).

Stored on the membership (``Membership.home_prefs``) as lists of the stable keys of ``HomeBlock``::

    {"order": ["folder", "tasks"], "hidden": ["shifts"]}

``NULL`` means the default order with nothing hidden. The layout of the tiles
(``Membership.overview_prefs``, #672) is a separate setting that only the API still uses. Reading
never fails, saving checks strictly; keys of blocks the member does not have right now (module
off, no right) are kept and work again when they come back. Rights are never part of a layout.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from tutti.overview_prefs import checked_keys, is_key

# Upper limit of both lists; there are far fewer blocks
MAX_BLOCKS = 50


@dataclass(frozen=True)
class HomePrefs:
    """A layout as the logic reads it.

    :param order: Keys of the blocks in the member's order.
    :param hidden: Keys of the blocks the member hides.
    """

    order: tuple[str, ...] = ()
    hidden: frozenset[str] = frozenset()


def _keys(values: object) -> tuple[str, ...]:
    """Reads a stored list leniently: wrong shapes and duplicates drop out, the order stays.

    :param values: Value read from storage.
    :return: The usable keys; empty when ``values`` is no list.
    """
    if not isinstance(values, list):
        return ()
    return tuple(dict.fromkeys(value for value in values if is_key(value)))


def read_home_prefs(raw: object) -> HomePrefs:
    """Reads a stored layout and ignores everything that does not fit.

    :param raw: Value of ``Membership.home_prefs``.
    :return: The layout; the default when ``raw`` is ``None`` or not a mapping.
    """
    if not isinstance(raw, dict):
        return HomePrefs()
    return HomePrefs(_keys(raw.get("order")), frozenset(_keys(raw.get("hidden"))))


def normalize_home_prefs(order: Sequence[str], hidden: Iterable[str]) -> dict[str, Any]:
    """Validates a submitted layout and turns it into the stored form.

    :param order: Keys of the blocks in the wanted order.
    :param hidden: Keys of the blocks to hide.
    :return: Value for ``Membership.home_prefs`` without duplicates.
    :raises InvalidOverviewPrefs: When a key is malformed or a list is too long.
    """
    return {
        "order": checked_keys(order, MAX_BLOCKS, "blocks", "blocks"),
        "hidden": sorted(checked_keys(hidden, MAX_BLOCKS, "hidden", "hidden")),
    }
