# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the table export of the module Inventar (#728).

Covers the rows of every table for a seeded inventory (items with internal prices and purchase
data, categories, sets, maintenance and damage reports, photos and documents, grants, stocktakings),
that the ids join across tables, that another group of the account does not leak into the export,
that every file the attachment table lists is in the account archive, and that the number of
queries does not grow with the number of items.
"""

import csv
import io
import json
import zipfile
from datetime import date
from decimal import Decimal

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_inventory_item, make_user
from tests.test_account_inventory import World, build_world
from tests.test_inventar_attachments import image_bytes, pdf_bytes
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.groups.account_export import build_archive, readable
from tutti.models import AttachmentKind, Group, InventoryAttachment, ReportKind
from tutti.modules.inventar import attachments as att
from tutti.modules.inventar import damage
from tutti.modules.inventar.attachment_storage import file_key
from tutti.modules.inventar.tables import INVENTAR_TABLE_SCHEMAS, inventar_tables


def table(group: Group, db: Session, name: str) -> list[dict]:
    """Builds the rows of one table of the export.

    :param group: The group.
    :param db: Database session.
    :param name: Name of the table.
    :return: Its rows.
    """
    tables = {t.name: t for t in inventar_tables(db, group).tables}
    return tables[name].rows


def with_files(db: Session, settings: Settings) -> World:
    """Builds the inventory of the account export test and adds files and a damage report.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :return: The world; the trombone has a photo and a receipt, the mixing desk a reported damage.
    """
    world = build_world(db)
    trombone = world.items["IN-0100"]
    att.add_attachment(db, settings, trombone, AttachmentKind.PHOTO, image_bytes(), "Posaune.jpg")
    att.add_attachment(
        db,
        settings,
        trombone,
        AttachmentKind.DOCUMENT,
        pdf_bytes(),
        "Rechnung.pdf",
        title="Rechnung 2020",
        purchase_receipt=True,
    )
    reporter = make_user(db, "Erika Beispiel")
    membership = add_member(db, world.a, reporter)
    damage.report(
        db,
        settings,
        world.items["VS-0001"],
        membership,
        ReportKind.DAMAGE,
        "Regler kratzt",
        user=reporter,
    )
    db.commit()
    return world


def test_tables_follow_the_schemas(db_session: Session, settings: Settings) -> None:
    world = with_files(db_session, settings)

    result = inventar_tables(db_session, world.a)

    assert [t.name for t in result.tables] == [s.name for s in INVENTAR_TABLE_SCHEMAS]
    assert [t.columns for t in result.tables] == [s.columns for s in INVENTAR_TABLE_SCHEMAS]


def test_items_have_every_field(db_session: Session, settings: Settings) -> None:
    world = with_files(db_session, settings)

    rows = {r["number"]: r for r in table(world.a, db_session, "items")}

    # Retired items are included, items of other groups are not
    assert set(rows) == {"IN-0100", "IN-0101", "IN-0102", "VA-0001", "VS-0001", "UN-0001"}
    trombone = rows["IN-0100"]
    assert trombone["id"] == world.items["IN-0100"].id
    assert trombone["name"] == "Tenorposaune"
    assert trombone["area"] == "instrument"
    assert trombone["area_name"] == "Instrumente"
    assert trombone["manufacturer"] == "Muster & Söhne"
    assert trombone["serial_number"] == "SN-4711"
    assert trombone["condition"] == "good"
    assert trombone["location"] == "Probenraum"
    assert trombone["replacement_value"] == Decimal("1200.00")
    assert trombone["purchase_cost"] == Decimal("999.90")
    assert trombone["purchase_date"] == date(2020, 3, 15)
    assert trombone["purchase_shop"] == "Musikhaus Beispiel"
    assert trombone["invoice_number"] == "R-2020-1"
    assert json.loads(trombone["details"]) == {"tuning": "B"}
    assert trombone["instrument_name"] == "Posaune"
    assert rows["IN-0102"]["retired_on"] == date(2024, 5, 1)
    assert rows["IN-0102"]["retired_reason"] == "verkauft"
    assert rows["VA-0001"]["quantity"] == 40
    assert json.loads(rows["UN-0001"]["details"]) == {"size": "48"}


def test_ids_join_across_tables(db_session: Session, settings: Settings) -> None:
    world = with_files(db_session, settings)
    items = {r["id"]: r for r in table(world.a, db_session, "items")}
    categories = {r["id"]: r for r in table(world.a, db_session, "categories")}

    # The case is part of the trombone's set
    case = next(r for r in items.values() if r["number"] == "IN-0101")
    assert case["parent_id"] == world.items["IN-0100"].id
    assert (case["parent_number"], case["parent_name"]) == ("IN-0100", "Tenorposaune")
    for row in items.values():
        if row["category_id"]:
            assert categories[row["category_id"]]["name"] == row["category_name"]
    for name in ("item_attachments", "maintenance"):
        rows = table(world.a, db_session, name)
        assert rows
        for row in rows:
            assert items[row["item_id"]]["number"] == row["item_number"]
            assert items[row["item_id"]]["name"] == row["item_name"]
    counts = {r["id"] for r in table(world.a, db_session, "counts")}
    entries = table(world.a, db_session, "count_entries")
    assert entries
    assert {e["count_id"] for e in entries} == counts
    assert {e["item_id"] for e in entries} <= set(items)


def test_categories_maintenance_shares_and_counts(db_session: Session, settings: Settings) -> None:
    world = with_files(db_session, settings)

    categories = {r["name"]: r for r in table(world.a, db_session, "categories")}
    maintenance = table(world.a, db_session, "maintenance")
    shares = table(world.a, db_session, "shares")
    count = table(world.a, db_session, "counts")[0]

    assert categories["Jacken"]["area_name"] == "Bekleidung"
    assert categories["Jacken"]["size_options"] == "46; 48; 50"
    assert categories["Jacken"]["free_fields"] == "size"
    assert categories["Verstärker"]["check_interval_months"] == 12
    repair = next(r for r in maintenance if r["description"] == "Regler getauscht")
    assert (repair["kind"], repair["status"]) == ("repair", "done")
    assert repair["provider"] == "Werkstatt Beispiel"
    assert repair["cost"] == Decimal("45.50")
    assert repair["report_kind"] == ""
    reported = next(r for r in maintenance if r["report_kind"] == "damage")
    assert reported["report_text"] == "Regler kratzt"
    assert reported["reported_by_name"] == "Erika Beispiel"
    assert [(s["recipient_group_id"], s["recipient_group_name"], s["level"]) for s in shares] == [
        (world.b.id, "Brassband Musterhausen", "issue")
    ]
    assert shares[0]["category_id"] is None
    assert count["area"] == "event"
    assert count["note"] == "Jahresinventur"
    assert count["finished_at"] is not None


def test_other_group_is_not_in_the_export(db_session: Session, settings: Settings) -> None:
    world = with_files(db_session, settings)
    make_inventory_item(db_session, world.b, "Fremde Tuba", number="B-0001")
    db_session.commit()

    from_a = {r["number"] for r in table(world.a, db_session, "items")}
    from_b = {r["number"] for r in table(world.b, db_session, "items")}

    assert "B-0001" not in from_a
    # Group B sees the items of A through the grant, but they are not its own: only the share row
    # of A tells about it
    assert from_b == {"B-0001"}
    for name in ("categories", "item_attachments", "maintenance", "shares", "counts"):
        assert table(world.b, db_session, name) == []


def test_attachment_files_are_in_the_account_archive(
    db_session: Session, settings: Settings
) -> None:
    world = with_files(db_session, settings)
    world.a.enabled_modules = [*world.a.enabled_modules, "inventar"]
    db_session.commit()
    target = settings.data_dir / "inventar-export.zip"

    build_archive(db_session, settings, world.account, target)

    archive = zipfile.ZipFile(target)
    names = set(archive.namelist())
    folder = readable(world.a.name)
    assert f"tables/{folder}/inventar.xlsx" in names
    for schema in INVENTAR_TABLE_SCHEMAS:
        assert f"tables/{folder}/inventar/{schema.name}.csv" in names
    raw = archive.read(f"tables/{folder}/inventar/item_attachments.csv").decode("utf-8-sig")
    rows = list(csv.DictReader(io.StringIO(raw), delimiter=";"))
    assert len(rows) == 2
    for row in rows:
        path = row["Datei im Archiv"]
        assert path.startswith(f"files/{folder}/inventar/")
        assert path in names
    assert any(row["Beleg des Kaufs"] == "ja" for row in rows)
    # Each file lies in the archive once (the JSON part and the tables share the name)
    files = [n for n in names if n.startswith(f"files/{folder}/inventar/")]
    assert len(files) == 2
    assert {row["Datei im Archiv"] for row in rows} == set(files)
    # The group B has no inventory data of its own, its files folder holds nothing of A
    assert not any(n.startswith(f"files/{readable(world.b.name)}/inventar/") for n in names)


def test_missing_stored_file_leaves_the_cell_empty(db_session: Session, settings: Settings) -> None:
    world = with_files(db_session, settings)
    world.a.enabled_modules = [*world.a.enabled_modules, "inventar"]
    db_session.commit()
    gone = db_session.scalars(
        select(InventoryAttachment).where(InventoryAttachment.filename == "Rechnung.pdf")
    ).one()
    file_store(settings).delete(file_key(gone))
    target = settings.data_dir / "inventar-missing.zip"

    build_archive(db_session, settings, world.account, target)

    archive = zipfile.ZipFile(target)
    folder = readable(world.a.name)
    raw = archive.read(f"tables/{folder}/inventar/item_attachments.csv").decode("utf-8-sig")
    rows = {r["Dateiname"]: r for r in csv.DictReader(io.StringIO(raw), delimiter=";")}
    assert set(rows) == {"Posaune.jpg", "Rechnung.pdf"}
    assert rows["Rechnung.pdf"]["Datei im Archiv"] == ""
    assert rows["Posaune.jpg"]["Datei im Archiv"] in archive.namelist()


def test_query_count_does_not_grow_with_the_items(db_session: Session, settings: Settings) -> None:
    world = with_files(db_session, settings)
    statements: list[str] = []

    def count(conn, cursor, statement, *args):  # noqa: ANN001, ANN002, ANN202
        statements.append(statement)

    def run() -> int:
        db_session.expire_all()
        statements.clear()
        inventar_tables(db_session, world.a)
        return len(statements)

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", count)
    try:
        before = run()
        for number in range(8):
            item = make_inventory_item(
                db_session, world.a, f"Pult {number}", number=f"PU-{number:04d}"
            )
            att.add_attachment(
                db_session, settings, item, AttachmentKind.PHOTO, image_bytes(), "p.jpg"
            )
        db_session.commit()
        after = run()
    finally:
        event.remove(engine, "before_cursor_execute", count)

    assert after == before
