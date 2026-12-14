# SPDX-License-Identifier: AGPL-3.0-or-later
"""Kinds of objects a module records in the history, and the names of the events.

A module lists its kinds in ``ModuleSpec.history_kinds``. The core reads them to check who may
see or extend a history and to name events and fields on the page and in the API. This file
imports nothing of the modules, so the module registry can use it.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from tutti.display_text import shown
from tutti.history.anonymous import shown_recipient
from tutti.i18n import N_

# Events every module may write, with their German names
CORE_EVENTS: dict[str, str] = {
    "created": N_("Angelegt"),
    "updated": N_("Geändert"),
    "deleted": N_("Gelöscht"),
    "correction": N_("Korrektur"),
    "loaned": N_("Ausgeliehen"),
    "extended": N_("Verlängert"),
    "returned": N_("Zurückgegeben"),
    # Lost units of a stock, closed on the loan and taken off the stock (#483)
    "written_off": N_("Als verloren ausgebucht"),
    # The recipient member confirmed receipt and loan terms in the app (#421)
    "confirmed": N_("Empfang bestätigt"),
}


@dataclass(frozen=True)
class HistoryKind:
    """One kind of object with a history.

    :param key: Stored kind, ``<module>.<object>`` (``noten.score_set``).
    :param label: German name of the object (``Notensatz``).
    :param read_permission: Permission needed to read the history.
    :param write_permission: Permission needed to add a correction.
    :param events: Names of the events the module writes besides ``CORE_EVENTS``. Mark each with
        ``N_``; ``event_label`` and ``all_events`` translate them.
    :param fields: Names of the fields that appear in changes, by stored name, marked with ``N_``.
    :param amounts: Fields of ``fields`` that hold euros. They are stored as decimal text
        (``1299.00``) so the API keeps its values, the page shows them like ``1299,00 €`` (#327).
    :param present: Turns the stored details of an event into what is shown, in the language of
        the request (#581): keys become labels, raw values text. Called with the event and its
        details, returns new details; it must read the German labels of older entries as well.
        ``None`` shows the details as stored.
    :param core_events: Keys of ``CORE_EVENTS`` that apply to this kind and are offered in the
        filter; ``None`` offers all. A kind without loans leaves out the loan events.
    """

    key: str
    label: str
    read_permission: str
    write_permission: str
    events: Mapping[str, str] = field(default_factory=dict)
    fields: Mapping[str, str] = field(default_factory=dict)
    amounts: frozenset[str] = frozenset()
    present: Callable[[str, Mapping[str, Any]], dict[str, Any]] | None = None
    core_events: tuple[str, ...] | None = None

    def shown_data(self, event: str, data: Mapping[str, Any]) -> dict[str, Any]:
        """Describes the details of an event in the language of the request.

        :param event: Stored event.
        :param data: Stored details.
        :return: Details as ``present`` shows them, a copy of ``data`` without it; an anonymised
            recipient is named (#586).
        """
        shown_data = self.present(event, data) if self.present is not None else dict(data)
        if isinstance(shown_data.get("recipient_name"), str):
            shown_data["recipient_name"] = shown_recipient(shown_data["recipient_name"])
        return shown_data

    def event_label(self, event: str) -> str:
        """Names an event.

        :param event: Stored event.
        :return: The German name, the stored name when it is unknown.
        """
        return shown(self.events.get(event) or CORE_EVENTS.get(event, event))

    def field_label(self, name: str) -> str:
        """Names a changed field.

        :param name: Stored field name.
        :return: The German name, the stored name when it is unknown.
        """
        return shown(self.fields.get(name, name))

    def all_events(self) -> dict[str, str]:
        """Lists all events of this kind for the filter.

        :return: Stored name to German name, core events first; only the ``core_events`` that
            apply to this kind.
        """
        core = {
            key: label
            for key, label in CORE_EVENTS.items()
            if self.core_events is None or key in self.core_events
        }
        return {key: shown(label) for key, label in {**core, **self.events}.items()}
