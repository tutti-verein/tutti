# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for managing the books of further legal entities (#1390, ``books_admin.py``).

An owner of the account or an app admin adds the books of the friends' association, assigns
groups, renames the books and deletes them while nobody has worked in them.
"""

# ruff: noqa: F811
import uuid
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import ObjectDeletedError

from tests.accounting_helpers import Books, make_books
from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tests.test_buchhaltung_sources import buy, proposal_of
from tutti.access import is_assistant_call
from tutti.config import Settings
from tutti.groups.account_deletion import ACCOUNTING_MODELS
from tutti.groups.accounts import (
    STANDARD_ACCOUNT,
    AccountError,
    create_account,
    rename_account,
)
from tutti.models import (
    Account,
    AccountingAuditLog,
    AccountingBooks,
    AccountingLedgerAccount,
    AccountingSettings,
    AccountState,
    Group,
    ObjectEvent,
    ProposalStatus,
    QuotaProfile,
    Role,
    User,
    VatStatus,
)
from tutti.modules.buchhaltung import books_admin
from tutti.modules.buchhaltung.audit import check_books
from tutti.modules.buchhaltung.books import entity_note, report_name
from tutti.modules.buchhaltung.charts import SKR42
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.expiry import note_retention
from tutti.modules.buchhaltung.history import ENTRY_KIND
from tutti.modules.buchhaltung.ledgers import load_chart
from tutti.modules.buchhaltung.setup import set_vat_status
from tutti.modules.buchhaltung.years import create_fiscal_year
from tutti.modules.leading import leading_group

KEY = "buchhaltung"
FRIENDS = "Förderverein Beispielstadt"


@pytest.fixture
def owner(db_session: Session) -> User:
    """Creates the owner of the account.

    :param db_session: Database session of the test.
    :return: The user, member of no group.
    """
    return make_user(db_session, "Olivia")


@pytest.fixture
def account(db_session: Session, owner: User) -> Account:
    """Creates the account of the club.

    :param db_session: Database session of the test.
    :param owner: Its owner.
    :return: The account.
    """
    return create_account(db_session, "Musikverein Beispielstadt", [owner])


@pytest.fixture
def club(db_session: Session, settings: Settings, account: Account) -> Books:
    """Fills the books of the club.

    :param db_session: Database session of the test.
    :param settings: Settings of the app.
    :param account: The account.
    :return: The books.
    """
    return make_books(db_session, settings, account=account)


@pytest.fixture
def friends(db_session: Session, club: Books) -> Group:
    """Adds the group of the friends' association, still in the books of the club.

    :param db_session: Database session of the test.
    :param club: Books of the club.
    :return: The group.
    """
    group = make_group(db_session, "foerderverein", "Vorstand Förderverein", club.group.account)
    db_session.commit()
    return group


def create(club: Books, group: Group, name: str = FRIENDS) -> AccountingBooks:
    """Creates further books and commits.

    :param club: Books of the club.
    :param group: The leading group.
    :param name: The legal entity.
    :return: The new books.
    """
    books = books_admin.create_books(club.db, club.settings, club.group.account, name, group)
    club.db.commit()
    return books


# --- service


def test_new_books_are_led_by_their_group(club: Books, friends: Group) -> None:
    """The group has the module at once, the books of the club stay as they are."""
    books = create(club, friends, f"  {FRIENDS} ")

    assert friends.books_id == books.id
    assert KEY in friends.enabled_modules
    assert leading_group(club.db, friends, KEY) == friends
    assert leading_group(club.db, club.group, KEY) == club.group
    assert club.db.get(AccountingSettings, books.id) is not None
    main, further = books_admin.list_books(club.db, club.group.account)
    assert (main.name, main.main, main.groups, main.leader) == (
        "Musikverein Beispielstadt",
        True,
        (club.group,),
        club.group,
    )
    assert (further.name, further.main, further.leader, further.enabled, further.deletable) == (
        FRIENDS,
        False,
        friends,
        True,
        True,
    )


@pytest.mark.parametrize("name", ["", "   ", "x" * 201, "musikverein  beispielstadt"])
def test_a_legal_entity_needs_a_name_of_its_own(club: Books, friends: Group, name: str) -> None:
    """Neither empty nor too long nor that of the club."""
    with pytest.raises(AccountingError) as refused:
        create(club, friends, name)
    club.db.rollback()

    assert refused.value.field == "name"
    assert len(books_admin.list_books(club.db, club.group.account)) == 1


def test_the_leading_group_of_books_in_use_stays(club: Books, friends: Group) -> None:
    """Its members would lose sight of the books and of their own expense claims."""
    for change in (
        lambda: create(club, club.group),
        lambda: books_admin.add_group(
            club.db, club.settings, club.group.account, create(club, friends), club.group
        ),
    ):
        with pytest.raises(AccountingError, match="führt die Buchhaltung von „Musikverein"):
            change()
        club.db.rollback()
    assert club.group.books_id == club.group.account_id


def test_the_number_of_legal_entities_is_limited(
    club: Books, friends: Group, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An account does not grow without end."""
    monkeypatch.setattr(books_admin, "MAX_BOOKS", 1)
    with pytest.raises(AccountingError, match="höchstens 1"):
        create(club, friends)


def test_an_account_without_the_module_gets_no_books(
    club: Books, friends: Group, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The quota profile decides, nothing is left behind."""
    profile = QuotaProfile(name="Klein", modules=["noten"])
    club.db.add(profile)
    club.db.flush()
    club.group.account.quota_profile_id = profile.id
    club.db.commit()
    limited = club.settings.model_copy(update={"quotas_enabled": True})
    with pytest.raises(AccountingError, match="enthält dieses Modul nicht"):
        books_admin.create_books(club.db, limited, club.group.account, FRIENDS, friends)
    club.db.rollback()

    assert friends.books_id == friends.account_id


def test_a_locked_account_changes_nothing(club: Books, friends: Group) -> None:
    """A read-only account keeps its books as they are."""
    books = create(club, friends)
    account = club.group.account
    account.state = AccountState.READ_ONLY
    club.db.commit()
    for change in (
        lambda: books_admin.create_books(club.db, club.settings, account, "Neu", friends),
        lambda: books_admin.rename_books(club.db, account, books, "Neu"),
        lambda: books_admin.add_group(club.db, club.settings, account, books, friends),
        lambda: books_admin.lead_books(club.db, club.settings, account, books, friends),
        lambda: books_admin.delete_books(club.db, club.settings, account, books),
    ):
        with pytest.raises(AccountingError, match="nur lesbar") as refused:
            change()
        assert refused.value.api_code == "closed"
        club.db.rollback()


def test_renaming_leaves_a_trace(club: Books, friends: Group) -> None:
    """The audit log keeps the former name and stays whole; the club is called like the account."""
    books = create(club, friends)
    account = club.group.account

    books_admin.rename_books(club.db, account, books, "Freundeskreis Beispielstadt")
    books_admin.rename_books(club.db, account, books, "Freundeskreis Beispielstadt")
    club.db.commit()

    [row] = club.db.scalars(
        select(AccountingAuditLog).where(AccountingAuditLog.books_id == books.id)
    )
    assert (row.action, row.data) == (
        "books_renamed",
        {"before": FRIENDS, "after": "Freundeskreis Beispielstadt"},
    )
    assert check_books(club.db, books.id) is None
    with pytest.raises(AccountingError, match="heißt wie das Konto"):
        books_admin.rename_books(
            club.db, account, club.db.get_one(AccountingBooks, account.id), "Neu"
        )


def test_the_account_cannot_take_the_name_of_a_legal_entity(club: Books, friends: Group) -> None:
    """The books of the club go by the name of the account, so two would be the same (#1406)."""
    create(club, friends)
    account = club.group.account
    with pytest.raises(AccountError, match="gibt es im Konto schon") as refused:
        rename_account(club.db, account, f" {FRIENDS.upper()} ")
    assert refused.value.field == "name"
    # Its own name and one that only another account has are free
    other = create_account(club.db, "Brassband Musterhausen", list(account.owners))
    for name in (account.name, other.name):
        rename_account(club.db, account, name)
        assert account.name == name


def test_an_app_admin_reads_why_the_account_keeps_its_name(
    app: FastAPI, client: TestClient, settings: Settings, club: Books, friends: Group
) -> None:
    """The API answers 422 with the field, the name stays."""
    create(club, friends)
    account = club.group.account
    club.db.commit()
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    refused = client.patch(
        f"/api/v1/admin/accounts/{account.id}",
        json={"name": FRIENDS},
        headers=bearer(idp.token(groups=["tutti-admins"])),
    )
    assert refused.status_code == 422
    assert "Diesen Rechtsträger gibt es im Konto schon." in refused.text
    club.db.expire_all()
    assert account.name == "Musikverein Beispielstadt"


def test_another_group_of_the_books_takes_the_lead(club: Books, friends: Group) -> None:
    """Only a group that belongs to them, one of the club is refused."""
    books, account = create(club, friends), club.group.account
    youth = make_group(club.db, "jugend", "Jugendkapelle", account)
    club.db.commit()
    with pytest.raises(AccountingError, match="anderen Rechtsträger"):
        books_admin.lead_books(club.db, club.settings, account, books, youth)
    club.db.rollback()

    books_admin.add_group(club.db, club.settings, account, books, youth)
    books_admin.lead_books(club.db, club.settings, account, books, youth)
    club.db.commit()

    assert leading_group(club.db, friends, KEY) == youth
    assert KEY not in friends.enabled_modules
    assert leading_group(club.db, club.group, KEY) == club.group


def test_only_books_and_groups_of_the_account_are_found(club: Books, owner: User) -> None:
    """Those of another club do not exist here."""
    foreign = create_account(club.db, "Brassband Musterhausen", [owner])
    make_group(club.db, "brassband", "Brassband Musterhausen", foreign)
    account = club.group.account
    for books_id in (foreign.id, uuid.uuid4()):
        with pytest.raises(UnknownObjectError):
            books_admin.books_in_account(club.db, account, books_id)
    with pytest.raises(UnknownObjectError):
        books_admin.group_in_account(club.db, account, "brassband")


# --- deleting


def test_books_with_nothing_but_their_setup_can_be_deleted(club: Books, friends: Group) -> None:
    """Chart, status and log go; the group and its open purchases return to the club."""
    books, account = create(club, friends), club.group.account
    books_id = books.id
    load_chart(club.db, books_id, SKR42)
    set_vat_status(club.db, books_id, VatStatus.SMALL_BUSINESS, club.year.starts_on)
    set_vat_status(club.db, books_id, VatStatus.STANDARD, club.year.starts_on + timedelta(days=366))
    create_fiscal_year(club.db, books_id, club.year.starts_on.year)
    purchase = buy(club, friends, "45.00")
    proposal = proposal_of(club, purchase)
    assert proposal is not None and proposal.books_id == books_id

    books_admin.delete_books(club.db, club.settings, account, books)
    club.db.commit()

    assert club.db.get(AccountingBooks, books_id) is None
    for table in (AccountingLedgerAccount, AccountingAuditLog, AccountingSettings):
        assert club.db.scalar(select(table).where(table.books_id == books_id).limit(1)) is None
    assert friends.books_id == account.id
    assert KEY not in friends.enabled_modules
    proposal = proposal_of(club, purchase)
    assert proposal is not None
    assert (proposal.books_id, proposal.status) == (account.id, ProposalStatus.OPEN)
    assert leading_group(club.db, friends, KEY) == club.group


def test_lifting_the_retention_is_no_work_in_the_books(club: Books, friends: Group) -> None:
    """The app admin lifts it for the whole account; empty books can still be deleted."""
    books, account = create(club, friends), club.group.account
    books_id = books.id
    load_chart(club.db, books_id, SKR42)
    for lifted in (True, False):
        note_retention(club.db, account.id, lifted)
    club.db.commit()
    actions = select(AccountingAuditLog.action).where(AccountingAuditLog.books_id == books_id)
    assert {"retention_lifted", "retention_restored"} <= set(club.db.scalars(actions))

    assert books_admin.list_books(club.db, account)[1].deletable
    books_admin.delete_books(club.db, club.settings, account, books)
    club.db.commit()
    assert club.db.get(AccountingBooks, books_id) is None


@pytest.mark.parametrize("change", ["rename", "assign", "lead", "delete"])
def test_books_deleted_meanwhile_are_not_found(
    club: Books, friends: Group, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    """Whoever waited for somebody deleting the books gets a 404, not an error of the server."""
    db, settings = club.db, club.settings
    books, account = create(club, friends), club.group.account
    books_id = books.id

    def wait(session: Session, _account_id: uuid.UUID) -> None:
        """Lets the other request win while this one waits for the lock.

        :param session: Database session of the request.
        :param _account_id: The account it wants to lock.
        """
        session.execute(
            update(Group)
            .where(Group.accounting_books_id == books_id)
            .values(accounting_books_id=None),
            execution_options={"synchronize_session": False},
        )
        for table in ACCOUNTING_MODELS:
            key = table.id if table is AccountingBooks else table.books_id
            session.execute(
                delete(table).where(key == books_id),
                execution_options={"synchronize_session": False},
            )

    monkeypatch.setattr(books_admin, "lock_for_move", wait)
    calls = {
        "rename": lambda: books_admin.rename_books(db, account, books, "Anders"),
        "assign": lambda: books_admin.add_group(db, settings, account, books, friends),
        "lead": lambda: books_admin.lead_books(db, settings, account, books, friends),
        "delete": lambda: books_admin.delete_books(db, settings, account, books),
    }
    with pytest.raises(ObjectDeletedError):
        calls[change]()
    db.rollback()


def test_books_somebody_has_worked_in_stay(club: Books, friends: Group) -> None:
    """An entry, or only the trace of a deleted draft, keeps them; so do those of the club."""
    books, account = create(club, friends), club.group.account
    event = ObjectEvent(
        group_id=friends.id,
        kind=ENTRY_KIND,
        object_id=uuid.uuid4(),
        event="deleted",
        actor_name="Kim",
    )
    club.db.add(event)
    club.db.commit()

    assert not books_admin.list_books(club.db, account)[1].deletable
    with pytest.raises(AccountingError, match="schon gearbeitet") as refused:
        books_admin.delete_books(club.db, club.settings, account, books)
    club.db.rollback()
    assert refused.value.api_code == "in_use"

    main = club.db.get_one(AccountingBooks, account.id)
    with pytest.raises(AccountingError, match="gehört zum Konto"):
        books_admin.delete_books(club.db, club.settings, account, main)
    club.db.rollback()
    club.booked("25.00")
    club.db.commit()
    assert not books_admin.list_books(club.db, account)[0].deletable


def test_booked_books_cannot_be_deleted(club: Books, friends: Group) -> None:
    """What the books hold is kept for ten years."""
    from tests.accounting_helpers import fill_books
    from tutti.models import AccountingCostCenter

    books, account = create(club, friends), club.group.account
    center = club.db.scalars(
        select(AccountingCostCenter).where(AccountingCostCenter.books_id == books.id)
    ).first()
    assert center is not None
    filled = fill_books(club.db, club.settings, friends, center)
    filled.booked("7.00")
    club.db.commit()

    assert not books_admin.list_books(club.db, account)[1].deletable
    with pytest.raises(AccountingError, match="schon gearbeitet"):
        books_admin.delete_books(club.db, club.settings, account, books)


# --- name on the pages


def test_pages_name_the_legal_entity_only_when_there_are_several(
    client: TestClient, settings: Settings, club: Books, friends: Group
) -> None:
    """Whoever keeps both books sees whose they are, also on the setup and in the reports."""
    db = club.db
    user = make_user(db, "Bea")
    for group in (club.group, friends):
        add_member(db, group, user, Role.MEMBER, extra_roles=("board", "kassier"))
    db.commit()
    log_in(client, user, settings)
    path = f"/g/{club.group.slug}/accounting"
    assert "nw-page-note" not in client.get(path).text
    assert entity_note(db, club.group) is None
    assert report_name(club.group) == club.group.name

    create(club, friends)

    for url, name in (
        (path, "Musikverein Beispielstadt"),
        (f"{path}/setup", "Musikverein Beispielstadt"),
        ("/g/foerderverein/accounting", FRIENDS),
    ):
        page = client.get(url)
        assert page.status_code == 200, url
        assert "nw-page-note" in page.text and name in page.text.split("nw-page-note")[1][:300]
    assert "nw-page-note" not in client.get(f"/g/{club.group.slug}").text
    assert report_name(friends) == FRIENDS


# --- page


def test_an_owner_manages_the_books_on_the_page(
    client: TestClient, settings: Settings, club: Books, friends: Group, owner: User
) -> None:
    """Create, rename, assign, change the lead and delete, linked from the page of the account."""
    db, account = club.db, club.group.account
    youth = make_group(db, "jugend", "Jugendkapelle", account)
    db.commit()
    log_in(client, owner, settings)
    base = f"/accounts/{account.id}/books"
    assert f'href="{base}"' in client.get(f"/accounts/{account.id}").text

    created = client.post(base, data={"name": FRIENDS, "group": "foerderverein"})
    assert FRIENDS in created.text and "Buchhaltung angelegt" in created.text
    books_id = books_admin.list_books(db, account)[1].id
    client.post(f"{base}/{books_id}", data={"name": "Freundeskreis"})
    client.post(f"{base}/{books_id}/groups", data={"group": "jugend"})
    client.post(f"{base}/{books_id}/leading-group", data={"group": "jugend"})
    db.expire_all()

    further = books_admin.list_books(db, account)[1]
    assert (further.name, further.leader) == ("Freundeskreis", youth)
    assert set(further.groups) == {friends, youth}

    # The log of the renaming tells only of the setup
    assert "Buchhaltung gelöscht" in client.post(f"{base}/{books_id}/delete").text
    db.expire_all()
    assert len(books_admin.list_books(db, account)) == 1


def test_a_refused_form_says_why(
    client: TestClient, settings: Settings, club: Books, friends: Group, owner: User
) -> None:
    """The page comes back with the reason; an unknown group answers 404."""
    log_in(client, owner, settings)
    base = f"/accounts/{club.group.account_id}/books"

    refused = client.post(base, data={"name": "", "group": "foerderverein"})
    unknown = client.post(base, data={"name": FRIENDS, "group": "fremd"})

    assert "Der Name des Rechtsträgers fehlt" in refused.text
    assert unknown.status_code == 404
    assert client.post(f"{base}/{uuid.uuid4()}/delete").status_code == 404


def test_the_app_admin_finds_the_page_and_nobody_else(
    client: TestClient, settings: Settings, club: Books, friends: Group
) -> None:
    """For a board member of a group the account does not exist."""
    db, base = club.db, f"/accounts/{club.group.account_id}/books"
    board = make_user(db, "Vera")
    add_member(db, friends, board, Role.MEMBER, extra_roles=("board",))
    admin = make_user(db, "Admin", is_admin=True)
    db.commit()
    log_in(client, board, settings)
    assert client.get(base).status_code == 404
    data = {"name": FRIENDS, "group": "foerderverein"}
    assert client.post(base, data=data).status_code == 404

    log_in(client, admin, settings)
    assert client.get(base).status_code == 200
    assert f'href="{base}"' in client.get(f"/admin/accounts/{club.group.account_id}").text


def test_the_page_asks_for_the_name_of_a_fresh_account(
    client: TestClient, settings: Settings, club: Books, owner: User
) -> None:
    """The books of the club are called like its account, "Standard" tells nobody anything."""
    db, account = club.db, club.group.account
    base, hint = f"/accounts/{account.id}/books", "Das Konto heißt noch"
    admin = make_user(db, "Admin", is_admin=True)
    db.commit()
    log_in(client, owner, settings)
    assert hint not in client.get(base).text

    account.name = STANDARD_ACCOUNT
    db.commit()
    page = client.get(base).text
    assert hint in page and "Bitte den App-Admin" in page

    log_in(client, admin, settings)
    assert f'<a href="/admin/accounts/{account.id}">Konto umbenennen' in client.get(base).text


# --- API


def test_the_api_does_the_same(
    app: FastAPI, client: TestClient, settings: Settings, club: Books, friends: Group
) -> None:
    """An owner manages the books, a mere member gets 404."""
    db, account = club.db, club.group.account
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    user = api_member(db, friends, Role.MEMBER).user
    headers = bearer(idp.token())
    base = f"/api/v1/accounts/{account.id}/books"
    body = {"name": FRIENDS, "group": "foerderverein"}
    assert client.get(base, headers=headers).status_code == 404
    assert client.post(base, json=body, headers=headers).status_code == 404

    account.owners.append(user)
    db.commit()
    created = client.post(base, json=body, headers=headers)
    assert created.status_code == 201
    books = created.json()
    group = {"slug": "foerderverein", "name": "Vorstand Förderverein"}
    assert books == {
        "id": books["id"],
        "name": FRIENDS,
        "main": False,
        "groups": [group],
        "leading_group": group,
        "enabled": True,
        "deletable": True,
    }
    taken = client.post(base, json=body, headers=headers)
    assert (taken.status_code, taken.json()["detail"]["errors"][0]["field"]) == (422, "name")
    one = f"{base}/{books['id']}"
    renamed = client.patch(one, json={"name": "Freundeskreis"}, headers=headers)
    assert renamed.json()["name"] == "Freundeskreis"
    leads = client.post(f"{one}/groups", json={"group": club.group.slug}, headers=headers)
    assert (leads.status_code, leads.json()["detail"]["code"]) == (409, "in_use")
    make_group(db, "jugend", "Jugendkapelle", account)
    db.commit()
    assigned = client.post(f"{one}/groups", json={"group": "jugend"}, headers=headers)
    assert [each["slug"] for each in assigned.json()[1]["groups"]] == ["jugend", "foerderverein"]
    assert client.get(base, headers=headers).json() == assigned.json()

    assert client.delete(one, headers=headers).status_code == 204
    assert client.delete(one, headers=headers).status_code == 404
    assert [each["main"] for each in client.get(base, headers=headers).json()] == [True]


def test_an_assistant_only_reads(
    app: FastAPI, client: TestClient, settings: Settings, club: Books, friends: Group
) -> None:
    """Who sees whose books is decided by a person."""
    account = club.group.account
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    account.owners.append(api_member(club.db, friends, Role.MEMBER).user)
    club.db.commit()
    app.dependency_overrides[is_assistant_call] = lambda: True
    headers, base = bearer(idp.token()), f"/api/v1/accounts/{account.id}/books"
    one = f"{base}/{account.id}"

    assert client.get(base, headers=headers).status_code == 200
    answers = [
        client.post(base, json={"name": FRIENDS, "group": "foerderverein"}, headers=headers),
        client.patch(one, json={"name": "Neu"}, headers=headers),
        client.post(f"{one}/groups", json={"group": "foerderverein"}, headers=headers),
        client.delete(one, headers=headers),
    ]
    assert [answer.status_code for answer in answers] == [403] * 4


def test_the_module_info_names_the_legal_entity(
    app: FastAPI, client: TestClient, settings: Settings, club: Books, friends: Group
) -> None:
    """The apps show it above the bookkeeping once there are several."""
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    api_member(club.db, club.group, Role.MEMBER, extra_roles=("kassier",))
    club.db.commit()
    url, headers = f"/api/v1/g/{club.group.slug}/accounting", bearer(idp.token())

    before = client.get(url, headers=headers).json()
    create(club, friends)
    after = client.get(url, headers=headers).json()

    assert (before["legal_entity"], before["several_entities"]) == (
        "Musikverein Beispielstadt",
        False,
    )
    assert (after["legal_entity"], after["several_entities"]) == (
        "Musikverein Beispielstadt",
        True,
    )
