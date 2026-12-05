# SPDX-License-Identifier: AGPL-3.0-or-later
"""Kinds of objects a module records in the history, and the names of the events.

A module lists its kinds in ``ModuleSpec.history_kinds``. The core reads them to check who may
see or extend a history and to name events and fields on the page and in the API. This file
imports nothing of the modules, so the module registry can use it.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field

# Events every module may write, with their German names
CORE_EVENTS: dict[str, str] = {
    "created": "Angelegt",
    "updated": "Geändert",
    "deleted": "Gelöscht",
    "correction": "Korrektur",
    "loaned": "Ausgeliehen",
    "extended": "Verlängert",
    "returned": "Zurückgegeben",
    # Lost units of a stock, closed on the loan and taken off the stock (#483)
    "written_off": "Als verloren ausgebucht",
    # The recipient member confirmed receipt and loan terms in the app (#421)
    "confirmed": "Empfang bestätigt",
}


@dataclass(frozen=True)
class HistoryKind:
    """One kind of object with a history.

    :param key: Stored kind, ``<module>.<object>`` (``noten.score_set``).
    :param label: German name of the object (``Notensatz``).
    :param read_permission: Permission needed to read the history.
    :param write_permission: Permission needed to add a correction.
    :param events: Names of the events the module writes besides ``CORE_EVENTS``.
    :param fields: Names of the fields that appear in changes, by stored name.
    :param amounts: Fields of ``fields`` that hold euros. They are stored as decimal text
        (``1299.00``) so the API keeps its values, the page shows them like ``1299,00 €`` (#327).
    """

    key: str
    label: str
    read_permission: str
    write_permission: str
    events: Mapping[str, str] = field(default_factory=dict)
    fields: Mapping[str, str] = field(default_factory=dict)
    amounts: frozenset[str] = frozenset()

    def event_label(self, event: str) -> str:
        """Names an event.

        :param event: Stored event.
        :return: The German name, the stored name when it is unknown.
        """
        return self.events.get(event) or CORE_EVENTS.get(event, event)

    def field_label(self, name: str) -> str:
        """Names a changed field.

        :param name: Stored field name.
        :return: The German name, the stored name when it is unknown.
        """
        return self.fields.get(name, name)

    def all_events(self) -> dict[str, str]:
        """Lists all events of this kind for the filter.

        :return: Stored name to German name, core events first.
        """
        return {**CORE_EVENTS, **self.events}
