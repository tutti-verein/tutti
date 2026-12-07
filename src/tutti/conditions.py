# SPDX-License-Identifier: AGPL-3.0-or-later
"""The fixed list of conditions an object can be in, shared by the inventory and all loans (#492).

The core owns the list, so loans of every module (score sets, items) and the inventory itself
use the same values without the core importing a module. The database stores the key
(``Condition``), pages, slips and receipts show the German label. People and API clients may
send either: ``clean_condition`` accepts a key or a label and refuses anything else, for forms
and the API. ``map_condition`` reads the same values but turns what it does not know into
``None``, for data that must never be refused: imports of old lists and old account exports
that still carry free text. Migration ``0060_loan_conditions`` maps the stored free text the
same way; it keeps its own copy of the rules, because a migration must not change later.
"""

import re
from enum import StrEnum
from typing import Annotated

from pydantic import BeforeValidator

from tutti.i18n import N_, _


class Condition(StrEnum):
    """Condition of an object, the values of the inventory template.

    "Ausgemustert" of the template is no condition: a retired item has ``retired_on``.
    """

    NEW = "new"
    VERY_GOOD = "very_good"
    GOOD = "good"
    USED = "used"
    NEEDS_REPAIR = "needs_repair"
    DEFECTIVE = "defective"


# German labels of the conditions, in the order of the inventory template. They stay German text:
# imports match them and exports write them; pages show ``_(label)`` (``condition_label``,
# ``condition_choices``).
CONDITION_LABELS: dict[Condition, str] = {
    Condition.NEW: N_("Neu"),
    Condition.VERY_GOOD: N_("Sehr gut"),
    Condition.GOOD: N_("Gut"),
    Condition.USED: N_("Gebraucht"),
    Condition.NEEDS_REPAIR: N_("Reparaturbedürftig"),
    Condition.DEFECTIVE: N_("Defekt"),
}

# Characters left out when comparing: spaces, underscores, hyphens and dots
_IGNORED = re.compile(r"[\s_.\-]+")
_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})


class ConditionError(ValueError):
    """A value that is neither the key nor the label of a condition, with a German message."""


def _normalize(value: str) -> str:
    """Brings a typed condition into the form used for comparing.

    :param value: Text as typed or stored.
    :return: Lower case, umlauts written out, without spaces, underscores, hyphens and dots, so
        ``"Sehr gut"``, ``"very_good"`` and ``"reparaturbeduerftig"`` all find their condition.
    """
    return _IGNORED.sub("", value.strip().lower().translate(_UMLAUTS))


# Every accepted spelling, normalized: the key and the German label of each condition
_LOOKUP: dict[str, Condition] = {
    **{_normalize(condition.value): condition for condition in Condition},
    **{_normalize(label): condition for condition, label in CONDITION_LABELS.items()},
}


def map_condition(value: object) -> Condition | None:
    """Reads a condition from a key, a label or old free text, never refusing.

    :param value: Key, German label, a ``Condition`` or anything else.
    :return: The condition it names, ``None`` when it is empty or names none.
    """
    if isinstance(value, Condition):
        return value
    if not isinstance(value, str):
        return None
    return _LOOKUP.get(_normalize(value))


def clean_condition(value: str | None) -> Condition | None:
    """Reads a condition chosen in a form or sent to the API.

    :param value: Key (``good``) or German label (``Gut``), case and surrounding spaces ignored;
        empty for no condition.
    :return: The condition, ``None`` when the value is empty.
    :raises ConditionError: When the value names no condition of the list.
    """
    if value is None or isinstance(value, Condition):
        return value
    if not value.strip():
        return None
    condition = map_condition(value)
    if condition is None:
        allowed = ", ".join(_(label) for label in CONDITION_LABELS.values())
        raise ConditionError(
            _("Unbekannter Zustand. Erlaubt sind: {allowed}.").format(allowed=allowed)
        )
    return condition


def condition_label(value: object) -> str:
    """Gives the German label of a condition for pages, slips and receipts.

    :param value: A key, a ``Condition``, ``None`` or text from before the list (old history
        events keep what was typed then).
    :return: The label, the text itself when it names no condition, ``""`` for ``None``.
    """
    if value is None:
        return ""
    condition = map_condition(value)
    return _(CONDITION_LABELS[condition]) if condition is not None else str(value)


def condition_choices() -> list[tuple[str, str]]:
    """Lists the conditions for a select field, in the order of the inventory template.

    :return: Pairs of key and German label.
    """
    return [(condition.value, _(label)) for condition, label in CONDITION_LABELS.items()]


def _validate_input(value: object) -> object:
    """Turns a key or label sent to the API into a ``Condition`` for the Pydantic model.

    :param value: Value of the field as sent.
    :return: The condition, ``None`` for empty, other types unchanged for Pydantic to refuse.
    :raises ValueError: When a text names no condition (the API answers 422).
    """
    if isinstance(value, str):
        return clean_condition(value)
    return value


# Field type of API models: accepts the key or the German label, stores and returns the key
ConditionInput = Annotated[Condition | None, BeforeValidator(_validate_input)]
