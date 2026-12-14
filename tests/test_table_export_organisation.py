# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the table export of the module Organisation (#728).

The demo plan of the festival group (``tests.test_account_organisation.build_plan``: projects,
packages, tasks, milestones, dependencies, checklists, notes, documents, contacts, templates,
helpers, shift plan, list to bring, reservations of items, a setlist reference and feedback) gets
a printed info sheet and default texts on top. The tests check the rows against the database, that
every ``<x>_id`` joins to the table it names, that a second group leaves no trace, that the files
are in the account archive under the path the cell holds, that long texts are cut, and that the
number of queries does not grow with the data.
"""

import csv
import io
import json
import re
import uuid
import zipfile
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Connection, func, select
from sqlalchemy.orm import Session

from tests.conftest import build_settings, module_data_session, settings_with_copied_files
from tests.factories import make_group
from tests.helpers import count_queries
from tests.test_account_organisation import build_plan
from tests.test_accounts import exported_archive
from tutti.config import Settings
from tutti.groups.account_export import group_folders
from tutti.groups.table_export import ExportTable, resolve_file_paths, write_csv, write_xlsx
from tutti.models import (
    Account,
    Group,
    PlanningAttachment,
    PlanningInfoSheetPrint,
    PlanningNote,
    PlanningProject,
    PlanningSyncDeletion,
    PlanningTask,
)
from tutti.models.base import Base, utc_now
from tutti.modules import MODULES
from tutti.modules.organisation.print_templates import INFO_SHEET, set_group_texts
from tutti.modules.organisation.table_export import (
    TABLE_SCHEMAS,
    organisation_tables,
)

pytestmark = [pytest.mark.module_data, pytest.mark.xdist_group("test_table_export_organisation")]

MODULE = next(module for module in MODULES if module.key == "organisation")


def add_extras(db: Session, group: Group) -> None:
    """Adds a printed info sheet and default texts for the printed sheets.

    :param db: Database session of the test.
    :param group: The group with the demo plan.
    """
    project = db.scalars(
        select(PlanningProject)
        .where(PlanningProject.group_id == group.id)
        .order_by(PlanningProject.created_at)
    ).first()
    db.add(
        PlanningInfoSheetPrint(
            group_id=group.id,
            project_id=project.id,
            person_key=f"p:{uuid.uuid4()}",
            fingerprint="f" * 64,
            printed_at=utc_now(),
        )
    )
    set_group_texts(db, group, INFO_SHEET, {"intro": "Moin {vorname}!"})
    db.commit()


def tables_of(db: Session, group: Group) -> dict[str, ExportTable]:
    """Runs the export of the organisation for a group.

    :param db: Database session of the test.
    :param group: The group.
    :return: Tables by name.
    """
    return {table.name: table for table in organisation_tables(db, group).tables}


@pytest.fixture(scope="module")
def module_world(
    module_db_connection: Connection, database_url: str, tmp_path_factory: pytest.TempPathFactory
) -> tuple[uuid.UUID, uuid.UUID, Path]:
    """Builds the demo plan with the extras once for the module (#781).

    Building it takes about four seconds, and every test only reads it or changes it inside the
    savepoint of the test, which is rolled back.

    :param module_db_connection: Connection with the transaction of the module.
    :param database_url: URL of the test database.
    :param tmp_path_factory: Factory for the data directory of the files.
    :return: Ids of the account and the group, and the data directory with the files.
    """
    data_dir = tmp_path_factory.mktemp("table-export")
    with module_data_session(module_db_connection) as session:
        account, group = build_plan(session, build_settings(database_url, data_dir))
        add_extras(session, group)
        return account.id, group.id, data_dir


@pytest.fixture
def settings(
    module_world: tuple[uuid.UUID, uuid.UUID, Path], database_url: str, tmp_path: Path
) -> Settings:
    """Settings of the test, with a copy of the files of the shared plan.

    :param module_world: The shared plan.
    :param database_url: URL of the test database.
    :param tmp_path: Temporary directory of the test.
    :return: Settings whose data directory holds the copied files.
    """
    return settings_with_copied_files(database_url, module_world[2], tmp_path)


@pytest.fixture
def plan(db_session: Session, module_world: tuple[uuid.UUID, uuid.UUID, Path]) -> tuple[Any, Group]:
    """Loads the shared demo plan into the session of the test.

    :param db_session: Database session in the savepoint of the test.
    :param module_world: The shared plan.
    :return: Account and group.
    """
    return db_session.get(Account, module_world[0]), db_session.get(Group, module_world[1])


def test_spec_has_the_tables_in_schema_order(db_session: Session, plan: tuple) -> None:
    _, group = plan
    result = organisation_tables(db_session, group)

    assert MODULE.table_export is organisation_tables
    assert MODULE.table_schemas == TABLE_SCHEMAS
    assert [table.name for table in result.tables] == [s.name for s in TABLE_SCHEMAS]
    assert len({s.name for s in TABLE_SCHEMAS}) == len(TABLE_SCHEMAS)
    assert all(s.name.startswith("org_") for s in TABLE_SCHEMAS)
    assert all(s.columns[0].key == "id" for s in TABLE_SCHEMAS)
    # The writers accept every table
    write_xlsx(result.tables)
    for table in result.tables:
        write_csv(table)


def test_every_planning_table_is_exported_or_left_out_on_purpose(db_session: Session) -> None:
    from tutti.modules.organisation.table_export import _ORDER

    exported = {model.__tablename__ for model, _ in _ORDER} | {"planning_settings"}
    planning = {
        mapper.class_.__tablename__
        for mapper in Base.registry.mappers
        if mapper.class_.__tablename__.startswith("planning_")
    }

    # The deletion records of the offline sync are bookkeeping of the app
    assert planning - exported == {PlanningSyncDeletion.__tablename__}


def test_row_counts_match_the_database(db_session: Session, plan: tuple) -> None:
    _, group = plan
    tables = tables_of(db_session, group)
    from tutti.modules.organisation.table_export import _ORDER

    by_table = {
        "org_" + model.__tablename__.removeprefix("planning_"): model for model, _ in _ORDER
    }
    checked = 0
    for name, table in tables.items():
        if name == "org_settings":
            assert len(table.rows) == 1
            continue
        model = by_table[name]
        expected = db_session.scalar(
            select(func.count()).select_from(model).where(model.group_id == group.id)
        )
        assert len(table.rows) == expected, name
        checked += 1
    assert checked == len(TABLE_SCHEMAS) - 1
    assert len(tables["org_projects"].rows) >= 2
    assert len(tables["org_shift_assignments"].rows) >= 10
    assert tables["org_info_sheet_prints"].rows


def test_values_of_the_demo_plan(db_session: Session, plan: tuple) -> None:
    _, group = plan
    tables = tables_of(db_session, group)

    project = next(
        r for r in tables["org_projects"].rows if r["name"] == "Sommerfest Beispielstadt"
    )
    assert project["kind"] == "event" and project["lead_name"]
    assert project["origin_project_name"] == "Sommerfest (Vorjahr)"
    last_year = next(r for r in tables["org_projects"].rows if r["name"] == "Sommerfest (Vorjahr)")
    assert last_year["status"] == "done" and last_year["closed_on"] and last_year["review"]
    task = next(r for r in tables["org_tasks"].rows if r["title"].startswith("Ausschank bei"))
    assert task["project_name"].startswith("Sommerfest") and task["assignee_name"]
    assert re.fullmatch(
        r"\d\d:\d\d", next(r["due_time"] for r in tables["org_tasks"].rows if r["due_time"])
    )
    dependency = tables["org_dependencies"].rows[0]
    assert dependency["project_name"]
    assert dependency["task_title"] or dependency["milestone_name"]
    assert dependency["predecessor_task_title"] or dependency["predecessor_milestone_name"]
    assert {c["name"] for c in tables["org_checklists"].rows} >= {"Packliste"}
    assert any(r["checked_at"] and r["checked_by_name"] for r in tables["org_checklist_items"].rows)
    contact = next(r for r in tables["org_contacts"].rows if r["name"] == "Erik Muster")
    assert contact["company"] == "Getränke Muster GmbH"
    assert any(
        r["contact_id"] == contact["id"] and r["role"] == "Liefert Getränke"
        for r in tables["org_contact_links"].rows
    )
    template = next(r for r in tables["org_templates"].rows if r["name"] == "Frühjahrskonzert")
    assert template["event_days"] == 1 and template["lead_role"] == "Vorsitz"
    assert {"Sommerfest", "Frühjahrskonzert"} <= {
        r["template_name"] for r in tables["org_template_tasks"].rows
    }
    assert all(r["last_name"] for r in tables["org_people"].rows)
    assert {r["status"] for r in tables["org_requests"].rows} >= {"yes"}
    assert all(r["person_name"] for r in tables["org_requests"].rows if r["person_id"])
    assert tables["org_settings"].rows[0]["id"] == group.id
    assert "Moin {vorname}!" in tables["org_settings"].rows[0]["print_texts"]
    assert tables["org_settings"].rows[0]["helper_retention_years"] == 3
    shift = tables["org_shifts"].rows[0]
    assert shift["area_name"] and isinstance(shift["day"], date)
    assert re.fullmatch(r"\d\d:\d\d", shift["starts_at"])
    assignment = next(r for r in tables["org_shift_assignments"].rows if r["person_id"])
    assert assignment["person_name"] and assignment["shift_label"] and assignment["project_name"]
    assert {r["kind"] for r in tables["org_shift_roles"].rows} >= {"first"}
    sheet = tables["org_info_sheets"].rows[0]
    assert sheet["id"] and sheet["project_name"] == "Sommerfest Beispielstadt"
    assert sheet["image_title"]
    pledge = tables["org_bring_pledges"].rows[0]
    assert pledge["category_name"] and pledge["project_name"]
    reservation = tables["org_reservations"].rows[0]
    assert reservation["kind"] == "inventar.item" and reservation["object_label"]
    reference = tables["org_references"].rows[0]
    assert reference["kind"] == "noten.setlist" and reference["object_label"] == "Jahreskonzert"
    feedback = tables["org_feedback"].rows
    assert any(r["author_name"] for r in feedback)
    assert any(r["merged_into_id"] for r in feedback)


# Column of a table, the table it points at (the ids are all in ``id`` of that table)
REFERENCES = [
    ("org_projects", "origin_project_id", "org_projects"),
    ("org_projects", "origin_template_id", "org_templates"),
    ("org_packages", "project_id", "org_projects"),
    ("org_tasks", "project_id", "org_projects"),
    ("org_tasks", "package_id", "org_packages"),
    ("org_milestones", "project_id", "org_projects"),
    ("org_milestones", "package_id", "org_packages"),
    ("org_dependencies", "project_id", "org_projects"),
    ("org_dependencies", "task_id", "org_tasks"),
    ("org_dependencies", "milestone_id", "org_milestones"),
    ("org_dependencies", "predecessor_task_id", "org_tasks"),
    ("org_dependencies", "predecessor_milestone_id", "org_milestones"),
    ("org_checklists", "project_id", "org_projects"),
    ("org_checklists", "package_id", "org_packages"),
    ("org_checklist_items", "checklist_id", "org_checklists"),
    ("org_checklist_items", "project_id", "org_projects"),
    ("org_notes", "project_id", "org_projects"),
    ("org_notes", "package_id", "org_packages"),
    ("org_attachments", "project_id", "org_projects"),
    ("org_attachments", "task_id", "org_tasks"),
    ("org_attachments", "feedback_id", "org_feedback"),
    ("org_contact_links", "project_id", "org_projects"),
    ("org_contact_links", "contact_id", "org_contacts"),
    ("org_templates", "source_project_id", "org_projects"),
    ("org_template_packages", "template_id", "org_templates"),
    ("org_template_tasks", "template_id", "org_templates"),
    ("org_template_tasks", "package_id", "org_template_packages"),
    ("org_template_milestones", "template_id", "org_templates"),
    ("org_template_milestones", "package_id", "org_template_packages"),
    ("org_template_dependencies", "template_id", "org_templates"),
    ("org_template_dependencies", "task_id", "org_template_tasks"),
    ("org_template_dependencies", "milestone_id", "org_template_milestones"),
    ("org_template_dependencies", "predecessor_task_id", "org_template_tasks"),
    ("org_template_dependencies", "predecessor_milestone_id", "org_template_milestones"),
    ("org_template_checklists", "template_id", "org_templates"),
    ("org_template_checklists", "package_id", "org_template_packages"),
    ("org_template_checklist_items", "checklist_id", "org_template_checklists"),
    ("org_template_checklist_items", "template_id", "org_templates"),
    ("org_requests", "project_id", "org_projects"),
    ("org_requests", "person_id", "org_people"),
    ("org_shift_days", "project_id", "org_projects"),
    ("org_shift_areas", "project_id", "org_projects"),
    ("org_shifts", "project_id", "org_projects"),
    ("org_shifts", "area_id", "org_shift_areas"),
    ("org_shifts", "day_id", "org_shift_days"),
    ("org_shift_assignments", "project_id", "org_projects"),
    ("org_shift_assignments", "shift_id", "org_shifts"),
    ("org_shift_assignments", "person_id", "org_people"),
    ("org_shift_roles", "project_id", "org_projects"),
    ("org_shift_roles", "day_id", "org_shift_days"),
    ("org_shift_roles", "area_id", "org_shift_areas"),
    ("org_shift_roles", "person_id", "org_people"),
    ("org_info_sheets", "id", "org_projects"),
    ("org_info_sheets", "image_id", "org_attachments"),
    ("org_info_sheet_prints", "project_id", "org_projects"),
    ("org_bring_categories", "project_id", "org_projects"),
    ("org_bring_categories", "day_id", "org_shift_days"),
    ("org_bring_categories", "slip_template_id", "org_bring_slip_templates"),
    ("org_bring_pledges", "project_id", "org_projects"),
    ("org_bring_pledges", "category_id", "org_bring_categories"),
    ("org_bring_pledges", "person_id", "org_people"),
    ("org_reservations", "project_id", "org_projects"),
    ("org_references", "project_id", "org_projects"),
    ("org_feedback", "project_id", "org_projects"),
    ("org_feedback", "package_id", "org_packages"),
    ("org_feedback", "task_id", "org_tasks"),
    ("org_feedback", "shift_id", "org_shifts"),
    ("org_feedback", "merged_into_id", "org_feedback"),
    ("org_feedback", "applied_template_id", "org_templates"),
]


def test_every_reference_joins_to_its_table(db_session: Session, plan: tuple) -> None:
    _, group = plan
    tables = tables_of(db_session, group)

    for table, column, target in REFERENCES:
        known = {row["id"] for row in tables[target].rows}
        used = {row[column] for row in tables[table].rows if row[column] is not None}
        assert used <= known, f"{table}.{column} -> {target}"
    # The references are really used, not all empty
    used_columns = sum(1 for t, c, _ in REFERENCES if any(r[c] is not None for r in tables[t].rows))
    assert used_columns >= len(REFERENCES) - 12


def test_a_second_group_leaves_no_trace(
    db_session: Session, settings: Settings, plan: tuple
) -> None:
    account, group = plan
    other = make_group(db_session, "musterhausen", "Musikverein Musterhausen", account)
    other.enabled_modules = list(group.enabled_modules)
    mine_before = tables_of(db_session, group)
    own_project = db_session.scalars(
        select(PlanningProject).where(PlanningProject.group_id == group.id)
    ).first()
    db_session.add(PlanningProject(group_id=other.id, name="Herbstfest", kind=own_project.kind))
    db_session.flush()
    other_project = db_session.scalars(
        select(PlanningProject).where(PlanningProject.group_id == other.id)
    ).one()
    db_session.add(
        PlanningTask(group_id=other.id, project_id=other_project.id, title="Zelt bestellen")
    )
    db_session.add(
        PlanningNote(
            group_id=other.id,
            project_id=other_project.id,
            title="Geheim",
            noted_on=date(2027, 1, 1),
        )
    )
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

    assert [r["title"] for r in theirs["org_tasks"].rows] == ["Zelt bestellen"]
    assert [r["name"] for r in theirs["org_projects"].rows] == ["Herbstfest"]
    assert len(theirs["org_people"].rows) == 0 and len(theirs["org_shifts"].rows) == 0
    assert ids(mine).isdisjoint(ids(theirs) - {other.id})
    assert other.id not in ids(mine)
    assert all(
        {name: len(table.rows) for name, table in mine_before.items()}[name] == len(table.rows)
        for name, table in mine.items()
    )
    assert "Zelt bestellen" not in {r["title"] for r in mine["org_tasks"].rows}
    assert "Geheim" not in {r["title"] for r in mine["org_notes"].rows}


def test_documents_and_pictures_are_files_in_the_account_archive(
    db_session: Session, settings: Settings, plan: tuple
) -> None:
    account, group = plan
    result = organisation_tables(db_session, group)
    attachments = next(t for t in result.tables if t.name == "org_attachments")
    templates = next(t for t in result.tables if t.name == "org_bring_slip_templates")
    pictures = [t for t in templates.rows if t["image_file"]]
    assert attachments.rows and len(result.files) == len(attachments.rows) + len(pictures)
    assert len({f.path for f in result.files}) == len(result.files)
    assert {(f.table, f.column) for f in result.files} <= {
        ("org_attachments", "file"),
        ("org_bring_slip_templates", "image_file"),
    }

    archive = exported_archive(db_session, settings, account)

    folder = group_folders([group])[group.id]
    with zipfile.ZipFile(archive) as zf:
        names = set(zf.namelist())
        assert f"tables/{folder}/organisation.xlsx" in names
        for schema in TABLE_SCHEMAS:
            assert f"tables/{folder}/organisation/{schema.name}.csv" in names

        def paths_of(table: str, heading: str) -> list[str]:
            raw = zf.read(f"tables/{folder}/organisation/{table}.csv").decode("utf-8-sig")
            rows = csv.DictReader(io.StringIO(raw), delimiter=";")
            return [r[heading] for r in rows if r[heading]]

        documents = paths_of("org_attachments", "Datei (im Archiv)")
        slip_pictures = paths_of("org_bring_slip_templates", "Bild (im Archiv)")
        assert len(documents) == len(attachments.rows)
        for path in documents:
            assert path.startswith(f"files/{folder}/organisation/documents/")
            assert path in names
            assert zf.getinfo(path).file_size > 0
        for path in slip_pictures:
            assert path.startswith(f"files/{folder}/organisation/slip-templates/")
            assert path in names
    document = db_session.scalars(
        select(PlanningAttachment).where(
            PlanningAttachment.group_id == group.id,
            PlanningAttachment.filename == "getraenke-abrechnung.pdf",
        )
    ).one()
    assert any(p.endswith(f"{document.id}-getraenke-abrechnung.pdf") for p in documents)


def test_file_paths_resolve_in_the_cells(db_session: Session, plan: tuple) -> None:
    _, group = plan
    result = organisation_tables(db_session, group)

    resolve_file_paths(result, "Gruppe")

    attachments = next(t for t in result.tables if t.name == "org_attachments")
    assert all(
        re.fullmatch(r"files/Gruppe/organisation/documents/.+", d["file"]) for d in attachments.rows
    )


def test_a_long_text_stays_whole_in_the_rows(db_session: Session, plan: tuple) -> None:
    _, group = plan
    note = db_session.scalars(select(PlanningNote).where(PlanningNote.group_id == group.id)).first()
    note.body = "x" * 40_000
    db_session.commit()

    row = next(r for r in tables_of(db_session, group)["org_notes"].rows if r["id"] == note.id)

    # The XLSX writer cuts the cell, the CSV keeps all of it (see tests/test_table_export.py)
    assert row["body"] == "x" * 40_000


def test_every_file_is_in_the_archive_once_under_the_path_of_its_cell(
    db_session: Session, settings: Settings, plan: tuple
) -> None:
    account, group = plan
    result = organisation_tables(db_session, group)
    archive = exported_archive(db_session, settings, account)
    folder = group_folders([group])[group.id]

    with zipfile.ZipFile(archive) as zf:
        entries = [n for n in zf.namelist() if n.startswith(f"files/{folder}/organisation/")]
        assert len(entries) == len(set(entries)) == len(result.files)
        assert set(entries) == {f"files/{folder}/{f.path}" for f in result.files}
        raw = zf.read(f"tables/{folder}/organisation/org_attachments.csv").decode("utf-8-sig")
        cells = {r["Datei (im Archiv)"] for r in csv.DictReader(io.StringIO(raw), delimiter=";")}
        data = json.loads(zf.read("export.json"))
    documents = data["groups"][0]["modules"]["organisation"]["documents"]
    exported = {d["path"] for d in documents}
    assert exported <= set(entries) and exported <= cells


def test_queries_do_not_grow_with_the_data(db_session: Session, plan: tuple) -> None:
    _, group = plan
    bind = db_session.get_bind()
    organisation_tables(db_session, group)
    db_session.expire_all()
    with count_queries(bind) as few:
        organisation_tables(db_session, group)

    project = db_session.scalars(
        select(PlanningProject).where(PlanningProject.group_id == group.id)
    ).first()
    for number in range(15):
        db_session.add(
            PlanningTask(group_id=group.id, project_id=project.id, title=f"Aufgabe {number}")
        )
        db_session.add(
            PlanningNote(
                group_id=group.id,
                project_id=project.id,
                title=f"Notiz {number}",
                noted_on=date(2027, 1, 1 + number),
            )
        )
    db_session.commit()
    db_session.expire_all()
    with count_queries(bind) as many:
        result = organisation_tables(db_session, group)

    assert len(many) == len(few)
    # One read per table, the memberships, the users, the settings and the linked objects
    assert len(many) <= len(TABLE_SCHEMAS) + 8
    assert sum(1 for r in next(t for t in result.tables if t.name == "org_tasks").rows) >= 15
