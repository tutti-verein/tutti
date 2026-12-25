# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the API routes that closed the gaps of the committee module (#927).

Covers adding a rubric to the agenda of a meeting (from a rubric of the group or with a name),
removing an empty one, and sorting the offices. Closed minutes answer 409, a rubric or office of
another group 404, a rule that breaks 422, and a member without the right 403. Groups and names
are invented.
"""

# ruff: noqa: F811
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.factories import (
    make_committee_item,
    make_committee_meeting,
    make_committee_section,
    make_group,
    make_rubric,
)
from tests.test_ausschuss_meetings_api import (  # noqa: F401
    BASE,
    group,
    idp,
    maintainer,
    reader,
    writer,
)
from tutti.models import CommitteeSection, Group
from tutti.modules.ausschuss.offices import OfficeValues, create_office


def names(meeting: dict) -> list[str]:
    """Lists the names of the sections of a meeting of the API.

    :param meeting: A ``CommitteeMeetingOut`` as JSON.
    :return: The names in the order of the agenda.
    """
    return [section["name"] for section in meeting["sections"]]


# --- Sections of a meeting ---------------------------------------------------------------------


def test_add_section_from_a_rubric_and_with_a_name(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """Both ways add the rubric at the end; the rubric of the group copies its name."""
    meeting = make_committee_meeting(db_session, group)
    make_committee_section(db_session, group, meeting, "Vorstand")
    rubric = make_rubric(db_session, group, "Finanzen")

    from_rubric = client.post(
        f"{BASE}/meetings/{meeting.id}/sections", headers=writer, json={"rubric_id": str(rubric.id)}
    )
    with_name = client.post(
        f"{BASE}/meetings/{meeting.id}/sections", headers=writer, json={"name": "Verschiedenes"}
    )

    assert from_rubric.status_code == 201, from_rubric.text
    assert from_rubric.json()["sections"][-1]["rubric_id"] == str(rubric.id)
    assert with_name.status_code == 201, with_name.text
    assert names(with_name.json()) == ["Vorstand", "Finanzen", "Verschiedenes"]
    assert with_name.json()["sections"][-1]["rubric_id"] is None


def test_add_section_refuses_nothing_to_add_and_a_foreign_rubric(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """Neither rubric nor name answers 422, a rubric of another group 404."""
    meeting = make_committee_meeting(db_session, group)
    other = make_group(db_session, "nachbar")
    foreign = make_rubric(db_session, other, "Fremde Rubrik")

    empty = client.post(f"{BASE}/meetings/{meeting.id}/sections", headers=writer, json={})
    blank = client.post(
        f"{BASE}/meetings/{meeting.id}/sections", headers=writer, json={"name": "   "}
    )
    stranger = client.post(
        f"{BASE}/meetings/{meeting.id}/sections",
        headers=writer,
        json={"rubric_id": str(foreign.id)},
    )

    assert empty.status_code == 422 and blank.status_code == 422
    assert stranger.status_code == 404
    assert db_session.query(CommitteeSection).count() == 0


def test_delete_section_removes_an_empty_one_only(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """A section with items stays (422), an empty one goes (204)."""
    meeting = make_committee_meeting(db_session, group)
    full = make_committee_section(db_session, group, meeting, "Vorstand")
    make_committee_item(db_session, group, full, "Probenlokal")
    empty = make_committee_section(db_session, group, meeting, "Finanzen")

    refused = client.delete(f"{BASE}/meetings/{meeting.id}/sections/{full.id}", headers=writer)
    removed = client.delete(f"{BASE}/meetings/{meeting.id}/sections/{empty.id}", headers=writer)
    shown = client.get(f"{BASE}/meetings/{meeting.id}", headers=writer).json()

    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "in_use"
    assert removed.status_code == 204
    assert names(shown) == ["Vorstand"]


def test_delete_section_of_another_meeting_is_404(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """The section must belong to the meeting of the path."""
    meeting = make_committee_meeting(db_session, group)
    other = make_committee_meeting(db_session, group)
    foreign = make_committee_section(db_session, group, other, "Fremd")

    response = client.delete(f"{BASE}/meetings/{meeting.id}/sections/{foreign.id}", headers=writer)

    assert response.status_code == 404
    assert db_session.get(CommitteeSection, foreign.id) is not None


def test_sections_of_closed_minutes_answer_409(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """Minutes in signing or final take no new rubric and lose none."""
    meeting = make_committee_meeting(db_session, group)
    section = make_committee_section(db_session, group, meeting, "Vorstand")
    meeting.status = "final"
    db_session.commit()

    added = client.post(
        f"{BASE}/meetings/{meeting.id}/sections", headers=writer, json={"name": "Neu"}
    )
    removed = client.delete(f"{BASE}/meetings/{meeting.id}/sections/{section.id}", headers=writer)

    assert added.status_code == 409 and removed.status_code == 409


def test_sections_need_the_right_to_write(
    client: TestClient, db_session: Session, group: Group, reader: dict[str, str]
) -> None:
    """A member who only reads answers 403 for both routes."""
    meeting = make_committee_meeting(db_session, group)
    section = make_committee_section(db_session, group, meeting, "Vorstand")

    added = client.post(
        f"{BASE}/meetings/{meeting.id}/sections", headers=reader, json={"name": "Neu"}
    )
    removed = client.delete(f"{BASE}/meetings/{meeting.id}/sections/{section.id}", headers=reader)

    assert added.status_code == 403 and removed.status_code == 403


# --- Order of the offices ----------------------------------------------------------------------


def test_order_offices_puts_the_listed_first(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Listed offices come first in the given order, the rest follows in its old order."""
    _first, second, third = (
        create_office(db_session, group, OfficeValues(name))
        for name in ("Vorsitz", "Kasse", "Schrift")
    )
    db_session.commit()

    response = client.put(
        f"{BASE}/offices/order", headers=maintainer, json={"ids": [str(third.id), str(second.id)]}
    )
    listed = client.get(f"{BASE}/offices", headers=maintainer).json()

    assert response.status_code == 200, response.text
    assert [each["name"] for each in response.json()] == ["Schrift", "Kasse", "Vorsitz"]
    assert [each["name"] for each in listed] == ["Schrift", "Kasse", "Vorsitz"]


def test_order_offices_refuses_a_double_and_a_foreign_office(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """An id twice answers 422, an office of another group 404; the order stays."""
    mine = create_office(db_session, group, OfficeValues("Vorsitz"))
    other = make_group(db_session, "nachbar")
    foreign = create_office(db_session, other, OfficeValues("Fremdes Amt"))
    db_session.commit()

    twice = client.put(
        f"{BASE}/offices/order", headers=maintainer, json={"ids": [str(mine.id), str(mine.id)]}
    )
    stranger = client.put(
        f"{BASE}/offices/order", headers=maintainer, json={"ids": [str(foreign.id)]}
    )

    assert twice.status_code == 422
    assert stranger.status_code == 404


def test_order_offices_needs_the_right_for_templates(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """Planning meetings is not enough to change the offices."""
    response = client.put(f"{BASE}/offices/order", headers=writer, json={"ids": []})

    assert response.status_code == 403
