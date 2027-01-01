# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the change log of a group: all modules in one list, filters, rights, origin (#1458).

One sample of every kind of object gets one event. So a new kind without a name, a page or an entry
in ``SAMPLES`` fails here, and the checks of the rights run over all kinds.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_score_set, make_user
from tests.helpers import count_queries, log_in
from tests.isolation_samples import build_foreign_objects
from tests.test_mcp_server import call_tool, error_text, mcp_client, member, payload, token
from tutti.config import Settings
from tutti.groups.role_admin import Actor, create_role
from tutti.history.core_kinds import CORE_KINDS
from tutti.models import (
    AccountingEntry,
    Group,
    GroupRole,
    Membership,
    ObjectEvent,
    Role,
    ScoreSet,
    User,
)
from tutti.models.history import EventOrigin
from tutti.modules import MODULES
from tutti.permissions import LOG_READ

PAGE = "/g/beispielstadt/admin/change-log"
API = "/api/v1/g/beispielstadt/change-log"
KINDS = {
    kind.key: kind
    for kind in (*CORE_KINDS, *(kind for module in MODULES for kind in module.history_kinds))
}
# Kind to its object in ``build_foreign_objects``
SAMPLES = {
    "gruppe.settings": "slug",
    "gruppe.address": "address_id",
    "noten.setup": "setlist_type_id",
    "noten.part_requests": "request_id",
    "inventar.setup": "category_id",
    "inventar.attachment": "attachment_id",
    "organisation.setup": "template_id",
    "organisation.person": "contact_id",
    "organisation.part": "milestone_id",
    "organisation.feedback": "feedback_id",
    "ausschuss.setup": "letter_template_id",
    "ausschuss.birthday": "birthday_id",
    "ausschuss.document": "committee_document_id",
    "mitglieder.setup": "honour_id",
    "mitglieder.fees": "fee_kind_id",
    "mitglieder.list": "own_list_id",
    "noten.score_set": "score_set_id",
    "noten.setlist": "setlist_id",
    "inventar.item": "item_id",
    "inventar.share": "share_id",
    "organisation.project": "project_id",
    "organisation.task": "task_id",
    "organisation.request": "helper_request_id",
    "organisation.cash_register": "cash_register_id",
    "organisation.drinks": "project_id",
    "ausschuss.meeting": "meeting_id",
    "ausschuss.item": "committee_item_id",
    "ausschuss.topic": "topic_id",
    "ausschuss.decision": "decision_id",
    "ausschuss.task": "committee_task_id",
    "ausschuss.rubric": "rubric_id",
    "ausschuss.template": "committee_template_id",
    "ausschuss.seat": "seat_id",
    "ausschuss.office": "office_id",
    "ausschuss.appointment": "appointment_id",
    "ausschuss.election": "election_id",
    "ausschuss.letter": "letter_id",
    "ausschuss.bylaw": "bylaw_id",
    "ausschuss.bylaw_version": "version_id",
    "mitglieder.person": "person_id",
    "buchhaltung.entry": "accounting_entry_id",
    "buchhaltung.document": "accounting_document_id",
    "buchhaltung.expense": "accounting_expense_claim_id",
    "buchhaltung.donation": "accounting_donation_id",
}
NOON = datetime(2026, 3, 10, 12, 0, tzinfo=UTC)


@dataclass(frozen=True)
class World:
    """A group with one event for one object of every kind.

    :param group: The group, every module is on.
    :param owner: User with every right in it.
    :param ids: Object id by kind.
    """

    group: Group
    owner: User
    ids: dict[str, str]


def add_event(
    db: Session, group: Group, kind: str, object_id: str | uuid.UUID, **values: object
) -> ObjectEvent:
    """Writes one event straight into the table.

    :param db: Database session, committed at the end.
    :param group: Group of the event.
    :param kind: Kind of the object.
    :param object_id: The object.
    :param values: Other columns.
    :return: The event.
    """
    values = {"event": "updated", "data": {}, "occurred_at": NOON} | values
    event = ObjectEvent(group_id=group.id, kind=kind, object_id=uuid.UUID(str(object_id)), **values)
    db.add(event)
    db.commit()
    return event


@pytest.fixture
def world(db_session: Session) -> World:
    """Builds the group with its objects and their events.

    :param db_session: Database session of the test.
    :return: The world.
    """
    group = make_group(db_session, "beispielstadt")
    group.enabled_modules = [module.key for module in MODULES]
    owner = make_user(db_session, "Besitzerin")
    add_member(db_session, group, owner, Role.EDITOR)
    objects = build_foreign_objects(db_session, group)
    # A draft may have neither number nor text
    db_session.execute(update(AccountingEntry).values(text="Notenpapier"))
    db_session.query(ObjectEvent).delete()
    ids = {kind: objects.get(name, str(group.id)) for kind, name in SAMPLES.items()}
    for number, (kind, object_id) in enumerate(ids.items()):
        add_event(
            db_session,
            group,
            kind,
            object_id,
            actor_id=owner.id,
            actor_name="Besitzerin",
            occurred_at=NOON + timedelta(minutes=number),
        )
    return World(group, owner, ids)


@pytest.fixture
def api(app: FastAPI, client: TestClient, settings: Settings) -> FakeIdp:
    """Lets the API accept tokens of a fake provider.

    :param app: The app.
    :param client: Client of the app.
    :param settings: Settings of the test.
    :return: The provider.
    """
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    return idp


def role_with(db: Session, group: Group, *permissions: str) -> GroupRole:
    """Creates an own role that opens the change log.

    :param db: Database session.
    :param group: The group.
    :param permissions: Further rights of the role.
    :return: The role.
    """
    boss = Actor.of(make_user(db, "Vorstand"))
    return create_role(db, group, "Protokoll", [LOG_READ, *permissions], boss)


def with_rights(db: Session, membership: Membership, *permissions: str) -> None:
    """Gives a member the change log and some rights besides those of every member.

    :param db: Database session, committed at the end.
    :param membership: The member.
    :param permissions: Further rights.
    """
    group = db.get_one(Group, membership.group_id)
    membership.roles.append(role_with(db, group, *permissions))
    db.commit()


def read(client: TestClient, idp: FakeIdp, path: str = "", **filters: object) -> dict:
    """Reads the API as the default member.

    :param client: Client of the app.
    :param idp: The provider.
    :param path: Path below the change log.
    :param filters: Filters.
    :return: The answer.
    """
    response = client.get(
        API + path, params={"per_page": 100} | filters, headers=bearer(idp.token())
    )
    assert response.status_code == 200, response.text
    return response.json()


def kinds_of(answer: dict) -> set[str]:
    """Lists the kinds in an answer.

    :param answer: Page of the API.
    :return: Their keys.
    """
    return {item["kind"] for item in answer["items"]}


def test_every_kind_has_a_sample() -> None:
    assert set(SAMPLES) == set(KINDS)


def test_one_list_of_all_modules_names_and_links_every_object(
    client: TestClient, settings: Settings, world: World, api: FakeIdp, db_session: Session
) -> None:
    """Every kind appears with a name, and its link opens for somebody with all rights."""
    api_member(db_session, world.group, Role.EDITOR)
    answer = read(client, api)

    assert answer["total"] == len(SAMPLES)
    assert [item["kind"] for item in answer["items"]] == list(reversed(SAMPLES))
    log_in(client, world.owner, settings)
    for item in answer["items"]:
        assert item["object_exists"], item["kind"]
        assert item["object_name"], item["kind"]
        assert item["object_path"], item["kind"]
        page = client.get(f"/g/beispielstadt{item['object_path']}")
        assert page.status_code == 200, (item["kind"], item["object_path"])
        anchor = item["object_path"].partition("#")[2]
        assert not anchor or f'id="{anchor}"' in page.text, item["object_path"]


def test_page_shows_every_kind(client: TestClient, settings: Settings, world: World) -> None:
    log_in(client, world.owner, settings)
    page = client.get(PAGE)

    assert page.status_code == 200
    assert page.text.count('class="nw-note"') == len(SAMPLES)
    assert "durch Besitzerin" in page.text
    assert f"{len(SAMPLES)} Änderungen" in page.text


# The address book is read with the right of any module that uses it, see
# ``test_recorded_changes.py``
@pytest.mark.parametrize("kind", [kind for kind in SAMPLES if kind != "gruppe.address"])
def test_an_entry_needs_the_right_to_read_the_history(
    client: TestClient, world: World, api: FakeIdp, db_session: Session, kind: str
) -> None:
    """Every right but the one of a kind: it stands neither in list and count nor in filters."""
    missing = KINDS[kind].read_permission
    rights = {each.read_permission for each in KINDS.values()} - {missing}
    membership = api_member(db_session, world.group)
    for role in membership.roles:
        # A right of every member has to go from their role to be missing
        role.permissions = [held for held in role.permissions if held.permission != missing]
    with_rights(db_session, membership, *rights)

    hidden = {key for key, each in KINDS.items() if each.read_permission == missing}
    hidden -= {"gruppe.address"}
    answer = read(client, api)
    filters = read(client, api, "/filters")

    assert hidden & kinds_of(answer) == set()
    assert answer["total"] == len(answer["items"])
    assert hidden & {choice["key"] for choice in filters["kinds"]} == set()
    assert read(client, api, kind=kind)["total"] == 0


def test_filters_do_not_tell_of_hidden_entries(
    client: TestClient, world: World, api: FakeIdp, db_session: Session
) -> None:
    """Somebody who only worked in hidden modules is no choice, and a guess gives nothing."""
    keeper = make_user(db_session, "Kassierin Geheim")
    entry = world.ids["buchhaltung.entry"]
    add_event(
        db_session,
        world.group,
        "buchhaltung.entry",
        entry,
        actor_id=keeper.id,
        actor_name="Kassierin Geheim",
    )
    add_event(db_session, world.group, "buchhaltung.entry", entry, actor_name="Ehemalige Kassierin")
    with_rights(db_session, api_member(db_session, world.group))

    filters = read(client, api, "/filters")
    people = {choice["label"] for choice in filters["people"]}

    assert people == {"Besitzerin"}
    assert "buchhaltung" not in {choice["key"] for choice in filters["modules"]}
    for guess in (str(keeper.id), "name:Ehemalige Kassierin"):
        assert read(client, api, person=guess) == read(client, api, person=str(uuid.uuid4()))
    assert read(client, api, module="buchhaltung")["total"] == 0


def test_hidden_values_stay_hidden(
    client: TestClient, settings: Settings, world: World, api: FakeIdp, db_session: Session
) -> None:
    """Fees need their own right; without it the entry only tells that they changed."""
    add_event(
        db_session,
        world.group,
        "mitglieder.person",
        world.ids["mitglieder.person"],
        data={"fees": ["12,00", "815,00"]},
        occurred_at=NOON + timedelta(days=1),
    )
    membership = api_member(db_session, world.group)
    with_rights(db_session, membership, "mitglieder.lesen", "mitglieder.bearbeiten")

    answer = read(client, api, kind="mitglieder.person")
    log_in(client, db_session.get_one(User, membership.user_id), settings)
    page = client.get(PAGE, params={"kind": "mitglieder.person"}).text

    assert "815,00" not in str(answer)
    assert answer["items"][0]["data"]["fees"] == ["", "geändert"]
    assert "815,00" not in page and "geändert" in page
    log_in(client, world.owner, settings)
    assert "815,00" in client.get(PAGE, params={"kind": "mitglieder.person"}).text


def test_page_and_api_need_the_right(
    client: TestClient, settings: Settings, world: World, api: FakeIdp, db_session: Session
) -> None:
    membership = api_member(db_session, world.group)
    log_in(client, db_session.get_one(User, membership.user_id), settings)

    assert client.get(PAGE).status_code == 403
    assert "/admin/change-log" not in client.get("/g/beispielstadt").text
    assert client.get(f"{PAGE}.csv").status_code == 403
    for path in ("", ".csv", "/filters"):
        assert client.get(API + path, headers=bearer(api.token())).status_code == 403


def test_only_owners_hold_the_right_from_the_start(world: World, db_session: Session) -> None:
    holders = {
        role.key
        for role in db_session.scalars(
            select(GroupRole).where(GroupRole.group_id == world.group.id)
        )
        if LOG_READ in {held.permission for held in role.permissions}
    }
    assert holders == {"board"}


def test_other_groups_stay_out(
    client: TestClient, world: World, api: FakeIdp, db_session: Session
) -> None:
    """Neither a group of the same club nor another club adds an entry, a choice or a name."""
    other = make_group(db_session, "brassband", "Brassband Musterhausen", world.group.account)
    other.enabled_modules = [module.key for module in MODULES]
    stranger = make_user(db_session, "Fremde Person")
    for kind, object_id in world.ids.items():
        add_event(
            db_session, other, kind, object_id, actor_id=stranger.id, actor_name="Fremde Person"
        )
    gone = uuid.uuid4()
    add_event(
        db_session, other, "noten.score_set", gone, event="deleted", data={"title": "Geheimtitel"}
    )
    add_event(db_session, world.group, "noten.score_set", gone, actor_id=world.owner.id)
    api_member(db_session, world.group, Role.EDITOR)

    answer = read(client, api)

    assert answer["total"] == len(SAMPLES) + 1
    assert "Geheimtitel" not in str(answer)
    assert "Fremde Person" not in str(read(client, api, "/filters"))
    foreign = client.get(API.replace("beispielstadt", "brassband"), headers=bearer(api.token()))
    assert foreign.status_code == 404


def test_filters_combine(
    client: TestClient, settings: Settings, world: World, api: FakeIdp, db_session: Session
) -> None:
    """Every filter on its own, all together, on the page by the address and in the API."""
    item = world.ids["inventar.item"]
    helper = make_user(db_session, "Inventarwart")
    wanted = add_event(
        db_session,
        world.group,
        "inventar.item",
        item,
        event="correction",
        note="Gesuchter Eintrag",
        actor_id=helper.id,
        actor_name="Inventarwart",
        origin=EventOrigin.APP,
        occurred_at=NOON + timedelta(days=5),
    )
    api_member(db_session, world.group, Role.EDITOR)
    filters = {
        "starts_on": "2026-03-15",
        "ends_on": "2026-03-15",
        "person": str(helper.id),
        "module": "inventar",
        "kind": "inventar.item",
        "event": "correction",
        "origin": "app",
    }

    for name, value in filters.items():
        found = read(client, api, **{name: value})
        assert str(wanted.id) in {each["id"] for each in found["items"]} or name == "ends_on", name
        assert found["total"] < len(SAMPLES) + 1 or name == "ends_on", name
    assert [each["note"] for each in read(client, api, **filters)["items"]] == ["Gesuchter Eintrag"]
    for name, value in {
        "starts_on": "2026-03-16",
        "ends_on": "2026-03-14",
        "person": str(world.owner.id),
        "module": "noten",
        "kind": "inventar.share",
        "event": "updated",
        "origin": "web",
    }.items():
        assert read(client, api, **(filters | {name: value}))["total"] == 0, name

    log_in(client, world.owner, settings)
    page = client.get(PAGE, params=filters).text
    assert page.count('class="nw-note"') == 1 and "Gesuchter Eintrag" in page
    assert page.count(" selected") == 5
    assert 'value="2026-03-15"' in page


def test_kind_of_another_module_is_dropped_on_the_page(
    client: TestClient, settings: Settings, world: World
) -> None:
    """Changing only the module in the form must not leave an empty list behind."""
    log_in(client, world.owner, settings)
    page = client.get(PAGE, params={"module": "noten", "kind": "inventar.item"}).text

    assert page.count('class="nw-note"') == 4


@pytest.mark.parametrize(
    "filters",
    [
        {"person": "unsinn"},
        {"person": "name:"},
        {"module": "unsinn"},
        {"kind": "unsinn"},
        {"event": "unsinn"},
    ],
)
def test_unknown_filter_values_find_nothing(
    client: TestClient,
    settings: Settings,
    world: World,
    api: FakeIdp,
    db_session: Session,
    filters: dict[str, str],
) -> None:
    api_member(db_session, world.group, Role.EDITOR)
    assert read(client, api, **filters)["total"] == 0
    log_in(client, world.owner, settings)
    assert "Keine Änderungen gefunden." in client.get(PAGE, params=filters).text


def test_the_first_and_the_last_day_of_the_calendar_are_no_error(
    client: TestClient, world: World, api: FakeIdp, db_session: Session
) -> None:
    """A time zone applied to them would leave the calendar."""
    api_member(db_session, world.group, Role.EDITOR)
    everything = read(client, api)["total"]
    assert read(client, api, starts_on="0001-01-01", ends_on="9999-12-31")["total"] == everything
    assert read(client, api, starts_on="9999-12-31")["total"] == 0
    assert read(client, api, ends_on="0001-01-01")["total"] == 0


def test_a_wrong_day_or_origin_is_refused_by_the_api_and_ignored_on_the_page(
    client: TestClient, settings: Settings, world: World, api: FakeIdp, db_session: Session
) -> None:
    api_member(db_session, world.group, Role.EDITOR)
    for wrong in ({"starts_on": "morgen"}, {"origin": "unsinn"}):
        response = client.get(API, params=wrong, headers=bearer(api.token()))
        assert response.status_code == 422
    log_in(client, world.owner, settings)
    assert "Keine Änderungen gefunden." in client.get(PAGE, params={"origin": "unsinn"}).text
    assert client.get(PAGE, params={"starts_on": "morgen"}).text.count('class="nw-note"') == len(
        SAMPLES
    )


def test_people_without_an_account_and_entries_without_a_person(
    client: TestClient, settings: Settings, world: World, api: FakeIdp, db_session: Session
) -> None:
    """An account that is gone stays a choice by name; the others are described, not named."""
    item = world.ids["inventar.item"]
    add_event(db_session, world.group, "inventar.item", item, actor_name="Ehemalige")
    add_event(db_session, world.group, "inventar.item", item)
    add_event(db_session, world.group, "inventar.item", item, origin=EventOrigin.WEB)
    api_member(db_session, world.group, Role.EDITOR)

    people = {each["key"]: each["label"] for each in read(client, api, "/filters")["people"]}

    assert people["name:Ehemalige"] == "Ehemalige"
    assert list(people)[-1] == "none"
    assert read(client, api, person="name:Ehemalige")["total"] == 1
    assert read(client, api, person="none")["total"] == 2
    log_in(client, world.owner, settings)
    page = client.get(PAGE, params={"person": "none"}).text
    assert "ohne Angabe einer Person" in page
    assert "andere Gruppe oder öffentlicher Link" in page
    assert "durch None" not in page and "durch </span>" not in page


def test_a_deleted_object_is_found_with_person_and_time(
    client: TestClient, settings: Settings, world: World, api: FakeIdp, db_session: Session
) -> None:
    score_set = make_score_set(db_session, world.group, "Verschwundener Marsch")
    path = f"/g/beispielstadt/scores/{score_set.id}"
    log_in(client, world.owner, settings)
    assert client.post(f"{path}/delete", follow_redirects=False).status_code == 303
    assert db_session.scalar(select(ScoreSet).where(ScoreSet.id == score_set.id)) is None

    api_member(db_session, world.group, Role.EDITOR)
    found = read(client, api, event="deleted")["items"]
    page = client.get(PAGE, params={"event": "deleted"}).text

    assert [each["object_name"] for each in found] == ["Verschwundener Marsch"]
    assert found[0]["object_exists"] is False and found[0]["object_path"] is None
    assert found[0]["actor_name"] == "Besitzerin" and found[0]["origin"] == "web"
    assert "Verschwundener Marsch" in page and "nicht mehr vorhanden" in page
    assert str(score_set.id) not in page


def test_a_change_notes_where_it_was_made(
    app: FastAPI,
    client: TestClient,
    settings: Settings,
    world: World,
    api: FakeIdp,
    db_session: Session,
) -> None:
    """The same correction through the page, the API and the MCP server."""
    setlist = world.ids["noten.setlist"]
    log_in(client, world.owner, settings)
    web = client.post(
        f"/g/beispielstadt/setlists/{setlist}/history",
        data={"note": "Aus dem Web"},
        follow_redirects=False,
    )
    assert web.status_code in (200, 303), web.text
    api_member(db_session, world.group, Role.EDITOR)
    sent = client.post(
        f"/api/v1/g/beispielstadt/setlists/{setlist}/events",
        json={"note": "Aus der App"},
        headers=bearer(api.token()),
    )
    assert sent.status_code == 201, sent.text
    member(db_session, world.group, Role.EDITOR)
    with mcp_client(app, settings, db_session, api) as mcp:
        arguments = {
            "group": "beispielstadt",
            "object_type": "setlist",
            "object_id": setlist,
            "note": "Vom Assistenten",
            "dry_run": False,
        }
        payload(call_tool(mcp, token(api), "add_history_correction", arguments))
        listed = payload(
            call_tool(
                mcp,
                token(api),
                "list_change_log",
                {"group": "beispielstadt", "origin": "assistant"},
            )
        )

    db_session.expire_all()
    rows = db_session.scalars(select(ObjectEvent).where(ObjectEvent.event == "correction"))
    assert {row.note: row.origin for row in rows} == {
        "Aus dem Web": EventOrigin.WEB,
        "Aus der App": EventOrigin.APP,
        "Vom Assistenten": EventOrigin.ASSISTANT,
    }
    assert [each["note"] for each in listed["items"]] == ["Vom Assistenten"]
    page = client.get(PAGE, params={"event": "correction"}).text
    assert "· Assistent" in page and "· App" in page and "· Web" in page
    assert "· Web" not in client.get(PAGE, params={"event": "updated"}).text


def test_mcp_needs_the_right_and_hides_the_same(
    app: FastAPI, settings: Settings, world: World, api: FakeIdp, db_session: Session
) -> None:
    membership = member(db_session, world.group)
    arguments = {"group": "beispielstadt"}
    with mcp_client(app, settings, db_session, api) as mcp:
        for tool in ("list_change_log", "list_change_log_filters"):
            assert "403" in error_text(call_tool(mcp, token(api), tool, arguments))
        with_rights(db_session, membership)
        listed = payload(call_tool(mcp, token(api), "list_change_log", arguments))
        filters = payload(call_tool(mcp, token(api), "list_change_log_filters", arguments))

    readable = {"noten.setlist"}
    shown = {each["kind"] for each in listed["items"]}
    assert readable <= shown
    assert not {kind for kind in shown if kind.startswith(("buchhaltung.", "mitglieder."))}
    assert {each["key"] for each in filters["kinds"]} >= shown


def test_pages_go_through_the_whole_list(
    client: TestClient, settings: Settings, world: World, db_session: Session
) -> None:
    item = world.ids["inventar.item"]
    db_session.add_all(
        ObjectEvent(
            group_id=world.group.id,
            kind="inventar.item",
            object_id=uuid.UUID(item),
            event="updated",
            data={},
            occurred_at=NOON - timedelta(minutes=number),
        )
        for number in range(1, 61)
    )
    db_session.commit()
    log_in(client, world.owner, settings)

    first = client.get(PAGE, params={"module": "inventar"}).text
    last = client.get(PAGE, params={"module": "inventar", "page": 2}).text

    assert first.count('class="nw-note"') == 50 and last.count('class="nw-note"') == 14
    assert "?page=2&amp;module=inventar" in first
    assert "Seite 2 von 2" in client.get(PAGE, params={"module": "inventar", "page": 99}).text


def test_queries_do_not_grow_with_the_entries(
    client: TestClient, settings: Settings, world: World, db_session: Session
) -> None:
    log_in(client, world.owner, settings)
    client.get(PAGE)
    with count_queries(db_session.get_bind()) as few:
        client.get(PAGE)
    for title in ("Erster", "Zweiter", "Dritter"):
        score_set = make_score_set(db_session, world.group, title)
        add_event(db_session, world.group, "noten.score_set", score_set.id)
        meeting = world.ids["ausschuss.meeting"]
        add_event(db_session, world.group, "ausschuss.meeting", meeting)
    with count_queries(db_session.get_bind()) as many:
        client.get(PAGE)

    # Newer entries push out old ones, the last kind on the page may be gone with them
    assert len(many) <= len(few)


def test_modules_that_are_off_are_missing(
    client: TestClient, world: World, api: FakeIdp, db_session: Session
) -> None:
    db_session.execute(
        update(Group).where(Group.id == world.group.id).values(enabled_modules=["noten"])
    )
    db_session.commit()
    db_session.expire_all()
    api_member(db_session, world.group, Role.EDITOR)

    assert kinds_of(read(client, api)) == {
        "gruppe.settings",
        "noten.part_requests",
        "noten.score_set",
        "noten.setlist",
        "noten.setup",
    }
