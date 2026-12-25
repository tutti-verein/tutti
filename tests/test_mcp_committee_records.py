# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for the records of the committee (#864): dates, birthdays, decisions,
tasks, topics, items, documents, project links and the overview.

Covers ``tutti.mcp_server.committee_record_tools`` and the delete tools of ``bylaw_tools.py``
against the real API of the test app: a dry run writes nothing (the database is checked), the
real run writes, and the errors of the API (403, 404, 409, 422) come through. Names are invented.
"""

# ruff: noqa: F811
import uuid
from datetime import timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import make_committee_topic, make_project, make_task
from tests.test_ausschuss_bylaws import statute_in_force
from tests.test_mcp_committee_tools import build_minutes, committee_group, run
from tests.test_mcp_server import (
    OTHER_SUBJECT,
    call_tool,
    error_text,
    idp,  # noqa: F401
    mcp_client,
    member,
    token,
)
from tutti.clock import today
from tutti.config import Settings
from tutti.mcp_server import paging
from tutti.models import (
    BylawKind,
    CommitteeAppointment,
    CommitteeBirthday,
    CommitteeBylaw,
    CommitteeBylawVersion,
    CommitteeDecision,
    CommitteeDecisionLink,
    CommitteeDocument,
    CommitteeItem,
    CommitteeItemLink,
    CommitteeTask,
    CommitteeTopic,
    MeetingStatus,
)
from tutti.modules.ausschuss import bylaws
from tutti.modules.ausschuss.common import Person
from tutti.modules.ausschuss.documents import add_link
from tutti.modules.ausschuss.tasks import AssigneeValues, TaskValues, create_task

GROUP = {"group": "beispielstadt"}


def count(db: Session, model: Any) -> int:
    """Counts the rows of a model.

    :param db: Database session of the test.
    :param model: Mapped class.
    :return: Number of rows.
    """
    db.expire_all()
    return db.scalar(select(func.count()).select_from(model)) or 0


def test_appointments_and_birthdays(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Create, list, change and delete a date and a birthday; the dry run writes nothing."""
    group = committee_group(db_session)
    member(db_session, group, extra_roles=("committee",))
    day = (today() + timedelta(days=30)).isoformat()
    with mcp_client(app, settings, db_session, idp) as client:
        data = {"title": "Frühjahrskonzert Gastverein", "starts_on": day, "location": "Festhalle"}
        dry = run(client, idp, "create_committee_appointment", {**GROUP, "data": data})
        assert dry["written"] is False and count(db_session, CommitteeAppointment) == 0
        made = run(
            client, idp, "create_committee_appointment", {**GROUP, "data": data, "dry_run": False}
        )
        appointment_id = made["appointment"]["id"]
        listed = run(client, idp, "list_committee_appointments", GROUP)
        assert listed["count"] == 1
        patch = {**GROUP, "appointment_id": appointment_id, "data": {"location": "Stadthalle"}}
        dry = run(client, idp, "update_committee_appointment", patch)
        assert dry["would_change"] == {"location": "Stadthalle"}
        db_session.expire_all()
        assert db_session.scalars(select(CommitteeAppointment.location)).one() == "Festhalle"
        run(client, idp, "update_committee_appointment", {**patch, "dry_run": False})
        db_session.expire_all()
        assert db_session.scalars(select(CommitteeAppointment.location)).one() == "Stadthalle"
        gone = {**GROUP, "appointment_id": appointment_id}
        assert run(client, idp, "delete_committee_appointment", gone)["written"] is False
        assert count(db_session, CommitteeAppointment) == 1
        run(client, idp, "delete_committee_appointment", {**gone, "dry_run": False})
        assert count(db_session, CommitteeAppointment) == 0
        again = call_tool(client, token(idp), "delete_committee_appointment", gone)
        assert "404" in error_text(again)
        broken = call_tool(
            client,
            token(idp),
            "create_committee_appointment",
            {
                **GROUP,
                "data": {"title": "Eigener Termin", "starts_on": day, "status": "open"},
                "dry_run": False,
            },
        )
        assert "422" in error_text(broken)

        birthday = {"name": "Anna Beispiel", "day": day, "age": 60}
        dry = run(client, idp, "create_committee_birthday", {**GROUP, "data": birthday})
        assert dry["written"] is False and count(db_session, CommitteeBirthday) == 0
        made = run(
            client, idp, "create_committee_birthday", {**GROUP, "data": birthday, "dry_run": False}
        )
        birthday_id = made["birthday"]["id"]
        patch = {**GROUP, "birthday_id": birthday_id, "data": {"done": True}}
        run(client, idp, "update_committee_birthday", {**patch, "dry_run": False})
        listed = run(client, idp, "list_committee_birthdays", GROUP)
        assert listed["birthdays"][0]["done"] is True
        run(client, idp, "delete_committee_birthday", {**GROUP, "birthday_id": birthday_id})
        assert count(db_session, CommitteeBirthday) == 1
        run(
            client,
            idp,
            "delete_committee_birthday",
            {**GROUP, "birthday_id": birthday_id, "dry_run": False},
        )
        assert count(db_session, CommitteeBirthday) == 0
        nothing = call_tool(
            client,
            token(idp),
            "update_committee_birthday",
            {**GROUP, "birthday_id": birthday_id, "data": {}},
        )
        assert "Keine Änderung" in error_text(nothing)


def test_all_birthdays_are_read(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The API gives the birthdays in pages, the tools find the last one as well (#1275)."""
    member(db_session, committee_group(db_session), extra_roles=("committee",))
    monkeypatch.setattr(paging, "MAX_PER_PAGE", 1)
    first, second = today().isoformat(), (today() + timedelta(days=40)).isoformat()
    with mcp_client(app, settings, db_session, idp) as client:
        for name, day in (("Anna Beispiel", first), ("Bernd Muster", second)):
            data = {"name": name, "day": day, "age": 60}
            run(client, idp, "create_committee_birthday", {**GROUP, "data": data, "dry_run": False})
        listed = run(client, idp, "list_committee_birthdays", GROUP)
        later = run(client, idp, "list_committee_birthdays", {**GROUP, "from_day": second})
        birthday = {**GROUP, "birthday_id": listed["birthdays"][1]["id"]}
        gone = run(client, idp, "delete_committee_birthday", birthday)
    assert [row["name"] for row in listed["birthdays"]] == ["Anna Beispiel", "Bernd Muster"]
    assert [row["name"] for row in later["birthdays"]] == ["Bernd Muster"]
    assert gone["would_delete"]["name"] == "Bernd Muster"


def test_decisions_tasks_and_items(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Change and delete a decision, a task and an item; confidential ones are a 404."""
    minutes = build_minutes(db_session)
    decision = db_session.scalars(
        select(CommitteeDecision).where(CommitteeDecision.text.like("Zwei neue%"))
    ).one()
    secret = db_session.scalars(
        select(CommitteeDecision).where(CommitteeDecision.text.like("Gehalts%"))
    ).one()
    task = db_session.scalars(
        select(CommitteeTask).where(CommitteeTask.title == "Saal reservieren")
    ).one()
    with mcp_client(app, settings, db_session, idp) as client:
        patch = {
            **GROUP,
            "decision_id": str(decision.id),
            "data": {"condition": "nur nach zweitem Angebot"},
        }
        dry = run(client, idp, "update_committee_decision", patch)
        assert dry["decision"]["text"] == "Zwei neue Notenpulte kaufen"
        db_session.expire_all()
        assert db_session.get(CommitteeDecision, decision.id).condition is None
        run(client, idp, "update_committee_decision", {**patch, "dry_run": False})
        db_session.expire_all()
        assert (
            db_session.get(CommitteeDecision, decision.id).condition == "nur nach zweitem Angebot"
        )
        hidden = call_tool(
            client,
            token(idp),
            "delete_committee_decision",
            {**GROUP, "decision_id": str(secret.id), "dry_run": False},
        )
        assert "404" in error_text(hidden)
        assert count(db_session, CommitteeDecision) == 2

        delete = {**GROUP, "decision_id": str(decision.id)}
        run(client, idp, "delete_committee_decision", delete)
        assert count(db_session, CommitteeDecision) == 2
        run(client, idp, "delete_committee_decision", {**delete, "dry_run": False})
        assert count(db_session, CommitteeDecision) == 1

        delete = {**GROUP, "task_id": str(task.id)}
        dry = run(client, idp, "delete_committee_task", delete)
        assert dry["would_delete"]["title"] == "Saal reservieren"
        before = count(db_session, CommitteeTask)
        run(client, idp, "delete_committee_task", {**delete, "dry_run": False})
        assert count(db_session, CommitteeTask) == before - 1

        item = {
            **GROUP,
            "meeting_id": str(minutes.meeting.id),
            "item_id": str(minutes.open_item_id),
        }
        dry = run(client, idp, "delete_committee_item", item)
        assert dry["would_delete"]["title"] == "Neue Notenpulte"
        items = count(db_session, CommitteeItem)
        run(client, idp, "delete_committee_item", {**item, "dry_run": False})
        assert count(db_session, CommitteeItem) == items - 1
        hidden = call_tool(
            client,
            token(idp),
            "delete_committee_item",
            {**item, "item_id": str(minutes.secret_item_id)},
        )
        assert "404" in error_text(hidden)


def test_project_links_and_handover(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Link an item and a decision to a project, read the state, take it over, hand a task over."""
    group = committee_group(db_session)
    group.enabled_modules = sorted({*group.enabled_modules, "organisation"})
    db_session.commit()
    viewer = member(db_session, group, extra_roles=("committee", "organisation"))
    minutes = build_minutes(db_session, group=group, viewer=viewer)
    project = make_project(db_session, group, "Sommerfest Beispielstadt")
    make_task(db_session, project, "Plakate drucken")
    decision = db_session.scalars(
        select(CommitteeDecision).where(CommitteeDecision.text.like("Zwei neue%"))
    ).one()
    task = db_session.scalars(
        select(CommitteeTask).where(CommitteeTask.title == "Angebote einholen")
    ).one()
    with mcp_client(app, settings, db_session, idp) as client:
        found = run(client, idp, "list_linkable_projects", {**GROUP, "q": "Sommer"})
        assert [each["id"] for each in found["projects"]] == [str(project.id)]

        item = {**GROUP, "item_id": str(minutes.open_item_id)}
        link = {**item, "project_id": str(project.id)}
        dry = run(client, idp, "link_item_to_project", link)
        assert dry["written"] is False and count(db_session, CommitteeItemLink) == 0
        made = run(client, idp, "link_item_to_project", {**link, "dry_run": False})
        link_id = made["link"]["id"]
        twice = call_tool(client, token(idp), "link_item_to_project", link)
        assert "409" in error_text(twice)
        assert run(client, idp, "list_item_links", item)["count"] == 1

        status = run(client, idp, "get_item_project_status", {**item, "link_id": link_id})
        assert status["link_id"] == link_id
        taken = {**item, "link_id": link_id}
        dry = run(client, idp, "take_over_project_status", taken)
        assert dry["written"] is False and "state" in dry
        db_session.expire_all()
        assert "Plakate drucken" not in (
            db_session.get(CommitteeItem, minutes.open_item_id).result or ""
        )
        minutes.meeting.status = MeetingStatus.RUNNING
        db_session.commit()
        adopted = run(client, idp, "take_over_project_status", {**taken, "dry_run": False})
        assert adopted["written"] is True and "Plakate drucken" in adopted["item"]["result"]
        db_session.expire_all()
        assert "Plakate drucken" in db_session.get(CommitteeItem, minutes.open_item_id).result

        run(client, idp, "unlink_item_from_project", taken)
        assert count(db_session, CommitteeItemLink) == 1
        run(client, idp, "unlink_item_from_project", {**taken, "dry_run": False})
        assert count(db_session, CommitteeItemLink) == 0

        decision_link = {**GROUP, "decision_id": str(decision.id), "project_id": str(project.id)}
        run(client, idp, "link_decision_to_project", decision_link)
        assert count(db_session, CommitteeDecisionLink) == 0
        made = run(client, idp, "link_decision_to_project", {**decision_link, "dry_run": False})
        listed = run(client, idp, "list_decision_links", {**GROUP, "decision_id": str(decision.id)})
        assert listed["count"] == 1
        gone = {
            **GROUP,
            "decision_id": str(decision.id),
            "link_id": made["link"]["id"],
            "dry_run": False,
        }
        run(client, idp, "unlink_decision_from_project", gone)
        assert count(db_session, CommitteeDecisionLink) == 0

        hand = {**GROUP, "task_id": str(task.id), "project_id": str(project.id)}
        dry = run(client, idp, "hand_over_committee_task", hand)
        assert dry["written"] is False
        db_session.expire_all()
        assert db_session.get(CommitteeTask, task.id).status.value == "open"
        done = run(client, idp, "hand_over_committee_task", {**hand, "dry_run": False})
        assert done["task"]["status"] == "done" and done["task"]["handover"]
        again = call_tool(
            client, token(idp), "hand_over_committee_task", {**hand, "dry_run": False}
        )
        assert "409" in error_text(again)


def test_topics_documents_and_overview(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Read, change and delete a topic and a document, read the overview."""
    minutes = build_minutes(db_session)
    topic = make_committee_topic(db_session, minutes.group, "Jugendkonzert")
    link = add_link(db_session, minutes.meeting, "https://example.org/liste", title="Liste")
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as client:
        got = run(client, idp, "get_committee_topic", {**GROUP, "topic_id": str(topic.id)})
        assert got["title"] == "Jugendkonzert"
        patch = {**GROUP, "topic_id": str(topic.id), "data": {"title": "Jugendkonzert 2027"}}
        run(client, idp, "update_committee_topic", patch)
        db_session.expire_all()
        assert db_session.get(CommitteeTopic, topic.id).title == "Jugendkonzert"
        run(client, idp, "update_committee_topic", {**patch, "dry_run": False})
        db_session.expire_all()
        assert db_session.get(CommitteeTopic, topic.id).title == "Jugendkonzert 2027"
        delete = {**GROUP, "topic_id": str(topic.id)}
        run(client, idp, "delete_committee_topic", delete)
        assert count(db_session, CommitteeTopic) == 1
        run(client, idp, "delete_committee_topic", {**delete, "dry_run": False})
        assert count(db_session, CommitteeTopic) == 0
        missing = call_tool(client, token(idp), "get_committee_topic", delete)
        assert "404" in error_text(missing)

        document = {**GROUP, "document_id": str(link.id)}
        assert run(client, idp, "get_committee_document", document)["id"] == str(link.id)
        run(client, idp, "delete_committee_document", document)
        assert count(db_session, CommitteeDocument) == 1
        run(client, idp, "delete_committee_document", {**document, "dry_run": False})
        assert count(db_session, CommitteeDocument) == 0
        unknown = call_tool(
            client,
            token(idp),
            "get_committee_document",
            {**GROUP, "document_id": str(uuid.uuid4())},
        )
        assert "404" in error_text(unknown)

        overview = run(client, idp, "get_committee_overview", GROUP)
        assert overview["next_meeting"]["meeting"]["title"] == "Sitzung Mai"
        assert run(client, idp, "get_committee_info", GROUP)["module"] == "ausschuss"


def test_own_tasks(app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp) -> None:
    """The member lists and ticks off their own task; another person's task is a 404."""
    minutes = build_minutes(db_session)
    own = create_task(
        db_session,
        minutes.group,
        minutes.meeting,
        TaskValues(
            title="Protokoll gegenlesen",
            due_on=today() + timedelta(days=5),
            assignees=(AssigneeValues(person=Person(minutes.viewer.id, None)),),
        ),
    )
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as client:
        mine = run(client, idp, "list_my_committee_tasks", GROUP)
        assert [each["title"] for each in mine["open"]] == ["Protokoll gegenlesen"]
        patch = {**GROUP, "task_id": str(own.id), "data": {"status": "done"}}
        dry = run(client, idp, "update_my_committee_task", patch)
        assert dry["written"] is False
        db_session.expire_all()
        assert db_session.get(CommitteeTask, own.id).status.value == "open"
        done = run(client, idp, "update_my_committee_task", {**patch, "dry_run": False})
        assert done["task"]["status"] == "done"
        other = db_session.scalars(
            select(CommitteeTask).where(CommitteeTask.title == "Angebote einholen")
        ).one()
        denied = call_tool(
            client,
            token(idp),
            "update_my_committee_task",
            {**GROUP, "task_id": str(other.id), "data": {"status": "done"}, "dry_run": False},
        )
        assert "404" in error_text(denied)


def test_member_without_the_right_cannot_delete(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A plain member is refused (403), also in a dry run; nothing is written or deleted."""
    group = committee_group(db_session)
    member(db_session, group, subject=OTHER_SUBJECT, extra_roles=("committee",))
    minutes = build_minutes(db_session, group=group, viewer=member(db_session, group))
    decision = db_session.scalars(
        select(CommitteeDecision).where(CommitteeDecision.text.like("Zwei neue%"))
    ).one()
    task = db_session.scalars(
        select(CommitteeTask).where(CommitteeTask.title == "Saal reservieren")
    ).one()
    decisions, tasks, items = (
        count(db_session, CommitteeDecision),
        count(db_session, CommitteeTask),
        count(db_session, CommitteeItem),
    )
    with mcp_client(app, settings, db_session, idp) as client:
        attempts = [
            ("delete_committee_decision", {"decision_id": str(decision.id)}),
            ("delete_committee_task", {"task_id": str(task.id)}),
            (
                "delete_committee_item",
                {"meeting_id": str(minutes.meeting.id), "item_id": str(minutes.open_item_id)},
            ),
            (
                "update_committee_decision",
                {"decision_id": str(decision.id), "data": {"condition": "x"}},
            ),
            ("create_committee_birthday", {"data": {"name": "X", "day": today().isoformat()}}),
            (
                "create_committee_appointment",
                {"data": {"title": "X", "starts_on": today().isoformat()}},
            ),
        ]
        for name, arguments in attempts:
            for extra in ({}, {"dry_run": False}):
                denied = call_tool(client, token(idp), name, {**GROUP, **arguments, **extra})
                assert "403" in error_text(denied), (name, extra)
    assert count(db_session, CommitteeDecision) == decisions
    assert count(db_session, CommitteeTask) == tasks
    assert count(db_session, CommitteeItem) == items
    assert count(db_session, CommitteeBirthday) == 0
    assert count(db_session, CommitteeAppointment) == 0


def test_closed_minutes_are_a_409_and_a_confidential_document_a_404(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The API refuses changes of closed minutes; a document of a confidential item is hidden."""
    minutes = build_minutes(db_session)
    secret = db_session.get(CommitteeItem, minutes.secret_item_id)
    hidden = add_link(db_session, minutes.meeting, "https://example.org/geheim", item=secret)
    open_doc = add_link(db_session, minutes.meeting, "https://example.org/offen", title="Offen")
    decision = db_session.scalars(
        select(CommitteeDecision).where(CommitteeDecision.text.like("Zwei neue%"))
    ).one()
    db_session.commit()
    meeting = minutes.meeting
    meeting.status = MeetingStatus.FINAL
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as client:
        changed = call_tool(
            client,
            token(idp),
            "update_committee_decision",
            {
                **GROUP,
                "decision_id": str(decision.id),
                "data": {"condition": "nachträglich"},
                "dry_run": False,
            },
        )
        assert "409" in error_text(changed)
        removed = call_tool(
            client,
            token(idp),
            "delete_committee_document",
            {**GROUP, "document_id": str(open_doc.id), "dry_run": False},
        )
        assert "409" in error_text(removed)
        db_session.expire_all()
        assert db_session.get(CommitteeDecision, decision.id).condition is None
        assert count(db_session, CommitteeDocument) == 2

        for name in ("get_committee_document", "delete_committee_document"):
            answer = call_tool(
                client, token(idp), name, {**GROUP, "document_id": str(hidden.id), "dry_run": False}
            )
            assert "404" in error_text(answer), name
        assert count(db_session, CommitteeDocument) == 2


def test_delete_bylaw_and_draft(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A draft and a regulation without adopted versions can go; the statute in force cannot."""
    group = committee_group(db_session)
    member(db_session, group, extra_roles=("committee",))
    statute, in_force = statute_in_force(db_session, group)
    fees = bylaws.create_bylaw(db_session, group, BylawKind.FEES, "Beitragsordnung")
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as client:
        made = run(
            client, idp, "create_bylaw_version", {**GROUP, "bylaw": "Satzung", "dry_run": False}
        )
        draft_id = made["draft"]["id"]
        gone = {**GROUP, "bylaw": "Satzung", "version_id": draft_id}
        dry = run(client, idp, "delete_bylaw_version", gone)
        assert dry["would_delete"]["id"] == draft_id
        assert count(db_session, CommitteeBylawVersion) == 2
        run(client, idp, "delete_bylaw_version", {**gone, "dry_run": False})
        assert count(db_session, CommitteeBylawVersion) == 1
        refused = call_tool(
            client,
            token(idp),
            "delete_bylaw_version",
            {**GROUP, "bylaw": "Satzung", "version_id": str(in_force.id), "dry_run": False},
        )
        assert "409" in error_text(refused)
        refused = call_tool(
            client, token(idp), "delete_bylaw", {**GROUP, "bylaw": "Satzung", "dry_run": False}
        )
        assert "409" in error_text(refused)
        for tool, arguments in (
            ("delete_bylaw_version", {"bylaw": "Satzung", "version_id": str(in_force.id)}),
            ("delete_bylaw", {"bylaw": "Satzung"}),
        ):
            predicted = call_tool(client, token(idp), tool, {**GROUP, **arguments})
            assert "409" in error_text(predicted), tool

        dry = run(client, idp, "delete_bylaw", {**GROUP, "bylaw": str(fees.id)})
        assert dry["would_delete"]["title"] == "Beitragsordnung"
        assert count(db_session, CommitteeBylaw) == 2
        run(client, idp, "delete_bylaw", {**GROUP, "bylaw": str(fees.id), "dry_run": False})
        assert count(db_session, CommitteeBylaw) == 1
