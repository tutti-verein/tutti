# SPDX-License-Identifier: AGPL-3.0-or-later
"""Kinds and intervals of inspection per category of the inventory (#488).

A category says whether and how its items are inspected: ``check_kinds`` lists the kinds of
inspection (e.g. "Elektroprüfung (DGUV V3)", "Sichtprüfung"), ``check_intervals`` the intervals in
whole months its items may choose, and ``check_interval_months`` is its default, one of that list
or empty. A category with neither list does not inspect its items at all
(``maintenance.checks_enabled``): pages show no inspection fields, and none of its items is due.

Like the lists of values of #485 (``field_values.py``) both lists are closed: an item takes a kind
and an interval of its category only, an item without category none. A value the item already
had stays when it is sent unchanged, so an old interval does not block saving the item. Imports
of old lists (Excel, account import, seed) never refuse a value, they add it to the lists of the
category instead (``learn_checks``). Web, API and imports all go through the functions here.
"""

from collections.abc import Iterable
from typing import Any

from tutti.i18n import _, ngettext
from tutti.models import InventoryCategory
from tutti.modules.inventar.field_values import MAX_OPTIONS, find_option
from tutti.modules.inventar.service import MAX_CHECK_INTERVAL, InventoryError

# Longest kind of inspection, the same as the column ``check_kind``
MAX_KIND_LENGTH = 100
# Field names of the lists in forms, API and errors
KINDS_FIELD = "check_kinds"
INTERVALS_FIELD = "check_intervals"


def kinds_of(category: InventoryCategory | None) -> list[str]:
    """Returns the kinds of inspection a category lists.

    :param category: The category, ``None`` for an item without one.
    :return: The kinds in their order; empty without category or list.
    """
    if category is None:
        return []
    return [kind for kind in category.check_kinds or [] if isinstance(kind, str)]


def intervals_of(category: InventoryCategory | None) -> list[int]:
    """Returns the intervals in months a category lists.

    :param category: The category, ``None`` for an item without one.
    :return: The intervals in ascending order; empty without category or list.
    """
    if category is None:
        return []
    return sorted({months for months in category.check_intervals or [] if isinstance(months, int)})


def months_label(months: int) -> str:
    """Writes an interval for people.

    :param months: Whole months.
    :return: E.g. ``1 Monat``, ``12 Monate``.
    """
    return ngettext("{months} Monat", "{months} Monate", months).format(months=months)


def check_kind_list(values: Iterable[Any], field: str = KINDS_FIELD) -> list[str]:
    """Checks a list of kinds of inspection: texts, each at most ``MAX_KIND_LENGTH`` long, once.

    :param values: Kinds in the wanted order.
    :param field: Name of the form or API field for errors.
    :return: The kinds without surrounding spaces and without empty ones; a repeated kind
        (whatever the case) keeps its first place.
    :raises InventoryError: for a value that is no text or too long, or too many kinds.
    """
    found: list[str] = []
    seen: set[str] = set()
    for raw in values:
        if not isinstance(raw, str):
            raise InventoryError(_("Die Prüfarten müssen Texte sein."), field=field)
        kind = raw.strip()
        if not kind or kind.lower() in seen:
            continue
        if len(kind) > MAX_KIND_LENGTH:
            raise InventoryError(
                _("Die Prüfart „{kind}“ ist länger als {limit} Zeichen.").format(
                    kind=kind[:30], limit=MAX_KIND_LENGTH
                ),
                field=field,
            )
        seen.add(kind.lower())
        found.append(kind)
    if len(found) > MAX_OPTIONS:
        raise InventoryError(
            _("Eine Kategorie kann höchstens {limit} Prüfarten haben.").format(limit=MAX_OPTIONS),
            field=field,
        )
    return found


def check_interval_list(values: Iterable[Any], field: str = INTERVALS_FIELD) -> list[int]:
    """Checks a list of intervals: whole months from 1 to ``MAX_CHECK_INTERVAL``.

    :param values: Intervals as numbers or as text of digits (from a form).
    :param field: Name of the form or API field for errors.
    :return: The intervals sorted, each once; empty texts are left out.
    :raises InventoryError: for a value that is no whole number, out of range, or too many.
    """
    found: set[int] = set()
    for raw in values:
        if isinstance(raw, bool):
            raise InventoryError(_("Die Prüfintervalle müssen ganze Monate sein."), field=field)
        if isinstance(raw, str):
            text = raw.strip()
            if not text:
                continue
            if not (text.isascii() and text.isdecimal() and len(text) <= 4):
                raise InventoryError(
                    _("Das Prüfintervall „{value}“ bitte in ganzen Monaten angeben.").format(
                        value=text[:30]
                    ),
                    field=field,
                )
            months = int(text)
        elif isinstance(raw, int):
            months = raw
        else:
            raise InventoryError(_("Die Prüfintervalle müssen ganze Monate sein."), field=field)
        if not 1 <= months <= MAX_CHECK_INTERVAL:
            raise InventoryError(
                _("Ein Prüfintervall muss zwischen 1 und {limit} Monaten liegen.").format(
                    limit=MAX_CHECK_INTERVAL
                ),
                field=field,
            )
        found.add(months)
    if len(found) > MAX_OPTIONS:
        raise InventoryError(
            _("Eine Kategorie kann höchstens {limit} Prüfintervalle haben.").format(
                limit=MAX_OPTIONS
            ),
            field=field,
        )
    return sorted(found)


def set_checks(
    category: InventoryCategory,
    kinds: Iterable[Any],
    intervals: Iterable[Any],
    default: int | None,
    *,
    learn_default: bool = False,
) -> None:
    """Sets kinds, intervals and the default interval of a category; items keep their values.

    :param category: The category.
    :param kinds: Kinds of inspection in their order, empty for none.
    :param intervals: Intervals in months, empty for none.
    :param default: Default interval, ``None`` for none; one of ``intervals``.
    :param learn_default: Add a default missing from ``intervals`` to the list instead of
        refusing it; for callers that only know the default (API v1 before #488, older forms).
    :raises InventoryError: for a wrong kind or interval, or a default outside the list
        (``check_interval_months``).
    """
    checked_kinds = check_kind_list(kinds)
    checked_intervals = check_interval_list(intervals)
    if default is not None:
        if not 1 <= default <= MAX_CHECK_INTERVAL:
            raise InventoryError(
                _("Das Prüfintervall muss zwischen 1 und {limit} Monaten liegen.").format(
                    limit=MAX_CHECK_INTERVAL
                ),
                field="check_interval_months",
            )
        if default not in checked_intervals:
            if not learn_default:
                raise InventoryError(
                    _(
                        "Das Standardintervall ({interval}) steht nicht in der Liste "
                        "der Prüfintervalle."
                    ).format(interval=months_label(default)),
                    field="check_interval_months",
                )
            checked_intervals = check_interval_list([*checked_intervals, default])
    category.check_kinds = checked_kinds
    category.check_intervals = checked_intervals
    category.check_interval_months = default


def check_item_checks(
    category: InventoryCategory | None,
    kind: str | None,
    interval: int | None,
    previous_kind: str | None,
    previous_interval: int | None,
) -> tuple[str | None, int | None]:
    """Checks kind and interval of an item against the lists of its category.

    A listed kind takes the spelling of the list. A value outside the list is refused unless the
    item had exactly this value before (old values stay until they are changed).

    :param category: The category of the item, ``None`` for none.
    :param kind: Kind of inspection entered, empty for none.
    :param interval: Interval in months entered, ``None`` for the default of the category.
    :param previous_kind: Kind of the item before the change, ``None`` for a new item.
    :param previous_interval: Interval of the item before the change, ``None`` for a new item.
    :return: Kind and interval to store.
    :raises InventoryError: at ``check_kind`` or ``check_interval_months`` for a value that is
        not allowed.
    """
    name = f"„{category.name}“" if category is not None else ""
    checked_kind = (kind or "").strip() or None
    if checked_kind is not None:
        listed = find_option(kinds_of(category), checked_kind)
        if listed is not None:
            checked_kind = listed
        elif checked_kind != previous_kind:
            if category is None:
                message = _("Für eine Prüfart zuerst eine Kategorie wählen.")
            else:
                message = _(
                    "Die Prüfart „{kind}“ steht nicht in der Liste der Kategorie {name}."
                ).format(kind=checked_kind[:30], name=name)
            raise InventoryError(message, field="check_kind")
    if (
        interval is not None
        and interval not in intervals_of(category)
        and interval != previous_interval
    ):
        if category is None:
            message = _("Für ein Prüfintervall zuerst eine Kategorie wählen.")
        else:
            message = _(
                "Das Prüfintervall {interval} steht nicht in der Liste der Kategorie {name}."
            ).format(interval=months_label(interval), name=name)
        raise InventoryError(message, field="check_interval_months")
    return checked_kind, interval


def learn_checks(
    category: InventoryCategory | None, kind: str | None, interval: int | None
) -> tuple[str | None, int | None]:
    """Adds kind and interval of an item that its category does not list yet to the lists.

    Imports of old lists use it, so no value is refused; a full list (``MAX_OPTIONS``) takes no
    more, the item keeps its value anyway. Without category nothing is added.

    :param category: The category of the item, ``None`` for none.
    :param kind: Kind of inspection, empty for none.
    :param interval: Interval in months, ``None`` for none; its range is checked already.
    :return: Kind (in the spelling of the list when listed) and interval to store.
    :raises InventoryError: at ``check_kind`` for a kind longer than ``MAX_KIND_LENGTH``.
    """
    checked_kind = (kind or "").strip() or None
    if checked_kind is not None and len(checked_kind) > MAX_KIND_LENGTH:
        raise InventoryError(
            _("Die Prüfart darf höchstens {limit} Zeichen lang sein.").format(
                limit=MAX_KIND_LENGTH
            ),
            field="check_kind",
        )
    if category is None:
        return checked_kind, interval
    kinds = kinds_of(category)
    if checked_kind is not None:
        listed = find_option(kinds, checked_kind)
        if listed is not None:
            checked_kind = listed
        elif len(kinds) < MAX_OPTIONS:
            # A new list, so the change of the JSON column is noticed
            category.check_kinds = [*kinds, checked_kind]
    intervals = intervals_of(category)
    if (
        interval is not None
        and interval not in intervals
        and len(intervals) < MAX_OPTIONS
        and 1 <= interval <= MAX_CHECK_INTERVAL
    ):
        category.check_intervals = sorted([*intervals, interval])
    return checked_kind, interval


def check_record_kind(
    category: InventoryCategory | None, kind: str | None, previous: str | None
) -> str | None:
    """Checks the kind of inspection of a maintenance record against the list of the category.

    :param category: The category of the item of the record, ``None`` for none.
    :param kind: Kind entered, empty for none.
    :param previous: Kind of the record before the change, ``None`` for a new record; it stays.
    :return: The kind to store, in the spelling of the list.
    :raises InventoryError: at ``check_kind`` for a kind outside the list.
    """
    checked = (kind or "").strip() or None
    if checked is None:
        return None
    listed = find_option(kinds_of(category), checked)
    if listed is not None:
        return listed
    if checked == previous:
        return checked
    if category is None or not kinds_of(category):
        message = _("Für diesen Gegenstand gibt es keine Prüfarten.")
    else:
        message = _("Die Prüfart „{kind}“ steht nicht in der Liste der Kategorie „{name}“.").format(
            kind=checked[:30], name=category.name
        )
    raise InventoryError(message, field="check_kind")
