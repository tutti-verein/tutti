# SPDX-License-Identifier: AGPL-3.0-or-later
"""Details of the history of inventory items in the language of the reader (#581).

The history of an item stores keys and raw values: kind and status of a maintenance record as
``repair`` and ``done``, its cost as decimal text, a condition as its key, the result of a
stocktaking as numbers with area and location. ``present_item_event`` (``HistoryKind.present``)
turns them into the text the page shows, and does the same for events written before #581,
which hold German labels, amounts like ``180,00 €`` and the scope and result of a stocktaking as
German text. What it does not know, e.g. a status typed into an old import, stays as stored.
"""

from collections.abc import Mapping
from typing import Any

from tutti.conditions import condition_label
from tutti.display_text import shown, shown_unit
from tutti.history.change_text import change_words, day_words, event_lines
from tutti.i18n import N_, _
from tutti.modules.inventar.maintenance import KIND_LABELS, REPORT_LABELS, STATUS_LABELS
from tutti.modules.inventar.retire_reason import shown_reason
from tutti.modules.inventar.types import ITEM_TYPES
from tutti.stored_text import amount_text, source_text, stored_label, translated_template

# Events about maintenance records (maintenance.py) and reports of members (damage.py)
MAINTENANCE_EVENTS = frozenset(
    {"maintenance_added", "maintenance_changed", "maintenance_deleted", "damage_reported"}
)
# Fields of a record named by a label, with the labels by key
LABELLED_FIELDS: dict[str, Mapping[Any, object]] = {
    "kind": KIND_LABELS,
    "status": STATUS_LABELS,
    "report": REPORT_LABELS,
}
# Results of one entry of a stocktaking (counts.py)
MISSING = N_("fehlt")
FOUND = N_("gefunden")
FOUND_EXTRA = N_("gefunden, nicht auf der Liste")
COUNTED = N_("{counted} von {expected} {unit}")
# Scope of a stocktaking without area and location
WHOLE_INVENTORY = N_("Gesamtes Inventar")
# Between area and location in the scope, as counts.scope_label writes it
SCOPE_SEPARATOR = " · "
# Area labels by key, former keys included, for scope texts old and new
AREA_LABELS: dict[str, object] = {
    key: item_type.label
    for item_type in ITEM_TYPES
    for key in (item_type.key, *item_type.former_keys)
}


def _labelled(name: str, value: object) -> object:
    """Names a value of a maintenance record.

    :param name: Field name, without ``maintenance.``.
    :param value: Stored value.
    :return: Label of kind, status or report, the cost as amount, other values unchanged.
    """
    if value is None:
        return None
    if name in LABELLED_FIELDS:
        return stored_label(value, LABELLED_FIELDS[name])
    if name == "cost":
        return amount_text(value)
    return value


def _maintenance(data: Mapping[str, Any]) -> dict[str, Any]:
    """Shows an event about a maintenance record or a report.

    :param data: Stored details, with ``changes`` for ``maintenance_changed``.
    :return: Details with kind, status, report and cost shown.
    """
    result = {name: _labelled(name, value) for name, value in data.items()}
    changes = data.get("changes")
    if isinstance(changes, dict):
        result["changes"] = {
            field: [_labelled(field.removeprefix("maintenance."), value) for value in values]
            if isinstance(values, list)
            else values
            for field, values in changes.items()
        }
    return result


def _condition(value: object) -> object:
    """Names a condition stored as key or, before #581, as German label.

    :param value: Stored value.
    :return: Label in the language of the request, ``None`` and unknown text unchanged.
    """
    return None if value is None else condition_label(value)


def _updated(data: Mapping[str, Any]) -> dict[str, Any]:
    """Shows the changes of an item: the condition by its label.

    :param data: Stored details.
    :return: Details with the condition shown.
    """
    result = dict(data)
    changes = data.get("changes")
    if isinstance(changes, dict) and isinstance(changes.get("condition"), list):
        result["changes"] = {
            **changes,
            "condition": [_condition(value) for value in changes["condition"]],
        }
    return result


def _area_label(value: object) -> object:
    """Names an area from its key or, in texts before #581, from its German label.

    Only text is looked up: an imported history (account import) can hold any JSON here.

    :param value: Key or German label.
    :return: Label in the language of the request, the value when no area has it or it is no
        text.
    """
    if not isinstance(value, str):
        return value
    if value in AREA_LABELS:
        return shown(AREA_LABELS[value])
    return str(stored_label(value, AREA_LABELS))


def _scope(data: Mapping[str, Any]) -> object:
    """Names what a stocktaking covered.

    :param data: Stored details: ``area`` and ``location``, or ``scope`` as German text. Values
        that are no text (imported histories) are not looked up but shown as they are.
    :return: e.g. "Instruments · Rehearsal room", "Entire inventory".
    """
    if "scope" in data:
        old = data["scope"]
        if not isinstance(old, str):
            return old
        if old == source_text(WHOLE_INVENTORY):
            return shown(WHOLE_INVENTORY)
        first, separator, rest = old.partition(SCOPE_SEPARATOR)
        return f"{_area_label(first)}{separator}{rest}"
    parts = []
    if data.get("area"):
        parts.append(str(_area_label(data["area"])))
    if data.get("location"):
        parts.append(str(data["location"]))
    return SCOPE_SEPARATOR.join(parts) or shown(WHOLE_INVENTORY)


def _result(data: Mapping[str, Any]) -> object:
    """Describes the result of one entry of a stocktaking.

    :param data: Stored details: ``counted``, ``expected``, ``unit`` and ``single``, or
        ``result`` as German text.
    :return: e.g. "found", "missing", "3 of 5 pcs", also "0 of 0 pcs".
    """
    if "result" in data:
        old = data["result"]
        if not isinstance(old, str):
            return old
        for text in (MISSING, FOUND, FOUND_EXTRA):
            if old == text:
                return shown(text)
        return (
            translated_template(
                COUNTED, old, lambda name, value: shown_unit(value) if name == "unit" else value
            )
            or old
        )
    counted = data.get("counted") or 0
    # As in the count itself (``counts.entry_state``): of a stock that is out completely nothing
    # is missing
    if counted == 0 and (data.get("single") or data.get("expected") != 0):
        return shown(MISSING)
    if data.get("single"):
        return shown(FOUND if data.get("expected") else FOUND_EXTRA)
    return shown(COUNTED).format(
        counted=counted, expected=data.get("expected"), unit=shown_unit(data.get("unit"))
    )


def _counted(data: Mapping[str, Any]) -> dict[str, Any]:
    """Shows the result of a stocktaking for one item.

    :param data: Stored details.
    :return: Details with ``scope``, ``result`` and the condition as text.
    """
    result = {**data, "scope": _scope(data), "result": _result(data)}
    if "condition" in data:
        result["condition"] = _condition(data["condition"])
    return result


def item_event(event: str, data: Mapping[str, Any]) -> list[tuple[str, str]]:
    """Words how an item came into and left the stock, for the page (#1265).

    :param event: Stored event.
    :param data: Details from ``present_item_event``.
    :return: Label and text of each line; none for other events.
    """
    if event == "moved":
        return [(_("Gruppe"), change_words([data.get("from"), data.get("to")], str))]
    if event in ("retired", "restored"):
        return event_lines(
            # For both the day the item was retired
            (_("Ausgesondert am"), data.get("on"), day_words),
            (_("Grund"), data.get("reason"), str),
        )
    return []


def present_item_event(event: str, data: Mapping[str, Any]) -> dict[str, Any]:
    """Describes the details of an event of an item in the language of the request.

    :param event: Stored event.
    :param data: Stored details.
    :return: New details; events without stored keys come back as a copy.
    """
    if event in MAINTENANCE_EVENTS:
        return _maintenance(data)
    if event == "updated":
        return _updated(data)
    if event == "counted":
        return _counted(data)
    if event == "retired" and isinstance(data.get("reason"), str):
        return {**data, "reason": shown_reason(data["reason"])}
    return dict(data)
