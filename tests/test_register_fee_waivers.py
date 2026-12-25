# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of waived fees (#1225): the club does without an open charge, with a reason.

Covers the service with drafts and closed runs beside it, the API, the pages, what stays when the
person goes, the information for the person and the table export. The tools of an assistant are
tested in ``test_mcp_register_fee_runs.py``. People and clubs are invented.
"""

# ruff: noqa: F811
import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from tests.fee_run_helpers import TODAY, Club
from tests.helpers import log_in
from tests.test_register_fee_charges import club as plain_club  # noqa: F401
from tests.test_register_fee_runs import charges, refused
from tests.test_register_fee_runs_api import BASE, CHARGES, club, code, send  # noqa: F401
from tests.test_register_fees import bank_key  # noqa: F401
from tests.test_register_people_api import Env, env  # noqa: F401
from tutti.models import (
    FeeChargeStatus,
    ObjectEvent,
    RegisterFeeCharge,
    RegisterFeeDebit,
    RegisterFeeKind,
    RegisterPerson,
    StatusMeaning,
    User,
)
from tutti.modules.mitglieder import disclosure, erasure, fee_charges, fee_runs, people
from tutti.modules.mitglieder.access import FEES
from tutti.modules.mitglieder.fee_charges import ReturnedDebit
from tutti.modules.mitglieder.table_export import register_tables

PAGE = "/g/beispiel/register/fee-charges"


def owed(club: Club) -> tuple[RegisterFeeKind, RegisterPerson, RegisterFeeCharge]:
    """Lets somebody without a direct debit owe a yearly fee.

    :param club: The club.
    :return: The kind, the person and the open charge.
    """
    kind = club.kind()
    clara = club.person("Clara")
    club.assign(clara, kind)
    club.closed(kind)
    club.db.commit()
    (charge,) = charges(club)
    return kind, clara, charge


def fee_changes(club: Club, person: RegisterPerson) -> list[list[str]]:
    """Reads what the history of a person says about fees.

    :param club: The club.
    :param person: The person.
    :return: The changes in any order.
    """
    club.db.flush()
    rows = club.db.scalars(select(ObjectEvent).where(ObjectEvent.object_id == person.id))
    return [row.data["fees"] for row in rows if "fees" in (row.data or {})]


# ---- the service ---------------------------------------------------------------------------


def test_a_waived_charge_is_settled_and_can_be_opened_again(plain_club: Club) -> None:
    """It no longer counts as open nor as paid, no run charges the period again."""
    club = plain_club
    kind, clara, charge = owed(club)

    fee_charges.waive_charge(club.db, club.ctx, charge.id, "  Notlage \n der Familie ")

    assert (charge.status, charge.waived_on) == (FeeChargeStatus.WAIVED, TODAY)
    assert charge.waive_reason == "Notlage der Familie" and charge.paid_on is None
    assert not fee_charges.list_charges(club.db, club.account_id, status=FeeChargeStatus.OPEN)[0]
    (year,) = fee_charges.person_account(club.db, clara)
    assert (year.open, year.paid, year.waived) == (Decimal(0), Decimal(0), Decimal("30.00"))
    assert club.preview(club.draft(kind)).positions == ()

    fee_charges.undo_waiver(club.db, club.ctx, charge.id)

    assert charge.status == FeeChargeStatus.OPEN and not charge.to_collect
    assert (charge.waived_on, charge.waive_reason) == (None, "")
    name = "Jahresbeitrag 2027"
    assert sorted(fee_changes(club, clara)) == [
        [f"{name}: erlassen", f"{name}: offen"],
        [f"{name}: offen", f"{name}: erlassen"],
    ]


def test_only_an_open_charge_is_waived_and_only_with_a_reason(plain_club: Club) -> None:
    """What is settled is refused, and nothing else settles a waived charge."""
    club = plain_club
    _kind, _clara, charge = owed(club)
    for wrong in ("", " \n ", "x" * 201):
        with refused(422) as error:
            fee_charges.waive_charge(club.db, club.ctx, charge.id, wrong)
        assert error.value.field == "reason"
    with refused():
        fee_charges.undo_waiver(club.db, club.ctx, charge.id)
    fee_charges.record_payment(club.db, club.ctx, [charge.id], paid_on=TODAY)
    with refused() as error:
        fee_charges.waive_charge(club.db, club.ctx, charge.id, "Notlage")
    assert "bezahlt" in str(error.value)
    fee_charges.undo_payment(club.db, club.ctx, charge.id)

    fee_charges.waive_charge(club.db, club.ctx, charge.id, "Notlage")

    with refused() as error:
        fee_charges.waive_charge(club.db, club.ctx, charge.id, "Noch einmal")
    assert "erlassen" in str(error.value) and error.value.api_code == "already_done"
    with refused() as error:
        fee_charges.record_payment(club.db, club.ctx, [charge.id], paid_on=TODAY)
    assert "erlassen" in str(error.value)
    with refused():
        fee_charges.undo_payment(club.db, club.ctx, charge.id)
    with refused():
        fee_charges.set_to_collect(club.db, club.account_id, charge.id, True)
    assert charge.waive_reason == "Notlage"


def test_a_draft_leaves_a_waived_charge_out(plain_club: Club) -> None:
    """Waived between the preview and the closing: the old preview is refused, nothing is taken."""
    club = plain_club
    kind, clara, charge = owed(club)
    club.bank(clara)
    fee_charges.set_to_collect(club.db, club.account_id, charge.id, True)
    club.payer("Anna", kind)
    draft = club.draft(kind)
    seen = club.preview(draft)
    assert {each.payer.first_name for each in seen.positions} == {"Anna", "Clara"}

    fee_charges.waive_charge(club.db, club.ctx, charge.id, "Notlage")
    club.db.commit()

    with refused():
        club.close(draft, seen.fingerprint)
    club.db.rollback()
    club.close(draft)
    (debit,) = fee_runs.run_debits(club.db, draft)
    assert debit.payer_name == "Anna Beispiel" and debit.amount == Decimal("30.00")
    assert charge.status == FeeChargeStatus.WAIVED
    # Open again it waits until somebody asks for it
    fee_charges.undo_waiver(club.db, club.ctx, charge.id)
    assert club.preview(club.draft(kind)).positions == ()
    fee_charges.set_to_collect(club.db, club.account_id, charge.id, True)
    (position,) = club.preview(club.draft(kind)).positions
    assert position.payer.id == clara.id


def test_what_a_closed_run_collects_is_not_waived(
    plain_club: Club, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The debit is on its way to the bank; once it came back the charge can be waived."""
    club = plain_club
    kind = club.kind()
    club.payer("Anna", kind)
    run = club.closed(kind)
    (charge,) = charges(club)
    with refused() as error:
        fee_charges.waive_charge(club.db, club.ctx, charge.id, "Notlage")
    assert error.value.api_code == "already_done"

    monkeypatch.setattr(fee_charges, "today", lambda: date(2027, 4, 10))
    debit = club.db.scalars(select(RegisterFeeDebit)).one()
    fee_charges.return_debit(
        club.db, club.ctx, run, debit.id, ReturnedDebit(date(2027, 4, 6), collect_again=True)
    )
    fee_charges.waive_charge(club.db, club.ctx, charge.id, "Notlage")
    assert charge.waived_on == date(2027, 4, 10) and not charge.to_collect


def test_a_run_taken_back_keeps_what_was_waived(plain_club: Club) -> None:
    """The decision of the club stays, no new run charges the period again."""
    club = plain_club
    kind, clara, charge = owed(club)
    club.payer("Anna", kind)
    fee_charges.waive_charge(club.db, club.ctx, charge.id, "Notlage")

    assert charge.run_id is not None
    fee_runs.cancel_run(club.db, club.ctx, charge.run_id)

    assert [each.id for each in charges(club)] == [charge.id]
    assert charge.status == FeeChargeStatus.WAIVED
    (position,) = club.preview(club.draft(kind)).positions
    assert position.payer.id != clara.id


# ---- the data of the person ----------------------------------------------------------------


@pytest.mark.parametrize("way", ["delete", "erase"])
def test_the_reason_goes_with_the_person(plain_club: Club, way: str) -> None:
    """The charge stays a record of the club, the free text about the person does not."""
    club = plain_club
    kind = club.kind()
    lena, mother = club.person("Lena"), club.person("Maria")
    club.assign(lena, kind, payer_person_id=mother.id)
    club.closed(kind)
    (charge,) = charges(club)
    fee_charges.waive_charge(club.db, club.ctx, charge.id, "Lena ist krank")
    club.db.commit()
    if way == "delete":
        people.delete_person(club.db, club.ctx, lena, club.settings)
    else:
        # Long enough ago for the retention period
        club.status(lena, StatusMeaning.LEFT, date(2020, 1, 1))
        erasure.erase_person(club.db, club.ctx, lena, club.settings)
    club.db.commit()
    club.db.expire_all()
    kept = club.db.scalars(select(RegisterFeeCharge)).one()
    assert (kept.status, kept.waive_reason) == (FeeChargeStatus.WAIVED, "")
    assert kept.payer_person_id == mother.id


@pytest.mark.parametrize("way", ["delete", "erase"])
def test_a_reason_nobody_would_clear_is_not_kept(plain_club: Club, way: str) -> None:
    """With the payer and the person gone the waiver stands, the text about them is not stored."""
    club = plain_club
    kind = club.kind()
    lena, mother, otto = club.person("Lena"), club.person("Maria"), club.person("Otto")
    club.assign(lena, kind, payer_person_id=mother.id)
    club.assign(otto, kind, payer_person_id=mother.id)
    club.closed(kind)
    club.db.commit()
    lena_id, otto_id = lena.id, otto.id
    first, second = (next(c for c in charges(club) if c.person_id == p) for p in (lena_id, otto_id))
    for each in (lena, mother):
        if way == "delete":
            people.delete_person(club.db, club.ctx, each, club.settings)
        else:
            club.status(each, StatusMeaning.LEFT, date(2020, 1, 1))
            erasure.erase_person(club.db, club.ctx, each, club.settings)
    club.db.commit()
    club.db.expire_all()

    gone = fee_charges.waive_charge(club.db, club.ctx, first.id, "Lena ist krank")
    known = fee_charges.waive_charge(club.db, club.ctx, second.id, "Otto ist krank")

    assert (gone.status, gone.waive_reason) == (FeeChargeStatus.WAIVED, "")
    # Goes with Otto (``clear_waive_reasons``)
    assert known.waive_reason == "Otto ist krank"


def test_the_reason_is_told_to_who_pays(plain_club: Club) -> None:
    """The one a fee is paid for reads that it was waived, the reason only the payer."""
    club = plain_club
    kind = club.kind()
    lena, mother = club.person("Lena"), club.person("Maria")
    club.assign(lena, kind, payer_person_id=mother.id)
    club.closed(kind)
    (charge,) = charges(club)
    fee_charges.waive_charge(club.db, club.ctx, charge.id, "Notlage")
    club.db.commit()
    told = {}
    for each in (lena, mother):
        person, found = disclosure.collect(
            club.db, club.group, each.id, lambda right: right == FEES
        )
        (row,) = disclosure.as_json(person, found)["sections"]["fee_charges"]
        assert row["waived_on"] == TODAY.isoformat()
        told[each.first_name] = "Notlage" in str(row)
    assert told == {"Lena": False, "Maria": True}

    tables = {table.name: table for table in register_tables(club.db, club.group).tables}
    (exported,) = tables["register_fee_charges"].rows
    assert (exported["status"], exported["waived_on"]) == ("waived", TODAY)
    assert exported["waive_reason"] == "Notlage"


# ---- API and pages -------------------------------------------------------------------------


def test_the_api_waives_and_opens_again(env: Env, club: Club) -> None:
    """The answers, the filter, the account of the person and the refusals."""
    _kind, clara, charge = owed(club)
    path = f"{CHARGES}/{charge.id}/waiver"
    assert code(env, "POST", path, 422, json={"reason": "  "}) == "invalid"
    assert code(env, "POST", path, 422, json={}) == "invalid"

    answer = send(env, "POST", path, 201, json={"reason": "Notlage"})

    assert (answer["status"], answer["waived_on"], answer["waive_reason"]) == (
        "waived",
        TODAY.isoformat(),
        "Notlage",
    )
    assert code(env, "POST", path, 409, json={"reason": "Notlage"}) == "already_done"
    assert send(env, "GET", f"{CHARGES}?status=open")["total"] == 0
    listed = send(env, "GET", f"{CHARGES}?status=waived")
    assert (listed["total"], listed["amount"]) == (1, "30.00")
    (year,) = send(env, "GET", f"{BASE}/people/{clara.id}/fee-account")
    assert (year["open"], year["paid"], year["waived"]) == ("0.00", "0.00", "30.00")

    send(env, "DELETE", path, 204)

    assert code(env, "DELETE", path, 409) == "conflict"
    (item,) = send(env, "GET", f"{CHARGES}?status=open")["items"]
    assert (item["waived_on"], item["waive_reason"], item["to_collect"]) == (None, None, False)
    unknown = f"{CHARGES}/{uuid.uuid4()}/waiver"
    assert code(env, "POST", unknown, 404, json={"reason": "Notlage"}) == "not_found"
    assert code(env, "DELETE", unknown, 404) == "not_found"


def test_the_pages_waive_and_open_again(env: Env, club: Club) -> None:
    """The list has the dialog, the filter and the badge, the sheet the sum of the year."""
    _kind, clara, charge = owed(club)
    log_in(env.client, env.db.get_one(User, env.membership.user_id), club.settings)

    def page(path: str) -> str:
        """Opens a page.

        :param path: URL.
        :return: Its HTML.
        """
        answer = env.client.get(path)
        assert answer.status_code == 200, answer.text
        return answer.text

    def post(way: str, **form: str) -> str:
        """Sends a form of the charge.

        :param way: Last part of the path.
        :param form: The fields.
        :return: HTML of the page after it.
        """
        answer = env.client.post(f"{PAGE}/{charge.id}/{way}", data=form, follow_redirects=False)
        assert answer.status_code == 303 and answer.headers["location"].startswith(PAGE)
        env.db.expire_all()
        return page(answer.headers["location"])

    listed = page(PAGE)
    assert f"{PAGE}/{charge.id}/waive" in listed and 'id="charge-waive"' in listed
    assert "Bitte einen Grund eintragen." in post("waive", reason=" ")
    assert charge.status == FeeChargeStatus.OPEN

    assert "Beitrag erlassen." in post("waive", reason="Notlage <b>")

    assert charge.status == FeeChargeStatus.WAIVED
    waived = page(f"{PAGE}?tab=waived")
    assert "erlassen am 01.03.2027" in waived and "Grund: Notlage &lt;b&gt;" in waived
    assert f"{PAGE}/{charge.id}/unwaive" in waived and 'id="payment-new"' not in waived
    assert "Clara Beispiel" in page(f"{PAGE}?tab=all")
    assert "Clara Beispiel" not in page(f"{PAGE}?tab=paid")
    sheet = page(f"/g/beispiel/register/people/{clara.id}")
    assert "erlassen 30,00" in sheet and "erlassen am 01.03.2027" in sheet

    assert "Der Beitrag ist wieder offen." in post("unwaive")
    assert charge.status == FeeChargeStatus.OPEN and charge.waive_reason == ""
    post("unwaive")
    assert charge.status == FeeChargeStatus.OPEN
