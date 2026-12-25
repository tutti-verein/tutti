# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the checklists of the organisation module (#447).

Covers the services (lists at project and work package, a package of another project, items with
person and quarter-hour time, timed items placed by time, ticking with day and person, a tick
that stays, resetting, moving, copying without ticks, deleting a package keeps its lists), the
pages (section on the project page, the checklist page, ticking by htmx and without, the forms
with errors at the field, the print view with boxes), the rights (members read but only tick
their own items through "Meine Aufgaben", not in a closed project, 404 for another group) and the
same through the API.
"""

from datetime import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_project, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.models import (
    Group,
    Membership,
    PlanningChecklist,
    PlanningChecklistItem,
    PlanningProject,
    ProjectStatus,
    Role,
)
from tutti.modules.organisation.checklists import (
    ChecklistValues,
    ItemValues,
    checklists,
    copy_checklist,
    create_checklist,
    create_item,
    items,
    move_checklist,
    move_item,
    progress_of,
    reset_checklist,
    set_item_checked,
    update_item,
)
from tutti.modules.organisation.service import (
    PackageValues,
    Person,
    PlanningError,
    create_package,
    delete_package,
    set_project_status,
)

ORG = "/g/beispiel/organisation"
API = "/api/v1/g/beispiel/organisation"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the module Organisation switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel")
    created.enabled_modules = [*created.enabled_modules, "organisation"]
    db_session.commit()
    return created


@pytest.fixture
def project(db_session: Session, group: Group) -> PlanningProject:
    """Creates a project of the group.

    :param db_session: Database session.
    :param group: The group.
    :return: The project.
    """
    return make_project(db_session, group, "Sommerfest Beispielstadt")


def join(db: Session, group: Group, name: str, role: Role = Role.MEMBER) -> Membership:
    """Adds a new user to the group.

    :param db: Database session.
    :param group: The group.
    :param name: Display name.
    :param role: Level in the group.
    :return: The membership.
    """
    return add_member(db, group, make_user(db, name), role)


def make_list(
    db: Session, project: PlanningProject, name: str = "Packliste", *entries: ItemValues
) -> PlanningChecklist:
    """Creates a checklist with items and commits.

    :param db: Database session.
    :param project: The project.
    :param name: Name of the list.
    :param entries: Its items.
    :return: The checklist.
    """
    group = db.get(Group, project.group_id)
    created = create_checklist(db, group, project, ChecklistValues(name=name), entries)
    db.commit()
    return created


def titles(db: Session, checklist: PlanningChecklist) -> list[str]:
    """Reads the titles of a list in their order.

    :param db: Database session.
    :param checklist: The checklist.
    :return: The titles.
    """
    return [item.title for item in items(db, checklist)]


# --- Services -----------------------------------------------------------------------------------


def test_checklist_with_items_person_and_time(db_session: Session, group: Group, project) -> None:
    """Items keep their order, a member's name and a free-text name are stored."""
    member = join(db_session, group, "Max Muster")
    packing = make_list(
        db_session,
        project,
        "Packliste",
        ItemValues(title="Kabeltrommel", assignee=Person(membership_id=member.id)),
        ItemValues(title="Kasse", assignee=Person(name="Erika Beispiel")),
    )

    entries = items(db_session, packing)
    assert [item.title for item in entries] == ["Kabeltrommel", "Kasse"]
    assert entries[0].assignee_name == "Max Muster"
    assert entries[1].assignee_membership_id is None
    assert entries[1].assignee_name == "Erika Beispiel"
    assert checklists(db_session, project) == [packing]


def test_timed_items_are_placed_by_time(db_session: Session, group: Group, project) -> None:
    """A new timed item goes before the first later one, an untimed one to the end."""
    run = make_list(
        db_session,
        project,
        "Ablauf",
        ItemValues(title="Einlass", at_time=time(14, 0)),
        ItemValues(title="Fassanstich", at_time=time(15, 0)),
    )
    create_item(db_session, group, run, ItemValues(title="Soundcheck", at_time=time(13, 30)))
    create_item(db_session, group, run, ItemValues(title="Abbau"))
    create_item(db_session, group, run, ItemValues(title="Begrüßung", at_time=time(14, 30)))

    assert titles(db_session, run) == [
        "Soundcheck",
        "Einlass",
        "Begrüßung",
        "Fassanstich",
        "Abbau",
    ]


def test_timed_item_follows_the_last_earlier_one_after_a_manual_move(
    db_session: Session, group: Group, project
) -> None:
    """After moving by hand a new timed item goes behind the last earlier one, not to the end."""
    run = make_list(
        db_session,
        project,
        "Ablauf",
        ItemValues(title="Einlass", at_time=time(14, 0)),
        ItemValues(title="Fassanstich", at_time=time(15, 0)),
        ItemValues(title="Kasse zählen"),
    )
    move_item(db_session, items(db_session, run)[0], 1)
    create_item(db_session, group, run, ItemValues(title="Kassensturz", at_time=time(22, 0)))
    create_item(db_session, group, run, ItemValues(title="Aufbau", at_time=time(10, 0)))

    assert titles(db_session, run) == [
        "Aufbau",
        "Fassanstich",
        "Einlass",
        "Kassensturz",
        "Kasse zählen",
    ]


def test_changed_time_moves_the_item(db_session: Session, group: Group, project) -> None:
    """Changing the time puts the item at its new place."""
    run = make_list(
        db_session,
        project,
        "Ablauf",
        ItemValues(title="A", at_time=time(10, 0)),
        ItemValues(title="B", at_time=time(11, 0)),
    )
    first = items(db_session, run)[0]
    update_item(db_session, group, first, ItemValues(title="A", at_time=time(12, 0)))

    assert titles(db_session, run) == ["B", "A"]


def test_time_off_the_quarter_hour_and_empty_title_are_refused(
    db_session: Session, group: Group, project
) -> None:
    """Times go in steps of 15 minutes, an item needs a text."""
    packing = make_list(db_session, project)

    with pytest.raises(PlanningError) as off_grid:
        create_item(db_session, group, packing, ItemValues(title="X", at_time=time(14, 10)))
    with pytest.raises(PlanningError) as empty:
        create_item(db_session, group, packing, ItemValues(title="  "))

    assert off_grid.value.field == "at_time"
    assert empty.value.field == "title"


def test_member_of_another_group_is_refused(db_session: Session, group: Group, project) -> None:
    """A responsible member must belong to the group."""
    other = make_group(db_session, "andere")
    stranger = add_member(db_session, other, make_user(db_session, "Fremd"))
    packing = make_list(db_session, project)

    with pytest.raises(PlanningError) as refused:
        create_item(
            db_session,
            group,
            packing,
            ItemValues(title="X", assignee=Person(membership_id=stranger.id)),
        )

    assert refused.value.field == "assignee"


def test_package_must_belong_to_the_project(db_session: Session, group: Group, project) -> None:
    """A checklist hangs at a package of its own project only."""
    other_project = make_project(db_session, group, "Herbstkonzert")
    package = create_package(db_session, group, other_project, PackageValues(name="Bühne"))
    db_session.commit()

    with pytest.raises(PlanningError) as refused:
        create_checklist(
            db_session, group, project, ChecklistValues(name="Aufbau", package_id=package.id)
        )

    assert refused.value.field == "package_id"


def test_deleting_a_package_keeps_its_checklists(
    db_session: Session, group: Group, project
) -> None:
    """The list stays in the project without a package."""
    package = create_package(db_session, group, project, PackageValues(name="Aufbau"))
    build = create_checklist(
        db_session, group, project, ChecklistValues(name="Aufbau", package_id=package.id)
    )
    db_session.commit()

    delete_package(db_session, package)
    db_session.commit()
    db_session.refresh(build)

    assert build.package_id is None


def test_tick_remembers_day_and_person_and_reset_clears(
    db_session: Session, group: Group, project
) -> None:
    """A tick stores when and by whom, a second tick keeps it, reset clears every tick."""
    first_user = join(db_session, group, "Max").user
    second_user = join(db_session, group, "Ella").user
    packing = make_list(db_session, project, "Packliste", ItemValues(title="A"), ItemValues("B"))
    item = items(db_session, packing)[0]

    set_item_checked(db_session, item, True, first_user)
    ticked_at, ticked_by = item.checked_at, item.checked_by_id
    set_item_checked(db_session, item, True, second_user)
    progress = progress_of(db_session, [packing.id])[packing.id]
    cleared = reset_checklist(db_session, packing)

    assert ticked_at is not None and ticked_by == first_user.id
    assert progress.checked == 1 and progress.total == 2 and not progress.complete
    assert cleared == 1 and item.checked_at is None and item.checked_by_id is None


def test_move_checklist_and_item(db_session: Session, group: Group, project) -> None:
    """Lists and items change their place."""
    first = make_list(db_session, project, "Erste", ItemValues("A"), ItemValues("B"))
    second = make_list(db_session, project, "Zweite")

    move_checklist(db_session, second, 0)
    move_item(db_session, items(db_session, first)[1], 0)

    assert [each.name for each in checklists(db_session, project)] == ["Zweite", "Erste"]
    assert titles(db_session, first) == ["B", "A"]


def test_copy_has_no_ticks(db_session: Session, group: Group, project) -> None:
    """A copy (for templates, #448) keeps items, people and times but no ticks."""
    member = join(db_session, group, "Max")
    source = make_list(
        db_session,
        project,
        "Ablauf",
        ItemValues(title="Einlass", at_time=time(14, 0), assignee=Person(membership_id=member.id)),
    )
    set_item_checked(db_session, items(db_session, source)[0], True, member.user)
    target = make_project(db_session, group, "Sommerfest nächstes Jahr")

    copy = copy_checklist(db_session, group, source, target)
    copied = items(db_session, copy)[0]

    assert copy.project_id == target.id and copy.name == "Ablauf"
    assert copied.at_time == time(14, 0) and copied.assignee_membership_id == member.id
    assert copied.checked_at is None


# --- Pages --------------------------------------------------------------------------------------


def test_project_page_lists_checklists_with_progress(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """Members see the lists and their progress, but no button to add one."""
    packing = make_list(db_session, project, "Packliste", ItemValues("A"), ItemValues("B"))
    set_item_checked(db_session, items(db_session, packing)[0], True, None)
    db_session.commit()
    log_in(client, join(db_session, group, "Max").user, settings)

    page = client.get(f"{ORG}/projects/{project.id}")

    section = page.text.split('id="checklisten"')[1].split("</section>")[0]
    assert "Packliste" in section and "1 von 2 abgehakt" in section
    assert "/checklists/new" not in section


def test_editor_builds_ticks_and_resets_a_checklist(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """Create, add items, tick by htmx and without, edit, reset, print, delete."""
    editor = join(db_session, group, "Ella", Role.EDITOR)
    log_in(client, editor.user, settings)

    form = client.get(f"{ORG}/projects/{project.id}/checklists/new")
    created = client.post(
        f"{ORG}/projects/{project.id}/checklists",
        data={"name": "Ablauf am Festtag"},
        follow_redirects=False,
    )
    run = db_session.scalar(select(PlanningChecklist))
    client.post(
        f"{ORG}/checklists/{run.id}/items",
        data={"title": "Einlass", "at_time": "14:00", "assignee_name": "Jugendgruppe"},
    )
    bad = client.post(f"{ORG}/checklists/{run.id}/items", data={"title": "X", "at_time": "14:05"})
    item = db_session.scalar(select(PlanningChecklistItem))
    ticked = client.post(
        f"{ORG}/checklist-items/{item.id}/check",
        data={"checked": "true", "view": "checklist"},
        headers={"HX-Request": "true"},
    )
    db_session.refresh(item)
    ticked_by = item.checked_by_id
    page = client.get(f"{ORG}/checklists/{run.id}")
    printed = client.get(f"{ORG}/checklists/{run.id}/print")
    unticked = client.post(
        f"{ORG}/checklist-items/{item.id}/check",
        data={"checked": "false", "view": "checklist"},
        follow_redirects=False,
    )
    db_session.refresh(item)
    unticked_at = item.checked_at
    edit = client.get(f"{ORG}/checklist-items/{item.id}/edit")
    changed = client.post(
        f"{ORG}/checklist-items/{item.id}",
        data={"title": "Einlass und Kasse", "at_time": "13:45"},
        follow_redirects=False,
    )
    set_item_checked(db_session, item, True, None)
    db_session.commit()
    reset = client.post(f"{ORG}/checklists/{run.id}/reset", follow_redirects=False)
    db_session.refresh(item)
    deleted = client.post(f"{ORG}/checklists/{run.id}/delete", follow_redirects=False)

    assert form.status_code == 200
    assert created.status_code == 303 and created.headers["location"].endswith(str(run.id))
    assert bad.status_code == 400 and "15 Minuten" in bad.text
    assert ticked.status_code == 200 and ticked.text.lstrip().startswith("<li")
    assert 'aria-pressed="true"' in ticked.text and "von Ella" in ticked.text
    # htmx gives the focus back to the element with the same id in the new row (#1103)
    assert ticked.text.count(f'<button id="item-check-{item.id}"') == 1
    assert ticked_by == editor.user_id
    assert "14:00" in page.text and "Jugendgruppe" in page.text
    assert printed.status_code == 200 and 'class="tick is-checked"' in printed.text
    assert "data-print-base" in printed.text
    assert unticked.status_code == 303 and unticked_at is None
    assert edit.status_code == 200 and 'value="14:00"' in edit.text
    assert changed.status_code == 303 and item.title == "Einlass und Kasse"
    assert reset.status_code == 303 and item.checked_at is None
    assert deleted.status_code == 303
    assert db_session.scalars(select(PlanningChecklistItem)).all() == []


def test_checklist_form_shows_errors_at_the_field(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """An empty name comes back as 400 with the message."""
    log_in(client, join(db_session, group, "Ella", Role.EDITOR).user, settings)

    response = client.post(f"{ORG}/projects/{project.id}/checklists", data={"name": " "})

    assert response.status_code == 400
    assert "Der Name fehlt." in response.text


def test_member_ticks_only_own_items_through_mine(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """A plain member ticks their own item, not another's, and sees it under "Meine Aufgaben"."""
    member = join(db_session, group, "Max")
    other = join(db_session, group, "Ella")
    packing = make_list(
        db_session,
        project,
        "Packliste",
        ItemValues(title="Kasse", assignee=Person(membership_id=member.id)),
        ItemValues(title="Zelt", assignee=Person(membership_id=other.id)),
    )
    own, foreign = items(db_session, packing)
    log_in(client, member.user, settings)

    page = client.get(f"{ORG}/checklists/{packing.id}")
    mine = client.get(f"{ORG}/mine")
    via_write = client.post(f"{ORG}/checklist-items/{own.id}/check", data={"checked": "true"})
    ticked = client.post(
        f"{ORG}/mine/checklist-items/{own.id}/check",
        data={"checked": "true", "view": "mine"},
        headers={"HX-Request": "true"},
    )
    not_mine = client.post(
        f"{ORG}/mine/checklist-items/{foreign.id}/check", data={"checked": "true"}
    )
    db_session.refresh(own)
    db_session.refresh(foreign)

    assert page.status_code == 200
    assert f"/mine/checklist-items/{own.id}/check" in page.text
    assert f"checklist-items/{foreign.id}/check" not in page.text
    assert 'id="checklisten"' in mine.text and "Kasse" in mine.text and "Zelt" not in mine.text
    assert via_write.status_code == 403
    assert ticked.status_code == 200 and own.checked_by_id == member.user_id
    assert not_mine.status_code == 404 and foreign.checked_at is None


def test_member_cannot_tick_in_a_closed_project(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """A finished project is not changed any more by members."""
    member = join(db_session, group, "Max")
    packing = make_list(
        db_session,
        project,
        "Packliste",
        ItemValues(title="Kasse", assignee=Person(membership_id=member.id)),
    )
    set_project_status(db_session, project, ProjectStatus.DONE, None)
    db_session.commit()
    item = items(db_session, packing)[0]
    log_in(client, member.user, settings)

    response = client.post(
        f"{ORG}/mine/checklist-items/{item.id}/check",
        data={"checked": "true", "view": "mine"},
        follow_redirects=False,
    )
    db_session.refresh(item)

    page = client.get(f"{ORG}/checklists/{packing.id}")

    assert response.status_code == 303 and item.checked_at is None
    assert f"/mine/checklist-items/{item.id}/check" not in page.text
    assert "Kasse" in page.text


def test_member_cannot_write_checklists(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """A plain member gets 403 on the forms and actions of the organisers."""
    packing = make_list(db_session, project, "Packliste", ItemValues("A"))
    item = items(db_session, packing)[0]
    log_in(client, join(db_session, group, "Max").user, settings)

    for url in (
        f"{ORG}/projects/{project.id}/checklists/new",
        f"{ORG}/checklists/{packing.id}/edit",
        f"{ORG}/checklist-items/{item.id}/edit",
    ):
        assert client.get(url).status_code == 403, url
    for url in (
        f"{ORG}/projects/{project.id}/checklists",
        f"{ORG}/checklists/{packing.id}",
        f"{ORG}/checklists/{packing.id}/reset",
        f"{ORG}/checklists/{packing.id}/delete",
        f"{ORG}/checklists/{packing.id}/items",
        f"{ORG}/checklist-items/{item.id}",
        f"{ORG}/checklist-items/{item.id}/delete",
    ):
        assert client.post(url, data={"name": "x", "title": "x"}).status_code == 403, url


def test_checklist_of_another_group_is_404(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """An editor of one group gets 404 for the list and item of another."""
    other = make_group(db_session, "andere")
    other.enabled_modules = [*other.enabled_modules, "organisation"]
    db_session.commit()
    foreign = make_list(db_session, make_project(db_session, other, "Fremd"), "F", ItemValues("A"))
    item = items(db_session, foreign)[0]
    log_in(client, join(db_session, group, "Ella", Role.EDITOR).user, settings)

    assert client.get(f"{ORG}/checklists/{foreign.id}").status_code == 404
    assert client.get(f"{ORG}/checklists/{foreign.id}/print").status_code == 404
    assert client.post(f"{ORG}/checklist-items/{item.id}/check").status_code == 404
    assert client.post(f"{ORG}/checklists/{foreign.id}/delete").status_code == 404


# --- API ----------------------------------------------------------------------------------------


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Lets the app verify tokens against a fake identity provider.

    :param app: App under test.
    :param settings: Settings of the app.
    :return: The fake provider that signs the tokens.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


def test_api_checklists(
    db_session: Session, group: Group, project, client: TestClient, idp: FakeIdp
) -> None:
    """Create with items, add, tick, change, reset and delete."""
    api_member(db_session, group, Role.EDITOR)
    headers = bearer(idp.token())

    created = client.post(
        f"{API}/projects/{project.id}/checklists",
        json={
            "name": "Ablauf",
            "items": [{"title": "Einlass", "at_time": "14:00"}, {"title": "Abbau"}],
        },
        headers=headers,
    )
    checklist_id = created.json()["id"]
    added = client.post(
        f"{API}/checklists/{checklist_id}/items",
        json={"title": "Soundcheck", "at_time": "13:30", "assignee_name": "Technik"},
        headers=headers,
    )
    item_id = added.json()["id"]
    off_grid = client.post(
        f"{API}/checklists/{checklist_id}/items",
        json={"title": "X", "at_time": "13:20"},
        headers=headers,
    )
    ticked = client.post(f"{API}/checklist-items/{item_id}/check", json={}, headers=headers)
    listed = client.get(f"{API}/projects/{project.id}/checklists", headers=headers)
    changed = client.patch(
        f"{API}/checklist-items/{item_id}", json={"title": "Soundcheck Bühne"}, headers=headers
    )
    renamed = client.patch(
        f"{API}/checklists/{checklist_id}", json={"name": "Ablauf Samstag"}, headers=headers
    )
    reset = client.post(f"{API}/checklists/{checklist_id}/reset", headers=headers)
    item_list = client.get(f"{API}/checklists/{checklist_id}/items", headers=headers)
    removed = client.delete(f"{API}/checklist-items/{item_id}", headers=headers)
    gone = client.delete(f"{API}/checklists/{checklist_id}", headers=headers)

    assert created.status_code == 201 and created.json()["total"] == 2
    assert added.status_code == 201 and added.json()["position"] == 0
    assert off_grid.status_code == 422
    assert ticked.json()["checked"] is True and ticked.json()["checked_by_name"]
    assert listed.json()[0]["checked"] == 1
    assert [each["title"] for each in listed.json()[0]["items"]] == [
        "Soundcheck",
        "Einlass",
        "Abbau",
    ]
    assert changed.json()["assignee_name"] == "Technik"
    assert renamed.json()["name"] == "Ablauf Samstag"
    assert reset.json()["checked"] == 0
    assert len(item_list.json()) == 3
    assert removed.status_code == 204 and gone.status_code == 204


def test_api_member_reads_and_ticks_only_own_items(
    db_session: Session, group: Group, project, client: TestClient, idp: FakeIdp
) -> None:
    """A plain member reads lists, gets 403 on writing and ticks own items through /mine."""
    membership = api_member(db_session, group)
    headers = bearer(idp.token())
    packing = make_list(
        db_session,
        project,
        "Packliste",
        ItemValues(title="Kasse", assignee=Person(membership_id=membership.id)),
        ItemValues(title="Zelt"),
    )
    own, other = items(db_session, packing)

    listed = client.get(f"{API}/projects/{project.id}/checklists", headers=headers)
    denied = client.post(f"{API}/checklist-items/{own.id}/check", json={}, headers=headers)
    created = client.post(
        f"{API}/projects/{project.id}/checklists", json={"name": "X"}, headers=headers
    )
    ticked = client.post(f"{API}/mine/checklist-items/{own.id}/check", json={}, headers=headers)
    not_mine = client.post(f"{API}/mine/checklist-items/{other.id}/check", json={}, headers=headers)
    mine = client.get(f"{API}/mine", headers=headers)

    assert listed.status_code == 200
    assert denied.status_code == 403 and created.status_code == 403
    assert ticked.status_code == 200 and ticked.json()["checked"] is True
    assert ticked.json()["checklist_name"] == "Packliste"
    assert not_mine.status_code == 404
    assert [each["title"] for each in mine.json()["checklist_items"]] == ["Kasse"]


def test_api_member_cannot_tick_in_a_closed_project(
    db_session: Session, group: Group, project, client: TestClient, idp: FakeIdp
) -> None:
    """Ticking an own item of a finished project answers 422 and changes nothing."""
    membership = api_member(db_session, group)
    packing = make_list(
        db_session,
        project,
        "Packliste",
        ItemValues(title="Kasse", assignee=Person(membership_id=membership.id)),
    )
    set_project_status(db_session, project, ProjectStatus.DONE, None)
    db_session.commit()
    item = items(db_session, packing)[0]

    response = client.post(
        f"{API}/mine/checklist-items/{item.id}/check", json={}, headers=bearer(idp.token())
    )
    db_session.refresh(item)

    assert response.status_code == 409 and item.checked_at is None


def test_api_checklist_of_another_group_is_404(
    db_session: Session, group: Group, client: TestClient, idp: FakeIdp
) -> None:
    """A list and item of another group answer 404 to an editor."""
    api_member(db_session, group, Role.EDITOR)
    headers = bearer(idp.token())
    other = make_group(db_session, "andere")
    foreign = make_list(db_session, make_project(db_session, other, "Fremd"), "F", ItemValues("A"))
    item = items(db_session, foreign)[0]

    assert client.get(f"{API}/checklists/{foreign.id}", headers=headers).status_code == 404
    assert (
        client.post(f"{API}/checklist-items/{item.id}/check", json={}, headers=headers).status_code
        == 404
    )
