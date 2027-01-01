# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the writing MCP tools for the committee and the limits of an assistant (#602, part 2).

Covers ``plan_meeting``, ``write_minutes``, ``add_topic`` and ``update_committee_task`` (dry run by
default, nothing written by it, closed minutes refused, a result that is there kept, a name that
fits two people turns into a question), the rule that an assistant never closes minutes and never
sends mail (also through ``call_api``), and the prompts ``prepare_meeting`` and ``write_minutes``.
The server runs around the test app like in ``tests/test_mcp_server.py``; the data of
``tests/test_mcp_committee_tools.py`` are reused. Groups, names and dates are invented.
"""

# ruff: noqa: F811
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import (
    add_member,
    make_committee_item,
    make_committee_meeting,
    make_committee_section,
    make_committee_topic,
    make_user,
)
from tests.test_mcp_committee_tools import api, committee_group, run
from tests.test_mcp_server import (
    all_tools,
    call_tool,
    error_text,
    idp,  # noqa: F401
    mcp_client,
    member,
    rpc,
    token,
)
from tutti.clock import today
from tutti.config import Settings
from tutti.mcp_server.committee_tools import ResultDraft, register_committee_tools
from tutti.models import (
    CommitteeDecision,
    CommitteeItem,
    CommitteeMeeting,
    CommitteeOffice,
    CommitteeSeat,
    CommitteeTask,
    CommitteeTaskAssignee,
    Group,
    ItemOutcome,
    MeetingStatus,
)
from tutti.modules.ausschuss.common import Person
from tutti.modules.ausschuss.items import ItemValues, update_item
from tutti.modules.ausschuss.rubrics import create_rubric
from tutti.modules.ausschuss.seats import SeatValues, create_seat
from tutti.modules.ausschuss.templates import SectionValues, TemplateValues, create_template
from tutti.modules.ausschuss.topics import TopicValues, create_topic

SEPTEMBER = date(2026, 9, 17)


def next_day() -> str:
    """Returns a day ahead for the plans (a past day is only planned for taken-over minutes, #603).

    Computed at call time, so a run across midnight keeps the day in the future.
    """
    return (today() + timedelta(days=30)).isoformat()


class September:
    """A meeting of September with three items and a line-up with two people called Max.

    :param group: The group.
    :param meeting: The meeting.
    :param items: The three items by number, from 1.
    """

    def __init__(self, group: Group, meeting: CommitteeMeeting, items: list[CommitteeItem]) -> None:
        """Keeps the objects the tests refer to.

        :param group: The group.
        :param meeting: The meeting.
        :param items: The items in agenda order.
        """
        self.group = group
        self.meeting = meeting
        self.items = items


def september(db: Session) -> September:
    """Builds the meeting of September for the member of the tests (role Ausschuss).

    The line-up: Anna Beispiel (function Kassier), Anton Muster (nickname Toni), and two members
    called Max, so "Max" alone is ambiguous.

    :param db: Database session, committed at the end.
    :return: The data.
    """
    group = committee_group(db)
    member(db, group, extra_roles=("committee",))
    anna = add_member(db, group, make_user(db, "Anna Beispiel"))
    anton = add_member(db, group, make_user(db, "Anton Muster"))
    max_muster = add_member(db, group, make_user(db, "Max Muster"))
    max_beispiel = add_member(db, group, make_user(db, "Max Beispiel"))
    create_seat(db, group, SeatValues(person=Person(anna.id, None), function="Kassier"))
    create_seat(db, group, SeatValues(person=Person(anton.id, None), short_name="Toni"))
    create_seat(db, group, SeatValues(person=Person(max_muster.id, None)))
    create_seat(db, group, SeatValues(person=Person(max_beispiel.id, None)))
    meeting = make_committee_meeting(db, group, SEPTEMBER, title="Sitzung September")
    section = make_committee_section(db, group, meeting, "Allgemeines")
    items = [
        make_committee_item(db, group, section, title)
        for title in ("Begrüßung", "Neue Notenpulte", "Jahresfest")
    ]
    return September(group, meeting, items)


def state(db: Session) -> dict[str, Any]:
    """Reads what the tools may change, to compare before and after.

    :param db: Database session.
    :return: Results and versions of the items, and the numbers of decisions, tasks, assignees,
        meetings and topics.
    """
    db.expire_all()
    return {
        "items": sorted(
            (str(item.id), item.result, item.version, item.outcome)
            for item in db.scalars(select(CommitteeItem))
        ),
        "decisions": sorted(decision.text for decision in db.scalars(select(CommitteeDecision))),
        "tasks": sorted(task.title for task in db.scalars(select(CommitteeTask))),
        "assignees": len(list(db.scalars(select(CommitteeTaskAssignee)))),
        "meetings": len(list(db.scalars(select(CommitteeMeeting)))),
    }


def minutes_arguments(data: September, **extra: Any) -> dict[str, Any]:
    """Builds the arguments of ``write_minutes`` for the sample minutes of September.

    :param data: The meeting.
    :param extra: Further arguments, e.g. ``dry_run``.
    :return: The arguments: results, a decision with votes and amount, two tasks.
    """
    return {
        "meeting_id": str(data.meeting.id),
        "results": [
            {"item": "1", "result": "Der Vorsitzende begrüßt die Anwesenden.", "outcome": "done"},
            {"item": "2", "result": "Zwei neue Notenpulte werden gekauft.", "outcome": "done"},
        ],
        "decisions": [
            {
                "item": "2",
                "text": "Zwei Notenpulte für 349,90 Euro kaufen",
                "votes_yes": 5,
                "votes_no": 1,
                "amount": "349.90",
            }
        ],
        "tasks": [
            {
                "item": "2",
                "title": "Angebote einholen",
                "people": ["Kassier"],
                "due_on": "2026-09-30",
            },
            {"item": "3", "title": "Saal reservieren", "people": ["Toni?", "Frau Gast"]},
        ],
        "group": "beispielstadt",
        **extra,
    }


# --- Listing, prompts -------------------------------------------------------------------------


def test_write_tools_and_prompts_are_listed(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The writing tools are offered as writing, with the dry run in the description."""
    with mcp_client(app, settings, db_session, idp) as test_client:
        tools = all_tools(test_client, db_session, idp)
        prompts = rpc(test_client, token(idp), "prompts/list", {})["prompts"]
        meeting = rpc(
            test_client,
            token(idp),
            "prompts/get",
            {"name": "prepare_meeting", "arguments": {"day": "2026-10-15"}},
        )
        minutes = rpc(
            test_client,
            token(idp),
            "prompts/get",
            {"name": "write_minutes", "arguments": {"notes": "TOP 1: Pulte gekauft"}},
        )
    by_name = {tool["name"]: tool for tool in tools}
    for name in ("plan_meeting", "write_minutes", "add_topic", "update_committee_task"):
        assert by_name[name]["annotations"]["readOnlyHint"] is False
    assert "dry_run=true" in by_name["plan_meeting"]["description"]
    assert "never closes" in by_name["write_minutes"]["description"]
    assert {"prepare_meeting", "write_minutes"} <= {entry["name"] for entry in prompts}
    meeting_text = "\n".join(message["content"]["text"] for message in meeting["messages"])
    assert "plan_meeting" in meeting_text
    assert "2026-10-15" in meeting_text
    minutes_text = "\n".join(message["content"]["text"] for message in minutes["messages"])
    assert "write_minutes" in minutes_text
    assert "TOP 1: Pulte gekauft" in minutes_text
    assert "never close" in minutes_text


# --- write_minutes: acceptance ----------------------------------------------------------------


def test_minutes_of_september_are_checked_in_one_call_and_entered_in_a_second(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The sample minutes: the default is a dry run that writes nothing; dry_run=false writes."""
    data = september(db_session)
    before = state(db_session)
    with mcp_client(app, settings, db_session, idp) as test_client:
        preview = run(test_client, idp, "write_minutes", minutes_arguments(data))
        assert state(db_session) == before
        written = run(test_client, idp, "write_minutes", minutes_arguments(data, dry_run=False))
        again = run(test_client, idp, "write_minutes", minutes_arguments(data, dry_run=False))
    assert preview["dry_run"] is True
    assert preview["written"] is False
    assert preview["summary"] == {
        "results": 2,
        "results_replaced": 0,
        "decisions": 1,
        "tasks": 2,
        "skipped": 0,
    }
    assert preview["tasks"][0]["people"] == ["Anna Beispiel"]
    assert preview["tasks"][1]["people"] == ["Anton Muster?", "Frau Gast"]
    assert written["dry_run"] is False
    assert written["written"] is True
    assert written["failed"] == []
    assert len(written["results"]) == 2
    assert written["meeting"]["status"] == "planned"
    after = state(db_session)
    assert after["decisions"] == ["Zwei Notenpulte für 349,90 Euro kaufen"]
    assert after["tasks"] == ["Angebote einholen", "Saal reservieren"]
    assert after["assignees"] == 3
    by_title = {entry[0]: entry for entry in after["items"] if entry[1]}
    assert len(by_title) == 2
    assert {entry[3] for entry in by_title.values()} == {ItemOutcome.DONE}
    # A second run writes nothing new: the results are the same, decision and tasks are there
    assert again["written"] is False
    assert state(db_session) == after
    assert {entry["kind"] for entry in again["skipped"]} == {"result", "decision", "task"}
    # The tool never closes the minutes
    assert db_session.get(CommitteeMeeting, data.meeting.id).status == MeetingStatus.PLANNED


def test_a_name_that_fits_two_people_asks_instead_of_writing(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """ "Max" is two members: the answer is a question and nothing is written, dry run or not."""
    data = september(db_session)
    before = state(db_session)
    arguments = {
        "meeting_id": str(data.meeting.id),
        "tasks": [{"item": "2", "title": "Einladung schreiben", "people": ["Max"]}],
    }
    with mcp_client(app, settings, db_session, idp) as test_client:
        dry = run(test_client, idp, "write_minutes", arguments)
        real = run(test_client, idp, "write_minutes", {**arguments, "dry_run": False})
        clear = run(
            test_client,
            idp,
            "write_minutes",
            {**arguments, "tasks": [{**arguments["tasks"][0], "people": ["Max Muster"]}]},
        )
    for question in (dry, real):
        assert question["written"] is False
        assert "Welches Mitglied" in question["question"]
        assert "membership_ids" in question["question"]
        names = {candidate["name"] for candidate in question["ambiguous"][0]["candidates"]}
        assert names == {"Max Muster", "Max Beispiel"}
    assert state(db_session) == before
    assert clear["tasks"][0]["people"] == ["Max Muster"]


def test_a_membership_chosen_after_the_question_is_written(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """With ``membership_ids`` the task goes to that member."""
    data = september(db_session)
    with mcp_client(app, settings, db_session, idp) as test_client:
        question = run(
            test_client,
            idp,
            "write_minutes",
            {
                "meeting_id": str(data.meeting.id),
                "tasks": [{"item": "2", "title": "Einladung schreiben", "people": ["Max"]}],
            },
        )
        chosen = question["ambiguous"][0]["candidates"][0]
        written = run(
            test_client,
            idp,
            "write_minutes",
            {
                "meeting_id": str(data.meeting.id),
                "tasks": [
                    {
                        "item": "2",
                        "title": "Einladung schreiben",
                        "membership_ids": [chosen["membership_id"]],
                    }
                ],
                "dry_run": False,
            },
        )
    assert written["tasks"][0]["people"] == [chosen["name"]]


def test_closed_minutes_are_refused_and_stay_as_they_are(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A meeting in signing or final is refused with a clear message, dry run or not."""
    data = september(db_session)
    results: list[dict[str, Any]] = []
    with mcp_client(app, settings, db_session, idp) as test_client:
        for closed in (MeetingStatus.FINAL, MeetingStatus.SIGNING):
            data.meeting.status = closed
            db_session.commit()
            before = state(db_session)
            for dry_run in (True, False):
                results.append(
                    call_tool(
                        test_client,
                        token(idp),
                        "write_minutes",
                        minutes_arguments(data, dry_run=dry_run),
                    )
                )
                assert state(db_session) == before
    assert len(results) == 4
    for result in results:
        assert "abgeschlossen" in error_text(result)
        assert "wird nicht geändert" in error_text(result)


def test_a_result_that_is_there_is_not_replaced_without_overwrite(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """An item with a result is skipped; ``overwrite`` per entry or for all replaces it."""
    data = september(db_session)
    item = data.items[1]
    update_item(
        db_session,
        data.group,
        item,
        ItemValues(title=item.title, preparation=item.preparation, result="Vorläufiges Ergebnis"),
        item.version,
    )
    db_session.commit()
    plain = {
        "meeting_id": str(data.meeting.id),
        "results": [{"item": "2", "result": "Endgültiges Ergebnis"}],
        "dry_run": False,
    }
    with mcp_client(app, settings, db_session, idp) as test_client:
        before = state(db_session)
        kept = run(test_client, idp, "write_minutes", plain)
        assert state(db_session) == before
        preview = run(
            test_client, idp, "write_minutes", {**plain, "overwrite": True, "dry_run": True}
        )
        by_entry = run(
            test_client,
            idp,
            "write_minutes",
            {**plain, "results": [{**plain["results"][0], "overwrite": True}]},
        )
    assert kept["written"] is False
    assert kept["skipped"][0]["reason"].startswith("Der Punkt hat schon ein Ergebnis")
    assert kept["skipped"][0]["current"] == "Vorläufiges Ergebnis"
    assert preview["summary"]["results_replaced"] == 1
    assert preview["results"][0]["replaces"] == "Vorläufiges Ergebnis"
    assert by_entry["written"] is True
    db_session.expire_all()
    assert db_session.get(CommitteeItem, item.id).result == "Endgültiges Ergebnis"


def test_an_outcome_is_set_although_the_result_is_kept_and_a_set_outcome_is_not_changed(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The outcome is a state of its own: ``deferred`` moves an open item on without
    ``overwrite`` and leaves the result text; an item that is ``done`` keeps both, with a reason."""
    data = september(db_session)
    for item, outcome in zip(data.items[:2], (None, ItemOutcome.DONE), strict=True):
        update_item(
            db_session,
            data.group,
            item,
            ItemValues(title=item.title, preparation=item.preparation, result="Vorläufig"),
            item.version,
            outcome,
        )
    db_session.commit()
    arguments = {
        "meeting_id": str(data.meeting.id),
        "results": [
            {"item": "1", "result": "Neu", "outcome": "deferred"},
            {"item": "2", "result": "Neu", "outcome": "deferred"},
        ],
    }
    with mcp_client(app, settings, db_session, idp) as test_client:
        preview = run(test_client, idp, "write_minutes", arguments)
        written = run(test_client, idp, "write_minutes", {**arguments, "dry_run": False})
    assert preview["summary"]["results"] == 1
    assert preview["summary"]["results_replaced"] == 0
    assert preview["results"][0]["outcome"] == "deferred"
    assert "result" not in preview["results"][0]
    assert [entry["item"] for entry in preview["skipped"]] == [2]
    assert "outcome wurde nicht gesetzt" in preview["skipped"][0]["reason"]
    assert [entry["item"] for entry in written["results"]] == [1]
    db_session.expire_all()
    first, second = (db_session.get(CommitteeItem, item.id) for item in data.items[:2])
    assert (first.result, first.outcome) == ("Vorläufig", ItemOutcome.DEFERRED)
    assert (second.result, second.outcome) == ("Vorläufig", ItemOutcome.DONE)


def test_wrong_entries_are_listed_and_nothing_is_written(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """An unknown item or a result twice for one item is an error per entry; nothing is written."""
    data = september(db_session)
    before = state(db_session)
    with mcp_client(app, settings, db_session, idp) as test_client:
        answer = run(
            test_client,
            idp,
            "write_minutes",
            {
                "meeting_id": str(data.meeting.id),
                "results": [
                    {"item": "2", "result": "Ja"},
                    {"item": "2", "result": "Nein"},
                    {"item": "9", "result": "Gibt es nicht"},
                ],
                "tasks": [{"item": "7", "title": "Irgendwas"}],
                "dry_run": False,
            },
        )
        empty = call_tool(
            test_client, token(idp), "write_minutes", {"meeting_id": str(data.meeting.id)}
        )
    assert answer["written"] is False
    assert len(answer["errors"]) == 3
    assert "Punkte: 1 Begrüßung, 2 Neue Notenpulte, 3 Jahresfest" in answer["errors"][1]["error"]
    assert "mehrfach" in answer["errors"][0]["error"]
    assert "Nichts zu schreiben" in error_text(empty)
    assert state(db_session) == before


def test_a_newer_version_is_reported_as_a_conflict() -> None:
    """A 409 for one result is a ``conflict`` entry; the other entries are still written."""
    meeting = {
        "id": "m1",
        "title": "Sitzung",
        "day": "2026-09-17",
        "status": "running",
        "sections": [
            {
                "name": "Allgemeines",
                "items": [
                    {
                        "id": "i1",
                        "number": 1,
                        "title": "Eins",
                        "result": None,
                        "outcome": "open",
                        "version": 3,
                    },
                    {
                        "id": "i2",
                        "number": 2,
                        "title": "Zwei",
                        "result": None,
                        "outcome": "open",
                        "version": 1,
                    },
                ],
            }
        ],
    }
    writes: list[tuple[str, str]] = []

    async def fake_call(
        ctx: Any, group: Any, method: str, path: str, params: Any = None, body: Any = None
    ) -> Any:
        """Answers the reads with the sample data and refuses the first PATCH with a 409."""
        if method == "GET":
            if path.endswith(("/decisions", "/tasks")):
                return {"items": [], "total": 0, "page": 1, "per_page": 200}
            return [] if path.endswith("/seats") else meeting
        writes.append((method, path))
        if path.endswith("/i1"):
            raise ToolError("Tutti antwortet 409: Der Punkt wurde inzwischen geändert.")
        return {"id": path}

    tools: dict[str, Callable[..., Any]] = {}

    class Collector:
        """Takes the tools as the server would, to call them directly."""

        def tool(self, **_options: Any) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
            def register(function: Callable[..., Any]) -> Callable[..., Any]:
                tools[function.__name__] = function
                return function

            return register

    register_committee_tools(Collector(), fake_call)  # type: ignore[arg-type]
    import asyncio
    import uuid

    answer = asyncio.run(
        tools["write_minutes"](
            None,
            uuid.uuid4(),
            results=[
                ResultDraft(item="1", result="A"),
                ResultDraft(item="2", result="B"),
            ],
            dry_run=False,
        )
    )
    assert answer["written"] is True
    assert answer["failed"] == [
        {
            "kind": "result",
            "entry": "Punkt 1",
            "error": answer["failed"][0]["error"],
            "conflict": True,
        }
    ]
    assert [entry["item"] for entry in answer["results"]] == [2]
    assert writes == [("PATCH", "/committee/items/i1"), ("PATCH", "/committee/items/i2")]


# --- plan_meeting -----------------------------------------------------------------------------


def planning(db: Session) -> tuple[Group, CommitteeMeeting]:
    """Builds a group with a default template, an earlier meeting with a task and two topics.

    :param db: Database session, committed at the end.
    :return: The group and the earlier meeting.
    """
    data = september(db)
    group = data.group
    rubric = create_rubric(db, group, "Vorstand")
    create_template(
        db,
        group,
        TemplateValues(
            name="Monatssitzung",
            title="Monatssitzung",
            location="Probenraum",
            is_default=True,
            sections=[SectionValues(rubric_id=rubric.id)],
        ),
    )
    # A task at the earlier meeting, which is closed like the minutes of a past meeting
    from tutti.modules.ausschuss.tasks import TaskValues, create_task

    create_task(
        db,
        group,
        data.meeting,
        TaskValues(title="Angebote einholen", item_id=data.items[1].id),
    )
    data.meeting.status = MeetingStatus.FINAL
    db.commit()
    make_committee_topic(db, group, "Jugendkonzert")
    create_topic(
        db,
        group,
        TopicValues(title="Zu spät dran", wanted_for=today().replace(day=1) + timedelta(days=400)),
    )
    db.commit()
    return group, data.meeting


def test_plan_meeting_shows_the_plan_and_writes_nothing_by_default(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The dry run names template, topics, carried-over items and open tasks; the database stays."""
    group, earlier = planning(db_session)
    before = state(db_session)
    with mcp_client(app, settings, db_session, idp) as test_client:
        preview = run(test_client, idp, "plan_meeting", {"day": next_day()})
        clash = run(test_client, idp, "plan_meeting", {"day": SEPTEMBER.isoformat()})
    assert state(db_session) == before
    assert preview["dry_run"] is True
    assert preview["written"] is False
    assert preview["template"] == "Monatssitzung"
    assert preview["title"] == "Monatssitzung"
    assert preview["location"] == "Probenraum"
    assert preview["last_meeting"]["id"] == str(earlier.id)
    assert [topic["title"] for topic in preview["topics"]] == ["Jugendkonzert"]
    assert preview["topics"][0]["reason"] == "open"
    assert [entry["title"] for entry in preview["carried_over"]] == [
        "Begrüßung",
        "Neue Notenpulte",
        "Jahresfest",
    ]
    assert [task["title"] for task in preview["open_tasks_of_last_meeting"]] == [
        "Angebote einholen"
    ]
    assert clash["written"] is False
    assert any("same_day_ok" in error for error in clash["errors"])


def test_plan_meeting_creates_the_meeting_with_topics_and_carried_items(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """dry_run=false plans the meeting, puts the topic on it and takes the open items over."""
    planning(db_session)
    with mcp_client(app, settings, db_session, idp) as test_client:
        written = run(
            test_client,
            idp,
            "plan_meeting",
            {"day": next_day(), "chair": "Toni", "carry_over": True, "dry_run": False},
        )
        listed = run(test_client, idp, "list_meetings", {})
    assert written["written"] is True
    assert written["failed"] == []
    view = written["meeting"]
    titles = [item["title"] for section in view["agenda"] for item in section.get("items", [])]
    assert sorted(titles) == ["Begrüßung", "Jahresfest", "Jugendkonzert", "Neue Notenpulte"]
    assert view["chair"] == "Anton Muster"
    assert view["status"] == "planned"
    assert listed["total"] == 2


def test_plan_meeting_without_carry_over_and_with_a_chosen_topic(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """``carry_over=false`` and an empty ``topic_ids`` plan an empty agenda from the template."""
    planning(db_session)
    with mcp_client(app, settings, db_session, idp) as test_client:
        written = run(
            test_client,
            idp,
            "plan_meeting",
            {"day": next_day(), "carry_over": False, "topic_ids": [], "dry_run": False},
        )
    assert written["written"] is True
    assert [
        item for section in written["meeting"]["agenda"] for item in section.get("items", [])
    ] == []


def test_plan_meeting_asks_for_an_unclear_chair_and_refuses_unknown_templates(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A chair named "Max" is a question; an unknown template names the templates there are."""
    planning(db_session)
    before = state(db_session)
    with mcp_client(app, settings, db_session, idp) as test_client:
        question = run(test_client, idp, "plan_meeting", {"day": next_day(), "chair": "Max"})
        unknown = call_tool(
            test_client,
            token(idp),
            "plan_meeting",
            {"day": next_day(), "template": "Gibt es nicht"},
        )
        late = run(
            test_client,
            idp,
            "plan_meeting",
            {"day": next_day(), "start_time": "18:10", "dry_run": False},
        )
    assert "Welches Mitglied" in question["question"]
    assert "Monatssitzung" in error_text(unknown)
    assert "15 Minuten" in late["errors"][0]
    assert state(db_session) == before


def test_plan_meeting_names_the_argument_of_the_unclear_person_and_plans_with_the_membership(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """An unclear chair asks for ``chair_membership_id``, an unclear minute taker for
    ``minutes_by_membership_id``; with the memberships the meeting is planned (dry run and real)."""
    planning(db_session)
    before = state(db_session)
    day = {"day": next_day()}
    with mcp_client(app, settings, db_session, idp) as test_client:
        chair_question = run(test_client, idp, "plan_meeting", {**day, "chair": "Max"})
        minutes_question = run(
            test_client, idp, "plan_meeting", {**day, "chair": "Toni", "minutes_by": "Max"}
        )
        assert state(db_session) == before
        chair_id, minutes_id = (
            question["ambiguous"][0]["candidates"][index]["membership_id"]
            for question, index in ((chair_question, 0), (minutes_question, 1))
        )
        chosen = {**day, "chair_membership_id": chair_id, "minutes_by_membership_id": minutes_id}
        preview = run(test_client, idp, "plan_meeting", chosen)
        written = run(test_client, idp, "plan_meeting", {**chosen, "dry_run": False})
    assert "chair_membership_id" in chair_question["question"]
    assert "minutes_by_membership_id" not in chair_question["question"]
    assert "minutes_by_membership_id" in minutes_question["question"]
    assert "chair_membership_id" not in minutes_question["question"]
    assert preview["written"] is False
    assert preview["chair"] != preview["minutes_by"]
    assert {preview["chair"], preview["minutes_by"]} <= {"Max Muster", "Max Beispiel"}
    assert written["written"] is True
    assert written["meeting"]["chair"] == preview["chair"]
    assert written["meeting"]["minutes_by"] == preview["minutes_by"]


def test_plan_meeting_ends_with_the_same_sentence_with_or_without_confidential_topics(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The closing note does not tell whether a confidential topic exists."""
    group, _ = planning(db_session)
    plain = {"day": next_day(), "carry_over": False}
    sentence = "Vertrauliche Punkte übernimmt ein Mitglied in Tutti."
    with mcp_client(app, settings, db_session, idp) as test_client:
        without_dry = run(test_client, idp, "plan_meeting", plain)
        make_committee_topic(db_session, group, "Personalfrage", confidential=True)
        with_dry = run(test_client, idp, "plan_meeting", plain)
        with_real = run(test_client, idp, "plan_meeting", {**plain, "dry_run": False})
    assert without_dry["note"] == with_dry["note"]
    assert [topic["title"] for topic in with_dry["topics"]] == ["Jugendkonzert"]
    for answer in (without_dry, with_dry, with_real):
        assert answer["note"].endswith(sentence)


# --- add_topic, update_committee_task ---------------------------------------------------------


def test_add_topic_writes_at_once_and_refuses_a_confidential_one(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A topic is submitted at once, with a rubric by name; a confidential one answers 403."""
    data = september(db_session)
    create_rubric(db_session, data.group, "Finanzen")
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as test_client:
        added = run(
            test_client,
            idp,
            "add_topic",
            {"title": "Neue Notenmappen", "rubric": "finanzen", "wanted_for": "2026-10-01"},
        )
        secret = call_tool(
            test_client, token(idp), "add_topic", {"title": "Heimlich", "confidential": True}
        )
        unknown = call_tool(
            test_client, token(idp), "add_topic", {"title": "X", "rubric": "Gibt es nicht"}
        )
        listed = api(test_client, idp, "GET", "/committee/topics")
    assert added["written"] is True
    assert added["topic"]["title"] == "Neue Notenmappen"
    assert added["topic"]["status"] == "requested"
    assert added["topic"]["wanted_for"] == "2026-10-01"
    assert "403" in error_text(secret)
    assert "Vertrauliche Themen" in error_text(secret)
    assert "Rubrik" in error_text(unknown)
    assert "Heimlich" not in str(listed)


def test_update_committee_task_changes_status_people_and_due_day(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Status, people and due day change at once; no change or both due fields are refused."""
    data = september(db_session)
    with mcp_client(app, settings, db_session, idp) as test_client:
        written = run(test_client, idp, "write_minutes", minutes_arguments(data, dry_run=False))
        task_id = written["tasks"][0]["id"]
        changed = run(
            test_client,
            idp,
            "update_committee_task",
            {
                "task_id": task_id,
                "status": "in_progress",
                "people": ["Toni", "Anna"],
                "due_on": "2026-10-10",
            },
        )
        done = run(
            test_client,
            idp,
            "update_committee_task",
            {"task_id": task_id, "status": "done", "clear_due_on": True},
        )
        unclear = run(
            test_client, idp, "update_committee_task", {"task_id": task_id, "people": ["Max"]}
        )
        nothing = call_tool(test_client, token(idp), "update_committee_task", {"task_id": task_id})
        both = call_tool(
            test_client,
            token(idp),
            "update_committee_task",
            {"task_id": task_id, "due_on": "2026-10-10", "clear_due_on": True},
        )
        gone = call_tool(
            test_client,
            token(idp),
            "update_committee_task",
            {"task_id": "00000000-0000-4000-8000-000000000000", "status": "done"},
        )
    assert changed["task"]["status"] == "in_progress"
    assert sorted(changed["task"]["people"]) == ["Anna Beispiel", "Anton Muster"]
    assert changed["task"]["due_on"] == "2026-10-10"
    assert done["task"]["status"] == "done"
    assert "due_on" not in done["task"]
    assert "Welches Mitglied" in unclear["question"]
    assert "Keine Änderung" in error_text(nothing)
    assert "schließen sich aus" in error_text(both)
    assert "404" in error_text(gone)


def test_update_committee_task_also_works_after_the_minutes_are_closed(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Ticking off a task of closed minutes works, as in the app; the minutes stay closed."""
    data = september(db_session)
    with mcp_client(app, settings, db_session, idp) as test_client:
        written = run(test_client, idp, "write_minutes", minutes_arguments(data, dry_run=False))
        data.meeting.status = MeetingStatus.FINAL
        db_session.commit()
        done = run(
            test_client,
            idp,
            "update_committee_task",
            {"task_id": written["tasks"][0]["id"], "status": "done"},
        )
    assert done["task"]["status"] == "done"
    assert db_session.get(CommitteeMeeting, data.meeting.id).status == MeetingStatus.FINAL


# --- Closing and mail are refused -------------------------------------------------------------


@pytest.mark.parametrize("target", ["final", "review"])
def test_an_assistant_never_closes_the_minutes(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, target: str
) -> None:
    """Closing is 403 through ``call_api`` even for the role Ausschuss; the other steps work."""
    data = september(db_session)
    path = f"/committee/meetings/{data.meeting.id}/status"
    with mcp_client(app, settings, db_session, idp) as test_client:
        running = api(test_client, idp, "POST", path, body={"status": "running"})
        answer = api(test_client, idp, "POST", path, body={"status": target})
    assert not running["isError"]
    db_session.expire_all()
    status = db_session.get(CommitteeMeeting, data.meeting.id).status
    if target == "final":
        assert "403" in error_text(answer)
        assert "KI-Assistenten" in error_text(answer)
        assert status == MeetingStatus.RUNNING
    else:
        assert not answer["isError"]
        assert status == MeetingStatus.REVIEW


def test_an_assistant_never_reopens_closed_minutes_or_sends_mail(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Reopening and sending to the committee answer 403 with a clear message."""
    data = september(db_session)
    data.meeting.status = MeetingStatus.FINAL
    db_session.commit()
    base = f"/committee/meetings/{data.meeting.id}"
    with mcp_client(app, settings, db_session, idp) as test_client:
        reopened = api(
            test_client,
            idp,
            "POST",
            f"{base}/status",
            body={"status": "review", "reason": "Fehler"},
        )
        sent = api(
            test_client,
            idp,
            "POST",
            f"{base}/send",
            body={"member_ids": ["00000000-0000-4000-8000-000000000000"]},
        )
    assert "403" in error_text(reopened)
    assert "Wiedereröffnen" in error_text(reopened)
    assert "403" in error_text(sent)
    assert "Senden an den Ausschuss" in error_text(sent)
    db_session.expire_all()
    assert db_session.get(CommitteeMeeting, data.meeting.id).status == MeetingStatus.FINAL


def test_the_rights_an_assistant_sees_leave_out_the_confidential_one(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """``list_groups`` (``GET /me`` of the server) lists no ``ausschuss.vertraulich``."""
    data = september(db_session)
    with mcp_client(app, settings, db_session, idp) as test_client:
        groups = run(test_client, idp, "list_groups", {})
    held = groups["groups"][0]["permissions"] if "groups" in groups else groups[0]["permissions"]
    assert "ausschuss.schreiben" in held
    assert "ausschuss.freigeben" in held
    assert "ausschuss.vertraulich" not in held
    # The same member holds it in the app itself
    from tutti.access import load_group_context
    from tutti.models import User

    user = db_session.scalar(select(User).where(User.display_name.like("Mitglied%")))
    assert load_group_context(data.group.slug, user, db_session).can("ausschuss.vertraulich")


def test_plan_meeting_does_not_expect_auditors(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The tool lists nobody who only holds an office outside the committee (#1448)."""
    group, _earlier = planning(db_session)
    auditor = CommitteeOffice(group_id=group.id, name="Kassenprüfer", in_committee=False)
    treasurer = CommitteeOffice(group_id=group.id, name="Kassier")
    db_session.add_all([auditor, treasurer])
    db_session.flush()
    db_session.add_all(
        [
            CommitteeSeat(group_id=group.id, name="Prüfer", office_id=auditor.id),
            CommitteeSeat(group_id=group.id, name="Kassierin", office_id=treasurer.id),
        ]
    )
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as test_client:
        written = run(test_client, idp, "plan_meeting", {"day": next_day(), "dry_run": False})
    assert written["written"] is True
    assert [entry["name"] for entry in written["meeting"]["attendance"]] == ["Kassierin"]
