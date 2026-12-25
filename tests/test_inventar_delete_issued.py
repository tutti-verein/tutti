# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests that an issued item is not deleted (#1073): service, page, JSON route and the race.

The open loan says who has the item, and it goes with the item. Retiring refuses the same case;
both also see the loans of a partner group and the parts of a stock that are out. Issuing and
deleting at the same time runs on two real connections. Groups are invented (Beispielstadt).
"""

import threading
import time
import uuid
from collections.abc import Iterator
from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, func, select, text
from sqlalchemy.orm import Session, sessionmaker

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, forget_usage, make_group, make_inventory_item, make_user
from tests.helpers import log_in
from tutti.access import load_group_context
from tutti.clock import today
from tutti.config import Settings
from tutti.loans.service import LoanError, issue_loan, record_loan
from tutti.models import Group, InventoryItem, Loan, Role, ShareLevel, User
from tutti.modules.inventar.loans import LOAN_KIND
from tutti.modules.inventar.service import (
    ITEM_LOAN_KIND,
    InventoryConflict,
    delete_item,
    retire_item,
)
from tutti.modules.inventar.sharing import set_grant

LIST = "/g/stadt/inventory/instruments"
API = "/api/v1/g/stadt/inventory/items"
BLOCKED = 'disabled aria-describedby="retire-blocked-hint"'
MESSAGE = "Der Gegenstand ist ausgegeben. Nimm ihn vor dem Löschen zurück."


@pytest.fixture
def group(db_session: Session) -> Group:
    """The primary group of the items, with the module Inventar switched on.

    :param db_session: Database session of the test.
    :return: The group ``stadt``.
    """
    created = make_group(db_session, "stadt", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


@pytest.fixture
def keeper(db_session: Session, group: Group) -> User:
    """A member with every right of the group.

    :param db_session: Database session of the test.
    :param group: The primary group.
    :return: The user.
    """
    user = make_user(db_session, "Iris")
    add_member(db_session, group, user, Role.EDITOR)
    return user


def lend(
    db: Session, group: Group, item: InventoryItem, returned_on: date | None = None, units: int = 1
) -> uuid.UUID:
    """Stores a loan of an item.

    :param db: Database session, committed at the end.
    :param group: The issuing group.
    :param item: The item.
    :param returned_on: Day of the return, ``None`` keeps the loan open.
    :param units: Units of a stock.
    :return: Id of the loan.
    """
    loan = record_loan(
        db,
        group_id=group.id,
        kind=ITEM_LOAN_KIND,
        object_id=item.id,
        recipient="Frieda Muster",
        membership_id=None,
        issued_on=date(2026, 1, 1),
        returned_on=returned_on,
        quantity=units,
        stock=item.quantity != 1,
    )
    db.commit()
    return loan.id


def test_page_and_api_refuse_to_delete_an_issued_item(
    app: FastAPI,
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
) -> None:
    """The item and its loan stay, the page locks both buttons, the API answers 409."""
    item = make_inventory_item(db_session, group, "Tuba")
    item_id, loan_id = item.id, lend(db_session, group, item)
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    token = idp.token(sub=keeper.oidc_subject, email=keeper.email, name=keeper.display_name)
    log_in(client, keeper, settings)

    page = client.get(f"{LIST}/{item_id}").text
    web = client.post(f"{LIST}/{item_id}/delete", follow_redirects=False)
    api = client.delete(f"{API}/{item_id}", headers=bearer(token))

    assert page.count(BLOCKED) == 2 and f'action="{LIST}/{item_id}/delete"' not in page
    assert web.status_code == 400 and MESSAGE in web.text
    assert (api.status_code, api.json()["detail"]["message"]) == (409, MESSAGE)
    db_session.expire_all()
    assert db_session.get(InventoryItem, item_id) is not None
    assert db_session.get_one(Loan, loan_id).recipient_name == "Frieda Muster"


def test_an_item_that_is_back_can_be_deleted(db_session: Session, group: Group) -> None:
    """Returned loans go with the item as before."""
    item = make_inventory_item(db_session, group, "Tuba")
    loan_id = lend(db_session, group, item, returned_on=date(2026, 2, 1))

    delete_item(db_session, item)
    db_session.expire_all()

    assert db_session.get(Loan, loan_id) is None


def test_the_loan_of_a_partner_group_blocks_too(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """The owner cannot take the partner's loan away, the page asks to have it returned first."""
    youth = make_group(db_session, "jugend", "Jugendkapelle Beispielstadt", account=group.account)
    youth.enabled_modules = [*youth.enabled_modules, "inventar"]
    set_grant(db_session, group, youth.id, ShareLevel.ISSUE)
    item = make_inventory_item(db_session, group, "Tuba")
    lend(db_session, youth, item)
    log_in(client, keeper, settings)

    with pytest.raises(InventoryConflict, match="vor dem Löschen"):
        delete_item(db_session, item)
    page = client.get(f"{LIST}/{item.id}").text

    assert BLOCKED in page and "Erst zurückgeben lassen" in page


def test_a_stock_with_units_out_is_neither_deleted_nor_retired(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """One unit out is enough; the page of a stock offers neither the dialog nor deleting."""
    item = make_inventory_item(db_session, group, "Notenständer")
    item.quantity = 5
    db_session.flush()
    lend(db_session, group, item, units=2)
    log_in(client, keeper, settings)

    with pytest.raises(InventoryConflict, match="vor dem Löschen"):
        delete_item(db_session, item)
    with pytest.raises(InventoryConflict, match="vor dem Aussondern"):
        retire_item(db_session, item, today(), None)
    page = client.get(f"{LIST}/{item.id}").text

    assert page.count(BLOCKED) == 2 and "retire-modal" not in page


@pytest.fixture
def committed(migrated_engine: Engine) -> Iterator[sessionmaker]:
    """Gives sessions that really commit, and removes what the test left behind.

    :param migrated_engine: Engine of the test database.
    :return: Factory of the sessions.
    """
    factory = sessionmaker(migrated_engine, expire_on_commit=False)
    yield factory
    with factory() as db:
        group = db.scalar(select(Group).where(Group.slug == "gleichzeitig"))
        if group is not None:
            db.execute(delete(Loan).where(Loan.group_id == group.id))
            for item in db.scalars(select(InventoryItem).where(InventoryItem.group_id == group.id)):
                db.delete(item)
            db.commit()
            db.delete(group)
            db.commit()
            db.execute(delete(User).where(User.display_name == "Iris Wettlauf"))
            forget_usage(db)


@pytest.mark.parametrize("change", ["delete", "retire"])
def test_an_issue_that_waited_finds_the_item_gone(committed: sessionmaker, change: str) -> None:
    """Issuing while the item is being deleted or retired leaves no loan of a gone item."""
    with committed() as db:
        group = make_group(db, "gleichzeitig")
        group.enabled_modules = [*group.enabled_modules, "inventar"]
        user = make_user(db, "Iris Wettlauf")
        add_member(db, group, user, Role.EDITOR)
        item_id = make_inventory_item(db, group, "Tuba").id
        db.commit()
        user_id = user.id
    refused: list[str] = []

    def issue() -> None:
        """Issues the item, which is still there when this request reads it first."""
        with committed() as db:
            ctx = load_group_context("gleichzeitig", db.get_one(User, user_id), db)
            db.get_one(InventoryItem, item_id)
            try:
                issue_loan(db, ctx, LOAN_KIND, item_id, recipient="Frieda Muster")
                db.commit()
            except LoanError as error:
                refused.append(str(error))

    with committed() as db:
        item = db.get_one(InventoryItem, item_id)
        if change == "delete":
            delete_item(db, item)
        else:
            retire_item(db, item, today(), None)
        pid = db.scalar(text("SELECT pg_backend_pid()"))
        thread = threading.Thread(target=issue)
        thread.start()
        wait_until_blocked(committed, pid, thread)
        db.commit()
    thread.join(timeout=30)

    with committed() as db:
        assert len(refused) == 1
        assert db.scalar(select(func.count(Loan.id)).where(Loan.object_id == item_id)) == 0


def wait_until_blocked(committed: sessionmaker, pid: int, thread: threading.Thread) -> None:
    """Waits until another connection waits for a lock of this one.

    :param committed: Factory for a session that watches.
    :param pid: Backend that holds the lock.
    :param thread: The thread that has to wait; it ending early fails the test.
    """
    waiting = text("SELECT count(*) FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid))")
    with committed() as watcher:
        for _attempt in range(200):
            if watcher.scalar(waiting, {"pid": pid}):
                return
            assert thread.is_alive()
            watcher.rollback()
            time.sleep(0.05)
    raise AssertionError("the other connection never waited")
