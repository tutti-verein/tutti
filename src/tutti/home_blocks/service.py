# SPDX-License-Identifier: AGPL-3.0-or-later
"""Builds the start page "Für mich" and changes its layout, for the web and the API alike (#1365).

``block_places`` is the one rule for "which blocks does this member have, and in which order": the
group has the module on, the member holds the permission of the block, and the member's own layout
sorts and hides them. ``home_blocks`` fills them. An app admin or service user without membership
has no own things and therefore no blocks. The core only brings the block of the tasks, which
collects the tasks of all modules (``tutti.personal_tasks``); everything else comes from
``ModuleSpec.home_blocks``.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.display_text import shown
from tutti.home_blocks.kinds import LIMIT, BlockContent, HomeBlock, HomeEntry
from tutti.home_blocks.layout import MAX_BLOCKS, normalize_home_prefs, read_home_prefs
from tutti.i18n import N_, _
from tutti.modules import TASKS_ENTRY, enabled_modules, task_source_modules
from tutti.overview_edit import layout_membership
from tutti.overview_prefs import merge_order
from tutti.personal_tasks.service import personal_tasks

Direction = Literal["up", "down"]


class UnknownBlock(LookupError):
    """The block is not on the member's start page (unknown, module off, or no right)."""


def _tasks(db: Session, ctx: GroupContext) -> BlockContent:
    """Lists the open tasks of all modules, the overdue and the next due first.

    :param db: Database session.
    :param ctx: Group context of a member.
    :return: The tasks without those that have a block of their own (minutes to sign).
    """
    tasks = [task for task in personal_tasks(db, ctx) if not task.own_block]
    return [
        HomeEntry(
            label=task.title,
            path=task.path,
            module=task.module,
            id=task.id,
            detail=task.context,
            on=task.due_on,
            on_label=_("fällig"),
            overdue=task.overdue,
        )
        for task in tasks[:LIMIT]
    ], len(tasks)


# The tasks of all modules, a part of the core like the page behind it
TASKS_BLOCK = HomeBlock(
    key="tasks",
    label=N_("Aufgaben"),
    icon="check2-square",
    position=10,
    more_path=TASKS_ENTRY.path,
    build=_tasks,
)


@dataclass(frozen=True)
class BlockPlace:
    """A block the member has, at its place in their order.

    :param block: The block.
    :param hidden: Whether the member hid it.
    """

    block: HomeBlock
    hidden: bool = False

    @property
    def key(self) -> str:
        """Gives the key of the block.

        :return: ``HomeBlock.key``.
        """
        return self.block.key

    @property
    def title(self) -> str:
        """Gives the heading in the language of the request.

        :return: Translated label.
        """
        return shown(self.block.label)


@dataclass(frozen=True)
class FilledBlock:
    """A block with the entries of the member.

    :param place: The block and whether it is hidden.
    :param entries: The first entries, at most ``LIMIT``.
    :param total: Number of all entries.
    """

    place: BlockPlace
    entries: tuple[HomeEntry, ...]
    total: int

    @property
    def more(self) -> int:
        """Counts the entries that are not shown.

        :return: All entries minus the shown ones, never negative.
        """
        return max(self.total - len(self.entries), 0)


def block_places(ctx: GroupContext) -> list[BlockPlace]:
    """Lists the blocks the member has in their own order, hidden ones included.

    :param ctx: Group, user and permissions of the request.
    :return: The blocks; one missing from the saved order follows its default predecessor. Empty
        without membership.
    """
    if not ctx.is_member:
        return []
    blocks = [TASKS_BLOCK] if task_source_modules(ctx) else []
    blocks.extend(
        block
        for module in enabled_modules(ctx.group)
        for block in module.home_blocks
        if block.permission is None or ctx.can(block.permission)
    )
    by_key = {block.key: block for block in sorted(blocks, key=lambda block: block.position)}
    prefs = read_home_prefs(ctx.membership.home_prefs)
    return [
        BlockPlace(by_key[key], key in prefs.hidden)
        for key in merge_order(list(by_key), prefs.order)
    ]


def home_blocks(
    db: Session, ctx: GroupContext, *, include_hidden: bool = False
) -> list[FilledBlock]:
    """Fills the blocks of the member with their entries.

    :param db: Database session.
    :param ctx: Group, user and permissions of the request.
    :param include_hidden: ``True`` also fills the hidden blocks (API); otherwise they are left
        out and cost no query.
    :return: The blocks in the member's order, also those without an entry.
    """
    filled = []
    for place in block_places(ctx):
        if place.hidden and not include_hidden:
            continue
        entries, total = place.block.build(db, ctx)
        filled.append(FilledBlock(place, tuple(entries[:LIMIT]), total))
    return filled


# --- The layout of the member -------------------------------------------------------------------


def _position(places: Sequence[BlockPlace], key: str) -> int:
    """Finds a block of the member.

    :param places: The blocks of the member.
    :param key: Key of the block.
    :return: Its index.
    :raises UnknownBlock: When the member has no such block.
    """
    for index, place in enumerate(places):
        if place.key == key:
            return index
    raise UnknownBlock(key)


def _capped(keys: Sequence[str], present: set[str]) -> list[str]:
    """Shortens a list to what may be stored, giving up keys of blocks that are not there first.

    An app may have saved ``MAX_BLOCKS`` keys of other blocks; without this a step in the edit
    mode would exceed the limit.

    :param keys: Keys in their order.
    :param present: Keys of the blocks the member has now, they always stay.
    :return: At most ``MAX_BLOCKS`` keys in the same order.
    """
    spare = MAX_BLOCKS - sum(key in present for key in keys)
    kept = []
    for key in keys:
        if key not in present:
            if spare <= 0:
                continue
            spare -= 1
        kept.append(key)
    return kept


def _store(db: Session, ctx: GroupContext, places: Sequence[BlockPlace]) -> None:
    """Saves the order shown and keeps what is stored about blocks that are not there now.

    :param db: Database session, the caller commits.
    :param ctx: Group context of a member.
    :param places: The blocks in their new order.
    """
    membership = layout_membership(ctx)
    stored = read_home_prefs(membership.home_prefs)
    present = {place.key for place in places}
    # A block whose module is off keeps its place behind the block it followed
    order = merge_order(
        [*dict.fromkeys((*stored.order, *(place.key for place in places)))],
        [place.key for place in places],
    )
    membership.home_prefs = normalize_home_prefs(
        _capped(order, present),
        _capped(
            [
                *(place.key for place in places if place.hidden),
                *sorted(stored.hidden - present),
            ],
            present,
        ),
    )
    db.flush()


def set_block_hidden(db: Session, ctx: GroupContext, key: str, hidden: bool) -> bool:
    """Hides or shows one block.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the request.
    :param key: Key of the block.
    :param hidden: ``True`` to hide, ``False`` to show again.
    :return: ``True`` when the layout changed.
    :raises OverviewNotCustomizable: Without membership.
    :raises UnknownBlock: When the member has no such block.
    """
    layout_membership(ctx)
    places = block_places(ctx)
    index = _position(places, key)
    if places[index].hidden == hidden:
        return False
    places[index] = replace(places[index], hidden=hidden)
    _store(db, ctx, places)
    return True


def move_block(db: Session, ctx: GroupContext, key: str, direction: Direction) -> bool:
    """Moves a block one step, hidden blocks counting as well.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the request.
    :param key: Key of the block.
    :param direction: ``"up"`` or ``"down"``.
    :return: ``False`` when the block already is at that edge (nothing is saved).
    :raises OverviewNotCustomizable: Without membership.
    :raises UnknownBlock: When the member has no such block.
    """
    layout_membership(ctx)
    places = block_places(ctx)
    index = _position(places, key)
    target = index - 1 if direction == "up" else index + 1
    if not 0 <= target < len(places):
        return False
    places[index], places[target] = places[target], places[index]
    _store(db, ctx, places)
    return True


def reset_home_layout(db: Session, ctx: GroupContext) -> bool:
    """Restores the default order with nothing hidden.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the request.
    :return: ``True`` when a layout was stored before.
    :raises OverviewNotCustomizable: Without membership.
    """
    membership = layout_membership(ctx)
    changed = membership.home_prefs is not None
    membership.home_prefs = None
    db.flush()
    return changed


def save_home_layout(
    db: Session, ctx: GroupContext, order: Sequence[str], hidden: Iterable[str]
) -> None:
    """Replaces the whole layout, as the API receives it.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the request.
    :param order: Keys of the blocks in the wanted order.
    :param hidden: Keys of the blocks to hide.
    :raises OverviewNotCustomizable: Without membership.
    :raises InvalidOverviewPrefs: When a key is malformed or a list is too long.
    """
    membership = layout_membership(ctx)
    membership.home_prefs = normalize_home_prefs(order, hidden)
    db.flush()
