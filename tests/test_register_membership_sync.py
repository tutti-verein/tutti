# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the memberships that follow the card index (#713).

A linked person with a running area period of a group is a member of it (source ``register``,
default role); when the period ends the membership ends. Manual memberships and groups without the
module stay untouched. Covers the sync services, the hooks in the period services, the daily round,
the login hook, taking the existing members in when the module is switched on, the refusal to add
members by hand in a group with the module, and the statuses "Aushilfe" and "Gast". All people are
invented.
"""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tests.register_link_helpers import (
    area_of,
    give_area,
    keeper_context,
    make_club,
    make_person,
    membership_of,
)
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.membership import MemberAddError
from tutti.groups.membership import add_member as take_in
from tutti.groups.role_admin import Actor
from tutti.groups.roles import standard_role
from tutti.input_limits import MAX_NAME_LENGTH
from tutti.models import (
    Instrument,
    MemberInstrument,
    Membership,
    MembershipSource,
    RegisterAreaPeriod,
    RegisterInstrument,
    RegisterPerson,
    RegisterStatusPeriod,
    RegisterValue,
    Role,
    RoleAuditEntry,
    ValueKind,
)
from tutti.models.user import SERVICE_SUBJECT_PREFIX
from tutti.modules import run_login_hooks, switch_modules
from tutti.modules.mitglieder import periods
from tutti.modules.mitglieder.membership_sync import (
    adopt_group_members,
    split_name,
    sync_account_due,
    sync_login,
    sync_person,
    sync_user,
)
from tutti.modules.mitglieder.register import current_statuses, ensure_non_member_statuses
from tutti.modules.mitglieder.sync_worker import run_round
from tutti.modules.mitglieder.values import update_value


def day() -> date:
    """Returns the local day at call time, never at import (#807)."""
    return today()


def audit_actions(db: Session, group, action: str) -> int:
    """Counts the audit entries of one action in a group.

    :param db: Database session of the test.
    :param group: The group.
    :param action: Action key, e.g. ``member.add``.
    :return: Number of entries.
    """
    return len(
        db.scalars(
            select(RoleAuditEntry.id).where(
                RoleAuditEntry.group_id == group.id, RoleAuditEntry.action == action
            )
        ).all()
    )


def test_a_running_area_makes_a_register_member_with_the_member_role(db_session: Session) -> None:
    kapelle, _jugend = make_club(db_session, "kapelle", "jugend")
    user = make_user(db_session, "Erika Muster")
    person = make_person(db_session, kapelle.account, "1", user=user)
    give_area(db_session, person, kapelle, day() - timedelta(days=3))

    result = sync_person(db_session, person)

    assert (result.added, result.ended) == (1, 0)
    membership = membership_of(db_session, kapelle, user)
    assert membership.source == MembershipSource.REGISTER
    assert {role.key for role in membership.roles} == {Role.MEMBER}
    assert audit_actions(db_session, kapelle, "member.add") == 1
    # The other group has no area period of the person
    assert membership_of(db_session, _jugend, user) is None
    # Idempotent
    assert not sync_person(db_session, person).changed
    assert audit_actions(db_session, kapelle, "member.add") == 1


def test_a_future_period_makes_no_member_until_the_daily_round(db_session: Session) -> None:
    (kapelle,) = make_club(db_session, "kapelle")
    user = make_user(db_session, "Erika Muster")
    person = make_person(db_session, kapelle.account, "1", user=user)
    give_area(db_session, person, kapelle, day() + timedelta(days=2))

    assert not sync_person(db_session, person).changed
    assert membership_of(db_session, kapelle, user) is None
    assert not sync_account_due(db_session, day()).changed

    result = sync_account_due(db_session, day() + timedelta(days=2))

    assert result.added == 1
    assert membership_of(db_session, kapelle, user).source == MembershipSource.REGISTER


def test_the_end_of_the_area_period_removes_the_register_membership(db_session: Session) -> None:
    (kapelle,) = make_club(db_session, "kapelle")
    user = make_user(db_session, "Erika Muster")
    person = make_person(db_session, kapelle.account, "1", user=user)
    give_area(db_session, person, kapelle, day() - timedelta(days=10), day() + timedelta(days=1))
    sync_person(db_session, person)
    assert membership_of(db_session, kapelle, user) is not None

    # Still member on the last day, gone the day after: the calendar alone decides
    assert not sync_account_due(db_session, day() + timedelta(days=1)).changed
    result = sync_account_due(db_session, day() + timedelta(days=2))

    assert result.ended == 1
    assert membership_of(db_session, kapelle, user) is None
    assert audit_actions(db_session, kapelle, "member.remove") == 1


def test_manual_memberships_and_groups_without_the_module_stay(db_session: Session) -> None:
    (kapelle,) = make_club(db_session, "kapelle")
    (frei,) = make_club(db_session, "frei", module=False)
    # Same club for the second group, without the module
    frei.account_id = kapelle.account_id
    db_session.commit()
    user = make_user(db_session, "Erika Muster")
    person = make_person(db_session, kapelle.account, "1", user=user)
    by_hand = add_member(db_session, frei, user)
    # A manual membership in the group with the module and no area period of the person
    other = make_user(db_session, "Hans Bauer")
    manual = add_member(db_session, kapelle, other)
    other_person = make_person(db_session, kapelle.account, "2", "Bauer", user=other)
    give_area(db_session, person, kapelle, day() - timedelta(days=1), day() - timedelta(days=1))

    sync_person(db_session, person)
    sync_person(db_session, other_person)
    sync_account_due(db_session, day())

    assert membership_of(db_session, frei, user).id == by_hand.id
    assert membership_of(db_session, kapelle, other).id == manual.id
    assert manual.source == MembershipSource.MANUAL
    assert membership_of(db_session, kapelle, user) is None


def test_an_area_of_a_group_without_the_module_makes_no_member(db_session: Session) -> None:
    (kapelle,) = make_club(db_session, "kapelle")
    (frei,) = make_club(db_session, "frei", module=False)
    frei.account_id = kapelle.account_id
    db_session.commit()
    user = make_user(db_session, "Erika Muster")
    person = make_person(db_session, kapelle.account, "1", user=user)
    # The area of the group without the module exists only after the defaults ran for it
    from tutti.modules.mitglieder.register import ensure_default_values

    ensure_default_values(db_session, kapelle.account)
    give_area(db_session, person, frei, day() - timedelta(days=1))

    assert not sync_person(db_session, person).changed
    assert membership_of(db_session, frei, user) is None


def test_groups_with_long_names_get_an_area_each(db_session: Session) -> None:
    """A group may have a longer name than an area, so the module can still be switched on."""
    first, second = make_club(db_session, "kapelle", "jugend", module=False)
    first.name = second.name = "K" * MAX_NAME_LENGTH
    db_session.commit()

    switch_modules(db_session, first, {"mitglieder"})
    db_session.commit()

    areas = db_session.scalars(
        select(RegisterValue).where(
            RegisterValue.account_id == first.account_id, RegisterValue.group_id.is_not(None)
        )
    ).all()
    assert {area.name for area in areas} == {"K" * 120, "K" * 116 + " (2)"}


def test_running_instruments_become_member_instruments_once(db_session: Session) -> None:
    (kapelle,) = make_club(db_session, "kapelle")
    user = make_user(db_session, "Erika Muster")
    person = make_person(db_session, kapelle.account, "1", user=user)
    horn = db_session.scalars(select(Instrument).limit(2)).all()
    db_session.add_all(
        [
            RegisterInstrument(person_id=person.id, instrument_id=horn[0].id, rank=1),
            RegisterInstrument(person_id=person.id, instrument_id=horn[1].id, rank=2),
            # Ended: not copied
            RegisterInstrument(
                person_id=person.id,
                instrument_id=db_session.scalars(select(Instrument).offset(2).limit(1)).one().id,
                rank=3,
                valid_to=day() - timedelta(days=1),
            ),
        ]
    )
    give_area(db_session, person, kapelle, day())
    sync_person(db_session, person)

    membership = membership_of(db_session, kapelle, user)
    assert {entry.instrument_id for entry in membership.instruments} == {
        horn[0].id,
        horn[1].id,
    }
    # The member drops one; the sync does not bring it back
    db_session.delete(membership.instruments[0])
    db_session.commit()
    sync_person(db_session, person)
    sync_account_due(db_session, day())
    assert len(membership_of(db_session, kapelle, user).instruments) == 1


def test_a_register_member_who_is_the_last_owner_stays(db_session: Session) -> None:
    (kapelle,) = make_club(db_session, "kapelle")
    user = make_user(db_session, "Erika Muster")
    person = make_person(db_session, kapelle.account, "1", user=user)
    give_area(db_session, person, kapelle, day() - timedelta(days=5), day() - timedelta(days=1))
    membership = Membership(
        user_id=user.id,
        group_id=kapelle.id,
        source=MembershipSource.REGISTER,
        roles=[standard_role(db_session, kapelle.id, "board")],
    )
    db_session.add(membership)
    db_session.commit()

    result = sync_person(db_session, person)

    assert (result.ended, result.kept) == (0, 1)
    assert membership_of(db_session, kapelle, user) is not None


def test_sync_user_without_a_record_ends_the_register_memberships(db_session: Session) -> None:
    (kapelle,) = make_club(db_session, "kapelle")
    user = make_user(db_session, "Erika Muster")
    person = make_person(db_session, kapelle.account, "1", user=user)
    give_area(db_session, person, kapelle, day())
    sync_person(db_session, person)
    assert membership_of(db_session, kapelle, user) is not None

    # The record is deleted: the membership has nobody behind it
    db_session.delete(person)
    db_session.flush()
    result = sync_user(db_session, kapelle.account, user)

    assert result.ended == 1
    assert membership_of(db_session, kapelle, user) is None


def test_the_daily_round_ends_memberships_of_deleted_records(db_session: Session) -> None:
    (kapelle,) = make_club(db_session, "kapelle")
    user = make_user(db_session, "Erika Muster")
    person = make_person(db_session, kapelle.account, "1", user=user)
    give_area(db_session, person, kapelle, day())
    sync_person(db_session, person)
    person.user_id = None
    db_session.flush()

    assert sync_account_due(db_session, day()).ended == 1


def test_the_login_syncs_the_user(db_session: Session) -> None:
    (kapelle,) = make_club(db_session, "kapelle")
    user = make_user(db_session, "Erika Muster")
    person = make_person(db_session, kapelle.account, "1", user=user)
    give_area(db_session, person, kapelle, day())

    run_login_hooks(db_session, user)

    assert membership_of(db_session, kapelle, user).source == MembershipSource.REGISTER
    # A user without a record or membership costs nothing and changes nothing
    stranger = make_user(db_session, "Fremder")
    assert not sync_login(db_session, stranger).changed


def test_the_worker_round_syncs_every_club(db_session: Session) -> None:
    from contextlib import contextmanager

    (kapelle,) = make_club(db_session, "kapelle")
    user = make_user(db_session, "Erika Muster")
    person = make_person(db_session, kapelle.account, "1", user=user)
    give_area(db_session, person, kapelle, day())
    db_session.commit()

    @contextmanager
    def factory():  # noqa: ANN202
        yield db_session

    assert run_round(factory).added == 1
    assert membership_of(db_session, kapelle, user) is not None


# --- hooks in the period services ---------------------------------------------------------------


def test_the_period_services_keep_the_memberships_in_step(db_session: Session) -> None:
    kapelle, jugend = make_club(db_session, "kapelle", "jugend")
    ctx = keeper_context(db_session, kapelle)
    user = make_user(db_session, "Erika Muster")
    person = make_person(db_session, kapelle.account, "1", user=user)
    area_kapelle, area_jugend = area_of(db_session, kapelle), area_of(db_session, jugend)

    # add
    added = periods.add_period(
        db_session, ctx, person, "areas", ref_id=area_kapelle.id, valid_from=day()
    )
    assert membership_of(db_session, kapelle, user) is not None

    # switch to the other group: the old one ends the day before, the new one starts today
    row = db_session.get(RegisterAreaPeriod, added.period.id)
    row.valid_from = day() - timedelta(days=5)
    db_session.flush()
    periods.switch_period(
        db_session, ctx, person, "areas", ref_id=area_jugend.id, on=day(), period_id=row.id
    )
    assert membership_of(db_session, kapelle, user) is None
    assert membership_of(db_session, jugend, user) is not None

    # update: end it in the past
    new = db_session.scalars(
        select(RegisterAreaPeriod).where(
            RegisterAreaPeriod.person_id == person.id, RegisterAreaPeriod.value_id == area_jugend.id
        )
    ).one()
    new.valid_from = day() - timedelta(days=3)
    db_session.flush()
    periods.update_period(
        db_session, ctx, person, "areas", new, {"valid_to": day() - timedelta(days=1)}
    )
    assert membership_of(db_session, jugend, user) is None

    # reopen, then delete
    periods.update_period(db_session, ctx, person, "areas", new, {"valid_to": None})
    assert membership_of(db_session, jugend, user) is not None
    periods.delete_period(db_session, ctx, person, "areas", new)
    assert membership_of(db_session, jugend, user) is None


def test_bulk_assign_and_end_sync_the_members(db_session: Session) -> None:
    (kapelle,) = make_club(db_session, "kapelle")
    ctx = keeper_context(db_session, kapelle)
    user = make_user(db_session, "Erika Muster")
    linked = make_person(db_session, kapelle.account, "1", user=user)
    unlinked = make_person(db_session, kapelle.account, "2", "Bauer")
    area = area_of(db_session, kapelle)

    periods.bulk_assign(db_session, ctx, [linked.id, unlinked.id], "areas", area.id, day())
    assert membership_of(db_session, kapelle, user) is not None

    periods.bulk_end(db_session, ctx, [linked.id, unlinked.id], "areas", area.id, day())
    # The period ends today, so the member stays until the day after (the round of tomorrow)
    assert membership_of(db_session, kapelle, user) is not None
    assert sync_account_due(db_session, day() + timedelta(days=1)).ended == 1
    assert membership_of(db_session, kapelle, user) is None


def test_status_changes_do_not_touch_the_memberships(db_session: Session) -> None:
    """A normal status changes no membership; a leaving status does (test_register_leaving.py)."""
    (kapelle,) = make_club(db_session, "kapelle")
    ctx = keeper_context(db_session, kapelle)
    user = make_user(db_session, "Erika Muster")
    person = make_person(db_session, kapelle.account, "1", user=user)
    give_area(db_session, person, kapelle, day())
    sync_person(db_session, person)
    status = db_session.scalars(
        select(RegisterValue).where(
            RegisterValue.account_id == kapelle.account_id, RegisterValue.name == "Aktiv"
        )
    ).one()

    periods.add_period(db_session, ctx, person, "status", ref_id=status.id, valid_from=day())

    assert membership_of(db_session, kapelle, user) is not None


# --- switching the module on ---------------------------------------------------------------------


def test_switching_the_module_on_takes_the_members_into_the_card_index(
    db_session: Session,
) -> None:
    group = make_group(db_session, "kapelle")
    erika = make_user(db_session, "Erika Muster")
    hans = make_user(db_session, "Hans von Bauer")
    add_member(db_session, group, erika)
    add_member(db_session, group, hans)
    service = make_user(db_session, "Dienst")
    service.oidc_subject = f"{SERVICE_SUBJECT_PREFIX}client"
    add_member(db_session, group, service)

    assert switch_modules(db_session, group, {"mitglieder"}) == ["mitglieder"]

    people = {
        person.user_id: person
        for person in db_session.scalars(
            select(RegisterPerson).where(RegisterPerson.account_id == group.account_id)
        )
    }
    assert set(people) == {erika.id, hans.id}
    assert (people[erika.id].first_name, people[erika.id].last_name) == ("Erika", "Muster")
    assert (people[hans.id].first_name, people[hans.id].last_name) == ("Hans", "von Bauer")
    assert sorted(person.member_number for person in people.values()) == ["1", "2"]
    area = area_of(db_session, group)
    for person in people.values():
        assert [p.value_id for p in current_statuses(db_session, person)] != []
        assert current_statuses(db_session, person)[0].valid_from == day()
        assert db_session.scalar(
            select(RegisterAreaPeriod.id).where(
                RegisterAreaPeriod.person_id == person.id,
                RegisterAreaPeriod.value_id == area.id,
                RegisterAreaPeriod.valid_from == day(),
            )
        )
    status = db_session.get(
        RegisterValue, current_statuses(db_session, people[erika.id])[0].value_id
    )
    assert status.name == "Aktiv"
    for user in (erika, hans):
        assert membership_of(db_session, group, user).source == MembershipSource.REGISTER
    assert membership_of(db_session, group, service).source == MembershipSource.MANUAL
    # Nobody loses access: the sync agrees with what was made
    assert not sync_account_due(db_session, day()).changed


def test_the_enable_hook_is_idempotent_and_reuses_the_linked_person(db_session: Session) -> None:
    group = make_group(db_session, "kapelle")
    erika = make_user(db_session, "Erika Muster")
    add_member(db_session, group, erika)
    # The club knows Erika already, linked, with a running status of her own
    from tutti.modules.mitglieder.register import ensure_default_values

    ensure_default_values(db_session, group.account)
    known = make_person(db_session, group.account, "17", "Muster", user=erika)
    ehrenmitglied = db_session.scalars(
        select(RegisterValue).where(
            RegisterValue.account_id == group.account_id, RegisterValue.name == "Ehrenmitglied"
        )
    ).one()
    db_session.add(
        RegisterStatusPeriod(
            person_id=known.id, value_id=ehrenmitglied.id, valid_from=day() - timedelta(days=400)
        )
    )
    db_session.flush()

    switch_modules(db_session, group, {"mitglieder"})
    first = db_session.scalars(select(RegisterPerson)).all()
    statuses = db_session.scalars(select(RegisterStatusPeriod)).all()
    areas = db_session.scalars(select(RegisterAreaPeriod)).all()
    # Off and on again, and calling the hook function directly: nothing is added a second time
    switch_modules(db_session, group, set())
    switch_modules(db_session, group, {"mitglieder"})
    result = adopt_group_members(db_session, group)

    assert [person.id for person in first] == [known.id]
    assert known.member_number == "17"
    assert (result.people_created, result.statuses_added, result.areas_added) == (0, 0, 0)
    assert len(db_session.scalars(select(RegisterPerson)).all()) == len(first)
    assert len(db_session.scalars(select(RegisterStatusPeriod)).all()) == len(statuses) == 1
    assert len(db_session.scalars(select(RegisterAreaPeriod)).all()) == len(areas) == 1


def test_a_second_group_of_the_club_adds_only_its_own_members(db_session: Session) -> None:
    kapelle = make_group(db_session, "kapelle")
    jugend = make_group(db_session, "jugend", account=kapelle.account)
    erika = make_user(db_session, "Erika Muster")
    add_member(db_session, kapelle, erika)
    add_member(db_session, jugend, erika)
    switch_modules(db_session, kapelle, {"mitglieder"})
    switch_modules(db_session, jugend, {"mitglieder"})

    assert len(db_session.scalars(select(RegisterPerson)).all()) == 1
    assert len(db_session.scalars(select(RegisterStatusPeriod)).all()) == 1
    assert len(db_session.scalars(select(RegisterAreaPeriod)).all()) == 2
    assert membership_of(db_session, jugend, erika).source == MembershipSource.REGISTER


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Erika Muster", ("Erika", "Muster")),
        ("Anna Maria Muster", ("Anna Maria", "Muster")),
        ("Hans von Bauer", ("Hans", "von Bauer")),
        ("Muster, Erika", ("Erika", "Muster")),
        ("Cher", ("", "Cher")),
        ("  ", ("", "")),
    ],
)
def test_split_name(name: str, expected: tuple[str, str]) -> None:
    assert split_name(name) == expected


# --- no manual adding in groups with the module -------------------------------------------------


def test_manual_adding_is_refused_only_with_the_module_on(db_session: Session) -> None:
    (kapelle,) = make_club(db_session, "kapelle")
    (frei,) = make_club(db_session, "frei", module=False)
    user = make_user(db_session, "Neu")
    owner = Actor(None, "Vorstand")

    with pytest.raises(MemberAddError) as refused:
        take_in(
            db_session, kapelle, user, [standard_role(db_session, kapelle.id, Role.MEMBER)], owner
        )
    assert (
        refused.value.message == "In dieser Gruppe kommen Mitglieder über die Mitgliederverwaltung."
    )

    membership = take_in(
        db_session, frei, user, [standard_role(db_session, frei.id, Role.MEMBER)], owner
    )
    assert membership.source == MembershipSource.MANUAL


def test_the_plain_way_of_taking_in_stays_refused(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    (kapelle,) = make_club(db_session, "kapelle")
    owner = make_user(db_session, "Besitzer")
    add_member(db_session, kapelle, owner, Role.EDITOR)
    newcomer = make_user(db_session, "Neuling Waldmann")
    log_in(client, owner, settings)

    page = client.get("/g/kapelle/admin/members")

    assert page.status_code == 200
    assert "Mitgliederverwaltung" in page.text
    # Shown since #1375, but only the dialog of the card index takes them in
    assert "Neuling Waldmann" in page.text
    assert 'data-bs-target="#admission-modal"' in page.text
    assert 'action="/g/kapelle/admin/members"' not in page.text.partition("newcomers-heading")[2]

    refused = client.post(
        "/g/kapelle/admin/members", data={"user_id": str(newcomer.id)}, follow_redirects=True
    )
    assert refused.status_code == 200
    assert membership_of(db_session, kapelle, newcomer) is None
    assert "kommen Mitglieder über die Mitgliederverwaltung" in refused.text


def test_the_member_page_of_a_group_without_the_module_keeps_the_newcomers(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    (frei,) = make_club(db_session, "frei", module=False)
    owner = make_user(db_session, "Besitzer")
    add_member(db_session, frei, owner, Role.EDITOR)
    make_user(db_session, "Neuling Waldmann")
    log_in(client, owner, settings)

    page = client.get("/g/frei/admin/members")

    assert "Neuling Waldmann" in page.text
    assert "Angemeldet, aber nicht in der Gruppe" in page.text


# --- statuses of people who are no members ---


def test_aushilfe_and_gast_exist_and_do_not_count_for_the_honours(db_session: Session) -> None:
    (kapelle,) = make_club(db_session, "kapelle")
    ctx = keeper_context(db_session, kapelle)
    person = make_person(db_session, kapelle.account, "1")
    names = set(
        db_session.scalars(
            select(RegisterValue.name).where(
                RegisterValue.account_id == kapelle.account_id,
                RegisterValue.kind == ValueKind.STATUS,
            )
        )
    )
    assert {"Aushilfe", "Gast", "Aktiv"} <= names

    def start(name: str, **extra: object) -> RegisterStatusPeriod:
        value = db_session.scalars(
            select(RegisterValue).where(
                RegisterValue.account_id == kapelle.account_id, RegisterValue.name == name
            )
        ).one()
        item = periods.add_period(
            db_session, ctx, person, "status", ref_id=value.id, valid_from=day(), **extra
        ).period
        return db_session.get(RegisterStatusPeriod, item.id)

    assert start("Aushilfe").counts_for_honours is False
    assert start("Gast").counts_for_honours is False
    assert start("Aktiv").counts_for_honours is True
    # Said explicitly, the choice stands
    assert start("Gast", counts_for_honours=True).counts_for_honours is True


def test_older_status_lists_get_aushilfe_and_gast_when_the_module_is_switched_on(
    db_session: Session,
) -> None:
    group = make_group(db_session, "kapelle")
    db_session.add(
        RegisterValue(account_id=group.account_id, kind=ValueKind.STATUS, name="Mein Status")
    )
    db_session.flush()

    ensure_non_member_statuses(db_session, group.account)
    ensure_non_member_statuses(db_session, group.account)

    names = list(
        db_session.scalars(
            select(RegisterValue.name)
            .where(
                RegisterValue.account_id == group.account_id,
                RegisterValue.kind == ValueKind.STATUS,
            )
            .order_by(RegisterValue.position)
        )
    )
    assert names == ["Mein Status", "Aushilfe", "Gast", "Extern"]


def test_member_instruments_stay_untouched_by_the_enable_hook(db_session: Session) -> None:
    group = make_group(db_session, "kapelle")
    user = make_user(db_session, "Erika Muster")
    membership = add_member(db_session, group, user)
    instrument = db_session.scalars(select(Instrument).limit(1)).one()
    db_session.add(MemberInstrument(membership_id=membership.id, instrument_id=instrument.id))
    db_session.commit()

    switch_modules(db_session, group, {"mitglieder"})

    assert [
        entry.instrument_id for entry in membership_of(db_session, group, user).instruments
    ] == [instrument.id]


def test_pointing_an_area_at_another_group_moves_its_members(db_session: Session) -> None:
    """The memberships follow at once, not only with the next round or login (#1071)."""
    kapelle, jugend = make_club(db_session, "kapelle", "jugend")
    user, by_hand = make_user(db_session, "Erika Muster"), make_user(db_session, "Hans Beispiel")
    person = make_person(db_session, kapelle.account, "1", user=user)
    give_area(db_session, person, kapelle, day() - timedelta(days=3))
    other = make_person(db_session, kapelle.account, "2", user=by_hand)
    give_area(db_session, other, kapelle, day() - timedelta(days=3))
    add_member(db_session, kapelle, by_hand)
    sync_person(db_session, person)
    db_session.commit()
    area = area_of(db_session, kapelle)

    update_value(db_session, area, {"group_id": jugend.id})

    assert membership_of(db_session, kapelle, user) is None
    assert membership_of(db_session, jugend, user).source == MembershipSource.REGISTER
    # Whom the board took in stays
    assert membership_of(db_session, kapelle, by_hand).source == MembershipSource.MANUAL
    assert membership_of(db_session, jugend, by_hand).source == MembershipSource.REGISTER

    update_value(db_session, area, {"group_id": None})

    assert membership_of(db_session, jugend, user) is None
