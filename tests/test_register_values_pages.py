# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the admin page "Wertelisten" of the member records (#710).

The page /g/{slug}/register/values shows one tab per list with the usage of each value; whoever
holds ``mitglieder.einrichten``
adds, renames, links, moves, archives and deletes values. A value in use cannot be deleted and the
refusal names the number, a value of another club answers 404, and without the right the page
answers 403. Names are invented.
"""

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.groups.roles import COMMITTEE_KEY, standard_role
from tutti.models import (
    Group,
    GroupRole,
    Membership,
    RegisterPerson,
    RegisterStatusPeriod,
    RegisterValue,
    Role,
    StatusMeaning,
    User,
    ValueKind,
)
from tutti.modules import switch_modules

PAGE = "/g/beispiel/register/values"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the module on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    made = make_group(db_session, "beispiel")
    switch_modules(db_session, made, {"mitglieder"})
    return made


@pytest.fixture
def keeper(db_session: Session, group: Group, client: TestClient, settings: Settings) -> User:
    """Creates a member with the module role "Mitgliederwart" and logs them in.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :param client: Test client.
    :param settings: Settings of the app.
    :return: The member.
    """
    user = make_user(db_session, "Mia")
    add_member(db_session, group, user, Role.MEMBER, extra_roles=("mitglieder",))
    log_in(client, user, settings)
    return user


def value(db: Session, group: Group, kind: ValueKind, name: str) -> RegisterValue:
    """Loads a value of the club by name.

    :param db: Database session.
    :param group: A group of the club.
    :param kind: The list.
    :param name: Its name.
    :return: The value, fresh from the database.
    """
    db.expire_all()
    return db.scalars(
        select(RegisterValue).where(
            RegisterValue.account_id == group.account_id,
            RegisterValue.kind == kind,
            RegisterValue.name == name,
        )
    ).one()


def post(client: TestClient, path: str, **data: str):
    """Posts a form without following the redirect.

    :param client: Test client.
    :param path: Path to post to.
    :param data: Form fields.
    :return: The response.
    """
    return client.post(path, data=data, follow_redirects=False)


def test_page_shows_the_tabs_and_defaults(client: TestClient, keeper: User) -> None:
    """Each list has a tab; the default statuses and their usage appear."""
    page = client.get(PAGE)
    assert page.status_code == 200
    for label in ("Status", "Bereiche", "Funktionen", "Qualifikationen", "Beziehungsarten"):
        assert label in page.text
    assert "Noch nicht verwendet" in page.text
    assert client.get(f"{PAGE}?kind=function").status_code == 200
    assert client.get(f"{PAGE}?kind=qualification").status_code == 200
    assert client.get(f"{PAGE}?kind=unknown").status_code in (404, 422)


def test_create_value_appends_and_refuses_a_taken_name(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A new value lands in the list; the same name again comes back as a refusal."""
    done = post(client, PAGE, kind="relation", name="  Patenkind ")
    assert done.status_code == 303
    assert done.headers["location"].startswith(f"{PAGE}?kind=relation")
    assert "Patenkind" in client.get(f"{PAGE}?kind=relation").text
    created = value(db_session, group, ValueKind.RELATION, "Patenkind")

    clash = post(client, PAGE, kind="relation", name="patenkind")
    assert clash.status_code == 303
    assert "schon" in client.get(clash.headers["location"]).text
    assert (
        len(
            db_session.scalars(
                select(RegisterValue).where(RegisterValue.name.ilike("patenkind"))
            ).all()
        )
        == 1
    )
    assert created.position >= 0


def test_area_links_a_group_of_the_club_only(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """An area may point at a group of the account; a group of another club is refused."""
    other = make_group(db_session, "zweite", account=group.account)
    foreign = make_group(
        db_session,
        "fremd",
        account=create_account(db_session, "Fremd", [make_user(db_session, "X")]),
    )
    done = post(client, PAGE, kind="area", name="Jugend", group_id=str(other.id))
    assert done.status_code == 303
    assert value(db_session, group, ValueKind.AREA, "Jugend").group_id == other.id
    assert other.name in client.get(f"{PAGE}?kind=area").text

    post(client, PAGE, kind="area", name="Fremdbereich", group_id=str(foreign.id))
    assert (
        db_session.scalars(
            select(RegisterValue).where(RegisterValue.name == "Fremdbereich")
        ).first()
        is None
    )
    post(client, PAGE, kind="area", name="Kaputt", group_id="kein-id")
    assert (
        db_session.scalars(select(RegisterValue).where(RegisterValue.name == "Kaputt")).first()
        is None
    )


def make_board(db: Session, group: Group, user: User) -> None:
    """Gives a member the board role, which holds ``gruppe.rollen``.

    :param db: Database session.
    :param group: Group of the membership.
    :param user: The member.
    """
    membership = db.scalars(
        select(Membership).where(Membership.user_id == user.id, Membership.group_id == group.id)
    ).one()
    membership.roles = [*membership.roles, standard_role(db, group.id, "board")]
    db.commit()


def test_function_links_a_role_and_edit_changes_it(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A function takes a role of a group of the club; editing renames it and removes the link."""
    make_board(db_session, group, keeper)
    role = GroupRole(group_id=group.id, name="Vereinsrolle")
    db_session.add(role)
    db_session.commit()
    post(client, PAGE, kind="function", name="Zeugwart", role_id=str(role.id))
    created = value(db_session, group, ValueKind.FUNCTION, "Zeugwart")
    assert created.role_id == role.id
    assert "Vereinsrolle" in client.get(f"{PAGE}?kind=function").text

    post(client, f"{PAGE}/{created.id}", name="Zeugmeister", role_id="")
    renamed = value(db_session, group, ValueKind.FUNCTION, "Zeugmeister")
    assert renamed.id == created.id
    assert renamed.role_id is None


def test_rename_keeps_the_usage(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Renaming a status in use changes it for the periods, which point at the id."""
    status = value(db_session, group, ValueKind.STATUS, "Aktiv")
    person = RegisterPerson(account_id=group.account_id, member_number="900")
    db_session.add(person)
    db_session.flush()
    db_session.add(
        RegisterStatusPeriod(person_id=person.id, value_id=status.id, valid_from=date(2020, 1, 1))
    )
    db_session.commit()

    assert post(client, f"{PAGE}/{status.id}", name="Aktiv (neu)").status_code == 303
    assert value(db_session, group, ValueKind.STATUS, "Aktiv (neu)").id == status.id
    assert "1 Verwendung" in client.get(PAGE).text


def test_edit_keeps_and_changes_the_meaning_of_a_status(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The dialog shows what a status means; an unknown meaning is refused (#1066)."""
    gone = value(db_session, group, ValueKind.STATUS, "Ausgetreten")
    assert '<option value="left" selected>' in client.get(PAGE).text
    path = f"{PAGE}/{gone.id}"
    assert post(client, path, name="Austritt", meaning="left").status_code == 303
    assert value(db_session, group, ValueKind.STATUS, "Austritt").meaning == StatusMeaning.LEFT
    post(client, path, name="Austritt", meaning="nonsense")
    assert value(db_session, group, ValueKind.STATUS, "Austritt").meaning == StatusMeaning.LEFT
    # A page opened before the select existed sends no meaning and must not clear one
    post(client, path, name="Fort")
    assert value(db_session, group, ValueKind.STATUS, "Fort").meaning == StatusMeaning.LEFT
    post(client, path, name="Pause", meaning="none")
    assert value(db_session, group, ValueKind.STATUS, "Pause").meaning is None
    assert '<option value="none" selected>' in client.get(PAGE).text
    post(client, PAGE, kind="status", name="Ausgetreten", meaning="none")
    assert value(db_session, group, ValueKind.STATUS, "Ausgetreten").meaning is None
    gone = value(db_session, group, ValueKind.STATUS, "Ausgetreten")
    db_session.delete(gone)
    db_session.commit()
    post(client, PAGE, kind="status", name="Ausgetreten", meaning="")
    assert value(db_session, group, ValueKind.STATUS, "Ausgetreten").meaning == StatusMeaning.LEFT
    post(client, PAGE, kind="status", name="Weg", meaning="deceased")
    assert value(db_session, group, ValueKind.STATUS, "Weg").meaning == StatusMeaning.DECEASED


def test_archive_and_restore(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Archiving hides a value from new choices and shows it set apart; restoring undoes it."""
    status = value(db_session, group, ValueKind.STATUS, "Aktiv")
    post(client, f"{PAGE}/{status.id}/archive", archived="1")
    assert value(db_session, group, ValueKind.STATUS, "Aktiv").archived is True
    assert "Archiviert" in client.get(PAGE).text
    post(client, f"{PAGE}/{status.id}/archive", archived="0")
    assert value(db_session, group, ValueKind.STATUS, "Aktiv").archived is False


def test_move_swaps_with_the_neighbour(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Up and down change the order; at the ends nothing moves."""
    rows = list(
        db_session.scalars(
            select(RegisterValue)
            .where(
                RegisterValue.account_id == group.account_id,
                RegisterValue.kind == ValueKind.STATUS,
            )
            .order_by(RegisterValue.position, RegisterValue.name)
        )
    )
    first, second = rows[0], rows[1]
    post(client, f"{PAGE}/{second.id}/move", direction="up")
    db_session.expire_all()
    assert second.position < first.position
    post(client, f"{PAGE}/{second.id}/move", direction="down")
    db_session.expire_all()
    assert first.position < second.position
    assert post(client, f"{PAGE}/{first.id}/move", direction="up").status_code == 303
    db_session.expire_all()
    assert first.position < second.position


def test_delete_unused_and_refuse_used(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """An unused value goes; a value in use stays and the message names the count."""
    post(client, PAGE, kind="relation", name="Onkel")
    unused = value(db_session, group, ValueKind.RELATION, "Onkel")
    assert post(client, f"{PAGE}/{unused.id}/delete").status_code == 303
    assert db_session.get(RegisterValue, unused.id) is None

    status = value(db_session, group, ValueKind.STATUS, "Aktiv")
    person = RegisterPerson(account_id=group.account_id, member_number="901")
    db_session.add(person)
    db_session.flush()
    db_session.add(
        RegisterStatusPeriod(person_id=person.id, value_id=status.id, valid_from=date(2020, 1, 1))
    )
    db_session.commit()
    refused = post(client, f"{PAGE}/{status.id}/delete")
    assert refused.status_code == 303
    assert "1-mal verwendet" in client.get(refused.headers["location"]).text
    assert db_session.get(RegisterValue, status.id) is not None


def test_foreign_value_answers_404(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A value of another club cannot be touched through this group."""
    foreign = make_group(
        db_session,
        "fremd",
        account=create_account(db_session, "Fremd", [make_user(db_session, "Y")]),
    )
    switch_modules(db_session, foreign, {"mitglieder"})
    other = value(db_session, foreign, ValueKind.STATUS, "Aktiv")
    for suffix in ("", "/archive", "/move", "/delete"):
        assert post(client, f"{PAGE}/{other.id}{suffix}", name="X").status_code == 404


def test_rights_and_module_switch(
    client: TestClient,
    db_session: Session,
    group: Group,
    settings: Settings,
) -> None:
    """Reading without the setup right is 403 also for the committee, and a module off is 404."""
    user = make_user(db_session, "Ada")
    add_member(db_session, group, user, Role.MEMBER, extra_roles=(COMMITTEE_KEY,))
    log_in(client, user, settings)
    assert client.get(PAGE).status_code == 403
    assert post(client, PAGE, kind="status", name="Neu").status_code == 403
    status = value(db_session, group, ValueKind.STATUS, "Aktiv")
    assert post(client, f"{PAGE}/{status.id}/delete").status_code == 403

    plain = make_user(db_session, "Ben")
    add_member(db_session, group, plain, Role.MEMBER)
    log_in(client, plain, settings)
    assert client.get(PAGE).status_code == 403

    keeper = make_user(db_session, "Kim")
    add_member(db_session, group, keeper, Role.MEMBER, extra_roles=("mitglieder",))
    log_in(client, keeper, settings)
    assert client.get(PAGE).status_code == 200
    group.enabled_modules = []
    db_session.commit()
    assert client.get(PAGE).status_code == 404


def test_role_choices_and_links_need_the_right_to_manage_roles(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Without gruppe.rollen the page offers no role, a forged link is refused, removing works."""
    role = GroupRole(group_id=group.id, name="Vereinsrolle")
    own = GroupRole(group_id=group.id, name="Schon verknuepft")
    db_session.add_all([role, own])
    db_session.commit()
    db_session.add(
        RegisterValue(
            account_id=group.account_id,
            kind=ValueKind.FUNCTION,
            name="Altamt",
            position=99,
            role_id=own.id,
        )
    )
    db_session.commit()
    page = client.get(f"{PAGE}?kind=function").text
    assert "Vereinsrolle" not in page
    # The role a function has already stays visible, so the form does not drop it
    assert "Schon verknuepft" in page

    refused = post(client, PAGE, kind="function", name="Zeugwart", role_id=str(role.id))
    assert refused.status_code == 303
    assert "gruppe" not in refused.headers["location"]
    assert (
        db_session.scalars(select(RegisterValue).where(RegisterValue.name == "Zeugwart")).first()
        is None
    )

    old = value(db_session, group, ValueKind.FUNCTION, "Altamt")
    post(client, f"{PAGE}/{old.id}", name="Altamt", role_id=str(own.id))
    assert value(db_session, group, ValueKind.FUNCTION, "Altamt").role_id == own.id
    post(client, f"{PAGE}/{old.id}", name="Altamt", role_id=str(role.id))
    assert value(db_session, group, ValueKind.FUNCTION, "Altamt").role_id == own.id
    post(client, f"{PAGE}/{old.id}", name="Altamt", role_id="")
    assert value(db_session, group, ValueKind.FUNCTION, "Altamt").role_id is None

    make_board(db_session, group, keeper)
    assert "Vereinsrolle" in client.get(f"{PAGE}?kind=function").text
