# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tool ``get_register_info`` for the member records (#708).

Covers ``tutti.mcp_server.register_tools`` against the real API of the test app: 200 with the
module name, 404 while the module is off and 403 without ``mitglieder.lesen``. Names are invented.
"""

# ruff: noqa: F811
from datetime import date, timedelta
from decimal import Decimal

from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import add_member, make_group, make_user
from tests.test_mcp_committee_tools import run
from tests.test_mcp_server import (
    call_tool,
    error_text,
    idp,  # noqa: F401
    mcp_client,
    member,
    token,
)
from tutti.clock import now, today
from tutti.config import Settings
from tutti.groups.roles import standard_role
from tutti.models import (
    Account,
    ChangeGroup,
    Group,
    Membership,
    PlanningPerson,
    RegisterAccessLink,
    RegisterFeeKind,
    RegisterPerson,
    RegisterPersonFee,
    RegisterStatusPeriod,
    RegisterValue,
    Role,
    User,
)
from tutti.modules import switch_modules
from tutti.modules.mitglieder.access_links import hash_token
from tutti.modules.mitglieder.changes import note_change

GROUP = {"group": "beispielstadt"}
NEW = {"kind": "status", "name": "Probemitglied"}


def test_get_register_info_for_a_reader(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A reader gets the module info of the card index."""
    group = make_group(db_session, "beispielstadt", "Stadtkapelle Beispielstadt")
    group.enabled_modules = [*group.enabled_modules, "mitglieder"]
    db_session.commit()
    member(db_session, group, Role.MEMBER, extra_roles=("mitglieder",))
    with mcp_client(app, settings, db_session, idp) as client:
        assert run(client, idp, "get_register_info", GROUP)["module"] == "mitglieder"


def test_get_register_info_says_that_the_module_is_off(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """With the module off the tool answers 404."""
    group = make_group(db_session, "beispielstadt", "Stadtkapelle Beispielstadt")
    member(db_session, group, Role.MEMBER, extra_roles=("mitglieder",))
    with mcp_client(app, settings, db_session, idp) as client:
        result = call_tool(client, token(idp), "get_register_info", GROUP)
    assert "404" in error_text(result)


def test_get_register_info_needs_the_read_right(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A member without ``mitglieder.lesen`` gets 403."""
    group = make_group(db_session, "beispielstadt", "Stadtkapelle Beispielstadt")
    group.enabled_modules = [*group.enabled_modules, "mitglieder"]
    db_session.commit()
    member(db_session, group)
    with mcp_client(app, settings, db_session, idp) as client:
        result = call_tool(client, token(idp), "get_register_info", GROUP)
    assert "403" in error_text(result)


def keeper_setup(db_session: Session, *more: str) -> Group:
    """Creates the group with the module on and a member with the keeper role.

    :param db_session: Database session of the test.
    :param more: Keys of further standard roles.
    :return: The group.
    """
    group = make_group(db_session, "beispielstadt", "Stadtkapelle Beispielstadt")
    switch_modules(db_session, group, {"mitglieder"})
    member(db_session, group, Role.MEMBER, extra_roles=("mitglieder", *more))
    return group


def test_value_list_tools_dry_run_write_and_refuse(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """List, create, rename, reorder and delete with dry runs; an unknown value answers 404."""
    keeper_setup(db_session)
    with mcp_client(app, settings, db_session, idp) as client:
        listed = run(client, idp, "list_register_values", {**GROUP, "kind": "status"})
        assert listed["count"] == len(listed["values"]) > 1
        names = [v["name"] for v in listed["values"]]

        plan = run(client, idp, "create_register_value", {**GROUP, "data": NEW})
        assert plan["dry_run"] is True and plan["same_name_exists"] == []
        assert "Probemitglied" not in [
            v["name"]
            for v in run(client, idp, "list_register_values", {**GROUP, "kind": "status"})["values"]
        ]
        made = run(client, idp, "create_register_value", {**GROUP, "data": NEW, "dry_run": False})
        assert made["written"] and made["value"]["name"] == "Probemitglied"
        assert run(client, idp, "create_register_value", {**GROUP, "data": NEW})["same_name_exists"]

        # A meaning left out comes from the name, a given one is stored (#1066)
        for data, meaning in (
            ({"kind": "status", "name": "Ruht", "meaning": "guest"}, "guest"),
            ({"kind": "status", "name": "Weg", "meaning": None}, None),
        ):
            args = {**GROUP, "data": data, "dry_run": False}
            made_one = run(client, idp, "create_register_value", args)["value"]
            assert made_one["meaning"] == meaning
        args = {**GROUP, "value": "Ausgetreten", "data": {"name": "Austritt"}, "dry_run": False}
        assert run(client, idp, "update_register_value", args)["value"]["meaning"] == "left"
        args = {**GROUP, "data": {"kind": "status", "name": "ausgetreten"}, "dry_run": False}
        assert run(client, idp, "create_register_value", args)["value"]["meaning"] == "left"

        # Rename by name, archive by UUID
        renamed = run(
            client,
            idp,
            "update_register_value",
            {**GROUP, "value": "probemitglied", "data": {"name": "Gastmitglied"}, "dry_run": False},
        )
        assert renamed["value"]["name"] == "Gastmitglied"
        archived = run(
            client,
            idp,
            "update_register_value",
            {**GROUP, "value": made["value"]["id"], "data": {"archived": True}, "dry_run": False},
        )
        assert archived["value"]["archived"] is True

        # Reorder: the last value goes first (dry run first, then written)
        last = names[-1]
        last_id = listed["values"][-1]["id"]
        args = {**GROUP, "kind": "status", "values": [last]}
        assert run(client, idp, "reorder_register_values", args)["would_order"][0] != ""
        done = run(client, idp, "reorder_register_values", {**args, "dry_run": False})
        assert done["values"][0]["id"] == last_id
        assert done["values"][0]["name"] == last

        # Delete: dry run names it, the real call deletes
        gone = {**GROUP, "value": "Gastmitglied", "kind": "status"}
        assert run(client, idp, "delete_register_value", gone)["deletable"] is True
        assert run(client, idp, "delete_register_value", {**gone, "dry_run": False})["written"]
        missing = call_tool(client, token(idp), "delete_register_value", gone)
        assert "404" in error_text(missing)


def test_value_list_tools_need_the_setup_right(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A reader without ``mitglieder.einrichten`` may list but not write."""
    group = make_group(db_session, "beispielstadt", "Stadtkapelle Beispielstadt")
    switch_modules(db_session, group, {"mitglieder"})
    # The committee role holds ``mitglieder.lesen`` only
    member(db_session, group, Role.MEMBER, extra_roles=("committee",))
    with mcp_client(app, settings, db_session, idp) as client:
        assert run(client, idp, "list_register_values", GROUP)["count"] > 0
        result = call_tool(
            client, token(idp), "create_register_value", {**GROUP, "data": NEW, "dry_run": False}
        )
    assert "403" in error_text(result)


def test_delete_of_a_used_value_says_so_and_is_refused(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The dry run reports ``deletable`` false for a used value and the real call fails with 409."""
    keeper_setup(db_session)
    with mcp_client(app, settings, db_session, idp) as client:
        status = run(client, idp, "list_register_values", {**GROUP, "kind": "status"})["values"][0]
        person = RegisterPerson(
            account_id=db_session.get(RegisterValue, status["id"]).account_id,
            member_number="1",
            last_name="Muster",
        )
        db_session.add(person)
        db_session.flush()
        db_session.add(
            RegisterStatusPeriod(
                person_id=person.id,
                value_id=db_session.get(RegisterValue, status["id"]).id,
                valid_from=date(2020, 1, 1),
            )
        )
        db_session.commit()
        args = {**GROUP, "value": status["id"], "kind": "status"}
        plan = run(client, idp, "delete_register_value", args)
        assert plan["deletable"] is False
        refused = call_tool(client, token(idp), "delete_register_value", {**args, "dry_run": False})
        assert "409" in error_text(refused)


def test_linking_a_role_through_the_tool_is_refused(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """An assistant points no function at a role, also for a member who may do it in Tutti."""
    keeper_setup(db_session)
    group = db_session.scalars(select(Group)).one()
    board = standard_role(db_session, group.id, "board")
    membership = db_session.scalars(select(Membership)).one()
    membership.roles = [*membership.roles, board]
    db_session.commit()
    data = {"kind": "function", "name": "Obmann", "role_id": str(board.id)}
    args = {**GROUP, "dry_run": False}
    with mcp_client(app, settings, db_session, idp) as client:
        denied = call_tool(client, token(idp), "create_register_value", {**args, "data": data})
        assert "403" in error_text(denied)
        made = run(
            client, idp, "create_register_value", {**args, "data": {**data, "role_id": None}}
        )
        assert made["value"]["role_id"] is None


def test_people_tools_search_create_and_change(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The tools search with filters, create with dry run and duplicate hint and change."""
    keeper_setup(db_session)
    body = {
        "first_name": "Anna",
        "last_name": "Beispiel",
        "birth_date": "1990-01-01",
        "city": "Musterhausen",
        "memo": "vertraulich",
        "initial_status_id": None,
    }
    with mcp_client(app, settings, db_session, idp) as client:
        status = run(client, idp, "list_register_values", {**GROUP, "kind": "status"})["values"][0]
        data = {**body, "initial_status_id": status["id"], "initial_status_from": "2020-01-01"}
        plan = run(client, idp, "create_register_person", {**GROUP, "data": data})
        assert plan["dry_run"] is True and plan["possible_duplicates"] == []
        assert run(client, idp, "search_register_people", GROUP)["total"] == 0
        made = run(client, idp, "create_register_person", {**GROUP, "data": data, "dry_run": False})
        assert made["written"] and made["person"]["member_number"] == "1"

        again = run(client, idp, "create_register_person", {**GROUP, "data": data})
        assert again["possible_duplicates"][0]["member_number"] == "1"
        refused = call_tool(
            client, token(idp), "create_register_person", {**GROUP, "data": data, "dry_run": False}
        )
        assert "409" in error_text(refused)

        found = run(
            client,
            idp,
            "search_register_people",
            {**GROUP, "q": "anna", "status": status["name"].lower(), "on": "2021-01-01"},
        )
        assert found["total"] == 1 and found["items"][0]["main_status"]["name"] == status["name"]
        # The check whether a minor lacks a guardian, as the list of the web app has it (#1260)
        child = {"first_name": "Lena", "birth_date": f"{today().year - 9}-01-01"}
        run(client, idp, "create_register_person", {**GROUP, "data": child, "dry_run": False})
        everyone = run(client, idp, "search_register_people", GROUP)
        assert everyone["total"] == 2
        alone = run(client, idp, "search_register_people", {**GROUP, "unguarded": True})
        assert [row["first_name"] for row in alone["items"]] == ["Lena"]
        sheet = run(client, idp, "get_register_person", {**GROUP, "person": "1"})
        assert sheet["memo"] == "vertraulich" and sheet["age"] is not None

        plan = run(
            client,
            idp,
            "update_register_person",
            {**GROUP, "person": "Anna Beispiel", "data": {"city": "Beispielstadt"}},
        )
        assert plan["would_change"] == ["city"]
        changed = run(
            client,
            idp,
            "update_register_person",
            {**GROUP, "person": "1", "data": {"city": "Beispielstadt"}, "dry_run": False},
        )
        assert changed["person"]["city"] == "Beispielstadt"

        # A hit on the city alone is no person: nothing is changed on a guess
        guess = call_tool(
            client,
            token(idp),
            "update_register_person",
            {**GROUP, "person": "Beispielstadt", "data": {"city": "X"}, "dry_run": False},
        )
        assert "404" in error_text(guess) and "Anna Beispiel" in error_text(guess)


def test_people_tools_hide_the_memo_and_need_the_write_right(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A reader gets no memo through the tool and cannot create a person."""
    group = make_group(db_session, "beispielstadt", "Stadtkapelle Beispielstadt")
    switch_modules(db_session, group, {"mitglieder"})
    member(db_session, group, Role.MEMBER, extra_roles=("committee",))
    db_session.add(
        RegisterPerson(
            account_id=group.account_id, member_number="1", last_name="Muster", memo="geheim"
        )
    )
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as client:
        sheet = run(client, idp, "get_register_person", {**GROUP, "person": "1"})
        assert sheet["memo"] is None
        denied = call_tool(
            client,
            token(idp),
            "create_register_person",
            {**GROUP, "data": {"last_name": "Neu"}, "dry_run": False},
        )
    assert "403" in error_text(denied)


def test_period_tools_add_switch_change_delete_and_bulk(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The history tools plan first and write on dry_run=false; bulk lists every person."""
    keeper_setup(db_session)
    with mcp_client(app, settings, db_session, idp) as client:
        run(
            client,
            idp,
            "create_register_person",
            {**GROUP, "data": {"first_name": "Anna", "last_name": "Beispiel"}, "dry_run": False},
        )
        run(
            client,
            idp,
            "create_register_person",
            {**GROUP, "data": {"first_name": "Bernd", "last_name": "Muster"}, "dry_run": False},
        )
        args = {**GROUP, "person": "Anna Beispiel", "kind": "status", "value": "aktiv"}
        data = {"valid_from": "2020-01-01"}
        plan = run(client, idp, "add_register_period", {**args, "data": data})
        assert plan["dry_run"] is True and plan["would_add"]["valid_from"] == "2020-01-01"
        assert run(client, idp, "get_register_person", GROUP | {"person": "1"})["statuses"] == []
        made = run(client, idp, "add_register_period", {**args, "data": data, "dry_run": False})
        assert made["result"]["period"]["name"] == "Aktiv"
        period = made["result"]["period"]["id"]

        switched = run(
            client,
            idp,
            "switch_register_period",
            {
                **GROUP,
                "person": "1",
                "kind": "status",
                "value": "Passiv/Fördernd",
                "data": {"on": "2024-03-01"},
                "dry_run": False,
            },
        )
        assert switched["result"]["ended"]["valid_to"] == "2024-02-29"

        changed = run(
            client,
            idp,
            "update_register_period",
            {
                **GROUP,
                "person": "1",
                "kind": "status",
                "period": period,
                "data": {"valid_to": "2023-12-31"},
                "dry_run": False,
            },
        )
        assert changed["result"]["period"]["valid_to"] == "2023-12-31"

        bulk = {
            **GROUP,
            "action": "assign",
            "kind": "areas",
            "people": ["1", "Bernd Muster"],
            "value": "Förderverein",
            "valid_from": "2024-01-01",
        }
        preview = run(client, idp, "bulk_register_periods", bulk)
        assert preview["dry_run"] is True and preview["outcome"]["done"] == 2
        written = run(client, idp, "bulk_register_periods", {**bulk, "dry_run": False})
        assert written["outcome"]["done"] == 2

        # null means that nobody knows the day (#722), a day left out is today
        lost = {**args, "kind": "areas", "value": "Förderverein", "data": {"valid_from": None}}
        assert run(client, idp, "add_register_period", lost)["would_add"]["valid_from"] is None
        added = run(client, idp, "add_register_period", {**lost, "dry_run": False})
        assert added["result"]["period"]["valid_from"] is None

        gone = {**GROUP, "person": "1", "kind": "status", "period": period}
        assert run(client, idp, "delete_register_period", gone)["dry_run"] is True
        assert run(client, idp, "delete_register_period", {**gone, "dry_run": False})["written"]
        missing = call_tool(
            client, token(idp), "delete_register_period", {**gone, "dry_run": False}
        )
        assert "404" in error_text(missing)


def anna_pays(db_session: Session, group: Group) -> RegisterPersonFee:
    """Stores a person with a fee that runs.

    :param db_session: Database session of the test, committed.
    :param group: The group.
    :return: The fee.
    """
    kind = RegisterFeeKind(
        account_id=group.account_id, name="Jahresbeitrag", amount=Decimal("30"), position=0
    )
    anna = RegisterPerson(
        account_id=group.account_id, member_number="1", first_name="Anna", last_name="Beispiel"
    )
    db_session.add_all([kind, anna])
    db_session.flush()
    fee = RegisterPersonFee(
        account_id=group.account_id,
        person_id=anna.id,
        fee_kind_id=kind.id,
        valid_from=date(2020, 1, 1),
    )
    db_session.add(fee)
    db_session.commit()
    return fee


def test_period_tools_name_the_fees_a_leaving_ends(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The dry run of a leaving names the fees that would end, the answer those that did (#1224)."""
    fee = anna_pays(db_session, keeper_setup(db_session, "kassier"))
    args = {**GROUP, "person": "1", "kind": "status"}
    day = today() + timedelta(days=8)
    last, back = str(day - timedelta(days=1)), str(day + timedelta(days=90))
    with mcp_client(app, settings, db_session, idp) as client:
        stay = {**args, "value": "Aktiv", "data": {"valid_from": "2020-01-01"}}
        assert "would_end_fees" not in run(client, idp, "add_register_period", stay)
        active = run(client, idp, "add_register_period", {**stay, "dry_run": False})
        change = {"period": active["result"]["period"]["id"]}
        for tool, more in (
            ("add_register_period", {"data": {"valid_from": str(day)}}),
            ("add_register_period", {"data": {"valid_from": str(day), "valid_to": back}}),
            ("switch_register_period", {"data": {"on": str(day), "valid_to": back}}),
            ("update_register_period", {**change, "data": {"valid_from": str(day)}}),
        ):
            plan = run(client, idp, tool, {**args, "value": "Ausgetreten", **more})
            (ends,) = plan["would_end_fees"]
            assert (ends["fee_kind_name"], ends["valid_to"]) == ("Jahresbeitrag", last)
            assert plan["dry_run"] is True and plan["would_end_fee_count"] == 1
        db_session.refresh(fee)
        assert fee.valid_to is None
        left = {**args, "value": "Ausgetreten", "data": {"on": str(day)}, "dry_run": False}
        made = run(client, idp, "switch_register_period", left)["result"]
        assert made["ended_fees"] == [ends]

        # Moved or deleted: the fee stays ended, and the assistant says so before
        period = {**args, "period": made["period"]["id"]}
        moved = {**period, "data": {"valid_to": back}}
        assert run(client, idp, "update_register_period", moved)["kept_ended_fee_count"] == 1
        remark = {**period, "data": {"remark": "Umzug"}}
        assert "kept_ended_fee_count" not in run(client, idp, "update_register_period", remark)
        for dry_run in (True, False):
            gone = run(client, idp, "delete_register_period", {**period, "dry_run": dry_run})
            assert gone["kept_ended_fee_count"] == 1
        db_session.refresh(fee)
        assert str(fee.valid_to) == last


def test_period_tools_only_count_fees_without_the_fees_right(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """An assistant of who keeps the card index learns the number and no fee."""
    anna_pays(db_session, keeper_setup(db_session))
    left = {**GROUP, "person": "1", "kind": "status", "value": "Ausgetreten"}
    with mcp_client(app, settings, db_session, idp) as client:
        # A day nobody knows ends them as well
        plan = run(client, idp, "add_register_period", {**left, "data": {"valid_from": None}})
        assert (plan["would_end_fees"], plan["would_end_fee_count"]) == ([], 1)
        made = run(client, idp, "add_register_period", {**left, "dry_run": False})["result"]
        assert (made["ended_fees"], made["ended_fee_count"]) == ([], 1)


def test_qualification_tools_take_a_day_nobody_knows(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A course is entered without its day, gets one and loses it again (#722)."""
    keeper_setup(db_session)
    with mcp_client(app, settings, db_session, idp) as client:
        person = {"first_name": "Anna", "last_name": "Beispiel"}
        run(client, idp, "create_register_person", {**GROUP, "data": person, "dry_run": False})
        args = {**GROUP, "person": "1", "qualification": "Dirigentenkurs", "dry_run": False}
        made = run(client, idp, "add_register_person_qualification", {**args, "obtained_on": None})
        assert made["qualification"]["obtained_on"] is None
        tool = "update_register_person_qualification"
        known = run(client, idp, tool, {**args, "obtained_on": "2020-05-01"})
        assert known["qualification"]["obtained_on"] == "2020-05-01"
        unknown = run(client, idp, tool, {**args, "clear_obtained_on": True})
        assert unknown["qualification"]["obtained_on"] is None


def test_link_tools_revoke_link_and_unlink(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The tools revoke an open access link, link a login by name and cut it."""
    keeper_setup(db_session)
    anna = RegisterPerson(
        account_id=db_session.scalars(select(Group)).one().account_id,
        member_number="1",
        first_name="Anna",
        last_name="Beispiel",
    )
    db_session.add(anna)
    db_session.flush()
    # Creating one is locked for the assistant (#1078)
    link = RegisterAccessLink(
        account_id=anna.account_id,
        person_id=anna.id,
        token_hash=hash_token("offen"),
        created_at=now(),
        expires_at=now() + timedelta(days=14),
    )
    db_session.add(link)
    make_user(db_session, "Anna Login")
    db_session.commit()
    args = {**GROUP, "person": "Anna Beispiel"}
    with mcp_client(app, settings, db_session, idp) as client:
        listed = run(client, idp, "list_register_user_candidates", {**GROUP, "q": "anna"})
        assert [u["display_name"] for u in listed["users"]] == ["Anna Login"]
        assert "email" not in listed["users"][0]

        assert run(client, idp, "revoke_register_access_link", args)["dry_run"] is True
        db_session.expire_all()
        assert link.revoked_at is None
        assert run(client, idp, "revoke_register_access_link", {**args, "dry_run": False})[
            "written"
        ]
        db_session.expire_all()
        assert link.revoked_at is not None
        # Revoking again is harmless: nothing is open, the answer stays the same
        assert run(client, idp, "revoke_register_access_link", {**args, "dry_run": False})[
            "written"
        ]

        plan = run(client, idp, "link_register_user", {**args, "user": "anna login"})
        assert plan["would_link_user"]["display_name"] == "Anna Login"
        linked = run(
            client, idp, "link_register_user", {**args, "user": "Anna Login", "dry_run": False}
        )
        assert linked["person"]["linked_user"]["display_name"] == "Anna Login"
        missing = call_tool(
            client, token(idp), "link_register_user", {**args, "user": "Anna Login"}
        )
        assert "404" in error_text(missing)

        assert run(client, idp, "unlink_register_user", args)["would_unlink"]["id"]
        with_note = make_group(
            db_session, "nebenan", "Nebenan", db_session.get_one(Account, anna.account_id)
        )
        membership = add_member(db_session, with_note, db_session.get_one(User, anna.user_id))
        card = PlanningPerson(group_id=with_note.id, last_name="B", membership_id=membership.id)
        card.former_register_person_id = anna.id
        db_session.add(card)
        db_session.commit()
        wrong = {**args, "wrong_link": True}
        assert run(client, idp, "unlink_register_user", wrong)["wrong_link"] is True
        cut = run(client, idp, "unlink_register_user", {**wrong, "dry_run": False})
        assert cut["person"]["linked_user"] is None
        db_session.expire_all()
        assert card.former_register_person_id is None


def test_own_entry_tools_read_change_and_refuse_foreign_fields(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The own-entry tools read "Meine Daten", change address, consents and contacts (#715)."""
    group = make_group(db_session, "beispielstadt", "Stadtkapelle Beispielstadt")
    switch_modules(db_session, group, {"mitglieder"})
    own = member(db_session, group, Role.MEMBER)
    db_session.add(
        RegisterPerson(
            account_id=group.account_id,
            member_number="1",
            first_name="Anna",
            last_name="Beispiel",
            memo="Nicht für Anna",
            user_id=own.user_id,
        )
    )
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as client:
        entry = run(client, idp, "get_my_register_entry", GROUP)
        assert entry["first_name"] == "Anna" and "memo" not in entry
        assert "Nicht für Anna" not in str(entry)

        changed = run(
            client,
            idp,
            "update_my_register_entry",
            {**GROUP, "data": {"city": "Musterhausen", "consents": {"birthday": True}}},
        )
        assert changed["entry"]["city"] == "Musterhausen"
        assert {c["kind"]: c["granted"] for c in changed["entry"]["consents"]}["birthday"]
        refused = call_tool(
            client, token(idp), "update_my_register_entry", {**GROUP, "data": {"memo": "x"}}
        )
        assert "422" in error_text(refused) or "memo" in error_text(refused)

        added = run(
            client,
            idp,
            "add_my_register_contact",
            {**GROUP, "data": {"kind": "email", "value": "anna@beispiel.example"}},
        )
        contact_id = added["contact"]["id"]
        shared = run(
            client,
            idp,
            "update_my_register_contact",
            {**GROUP, "contact": "anna@beispiel.example", "data": {"sharing": "verein"}},
        )
        assert shared["contact"]["sharing"] == "verein"
        plan = run(client, idp, "delete_my_register_contact", {**GROUP, "contact": contact_id})
        assert plan["dry_run"] is True
        gone = run(
            client,
            idp,
            "delete_my_register_contact",
            {**GROUP, "contact": contact_id, "dry_run": False},
        )
        assert gone["written"]
        assert run(client, idp, "get_my_register_entry", GROUP)["contacts"] == []

        # The member is no keeper: the keeper tools answer 403
        denied = call_tool(client, token(idp), "list_register_changes", GROUP)
        assert "403" in error_text(denied)


def test_keeper_tools_set_consents_and_tick_off_notices(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A keeper enters a paper consent with a dry run and works through the notices (#715)."""
    keeper_setup(db_session)
    group = db_session.scalars(select(Group)).one()
    person = RegisterPerson(
        account_id=group.account_id, member_number="7", first_name="Bernd", last_name="Muster"
    )
    db_session.add(person)
    db_session.commit()
    note = note_change(db_session, person, ChangeGroup.ADDRESS, None)
    db_session.commit()
    args = {**GROUP, "person": "Bernd Muster", "data": {"photo_web": True}}
    with mcp_client(app, settings, db_session, idp) as client:
        plan = run(client, idp, "set_register_consents", args)
        assert plan["dry_run"] is True and plan["would_set"] == {"photo_web": True}
        written = run(client, idp, "set_register_consents", {**args, "dry_run": False})
        assert {c["kind"]: c["granted"] for c in written["consents"]}["photo_web"]

        listed = run(client, idp, "list_register_changes", GROUP)
        assert [c["part"] for c in listed["changes"]] == ["address"]
        assert "Musterhausen" not in str(listed)
        done = run(client, idp, "resolve_register_change", {**GROUP, "change": str(note.id)})
        assert done["change"]["done_at"]
        assert run(client, idp, "list_register_changes", GROUP)["count"] == 0
