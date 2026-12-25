# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for the inventory, its loans and the lending settings (#862).

Covers the tools of ``inventory_tools.py``, ``inventory_loan_tools.py``,
``inventory_count_tools.py`` and ``inventory_admin_tools.py`` against the real API of the app, as
``tests/test_mcp_setlist_types.py`` does: dry runs write nothing, the real run writes, deleting
takes the two calls, and a plain member gets the 403 of the API. Groups and items are invented.
"""

# ruff: noqa: F811
from datetime import date

from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import make_group, make_inventory_item
from tests.test_mcp_committee_tools import run
from tests.test_mcp_server import (
    OTHER_SUBJECT,
    call_tool,
    error_text,
    idp,  # noqa: F401
    mcp_client,
    member,
    token,
)
from tutti.config import Settings
from tutti.loans.service import record_loan
from tutti.models import (
    Group,
    InventoryCategory,
    InventoryCount,
    InventoryItem,
    InventoryMaintenance,
    Loan,
    Role,
)

GROUP = {"group": "beispielstadt"}


def inventory_group(db: Session) -> Group:
    """Creates the group with the inventory on, an editor and a plain member.

    :param db: Database session.
    :return: The group; the editor has the default subject, the plain member ``OTHER_SUBJECT``.
    """
    group = make_group(db, "beispielstadt")
    group.enabled_modules = sorted({*group.enabled_modules, "inventar"})
    db.commit()
    member(db, group, Role.EDITOR)
    member(db, group, subject=OTHER_SUBJECT, extra_roles=())
    return group


def count_of(db: Session, model: type) -> int:
    """Counts the rows of a table.

    :param db: Database session.
    :param model: The model.
    :return: Number of rows.
    """
    db.expire_all()
    return db.scalar(select(func.count()).select_from(model)) or 0


def test_item_dry_runs_write_nothing_and_real_runs_write(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Create, change, retire, restore and delete an item: a dry run only plans."""
    group = inventory_group(db_session)
    tuba = make_inventory_item(db_session, group, "Tuba Beispielstadt")
    before = count_of(db_session, InventoryItem)
    with mcp_client(app, settings, db_session, idp) as client:
        found = run(
            client, idp, "find_inventory_item_by_number", {**GROUP, "number": tuba.number.lower()}
        )
        planned = run(
            client,
            idp,
            "create_inventory_item",
            {**GROUP, "data": {"area": "instrument", "name": "Horn"}},
        )
        changed = run(
            client,
            idp,
            "update_inventory_item",
            {**GROUP, "item": tuba.number, "data": {"name": "Tuba groß"}},
        )
        retired = run(
            client, idp, "retire_inventory_item", {**GROUP, "item": tuba.number, "data": {}}
        )
        deleted = run(client, idp, "delete_inventory_item", {**GROUP, "item": str(tuba.id)})
        not_retired = call_tool(
            client, token(idp), "restore_inventory_item", {**GROUP, "item": tuba.number}
        )
        assert found["id"] == str(tuba.id)
        assert planned["dry_run"] and planned["would_create"]["name"] == "Horn"
        assert changed["would_change"] == {"name": "Tuba groß"} and not changed["written"]
        assert retired["written"] is False and deleted["would_delete"]["number"] == tuba.number
        assert "409" in error_text(not_retired)
        assert count_of(db_session, InventoryItem) == before
        db_session.refresh(tuba)
        assert tuba.name == "Tuba Beispielstadt" and tuba.retired_on is None

        created = run(
            client,
            idp,
            "create_inventory_item",
            {**GROUP, "data": {"area": "instrument", "name": "Horn"}, "dry_run": False},
        )
        number = created["item"]["number"]
        renamed = run(
            client,
            idp,
            "update_inventory_item",
            {**GROUP, "item": number, "data": {"name": "Horn B"}, "dry_run": False},
        )
        gone = run(
            client,
            idp,
            "retire_inventory_item",
            {**GROUP, "item": number, "data": {"reason": "verkauft"}, "dry_run": False},
        )
        back = run(
            client, idp, "restore_inventory_item", {**GROUP, "item": number, "dry_run": False}
        )
        removed = run(
            client, idp, "delete_inventory_item", {**GROUP, "item": number, "dry_run": False}
        )
    assert renamed["item"]["name"] == "Horn B" and gone["item"]["retired_reason"] == "verkauft"
    assert back["item"]["retired_on"] is None and removed["written"] is True
    assert count_of(db_session, InventoryItem) == before


def test_an_issued_item_is_neither_retired_nor_deleted(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Both tools answer 409 already in the dry run, the item stays (#1073)."""
    group = inventory_group(db_session)
    tuba = make_inventory_item(db_session, group, "Tuba")
    record_loan(
        db_session,
        group_id=group.id,
        kind="inventar.item",
        object_id=tuba.id,
        recipient="Frieda Muster",
        membership_id=None,
        issued_on=date(2026, 1, 1),
    )
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as client:
        for tool, extra in (("delete_inventory_item", {}), ("retire_inventory_item", {"data": {}})):
            for dry_run in (True, False):
                refused = call_tool(
                    client,
                    token(idp),
                    tool,
                    {**GROUP, "item": tuba.number, "dry_run": dry_run, **extra},
                )
                assert "409" in error_text(refused)
    assert count_of(db_session, InventoryItem) == 1


def test_unknown_item_and_plain_member_are_refused(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """An unknown item is a 404; a member without inventar.schreiben gets the 403 of the API."""
    group = inventory_group(db_session)
    make_inventory_item(db_session, group, "Tuba")
    other = token(idp, OTHER_SUBJECT)
    with mcp_client(app, settings, db_session, idp) as client:
        unknown = call_tool(client, token(idp), "delete_inventory_item", {**GROUP, "item": "ZZ-1"})
        refused = call_tool(
            client,
            other,
            "create_inventory_item",
            {**GROUP, "data": {"area": "instrument", "name": "Horn"}, "dry_run": False},
        )
        shops = call_tool(client, other, "set_shops", {**GROUP, "values": ["A"], "dry_run": False})
    assert "404" in error_text(unknown)
    assert "403" in error_text(refused) and "403" in error_text(shops)


def test_history_maintenance_and_parts(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Notes in the history, maintenance list and delete, reservations and sets of parts."""
    group = inventory_group(db_session)
    case = make_inventory_item(db_session, group, "Koffer")
    drum = make_inventory_item(db_session, group, "Trommel")
    with mcp_client(app, settings, db_session, idp) as client:
        run(
            client,
            idp,
            "add_item_event",
            {**GROUP, "item": case.number, "data": {"note": "Griff repariert"}, "dry_run": False},
        )
        events = run(client, idp, "list_item_events", {**GROUP, "item": case.number})
        record = run(
            client,
            idp,
            "record_maintenance",
            {
                **GROUP,
                "item_id": str(case.id),
                "data": {"kind": "repair", "description": "Schloss"},
                "dry_run": False,
            },
        )
        listed = run(client, idp, "list_item_maintenance", {**GROUP, "item": case.number})
        planned = run(
            client,
            idp,
            "delete_maintenance",
            {**GROUP, "maintenance_id": record["maintenance"]["id"], "item": case.number},
        )
        assert count_of(db_session, InventoryMaintenance) == 1
        run(
            client,
            idp,
            "delete_maintenance",
            {**GROUP, "maintenance_id": record["maintenance"]["id"], "dry_run": False},
        )
        reservations = run(client, idp, "list_item_reservations", {**GROUP, "item": case.number})
        candidates = run(client, idp, "list_item_part_candidates", {**GROUP, "item": case.number})
        dry = run(
            client,
            idp,
            "add_item_parts",
            {**GROUP, "item": case.number, "parts": [drum.number]},
        )
        added = run(
            client,
            idp,
            "add_item_parts",
            {**GROUP, "item": case.number, "parts": [drum.number], "dry_run": False},
        )
        attachments = run(client, idp, "list_item_attachments", {**GROUP, "item": case.number})
    assert "Griff repariert" in str(events)
    assert [r["id"] for r in listed["records"]] == [record["maintenance"]["id"]] and planned[
        "written"
    ] is False
    assert count_of(db_session, InventoryMaintenance) == 0
    assert reservations["count"] == 0 and attachments["count"] == 0
    assert drum.number in str(candidates) and dry["written"] is False
    assert added["item"]["part_ids"] == [str(drum.id)]


def test_categories(app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp) -> None:
    """Categories are created, changed by name and deleted with two calls."""
    inventory_group(db_session)
    with mcp_client(app, settings, db_session, idp) as client:
        run(client, idp, "list_inventory_categories", GROUP)
        base = count_of(db_session, InventoryCategory)
        run(
            client,
            idp,
            "create_inventory_category",
            {**GROUP, "data": {"area": "instrument", "name": "Blech"}},
        )
        assert count_of(db_session, InventoryCategory) == base
        made = run(
            client,
            idp,
            "create_inventory_category",
            {**GROUP, "data": {"area": "instrument", "name": "Blech"}, "dry_run": False},
        )
        listed = run(client, idp, "list_inventory_categories", GROUP)
        renamed = run(
            client,
            idp,
            "update_inventory_category",
            {**GROUP, "category": "blech", "data": {"name": "Blechblasinstrumente"}},
        )
        changed = run(
            client,
            idp,
            "update_inventory_category",
            {
                **GROUP,
                "category": made["category"]["id"],
                "data": {"name": "Blechblasinstrumente"},
                "dry_run": False,
            },
        )
        planned = run(
            client, idp, "delete_inventory_category", {**GROUP, "category": "Blechblasinstrumente"}
        )
        assert count_of(db_session, InventoryCategory) == base + 1
        run(
            client,
            idp,
            "delete_inventory_category",
            {**GROUP, "category": made["category"]["id"], "dry_run": False},
        )
        unknown = call_tool(
            client, token(idp), "delete_inventory_category", {**GROUP, "category": "Blech"}
        )
    assert "Blech" in str(listed["categories"]) and renamed["written"] is False
    assert changed["category"]["name"] == "Blechblasinstrumente"
    assert planned["would_delete"]["name"] == "Blechblasinstrumente"
    assert count_of(db_session, InventoryCategory) == base and "404" in error_text(unknown)


def test_loans_through_the_inventory(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Issue, extend, return and list loans of items, one loan and the people with loans."""
    group = inventory_group(db_session)
    tuba = make_inventory_item(db_session, group, "Tuba")
    horn = make_inventory_item(db_session, group, "Horn")
    with mcp_client(app, settings, db_session, idp) as client:
        planned = run(
            client,
            idp,
            "issue_inventory_item",
            {**GROUP, "item": tuba.number, "data": {"recipient": "Erika Muster"}},
        )
        assert count_of(db_session, Loan) == 0 and planned["written"] is False
        issued = run(
            client,
            idp,
            "issue_inventory_item",
            {
                **GROUP,
                "item": tuba.number,
                "data": {"recipient": "Erika Muster", "due_on": "2099-01-31"},
                "dry_run": False,
            },
        )
        loan_id = issued["loan"]["id"]
        again = call_tool(
            client,
            token(idp),
            "issue_inventory_item",
            {**GROUP, "item": tuba.number, "data": {"recipient": "Max"}},
        )
        listed = run(client, idp, "list_inventory_loans", GROUP)
        shown = run(client, idp, "get_loan", {**GROUP, "loan_id": loan_id})
        extended = run(
            client,
            idp,
            "extend_inventory_loan",
            {**GROUP, "loan_id": loan_id, "data": {"due_on": "2099-02-28"}, "dry_run": False},
        )
        people = run(client, idp, "list_loan_people", GROUP)
        person = run(
            client,
            idp,
            "get_person_loans",
            {**GROUP, "loan_id": issued["loan"]["id"]},
        )
        both = call_tool(client, token(idp), "get_person_loans", GROUP)
        returned_plan = run(
            client, idp, "return_inventory_loan", {**GROUP, "loan_id": loan_id, "data": {}}
        )
        returned = run(
            client,
            idp,
            "return_inventory_loan",
            {**GROUP, "loan_id": loan_id, "data": {}, "dry_run": False},
        )
        batch_plan = run(
            client,
            idp,
            "batch_inventory_loans",
            {
                **GROUP,
                "data": {
                    "action": "issue",
                    "recipient": "Max Muster",
                    "items": [{"item_id": str(tuba.id)}, {"item_id": str(horn.id)}],
                },
            },
        )
        batch = run(
            client,
            idp,
            "batch_inventory_loans",
            {
                **GROUP,
                "data": {
                    "action": "issue",
                    "recipient": "Max Muster",
                    "items": [{"item_id": str(tuba.id)}, {"item_id": str(horn.id)}],
                },
                "dry_run": False,
            },
        )
    assert "409" in error_text(again) and listed["total"] == 1 and shown["id"] == loan_id
    assert extended["loan"]["due_on"] == "2099-02-28"
    assert people["total"] == 1 and person["total"] == 1 and "genau" in error_text(both).lower()
    assert returned_plan["written"] is False and returned["loan"]["returned_on"]
    assert len(batch_plan["items"]) == 2 and len(batch["loans"]) == 2


def test_stock_write_off_and_generic_batch(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Lost units of a stock are written off through both routes; batch_loan skips what fails."""
    group = inventory_group(db_session)
    cable = make_inventory_item(db_session, group, "Kabel", area="technology", quantity=5)
    mic = make_inventory_item(db_session, group, "Mikrofon", area="technology", quantity=3)
    with mcp_client(app, settings, db_session, idp) as client:
        first = run(
            client,
            idp,
            "issue_inventory_item",
            {
                **GROUP,
                "item": cable.number,
                "data": {"recipient": "Bühne", "quantity": 3},
                "dry_run": False,
            },
        )["loan"]["id"]
        lost = run(
            client,
            idp,
            "write_off_inventory_loan",
            {**GROUP, "loan_id": first, "data": {"quantity": 1}, "dry_run": False},
        )
        generic = run(
            client,
            idp,
            "write_off_loan",
            {**GROUP, "loan_id": first, "data": {"quantity": 1}},
        )
        batch = run(
            client,
            idp,
            "batch_loan",
            {
                **GROUP,
                "data": {
                    "kind": "inventar.item",
                    "recipient": "Chor",
                    "items": [{"object_id": str(mic.id), "quantity": 2}],
                },
                "dry_run": False,
            },
        )
    assert lost["loan"]["written_off"] is True and generic["written"] is False
    db_session.refresh(cable)
    assert cable.quantity == 4 and len(batch["loans"]) == 1


def test_stocktaking(app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp) -> None:
    """Start a count, scan and enter results, finish, retire the missing, delete an open one."""
    group = inventory_group(db_session)
    seen = make_inventory_item(db_session, group, "Tuba")
    lost = make_inventory_item(db_session, group, "Horn")
    with mcp_client(app, settings, db_session, idp) as client:
        start = run(
            client, idp, "create_inventory_count", {**GROUP, "data": {"area": "instrument"}}
        )
        assert start["items_in_scope"] == 2 and count_of(db_session, InventoryCount) == 0
        count = run(
            client,
            idp,
            "create_inventory_count",
            {**GROUP, "data": {"area": "instrument"}, "dry_run": False},
        )["count"]
        cid = count["id"]
        scan_plan = run(
            client,
            idp,
            "scan_inventory_count",
            {**GROUP, "count_id": cid, "data": {"inventory_number": seen.number}},
        )
        scanned = run(
            client,
            idp,
            "scan_inventory_count",
            {
                **GROUP,
                "count_id": cid,
                "data": {"inventory_number": seen.number},
                "dry_run": False,
            },
        )
        entry = run(
            client,
            idp,
            "update_count_entry",
            {
                **GROUP,
                "count_id": cid,
                "entry": lost.number,
                "data": {"counted_quantity": 0},
                "dry_run": False,
            },
        )
        detail = run(client, idp, "get_inventory_count", {**GROUP, "count_id": cid})
        entries = run(client, idp, "list_count_entries", {**GROUP, "count_id": cid})
        missing = run(
            client,
            idp,
            "list_count_entries",
            {**GROUP, "count_id": cid, "wanted": {"state": "missing"}},
        )
        by_id = run(
            client,
            idp,
            "update_count_entry",
            {**GROUP, "count_id": cid, "entry": entry["entry"]["id"], "data": {"note": "weg"}},
        )
        listed = run(client, idp, "list_inventory_counts", GROUP)
        finish_plan = run(client, idp, "finish_inventory_count", {**GROUP, "count_id": cid})
        run(
            client,
            idp,
            "finish_inventory_count",
            {**GROUP, "count_id": cid, "dry_run": False},
        )
        retire_plan = run(
            client, idp, "retire_inventory_count", {**GROUP, "count_id": cid, "data": {}}
        )
        retired = run(
            client,
            idp,
            "retire_inventory_count",
            {**GROUP, "count_id": cid, "data": {}, "dry_run": False},
        )
        spare = run(
            client,
            idp,
            "create_inventory_count",
            {**GROUP, "data": {"area": "instrument"}, "dry_run": False},
        )["count"]["id"]
        run(client, idp, "delete_inventory_count", {**GROUP, "count_id": spare})
        assert count_of(db_session, InventoryCount) == 2
        run(client, idp, "delete_inventory_count", {**GROUP, "count_id": spare, "dry_run": False})
    assert scan_plan["written"] is False and scanned["outcome"] == "found"
    assert entry["entry"]["state"] == "missing" and entries["total"] == 2
    assert detail["summary"]["missing"] == 1 and "entries" not in detail
    assert [e["number"] for e in missing["items"]] == [lost.number]
    assert by_id["entry"]["number"] == lost.number
    assert scan_plan["entry"]["number"] == seen.number
    assert listed["count"] == 1 and finish_plan["would_finish"] == {"adopt_quantities": False}
    assert [e["number"] for e in retire_plan["would_retire"]] == [lost.number]
    assert len(retired["retired"]) == 1 and count_of(db_session, InventoryCount) == 1
    db_session.refresh(lost)
    assert lost.retired_on is not None


def test_lists_terms_and_slip_settings(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Value lists, shops, loan terms and slip switches show a diff and write on request."""
    inventory_group(db_session)
    with mcp_client(app, settings, db_session, idp) as client:
        plan_list = run(
            client,
            idp,
            "set_value_list",
            {**GROUP, "kind": "location", "values": ["Probenraum", "Lager"]},
        )
        run(
            client,
            idp,
            "set_value_list",
            {**GROUP, "kind": "location", "values": ["Probenraum", "Lager"], "dry_run": False},
        )
        second = run(
            client,
            idp,
            "set_value_list",
            {**GROUP, "kind": "location", "values": ["Lager", "Keller"]},
        )
        lists = run(client, idp, "list_value_lists", GROUP)
        shop_plan = run(client, idp, "set_shops", {**GROUP, "values": ["Musikhaus"]})
        run(client, idp, "set_shops", {**GROUP, "values": ["Musikhaus"], "dry_run": False})
        shops = run(client, idp, "list_shops", GROUP)
        terms_plan = run(
            client,
            idp,
            "set_loan_terms",
            {**GROUP, "scope": "noten", "text": "Pfleglich behandeln"},
        )
        run(
            client,
            idp,
            "set_loan_terms",
            {**GROUP, "scope": "noten", "text": "Pfleglich behandeln", "dry_run": False},
        )
        terms = run(client, idp, "get_loan_terms", {**GROUP, "scope": "noten"})
        slip_plan = run(
            client,
            idp,
            "set_slip_settings",
            {**GROUP, "data": {"signatures": True, "guardian_line": False}},
        )
        run(
            client,
            idp,
            "set_slip_settings",
            {**GROUP, "data": {"signatures": True, "guardian_line": False}, "dry_run": False},
        )
        slip = run(client, idp, "get_slip_settings", GROUP)
        sizes = run(client, idp, "list_inventory_sizes", GROUP)
        mine = run(client, idp, "list_my_inventory", GROUP)
        unknown = call_tool(
            client, token(idp), "set_loan_terms", {**GROUP, "scope": "gibtsnicht", "text": "x"}
        )
    assert plan_list["added"] == ["Probenraum", "Lager"] and plan_list["written"] is False
    assert second["added"] == ["Keller"] and second["removed"] == ["Probenraum"]
    assert lists["lists"][0]["values"] == ["Probenraum", "Lager"]
    assert shop_plan["added"] == ["Musikhaus"] and shops["values"] == ["Musikhaus"]
    assert terms_plan["current_text"] is None and terms["terms"][0]["text"] == "Pfleglich behandeln"
    assert slip_plan["current"]["signatures"] is False and slip["signatures"] is True
    assert sizes["area"] == "clothing" and mine["count"] == 0 and "404" in error_text(unknown)


def test_shares_between_groups_of_the_account(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A grant is planned, set, listed and taken back with the two calls of a delete."""
    inventory_group(db_session)
    youth = make_group(db_session, "jugend")
    with mcp_client(app, settings, db_session, idp) as client:
        data = {"recipient_group_id": str(youth.id), "level": "read"}
        planned = run(client, idp, "set_inventory_share", {**GROUP, "data": data})
        made = run(client, idp, "set_inventory_share", {**GROUP, "data": data, "dry_run": False})
        listed = run(client, idp, "list_inventory_shares", GROUP)
        share_id = made["share"]["id"]
        gone_plan = run(client, idp, "delete_inventory_share", {**GROUP, "share_id": share_id})
        assert len(run(client, idp, "list_inventory_shares", GROUP)["given"]) == 1
        run(
            client, idp, "delete_inventory_share", {**GROUP, "share_id": share_id, "dry_run": False}
        )
        after = run(client, idp, "list_inventory_shares", GROUP)
    assert planned["written"] is False and listed["given"][0]["id"] == share_id
    assert gone_plan["would_delete"]["id"] == share_id and after["given"] == []


def test_assistant_never_confirms_equipment(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Confirming receipt is a person's act: the API refuses it for a call through MCP."""
    group = inventory_group(db_session)
    item = make_inventory_item(db_session, group, "Tuba")
    with mcp_client(app, settings, db_session, idp) as client:
        refused = call_tool(
            client,
            token(idp),
            "call_api",
            {
                **GROUP,
                "method": "POST",
                "path": "/inventory/mine/confirm",
                "body": {"items": [{"item_id": str(item.id), "terms_digest": "0" * 64}]},
            },
        )
    assert "403" in error_text(refused) and "KI-Assistenten" in error_text(refused)


def test_dry_runs_refuse_what_the_api_refuses(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Counts: finished ones are not changed or deleted, open ones not retired; stocks: too few."""
    group = inventory_group(db_session)
    tuba = make_inventory_item(db_session, group, "Tuba")
    cable = make_inventory_item(db_session, group, "Kabel", area="technology", quantity=2)
    with mcp_client(app, settings, db_session, idp) as client:
        make = {**GROUP, "data": {"area": "instrument"}, "dry_run": False}
        open_id = run(client, idp, "create_inventory_count", make)["count"]["id"]
        done_id = run(client, idp, "create_inventory_count", make)["count"]["id"]
        run(client, idp, "finish_inventory_count", {**GROUP, "count_id": done_id, "dry_run": False})
        retire_open = call_tool(
            client, token(idp), "retire_inventory_count", {**GROUP, "count_id": open_id, "data": {}}
        )
        deleted = call_tool(
            client, token(idp), "delete_inventory_count", {**GROUP, "count_id": done_id}
        )
        updated = call_tool(
            client,
            token(idp),
            "update_count_entry",
            {
                **GROUP,
                "count_id": done_id,
                "entry": tuba.number,
                "data": {"counted_quantity": 1},
            },
        )
        scanned = call_tool(
            client,
            token(idp),
            "scan_inventory_count",
            {**GROUP, "count_id": done_id, "data": {"inventory_number": tuba.number}},
        )
        too_many = call_tool(
            client,
            token(idp),
            "issue_inventory_item",
            {**GROUP, "item": cable.number, "data": {"recipient": "Bühne", "quantity": 3}},
        )
    for refused in (retire_open, deleted, updated, scanned):
        assert "409" in error_text(refused)
    assert "422" in error_text(too_many) and "2" in error_text(too_many)
