# SPDX-License-Identifier: AGPL-3.0-or-later
"""Kinds of objects with a short link, as the core sees them.

A module lists its kinds in ``ModuleSpec.link_kinds``. The core keeps the codes and answers the
routes for every kind the same way; it asks the module only whether an object belongs to the
group and where its page is. This file imports nothing of the modules, so the module registry can
use it.
"""

import uuid
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass

from sqlalchemy.orm import Session


@dataclass(frozen=True)
class LinkTarget:
    """Where a short link leads and what a printed label shows.

    :param path: Path of the page below ``/g/{slug}``, starting with a slash.
    :param api_path: Path of the object below ``/api/v1/g/{slug}``, starting with a slash.
    :param label: Name of the object (``Böhmischer Traum``).
    :param number: Archive or inventory number, printed large on a label; empty without one.
    :param lines: Further lines for a label, most important first (composer, storage location).
    """

    path: str
    api_path: str
    label: str
    number: str = ""
    lines: tuple[str, ...] = ()


@dataclass(frozen=True)
class LinkKind:
    """One kind of object that gets a short link.

    :param key: Stored kind, ``<module>.<object>`` (``noten.score_set``), the same key as in
        loans and history.
    :param label: German name of the object (``Notensatz``).
    :param permission: Permission needed to open the link and to see its QR code.
    :param resolve: Looks up objects of a group by id; an id missing from the result does not
        belong to the group or no longer exists.
    :param created: Called in the same session after codes were stored for some objects, e.g. to
        let an offline sync know; ``None`` for nothing.
    """

    key: str
    label: str
    permission: str
    resolve: Callable[[Session, uuid.UUID, Collection[uuid.UUID]], Mapping[uuid.UUID, LinkTarget]]
    created: Callable[[Session, Collection[uuid.UUID]], None] | None = None

    @property
    def module(self) -> str:
        """Key of the module the kind belongs to.

        :return: The part of the key before the first dot.
        """
        return self.key.split(".", 1)[0]
