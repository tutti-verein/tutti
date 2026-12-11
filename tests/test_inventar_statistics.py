# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the statistics of the module Inventar (#207).

Covers the stock figures of a group (``stock_figures`` and their place in ``stat_snapshot``), the
counting figures for items taken in and retired (``service.ADDED_METRIC``/``RETIRED_METRIC``,
not counted for imports), the announcement of all figures (``STAT_FIGURES``, German labels) and
the statistics page and the account overview that show them. Groups and items are invented
(Beispielstadt, Musterhausen).
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_inventory_item, make_user
from tests.helpers import log_in
from tests.test_account_inventory import build_world, new_groups
from tests.test_accounts import exported_archive
from tests.test_inventar_attachments import DOCUMENT, PHOTO, image_bytes, pdf_bytes
from tests.test_inventar_counts import finished_count
from tests.test_inventar_import import HEAD, run, write
from tests.test_inventar_loans import put_loan
from tutti.config import Settings
from tutti.groups.account_import import import_archive
from tutti.groups.accounts import create_account
from tutti.models import (
    Group,
    InventoryItem,
    MaintenanceKind,
    MaintenanceStatus,
    Role,
    ShareLevel,
    UsageDaily,
)
from tutti.modules.inventar import attachments as att
from tutti.modules.inventar.counts import retire_missing
from tutti.modules.inventar.maintenance import MaintenanceValues, create_record
from tutti.modules.inventar.service import (
    ADDED_METRIC,
    RETIRED_METRIC,
    ItemValues,
    create_item,
    ensure_default_categories,
    restore_item,
    retire_item,
)
from tutti.modules.inventar.sharing import set_grant
from tutti.modules.inventar.stats import STAT_FIGURES, stat_snapshot, stock_figures
from tutti.modules.inventar.types import ITEM_TYPES
from tutti.purchase import PurchaseValues
from tutti.seed import seed_inventory
from tutti.stats.daily import snapshot_all, today
from tutti.stats.labels import label_for
from tutti.stats.read import group_stats, overview

LIST = "/g/stadt/inventory/instruments"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``stadt`` in an account of its own with the inventory switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    account = create_account(db_session, "Konto Beispielstadt", [make_user(db_session)])
    db_session.commit()
    created = make_group(db_session, "stadt", "Stadtkapelle Beispielstadt", account=account)
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    ensure_default_categories(db_session, created)
    db_session.commit()
    return created


@pytest.fixture
def youth(db_session: Session, group: Group) -> Group:
    """Creates a second group of the same account with the inventory switched on.

    :param db_session: Database session of the test.
    :param group: The first group, which fixes the account.
    :return: The group ``jugend``.
    """
    created = make_group(db_session, "jugend", "Jugendkapelle Musterhausen", account=group.account)
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


def priced(
    db: Session,
    group: Group,
    name: str,
    cost: str | None,
    *,
    area: str = "instrument",
    replacement: str | None = None,
    quantity: int = 1,
) -> InventoryItem:
    """Creates an item with a purchase price and a replacement value.

    :param db: Database session, committed at the end.
    :param group: Primary group.
    :param name: Name of the item.
    :param cost: Purchase cost in euros, or none.
    :param area: Key of the area.
    :param replacement: Replacement value in euros, or none.
    :param quantity: Quantity of the entry.
    :return: The item.
    """
    item = create_item(
        db,
        group,
        area,
        ItemValues(
            name=name,
            quantity=quantity,
            replacement_value=Decimal(replacement) if replacement else None,
            purchase=PurchaseValues(purchase_cost=Decimal(cost) if cost else None),
        ),
    )
    db.commit()
    return item


def repair(db: Session, item: InventoryItem, status: MaintenanceStatus) -> None:
    """Adds a repair record to an item.

    :param db: Database session, committed at the end.
    :param item: The item.
    :param status: Status of the record.
    """
    done = today() if status is MaintenanceStatus.DONE else None
    create_record(
        db,
        item,
        MaintenanceValues(
            kind=MaintenanceKind.REPAIR, status=status, description="Ventil klemmt", done_on=done
        ),
    )
    db.commit()


def counted(db: Session, group: Group, metric: str) -> int:
    """Sums the counted values of a figure of a group over all days.

    :param db: Database session.
    :param group: The group.
    :param metric: Name of the counting figure.
    :return: The sum, 0 without any entry.
    """
    return int(
        db.scalar(
            select(func.coalesce(func.sum(UsageDaily.value), 0)).where(
                UsageDaily.group_id == group.id, UsageDaily.metric == metric
            )
        )
        or 0
    )


# --- stock figures ----------------------------------------------------------------------------


def test_total_counts_own_items_in_use_and_an_entry_with_a_quantity_once(
    db_session: Session, group: Group
) -> None:
    """Expects items_total to skip retired items and to count 20 chairs as one item."""
    make_inventory_item(db_session, group, "Tuba")
    make_inventory_item(db_session, group, "Stühle", area="event", quantity=20)
    old = make_inventory_item(db_session, group, "Alte Flöte")
    retire_item(db_session, old, date(2026, 11, 1), "verkauft")
    db_session.commit()

    figures = stock_figures(db_session, group)

    assert figures["inventar.items_total"] == 2
    assert figures["inventar.items_retired_total"] == 1


def test_every_area_has_a_figure_even_without_items(db_session: Session, group: Group) -> None:
    """Expects one items_<area> key per area, 0 for empty ones, counting the right area."""
    make_inventory_item(db_session, group, "Tuba")
    make_inventory_item(db_session, group, "Jacke", area="clothing")
    make_inventory_item(db_session, group, "Jacke 2", area="clothing")

    figures = stock_figures(db_session, group)

    for area in ITEM_TYPES:
        assert f"inventar.items_{area.key}" in figures
    assert figures["inventar.items_instrument"] == 1
    assert figures["inventar.items_clothing"] == 2
    assert figures["inventar.items_technology"] == 0


def test_issued_and_in_repair_items_are_counted_and_available_is_the_rest(
    db_session: Session, group: Group
) -> None:
    """Expects an item that is issued and in repair to be subtracted only once."""
    make_inventory_item(db_session, group, "Frei")
    issued = make_inventory_item(db_session, group, "Ausgegeben")
    broken = make_inventory_item(db_session, group, "Defekt")
    both = make_inventory_item(db_session, group, "Beides")
    put_loan(db_session, group, issued)
    put_loan(db_session, group, both)
    repair(db_session, broken, MaintenanceStatus.OPEN)
    repair(db_session, both, MaintenanceStatus.OPEN)

    figures = stock_figures(db_session, group)

    assert figures["inventar.items_total"] == 4
    assert figures["inventar.items_issued"] == 2
    assert "inventar.items_in_repair" not in figures
    assert stat_snapshot(db_session, group)["inventar.repairs_open"] == 2
    assert figures["inventar.items_available"] == 1


def test_returned_loan_and_finished_repair_do_not_count(db_session: Session, group: Group) -> None:
    """Expects only open loans and open repairs to take an item out of the available ones."""
    back = make_inventory_item(db_session, group, "Zurück")
    fixed = make_inventory_item(db_session, group, "Repariert")
    put_loan(db_session, group, back, returned_on=today() - timedelta(days=1))
    repair(db_session, fixed, MaintenanceStatus.DONE)

    figures = stock_figures(db_session, group)

    assert figures["inventar.items_issued"] == 0
    assert stat_snapshot(db_session, group)["inventar.repairs_open"] == 0
    assert figures["inventar.items_available"] == 2


def test_shared_items_count_only_as_shared_and_not_in_total_or_values(
    db_session: Session, group: Group, youth: Group
) -> None:
    """Expects an item of another group to stay out of items_total and the values."""
    priced(db_session, group, "Eigene Tuba", "1000")
    shared = priced(db_session, youth, "Fremdes Horn", "700", replacement="900")
    assert shared.group_id == youth.id
    set_grant(db_session, youth, group.id, ShareLevel.READ)
    db_session.commit()

    figures = stock_figures(db_session, group)

    assert figures["inventar.items_shared"] == 1
    assert figures["inventar.items_total"] == 1
    assert figures["inventar.items_instrument"] == 1
    assert figures["inventar.value_purchase"] == 1000
    assert figures["inventar.value_replacement"] == 0
    # The primary group counts it in its own books
    assert stock_figures(db_session, youth)["inventar.items_total"] == 1
    assert stock_figures(db_session, youth)["inventar.items_shared"] == 0


def add_photo(db: Session, settings: Settings, item: InventoryItem, name: str = "a.jpg"):
    """Adds a small photo to an item and commits.

    :param db: Database session, committed at the end.
    :param settings: Settings naming the file store.
    :param item: The item.
    :param name: File name of the upload.
    :return: The attachment.
    """
    attachment = att.add_attachment(db, settings, item, PHOTO, image_bytes(), name)
    db.commit()
    return attachment


def test_items_with_photos_counts_an_item_with_photos_once_and_ignores_the_rest(
    db_session: Session, settings: Settings, group: Group
) -> None:
    """Expects two photos to count the item once, a document only or no attachment not at all."""
    two = make_inventory_item(db_session, group, "Tuba")
    document_only = make_inventory_item(db_session, group, "Horn")
    make_inventory_item(db_session, group, "Posaune")
    add_photo(db_session, settings, two)
    add_photo(db_session, settings, two, "b.jpg")
    att.add_attachment(db_session, settings, document_only, DOCUMENT, pdf_bytes(), "h.pdf")
    db_session.commit()

    figures = stock_figures(db_session, group)

    assert figures["inventar.items_with_photos"] == 1
    assert figures["inventar.items_total"] == 3


def test_items_with_photos_ignores_a_retired_item(
    db_session: Session, settings: Settings, group: Group
) -> None:
    """Expects a retired item with a photo not to count."""
    item = make_inventory_item(db_session, group, "Tuba")
    add_photo(db_session, settings, item)
    assert stock_figures(db_session, group)["inventar.items_with_photos"] == 1

    retire_item(db_session, item, today(), "verkauft")
    db_session.commit()

    assert stock_figures(db_session, group)["inventar.items_with_photos"] == 0


def test_items_with_photos_ignores_a_shared_item_of_another_group(
    db_session: Session, settings: Settings, group: Group, youth: Group
) -> None:
    """Expects a shared item with a photo to count only in its own group."""
    shared = make_inventory_item(db_session, youth, "Fremdes Horn")
    add_photo(db_session, settings, shared)
    set_grant(db_session, youth, group.id, ShareLevel.READ)
    db_session.commit()

    assert stock_figures(db_session, group)["inventar.items_shared"] == 1
    assert stock_figures(db_session, group)["inventar.items_with_photos"] == 0
    assert stock_figures(db_session, youth)["inventar.items_with_photos"] == 1


def test_items_with_photos_follows_deleting_photos(
    db_session: Session, settings: Settings, group: Group
) -> None:
    """Expects the item to count on after the cover is deleted while a photo is left, then not."""
    item = make_inventory_item(db_session, group, "Tuba")
    first = add_photo(db_session, settings, item)
    second = add_photo(db_session, settings, item, "b.jpg")

    att.delete_attachment(db_session, settings, first)
    db_session.commit()
    assert stock_figures(db_session, group)["inventar.items_with_photos"] == 1

    att.delete_attachment(db_session, settings, second)
    db_session.commit()
    assert stock_figures(db_session, group)["inventar.items_with_photos"] == 0


def test_values_are_summed_by_area_in_rounded_whole_euros_without_retired_items(
    db_session: Session, group: Group
) -> None:
    """Expects purchase prices and replacement values rounded, retired items left out."""
    priced(db_session, group, "Tuba", "1200.60", replacement="2000.20")
    priced(db_session, group, "Horn", "300.20", replacement="400.30")
    priced(db_session, group, "Jacke", "80.70", area="clothing")
    priced(db_session, group, "Ohne Preis", None)
    gone = priced(db_session, group, "Verkauft", "5000", replacement="6000")
    retire_item(db_session, gone, today(), "verkauft")
    db_session.commit()

    figures = stock_figures(db_session, group)

    assert figures["inventar.value_instrument"] == 1501
    assert figures["inventar.value_clothing"] == 81
    assert figures["inventar.value_technology"] == 0
    assert figures["inventar.value_purchase"] == 1582
    # 2000.20 + 400.30 = 2400.50, which rounds up on an invoice
    assert figures["inventar.value_replacement"] == 2401


def test_purchase_prices_are_rounded_half_up_to_whole_euros(
    db_session: Session, group: Group
) -> None:
    """Expects 0.50 euro to count as 1 and 2.49 euros as 2, not banker's rounding."""
    priced(db_session, group, "Halber Euro", "0.50", area="clothing")
    priced(db_session, group, "Knapp zwei", "2.49", area="technology")

    figures = stock_figures(db_session, group)

    assert figures["inventar.value_clothing"] == 1
    assert figures["inventar.value_technology"] == 2
    assert figures["inventar.value_purchase"] == 3


def test_the_sum_is_rounded_on_its_own_not_from_the_rounded_areas(
    db_session: Session, group: Group
) -> None:
    """Expects two items of 0.50 euro in one area to give area 1 and total 1 (sum 1.00)."""
    priced(db_session, group, "Erster", "0.50", replacement="0.50")
    priced(db_session, group, "Zweiter", "0.50", replacement="0.49")

    figures = stock_figures(db_session, group)

    assert figures["inventar.value_instrument"] == 1
    assert figures["inventar.value_purchase"] == 1
    assert figures["inventar.value_replacement"] == 1


def test_snapshot_contains_the_stock_figures(db_session: Session, group: Group) -> None:
    """Expects stat_snapshot to carry the same values as stock_figures."""
    priced(db_session, group, "Tuba", "1200")
    put_loan(db_session, group, make_inventory_item(db_session, group, "Horn"))

    snapshot = stat_snapshot(db_session, group)
    stock = stock_figures(db_session, group)

    assert stock.items() <= snapshot.items()
    assert snapshot["inventar.items_total"] == 2
    assert snapshot["inventar.value_purchase"] == 1200


def test_an_empty_group_has_all_figures_at_zero(db_session: Session, group: Group) -> None:
    """Expects every stock figure to be present and 0 for a group without items."""
    figures = stock_figures(db_session, group)

    assert figures and set(figures.values()) == {0}


# --- counting figures -------------------------------------------------------------------------


def test_create_item_counts_one_added_item_unless_not_counted(
    db_session: Session, group: Group
) -> None:
    """Expects create_item to bump the added figure, and counted=False to leave it."""
    create_item(db_session, group, "instrument", ItemValues(name="Tuba"))
    create_item(db_session, group, "instrument", ItemValues(name="Horn"), counted=False)

    assert counted(db_session, group, ADDED_METRIC) == 1


def test_retire_item_counts_one_retirement_unless_not_counted(
    db_session: Session, group: Group
) -> None:
    """Expects retire_item to bump the retired figure, and counted=False to leave it."""
    first = make_inventory_item(db_session, group, "Tuba")
    second = make_inventory_item(db_session, group, "Horn")

    retire_item(db_session, first, today(), "verkauft")
    retire_item(db_session, second, today(), "Import", counted=False)

    assert counted(db_session, group, RETIRED_METRIC) == 1


def test_restoring_an_item_takes_nothing_off_the_count(db_session: Session, group: Group) -> None:
    """Expects the retirement to stay counted after the item is taken back."""
    item = make_inventory_item(db_session, group, "Tuba")
    retire_item(db_session, item, today(), "irrtümlich")

    restore_item(db_session, item)

    assert item.retired_on is None
    assert counted(db_session, group, RETIRED_METRIC) == 1


def test_excel_import_counts_neither_additions_nor_retirements(
    db_session: Session, group: Group
) -> None:
    """Expects imported items, also imported as retired, not to show in the counters."""
    sheets = {
        "Gesamtinventar": [
            [*HEAD, "Zustand"],
            ["IN-0001", "Instrumente", "", "Pauke", ""],
            ["IN-0002", "Instrumente", "", "Becken", "Ausgemustert"],
        ]
    }

    outcome = write(db_session, group, run(db_session, group, sheets))

    assert outcome.retired == 1
    assert len(db_session.scalars(select(InventoryItem)).all()) == 2
    assert counted(db_session, group, ADDED_METRIC) == 0
    assert counted(db_session, group, RETIRED_METRIC) == 0


def test_creating_an_item_on_the_web_counts_one_addition(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Expects the POST of the form to bump the added figure once."""
    user = make_user(db_session, "Iris")
    add_member(db_session, group, user, Role.EDITOR)
    log_in(client, user, settings)

    response = client.post(
        LIST, data={"name": "Tenorhorn", "number": "", "quantity": "1", "category_id": ""}
    )

    assert response.status_code in (200, 303)
    assert db_session.scalars(select(InventoryItem)).one().name == "Tenorhorn"
    assert counted(db_session, group, ADDED_METRIC) == 1


def test_a_web_form_refused_before_saving_counts_nothing(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Expects a form refused with 400 (before create_item runs) not to bump the added figure."""
    user = make_user(db_session, "Iris")
    add_member(db_session, group, user, Role.EDITOR)
    log_in(client, user, settings)

    response = client.post(
        LIST, data={"name": "Tenorhorn", "number": "", "quantity": "viele", "category_id": ""}
    )

    assert response.status_code == 400
    assert counted(db_session, group, ADDED_METRIC) == 0


def test_a_rolled_back_savepoint_takes_the_added_count_with_it(
    db_session: Session, group: Group
) -> None:
    """Expects the count of create_item to vanish when the savepoint around it is rolled back."""
    savepoint = db_session.begin_nested()
    create_item(db_session, group, "instrument", ItemValues(name="Tuba"))
    assert counted(db_session, group, ADDED_METRIC) == 1

    savepoint.rollback()

    assert counted(db_session, group, ADDED_METRIC) == 0
    assert db_session.scalars(select(InventoryItem)).all() == []


def test_a_rolled_back_savepoint_takes_the_retired_count_with_it(
    db_session: Session, group: Group
) -> None:
    """Expects the count of retire_item to vanish when its savepoint is rolled back."""
    item = make_inventory_item(db_session, group, "Tuba")
    db_session.commit()
    savepoint = db_session.begin_nested()
    retire_item(db_session, item, today(), "verkauft")
    assert counted(db_session, group, RETIRED_METRIC) == 1

    savepoint.rollback()

    assert counted(db_session, group, RETIRED_METRIC) == 0


def test_account_import_counts_no_additions_and_no_retirements(
    db_session: Session, settings: Settings
) -> None:
    """Expects items taken over by an account import, one of them retired, not to be counted."""
    world = build_world(db_session)
    assert counted(db_session, world.a, ADDED_METRIC) > 0
    assert counted(db_session, world.a, RETIRED_METRIC) == 1
    archive = exported_archive(db_session, settings, world.account)

    new_account, _ = import_archive(db_session, settings, archive, [make_user(db_session)])
    db_session.commit()

    new_a = new_groups(db_session, new_account)["Stadtkapelle Beispielstadt"]
    imported = db_session.scalars(select(InventoryItem).where(InventoryItem.group_id == new_a.id))
    assert len(imported.all()) == len(world.items)
    assert counted(db_session, new_a, ADDED_METRIC) == 0
    assert counted(db_session, new_a, RETIRED_METRIC) == 0


def test_seeding_the_demo_inventory_counts_nothing(db_session: Session, group: Group) -> None:
    """Expects seed_inventory to create items without touching the counters."""
    seed_inventory(db_session, group)

    assert len(db_session.scalars(select(InventoryItem)).all()) > 0
    assert counted(db_session, group, ADDED_METRIC) == 0
    assert counted(db_session, group, RETIRED_METRIC) == 0


def test_stocktaking_counts_the_items_it_retires(db_session: Session, group: Group) -> None:
    """Expects retire_missing to bump the retired figure once per missing item."""
    make_inventory_item(db_session, group, "Tuba", number="I-1")
    make_inventory_item(db_session, group, "Horn", number="I-2")
    count = finished_count(db_session, group, **{"I-1": 0, "I-2": 1})

    retired, _ = retire_missing(db_session, count)

    assert len(retired) == 1
    assert counted(db_session, group, RETIRED_METRIC) == 1


# --- announced figures ------------------------------------------------------------------------


def test_stat_figures_announce_every_stock_figure_and_both_counters(
    db_session: Session, group: Group
) -> None:
    """Expects all keys of stock_figures in STAT_FIGURES, the two counters as additive."""
    announced = {figure.key: figure for figure in STAT_FIGURES}

    assert set(stock_figures(db_session, group)) <= set(announced)
    assert announced[ADDED_METRIC].additive and announced[RETIRED_METRIC].additive
    assert not announced["inventar.items_total"].additive
    assert ADDED_METRIC == "inventar.items_added" and RETIRED_METRIC == "inventar.items_retired"


def test_every_announced_figure_has_a_german_label(db_session: Session, group: Group) -> None:
    """Expects label_for to name each figure as 'Inventar: <text>', never the raw key."""
    for figure in STAT_FIGURES:
        text = label_for(figure.key)
        assert text == f"Inventar: {figure.label}"
        assert text != figure.key
    assert label_for("inventar.value_purchase") == "Inventar: Anschaffungspreise (Euro)"


# --- pages ------------------------------------------------------------------------------------


def test_statistics_page_shows_the_inventory_section_after_the_night(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Expects the page of the group to show the section Inventar with the stored values."""
    priced(db_session, group, "Tuba", "1200")
    snapshot_all(db_session)
    user = make_user(db_session, "Iris")
    add_member(db_session, group, user, Role.EDITOR)
    log_in(client, user, settings)

    page = client.get("/g/stadt/admin/stats")

    assert page.status_code == 200
    assert "Inventar" in page.text
    assert "Anschaffungspreise (Euro)" in page.text
    section = next(s for s in group_stats(db_session, group).modules if s.key == "inventar")
    values = {figure.key: figure.value for figure in section.figures}
    assert values["inventar.value_purchase"] == 1200
    assert values["inventar.items_total"] == 1
    # The figures per area are one table, not 30 tiles (#744)
    assert "Je Bereich" in page.text and "Anschaffung (€)" in page.text
    assert "Gegenstände: Instrumente" not in page.text
    assert "Anschaffungspreise: Instrumente" not in page.text


def test_statistics_page_hides_the_section_when_the_module_is_off(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Expects the page to show the section Inventar, then to drop it once the module is off."""
    priced(db_session, group, "Tuba", "1200")
    snapshot_all(db_session)
    user = make_user(db_session, "Iris")
    add_member(db_session, group, user, Role.EDITOR)
    log_in(client, user, settings)
    assert "Anschaffungspreise (Euro)" in client.get("/g/stadt/admin/stats").text

    group.enabled_modules = [key for key in group.enabled_modules if key != "inventar"]
    db_session.commit()
    page = client.get("/g/stadt/admin/stats")

    assert page.status_code == 200
    assert "Anschaffungspreise (Euro)" not in page.text
    assert all(s.key != "inventar" for s in group_stats(db_session, group).modules)


def test_account_overview_sums_the_stock_of_all_groups(
    db_session: Session, group: Group, youth: Group
) -> None:
    """Expects the row of the account to add up values and items of both groups."""
    priced(db_session, group, "Tuba", "1000")
    priced(db_session, youth, "Horn", "500")
    priced(db_session, youth, "Posaune", "250")
    snapshot_all(db_session)

    row = next(r for r in overview(db_session) if r.name == group.account.name)
    section = next(s for s in row.modules if s.key == "inventar")
    values = {figure.key: figure.value for figure in section.figures}

    assert values["inventar.items_total"] == 3
    assert values["inventar.value_purchase"] == 1750
