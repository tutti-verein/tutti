# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of what two groups that share items see of each other (#1074).

The table export never names a member of the partner group as reporter or uploader, and no change
of the item takes it out of sight of a partner group that still has it issued, nor does switching
off the module (#1110) or moving a group to another account (#1189). All names are invented.
"""

from dataclasses import dataclass

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_inventory_item, make_user
from tests.helpers import log_in
from tests.test_inventar_attachments import image_bytes
from tests.test_inventar_import import instrument_sheet, run
from tutti.access import GroupContext, load_group_context
from tutti.config import Settings
from tutti.groups.accounts import AccountError, create_account, move_group
from tutti.groups.settings import save_modules
from tutti.loans.service import issue_loan, return_loan
from tutti.models import (
    Group,
    InventoryItem,
    InventoryMaintenance,
    Loan,
    Membership,
    QuotaProfile,
    ReportKind,
    Role,
    ShareLevel,
)
from tutti.modules import ModuleNeededError, switch_modules
from tutti.modules.inventar import damage
from tutti.modules.inventar.loans import LOAN_KIND
from tutti.modules.inventar.service import (
    InventoryConflict,
    ItemValues,
    create_category,
    update_item,
)
from tutti.modules.inventar.sharing import check_partner_loans, move_item, set_grant
from tutti.modules.inventar.tables import inventar_tables


@dataclass
class World:
    """Two groups of one account: ``stadt`` owns the tuba, ``brass`` may issue it."""

    db: Session
    owner: Group
    partner: Group
    keeper: GroupContext
    player: Membership
    tuba: InventoryItem

    def issue(self) -> Loan:
        """Issues the tuba to the player of the partner group.

        :return: The loan.
        """
        loan = issue_loan(
            self.db,
            self.keeper,
            LOAN_KIND,
            self.tuba.id,
            recipient="",
            membership_id=self.player.id,
        )
        self.db.commit()
        return loan

    def report(self, settings: Settings) -> None:
        """Lets the player report damage with a photo.

        :param settings: Settings of the app, for the file store.
        """
        damage.report(
            self.db,
            settings,
            self.tuba,
            self.player,
            ReportKind.DAMAGE,
            "Ventil klemmt",
            user=self.player.user,
            photo=image_bytes(),
            filename="ventil.jpg",
        )
        self.db.commit()


@pytest.fixture
def world(db_session: Session) -> World:
    """Builds the two groups, without a grant.

    :param db_session: Database session of the test.
    :return: The world.
    """
    owner = make_group(db_session, "stadt", "Stadtkapelle Beispielstadt")
    partner = make_group(db_session, "brass", "Brassband Musterhausen", account=owner.account)
    for group in (owner, partner):
        group.enabled_modules = [*group.enabled_modules, "inventar"]
    keeper = make_user(db_session, "Bruno Wart")
    add_member(db_session, partner, keeper, Role.EDITOR)
    player = add_member(db_session, partner, make_user(db_session, "Erika Partnermitglied"))
    tuba = make_inventory_item(db_session, owner, "Tuba")
    db_session.commit()
    ctx = load_group_context("brass", keeper, db_session)
    return World(db_session, owner, partner, ctx, player, tuba)


def recategorise(world: World, category_id: object) -> None:
    """Changes only the category of the tuba, as the form does.

    :param world: The world.
    :param category_id: The new category, ``None`` for none.
    """
    values = ItemValues(name=world.tuba.name, number=world.tuba.number, category_id=category_id)
    update_item(world.db, world.tuba, values)
    world.db.commit()


def test_export_names_the_partner_group_but_not_its_member(
    world: World, settings: Settings
) -> None:
    """Report and photo carry no name and no id, also once the report is deleted."""
    set_grant(world.db, world.owner, world.partner.id, ShareLevel.ISSUE)
    world.issue()
    world.report(settings)
    tables = {t.name: t.rows for t in inventar_tables(world.db, world.owner).tables}
    report, photo = tables["maintenance"][0], tables["item_attachments"][0]
    assert (report["reported_by_id"], report["reported_by_name"]) == (
        None,
        "Brassband Musterhausen",
    )
    assert (photo["created_by_id"], photo["created_by_name"]) == (None, "")
    # The owner deletes the entry, the photo stays with the item
    world.db.delete(world.db.scalars(select(InventoryMaintenance)).one())
    world.db.commit()
    world.db.expire_all()
    photo = {t.name: t.rows for t in inventar_tables(world.db, world.owner).tables}[
        "item_attachments"
    ][0]
    assert (photo["maintenance_id"], photo["created_by_name"]) == (None, "")


def test_photo_does_not_name_a_reporter_of_both_groups(world: World, settings: Settings) -> None:
    """The report came through the partner group, so its photo must not tell who it was."""
    add_member(world.db, world.owner, world.player.user)
    set_grant(world.db, world.owner, world.partner.id, ShareLevel.ISSUE)
    world.issue()
    world.report(settings)
    tables = {t.name: t.rows for t in inventar_tables(world.db, world.owner).tables}
    assert tables["maintenance"][0]["reported_by_name"] == "Brassband Musterhausen"
    photo = tables["item_attachments"][0]
    assert (photo["created_by_id"], photo["created_by_name"]) == (None, "")


def test_export_after_the_reporter_has_left(world: World, settings: Settings) -> None:
    """The membership is gone, so nobody knows the group; the name must not come back."""
    set_grant(world.db, world.owner, world.partner.id, ShareLevel.ISSUE)
    world.issue()
    world.report(settings)
    world.db.delete(world.player)
    world.db.commit()
    world.db.expire_all()
    tables = {t.name: t.rows for t in inventar_tables(world.db, world.owner).tables}
    report, photo = tables["maintenance"][0], tables["item_attachments"][0]
    assert (report["reported_by_id"], report["reported_by_name"]) == (None, "")
    assert (photo["created_by_id"], photo["created_by_name"]) == (None, "")


def test_category_cannot_change_while_the_partner_would_lose_sight(world: World) -> None:
    """A grant on one category covers the item only there; after the return it may change."""
    brass = create_category(world.db, world.owner, "instrument", "Blech")
    other = create_category(world.db, world.owner, "instrument", "Sonstiges")
    recategorise(world, brass.id)
    set_grant(world.db, world.owner, world.partner.id, ShareLevel.ISSUE, brass.id)
    loan = world.issue()
    for category_id in (other.id, None):
        with pytest.raises(InventoryConflict) as error:
            recategorise(world, category_id)
        assert world.tuba.number in str(error.value)
        assert "Brassband" not in str(error.value)
        assert error.value.field == "category_id"
        world.db.rollback()
    # A second grant keeps the item in sight
    set_grant(world.db, world.owner, world.partner.id, ShareLevel.READ, other.id)
    recategorise(world, other.id)
    recategorise(world, brass.id)
    return_loan(world.db, world.keeper, loan)
    recategorise(world, None)
    assert world.tuba.category_id is None


def test_item_stays_until_the_partner_has_taken_it_back(world: World) -> None:
    """Moving it to a third group would hide it; moving it to the partner itself does not."""
    third = make_group(world.db, "jugend", "Jugendkapelle", account=world.owner.account)
    set_grant(world.db, world.owner, world.partner.id, ShareLevel.ISSUE)
    world.issue()
    with pytest.raises(InventoryConflict):
        move_item(world.db, world.owner, world.tuba, third)
    world.db.rollback()
    move_item(world.db, world.owner, world.tuba, world.partner)
    world.db.commit()
    assert world.tuba.group_id == world.partner.id


def test_set_stays_while_the_partner_has_a_part(world: World) -> None:
    """A part moves along with its main item, so its loan holds the whole set back."""
    third = make_group(world.db, "jugend", "Jugendkapelle", account=world.owner.account)
    case = make_inventory_item(world.db, world.owner, "Koffer")
    world.tuba.parent_id = case.id
    set_grant(world.db, world.owner, world.partner.id, ShareLevel.ISSUE)
    world.issue()
    with pytest.raises(InventoryConflict) as error:
        move_item(world.db, world.owner, case, third)
    assert world.tuba.number in str(error.value)


def test_import_names_the_row_that_would_hide_the_item(world: World) -> None:
    """The dry run reports it, for a known and for a new category; the old one stays fine."""
    brass = create_category(world.db, world.owner, "instrument", "Blech")
    create_category(world.db, world.owner, "instrument", "Sonstiges")
    recategorise(world, brass.id)
    set_grant(world.db, world.owner, world.partner.id, ShareLevel.ISSUE, brass.id)
    world.issue()

    def imported(category: str) -> tuple[str, list[str]]:
        row = [world.tuba.number, "Instrumente", category, "Basstuba"]
        item = run(world.db, world.owner, instrument_sheet(row)).items[0]
        return item.action, item.errors

    assert imported("Blech") == ("update", [])
    for category in ("Sonstiges", "Ganz neu"):
        action, errors = imported(category)
        assert action == "error"
        assert any(world.tuba.number in e for e in errors)


def test_switched_off_module_keeps_nothing_in_sight(world: World) -> None:
    """A grant of a group without the module is stored but not in effect."""
    third = make_group(world.db, "jugend", "Jugendkapelle", account=world.owner.account)
    set_grant(world.db, world.owner, world.partner.id, ShareLevel.ISSUE)
    world.issue()
    set_grant(world.db, third, world.partner.id, ShareLevel.READ)
    third.enabled_modules = [m for m in third.enabled_modules if m != "inventar"]
    world.db.flush()
    with pytest.raises(InventoryConflict):
        check_partner_loans(world.db, [world.tuba.id], third.id, None)
    third.enabled_modules = [*third.enabled_modules, "inventar"]
    world.db.flush()
    check_partner_loans(world.db, [world.tuba.id], third.id, None)


def without_inventory(group: Group) -> list[str]:
    """Lists the modules a group keeps when it switches the inventory off.

    :param group: The group.
    :return: Their keys.
    """
    return [key for key in group.enabled_modules if key != "inventar"]


@pytest.mark.parametrize("whole", [True, False])
def test_module_stays_on_while_a_partner_group_has_an_item(world: World, whole: bool) -> None:
    """Without the module the grant has no effect, the partner could not take the item back."""
    category = create_category(world.db, world.owner, "instrument", "Bässe")
    if not whole:
        world.tuba.category = category
    set_grant(
        world.db, world.owner, world.partner.id, ShareLevel.ISSUE, None if whole else category.id
    )
    loan = world.issue()

    with pytest.raises(ModuleNeededError) as refused:
        switch_modules(world.db, world.owner, without_inventory(world.owner))
    assert refused.value.api_code == "already_lent"
    assert "einen freigegebenen Gegenstand" in str(refused.value)
    assert "Erika" not in str(refused.value)
    assert "inventar" in world.owner.enabled_modules

    return_loan(world.db, world.keeper, loan)
    switch_modules(world.db, world.owner, without_inventory(world.owner))
    assert "inventar" not in world.owner.enabled_modules


def test_module_goes_off_when_no_partner_depends_on_it(world: World) -> None:
    """Loans of the own group, and those no grant covers any more, do not hold it back."""
    owner_keeper = make_user(world.db, "Clara Wart")
    add_member(world.db, world.owner, owner_keeper, Role.EDITOR)
    horn = make_inventory_item(world.db, world.owner, "Horn")
    grant = set_grant(world.db, world.owner, world.partner.id, ShareLevel.ISSUE)
    world.issue()
    world.db.delete(grant)
    world.db.commit()
    ctx = load_group_context("stadt", owner_keeper, world.db)
    issue_loan(world.db, ctx, LOAN_KIND, horn.id, recipient="Max Muster")

    switch_modules(world.db, world.owner, without_inventory(world.owner))
    assert "inventar" not in world.owner.enabled_modules


def test_partner_may_switch_its_own_module_off(world: World) -> None:
    """The borrowing group hides its own loans only, it gets them back with the module."""
    set_grant(world.db, world.owner, world.partner.id, ShareLevel.ISSUE)
    world.issue()

    switch_modules(world.db, world.partner, without_inventory(world.partner))
    assert "inventar" not in world.partner.enabled_modules


def test_settings_say_why_the_inventory_stays_on(
    app: FastAPI, client: TestClient, settings: Settings, world: World
) -> None:
    """Page and API refuse the same way, name nobody and store nothing."""
    admin = make_user(world.db, "Clara Wart")
    add_member(world.db, world.owner, admin, Role.EDITOR)
    set_grant(world.db, world.owner, world.partner.id, ShareLevel.ISSUE)
    world.issue()
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    headers = bearer(idp.token(sub=admin.oidc_subject, email=admin.email, name=admin.display_name))

    answer = client.put(
        "/api/v1/g/stadt/settings/modules", json={"modules": ["noten"]}, headers=headers
    )
    assert answer.status_code == 409
    assert answer.json()["detail"]["code"] == "already_lent"
    assert [error["field"] for error in answer.json()["detail"]["errors"]] == ["modules"]
    assert "Partnergruppe" in answer.json()["detail"]["message"]
    assert "Erika" not in answer.text

    log_in(client, admin, settings)
    page = client.post("/g/stadt/admin/settings/modules", data={"modules": ["noten"]})
    assert page.status_code == 400
    assert "Partnergruppe" in page.text
    assert "Erika" not in page.text

    world.db.expire_all()
    assert "inventar" in world.owner.enabled_modules


def test_profile_without_the_inventory_does_not_block_every_change(
    settings: Settings, world: World
) -> None:
    """Dropped from the profile it stays on while an item is out, and goes off after the return."""
    set_grant(world.db, world.owner, world.partner.id, ShareLevel.ISSUE)
    loan = world.issue()
    profile = QuotaProfile(name="Klein", modules=["noten", "ausschuss"])
    world.db.add(profile)
    world.db.flush()
    world.owner.account.quota_profile_id = profile.id
    world.db.commit()
    limited = settings.model_copy(update={"quotas_enabled": True})

    for keys in (["noten", "ausschuss"], ["noten"]):
        assert save_modules(limited, world.db, world.owner, keys, strict=True) == []
        assert set(world.owner.enabled_modules) == {*keys, "inventar"}

    return_loan(world.db, world.keeper, loan)
    save_modules(limited, world.db, world.owner, ["noten"], strict=True)
    assert set(world.owner.enabled_modules) == {"noten"}


def test_settings_say_that_a_dropped_module_is_still_on(
    app: FastAPI, client: TestClient, settings: Settings, world: World
) -> None:
    """The page looks the same as before the save, so a message names what stayed and why."""
    admin = make_user(world.db, "Clara Wart")
    add_member(world.db, world.owner, admin, Role.EDITOR)
    set_grant(world.db, world.owner, world.partner.id, ShareLevel.ISSUE)
    loan = world.issue()
    profile = QuotaProfile(name="Klein", modules=["noten", "ausschuss"])
    world.db.add(profile)
    world.db.flush()
    world.owner.account.quota_profile_id = profile.id
    world.db.commit()
    app.state.settings = limited = settings.model_copy(update={"quotas_enabled": True})
    log_in(client, admin, limited)
    hint = "Noch eingeschaltet, obwohl das Konto es nicht mehr enthält: Inventar."

    # Its box is ticked on the page, so the form sends it along
    data = {"modules": ["noten", "inventar"]}
    assert hint in client.post("/g/stadt/admin/settings/modules", data=data).text

    return_loan(world.db, world.keeper, loan)
    world.db.commit()
    page = client.post("/g/stadt/admin/settings/modules", data=data).text
    assert "Module gespeichert." in page
    assert hint not in page


@pytest.mark.parametrize("moving", ["owner", "partner"])
def test_group_stays_in_its_account_while_a_shared_item_is_out(world: World, moving: str) -> None:
    """The move ends the grant, so whoever issued the item could not take it back."""
    set_grant(world.db, world.owner, world.partner.id, ShareLevel.ISSUE)
    loan = world.issue()
    group = getattr(world, moving)
    old, new = group.account, create_account(world.db, "Anderer Verein", [world.player.user])
    world.db.commit()

    with pytest.raises(AccountError) as refused:
        move_group(world.db, group, new)
    assert refused.value.api_code == "already_lent"
    assert "ein Gegenstand" in str(refused.value)
    assert "Erika" not in str(refused.value)
    world.db.rollback()
    assert group.account_id == old.id

    return_loan(world.db, world.keeper, loan)
    move_group(world.db, group, new)
    assert group.account_id == new.id


@pytest.mark.parametrize("off", ["owner", "partner"])
def test_refused_move_says_that_the_inventory_has_to_be_switched_on(world: World, off: str) -> None:
    """Switched off before the refusal existed, or by the partner: nobody could take it back."""
    set_grant(world.db, world.owner, world.partner.id, ShareLevel.ISSUE)
    world.issue()
    new = create_account(world.db, "Anderer Verein", [world.player.user])
    with pytest.raises(AccountError) as refused:
        move_group(world.db, world.owner, new)
    assert "eingeschaltet" not in str(refused.value)

    group = getattr(world, off)
    group.enabled_modules = without_inventory(group)
    world.db.flush()
    with pytest.raises(AccountError) as refused:
        move_group(world.db, world.owner, new)
    assert "Für die Rücknahme muss es dort wieder eingeschaltet werden" in str(refused.value)


def test_group_moves_with_loans_of_its_own(world: World) -> None:
    """What the group issued itself, and what no grant covers any more, goes along."""
    owner_keeper = make_user(world.db, "Clara Wart")
    add_member(world.db, world.owner, owner_keeper, Role.EDITOR)
    horn = make_inventory_item(world.db, world.owner, "Horn")
    grant = set_grant(world.db, world.owner, world.partner.id, ShareLevel.ISSUE)
    world.issue()
    world.db.delete(grant)
    world.db.commit()
    ctx = load_group_context("stadt", owner_keeper, world.db)
    issue_loan(world.db, ctx, LOAN_KIND, horn.id, recipient="Max Muster")
    new = create_account(world.db, "Anderer Verein", [world.player.user])

    move_group(world.db, world.owner, new)
    assert world.owner.account_id == new.id


def test_app_admin_is_told_why_a_group_cannot_move(
    app: FastAPI, client: TestClient, settings: Settings, world: World
) -> None:
    """Page and API refuse, name nobody and store nothing."""
    set_grant(world.db, world.owner, world.partner.id, ShareLevel.ISSUE)
    world.issue()
    old_id = world.owner.account_id
    admin = make_user(world.db, "Anna Admin", is_admin=True)
    new = create_account(world.db, "Anderer Verein", [admin])
    world.db.commit()
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    headers = bearer(
        idp.token(
            sub=admin.oidc_subject,
            email=admin.email,
            name=admin.display_name,
            groups=["tutti-admins"],
        )
    )

    answer = client.post(
        f"/api/v1/admin/accounts/{new.id}/groups",
        json={"group_id": str(world.owner.id)},
        headers=headers,
    )
    assert answer.status_code == 409, answer.text
    assert answer.json()["detail"]["code"] == "already_lent"
    assert [error["field"] for error in answer.json()["detail"]["errors"]] == ["group_id"]
    assert "Erika" not in answer.text

    log_in(client, admin, settings)
    page = client.post(f"/admin/accounts/{new.id}/groups", data={"group_id": str(world.owner.id)})
    assert "Die Gruppe kann noch nicht umziehen" in page.text
    assert "Erika" not in page.text
    world.db.expire_all()
    assert world.owner.account_id == old_id
