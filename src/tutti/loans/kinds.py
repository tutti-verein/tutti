# SPDX-License-Identifier: AGPL-3.0-or-later
"""Kinds of objects a module lends, as the core sees them.

A module lists its kinds in ``ModuleSpec.loan_kinds``. The core handles loans of every kind the
same way and asks the module only for what it cannot know: whether an object belongs to the group
and how it is named and linked. This file imports nothing of the modules, so the module registry
can use it.
"""

import uuid
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass

from sqlalchemy.orm import Session


@dataclass(frozen=True)
class LoanObject:
    """How an object that can be lent is shown.

    :param label: Name in lists (``A-12 Böhmischer Traum``).
    :param path: Path of its page below ``/g/{slug}``, starting with a slash.
    """

    label: str
    path: str


@dataclass(frozen=True)
class LoanKind:
    """One kind of object that can be lent.

    :param key: Stored kind, ``<module>.<object>`` (``noten.score_set``); the same key as in the
        history, because every loan is also an event there.
    :param label: German name of the object (``Notensatz``).
    :param permission: Permission needed to lend, extend and take back, and to see who has it.
    :param describe: Looks up objects of a group by id and returns how they are shown; an id
        missing from the result does not belong to the group (or no longer exists).
    :param status_note: One sentence for the form on what lending changes on the object.
    :param verb: German infinitive of the action, lower case (``ausleihen``, ``ausgeben``); the
        form and the messages use it.
    :param done: German participle of it (``ausgeliehen``, ``ausgegeben``).
    :param note_placeholder: Example for the note of a new loan.
    :param check: Tells why an object of the group cannot be lent right now (a German message),
        ``None`` when it can; for objects that are only lendable in some states (a retired item,
        an entry with a quantity). Without it every object ``describe`` finds can be lent.
    :param owner_of: Returns the group that owns an object, for kinds whose objects other groups
        may lend (shared inventory): the events go into the history of the owner, so its page
        shows every loan. ``None`` for an unknown object. Without it the lending group owns it.
    :param companions: Returns the objects that belong to an object and go out with it (the
        parts of a set, #211), as the lending group sees them, in the order to show them. The
        forms offer to lend and take them back together (``issue_companions``,
        ``return_companions``); each keeps its own loan. Without it an object goes out alone.
    :param slip_title: Heading of the printed slip (#340), ``Leihschein`` or ``Ausgabeschein``.
    """

    key: str
    label: str
    permission: str
    describe: Callable[[Session, uuid.UUID, Collection[uuid.UUID]], Mapping[uuid.UUID, LoanObject]]
    status_note: str = ""
    verb: str = "ausleihen"
    done: str = "ausgeliehen"
    note_placeholder: str = ""
    check: Callable[[Session, uuid.UUID, uuid.UUID], str | None] | None = None
    owner_of: Callable[[Session, uuid.UUID], uuid.UUID | None] | None = None
    companions: Callable[[Session, uuid.UUID, uuid.UUID], Mapping[uuid.UUID, LoanObject]] | None = (
        None
    )
    slip_title: str = "Leihschein"

    @property
    def module(self) -> str:
        """Key of the module the kind belongs to.

        :return: The part of the key before the first dot.
        """
        return self.key.split(".", 1)[0]
