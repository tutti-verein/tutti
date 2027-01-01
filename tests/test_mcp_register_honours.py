# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for the honours of the member records (#717).

Covers ``tutti.mcp_server.register_honour_tools`` against the real API of the test app: the
catalogue with dry runs and the default steps, the honours of a person, the list of due honours and
planning, awarding and unplanning a selection by names. People are invented.
"""

# ruff: noqa: F811
from datetime import date

from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.test_mcp_committee_tools import run
from tests.test_mcp_register import GROUP, keeper_setup
from tests.test_mcp_server import (
    call_tool,
    error_text,
    idp,  # noqa: F401
    mcp_client,
    token,
)
from tutti.config import Settings
from tutti.groups.roles import COMMITTEE_KEY, standard_role
from tutti.models import (
    CommitteeTopic,
    Group,
    HonourState,
    Membership,
    RegisterPerson,
    RegisterPersonHonour,
    RegisterStatusPeriod,
    RegisterValue,
    ValueKind,
)
from tutti.modules import switch_modules

SILVER = "Verbandsehrennadel Silber"


def anna_with_twenty_years(db: Session) -> RegisterPerson:
    """Stores a person who is a member since the year 2000, without a break.

    :param db: Database session.
    :return: The person.
    """
    account_id = db.scalars(select(Group.account_id)).first()
    person = RegisterPerson(
        account_id=account_id, member_number="1", first_name="Anna", last_name="Treu"
    )
    db.add(person)
    db.flush()
    active = db.scalars(
        select(RegisterValue).where(
            RegisterValue.account_id == account_id,
            RegisterValue.kind == ValueKind.STATUS,
            RegisterValue.name == "Aktiv",
        )
    ).one()
    db.add(
        RegisterStatusPeriod(person_id=person.id, value_id=active.id, valid_from=date(2000, 1, 1))
    )
    db.commit()
    return person


def test_catalogue_tools_create_defaults_change_and_delete(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Every writing tool answers a plan first; honours are found by name."""
    keeper_setup(db_session)
    data = {"name": "Ehrennadel Sonne", "basis": "member_years", "years": 12}
    with mcp_client(app, settings, db_session, idp) as client:
        plan = run(client, idp, "create_register_honour", {**GROUP, "data": data})
        assert plan["dry_run"] is True and plan["same_name_exists"] == []
        assert run(client, idp, "list_register_honours", GROUP)["count"] == 0
        made = run(client, idp, "create_register_honour", {**GROUP, "data": data, "dry_run": False})
        assert made["written"] and made["honour"]["years"] == 12
        assert run(client, idp, "create_register_honour", {**GROUP, "data": data})[
            "same_name_exists"
        ]

        plan = run(client, idp, "create_default_register_honours", GROUP)
        assert plan["dry_run"] is True
        run(client, idp, "create_default_register_honours", {**GROUP, "dry_run": False})
        listed = run(client, idp, "list_register_honours", GROUP)
        assert listed["count"] == 8 and SILVER in [h["name"] for h in listed["honours"]]

        changed = run(
            client,
            idp,
            "update_register_honour",
            {**GROUP, "honour": "ehrennadel sonne", "data": {"archived": True}, "dry_run": False},
        )
        assert changed["honour"]["archived"] is True
        ordered = run(
            client,
            idp,
            "reorder_register_honours",
            {**GROUP, "honours": [SILVER], "dry_run": False},
        )
        assert ordered["honours"][0]["name"] == SILVER
        plan = run(client, idp, "delete_register_honour", {**GROUP, "honour": SILVER})
        assert plan["would_delete"]["name"] == SILVER
        run(
            client,
            idp,
            "delete_register_honour",
            {**GROUP, "honour": "Ehrennadel Sonne", "dry_run": False},
        )
        unknown = call_tool(client, token(idp), "delete_register_honour", {**GROUP, "honour": "x"})
        assert "404" in error_text(unknown)


def test_a_rule_for_supporting_members_is_set_through_the_tools(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The minimum of active years and the limit go in and come back (#1404)."""
    keeper_setup(db_session)
    rule = {"basis": "total_years", "years": 40, "min_active_years": 30, "max_years_after_end": 5}
    with mcp_client(app, settings, db_session, idp) as client:
        data = {"name": "Treuenadel", **rule}
        made = run(client, idp, "create_register_honour", {**GROUP, "data": data, "dry_run": False})
        assert {key: made["honour"][key] for key in rule} == rule
        changes = {"honour": "Treuenadel", "data": {"min_active_years": 0}, "dry_run": False}
        changed = run(client, idp, "update_register_honour", {**GROUP, **changes})
        assert changed["honour"]["min_active_years"] == 0


def test_several_functions_are_set_through_the_tools(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A rule counts two functions together, and one of them later (#1454)."""
    keeper_setup(db_session)
    rows = db_session.scalars(
        select(RegisterValue).where(
            RegisterValue.account_id == db_session.scalars(select(Group.account_id)).first(),
            RegisterValue.kind == ValueKind.FUNCTION,
        )
    )
    first, second = sorted(rows, key=lambda each: each.name.casefold())[:2]
    ids = [str(first.id), str(second.id)]
    data = {"name": "Nadel", "basis": "function_years", "years": 10, "office_value_ids": ids}
    with mcp_client(app, settings, db_session, idp) as client:
        made = run(client, idp, "create_register_honour", {**GROUP, "data": data, "dry_run": False})
        assert [each["id"] for each in made["honour"]["offices"]] == ids
        assert made["honour"]["function_value_id"] is None
        changes = {"honour": "Nadel", "data": {"office_value_ids": ids[:1]}, "dry_run": False}
        changed = run(client, idp, "update_register_honour", {**GROUP, **changes})
        assert changed["honour"]["function_value_id"] == ids[0]


def test_the_dry_run_of_the_defaults_names_what_writing_creates(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The dry run lists the steps that are missing, the same ones the real call adds (#1276)."""
    keeper_setup(db_session)
    # Spelled differently and archived: the club has this step already
    have = {"name": SILVER.upper(), "basis": "active_years", "years": 20}
    with mcp_client(app, settings, db_session, idp) as client:
        run(client, idp, "create_register_honour", {**GROUP, "data": have, "dry_run": False})
        archived = {"honour": SILVER, "data": {"archived": True}, "dry_run": False}
        run(client, idp, "update_register_honour", {**GROUP, **archived})

        plan = run(client, idp, "create_default_register_honours", GROUP)
        made = run(client, idp, "create_default_register_honours", {**GROUP, "dry_run": False})
        again = run(client, idp, "create_default_register_honours", GROUP)

    created = [
        {key: honour[key] for key in ("name", "issuer", "basis", "years")}
        for honour in made["created"]
    ]
    assert len(created) == 6
    assert plan["would_create"] == created
    assert plan["already_there"] == [SILVER]
    assert again["would_create"] == [] and len(again["already_there"]) == 7


def test_person_tools_and_the_due_flow_by_names(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Due, plan, unplan and award a selection named by person and honour; nothing on a dry run."""
    keeper_setup(db_session)
    anna_with_twenty_years(db_session)
    pick = [{"person": "Anna Treu", "honour": SILVER}]
    with mcp_client(app, settings, db_session, idp) as client:
        run(client, idp, "create_default_register_honours", {**GROUP, "dry_run": False})
        due = run(client, idp, "list_due_register_honours", {**GROUP, "year": 2019})
        assert SILVER in [d["honour_name"] for d in due["due"]] and due["planned"] == []

        plan = run(client, idp, "plan_register_honours", {**GROUP, "year": 2019, "selection": pick})
        assert plan["would_plan"] and plan["not_due"] == []
        assert db_session.scalars(select(RegisterPersonHonour)).all() == []
        run(
            client,
            idp,
            "plan_register_honours",
            {**GROUP, "year": 2019, "selection": pick, "dry_run": False},
        )
        due = run(client, idp, "list_due_register_honours", {**GROUP, "year": 2019})
        assert [p["honour_name"] for p in due["planned"]] == [SILVER]
        assert SILVER not in [d["honour_name"] for d in due["due"]]

        plan = run(
            client, idp, "unplan_register_honours", {**GROUP, "year": 2019, "selection": pick}
        )
        assert len(plan["would_unplan"]) == 1
        run(
            client,
            idp,
            "award_register_honours",
            {
                **GROUP,
                "year": 2019,
                "awarded_on": "2019-06-01",
                "selection": pick,
                "occasion": "Jahreskonzert",
                "dry_run": False,
            },
        )
        listed = run(client, idp, "list_register_person_honours", {**GROUP, "person": "1"})
        assert listed["count"] == 1 and listed["honours"][0]["state"] == "awarded"
        refused = call_tool(
            client,
            token(idp),
            "unplan_register_honours",
            {**GROUP, "year": 2019, "selection": pick, "dry_run": False},
        )
        assert "404" in error_text(refused)

        plan = run(
            client,
            idp,
            "update_register_person_honour",
            {**GROUP, "person": "1", "honour": SILVER, "data": {"remark": "Urkunde folgt"}},
        )
        assert plan["would_change"] == {"remark": "Urkunde folgt"}
        run(
            client,
            idp,
            "delete_register_person_honour",
            {**GROUP, "person": "1", "honour": SILVER, "dry_run": False},
        )
        assert db_session.scalars(select(RegisterPersonHonour)).all() == []


def test_add_tool_enters_a_planned_honour_for_a_person(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The add tool plans first and writes with ``dry_run=false``; a second add is refused."""
    keeper_setup(db_session)
    anna_with_twenty_years(db_session)
    args = {**GROUP, "person": "Anna Treu", "honour": SILVER, "state": "planned", "year": 2031}
    with mcp_client(app, settings, db_session, idp) as client:
        run(client, idp, "create_default_register_honours", {**GROUP, "dry_run": False})
        assert run(client, idp, "add_register_person_honour", args)["dry_run"] is True
        assert db_session.scalars(select(RegisterPersonHonour)).all() == []
        made = run(client, idp, "add_register_person_honour", {**args, "dry_run": False})
        assert made["honour"]["state"] == HonourState.PLANNED
        again = call_tool(
            client, token(idp), "add_register_person_honour", {**args, "dry_run": False}
        )
        assert "409" in error_text(again)
        plan = run(
            client,
            idp,
            "delete_register_certificate",
            {**GROUP, "person": "1", "honour": SILVER},
        )
        assert plan["dry_run"] is True


def test_the_topic_tool_lists_first_and_needs_the_committee_right(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Without ``ausschuss.schreiben`` even the dry run is refused; writing makes one open topic.

    The committee role holds the right for confidential items, but an assistant never does (#602).
    """
    keeper_setup(db_session)
    anna_with_twenty_years(db_session)
    group = db_session.scalars(select(Group)).one()
    switch_modules(db_session, group, {"mitglieder", "ausschuss"})
    db_session.commit()
    tool = "submit_register_honours_topic"
    with mcp_client(app, settings, db_session, idp) as client:
        run(client, idp, "create_default_register_honours", {**GROUP, "dry_run": False})
        assert "403" in error_text(call_tool(client, token(idp), tool, {**GROUP, "year": 2019}))

        membership = db_session.scalars(select(Membership)).one()
        membership.roles = [*membership.roles, standard_role(db_session, group.id, COMMITTEE_KEY)]
        db_session.commit()
        plan = run(client, idp, tool, {**GROUP, "year": 2019})
        assert plan["dry_run"] is True and plan["year"] == 2019
        assert plan["confidential"] is False
        assert SILVER in [row["honour_name"] for row in plan["would_list"]]
        assert db_session.scalars(select(CommitteeTopic)).all() == []

        made = run(client, idp, tool, {**GROUP, "year": 2019, "dry_run": False})
        assert made["written"] and made["topic"]["title"] == "Ehrungen 2019"
        assert made["topic"]["confidential"] is False
        topic = db_session.scalars(select(CommitteeTopic)).one()
        assert topic.title == "Ehrungen 2019" and not topic.confidential
        assert "Anna Treu" in topic.description and "01.01.2000" not in topic.description


def test_the_rules_for_all_honours_are_read_and_changed(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Both are off at first; the dry run changes nothing, and what is left out stays."""
    keeper_setup(db_session)
    tool = "update_register_honour_settings"
    off = {"active_covers_supporting": False, "honorary_ends_club_honours": False}
    with mcp_client(app, settings, db_session, idp) as client:
        change = {**GROUP, "data": {"honorary_ends_club_honours": True}}
        plan = run(client, idp, tool, change)
        assert (plan["settings"], plan["would_change"]) == (off, change["data"])
        assert run(client, idp, "get_register_honour_settings", GROUP) == off
        done = run(client, idp, tool, {**change, "dry_run": False})
        assert done["settings"] == off | change["data"]
