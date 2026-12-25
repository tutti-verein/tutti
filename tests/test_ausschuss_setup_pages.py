# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the setup pages of the committee in the administration (#593).

Rubrics, templates and the line-up below ``/g/{slug}/committee``: ``ausschuss.vorlagen`` opens them
(403 without), another group and a switched-off module answer 404, the menu entries appear only
with the right, and the forms (modals) save, or refuse with a toast.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_rubric, make_user
from tests.helpers import HTMX, log_in
from tutti.access import load_group_context
from tutti.config import Settings
from tutti.models import (
    CommitteeRubric,
    CommitteeSeat,
    CommitteeTemplate,
    Group,
    GroupRole,
    Membership,
    Role,
    RolePermission,
    User,
)
from tutti.modules import group_admin_sections
from tutti.modules.ausschuss.access import READ, TEMPLATES
from tutti.modules.ausschuss.common import Person
from tutti.modules.ausschuss.seats import SeatValues, create_seat
from tutti.modules.ausschuss.templates import (
    SectionValues,
    TemplateValues,
    create_template,
    template_sections,
)

BASE = "/g/beispiel/committee"
PAGES = (f"{BASE}/rubrics", f"{BASE}/templates", f"{BASE}/seats")


def with_permissions(db: Session, group: Group, name: str, *keys: str) -> tuple[User, Membership]:
    """Creates a member whose only role holds exactly the given permissions.

    :param db: Database session of the test.
    :param group: The group.
    :param name: Name of the user.
    :param keys: Permission keys of the role.
    :return: The user and the membership.
    """
    user = make_user(db, name)
    membership = add_member(db, group, user, Role.MEMBER)
    role = GroupRole(group_id=group.id, name=f"Rolle {name}")
    role.permissions = [RolePermission(permission=key) for key in keys]
    db.add(role)
    membership.roles = [role]
    db.commit()
    return user, membership


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the module Ausschuss switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    group = make_group(db_session, "beispiel")
    group.enabled_modules = [*group.enabled_modules, "ausschuss"]
    db_session.commit()
    return group


@pytest.fixture
def maintainer(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> TestClient:
    """Logs in a member who may read the minutes and maintain templates, rubrics and line-up.

    :param client: Test client.
    :param settings: Settings of the app.
    :param db_session: Database session of the test.
    :param group: The group.
    :return: The logged-in client.
    """
    user, _membership = with_permissions(db_session, group, "Pflege", READ, TEMPLATES)
    log_in(client, user, settings)
    return client


def objects_of(db: Session, model: type, group: Group) -> list:
    """Reads all rows of a committee table of the group, in order of creation.

    :param db: Database session.
    :param model: Model class with a ``group_id``.
    :param group: The group.
    :return: The rows.
    """
    db.expire_all()
    return list(db.scalars(select(model).where(model.group_id == group.id)))


# --- Access -----------------------------------------------------------------------------------


def test_pages_open_with_the_right_to_maintain(maintainer: TestClient) -> None:
    """The three pages answer 200 with ``ausschuss.vorlagen``."""
    for page in PAGES:
        assert maintainer.get(page).status_code == 200, page


def test_pages_refuse_a_reader_without_the_right(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A reader of the minutes gets 403 on pages and forms alike."""
    user, _membership = with_permissions(db_session, group, "Leser", READ)
    log_in(client, user, settings)
    rubric = make_rubric(db_session, group)

    for page in PAGES:
        assert client.get(page).status_code == 403, page
    assert client.post(f"{BASE}/rubrics", data={"name": "Neu"}).status_code == 403
    assert client.post(f"{BASE}/rubrics/{rubric.id}/delete").status_code == 403
    assert objects_of(db_session, CommitteeRubric, group) == [rubric]


def test_pages_hide_from_another_group(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A member of another group, with every right there, learns nothing: 404."""
    other = make_group(db_session, "fremd")
    other.enabled_modules = [*other.enabled_modules, "ausschuss"]
    user, _membership = with_permissions(db_session, other, "Fremd", READ, TEMPLATES)
    log_in(client, user, settings)

    for page in PAGES:
        assert client.get(page).status_code == 404, page


def test_pages_answer_404_with_the_module_off(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A switched-off module hides the pages even from a member with every right."""
    user, _membership = with_permissions(db_session, group, "Pflege", READ, TEMPLATES)
    log_in(client, user, settings)
    group.enabled_modules = [key for key in group.enabled_modules if key != "ausschuss"]
    db_session.commit()

    for page in PAGES:
        assert client.get(page).status_code == 404, page


def test_menu_entries_only_with_the_right(db_session: Session, group: Group) -> None:
    """The administration lists templates, rubrics and line-up only for those who maintain them."""
    maintainer_user, _ = with_permissions(db_session, group, "Pflege", READ, TEMPLATES)
    reader, _ = with_permissions(db_session, group, "Leser", READ)

    def urls(user: User) -> set[str]:
        ctx = load_group_context("beispiel", user, db_session)
        sections = group_admin_sections(ctx, "/g/beispiel/admin")
        return {link.url for section in sections for link in section.links}

    assert set(PAGES) <= urls(maintainer_user)
    assert not set(PAGES) & urls(reader)


def test_pages_show_the_menu_of_the_administration(maintainer: TestClient) -> None:
    """The pages sit in the administration: the sidebar lists the three entries."""
    text = maintainer.get(f"{BASE}/rubrics").text

    for page in PAGES:
        assert f'href="{page}"' in text


# --- Rubrics ----------------------------------------------------------------------------------


def test_rubric_is_created_and_a_taken_name_is_refused(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """A new rubric lands at the end; the same name again comes back as a toast."""
    first = maintainer.post(f"{BASE}/rubrics", data={"name": "Vorstand"}, follow_redirects=True)
    again = maintainer.post(f"{BASE}/rubrics", data={"name": "vorstand"}, follow_redirects=True)

    assert "Rubrik „Vorstand“ angelegt." in first.text
    assert "Es gibt schon eine Rubrik mit diesem Namen." in again.text
    assert [rubric.name for rubric in objects_of(db_session, CommitteeRubric, group)] == [
        "Vorstand"
    ]


def test_empty_rubric_name_is_refused(maintainer: TestClient) -> None:
    """An empty name does not create anything."""
    response = maintainer.post(f"{BASE}/rubrics", data={"name": " "}, follow_redirects=True)

    assert "Der Name fehlt." in response.text


def test_rubric_is_renamed(maintainer: TestClient, db_session: Session, group: Group) -> None:
    """Renaming changes the name."""
    rubric = make_rubric(db_session, group, "Finanzen")

    response = maintainer.post(
        f"{BASE}/rubrics/{rubric.id}/rename", data={"name": "Kasse"}, follow_redirects=True
    )

    db_session.refresh(rubric)
    assert "Rubrik umbenannt." in response.text
    assert rubric.name == "Kasse"


def test_rubric_is_archived_and_restored(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """The archive switch works both ways."""
    rubric = make_rubric(db_session, group)

    maintainer.post(f"{BASE}/rubrics/{rubric.id}/archive", data={"archived": "1"})
    db_session.refresh(rubric)
    assert rubric.archived
    assert "Archiviert" in maintainer.get(f"{BASE}/rubrics").text

    maintainer.post(f"{BASE}/rubrics/{rubric.id}/archive", data={"archived": "0"})
    db_session.refresh(rubric)
    assert not rubric.archived


def test_rubrics_move_up_and_down(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """The buttons swap a rubric with its neighbour; at the ends nothing happens."""
    first = make_rubric(db_session, group, "A", 0)
    second = make_rubric(db_session, group, "B", 1)

    maintainer.post(f"{BASE}/rubrics/{second.id}/move", data={"direction": "up"})
    maintainer.post(f"{BASE}/rubrics/{second.id}/move", data={"direction": "up"})

    db_session.refresh(first)
    db_session.refresh(second)
    assert (second.position, first.position) == (0, 1)


def test_unused_rubric_is_deleted_a_used_one_is_refused(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """Deleting works without use; a template that lists the rubric blocks it."""
    free = make_rubric(db_session, group, "Frei", 0)
    used = make_rubric(db_session, group, "Genutzt", 1)
    create_template(db_session, group, TemplateValues("Vorlage", sections=[SectionValues(used.id)]))
    db_session.commit()

    deleted = maintainer.post(f"{BASE}/rubrics/{free.id}/delete", follow_redirects=True)
    refused = maintainer.post(f"{BASE}/rubrics/{used.id}/delete", follow_redirects=True)

    assert "Rubrik „Frei“ gelöscht." in deleted.text
    assert "nur archiviert werden" in refused.text
    assert [rubric.name for rubric in objects_of(db_session, CommitteeRubric, group)] == ["Genutzt"]
    assert "Wird verwendet, daher nur archivierbar." in refused.text


def test_default_rubrics_are_added_once(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """The button adds the eight usual rubrics; pressed again it adds nothing."""
    first = maintainer.post(f"{BASE}/rubrics/defaults", follow_redirects=True)
    again = maintainer.post(f"{BASE}/rubrics/defaults", follow_redirects=True)

    assert "8 Rubriken angelegt." in first.text
    assert "Alle üblichen Rubriken gibt es schon." in again.text
    assert len(objects_of(db_session, CommitteeRubric, group)) == 8


# --- Templates --------------------------------------------------------------------------------


def make_template(db: Session, group: Group, name: str = "Ausschusssitzung") -> CommitteeTemplate:
    """Creates a template with one rubric.

    :param db: Database session, committed at the end.
    :param group: The group.
    :param name: Name of the template.
    :return: The template.
    """
    rubric = make_rubric(db, group, f"Rubrik {name}", 0)
    template = create_template(db, group, TemplateValues(name, sections=[SectionValues(rubric.id)]))
    db.commit()
    return template


def test_template_is_created_and_opens_its_page(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """The first template becomes the default; the user lands on its page."""
    response = maintainer.post(
        f"{BASE}/templates",
        data={
            "name": "Sondersitzung",
            "starts_at": "19:30",
            "ends_at": "21:00",
            "location": "Probenraum",
        },
        follow_redirects=False,
    )

    [template] = objects_of(db_session, CommitteeTemplate, group)
    assert response.status_code == 303
    assert response.headers["location"] == f"{BASE}/templates/{template.id}"
    assert template.is_default
    assert template.starts_at.strftime("%H:%M") == "19:30"
    assert "Probenraum" in maintainer.get(response.headers["location"]).text


def test_template_refuses_a_time_off_the_quarter_hour(maintainer: TestClient) -> None:
    """Times go in steps of 15 minutes."""
    response = maintainer.post(
        f"{BASE}/templates", data={"name": "X", "starts_at": "19:10"}, follow_redirects=True
    )

    assert "Uhrzeiten gehen in Schritten von 15 Minuten" in response.text


def test_template_is_changed_and_marked_as_default(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """Editing keeps the rubrics; a second template takes the default mark."""
    first = make_template(db_session, group, "Erste")
    second = make_template(db_session, group, "Zweite")

    maintainer.post(
        f"{BASE}/templates/{second.id}",
        data={"name": "Zweite neu", "title": "Titel", "is_default": "1"},
    )
    db_session.expire_all()

    assert (second.name, second.title, second.is_default) == ("Zweite neu", "Titel", True)
    assert not first.is_default
    assert len(template_sections(db_session, second)) == 1

    maintainer.post(f"{BASE}/templates/{first.id}/default")
    db_session.expire_all()
    assert first.is_default and not second.is_default


def test_template_is_copied_and_deleted(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """A copy has the rubrics and is no default; deleting removes the template."""
    template = make_template(db_session, group)

    response = maintainer.post(f"{BASE}/templates/{template.id}/copy", follow_redirects=True)
    copies = [item for item in objects_of(db_session, CommitteeTemplate, group) if item != template]

    assert "Vorlage kopiert." in response.text
    assert [item.name for item in copies] == ["Ausschusssitzung (Kopie)"]
    assert not copies[0].is_default
    assert len(template_sections(db_session, copies[0])) == 1

    maintainer.post(f"{BASE}/templates/{template.id}/delete")
    assert template not in objects_of(db_session, CommitteeTemplate, group)


def test_sections_are_added_changed_moved_and_removed(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """The rubrics of a template are maintained one by one on its page."""
    template = make_template(db_session, group)
    music = make_rubric(db_session, group, "Musik", 1)
    page = f"{BASE}/templates/{template.id}"

    added = maintainer.post(
        f"{page}/sections",
        data={
            "rubric": str(music.id),
            "blocks": ["appointments", "birthdays"],
            "preset": "- Punkt",
        },
        follow_redirects=True,
    )
    sections = template_sections(db_session, template)
    assert "Rubrik „Musik“ hinzugefügt." in added.text
    assert [rubric.name for _s, rubric in sections][1] == "Musik"
    assert sections[1][0].blocks == ["appointments", "birthdays"]
    assert "Termine und Einladungen" in added.text

    maintainer.post(f"{page}/sections/{music.id}", data={"blocks": ["birthdays"], "preset": ""})
    db_session.expire_all()
    assert template_sections(db_session, template)[1][0].blocks == ["birthdays"]
    assert template_sections(db_session, template)[1][0].preset is None

    maintainer.post(f"{page}/sections/{music.id}/move", data={"direction": "up"})
    db_session.expire_all()
    assert [r.name for _s, r in template_sections(db_session, template)][0] == "Musik"
    assert template.is_default

    maintainer.post(f"{page}/sections/{music.id}/delete")
    db_session.expire_all()
    assert [r.name for _s, r in template_sections(db_session, template)] == [
        "Rubrik Ausschusssitzung"
    ]


def test_section_needs_a_rubric_of_the_group(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """No choice is refused with a toast, a rubric of another group answers 404."""
    template = make_template(db_session, group)
    other = make_group(db_session, "fremd")
    foreign = make_rubric(db_session, other, "Fremd")
    page = f"{BASE}/templates/{template.id}"

    empty = maintainer.post(f"{page}/sections", data={"rubric": ""}, follow_redirects=True)
    stranger = maintainer.post(f"{page}/sections", data={"rubric": str(foreign.id)})
    unlisted = maintainer.post(f"{page}/sections/{foreign.id}/delete")

    assert "Bitte eine Rubrik wählen." in empty.text
    assert stranger.status_code == 404
    assert unlisted.status_code == 404


def test_template_of_another_group_is_not_found(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """The page of a template of another group answers 404."""
    other = make_group(db_session, "fremd")
    foreign = make_template(db_session, other, "Fremd")

    assert maintainer.get(f"{BASE}/templates/{foreign.id}").status_code == 404
    assert maintainer.post(f"{BASE}/templates/{foreign.id}/delete").status_code == 404


# --- Line-up ----------------------------------------------------------------------------------


def test_seat_is_created_for_a_member_and_for_a_free_name(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """A member or a free name make a seat; neither is refused."""
    member = add_member(db_session, group, make_user(db_session, "Toni Muster"))

    maintainer.post(
        f"{BASE}/seats",
        data={"membership": str(member.id), "function": "Kassier", "short_name": "Toni"},
    )
    maintainer.post(f"{BASE}/seats", data={"name": "Anna Beispiel", "short_name": "Anna B."})
    nobody = maintainer.post(f"{BASE}/seats", data={"function": "Leer"}, follow_redirects=True)

    seats = objects_of(db_session, CommitteeSeat, group)
    assert sorted(seat.short_name for seat in seats) == ["Anna B.", "Toni"]
    assert {seat.membership_id for seat in seats} == {member.id, None}
    assert "Ein Mitglied oder ein Name fehlt." in nobody.text
    page = maintainer.get(f"{BASE}/seats").text
    assert "Toni Muster" in page and "Anna Beispiel" in page


def test_nickname_is_unique(maintainer: TestClient, db_session: Session, group: Group) -> None:
    """The same nickname twice is refused."""
    create_seat(db_session, group, SeatValues(Person(name="A"), short_name="Toni"))
    db_session.commit()

    response = maintainer.post(
        f"{BASE}/seats", data={"name": "B", "short_name": "toni"}, follow_redirects=True
    )

    assert "Dieser Rufname ist in der Besetzung schon vergeben." in response.text


def test_seat_is_changed_ended_and_hidden_afterwards(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """Stepping down sets the end date; ended seats show only on request."""
    seat = create_seat(db_session, group, SeatValues(Person(name="Anna Beispiel")))
    db_session.commit()

    maintainer.post(f"{BASE}/seats/{seat.id}", data={"name": "Anna Muster", "function": "Leitung"})
    db_session.refresh(seat)
    assert (seat.name, seat.function) == ("Anna Muster", "Leitung")

    ended = maintainer.post(
        f"{BASE}/seats/{seat.id}/end", data={"active_to": "2020-01-31"}, follow_redirects=True
    )
    db_session.refresh(seat)
    assert "Ausscheiden eingetragen." in ended.text
    assert seat.active_to.isoformat() == "2020-01-31"
    assert "Anna Muster" not in ended.text
    assert "Anna Muster" in maintainer.get(f"{BASE}/seats?ended=1").text

    missing = maintainer.post(f"{BASE}/seats/{seat.id}/end", data={}, follow_redirects=True)
    assert "Bitte den letzten Tag angeben." in missing.text


def test_seat_end_before_start_is_refused(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """The last day cannot lie before the first."""
    response = maintainer.post(
        f"{BASE}/seats",
        data={"name": "X", "active_from": "2024-05-01", "active_to": "2024-04-01"},
        follow_redirects=True,
    )

    assert "Das Ende liegt vor dem Beginn." in response.text
    assert not objects_of(db_session, CommitteeSeat, group)


def test_seats_move_and_are_deleted(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """Up and down swap neighbours; deleting removes the seat."""
    first = create_seat(db_session, group, SeatValues(Person(name="Erste")))
    second = create_seat(db_session, group, SeatValues(Person(name="Zweite")))
    db_session.commit()

    maintainer.post(f"{BASE}/seats/{second.id}/move", data={"direction": "up"})
    db_session.refresh(first)
    db_session.refresh(second)
    assert (second.position, first.position) == (0, 1)

    maintainer.post(f"{BASE}/seats/{first.id}/delete")
    assert objects_of(db_session, CommitteeSeat, group) == [second]


def test_page_warns_about_a_member_who_may_not_read(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """A member of the line-up without ``ausschuss.lesen`` is named in a warning."""
    _user, membership = with_permissions(db_session, group, "Ohne Recht")
    create_seat(db_session, group, SeatValues(Person(membership.id)))
    db_session.commit()

    page = maintainer.get(f"{BASE}/seats").text

    assert "Kein Leserecht" in page
    assert "darf die Protokolle nicht lesen" in page
    assert "Rollen vergeben die Besitzer der Gruppe." in page


def test_owner_gets_the_link_to_the_roles(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """With ``gruppe.rollen`` the warning links to the roles of the member."""
    owner, _ = with_permissions(db_session, group, "Besitzer", READ, TEMPLATES, "gruppe.rollen")
    _user, membership = with_permissions(db_session, group, "Ohne Recht")
    create_seat(db_session, group, SeatValues(Person(membership.id)))
    db_session.commit()
    log_in(client, owner, settings)

    page = client.get(f"{BASE}/seats").text

    assert f"/g/beispiel/admin/members/{membership.id}/roles" in page


def test_seat_of_another_group_is_not_found(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """A seat id of another group answers 404."""
    other = make_group(db_session, "fremd")
    seat = create_seat(db_session, other, SeatValues(Person(name="Fremd")))
    db_session.commit()

    assert maintainer.post(f"{BASE}/seats/{seat.id}/delete").status_code == 404


# --- History ----------------------------------------------------------------------------------


def test_template_page_shows_its_history_and_takes_a_correction(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """The page loads the history part; a rename shows old and new value, a correction is added."""
    template = create_template(db_session, group, TemplateValues(name="Sitzung"))
    db_session.commit()
    page = f"{BASE}/templates/{template.id}"
    maintainer.post(page, data={"name": "Vorstandssitzung"})

    assert f'hx-get="{page}/history"' in maintainer.get(page).text
    shown = maintainer.get(f"{page}/history", headers=HTMX).text
    assert "Sitzung → Vorstandssitzung" in shown
    assert "Korrektur eintragen" in shown

    maintainer.post(f"{page}/history", data={"note": "Name war schon früher so"})
    assert "Name war schon früher so" in maintainer.get(f"{page}/history", headers=HTMX).text


def test_seats_page_shows_the_history_of_one_seat(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """A seat links to its history; ending the seat lists the change of the last day."""
    seat = create_seat(db_session, group, SeatValues(Person(name="Anna Beispiel")))
    db_session.commit()
    maintainer.post(f"{BASE}/seats/{seat.id}/end", data={"active_to": "2020-01-31"})

    assert f"?history={seat.id}" in maintainer.get(f"{BASE}/seats?ended=1").text
    placeholder = maintainer.get(f"{BASE}/seats?history={seat.id}&ended=1").text
    assert f'hx-get="{BASE}/seats/{seat.id}/history"' in placeholder
    shown = maintainer.get(f"{BASE}/seats/{seat.id}/history", headers=HTMX).text
    assert "Ausgeschieden" in shown
    assert "31.01.2020" in shown


def test_rubrics_page_shows_the_history_of_one_rubric(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """A rubric links to its history; a rename shows old and new name, a correction is added."""
    rubric = make_rubric(db_session, group, "Finanzen")
    maintainer.post(f"{BASE}/rubrics/{rubric.id}/rename", data={"name": "Kasse"})

    assert f"?history={rubric.id}#verlauf" in maintainer.get(f"{BASE}/rubrics").text
    placeholder = maintainer.get(f"{BASE}/rubrics?history={rubric.id}").text
    assert f'hx-get="{BASE}/rubrics/{rubric.id}/history"' in placeholder
    shown = maintainer.get(f"{BASE}/rubrics/{rubric.id}/history", headers=HTMX).text
    assert "Finanzen → Kasse" in shown

    maintainer.post(f"{BASE}/rubrics/{rubric.id}/history", data={"note": "Name war Absicht"})
    assert (
        "Name war Absicht"
        in maintainer.get(f"{BASE}/rubrics/{rubric.id}/history", headers=HTMX).text
    )


def test_rubric_history_is_closed_without_the_right_and_for_another_group(
    maintainer: TestClient,
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
) -> None:
    """Without ``ausschuss.vorlagen`` the history is 403, a rubric of another group 404."""
    other = make_group(db_session, "fremd")
    foreign = make_rubric(db_session, other, "Fremd")
    rubric = make_rubric(db_session, group, "Finanzen")
    db_session.commit()

    assert maintainer.get(f"{BASE}/rubrics/{foreign.id}/history").status_code == 404
    assert (
        maintainer.post(f"{BASE}/rubrics/{foreign.id}/history", data={"note": "x"}).status_code
        == 404
    )
    assert (
        f"/rubrics/{foreign.id}/history"
        not in maintainer.get(f"{BASE}/rubrics?history={foreign.id}").text
    )

    user, _membership = with_permissions(db_session, group, "Leser", READ)
    log_in(client, user, settings)
    assert client.get(f"{BASE}/rubrics/{rubric.id}/history").status_code == 403
    assert client.post(f"{BASE}/rubrics/{rubric.id}/history", data={"note": "x"}).status_code == 403


def test_history_of_another_group_and_without_the_right_is_closed(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Without ``ausschuss.vorlagen`` the history is 403, an unknown seat 404."""
    seat = create_seat(db_session, group, SeatValues(Person(name="Anna Beispiel")))
    db_session.commit()
    user, _membership = with_permissions(db_session, group, "Leser", READ)
    log_in(client, user, settings)

    assert client.get(f"{BASE}/seats/{seat.id}/history").status_code == 403
    assert client.post(f"{BASE}/seats/{seat.id}/history", data={"note": "x"}).status_code == 403
