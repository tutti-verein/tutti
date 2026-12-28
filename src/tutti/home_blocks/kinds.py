# SPDX-License-Identifier: AGPL-3.0-or-later
"""What a module offers for the start page "Für mich" of a group (#1365).

A module names its blocks in ``ModuleSpec.home_blocks``: the member's next shifts, minutes to
sign, claims with a question. The core decides who sees what (``tutti.home_blocks.service``): a
block counts only while the group has its module on and the member holds its permission. An entry
carries only what the member may see about their own things and links to the page of the module
where they deal with it. A block builds its entries with a fixed number of queries, never one per
entry, because the start page is opened often. This file imports nothing of the modules, so the
module registry can use it.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from sqlalchemy.orm import Session

from tutti.access import GroupContext

# Entries shown per block, the rest is behind the link to the whole list
LIMIT = 5


@dataclass(frozen=True)
class HomeEntry:
    """One line of a block.

    :param label: Name of the thing (title of the task, name of the setlist).
    :param path: Page below ``/g/{slug}`` where the member deals with it, starting with a slash.
    :param module: Key of the module it belongs to.
    :param id: Id of the object in its module, for apps that open their own page.
    :param detail: Short translated text below the name (project, amount).
    :param on: A day to show in front of the detail, formatted by the template.
    :param on_label: Translated word before the day (``fällig``).
    :param overdue: Whether to mark the line as overdue.
    """

    label: str
    path: str
    module: str
    id: uuid.UUID
    detail: str = ""
    on: date | None = None
    on_label: str = ""
    overdue: bool = False


# Entries of a block in display order and the number of all; more than ``LIMIT`` entries are cut
BlockContent = tuple[list[HomeEntry], int]


@dataclass(frozen=True)
class HomeBlock:
    """A block of the start page.

    :param key: Stable key, part of the layout of the member and of the API; matches
        ``overview_prefs.KEY_PATTERN`` and is unique across all modules.
    :param label: Heading, marked for translation.
    :param icon: Bootstrap icon name without the prefix.
    :param position: Place in the default order, lower first (tasks 10, shifts 20, signatures 30,
        claims 40, receipts 50, folder 60; decision of 28.12.2026).
    :param more_path: Page below ``/g/{slug}`` with the whole list.
    :param build: Lists the entries of the member asking; only called for a member who holds the
        permission.
    :param permission: Permission the member needs, ``None`` when the caller decides otherwise.
    :param counted: Whether the heading shows the number of entries: yes for things to do, no for
        things that are just there (the folder).
    """

    key: str
    label: str
    icon: str
    position: int
    more_path: str
    build: Callable[[Session, GroupContext], BlockContent]
    permission: str | None = None
    counted: bool = True
