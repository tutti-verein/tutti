# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of taking a signed-in user into a group in one step (#1375).

Covers the shared function ``admission.admit`` (existing and new person, function with its role,
roles by hand, all or nothing, the rules of the single steps), the API routes
``/register/admissions``, the dialog on the member page and the hint in the user menu of an app
admin without a membership. All names are invented.
"""

import json
import re
from datetime import date
from html import unescape

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tests.register_link_helpers import area_of, give_area, make_club, make_person, membership_of
from tests.test_register_people_api import Env, env  # noqa: F401
from tutti.access import GroupContext
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.groups.role_admin import RoleError, RoleProblem, register_roles_of
from tutti.groups.roles import BOARD_KEY, COMMITTEE_KEY, standard_role
from tutti.models import (
    Group,
    GroupRole,
    MembershipSource,
    QuotaProfile,
    RegisterAreaPeriod,
    RegisterFunctionPeriod,
    RegisterPerson,
    RegisterStatusPeriod,
    RegisterValue,
    Role,
    RolePermission,
    StatusMeaning,
    User,
    ValueKind,
)
from tutti.modules import switch_modules
from tutti.modules.mitglieder import admission, membership_sync
from tutti.modules.mitglieder.access import READ, WRITE
from tutti.modules.mitglieder.admission import (
    Admission,
    NewPerson,
    admit,
    newcomers,
    people_without_login,
)
from tutti.modules.mitglieder.people import RegisterPersonError
from tutti.modules.mitglieder.user_link import UserLinkError
from tutti.permissions import GROUP_ADMIN, ROLES_ADMIN

KEEPER = frozenset({GROUP_ADMIN, READ, WRITE})
ADMISSIONS = "/api/v1/g/beispiel/register/admissions"
MEMBERS = "/g/kapelle/admin/members"


@pytest.fixture
def kapelle(db_session: Session) -> Group:
    """Creates the group ``kapelle`` of a club with the module on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    (group,) = make_club(db_session, "kapelle")
    return group


def context(db: Session, group: Group, *more: str) -> GroupContext:
    """Builds the context of somebody who may take people in.

    :param db: Database session.
    :param group: The group.
    :param more: Further rights.
    :return: The context.
    """
    user = make_user(db, "Mia Wart")
    membership = add_member(db, group, user, Role.MEMBER, extra_roles=())
    return GroupContext(group, user, membership, KEEPER | set(more))


def function_with(db: Session, group: Group, key: str) -> RegisterValue:
    """Creates a function that brings a standard role of the group.

    :param db: Database session.
    :param group: The group.
    :param key: Key of the role.
    :return: The function.
    """
    value = RegisterValue(
        account_id=group.account_id,
        kind=ValueKind.FUNCTION,
        name="Beisitz Probe",
        position=90,
        role_id=standard_role(db, group.id, key).id,
    )
    db.add(value)
    db.commit()
    return value


def names_of_roles(db: Session, group: Group, user: User) -> set[str | None]:
    """Reads the keys of the roles of a member.

    :param db: Database session.
    :param group: The group.
    :param user: The member.
    :return: The keys.
    """
    member = membership_of(db, group, user)
    assert member is not None
    return {role.key for role in member.roles}


def count(db: Session, model: type) -> int:
    """Counts the rows of a table.

    :param db: Database session.
    :param model: The model.
    :return: The number.
    """
    return db.scalar(select(func.count()).select_from(model)) or 0


def test_existing_person_joins_in_one_step(db_session: Session, kapelle: Group) -> None:
    """Area, login, function and role of an existing person are set together."""
    ctx = context(db_session, kapelle, ROLES_ADMIN)
    user = make_user(db_session, "Erika Muster")
    person = make_person(db_session, kapelle.account, "7")
    function = function_with(db_session, kapelle, COMMITTEE_KEY)
    editor = standard_role(db_session, kapelle.id, Role.EDITOR)

    done, member = admit(
        db_session,
        ctx,
        Admission(user.id, person_id=person.id, function_id=function.id, role_ids=[editor.id]),
    )
    db_session.commit()

    assert done.id == person.id
    assert person.user_id == user.id
    assert member.source == MembershipSource.REGISTER
    area = db_session.scalars(select(RegisterAreaPeriod)).one()
    assert (area.person_id, area.value_id, area.valid_from) == (
        person.id,
        area_of(db_session, kapelle).id,
        today(),
    )
    assert {COMMITTEE_KEY, Role.EDITOR} <= names_of_roles(db_session, kapelle, user)


def test_new_person_starts_with_status(db_session: Session, kapelle: Group) -> None:
    """A new person gets the values, the status and the membership."""
    ctx = context(db_session, kapelle)
    user = make_user(db_session, "Max Neu")
    active = db_session.scalars(
        select(RegisterValue).where(
            RegisterValue.account_id == kapelle.account_id,
            RegisterValue.meaning == StatusMeaning.ACTIVE,
        )
    ).first()
    assert active is not None
    new = NewPerson(
        {"first_name": "Max", "last_name": "Neu", "birth_date": date(1990, 5, 1)},
        {"initial_status_id": active.id},
    )
    person, _member = admit(db_session, ctx, Admission(user.id, new_person=new))
    db_session.commit()
    assert (person.first_name, person.last_name, person.user_id) == ("Max", "Neu", user.id)
    assert db_session.scalars(select(RegisterStatusPeriod)).one().value_id == active.id
    assert membership_of(db_session, kapelle, user) is not None


def test_running_area_is_not_started_twice(db_session: Session, kapelle: Group) -> None:
    """Somebody whose area runs already only gets the login."""
    ctx = context(db_session, kapelle)
    person = make_person(db_session, kapelle.account, "7")
    give_area(db_session, person, kapelle, date(2020, 1, 1))
    user = make_user(db_session, "Erika Muster")
    admit(db_session, ctx, Admission(user.id, person_id=person.id))
    db_session.commit()
    assert db_session.scalars(select(RegisterAreaPeriod)).one().valid_from == date(2020, 1, 1)
    assert membership_of(db_session, kapelle, user) is not None


def test_linked_login_needs_no_person(db_session: Session) -> None:
    """A login with a person joins a second group of the club without naming the person."""
    first, second = make_club(db_session, "kapelle", "jugend")
    ctx = context(db_session, second)
    user = make_user(db_session, "Erika Muster")
    person = make_person(db_session, first.account, "7", user=user)
    db_session.commit()
    assert [(n.user.id, n.person and n.person.id) for n in newcomers(db_session, ctx)] == [
        (user.id, person.id)
    ]
    done, member = admit(db_session, ctx, Admission(user.id))
    db_session.commit()
    assert done.id == person.id
    assert member.group_id == second.id
    # Another person than the linked one is refused
    other = make_person(db_session, first.account, "8", "Probe")
    ctx_first = context(db_session, first)
    with pytest.raises(RegisterPersonError) as caught:
        admit(db_session, ctx_first, Admission(user.id, person_id=other.id))
    assert (caught.value.status, caught.value.field) == (409, "person_id")


@pytest.mark.parametrize("both", [True, False])
def test_exactly_one_person_is_named(db_session: Session, kapelle: Group, both: bool) -> None:
    """Nobody is linked by name: without a choice, or with two, nothing happens."""
    ctx = context(db_session, kapelle)
    user = make_user(db_session, "Erika Muster")
    person = make_person(db_session, kapelle.account, "7")
    wanted = Admission(
        user.id,
        person_id=person.id if both else None,
        new_person=NewPerson({"first_name": "A", "last_name": "B"}) if both else None,
    )
    with pytest.raises(RegisterPersonError) as caught:
        admit(db_session, ctx, wanted)
    assert (caught.value.status, caught.value.field) == (422, "person_id")


def test_same_name_is_asked_for(db_session: Session, kapelle: Group) -> None:
    """A new person of a known name needs a confirmation, also without a birth date."""
    ctx = context(db_session, kapelle)
    known = make_person(db_session, kapelle.account, "7")
    db_session.commit()
    user = make_user(db_session, "Erika Muster")
    values = {"first_name": "erika", "last_name": "Muster"}
    with pytest.raises(RegisterPersonError) as caught:
        admit(db_session, ctx, Admission(user.id, new_person=NewPerson(values)))
    error = caught.value
    assert (error.status, error.api_code, error.field) == (
        409,
        "possible_duplicate",
        "person.confirm_duplicate",
    )
    assert [person.id for person in error.duplicates] == [known.id]
    db_session.rollback()
    confirmed = NewPerson(values, confirm_duplicate=True)
    person, _member = admit(db_session, ctx, Admission(user.id, new_person=confirmed))
    assert person.id != known.id


def test_roles_need_the_right(db_session: Session, kapelle: Group) -> None:
    """Without ``gruppe.rollen`` neither a role nor a function with a role can be given."""
    ctx = context(db_session, kapelle)
    user = make_user(db_session, "Erika Muster")
    person = make_person(db_session, kapelle.account, "7")
    function = function_with(db_session, kapelle, COMMITTEE_KEY)
    editor = standard_role(db_session, kapelle.id, Role.EDITOR)
    db_session.commit()
    ids = user.id, person.id, function.id, editor.id
    for more in ({"role_ids": [ids[3]]}, {"function_id": ids[2]}):
        with pytest.raises((RegisterPersonError, UserLinkError)) as caught:
            admit(db_session, ctx, Admission(ids[0], person_id=ids[1], **more))
        assert caught.value.status == 403
        db_session.rollback()
    assert count(db_session, RegisterAreaPeriod) == 0


def test_foreign_ids_are_unknown(db_session: Session, kapelle: Group) -> None:
    """Person, area, function and role of another club answer like unknown ones."""
    ctx = context(db_session, kapelle, ROLES_ADMIN)
    account = create_account(db_session, "Fremd", [make_user(db_session, "X")])
    foreign = make_group(db_session, "fremd", account=account)
    switch_modules(db_session, foreign, {"mitglieder"})
    stranger = make_person(db_session, account, "1")
    person = make_person(db_session, kapelle.account, "7")
    function = function_with(db_session, foreign, COMMITTEE_KEY)
    role = standard_role(db_session, foreign.id, Role.EDITOR)
    area = area_of(db_session, foreign)
    member = make_user(db_session, "Fremdes Mitglied")
    add_member(db_session, foreign, member, Role.MEMBER)
    user = make_user(db_session, "Erika Muster")
    db_session.commit()
    mine = {"person_id": person.id}
    cases = [
        (user.id, {"person_id": stranger.id}),
        (user.id, mine | {"area_id": area.id}),
        (user.id, mine | {"function_id": function.id}),
        (user.id, mine | {"role_ids": [role.id]}),
        (member.id, mine),
    ]
    for user_id, fields in cases:
        with pytest.raises(RegisterPersonError) as caught:
            admit(db_session, ctx, Admission(user_id, **fields))
        assert caught.value.status == 404, fields
        db_session.rollback()


def test_area_must_lead_into_the_group(db_session: Session) -> None:
    """The area of a sister group would take the person in there, not here."""
    first, second = make_club(db_session, "kapelle", "jugend")
    ctx = context(db_session, first)
    user = make_user(db_session, "Erika Muster")
    person = make_person(db_session, first.account, "7")
    db_session.commit()
    wanted = Admission(user.id, person_id=person.id, area_id=area_of(db_session, second).id)
    with pytest.raises(RegisterPersonError) as caught:
        admit(db_session, ctx, wanted)
    assert (caught.value.status, caught.value.field) == (422, "area_id")


def test_group_without_area(db_session: Session, kapelle: Group) -> None:
    """A group no area leads to takes nobody in, and says why."""
    ctx = context(db_session, kapelle)
    area_of(db_session, kapelle).archived = True
    user = make_user(db_session, "Erika Muster")
    person = make_person(db_session, kapelle.account, "7")
    db_session.commit()
    with pytest.raises(RegisterPersonError) as caught:
        admit(db_session, ctx, Admission(user.id, person_id=person.id))
    assert (caught.value.status, caught.value.field) == (422, "area_id")


def test_member_limit_holds(
    db_session: Session, kapelle: Group, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """At the member limit nobody is taken in, whether the login has a person or not."""
    ctx = context(db_session, kapelle)
    full = settings.model_copy(update={"quotas_enabled": True})
    # The sync after a new period reads the settings of the process, in the app the same ones
    monkeypatch.setattr(membership_sync, "_process_settings", lambda: full)
    profile = QuotaProfile(name="Klein", max_members=1)
    db_session.add(profile)
    db_session.flush()
    kapelle.account.quota_profile_id = profile.id
    user = make_user(db_session, "Erika Muster")
    person = make_person(db_session, kapelle.account, "7")
    db_session.commit()
    ids = user.id, person.id
    for linked in (False, True):
        if linked:
            db_session.get_one(RegisterPerson, ids[1]).user_id = ids[0]
            db_session.commit()
        with pytest.raises(UserLinkError) as caught:
            admit(db_session, ctx, Admission(ids[0], person_id=ids[1]), full)
        assert caught.value.api_code == "limit_reached"
        db_session.rollback()


def test_people_who_left_are_not_offered(db_session: Session, kapelle: Group) -> None:
    """The list for the dialog has nobody with a login and nobody who left."""
    ctx = context(db_session, kapelle)
    stays = make_person(db_session, kapelle.account, "1", "Bleibt")
    gone = make_person(db_session, kapelle.account, "2", "Fort")
    make_person(db_session, kapelle.account, "3", "Dabei", make_user(db_session))
    left = db_session.scalars(
        select(RegisterValue).where(
            RegisterValue.account_id == kapelle.account_id,
            RegisterValue.meaning == StatusMeaning.LEFT,
        )
    ).first()
    assert left is not None
    db_session.add(
        RegisterStatusPeriod(person_id=gone.id, value_id=left.id, valid_from=date(2020, 1, 1))
    )
    db_session.commit()
    assert [person.id for person in people_without_login(db_session, ctx)] == [stays.id]


def test_api_lists_and_admits(env: Env) -> None:  # noqa: F811
    """The list names the newcomer, the request creates everything, then the list is empty."""
    env.give(BOARD_KEY)
    user = make_user(env.db, "Max Neu")
    found = env.client.get(ADMISSIONS, headers=env.headers, params={"email": user.email})
    assert found.status_code == 200, found.text
    assert found.json() == [
        {"id": str(user.id), "display_name": "Max Neu", "email": user.email, "person": None}
    ]
    body = {
        "user_id": str(user.id),
        "email": user.email,
        "person": {"first_name": "Max", "last_name": "Neu"},
        "role_ids": [str(standard_role(env.db, env.group.id, Role.EDITOR).id)],
    }
    answer = env.client.post(ADMISSIONS, headers=env.headers, json=body)
    assert answer.status_code == 201, answer.text
    made = answer.json()
    assert made["person"]["last_name"] == "Neu"
    assert made["member"]["display_name"] == "Max Neu"
    assert Role.EDITOR in names_of_roles(env.db, env.group, user)
    again = env.client.post(ADMISSIONS, headers=env.headers, json=body)
    assert again.status_code == 409
    assert again.json()["detail"]["code"] == "already_exists"


def test_api_saves_nothing_when_a_part_fails(env: Env) -> None:  # noqa: F811
    """A wrong role undoes the person, the area and the link."""
    env.give(BOARD_KEY)
    user = make_user(env.db, "Max Neu")
    before = count(env.db, RegisterPerson)
    body = {
        "user_id": str(user.id),
        "email": user.email,
        "person": {"first_name": "Max", "last_name": "Neu"},
        "function_id": str(user.id),
    }
    answer = env.client.post(ADMISSIONS, headers=env.headers, json=body)
    assert answer.status_code == 404, answer.text
    env.db.expire_all()
    assert count(env.db, RegisterPerson) == before
    assert count(env.db, RegisterAreaPeriod) == 0
    assert membership_of(env.db, env.group, user) is None


@pytest.mark.parametrize("key", ["mitglieder", COMMITTEE_KEY, None])
def test_api_needs_both_rights(env: Env, key: str | None) -> None:  # noqa: F811
    """Keeping the card index alone is not enough to take somebody into the group."""
    env.give(key)
    user = make_user(env.db, "Max Neu")
    assert env.client.get(ADMISSIONS, headers=env.headers).status_code == 403
    body = {"user_id": str(user.id), "person": {"last_name": "Neu"}}
    assert env.client.post(ADMISSIONS, headers=env.headers, json=body).status_code == 403


def test_api_asks_for_the_address_of_strangers(env: Env) -> None:  # noqa: F811
    """With several clubs a waiting user shows up, and joins, only by exact address (#1125)."""
    env.give(BOARD_KEY)
    user = make_user(env.db, "Max Neu")
    assert env.client.get(ADMISSIONS, headers=env.headers).json() == []
    found = env.client.get(ADMISSIONS, headers=env.headers, params={"email": user.email})
    assert [entry["id"] for entry in found.json()] == [str(user.id)]
    body = {"user_id": str(user.id), "person": {"last_name": "Neu"}}
    assert env.client.post(ADMISSIONS, headers=env.headers, json=body).status_code == 404


def button_of(page: str, name: str) -> dict:
    """Reads what the button of a newcomer brings into the dialog.

    :param page: HTML of the member page.
    :param name: Display name of the newcomer.
    :return: ``values`` and ``parts``.
    """
    match = re.search(
        r'data-bs-target="#admission-modal"[^>]*data-values="([^"]*)"[^>]*data-parts="(\w+)"[^>]*>'
        rf"(?:(?!</button>).)*{re.escape(name)}",
        page,
        re.S,
    )
    assert match, "no button"
    return {"values": json.loads(unescape(match[1])), "parts": match[2]}


def test_page_shows_newcomers_with_the_dialog(
    client: TestClient, db_session: Session, settings: Settings, kapelle: Group
) -> None:
    """The member page of a managed group offers the dialog, filled per user."""
    board = make_user(db_session, "Mia Wart")
    add_member(db_session, kapelle, board, Role.MEMBER, extra_roles=(BOARD_KEY,))
    make_person(db_session, kapelle.account, "12", "Ohnelogin")
    function_with(db_session, kapelle, COMMITTEE_KEY)
    user = make_user(db_session, "Hans von Neu")
    db_session.commit()
    log_in(client, board, settings)
    page = client.get(MEMBERS).text
    assert "Angemeldet, aber nicht in der Gruppe" in page
    button = button_of(page, "Hans von Neu")
    assert button == {
        "values": {"user_id": str(user.id), "first_name": "Hans", "last_name": "von Neu"},
        "parts": "choose",
    }
    assert "Erika Ohnelogin (Nr. 12)" in page
    assert "Beisitz Probe (Rolle Ausschuss)" in page
    assert "js/register-admission.js" in page
    assert 'name="query" value="q=Hans&amp;role="' in client.get(f"{MEMBERS}?q=Hans&role=").text
    # Everybody becomes "Mitglied" anyway, so the dialog does not offer it
    member_role = standard_role(db_session, kapelle.id, Role.MEMBER)
    assert f'id="admission-role-{member_role.id}"' not in page


def test_page_takes_in_and_refuses_at_the_field(
    client: TestClient, db_session: Session, settings: Settings, kapelle: Group
) -> None:
    """A known name comes back to the dialog with the hits, the confirmed form goes through."""
    board = make_user(db_session, "Mia Wart")
    add_member(db_session, kapelle, board, Role.MEMBER, extra_roles=(BOARD_KEY,))
    make_person(db_session, kapelle.account, "12")
    user = make_user(db_session, "Erika Muster")
    db_session.commit()
    log_in(client, board, settings)
    form = {
        "user_id": str(user.id),
        "email": user.email,
        "person_id": "new",
        "first_name": "Erika",
        "last_name": "Muster",
        "area_id": str(area_of(db_session, kapelle).id),
        "query": "q=Erika&role=",
    }
    url = "/g/kapelle/register/admissions"
    refused = client.post(url, data=form, follow_redirects=False)
    assert refused.status_code == 303
    # The page the dialog was opened on with its search, modal-retry.js compares path and query
    assert refused.headers["location"] == f"{MEMBERS}?q=Erika&role="
    page = client.get(refused.headers["location"]).text
    assert "Erika Muster (Nr. 12)" in page
    assert 'data-field="confirm_duplicate"' in page
    assert membership_of(db_session, kapelle, user) is None
    done = client.post(url, data=form | {"confirm_duplicate": "1"}, follow_redirects=False)
    assert done.headers["location"] == MEMBERS
    assert "Erika Muster aufgenommen." in client.get(MEMBERS).text
    assert membership_of(db_session, kapelle, user) is not None


def test_page_without_the_right_to_edit_people(
    client: TestClient, db_session: Session, settings: Settings, kapelle: Group
) -> None:
    """A group admin who may not change people sees who waits, but no dialog and no people."""
    role = GroupRole(group_id=kapelle.id, name="Gruppenpflege")
    role.permissions = [RolePermission(permission=GROUP_ADMIN)]
    admin = make_user(db_session, "Adam Admin")
    member = add_member(db_session, kapelle, admin, Role.MEMBER, extra_roles=())
    member.roles.append(role)
    make_person(db_session, kapelle.account, "12", "Ohnelogin")
    user = make_user(db_session, "Max Neu")
    db_session.commit()
    log_in(client, admin, settings)
    page = client.get(MEMBERS).text
    assert "Max Neu" in page
    assert "admission-modal" not in page
    assert "Ohnelogin" not in page
    refused = client.post(
        "/g/kapelle/register/admissions", data={"user_id": str(user.id), "person_id": "new"}
    )
    assert refused.status_code == 403


def test_page_of_a_group_without_area(
    client: TestClient, db_session: Session, settings: Settings, kapelle: Group
) -> None:
    """Without an area the page says what is missing instead of offering the dialog."""
    board = make_user(db_session, "Mia Wart")
    add_member(db_session, kapelle, board, Role.MEMBER, extra_roles=(BOARD_KEY,))
    area_of(db_session, kapelle).archived = True
    make_user(db_session, "Max Neu")
    db_session.commit()
    log_in(client, board, settings)
    page = client.get(MEMBERS).text
    assert "noch keinen Bereich in der Kartei" in page
    assert "admission-modal" not in page


def test_user_menu_tells_an_admin_without_membership(
    client: TestClient, db_session: Session, settings: Settings, kapelle: Group
) -> None:
    """An app admin outside the group learns why there is no profile, a member does not."""
    admin = make_user(db_session, "Ada Admin", is_admin=True)
    log_in(client, admin, settings)
    hint = "Ein Profil gehört zu einer Mitgliedschaft."
    page = client.get(MEMBERS).text
    assert hint in page
    assert f'href="{MEMBERS}#newcomers-heading"' in page
    add_member(db_session, kapelle, admin, Role.MEMBER)
    page = client.get(MEMBERS).text
    assert hint not in page
    assert 'href="/g/kapelle/profile"' in page


def test_role_by_hand_outlives_the_function(db_session: Session, kapelle: Group) -> None:
    """A role chosen by hand counts as given by hand, also when the function brings it too."""
    ctx = context(db_session, kapelle, ROLES_ADMIN)
    user = make_user(db_session, "Erika Muster")
    person = make_person(db_session, kapelle.account, "7")
    function = function_with(db_session, kapelle, COMMITTEE_KEY)
    committee = standard_role(db_session, kapelle.id, COMMITTEE_KEY)
    _person, member = admit(
        db_session,
        ctx,
        Admission(user.id, person_id=person.id, function_id=function.id, role_ids=[committee.id]),
    )
    db_session.commit()
    assert committee in member.roles
    assert committee.id not in register_roles_of(db_session, [member.id]).get(member.id, set())


def test_a_role_deleted_meanwhile_is_refused(
    db_session: Session, kapelle: Group, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A role that is gone when the lock is there answers at its field, not with an error page."""
    ctx = context(db_session, kapelle, ROLES_ADMIN)
    user = make_user(db_session, "Erika Muster")
    person = make_person(db_session, kapelle.account, "7")
    editor = standard_role(db_session, kapelle.id, Role.EDITOR)
    db_session.commit()

    def gone(*_args: object) -> None:
        """Refuses like ``set_member_roles`` for a role it does not find."""
        raise RoleError(RoleProblem.UNKNOWN_ROLE, "role_ids.0")

    monkeypatch.setattr(admission, "set_member_roles", gone)
    with pytest.raises(RegisterPersonError) as caught:
        admit(db_session, ctx, Admission(user.id, person_id=person.id, role_ids=[editor.id]))
    assert (caught.value.status, caught.value.field) == (422, "role_ids")


def test_function_period_starts_today(db_session: Session, kapelle: Group) -> None:
    """A function chosen in the dialog runs from today."""
    ctx = context(db_session, kapelle, ROLES_ADMIN)
    user = make_user(db_session, "Erika Muster")
    person = make_person(db_session, kapelle.account, "7")
    function = function_with(db_session, kapelle, COMMITTEE_KEY)
    admit(db_session, ctx, Admission(user.id, person_id=person.id, function_id=function.id))
    db_session.commit()
    period = db_session.scalars(select(RegisterFunctionPeriod)).one()
    assert (period.value_id, period.valid_from, period.valid_to) == (function.id, today(), None)
