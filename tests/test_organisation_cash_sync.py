# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the cash registers in the offline sync of the planning (#706).

Who may see a register keeps it on the phone and loses it again with the job; counts and expenses
captured without a network are recorded once, however often the app sends them.
"""

import uuid

import pytest
from fastapi.testclient import TestClient

from tests.api_helpers import FakeIdp
from tests.cash_helpers import EVENING, Festival, member_with
from tests.test_organisation_cash_api import Caller, fest, idp  # noqa: F401
from tutti.filestore import file_store
from tutti.models import CashCountKind, Membership
from tutti.modules.organisation import cash, shifts
from tutti.modules.organisation.access import OWN, READ
from tutti.modules.organisation.service import Person, delete_project

CHANGES = "/sync?limit=1000"


@pytest.fixture
def reader(fest: Festival) -> Membership:  # noqa: F811
    """Adds a member who reads the planning and has own tasks, but sets up no registers.

    :param fest: The festival.
    :return: The membership.
    """
    return member_with(fest.db, fest.group, "Lena Leserin", READ, OWN)


def changes(caller: Caller, cursor: str = "") -> tuple[list[dict], set[str], str]:
    """Asks for the registers that changed.

    :param caller: The member.
    :param cursor: Cursor of the previous answer, empty for a full sync.
    :return: Registers, ids of deleted ones and the next cursor.
    """
    page = caller("GET", CHANGES + (f"&since={cursor}" if cursor else ""))
    assert page["has_more"] is False
    gone = {row["id"] for row in page["deleted"] if row["kind"] == "cash_register"}
    return page["cash_registers"], gone, page["cursor"]


def test_a_register_travels_to_who_may_see_it(
    client: TestClient,
    idp: FakeIdp,  # noqa: F811
    fest: Festival,  # noqa: F811
    reader: Membership,
) -> None:
    """The manager gets all, a reader only the own one, somebody without the right to read none."""
    own = fest.register("Kasse Eintritt", people=(reader,))
    fest.register("Kasse Essen")
    manager, lena = Caller(client, idp, fest.manager), Caller(client, idp, reader)
    assert {row["name"] for row in changes(manager)[0]} == {"Kasse Eintritt", "Kasse Essen"}
    found, _gone, _cursor = changes(lena)
    assert found == [lena("GET", f"/cash-registers/{own.id}")]
    Caller(client, idp, fest.counter)("GET", CHANGES, 403)


def test_every_change_of_a_register_brings_it_again(
    client: TestClient,
    idp: FakeIdp,  # noqa: F811
    fest: Festival,  # noqa: F811
) -> None:
    """Counts, a confirmation, which leaves the version alone, and deleting it."""
    register = fest.register()
    manager = Caller(client, idp, fest.manager)
    _found, _gone, cursor = changes(manager)
    fest.count(register)
    (found,), _gone, cursor = changes(manager, cursor)
    assert (found["income"], len(found["counts"])) == ("500.00", 1)
    fest.confirm(register, fest.counter)
    (found,), _gone, cursor = changes(manager, cursor)
    assert [each["name"] for each in found["confirmations"]] == ["Zacharias Zähler"]
    assert changes(manager, cursor)[:2] == ([], set())
    register_id = str(register.id)
    delete_project(fest.db, fest.project, file_store(fest.settings), with_cash=True)
    fest.db.commit()
    assert changes(manager, cursor)[:2] == ([], {register_id})


def test_a_register_loses_a_deleted_area(
    client: TestClient,
    idp: FakeIdp,  # noqa: F811
    fest: Festival,  # noqa: F811
) -> None:
    """The database empties the area, the app hears of it and can go on changing the register."""
    area = shifts.create_area(fest.db, fest.group, fest.project, shifts.AreaValues("Zelt"))
    register = fest.register(area_id=area.id)
    fest.db.commit()
    manager = Caller(client, idp, fest.manager)
    (found,), _gone, cursor = changes(manager)
    assert (found["area_id"], found["area_name"]) == (str(area.id), "Zelt")
    shifts.delete_area(fest.db, area)
    fest.db.commit()
    fest.db.expire_all()
    (found,), _gone, _cursor = changes(manager, cursor)
    assert (found["id"], found["area_id"]) == (str(register.id), None)


def test_who_is_taken_off_a_register_loses_it(
    client: TestClient,
    idp: FakeIdp,  # noqa: F811
    fest: Festival,  # noqa: F811
    reader: Membership,
) -> None:
    """The register leaves the phone and comes back with the next count of the member."""
    register = fest.register(people=(reader,))
    lena = Caller(client, idp, reader)
    (found,), _gone, cursor = changes(lena)
    assert found["name"] == "Kasse Essen"
    values = cash.RegisterValues("Kasse Essen", people=[Person(fest.counter.id)])
    cash.update_register(fest.db, fest.group, register, values)
    fest.db.commit()
    found, gone, cursor = changes(lena, cursor)
    assert (found, gone) == ([], {str(register.id)})
    fest.count(register, CashCountKind.SKIM, people=[Person(reader.id)])
    (found,), gone, _cursor = changes(lena, cursor)
    assert found["id"] == str(register.id) and not gone


def test_what_was_captured_offline_is_recorded_once(
    client: TestClient,
    idp: FakeIdp,  # noqa: F811
    fest: Festival,  # noqa: F811
) -> None:
    """Sent again it answers 200 and changes nothing, also after the register was closed."""
    register = fest.register()
    path = f"/cash-registers/{register.id}"
    counter, manager = Caller(client, idp, fest.counter), Caller(client, idp, fest.manager)
    count = {
        "client_id": str(uuid.uuid4()),
        "kind": "final",
        "pieces": {"5000": 2},
        "counted_at": EVENING.isoformat(),
        "people": [{"membership_id": str(fest.counter.id)}],
    }
    expense = {"client_id": str(uuid.uuid4()), "text": "Eis", "amount": "12.50"}
    counter("POST", f"{path}/counts", 201, json=count)
    first = counter("POST", f"{path}/expenses", 201, json=expense)
    assert first["counts"][0]["client_id"] == count["client_id"]
    assert first["expenses"][0]["client_id"] == expense["client_id"]
    for part, body in (("counts", count), ("expenses", expense)):
        assert counter("POST", f"{path}/{part}", 200, json=body) == first
        refused = manager("POST", f"{path}/{part}", 409, json=body)
        assert refused["detail"]["code"] == "client_id_taken"

    fest.db.refresh(register)
    assert fest.confirm(register)
    closed = counter("POST", f"{path}/counts", 200, json=count)
    assert (closed["status"], len(closed["counts"])) == ("closed", 1)
    counter("POST", f"{path}/expenses", 409, json={"text": "Eis", "amount": "1"})
