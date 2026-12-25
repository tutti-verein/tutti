# SPDX-License-Identifier: AGPL-3.0-or-later
"""What a module puts into the calendar feed (#604): kinds to choose and their entries.

A module names its kinds in ``ModuleSpec.calendar_kinds`` and builds the entries of one group in
``ModuleSpec.calendar_entries``. The core decides which kinds a member gets: those they chose, of
modules the group has on, whose permission they hold at the moment of the fetch (a kind without
a permission is for every member of the group, #1223). An entry carries only what a calendar
provider may read: title, day or time, place and a link back. Descriptions, names of other people
and anything confidential never go into an entry, because the provider of the calendar reads every
subscribed feed.
"""

from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tutti.access import GroupContext


@dataclass(frozen=True)
class CalendarKind:
    """One kind of entries a member can switch on for their feed.

    :param key: Stable key, starting with the module key (``organisation.tasks``); stored in the
        feed of each user who chose it.
    :param label: German name in the selection, marked with ``N_`` or ``_l``.
    :param permission: Permission a member needs in a group to get these entries from it;
        ``None`` for entries of every member of the group, whatever their roles (#1223).
    :param default: Chosen when a member makes their first link (own tasks and what concerns every
        member).
    """

    key: str
    label: str
    permission: str | None
    default: bool = False

    def open_to(self, ctx: "GroupContext") -> bool:
        """Tells whether a member may get these entries from a group.

        :param ctx: Group context of a member; the caller has checked the membership.
        :return: ``True`` without a permission to ask for, else when the member holds it.
        """
        return self.permission is None or ctx.can(self.permission)


@dataclass(frozen=True)
class CalendarEntry:
    """One event of the feed.

    An entry without ``starts`` is all-day, from ``day`` through ``last_day``. A timed entry
    gives ``starts`` and ``ends`` as local wall-clock time (naive) or as aware timestamps; the
    core writes them in UTC.

    :param uid: Key of the entry that stays the same while it exists, e.g.
        ``organisation-task-<id>``; a moved task keeps it, so the calendar moves the event instead
        of adding a second one.
    :param kind: Key of the ``CalendarKind`` the entry belongs to.
    :param title: Title shown in the calendar, without names of other people.
    :param day: (First) day of the entry.
    :param path: Path of the page in Tutti below ``/g/{slug}``; ``None`` for a member who may not
        open the page, the entry then has no link.
    :param last_day: Last day of an all-day entry over several days, ``None`` for one day.
    :param starts: Start of a timed entry, ``None`` for all-day.
    :param ends: End of a timed entry.
    :param location: Place, ``None`` for none.
    :param changed: Last change of the underlying object, written as ``LAST-MODIFIED``.
    """

    uid: str
    kind: str
    title: str
    day: date
    path: str | None
    last_day: date | None = None
    starts: datetime | None = None
    ends: datetime | None = None
    location: str | None = None
    changed: datetime | None = None
