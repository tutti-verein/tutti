# SPDX-License-Identifier: AGPL-3.0-or-later
"""Kinds of objects another module may refer to, as the core sees them (#453).

A module lists its kinds in ``ModuleSpec.reference_kinds``; another module stores only kind and
id (a project of the organisation names the setlist of its concert) and asks the kind for name
and links when it shows them. So no module imports another. A kind of a module the group has
switched off, or whose permission the user lacks, is not offered and its references are not
shown (``usable_reference_kind``). This file imports nothing of the modules, so the module
registry can use it.
"""

import uuid
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from datetime import date

from sqlalchemy.orm import Session


@dataclass(frozen=True)
class ReferenceTarget:
    """How a referred object is shown.

    :param label: Name (``Frühjahrskonzert``).
    :param path: Path of its page below ``/g/{slug}``, starting with a slash.
    :param detail: A short line below the name (``Konzert · 25.04.2027``), empty without one.
    :param day: Day of the object for sorting, ``None`` without one.
    :param links: Further pages with their German names (``("Mappe", "/folder/…")``).
    """

    label: str
    path: str
    detail: str = ""
    day: date | None = None
    links: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class ReferenceKind:
    """One kind of object other modules may refer to.

    :param key: Stored kind, ``<module>.<object>`` (``noten.setlist``).
    :param label: German name of the object (``Setlist``).
    :param plural: German plural (``Setlists``).
    :param permission: Permission needed to see references of the kind.
    :param describe: Looks up objects of a group by id; an id missing from the result does not
        belong to the group or no longer exists.
    :param search: Finds objects of a group by a typed text, best first; an empty text gives the
        most likely ones (the next setlists). Called with the group, the text and the most results.
    """

    key: str
    label: str
    plural: str
    permission: str
    describe: Callable[
        [Session, uuid.UUID, Collection[uuid.UUID]], Mapping[uuid.UUID, ReferenceTarget]
    ]
    search: Callable[[Session, uuid.UUID, str, int], Mapping[uuid.UUID, ReferenceTarget]]

    @property
    def module(self) -> str:
        """Key of the module the kind belongs to.

        :return: The part of the key before the first dot.
        """
        return self.key.split(".", 1)[0]
