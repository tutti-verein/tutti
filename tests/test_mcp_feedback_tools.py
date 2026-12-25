# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for the feedback of events (#620).

Covers ``get_feedback``, ``add_feedback``, ``evaluate_feedback`` and
``apply_feedback_to_template`` and the pure helpers of ``tutti.mcp_server.feedback_tools``. The
server runs around the test app like in ``tests/test_mcp_server.py``, whose helpers are reused.
The dry runs write nothing; the tests check the stored state, not only the answer.
"""

# ruff: noqa: F811
import uuid
from datetime import date

import pytest
from fastapi import FastAPI
from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import make_project
from tests.test_inventar_pages import member_with
from tests.test_mcp_server import (
    OTHER_SUBJECT,
    all_tools,
    call_tool,
    error_text,
    idp,  # noqa: F401
    mcp_client,
    member,
    organisation_group,
    payload,
    token,
)
from tutti.api.errors import STATUS_MESSAGES
from tutti.config import Settings
from tutti.mcp_server.feedback_tools import (
    NOT_EVALUATING,
    NOT_FOUND,
    author_matches,
    client_id_for,
    pick_key,
    reword,
    text_problem,
)
from tutti.models import (
    FeedbackStatus,
    Group,
    PlanningFeedback,
    PlanningProject,
    PlanningTemplate,
)
from tutti.modules.organisation.blueprint import (
    Assignment,
    Blueprint,
    ChecklistPlan,
    ItemPlan,
    PackagePlan,
    TaskPlan,
    read_template,
)
from tutti.modules.organisation.plan_templates import create_template, project_from_template

# An event in the past, so the entries are noted after it
PAST = date(2026, 6, 6)


def count(db: Session) -> int:
    """Counts the stored feedback entries.

    :param db: Database session of the test.
    :return: Number of entries.
    """
    return db.scalar(select(func.count()).select_from(PlanningFeedback)) or 0


def world(db: Session) -> tuple[Group, PlanningProject]:
    """Creates the group with an evaluating member (all organisation rights) and a past event.

    :param db: Database session, committed at the end.
    :return: The group and the project.
    """
    group = organisation_group(db)
    member(db, group, extra_roles=("organisation",))
    project = make_project(db, group, "Sommerfest Beispielstadt", event_starts_on=PAST)
    return group, project


# --- Helpers -----------------------------------------------------------------------------------


def test_client_id_is_stable_per_member_project_and_text() -> None:
    """The same member, project and text give the same id; spaces and case do not count."""
    user, project = uuid.uuid4(), uuid.uuid4()
    first = client_id_for(user, project, "Zu wenig Becher")
    assert client_id_for(user, project, "zu  wenig BECHER") == first
    assert client_id_for(uuid.uuid4(), project, "Zu wenig Becher") != first
    assert client_id_for(user, uuid.uuid4(), "Zu wenig Becher") != first


def test_text_problem_and_author_match() -> None:
    """Empty and long texts are refused; an author fits when every word of the name fits."""
    assert text_problem("") is not None
    assert text_problem("x" * 2001) is not None
    assert text_problem("Strom am Zelt") is None
    assert author_matches("anna", "Anna Beispiel")
    assert not author_matches("Annabell", "Anna Beispiel")


def test_reword_explains_bare_403_and_404() -> None:
    """A 403 without a message names the right, a 404 the reasons; 422 stays as it is."""
    bare = {
        status: ToolError(f"Tutti antwortet {status}: {STATUS_MESSAGES[status]}")
        for status in (403, 404)
    }
    assert str(reword(bare[403])) == NOT_EVALUATING
    assert str(reword(bare[404])) == NOT_FOUND
    for text in (
        "403: Dafür fehlt das Recht organisation.lesen.",
        "422: Bitte einen Text eingeben.",
    ):
        kept = ToolError(f"Tutti antwortet {text}")
        assert reword(kept) is kept


# --- Listing ----------------------------------------------------------------------------------


def test_feedback_tools_are_listed(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """tools/list offers the four feedback tools."""
    with mcp_client(app, settings, db_session, idp) as test_client:
        tools = all_tools(test_client, db_session, idp)
    names = {tool["name"] for tool in tools}
    assert {
        "get_feedback",
        "add_feedback",
        "evaluate_feedback",
        "apply_feedback_to_template",
    } <= names


# --- add_feedback and get_feedback -------------------------------------------------------------


def test_add_feedback_dry_run_writes_nothing_and_a_repeat_notes_nothing_twice(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The dry run lists the new entries; dry_run=false notes them; the same call again lists
    them as existing and writes nothing."""
    _, project = world(db_session)
    arguments = {
        "project_id": str(project.id),
        "entries": [
            {"text": "Zu wenig Becher an der Theke", "category": "catering"},
            {"text": "Strom am Zelt fiel aus", "importance": "high"},
        ],
    }
    with mcp_client(app, settings, db_session, idp) as test_client:
        dry = payload(call_tool(test_client, token(idp), "add_feedback", arguments))
        after_dry = count(db_session)
        written = payload(
            call_tool(test_client, token(idp), "add_feedback", {**arguments, "dry_run": False})
        )
        again = payload(
            call_tool(test_client, token(idp), "add_feedback", {**arguments, "dry_run": False})
        )
        dry_again = payload(call_tool(test_client, token(idp), "add_feedback", arguments))
    assert dry["written"] is False
    assert [entry["text"] for entry in dry["new"]] == [
        "Zu wenig Becher an der Theke",
        "Strom am Zelt fiel aus",
    ]
    assert after_dry == 0
    assert written["written"] is True
    assert len(written["created"]) == 2 and written["failed"] == []
    assert written["created"][0]["phase"] == "after"
    assert again["written"] is False and len(again["existing"]) == 2
    assert dry_again["new"] == [] and len(dry_again["existing"]) == 2
    assert count(db_session) == 2
    stored = db_session.scalars(
        select(PlanningFeedback).where(PlanningFeedback.body == "Strom am Zelt fiel aus")
    ).one()
    assert stored.importance is not None and stored.importance.value == "high"


def test_add_feedback_reports_errors_and_writes_nothing(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """An empty text, a long text and a point twice are collected; nothing is written."""
    _, project = world(db_session)
    arguments = {
        "project_id": str(project.id),
        "entries": [
            {"text": "   "},
            {"text": "x" * 2001},
            {"text": "Mehr Aschenbecher"},
            {"text": "mehr  aschenbecher"},
        ],
        "dry_run": False,
    }
    with mcp_client(app, settings, db_session, idp) as test_client:
        answer = payload(call_tool(test_client, token(idp), "add_feedback", arguments))
    assert answer["written"] is False
    assert [entry["entry"] for entry in answer["errors"]] == [1, 2, 4]
    assert "doppelt" in answer["errors"][2]["error"]
    assert count(db_session) == 0


def test_get_feedback_shows_own_entries_to_a_member_and_all_to_the_evaluator(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A plain member sees only their own entry (scope own), the evaluator both (scope all) and
    filters by author and category."""
    group, project = world(db_session)
    member(db_session, group, subject=OTHER_SUBJECT)
    other = token(idp, OTHER_SUBJECT)
    with mcp_client(app, settings, db_session, idp) as test_client:
        for bearer, text, category in (
            (token(idp), "Kasse braucht Wechselgeld", "process"),
            (other, "Bühne zu klein", "setup"),
        ):
            payload(
                call_tool(
                    test_client,
                    bearer,
                    "add_feedback",
                    {
                        "project_id": str(project.id),
                        "entries": [{"text": text, "category": category}],
                        "dry_run": False,
                    },
                )
            )
        own = payload(
            call_tool(test_client, other, "get_feedback", {"project_id": str(project.id)})
        )
        everything = payload(
            call_tool(test_client, token(idp), "get_feedback", {"project_id": str(project.id)})
        )
        by_author = payload(
            call_tool(
                test_client,
                token(idp),
                "get_feedback",
                {"project_id": str(project.id), "author": f"Mitglied {OTHER_SUBJECT}"},
            )
        )
        by_category = payload(
            call_tool(
                test_client,
                token(idp),
                "get_feedback",
                {"project_id": str(project.id), "category": "process"},
            )
        )
    assert own["scope"] == "own"
    assert [entry["text"] for entry in own["entries"]] == ["Bühne zu klein"]
    assert everything["scope"] == "all" and everything["count"] == 2
    assert everything["counts"] == {"new": 2}
    assert [entry["text"] for entry in by_author["entries"]] == ["Bühne zu klein"]
    assert [entry["text"] for entry in by_category["entries"]] == ["Kasse braucht Wechselgeld"]


def test_get_feedback_of_another_groups_project_answers_404(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """An unknown project answers with the explained 404."""
    world(db_session)
    with mcp_client(app, settings, db_session, idp) as test_client:
        result = call_tool(
            test_client, token(idp), "get_feedback", {"project_id": str(uuid.uuid4())}
        )
    assert error_text(result).endswith(NOT_FOUND)


# --- evaluate_feedback -------------------------------------------------------------------------


def note(test_client, bearer: str, project: PlanningProject, *texts: str) -> list[str]:  # noqa: ANN001
    """Notes entries through the tool.

    :param test_client: Client of the MCP app.
    :param bearer: Access token of the member.
    :param project: The project.
    :param texts: The texts.
    :return: Ids of the new entries.
    """
    answer = payload(
        call_tool(
            test_client,
            bearer,
            "add_feedback",
            {
                "project_id": str(project.id),
                "entries": [{"text": text} for text in texts],
                "dry_run": False,
            },
        )
    )
    return [entry["id"] for entry in answer["created"]]


def test_evaluate_feedback_is_refused_for_a_member_who_does_not_evaluate(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A plain member gets 403 already for the dry run, even on their own entry."""
    group, project = world(db_session)
    member(db_session, group, subject=OTHER_SUBJECT)
    other = token(idp, OTHER_SUBJECT)
    with mcp_client(app, settings, db_session, idp) as test_client:
        [own] = note(test_client, other, project, "Bühne zu klein")
        result = call_tool(
            test_client,
            other,
            "evaluate_feedback",
            {"project_id": str(project.id), "changes": [{"feedback_id": own, "status": "adopt"}]},
        )
    assert error_text(result).endswith(NOT_EVALUATING)


def test_evaluate_feedback_dry_run_then_sets_status_and_merges(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The dry run changes nothing; dry_run=false sets status and category and hangs the
    duplicate at the target."""
    _, project = world(db_session)
    with mcp_client(app, settings, db_session, idp) as test_client:
        first, duplicate, other = note(
            test_client, token(idp), project, "Zu wenig Becher", "Becher waren aus", "Zelt nass"
        )
        arguments = {
            "project_id": str(project.id),
            "changes": [
                {"feedback_id": first, "status": "adopt", "category": "catering"},
                {"feedback_id": other, "status": "rejected"},
            ],
            "merges": [{"target_id": first, "ids": [duplicate]}],
        }
        dry = payload(call_tool(test_client, token(idp), "evaluate_feedback", arguments))
        db_session.expire_all()
        statuses_after_dry = {
            entry.status for entry in db_session.scalars(select(PlanningFeedback))
        }
        written = payload(
            call_tool(test_client, token(idp), "evaluate_feedback", {**arguments, "dry_run": False})
        )
        listed = payload(
            call_tool(test_client, token(idp), "get_feedback", {"project_id": str(project.id)})
        )
    assert dry["written"] is False and len(dry["changes"]) == 2
    assert dry["merges"][0]["merged"] == ["Becher waren aus"]
    assert statuses_after_dry == {FeedbackStatus.NEW}
    assert written["failed"] == []
    assert written["merges"] == [{"target_id": first, "merged": 1}]
    db_session.expire_all()
    stored = db_session.get(PlanningFeedback, uuid.UUID(first))
    assert stored.status == FeedbackStatus.ADOPT and stored.category.value == "catering"
    assert db_session.get(PlanningFeedback, uuid.UUID(other)).status == FeedbackStatus.REJECTED
    assert {entry["id"] for entry in listed["entries"]} == {other, first}
    target = next(entry for entry in listed["entries"] if entry["id"] == first)
    assert [each["id"] for each in target["merged"]] == [duplicate]


def test_evaluate_feedback_reports_unknown_entries_and_self_merge(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """An entry of no project and a target merged into itself are errors; nothing is written."""
    _, project = world(db_session)
    with mcp_client(app, settings, db_session, idp) as test_client:
        [first] = note(test_client, token(idp), project, "Zu wenig Becher")
        answer = payload(
            call_tool(
                test_client,
                token(idp),
                "evaluate_feedback",
                {
                    "project_id": str(project.id),
                    "changes": [{"feedback_id": str(uuid.uuid4()), "status": "adopt"}],
                    "merges": [{"target_id": first, "ids": [first]}],
                    "dry_run": False,
                },
            )
        )
    assert answer["written"] is False and len(answer["errors"]) == 2
    db_session.expire_all()
    assert db_session.get(PlanningFeedback, uuid.UUID(first)).status == FeedbackStatus.NEW


# --- apply_feedback_to_template ----------------------------------------------------------------


def template_project(db: Session, group: Group) -> PlanningProject:
    """Creates a template with one task and a past project made from it.

    :param db: Database session, committed at the end.
    :param group: The group.
    :return: The project.
    """
    template = create_template(
        db,
        group,
        Blueprint(
            name="Sommerfest-Vorlage",
            tasks=[TaskPlan(key="bühne", title="Bühne aufbauen", starts=-1, due=-1)],
        ),
    )
    made = project_from_template(db, group, template, "Sommerfest 2026", PAST, Assignment())
    db.commit()
    return made


def test_apply_feedback_to_template_previews_then_changes_the_template(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The dry run only previews; dry_run=false adds the task and marks the entry done."""
    group, _ = world(db_session)
    made = template_project(db_session, group)
    with mcp_client(app, settings, db_session, idp) as test_client:
        [entry] = note(test_client, token(idp), made, "Strom am Zelt prüfen")
        payload(
            call_tool(
                test_client,
                token(idp),
                "evaluate_feedback",
                {
                    "project_id": str(made.id),
                    "changes": [{"feedback_id": entry, "status": "adopt"}],
                    "dry_run": False,
                },
            )
        )
        arguments = {
            "feedback_id": entry,
            "kind": "task",
            "template": "Sommerfest",
            "starts_offset": -7,
            "due_offset": -7,
        }
        preview = payload(
            call_tool(test_client, token(idp), "apply_feedback_to_template", arguments)
        )
        db_session.expire_all()
        template = made.origin_template_id
        tasks_after_preview = [
            task.title
            for task in read_template(
                db_session, db_session.get(PlanningTemplate, made.origin_template_id)
            ).tasks
        ]
        applied = payload(
            call_tool(
                test_client,
                token(idp),
                "apply_feedback_to_template",
                {**arguments, "dry_run": False},
            )
        )
    assert preview["written"] is False and preview["applied"] is False
    assert preview["title"] == "Strom am Zelt prüfen" and preview["origin"] == "Sommerfest 2026"
    assert preview["template_id"] == str(template)
    assert tasks_after_preview == ["Bühne aufbauen"]
    assert applied["written"] is True
    db_session.expire_all()
    assert db_session.get(PlanningFeedback, uuid.UUID(entry)).status == FeedbackStatus.DONE
    assert "Strom am Zelt prüfen" in [
        task.title
        for task in read_template(
            db_session, db_session.get(PlanningTemplate, made.origin_template_id)
        ).tasks
    ]


def test_apply_feedback_to_template_needs_the_template_right_to_write(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """An evaluator without organisation.vorlagen previews, but dry_run=false is refused; an
    entry not marked adopt answers the 422 of the API."""
    group, _ = world(db_session)
    made = template_project(db_session, group)
    evaluator = member_with(
        db_session, group, ["organisation.lesen", "organisation.feedback"], "Auswerterin"
    )
    bearer = token(idp, evaluator.oidc_subject)
    with mcp_client(app, settings, db_session, idp) as test_client:
        [fresh, adopted] = note(test_client, token(idp), made, "Noch neu", "Strom prüfen")
        payload(
            call_tool(
                test_client,
                token(idp),
                "evaluate_feedback",
                {
                    "project_id": str(made.id),
                    "changes": [{"feedback_id": adopted, "status": "adopt"}],
                    "dry_run": False,
                },
            )
        )
        preview = payload(
            call_tool(
                test_client,
                bearer,
                "apply_feedback_to_template",
                {"feedback_id": adopted, "kind": "task"},
            )
        )
        refused = call_tool(
            test_client,
            bearer,
            "apply_feedback_to_template",
            {"feedback_id": adopted, "kind": "task", "dry_run": False},
        )
        not_ready = call_tool(
            test_client,
            token(idp),
            "apply_feedback_to_template",
            {"feedback_id": fresh, "kind": "task"},
        )
    assert preview["applied"] is False
    assert "organisation.vorlagen" in error_text(refused)
    assert "422" in error_text(not_ready) and "Übernehmen" in error_text(not_ready)
    db_session.expire_all()
    assert db_session.get(PlanningFeedback, uuid.UUID(adopted)).status == FeedbackStatus.ADOPT


def rich_template_project(db: Session, group: Group) -> PlanningProject:
    """Creates a template with a package, two tasks and a checklist and a past project from it.

    :param db: Database session, committed at the end.
    :param group: The group.
    :return: The project.
    """
    template = create_template(
        db,
        group,
        Blueprint(
            name="Sommerfest-Vorlage",
            packages=[PackagePlan(key="tech", name="Technik")],
            tasks=[
                TaskPlan(key="bühne", title="Bühne aufbauen", package="tech", starts=-1, due=-1),
                TaskPlan(key="zelt", title="Zelt aufbauen", starts=-2, due=-2),
            ],
            checklists=[
                ChecklistPlan(key="pack", name="Packliste", items=[ItemPlan(title="Kabel")])
            ],
        ),
    )
    made = project_from_template(db, group, template, "Sommerfest 2026", PAST, Assignment())
    db.commit()
    return made


def test_apply_feedback_to_template_resolves_names_to_keys(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Package, checklist and task are given by name: a new task lands in the package, a new
    item in the checklist, a task moves; unknown and ambiguous names say what exists."""
    group, _ = world(db_session)
    made = rich_template_project(db_session, group)
    with mcp_client(app, settings, db_session, idp) as test_client:
        [first, second, third] = note(
            test_client, token(idp), made, "Strom", "Kabel", "Zelt früher"
        )
        payload(
            call_tool(
                test_client,
                token(idp),
                "evaluate_feedback",
                {
                    "project_id": str(made.id),
                    "changes": [
                        {"feedback_id": entry, "status": "adopt"}
                        for entry in (first, second, third)
                    ],
                    "dry_run": False,
                },
            )
        )

        def apply(entry: str, **arguments):
            """Calls the tool for an entry with the template written out."""
            return call_tool(
                test_client,
                token(idp),
                "apply_feedback_to_template",
                {"feedback_id": entry, "dry_run": False, **arguments},
            )

        task = payload(
            apply(first, kind="task", package="technik", starts_offset=-3, due_offset=-3)
        )
        item = payload(apply(second, kind="checklist_item", checklist="packliste"))
        moved = payload(
            apply(third, kind="reschedule", task="Zelt", starts_offset=-9, due_offset=-9)
        )
        unknown = apply(first, kind="task", package="Küche")
    assert task["target"] == "Technik"
    assert item["target"] == "Packliste"
    assert moved["title"] == "Zelt aufbauen" and moved["after"] != moved["before"]
    assert "Küche" in error_text(unknown) and "Technik (p1)" in error_text(unknown)
    db_session.expire_all()
    plan = read_template(db_session, db_session.get(PlanningTemplate, made.origin_template_id))
    assert {each.title: each.package for each in plan.tasks}["Strom"] == plan.packages[0].key


def test_pick_key_takes_keys_and_names_and_refuses_ambiguity() -> None:
    """A key matches as given, a name exactly or as part of it; several hits are an error."""
    tasks = [
        {"key": "t1", "title": "Bühne aufbauen"},
        {"key": "t2", "title": "Bühne abbauen"},
    ]
    assert pick_key(tasks, "T2", "title", "Aufgaben") == "t2"
    assert pick_key(tasks, "buhne aufbauen", "title", "Aufgaben") == "t1"
    with pytest.raises(ToolError, match="Mehrere Aufgaben"):
        pick_key(tasks, "Bühne", "title", "Aufgaben")
    with pytest.raises(ToolError, match="gibt es in der Vorlage nicht"):
        pick_key(tasks, "Zelt", "title", "Aufgaben")


def test_lead_is_known_by_membership_and_never_by_name(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Whoever leads the project evaluates; a member the free-text lead name merely matches does
    not (rights never come from names)."""
    group, project = world(db_session)
    lead = member(db_session, group, subject=OTHER_SUBJECT)
    namesake = member(db_session, group, subject="namensvetter")
    project.lead_membership_id = lead.id
    project.lead_name = namesake.user.display_name
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as test_client:
        for bearer in (token(idp, OTHER_SUBJECT), token(idp, "namensvetter")):
            note(test_client, bearer, project, "Zelt nass")
        as_lead = payload(
            call_tool(
                test_client,
                token(idp, OTHER_SUBJECT),
                "get_feedback",
                {"project_id": str(project.id)},
            )
        )
        as_namesake = payload(
            call_tool(
                test_client,
                token(idp, "namensvetter"),
                "get_feedback",
                {"project_id": str(project.id)},
            )
        )
    assert as_lead["scope"] == "all" and as_lead["count"] == 2
    assert as_namesake["scope"] == "own" and as_namesake["count"] == 1
