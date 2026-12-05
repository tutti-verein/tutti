# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the inventory service: items, numbers, details, categories, retiring, change numbers.

They call ``tutti.modules.inventar.service`` directly against the test database (``db_session``),
so the rules hold for every caller: web pages, API and the import of the existing list.
"""

import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy.exc import IntegrityError

from tests.factories import list_values, make_group, make_inventory_item
from tutti.loans.service import record_loan
from tutti.models import Group, Instrument, InventoryItem
from tutti.modules.inventar.field_values import set_options
from tutti.modules.inventar.history import ITEM_KIND
from tutti.modules.inventar.service import (
    InventoryConflict,
    InventoryError,
    ItemValues,
    categories,
    category_in_group,
    check_prefix,
    create_category,
    create_item,
    delete_category,
    delete_item,
    ensure_default_categories,
    item_in_group,
    items,
    restore_item,
    retire_item,
    update_category,
    update_item,
)
from tutti.modules.inventar.types import ITEM_TYPES


@pytest.fixture
def group(db_session) -> Group:
    """A group of the invented town band.

    :param db_session: Database session.
    :return: The group.
    """
    return make_group(db_session, "beispielstadt", "Stadtkapelle Beispielstadt")


@pytest.fixture
def other_group(db_session) -> Group:
    """A second group of the invented brass band, to check the separation.

    :param db_session: Database session.
    :return: The group.
    """
    return make_group(db_session, "musterhausen", "Brassband Musterhausen")


# --- create_item: name and numbers -----------------------------------------------------------


def test_create_item_requires_a_name(db_session, group):
    """A blank name is refused with an InventoryError."""
    with pytest.raises(InventoryError):
        create_item(db_session, group, "instrument", ItemValues(name="   "))


def test_create_item_numbers_in_sequence_with_area_prefix(db_session, group):
    """Empty numbers become IN-0001, then IN-0002."""
    first = create_item(db_session, group, "instrument", ItemValues(name="Tuba"))
    second = create_item(db_session, group, "instrument", ItemValues(name="Horn"))
    assert (first.number, second.number) == ("IN-0001", "IN-0002")


def test_create_item_uses_the_prefix_of_the_category(db_session, group):
    """With a category the number takes the category's prefix, not the area's."""
    category = create_category(db_session, group, "instrument", "Zubehör", "zu")
    item = create_item(
        db_session, group, "instrument", ItemValues(name="Koffer", category_id=category.id)
    )
    assert item.number == "ZU-0001"


def test_next_number_ignores_other_prefixes_and_numbers_without_digits(db_session, group):
    """IN numbers are counted only from IN-<digits>; ZU-0099 and IN-abc do not matter."""
    make_inventory_item(db_session, group, number="ZU-0099")
    make_inventory_item(db_session, group, number="IN-abc")
    item = create_item(db_session, group, "instrument", ItemValues(name="Posaune"))
    assert item.number == "IN-0001"


def test_next_number_ignores_case_of_existing_numbers(db_session, group):
    """An existing lower case "in-0007" leads to IN-0008."""
    make_inventory_item(db_session, group, number="in-0007")
    item = create_item(db_session, group, "instrument", ItemValues(name="Posaune"))
    assert item.number == "IN-0008"


def test_create_item_refuses_a_taken_number_in_any_case(db_session, group):
    """The same number is refused, also in another spelling."""
    make_inventory_item(db_session, group, number="IN-0005")
    with pytest.raises(InventoryError):
        create_item(db_session, group, "instrument", ItemValues(name="Horn", number="in-0005"))


def test_same_number_is_allowed_in_another_group(db_session, group, other_group):
    """Numbers are unique per group only."""
    make_inventory_item(db_session, group, number="IN-0005")
    item = create_item(
        db_session, other_group, "instrument", ItemValues(name="Horn", number="IN-0005")
    )
    assert item.number == "IN-0005"


def test_create_item_unknown_area_raises_lookup_error(db_session, group):
    """An unknown area is a LookupError (the routes answer 404)."""
    with pytest.raises(LookupError):
        create_item(db_session, group, "boat", ItemValues(name="Tuba"))


# --- create_item: categories and instruments -------------------------------------------------


def test_category_of_another_group_is_refused(db_session, group, other_group):
    """A category of another group cannot be used."""
    foreign = create_category(db_session, other_group, "instrument", "Fremd")
    with pytest.raises(InventoryError):
        create_item(
            db_session, group, "instrument", ItemValues(name="Tuba", category_id=foreign.id)
        )


def test_category_of_another_area_is_refused(db_session, group):
    """A clothing category cannot hold an instrument."""
    category = create_category(db_session, group, "clothing", "Jacken")
    with pytest.raises(InventoryError):
        create_item(
            db_session, group, "instrument", ItemValues(name="Tuba", category_id=category.id)
        )


def test_instrument_id_is_only_allowed_for_instruments(db_session, group):
    """Instruments may point to the global list, clothing may not."""
    instrument = Instrument(name=f"Testtuba {uuid.uuid4()}", sort_order=999)
    db_session.add(instrument)
    db_session.flush()
    item = create_item(
        db_session, group, "instrument", ItemValues(name="Tuba", instrument_id=instrument.id)
    )
    assert item.instrument_id == instrument.id
    with pytest.raises(InventoryError):
        create_item(
            db_session, group, "clothing", ItemValues(name="Jacke", instrument_id=instrument.id)
        )


# --- details ---------------------------------------------------------------------------------


def test_details_are_trimmed_and_empty_ones_dropped(db_session, group):
    """Known fields are stored trimmed, empty values fall away."""
    # Colours come from the list of the category (#485), so the item needs one listing "Blau"
    jackets = create_category(db_session, group, "clothing", "Jacken")
    set_options(jackets, "colour", ["Blau"])
    item = create_item(
        db_session,
        group,
        "clothing",
        ItemValues(
            name="Jacke", category_id=jackets.id, details={"size": "   ", "colour": "  Blau "}
        ),
    )
    assert item.details == {"colour": "Blau"}


def test_details_of_instrument_accept_tuning(db_session, group):
    """The tuning field of the instrument area is stored."""
    item = create_item(
        db_session, group, "instrument", ItemValues(name="Tuba", details={"tuning": "B"})
    )
    assert item.details == {"tuning": "B"}


@pytest.mark.parametrize(
    "details",
    [
        {"size": "52"},  # a field of clothing, not of instruments
        {"tuning": 440},  # no text
        {"tuning": "x" * 21},  # longer than the 20 characters of the field
    ],
    ids=["unknown-key", "not-text", "too-long"],
)
def test_invalid_details_are_refused(db_session, group, details):
    """Unknown keys, non-text values and too long values raise InventoryError."""
    with pytest.raises(InventoryError):
        create_item(db_session, group, "instrument", ItemValues(name="Tuba", details=details))


# --- quantity, value, unit -------------------------------------------------------------------


def test_negative_quantity_is_refused(db_session, group):
    """The quantity must not be negative."""
    with pytest.raises(InventoryError):
        create_item(db_session, group, "event", ItemValues(name="Stuhl", quantity=-3))


def test_quantity_zero_is_an_empty_stock(db_session, group):
    """A stock may be empty (#483, decision of 03.12.2026): 0 is a valid quantity."""
    item = create_item(db_session, group, "event", ItemValues(name="Stuhl", quantity=0))
    assert item.quantity == 0


def test_negative_replacement_value_is_refused(db_session, group):
    """A negative replacement value raises InventoryError."""
    with pytest.raises(InventoryError):
        create_item(
            db_session,
            group,
            "instrument",
            ItemValues(name="Tuba", replacement_value=Decimal("-1")),
        )


def test_empty_unit_becomes_stueck(db_session, group):
    """Without a unit the item counts in "Stück"."""
    item = create_item(db_session, group, "event", ItemValues(name="Stuhl", unit="  "))
    assert item.unit == "Stück"


def test_database_rejects_a_negative_quantity(db_session, group):
    """The check constraint keeps negative quantities out even when the service is bypassed."""
    db_session.add(
        InventoryItem(group_id=group.id, area="event", number="FE-9", name="Stuhl", quantity=-1)
    )
    with pytest.raises(IntegrityError):
        db_session.flush()


# --- update, retire, restore, list -----------------------------------------------------------


def test_update_item_changes_values_and_keeps_its_own_number(db_session, group):
    """An update writes new values; the item's own number is not "taken"."""
    item = make_inventory_item(db_session, group, "Tuba", number="IN-0001")
    list_values(db_session, group, location="Probenraum")
    update_item(
        db_session, item, ItemValues(name="Bass-Tuba", number="IN-0001", location="Probenraum")
    )
    assert (item.name, item.number, item.location) == ("Bass-Tuba", "IN-0001", "Probenraum")


def test_retire_item_hides_it_and_restore_brings_it_back(db_session, group):
    """Retired items leave items() unless include_retired is set; restore undoes it."""
    item = make_inventory_item(db_session, group, "Tuba")
    retire_item(db_session, item, date(2026, 11, 1), " verkauft ")
    assert (item.retired_on, item.retired_reason) == (date(2026, 11, 1), "verkauft")
    assert items(db_session, group) == []
    assert items(db_session, group, include_retired=True) == [item]
    restore_item(db_session, item)
    assert (item.retired_on, item.retired_reason) == (None, None)
    assert items(db_session, group) == [item]


def test_retire_item_of_an_issued_item_raises_a_conflict_until_it_is_returned(db_session, group):
    """An open loan of kind ``inventar.item`` blocks retiring; after the return it works."""
    item = make_inventory_item(db_session, group, "Tuba")
    loan = record_loan(
        db_session,
        group_id=group.id,
        kind=ITEM_KIND,
        object_id=item.id,
        recipient="Erika Muster",
        membership_id=None,
        issued_on=date(2026, 1, 1),
    )
    db_session.flush()

    with pytest.raises(InventoryConflict, match="ausgegeben"):
        retire_item(db_session, item, date(2026, 11, 1), None)
    assert item.retired_on is None

    loan.returned_on = date(2026, 1, 20)
    db_session.flush()
    retire_item(db_session, item, date(2026, 11, 1), None)
    assert item.retired_on == date(2026, 11, 1)


def test_retiring_twice_and_restoring_an_active_item_are_refused(db_session, group):
    """Double retiring and restoring a non-retired item raise InventoryError."""
    item = make_inventory_item(db_session, group, "Tuba")
    with pytest.raises(InventoryError):
        restore_item(db_session, item)
    retire_item(db_session, item, date(2026, 11, 1), None)
    with pytest.raises(InventoryError):
        retire_item(db_session, item, date(2026, 11, 2), None)


def test_items_are_sorted_by_number_and_filtered_by_area(db_session, group, other_group):
    """The list is sorted by number whatever the case, limited to area and group."""
    make_inventory_item(db_session, group, "B", number="IN-0002")
    make_inventory_item(db_session, group, "A", number="in-0001")
    make_inventory_item(db_session, group, "J", area="clothing", number="U-0001")
    make_inventory_item(db_session, other_group, "X", number="IN-0000")
    assert [i.name for i in items(db_session, group)] == ["A", "B", "J"]
    assert [i.name for i in items(db_session, group, "instrument")] == ["A", "B"]


def test_delete_item_removes_it(db_session, group):
    """A deleted item is gone."""
    item = make_inventory_item(db_session, group, "Tuba")
    delete_item(db_session, item)
    assert items(db_session, group, include_retired=True) == []


# --- categories ------------------------------------------------------------------------------


def test_default_categories_are_created_once(db_session, group):
    """The defaults of all areas appear once; later calls, even after a delete, add nothing."""
    assert ensure_default_categories(db_session, group) is True
    expected = sum(len(area.categories) for area in ITEM_TYPES)
    created = categories(db_session, group)
    assert len(created) == expected
    assert ensure_default_categories(db_session, group) is False
    delete_category(db_session, created[0])
    assert ensure_default_categories(db_session, group) is False
    assert len(categories(db_session, group)) == expected - 1


def test_create_category_name_is_unique_per_area_ignoring_case(db_session, group):
    """The same name twice in an area is refused, in another area it is fine."""
    create_category(db_session, group, "instrument", "Blech")
    with pytest.raises(InventoryError):
        create_category(db_session, group, "instrument", "BLECH")
    assert create_category(db_session, group, "clothing", "Blech").area == "clothing"


def test_create_category_checks_prefix_and_appends(db_session, group):
    """The prefix is upper cased, defaults to the area's, and positions count up."""
    first = create_category(db_session, group, "instrument", "A", "in")
    second = create_category(db_session, group, "instrument", "B")
    assert first.number_prefix == "IN"
    assert second.number_prefix == "IN"
    assert (first.position, second.position) == (0, 1)


@pytest.mark.parametrize("prefix", ["1X", "", "ABCDEFGHIJK", "A-B"])
def test_check_prefix_refuses_invalid_prefixes(prefix):
    """Prefixes must be 1 to 10 letters or digits, starting with a letter."""
    with pytest.raises(InventoryError):
        check_prefix(prefix)


def test_check_prefix_upper_cases():
    """A lower case prefix is returned in upper case."""
    assert check_prefix(" in ") == "IN"


def test_update_category_renames_and_changes_prefix(db_session, group):
    """A category can be renamed and keep or change its prefix."""
    category = create_category(db_session, group, "instrument", "Blech", "IN")
    update_category(db_session, category, "Blechblas", "bb", None)
    assert (category.name, category.number_prefix) == ("Blechblas", "BB")
    update_category(db_session, category, "Blechblas", "BB", None)  # own name stays allowed


def test_delete_category_is_refused_while_items_are_in_it(db_session, group):
    """Even a retired item keeps its category from being deleted."""
    category = create_category(db_session, group, "instrument", "Blech")
    item = create_item(
        db_session, group, "instrument", ItemValues(name="Tuba", category_id=category.id)
    )
    retire_item(db_session, item, date(2026, 11, 1), None)
    with pytest.raises(InventoryError):
        delete_category(db_session, category)
    delete_item(db_session, item)
    delete_category(db_session, category)
    with pytest.raises(LookupError):
        category_in_group(db_session, group, category.id)


# --- group separation ------------------------------------------------------------------------


def test_item_in_group_refuses_foreign_items(db_session, group, other_group):
    """An item of another group is not found."""
    item = make_inventory_item(db_session, group, "Tuba")
    assert item_in_group(db_session, group, item.id) is item
    with pytest.raises(LookupError):
        item_in_group(db_session, other_group, item.id)


def test_category_in_group_refuses_foreign_categories(db_session, group, other_group):
    """A category of another group is not found."""
    category = create_category(db_session, group, "instrument", "Blech")
    assert category_in_group(db_session, group, category.id) is category
    with pytest.raises(LookupError):
        category_in_group(db_session, other_group, category.id)


# --- change numbers --------------------------------------------------------------------------


def test_change_seq_is_set_and_rises_with_changes(db_session, group):
    """A new item gets a change number above 0, an edit a higher one, and the group follows."""
    item = make_inventory_item(db_session, group, "Tuba", number="IN-0001")
    first = item.change_seq
    assert first > 0
    update_item(db_session, item, ItemValues(name="Bass-Tuba", number="IN-0001"))
    assert item.change_seq > first
    db_session.refresh(group)
    assert group.change_seq >= item.change_seq


def test_change_seq_stays_without_a_real_change(db_session, group):
    """Saving the same values again gives no new change number."""
    item = make_inventory_item(db_session, group, "Tuba", number="IN-0001")
    first = item.change_seq
    update_item(db_session, item, ItemValues(name="Tuba", number="IN-0001"))
    assert item.change_seq == first


def test_retire_and_restore_raise_the_change_seq(db_session, group):
    """Retiring and restoring are changes the offline app must see."""
    item = make_inventory_item(db_session, group, "Tuba")
    first = item.change_seq
    retire_item(db_session, item, date(2026, 11, 1), "verkauft")
    retired = item.change_seq
    restore_item(db_session, item)
    assert first < retired < item.change_seq


# --- review findings -------------------------------------------------------------------------


def test_next_number_ignores_numbers_with_too_many_digits(db_session, group):
    """A hand-typed number with 20 digits neither breaks nor steers the automatic numbers."""
    make_inventory_item(db_session, group, "Alt", number="IN-99999999999999999999")
    item = make_inventory_item(db_session, group, "Neu")
    assert item.number == "IN-0001"


def test_update_with_empty_number_is_refused(db_session, group):
    """An edited item keeps the number on its label, an empty one is an error, not a new number."""
    item = make_inventory_item(db_session, group, "Tuba", number="IN-0005")
    with pytest.raises(InventoryError, match="fehlt"):
        update_item(db_session, item, ItemValues(name="Tuba", number=""))


def test_unknown_instrument_is_refused(db_session, group):
    """A reference to an instrument that does not exist is an input error, not a crash."""
    with pytest.raises(InventoryError, match="Instrument"):
        create_item(
            db_session, group, "instrument", ItemValues(name="Tuba", instrument_id=uuid.uuid4())
        )


def test_category_names_are_unique_in_the_database_whatever_the_case(db_session, group):
    """The unique index stops a second category that differs only in case."""
    from tutti.models import InventoryCategory

    db_session.add(
        InventoryCategory(group_id=group.id, area="other", name="Kisten", number_prefix="SO")
    )
    db_session.flush()
    db_session.add(
        InventoryCategory(group_id=group.id, area="other", name="KISTEN", number_prefix="SO")
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
