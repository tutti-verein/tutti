# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for modules that run in one group of an account only (#691, ``tutti.modules.leading``).

The bookkeeping is the module with ``single_group``. The first group that switches it on leads it;
an owner of the account or the app admin moves it to another group, nobody else.
"""

import threading

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Connection, Engine, delete, select
from sqlalchemy.orm import Session, sessionmaker

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.conftest import open_session
from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tests.race_helpers import wait_for_locks
from tutti.access import is_assistant_call
from tutti.config import Settings
from tutti.groups.account_deletion import ACCOUNTING_MODELS
from tutti.groups.accounts import create_account, move_group
from tutti.models import (
    Account,
    AccountModuleGroup,
    AccountState,
    Group,
    QuotaProfile,
    Role,
    User,
)
from tutti.modules import switch_modules
from tutti.modules.leading import (
    LeadingGroupError,
    ModuleTakenError,
    claim_free,
    leading_group,
    set_leading_group,
)

KEY = "buchhaltung"
Club = tuple[Account, Group, Group, User]


@pytest.fixture
def club(db_session: Session) -> Club:
    """Creates an account with two groups, the first of which leads the bookkeeping.

    :param db_session: Database session of the test.
    :return: Account, leading group, other group and the owner of the account (no member).
    """
    owner = make_user(db_session, "Olivia")
    account = create_account(db_session, "Musikverein", [owner])
    leader = make_group(db_session, "kapelle", "Stadtkapelle Beispielstadt", account)
    other = make_group(db_session, "jugend", "Jugendkapelle Beispielstadt", account)
    switch_modules(db_session, leader, ["noten", KEY])
    db_session.commit()
    return account, leader, other, owner


def board_of(db: Session, group: Group, name: str = "Vera") -> User:
    """Creates a member who may change the settings of a group.

    :param db: Database session of the test.
    :param group: Group to join.
    :param name: Display name.
    :return: The user.
    """
    user = make_user(db, name)
    add_member(db, group, user, Role.MEMBER, extra_roles=("board",))
    return user


# --- rule


def test_only_the_first_group_of_an_account_gets_the_module(
    db_session: Session, club: Club
) -> None:
    """The second group is refused with the name of the first, its other modules stay."""
    _account, leader, other, _owner = club

    with pytest.raises(ModuleTakenError, match="Stadtkapelle Beispielstadt"):
        switch_modules(db_session, other, ["noten", "inventar", KEY])

    assert other.enabled_modules == ["noten"]
    assert leading_group(db_session, other, KEY) == leader


def test_switching_off_keeps_the_claim(db_session: Session, club: Club) -> None:
    """While the module is off no other group gets at the books; the leading one may return."""
    _account, leader, other, _owner = club
    switch_modules(db_session, leader, ["noten"])

    with pytest.raises(ModuleTakenError):
        switch_modules(db_session, other, [KEY])

    switch_modules(db_session, leader, ["noten", KEY])
    assert KEY in leader.enabled_modules


def test_accounts_do_not_get_in_each_others_way(db_session: Session, club: Club) -> None:
    """Every account has a leading group of its own."""
    foreign = make_group(db_session, "brassband", "Brassband Musterhausen")

    switch_modules(db_session, foreign, [KEY])

    assert leading_group(db_session, foreign, KEY) == foreign
    assert leading_group(db_session, club[1], KEY) == club[1]


def test_claim_free_drops_only_what_is_led_elsewhere(db_session: Session, club: Club) -> None:
    """Import and seeds get the modules a group may have, without an error."""
    assert claim_free(db_session, club[2], ["noten", KEY, "inventar"]) == ["noten", "inventar"]
    assert claim_free(db_session, club[1], ["noten", KEY]) == ["noten", KEY]


def test_moving_a_group_leaves_the_module_with_its_account(db_session: Session, club: Club) -> None:
    """The books stay with the old account: the module goes off and another group may lead it."""
    _account, leader, other, owner = club
    target = create_account(db_session, "Brassband Musterhausen", [owner])

    move_group(db_session, leader, target)

    assert leader.enabled_modules == ["noten"]
    assert db_session.scalars(select(AccountModuleGroup)).all() == []
    switch_modules(db_session, other, [KEY])
    assert leading_group(db_session, other, KEY) == other


def test_moving_a_group_into_its_own_account_changes_nothing(
    db_session: Session, club: Club
) -> None:
    """Assigning a group to the account it is in already keeps the module on."""
    move_group(db_session, club[1], club[0])

    assert KEY in club[1].enabled_modules
    assert leading_group(db_session, club[1], KEY) == club[1]


# --- changing the leading group


def test_change_switches_the_old_group_off_and_the_new_one_on(
    db_session: Session, settings: Settings, club: Club
) -> None:
    """The other modules of both groups stay as they are."""
    account, leader, other, _owner = club

    set_leading_group(db_session, settings, account, KEY, other)

    assert leader.enabled_modules == ["noten"]
    assert other.enabled_modules == ["noten", KEY]
    assert leading_group(db_session, leader, KEY) == other


def test_saving_during_a_move_waits_and_is_refused(
    migrated_engine: Engine, settings: Settings
) -> None:
    """The old group saves the module list it read before the module moved to another group.

    Uses real commits on two connections, so it cleans up after itself.
    """
    factory = sessionmaker(bind=migrated_engine, expire_on_commit=False)
    with factory() as setup:
        owner = make_user(setup, "Olivia Wettlauf")
        account = create_account(setup, "Musikverein", [owner])
        leader = make_group(setup, "wettlauf-alt", "Stadtkapelle Beispielstadt", account)
        other = make_group(setup, "wettlauf-neu", "Jugendkapelle Beispielstadt", account)
        switch_modules(setup, leader, ["noten", KEY])
        setup.commit()
        account_id, leader_id, other_id = account.id, leader.id, other.id
        owner_id = owner.id
    outcome: dict[str, Exception] = {}
    loaded = threading.Event()
    moved = threading.Event()

    def save_old_group() -> None:
        """Reads the group before the move and saves its modules while the move is under way."""
        with factory() as late:
            stale = late.get_one(Group, leader_id)
            loaded.set()
            moved.wait(timeout=15)
            try:
                switch_modules(late, stale, ["noten", "inventar", KEY])
                late.commit()
            except ModuleTakenError as error:
                outcome["error"] = error

    try:
        thread = threading.Thread(target=save_old_group)
        thread.start()
        assert loaded.wait(timeout=15)
        with factory() as first:
            set_leading_group(
                first,
                settings,
                first.get_one(Account, account_id),
                KEY,
                first.get_one(Group, other_id),
            )
            moved.set()
            wait_for_locks(factory, thread)  # waits for the lock of the first session
            first.commit()
        thread.join(timeout=15)
        assert not thread.is_alive()
        assert "Jugendkapelle Beispielstadt" in str(outcome.get("error"))
        with factory() as check:
            assert check.get_one(Group, leader_id).enabled_modules == ["noten"]
            assert check.get_one(Group, other_id).enabled_modules == ["noten", KEY]
    finally:
        moved.set()
        with factory() as cleanup:
            for model in ACCOUNTING_MODELS:  # the module sets up its books when switched on
                cleanup.execute(delete(model).where(model.account_id == account_id))
            for group_id in (leader_id, other_id):
                cleanup.delete(cleanup.get_one(Group, group_id))
            cleanup.flush()
            cleanup.delete(cleanup.get_one(Account, account_id))
            cleanup.delete(cleanup.get_one(User, owner_id))
            cleanup.commit()


def test_moving_keeps_modules_saved_in_the_meantime(
    db_session: Session, db_connection: Connection, club: Club, settings: Settings
) -> None:
    """The move reads both groups again, so a module switched on just before is not lost."""
    account, leader, other, _owner = club
    assert leader.enabled_modules and other.enabled_modules  # both read by this session
    with open_session(db_connection) as early:
        switch_modules(early, early.get_one(Group, leader.id), ["noten", "inventar", KEY])
        switch_modules(early, early.get_one(Group, other.id), ["noten", "inventar"])
        early.commit()

    set_leading_group(db_session, settings, account, KEY, other)
    db_session.commit()

    assert leader.enabled_modules == ["noten", "inventar"]
    assert other.enabled_modules == ["noten", "inventar", KEY]


def test_first_change_takes_over_from_a_group_that_was_quicker(
    db_session: Session, db_connection: Connection, club: Club, settings: Settings
) -> None:
    """No group led the module when the form opened; the move wins instead of failing."""
    account, leader, other, _owner = club
    db_session.execute(delete(AccountModuleGroup))
    leader.enabled_modules = ["noten"]
    db_session.commit()
    assert leading_group(db_session, other, KEY) is None
    with open_session(db_connection) as early:
        switch_modules(early, early.get_one(Group, leader.id), ["noten", KEY])
        early.commit()

    set_leading_group(db_session, settings, account, KEY, other)
    db_session.commit()

    assert leading_group(db_session, other, KEY) == other
    assert leader.enabled_modules == ["noten"]


@pytest.mark.parametrize("state", [AccountState.READ_ONLY, AccountState.DELETION])
def test_change_is_refused_in_a_locked_account(
    db_session: Session, settings: Settings, club: Club, state: AccountState
) -> None:
    """A locked account keeps its leading group."""
    account, leader, other, _owner = club
    account.state = state

    with pytest.raises(LeadingGroupError):
        set_leading_group(db_session, settings, account, KEY, other)

    assert leading_group(db_session, other, KEY) == leader


def test_change_respects_the_quota_profile(
    db_session: Session, settings: Settings, club: Club
) -> None:
    """A module the profile leaves out cannot be moved into a group."""
    account, _leader, other, _owner = club
    profile = QuotaProfile(name="Klein", modules=["noten"])
    db_session.add(profile)
    db_session.flush()
    account.quota_profile_id = profile.id
    limited = settings.model_copy(update={"quotas_enabled": True})

    with pytest.raises(LeadingGroupError, match="enthält dieses Modul nicht"):
        set_leading_group(db_session, limited, account, KEY, other)


# --- settings of a group


def test_settings_page_names_the_leading_group(
    client: TestClient, settings: Settings, db_session: Session, club: Club
) -> None:
    """The other group has the checkbox locked, and a crafted form only gets the message."""
    log_in(client, board_of(db_session, club[2]), settings)

    page = client.get("/g/jugend/admin/settings").text
    answer = client.post("/g/jugend/admin/settings/modules", data={"modules": ["noten", KEY]})

    assert 'value="buchhaltung" disabled' in page
    assert "Läuft in der Gruppe „Stadtkapelle Beispielstadt“." in page
    assert answer.status_code == 400
    assert "führt im Verein die Gruppe „Stadtkapelle Beispielstadt“" in answer.text
    db_session.refresh(club[2])
    assert club[2].enabled_modules == ["noten"]


def test_api_settings_answer_409_and_name_the_leading_group(
    app: FastAPI, client: TestClient, settings: Settings, db_session: Session, club: Club
) -> None:
    """The API says who leads the module and refuses to switch it on."""
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    api_member(db_session, club[2], Role.EDITOR)
    headers = bearer(idp.token())
    url = "/api/v1/g/jugend/settings"

    switches = {each["key"]: each for each in client.get(url, headers=headers).json()["modules"]}
    refused = client.put(f"{url}/modules", json={"modules": ["noten", KEY]}, headers=headers)

    assert switches[KEY]["leading_group"] == "Stadtkapelle Beispielstadt"
    assert switches["noten"]["leading_group"] is None
    assert refused.status_code == 409
    assert "Stadtkapelle Beispielstadt" in refused.json()["detail"]["message"]


# --- page of the account


def test_owner_moves_the_module_on_the_account_page(
    client: TestClient, settings: Settings, db_session: Session, club: Club
) -> None:
    """The page shows the leading group and offers the others; the change takes effect at once."""
    account, leader, other, owner = club
    log_in(client, owner, settings)

    page = client.get(f"/accounts/{account.id}").text
    answer = client.post(
        f"/accounts/{account.id}/modules/{KEY}/group",
        data={"group": other.slug},
        follow_redirects=False,
    )

    assert 'id="leading-buchhaltung-modal"' in page
    assert '<option value="jugend">' in page and '<option value="kapelle">' not in page
    assert answer.status_code == 303
    assert answer.headers["location"] == f"/accounts/{account.id}"
    db_session.expire_all()
    assert KEY in other.enabled_modules and KEY not in leader.enabled_modules


def test_app_admin_moves_the_module_and_returns_to_the_administration(
    client: TestClient, settings: Settings, db_session: Session, club: Club
) -> None:
    """The app admin finds the same section on the page of the account in the administration."""
    account, _leader, other, _owner = club
    log_in(client, make_user(db_session, "Admin", is_admin=True), settings)
    back = f"/admin/accounts/{account.id}"

    assert 'id="leading-buchhaltung-modal"' in client.get(back).text
    answer = client.post(
        f"/accounts/{account.id}/modules/{KEY}/group",
        data={"group": other.slug, "from_admin": "1"},
        follow_redirects=False,
    )

    assert answer.headers["location"] == back
    db_session.expire_all()
    assert KEY in other.enabled_modules


def test_board_of_a_group_cannot_move_the_module(
    client: TestClient, settings: Settings, db_session: Session, club: Club
) -> None:
    """Running a group is not enough, for everybody but owners the account does not exist."""
    account, leader, other, _owner = club
    log_in(client, board_of(db_session, other), settings)

    answer = client.post(f"/accounts/{account.id}/modules/{KEY}/group", data={"group": other.slug})

    assert answer.status_code == 404
    assert leading_group(db_session, other, KEY) == leader


@pytest.mark.parametrize(
    ("key", "slug"), [("noten", "jugend"), ("gibtsnicht", "jugend"), (KEY, "fremd")]
)
def test_unknown_module_or_group_answers_404(
    client: TestClient, settings: Settings, db_session: Session, club: Club, key: str, slug: str
) -> None:
    """Only modules with a leading group and groups of the account can be named."""
    make_group(db_session, "fremd")
    log_in(client, club[3], settings)

    answer = client.post(f"/accounts/{club[0].id}/modules/{key}/group", data={"group": slug})

    assert answer.status_code == 404
    assert leading_group(db_session, club[2], KEY) == club[1]


def test_locked_account_shows_no_button_and_refuses(
    client: TestClient, settings: Settings, db_session: Session, club: Club
) -> None:
    """In a read-only account the page only names the group, a crafted form gets the message."""
    account, leader, other, owner = club
    account.state = AccountState.READ_ONLY
    db_session.commit()
    log_in(client, owner, settings)

    page = client.get(f"/accounts/{account.id}").text
    answer = client.post(f"/accounts/{account.id}/modules/{KEY}/group", data={"group": other.slug})

    assert "leading-buchhaltung-modal" not in page and leader.name in page
    assert "Das Konto ist nur lesbar" in answer.text
    assert leading_group(db_session, other, KEY) == leader


# --- API of the account


@pytest.mark.parametrize("admin", [False, True])
def test_api_moves_the_module(
    app: FastAPI,
    client: TestClient,
    settings: Settings,
    db_session: Session,
    club: Club,
    admin: bool,
) -> None:
    """Owner and app admin move the module and read the leading group; a member gets 404."""
    account, _leader, other, _owner = club
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    user = api_member(db_session, other, Role.MEMBER).user
    headers = bearer(idp.token())
    url = f"/api/v1/accounts/{account.id}/modules/{KEY}/group"

    assert client.put(url, json={"group": "jugend"}, headers=headers).status_code == 404

    if admin:
        # The groups of the token decide who is an app admin, on every request anew
        headers = bearer(idp.token(groups=["tutti-admins"]))
    else:
        account.owners.append(user)
        db_session.commit()
    answer = client.put(url, json={"group": "jugend"}, headers=headers)

    expected = [
        {
            "key": KEY,
            "label": "Buchhaltung",
            "group": {"slug": "jugend", "name": "Jugendkapelle Beispielstadt"},
            "enabled": True,
        }
    ]
    assert answer.status_code == 200
    assert answer.json() == expected
    source = f"/api/v1/admin/accounts/{account.id}" if admin else "/api/v1/accounts"
    shown = client.get(source, headers=headers).json()
    assert (shown if admin else shown[0])["leading_groups"] == expected


def test_api_refuses_an_assistant(
    app: FastAPI, client: TestClient, settings: Settings, db_session: Session, club: Club
) -> None:
    """Who sees the books is decided by a person, never through the MCP server."""
    account, leader, other, _owner = club
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    account.owners.append(api_member(db_session, other, Role.MEMBER).user)
    db_session.commit()
    app.dependency_overrides[is_assistant_call] = lambda: True

    answer = client.put(
        f"/api/v1/accounts/{account.id}/modules/{KEY}/group",
        json={"group": "jugend"},
        headers=bearer(idp.token()),
    )

    assert answer.status_code == 403
    assert leading_group(db_session, other, KEY) == leader


def test_api_refuses_a_locked_account_and_unknown_names(
    app: FastAPI, client: TestClient, settings: Settings, db_session: Session, club: Club
) -> None:
    """409 with the reason for a locked account, 404 for a module or group that does not fit."""
    account, _leader, other, _owner = club
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    account.owners.append(api_member(db_session, other, Role.MEMBER).user)
    db_session.commit()
    headers = bearer(idp.token())
    base = f"/api/v1/accounts/{account.id}/modules"

    unknown = client.put(f"{base}/noten/group", json={"group": "jugend"}, headers=headers)
    foreign = client.put(f"{base}/{KEY}/group", json={"group": "fremd"}, headers=headers)
    account.state = AccountState.READ_ONLY
    db_session.commit()
    locked = client.put(f"{base}/{KEY}/group", json={"group": "jugend"}, headers=headers)

    assert (unknown.status_code, foreign.status_code, locked.status_code) == (404, 404, 409)
