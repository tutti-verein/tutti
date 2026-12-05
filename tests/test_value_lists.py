# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the core service of the lists of makers, models, locations and shops (#490).

Covers cleaning (spaces, case, length, count), reading and replacing a list, the model lists that
go with a maker, ``extend_list`` for imports, ``check_choice`` (closed list, old value stays,
imports extend), the check of a shop in ``parse_purchase`` and the options of a select. Groups
are invented (Beispielstadt, Musterhausen).
"""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import make_group
from tutti.models import Group, ValueList
from tutti.purchase import PurchaseError, parse_purchase
from tutti.value_lists import (
    KINDS,
    LOCATION,
    MANUFACTURER,
    MAX_LENGTH,
    MAX_VALUES,
    MODEL,
    SHOP,
    ValueListError,
    check_choice,
    clean_values,
    extend_list,
    model_scope,
    read_list,
    read_scopes,
    select_options,
    selected_value,
    sent_values,
    set_list,
    set_manufacturers,
    shop_checker,
    split_values,
)


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` (Stadtkapelle Beispielstadt).

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel")


def test_clean_values_trims_collapses_and_drops_repeats_whatever_the_case() -> None:
    """The first spelling wins, inner spaces collapse, empty values vanish."""
    found = clean_values(
        KINDS[SHOP], ["  Musikhaus   Muster ", "", "musikhaus muster", "Notenladen"]
    )

    assert found == ["Musikhaus Muster", "Notenladen"]


def test_clean_values_refuses_long_values_and_too_many() -> None:
    """A value over ``MAX_LENGTH`` and a list over ``MAX_VALUES`` raise with a German message."""
    with pytest.raises(ValueListError, match="länger als 200 Zeichen") as error:
        clean_values(KINDS[LOCATION], ["x" * (MAX_LENGTH + 1)], "values")
    assert error.value.field == "values"
    with pytest.raises(ValueListError, match="höchstens 200 Standorte"):
        clean_values(KINDS[LOCATION], [f"Raum {n}" for n in range(MAX_VALUES + 1)])


def test_set_list_stores_in_order_and_an_empty_list_deletes_the_row(
    db_session: Session, group: Group
) -> None:
    """Replacing keeps the order; an empty list leaves no row behind."""
    set_list(db_session, group.id, SHOP, "", ["Zeta Laden", "Alpha Laden"])
    assert read_list(db_session, group.id, SHOP) == ["Zeta Laden", "Alpha Laden"]

    set_list(db_session, group.id, SHOP, "", ["Alpha Laden"])
    assert read_list(db_session, group.id, SHOP) == ["Alpha Laden"]

    set_list(db_session, group.id, SHOP, "", [])
    assert read_list(db_session, group.id, SHOP) == []
    assert db_session.scalar(select(ValueList).where(ValueList.group_id == group.id)) is None


def test_lists_are_separate_per_group_kind_and_scope(db_session: Session, group: Group) -> None:
    """Another group, kind or scope reads its own list."""
    other = make_group(db_session, "muster")
    set_list(db_session, group.id, MANUFACTURER, "instrument", ["Blechwerk Beispiel"])
    set_list(db_session, group.id, MANUFACTURER, "clothing", ["Trachten Beispiel"])
    set_list(db_session, other.id, MANUFACTURER, "instrument", ["Holzklang Muster"])

    assert read_list(db_session, group.id, MANUFACTURER, "instrument") == ["Blechwerk Beispiel"]
    assert read_list(db_session, other.id, MANUFACTURER, "instrument") == ["Holzklang Muster"]
    assert read_list(db_session, group.id, LOCATION) == []
    assert read_scopes(db_session, group.id, MANUFACTURER) == {
        "instrument": ["Blechwerk Beispiel"],
        "clothing": ["Trachten Beispiel"],
    }


def test_unknown_kind_is_a_lookup_error(db_session: Session, group: Group) -> None:
    """Routes answer 404 for a kind that does not exist."""
    with pytest.raises(LookupError):
        set_list(db_session, group.id, "colour", "", ["Rot"])


def test_removing_a_maker_drops_its_models(db_session: Session, group: Group) -> None:
    """The model list of a maker that leaves the list goes with it, the others stay."""
    set_manufacturers(
        db_session, group.id, "instrument", ["Blechwerk Beispiel", "Holzklang Muster"]
    )
    set_list(
        db_session, group.id, MODEL, model_scope("instrument", "Blechwerk Beispiel"), ["TH-300"]
    )
    set_list(db_session, group.id, MODEL, model_scope("instrument", "Holzklang Muster"), ["KL-20"])

    set_manufacturers(db_session, group.id, "instrument", ["holzklang muster"])

    assert (
        read_list(db_session, group.id, MODEL, model_scope("instrument", "Blechwerk Beispiel"))
        == []
    )
    assert read_list(
        db_session, group.id, MODEL, model_scope("instrument", "Holzklang Muster")
    ) == ["KL-20"]


def test_model_scope_ignores_case_and_spacing() -> None:
    """The scope of a maker is the same whatever the spelling."""
    assert model_scope("instrument", "Blechwerk  Beispiel") == model_scope(
        "instrument", "blechwerk beispiel"
    )


def test_extend_list_adds_only_what_is_missing_and_never_overflows(
    db_session: Session, group: Group
) -> None:
    """Imports add new values at the end; a full list takes no more and nothing is refused."""
    set_list(db_session, group.id, LOCATION, "", ["Probenraum"])

    added = extend_list(db_session, group.id, LOCATION, "", ["probenraum", "Lager", "x" * 300, ""])

    assert added == ["Lager"]
    assert read_list(db_session, group.id, LOCATION) == ["Probenraum", "Lager"]

    set_list(db_session, group.id, SHOP, "", [f"Shop {n}" for n in range(MAX_VALUES)])
    assert extend_list(db_session, group.id, SHOP, "", ["Noch ein Shop"]) == []


def test_check_choice_is_closed_but_keeps_the_old_value(db_session: Session, group: Group) -> None:
    """A listed value takes the list's spelling, an old one stays, any other is refused."""
    set_list(db_session, group.id, SHOP, "", ["Musikhaus Muster"])

    assert (
        check_choice(db_session, group.id, SHOP, "", "musikhaus  muster", field="s")
        == "Musikhaus Muster"
    )
    assert check_choice(db_session, group.id, SHOP, "", "  ", field="s") is None
    assert (
        check_choice(
            db_session, group.id, SHOP, "", "Alter Laden", field="s", previous="alter laden"
        )
        == "alter laden"
    )
    with pytest.raises(ValueListError, match="steht nicht in der Liste") as error:
        check_choice(db_session, group.id, SHOP, "", "Neuer Laden", field="purchase_shop")
    assert error.value.field == "purchase_shop"


def test_check_choice_extends_for_imports(db_session: Session, group: Group) -> None:
    """With ``extend`` an unknown value joins the list instead of being refused."""
    chosen = check_choice(db_session, group.id, LOCATION, "", "Dachboden", field="l", extend=True)

    assert chosen == "Dachboden"
    assert read_list(db_session, group.id, LOCATION) == ["Dachboden"]


def test_parse_purchase_checks_the_shop_only_with_a_checker(
    db_session: Session, group: Group
) -> None:
    """Without a checker the shop is only trimmed; with one it must be listed or the old one."""
    set_list(db_session, group.id, SHOP, "", ["Notenversand Muster"])

    assert parse_purchase(None, " Irgendwo ", None, None).purchase_shop == "Irgendwo"
    checked = parse_purchase(
        None, "notenversand muster", None, None, shop_checker(db_session, group.id)
    )
    assert checked.purchase_shop == "Notenversand Muster"
    with pytest.raises(PurchaseError, match="steht nicht in der Liste"):
        parse_purchase(None, "Irgendwo", None, None, shop_checker(db_session, group.id))
    kept = shop_checker(db_session, group.id, previous="Irgendwo")
    assert parse_purchase(None, "Irgendwo", None, None, kept).purchase_shop == "Irgendwo"
    extending = shop_checker(db_session, group.id, extend=True)
    parse_purchase(None, "Neu Dabei", None, None, extending)
    assert "Neu Dabei" in read_list(db_session, group.id, SHOP)


def test_select_options_shows_an_unlisted_value_last() -> None:
    """A value outside the list stays selectable as "(nicht in der Liste)"."""
    options = select_options(["A", "B"], "c")

    assert options == [("A", "A"), ("B", "B"), ("c", "c (nicht in der Liste)")]
    assert select_options(["A", "B"], "b") == [("A", "A"), ("B", "B")]
    assert selected_value(["A", "B"], "b") == "B"
    assert selected_value(["A"], "") == ""


def test_sent_values_merges_chips_new_text_and_the_removed_value() -> None:
    """Chips come first, new values follow, the pressed × takes its value out."""
    assert split_values("A, B;C\nD,,") == ["A", "B", "C", "D"]
    assert sent_values(["X", "Y"], "Z, y", "x") == ["Y", "Z", "y"]
