# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the inventory in the account export and import (#293, export version 3).

Covers the round trip of items, categories, sets, maintenance (with members' damage reports,
#425), counts, grants, loans, history and short links through ``tutti.groups.account_export``
and ``tutti.groups.account_import``, loans of a partner group on a shared item, hostile entries in
the archive, and the import of a version 2 archive that has no inventory.
"""

import json
import zipfile
from datetime import date
from decimal import Decimal
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_inventory_item, make_user
from tests.test_accounts import exported_archive, second_account
from tutti.config import Settings
from tutti.groups.account_import import import_archive
from tutti.links.service import link_for
from tutti.loans.service import record_loan
from tutti.loans.terms import terms_for
from tutti.models import (
    Account,
    Group,
    Instrument,
    InventoryCategory,
    InventoryCount,
    InventoryItem,
    InventoryMaintenance,
    InventoryShare,
    ItemCondition,
    Loan,
    MaintenanceKind,
    MaintenanceStatus,
    ObjectEvent,
    ObjectLink,
    ReportKind,
    ShareLevel,
)
from tutti.modules.inventar import counts, damage, sets, sharing, sizes
from tutti.modules.inventar.maintenance import MaintenanceValues, create_record, reporter_of
from tutti.modules.inventar.service import (
    ITEM_LOAN_KIND,
    ItemValues,
    create_category,
    create_item,
    retire_item,
)
from tutti.purchase import parse_purchase

ITEM_KIND = "inventar.item"


class World:
    """What ``build_world`` created: the account, both groups and the items worth checking.

    :param account: The exported account.
    :param a: Group A, owner of the inventory.
    :param b: Group B, receives the grant.
    :param items: Items of group A by inventory number.
    """

    def __init__(self, account: Account, a: Group, b: Group, items: dict[str, InventoryItem]):
        self.account = account
        self.a = a
        self.b = b
        self.items = items


def build_world(db: Session) -> World:
    """Creates an account with two groups and a full inventory in the first one.

    :param db: Database session of the test.
    :return: The account, the groups and the items of group A by number.
    """
    owner = make_user(db, "Besitzerin")
    account = second_account(db, owner, "Stadtkapelle Beispielstadt")
    a = make_group(db, "stadtkapelle", "Stadtkapelle Beispielstadt", account)
    b = make_group(db, "brassband", "Brassband Musterhausen", account)
    own = create_category(db, a, "technology", "Verstärker", prefix="VS", check_interval_months=12)
    uniform = create_category(db, a, "uniform", "Jacken")
    sizes.set_sizes(uniform, "Konfektionsgröße", ["46", "48", "50"])
    posaune = db.scalars(select(Instrument).where(Instrument.name == "Posaune")).one()
    instrument = create_item(
        db,
        a,
        "instrument",
        ItemValues(
            name="Tenorposaune",
            number="IN-0100",
            manufacturer="Muster & Söhne",
            model="T-1",
            serial_number="SN-4711",
            condition=ItemCondition.GOOD,
            location="Probenraum",
            replacement_value=Decimal("1200.00"),
            details={"tuning": "B"},
            instrument_id=posaune.id,
            purchase=parse_purchase("2020-03-15", "Musikhaus Beispiel", "R-2020-1", "999.90"),
        ),
    )
    case = make_inventory_item(db, a, "Etui", number="IN-0101")
    sets.add_part(db, instrument, case)
    retired = make_inventory_item(db, a, "Alte Trommel", number="IN-0102")
    retire_item(db, retired, date(2024, 5, 1), "verkauft")
    stock = make_inventory_item(db, a, "Notenständer", area="event", number="VA-0001", quantity=40)
    amp = create_item(
        db, a, "technology", ItemValues(name="Mischpult", number="VS-0001", category_id=own.id)
    )
    jacket = create_item(
        db,
        a,
        "uniform",
        ItemValues(name="Jacke", number="UN-0001", category_id=uniform.id, details={"size": "48"}),
    )
    create_record(
        db,
        amp,
        MaintenanceValues(
            kind=MaintenanceKind.REPAIR,
            status=MaintenanceStatus.DONE,
            description="Regler getauscht",
            reported_on=date(2025, 1, 10),
            done_on=date(2025, 1, 20),
            provider="Werkstatt Beispiel",
            cost=Decimal("45.50"),
        ),
    )
    count = counts.start_count(db, a, None, "event", None, "Jahresinventur")
    counts.finish_count(db, count, None)
    sharing.set_grant(db, a, b.id, ShareLevel.ISSUE)
    db.commit()
    return World(
        account,
        a,
        b,
        {item.number: item for item in (instrument, case, retired, stock, amp, jacket)},
    )


def new_groups(db: Session, new_account: Account) -> dict[str, Group]:
    """Finds the groups of an imported account by the name they had.

    :param db: Database session of the test.
    :param new_account: The imported account.
    :return: Groups by name.
    """
    groups = db.scalars(select(Group).where(Group.account_id == new_account.id)).all()
    return {group.name: group for group in groups}


def write_archive(path: Path, version: int, groups: list[dict]) -> Path:
    """Writes a hand-made export without files.

    :param path: Where the ZIP goes.
    :param version: Version number of the export.
    :param groups: The group entries of ``export.json``.
    :return: The path.
    """
    document = {
        "format": "tutti-account-export",
        "version": version,
        "account": {"name": "Handgebaut"},
        "groups": groups,
    }
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("export.json", json.dumps(document))
    return path


def item_entry(number: str, name: str = "Ding", **fields: object) -> dict:
    """Builds an item entry of a hand-made archive.

    :param number: Inventory number; also used as id.
    :param name: Name of the item.
    :param fields: Further fields of the entry.
    :return: The entry.
    """
    return {"id": number, "area": "other", "number": number, "name": name, "quantity": 1, **fields}


def test_inventory_round_trips_through_export_and_import(
    db_session: Session, settings: Settings
) -> None:
    """Items, categories, sets, maintenance, counts, grants, loans, links and history survive."""
    world = build_world(db_session)
    instrument = world.items["IN-0100"]
    code = link_for(db_session, world.a.id, ITEM_KIND, world.items["VS-0001"].id)
    record_loan(
        db_session,
        group_id=world.a.id,
        kind=ITEM_LOAN_KIND,
        object_id=instrument.id,
        recipient="Erika Beispiel",
        membership_id=None,
        issued_on=date(2025, 2, 1),
    )
    db_session.commit()
    old_ids = {number: item.id for number, item in world.items.items()}
    archive = exported_archive(db_session, settings, world.account)
    # Codes are unique on the server; the old account gives its codes up like a move would
    db_session.execute(delete(ObjectLink))
    db_session.flush()

    new_account, notes = import_archive(db_session, settings, archive, [make_user(db_session)])
    db_session.commit()

    groups = new_groups(db_session, new_account)
    new_a, new_b = groups["Stadtkapelle Beispielstadt"], groups["Brassband Musterhausen"]
    items = {
        item.number: item
        for item in db_session.scalars(
            select(InventoryItem).where(InventoryItem.group_id == new_a.id)
        )
    }
    assert notes == []
    assert set(items) == set(old_ids) and all(items[n].id != old_ids[n] for n in items)
    tuba = items["IN-0100"]
    assert (tuba.name, tuba.manufacturer, tuba.model, tuba.serial_number) == (
        "Tenorposaune",
        "Muster & Söhne",
        "T-1",
        "SN-4711",
    )
    assert tuba.instrument_id == instrument.instrument_id
    assert (tuba.purchase_date, tuba.purchase_shop, tuba.invoice_number) == (
        date(2020, 3, 15),
        "Musikhaus Beispiel",
        "R-2020-1",
    )
    assert tuba.purchase_cost == Decimal("999.90")
    assert (tuba.condition, tuba.location, tuba.details) == (
        ItemCondition.GOOD,
        "Probenraum",
        {"tuning": "B"},
    )
    assert items["IN-0101"].parent_id == tuba.id
    assert (items["IN-0102"].retired_on, items["IN-0102"].retired_reason) == (
        date(2024, 5, 1),
        "verkauft",
    )
    assert items["VA-0001"].quantity == 40
    categories = {
        c.name: c
        for c in db_session.scalars(
            select(InventoryCategory).where(InventoryCategory.group_id == new_a.id)
        )
    }
    assert items["VS-0001"].category_id == categories["Verstärker"].id
    assert (
        categories["Verstärker"].number_prefix,
        categories["Verstärker"].check_interval_months,
    ) == (
        "VS",
        12,
    )
    assert items["UN-0001"].category_id == categories["Jacken"].id
    assert categories["Jacken"].size_label == "Konfektionsgröße"
    assert list(categories["Jacken"].size_options) == ["46", "48", "50"]
    assert items["UN-0001"].details == {"size": "48"}
    record = db_session.scalars(
        select(InventoryMaintenance).where(InventoryMaintenance.group_id == new_a.id)
    ).one()
    assert record.item_id == items["VS-0001"].id
    assert (record.status, record.description, record.cost) == (
        MaintenanceStatus.DONE,
        "Regler getauscht",
        Decimal("45.50"),
    )
    count = db_session.scalars(
        select(InventoryCount).where(InventoryCount.group_id == new_a.id)
    ).one()
    assert count.finished_at is not None and count.note == "Jahresinventur"
    assert [entry.item_id for entry in count.entries] == [items["VA-0001"].id]
    share = db_session.scalars(
        select(InventoryShare).where(InventoryShare.group_id == new_a.id)
    ).one()
    assert (share.recipient_group_id, share.level) == (new_b.id, ShareLevel.ISSUE)
    link = db_session.scalars(select(ObjectLink).where(ObjectLink.code == code)).one()
    assert (link.group_id, link.kind, link.object_id) == (new_a.id, ITEM_KIND, items["VS-0001"].id)
    loan = db_session.scalars(select(Loan).where(Loan.group_id == new_a.id)).one()
    assert (loan.object_id, loan.recipient_name, loan.returned_on) == (
        tuba.id,
        "Erika Beispiel",
        None,
    )
    event_objects = set(
        db_session.scalars(
            select(ObjectEvent.object_id).where(
                ObjectEvent.group_id == new_a.id, ObjectEvent.kind == ITEM_KIND
            )
        )
    )
    assert tuba.id in event_objects
    assert event_objects <= {item.id for item in items.values()}
    assert not event_objects & set(old_ids.values())
    with zipfile.ZipFile(archive) as opened:
        csv_text = opened.read("metadata/inventar.csv").decode()
    assert all(number in csv_text for number in old_ids)


def test_loan_of_a_partner_group_on_a_shared_item_arrives_with_the_new_item(
    db_session: Session, settings: Settings
) -> None:
    """A loan made by group B for an item of group A points at the new item after the import."""
    world = build_world(db_session)
    instrument = world.items["IN-0100"]
    record_loan(
        db_session,
        group_id=world.b.id,
        kind=ITEM_LOAN_KIND,
        object_id=instrument.id,
        recipient="Max Muster",
        membership_id=None,
        issued_on=date(2025, 3, 1),
    )
    db_session.commit()
    archive = exported_archive(db_session, settings, world.account)

    new_account, _notes = import_archive(db_session, settings, archive, [make_user(db_session)])
    db_session.commit()

    groups = new_groups(db_session, new_account)
    new_item = db_session.scalars(
        select(InventoryItem).where(
            InventoryItem.group_id == groups["Stadtkapelle Beispielstadt"].id,
            InventoryItem.number == "IN-0100",
        )
    ).one()
    loan = db_session.scalars(
        select(Loan).where(Loan.group_id == groups["Brassband Musterhausen"].id)
    ).one()
    assert (loan.kind, loan.object_id, loan.recipient_name) == (
        ITEM_LOAN_KIND,
        new_item.id,
        "Max Muster",
    )
    assert loan.object_id != instrument.id


def test_import_skips_invalid_items_and_names_them(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """Unknown area, condition "kaputt" and a duplicate number are left out with a note."""
    entries = [
        item_entry("OK-1", "Gut"),
        item_entry("BAD-AREA", "Falscher Bereich", area="spielzeug"),
        item_entry("BAD-COND", "Kaputt", condition="kaputt"),
        item_entry("OK-1", "Doppelt"),
        item_entry("OK-2", "Auch gut"),
    ]
    source = write_archive(
        tmp_path / "v3.zip",
        3,
        [{"slug": "neu", "name": "Neu", "modules": {"inventar": {"items": entries}}}],
    )

    new_account, notes = import_archive(db_session, settings, source, [make_user(db_session)])

    group = db_session.scalars(select(Group).where(Group.account_id == new_account.id)).one()
    numbers = sorted(
        db_session.scalars(select(InventoryItem.number).where(InventoryItem.group_id == group.id))
    )
    assert numbers == ["OK-1", "OK-2"]
    names = dict(
        db_session.execute(
            select(InventoryItem.number, InventoryItem.name).where(
                InventoryItem.group_id == group.id
            )
        ).all()
    )
    assert names["OK-1"] == "Gut"
    text = "\n".join(notes)
    assert "BAD-AREA" in text and "BAD-COND" in text and "OK-1" in text
    assert len(notes) == 3


def test_import_does_not_link_a_set_whose_main_item_is_a_part(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """A chain of two levels is not linked and a note says so; the items themselves arrive."""
    entries = [
        item_entry("S-1", "Hauptteil", parent="S-2"),
        item_entry("S-2", "Mittelteil", parent="S-3"),
        item_entry("S-3", "Spitze"),
    ]
    source = write_archive(
        tmp_path / "chain.zip",
        3,
        [{"slug": "neu", "name": "Neu", "modules": {"inventar": {"items": entries}}}],
    )

    new_account, notes = import_archive(db_session, settings, source, [make_user(db_session)])

    group = db_session.scalars(select(Group).where(Group.account_id == new_account.id)).one()
    items = {
        item.number: item
        for item in db_session.scalars(
            select(InventoryItem).where(InventoryItem.group_id == group.id)
        )
    }
    assert set(items) == {"S-1", "S-2", "S-3"}
    assert items["S-1"].parent_id is None
    assert any("S-1" in note for note in notes)


def test_import_of_version_2_has_no_inventory_and_still_works(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """A version 2 archive without ``modules`` imports; the group has no items."""
    source = write_archive(tmp_path / "v2.zip", 2, [{"slug": "alt", "name": "Alt"}])

    new_account, notes = import_archive(db_session, settings, source, [make_user(db_session)])

    group = db_session.scalars(select(Group).where(Group.account_id == new_account.id)).one()
    assert notes == []
    assert not db_session.scalars(
        select(InventoryItem).where(InventoryItem.group_id == group.id)
    ).all()
    assert not db_session.scalars(
        select(InventoryCategory).where(InventoryCategory.group_id == group.id)
    ).all()


def import_groups(
    db: Session, settings: Settings, tmp_path: Path, groups: list[dict]
) -> tuple[Account, list[str]]:
    """Imports a hand-made archive with the given groups.

    :param db: Database session of the test.
    :param settings: Settings of the test.
    :param tmp_path: Folder for the archive.
    :param groups: The group entries of ``export.json``.
    :return: The new account and the notes of the import.
    """
    source = write_archive(tmp_path / "hostile.zip", 3, groups)
    return import_archive(db, settings, source, [make_user(db)])


def test_item_with_invalid_purchase_data_is_left_out_without_a_trace(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """An item with purchase_cost "abc" is skipped with a note and leaves no row."""
    entries = [
        item_entry("BAD-1", "Kaputt", purchase={"purchase_cost": "abc"}),
        item_entry("OK-1", "Gut", purchase={"purchase_cost": "12.50"}),
    ]

    _account, notes = import_groups(
        db_session,
        settings,
        tmp_path,
        [{"slug": "neu", "name": "Neu", "modules": {"inventar": {"items": entries}}}],
    )

    numbers = set(db_session.scalars(select(InventoryItem.number)))
    assert "BAD-1" not in numbers and "OK-1" in numbers
    assert any("BAD-1" in note for note in notes)


def test_entries_that_are_no_objects_do_not_abort_the_import(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """Non-object items, a text purchase, text count entries and text size options are survived."""
    inventory = {
        "categories": [
            {"id": "c1", "area": "uniform", "name": "Jacken", "size_options": "S"},
            {"id": "c2", "area": "uniform", "name": "Hosen", "size_options": ["M"]},
        ],
        "items": [
            "x",
            3,
            None,
            item_entry("BAD-1", "Kaputt", purchase="kaputt"),
            item_entry("OK-1", "Gut"),
        ],
        "counts": [{"area": "other", "note": "Inventur", "entries": "kaputt"}],
    }

    new_account, notes = import_groups(
        db_session,
        settings,
        tmp_path,
        [{"slug": "neu", "name": "Neu", "modules": {"inventar": inventory}}],
    )

    group = db_session.scalars(select(Group).where(Group.account_id == new_account.id)).one()
    numbers = set(
        db_session.scalars(select(InventoryItem.number).where(InventoryItem.group_id == group.id))
    )
    categories = set(
        db_session.scalars(
            select(InventoryCategory.name).where(InventoryCategory.group_id == group.id)
        )
    )
    assert numbers == {"OK-1"}
    assert "Hosen" in categories and "Jacken" not in categories
    assert any("Jacken" in note for note in notes) and any("BAD-1" in note for note in notes)


def test_category_with_a_huge_or_broken_position_does_not_abort_the_import(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """Positions 10**30 and "x" cost only their category; the import finishes with notes."""
    inventory = {
        "categories": [
            {"id": "c1", "area": "other", "name": "Riesig", "position": 10**30},
            {"id": "c2", "area": "other", "name": "Text", "position": "x"},
            {"id": "c3", "area": "other", "name": "Normal", "position": 2},
        ],
        "items": [item_entry("OK-1", "Gut")],
    }

    new_account, notes = import_groups(
        db_session,
        settings,
        tmp_path,
        [{"slug": "neu", "name": "Neu", "modules": {"inventar": inventory}}],
    )

    group = db_session.scalars(select(Group).where(Group.account_id == new_account.id)).one()
    categories = {
        c.name: c.position
        for c in db_session.scalars(
            select(InventoryCategory).where(InventoryCategory.group_id == group.id)
        )
    }
    assert categories["Normal"] == 2
    assert "Riesig" not in categories and "Text" not in categories
    assert len(notes) == 2
    assert (
        db_session.scalars(select(InventoryItem).where(InventoryItem.group_id == group.id))
        .one()
        .number
        == "OK-1"
    )


def test_grant_to_an_ambiguous_slug_is_skipped_and_named(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """A grant whose recipient slug two groups share creates no share and appears in the notes."""
    inventory = {"shares": [{"id": "s1", "recipient": "gleich", "level": "read"}]}

    _account, notes = import_groups(
        db_session,
        settings,
        tmp_path,
        [
            {
                "slug": "gleich",
                "name": "Stadtkapelle Beispielstadt",
                "modules": {"inventar": inventory},
            },
            {"slug": "gleich", "name": "Brassband Musterhausen"},
        ],
    )

    assert not db_session.scalars(select(InventoryShare)).all()
    assert any("Stadtkapelle Beispielstadt" in note for note in notes)


def test_second_open_loan_of_the_same_item_from_another_group_is_skipped(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """Two groups each lending the item of the first group yield one open loan and a note."""
    loan = {"kind": ITEM_KIND, "object": "i1", "issued_on": "2025-03-01", "returned_on": None}
    owner = {
        "slug": "a",
        "name": "Stadtkapelle Beispielstadt",
        "modules": {"inventar": {"items": [item_entry("OK-1", "Gut", id="i1")]}},
        "loans": [{**loan, "recipient_name": "Erika Beispiel"}],
    }
    partner = {
        "slug": "b",
        "name": "Brassband Musterhausen",
        "loans": [{**loan, "recipient_name": "Max Muster"}],
    }

    _account, notes = import_groups(db_session, settings, tmp_path, [owner, partner])

    loans = db_session.scalars(select(Loan)).all()
    assert [entry.recipient_name for entry in loans] == ["Erika Beispiel"]
    assert any("zweite offene Ausleihe" in note for note in notes)


def test_second_short_link_for_the_same_item_from_another_group_is_skipped(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """Two groups each with a link for the same item and different codes yield one ObjectLink."""
    owner = {
        "slug": "a",
        "name": "Stadtkapelle Beispielstadt",
        "modules": {"inventar": {"items": [item_entry("OK-1", "Gut", id="i1")]}},
        "links": [{"kind": ITEM_KIND, "object": "i1", "code": "AAAAAAAAAA"}],
    }
    partner = {
        "slug": "b",
        "name": "Brassband Musterhausen",
        "links": [{"kind": ITEM_KIND, "object": "i1", "code": "BBBBBBBBBB"}],
    }

    import_groups(db_session, settings, tmp_path, [owner, partner])

    links = db_session.scalars(select(ObjectLink)).all()
    assert [link.code for link in links] == ["AAAAAAAAAA"]


def only_group(db: Session, account: Account) -> Group:
    """Loads the single group of an imported account.

    :param db: Database session of the test.
    :param account: The imported account.
    :return: Its group.
    """
    return db.scalars(select(Group).where(Group.account_id == account.id)).one()


def maintenance_entry(item: object, **fields: object) -> dict:
    """Builds a valid maintenance entry of a hand-made archive.

    :param item: Id of the item in the archive.
    :param fields: Fields that replace the valid defaults, e.g. a broken ``kind``.
    :return: The entry.
    """
    return {
        "item": item,
        "kind": "repair",
        "status": "open",
        "description": "Ventil klemmt",
        "reported_on": "2025-01-10",
        **fields,
    }


def test_broken_maintenance_entries_are_skipped_with_a_note_and_the_item_arrives(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """Wrong types, unknown kind or status skip only their record; item and valid one stay."""
    inventory = {
        "items": [item_entry("OK-1", "Gut", id="i1")],
        "maintenance": [
            maintenance_entry("i1", description="Gut"),
            maintenance_entry("i1", kind="zaubern"),
            maintenance_entry("i1", status="vergessen"),
            maintenance_entry("i1", reported_on=12),
            maintenance_entry("i1", cost="abc"),
            maintenance_entry("i1", description=""),
        ],
    }

    new_account, notes = import_groups(
        db_session,
        settings,
        tmp_path,
        [{"slug": "neu", "name": "Neu", "modules": {"inventar": inventory}}],
    )

    group = only_group(db_session, new_account)
    item = db_session.scalars(select(InventoryItem).where(InventoryItem.group_id == group.id)).one()
    records = db_session.scalars(
        select(InventoryMaintenance).where(InventoryMaintenance.group_id == group.id)
    ).all()
    assert item.number == "OK-1"
    assert [(r.item_id, r.description) for r in records] == [(item.id, "Gut")]
    assert any("5 Wartungseintrag" in note for note in notes)


def test_maintenance_entry_without_a_known_item_is_dropped(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """A record naming no item, or an item that is not in the export, creates no row.

    The note counts them apart from broken records, so nothing gets lost unnoticed.
    """
    inventory = {
        "items": [item_entry("OK-1", "Gut", id="i1")],
        "maintenance": [maintenance_entry(None), maintenance_entry("fremd")],
    }

    new_account, notes = import_groups(
        db_session,
        settings,
        tmp_path,
        [{"slug": "neu", "name": "Neu", "modules": {"inventar": inventory}}],
    )

    group = only_group(db_session, new_account)
    assert not db_session.scalars(
        select(InventoryMaintenance).where(InventoryMaintenance.group_id == group.id)
    ).all()
    assert (
        db_session.scalars(select(InventoryItem).where(InventoryItem.group_id == group.id))
        .one()
        .number
        == "OK-1"
    )
    assert any("2 Wartungseintrag" in note and "ohne übernommenen" in note for note in notes)


def test_broken_count_entries_are_skipped_and_the_rest_of_the_import_goes_through(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """Counts with unknown area, bad date or bad quantity are left out with a note each."""
    line = {"item": "i1", "number": "OK-1", "name": "Gut", "single": True, "expected_quantity": 1}
    inventory = {
        "items": [item_entry("OK-1", "Gut", id="i1")],
        "counts": [
            {"area": "spielzeug", "note": "Falscher Bereich", "entries": [line]},
            {"area": "other", "note": "Falsches Datum", "started_at": "gestern", "entries": []},
            {
                "area": "other",
                "note": "Falsche Menge",
                "entries": [{**line, "expected_quantity": "x"}],
            },
            {
                "area": "other",
                "note": "Falscher Zustand",
                "entries": [{**line, "condition": "kaputt"}],
            },
            {"area": "other", "note": "Gute Inventur", "entries": [line]},
        ],
    }

    new_account, notes = import_groups(
        db_session,
        settings,
        tmp_path,
        [{"slug": "neu", "name": "Neu", "modules": {"inventar": inventory}}],
    )

    group = only_group(db_session, new_account)
    counts_found = db_session.scalars(
        select(InventoryCount).where(InventoryCount.group_id == group.id)
    ).all()
    item = db_session.scalars(select(InventoryItem).where(InventoryItem.group_id == group.id)).one()
    assert [c.note for c in counts_found] == ["Gute Inventur"]
    assert [entry.item_id for entry in counts_found[0].entries] == [item.id]
    assert sum("Inventur" in note and "übersprungen" in note for note in notes) == 4


def test_second_category_with_the_same_name_is_skipped_and_its_items_have_no_category(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """The duplicate category is named in the notes; its items arrive without a category."""
    inventory = {
        "categories": [
            {"id": "c1", "area": "technology", "name": "Verstärker"},
            {"id": "c2", "area": "technology", "name": "verstärker"},
        ],
        "items": [
            item_entry("T-1", "Erstes", area="technology", category="c1"),
            item_entry("T-2", "Zweites", area="technology", category="c2"),
        ],
    }

    new_account, notes = import_groups(
        db_session,
        settings,
        tmp_path,
        [{"slug": "neu", "name": "Neu", "modules": {"inventar": inventory}}],
    )

    group = only_group(db_session, new_account)
    categories = db_session.scalars(
        select(InventoryCategory).where(InventoryCategory.group_id == group.id)
    ).all()
    items = {
        item.number: item
        for item in db_session.scalars(
            select(InventoryItem).where(InventoryItem.group_id == group.id)
        )
    }
    assert [c.name for c in categories] == ["Verstärker"]
    assert items["T-1"].category_id == categories[0].id
    assert set(items) == {"T-1", "T-2"} and items["T-2"].category_id is None
    assert sum("Kategorie" in note and "übersprungen" in note for note in notes) == 1


def test_item_without_id_or_with_an_unknown_category_still_arrives(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """Without an id the item is created but nothing can refer to it; a bad category is dropped."""
    no_id = item_entry("N-1", "Ohne Kennung")
    del no_id["id"]
    inventory = {
        "categories": [{"id": "c1", "area": "other", "name": "Kiste"}],
        "items": [
            no_id,
            item_entry("N-2", "Fremde Kategorie", category="gibt-es-nicht"),
            item_entry("N-3", "Kategorie ohne Wert", category=None),
            item_entry("N-4", "Gute Kategorie", category="c1"),
        ],
        "maintenance": [maintenance_entry(None)],
    }

    new_account, notes = import_groups(
        db_session,
        settings,
        tmp_path,
        [{"slug": "neu", "name": "Neu", "modules": {"inventar": inventory}}],
    )

    group = only_group(db_session, new_account)
    items = {
        item.number: item
        for item in db_session.scalars(
            select(InventoryItem).where(InventoryItem.group_id == group.id)
        )
    }
    category = db_session.scalars(
        select(InventoryCategory).where(InventoryCategory.group_id == group.id)
    ).one()
    assert set(items) == {"N-1", "N-2", "N-3", "N-4"}
    assert [items[n].category_id for n in ("N-1", "N-2", "N-3")] == [None, None, None]
    assert items["N-4"].category_id == category.id
    assert not db_session.scalars(select(InventoryMaintenance)).all()
    # Only the record without an item is reported, the items themselves arrive without a note
    assert notes == ["1 Wartungseintrag/-einträge ohne übernommenen Gegenstand übersprungen."]


def test_object_only_in_the_history_gets_no_loan_and_no_short_link(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """#302: a deleted item known only from the history keeps its events, but no loan or link."""
    group_data = {
        "slug": "neu",
        "name": "Neu",
        "modules": {"inventar": {"items": [item_entry("OK-1", "Gut", id="i1")]}},
        "history": [
            {"kind": ITEM_KIND, "object": "geloescht", "event": "created"},
            {"kind": ITEM_KIND, "object": "i1", "event": "created"},
        ],
        "loans": [
            {"kind": ITEM_KIND, "object": "geloescht", "recipient_name": "Erika Beispiel"},
            {"kind": ITEM_KIND, "object": "i1", "recipient_name": "Max Muster"},
        ],
        "links": [
            {"kind": ITEM_KIND, "object": "geloescht", "code": "GGGGGGGGGG"},
            {"kind": ITEM_KIND, "object": "i1", "code": "HHHHHHHHHH"},
        ],
    }

    new_account, _notes = import_groups(db_session, settings, tmp_path, [group_data])

    group = only_group(db_session, new_account)
    item = db_session.scalars(select(InventoryItem).where(InventoryItem.group_id == group.id)).one()
    event_objects = set(
        db_session.scalars(select(ObjectEvent.object_id).where(ObjectEvent.group_id == group.id))
    )
    loans = db_session.scalars(select(Loan).where(Loan.group_id == group.id)).all()
    links = db_session.scalars(select(ObjectLink).where(ObjectLink.group_id == group.id)).all()
    assert len(event_objects) == 2 and item.id in event_objects
    assert [(loan.object_id, loan.recipient_name) for loan in loans] == [(item.id, "Max Muster")]
    assert [(link.object_id, link.code) for link in links] == [(item.id, "HHHHHHHHHH")]


def test_group_with_an_empty_slug_gets_no_share_grants(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """A grant naming recipient "" creates no share, even when a group has an empty slug."""
    inventory = {
        "shares": [
            {"id": "s1", "recipient": "", "level": "read"},
            {"id": "s2", "recipient": "ok", "level": "read"},
        ]
    }

    new_account, notes = import_groups(
        db_session,
        settings,
        tmp_path,
        [
            {
                "slug": "eigen",
                "name": "Stadtkapelle Beispielstadt",
                "modules": {"inventar": inventory},
            },
            {"slug": "", "name": "Brassband Musterhausen"},
            {"slug": "ok", "name": "Jugendkapelle Musterhausen"},
        ],
    )

    groups = new_groups(db_session, new_account)
    shares = db_session.scalars(select(InventoryShare)).all()
    assert [(s.group_id, s.recipient_group_id) for s in shares] == [
        (groups["Stadtkapelle Beispielstadt"].id, groups["Jugendkapelle Musterhausen"].id)
    ]
    assert sum("Freigabe" in note for note in notes) == 1


def test_damage_report_keeps_kind_and_text_but_not_the_member(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """A member's report arrives as a report of "ein Mitglied", with the member's own text (#425).

    The work the Inventarwart wrote stays the work; an unknown kind in a hand-made archive turns
    the entry into a plain record, a known kind without text takes the work as its text.
    """
    world = build_world(db_session)
    amp = world.items["VS-0001"]
    member = add_member(db_session, world.a, make_user(db_session, "Erika Beispiel"))
    sent = damage.report(db_session, settings, amp, member, ReportKind.LOSS, "Kabel weg")
    sent.record.description = "Kabel nachbestellt"
    db_session.commit()
    archive = exported_archive(db_session, settings, world.account)

    new_account, _notes = import_archive(db_session, settings, archive, [make_user(db_session)])
    db_session.commit()

    new_a = new_groups(db_session, new_account)["Stadtkapelle Beispielstadt"]
    record = db_session.scalars(
        select(InventoryMaintenance).where(
            InventoryMaintenance.group_id == new_a.id,
            InventoryMaintenance.report_kind.is_not(None),
        )
    ).one()
    assert record.report_kind == ReportKind.LOSS
    assert record.report_text == "Kabel weg"
    assert record.description == "Kabel nachbestellt"
    assert record.reported_by_membership_id is None
    reporter = reporter_of(record)
    assert reporter is not None
    assert reporter.text == "ein Mitglied"

    inventory = {
        "items": [item_entry("OK-1", "Gut", id="i1")],
        "maintenance": [
            maintenance_entry("i1", description="Unbekannt", report="theft"),
            maintenance_entry("i1", description="Ohne Text", report="damage"),
        ],
    }
    hand_made, _notes = import_groups(
        db_session,
        settings,
        tmp_path,
        [{"slug": "neu", "name": "Neu", "modules": {"inventar": inventory}}],
    )
    records = {
        r.description: r
        for r in db_session.scalars(
            select(InventoryMaintenance).where(
                InventoryMaintenance.group_id == only_group(db_session, hand_made).id
            )
        )
    }
    assert (records["Unbekannt"].report_kind, records["Unbekannt"].report_text) == (None, None)
    assert records["Ohne Text"].report_kind == ReportKind.DAMAGE
    assert records["Ohne Text"].report_text == "Ohne Text"


def test_export_from_before_office_supplies_lands_in_the_new_area(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """An export with the former area ``sheet_music`` imports into ``office`` like migration 0058.

    Category, item and loan terms take the new key; title and publisher, fields the area no
    longer has, end up as lines in the note (#466).
    """
    category = {"id": "c1", "area": "sheet_music", "name": "Notenmaterial", "number_prefix": "NO"}
    item = item_entry(
        "NO-0001",
        "Marschbuch",
        area="sheet_music",
        category="c1",
        note="Im Schrank",
        details={"kind": "Marschbuch", "title": "Band 1", "publisher": " "},
    )
    group_entry = {
        "slug": "neu",
        "name": "Neu",
        "loan_terms": [{"scope": "inventar.sheet_music", "text": "Pfleglich behandeln."}],
        "modules": {"inventar": {"categories": [category], "items": [item]}},
    }

    account, notes = import_groups(db_session, settings, tmp_path, [group_entry])

    group = db_session.scalars(select(Group).where(Group.account_id == account.id)).one()
    stored = db_session.scalars(
        select(InventoryItem).where(InventoryItem.group_id == group.id)
    ).one()
    assert notes == []
    assert stored.area == "office"
    assert stored.details == {"kind": "Marschbuch"}
    assert stored.note == "Im Schrank\nTitel / Bezeichnung: Band 1"
    assert stored.category is not None and stored.category.area == "office"
    assert terms_for(db_session, group) == {"inventar.office": "Pfleglich behandeln."}


def test_export_counts_and_terms_from_before_office_supplies_are_renamed(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """A stocktaking of the former area lands in ``office``; a second terms text for it is skipped.

    The export holds loan terms under ``inventar.sheet_music`` and ``inventar.office``. The first
    one wins, the second is left out with a note naming the scope (#466).
    """
    group_entry = {
        "slug": "neu",
        "name": "Neu",
        "loan_terms": [
            {"scope": "inventar.sheet_music", "text": "Alter Text."},
            {"scope": "inventar.office", "text": "Neuer Text."},
        ],
        "modules": {
            "inventar": {"counts": [{"area": "sheet_music", "note": "Jahresinventur"}]},
        },
    }

    account, notes = import_groups(db_session, settings, tmp_path, [group_entry])

    group = db_session.scalars(select(Group).where(Group.account_id == account.id)).one()
    stored = db_session.scalars(
        select(InventoryCount).where(InventoryCount.group_id == group.id)
    ).one()
    assert (stored.area, stored.note) == ("office", "Jahresinventur")
    assert terms_for(db_session, group) == {"inventar.office": "Alter Text."}
    assert len(notes) == 1
    assert notes[0].startswith("Leihbedingungen „")
    assert notes[0].endswith("“ wurden übersprungen.")
