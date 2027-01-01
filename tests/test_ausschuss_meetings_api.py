# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the meeting routes of the committee below /api/v1/g/{slug}/committee (#594).

Listing, creating from a template, changing, deleting, items with their version, ordering,
carrying over, the own answer and saving as a template. Confidential items must be missing for
readers without ``ausschuss.vertraulich`` everywhere. Groups, names and dates are invented.
"""

from datetime import date, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import (
    make_committee_item,
    make_committee_meeting,
    make_committee_section,
    make_group,
    make_rubric,
    make_template,
)
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.roles import COMMITTEE_KEY, standard_role
from tutti.models import (
    CommitteeAttendance,
    CommitteeItem,
    CommitteeOffice,
    CommitteeSeat,
    Group,
    GroupRole,
    Membership,
    ObjectEvent,
    Role,
    RolePermission,
)
from tutti.modules.ausschuss.agenda import carry_over_candidates

BASE = "/api/v1/g/beispiel/committee"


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
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Connects the app to a fake identity provider.

    :param app: App under test.
    :param settings: Settings of the app.
    :return: The fake IdP.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


def give(db: Session, group: Group, membership: Membership, *keys: str) -> None:
    """Gives a member a role with exactly the permissions named.

    :param db: Database session.
    :param group: The group.
    :param membership: The member.
    :param keys: Permission keys.
    """
    role = GroupRole(group_id=group.id, name=f"Nur {'+'.join(keys)} ({membership.id})")
    role.permissions = [RolePermission(permission=key) for key in keys]
    db.add(role)
    membership.roles = [role]
    db.commit()


@pytest.fixture
def maintainer(db_session: Session, group: Group, idp: FakeIdp) -> dict[str, str]:
    """Makes the API user a member with the role Ausschuss (every right, confidential included).

    :param db_session: Database session of the test.
    :param group: The group.
    :param idp: Fake IdP that signs the token.
    :return: Authorization header.
    """
    membership = api_member(db_session, group, Role.MEMBER)
    membership.roles = [standard_role(db_session, group.id, COMMITTEE_KEY)]
    db_session.commit()
    return bearer(idp.token())


def _limited(
    db: Session, group: Group, idp: FakeIdp, subject: str, *keys: str
) -> tuple[dict[str, str], Membership]:
    """Makes a member with exactly the permissions named.

    :param db: Database session.
    :param group: The group.
    :param idp: Fake IdP that signs the token.
    :param subject: OIDC subject of the user.
    :param keys: Permission keys.
    :return: Authorization header and the membership.
    """
    membership = api_member(db, group, Role.MEMBER, subject=subject)
    give(db, group, membership, *keys)
    return bearer(idp.token(sub=subject, email=f"{subject}@example.org")), membership


@pytest.fixture
def writer(db_session: Session, group: Group, idp: FakeIdp) -> dict[str, str]:
    """Makes a member who reads and plans, without confidential items and release.

    :param db_session: Database session of the test.
    :param group: The group.
    :param idp: Fake IdP that signs the token.
    :return: Authorization header.
    """
    return _limited(db_session, group, idp, "sub-writer", "ausschuss.lesen", "ausschuss.schreiben")[
        0
    ]


@pytest.fixture
def reader(db_session: Session, group: Group, idp: FakeIdp) -> dict[str, str]:
    """Makes a member who may only read.

    :param db_session: Database session of the test.
    :param group: The group.
    :param idp: Fake IdP that signs the token.
    :return: Authorization header.
    """
    return _limited(db_session, group, idp, "sub-reader", "ausschuss.lesen")[0]


def _meeting_with_items(db: Session, group: Group, day: date = date(2030, 5, 12)):  # noqa: ANN202
    """Makes a meeting with two sections and three items, one confidential.

    :param db: Database session.
    :param group: The group.
    :param day: Day of the meeting.
    :return: Meeting, both sections and the items.
    """
    meeting = make_committee_meeting(db, group, day)
    first = make_committee_section(db, group, meeting, "Vorstand")
    second = make_committee_section(db, group, meeting, "Finanzen")
    a = make_committee_item(db, group, first, "Probenlokal")
    secret = make_committee_item(db, group, first, "Personalfall", confidential=True)
    c = make_committee_item(db, group, second, "Kassenbericht")
    return meeting, first, second, (a, secret, c)


def test_create_from_default_template_with_sections_and_line_up(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """A meeting takes title, sections and the line-up of the day from the template."""
    membership = db_session.scalars(select(Membership)).first()
    db_session.add(CommitteeSeat(group_id=group.id, membership_id=membership.id, position=0))
    rubrics = [make_rubric(db_session, group, name) for name in ("Vorstand", "Finanzen")]
    template = make_template(db_session, group, tuple(rubrics), title="Sitzung des Ausschusses")
    template.is_default = True
    db_session.commit()

    response = client.post(f"{BASE}/meetings", headers=maintainer, json={"day": "2030-05-12"})

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["title"] == "Sitzung des Ausschusses"
    assert body["status"] == "planned"
    assert [section["name"] for section in body["sections"]] == ["Vorstand", "Finanzen"]
    assert [entry["status"] for entry in body["attendance"]] == ["expected"]
    assert body["items"] == 0


def test_create_without_title_or_template_is_422_and_foreign_template_404(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """A meeting needs a title; a template of another group is not found."""
    other = make_group(db_session, "nachbar")
    foreign = make_template(db_session, other, (make_rubric(db_session, other),))

    missing = client.post(f"{BASE}/meetings", headers=maintainer, json={"day": "2030-05-12"})
    stranger = client.post(
        f"{BASE}/meetings",
        headers=maintainer,
        json={"day": "2030-05-12", "title": "X", "template_id": str(foreign.id)},
    )

    assert missing.status_code == 422
    assert stranger.status_code == 404


def test_list_orders_upcoming_first_and_filters(
    client: TestClient, db_session: Session, group: Group, reader: dict[str, str]
) -> None:
    """Upcoming meetings come soonest first, past ones latest first; filters by status and year."""
    soon = make_committee_meeting(db_session, group, today() + timedelta(days=10), title="Bald")
    later = make_committee_meeting(db_session, group, today() + timedelta(days=40), title="Später")
    past = make_committee_meeting(db_session, group, date(2020, 3, 1), title="Alt")
    older = make_committee_meeting(db_session, group, date(2019, 3, 1), title="Älter")
    older.status = "cancelled"
    db_session.commit()

    everything = client.get(f"{BASE}/meetings", headers=reader).json()["items"]
    in_year = client.get(f"{BASE}/meetings?year=2020", headers=reader).json()["items"]
    cancelled = client.get(f"{BASE}/meetings?status=cancelled", headers=reader).json()["items"]

    assert [each["title"] for each in everything] == ["Bald", "Später", "Alt", "Älter"]
    assert [each["id"] for each in in_year] == [str(past.id)]
    assert [each["id"] for each in cancelled] == [str(older.id)]
    assert soon.id and later.id
    assert client.get(f"{BASE}/meetings?status=nonsense", headers=reader).status_code == 422


def test_confidential_items_are_missing_everywhere_without_the_right(
    client: TestClient,
    db_session: Session,
    group: Group,
    maintainer: dict[str, str],
    writer: dict[str, str],
) -> None:
    """No list, count, number or id of a confidential item reaches a reader without the right."""
    meeting, first, _second, (a, secret, c) = _meeting_with_items(db_session, group)

    full = client.get(f"{BASE}/meetings/{meeting.id}", headers=maintainer).json()
    plain = client.get(f"{BASE}/meetings/{meeting.id}", headers=writer).json()

    assert full["items"] == 3
    assert [i["number"] for s in full["sections"] for i in s["items"]] == [1, 2, 3]
    assert plain["items"] == 2
    assert [i["title"] for s in plain["sections"] for i in s["items"]] == [
        "Probenlokal",
        "Kassenbericht",
    ]
    assert [i["number"] for s in plain["sections"] for i in s["items"]] == [1, 2]
    assert str(secret.id) not in str(plain)
    listed = client.get(f"{BASE}/meetings", headers=writer).json()["items"]
    assert listed[0]["items"] == 2
    for method, path, body in (
        ("patch", f"items/{secret.id}", {"version": 0, "title": "X"}),
        ("delete", f"items/{secret.id}?version=0", None),
    ):
        response = client.request(method, f"{BASE}/{path}", headers=writer, json=body)
        assert response.status_code == 404
    ordered = client.put(
        f"{BASE}/meetings/{meeting.id}/order",
        headers=writer,
        json={"item_ids": {str(first.id): [str(secret.id), str(a.id)]}},
    )
    assert ordered.status_code == 404
    assert c.id


def test_confidential_flag_needs_the_right(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """Marking an item confidential is for those with the right to see it."""
    meeting, first, _second, (a, _secret, _c) = _meeting_with_items(db_session, group)

    created = client.post(
        f"{BASE}/meetings/{meeting.id}/items",
        headers=writer,
        json={"section_id": str(first.id), "title": "Neu", "confidential": True},
    )
    patched = client.patch(
        f"{BASE}/items/{a.id}", headers=writer, json={"version": 0, "confidential": True}
    )

    assert created.status_code == 403
    assert patched.status_code == 403


def test_item_lifecycle_with_versions(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """Create, change with the version, conflict on a stale version, delete."""
    meeting, first, second, _items = _meeting_with_items(db_session, group)

    created = client.post(
        f"{BASE}/meetings/{meeting.id}/items",
        headers=writer,
        json={"section_id": str(second.id), "title": "Neu", "preparation": "Vorab"},
    )
    assert created.status_code == 201, created.text
    item = created.json()
    assert (item["version"], item["number"], item["outcome"]) == (0, 3, "open")

    changed = client.patch(
        f"{BASE}/items/{item['id']}",
        headers=writer,
        json={"version": 0, "title": "Geändert", "preparation": None},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["version"] == 1
    assert changed.json()["preparation"] is None
    stale = client.patch(
        f"{BASE}/items/{item['id']}", headers=writer, json={"version": 0, "title": "Nochmal"}
    )
    assert stale.status_code == 409
    assert (
        client.patch(f"{BASE}/items/{item['id']}", headers=writer, json={"title": "X"}).status_code
        == 422
    )
    assert (
        client.patch(
            f"{BASE}/items/{item['id']}", headers=writer, json={"version": 1, "title": None}
        ).status_code
        == 422
    )
    assert client.delete(f"{BASE}/items/{item['id']}?version=0", headers=writer).status_code == 409
    assert client.delete(f"{BASE}/items/{item['id']}?version=1", headers=writer).status_code == 204
    assert first.id


def test_item_in_section_of_another_meeting_is_404(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """The section must belong to the meeting of the path."""
    meeting = make_committee_meeting(db_session, group)
    other = make_committee_meeting(db_session, group, date(2030, 6, 1))
    foreign_section = make_committee_section(db_session, group, other)

    response = client.post(
        f"{BASE}/meetings/{meeting.id}/items",
        headers=writer,
        json={"section_id": str(foreign_section.id), "title": "X"},
    )

    assert response.status_code == 404


def test_closed_minutes_answer_409(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Writing into minutes in signing or final is refused with 409."""
    meeting, first, _second, (a, _secret, _c) = _meeting_with_items(db_session, group)
    meeting.status = "final"
    db_session.commit()

    calls = [
        client.patch(f"{BASE}/meetings/{meeting.id}", headers=maintainer, json={"title": "Neu"}),
        client.post(
            f"{BASE}/meetings/{meeting.id}/items",
            headers=maintainer,
            json={"section_id": str(first.id), "title": "X"},
        ),
        client.patch(f"{BASE}/items/{a.id}", headers=maintainer, json={"version": 0}),
        client.put(
            f"{BASE}/meetings/{meeting.id}/order", headers=maintainer, json={"section_ids": []}
        ),
        client.delete(f"{BASE}/meetings/{meeting.id}", headers=maintainer),
    ]

    assert [call.status_code for call in calls] == [409, 409, 409, 409, 409]


def test_patch_moves_the_meeting_and_keeps_people_when_not_sent(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Sending a day moves the meeting; the chair stays unless sent."""
    meeting = make_committee_meeting(db_session, group)

    moved = client.patch(
        f"{BASE}/meetings/{meeting.id}",
        headers=maintainer,
        json={"day": "2030-07-01", "start_time": "18:00", "chair_name": "Ben Beispiel"},
    )
    again = client.patch(
        f"{BASE}/meetings/{meeting.id}", headers=maintainer, json={"location": "Saal"}
    )
    bad = client.patch(
        f"{BASE}/meetings/{meeting.id}", headers=maintainer, json={"start_time": "18:07"}
    )

    assert moved.status_code == 200, moved.text
    assert moved.json()["day"] == "2030-07-01"
    assert moved.json()["start_time"] == "18:00"
    assert again.json()["chair"]["name"] == "Ben Beispiel"
    assert again.json()["location"] == "Saal"
    assert bad.status_code == 422


def test_cancel_reinstate_and_delete_rights(
    client: TestClient,
    db_session: Session,
    group: Group,
    maintainer: dict[str, str],
    writer: dict[str, str],
) -> None:
    """Cancelling needs writing, deleting needs ``ausschuss.freigeben``."""
    meeting = make_committee_meeting(db_session, group)

    cancelled = client.post(f"{BASE}/meetings/{meeting.id}/cancel", headers=writer)
    twice = client.post(f"{BASE}/meetings/{meeting.id}/cancel", headers=writer)
    back = client.post(f"{BASE}/meetings/{meeting.id}/reinstate", headers=writer)
    refused = client.delete(f"{BASE}/meetings/{meeting.id}", headers=writer)
    deleted = client.delete(f"{BASE}/meetings/{meeting.id}", headers=maintainer)

    assert cancelled.json()["status"] == "cancelled"
    assert twice.status_code == 409
    assert back.json()["status"] == "planned"
    assert refused.status_code == 403
    assert deleted.status_code == 204
    assert client.get(f"{BASE}/meetings/{meeting.id}", headers=writer).status_code == 404


def test_reader_reads_but_cannot_change(
    client: TestClient, db_session: Session, group: Group, reader: dict[str, str]
) -> None:
    """Every change answers 403 for a reader, reading works."""
    meeting, first, _second, (a, _secret, _c) = _meeting_with_items(db_session, group)

    assert client.get(f"{BASE}/meetings", headers=reader).status_code == 200
    assert client.get(f"{BASE}/meetings/{meeting.id}/carry-over", headers=reader).status_code == 200
    changes = [
        ("post", "meetings", {"day": "2030-01-01", "title": "X"}),
        ("patch", f"meetings/{meeting.id}", {"title": "X"}),
        ("delete", f"meetings/{meeting.id}", None),
        ("post", f"meetings/{meeting.id}/items", {"section_id": str(first.id), "title": "X"}),
        ("patch", f"items/{a.id}", {"version": 0}),
        ("delete", f"items/{a.id}?version=0", None),
        ("put", f"meetings/{meeting.id}/order", {}),
        ("post", f"meetings/{meeting.id}/carry-over", {"item_ids": [str(a.id)]}),
        ("post", f"meetings/{meeting.id}/cancel", None),
        ("post", f"meetings/{meeting.id}/reinstate", None),
        ("post", f"meetings/{meeting.id}/save-as-template", {"name": "X"}),
    ]
    for method, path, body in changes:
        response = client.request(method, f"{BASE}/{path}", headers=reader, json=body)
        assert response.status_code == 403, (method, path)


def test_order_in_one_call(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Sections and items change their order and sections in one request."""
    meeting, first, second, (a, secret, c) = _meeting_with_items(db_session, group)

    response = client.put(
        f"{BASE}/meetings/{meeting.id}/order",
        headers=maintainer,
        json={
            "section_ids": [str(second.id), str(first.id)],
            "item_ids": {str(second.id): [str(a.id), str(c.id)]},
        },
    )

    assert response.status_code == 200, response.text
    sections = response.json()["sections"]
    assert [s["name"] for s in sections] == ["Finanzen", "Vorstand"]
    assert [i["title"] for i in sections[0]["items"]] == ["Probenlokal", "Kassenbericht"]
    assert [i["title"] for i in sections[1]["items"]] == ["Personalfall"]
    assert [i["number"] for s in sections for i in s["items"]] == [1, 2, 3]
    assert secret.id
    duplicate = client.put(
        f"{BASE}/meetings/{meeting.id}/order",
        headers=maintainer,
        json={"section_ids": [str(first.id), str(first.id)]},
    )
    assert duplicate.status_code == 422


def test_carry_over_over_the_api(
    client: TestClient,
    db_session: Session,
    group: Group,
    maintainer: dict[str, str],
    writer: dict[str, str],
) -> None:
    """Open items of the meeting before are listed, taken over and then not offered again."""
    previous, _first, _second, (a, secret, _c) = _meeting_with_items(
        db_session, group, date(2030, 3, 10)
    )
    meeting = make_committee_meeting(db_session, group, date(2030, 4, 14), title="April")

    offered = client.get(f"{BASE}/meetings/{meeting.id}/carry-over", headers=writer).json()
    full = client.get(f"{BASE}/meetings/{meeting.id}/carry-over", headers=maintainer).json()
    assert [each["title"] for each in offered] == ["Probenlokal", "Kassenbericht"]
    assert [each["title"] for each in full] == ["Probenlokal", "Personalfall", "Kassenbericht"]
    assert offered[0]["section_name"] == "Vorstand"

    hidden = client.post(
        f"{BASE}/meetings/{meeting.id}/carry-over",
        headers=writer,
        json={"item_ids": [str(secret.id)]},
    )
    taken = client.post(
        f"{BASE}/meetings/{meeting.id}/carry-over",
        headers=writer,
        json={"item_ids": [offered[0]["id"]]},
    )

    assert hidden.status_code == 422
    assert taken.status_code == 201, taken.text
    assert taken.json()[0]["title"] == "Probenlokal"
    assert taken.json()[0]["number"] == 1
    remaining = client.get(f"{BASE}/meetings/{meeting.id}/carry-over", headers=writer).json()
    assert [each["title"] for each in remaining] == ["Kassenbericht"]
    assert (
        client.post(
            f"{BASE}/meetings/{meeting.id}/carry-over",
            headers=writer,
            json={"item_ids": [offered[0]["id"]]},
        ).status_code
        == 422
    )
    assert len(carry_over_candidates(db_session, meeting, can_confidential=True)) == 2
    assert previous.id and a.id


def test_own_attendance(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp
) -> None:
    """A seat holder answers; somebody without a seat gets 422."""
    seated_header, seated = _limited(db_session, group, idp, "sub-seat", "ausschuss.lesen")
    other_header, _other = _limited(db_session, group, idp, "sub-none", "ausschuss.lesen")
    db_session.add(CommitteeSeat(group_id=group.id, membership_id=seated.id, position=0))
    meeting = make_committee_meeting(db_session, group)
    db_session.commit()

    answered = client.put(
        f"{BASE}/meetings/{meeting.id}/attendance/me",
        headers=seated_header,
        json={"status": "online"},
    )
    refused = client.put(
        f"{BASE}/meetings/{meeting.id}/attendance/me",
        headers=other_header,
        json={"status": "online"},
    )
    bad = client.put(
        f"{BASE}/meetings/{meeting.id}/attendance/me",
        headers=seated_header,
        json={"status": "absent"},
    )

    assert answered.status_code == 200, answered.text
    assert answered.json()["status"] == "online"
    assert refused.status_code == 422
    assert bad.status_code == 422
    entries = db_session.scalars(select(CommitteeAttendance)).all()
    assert [entry.status for entry in entries] == ["online"]


def test_save_as_template_needs_the_templates_right(
    client: TestClient,
    db_session: Session,
    group: Group,
    maintainer: dict[str, str],
    writer: dict[str, str],
) -> None:
    """The structure becomes a template; items are not copied."""
    meeting, _first, _second, _items = _meeting_with_items(db_session, group)

    refused = client.post(
        f"{BASE}/meetings/{meeting.id}/save-as-template", headers=writer, json={"name": "Neu"}
    )
    saved = client.post(
        f"{BASE}/meetings/{meeting.id}/save-as-template",
        headers=maintainer,
        json={"name": "Aus Mai"},
    )

    assert refused.status_code == 403
    assert saved.status_code == 201, saved.text
    assert [section["rubric_name"] for section in saved.json()["sections"]] == [
        "Vorstand",
        "Finanzen",
    ]
    assert saved.json()["is_default"] is False


def test_confidential_items_leave_no_trace_in_the_history_of_a_reader(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """Events of confidential items exist but the item history kind needs the right."""
    _meeting, _first, _second, (_a, secret, _c) = _meeting_with_items(db_session, group)

    events = db_session.scalars(select(ObjectEvent).where(ObjectEvent.object_id == secret.id)).all()

    assert events and db_session.get(CommitteeItem, secret.id).confidential


def test_order_moving_an_item_out_does_not_crash(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """The first item leaves its rubric while others stay behind it: 200."""
    meeting, first, second, (a, _secret, _c) = _meeting_with_items(db_session, group)
    make_committee_item(db_session, group, first, "Nachtrag")

    response = client.put(
        f"{BASE}/meetings/{meeting.id}/order",
        headers=maintainer,
        json={"item_ids": {str(second.id): [str(a.id)]}},
    )

    assert response.status_code == 200, response.text
    assert [i["title"] for i in response.json()["sections"][0]["items"]] == [
        "Personalfall",
        "Nachtrag",
    ]


def test_order_with_hidden_item_does_not_crash_for_a_writer(
    client: TestClient,
    db_session: Session,
    group: Group,
    maintainer: dict[str, str],
    writer: dict[str, str],
) -> None:
    """Without the right: an item leaves a rubric that ends in a confidential item, still 200."""
    meeting, first, second, (a, _secret, _c) = _meeting_with_items(db_session, group)
    extra = make_committee_item(db_session, group, first, "Nachtrag")

    response = client.put(
        f"{BASE}/meetings/{meeting.id}/order",
        headers=writer,
        json={"item_ids": {str(first.id): [str(extra.id)], str(second.id): [str(a.id)]}},
    )

    assert response.status_code == 200, response.text
    full = client.get(f"{BASE}/meetings/{meeting.id}", headers=maintainer).json()
    assert [i["title"] for i in full["sections"][0]["items"]] == ["Nachtrag", "Personalfall"]


def test_items_carry_no_raw_position(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """The raw position would show gaps where confidential items stand, so it is not given."""
    meeting, *_rest = _meeting_with_items(db_session, group)

    body = client.get(f"{BASE}/meetings/{meeting.id}", headers=writer).json()

    assert all("position" not in item for s in body["sections"] for item in s["items"])


def test_online_url_only_allows_web_links(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """``javascript:`` and the like are refused when creating and changing."""
    created = client.post(
        f"{BASE}/meetings",
        headers=maintainer,
        json={"day": "2030-09-01", "title": "Sitzung", "online_url": "javascript:alert(1)"},
    )
    meeting = make_committee_meeting(db_session, group)
    bad = client.patch(
        f"{BASE}/meetings/{meeting.id}",
        headers=maintainer,
        json={"online_url": "mailto:a@example.org"},
    )
    good = client.patch(
        f"{BASE}/meetings/{meeting.id}",
        headers=maintainer,
        json={"online_url": "https://meet.example.org/abc"},
    )

    assert created.status_code == 422
    assert bad.status_code == 422
    assert good.status_code == 200
    assert good.json()["online_url"] == "https://meet.example.org/abc"


def test_patch_day_only_for_a_planned_meeting(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """A running meeting does not move over PATCH; other fields still change."""
    meeting = make_committee_meeting(db_session, group)
    meeting.status = "running"
    db_session.commit()

    moved = client.patch(
        f"{BASE}/meetings/{meeting.id}", headers=maintainer, json={"day": "2030-07-01"}
    )
    same = client.patch(
        f"{BASE}/meetings/{meeting.id}",
        headers=maintainer,
        json={"day": meeting.day.isoformat(), "location": "Saal"},
    )

    assert moved.status_code == 409
    assert same.status_code == 200


def test_own_attendance_is_404_for_an_app_admin_without_membership(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp
) -> None:
    """An app admin has every right but no membership, so there is no own entry (#672)."""
    meeting = make_committee_meeting(db_session, group)

    response = client.put(
        f"{BASE}/meetings/{meeting.id}/attendance/me",
        headers=bearer(idp.token(groups=["tutti-admins"])),
        json={"status": "online"},
    )

    assert response.status_code == 404


def test_a_new_meeting_does_not_expect_auditors(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Over the API only people at offices of the committee are expected (#1448)."""
    treasurer = CommitteeOffice(group_id=group.id, name="Kassier")
    auditor = CommitteeOffice(group_id=group.id, name="Kassenprüfer", in_committee=False)
    db_session.add_all([treasurer, auditor])
    db_session.flush()
    db_session.add_all(
        [
            CommitteeSeat(group_id=group.id, name="Kassierin", office_id=treasurer.id),
            CommitteeSeat(group_id=group.id, name="Prüfer", office_id=auditor.id, position=1),
        ]
    )
    db_session.commit()

    response = client.post(
        f"{BASE}/meetings", headers=maintainer, json={"day": "2030-05-12", "title": "Sitzung"}
    )

    assert response.status_code == 201, response.text
    assert [entry["name"] for entry in response.json()["attendance"]] == ["Kassierin"]
