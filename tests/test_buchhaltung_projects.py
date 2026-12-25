# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for groups and projects as cost centers (#693).

A new group gets a cost center by itself (``center_events.py``), a project through the switch on its
page, over the API of the organisation or not at all. The project may belong to another group than
the one that leads the books. Names are invented.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.accounting_helpers import Books, make_books
from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_project, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.models import Account, AccountingCostCenter, CostCenterKind, Group, Role
from tutti.modules import switch_modules
from tutti.modules.buchhaltung.cost_centers import project_center, project_code, track_project
from tutti.project_links.service import project_costs


@pytest.fixture
def books(db_session: Session, settings: Settings) -> Books:
    """Creates books.

    :param db_session: Database session.
    :param settings: Settings of the app.
    :return: The books.
    """
    return make_books(db_session, settings)


@pytest.fixture
def youth(books: Books) -> Group:
    """Creates a second group of the club that plans projects.

    :param books: The books, led by the other group.
    :return: The group.
    """
    group = make_group(books.db, "jugend", "Jugendkapelle Beispielstadt")
    switch_modules(books.db, group, ["organisation"])
    books.db.commit()
    return group


def center_of(db: Session, group: Group) -> list[AccountingCostCenter]:
    """Reads the cost centers of a group.

    :param db: Database session.
    :param group: The group.
    :return: The rows, the archived ones last.
    """
    db.expire_all()
    return list(
        db.scalars(
            select(AccountingCostCenter)
            .where(AccountingCostCenter.group_id == group.id)
            .order_by(AccountingCostCenter.archived)
        )
    )


def test_a_new_group_gets_a_cost_center_with_a_change_number(books: Books, youth: Group) -> None:
    """The app learns of it by its number, above all that were given out before."""
    [row] = center_of(books.db, youth)

    assert (row.name, row.kind) == ("Jugendkapelle Beispielstadt", CostCenterKind.GROUP)
    highest = books.db.scalar(
        select(Account.accounting_change_seq).where(Account.id == youth.account_id)
    )
    assert books.festival.change_seq < row.change_seq <= highest


def test_a_club_without_books_gets_none(db_session: Session) -> None:
    """Without the module nothing is added when a group is created."""
    make_group(db_session, "ohne")
    db_session.commit()

    assert db_session.scalars(select(AccountingCostCenter)).all() == []


def test_a_renamed_group_takes_its_cost_center_along(books: Books, youth: Group) -> None:
    """The name follows until somebody gives the cost center one of its own."""
    youth.name = "Jugendorchester Beispielstadt"
    books.db.commit()
    [row] = center_of(books.db, youth)
    assert row.name == "Jugendorchester Beispielstadt"

    # Also when nothing was read since the last commit
    books.db.expire_all()
    youth.name = "Jugendblasorchester"
    books.db.commit()
    [row] = center_of(books.db, youth)
    assert row.name == "Jugendblasorchester"

    row.name = "Nachwuchs"
    books.db.commit()
    youth.name = "Jugendband Beispielstadt"
    books.db.commit()
    assert center_of(books.db, youth)[0].name == "Nachwuchs"


def test_a_long_name_of_a_group_is_cut(books: Books, youth: Group) -> None:
    """The name of a group has no limit, that of a cost center does; it still follows."""
    youth.name = "Jugend " * 40
    books.db.commit()
    assert center_of(books.db, youth)[0].name == ("Jugend " * 40)[:200]
    youth.name = "Jugendkapelle"
    books.db.commit()
    assert center_of(books.db, youth)[0].name == "Jugendkapelle"


def test_books_that_are_switched_off_offer_no_cost_center(books: Books, youth: Group) -> None:
    """The group stays the leading one while the module is off, its projects get no switch."""
    assert project_costs(books.db, youth) is not None
    switch_modules(books.db, books.group, [])
    books.db.commit()
    assert project_costs(books.db, youth) is None


def test_a_moved_group_leaves_an_archived_cost_center(books: Books, youth: Group) -> None:
    """The old club keeps it for its entries; back again it is used again."""
    home = youth.account_id
    project = make_project(books.db, youth, "Sommerkonzert")
    track_project(books.db, project, True)
    center_id = project_center(books.db, project).id
    other = create_account(books.db, "Brassband Musterhausen", [make_user(books.db, "Berta")])
    youth.account_id = other.id
    books.db.commit()
    [row] = center_of(books.db, youth)
    assert (row.account_id, row.archived) == (home, True)
    center = books.db.get(AccountingCostCenter, center_id)
    assert (center.account_id, center.archived) == (home, True)

    # What happens in the other club no longer reaches the books
    youth.name, project.name = "Jugend Musterhausen", "Herbstkonzert"
    books.db.commit()
    books.db.expire_all()
    assert (row.name, center.name) == ("Jugendkapelle Beispielstadt", "Sommerkonzert")

    youth.account_id = home
    books.db.commit()
    [row] = center_of(books.db, youth)
    assert (row.account_id, row.archived) == (home, False)


def test_the_switch_on_the_page_of_a_project(
    client: TestClient, settings: Settings, books: Books, youth: Group
) -> None:
    """On, then off again; with an entry the cost center is archived and comes back as it was."""
    project = make_project(books.db, youth, "Sommerkonzert")
    user = make_user(books.db, "Olga")
    add_member(books.db, youth, user, Role.MEMBER, extra_roles=("organisation",))
    log_in(client, user, settings)
    page = f"/g/jugend/organisation/projects/{project.id}"
    switch = f"{page}/cost-center"
    assert "In der Buchhaltung als Kostenstelle führen" in client.get(page).text

    answer = client.post(switch, data={"tracked": "true"})
    code = project_code(books.db, project)
    assert code is not None
    assert "Das Projekt ist jetzt eine Kostenstelle." in answer.text and code in answer.text
    client.post(switch, data={"tracked": "false"})
    books.db.expire_all()
    assert project_code(books.db, project) is None
    assert len(books.db.scalars(select(AccountingCostCenter)).all()) == 3

    client.post(switch, data={"tracked": "true"})
    center = books.db.scalars(
        select(AccountingCostCenter).where(AccountingCostCenter.planning_project_id == project.id)
    ).one()
    books.booked("25.00", books.line("68200", "25.00", cost_center_id=center.id))
    books.db.commit()
    client.post(switch, data={"tracked": "false"})
    books.db.refresh(center)
    assert center.archived
    client.post(switch, data={"tracked": "true"})
    books.db.refresh(center)
    assert not center.archived


def test_the_page_says_nothing_without_books(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The section is left out, a direct request is refused with a message."""
    group = make_group(db_session, "beispiel")
    switch_modules(db_session, group, ["organisation"])
    project = make_project(db_session, group, "Sommerkonzert")
    user = make_user(db_session, "Olga")
    add_member(db_session, group, user, Role.MEMBER, extra_roles=("organisation",))
    log_in(client, user, settings)
    page = f"/g/beispiel/organisation/projects/{project.id}"

    assert 'id="kostenstelle"' not in client.get(page).text
    answer = client.post(f"{page}/cost-center", data={"tracked": "true"})
    assert "Keine Gruppe des Vereins hat die Buchhaltung an." in answer.text


@pytest.mark.parametrize(("roles", "status"), [(("organisation",), 200), ((), 403)])
def test_the_switch_over_the_api(
    app: FastAPI,
    client: TestClient,
    settings: Settings,
    books: Books,
    youth: Group,
    roles: tuple[str, ...],
    status: int,
) -> None:
    """Whoever plans projects may switch, without any right in the bookkeeping."""
    project = make_project(books.db, youth, "Sommerkonzert")
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    api_member(books.db, youth, Role.MEMBER, extra_roles=roles)
    path = f"/api/v1/g/jugend/organisation/projects/{project.id}/cost-center"
    headers = bearer(idp.token())

    answer = client.put(path, json={"tracked": True}, headers=headers)

    assert answer.status_code == status
    if status == 200:
        state = {"available": True, "tracked": True, "code": project_code(books.db, project)}
        assert answer.json() == state
        assert client.get(path, headers=headers).json() == state
        off = client.put(path, json={"tracked": False}, headers=headers).json()
        assert off == {"available": True, "tracked": False, "code": None}


def test_the_api_without_books(
    app: FastAPI, client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Reading tells that there is no bookkeeping, switching answers 409."""
    group = make_group(db_session, "beispiel")
    switch_modules(db_session, group, ["organisation"])
    project = make_project(db_session, group, "Sommerkonzert")
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    api_member(db_session, group, Role.MEMBER, extra_roles=("organisation",))
    path = f"/api/v1/g/beispiel/organisation/projects/{project.id}/cost-center"
    headers = bearer(idp.token())

    assert client.get(path, headers=headers).json() == {
        "available": False,
        "tracked": False,
        "code": None,
    }
    assert client.put(path, json={"tracked": True}, headers=headers).status_code == 409
