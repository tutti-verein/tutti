# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for the setup of the committee (#864): offices, line-up, rubrics,
templates and the settings.

Covers ``tutti.mcp_server.committee_setup_tools`` against the real API of the test app, as
``tests/test_mcp_bylaw_tools.py`` does: a dry run writes nothing (the database is checked), the
real run writes, and the errors of the API (403 without ``ausschuss.vorlagen``, 404 for an unknown
object, 422 for a rule that breaks) come through. Groups and names are invented.
"""

# ruff: noqa: F811
import uuid
from typing import Any

from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.test_mcp_committee_tools import api, committee_group, run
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
from tutti.models import (
    CommitteeOffice,
    CommitteeRubric,
    CommitteeSeat,
    CommitteeTemplate,
)

GROUP = {"group": "beispielstadt"}


def count(db: Session, model: Any) -> int:
    """Counts the rows of a model.

    :param db: Database session of the test.
    :param model: Mapped class.
    :return: Number of rows.
    """
    db.expire_all()
    return db.scalar(select(func.count()).select_from(model)) or 0


def test_offices_dry_run_writes_nothing_and_real_run_does(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Create, change, list, hint and delete an office."""
    group = committee_group(db_session)
    member(db_session, group, extra_roles=("committee",))
    with mcp_client(app, settings, db_session, idp) as client:
        data = {"name": "Kassier", "seats_max": 2, "bylaw_ref": "§ 8"}
        dry = run(client, idp, "create_committee_office", {**GROUP, "data": data})
        assert dry["dry_run"] is True and dry["written"] is False and dry["note"]
        assert count(db_session, CommitteeOffice) == 0
        made = run(
            client, idp, "create_committee_office", {**GROUP, "data": data, "dry_run": False}
        )
        office_id = made["office"]["id"]
        assert count(db_session, CommitteeOffice) == 1

        listed = run(client, idp, "list_committee_offices", GROUP)
        assert listed["count"] == 1 and listed["offices"][0]["name"] == "Kassier"

        change = {**GROUP, "office_id": office_id, "data": {"name": "Kassenwart"}}
        dry = run(client, idp, "update_committee_office", change)
        assert dry["would_change"] == {"name": "Kassenwart"} and dry["office"]["name"] == "Kassier"
        db_session.expire_all()
        assert db_session.scalars(select(CommitteeOffice.name)).one() == "Kassier"
        run(client, idp, "update_committee_office", {**change, "dry_run": False})
        db_session.expire_all()
        assert db_session.scalars(select(CommitteeOffice.name)).one() == "Kassenwart"

        hints = run(client, idp, "get_committee_office_hints", GROUP)
        assert "count" in hints
        history = run(client, idp, "list_committee_office_history", GROUP)
        assert history["count"] == 0

        dry = run(client, idp, "delete_committee_office", {**GROUP, "office_id": office_id})
        assert dry["would_delete"]["name"] == "Kassenwart"
        assert count(db_session, CommitteeOffice) == 1
        run(
            client,
            idp,
            "delete_committee_office",
            {**GROUP, "office_id": office_id, "dry_run": False},
        )
        assert count(db_session, CommitteeOffice) == 0

        none = call_tool(
            client, token(idp), "delete_committee_office", {**GROUP, "office_id": office_id}
        )
        assert "404" in error_text(none)


def test_default_offices_and_rubrics(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The usual offices and rubrics are added only for a real run."""
    group = committee_group(db_session)
    member(db_session, group, extra_roles=("committee",))
    with mcp_client(app, settings, db_session, idp) as client:
        run(client, idp, "create_default_committee_offices", GROUP)
        run(client, idp, "create_default_committee_rubrics", GROUP)
        assert count(db_session, CommitteeOffice) == 0 and count(db_session, CommitteeRubric) == 0
        offices = run(client, idp, "create_default_committee_offices", {**GROUP, "dry_run": False})
        rubrics = run(client, idp, "create_default_committee_rubrics", {**GROUP, "dry_run": False})
        assert offices["written"] and rubrics["written"]
        assert count(db_session, CommitteeOffice) > 0 and count(db_session, CommitteeRubric) > 0


def test_settings_merge_and_only_write_for_real(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Office and reminder settings keep the fields that were left out."""
    group = committee_group(db_session)
    member(db_session, group, extra_roles=("committee",))
    with mcp_client(app, settings, db_session, idp) as client:
        cases = {
            "office": (
                "set_committee_office_settings",
                "get_committee_office_settings",
                {"hint_many_offices": False},
            ),
            "reminder": (
                "set_committee_reminder_settings",
                "get_committee_reminder_settings",
                {"enabled": True, "days_before": 5},
            ),
        }
        for setter, getter, data in cases.values():
            before = run(client, idp, getter, GROUP)
            dry = run(client, idp, setter, {**GROUP, "data": data})
            assert dry["written"] is False and dry["current"] == before
            assert dry["would_set"] == {**before, **data}
            assert run(client, idp, getter, GROUP) == before
            done = run(client, idp, setter, {**GROUP, "data": data, "dry_run": False})
            assert done["settings"] == {**before, **data}
            assert run(client, idp, getter, GROUP) == {**before, **data}
        empty = call_tool(
            client, token(idp), "set_committee_reminder_settings", {**GROUP, "data": {}}
        )
        assert "Keine Änderung" in error_text(empty)


def test_rubrics_lifecycle(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Create, read by name, rename, order and delete rubrics."""
    group = committee_group(db_session)
    member(db_session, group, extra_roles=("committee",))
    with mcp_client(app, settings, db_session, idp) as client:
        for name in ("Finanzen", "Jugend"):
            run(
                client,
                idp,
                "create_committee_rubric",
                {**GROUP, "data": {"name": name}, "dry_run": False},
            )
        assert count(db_session, CommitteeRubric) == 2
        dry = run(client, idp, "create_committee_rubric", {**GROUP, "data": {"name": "Fest"}})
        assert dry["written"] is False and count(db_session, CommitteeRubric) == 2

        got = run(client, idp, "get_committee_rubric", {**GROUP, "rubric": "jugend"})
        assert got["name"] == "Jugend"
        rows = run(client, idp, "list_committee_rubrics", GROUP)["rubrics"]
        assert [each["name"] for each in rows] == ["Finanzen", "Jugend"]

        order = {**GROUP, "ids": [got["id"]]}
        dry = run(client, idp, "order_committee_rubrics", order)
        assert dry["would_order"] == ["Jugend", "Finanzen"]
        assert [
            e["name"] for e in run(client, idp, "list_committee_rubrics", GROUP)["rubrics"]
        ] == [
            "Finanzen",
            "Jugend",
        ]
        run(client, idp, "order_committee_rubrics", {**order, "dry_run": False})
        names = [e["name"] for e in run(client, idp, "list_committee_rubrics", GROUP)["rubrics"]]
        assert names == ["Jugend", "Finanzen"]
        twice = call_tool(
            client, token(idp), "order_committee_rubrics", {**GROUP, "ids": [got["id"], got["id"]]}
        )
        assert "422" in error_text(twice)

        patch = {**GROUP, "rubric": "Jugend", "data": {"name": "Jugendarbeit"}}
        run(client, idp, "update_committee_rubric", patch)
        assert count(db_session, CommitteeRubric) == 2
        run(client, idp, "update_committee_rubric", {**patch, "dry_run": False})
        assert run(client, idp, "get_committee_rubric", {**GROUP, "rubric": "Jugendarbeit"})

        dry = run(client, idp, "delete_committee_rubric", {**GROUP, "rubric": "Finanzen"})
        assert dry["would_delete"]["name"] == "Finanzen" and count(db_session, CommitteeRubric) == 2
        run(
            client,
            idp,
            "delete_committee_rubric",
            {**GROUP, "rubric": "Finanzen", "dry_run": False},
        )
        assert count(db_session, CommitteeRubric) == 1
        unknown = call_tool(client, token(idp), "get_committee_rubric", {**GROUP, "rubric": "Nix"})
        assert "404" in error_text(unknown)


def test_seats_lifecycle(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Create seats with free names, change one, sort and delete."""
    group = committee_group(db_session)
    member(db_session, group, extra_roles=("committee",))
    with mcp_client(app, settings, db_session, idp) as client:
        ids = []
        for name, short in (("Frau Gast", "Gast"), ("Herr Muster", "Muster")):
            data = {"name": name, "short_name": short, "function": "Beisitz"}
            dry = run(client, idp, "create_committee_seat", {**GROUP, "data": data})
            assert dry["written"] is False
            assert count(db_session, CommitteeSeat) == len(ids)
            made = run(
                client, idp, "create_committee_seat", {**GROUP, "data": data, "dry_run": False}
            )
            ids.append(made["seat"]["id"])
        taken = call_tool(
            client,
            token(idp),
            "create_committee_seat",
            {**GROUP, "data": {"name": "Dritter", "short_name": "Gast"}, "dry_run": False},
        )
        assert "409" in error_text(taken)

        patch = {**GROUP, "seat_id": ids[0], "data": {"function": "Kassier"}}
        dry = run(client, idp, "update_committee_seat", patch)
        assert dry["would_change"] == {"function": "Kassier"}
        assert (
            run(client, idp, "get_committee_seat", {**GROUP, "seat_id": ids[0]})["function"]
            == "Beisitz"
        )
        run(client, idp, "update_committee_seat", {**patch, "dry_run": False})
        assert (
            run(client, idp, "get_committee_seat", {**GROUP, "seat_id": ids[0]})["function"]
            == "Kassier"
        )

        ending = {**GROUP, "seat_id": ids[0], "data": {"ends_on": "2020-12-31"}}
        run(client, idp, "update_committee_seat", {**ending, "dry_run": False})
        ended = run(client, idp, "update_committee_seat", {**ending, "data": {"ends_on": None}})
        assert ended["seat"]["ends_on"] == "2020-12-31"
        assert ended["would_change"] == {"ends_on": None}
        run(
            client,
            idp,
            "update_committee_seat",
            {**ending, "data": {"ends_on": None}, "dry_run": False},
        )

        order = {**GROUP, "ids": [ids[1]]}
        assert run(client, idp, "order_committee_seats", order)["would_order"] == [
            "Herr Muster",
            "Frau Gast",
        ]
        run(client, idp, "order_committee_seats", {**order, "dry_run": False})
        listed = run(client, idp, "list_committee_seats", GROUP)["seats"]
        assert [each["id"] for each in listed] == [ids[1], ids[0]]

        run(client, idp, "delete_committee_seat", {**GROUP, "seat_id": ids[0]})
        assert count(db_session, CommitteeSeat) == 2
        run(client, idp, "delete_committee_seat", {**GROUP, "seat_id": ids[0], "dry_run": False})
        assert count(db_session, CommitteeSeat) == 1
        gone = call_tool(
            client, token(idp), "get_committee_seat", {**GROUP, "seat_id": str(uuid.uuid4())}
        )
        assert "404" in error_text(gone)


def test_templates_lifecycle(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Create, read, change, copy and delete a meeting template, and the general meeting one."""
    group = committee_group(db_session)
    member(db_session, group, extra_roles=("committee",))
    with mcp_client(app, settings, db_session, idp) as client:
        run(
            client,
            idp,
            "create_committee_rubric",
            {**GROUP, "data": {"name": "Finanzen"}, "dry_run": False},
        )
        rubric = run(client, idp, "get_committee_rubric", {**GROUP, "rubric": "Finanzen"})
        data = {"name": "Monatssitzung", "sections": [{"rubric_id": rubric["id"]}]}
        dry = run(client, idp, "create_committee_template", {**GROUP, "data": data})
        assert dry["written"] is False and count(db_session, CommitteeTemplate) == 0
        run(client, idp, "create_committee_template", {**GROUP, "data": data, "dry_run": False})
        assert count(db_session, CommitteeTemplate) == 1
        got = run(client, idp, "get_committee_template", {**GROUP, "template": "monats"})
        assert got["sections"][0]["rubric_name"] == "Finanzen" and got["is_default"] is True

        patch = {**GROUP, "template": "Monatssitzung", "data": {"title": "Sitzung"}}
        run(client, idp, "update_committee_template", patch)
        got = run(client, idp, "get_committee_template", {**GROUP, "template": "Monatssitzung"})
        assert got["title"] is None
        run(client, idp, "update_committee_template", {**patch, "dry_run": False})
        got = run(client, idp, "get_committee_template", {**GROUP, "template": "Monatssitzung"})
        assert got["title"] == "Sitzung"

        copy = {**GROUP, "template": "Monatssitzung", "data": {"name": "Kopie"}}
        dry = run(client, idp, "copy_committee_template", copy)
        assert dry["copy_name"] == "Kopie" and count(db_session, CommitteeTemplate) == 1
        run(client, idp, "copy_committee_template", {**copy, "dry_run": False})
        assert count(db_session, CommitteeTemplate) == 2
        assert [
            each["is_default"]
            for each in run(client, idp, "list_committee_templates", GROUP)["templates"]
        ] == [True, False]

        dry = run(client, idp, "create_general_assembly_template", GROUP)
        assert dry["would_create"] is True and count(db_session, CommitteeTemplate) == 2
        made = run(client, idp, "create_general_assembly_template", {**GROUP, "dry_run": False})
        assert made["created"] is True and count(db_session, CommitteeTemplate) == 3
        again = run(client, idp, "create_general_assembly_template", {**GROUP, "dry_run": False})
        assert again["created"] is False and count(db_session, CommitteeTemplate) == 3

        run(client, idp, "delete_committee_template", {**GROUP, "template": "Kopie"})
        assert count(db_session, CommitteeTemplate) == 3
        run(
            client,
            idp,
            "delete_committee_template",
            {**GROUP, "template": "Kopie", "dry_run": False},
        )
        assert count(db_session, CommitteeTemplate) == 2


def test_member_without_the_right_gets_the_403_of_the_api(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Reading works for the committee, a plain member may not write setup, an unknown id is 404."""
    group = committee_group(db_session)
    member(db_session, group)
    member(db_session, group, subject=OTHER_SUBJECT, extra_roles=("committee",))
    with mcp_client(app, settings, db_session, idp) as client:
        denied = call_tool(
            client,
            token(idp),
            "create_committee_office",
            {**GROUP, "data": {"name": "Kassier"}, "dry_run": False},
        )
        assert "403" in error_text(denied)
        assert count(db_session, CommitteeOffice) == 0
        # A dry run is refused like the real call, also where it calls no route
        for name, data in (
            ("create_committee_office", {"name": "Kassier"}),
            ("create_committee_seat", {"name": "Frau Gast", "function": "Gast"}),
            ("create_committee_rubric", {"name": "Finanzen"}),
            ("create_committee_template", {"name": "Standard"}),
        ):
            dry = call_tool(client, token(idp), name, {**GROUP, "data": data})
            assert "403" in error_text(dry), name
        for name in ("create_default_committee_offices", "create_general_assembly_template"):
            assert "403" in error_text(call_tool(client, token(idp), name, GROUP)), name
        for name, data in (
            ("set_committee_office_settings", {"hint_many_offices": False}),
            ("set_committee_reminder_settings", {"enabled": True}),
        ):
            dry = call_tool(client, token(idp), name, {**GROUP, "data": data})
            assert "403" in error_text(dry), name
        for name, extra in (
            ("update_committee_office", {"office_id": str(uuid.uuid4()), "data": {"name": "X"}}),
            ("delete_committee_office", {"office_id": str(uuid.uuid4())}),
            ("delete_committee_rubric", {"rubric": "Finanzen"}),
        ):
            assert "403" in error_text(call_tool(client, token(idp), name, {**GROUP, **extra}))


def test_an_assistant_cannot_write_the_signing_settings(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The route is 403 through ``call_api``, even with ``ausschuss.vorlagen``; reading works."""
    group = committee_group(db_session)
    member(db_session, group, extra_roles=("committee",))
    with mcp_client(app, settings, db_session, idp) as client:
        assert run(client, idp, "get_committee_signing_settings", GROUP)["sign_on_device"] is True
        denied = api(
            client, idp, "PUT", "/committee/signing-settings", body={"sign_on_device": False}
        )
        assert "403" in error_text(denied)
        assert "KI-Assistenten" in error_text(denied)
        assert run(client, idp, "get_committee_signing_settings", GROUP)["sign_on_device"] is True
