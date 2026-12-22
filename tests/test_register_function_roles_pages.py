# SPDX-License-Identifier: AGPL-3.0-or-later
"""Page tests of the roles that functions of the card index give (#714).

The badge "aus Mitgliederverwaltung" on the role page, the fixed checkbox on the roles of a member,
the hidden "Entfernen" for register members, the hint for a role that stays, and leaving a group
whose membership the card index keeps. All names are invented.
"""

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.factories import add_member, make_user
from tests.helpers import log_in
from tests.register_link_helpers import membership_of
from tests.test_register_function_roles import Setup, day
from tutti.config import Settings
from tutti.groups.roles import standard_role
from tutti.models import Group, MembershipSource, Role
from tutti.modules.mitglieder.membership_sync import sync_person


def started(db: Session) -> Setup:
    """Builds the club with a running function that gave the member its role.

    :param db: Database session of the test.
    :return: The setup.
    """
    env = Setup(db)
    env.hold()
    sync_person(db, env.person)
    db.commit()
    return env


def test_the_role_page_badges_the_member_and_hides_remove(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    env = started(db_session)
    membership = membership_of(db_session, env.group, env.user)
    manual_user = make_user(db_session, "Hans Beispiel")
    manual = add_member(db_session, env.group, manual_user, Role.MEMBER, extra_roles=())
    manual.roles.append(env.role)
    db_session.commit()
    log_in(client, env.owner, settings)
    base = f"/g/{env.group.slug}/admin/roles/{env.role.id}"

    page = client.get(base).text

    assert page.count("aus Mitgliederverwaltung") == 1
    assert f"/g/{env.group.slug}/register/people/{env.person.id}" in page
    assert f"{base}/members/{membership.id}/delete" not in page
    assert f"{base}/members/{manual.id}/delete" in page


def test_the_member_roles_page_shows_the_register_role_checked_and_disabled(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    env = started(db_session)
    membership = membership_of(db_session, env.group, env.user)
    log_in(client, env.owner, settings)

    page = client.get(f"/g/{env.group.slug}/admin/members/{membership.id}/roles").text

    box = page.split(f'id="role-{env.role.id}"')[1].split(">")[0]
    assert "checked" in box and "disabled" in box
    assert page.count("kommt aus einer Funktion in der Mitgliederverwaltung") == 1


def test_the_members_page_hides_remove_for_register_members(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    env = started(db_session)
    membership = membership_of(db_session, env.group, env.user)
    manual = add_member(
        db_session, env.group, make_user(db_session, "Hans Beispiel"), Role.MEMBER, extra_roles=()
    )
    db_session.commit()
    log_in(client, env.owner, settings)

    page = client.get(f"/g/{env.group.slug}/admin/members").text

    assert f"/admin/members/{membership.id}/remove" not in page
    assert f"/admin/members/{manual.id}/remove" in page
    assert "Kommt aus der Mitgliederverwaltung" in page


def test_the_person_sheet_shows_a_role_that_stays(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    env = Setup(db_session)
    board = standard_role(db_session, env.group.id, "board")
    chair = env.make_function("1. Vorsitzende(r)", board)
    db_session.delete(membership_of(db_session, env.group, env.owner))
    period = env.hold(chair)
    db_session.commit()
    sync_person(db_session, env.person)
    period.valid_to = day() - timedelta(days=1)
    sync_person(db_session, env.person)
    keeper = make_user(db_session, "Mia Wart")
    add_member(db_session, env.group, keeper, Role.MEMBER, extra_roles=("mitglieder",))
    db_session.commit()
    log_in(client, keeper, settings)

    page = client.get(f"/g/{env.group.slug}/register/people/{env.person.id}").text

    assert "bleibt in Kapelle" in page and "alert-warning" in page


def test_a_register_member_cannot_leave_the_group(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    env = started(db_session)
    log_in(client, env.user, settings)
    profile = f"/g/{env.group.slug}/profile"
    message = "bitte wende dich an den Mitgliederwart"

    page = client.get(profile).text
    refused = client.post(f"/g/{env.group.slug}/leave", follow_redirects=True)

    assert f"/g/{env.group.slug}/leave" not in page and message in page
    assert message in refused.text
    assert membership_of(db_session, env.group, env.user) is not None


def test_a_manual_member_still_leaves_the_group(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    env = started(db_session)
    user = make_user(db_session, "Hans Beispiel")
    member = add_member(db_session, env.group, user, Role.MEMBER, extra_roles=())
    assert member.source == MembershipSource.MANUAL
    db_session.commit()
    log_in(client, user, settings)

    response = client.post(f"/g/{env.group.slug}/leave", follow_redirects=False)

    assert response.status_code == 303
    assert membership_of(db_session, env.group, user) is None
    assert isinstance(env.group, Group)


def test_the_person_sheet_notes_the_role_a_function_gives(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    env = started(db_session)
    env.make_function("Beisitzer(in)", None)
    env.hold(env.make_function("Beisitzer(in)", None))
    keeper = make_user(db_session, "Mia Wart")
    add_member(db_session, env.group, keeper, Role.MEMBER, extra_roles=("mitglieder",))
    db_session.commit()
    log_in(client, keeper, settings)

    page = client.get(f"/g/{env.group.slug}/register/people/{env.person.id}").text

    assert page.count("gibt Rolle Kasse in Kapelle") == 1
