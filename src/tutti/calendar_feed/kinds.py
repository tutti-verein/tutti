# SPDX-License-Identifier: AGPL-3.0-or-later
"""What a module puts into the calendar feed (#604): kinds to choose and their entries.

A module names its kinds in ``ModuleSpec.calendar_kinds`` and builds the entries of one group in
``ModuleSpec.calendar_entries``. The core decides which kinds a member gets: those they chose, of
modules the group has on, whose permission they hold at the moment of the fetch. An entry carries
only what a calendar provider may read: title, day or time, place and a link back. Descriptions,
names of other people and anything confidential never go into an entry, because the provider of
the calendar reads every subscribed feed.
"""

from dataclasses import dataclass
from datetime import date, datetime


@dataclass(frozen=True)
class CalendarKind:
    """One kind of entries a member can switch on for their feed.

    :param key: Stable key, starting with the module key (``organisation.tasks``); stored in the
        feed of each user who chose it.
    :param label: German name in the selection, marked with ``N_`` or ``_l``.
    :param permission: Permission a member needs in a group to get these entries from it.
    :param default: Chosen when a member makes their first link (the issue asks for tasks only).
    """

    key: str
    label: str
    permission: str
    default: bool = False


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
    :param path: Path of the page in Tutti below ``/g/{slug}``.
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
    path: str
    last_day: date | None = None
    starts: datetime | None = None
    ends: datetime | None = None
    location: str | None = None
    changed: datetime | None = None
