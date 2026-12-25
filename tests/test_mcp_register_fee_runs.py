# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for fee runs and charges (#720).

Covers ``tutti.mcp_server.register_fee_run_tools`` against the real API of the test app: an
assistant prepares a run, reads its preview, writes payments and returned debits down, and never
closes a run, takes one back, gets the file or sees or sets an IBAN, also not through ``call_api``.
Names are invented.
"""

# ruff: noqa: F811
from datetime import date

import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.fee_run_helpers import CLUB_IBAN, IBAN, Club, make_club, stop_clock
from tests.test_mcp_committee_tools import run
from tests.test_mcp_locks import refuse
from tests.test_mcp_server import call_tool, error_text, idp, mcp_client, member, token  # noqa: F401
from tutti.config import Settings
from tutti.groups.roles import BOARD_KEY
from tutti.models import FeeRunStatus, Membership, RegisterFeeRun, RegisterSettings, Role

GROUP = {"group": "beispielstadt"}
WRITE = GROUP | {"dry_run": False}


@pytest.fixture
def club(db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Club:
    """Builds the club; the member of the token keeps the card index and sets it up.

    :param db_session: Database session of the test.
    :param settings: Settings of the app.
    :param monkeypatch: Patches the clock.
    :return: The club.
    """
    stop_clock(monkeypatch)
    club = make_club(db_session, settings, "beispielstadt")
    member(db_session, club.group, Role.MEMBER, extra_roles=("mitglieder", BOARD_KEY))
    return club


def test_an_assistant_prepares_a_run(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, club: Club
) -> None:
    """Draft, preview, exclusion, change and deletion; the plan comes first and writes nothing."""
    kind = club.kind()
    anna = club.payer("Anna", kind)
    club.payer("Bernd", kind)
    db_session.commit()
    wanted = {
        "title": "Beiträge 2027",
        "ends_on": "2027-03-31",
        "collect_on": "2027-04-01",
        "fee_kinds": ["jahresbeitrag"],
    }
    named = {"fee_run": "beiträge 2027"}
    with mcp_client(app, settings, db_session, idp) as client:
        planned = run(client, idp, "create_register_fee_run", GROUP | wanted)
        assert planned["would_create"]["fee_kind_ids"] == [str(kind.id)]
        assert db_session.scalar(select(func.count(RegisterFeeRun.id))) == 0
        run(client, idp, "create_register_fee_run", WRITE | wanted)
        shown = run(client, idp, "get_register_fee_run", GROUP | named)
        assert shown["preview"]["debits"] == {"count": 2, "amount": "60.00"}
        assert "fingerprint" not in shown["preview"] and IBAN not in str(shown)

        out = named | {"payer": anna.member_number}
        run(client, idp, "exclude_from_register_fee_run", WRITE | out)
        shown = run(client, idp, "get_register_fee_run", GROUP | named)
        assert shown["preview"]["debits"]["count"] == 1
        run(client, idp, "exclude_from_register_fee_run", WRITE | out | {"excluded": False})
        shown = run(client, idp, "get_register_fee_run", GROUP | named)
        assert shown["preview"]["debits"]["count"] == 2

        changed = run(
            client,
            idp,
            "update_register_fee_run",
            WRITE | named | {"starts_on": "2027-02-01", "collect_on": "2027-04-06"},
        )
        assert [changed["fee_run"][day] for day in ("starts_on", "ends_on", "collect_on")] == [
            "2027-02-01",
            "2027-03-31",
            "2027-04-06",
        ]
        listed = run(client, idp, "list_register_fee_runs", GROUP)
        assert [each["status"] for each in listed["items"]] == ["draft"]
        gone = call_tool(
            client, token(idp), "get_register_fee_run", GROUP | {"fee_run": "Anderer Lauf"}
        )
        assert "404" in error_text(gone)
        run(client, idp, "delete_register_fee_run", WRITE | named)
    assert db_session.scalar(select(func.count(RegisterFeeRun.id))) == 0


def test_an_assistant_never_moves_money(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, club: Club
) -> None:
    """Closing, taking back, the file and the IBAN of the club stay with the member."""
    kind = club.kind()
    club.payer("Anna", kind)
    draft = club.draft(kind)
    fingerprint = club.preview(draft).fingerprint
    done = club.closed(kind, title="Erster Lauf")
    db_session.commit()
    before = db_session.get_one(RegisterSettings, club.account_id).iban_token
    with mcp_client(app, settings, db_session, idp) as client:
        refuse(
            client,
            idp,
            "POST",
            f"/register/fee-runs/{draft.id}/close",
            fingerprint=fingerprint,
        )
        refuse(client, idp, "POST", f"/register/fee-runs/{done.id}/cancel")
        refuse(client, idp, "GET", f"/register/fee-runs/{done.id}/file")
        refuse(client, idp, "PATCH", "/register/fee-settings", iban=IBAN)
        shown = run(client, idp, "get_register_fee_settings", GROUP)
        assert shown["has_iban"] and CLUB_IBAN not in str(shown)
        holder = {"account_holder": "Stadtkapelle"}
        answer = run(client, idp, "update_register_fee_settings", WRITE | holder)
        assert answer["settings"]["account_holder"] == "Stadtkapelle"
    db_session.expire_all()
    assert db_session.get_one(RegisterSettings, club.account_id).iban_token == before
    assert db_session.get_one(RegisterFeeRun, draft.id).status == FeeRunStatus.DRAFT
    assert db_session.get_one(RegisterFeeRun, done.id).status == FeeRunStatus.CLOSED


def test_an_assistant_writes_payments_and_returns_down(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, club: Club
) -> None:
    """What members owe, a payment and its undoing, a debit that came back and the account."""
    kind = club.kind()
    anna, clara = club.payer("Anna", kind), club.person("Clara")
    club.assign(clara, kind)
    done = club.closed(kind, due_to=date(2027, 2, 1), collect_on=date(2027, 3, 3))
    done.collect_on = date(2027, 2, 25)
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as client:
        owed = run(client, idp, "list_register_fee_charges", GROUP)
        (charge,) = owed["items"]
        assert owed["amount"] == "30.00" and charge["payer_name"] == "Clara Beispiel"
        paid = {"charge_ids": [charge["id"]], "paid_on": "2027-02-26"}
        assert "would_write" in run(client, idp, "record_register_fee_payment", GROUP | paid)
        answer = run(client, idp, "record_register_fee_payment", WRITE | paid)
        assert answer["charges"][0]["status"] == "paid"
        run(client, idp, "undo_register_fee_payment", WRITE | {"charge_id": charge["id"]})
        no = {"charge_id": charge["id"], "to_collect": False}
        assert not run(client, idp, "update_register_fee_charge", WRITE | no)["charge"][
            "to_collect"
        ]
        reason = {"charge_id": charge["id"], "reason": "Notlage"}
        plan = run(client, idp, "waive_register_fee_charge", GROUP | reason)
        assert plan["dry_run"] and plan["would_waive"] == charge["id"]
        assert run(client, idp, "list_register_fee_charges", GROUP)["total"] == 1
        answer = run(client, idp, "waive_register_fee_charge", WRITE | reason)["charge"]
        assert (answer["status"], answer["waive_reason"]) == ("waived", "Notlage")
        waived = run(client, idp, "list_register_fee_charges", GROUP | {"status": "waived"})
        assert [each["id"] for each in waived["items"]] == [charge["id"]]
        only = {"charge_id": charge["id"]}
        assert run(client, idp, "undo_register_fee_waiver", GROUP | only)["dry_run"]
        run(client, idp, "undo_register_fee_waiver", WRITE | only)
        assert run(client, idp, "list_register_fee_charges", GROUP)["total"] == 1
        assert run(client, idp, "list_register_fee_bank_matches", GROUP)["count"] == 0

        named = {"fee_run": str(done.id)}
        (debit,) = run(client, idp, "get_register_fee_run", GROUP | named)["debits"]
        back = named | {"debit_id": debit["id"], "returned_on": "2027-03-01", "fee": "3.00"}
        plan = run(client, idp, "return_register_fee_debit", GROUP | back)
        assert plan["would_write"]["confirm_refused"] is False
        answer = run(client, idp, "return_register_fee_debit", WRITE | back)
        assert answer["debit"]["return_fee"] == "3.00"
        account = run(
            client, idp, "get_register_person_fee_account", GROUP | {"person": anna.member_number}
        )
        assert [(each["year"], each["open"]) for each in account["years"]] == [(2027, "30.00")]


def test_the_tools_need_the_fees_right(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, club: Club
) -> None:
    """A plain member gets 403."""
    membership = db_session.scalars(
        select(Membership).where(
            Membership.group_id == club.group.id, Membership.user_id != club.ctx.user.id
        )
    ).one()
    membership.roles = []
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as client:
        for name in ("list_register_fee_runs", "list_register_fee_charges"):
            assert "403" in error_text(call_tool(client, token(idp), name, GROUP))
