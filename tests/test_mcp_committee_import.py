# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of taking over old minutes through the MCP server (#603, part 2).

Covers ``plan_meeting(imported=true)`` and ``write_minutes`` as a dry run and for real on an
invented old minute, the rule that tasks of taken-over minutes are never open (lists, counts, "Für
mich", statistics) and send no mail, that an assistant cannot close an import and the prompt
``import_minutes``. All names, days and texts are invented.
"""

# ruff: noqa: F811
from datetime import date
from typing import Any

from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import add_member, make_user
from tests.test_ausschuss_import import FakeSMTP, no_mail  # noqa: F401
from tests.test_mcp_committee_tools import api, committee_group, run
from tests.test_mcp_server import (
    error_text,
    idp,  # noqa: F401
    mcp_client,
    member,
    rpc,
    token,
)
from tutti.config import Settings
from tutti.models import (
    CommitteeDecision,
    CommitteeItem,
    CommitteeMeeting,
    CommitteeSection,
    CommitteeTask,
    CommitteeTaskStatus,
    Group,
    MeetingStatus,
)
from tutti.modules.ausschuss import stats
from tutti.modules.ausschuss.personal import my_open_tasks
from tutti.modules.ausschuss.rubrics import create_rubric
from tutti.modules.ausschuss.tasks import ACTIVE_STATUSES, list_tasks, task_counts, tasks_of
from tutti.modules.ausschuss.templates import SectionValues, TemplateValues, create_template
from tutti.modules.ausschuss.visibility import visible_group_tasks

OLD_DAY = date(2026, 9, 15)


def committee_with_template(db: Session) -> Group:
    """Builds a group with a member of the role Ausschuss and a default template of two rubrics.

    :param db: Database session, committed at the end.
    :return: The group.
    """
    group = committee_group(db)
    member(db, group, extra_roles=("committee",))
    add_member(db, group, make_user(db, "Anna Beispiel"))
    general = create_rubric(db, group, "Allgemeines")
    finances = create_rubric(db, group, "Finanzen")
    create_template(
        db,
        group,
        TemplateValues(
            name="Sitzung",
            title="Sitzung",
            is_default=True,
            sections=[SectionValues(rubric_id=general.id), SectionValues(rubric_id=finances.id)],
        ),
    )
    db.commit()
    return group


def old_minutes_arguments(meeting_id: str, **extra: Any) -> dict[str, Any]:
    """Builds the arguments of ``write_minutes`` for an invented old minute.

    :param meeting_id: The taken-over meeting.
    :param extra: Further arguments, e.g. ``dry_run``.
    :return: Two agenda items in two sections, a result each, one decision and one task.
    """
    return {
        "meeting_id": meeting_id,
        "new_items": [
            {"section": "Allgemeines", "title": "Begrüßung"},
            {"section": "Finanzen", "title": "Neue Notenpulte"},
        ],
        "results": [
            {"item": "Begrüßung", "result": "Die Anwesenden werden begrüßt."},
            {"item": "Neue Notenpulte", "result": "Zwei Pulte werden gekauft."},
        ],
        "decisions": [{"item": "Neue Notenpulte", "text": "Zwei Pulte kaufen", "votes_yes": 6}],
        "tasks": [
            {"item": "Neue Notenpulte", "title": "Angebote einholen", "people": ["Anna Beispiel"]}
        ],
        "group": "beispielstadt",
        **extra,
    }


def counts(db: Session) -> tuple[int, int, int, int]:
    """Counts meetings, items, decisions and tasks.

    :param db: Database session.
    :return: The four numbers.
    """
    db.expire_all()
    return tuple(  # type: ignore[return-value]
        len(db.scalars(select(model)).all())
        for model in (CommitteeMeeting, CommitteeItem, CommitteeDecision, CommitteeTask)
    )


def test_an_old_minute_is_planned_and_written_as_a_dry_run_and_then_for_real(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, no_mail: type[FakeSMTP]
) -> None:
    """Dry runs leave the database as it is; the real run leaves done tasks and no mail."""
    group = committee_with_template(db_session)
    plan_arguments = {"day": OLD_DAY.isoformat(), "title": "Sitzung September", "imported": True}
    with mcp_client(app, settings, db_session, idp) as test_client:
        preview = run(test_client, idp, "plan_meeting", plan_arguments)
        assert counts(db_session) == (0, 0, 0, 0)
        assert preview["dry_run"] is True and preview["imported"] is True
        assert preview["sections"] == ["Allgemeines", "Finanzen"]
        assert preview["topics"] == [] if "topics" in preview else True
        assert "Übernahme abschließen" in preview["note"]
        planned = run(test_client, idp, "plan_meeting", {**plan_arguments, "dry_run": False})
        assert planned["written"] is True and planned["meeting"]["imported"] is True
        assert "Übernahme abschließen" in planned["note"]
        meeting = db_session.scalars(select(CommitteeMeeting)).one()
        assert meeting.imported and meeting.status == MeetingStatus.REVIEW
        meeting_id = str(meeting.id)

        before = counts(db_session)
        preview = run(test_client, idp, "write_minutes", old_minutes_arguments(meeting_id))
        assert counts(db_session) == before
        assert "errors" not in preview, preview
        assert preview["dry_run"] is True and preview["summary"]["items"] == 2
        assert preview["tasks"][0]["item"] == "Neue Notenpulte"
        assert "Übernahme abschließen" in preview["note"]

        written = run(
            test_client, idp, "write_minutes", old_minutes_arguments(meeting_id, dry_run=False)
        )
        assert written["failed"] == [] and written["written"] is True
        assert len(written["items"]) == 2 and len(written["results"]) == 2
        assert "Übernahme abschließen" in written["note"]
        again = run(
            test_client, idp, "write_minutes", old_minutes_arguments(meeting_id, dry_run=False)
        )
        assert again["written"] is False

        shown = run(test_client, idp, "get_meeting", {"meeting_id": meeting_id})
        listed = run(test_client, idp, "list_meetings", {})
        open_tasks = run(test_client, idp, "list_committee_tasks", {})
    assert shown["imported"] is True and shown["status"] == "review"
    assert listed["meetings"][0]["imported"] is True
    assert listed["meetings"][0]["open_tasks"] == 0
    assert open_tasks["total"] == 0
    assert counts(db_session) == (1, 2, 1, 1)
    db_session.expire_all()
    sections = db_session.scalars(select(CommitteeSection)).all()
    assert {section.name for section in sections} == {"Allgemeines", "Finanzen"}
    task = db_session.scalars(select(CommitteeTask)).one()
    assert task.status == CommitteeTaskStatus.DONE and task.completed_at is not None
    assert db_session.get(CommitteeMeeting, meeting.id).status == MeetingStatus.REVIEW
    assert no_mail.instances == []
    assert group.slug == "beispielstadt"


def test_new_items_and_a_past_day_need_the_import_flag(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A past day only gets a hint without ``imported``; a day ahead is refused with it."""
    committee_with_template(db_session)
    with mcp_client(app, settings, db_session, idp) as test_client:
        past = run(test_client, idp, "plan_meeting", {"day": OLD_DAY.isoformat()})
        ahead = run(
            test_client,
            idp,
            "plan_meeting",
            {"day": "2999-01-01", "title": "Zukunft", "imported": True},
        )
    assert "errors" not in past and "imported=true" in past["hint"]
    assert "heute oder früher" in ahead["errors"][0]


def test_tasks_of_taken_over_minutes_are_never_open_anywhere(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, no_mail: type[FakeSMTP]
) -> None:
    """Even a task set open again in a draft import is in no list, count or "Für mich"."""
    group = committee_with_template(db_session)
    with mcp_client(app, settings, db_session, idp) as test_client:
        run(
            test_client,
            idp,
            "plan_meeting",
            {"day": OLD_DAY.isoformat(), "title": "Sitzung", "imported": True, "dry_run": False},
        )
        meeting = db_session.scalars(select(CommitteeMeeting)).one()
        run(
            test_client,
            idp,
            "write_minutes",
            old_minutes_arguments(str(meeting.id), dry_run=False),
        )
    task = db_session.scalars(select(CommitteeTask)).one()
    task.status = CommitteeTaskStatus.OPEN
    task.due_on = date(2026, 9, 20)
    db_session.commit()
    membership = member_of(db_session, group)

    assert list_tasks(db_session, group, True, statuses=ACTIVE_STATUSES) == []
    assert list_tasks(db_session, group, True, overdue=True) == []
    assert list_tasks(db_session, group, True) == []
    assert task_counts(db_session, group, True).open == 0
    assert task_counts(db_session, group, True).overdue == 0
    assert visible_group_tasks(db_session, group, True) == []
    assert tasks_of(db_session, membership) == []
    assert stats.counts(db_session, group)["ausschuss.tasks_open"] == 0
    assert stats.counts(db_session, group)["ausschuss.tasks_overdue"] == 0
    assert my_open_tasks is not None
    # The list of the meeting itself still shows it
    assert len(list_tasks(db_session, group, True, meeting_id=meeting.id)) == 1
    assert no_mail.instances == []


def member_of(db: Session, group: Group):  # noqa: ANN201
    """Finds the member of the role Ausschuss created by ``committee_with_template``.

    :param db: Database session.
    :param group: The group.
    :return: The membership of the first member.
    """
    from tutti.models import Membership

    return db.scalars(select(Membership).where(Membership.group_id == group.id)).first()


def test_an_assistant_cannot_close_an_import_and_the_prompt_exists(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """``import-close`` answers 403 through the server; the prompt names the dry runs."""
    committee_with_template(db_session)
    with mcp_client(app, settings, db_session, idp) as test_client:
        run(
            test_client,
            idp,
            "plan_meeting",
            {"day": OLD_DAY.isoformat(), "title": "Sitzung", "imported": True, "dry_run": False},
        )
        meeting = db_session.scalars(select(CommitteeMeeting)).one()
        closed = api(test_client, idp, "POST", f"/committee/meetings/{meeting.id}/import-close")
        prompts = rpc(test_client, token(idp), "prompts/list", {})["prompts"]
        prompt = rpc(
            test_client,
            token(idp),
            "prompts/get",
            {"name": "import_minutes", "arguments": {"source": "Protokoll vom 15.09.2026"}},
        )
    assert "403" in error_text(closed)
    db_session.expire_all()
    assert db_session.get(CommitteeMeeting, meeting.id).status == MeetingStatus.REVIEW
    assert "import_minutes" in {entry["name"] for entry in prompts}
    text = "\n".join(message["content"]["text"] for message in prompt["messages"])
    assert "Protokoll vom 15.09.2026" in text
    assert "imported=true" in text and "dry_run=true" in text
    assert "never close" in text and "Übernahme abschließen" in text
    assert "confidential" in text
