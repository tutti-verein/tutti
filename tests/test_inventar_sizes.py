# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the sizes of uniform parts in the inventory, service level (#211).

Covers ``tutti.modules.inventar.sizes`` (parsing and checking of sizes, ``set_sizes``, the sort
order, ``size_overview`` and ``free_parts``), the size filter and ``size_values`` of
``sharing.py`` and the statistics figure ``inventar.sizes_free``. Groups and names are invented
(Beispielstadt, Musterhausen).
"""

import pytest
from sqlalchemy.orm import Session

from tests.factories import make_group, make_inventory_item
from tests.helpers import count_queries
from tests.test_inventar_loans import put_loan
from tutti.clock import today
from tutti.models import (
    Group,
    InventoryCategory,
    InventoryItem,
    MaintenanceKind,
    MaintenanceStatus,
    ShareLevel,
)
from tutti.modules.inventar.maintenance import MaintenanceValues, create_record
from tutti.modules.inventar.service import InventoryError, create_category, retire_item
from tutti.modules.inventar.sharing import (
    ItemFilters,
    search_items,
    set_grant,
    size_values,
    visible_items,
)
from tutti.modules.inventar.sizes import (
    check_label,
    check_options,
    free_parts,
    has_sizes,
    natural_key,
    parse_options,
    set_sizes,
    size_order,
    size_overview,
)
from tutti.modules.inventar.stats import stat_snapshot


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the inventory switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


@pytest.fixture
def youth(db_session: Session, group: Group) -> Group:
    """Creates a second group of the same account with the inventory switched on.

    :param db_session: Database session of the test.
    :param group: The first group, which fixes the account.
    :return: The group ``musterhausen``.
    """
    created = make_group(
        db_session, "musterhausen", "Brassband Musterhausen", account=group.account
    )
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


def uniform(
    db: Session,
    group: Group,
    name: str,
    size: str | None,
    *,
    category: InventoryCategory | None = None,
    quantity: int = 1,
) -> InventoryItem:
    """Creates a uniform item with a size, optionally in a category.

    :param db: Database session, committed at the end.
    :param group: Primary group of the item.
    :param name: Name of the item.
    :param size: Size, ``None`` for none.
    :param category: Category to put the item in.
    :param quantity: Number of equal things.
    :return: The item.
    """
    item = make_inventory_item(
        db,
        group,
        name,
        area="uniform",
        quantity=quantity,
        details={"size": size} if size else None,
    )
    if category is not None:
        item.category_id = category.id
        db.commit()
        db.refresh(item)
    return item


def category(db: Session, group: Group, name: str, area: str = "uniform") -> InventoryCategory:
    """Creates a category of an area.

    :param db: Database session, committed at the end.
    :param group: The group.
    :param name: Name of the category.
    :param area: Key of the area.
    :return: The category.
    """
    created = create_category(db, group, area, name)
    db.commit()
    return created


def repair(db: Session, item: InventoryItem) -> None:
    """Opens a repair for an item.

    :param db: Database session, committed at the end.
    :param item: The item.
    """
    create_record(
        db,
        item,
        MaintenanceValues(
            kind=MaintenanceKind.REPAIR,
            status=MaintenanceStatus.OPEN,
            description="Naht gerissen",
        ),
    )
    db.commit()


# --- parsing and checking -----------------------------------------------------------------------


def test_has_sizes_is_true_only_for_uniforms() -> None:
    """Only the area with the extra field ``size`` has sizes."""
    assert has_sizes("uniform")
    assert not has_sizes("instrument")
    assert not has_sizes("unknown")


def test_parse_options_splits_at_commas_semicolons_and_lines() -> None:
    """Commas, semicolons and line breaks separate sizes; spaces and empty parts are dropped."""
    assert parse_options("44, 46;48\n50 ,, \n  52  ") == ["44", "46", "48", "50", "52"]
    assert parse_options("  ") == []


def test_check_options_trims_and_drops_duplicates_keeping_the_first() -> None:
    """A repeated size, whatever the case, keeps its first place and spelling."""
    assert check_options("uniform", [" S ", "m", "s", "M", "", "L"]) == ["S", "m", "L"]


def test_check_options_refuses_a_too_long_size() -> None:
    """A size longer than the extra field allows raises an error at ``size_options``."""
    with pytest.raises(InventoryError) as error:
        check_options("uniform", ["x" * 21])

    assert error.value.field == "size_options"
    assert check_options("uniform", ["x" * 20]) == ["x" * 20]


def test_check_options_refuses_more_than_sixty_sizes() -> None:
    """Sixty sizes are fine, sixty-one raise an error at ``size_options``."""
    assert len(check_options("uniform", [str(n) for n in range(60)])) == 60
    with pytest.raises(InventoryError) as error:
        check_options("uniform", [str(n) for n in range(61)])

    assert error.value.field == "size_options"


def test_check_label_trims_and_refuses_more_than_fifty_characters() -> None:
    """The label is trimmed, empty becomes ``None``, 51 characters raise an error."""
    assert check_label("  Kopfumfang ") == "Kopfumfang"
    assert check_label("   ") is None
    assert check_label(None) is None
    assert check_label("k" * 50) == "k" * 50
    with pytest.raises(InventoryError) as error:
        check_label("k" * 51)

    assert error.value.field == "size_label"


def test_set_sizes_stores_label_and_options(db_session: Session, group: Group) -> None:
    """On a uniform category the label and the cleaned sizes are stored."""
    jackets = category(db_session, group, "Jacken")

    set_sizes(jackets, " Konfektionsgröße ", [" 48 ", "50", "48"])
    db_session.commit()
    db_session.refresh(jackets)

    assert jackets.size_label == "Konfektionsgröße"
    assert jackets.size_options == ["48", "50"]


def test_set_sizes_on_an_instrument_category_raises_with_a_label_or_sizes(
    db_session: Session, group: Group
) -> None:
    """An area without sizes refuses a label and sizes, each on its own."""
    brass = category(db_session, group, "Blech", area="instrument")

    with pytest.raises(InventoryError):
        set_sizes(brass, "Größe", [])
    with pytest.raises(InventoryError):
        set_sizes(brass, None, ["M"])

    assert brass.size_label is None
    assert not brass.size_options


def test_set_sizes_on_an_instrument_category_does_nothing_when_empty(
    db_session: Session, group: Group
) -> None:
    """Empty label and sizes leave a category of an area without sizes untouched."""
    brass = category(db_session, group, "Blech", area="instrument")

    result = set_sizes(brass, "  ", [" ", ""])

    assert result is brass
    assert brass.size_label is None
    assert not brass.size_options


# --- order ------------------------------------------------------------------------------------


def test_natural_key_compares_numbers_as_numbers() -> None:
    """ "9" comes before "10", and letters sort case-insensitively after the digits rule."""
    assert sorted(["10", "9", "102", "48"], key=natural_key) == ["9", "10", "48", "102"]
    assert sorted(["xl", "M", "S"], key=natural_key) == ["M", "S", "xl"]


def test_size_order_puts_listed_sizes_first_others_natural_and_none_last() -> None:
    """Listed sizes keep the list order, unlisted ones follow naturally, ``None`` is last."""
    key = size_order(["L", "S", "M"])

    ordered = sorted(["10", None, "M", "9", "s", "L", "XXL"], key=key)

    assert ordered == ["L", "s", "M", "9", "10", "XXL", None]


# --- size_overview and free_parts -------------------------------------------------------------


def test_overview_groups_by_category_name_and_puts_no_category_last(
    db_session: Session, group: Group
) -> None:
    """Categories are sorted by name, items without category form the last group."""
    trousers = category(db_session, group, "Hosen")
    jackets = category(db_session, group, "Jacken")
    uniform(db_session, group, "Hose", "50", category=trousers)
    uniform(db_session, group, "Jacke", "50", category=jackets)
    uniform(db_session, group, "Krawatte", None)

    overview = size_overview(db_session, group, "uniform")

    assert [g.name for g in overview] == ["Hosen", "Jacken", None]
    assert overview[2].category_id is None
    assert all(not g.shared for g in overview)


def test_overview_orders_rows_by_name_then_by_listed_size(
    db_session: Session, group: Group
) -> None:
    """Rows are sorted by name; the sizes of a part follow the order of the category."""
    jackets = category(db_session, group, "Jacken")
    set_sizes(jackets, "Konfektionsgröße", ["52", "48", "50"])
    db_session.commit()
    uniform(db_session, group, "Jacke", "50", category=jackets)
    uniform(db_session, group, "Jacke", "54", category=jackets)
    uniform(db_session, group, "Jacke", "48", category=jackets)
    uniform(db_session, group, "Jacke", "52", category=jackets)
    uniform(db_session, group, "Anorak", "50", category=jackets)

    rows = size_overview(db_session, group, "uniform")[0].rows

    assert [(r.name, r.size) for r in rows] == [
        ("Anorak", "50"),
        ("Jacke", "52"),
        ("Jacke", "48"),
        ("Jacke", "50"),
        ("Jacke", "54"),
    ]
    assert size_overview(db_session, group, "uniform")[0].size_label == "Konfektionsgröße"


def test_overview_counts_stock_issued_and_repair_items_and_ignores_retired_ones(
    db_session: Session, group: Group
) -> None:
    """Totals use the quantity; issued and repaired items are not free; retired ones vanish."""
    jackets = category(db_session, group, "Jacken")
    uniform(db_session, group, "Jacke", "50", category=jackets, quantity=5)
    loaned = uniform(db_session, group, "Jacke", "50", category=jackets)
    repaired = uniform(db_session, group, "Jacke", "50", category=jackets)
    gone = uniform(db_session, group, "Jacke", "50", category=jackets)
    put_loan(db_session, group, loaned)
    repair(db_session, repaired)
    retire_item(db_session, gone, today(), "ausgesondert")
    db_session.commit()

    (row,) = size_overview(db_session, group, "uniform")[0].rows

    assert (row.total, row.free, row.issued, row.in_repair) == (7, 5, 1, 1)
    assert size_overview(db_session, group, "uniform")[0].total == 7
    assert size_overview(db_session, group, "uniform")[0].free == 5


def test_overview_counts_an_item_with_a_returned_loan_as_free(
    db_session: Session, group: Group
) -> None:
    """A closed loan does not keep an item from being free."""
    item = uniform(db_session, group, "Jacke", "50")
    put_loan(db_session, group, item, returned_on=today())

    (row,) = size_overview(db_session, group, "uniform")[0].rows

    assert (row.total, row.free, row.issued) == (1, 1, 0)


def test_overview_merges_names_that_differ_only_in_case_and_spaces(
    db_session: Session, group: Group
) -> None:
    """The same name in another case or with extra spaces is one row, the first spelling shows."""
    uniform(db_session, group, "Uniformjacke", "50")
    uniform(db_session, group, "uniformjacke ", "50")
    uniform(db_session, group, "Uniformjacke", " 50")

    rows = size_overview(db_session, group, "uniform")[0].rows

    assert len(rows) == 1
    assert rows[0].name == "Uniformjacke"
    assert rows[0].total == 3


def test_overview_keeps_items_without_size_in_their_own_row_last(
    db_session: Session, group: Group
) -> None:
    """Items without a size make a row with ``size`` ``None`` after the sized ones."""
    uniform(db_session, group, "Hut", None)
    uniform(db_session, group, "Hut", "58")

    rows = size_overview(db_session, group, "uniform")[0].rows

    assert [r.size for r in rows] == ["58", None]


def test_overview_shows_a_shared_item_of_another_group_with_a_shared_category(
    db_session: Session, group: Group, youth: Group
) -> None:
    """Items shared by another group of the account appear in a category marked ``shared``."""
    own = category(db_session, group, "Jacken")
    foreign = category(db_session, youth, "Jugendjacken")
    uniform(db_session, group, "Jacke", "50", category=own)
    uniform(db_session, youth, "Jacke", "40", category=foreign)
    set_grant(db_session, youth, group.id, ShareLevel.READ)
    db_session.commit()

    overview = size_overview(db_session, group, "uniform")

    assert [(g.name, g.shared) for g in overview] == [("Jacken", False), ("Jugendjacken", True)]
    assert [(r.size, r.total) for r in overview[1].rows] == [("40", 1)]
    # The group that owns the item does not see the other group's items
    assert [g.name for g in size_overview(db_session, youth, "uniform")] == ["Jugendjacken"]


def test_free_parts_counts_own_items_only_or_all_the_group_could_issue(
    db_session: Session, group: Group, youth: Group
) -> None:
    """``shared=False`` counts own free pieces, ``shared=None`` adds shared ones at issue level."""
    uniform(db_session, group, "Jacke", "50", quantity=3)
    loaned = uniform(db_session, group, "Hose", "50")
    put_loan(db_session, group, loaned)
    uniform(db_session, youth, "Jacke", "40", quantity=4)
    make_inventory_item(db_session, group, "Tuba")
    set_grant(db_session, youth, group.id, ShareLevel.ISSUE)
    db_session.commit()

    assert free_parts(db_session, group) == 3
    assert free_parts(db_session, group, shared=None) == 7


def test_items_shared_at_read_level_count_in_total_but_not_as_free(
    db_session: Session, group: Group, youth: Group
) -> None:
    """A group that may only read a shared item cannot issue it, so it is not free for it."""
    foreign = category(db_session, youth, "Jugendjacken")
    uniform(db_session, youth, "Jacke", "40", quantity=4, category=foreign)
    set_grant(db_session, youth, group.id, ShareLevel.READ)
    db_session.commit()

    (shared,) = size_overview(db_session, group, "uniform")
    assert shared.shared
    assert (shared.total, shared.free) == (4, 0)
    assert free_parts(db_session, group, shared=None) == 0


# --- filter and values ------------------------------------------------------------------------


def test_size_filter_matches_ignoring_case_and_spaces(db_session: Session, group: Group) -> None:
    """``ItemFilters(size=...)`` finds items of that size whatever the case or spaces."""
    uniform(db_session, group, "Jacke", " xl ")
    uniform(db_session, group, "Weste", "XL")
    uniform(db_session, group, "Hose", "52")
    uniform(db_session, group, "Hut", "52 ")
    uniform(db_session, group, "Krawatte", None)

    found, total = search_items(db_session, group, "uniform", ItemFilters(size="XL "))
    found52, total52 = search_items(db_session, group, "uniform", ItemFilters(size="52"))

    assert sorted(v.item.name for v in found) == ["Jacke", "Weste"]
    assert total == 2
    assert sorted(v.item.name for v in found52) == ["Hose", "Hut"]
    assert total52 == 2


def test_name_filter_matches_exactly_ignoring_case_and_runs_of_spaces(
    db_session: Session, group: Group
) -> None:
    """``ItemFilters(name=...)`` finds the exact name whatever case and spaces, not a longer one."""
    uniform(db_session, group, "Uniformjacke", "52")
    uniform(db_session, group, " UNIFORMJACKE ", "50")
    uniform(db_session, group, "  uniform   JACKE ", "48")
    uniform(db_session, group, "Uniformjacke Kinder", "52")
    uniform(db_session, group, "Uniformweste", "52")

    plain, total = search_items(db_session, group, "uniform", ItemFilters(name="uniformjacke"))
    spaced, _ = search_items(db_session, group, "uniform", ItemFilters(name="Uniform  Jacke"))
    kids, _ = search_items(db_session, group, "uniform", ItemFilters(name=" UNIFORMJACKE  kinder"))

    assert sorted(v.item.name.strip() for v in plain) == ["UNIFORMJACKE", "Uniformjacke"]
    assert total == 2
    assert [v.item.name.strip() for v in spaced] == ["uniform   JACKE"]
    assert [v.item.name for v in kids] == ["Uniformjacke Kinder"]


def test_name_filter_is_exact_while_q_is_a_substring_search(
    db_session: Session, group: Group
) -> None:
    """Unlike ``name``, the free search ``q`` finds "Uniformjacke Kinder" for "Uniformjacke"."""
    uniform(db_session, group, "Uniformjacke", "52")
    uniform(db_session, group, "Uniformjacke Kinder", "52")

    by_q, _ = search_items(db_session, group, "uniform", ItemFilters(query="Uniformjacke"))
    by_name, _ = search_items(db_session, group, "uniform", ItemFilters(name="Uniformjacke"))

    assert len(by_q) == 2
    assert [v.item.name for v in by_name] == ["Uniformjacke"]


def test_size_group_parts_joins_rows_whose_names_differ_only_in_case_and_spaces(
    db_session: Session, group: Group
) -> None:
    """``SizeGroup.parts`` gives one part per name, with the rows of its sizes together."""
    uniform(db_session, group, "Uniformjacke", "50")
    uniform(db_session, group, "uniform  jacke", "52")
    uniform(db_session, group, "Uniform Jacke", "48")
    uniform(db_session, group, "Uniformweste", "50")

    parts = size_overview(db_session, group, "uniform")[0].parts

    assert [sorted(row.size or "" for row in part) for part in parts] == [
        ["48", "52"],
        ["50"],
        ["50"],
    ]


def test_size_values_lists_each_size_once_ignoring_case(db_session: Session, group: Group) -> None:
    """Distinct sizes of the area, case-insensitive, retired items included, none for empty."""
    uniform(db_session, group, "Jacke", "XL")
    uniform(db_session, group, "Weste", "xl")
    old = uniform(db_session, group, "Hose", "52")
    uniform(db_session, group, "Krawatte", None)
    retire_item(db_session, old, today(), None)
    db_session.commit()

    values = size_values(db_session, group, "uniform")

    assert sorted(v.lower() for v in values) == ["52", "xl"]


def test_stat_snapshot_contains_free_uniform_parts_of_the_group_only(
    db_session: Session, group: Group, youth: Group
) -> None:
    """The statistics figure counts own free pieces and leaves shared items out."""
    uniform(db_session, group, "Jacke", "50", quantity=2)
    put_loan(db_session, group, uniform(db_session, group, "Hose", "50"))
    uniform(db_session, youth, "Jacke", "40", quantity=9)
    set_grant(db_session, youth, group.id, ShareLevel.READ)
    db_session.commit()

    assert stat_snapshot(db_session, group)["inventar.sizes_free"] == 2


# --- free_parts with preloaded items (#376) ---------------------------------------------------


@pytest.mark.parametrize(("shared", "expected"), [(False, 3), (None, 7)])
def test_free_parts_with_preloaded_items_equals_loading_them_itself(
    db_session: Session, group: Group, youth: Group, shared: bool | None, expected: int
) -> None:
    """Passing ``visible_items`` (retired ones included) gives the same count as without."""
    uniform(db_session, group, "Jacke", "50", quantity=3)
    put_loan(db_session, group, uniform(db_session, group, "Hose", "50"))
    repair(db_session, uniform(db_session, group, "Weste", "50"))
    retire_item(db_session, uniform(db_session, group, "Alte Jacke", "50"), today(), None)
    uniform(db_session, youth, "Jacke", "40", quantity=4)
    make_inventory_item(db_session, group, "Tuba")
    set_grant(db_session, youth, group.id, ShareLevel.ISSUE)
    db_session.commit()
    everything = visible_items(db_session, group, include_retired=True)

    assert free_parts(db_session, group, shared=shared) == expected
    assert free_parts(db_session, group, shared=shared, items=everything) == expected


def test_free_parts_with_preloaded_items_sends_only_two_queries(
    db_session: Session, group: Group
) -> None:
    """With items handed in, one query asks for loans and one for repairs."""
    uniform(db_session, group, "Jacke", "50")
    uniform(db_session, group, "Hose", "52")
    everything = visible_items(db_session, group, include_retired=True)

    with count_queries(db_session.get_bind()) as statements:
        assert free_parts(db_session, group, shared=None, items=everything) == 2

    assert len(statements) <= 2
