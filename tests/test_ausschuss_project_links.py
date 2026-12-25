# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the links between the minutes of the committee and projects of the organisation (#772).

Linking (several projects per item, a decision), the state with progress and "seit der letzten
Sitzung", taking it over (the minutes stay fixed after closing), the rights and the module switches
(no content and no error), foreign groups, what the state must not hold, the way back from the
project, and that the two modules do not import each other. Groups, names and dates are invented.
"""

# ruff: noqa: F811
import ast
import pathlib
from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

import tutti.modules as modules_package
from tests.factories import (
    make_committee_item,
    make_committee_meeting,
    make_committee_section,
    make_group,
    make_project,
)
from tests.test_ausschuss_meetings_api import (  # noqa: F401 - fixtures of the meeting routes
    _limited,
    idp,
    maintainer,
)
from tutti.models import (
    CommitteeDecisionLink,
    CommitteeItem,
    CommitteeItemLink,
    CommitteeMeeting,
    CommitteeSection,
    Group,
    MeetingStatus,
    TaskStatus,
    User,
)
from tutti.modules.ausschuss.decisions import DecisionValues, create_decision
from tutti.modules.ausschuss.meetings import close_meeting
from tutti.modules.organisation.checklists import (
    ChecklistValues,
    ItemValues,
    create_checklist,
    set_item_checked,
)
from tutti.modules.organisation.notes import NoteValues, create_note
from tutti.modules.organisation.service import (
    MilestoneValues,
    TaskValues,
    create_milestone,
    create_task,
    set_milestone_reached,
    set_task_status,
)

API = "/api/v1/g/beispiel/committee"
ORGANISATION = "/api/v1/g/beispiel/organisation"
FIRST_DAY = date(2026, 1, 10)
SECOND_DAY = date(2026, 2, 10)


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the modules Ausschuss and Organisation switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    group = make_group(db_session, "beispiel")
    group.enabled_modules = [*group.enabled_modules, "ausschuss", "organisation"]
    db_session.commit()
    return group


def an_item(
    db: Session, group: Group, day: date, *, confidential: bool = False, held: bool = False
) -> CommitteeItem:
    """Creates a meeting with one agenda item.

    :param db: Database session.
    :param group: The group.
    :param day: Day of the meeting.
    :param confidential: Whether the item is confidential.
    :param held: Whether the meeting took place (status ``running``).
    :return: The item.
    """
    meeting = make_committee_meeting(db, group, day)
    if held:
        meeting.status = MeetingStatus.RUNNING
        db.commit()
    section = make_committee_section(db, group, meeting)
    return make_committee_item(db, group, section, "Sommerfest", confidential=confidential)


def meeting_of(db: Session, item: CommitteeItem) -> CommitteeMeeting:
    """Loads the meeting an item belongs to.

    :param db: Database session.
    :param item: The item.
    :return: The meeting.
    """
    section = db.get(CommitteeSection, item.section_id)
    return db.get(CommitteeMeeting, section.meeting_id)


def link(client: TestClient, headers: dict[str, str], item: CommitteeItem, project) -> dict:  # noqa: ANN001
    """Links an item to a project through the API and returns the answer.

    :param client: Test client.
    :param headers: Authorization header.
    :param item: The item.
    :param project: The project.
    :return: The link as JSON.
    """
    response = client.post(
        f"{API}/items/{item.id}/links", headers=headers, json={"project_id": str(project.id)}
    )
    assert response.status_code == 201, response.text
    return response.json()


def a_project_with_content(db: Session, group: Group, user: User):  # noqa: ANN201
    """Creates the project "Sommerfest" with a checklist, tasks, a milestone and a note.

    :param db: Database session.
    :param group: The group.
    :param user: Who ticks and writes.
    :return: The project.
    """
    project = make_project(db, group, "Sommerfest")
    checklist = create_checklist(
        db,
        group,
        project,
        ChecklistValues("Getränke"),
        [ItemValues("Bier"), ItemValues("Wasser"), ItemValues("Saft")],
    )
    db.flush()
    from tutti.modules.organisation.checklists import items as checklist_items

    first = checklist_items(db, checklist)[0]
    set_item_checked(db, first, True, user)
    task = create_task(db, group, project, TaskValues(title="Zelt bestellen"))
    set_task_status(db, task, TaskStatus.DONE, user)
    create_task(db, group, project, TaskValues(title="Plakate drucken", due_on=date(2027, 6, 1)))
    milestone = create_milestone(db, group, project, MilestoneValues("Zusagen", date(2026, 3, 1)))
    set_milestone_reached(db, milestone, date(2026, 3, 2))
    create_milestone(db, group, project, MilestoneValues("Aufbau", date(2027, 6, 11)))
    create_note(db, group, project, NoteValues(title="Wetter", body="Regen möglich"), user)
    db.commit()
    return project


def org_headers(db: Session, group: Group, idp, subject: str = "sub-org") -> dict[str, str]:
    """Makes a member who reads the organisation and reads and writes the minutes.

    :param db: Database session.
    :param group: The group.
    :param idp: Fake IdP.
    :param subject: OIDC subject.
    :return: Authorization header.
    """
    return _limited(
        db, group, idp, subject, "ausschuss.lesen", "ausschuss.schreiben", "organisation.lesen"
    )[0]


def test_an_item_links_several_projects_and_the_answer_lists_them(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Two projects at one item; the meeting shows both; a second link of one project is 422."""
    item = an_item(db_session, group, FIRST_DAY)
    first = make_project(db_session, group, "Sommerfest")
    second = make_project(db_session, group, "Jugendlager")

    link(client, maintainer, item, first)
    link(client, maintainer, item, second)
    again = client.post(
        f"{API}/items/{item.id}/links", headers=maintainer, json={"project_id": str(first.id)}
    )
    listed = client.get(f"{API}/items/{item.id}/links", headers=maintainer).json()

    assert again.status_code == 409
    assert sorted(entry["label"] for entry in listed) == ["Jugendlager", "Sommerfest"]
    assert all(entry["visible"] and not entry["gone"] for entry in listed)


def test_state_has_progress_and_what_is_new_since_the_last_meeting(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Progress per list, the open task with its day, and "since" from the previous meeting."""
    user = db_session.scalars(select(User)).first()
    project = a_project_with_content(db_session, group, user)
    earlier = an_item(db_session, group, FIRST_DAY, held=True)
    link(client, maintainer, earlier, project)
    # What was done before the first meeting does not count as new
    old_task = create_task(db_session, group, project, TaskValues(title="Alter Kram"))
    set_task_status(db_session, old_task, TaskStatus.DONE, user)
    old_task.completed_at = datetime(2025, 12, 1, tzinfo=UTC)
    db_session.commit()
    current = an_item(db_session, group, SECOND_DAY)
    created = link(client, maintainer, current, project)

    response = client.get(
        f"{API}/items/{current.id}/links/{created['id']}/status", headers=maintainer
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["since"] is not None
    stand = body["stand"]
    assert [(c["name"], c["checked"], c["total"]) for c in stand["checklists"]] == [
        ("Getränke", 1, 3)
    ]
    assert [t["title"] for t in stand["done_tasks"]] == ["Zelt bestellen"]
    assert [(t["title"], t["due_on"]) for t in stand["open_tasks"]] == [
        ("Plakate drucken", "2027-06-01")
    ]
    assert [m["name"] for m in stand["reached_milestones"]] == ["Zusagen"]
    assert [m["name"] for m in stand["next_milestones"]] == ["Aufbau"]
    assert [n["title"] for n in stand["notes"]] == ["Wetter"]


def test_without_an_earlier_meeting_the_state_has_no_since_part(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """The first meeting that links the project gets the whole list, no "done since" part."""
    user = db_session.scalars(select(User)).first()
    project = a_project_with_content(db_session, group, user)
    item = an_item(db_session, group, SECOND_DAY)
    created = link(client, maintainer, item, project)

    body = client.get(
        f"{API}/items/{item.id}/links/{created['id']}/status", headers=maintainer
    ).json()

    assert body["since"] is None
    assert body["stand"]["done_tasks"] == [] and body["stand"]["reached_milestones"] == []
    assert body["stand"]["tasks_done"] == 1


def test_the_state_never_holds_helpers_shifts_or_contacts(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Only the four parts of the project are in the answer."""
    user = db_session.scalars(select(User)).first()
    project = a_project_with_content(db_session, group, user)
    item = an_item(db_session, group, SECOND_DAY)
    created = link(client, maintainer, item, project)

    stand = client.get(
        f"{API}/items/{item.id}/links/{created['id']}/status", headers=maintainer
    ).json()["stand"]

    assert set(stand) == {
        "project_id",
        "name",
        "status",
        "status_label",
        "since",
        "checklists",
        "tasks_done",
        "tasks_total",
        "done_tasks",
        "open_tasks",
        "open_tasks_total",
        "reached_milestones",
        "next_milestones",
        "notes",
    }
    for entry in stand["done_tasks"] + stand["open_tasks"]:
        assert set(entry) == {"title", "due_on", "done_on"}


def test_adopting_writes_text_and_the_minutes_stay_fixed_after_closing(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """The text lands in the result; a later change of the project leaves closed minutes alone."""
    user = db_session.scalars(select(User)).first()
    project = a_project_with_content(db_session, group, user)
    item = an_item(db_session, group, SECOND_DAY, held=True)
    created = link(client, maintainer, item, project)

    adopted = client.post(
        f"{API}/items/{item.id}/links/{created['id']}/status/adopt",
        headers=maintainer,
        json={"parts": ["checklists", "tasks"]},
    )

    assert adopted.status_code == 200, adopted.text
    body = adopted.json()
    assert "Getränke" in body["item"]["result"] and "Plakate drucken" in body["item"]["result"]
    assert "Aufbau" not in body["item"]["result"]
    assert body["link"]["adopted"]["checklists"][0]["checked"] == 1
    assert body["link"]["adopted"]["next_milestones"] == []
    meeting = meeting_of(db_session, item)
    meeting.status = MeetingStatus.REVIEW
    db_session.flush()
    close_meeting(db_session, meeting, user, require_signatures=False)
    db_session.commit()
    result_before = db_session.get(CommitteeItem, item.id).result
    project.name = "Umbenannt"
    create_task(db_session, group, project, TaskValues(title="Neu nach Abschluss"))
    db_session.commit()

    db_session.expire_all()
    assert db_session.get(CommitteeItem, item.id).result == result_before
    stored = db_session.scalars(select(CommitteeItemLink)).one()
    assert stored.status_snapshot["name"] == "Sommerfest"
    snapshot_links = db_session.get(CommitteeMeeting, meeting.id).snapshot["links"]
    assert snapshot_links[0]["status_snapshot"]["name"] == "Sommerfest"
    assert "Neu nach Abschluss" not in str(snapshot_links)
    locked = client.post(
        f"{API}/items/{item.id}/links/{created['id']}/status/adopt", headers=maintainer, json={}
    )
    assert locked.status_code == 409


def test_without_organisation_read_there_is_no_content_and_no_error(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str], idp
) -> None:
    """A member of the committee without ``organisation.lesen`` sees the link without a title."""
    project = make_project(db_session, group, "Sommerfest")
    item = an_item(db_session, group, FIRST_DAY)
    created = link(client, maintainer, item, project)
    plain, _membership = _limited(
        db_session, group, idp, "sub-plain", "ausschuss.lesen", "ausschuss.schreiben"
    )

    listed = client.get(f"{API}/items/{item.id}/links", headers=plain)
    status = client.get(f"{API}/items/{item.id}/links/{created['id']}/status", headers=plain)
    search = client.get(f"{API}/linkable-projects", headers=plain)

    assert listed.status_code == 200
    assert listed.json()[0]["label"] == "Verknüpftes Projekt"
    assert listed.json()[0]["project_id"] is None and not listed.json()[0]["visible"]
    assert "Sommerfest" not in listed.text
    assert status.status_code == 403 and search.status_code == 403


def test_with_the_organisation_off_nothing_is_shown_and_nothing_fails(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """The links stay in the data, the answers hide them, choosing a project is 404."""
    project = make_project(db_session, group, "Sommerfest")
    item = an_item(db_session, group, FIRST_DAY)
    link(client, maintainer, item, project)
    group.enabled_modules = [key for key in group.enabled_modules if key != "organisation"]
    db_session.commit()

    listed = client.get(f"{API}/items/{item.id}/links", headers=maintainer)
    search = client.get(f"{API}/linkable-projects", headers=maintainer)

    assert listed.status_code == 200
    assert listed.json()[0]["label"] == "Verknüpftes Projekt" and "Sommerfest" not in listed.text
    assert search.status_code == 404


def test_a_project_or_item_of_another_group_is_404(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Neither a foreign project nor a foreign item can be linked or reached."""
    other = make_group(db_session, "nachbar")
    other.enabled_modules = [*other.enabled_modules, "ausschuss", "organisation"]
    db_session.commit()
    foreign_project = make_project(db_session, other, "Fremdfest")
    foreign_item = an_item(db_session, other, FIRST_DAY)
    own_item = an_item(db_session, group, FIRST_DAY)

    project_response = client.post(
        f"{API}/items/{own_item.id}/links",
        headers=maintainer,
        json={"project_id": str(foreign_project.id)},
    )
    item_response = client.get(f"{API}/items/{foreign_item.id}/links", headers=maintainer)

    assert project_response.status_code == 404
    assert item_response.status_code == 404


def test_the_way_back_names_the_meetings_and_hides_confidential_items(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str], idp
) -> None:
    """The project lists held meetings; planned meetings and confidential items are missing."""
    project = make_project(db_session, group, "Sommerfest")
    open_item = an_item(db_session, group, FIRST_DAY, held=True)
    secret_item = an_item(db_session, group, SECOND_DAY, confidential=True, held=True)
    planned = an_item(db_session, group, date(2026, 3, 10))
    for item in (open_item, secret_item, planned):
        link(client, maintainer, item, project)
    headers = org_headers(db_session, group, idp)

    response = client.get(f"{ORGANISATION}/projects/{project.id}/committee", headers=headers)

    assert response.status_code == 200, response.text
    days = [entry["day"] for entry in response.json()]
    assert days == [FIRST_DAY.isoformat()]
    only_org, _m = _limited(db_session, group, idp, "sub-only-org", "organisation.lesen")
    assert (
        client.get(f"{ORGANISATION}/projects/{project.id}/committee", headers=only_org).json() == []
    )


def test_a_decision_links_to_a_project_and_shows_in_the_project(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str], idp
) -> None:
    """A decision of a held meeting names the project and appears in its list."""
    project = make_project(db_session, group, "Sommerfest")
    item = an_item(db_session, group, FIRST_DAY, held=True)
    meeting = meeting_of(db_session, item)
    decision = create_decision(
        db_session, group, meeting, DecisionValues(text="Das Sommerfest findet statt.")
    )
    db_session.commit()

    created = client.post(
        f"{API}/decisions/{decision.id}/links",
        headers=maintainer,
        json={"project_id": str(project.id)},
    )

    assert created.status_code == 201, created.text
    assert db_session.scalars(select(CommitteeDecisionLink)).one().ref_id == project.id
    headers = org_headers(db_session, group, idp)
    back = client.get(f"{ORGANISATION}/projects/{project.id}/committee", headers=headers).json()
    assert "Das Sommerfest findet statt." in str(back)
    removed = client.delete(
        f"{API}/decisions/{decision.id}/links/{created.json()['id']}", headers=maintainer
    )
    assert removed.status_code == 204


def test_unlinking_needs_the_right_of_the_organisation_too(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str], idp
) -> None:
    """A writer who may not see the project cannot untie it, for an item or a decision."""
    project = make_project(db_session, group, "Sommerfest")
    item = an_item(db_session, group, FIRST_DAY, held=True)
    meeting = meeting_of(db_session, item)
    decision = create_decision(db_session, group, meeting, DecisionValues(text="Das Fest."))
    db_session.commit()
    item_link = link(client, maintainer, item, project)
    decision_link = client.post(
        f"{API}/decisions/{decision.id}/links",
        headers=maintainer,
        json={"project_id": str(project.id)},
    ).json()
    plain, _m = _limited(
        db_session, group, idp, "sub-plain-writer", "ausschuss.lesen", "ausschuss.schreiben"
    )

    from_item = client.delete(f"{API}/items/{item.id}/links/{item_link['id']}", headers=plain)
    from_decision = client.delete(
        f"{API}/decisions/{decision.id}/links/{decision_link['id']}", headers=plain
    )

    assert from_item.status_code == 403 and from_decision.status_code == 403
    assert len(db_session.scalars(select(CommitteeItemLink)).all()) == 1
    assert len(db_session.scalars(select(CommitteeDecisionLink)).all()) == 1
    allowed = client.delete(f"{API}/items/{item.id}/links/{item_link['id']}", headers=maintainer)
    assert allowed.status_code == 204


def test_a_deleted_project_stays_as_a_link_that_is_gone(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """The link keeps the name, says `gone`, has no state, and taking over is refused (422)."""
    project = make_project(db_session, group, "Sommerfest")
    item = an_item(db_session, group, FIRST_DAY, held=True)
    meeting = meeting_of(db_session, item)
    decision = create_decision(db_session, group, meeting, DecisionValues(text="Das Fest."))
    db_session.commit()
    created = link(client, maintainer, item, project)
    client.post(
        f"{API}/decisions/{decision.id}/links",
        headers=maintainer,
        json={"project_id": str(project.id)},
    )
    db_session.delete(project)
    db_session.commit()

    listed = client.get(f"{API}/items/{item.id}/links", headers=maintainer).json()
    decided = client.get(f"{API}/decisions/{decision.id}/links", headers=maintainer).json()
    state = client.get(f"{API}/items/{item.id}/links/{created['id']}/status", headers=maintainer)
    adopt = client.post(
        f"{API}/items/{item.id}/links/{created['id']}/status/adopt", headers=maintainer, json={}
    )

    for entry in (*listed, *decided):
        assert entry["gone"] is True and entry["label"] == "Sommerfest"
        assert entry["status"] is None and entry["path"] is None
    assert state.status_code == 200 and state.json()["gone"] and state.json()["stand"] is None
    assert adopt.status_code == 409


def test_taking_over_before_the_meeting_runs_is_refused(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """The API takes the state over only while the meeting runs or is in review, like the page."""
    user = db_session.scalars(select(User)).first()
    project = a_project_with_content(db_session, group, user)
    item = an_item(db_session, group, SECOND_DAY)
    created = link(client, maintainer, item, project)

    adopt = client.post(
        f"{API}/items/{item.id}/links/{created['id']}/status/adopt", headers=maintainer, json={}
    )

    assert adopt.status_code == 409
    assert db_session.get(CommitteeItem, item.id).result in (None, "")


def test_the_history_keeps_no_title_of_a_project(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Linking, taking over and unlinking record the id, never the name of the project."""
    from tutti.models import ObjectEvent

    user = db_session.scalars(select(User)).first()
    project = a_project_with_content(db_session, group, user)
    item = an_item(db_session, group, SECOND_DAY, held=True)
    decision = create_decision(
        db_session, group, meeting_of(db_session, item), DecisionValues(text="Das Fest.")
    )
    db_session.commit()
    created = link(client, maintainer, item, project)
    client.post(
        f"{API}/items/{item.id}/links/{created['id']}/status/adopt", headers=maintainer, json={}
    )
    client.delete(f"{API}/items/{item.id}/links/{created['id']}", headers=maintainer)
    other = client.post(
        f"{API}/decisions/{decision.id}/links",
        headers=maintainer,
        json={"project_id": str(project.id)},
    ).json()
    client.delete(f"{API}/decisions/{decision.id}/links/{other['id']}", headers=maintainer)

    events = db_session.scalars(
        select(ObjectEvent).where(
            ObjectEvent.event.in_(["project_linked", "project_adopted", "project_unlinked"])
        )
    ).all()

    assert sorted(event.event for event in events) == [
        "project_adopted",
        "project_linked",
        "project_linked",
        "project_unlinked",
        "project_unlinked",
    ]
    assert all("Sommerfest" not in str(event.data) for event in events)
    assert all(event.data["id"] == str(project.id) for event in events)


def test_an_earlier_version_of_the_minutes_hides_projects_without_the_right(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str], idp
) -> None:
    """`GET …/versions/{id}/minutes` redacts titles and kept states like the minutes do."""
    from tutti.models import CommitteeMeetingVersion

    user = db_session.scalars(select(User)).first()
    project = a_project_with_content(db_session, group, user)
    item = an_item(db_session, group, SECOND_DAY, held=True)
    meeting = meeting_of(db_session, item)
    decision = create_decision(db_session, group, meeting, DecisionValues(text="Das Fest."))
    db_session.commit()
    created = link(client, maintainer, item, project)
    client.post(
        f"{API}/items/{item.id}/links/{created['id']}/status/adopt", headers=maintainer, json={}
    )
    client.post(
        f"{API}/decisions/{decision.id}/links",
        headers=maintainer,
        json={"project_id": str(project.id)},
    )
    meeting.status = MeetingStatus.REVIEW
    db_session.flush()
    close_meeting(db_session, meeting, user, require_signatures=False)
    db_session.refresh(meeting)
    version = CommitteeMeetingVersion(
        group_id=group.id,
        meeting_id=meeting.id,
        snapshot=meeting.snapshot,
        snapshot_sha256="a" * 64,
        reopened_reason="Korrektur",
    )
    db_session.add(version)
    db_session.commit()
    url = f"{API}/meetings/{meeting.id}/versions/{version.id}/minutes"
    reader, _m = _limited(db_session, group, idp, "sub-minutes-reader", "ausschuss.lesen")
    org = org_headers(db_session, group, idp)

    hidden = client.get(url, headers=reader)
    shown = client.get(url, headers=org)

    assert hidden.status_code == 200 and shown.status_code == 200
    # The text taken over is part of the minutes and stays; the links keep no title and no state
    assert [entry["label"] for entry in hidden.json()["links"]] == ["Verknüpftes Projekt"]
    assert hidden.json()["links"][0]["status_snapshot"] is None
    assert hidden.json()["links"][0]["ref_id"] is None
    assert all(entry["label"] == "Verknüpftes Projekt" for entry in hidden.json()["decision_links"])
    assert shown.json()["links"][0]["status_snapshot"]["name"] == "Sommerfest"
    assert shown.json()["decision_links"][0]["ref_id"] == str(project.id)


def test_the_member_view_of_closed_minutes_has_no_links_of_decisions(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """A club member reads the course of the meeting; neither item links nor decision links."""
    from tutti.modules.ausschuss.assembly_member_api import member_minutes

    user = db_session.scalars(select(User)).first()
    project = make_project(db_session, group, "Sommerfest")
    item = an_item(db_session, group, SECOND_DAY, held=True)
    meeting = meeting_of(db_session, item)
    decision = create_decision(db_session, group, meeting, DecisionValues(text="Das Fest."))
    db_session.commit()
    link(client, maintainer, item, project)
    client.post(
        f"{API}/decisions/{decision.id}/links",
        headers=maintainer,
        json={"project_id": str(project.id)},
    )
    meeting.status = MeetingStatus.REVIEW
    db_session.flush()
    close_meeting(db_session, meeting, user, require_signatures=False)
    meeting.status = MeetingStatus.FINAL
    db_session.commit()

    member = member_minutes(db_session, meeting, can_read=False)
    committee = member_minutes(db_session, meeting, can_read=True)

    assert member is not None and committee is not None
    assert member.links == [] and member.decision_links == []
    assert len(committee.decision_links) == 1
    assert committee.decision_links[0].label == "Verknüpftes Projekt"


def test_committee_and_organisation_do_not_import_each_other() -> None:
    """Neither of the two modules imports the other (``tutti.project_links`` is the way)."""
    root = pathlib.Path(modules_package.__file__).parent
    offences = []
    for path in root.glob("*/**/*.py"):
        own = path.relative_to(root).parts[0]
        if own not in {"ausschuss", "organisation"}:
            continue
        other = "organisation" if own == "ausschuss" else "ausschuss"
        for node in ast.walk(ast.parse(path.read_text())):
            names = []
            if isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            elif isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            for name in names:
                parts = name.split(".")
                if parts[:2] == ["tutti", "modules"] and len(parts) > 2 and parts[2] == other:
                    offences.append(f"{path.relative_to(root)}: {name}")
    assert offences == []
