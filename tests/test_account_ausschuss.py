# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the module Ausschuss in the account export, import and deletion (#592).

The round trip exports the demo committee (``tutti.seed.ausschuss``: seats, rubrics, template,
four meetings with attendance, agenda, decisions, tasks, topics, appointments and birthdays) plus a
document, a drawn signature and a link, and imports it into a fresh account; every table of the
committee must hold the same minutes afterwards. Members are not imported, so people arrive as
names. Further tests cover hostile entries, which become notes, the deletion of an account and
the name a member leaves behind.
"""

import hashlib
import random
import re
import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import delete, func, inspect, select
from sqlalchemy.orm import Session

from tests.factories import (
    make_committee_item,
    make_committee_meeting,
    make_committee_section,
    make_committee_topic,
    make_group,
    make_user,
)
from tests.test_account_inventory import import_groups, new_groups
from tests.test_accounts import exported_archive, second_account
from tutti.config import Settings
from tutti.db import SETTINGS
from tutti.filestore import file_store
from tutti.groups.account_deletion import delete_account
from tutti.groups.account_import import import_archive
from tutti.models import (
    Account,
    AccountState,
    AttachmentKind,
    BylawKind,
    CommitteeAppointment,
    CommitteeBylaw,
    CommitteeBylawVersion,
    CommitteeDecision,
    CommitteeDecisionLink,
    CommitteeDocument,
    CommitteeItem,
    CommitteeItemLink,
    CommitteeMeeting,
    CommitteeMeetingVersion,
    CommitteeOffice,
    CommitteeRubricResponsible,
    CommitteeSeat,
    CommitteeSection,
    CommitteeSignature,
    CommitteeStoredId,
    CommitteeSyncDeletion,
    CommitteeTask,
    CommitteeTaskStatus,
    CommitteeTemplate,
    CommitteeTopic,
    CommitteeTopicResponsible,
    Group,
    MeetingKind,
    MeetingStatus,
    Membership,
    PlanningTask,
    SeatKind,
    SignatureKind,
    SignatureRole,
    User,
)
from tutti.models.base import Base
from tutti.modules import MODULES
from tutti.modules.ausschuss import bylaws
from tutti.modules.ausschuss.confidentiality import (
    lock_affected,
    make_topic_confidential,
    open_closed_items,
)
from tutti.modules.ausschuss.decisions import DecisionValues, create_decision
from tutti.modules.ausschuss.documents import file_key
from tutti.modules.ausschuss.items import delete_item
from tutti.modules.ausschuss.meetings import (
    close_meeting,
    reopen_meeting,
    start_meeting,
    submit_for_review,
)
from tutti.modules.ausschuss.minutes import document_of_snapshot
from tutti.modules.ausschuss.offices import (
    OfficeSettings,
    OfficeValues,
    create_office,
    store_office_settings,
)
from tutti.modules.ausschuss.reminders import ReminderSettings, store_reminder_settings
from tutti.modules.ausschuss.signature_checksum import is_unchanged, seal
from tutti.modules.ausschuss.table_export import committee_tables
from tutti.modules.ausschuss.topics import delete_topic
from tutti.project_links.kinds import ProjectStand
from tutti.seed.ausschuss import seed_committee
from tutti.seed.members import seed_members
from tutti.seed.samples import photo_jpeg
from tutti.storage import committee_file_key

# Columns that differ by nature after an import: keys, stored file names, change numbers, clocks.
# The snapshot names ids of the old installation and is compared on its own
SKIPPED = {
    "change_seq",
    "created_at",
    "updated_at",
    "stored_name",
    "preview_stored_name",
    "version",
    "snapshot",
    "sha256",
    "size_bytes",
    "preview_size_bytes",
    "snapshot_sha256",
    # Computed again on import from the new ids; checked on its own
    "fields_sha256",
    "signer_membership_ref",
    "signer_account_ref",
    "device_account_ref",
    "meeting_version_id",
}
COMMITTEE_TABLES = sorted(
    (
        mapper.class_
        for mapper in Base.registry.mappers
        if mapper.class_.__tablename__.startswith("committee_")
        # Records of ids, not content: gone after an import and written by it
        and mapper.class_ not in (CommitteeSyncDeletion, CommitteeStoredId)
    ),
    key=lambda table: table.__tablename__,
)
DRAWING = "M 0 0 L 10 5 C 20 10 30 0 40 5"
# Placeholder checksum of the snapshot a signature was given for
CHECKSUM = "a" * 64


def add_bylaws(db: Session, group: Group) -> None:
    """Gives the group a statute (one version superseded, one in force, one draft) and a fee rule.

    :param db: Database session of the test.
    :param group: The group.
    """
    # The demo seed brings a statute of its own; this test builds the one it checks
    for seeded in bylaws.list_bylaws(db, group.id):
        db.delete(seeded)
    db.flush()
    statute = bylaws.create_bylaw(db, group, BylawKind.STATUTE, "Satzung")
    decision = db.scalars(
        select(CommitteeDecision).where(CommitteeDecision.group_id == group.id)
    ).first()
    first = bylaws.create_version(db, statute, None, "Fassung 2020")
    bylaws.replace_outline(
        db,
        first,
        [bylaws.SectionInput("1", "Name", [bylaws.ParagraphInput("Erster Text.", "1")])],
    )
    bylaws.adopt_version(db, first, adopted_on=date(2020, 1, 5), adopted_by="Mitgliederversammlung")
    bylaws.put_in_force(db, first, in_force_from=date(2020, 2, 1))
    second = bylaws.create_version(db, statute, None, "Fassung 2025")
    bylaws.replace_outline(
        db,
        second,
        [
            bylaws.SectionInput("1", "Name", [bylaws.ParagraphInput("Zweiter Text.", "1")]),
            bylaws.SectionInput("1a", None, [bylaws.ParagraphInput("- Eins\n- Zwei")]),
        ],
    )
    bylaws.adopt_version(
        db,
        second,
        adopted_on=date(2025, 3, 1),
        adopted_by="Mitgliederversammlung",
        decision_id=decision.id if decision is not None else None,
    )
    bylaws.put_in_force(db, second, in_force_from=date(2025, 4, 1))
    bylaws.create_version(db, statute, None, "Entwurf 2027")
    fees = bylaws.create_bylaw(db, group, BylawKind.FEES, "Beitragsordnung")
    bylaws.create_version(db, fees, None)
    db.flush()


def build_committee(db: Session, settings: Settings) -> tuple[Account, Group]:
    """Creates an account whose group holds the demo committee, a document and a signature.

    :param db: Database session of the test.
    :param settings: Settings with the file store for the document.
    :return: The account and the group.
    """
    owner = make_user(db, "Besitzerin")
    account = second_account(db, owner, "Stadtkapelle Beispielstadt")
    group = make_group(db, "beispielstadt", "Stadtkapelle Beispielstadt", account)
    group.enabled_modules = [module.key for module in MODULES]
    members = seed_members(db, group, random.Random(1))
    seed_committee(db, settings, group, members)
    meetings = db.scalars(
        select(CommitteeMeeting)
        .where(CommitteeMeeting.group_id == group.id, CommitteeMeeting.imported.is_(False))
        .order_by(CommitteeMeeting.day)
    ).all()
    final = meetings[0]
    # The demo seed signs its closed minutes (#756); the tests count exactly this one signature
    db.execute(delete(CommitteeSignature).where(CommitteeSignature.group_id == group.id))
    item = db.scalars(
        select(CommitteeItem)
        .join(CommitteeSection, CommitteeSection.id == CommitteeItem.section_id)
        .where(CommitteeSection.meeting_id == final.id)
        .order_by(CommitteeItem.id)
    ).first()
    signature = CommitteeSignature(
        group_id=group.id,
        meeting_id=final.id,
        role=SignatureRole.CHAIR,
        membership_id=members[0][0].id,
        kind=SignatureKind.DRAWN,
        drawing=DRAWING,
        snapshot_sha256=CHECKSUM,
        signed_at=datetime(2027, 1, 5, 18, 0, tzinfo=UTC),
    )
    seal(signature, members[0][0].user.display_name)
    db.add(signature)
    db.add(
        CommitteeItemLink(
            group_id=group.id,
            item_id=item.id,
            kind="organisation.project",
            ref_id=uuid.uuid4(),
            label="Sommerfest",
            status_snapshot=ProjectStand(
                project_id=uuid.uuid4(),
                name="Sommerfest",
                status="planning",
                status_label="Planung",
            ).to_json(),
        )
    )
    add_bylaws(db, group)
    # An office with a seat that holds it and the settings of the offices (#753)
    office = create_office(db, group, OfficeValues("Archivar", bylaw_ref="§ 8 Abs. 2"))
    seat = db.scalars(select(CommitteeSeat).where(CommitteeSeat.group_id == group.id)).first()
    seat.office_id = office.id
    seat.kind = SeatKind.BY_ELECTION
    seat.elected_on = date(2026, 3, 1)
    seat.elected_until = date(2028, 3, 1)
    store_office_settings(db, group, OfficeSettings(date(2027, 3, 20), hint_many_offices=False))
    content = photo_jpeg("Angebot", (200, 120, 40))
    stored = f"{uuid.uuid4().hex}.jpg"
    store = file_store(settings)
    store.write_bytes(committee_file_key(group.id, final.id, stored), content)
    db.add(
        CommitteeDocument(
            group_id=group.id,
            meeting_id=final.id,
            item_id=item.id,
            kind=AttachmentKind.PHOTO,
            title="Angebot",
            filename="angebot.jpg",
            stored_name=stored,
            content_type="image/jpeg",
            size_bytes=len(content),
            sha256=hashlib.sha256(content).hexdigest(),
        )
    )
    db.commit()
    return account, group


def names_of(db: Session) -> dict[uuid.UUID, str]:
    """Maps memberships to the name they show.

    :param db: Database session of the test.
    :return: Names by id of membership.
    """
    return {
        membership_id: name
        for membership_id, name in db.execute(
            select(Membership.id, User.display_name).join(User, User.id == Membership.user_id)
        )
    }


def responsible_names(db: Session, group: Group) -> list[str]:
    """Lists the names of the members who are responsible for a rubric or a topic.

    :param db: Database session of the test.
    :param group: The group.
    :return: Sorted display names, each once.
    """
    names = names_of(db)
    found: set[str] = set()
    for table in (CommitteeRubricResponsible, CommitteeTopicResponsible):
        for row in db.scalars(select(table).where(table.group_id == group.id)):
            found.add(names[row.membership_id])
    return sorted(found)


def fingerprint(db: Session, group: Group) -> dict[str, list[tuple]]:
    """Describes the committee of a group without keys, so two groups can be compared.

    A member and a name typed in count the same (``chair`` for ``chair_membership_id`` and
    ``chair_name``); columns naming a user or another row are left out.

    :param db: Database session of the test.
    :param group: The group.
    :return: Sorted rows by table.
    """
    names = names_of(db)
    committee: dict[str, list[tuple]] = {}
    for table in COMMITTEE_TABLES:
        columns = inspect(table).columns
        rows = []
        for row in db.scalars(select(table).where(table.group_id == group.id)):
            values: dict[str, Any] = {}
            for column in columns:
                key, value = column.key, getattr(row, column.key)
                if key in SKIPPED or key == "group_id":
                    continue
                if any(fk.column.table.name == "users" for fk in column.foreign_keys):
                    continue
                if key.endswith("membership_id"):
                    if value is not None:
                        values[f"{key.removesuffix('membership_id')}who"] = names.get(value)
                    continue
                if key.endswith("_name") and key.removesuffix("name") + "membership_id" in columns:
                    if value is not None:
                        values[f"{key.removesuffix('name')}who"] = value
                    continue
                if key == "name" and "membership_id" in columns:
                    if value is not None:
                        values["who"] = value
                    continue
                if isinstance(value, uuid.UUID):
                    continue
                values[key] = value
            rows.append(tuple(sorted((k, repr(v)) for k, v in values.items())))
        committee[table.__tablename__] = sorted(rows)
    return committee


def test_committee_round_trips_through_export_and_import(
    db_session: Session, settings: Settings
) -> None:
    """Every table of the committee holds the same minutes in the imported group."""
    account, group = build_committee(db_session, settings)
    # Reminder settings differing from the defaults, so the round trip proves they travel (#842)
    store_reminder_settings(db_session, group, ReminderSettings(True, 5, 7))
    db_session.commit()
    before = fingerprint(db_session, group)
    assert before["committee_settings"] and "True" in repr(before["committee_settings"])
    archive = exported_archive(db_session, settings, account)
    # Responsibles refer to members, and the import links members to memberships of the new group
    # by name; the owners of the new account are those memberships here, named like the responsibles
    owners = [make_user(db_session, name) for name in responsible_names(db_session, group)]

    new_account, notes = import_archive(db_session, settings, archive, owners)
    db_session.commit()

    new = new_groups(db_session, new_account)["Stadtkapelle Beispielstadt"]
    after = fingerprint(db_session, new)
    assert notes == []
    assert {name: len(rows) for name, rows in after.items()} == {
        name: len(rows) for name, rows in before.items()
    }
    for name in before:
        assert after[name] == before[name], name
    imported = db_session.scalars(
        select(CommitteeSignature).where(CommitteeSignature.group_id == new.id)
    ).all()
    assert imported and all(each.signer_name and is_unchanged(each) for each in imported)


def previous_places(meetings: Sequence[CommitteeMeeting]) -> list[int | None]:
    """Tells for each meeting which one of the list it follows.

    The days of the demo depend on today, so no test may count on a place (#1286).

    :param meetings: The meetings of a group.
    :return: Place of the previous one, ``None`` without one.
    """
    places = {meeting.id: place for place, meeting in enumerate(meetings)}
    return [places.get(meeting.previous_meeting_id) for meeting in meetings]


def test_import_keeps_snapshots_numbers_documents_and_the_drawing(
    db_session: Session, settings: Settings
) -> None:
    """Snapshots arrive as written, the chain of meetings is rebuilt and the files follow."""
    account, group = build_committee(db_session, settings)
    old = db_session.scalars(
        select(CommitteeMeeting)
        .where(
            CommitteeMeeting.group_id == group.id, CommitteeMeeting.kind == MeetingKind.COMMITTEE
        )
        .order_by(CommitteeMeeting.day)
    ).all()
    archive = exported_archive(db_session, settings, account)

    new_account, notes = import_archive(db_session, settings, archive, [make_user(db_session)])
    db_session.commit()

    new_group = new_groups(db_session, new_account)["Stadtkapelle Beispielstadt"]
    new = db_session.scalars(
        select(CommitteeMeeting)
        .where(
            CommitteeMeeting.group_id == new_group.id,
            CommitteeMeeting.kind == MeetingKind.COMMITTEE,
        )
        .order_by(CommitteeMeeting.day)
    ).all()
    assert notes == []
    assert [meeting.status for meeting in new] == [meeting.status for meeting in old]
    assert [meeting.snapshot for meeting in new] == [meeting.snapshot for meeting in old]
    assert previous_places(new) == previous_places(old)
    assert any(place is not None for place in previous_places(new))
    # The taken-over meeting (#603) and the flag of its document come along
    assert [meeting.imported for meeting in new] == [meeting.imported for meeting in old]
    (taken_over,) = [meeting for meeting in new if meeting.imported]
    assert taken_over.status == MeetingStatus.FINAL
    assert {meeting.id for meeting in new}.isdisjoint({meeting.id for meeting in old})
    signature = db_session.scalars(
        select(CommitteeSignature).where(CommitteeSignature.group_id == new_group.id)
    ).one()
    assert signature.drawing == DRAWING
    assert signature.signed_by_id is None
    documents = db_session.scalars(
        select(CommitteeDocument).where(CommitteeDocument.group_id == new_group.id)
    ).all()
    document = next(row for row in documents if row.meeting_id == taken_over.id and not row.url)
    assert file_store(settings).size(file_key(document)) is not None
    # The links of the demo meeting come along without a file (#599)
    assert any(row.url for row in documents)


def test_hostile_entries_become_notes_and_the_rest_arrives(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """Broken meetings, items, decisions and signatures are skipped; good ones arrive."""
    committee = {
        "rubrics": ["kaputt", {"id": "r0", "name": ""}, {"id": "r1", "name": "Vorstand"}],
        "seats": [
            {"name": None, "member": None},
            {"name": "Erika Beispiel", "function": "Kassier"},
        ],
        "meetings": [
            "kaputt",
            {"id": "m0", "title": "", "day": "2027-01-01", "status": "final"},
            {"id": "m1", "title": "Ohne Tag", "status": "planned"},
            {"id": "m2", "title": "Null\x00byte", "day": "2027-01-01", "status": "planned"},
            {
                "id": "m3",
                "title": "Sitzung März",
                "day": "2027-03-01",
                "status": "final",
                "starts_at": "19:30",
                "chair": {"member": "unbekannt", "name": "Erika Beispiel"},
                "snapshot": {"attendance": []},
                "sections": [
                    {
                        "id": "s1",
                        "rubric": "r1",
                        "name": "Vorstand",
                        "items": [
                            {"id": "i1", "title": "Probelokal", "outcome": "done"},
                            {"id": "i2", "title": "Falsch", "outcome": "unbekannt"},
                            {"id": "i3", "title": "x" * 500, "outcome": "open"},
                        ],
                    }
                ],
                "decisions": [
                    {
                        "id": "d1",
                        "item": "i1",
                        "year": 2027,
                        "number": 1,
                        "text": "Kaufen!",
                        "result": "accepted",
                        "amount": "120.5",
                    },
                    {
                        "id": "d2",
                        "year": 2027,
                        "number": 1,
                        "text": "Doppelt",
                        "result": "accepted",
                    },
                    {
                        "id": "d3",
                        "year": 2027,
                        "number": 2,
                        "text": "Betrag",
                        "result": "accepted",
                        "amount": "viel",
                    },
                ],
                "tasks": [
                    {
                        "id": "t1",
                        "title": "Vertrag",
                        "status": "open",
                        "assignees": [{"name": "Erika Beispiel", "tentative": True}, {}],
                    },
                    {"id": "t2", "title": "", "status": "open"},
                ],
                "signatures": [
                    {
                        "role": "chair",
                        "kind": "drawn",
                        "name": "Erika Beispiel",
                        "drawing": "<script>alert(1)</script>",
                        "snapshot_sha256": "b" * 64,
                        "signed_at": "2027-03-02T10:00:00+00:00",
                    },
                    {
                        "role": "chair",
                        "kind": "drawn",
                        "name": "Erika Beispiel",
                        "drawing": DRAWING,
                        "snapshot_sha256": "b" * 64,
                        "signed_at": "2027-03-02T10:00:00+00:00",
                    },
                ],
            },
        ],
        "appointments": [
            {"title": "Ohne Tag"},
            {"title": "Fest", "starts_on": "2027-06-01", "origin": "own", "status": "open"},
        ],
        "birthdays": [{"name": "", "day": "2027-01-01"}],
        "documents": [{"meeting": "fremd", "path": "files/x.jpg", "kind": "photo"}],
    }

    new_account, notes = import_groups(
        db_session,
        settings,
        tmp_path,
        [{"slug": "neu", "name": "Neu", "modules": {"ausschuss": committee}}],
    )

    group = db_session.scalars(select(Group).where(Group.account_id == new_account.id)).one()
    meetings = db_session.scalars(
        select(CommitteeMeeting).where(CommitteeMeeting.group_id == group.id)
    ).all()
    assert [meeting.title for meeting in meetings] == ["Sitzung März"]
    assert meetings[0].chair_name == "Erika Beispiel"
    assert meetings[0].chair_membership_id is None
    assert meetings[0].snapshot == {"attendance": []}
    titles = set(
        db_session.scalars(select(CommitteeItem.title).where(CommitteeItem.group_id == group.id))
    )
    assert titles == {"Probelokal"}
    signatures = db_session.scalars(
        select(CommitteeSignature).where(CommitteeSignature.group_id == group.id)
    ).all()
    assert [signature.drawing for signature in signatures] == [DRAWING]
    assert any("Doppelt" in note for note in notes)
    assert any("Dokument" in note for note in notes)
    assert all(len(note) < 400 for note in notes)


def test_imported_links_obey_the_scheme_and_the_limit_of_a_meeting(
    db_session: Session,
    settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A ``javascript:`` link, a link to an item of another meeting and links over the limit are
    skipped with a note; the good links arrive (#599)."""
    monkeypatch.setattr("tutti.modules.ausschuss.transfer.MAX_DOCUMENTS", 2)
    section = lambda number: {  # noqa: E731
        "id": f"s{number}",
        "name": "Vorstand",
        "items": [{"id": f"i{number}", "title": f"Punkt {number}", "outcome": "open"}],
    }
    committee = {
        "meetings": [
            {
                "id": "ma",
                "title": "A",
                "day": "2027-03-01",
                "status": "planned",
                "sections": [section(1)],
            },
            {
                "id": "mb",
                "title": "B",
                "day": "2027-04-01",
                "status": "planned",
                "sections": [section(2)],
            },
        ],
        "documents": [
            {"meeting": "ma", "url": "javascript:alert(1)"},
            {"meeting": "ma", "url": "https://example.org/fremd", "item": "i2"},
            {"meeting": "ma", "url": "https://example.org/eins"},
            {"meeting": "ma", "url": "https://example.org/zwei", "item": "i1"},
            {"meeting": "ma", "url": "https://example.org/drei"},
            {"meeting": "mb", "url": "https://example.org/b"},
        ],
    }

    new_account, notes = import_groups(
        db_session,
        settings,
        tmp_path,
        [{"slug": "neu", "name": "Neu", "modules": {"ausschuss": committee}}],
    )

    group = db_session.scalars(select(Group).where(Group.account_id == new_account.id)).one()
    rows = db_session.scalars(
        select(CommitteeDocument).where(CommitteeDocument.group_id == group.id)
    ).all()
    assert sorted(row.url for row in rows) == [
        "https://example.org/b",
        "https://example.org/eins",
        "https://example.org/zwei",
    ]
    assert all(row.stored_name == "" and row.size_bytes == 0 for row in rows)
    assert any("Dokument" in note for note in notes)


def test_deleting_the_account_removes_the_committee_and_its_files(
    db_session: Session, settings: Settings
) -> None:
    """The committee of every group goes with the account, the document files after the commit."""
    account, group = build_committee(db_session, settings)
    store = file_store(settings)
    keys = [
        file_key(document)
        for document in db_session.scalars(
            select(CommitteeDocument).where(CommitteeDocument.group_id == group.id)
        )
        if not document.url
    ]
    assert keys and all(store.size(key) is not None for key in keys)
    account.state = AccountState.DELETION
    group_id = group.id
    db_session.add(CommitteeStoredId(group_id=group_id, stored_id=uuid.uuid4()))
    db_session.commit()

    delete_account(db_session, settings, account, account.name)

    for table in [*COMMITTEE_TABLES, CommitteeStoredId, CommitteeSyncDeletion]:
        assert not db_session.scalars(select(table).where(table.group_id == group_id)).all()
    assert all(store.size(key) is None for key in keys)


def test_a_member_who_leaves_keeps_their_name_in_the_minutes(
    db_session: Session, settings: Settings
) -> None:
    """Seat, attendance, chair, assignee and signature turn into the name of the member."""
    from tutti.models import (
        CommitteeAttendance,
        CommitteeSeat,
        CommitteeTask,
        CommitteeTaskAssignee,
    )

    _account, group = build_committee(db_session, settings)
    member = db_session.scalars(
        select(Membership)
        .join(User, User.id == Membership.user_id)
        .where(Membership.group_id == group.id, User.display_name == "Clara Probe")
    ).one()
    # The first member of the seed chairs meetings and signed as chair; the seed seats members
    # only when they may read the module, so the seat is added here
    name = db_session.get(User, member.user_id).display_name
    db_session.add(
        CommitteeSeat(group_id=group.id, membership_id=member.id, function="Schriftführung")
    )
    db_session.commit()
    meeting = db_session.scalars(
        select(CommitteeMeeting).where(CommitteeMeeting.chair_membership_id == member.id)
    ).first()
    tasks = db_session.scalars(
        select(CommitteeTaskAssignee).where(CommitteeTaskAssignee.membership_id == member.id)
    ).all()
    seq_before = db_session.scalar(
        select(CommitteeMeeting.change_seq).where(CommitteeMeeting.id == meeting.id)
    )
    assert tasks

    db_session.delete(member)
    db_session.commit()
    db_session.expire_all()

    assert db_session.get(CommitteeMeeting, meeting.id).chair_name == name
    assert db_session.get(CommitteeMeeting, meeting.id).chair_membership_id is None
    assert db_session.get(CommitteeMeeting, meeting.id).change_seq > seq_before
    assert all(db_session.get(CommitteeTaskAssignee, each.id).name == name for each in tasks)
    assert db_session.get(CommitteeTask, tasks[0].task_id).change_seq > 0
    seats = db_session.scalars(select(CommitteeSeat).where(CommitteeSeat.name == name)).all()
    attendances = db_session.scalars(
        select(CommitteeAttendance).where(CommitteeAttendance.name == name)
    ).all()
    signature = db_session.scalars(
        select(CommitteeSignature).where(CommitteeSignature.group_id == group.id)
    ).one()
    assert seats and attendances
    assert signature.name == name and signature.membership_id is None


def import_committee(
    db: Session, settings: Settings, tmp_path: Path, committee: dict[str, Any]
) -> tuple[Group, list[str]]:
    """Imports one group with the given committee part of the archive.

    :param db: Database session of the test.
    :param settings: Settings with the file store.
    :param tmp_path: Folder for the archive.
    :param committee: The part ``modules.ausschuss`` of the group.
    :return: The new group and the notes of the import.
    """
    account, notes = import_groups(
        db,
        settings,
        tmp_path,
        [{"slug": "neu", "name": "Neu", "modules": {"ausschuss": committee}}],
    )
    return db.scalars(select(Group).where(Group.account_id == account.id)).one(), notes


def test_an_office_without_an_id_and_a_seat_without_an_office_link_nothing(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """No id means no entry in the lookup, so a seat that names no office never lands on one."""
    committee = {
        "offices": [{"name": "Ohne Kennung"}],
        "seats": [
            {"name": "Anna Beispiel", "function": "Kassier"},
            {"name": "Berta Muster", "office": "None"},
        ],
    }

    group, _notes = import_committee(db_session, settings, tmp_path, committee)

    offices = db_session.scalars(
        select(CommitteeOffice).where(CommitteeOffice.group_id == group.id)
    ).all()
    seats = db_session.scalars(
        select(CommitteeSeat).where(CommitteeSeat.group_id == group.id)
    ).all()
    assert [office.name for office in offices] == ["Ohne Kennung"]
    assert len(seats) == 2
    assert {seat.office_id for seat in seats} == {None}


def test_import_takes_texts_up_to_the_limit_of_the_services(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """A preparation of 30 000 characters is allowed by the services and arrives whole."""
    text = "a" * 30_000
    committee = {
        "meetings": [
            {
                "id": "m1",
                "title": "Sitzung",
                "day": "2027-03-01",
                "status": "planned",
                "sections": [
                    {
                        "id": "s1",
                        "name": "Vorstand",
                        "items": [
                            {"id": "i1", "title": "Lang", "outcome": "open", "preparation": text}
                        ],
                    }
                ],
            }
        ]
    }

    group, notes = import_committee(db_session, settings, tmp_path, committee)

    item = db_session.scalars(select(CommitteeItem).where(CommitteeItem.group_id == group.id)).one()
    assert item.preparation == text
    assert notes == []


def test_entries_of_a_skipped_item_are_skipped_too(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """A decision and a task of a confidential item that was not imported must not arrive."""
    committee = {
        "meetings": [
            {
                "id": "m1",
                "title": "Sitzung",
                "day": "2027-03-01",
                "status": "planned",
                "sections": [
                    {
                        "id": "s1",
                        "name": "Vorstand",
                        "items": [
                            {
                                "id": "i1",
                                "title": "x" * 500,
                                "outcome": "open",
                                "confidential": True,
                            }
                        ],
                    }
                ],
                "decisions": [
                    {
                        "id": "d1",
                        "item": "i1",
                        "year": 2027,
                        "number": 1,
                        "text": "Geheim",
                        "result": "accepted",
                    },
                    {
                        "id": "d2",
                        "year": 2027,
                        "number": 2,
                        "text": "Offen",
                        "result": "accepted",
                    },
                ],
                "tasks": [
                    {"id": "t1", "item": "i1", "title": "Geheim", "status": "open"},
                    {"id": "t2", "title": "Offen", "status": "open"},
                ],
            }
        ]
    }

    group, notes = import_committee(db_session, settings, tmp_path, committee)

    assert (
        db_session.scalars(select(CommitteeItem).where(CommitteeItem.group_id == group.id)).all()
        == []
    )
    decisions = db_session.scalars(
        select(CommitteeDecision).where(CommitteeDecision.group_id == group.id)
    ).all()
    tasks = db_session.scalars(
        select(CommitteeTask).where(CommitteeTask.group_id == group.id)
    ).all()
    assert [decision.text for decision in decisions] == ["Offen"]
    assert [task.title for task in tasks] == ["Offen"]
    assert any("Beschluss" in note and "Punkt" in note for note in notes)
    assert any("Aufgabe" in note and "Punkt" in note for note in notes)


def test_an_oversized_snapshot_is_left_out_with_a_note(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """The meeting arrives, its snapshot does not."""
    committee = {
        "meetings": [
            {
                "id": "m1",
                "title": "Sitzung",
                "day": "2027-03-01",
                "status": "review",
                "snapshot": {"blob": "x" * 3_000_000},
            }
        ]
    }

    group, notes = import_committee(db_session, settings, tmp_path, committee)

    meeting = db_session.scalars(
        select(CommitteeMeeting).where(CommitteeMeeting.group_id == group.id)
    ).one()
    assert meeting.snapshot is None
    assert any("zu groß" in note for note in notes)


def test_a_second_default_template_loses_the_mark_with_a_note(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """Only one template per group may be the default; the import keeps both, with one mark."""
    committee = {
        "templates": [
            {"id": "t1", "name": "Vorstand", "is_default": True},
            {"id": "t2", "name": "Jahresversammlung", "is_default": True},
        ]
    }

    group, notes = import_committee(db_session, settings, tmp_path, committee)

    templates = db_session.scalars(
        select(CommitteeTemplate).where(CommitteeTemplate.group_id == group.id)
    ).all()
    assert sorted(template.name for template in templates) == ["Jahresversammlung", "Vorstand"]
    assert [template.name for template in templates if template.is_default] == ["Vorstand"]
    assert any("Jahresversammlung" in note for note in notes)


def test_hostile_bylaws_become_notes_and_the_rest_arrives(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """A second statute, an unknown status, a double draft and an outline that breaks the rules
    (empty paragraph, doubled or missing number) are skipped."""
    section = {"number": "1", "heading": "Name", "paragraphs": [{"number": "1", "text": "Text."}]}
    committee = {
        "bylaws": [
            {
                "id": "b1",
                "kind": "statute",
                "title": "Satzung",
                "versions": [
                    {"id": "v1", "status": "draft", "label": "Entwurf A", "sections": [section]},
                    {"id": "v2", "status": "draft", "label": "Entwurf B", "sections": [section]},
                    {"id": "v3", "status": "bogus", "label": "Kaputt", "sections": []},
                    {
                        "id": "v4",
                        "status": "in_force",
                        "label": "Ohne Tag",
                        "adopted_on": "2020-01-01",
                        "sections": [],
                    },
                    {
                        "id": "v5",
                        "status": "draft",
                        "label": "Leerer Absatz",
                        "sections": [{"number": "1", "paragraphs": [{"text": ""}]}],
                    },
                    {
                        "id": "v6",
                        "status": "superseded",
                        "label": "Doppelte Nummer",
                        "adopted_on": "2020-01-01",
                        "in_force_from": "2020-02-01",
                        "sections": [section, section],
                    },
                    {
                        "id": "v7",
                        "status": "superseded",
                        "label": "Doppelter Absatz",
                        "adopted_on": "2020-01-01",
                        "in_force_from": "2020-02-01",
                        "sections": [
                            {
                                "number": "2",
                                "paragraphs": [
                                    {"number": "1", "text": "Eins."},
                                    {"number": "1", "text": "Noch eins."},
                                ],
                            }
                        ],
                    },
                    {
                        "id": "v8",
                        "status": "superseded",
                        "label": "Ohne Nummer",
                        "adopted_on": "2020-01-01",
                        "in_force_from": "2020-02-01",
                        "sections": [{"number": "  ", "paragraphs": [{"text": "Text."}]}],
                    },
                ],
            },
            {"id": "b2", "kind": "statute", "title": "Zweite Satzung", "versions": []},
            {"id": "b3", "kind": "fees", "title": "Beiträge", "versions": []},
            "kein Objekt",
        ]
    }

    group, notes = import_committee(db_session, settings, tmp_path, committee)

    titles = db_session.scalars(
        select(CommitteeBylaw.title).where(CommitteeBylaw.group_id == group.id)
    ).all()
    versions = db_session.scalars(
        select(CommitteeBylawVersion.label).where(CommitteeBylawVersion.group_id == group.id)
    ).all()
    assert sorted(titles) == ["Beiträge", "Satzung"]
    assert versions == ["Entwurf A"]
    joined = "\n".join(notes)
    for skipped in (
        "Zweite Satzung",
        "Entwurf B",
        "Kaputt",
        "Ohne Tag",
        "Leerer Absatz",
        "Doppelte Nummer",
        "Doppelter Absatz",
        "Ohne Nummer",
    ):
        assert skipped in joined


def _linked_appointment_group(db: Session) -> tuple[Account, Group, uuid.UUID]:
    """Creates a group with an invitation that names a project of the organisation.

    :param db: Database session of the test.
    :return: The account, the group and the id of the project.
    """
    from tests.factories import make_project
    from tutti.models import AppointmentOrigin, AppointmentStatus
    from tutti.modules.ausschuss.appointments import AppointmentValues, create_appointment

    owner = make_user(db, "Besitzerin")
    account = second_account(db, owner, "Stadtkapelle Beispielstadt")
    group = make_group(db, "beispielstadt", "Stadtkapelle Beispielstadt", account)
    group.enabled_modules = [module.key for module in MODULES]
    project = make_project(db, group, "Sommerfest")
    create_appointment(
        db,
        group,
        AppointmentValues(
            title="Fest",
            starts_on=datetime(2027, 6, 5).date(),
            origin=AppointmentOrigin.INVITATION,
            status=AppointmentStatus.ACCEPTED,
            reply_sent=True,
            project_id=project.id,
        ),
        may_link_project=True,
    )
    db.commit()
    return account, group, project.id


def test_appointment_link_points_to_the_imported_project(
    db_session: Session, settings: Settings
) -> None:
    """After an import the link names the new project, not the one of the old installation."""
    from tutti.models import PlanningProject

    account, group, old_project = _linked_appointment_group(db_session)
    archive = exported_archive(db_session, settings, account)

    new_account, _notes = import_archive(db_session, settings, archive, [make_user(db_session)])
    db_session.commit()

    new = new_groups(db_session, new_account)["Stadtkapelle Beispielstadt"]
    appointment = db_session.scalars(
        select(CommitteeAppointment).where(CommitteeAppointment.group_id == new.id)
    ).one()
    imported = db_session.scalars(
        select(PlanningProject).where(PlanningProject.group_id == new.id)
    ).one()
    assert appointment.link_id == imported.id != old_project
    assert appointment.reply_sent is True


def test_appointment_link_drops_without_the_organisation_in_the_archive(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """An export without the organisation leaves no dangling link; a stray ``reply_sent`` goes."""
    import json
    import zipfile

    from tests.test_account_inventory import write_archive

    account, _group, _project = _linked_appointment_group(db_session)
    archive = exported_archive(db_session, settings, account)
    with zipfile.ZipFile(archive) as opened:
        document = json.loads(opened.read("export.json"))
    modules = document["groups"][0]["modules"]
    modules.pop("organisation")
    # Not an invitation that was decided: the answer must not survive the import
    modules["ausschuss"]["appointments"][0].update(origin="own", status="accepted")
    hand_made = write_archive(tmp_path / "ohne.zip", document["version"], [document["groups"][0]])
    with zipfile.ZipFile(hand_made, "w") as rewritten:
        rewritten.writestr("export.json", json.dumps(document))

    new_account, _notes = import_archive(db_session, settings, hand_made, [make_user(db_session)])
    db_session.commit()

    new = new_groups(db_session, new_account)["Stadtkapelle Beispielstadt"]
    appointment = db_session.scalars(
        select(CommitteeAppointment).where(CommitteeAppointment.group_id == new.id)
    ).one()
    assert (appointment.link_id, appointment.link_kind) == (None, None)
    assert appointment.reply_sent is False


def _references(db: Session, group: Group) -> dict[str, Any]:
    """Describes the numbers and references of a committee by names, not by ids.

    :param db: Database session of the test.
    :param group: The group.
    :return: Meetings with their predecessor, decisions with number, item and replacement, tasks
        with item and hand-over target, items with their topic.
    """
    meetings = {
        m.id: m
        for m in db.scalars(select(CommitteeMeeting).where(CommitteeMeeting.group_id == group.id))
    }
    items = {
        i.id: i for i in db.scalars(select(CommitteeItem).where(CommitteeItem.group_id == group.id))
    }
    topics = {
        t.id: t.title
        for t in db.scalars(select(CommitteeTopic).where(CommitteeTopic.group_id == group.id))
    }
    decisions = {
        d.id: d
        for d in db.scalars(select(CommitteeDecision).where(CommitteeDecision.group_id == group.id))
    }
    planning = {
        t.id: t.title
        for t in db.scalars(select(PlanningTask).where(PlanningTask.group_id == group.id))
    }

    def number(decision: CommitteeDecision | None) -> str | None:
        """Gives the number of a decision as ``YYYY-NNN``."""
        return f"{decision.year}-{decision.number:03d}" if decision and decision.number else None

    return {
        "meetings": sorted(
            (
                m.day.isoformat(),
                m.title,
                meetings[m.previous_meeting_id].title if m.previous_meeting_id else None,
            )
            for m in meetings.values()
        ),
        "decisions": sorted(
            (
                number(d) or "",
                d.text,
                meetings[d.meeting_id].title,
                items[d.item_id].title if d.item_id else None,
                decisions[d.replaced_by_id].text if d.replaced_by_id else None,
            )
            for d in decisions.values()
        ),
        "tasks": sorted(
            (
                t.title,
                items[t.item_id].title if t.item_id else None,
                t.handover_kind,
                planning.get(t.handover_id),
            )
            for t in db.scalars(select(CommitteeTask).where(CommitteeTask.group_id == group.id))
        ),
        "items": sorted((i.title, topics.get(i.topic_id)) for i in items.values()),
    }


def test_numbers_and_references_survive_the_round_trip(
    db_session: Session, settings: Settings
) -> None:
    """Same meetings, decision numbers and references (replaced, task to item, topic, hand-over)."""
    from tests.factories import make_project
    from tutti.modules.ausschuss.handover import hand_over_to
    from tutti.modules.organisation import MODULE as ORGANISATION

    account, group = build_committee(db_session, settings)
    project = make_project(db_session, group, "Sommerfest")
    owner = account.owners[0]
    task = db_session.scalars(
        select(CommitteeTask)
        .where(CommitteeTask.group_id == group.id, CommitteeTask.status == CommitteeTaskStatus.OPEN)
        .order_by(CommitteeTask.title)
    ).first()
    assert task is not None
    hand_over_to(
        db_session,
        SimpleNamespace(group=group, user=owner),  # type: ignore[arg-type]
        ORGANISATION.task_target,  # type: ignore[arg-type]
        task,
        project.id,
    )
    db_session.commit()
    before = _references(db_session, group)
    # The test means something only when the references exist
    assert any(row[0] and row[4] for row in before["decisions"])
    assert any(row[1] for row in before["tasks"])
    assert any(row[1] for row in before["items"])
    assert any(row[3] for row in before["tasks"])
    assert any(row[2] for row in before["meetings"])
    archive = exported_archive(db_session, settings, account)

    new_account, notes = import_archive(db_session, settings, archive, [make_user(db_session)])
    db_session.commit()

    new = new_groups(db_session, new_account)["Stadtkapelle Beispielstadt"]
    assert notes == []
    assert _references(db_session, new) == before


def test_export_has_a_table_of_decisions_and_no_deletion_records(
    db_session: Session, settings: Settings
) -> None:
    """The CSV lists every decision with its number and replacement; sync records stay out."""
    import csv
    import io
    import json
    import zipfile

    account, group = build_committee(db_session, settings)
    archive = exported_archive(db_session, settings, account)

    with zipfile.ZipFile(archive) as opened:
        table = opened.read("metadata/ausschuss-beschluesse.csv").decode("utf-8-sig")
        exported = json.loads(opened.read("export.json"))
    rows = list(csv.reader(io.StringIO(table), delimiter=";"))
    count = db_session.scalar(
        select(func.count())
        .select_from(CommitteeDecision)
        .where(CommitteeDecision.group_id == group.id)
    )
    assert rows[0][:3] == ["Gruppe", "Nummer", "Sitzung"]
    assert len(rows) - 1 == count
    assert any(re.fullmatch(r"\d{4}-\d{3}", row[1]) for row in rows[1:])
    assert "deletions" not in json.dumps(exported["groups"][0]["modules"]["ausschuss"])


def test_decision_table_names_the_number_of_the_replacement_and_marks_confidential() -> None:
    """A replaced decision names the number of its successor; confidential items are marked."""
    from tutti.modules.ausschuss.transfer import decision_csv_rows

    def decision(name: str, number: int | None, item: str, replaced: str | None) -> dict:
        """Builds a decision of the export."""
        return {
            "id": name, "item": item, "year": 2030, "number": number, "text": name,
            "result": "accepted", "votes_yes": None, "votes_no": None, "votes_abstain": None,
            "amount": None, "condition": None, "replaced_by": replaced,
        }  # fmt: skip

    data = {
        "meetings": [
            {
                "title": "Sitzung",
                "day": "2030-01-10",
                "sections": [
                    {
                        "items": [
                            {"id": "a", "confidential": False},
                            {"id": "b", "confidential": True},
                        ]
                    }
                ],
                "decisions": [decision("alt", 1, "a", "neu"), decision("neu", 7, "b", None)],
            }
        ]
    }

    rows = decision_csv_rows("Gruppe", data)

    assert [(row[1], row[11], row[12]) for row in rows] == [
        ("2030-001", "2030-007", "nein"),
        ("2030-007", "", "ja"),
    ]
    # The result is German like the flag, not the value of the database
    assert {row[5] for row in rows} == {"angenommen"}
    data["meetings"][0]["decisions"][1]["result"] = "rejected"
    assert decision_csv_rows("Gruppe", data)[1][5] == "abgelehnt"


def test_a_handover_without_its_target_in_the_archive_drops_with_a_note() -> None:
    """No organisation in the archive or a foreign kind: no reference, a note names the task."""
    from tutti.modules.ausschuss.transfer import HANDOVER_KIND, _handover

    target_id = uuid.uuid4()
    run = SimpleNamespace(notes=[], objects={(HANDOVER_KIND, "p1"): target_id})

    found = _handover(run, {"handover": {"kind": HANDOVER_KIND, "id": "p1"}}, "Aufgabe")
    assert found == (HANDOVER_KIND, target_id)
    assert run.notes == []

    for handover in (
        {"kind": HANDOVER_KIND, "id": "fehlt"},  # organisation missing from the archive
        {"kind": "fremd", "id": "p1"},  # a kind of another table
    ):
        run.notes.clear()
        assert _handover(run, {"handover": handover}, "Aufgabe") is None
        assert len(run.notes) == 1
        assert "Das Ziel der Übergabe fehlt im Archiv" in run.notes[0]
        assert "Aufgabe" in run.notes[0]


# --- Links of the minutes to projects (#772) ----------------------------------------------------


def _group_with_project_links(db: Session) -> tuple[Account, Group, uuid.UUID, uuid.UUID]:
    """Creates a group whose item and decision name a project of the archive and one it lacks.

    :param db: Database session of the test.
    :return: The account, the group, the id of the project in the archive and the id of one
        that is not.
    """
    from tests.factories import (
        make_committee_item,
        make_committee_meeting,
        make_committee_section,
        make_project,
    )
    from tutti.modules.ausschuss.decisions import DecisionValues, create_decision

    owner = make_user(db, "Besitzerin")
    account = second_account(db, owner, "Stadtkapelle Beispielstadt")
    group = make_group(db, "beispielstadt", "Stadtkapelle Beispielstadt", account)
    group.enabled_modules = [module.key for module in MODULES]
    project = make_project(db, group, "Sommerfest")
    missing = uuid.uuid4()
    meeting = make_committee_meeting(db, group)
    item = make_committee_item(db, group, make_committee_section(db, group, meeting), "Fest")
    decision = create_decision(db, group, meeting, DecisionValues(text="Das Fest findet statt."))
    for ref_id, label in ((project.id, "Sommerfest"), (missing, "Gelöschtes Fest")):
        db.add(
            CommitteeItemLink(
                group_id=group.id,
                item_id=item.id,
                kind="organisation.project",
                ref_id=ref_id,
                label=label,
            )
        )
        db.add(
            CommitteeDecisionLink(
                group_id=group.id,
                decision_id=decision.id,
                kind="organisation.project",
                ref_id=ref_id,
                label=label,
            )
        )
    db.commit()
    return account, group, project.id, missing


def test_links_of_items_and_decisions_follow_the_project_into_the_import(
    db_session: Session, settings: Settings
) -> None:
    """A project in the archive is mapped to the imported one; one without is "gone"."""
    from tutti.models import PlanningProject

    account, _group, old_project, missing = _group_with_project_links(db_session)
    archive = exported_archive(db_session, settings, account)

    new_account, notes = import_archive(db_session, settings, archive, [make_user(db_session)])
    db_session.commit()

    new = new_groups(db_session, new_account)["Stadtkapelle Beispielstadt"]
    imported = db_session.scalars(
        select(PlanningProject).where(PlanningProject.group_id == new.id)
    ).one()
    assert notes == []
    for table in (CommitteeItemLink, CommitteeDecisionLink):
        links = {
            each.label: each.ref_id
            for each in db_session.scalars(select(table).where(table.group_id == new.id))
        }
        assert links["Sommerfest"] == imported.id != old_project
        # No project of the archive stands behind it: the id exists nowhere, the title stays
        assert links["Gelöschtes Fest"] not in (imported.id, missing, old_project)
        assert links["Gelöschtes Fest"] not in db_session.scalars(select(PlanningProject.id)).all()


def _rewritten(db: Session, settings: Settings, account: Account, tmp_path: Path, change) -> Path:  # noqa: ANN001
    """Exports an account and writes the archive again after ``change`` altered its JSON.

    :param db: Database session of the test.
    :param settings: Settings of the test.
    :param account: The account to export.
    :param tmp_path: Folder for the new archive.
    :param change: Function that gets the ``export.json`` document and changes it in place.
    :return: Path of the new archive.
    """
    import json
    import zipfile

    from tests.test_account_inventory import write_archive

    archive = exported_archive(db, settings, account)
    with zipfile.ZipFile(archive) as opened:
        document = json.loads(opened.read("export.json"))
    change(document)
    hand_made = write_archive(tmp_path / "links.zip", document["version"], document["groups"])
    with zipfile.ZipFile(hand_made, "w") as rewritten:
        rewritten.writestr("export.json", json.dumps(document))
    return hand_made


def test_a_state_an_archive_cannot_read_is_dropped_and_the_lists_still_answer(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """A broken ``status_snapshot`` does not come in; the link stays and nothing returns a 500."""
    from tutti.modules.ausschuss.project_links import LinkView
    from tutti.modules.ausschuss.project_links_out import link_out

    account, _group, _project, _missing = _group_with_project_links(db_session)
    good = ProjectStand(
        project_id=uuid.uuid4(), name="Sommerfest", status="planning", status_label="Planung"
    ).to_json()

    def change(document: dict[str, Any]) -> None:
        """Gives the links of the meeting a readable state, a broken one and an odd one."""
        meeting = document["groups"][0]["modules"]["ausschuss"]["meetings"][0]
        # The order of the links in the archive is not fixed, so pick them by label
        by_label = {each["label"]: each for each in meeting["links"]}
        first, second = by_label["Sommerfest"], by_label["Gelöschtes Fest"]
        first.update(status_snapshot=good, taken_at="2027-05-12T10:00:00+00:00")
        second.update(status_snapshot={"project_id": "nix", "checklists": [1]}, taken_at="x")

    source = _rewritten(db_session, settings, account, tmp_path, change)

    new_account, _notes = import_archive(db_session, settings, source, [make_user(db_session)])
    db_session.commit()

    new = new_groups(db_session, new_account)["Stadtkapelle Beispielstadt"]
    links = {
        each.label: each
        for each in db_session.scalars(
            select(CommitteeItemLink).where(CommitteeItemLink.group_id == new.id)
        )
    }
    assert links["Sommerfest"].status_snapshot == good
    assert links["Gelöschtes Fest"].status_snapshot is None
    assert links["Gelöschtes Fest"].taken_at is None
    # A state that slipped into the table anyway (an older import) must not fail the answer
    broken = links["Gelöschtes Fest"]
    broken.status_snapshot = {"project_id": "nix", "checklists": [1]}
    answer = link_out(LinkView(broken, shown=True, project=None, gone=True))
    assert answer.adopted is None and answer.label == "Gelöschtes Fest"


SECRET = "Kündigung Dirigent"
SECRET_DECISION = "Abfindung zahlen"
SECRET_TOPIC = "Streit im Register"


def _group_with_reopened_minutes(db: Session) -> tuple[Account, Group]:
    """Creates a group whose minutes were closed, opened again and closed once more (#1118).

    Nothing is confidential. Both stored minutes name an item with its topic and decision, a
    second item, and two topics that wait for a meeting.

    :param db: Database session of the test, committed.
    :return: The account and the group.
    """
    owner = make_user(db, "Besitzerin")
    account = second_account(db, owner, "Stadtkapelle Beispielstadt")
    group = make_group(db, "beispielstadt", "Stadtkapelle Beispielstadt", account)
    group.enabled_modules = [module.key for module in MODULES]
    meeting = make_committee_meeting(db, group, date(2026, 11, 3))
    section = make_committee_section(db, group, meeting)
    item = make_committee_item(db, group, section, SECRET)
    item.topic_id = make_committee_topic(db, group, SECRET).id
    make_committee_item(db, group, section, "Notenschrank")
    make_committee_topic(db, group, SECRET_TOPIC)
    make_committee_topic(db, group, "Neue Uniformen")
    start_meeting(db, meeting)
    create_decision(db, group, meeting, DecisionValues(text=SECRET_DECISION, item_id=item.id))
    submit_for_review(db, meeting)
    close_meeting(db, meeting, owner, require_signatures=False)
    reopen_meeting(db, meeting, "Tippfehler")
    close_meeting(db, meeting, owner, require_signatures=False)
    db.commit()
    return account, group


def _moved(db: Session, settings: Settings, account: Account) -> tuple[Account, Group]:
    """Exports an account and imports it as a new one.

    :param db: Database session of the test, committed.
    :param settings: Settings with the file store.
    :param account: The account to export.
    :return: The new account and its group.
    """
    # The import switches the accounting on, whose export reads the settings of the session
    db.info[SETTINGS] = settings
    archive = exported_archive(db, settings, account)
    new_account, notes = import_archive(db, settings, archive, [make_user(db)])
    db.commit()
    # Books that exist already do not come a second time
    assert [note for note in notes if "Buchhaltung" not in note] == []
    return new_account, new_groups(db, new_account)["Stadtkapelle Beispielstadt"]


def _flag(db: Session, group: Group, title: str) -> CommitteeTopic:
    """Sets a topic with its items confidential, the way the services do.

    :param db: Database session of the test, committed.
    :param group: The group.
    :param title: Title of the topic.
    :return: The topic.
    """
    topic = db.scalars(
        select(CommitteeTopic).where(
            CommitteeTopic.group_id == group.id, CommitteeTopic.title == title
        )
    ).one()
    lock_affected(db, group.id, topic_id=topic.id, item_id=None)
    make_topic_confidential(db, topic.id)
    db.commit()
    return topic


def _stored_minutes(db: Session, group: Group, can_confidential: bool = False) -> list[str]:
    """Reads the stored minutes of a group as a reader gets them: the earlier version, then today's.

    :param db: Database session of the test.
    :param group: The group.
    :param can_confidential: Whether the reader may read confidential items.
    :return: Both documents as text.
    """
    snapshots = [
        db.scalars(
            select(table.snapshot).where(table.group_id == group.id, table.snapshot.is_not(None))
        ).one()
        for table in (CommitteeMeetingVersion, CommitteeMeeting)
    ]
    return [
        repr(document_of_snapshot(db, group.id, snapshot, can_confidential))
        for snapshot in snapshots
    ]


def test_imported_minutes_hide_what_was_flagged_before_the_export(
    db_session: Session, settings: Settings
) -> None:
    """The flag came after closing; the new ids of the import do not bring the text back (#1118)."""
    account, group = _group_with_reopened_minutes(db_session)
    _flag(db_session, group, SECRET)
    _flag(db_session, group, SECRET_TOPIC)

    _account, new = _moved(db_session, settings, account)

    for text in _stored_minutes(db_session, new):
        assert SECRET not in text and SECRET_DECISION not in text and SECRET_TOPIC not in text
        assert "Notenschrank" in text and "Neue Uniformen" in text
    for text in _stored_minutes(db_session, new, can_confidential=True):
        assert SECRET in text and SECRET_DECISION in text and SECRET_TOPIC in text


def test_imported_minutes_follow_a_flag_set_after_the_import(
    db_session: Session, settings: Settings
) -> None:
    """Set and taken away again in the new account, the flag reaches the imported minutes."""
    account, _group = _group_with_reopened_minutes(db_session)
    _account, new = _moved(db_session, settings, account)
    assert all(SECRET in text for text in _stored_minutes(db_session, new))
    meeting = db_session.scalars(
        select(CommitteeMeeting).where(CommitteeMeeting.group_id == new.id)
    ).one()
    before = meeting.change_seq

    topic = _flag(db_session, new, SECRET)

    db_session.refresh(meeting)
    assert meeting.change_seq > before
    assert all(SECRET not in text for text in _stored_minutes(db_session, new))
    # Only the topic opens by hand; its item in closed minutes follows, nobody could change it
    topic.confidential = False
    db_session.flush()
    open_closed_items(db_session, topic.id)
    db_session.commit()
    assert all(SECRET in text for text in _stored_minutes(db_session, new))


def test_topics_at_the_end_of_imported_minutes_name_the_topic_of_today(
    db_session: Session, settings: Settings
) -> None:
    """They were gone after an import; now they are there and link to the imported topic."""
    account, _group = _group_with_reopened_minutes(db_session)
    _account, new = _moved(db_session, settings, account)

    snapshot = db_session.scalars(
        select(CommitteeMeeting.snapshot).where(CommitteeMeeting.group_id == new.id)
    ).one()
    document = document_of_snapshot(db_session, new.id, snapshot, False)

    ids = {each["title"]: each["id"] for each in document["wanted_topics"]}
    topics = db_session.execute(
        select(CommitteeTopic.title, CommitteeTopic.id).where(CommitteeTopic.group_id == new.id)
    )
    assert len(ids) == 3
    assert ids == {title: str(topic_id) for title, topic_id in topics}


def test_a_deleted_confidential_item_stays_hidden_after_two_imports(
    db_session: Session, settings: Settings
) -> None:
    """Nothing stands behind the id any more, and still it must not show, in no account."""
    account, group = _group_with_reopened_minutes(db_session)
    topic = _flag(db_session, group, SECRET)
    meeting = db_session.scalars(
        select(CommitteeMeeting).where(CommitteeMeeting.group_id == group.id)
    ).one()
    reopen_meeting(db_session, meeting, "Punkt muss weg")
    item = db_session.scalars(select(CommitteeItem).where(CommitteeItem.topic_id == topic.id)).one()
    # A numbered decision cannot go; without its item it is no longer confidential
    db_session.scalars(
        select(CommitteeDecision).where(CommitteeDecision.item_id == item.id)
    ).one().item_id = None
    db_session.flush()
    delete_item(db_session, item)
    delete_topic(db_session, topic)
    db_session.commit()

    for _round in range(2):
        account, group = _moved(db_session, settings, account)
        documents = [
            repr(document_of_snapshot(db_session, group.id, snapshot, False))
            for snapshot in db_session.scalars(
                select(CommitteeMeetingVersion.snapshot).where(
                    CommitteeMeetingVersion.group_id == group.id
                )
            )
        ]
        assert len(documents) == 2
        for text in documents:
            assert SECRET not in text
            assert "Notenschrank" in text


def test_a_flag_reaches_minutes_that_came_through_two_imports(
    db_session: Session, settings: Settings
) -> None:
    """The minutes name the ids of the first account; the second export passes the pairs on."""
    account, _group = _group_with_reopened_minutes(db_session)
    account, _group = _moved(db_session, settings, account)
    _account, new = _moved(db_session, settings, account)

    _flag(db_session, new, SECRET)

    assert all(SECRET not in text for text in _stored_minutes(db_session, new))


def test_broken_pairs_of_ids_in_an_archive_are_left_out(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """A pair without a readable id or without its object is skipped, the rest arrives."""
    account, _group = _group_with_reopened_minutes(db_session)

    def change(document: dict[str, Any]) -> None:
        """Puts broken pairs into the committee of the group."""
        document["groups"][0]["modules"]["ausschuss"]["stored_ids"] = [
            "nix",
            {"id": "nix", "object": None},
            {"id": str(uuid.uuid4()), "object": None, "confidential": True},
            {"id": str(uuid.uuid4()), "object": "nix"},
            {"object": {"a": 1}},
        ]

    source = _rewritten(db_session, settings, account, tmp_path, change)
    new_account, _notes = import_archive(db_session, settings, source, [make_user(db_session)])
    db_session.commit()

    new = new_groups(db_session, new_account)["Stadtkapelle Beispielstadt"]
    assert all(SECRET in text for text in _stored_minutes(db_session, new))
    pairs = db_session.scalars(
        select(CommitteeStoredId).where(CommitteeStoredId.group_id == new.id)
    ).all()
    # Every pair names an object of the new account
    assert pairs and all(pair.object_id is not None for pair in pairs)


def test_a_confidential_item_the_import_skips_stays_hidden(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """The item is broken in the archive and does not come in; the minutes still name it."""
    account, group = _group_with_reopened_minutes(db_session)
    _flag(db_session, group, SECRET)

    def change(document: dict[str, Any]) -> None:
        """Breaks the outcome of the confidential item."""
        meeting = document["groups"][0]["modules"]["ausschuss"]["meetings"][0]
        items = meeting["sections"][0]["items"]
        next(each for each in items if each["title"] == SECRET)["outcome"] = "nix"

    source = _rewritten(db_session, settings, account, tmp_path, change)
    new_account, notes = import_archive(db_session, settings, source, [make_user(db_session)])
    db_session.commit()

    new = new_groups(db_session, new_account)["Stadtkapelle Beispielstadt"]
    assert notes
    titles = db_session.scalars(select(CommitteeItem.title).where(CommitteeItem.group_id == new.id))
    assert SECRET not in set(titles)
    for text in _stored_minutes(db_session, new):
        assert SECRET not in text and SECRET_DECISION not in text
        assert "Notenschrank" in text


def test_the_module_export_hides_imported_minutes_like_the_page(
    db_session: Session, settings: Settings
) -> None:
    """Without the right for confidential items the tables leave the entry out as well."""
    account, _group = _group_with_reopened_minutes(db_session)
    _account, new = _moved(db_session, settings, account)
    _flag(db_session, new, SECRET)

    hidden = {str(each) for each in committee_tables(db_session, new).hidden_ids}

    snapshot = db_session.scalars(
        select(CommitteeMeeting.snapshot).where(CommitteeMeeting.group_id == new.id)
    ).one()
    named = {each["id"]: each["title"] for each in snapshot["items"]}
    assert [title for each, title in named.items() if each in hidden] == [SECRET]
