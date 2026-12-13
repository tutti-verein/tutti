# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the links of a project to the inventory and the score archive (#453).

Covers the service (reserving items with checks of period and units, hints when an item is out,
in repair or reserved twice, the checklist "Material", moving with the project, copies and
templates without reservations and links, setlists linked once), the pages (project page with its
sections, reservation form, setlist link) and the API below ``/api/v1/g/{slug}/organisation``, with
the rights: changes need ``organisation.schreiben`` (403), another group or a module that is off or
not readable answers 404. Groups are invented (Beispielstadt, Musterhausen).
"""

import uuid
from datetime import date, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import (
    add_member,
    make_group,
    make_inventory_item,
    make_project,
    make_setlist,
    make_user,
)
from tests.helpers import log_in
from tutti.access import GroupContext, load_group_context
from tutti.clock import today
from tutti.config import Settings
from tutti.i18n import LANGUAGE_COOKIE
from tutti.loans.service import issue_loan, loan_kind_for
from tutti.models import (
    Group,
    InventoryItem,
    InventoryMaintenance,
    PlanningChecklist,
    PlanningChecklistItem,
    PlanningProject,
    PlanningReference,
    PlanningReservation,
    Role,
    User,
)
from tutti.models.inventory import MaintenanceKind, MaintenanceStatus
from tutti.modules.organisation.blueprint import Assignment
from tutti.modules.organisation.module_links import (
    ReservationValues,
    add_reference,
    create_reservation,
    material_checklist,
    reference_rows,
    reservation_rows,
    update_reservation,
)
from tutti.modules.organisation.plan_templates import (
    copy_project,
    project_from_template,
    save_as_template,
    shift_project,
)
from tutti.modules.organisation.service import PlanningError

ITEM = "inventar.item"
SETLIST = "noten.setlist"
ORG = "/g/beispiel/organisation"
API = "/api/v1/g/beispiel/organisation"


def start() -> date:
    """Returns the first day of the planned event, 20 days ahead, computed at call time."""
    return today() + timedelta(days=20)


def end() -> date:
    """Returns the last day of the planned event, a day after ``start()``."""
    return start() + timedelta(days=1)


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Connects the app to a fake identity provider.

    :param app: App under test.
    :param settings: Settings of the app.
    :return: The fake IdP.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with inventory and organisation switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "inventar", "organisation"]
    db_session.commit()
    return created


@pytest.fixture
def keeper(db_session: Session, group: Group) -> User:
    """A member with every standard role.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    user = make_user(db_session, "Vera Vorstand")
    add_member(db_session, group, user, Role.EDITOR)
    return user


@pytest.fixture
def member(db_session: Session, group: Group) -> User:
    """A plain member, who reads projects, items and setlists but changes nothing.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    user = make_user(db_session, "Mia Mitglied")
    add_member(db_session, group, user, Role.MEMBER)
    return user


@pytest.fixture
def ctx(db_session: Session, group: Group, keeper: User) -> GroupContext:
    """The context of the keeper.

    :param db_session: Database session of the test.
    :param group: The group.
    :param keeper: The keeper.
    :return: The context.
    """
    return load_group_context(group.slug, keeper, db_session)


@pytest.fixture
def project(db_session: Session, group: Group) -> PlanningProject:
    """The summer festival in twenty days.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The project.
    """
    return make_project(db_session, group, "Sommerfest Beispielstadt", event_starts_on=start())


@pytest.fixture
def tent(db_session: Session, group: Group) -> InventoryItem:
    """A tent of the group.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The item.
    """
    return make_inventory_item(db_session, group, "Festzelt", number="Z-01")


def values(item: InventoryItem, **changes: object) -> ReservationValues:
    """Builds the values of a reservation of an item over the festival.

    :param item: The item.
    :param changes: Fields that replace the defaults.
    :return: The values.
    """
    fields: dict[str, object] = {
        "kind": ITEM,
        "object_id": item.id,
        "starts_on": start(),
        "ends_on": end(),
    }
    fields.update(changes)
    return ReservationValues(**fields)  # type: ignore[arg-type]


def auth(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the token header of a user.

    :param idp: Fake IdP that signs the token.
    :param user: User to act as.
    :return: Authorization header.
    """
    return bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))


# --- Service: reservations ------------------------------------------------------------------------


def test_create_checks_object_period_and_units(
    db_session: Session, group: Group, ctx: GroupContext, project: PlanningProject, tent
) -> None:
    """Unknown or foreign item, reversed or too long period and units of a single item fail."""
    other = make_group(db_session, "musterhausen", "Brassband Musterhausen")
    foreign = make_inventory_item(db_session, other, "Fremdes Zelt")
    chairs = make_inventory_item(db_session, group, "Stuhl", area="clothing", quantity=20)
    wrong = [
        (values(tent, object_id=None), "object_id"),
        (values(foreign), "object_id"),
        (values(tent, object_id=uuid.uuid4()), "object_id"),
        (values(tent, ends_on=start() - timedelta(days=1)), "ends_on"),
        (values(tent, ends_on=start() + timedelta(days=400)), "ends_on"),
        (values(tent, quantity=2), "quantity"),
        (values(chairs, quantity=21), "quantity"),
    ]

    for entered, field in wrong:
        with pytest.raises(PlanningError) as caught:
            create_reservation(db_session, ctx, project, entered)
        assert caught.value.field == field

    row = create_reservation(db_session, ctx, project, values(chairs, quantity=12, note=" Saal "))
    assert (row.quantity, row.note, row.group_id) == (12, "Saal", group.id)


def test_rows_hint_when_the_item_is_out_in_repair_or_reserved_twice(
    db_session: Session, group: Group, ctx: GroupContext, project: PlanningProject, tent
) -> None:
    """Out without return date and in repair are serious; a second reservation only a hint."""
    create_reservation(db_session, ctx, project, values(tent))
    second = make_project(db_session, group, "Herbstkonzert", event_starts_on=start())
    create_reservation(db_session, ctx, second, values(tent))
    drum = make_inventory_item(db_session, group, "Große Trommel")
    create_reservation(db_session, ctx, project, values(drum))
    issue_loan(
        db_session,
        ctx,
        loan_kind_for(ctx, ITEM),
        drum.id,
        recipient="Paul Gast",
        due_on=start() - timedelta(days=1),
    )
    db_session.add(
        InventoryMaintenance(
            group_id=group.id,
            item_id=drum.id,
            kind=MaintenanceKind.REPAIR,
            status=MaintenanceStatus.OPEN,
            description="Fell gerissen",
            reported_on=today(),
        )
    )
    db_session.commit()

    rows = {row.reservation.object_id: row for row in reservation_rows(db_session, ctx, project)}

    tent_hints = rows[tent.id].hints
    assert [hint.serious for hint in tent_hints] == [False]
    assert "Herbstkonzert" in tent_hints[0].text
    assert rows[tent.id].problem is False
    drum_texts = [hint.text for hint in rows[drum.id].hints]
    assert "Reparatur offen" in drum_texts
    assert rows[drum.id].problem is True


def test_material_checklist_is_made_once_and_tops_up(
    db_session: Session, group: Group, ctx: GroupContext, project: PlanningProject, tent
) -> None:
    """The list "Material" gets one item per reservation, a second call only what it lacks."""
    with pytest.raises(PlanningError):
        material_checklist(db_session, ctx, project)
    create_reservation(db_session, ctx, project, values(tent))

    checklist, added = material_checklist(db_session, ctx, project)
    again, none = material_checklist(db_session, ctx, project)
    drum = make_inventory_item(db_session, group, "Große Trommel")
    create_reservation(db_session, ctx, project, values(drum))
    topped, one = material_checklist(db_session, ctx, project)
    db_session.commit()

    assert (checklist.name, added, none, one) == ("Material", 1, 0, 1)
    assert again.id == checklist.id == topped.id
    titles = db_session.scalars(
        select(PlanningChecklistItem.title).where(
            PlanningChecklistItem.checklist_id == checklist.id
        )
    ).all()
    assert sorted(titles) == sorted([f"{tent.number} Festzelt", f"{drum.number} Große Trommel"])


def test_shift_moves_reservations_copies_and_templates_leave_them(
    db_session: Session, group: Group, ctx: GroupContext, project: PlanningProject, tent
) -> None:
    """Shifting by a week moves the period; copy and template carry no reservation or link."""
    first_day, last_day = start(), end()
    row = create_reservation(db_session, ctx, project, values(tent))
    add_reference(db_session, ctx, project, SETLIST, make_setlist(db_session, group).id)
    db_session.commit()

    shift_project(db_session, project, 7)
    db_session.commit()
    db_session.refresh(row)
    assert (row.starts_on, row.ends_on) == (
        first_day + timedelta(days=7),
        last_day + timedelta(days=7),
    )

    copy = copy_project(db_session, group, project, "Sommerfest 2", first_day + timedelta(days=365))
    template = save_as_template(db_session, group, project, "Fest", {})
    fresh = project_from_template(
        db_session, group, template, "Sommerfest 3", first_day, Assignment()
    )
    db_session.commit()

    for made in (copy, fresh):
        assert not db_session.scalars(
            select(PlanningReservation).where(PlanningReservation.project_id == made.id)
        ).all()
        assert not db_session.scalars(
            select(PlanningReference).where(PlanningReference.project_id == made.id)
        ).all()


def test_update_keeps_the_item_and_checks_again(
    db_session: Session, ctx: GroupContext, project: PlanningProject, tent
) -> None:
    """A new period is stored, a reversed one refused."""
    first_day, last_day = start(), end()
    row = create_reservation(db_session, ctx, project, values(tent))

    update_reservation(db_session, ctx, row, values(tent, ends_on=last_day + timedelta(days=1)))
    with pytest.raises(PlanningError):
        update_reservation(
            db_session, ctx, row, values(tent, ends_on=first_day - timedelta(days=1))
        )

    assert row.ends_on == last_day + timedelta(days=1)


# --- Service: setlists ----------------------------------------------------------------------------


def test_setlist_is_linked_once_with_its_folder_and_only_from_the_group(
    db_session: Session, group: Group, ctx: GroupContext, project: PlanningProject
) -> None:
    """A second link and a setlist of another group are refused; the row links the folder."""
    setlist = make_setlist(db_session, group, "Festprogramm")
    other = make_group(db_session, "musterhausen", "Brassband Musterhausen")
    foreign = make_setlist(db_session, other, "Fremdes Programm")

    add_reference(db_session, ctx, project, SETLIST, setlist.id)
    with pytest.raises(PlanningError, match="schon"):
        add_reference(db_session, ctx, project, SETLIST, setlist.id)
    with pytest.raises(PlanningError, match="gibt es in der Gruppe nicht"):
        add_reference(db_session, ctx, project, SETLIST, foreign.id)
    db_session.commit()

    [row] = reference_rows(db_session, ctx, project)
    assert row.target is not None
    assert row.target.label == "Festprogramm"
    assert row.target.path == f"/setlists/{setlist.id}"
    assert row.target.links == (("Mappe", f"/folder/{setlist.id}"),)


# --- Pages ----------------------------------------------------------------------------------------


def test_project_page_shows_material_and_setlists_with_buttons_for_writers(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    group: Group,
    ctx: GroupContext,
    keeper: User,
    member: User,
    project: PlanningProject,
    tent,
) -> None:
    """Keeper: both sections with buttons; a member without the inventory sees only setlists."""
    create_reservation(db_session, ctx, project, values(tent))
    setlist = make_setlist(db_session, group, "Festprogramm")
    add_reference(db_session, ctx, project, SETLIST, setlist.id)
    db_session.commit()

    log_in(client, keeper, settings)
    page = client.get(f"{ORG}/projects/{project.id}").text
    assert 'id="material"' in page and 'id="setlists"' in page
    assert "Z-01 Festzelt" in page and "Festprogramm" in page
    assert f"{ORG}/projects/{project.id}/reservations/new" in page
    assert f"/g/beispiel/folder/{setlist.id}" in page

    log_in(client, member, settings)
    seen = client.get(f"{ORG}/projects/{project.id}").text
    assert 'id="material"' not in seen and "Z-01 Festzelt" not in seen
    assert "Festprogramm" in seen
    assert f"{ORG}/projects/{project.id}/setlists/new" not in seen


def test_sections_disappear_while_the_other_module_is_off(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    group: Group,
    keeper: User,
    project: PlanningProject,
) -> None:
    """Inventory and score archive off: no sections, their routes answer 404."""
    group.enabled_modules = [
        key for key in group.enabled_modules if key not in ("inventar", "noten")
    ]
    db_session.commit()
    log_in(client, keeper, settings)

    page = client.get(f"{ORG}/projects/{project.id}").text

    assert 'id="material"' not in page and 'id="setlists"' not in page
    assert client.get(f"{ORG}/projects/{project.id}/reservations/new").status_code == 404
    assert client.get(f"{ORG}/projects/{project.id}/setlists/new").status_code == 404


def test_reserve_edit_delete_and_checklist_through_the_pages(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    keeper: User,
    project: PlanningProject,
    tent,
) -> None:
    """Search, reserve, change the period, make the checklist and cancel again."""
    first_day, last_day = start(), end()
    log_in(client, keeper, settings)
    base = f"{ORG}/projects/{project.id}/reservations"
    found = client.get(f"{base}/new", params={"q": "Festzelt"})
    assert str(tent.id) in found.text

    bad = client.post(base, data={"object_id": str(tent.id), "starts_on": first_day.isoformat()})
    assert bad.status_code == 400
    created = client.post(
        base,
        data={
            "object_id": str(tent.id),
            "starts_on": first_day.isoformat(),
            "ends_on": last_day.isoformat(),
            "quantity": "1",
        },
        follow_redirects=False,
    )
    assert created.status_code == 303
    row = db_session.scalars(select(PlanningReservation)).one()

    assert client.get(f"{ORG}/reservations/{row.id}/edit").status_code == 200
    changed = client.post(
        f"{ORG}/reservations/{row.id}",
        data={
            "starts_on": first_day.isoformat(),
            "ends_on": (last_day + timedelta(days=1)).isoformat(),
            "quantity": "1",
            "note": "mit Seitenwänden",
        },
        follow_redirects=False,
    )
    assert changed.status_code == 303
    db_session.refresh(row)
    assert (row.ends_on, row.note) == (last_day + timedelta(days=1), "mit Seitenwänden")

    listed = client.post(f"{base}/checklist", follow_redirects=False)
    assert listed.status_code == 303
    checklist = db_session.scalars(select(PlanningChecklist)).one()
    assert listed.headers["location"] == f"{ORG}/checklists/{checklist.id}"

    gone = client.post(f"{ORG}/reservations/{row.id}/delete", follow_redirects=False)
    assert gone.status_code == 303
    assert db_session.scalars(select(PlanningReservation)).all() == []


def test_link_and_unlink_a_setlist_through_the_pages(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    group: Group,
    keeper: User,
    project: PlanningProject,
) -> None:
    """The search finds the setlist; linking and removing redirect to the project."""
    setlist = make_setlist(db_session, group, "Festprogramm")
    log_in(client, keeper, settings)
    base = f"{ORG}/projects/{project.id}/setlists"

    found = client.get(f"{base}/new", params={"q": "Festprog"})
    linked = client.post(base, data={"object_id": str(setlist.id)}, follow_redirects=False)
    twice = client.post(base, data={"object_id": str(setlist.id)})
    reference = db_session.scalars(select(PlanningReference)).one()
    removed = client.post(f"{ORG}/references/{reference.id}/delete", follow_redirects=False)

    assert str(setlist.id) in found.text
    assert linked.status_code == 303
    assert twice.status_code == 400
    assert removed.status_code == 303
    assert db_session.scalars(select(PlanningReference)).all() == []


def test_pages_refuse_members_and_other_groups(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    ctx: GroupContext,
    member: User,
    project: PlanningProject,
    tent,
) -> None:
    """A member gets 403 on every change; a reservation of another group answers 404."""
    row = create_reservation(db_session, ctx, project, values(tent))
    db_session.commit()
    log_in(client, member, settings)

    assert client.get(f"{ORG}/projects/{project.id}/reservations/new").status_code == 403
    assert client.post(f"{ORG}/reservations/{row.id}/delete").status_code == 403
    assert client.post(f"{ORG}/projects/{project.id}/setlists").status_code == 403

    other = make_group(db_session, "musterhausen", "Brassband Musterhausen")
    other.enabled_modules = [*other.enabled_modules, "inventar", "organisation"]
    db_session.commit()
    stranger = make_user(db_session, "Max Muster")
    add_member(db_session, other, stranger, Role.EDITOR)
    log_in(client, stranger, settings)
    foreign = f"/g/musterhausen/organisation/reservations/{row.id}/edit"
    assert client.get(foreign).status_code == 404


# --- API ------------------------------------------------------------------------------------------


def test_api_reservations_round_trip(
    client: TestClient,
    db_session: Session,
    idp: FakeIdp,
    keeper: User,
    project: PlanningProject,
    tent,
) -> None:
    """Create, read, list, change, checklist and delete a reservation."""
    first_day, last_day = start(), end()
    headers = auth(idp, keeper)
    base = f"{API}/projects/{project.id}/reservations"

    bad = client.post(
        base,
        json={
            "object_id": str(tent.id),
            "starts_on": last_day.isoformat(),
            "ends_on": first_day.isoformat(),
        },
        headers=headers,
    )
    created = client.post(
        base,
        json={
            "object_id": str(tent.id),
            "starts_on": first_day.isoformat(),
            "ends_on": last_day.isoformat(),
        },
        headers=headers,
    )
    assert bad.status_code == 422
    assert created.status_code == 201
    body = created.json()
    assert (body["object_label"], body["quantity"], body["hints"]) == ("Z-01 Festzelt", 1, [])

    rid = body["id"]
    assert client.get(f"{API}/reservations/{rid}", headers=headers).json()["id"] == rid
    assert [entry["id"] for entry in client.get(base, headers=headers).json()] == [rid]
    patched = client.patch(f"{API}/reservations/{rid}", json={"note": "mit Boden"}, headers=headers)
    assert patched.json()["note"] == "mit Boden"
    assert patched.json()["ends_on"] == last_day.isoformat()

    checklist = client.post(f"{base}/checklist", headers=headers)
    assert checklist.status_code == 200
    assert checklist.json()["added"] == 1

    assert client.delete(f"{API}/reservations/{rid}", headers=headers).status_code == 204
    assert client.get(f"{API}/reservations/{rid}", headers=headers).status_code == 404


def test_api_setlists_round_trip(
    client: TestClient,
    db_session: Session,
    idp: FakeIdp,
    group: Group,
    keeper: User,
    project: PlanningProject,
) -> None:
    """Link, list and remove a setlist; a second link is 422."""
    setlist = make_setlist(db_session, group, "Festprogramm")
    headers = auth(idp, keeper)
    base = f"{API}/projects/{project.id}/setlists"

    linked = client.post(base, json={"setlist_id": str(setlist.id)}, headers=headers)
    twice = client.post(base, json={"setlist_id": str(setlist.id)}, headers=headers)

    assert linked.status_code == 201
    body = linked.json()
    assert body["label"] == "Festprogramm"
    assert body["links"] == [{"label": "Mappe", "path": f"/folder/{setlist.id}"}]
    assert twice.status_code == 422
    assert [entry["id"] for entry in client.get(base, headers=headers).json()] == [body["id"]]
    assert client.delete(f"{API}/references/{body['id']}", headers=headers).status_code == 204
    assert client.get(base, headers=headers).json() == []


def test_api_rights_and_modules(
    client: TestClient,
    db_session: Session,
    idp: FakeIdp,
    group: Group,
    ctx: GroupContext,
    keeper: User,
    member: User,
    project: PlanningProject,
    tent,
) -> None:
    """Inventarwart reads but gets 403 on changes; without the inventory 404."""
    row = create_reservation(db_session, ctx, project, values(tent))
    db_session.commit()
    keeper_of_items = make_user(db_session, "Ida Inventar")
    add_member(db_session, group, keeper_of_items, Role.MEMBER, extra_roles=("inventar",))
    assert (
        client.get(
            f"{API}/projects/{project.id}/reservations", headers=auth(idp, member)
        ).status_code
        == 404
    )
    member = keeper_of_items
    base = f"{API}/projects/{project.id}/reservations"
    body = {
        "object_id": str(tent.id),
        "starts_on": start().isoformat(),
        "ends_on": end().isoformat(),
    }

    assert client.get(base, headers=auth(idp, member)).status_code == 200
    assert client.post(base, json=body, headers=auth(idp, member)).status_code == 403
    assert client.delete(f"{API}/reservations/{row.id}", headers=auth(idp, member)).status_code == (
        403
    )

    group.enabled_modules = [key for key in group.enabled_modules if key != "inventar"]
    db_session.commit()
    assert client.get(base, headers=auth(idp, keeper)).status_code == 404
    assert client.get(f"{API}/reservations/{row.id}", headers=auth(idp, keeper)).status_code == 404


@pytest.mark.parametrize(
    ("language", "search", "choose", "none"),
    [
        ("de", "Gegenstand suchen", "Gegenstand wählen", "Kein Gegenstand gefunden."),
        ("en", "Search item", "Choose item", "No item found."),
    ],
)
def test_reservation_form_writes_the_object_inside_the_sentence(
    client: TestClient,
    settings: Settings,
    keeper: User,
    project: PlanningProject,
    tent: InventoryItem,
    language: str,
    search: str,
    choose: str,
    none: str,
) -> None:
    """English writes "Search item", never "Search Item" with the German capital (#580)."""
    log_in(client, keeper, settings)
    client.cookies.set(LANGUAGE_COOKIE, language)
    base = f"{ORG}/projects/{project.id}/reservations/new"

    found = client.get(base, params={"q": "Festzelt"})
    empty = client.get(base, params={"q": "Gibt es nicht"})

    assert found.status_code == 200
    assert f'for="q">{search}</label>' in found.text
    assert f'aria-label="{choose}"' in found.text
    assert none in empty.text


def test_rows_tell_a_reported_repair_from_one_under_way(
    db_session: Session, group: Group, ctx: GroupContext, project: PlanningProject
) -> None:
    """A repair only reported says "Reparatur offen", one at the workshop "in Reparatur" (#654)."""
    reported = make_inventory_item(db_session, group, "Posaune")
    running = make_inventory_item(db_session, group, "Euphonium")
    both = make_inventory_item(db_session, group, "Bariton")
    for item, statuses in (
        (reported, [MaintenanceStatus.OPEN]),
        (running, [MaintenanceStatus.IN_PROGRESS]),
        (both, [MaintenanceStatus.OPEN, MaintenanceStatus.IN_PROGRESS]),
    ):
        create_reservation(db_session, ctx, project, values(item))
        for status in statuses:
            db_session.add(
                InventoryMaintenance(
                    group_id=group.id,
                    item_id=item.id,
                    kind=MaintenanceKind.REPAIR,
                    status=status,
                    description="Defekt",
                    reported_on=today(),
                )
            )
    db_session.commit()

    rows = {row.reservation.object_id: row for row in reservation_rows(db_session, ctx, project)}

    assert [hint.text for hint in rows[reported.id].hints] == ["Reparatur offen"]
    assert [hint.text for hint in rows[running.id].hints] == ["in Reparatur"]
    assert [hint.text for hint in rows[both.id].hints] == ["in Reparatur"]
