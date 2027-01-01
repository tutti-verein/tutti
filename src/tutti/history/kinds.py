# SPDX-License-Identifier: AGPL-3.0-or-later
"""Kinds of objects a module records in the history, and the names of the events.

A module lists its kinds in ``ModuleSpec.history_kinds``. The core reads them to check who may
see or extend a history and to name events and fields on the page and in the API. This file
imports nothing of the modules, so the module registry can use it.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from tutti.display_text import shown
from tutti.history.anonymous import shown_recipient
from tutti.history.found import FindObjects, name_in
from tutti.i18n import N_, _
from tutti.stored_text import stored_label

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
# Events written by tutti.loans; their details name the recipient, only what is lent has them
LOAN_EVENTS = frozenset({"loaned", "extended", "returned", "written_off", "confirmed"})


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
    :param change_text: For a kind that stores changes directly as ``{field: [old, new]}`` and not
        under ``changes``: words one change for the page (#1245). Called with the field and the
        value from ``present``, so what ``present`` hides stays hidden. ``history.change_text``
        has the common words (#1258).
    :param change_events: Events whose details ``change_text`` words.
    :param event_text: Words the details of an event as lines of label and text, for what is no
        change of a field (#1265). Called with the event and the details from ``present``; no
        lines leave the event to ``change_text`` and the common template.
    :param labels: Labels of stored keys by field, for the page only: the API keeps the keys it
        always had (#1265). A kind whose API names them as well uses ``present``.
    :param core_events: Keys of ``CORE_EVENTS`` that apply to this kind and are offered in the
        filter; ``None`` offers all. A kind without loans leaves out the loan events.
    :param of_account: Whether the object belongs to the account and not to the group its events
        are stored with. Such a history stays with the club when the group leaves it (#1041).
    :param restricted: Fields of the details whose values need a permission of their own, by name.
        The history and the export of the core tell everybody else only that they changed (#1224).
    :param find_objects: Finds the objects of a page of the change log (#1458). Called with the
        session, the group context, the kind and the ids; what is missing in the answer no longer
        exists. One call must need the same few queries for one id and for a hundred.
    :param name_in: Reads the name of an object that is gone from the details of its events.
    """

    key: str
    label: str
    read_permission: str
    write_permission: str
    events: Mapping[str, str] = field(default_factory=dict)
    fields: Mapping[str, str] = field(default_factory=dict)
    amounts: frozenset[str] = frozenset()
    present: Callable[[str, Mapping[str, Any]], dict[str, Any]] | None = None
    change_text: Callable[[str, Any], str] | None = None
    change_events: frozenset[str] = frozenset({"updated"})
    event_text: Callable[[str, Mapping[str, Any]], list[tuple[str, str]]] | None = None
    labels: Mapping[str, Mapping[str, object]] = field(default_factory=dict)
    core_events: tuple[str, ...] | None = None
    of_account: bool = False
    restricted: Mapping[str, str] = field(default_factory=dict)
    find_objects: FindObjects | None = None
    name_in: Callable[[Mapping[str, Any]], str] = name_in

    def for_reader(self, can: Callable[[str], bool]) -> "HistoryKind":
        """Hides the values the reader may not see (``restricted``).

        :param can: Tells whether the reader holds a permission.
        :return: This kind, or one that shows of such a field only that it changed.
        """
        hidden = {name for name, permission in self.restricted.items() if not can(permission)}
        if not hidden:
            return self
        present = self.present

        def without_values(event: str, data: Mapping[str, Any]) -> dict[str, Any]:
            """Describes an event like ``present``, without the hidden values.

            :param event: Stored event.
            :param data: Stored details.
            :return: The details to show.
            """
            result = present(event, data) if present is not None else dict(data)
            return {
                key: ["", _("geändert")] if key in hidden else value
                for key, value in result.items()
            }

        return replace(self, present=without_values)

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

    def worded_changes(self, event: str, data: Mapping[str, Any]) -> list[tuple[str, str]]:
        """Lists the details a kind words itself for the page (``event_text``, ``change_text``).

        :param event: Stored event.
        :param data: Details as ``shown_data`` returns them.
        :return: Label and text of each line, changes in the order of ``fields``; empty for other
            events and kinds. Details without a name are left out.
        """
        if self.event_text is not None and (lines := self.event_text(event, data)):
            return lines
        if self.change_text is None or event not in self.change_events:
            return []
        return [
            (self.field_label(name), self.change_text(name, data[name]))
            for name in self.fields
            if name in data
        ]

    def shown_value(self, name: str, value: object) -> object:
        """Names the stored key of a changed field for the page.

        :param name: Stored field name.
        :param value: Stored value.
        :return: Its label from ``labels``, any other value unchanged.
        """
        return stored_label(value, self.labels[name]) if name in self.labels else value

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
