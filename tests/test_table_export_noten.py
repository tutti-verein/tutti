# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the table export of the score archive and the import assistant (#728).

Seeds two groups with score data, checks rows, joins by id, the isolation of groups, that the
listed files are in the archive of an account export exactly once, and the number of queries.
"""

import zipfile
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from tests.factories import (
    add_heading_entry,
    add_piece_entry,
    make_group,
    make_score_set,
    make_setlist,
)
from tests.test_accounts import add_file, build_world, pdf_bytes
from tutti.config import Settings
from tutti.groups.account_export import build_archive
from tutti.groups.table_export import resolve_file_paths
from tutti.models import (
    Account,
    ImportJob,
    ImportJobStatus,
    ImportPage,
    ImportPart,
    Instrument,
    PageTextSource,
    ScoreFile,
    ScoreSetComment,
    ScoreSetLineupEntry,
)
from tutti.modules.importer.export_tables import IMPORT_TABLE_SCHEMAS, import_tables
from tutti.modules.noten.export_tables import NOTEN_TABLE_SCHEMAS, noten_tables


def tables_of(result) -> dict:  # noqa: ANN001
    """Maps table names to their tables."""
    return {table.name: table for table in result.tables}


def seed_second_group(db: Session, account: Account) -> None:
    """Gives another group of the account its own score data."""
    other = make_group(db, "jugend", "Jugend Musterhausen", account)
    score_set = make_score_set(db, other, "Fremder Marsch", archive_number="J/1")
    add_piece_entry(db, make_setlist(db, other, "Fremdes Konzert"), score_set)


def test_noten_tables_of_a_group(db_session: Session, settings: Settings) -> None:
    account, group, owner = build_world(db_session, settings)
    seed_second_group(db_session, account)
    from tutti.models import ScoreSet, Setlist

    score_set = db_session.scalars(select(ScoreSet).where(ScoreSet.group_id == group.id)).one()
    score_set.purchase_date = date(2026, 3, 1)
    score_set.purchase_cost = Decimal("42.50")
    score_set.purchase_shop = "Notenhaus Beispielstadt"
    db_session.add(
        ScoreSetComment(score_set_id=score_set.id, author_id=owner.id, body="Es fehlt Tuba")
    )
    setlist = db_session.scalars(select(Setlist).where(Setlist.group_id == group.id)).one()
    setlist.share_token = "geheim-token"
    db_session.commit()
    add_heading_entry(db_session, setlist, "Pause")

    result = noten_tables(db_session, group)
    tables = tables_of(result)

    assert [t.name for t in result.tables] == [s.name for s in NOTEN_TABLE_SCHEMAS]
    sets = tables["score_sets"].rows
    assert len(sets) == 1 and sets[0]["piece_title"] == "Böhmischer Traum"
    assert sets[0]["purchase_cost"] == Decimal("42.50") and sets[0]["file_count"] == 1
    # Every reference joins to a row of the referenced table
    piece_ids = {r["id"] for r in tables["pieces"].rows}
    set_ids = {r["id"] for r in sets}
    assert {r["piece_id"] for r in sets} <= piece_ids
    for name in ("score_set_lineup", "score_files", "score_set_comments"):
        assert tables[name].rows and {r["score_set_id"] for r in tables[name].rows} <= set_ids
    entries = tables["setlist_entries"].rows
    assert [e["position"] for e in entries] == sorted(e["position"] for e in entries)
    assert {e["setlist_id"] for e in entries} == {r["id"] for r in tables["setlists"].rows}
    assert any(e["kind"] == "heading" and e["text"] == "Pause" for e in entries)
    assert {e["score_set_id"] for e in entries if e["score_set_id"]} <= set_ids
    assert tables["setlists"].rows[0]["share_active"] is True
    assert "geheim-token" not in repr([t.rows for t in result.tables])
    assert tables["score_files"].rows[0]["instrument_name"] == "Posaune"
    # Nothing of the second group
    text = repr([t.rows for t in result.tables])
    assert "Fremder Marsch" not in text and "Fremdes Konzert" not in text
    assert [lineup["instrument_name"] for lineup in tables["score_set_lineup"].rows] == ["Posaune"]


def test_files_are_in_the_account_archive_once(db_session: Session, settings: Settings) -> None:
    account, group, _ = build_world(db_session, settings)
    from tutti.groups.account_export import group_folders

    result = noten_tables(db_session, group)
    resolve_file_paths(result, group_folders([group])[group.id])
    target = settings.data_dir / "noten-export.zip"

    build_archive(db_session, settings, account, target)

    names = zipfile.ZipFile(target).namelist()
    rows = tables_of(result)["score_files"].rows
    assert rows and all(row["file"] in names for row in rows)
    assert all(names.count(row["file"]) == 1 for row in rows)
    assert "tables/Orchester/noten.xlsx" in names
    assert "tables/Orchester/noten/score_files.csv" in names
    csv_text = (
        zipfile.ZipFile(target).read("tables/Orchester/noten/score_files.csv").decode("utf-8")
    )
    assert rows[0]["file"] in csv_text


def test_every_file_path_exists_once_even_for_tied_score_sets(
    db_session: Session, settings: Settings
) -> None:
    """Two sets without archive number and with the same creation time keep distinct folders."""
    from sqlalchemy import update

    from tutti.groups.account_export import group_folders
    from tutti.models import ScoreSet
    from tutti.storage import receipt_key

    account, group, _ = build_world(db_session, settings)
    first = make_score_set(db_session, group, "Gleicher Marsch")
    second = make_score_set(db_session, group, "Gleicher Marsch")
    for score_set in (first, second):
        add_file(db_session, settings, score_set, pdf_bytes())
    same = datetime(2026, 1, 1, 12, 0)
    db_session.execute(update(ScoreSet).values(created_at=same))
    # A receipt on disk and in the row
    first.receipt_stored_name = "beleg.pdf"
    first.receipt_filename = "rechnung.pdf"
    receipts = settings.data_dir / receipt_key(group.id, first.id, "beleg.pdf")
    receipts.parent.mkdir(parents=True, exist_ok=True)
    receipts.write_bytes(pdf_bytes())
    db_session.commit()

    result = noten_tables(db_session, group)
    resolve_file_paths(result, group_folders([group])[group.id])
    target = settings.data_dir / "tied-export.zip"
    build_archive(db_session, settings, account, target)

    names = zipfile.ZipFile(target).namelist()
    tables = tables_of(result)
    paths = [r["file"] for r in tables["score_files"].rows]
    paths += [r["receipt_file"] for r in tables["score_sets"].rows if r["receipt_file"]]
    assert len(paths) == 4 and len(set(paths)) == 4
    assert all(names.count(path) == 1 for path in paths)


def test_no_extra_queries_per_score_set(db_session: Session, settings: Settings) -> None:
    _, group, _ = build_world(db_session, settings)
    counts: list[int] = []
    instruments = list(db_session.scalars(select(Instrument).order_by(Instrument.name)))
    assert len(instruments) >= 4

    def count(n: int) -> int:
        for index in range(n):
            score_set = make_score_set(db_session, group, f"Stück {index}{n}")
            first = add_file(db_session, settings, score_set, pdf_bytes())
            # Several files per set with different instruments, each its own PDF
            for offset in range(1, 4):
                other = ScoreFile(
                    score_set_id=score_set.id,
                    role=first.role,
                    instrument_id=instruments[(index + offset) % len(instruments)].id,
                    part=str(offset),
                    stored_name=f"d{offset}.pdf",
                    sha256=f"{offset:064d}",
                    size_bytes=1,
                    page_count=1,
                )
                db_session.add(other)
            db_session.add(
                ScoreSetLineupEntry(
                    score_set_id=score_set.id,
                    instrument_id=instruments[index % len(instruments)].id,
                    parts=["1"],
                )
            )
        db_session.commit()
        db_session.expire_all()
        seen: list[str] = []
        engine = db_session.get_bind()

        def before(conn, cursor, statement, *args):  # noqa: ANN001, ANN002, ANN202
            seen.append(statement)

        event.listen(engine, "before_cursor_execute", before)
        try:
            noten_tables(db_session, group)
        finally:
            event.remove(engine, "before_cursor_execute", before)
        return len(seen)

    counts = [count(2), count(6)]
    assert counts[0] == counts[1]


def test_import_tables(db_session: Session, settings: Settings) -> None:
    account, group, owner = build_world(db_session, settings)
    other = make_group(db_session, "jugend", "Jugend Musterhausen", account)
    instrument = db_session.scalars(select(Instrument).where(Instrument.name == "Posaune")).one()
    jobs = []
    for target, name in ((group, "marsch.pdf"), (other, "fremd.pdf")):
        job = ImportJob(
            group_id=target.id,
            created_by_id=owner.id,
            filename=name,
            stored_name="x.pdf",
            sha256="a" * 64,
            size_bytes=10,
            page_count=2,
            status=ImportJobStatus.QUEUED,
            source_metadata={"title": "Marsch"},
        )
        db_session.add(job)
        db_session.flush()
        db_session.add(ImportPage(job_id=job.id, page_number=1, source=PageTextSource.TEXT))
        db_session.add(
            ImportPart(job_id=job.id, position=1, instrument_id=instrument.id, pages=[1, 2])
        )
        jobs.append(job)
    db_session.commit()

    result = import_tables(db_session, group)
    tables = tables_of(result)

    assert [t.name for t in result.tables] == [s.name for s in IMPORT_TABLE_SCHEMAS]
    assert [r["filename"] for r in tables["import_jobs"].rows] == ["marsch.pdf"]
    assert tables["import_jobs"].rows[0]["created_by_name"] == owner.display_name
    assert tables["import_pages"].rows[0]["job_id"] == jobs[0].id
    part = tables["import_parts"].rows[0]
    assert part["pages"] == "1; 2" and part["instrument_name"] == "Posaune"
    assert len(result.files) == 1


def test_import_job_file_is_in_the_archive_once(db_session: Session, settings: Settings) -> None:
    from tutti.groups.account_export import group_folders
    from tutti.modules.importer.service import import_directory

    account, group, owner = build_world(db_session, settings)
    group.enabled_modules = [*group.enabled_modules, "import"]
    job = ImportJob(
        group_id=group.id,
        created_by_id=owner.id,
        filename="marsch.pdf",
        stored_name="x.pdf",
        sha256="a" * 64,
        size_bytes=10,
        page_count=1,
        status=ImportJobStatus.QUEUED,
    )
    db_session.add(job)
    db_session.commit()
    directory = import_directory(settings.data_dir, group.id, job.id)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "x.pdf").write_bytes(pdf_bytes())

    result = import_tables(db_session, group)
    resolve_file_paths(result, group_folders([group])[group.id])
    target = settings.data_dir / "import-export.zip"
    build_archive(db_session, settings, account, target)

    names = zipfile.ZipFile(target).namelist()
    paths = [r["file"] for r in tables_of(result)["import_jobs"].rows]
    assert len(paths) == 1 and "/import/" in paths[0]
    assert names.count(paths[0]) == 1
