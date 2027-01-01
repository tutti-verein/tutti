# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the table export of the module Ausschuss (#728).

The demo committee of ``tests.test_account_ausschuss.build_committee`` (offices, seats, meetings
with agenda, decisions, tasks, topics, appointments, birthdays, a drawn signature, regulations, a
document file and a link) gets an election, an earlier version of the minutes and a decision link
on top. The tests check the rows against the database, that every ``<x>_id`` joins to the table it
names, that a second group leaves no trace, that the files of the documents are in the account
archive under the path the cell holds, that long snapshots are cut, and that the number of queries
does not grow with the data.
"""

import csv
import io
import json
import random
import re
import uuid
import zipfile
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from openpyxl import load_workbook
from sqlalchemy import Connection, func, select
from sqlalchemy.orm import Session

from tests.conftest import build_settings, module_data_session, settings_with_copied_files
from tests.factories import make_committee_meeting, make_group
from tests.helpers import count_queries
from tests.test_account_ausschuss import build_committee
from tests.test_accounts import exported_archive
from tutti.config import Settings
from tutti.groups.account_export import group_folders
from tutti.groups.table_export import (
    CUT_MARK,
    ExportTable,
    resolve_file_paths,
    write_csv,
    write_xlsx,
)
from tutti.models import (
    Account,
    CommitteeDecision,
    CommitteeDecisionLink,
    CommitteeDocument,
    CommitteeElection,
    CommitteeElectionCandidate,
    CommitteeItem,
    CommitteeMeeting,
    CommitteeMeetingVersion,
    CommitteeSeat,
    CommitteeStoredId,
    CommitteeSyncDeletion,
    CommitteeTaskAssignee,
    Group,
    Membership,
)
from tutti.models.base import Base, utc_now
from tutti.modules import MODULES
from tutti.modules.ausschuss.table_export import (
    TABLE_SCHEMAS,
    committee_tables,
)
from tutti.seed.ausschuss import seed_committee
from tutti.seed.members import seed_members

pytestmark = [pytest.mark.module_data, pytest.mark.xdist_group("test_table_export_ausschuss")]

MODULE = next(module for module in MODULES if module.key == "ausschuss")


def add_extras(db: Session, group: Group) -> None:
    """Adds an election with two candidates, an earlier minutes version and a decision link.

    :param db: Database session of the test.
    :param group: The group with the demo committee.
    """
    meeting = db.scalars(
        select(CommitteeMeeting)
        .where(CommitteeMeeting.group_id == group.id)
        .order_by(CommitteeMeeting.day)
    ).first()
    member = db.scalars(select(Membership).where(Membership.group_id == group.id)).first()
    seat = db.scalars(select(CommitteeSeat).where(CommitteeSeat.group_id == group.id)).first()
    decision = db.scalars(
        select(CommitteeDecision).where(CommitteeDecision.group_id == group.id)
    ).first()
    election = CommitteeElection(
        group_id=group.id,
        meeting_id=meeting.id,
        office_name="Kassier",
        seat_id=seat.id,
        by_election=True,
        term_starts_on=date(2027, 4, 1),
        accepted=True,
    )
    db.add(election)
    db.flush()
    db.add_all(
        [
            CommitteeElectionCandidate(
                group_id=group.id,
                election_id=election.id,
                membership_id=member.id,
                votes=12,
                elected=True,
            ),
            CommitteeElectionCandidate(
                group_id=group.id, election_id=election.id, name="Erika Beispiel", votes=3
            ),
            CommitteeMeetingVersion(
                group_id=group.id,
                meeting_id=meeting.id,
                snapshot={"attendance": []},
                snapshot_sha256="b" * 64,
                reopened_at=utc_now(),
                reopened_reason="Korrektur",
            ),
            CommitteeDecisionLink(
                group_id=group.id,
                decision_id=decision.id,
                kind="organisation.project",
                ref_id=uuid.uuid4(),
                label="Sommerfest",
            ),
        ]
    )
    db.commit()


def tables_of(db: Session, group: Group) -> dict[str, ExportTable]:
    """Runs the export of the committee for a group.

    :param db: Database session of the test.
    :param group: The group.
    :return: Tables by name.
    """
    return {table.name: table for table in committee_tables(db, group).tables}


@pytest.fixture(scope="module")
def module_world(
    module_db_connection: Connection, database_url: str, tmp_path_factory: pytest.TempPathFactory
) -> tuple[uuid.UUID, uuid.UUID, Path]:
    """Builds the demo committee with the extras once for the module (#781).

    Building it takes about four seconds, and every test only reads it or changes it inside the
    savepoint of the test, which is rolled back.

    :param module_db_connection: Connection with the transaction of the module.
    :param database_url: URL of the test database.
    :param tmp_path_factory: Factory for the data directory of the files.
    :return: Ids of the account and the group, and the data directory with the files.
    """
    data_dir = tmp_path_factory.mktemp("table-export")
    with module_data_session(module_db_connection) as session:
        account, group = build_committee(session, build_settings(database_url, data_dir))
        add_extras(session, group)
        return account.id, group.id, data_dir


@pytest.fixture
def settings(
    module_world: tuple[uuid.UUID, uuid.UUID, Path], database_url: str, tmp_path: Path
) -> Settings:
    """Settings of the test, with a copy of the files of the shared committee.

    :param module_world: The shared committee.
    :param database_url: URL of the test database.
    :param tmp_path: Temporary directory of the test.
    :return: Settings whose data directory holds the copied files.
    """
    return settings_with_copied_files(database_url, module_world[2], tmp_path)


@pytest.fixture
def committee(
    db_session: Session, module_world: tuple[uuid.UUID, uuid.UUID, Path]
) -> tuple[Any, Group]:
    """Loads the shared demo committee into the session of the test.

    :param db_session: Database session in the savepoint of the test.
    :param module_world: The shared committee.
    :return: Account and group.
    """
    return db_session.get(Account, module_world[0]), db_session.get(Group, module_world[1])


def test_spec_has_the_tables_in_schema_order(db_session: Session, committee: tuple) -> None:
    _, group = committee
    result = committee_tables(db_session, group)

    assert MODULE.table_export is committee_tables
    assert MODULE.table_schemas == TABLE_SCHEMAS
    assert [table.name for table in result.tables] == [s.name for s in TABLE_SCHEMAS]
    assert len({s.name for s in TABLE_SCHEMAS}) == len(TABLE_SCHEMAS)
    assert all(s.name.startswith("committee_") for s in TABLE_SCHEMAS)
    assert all(s.columns[0].key == "id" for s in TABLE_SCHEMAS)
    # The writers accept every table
    write_xlsx(result.tables)
    for table in result.tables:
        write_csv(table)


def test_row_counts_match_the_database(db_session: Session, committee: tuple) -> None:
    _, group = committee
    tables = tables_of(db_session, group)
    from tutti.modules.ausschuss.table_export import _ORDER

    by_table = {model.__tablename__: model for model, _ in _ORDER}
    for name, table in tables.items():
        if name == "committee_settings":
            assert len(table.rows) == 1
            continue
        model = by_table[name]
        expected = db_session.scalar(
            select(func.count()).select_from(model).where(model.group_id == group.id)
        )
        assert len(table.rows) == expected, name
    assert len(tables["committee_meetings"].rows) >= 3
    assert len(tables["committee_decisions"].rows) >= 1


def test_values_of_the_demo_committee(db_session: Session, committee: tuple) -> None:
    _, group = committee
    tables = tables_of(db_session, group)

    office = next(r for r in tables["committee_offices"].rows if r["name"] == "Archivar")
    assert office["bylaw_ref"] == "§ 8 Abs. 2" and office["appointment"] == "elected"
    settings = tables["committee_settings"].rows[0]
    assert settings["id"] == group.id
    assert settings["next_assembly_on"] == date(2027, 3, 20)
    assert settings["hint_many_offices"] is False
    seat = next(r for r in tables["committee_seats"].rows if r["office_name"] == "Archivar")
    assert seat["kind"] == "by_election" and seat["elected_until"] == date(2028, 3, 1)
    assert seat["name"]
    signature = tables["committee_signatures"].rows[0]
    assert signature["kind"] == "drawn" and signature["drawing"] == "M 0 0 L 10 5 C 20 10 30 0 40 5"
    assert signature["name"] and signature["meeting_title"]
    statute = next(r for r in tables["committee_bylaws"].rows if r["kind"] == "statute")
    versions = [
        r for r in tables["committee_bylaw_versions"].rows if r["bylaw_id"] == statute["id"]
    ]
    assert {v["status"] for v in versions} == {"superseded", "in_force", "draft"}
    assert all(v["bylaw_title"] == "Satzung" for v in versions)
    texts = {p["text"] for p in tables["committee_bylaw_paragraphs"].rows}
    assert {"Erster Text.", "Zweiter Text."} <= texts
    candidates = tables["committee_election_candidates"].rows
    elected = next(c for c in candidates if c["votes"] == 12 and c["office_name"] == "Kassier")
    assert elected["name"] and elected["elected"]
    assert any(c["name"] == "Erika Beispiel" and c["membership_id"] is None for c in candidates)
    assert tables["committee_meeting_versions"].rows[0]["reopened_reason"] == "Korrektur"
    link = tables["committee_decision_links"].rows[0]
    assert link["label"] == "Sommerfest" and link["kind"] == "organisation.project"
    closed = [r for r in tables["committee_meetings"].rows if r["status"] == "final"]
    assert closed and all(r["snapshot"].startswith("{") for r in closed)
    assert all(r["chair_name"] or not r["chair_membership_id"] for r in closed)


def test_item_links_decisions_and_tasks_name_their_parents(
    db_session: Session, committee: tuple
) -> None:
    _, group = committee
    tables = tables_of(db_session, group)

    assert tables["committee_item_links"].rows[0]["item_title"]
    assert tables["committee_item_links"].rows[0]["status_snapshot"].startswith("{")
    assert all(r["meeting_title"] for r in tables["committee_decisions"].rows)
    assert all(r["meeting_title"] for r in tables["committee_tasks"].rows)
    assert all(r["name"] or r["seat_name"] for r in tables["committee_task_assignees"].rows)
    assert all(r["meeting_title"] and r["section_name"] for r in tables["committee_items"].rows)


# Column of a table, the table it points at (the ids are all in ``id`` of that table)
REFERENCES = [
    ("committee_letter_recipients", "letter_id", "committee_letters"),
    ("committee_seats", "office_id", "committee_offices"),
    ("committee_template_sections", "template_id", "committee_templates"),
    ("committee_template_sections", "rubric_id", "committee_rubrics"),
    ("committee_meetings", "template_id", "committee_templates"),
    ("committee_meetings", "previous_meeting_id", "committee_meetings"),
    ("committee_meeting_versions", "meeting_id", "committee_meetings"),
    ("committee_attendances", "meeting_id", "committee_meetings"),
    ("committee_sections", "meeting_id", "committee_meetings"),
    ("committee_sections", "rubric_id", "committee_rubrics"),
    ("committee_topics", "rubric_id", "committee_rubrics"),
    ("committee_items", "meeting_id", "committee_meetings"),
    ("committee_items", "section_id", "committee_sections"),
    ("committee_items", "topic_id", "committee_topics"),
    ("committee_decisions", "meeting_id", "committee_meetings"),
    ("committee_decisions", "item_id", "committee_items"),
    ("committee_decisions", "bylaw_version_id", "committee_bylaw_versions"),
    ("committee_decision_links", "decision_id", "committee_decisions"),
    ("committee_item_links", "item_id", "committee_items"),
    ("committee_tasks", "meeting_id", "committee_meetings"),
    ("committee_tasks", "item_id", "committee_items"),
    ("committee_task_assignees", "task_id", "committee_tasks"),
    ("committee_task_assignees", "seat_id", "committee_seats"),
    ("committee_documents", "meeting_id", "committee_meetings"),
    ("committee_documents", "item_id", "committee_items"),
    ("committee_signatures", "meeting_id", "committee_meetings"),
    ("committee_bylaw_versions", "bylaw_id", "committee_bylaws"),
    ("committee_bylaw_versions", "decision_id", "committee_decisions"),
    ("committee_bylaw_sections", "version_id", "committee_bylaw_versions"),
    ("committee_bylaw_paragraphs", "section_id", "committee_bylaw_sections"),
    ("committee_elections", "meeting_id", "committee_meetings"),
    ("committee_elections", "office_id", "committee_offices"),
    ("committee_election_candidates", "election_id", "committee_elections"),
]


def test_every_reference_joins_to_its_table(db_session: Session, committee: tuple) -> None:
    _, group = committee
    tables = tables_of(db_session, group)

    for table, column, target in REFERENCES:
        known = {row["id"] for row in tables[target].rows}
        used = {row[column] for row in tables[table].rows if row[column] is not None}
        assert used <= known, f"{table}.{column} -> {target}"
    # The references are really used, not all empty
    assert (
        sum(1 for t, c, _ in REFERENCES if any(r[c] is not None for r in tables[t].rows))
        >= len(REFERENCES) - 6
    )


def test_a_second_group_leaves_no_trace(
    db_session: Session, settings: Settings, committee: tuple
) -> None:
    account, group = committee
    other = make_group(db_session, "musterhausen", "Musikverein Musterhausen", account)
    other.enabled_modules = list(group.enabled_modules)
    seed_committee(db_session, settings, other, seed_members(db_session, other, random.Random(2)))
    db_session.commit()

    mine = tables_of(db_session, group)
    theirs = tables_of(db_session, other)

    def ids(tables: dict[str, ExportTable]) -> set[uuid.UUID]:
        return {
            value
            for table in tables.values()
            for row in table.rows
            for value in row.values()
            if isinstance(value, uuid.UUID)
        }

    assert any(table.rows for table in theirs.values())
    assert ids(mine).isdisjoint(ids(theirs) - {group.id, other.id})
    assert other.id not in ids(mine) and group.id not in ids(theirs)
    assert all(
        row["meeting_id"] not in {r["id"] for r in theirs["committee_meetings"].rows}
        for row in mine["committee_attendances"].rows
    )


def test_documents_are_files_in_the_account_archive(
    db_session: Session, settings: Settings, committee: tuple
) -> None:
    account, group = committee
    result = committee_tables(db_session, group)
    documents = next(t for t in result.tables if t.name == "committee_documents")
    stored = [d for d in documents.rows if d["file"]]
    links = [d for d in documents.rows if d["url"]]
    assert stored and links and all(not d["file"] for d in links)
    sent = [
        row
        for table in result.tables
        if table.name == "committee_letters"
        for row in table.rows
        if row["file"]
    ]
    assert len(result.files) == len(stored) + len(sent) and sent
    assert {f.table for f in result.files} == {"committee_documents", "committee_letters"}
    assert all(f.column == "file" for f in result.files)
    assert len({f.path for f in result.files}) == len(result.files)

    archive = exported_archive(db_session, settings, account)

    folder = group_folders([group])[group.id]
    with zipfile.ZipFile(archive) as zf:
        names = set(zf.namelist())
        assert f"tables/{folder}/ausschuss.xlsx" in names
        for schema in TABLE_SCHEMAS:
            assert f"tables/{folder}/ausschuss/{schema.name}.csv" in names
        raw = zf.read(f"tables/{folder}/ausschuss/committee_documents.csv").decode("utf-8-sig")
        rows = list(csv.DictReader(io.StringIO(raw), delimiter=";"))
        paths = [r[next(k for k in r if "Datei" in k and "Archiv" in k)] for r in rows]
        paths = [p for p in paths if p]
        assert len(paths) == len(stored)
        for path in paths:
            assert path.startswith(f"files/{folder}/ausschuss/documents/")
            assert path in names
            assert zf.getinfo(path).file_size > 0
    document = db_session.scalars(
        select(CommitteeDocument).where(
            CommitteeDocument.group_id == group.id, CommitteeDocument.filename == "angebot.jpg"
        )
    ).one()
    assert any(p.endswith(f"{document.id}-angebot.jpg") for p in paths)


def test_file_paths_resolve_in_the_cells(db_session: Session, committee: tuple) -> None:
    _, group = committee
    result = committee_tables(db_session, group)

    resolve_file_paths(result, "Gruppe")

    documents = next(t for t in result.tables if t.name == "committee_documents")
    assert any(
        re.fullmatch(r"files/Gruppe/ausschuss/documents/.+", d["file"]) for d in documents.rows
    )


def test_a_long_text_is_cut_in_the_xlsx_and_whole_in_the_csv(
    db_session: Session, committee: tuple
) -> None:
    _, group = committee
    item = db_session.scalars(
        select(CommitteeItem).where(CommitteeItem.group_id == group.id)
    ).first()
    item.preparation = "x" * 40_000
    db_session.commit()

    table = tables_of(db_session, group)["committee_items"]
    row = next(r for r in table.rows if r["id"] == item.id)
    sheet = load_workbook(io.BytesIO(write_xlsx([table]))).active
    column = [c.value for c in sheet[1]].index("Vorbereitung")
    cells = [r[column].value for r in sheet.iter_rows(min_row=2)]
    csv_raw = write_csv(table).decode("utf-8-sig")

    assert row["preparation"] == "x" * 40_000
    assert any(c and c.endswith(CUT_MARK) and len(c) < 32_767 for c in cells)
    assert "x" * 40_000 in csv_raw


def test_every_file_is_in_the_archive_once_under_the_path_of_its_cell(
    db_session: Session, settings: Settings, committee: tuple
) -> None:
    account, group = committee
    result = committee_tables(db_session, group)
    archive = exported_archive(db_session, settings, account)
    folder = group_folders([group])[group.id]

    with zipfile.ZipFile(archive) as zf:
        entries = [n for n in zf.namelist() if n.startswith(f"files/{folder}/ausschuss/")]
        assert len(entries) == len(set(entries)) == len(result.files) > 0
        assert set(entries) == {f"files/{folder}/{f.path}" for f in result.files}
        cells = set()
        for name in ("committee_documents", "committee_letters"):
            raw = zf.read(f"tables/{folder}/ausschuss/{name}.csv").decode("utf-8-sig")
            rows = list(csv.DictReader(io.StringIO(raw), delimiter=";"))
            cells |= {r[next(k for k in r if "Datei" in k and "Archiv" in k)] for r in rows}
        cells -= {""}
        data = json.loads(zf.read("export.json"))
    part = data["groups"][0]["modules"]["ausschuss"]
    paths = {each["path"] for each in (*part["documents"], *part["letters"]) if each.get("path")}
    assert paths == cells == set(entries)


def test_every_committee_table_is_exported_or_left_out_on_purpose(db_session: Session) -> None:
    from tutti.modules.ausschuss.table_export import _ORDER

    # The settings have their own table (one row per group), the other models are in ``_ORDER``
    exported = {model.__tablename__ for model, _ in _ORDER} | {"committee_settings"}
    committee = {
        mapper.class_.__tablename__
        for mapper in Base.registry.mappers
        if mapper.class_.__name__.startswith("Committee")
    }

    # The deletion records of the offline sync are bookkeeping of the app, the ids of imported
    # minutes travel in ``export.json``
    assert committee - exported == {
        CommitteeSyncDeletion.__tablename__,
        CommitteeStoredId.__tablename__,
    }


def test_queries_do_not_grow_with_the_data(db_session: Session, committee: tuple) -> None:
    _, group = committee
    bind = db_session.get_bind()
    committee_tables(db_session, group)
    db_session.expire_all()
    with count_queries(bind) as few:
        committee_tables(db_session, group)

    for number in range(12):
        meeting = make_committee_meeting(
            db_session, group, date(2028, 1, 1 + number), title=f"Sitzung {number}"
        )
        seat = db_session.scalars(
            select(CommitteeSeat).where(CommitteeSeat.group_id == group.id)
        ).first()
        db_session.add(
            CommitteeTaskAssignee(
                group_id=group.id, task_id=_task_for(db_session, group, meeting), seat_id=seat.id
            )
        )
    db_session.commit()
    db_session.expire_all()
    with count_queries(bind) as many:
        result = committee_tables(db_session, group)

    assert len(many) == len(few)
    assert len(many) <= len(TABLE_SCHEMAS) + 4
    assert len(next(t for t in result.tables if t.name == "committee_meetings").rows) > 12


def _task_for(db: Session, group: Group, meeting: CommitteeMeeting) -> uuid.UUID:
    """Adds a task to a meeting.

    :param db: Database session of the test.
    :param group: The group.
    :param meeting: The meeting.
    :return: Id of the task.
    """
    from tutti.models import CommitteeTask

    task = CommitteeTask(group_id=group.id, meeting_id=meeting.id, title="Protokoll schicken")
    db.add(task)
    db.flush()
    return task.id
