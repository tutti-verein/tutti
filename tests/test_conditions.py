# SPDX-License-Identifier: AGPL-3.0-or-later
"""The fixed list of conditions in the core (#492): reading keys and labels, labels for display."""

import pytest
from pydantic import BaseModel, ValidationError

from tutti.conditions import (
    CONDITION_LABELS,
    Condition,
    ConditionError,
    ConditionInput,
    clean_condition,
    condition_choices,
    condition_label,
    map_condition,
)
from tutti.models import ItemCondition
from tutti.modules.inventar.service import CONDITION_LABELS as INVENTORY_LABELS


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("good", Condition.GOOD),
        ("Gut", Condition.GOOD),
        ("  sehr GUT ", Condition.VERY_GOOD),
        ("very_good", Condition.VERY_GOOD),
        ("Reparaturbedürftig", Condition.NEEDS_REPAIR),
        ("reparaturbeduerftig", Condition.NEEDS_REPAIR),
        ("needs repair", Condition.NEEDS_REPAIR),
        ("DEFEKT", Condition.DEFECTIVE),
        (Condition.USED, Condition.USED),
        ("", None),
        ("   ", None),
        (None, None),
    ],
)
def test_clean_condition_accepts_keys_and_labels(value, expected) -> None:
    """Keys and German labels, case and spaces ignored, are read; empty is no condition."""
    assert clean_condition(value) == expected


@pytest.mark.parametrize("value", ["gut, mit Koffer", "neuwertig", "kaputt", "ok"])
def test_clean_condition_refuses_anything_else(value) -> None:
    """Text that names no condition of the list is refused with a German message."""
    with pytest.raises(ConditionError, match="Unbekannter Zustand"):
        clean_condition(value)


def test_map_condition_never_refuses() -> None:
    """For imports: the same values are read, anything else becomes None."""
    assert map_condition("Gebraucht") == Condition.USED
    assert map_condition("Ventil klemmt") is None
    assert map_condition(42) is None
    assert map_condition(None) is None


def test_condition_label_shows_the_label_and_keeps_old_text() -> None:
    """Keys show their label, old free text of history events stays as it was."""
    assert condition_label("needs_repair") == "Reparaturbedürftig"
    assert condition_label(Condition.NEW) == "Neu"
    assert condition_label("Kratzer") == "Kratzer"
    assert condition_label(None) == ""


def test_choices_follow_the_order_of_the_template_and_the_inventory_shares_the_list() -> None:
    """One list for loans and inventory, in the order of the inventory template."""
    assert [key for key, _label in condition_choices()] == [c.value for c in Condition]
    assert INVENTORY_LABELS is CONDITION_LABELS
    assert ItemCondition is Condition


class _Model(BaseModel):
    """API model with a condition field."""

    condition: ConditionInput = None


def test_api_field_takes_key_or_label_and_refuses_others() -> None:
    """The API field turns labels into keys and refuses unknown values (422 in the API)."""
    assert _Model(condition="Defekt").condition == Condition.DEFECTIVE
    assert _Model(condition="used").condition == Condition.USED
    assert _Model(condition="").condition is None
    assert _Model().condition is None
    with pytest.raises(ValidationError):
        _Model(condition="leicht abgegriffen")
