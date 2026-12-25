# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for the committee and of the opt-out "confidential" (#602, part 1).

Covers ``list_meetings``, ``get_meeting``, ``search_minutes``, ``list_committee_tasks`` and
``list_decisions``, the name resolution over the line-up (``tutti.mcp_server.people``) and the rule
that an assistant never gets confidential items, even for a member with ``ausschuss.vertraulich``:
through the tools and through ``call_api`` alike, while the same member sees them in the normal API.
The server runs around the test app like in ``tests/test_mcp_server.py``, whose helpers are reused.
Groups, names and dates are invented.
"""

# ruff: noqa: F811
import json
import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import (
    add_member,
    make_committee_item,
    make_committee_meeting,
    make_committee_section,
    make_committee_topic,
    make_group,
    make_user,
)
from tests.test_mcp_server import (
    all_tools,
    call_tool,
    error_text,
    idp,  # noqa: F401
    mcp_client,
    member,
    payload,
    token,
)
from tutti.access import get_api_group_context, load_group_context
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.roles import COMMITTEE_KEY, standard_role
from tutti.mcp_server.committee_tools import clip, compact_hit, find_item, seat_candidates
from tutti.mcp_server.people import People, match_members
from tutti.models import CommitteeMeeting, Group, Membership, Role
from tutti.modules.ausschuss.access import CONFIDENTIAL, own_confidential_visible
from tutti.modules.ausschuss.common import Person
from tutti.modules.ausschuss.decisions import DecisionValues, create_decision
from tutti.modules.ausschuss.seats import SeatValues, create_seat
from tutti.modules.ausschuss.tasks import AssigneeValues, TaskValues, create_task, tasks_of

BASE = "/api/v1/g/beispielstadt/committee"
SECRET_WORDS = ("Personalfrage", "Gehaltserhöhung", "Vertrag prüfen", "Gehalt abstimmen")


def test_an_agenda_item_is_found_by_number_and_not_by_another_digit() -> None:
    """A superscript two is no reference to item 2, and no error either (#1189)."""
    items = [
        {"id": str(uuid.uuid4()), "number": number, "title": title}
        for number, title in ((1, "Begrüßung"), (2, "Notenpulte"))
    ]
    assert find_item(items, "#2") == items[1]
    assert find_item(items, "²") is None


class Minutes:
    """The data of one test: a meeting with an open and a confidential item and three people.

    :param group: The group.
    :param meeting: The meeting.
    :param viewer: Membership of the member who reads (holds ``ausschuss.vertraulich``).
    :param anna: Membership of Anna Beispiel.
    :param secret_item_id: Id of the confidential item.
    """

    def __init__(
        self, group: Group, meeting: CommitteeMeeting, viewer: Membership, anna: Membership
    ) -> None:
        """Keeps the objects the tests refer to.

        :param group: The group.
        :param meeting: The meeting.
        :param viewer: Membership of the member who reads.
        :param anna: Membership of Anna Beispiel.
        """
        self.group = group
        self.meeting = meeting
        self.viewer = viewer
        self.anna = anna
        self.section_id = None
        self.secret_item_id = None
        self.open_item_id = None


def committee_group(db: Session) -> Group:
    """Creates the group ``beispielstadt`` with the module Ausschuss switched on.

    :param db: Database session, committed at the end.
    :return: The group.
    """
    group = make_group(db, "beispielstadt", "Stadtkapelle Beispielstadt")
    group.enabled_modules = [*group.enabled_modules, "ausschuss"]
    db.commit()
    return group


def build_minutes(
    db: Session, *, group: Group | None = None, viewer: Membership | None = None
) -> Minutes:
    """Creates a meeting with an open and a confidential item, each with decision and task.

    The reader holds the role Ausschuss, so ``ausschuss.vertraulich`` too. The line-up has Anna
    Beispiel (function Kassier), Anton Muster (nickname Toni) and a seat held by a free name.

    :param db: Database session, committed at the end.
    :param group: The group with the module on; created when left out.
    :param viewer: Member who reads; created when left out.
    :return: The data.
    """
    group = group or committee_group(db)
    viewer = viewer or member(db, group, extra_roles=("committee",))
    anna = add_member(db, group, make_user(db, "Anna Beispiel"))
    anton = add_member(db, group, make_user(db, "Anton Muster"))
    create_seat(
        db, group, SeatValues(person=Person(anna.id, None), function="Kassier", short_name="Anni")
    )
    create_seat(db, group, SeatValues(person=Person(anton.id, None), short_name="Toni"))
    create_seat(db, group, SeatValues(person=Person(None, "Frau Gast"), function="Schriftführerin"))
    meeting = make_committee_meeting(db, group, today() + timedelta(days=20), title="Sitzung Mai")
    section = make_committee_section(db, group, meeting, "Finanzen")
    open_item = make_committee_item(db, group, section, "Neue Notenpulte")
    secret_item = make_committee_item(db, group, section, "Personalfrage", confidential=True)
    create_decision(
        db,
        group,
        meeting,
        DecisionValues(
            text="Zwei neue Notenpulte kaufen",
            item_id=open_item.id,
            votes_yes=5,
            votes_no=1,
            amount=Decimal("349.90"),
        ),
    )
    create_decision(
        db,
        group,
        meeting,
        DecisionValues(text="Gehaltserhöhung für den Dirigenten", item_id=secret_item.id),
    )
    overdue = today() - timedelta(days=3)
    create_task(
        db,
        group,
        meeting,
        TaskValues(
            title="Angebote einholen",
            due_on=overdue,
            item_id=open_item.id,
            assignees=(AssigneeValues(person=Person(anna.id, None)),),
        ),
    )
    create_task(
        db,
        group,
        meeting,
        TaskValues(
            title="Vertrag prüfen",
            due_on=overdue,
            item_id=secret_item.id,
            assignees=(AssigneeValues(person=Person(anna.id, None)),),
        ),
    )
    create_task(
        db,
        group,
        meeting,
        TaskValues(
            title="Saal reservieren",
            assignees=(AssigneeValues(person=Person(None, "Frau Gast")),),
        ),
    )
    db.commit()
    minutes = Minutes(group, meeting, viewer, anna)
    minutes.section_id = section.id
    minutes.open_item_id = open_item.id
    minutes.secret_item_id = secret_item.id
    return minutes


def run(client: TestClient, idp: FakeIdp, name: str, arguments: dict[str, Any]) -> Any:
    """Calls a tool as the default member and reads its answer.

    :param client: Client of the MCP app.
    :param idp: The fake provider.
    :param name: Tool name.
    :param arguments: Arguments of the tool.
    :return: The parsed answer.
    """
    return payload(call_tool(client, token(idp), name, arguments))


def api(client: TestClient, idp: FakeIdp, method: str, path: str, **arguments: Any) -> Any:
    """Calls a route of the group through ``call_api`` and returns the raw result of the tool.

    :param client: Client of the MCP app.
    :param idp: The fake provider.
    :param method: HTTP method.
    :param path: Path below the group.
    :param arguments: Further arguments of ``call_api`` (``query``, ``body``).
    :return: The ``result`` of the tool call.
    """
    return call_tool(
        client,
        token(idp),
        "call_api",
        {"method": method, "path": path, "group": "beispielstadt", **arguments},
    )


def entries(result: dict[str, Any]) -> list[Any]:
    """Reads the entries of a ``call_api`` result for a route that lists.

    The server sends a list as one block per entry, none for an empty list, and a page as one
    block with its ``items``.

    :param result: ``result`` of a tool call.
    :return: The parsed entries.
    """
    assert not result["isError"], result
    blocks = [json.loads(block["text"]) for block in result["content"]]
    if len(blocks) == 1 and "per_page" in blocks[0]:
        return blocks[0]["items"]
    return blocks


def assert_nothing_secret(value: Any) -> None:
    """Checks that an answer holds no word of the confidential item.

    :param value: Any JSON value.
    """
    text = json.dumps(value, ensure_ascii=False)
    for word in SECRET_WORDS:
        assert word not in text, word


# --- Listing and rights ------------------------------------------------------------------------


def test_committee_tools_are_listed(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The reading tools of the committee are offered, all marked as read only."""
    with mcp_client(app, settings, db_session, idp) as test_client:
        tools = all_tools(test_client, db_session, idp)
    by_name = {tool["name"]: tool for tool in tools}
    for name in (
        "list_meetings",
        "get_meeting",
        "search_minutes",
        "list_committee_tasks",
        "list_decisions",
    ):
        assert by_name[name]["annotations"]["readOnlyHint"] is True
        assert "Confidential" in by_name[name]["description"] or name == "get_meeting"
    assert "never delivered to assistants" in by_name["get_meeting"]["description"]


def test_tools_say_that_the_module_is_off(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """With the module off every tool answers 404 with a message that names the module."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR)
    with mcp_client(app, settings, db_session, idp) as test_client:
        results = [
            call_tool(test_client, token(idp), name, arguments)
            for name, arguments in (
                ("list_meetings", {}),
                ("search_minutes", {"query": "Notenpulte"}),
                ("list_committee_tasks", {}),
                ("list_decisions", {}),
            )
        ]
    for result in results:
        assert "404" in error_text(result)
        assert "Ausschuss" in error_text(result)


def test_tools_need_the_read_right(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A member without ``ausschuss.lesen`` gets 403 from every tool, as from the API."""
    group = committee_group(db_session)
    member(db_session, group)
    with mcp_client(app, settings, db_session, idp) as test_client:
        results = [
            call_tool(test_client, token(idp), name, arguments)
            for name, arguments in (
                ("list_meetings", {}),
                ("search_minutes", {"query": "Notenpulte"}),
                ("list_committee_tasks", {}),
                ("list_decisions", {}),
            )
        ]
    for result in results:
        assert "403" in error_text(result)


# --- Reading ----------------------------------------------------------------------------------


def test_list_meetings_counts_what_the_assistant_may_see(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Items and open tasks leave out the confidential ones; the filters and the limit work."""
    minutes = build_minutes(db_session)
    make_committee_meeting(db_session, minutes.group, today() - timedelta(days=90), title="Alt")
    with mcp_client(app, settings, db_session, idp) as test_client:
        listed = run(test_client, idp, "list_meetings", {})
        limited = run(test_client, idp, "list_meetings", {"limit": 1})
        planned = run(test_client, idp, "list_meetings", {"status": "planned"})
        empty = run(test_client, idp, "list_meetings", {"year": 1999})
    assert [entry["title"] for entry in listed["meetings"]] == ["Sitzung Mai", "Alt"]
    first = listed["meetings"][0]
    assert first["id"] == str(minutes.meeting.id)
    assert first["items"] == 1
    assert first["open_tasks"] == 2
    assert listed["meetings"][1]["open_tasks"] == 0
    assert limited["total"] == 2
    assert limited["count"] == 1
    assert planned["total"] == 2
    assert empty == {"total": 0, "count": 0, "meetings": []}
    assert_nothing_secret(listed)


def test_get_meeting_reads_agenda_results_decisions_and_tasks(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The agenda comes with the decisions and tasks at each item, without the confidential one."""
    minutes = build_minutes(db_session)
    with mcp_client(app, settings, db_session, idp) as test_client:
        read = run(test_client, idp, "get_meeting", {"meeting_id": str(minutes.meeting.id)})
        missing = call_tool(
            test_client,
            token(idp),
            "get_meeting",
            {"meeting_id": "00000000-0000-0000-0000-000000000000"},
        )
    assert read["title"] == "Sitzung Mai"
    items = [item for section in read["agenda"] for item in section["items"]]
    assert [item["title"] for item in items] == ["Neue Notenpulte"]
    item = items[0]
    assert item["number"] == 1
    assert item["decisions"][0]["text"] == "Zwei neue Notenpulte kaufen"
    assert item["decisions"][0]["amount"] == "349.90"
    assert item["decisions"][0]["votes"] == {"yes": 5, "no": 1, "abstain": None}
    assert [task["title"] for task in item["tasks"]] == ["Angebote einholen"]
    assert item["tasks"][0]["people"] == ["Anna Beispiel"]
    assert item["tasks"][0]["overdue"] is True
    assert [task["title"] for task in read["tasks_without_item"]] == ["Saal reservieren"]
    assert "decisions_without_item" not in read
    assert "404" in error_text(missing)
    assert_nothing_secret(read)


def test_search_minutes_finds_the_open_item_and_never_the_confidential_one(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The search answers with compact hits; a word of the confidential item finds nothing."""
    build_minutes(db_session)
    with mcp_client(app, settings, db_session, idp) as test_client:
        found = run(test_client, idp, "search_minutes", {"query": "Notenpulte"})
        secret = run(test_client, idp, "search_minutes", {"query": "Gehaltserhöhung"})
        secret_title = run(test_client, idp, "search_minutes", {"query": "Personalfrage"})
    assert found["total"] >= 2
    kinds = {hit["kind"] for hit in found["hits"]}
    assert {"item", "decision"} <= kinds
    assert any("**" in hit.get("excerpt", "") for hit in found["hits"])
    assert all("meeting_id" in hit for hit in found["hits"])
    assert secret == {"total": 0, "page": 1, "count": 0, "hits": []}
    assert secret_title["total"] == 0


def test_list_committee_tasks_filters_by_person_meeting_and_overdue(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Open tasks by due day; a name, nickname or function finds the person of the line-up."""
    minutes = build_minutes(db_session)
    with mcp_client(app, settings, db_session, idp) as test_client:
        everything = run(test_client, idp, "list_committee_tasks", {})
        anna = run(test_client, idp, "list_committee_tasks", {"person": "Anna"})
        by_function = run(test_client, idp, "list_committee_tasks", {"person": "kassier"})
        by_nickname = run(test_client, idp, "list_committee_tasks", {"person": "Anni"})
        guest = run(test_client, idp, "list_committee_tasks", {"person": "Frau Gast"})
        nobody = run(test_client, idp, "list_committee_tasks", {"person": "Toni"})
        overdue = run(test_client, idp, "list_committee_tasks", {"overdue": True})
        of_meeting = run(
            test_client,
            idp,
            "list_committee_tasks",
            {"meeting_id": str(minutes.meeting.id), "limit": 1},
        )
    assert [task["title"] for task in everything["tasks"]] == [
        "Angebote einholen",
        "Saal reservieren",
    ]
    assert everything["tasks"][0]["overdue"] is True
    assert everything["tasks"][0]["meeting_id"] == str(minutes.meeting.id)
    assert [task["title"] for task in anna["tasks"]] == ["Angebote einholen"]
    assert anna["person"]["membership_id"] == str(minutes.anna.id)
    assert anna["person"]["match"] == "member"
    assert by_function["person"]["membership_id"] == str(minutes.anna.id)
    assert by_nickname["person"]["membership_id"] == str(minutes.anna.id)
    assert guest["person"] == {
        "membership_id": None,
        "name": "Frau Gast",
        "match": "text",
        "seat_id": guest["person"]["seat_id"],
    }
    assert [task["title"] for task in guest["tasks"]] == ["Saal reservieren"]
    assert nobody["tasks"] == []
    assert [task["title"] for task in overdue["tasks"]] == ["Angebote einholen"]
    assert of_meeting["total"] == 2
    assert of_meeting["count"] == 1
    assert_nothing_secret([everything, anna, overdue, of_meeting])


def test_list_committee_tasks_asks_when_a_name_fits_several_people(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Two seats named Anna return a question instead of a guess; the full name decides."""
    minutes = build_minutes(db_session)
    second = add_member(db_session, minutes.group, make_user(db_session, "Anna Muster"))
    create_seat(db_session, minutes.group, SeatValues(person=Person(second.id, None)))
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as test_client:
        asked = run(test_client, idp, "list_committee_tasks", {"person": "Anna"})
        exact = run(test_client, idp, "list_committee_tasks", {"person": "Anna Beispiel"})
    assert "Mehrere Mitglieder" in asked["question"]
    assert "tasks" not in asked
    assert {entry["name"] for entry in asked["ambiguous"][0]["candidates"]} == {
        "Anna Beispiel",
        "Anna Muster",
    }
    assert [task["title"] for task in exact["tasks"]] == ["Angebote einholen"]


def test_list_committee_tasks_status_filter(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """``status`` narrows to one status or widens to all."""
    build_minutes(db_session)
    with mcp_client(app, settings, db_session, idp) as test_client:
        done = run(test_client, idp, "list_committee_tasks", {"status": "done"})
        everything = run(test_client, idp, "list_committee_tasks", {"status": "all"})
    assert done["tasks"] == []
    assert everything["total"] == 2


def test_list_decisions_filters_and_leaves_out_the_confidential_one(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The decision book is filtered by text, amount and meeting; a rubric name must exist."""
    minutes = build_minutes(db_session)
    with mcp_client(app, settings, db_session, idp) as test_client:
        listed = run(test_client, idp, "list_decisions", {})
        by_text = run(test_client, idp, "list_decisions", {"text": "Notenpulte"})
        by_amount = run(test_client, idp, "list_decisions", {"amount_min": 500})
        secret = run(test_client, idp, "list_decisions", {"text": "Gehaltserhöhung"})
        of_meeting = run(
            test_client, idp, "list_decisions", {"meeting_id": str(minutes.meeting.id)}
        )
        unknown = call_tool(test_client, token(idp), "list_decisions", {"rubric": "Nichts"})
    assert listed["total"] == 1
    decision = listed["decisions"][0]
    assert decision["text"] == "Zwei neue Notenpulte kaufen"
    assert decision["result"] == "accepted"
    assert decision["item_title"] == "Neue Notenpulte"
    assert decision["rubric"] == "Finanzen"
    assert by_text["total"] == 1
    assert by_amount["decisions"] == []
    assert secret["total"] == 0
    assert of_meeting["total"] == 1
    assert "Rubrik" in error_text(unknown)
    assert_nothing_secret(listed)


# --- The opt-out "confidential" ----------------------------------------------------------------


def test_assistant_never_gets_confidential_objects_through_call_api(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A member with ``ausschuss.vertraulich`` gets none of it through ``call_api`` either."""
    minutes = build_minutes(db_session)
    topic = make_committee_topic(db_session, minutes.group, "Personalplanung", confidential=True)
    meeting_path = f"/committee/meetings/{minutes.meeting.id}"
    with mcp_client(app, settings, db_session, idp) as test_client:
        listed = entries(api(test_client, idp, "GET", "/committee/meetings"))
        meeting = payload(api(test_client, idp, "GET", meeting_path))
        item_direct = api(
            test_client,
            idp,
            "PATCH",
            f"/committee/items/{minutes.secret_item_id}",
            body={"title": "Neu", "version": 1},
        )
        search = payload(
            api(test_client, idp, "GET", "/committee/search", query={"q": "Gehaltserhöhung"})
        )
        decisions = entries(api(test_client, idp, "GET", "/committee/decisions"))
        tasks = entries(api(test_client, idp, "GET", "/committee/tasks"))
        documents = entries(api(test_client, idp, "GET", f"{meeting_path}/documents"))
        overview = payload(api(test_client, idp, "GET", "/committee/overview"))
        topics = entries(api(test_client, idp, "GET", "/committee/topics"))
        topic_direct = api(test_client, idp, "GET", f"/committee/topics/{topic.id}")
        pdf = api(
            test_client,
            idp,
            "GET",
            f"{meeting_path}/agenda.pdf",
            query={"confidential": True},
        )
        minutes_pdf = api(
            test_client,
            idp,
            "GET",
            f"{meeting_path}/minutes.pdf",
            query={"confidential": True},
        )
        me = entries(api(test_client, idp, "GET", "/committee/seats"))
    assert [entry["items"] for entry in listed] == [1]
    assert [item["title"] for s in meeting["sections"] for item in s["items"]] == [
        "Neue Notenpulte"
    ]
    assert "404" in error_text(item_direct)
    assert search["total"] == 0
    assert [decision["text"] for decision in decisions] == ["Zwei neue Notenpulte kaufen"]
    assert sorted(task["title"] for task in tasks) == ["Angebote einholen", "Saal reservieren"]
    assert documents == []
    assert overview["open_total"] == 2
    assert overview["overdue_total"] == 1
    assert topics == []
    assert "404" in error_text(topic_direct)
    assert "403" in error_text(pdf)
    assert "403" in error_text(minutes_pdf)
    assert len(me) == 3
    assert_nothing_secret([listed, meeting, decisions, tasks, overview, topics])


def test_assistant_cannot_set_the_confidential_flag(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Creating a confidential item or topic through the assistant is refused with 403.

    Writing it would be inconsistent: the assistant could not read back what it wrote, and an item
    it flags would vanish from its own view. Changing a confidential item is a 404 already.
    """
    minutes = build_minutes(db_session)
    meeting_path = f"/committee/meetings/{minutes.meeting.id}"
    section_id = str(minutes.section_id)
    with mcp_client(app, settings, db_session, idp) as test_client:
        item = api(
            test_client,
            idp,
            "POST",
            f"{meeting_path}/items",
            body={"section_id": section_id, "title": "Heimlich", "confidential": True},
        )
        topic = api(
            test_client,
            idp,
            "POST",
            "/committee/topics",
            body={"title": "Heimlich", "confidential": True},
        )
        flagged = api(
            test_client,
            idp,
            "PATCH",
            f"/committee/items/{minutes.open_item_id}",
            body={"confidential": True, "version": 1},
        )
        plain = api(
            test_client,
            idp,
            "POST",
            f"{meeting_path}/items",
            body={"section_id": section_id, "title": "Offen"},
        )
    assert "403" in error_text(item)
    assert "403" in error_text(topic)
    assert "403" in error_text(flagged)
    assert not plain["isError"]


def test_assistant_context_lacks_the_right_also_for_the_app_admin(
    db_session: Session,
) -> None:
    """``load_group_context`` takes ``ausschuss.vertraulich`` from an assistant, whoever asks."""
    group = committee_group(db_session)
    editor = make_user(db_session, "Erika Editor")
    add_member(db_session, group, editor, Role.EDITOR)
    admin = make_user(db_session, "Adrian Admin", is_admin=True)
    for user in (editor, admin):
        normal = load_group_context("beispielstadt", user, db_session)
        assisted = load_group_context("beispielstadt", user, db_session, assistant=True)
        assert normal.can(CONFIDENTIAL)
        assert not normal.assistant
        assert assisted.assistant
        assert not assisted.can(CONFIDENTIAL)
        assert assisted.can("ausschuss.lesen")
        assert own_confidential_visible(normal)
        assert not own_confidential_visible(assisted)


def test_normal_api_still_shows_the_confidential_item_and_ignores_headers(
    app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """The member sees everything in the normal API; no header or query turns the opt-out on."""
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    group = committee_group(db_session)
    membership = api_member(db_session, group, Role.MEMBER)
    membership.roles = [standard_role(db_session, group.id, COMMITTEE_KEY)]
    db_session.commit()
    minutes = build_minutes(db_session, group=group, viewer=membership)
    header_sets = (
        {},
        {"X-Assistant": "1", "X-Tutti-Assistant": "true", "X-MCP-Client": "claude"},
        {"User-Agent": "Claude-User", "X-Forwarded-For": "127.0.0.1", "Origin": "mcp"},
    )
    assert get_api_group_context not in app.dependency_overrides
    with TestClient(app) as test_client:
        for extra in header_sets:
            headers = {**bearer(idp.token()), **extra}
            meeting = test_client.get(
                f"{BASE}/meetings/{minutes.meeting.id}?assistant=true", headers=headers
            )
            tasks = test_client.get(f"{BASE}/tasks", headers=headers)
            search = test_client.get(f"{BASE}/search?q=Gehaltserh%C3%B6hung", headers=headers)
            assert meeting.status_code == 200, meeting.text
            titles = [i["title"] for s in meeting.json()["sections"] for i in s["items"]]
            assert titles == ["Neue Notenpulte", "Personalfrage"]
            assert len(tasks.json()["items"]) == 3
            assert search.json()["total"] >= 1


def test_own_confidential_tasks_stay_with_the_member_but_not_with_the_assistant(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The responsible member sees the task of a confidential item; the assistant does not.

    Without the assistant the member keeps it ("Für mich"); through the server the list, the
    task by id and a change of its status leave it out (404).
    """
    minutes = build_minutes(db_session)
    secret_task = create_task(
        db_session,
        minutes.group,
        minutes.meeting,
        TaskValues(
            title="Gehalt abstimmen",
            item_id=minutes.secret_item_id,
            assignees=(AssigneeValues(person=Person(minutes.viewer.id, None)),),
        ),
    )
    create_task(
        db_session,
        minutes.group,
        minutes.meeting,
        TaskValues(
            title="Pulte bestellen",
            item_id=minutes.open_item_id,
            assignees=(AssigneeValues(person=Person(minutes.viewer.id, None)),),
        ),
    )
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as test_client:
        mine = payload(api(test_client, idp, "GET", "/committee/mine/tasks"))
        changed = api(
            test_client,
            idp,
            "PATCH",
            f"/committee/mine/tasks/{secret_task.id}",
            body={"status": "done"},
        )
    assert [task["title"] for task in mine["open"]] == ["Pulte bestellen"]
    assert "404" in error_text(changed)
    assert_nothing_secret(mine)
    own = [task.title for task in tasks_of(db_session, minutes.viewer)]
    assert sorted(own) == ["Gehalt abstimmen", "Pulte bestellen"]
    assisted = tasks_of(db_session, minutes.viewer, with_confidential=False)
    assert [task.title for task in assisted] == ["Pulte bestellen"]


# --- Names -------------------------------------------------------------------------------------


def seats(*entries: tuple[str | None, str, str | None, str | None]) -> list[dict[str, Any]]:
    """Builds seats as ``GET /committee/seats`` answers them.

    :param entries: Per seat the membership id, the name, the nickname and the function.
    :return: The seats.
    """
    return [
        {
            "id": f"seat-{number}",
            "membership_id": membership_id,
            "display_name": name,
            "short_name": nickname,
            "function": function,
        }
        for number, (membership_id, name, nickname, function) in enumerate(entries)
    ]


def test_people_resolve_over_the_line_up() -> None:
    """One match is the person, none stays free text, several are noted for a question."""
    people = People(
        seat_candidates(
            seats(
                ("m1", "Anton Muster", "Toni", None),
                ("m2", "Toni Weber", None, "Kassier"),
                (None, "Frau Gast", None, None),
            )
        )
    )
    assert people.resolve("Toni", None)["membership_id"] == "m1"
    assert people.resolve("Anton", None) == {
        "membership_id": "m1",
        "name": "Anton Muster",
        "match": "member",
        "seat_id": "seat-0",
    }
    assert people.resolve("Kassier", None)["membership_id"] == "m2"
    assert people.resolve("Frau Gast", None)["match"] == "text"
    assert people.resolve("Niemand", None) == {
        "membership_id": None,
        "name": "Niemand",
        "match": "text",
    }
    assert people.resolve("", None) == {"membership_id": None, "name": None, "match": "none"}
    assert people.resolve(None, None) is None
    assert people.question() is None
    twins = People(
        seat_candidates(
            seats(("m1", "Anna Beispiel", None, None), ("m2", "Anna Muster", None, None))
        )
    )
    assert twins.resolve("Anna", None) is None
    question = twins.question()
    assert question is not None
    assert "Mehrere Mitglieder" in question["question"]


def test_a_whole_nickname_beats_a_word_of_another_name() -> None:
    """ "Toni" is the nickname of one seat and a word in the name of another: the nickname wins."""
    candidates = seat_candidates(
        seats(("m1", "Anton Muster", "Toni", None), ("m2", "Toni Weber", None, None))
    )
    found = match_members("toni", candidates)
    assert [entry["name"] for entry in found] == ["Anton Muster"]


def test_people_know_only_seats_with_a_holder() -> None:
    """A seat without a name is no candidate."""
    assert seat_candidates(seats((None, "", None, None))) == []


def test_compact_helpers() -> None:
    """Texts are cut with an ellipsis; a hit's marked words are put in stars."""
    assert clip(None) is None
    assert clip("kurz") == "kurz"
    assert clip("x" * 400, 10) == "xxxxxxxxx…"
    hit = {
        "kind": "item",
        "id": "1",
        "title": "Pulte",
        "excerpt": [
            {"text": "Wir kaufen ", "marked": False},
            {"text": "Notenpulte", "marked": True},
        ],
        "meeting_id": None,
        "meeting_title": None,
        "meeting_day": None,
        "item_id": None,
        "rubric_name": None,
    }
    assert compact_hit(hit) == {
        "kind": "item",
        "id": "1",
        "title": "Pulte",
        "excerpt": "Wir kaufen **Notenpulte**",
    }


def test_default_tool_call_without_group_uses_the_only_group(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """``group`` may be left out for a member of one group."""
    build_minutes(db_session)
    with mcp_client(app, settings, db_session, idp) as test_client:
        listed = run(test_client, idp, "list_meetings", {})
    assert listed["total"] == 1
