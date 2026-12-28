# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the module Organisation in the account export, import and deletion (#451).

The round trip exports the demo plan of the festival group (``tutti.seed.organisation``: projects,
packages, tasks, milestones, dependencies, checklists, notes, documents, contacts, templates,
helpers, shift plan, list to bring, reservations of items, a setlist reference, cash registers)
and imports it into a fresh account; every table of the planning must hold the same plan
afterwards. Members are not imported, so assignees arrive as names. Further tests cover hostile
entries, which become notes, the deletion of an account, which takes the plan and its files along,
and the feedback entries (#620): author linked by display name, merged entries, photos, the template
changed and the origin of template entries.
"""

import random
import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, inspect, select
from sqlalchemy.orm import Session

from tests.factories import make_group, make_setlist, make_user
from tests.test_account_inventory import import_groups, item_entry, new_groups
from tests.test_accounts import exported_archive, second_account
from tutti.config import Settings
from tutti.db import SETTINGS
from tutti.filestore import file_store
from tutti.groups.account_deletion import delete_account
from tutti.groups.account_import import import_archive
from tutti.models import (
    Account,
    AccountState,
    CashRegisterStatus,
    Group,
    InventoryItem,
    Membership,
    PlanningAttachment,
    PlanningBringPledge,
    PlanningBringSlipTemplate,
    PlanningCashConfirmation,
    PlanningCashPerson,
    PlanningCashRegister,
    PlanningChecklistItem,
    PlanningDependency,
    PlanningInfoSheet,
    PlanningPerson,
    PlanningProject,
    PlanningReference,
    PlanningReservation,
    PlanningShiftRole,
    PlanningSyncDeletion,
    PlanningTask,
    Setlist,
    User,
)
from tutti.models.base import Base, utc_now
from tutti.modules import MODULES
from tutti.modules.organisation.bring import anonymise_person
from tutti.modules.organisation.documents import file_key
from tutti.modules.organisation.print_templates import INFO_SHEET, group_texts, set_group_texts
from tutti.seed.inventar import seed_inventory
from tutti.seed.kassen import seed_cash_registers
from tutti.seed.members import seed_members
from tutti.seed.organisation import FESTIVAL_GROUP, seed_organisation

# Columns that differ by nature after an import: keys, stored file names, change numbers, clocks.
# Columns naming a user are left out as well (``_names_a_user``): users are never part of an export
SKIPPED = {
    "change_seq",
    "created_at",
    "updated_at",
    "stored_name",
    "preview_stored_name",
    # Counter of edits against lost updates, a new row starts it again
    "version",
}
# A photo is processed again on import like an upload (orientation, metadata), so its bytes differ
PROCESSED = {"sha256", "size_bytes", "preview_size_bytes"}
PLANNING_TABLES = sorted(
    (
        mapper.class_
        for mapper in Base.registry.mappers
        if mapper.class_.__tablename__.startswith("planning_")
        and mapper.class_ is not PlanningSyncDeletion
    ),
    key=lambda table: table.__tablename__,
)


@pytest.fixture(autouse=True)
def session_with_settings(db_session: Session, settings: Settings) -> None:
    """Names the file store to the session, as the session factory of the app does.

    :param db_session: Database session.
    :param settings: Settings of the test.
    """
    db_session.info[SETTINGS] = settings


def build_plan(db: Session, settings: Settings) -> tuple[Account, Group]:
    """Creates an account whose festival group holds the whole demo plan.

    :param db: Database session of the test.
    :param settings: Settings with the file store for the documents.
    :return: The account and the group.
    """
    owner = make_user(db, "Besitzerin")
    account = second_account(db, owner, "Stadtkapelle Beispielstadt")
    group = make_group(db, FESTIVAL_GROUP, "Stadtkapelle Beispielstadt", account)
    group.enabled_modules = [module.key for module in MODULES]
    members = seed_members(db, group, random.Random(1))
    seed_inventory(db, group)
    make_setlist(db, group, "Jahreskonzert")
    seed_organisation(db, settings, group, members)
    seed_cash_registers(db, settings, group)
    db.commit()
    return account, group


def _names(db: Session) -> dict[uuid.UUID, str]:
    """Maps memberships and card index entries to the name they show.

    :param db: Database session of the test.
    :return: Names by id of membership or person.
    """
    names = {
        membership_id: name
        for membership_id, name in db.execute(
            select(Membership.id, User.display_name).join(User, User.id == Membership.user_id)
        )
    }
    for person in db.scalars(select(PlanningPerson)):
        names[person.id] = f"{person.first_name or ''} {person.last_name}".strip()
    return names


def _names_a_user(column: Any) -> bool:
    """Tells whether a column points at a user, such as who ticked an item or wrote a note.

    :param column: Column of a model.
    :return: True for a foreign key to ``users``.
    """
    return any(key.column.table.name == "users" for key in column.foreign_keys)


def fingerprint(db: Session, group: Group) -> dict[str, list[tuple]]:
    """Describes the plan of a group without keys, so two groups can be compared.

    A member and a name typed in count the same (``lead`` for ``lead_membership_id`` and
    ``lead_name``), a person of the card index counts by name; other keys are left out.

    :param db: Database session of the test.
    :param group: The group.
    :return: Sorted rows by table.
    """
    names = _names(db)
    plan: dict[str, list[tuple]] = {}
    for table in PLANNING_TABLES:
        columns = inspect(table).columns
        rows = []
        for row in db.scalars(select(table).where(table.group_id == group.id)):
            # Without its account nobody could tell who confirmed an open register already (#698)
            if (
                table is PlanningCashConfirmation
                and db.get(PlanningCashRegister, row.register_id).status == CashRegisterStatus.OPEN
            ):
                continue
            values: dict[str, Any] = {}
            for column in columns:
                key, value = column.key, getattr(row, column.key)
                if key in SKIPPED or key == "group_id" or _names_a_user(column):
                    continue
                # A card index entry keeps its name; the link needs the member. So does who is
                # responsible for a cash register or counted it (#698)
                if table in (PlanningPerson, PlanningCashPerson) and key == "membership_id":
                    continue
                if key.endswith("membership_id") or key == "person_id":
                    who = key.removesuffix("membership_id").removesuffix("person_id")
                    if value is not None:
                        values[f"{who}who"] = names.get(value)
                    continue
                if key.endswith("_name") and f"{key.removesuffix('name')}membership_id" in columns:
                    who = key.removesuffix("name")
                    if value is not None:
                        values[f"{who}who"] = value
                    continue
                if isinstance(value, uuid.UUID):
                    continue
                if key in PROCESSED and str(getattr(row, "content_type", "")).startswith("image/"):
                    continue
                # The picture of a slip template is stored again under a new name (#608)
                if table is PlanningBringSlipTemplate and key == "image_name":
                    value = value is not None
                values[key] = value
            rows.append(tuple(sorted((k, repr(v)) for k, v in values.items())))
        plan[table.__tablename__] = sorted(rows)
    return plan


def test_plan_round_trips_through_export_and_import(
    db_session: Session, settings: Settings
) -> None:
    """Every table of the planning holds the same plan in the imported group."""
    account, group = build_plan(db_session, settings)
    # Group defaults of the printed sheets travel with the settings (#607)
    set_group_texts(db_session, group, INFO_SHEET, {"intro": "Moin {vorname}!"})
    # A pledge whose person was deleted from the card index arrives without a name (#1341)
    pledge = db_session.scalars(
        select(PlanningBringPledge).where(PlanningBringPledge.person_id.is_not(None))
    ).first()
    anonymise_person(db_session, pledge.person_id)
    # So does a duty of such a person that has no function either (#1355)
    duty = db_session.scalars(
        select(PlanningShiftRole).where(
            PlanningShiftRole.person_id.is_not(None), PlanningShiftRole.role.is_(None)
        )
    ).first()
    duty.person_id = None
    db_session.commit()
    before = fingerprint(db_session, group)
    archive = exported_archive(db_session, settings, account)

    new_account, notes = import_archive(db_session, settings, archive, [make_user(db_session)])
    db_session.commit()

    new = new_groups(db_session, new_account)["Stadtkapelle Beispielstadt"]
    after = fingerprint(db_session, new)
    assert notes == []
    assert {name: len(rows) for name, rows in after.items()} == {
        name: len(rows) for name, rows in before.items()
    }
    for name in before:
        assert after[name] == before[name], name
    # Links to other modules point at the new item and setlist, not at the old ones
    reservations = db_session.scalars(
        select(PlanningReservation).where(PlanningReservation.group_id == new.id)
    ).all()
    references = db_session.scalars(
        select(PlanningReference).where(PlanningReference.group_id == new.id)
    ).all()
    assert reservations and references
    new_items = set(
        db_session.scalars(select(InventoryItem.id).where(InventoryItem.group_id == new.id))
    )
    new_setlists = set(db_session.scalars(select(Setlist.id).where(Setlist.group_id == new.id)))
    assert {r.object_id for r in reservations} <= new_items
    assert {r.object_id for r in references} <= new_setlists
    # Origins point into the new group
    projects = db_session.scalars(
        select(PlanningProject).where(PlanningProject.group_id == new.id)
    ).all()
    ids = {project.id for project in projects}
    assert any(project.origin_project_id for project in projects)
    assert all(p.origin_project_id in ids for p in projects if p.origin_project_id)
    # Document files are there under the new keys
    store = file_store(settings)
    documents = db_session.scalars(
        select(PlanningAttachment).where(PlanningAttachment.group_id == new.id)
    ).all()
    assert documents and all(store.size(file_key(d)) is not None for d in documents)
    # The info sheet finds its photo again among the new documents (#607)
    sheets = db_session.scalars(
        select(PlanningInfoSheet).where(PlanningInfoSheet.group_id == new.id)
    ).all()
    pictures = [sheet.image_id for sheet in sheets if sheet.image_id]
    assert pictures and set(pictures) <= {d.id for d in documents}
    assert group_texts(db_session, new, INFO_SHEET)["intro"] == "Moin {vorname}!"


def test_hostile_entries_become_notes_and_the_rest_arrives(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """Broken projects, tasks, items and links are skipped with a note; good ones arrive."""
    organisation = {
        "projects": [
            "kaputt",
            {"id": "p0", "name": "", "kind": "event"},
            {"id": "p2", "name": "Zu lang", "kind": "project", "lead": {"name": "x" * 5000}},
            # Postgres refuses NUL in text; it must cost only this project
            {"id": "p3", "name": "Null\x00byte", "kind": "project"},
            {
                "id": "p1",
                "name": "Sommerfest",
                "kind": "event",
                "status": "planning",
                "event_starts_on": "2027-07-01",
                "lead": {"member": "unbekannt", "name": "Erika Beispiel"},
                "tasks": [
                    {"id": "t1", "title": "Bänke holen", "status": "done"},
                    {"id": "t2", "title": "", "status": "open"},
                    {"id": "t3", "title": "Zelt", "due_on": "kein Datum"},
                ],
                "milestones": [{"id": "m1", "name": "Plakate", "due_on": "2027-06-01"}],
                "dependencies": [
                    {"task": "t1", "after_milestone": "m1"},
                    {"task": "t1", "after_task": "fremd"},
                ],
                "checklists": [
                    {
                        "name": "Packliste",
                        "items": [
                            {"title": "Kabel", "checked_at": "2999-01-01T00:00:00+00:00"},
                            {"title": ""},
                            "kaputt",
                        ],
                    }
                ],
                "reservations": [
                    {
                        "kind": "inventar.item",
                        "object": "unbekannt",
                        "starts_on": "2027-06-30",
                        "ends_on": "2027-07-01",
                    }
                ],
                "references": [{"kind": "noten.setlist", "object": "unbekannt"}],
                "shift_days": [{"id": "d1", "day": "x" * 10_000, "kind": "event"}],
            },
        ],
        "contacts": ["kaputt", {"id": "c1", "name": ["keine", "Text"]}],
        "people": [{"id": "h1", "last_name": None}, 7],
        # A checksum that is no text and a project of nobody cost only their document
        "documents": [
            {"project": "p1", "path": "files/x.pdf", "sha256": 1, "kind": "document"},
            {"project": "fremd", "path": "files/y.pdf", "kind": "document"},
        ],
    }

    new_account, notes = import_groups(
        db_session,
        settings,
        tmp_path,
        [{"slug": "neu", "name": "Neu", "modules": {"organisation": organisation}}],
    )

    group = db_session.scalars(select(Group).where(Group.account_id == new_account.id)).one()
    projects = db_session.scalars(
        select(PlanningProject).where(PlanningProject.group_id == group.id)
    ).all()
    assert [project.name for project in projects] == ["Sommerfest"]
    titles = set(
        db_session.scalars(select(PlanningTask.title).where(PlanningTask.group_id == group.id))
    )
    assert "Bänke holen" in titles and "" not in titles
    assert not db_session.scalars(
        select(PlanningReservation).where(PlanningReservation.group_id == group.id)
    ).all()
    assert not db_session.scalars(
        select(PlanningReference).where(PlanningReference.group_id == group.id)
    ).all()
    assert projects[0].lead_name == "Erika Beispiel" and projects[0].lead_membership_id is None
    assert any("Zu lang" in note for note in notes)
    assert any("Gegenstand" in note for note in notes)
    assert any("Dokument" in note for note in notes)
    assert all(len(note) < 400 for note in notes)
    [item] = db_session.scalars(
        select(PlanningChecklistItem).where(PlanningChecklistItem.group_id == group.id)
    ).all()
    assert item.title == "Kabel" and item.checked_at <= utc_now()


def test_deleting_the_account_removes_the_plan_and_its_files(
    db_session: Session, settings: Settings
) -> None:
    """The plan of every group goes with the account, the document files after the commit."""
    account, group = build_plan(db_session, settings)
    store = file_store(settings)
    keys = [
        file_key(document)
        for document in db_session.scalars(
            select(PlanningAttachment).where(PlanningAttachment.group_id == group.id)
        )
    ]
    assert keys and all(store.size(key) is not None for key in keys)

    account.state = AccountState.DELETION
    group_id = group.id
    db_session.commit()

    delete_account(db_session, settings, account, account.name)

    for table in [*PLANNING_TABLES, PlanningSyncDeletion]:
        assert not db_session.scalars(select(table).where(table.group_id == group_id)).all()
    assert all(store.size(key) is None for key in keys)


def test_group_b_cannot_point_at_objects_of_group_a(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """Links of group B to a project, task, item or setlist of group A are not taken over."""
    group_a = {
        "slug": "a",
        "name": "Gruppe A",
        "setlists": [{"id": "sA", "name": "Jahreskonzert"}],
        "modules": {
            "inventar": {"items": [item_entry("IA-1", "Tuba")]},
            "organisation": {
                "projects": [
                    {
                        "id": "pA",
                        "name": "Fest A",
                        "kind": "project",
                        "status": "planning",
                        "tasks": [{"id": "tA", "title": "Aufgabe A"}],
                    }
                ]
            },
        },
    }
    group_b = {
        "slug": "b",
        "name": "Gruppe B",
        "modules": {
            "organisation": {
                "projects": [
                    {
                        "id": "pB",
                        "name": "Fest B",
                        "kind": "project",
                        "status": "planning",
                        "origin_project": "pA",
                        "tasks": [{"id": "tB", "title": "Aufgabe B"}],
                        "dependencies": [{"task": "tB", "after_task": "tA"}],
                        "reservations": [
                            {
                                "kind": "inventar.item",
                                "object": "IA-1",
                                "starts_on": "2027-06-30",
                                "ends_on": "2027-07-01",
                                "quantity": 1,
                            }
                        ],
                        "references": [{"kind": "noten.setlist", "object": "sA"}],
                    }
                ],
                "documents": [
                    {"project": "pA", "task": "tA", "path": "files/a.pdf", "kind": "document"},
                    {"project": "pB", "task": "tA", "path": "files/b.pdf", "kind": "document"},
                ],
            }
        },
    }

    new_account, _notes = import_groups(db_session, settings, tmp_path, [group_a, group_b])

    groups = new_groups(db_session, new_account)
    a, b = groups["Gruppe A"], groups["Gruppe B"]
    project_b = db_session.scalars(
        select(PlanningProject).where(PlanningProject.group_id == b.id)
    ).one()
    a_projects = set(
        db_session.scalars(select(PlanningProject.id).where(PlanningProject.group_id == a.id))
    )
    assert a_projects and project_b.origin_project_id is None
    assert db_session.scalars(select(PlanningTask).where(PlanningTask.group_id == b.id)).all()
    assert not db_session.scalars(
        select(PlanningDependency).where(
            PlanningDependency.task_id.in_(
                select(PlanningTask.id).where(PlanningTask.group_id == b.id)
            )
        )
    ).all()
    for table in (PlanningReservation, PlanningReference, PlanningAttachment):
        assert not db_session.scalars(select(table).where(table.group_id == b.id)).all(), table
    # Group A keeps its own objects untouched
    assert db_session.scalars(select(InventoryItem).where(InventoryItem.group_id == a.id)).all()
    assert db_session.scalars(select(Setlist).where(Setlist.group_id == a.id)).all()


def test_feedback_keeps_author_merges_photos_and_template(
    db_session: Session, settings: Settings
) -> None:
    """Feedback arrives with its author (by name), merged entries, photos and changed template."""
    from tests.factories import add_member
    from tests.test_inventar_attachments_routes import jpeg_bytes
    from tutti.models import PlanningFeedback, PlanningTemplate, PlanningTemplateTask
    from tutti.modules.organisation import feedback

    account, group = build_plan(db_session, settings)
    author = make_user(db_session, "Frieda Feedback")
    add_member(db_session, group, author)
    project = db_session.scalars(
        select(PlanningProject).where(PlanningProject.group_id == group.id)
    ).first()
    target, _new = feedback.create_feedback(
        db_session, group, project, "Strom fehlte", author, client_id=uuid.uuid4()
    )
    child, _new = feedback.create_feedback(db_session, group, project, "Kein Strom", author)
    feedback.merge_feedback(db_session, target, [child])
    feedback.add_feedback_photo(
        db_session, settings, project, target, jpeg_bytes(), "strom.jpg", author
    )
    db_session.commit()
    applied_before = db_session.scalar(
        select(func.count()).where(
            PlanningFeedback.group_id == group.id, PlanningFeedback.applied_change.is_not(None)
        )
    )
    archive = exported_archive(db_session, settings, account)

    importer = make_user(db_session, "Frieda Feedback")
    new_account, notes = import_archive(db_session, settings, archive, [importer])
    db_session.commit()

    new = new_groups(db_session, new_account)["Stadtkapelle Beispielstadt"]
    assert notes == []
    entries = {
        entry.body: entry
        for entry in db_session.scalars(
            select(PlanningFeedback).where(PlanningFeedback.group_id == new.id)
        )
    }
    new_target, new_child = entries["Strom fehlte"], entries["Kein Strom"]
    # The account of the member with the same display name, the app's id stays behind
    assert new_target.author_id == importer.id and new_target.author_name == "Frieda Feedback"
    assert new_target.client_id is None
    assert new_child.merged_into_id == new_target.id
    photos = db_session.scalars(
        select(PlanningAttachment).where(PlanningAttachment.feedback_id == new_target.id)
    ).all()
    assert len(photos) == 1 and photos[0].group_id == new.id
    # The change of the template points at the imported template, whose task keeps its origin
    applied = [entry for entry in entries.values() if entry.applied_change]
    templates = set(
        db_session.scalars(select(PlanningTemplate.id).where(PlanningTemplate.group_id == new.id))
    )
    assert applied_before and len(applied) == applied_before
    assert all(entry.applied_template_id in templates for entry in applied)
    origins = db_session.scalars(
        select(PlanningTemplateTask.origin).where(
            PlanningTemplateTask.group_id == new.id, PlanningTemplateTask.origin.is_not(None)
        )
    ).all()
    assert origins


def test_a_feedback_photo_without_its_entry_stays_out(
    db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It is private; among the documents of the project everybody would see it (#1051)."""
    from tests.factories import add_member
    from tests.test_inventar_attachments_routes import jpeg_bytes
    from tutti.modules.organisation import feedback, transfer

    account, group = build_plan(db_session, settings)
    author = make_user(db_session, "Frieda Feedback")
    add_member(db_session, group, author)
    project = db_session.scalars(
        select(PlanningProject).where(PlanningProject.group_id == group.id)
    ).first()
    entry, _new = feedback.create_feedback(db_session, group, project, "Strom fehlte", author)
    feedback.add_feedback_photo(
        db_session, settings, project, entry, jpeg_bytes(), "strom.jpg", author
    )
    db_session.commit()
    archive = exported_archive(db_session, settings, account)
    monkeypatch.setattr(transfer, "_feedback_of", lambda *args: None)

    new_account, notes = import_archive(db_session, settings, archive, [make_user(db_session)])
    db_session.commit()

    new = new_groups(db_session, new_account)["Stadtkapelle Beispielstadt"]
    names = db_session.scalars(
        select(PlanningAttachment.filename).where(PlanningAttachment.group_id == new.id)
    ).all()
    assert names and "strom.jpg" not in names
    assert any("Foto" in note for note in notes)
