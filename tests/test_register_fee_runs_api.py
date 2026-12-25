# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the API of fee runs and charges (#720).

Covers ``/api/v1/g/{slug}/register/fee-runs``, ``…/fee-charges``, ``…/people/{id}/fee-account``
and the account of the club in ``…/fee-settings``: the way from the draft to the file and back,
the rights, foreign clubs, the codes of the refusals and that no answer but the file has an IBAN.
What the services work out is tested in ``test_register_fee_runs.py`` and
``test_register_fee_charges.py``. People and clubs are invented.
"""

# ruff: noqa: F811
import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select

from tests.fee_run_helpers import CLUB_IBAN, CREDITOR, IBAN, Club, stop_clock
from tests.test_register_fees import bank_key  # noqa: F401
from tests.test_register_people_api import Env, env  # noqa: F401
from tutti.access import GroupContext
from tutti.config import Settings
from tutti.groups.roles import BOARD_KEY
from tutti.models import FeeRhythm, RegisterFeeCharge, RegisterFeeRun, RegisterPerson
from tutti.modules.mitglieder.access import FEES, READ, SETUP

BASE = "/api/v1/g/beispiel/register"
RUNS = f"{BASE}/fee-runs"
CHARGES = f"{BASE}/fee-charges"
DRAFT = {"title": "Beiträge 2027", "ends_on": "2027-03-31", "collect_on": "2027-04-01"}


@pytest.fixture
def club(env: Env, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Club:
    """Gives the group of the API tests what direct debits need.

    :param env: The test world.
    :param settings: Settings of the app.
    :param monkeypatch: Patches the clock.
    :return: Shortcuts to store fees and bank data.
    """
    stop_clock(monkeypatch)
    env.give(BOARD_KEY)
    account = {"creditor_id": CREDITOR, "iban": CLUB_IBAN, "account_holder": "Stadtkapelle"}
    answer = env.client.patch(f"{BASE}/fee-settings", json=account, headers=env.headers)
    assert answer.status_code == 200, answer.text
    ctx = GroupContext(
        env.group, env.membership.user, env.membership, frozenset({READ, FEES, SETUP})
    )
    return Club(env.db, settings, env.group, ctx)


def send(env: Env, method: str, path: str, status: int = 200, **more: Any) -> Any:
    """Sends a request and checks the status.

    :param env: The test world.
    :param method: HTTP method.
    :param path: URL.
    :param status: Expected status.
    :param more: Further arguments of the client.
    :return: The JSON of the answer, the text when it has none.
    """
    answer = env.client.request(method, path, headers=env.headers, **more)
    assert answer.status_code == status, answer.text
    is_json = answer.headers.get("content-type", "").startswith("application/json")
    return answer.json() if is_json else answer.text


def code(env: Env, method: str, path: str, status: int, **more: Any) -> str:
    """Sends a request that is refused.

    :param env: The test world.
    :param method: HTTP method.
    :param path: URL.
    :param status: Expected status.
    :param more: Further arguments of the client.
    :return: The code of the refusal.
    """
    return send(env, method, path, status, **more)["detail"]["code"]


def test_the_account_of_the_club_is_only_masked(env: Env, club: Club) -> None:
    """The settings say that there is an account; removing it works, a wrong IBAN does not."""
    shown = send(env, "GET", f"{BASE}/fee-settings")
    assert shown["creditor_id"] == CREDITOR and shown["account_holder"] == "Stadtkapelle"
    assert shown["has_iban"] and shown["iban_hint"] == "DE•• •••• 2051"
    assert CLUB_IBAN not in str(shown)
    path = f"{BASE}/fee-settings"
    send(env, "PATCH", path, 422, json={"iban": "DE02120300000000202052"})
    # Another field alone leaves the account
    assert send(env, "PATCH", path, json={"account_holder": ""})["has_iban"]
    removed = send(env, "PATCH", path, json={"iban": None})
    assert not removed["has_iban"] and removed["iban_hint"] is None
    assert removed["creditor_id"] == CREDITOR and removed["account_holder"] is None


def test_from_the_draft_to_the_file(env: Env, club: Club) -> None:
    """The whole way, and nothing changes once the run is closed."""
    kind = club.kind()
    anna, bernd = club.payer("Anna", kind), club.payer("Bernd", kind)
    club.assign(club.person("Clara"), kind)
    club.db.commit()

    run = send(env, "POST", RUNS, 201, json=DRAFT | {"fee_kind_ids": [str(kind.id)]})
    path = f"{RUNS}/{run['id']}"
    assert run["status"] == "draft" and run["starts_on"] == "2027-01-01"
    assert run["charge_count"] is None and run["reference"] is None and not run["has_file"]
    assert send(env, "PATCH", path, json={"title": "Jahresbeiträge"})["title"] == "Jahresbeiträge"
    assert send(env, "GET", path)["fee_kind_ids"] == [str(kind.id)]

    preview = send(env, "GET", f"{path}/preview")
    assert preview["blockers"] == [] and preview["skipped"] == []
    assert preview["debits"] == {"count": 2, "amount": "60.00"}
    assert preview["others"] == {"count": 1, "amount": "30.00"}
    first = next(each for each in preview["positions"] if each["payer_name"] == "Anna Beispiel")
    assert first["debited"] and first["sequence"] == "first" and first["problems"] == []
    item = first["items"][0]
    assert (item["starts_on"], item["ends_on"]) == ("2027-01-01", "2027-12-31")

    send(env, "PUT", f"{path}/exclusions/{bernd.id}", 204)
    # What the member saw is no longer what would be closed
    stale = {"fingerprint": preview["fingerprint"]}
    assert code(env, "POST", f"{path}/close", 409, json=stale) == "version_conflict"
    preview = send(env, "GET", f"{path}/preview")
    assert preview["debits"]["count"] == 1
    seen = {"fingerprint": preview["fingerprint"]}

    assert code(env, "GET", f"{path}/file", 409) == "nothing_to_download"
    closed = send(env, "POST", f"{path}/close", json=seen)
    assert closed["status"] == "closed" and closed["has_file"] and closed["reference"]
    assert (closed["charge_count"], closed["charge_total"]) == (2, "60.00")
    assert (closed["debit_count"], closed["debit_total"]) == (1, "30.00")
    assert code(env, "POST", f"{path}/close", 409, json=seen) == "closed"
    assert code(env, "PATCH", path, 409, json={"title": "Neu"}) == "closed"
    assert code(env, "DELETE", path, 409) == "closed"
    assert code(env, "PUT", f"{path}/exclusions/{anna.id}", 409) == "closed"
    assert code(env, "GET", f"{path}/preview", 409) == "closed"

    file = env.client.get(f"{path}/file", headers=env.headers)
    assert file.headers["cache-control"] == "no-store"
    assert file.headers["content-type"].startswith("application/xml")
    assert closed["reference"] in file.headers["content-disposition"]
    assert IBAN.encode() in file.content
    assert env.client.get(f"{path}/file", headers=env.headers).content == file.content

    debits = send(env, "GET", f"{path}/debits")
    assert [(each["payer_name"], each["amount"]) for each in debits] == [("Anna Beispiel", "30.00")]
    assert "iban" not in str(debits).lower() and IBAN not in str(debits)
    page = send(env, "GET", RUNS)
    assert page["total"] == 1 and page["items"][0]["id"] == run["id"]


def test_a_draft_goes_and_a_closed_run_is_taken_back(env: Env, club: Club) -> None:
    """Deleting is for drafts; a file the bank refused is taken back and the months are free."""
    kind = club.kind()
    club.payer("Anna", kind)
    draft, run = club.draft(kind), club.closed(kind)
    club.db.commit()
    send(env, "DELETE", f"{RUNS}/{draft.id}", 204)
    send(env, "GET", f"{RUNS}/{draft.id}", 404)
    cancelled = send(env, "POST", f"{RUNS}/{run.id}/cancel")
    assert cancelled["status"] == "cancelled" and not cancelled["has_file"]
    send(env, "POST", f"{RUNS}/{run.id}/cancel", 409)
    assert send(env, "GET", CHARGES)["total"] == 0


def test_what_could_collect_twice_is_confirmed(
    env: Env, club: Club, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another creditor and taking a run back after its day need a word of the treasurer."""
    kind = club.kind("Monatsbeitrag", "5.00", rhythm=FeeRhythm.MONTHLY)
    club.payer("Anna", kind)
    club.closed(kind, due_to=date(2027, 1, 31), collect_on=date(2027, 3, 3))
    club.db.commit()
    draft = club.draft(kind, collect_on=date(2027, 3, 31))
    club.db.commit()
    path = f"{RUNS}/{draft.id}"
    assert send(env, "GET", f"{path}/preview")["warnings"] == []
    send(env, "PATCH", f"{BASE}/fee-settings", json={"creditor_id": "DE98ZZZ01234567890"})
    preview = send(env, "GET", f"{path}/preview")
    assert preview["warnings"] == ["creditor_id_changed"] and preview["blockers"] == []
    body = {"fingerprint": preview["fingerprint"]}
    assert code(env, "POST", f"{path}/close", 409, json=body) == "creditor_id_changed"
    send(env, "POST", f"{path}/close", json=body | {"confirm_creditor_id": True})

    stop_clock(monkeypatch, date(2027, 3, 31))
    for more in ({}, {"json": {}}, {"json": {"confirm_not_collected": False}}):
        assert code(env, "POST", f"{path}/cancel", 409, **more) == "collection_due"
    back = send(env, "POST", f"{path}/cancel", json={"confirm_not_collected": True})
    assert back["status"] == "cancelled"


def test_the_preview_names_who_pays_for_the_family_already(env: Env, club: Club) -> None:
    """The one who should pay and the one who does, so the treasurer knows what to put right."""
    kind = club.kind("Familie", "50.00", family=True)
    anna, bernd = club.person("Anna"), club.person("Bernd")
    club.assign(anna, kind, payer_person_id=bernd.id)
    club.assign(bernd, kind, payer_person_id=anna.id)
    draft = club.draft(kind)
    club.db.commit()
    preview = send(env, "GET", f"{RUNS}/{draft.id}/preview")
    (position,), (fee,) = preview["positions"], preview["skipped"]
    assert position["payer_name"] == fee["charged_to"] == fee["person_name"] == "Anna Beispiel"
    assert (fee["reason"], fee["payer_name"]) == ("other_family", "Bernd Beispiel")


def test_charges_are_paid_opened_and_collected(env: Env, club: Club) -> None:
    """List with its sum, payment by hand, undoing it and the wish to collect."""
    kind = club.kind()
    anna, bernd = club.person("Anna"), club.payer("Bernd", kind)
    club.assign(anna, kind)
    run = club.closed(kind)
    club.db.commit()
    page = send(env, "GET", CHARGES, params={"status": "open"})
    assert page["total"] == 1 and page["amount"] == "30.00"
    (charge,) = page["items"]
    assert charge["payer_name"] == "Anna Beispiel" and charge["fee_run_id"] == str(run.id)
    assert (charge["starts_on"], charge["ends_on"]) == ("2027-01-01", "2027-12-31")
    assert send(env, "GET", CHARGES, params={"q": bernd.member_number})["total"] == 1
    assert send(env, "GET", CHARGES, params={"fee_run_id": str(run.id)})["total"] == 2

    path = f"{CHARGES}/{charge['id']}"
    body = {"fee_charge_ids": [charge["id"]], "method": "cash"}
    send(env, "POST", f"{CHARGES}/payments", 422, json=body)
    send(env, "POST", f"{CHARGES}/payments", 422, json=body | {"paid_on": "2027-03-02"})
    (paid,) = send(env, "POST", f"{CHARGES}/payments", 201, json=body | {"paid_on": "2027-02-26"})
    assert (paid["status"], paid["paid_via"], paid["paid_on"]) == ("paid", "cash", "2027-02-26")
    again = body | {"paid_on": "2027-02-26"}
    assert code(env, "POST", f"{CHARGES}/payments", 409, json=again) == "already_done"
    years = send(env, "GET", f"{BASE}/people/{anna.id}/fee-account")
    assert [(each["year"], each["paid"], each["open"]) for each in years] == [
        (2027, "30.00", "0.00")
    ]
    send(env, "DELETE", f"{path}/payment", 204)
    send(env, "DELETE", f"{path}/payment", 409)

    # Anna pays by transfer so far
    send(env, "PATCH", path, 409, json={"to_collect": True})
    club.bank(anna)
    club.db.commit()
    assert send(env, "PATCH", path, json={"to_collect": True})["to_collect"]
    assert send(env, "GET", f"{CHARGES}/bank-matches") == []


def test_a_debit_comes_back(env: Env, club: Club) -> None:
    """The charge is open again and the payer owes the fee of the bank."""
    kind = club.kind()
    club.payer("Anna", kind)
    run = club.closed(kind, due_to=date(2027, 2, 1), collect_on=date(2027, 3, 3))
    club.db.commit()
    (debit,) = send(env, "GET", f"{RUNS}/{run.id}/debits")
    path = f"{RUNS}/{run.id}/debits/{debit['id']}/return"
    body = {
        "returned_on": "2027-03-01",
        "reason": "Konto geschlossen",
        "fee": "3.50",
        "charge_fee": True,
        "collect_again": True,
    }
    early = body | {"returned_on": "2027-02-28"}
    refusal = send(env, "POST", path, 422, json=early)
    assert refusal["detail"]["errors"][0]["field"] == "returned_on"
    assert code(env, "POST", path, 409, json=body) == "collection_ahead"
    body["confirm_refused"] = True
    back = send(env, "POST", path, json=body)
    assert back["returned_on"] == "2027-03-01" and back["return_fee"] == "3.50"
    assert code(env, "POST", path, 409, json=body) == "already_done"
    page = send(env, "GET", CHARGES, params={"status": "open"})
    assert page["amount"] == "33.50" and {each["to_collect"] for each in page["items"]} == {True}


def test_only_the_fees_right_opens_it(env: Env, club: Club) -> None:
    """Keepers of the card index and members without a role see nothing of it."""
    kind = club.kind()
    anna = club.payer("Anna", kind)
    run = club.closed(kind)
    club.db.commit()
    charge = club.db.scalars(select(RegisterFeeCharge)).one()
    paths = (
        RUNS,
        f"{RUNS}/{run.id}",
        f"{RUNS}/{run.id}/debits",
        f"{RUNS}/{run.id}/file",
        CHARGES,
        f"{CHARGES}/bank-matches",
        f"{BASE}/people/{anna.id}/fee-account",
    )
    # Who keeps the card index has no right to the fees
    for role in ("mitglieder", None):
        env.give(role)
        for path in paths:
            send(env, "GET", path, 403)
        send(env, "PATCH", f"{CHARGES}/{charge.id}", 403, json={"to_collect": False})
        send(env, "POST", f"{RUNS}/{run.id}/cancel", 403)


def test_another_club_answers_404(env: Env, club: Club) -> None:
    """Runs, charges, kinds and people of a foreign club do not exist."""
    kind = club.kind()
    anna = club.payer("Anna", kind)
    foreign = RegisterPerson(
        account_id=env.foreign.account_id, member_number="1", first_name="X", last_name="Y"
    )
    run = RegisterFeeRun(
        account_id=env.foreign.account_id,
        group_id=env.foreign.id,
        title="Fremd",
        due_from=date(2027, 1, 1),
        due_to=date(2027, 3, 31),
        collect_on=date(2027, 4, 1),
    )
    charge = RegisterFeeCharge(
        account_id=env.foreign.account_id,
        title="Fremd",
        due_on=date(2027, 2, 1),
        amount=Decimal("5.00"),
        payer_name="X Y",
        payer_number="1",
        person_name="X Y",
        person_number="1",
    )
    env.db.add_all([foreign, run, charge])
    env.db.commit()
    own = club.draft(kind)
    club.db.commit()
    unknown = uuid.uuid4()
    for wanted in (run.id, unknown):
        path = f"{RUNS}/{wanted}"
        for part in ("", "/preview", "/debits", "/file"):
            send(env, "GET", path + part, 404)
        send(env, "PATCH", path, 404, json={"title": "Meins"})
        send(env, "DELETE", path, 404)
        send(env, "POST", f"{path}/close", 404, json={"fingerprint": "x"})
        send(env, "POST", f"{path}/cancel", 404)
        send(env, "PUT", f"{path}/exclusions/{anna.id}", 404)
    send(env, "PUT", f"{RUNS}/{own.id}/exclusions/{foreign.id}", 404)
    send(env, "GET", f"{BASE}/people/{foreign.id}/fee-account", 404)
    send(env, "PATCH", f"{CHARGES}/{charge.id}", 404, json={"to_collect": False})
    send(env, "DELETE", f"{CHARGES}/{charge.id}/payment", 404)
    paid = {"fee_charge_ids": [str(charge.id)], "paid_on": "2027-02-26"}
    send(env, "POST", f"{CHARGES}/payments", 404, json=paid)
    send(env, "POST", RUNS, 404, json=DRAFT | {"fee_kind_ids": [str(unknown)]})
    assert send(env, "GET", CHARGES)["total"] == 0
    assert [each["id"] for each in send(env, "GET", RUNS)["items"]] == [str(own.id)]
