# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the pages of the committee that link projects of the organisation (#772).

The dialog "Projekt verknüpfen" at an agenda item (only with ``organisation.lesen`` and a running
organisation), linking, unlinking and taking over a state through the forms, the state shown below
the item and what is new since the last meeting, the closed minutes that show only the state taken
over, decisions with a project, the section "Besprochen im Ausschuss" of the project, the PDF and
the rights (403, 404, hidden content). Groups, names and dates are invented.
"""

from datetime import date
from itertools import count

import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import make_committee_item, make_group, make_project
from tests.helpers import count_queries, log_in
from tests.test_ausschuss_meeting_pages import with_permissions
from tests.test_ausschuss_project_links import (
    FIRST_DAY,
    SECOND_DAY,
    a_project_with_content,
    an_item,
    meeting_of,
)
from tutti.config import Settings
from tutti.models import (
    CommitteeDecisionLink,
    CommitteeItem,
    CommitteeItemLink,
    CommitteeMeeting,
    CommitteeSection,
    Group,
    MeetingStatus,
    ProjectStatus,
    User,
)
from tutti.modules.ausschuss.access import CONFIDENTIAL, READ, WRITE
from tutti.modules.ausschuss.decisions import DecisionValues, create_decision
from tutti.modules.ausschuss.meetings import close_meeting
from tutti.modules.organisation.access import READ as ORGANISATION_READ

BASE = "/g/beispiel/committee"
ORGANISATION = "/g/beispiel/organisation"

# Makes names unique. Random text would now and then hold just what a test looks for on a page.
NUMBERS = count(1)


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


def sign_in(client: TestClient, settings: Settings, db: Session, group: Group, *keys: str) -> User:
    """Logs in a member with exactly the given permissions.

    :param client: Test client.
    :param settings: Settings of the app.
    :param db: Database session.
    :param group: The group.
    :param keys: Permission keys.
    :return: The user.
    """
    user, _membership = with_permissions(db, group, f"Person {next(NUMBERS)}", *keys)
    log_in(client, user, settings)
    return user


def minutes_of(meeting: CommitteeMeeting) -> str:
    """Builds the path of the page of the minutes.

    :param meeting: The meeting.
    :return: ``/g/beispiel/committee/meetings/<id>/minutes``.
    """
    return f"{BASE}/meetings/{meeting.id}/minutes"


def running(db: Session, item: CommitteeItem) -> CommitteeMeeting:
    """Starts the meeting of an item, so its minutes are written.

    :param db: Database session.
    :param item: The item.
    :return: The meeting.
    """
    meeting = meeting_of(db, item)
    meeting.status = MeetingStatus.RUNNING
    db.commit()
    return meeting


def link_by_form(client: TestClient, meeting: CommitteeMeeting, item: CommitteeItem, project):  # noqa: ANN001, ANN201
    """Links a project to an item the way the dialog does.

    :param client: Logged-in client.
    :param meeting: The meeting.
    :param item: The item.
    :param project: The project.
    :return: The response after the redirect.
    """
    return client.post(
        f"{BASE}/meetings/{meeting.id}/items/{item.id}/projects",
        data={"project": str(project.id), "return_to": f"{minutes_of(meeting)}#item-{item.id}"},
    )


def stand_of(client: TestClient, meeting: CommitteeMeeting, item: CommitteeItem, link):  # noqa: ANN001, ANN201
    """Loads the box "Stand des Projekts" the way the page does when it is opened.

    :param client: Logged-in client.
    :param meeting: The meeting.
    :param item: The item.
    :param link: The link of the item.
    :return: The response with the fragment.
    """
    return client.get(f"{BASE}/meetings/{meeting.id}/items/{item.id}/projects/{link.id}/stand")


# --- The button and the dialog ----------------------------------------------------------------


def test_button_and_dialog_show_only_with_the_right_of_the_organisation(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """With ``organisation.lesen`` the item offers "Projekt verknüpfen", without it nothing."""
    item = an_item(db_session, group, SECOND_DAY)
    meeting = running(db_session, item)
    make_project(db_session, group, "Sommerfest")
    sign_in(client, settings, db_session, group, READ, WRITE, ORGANISATION_READ)

    with_right = client.get(minutes_of(meeting))
    assert with_right.status_code == 200
    assert "Projekt verknüpfen" in with_right.text and 'id="project-modal"' in with_right.text
    assert "committee-projects.js" in with_right.text

    other = TestClient(client.app)
    sign_in(other, settings, db_session, group, READ, WRITE)
    without = other.get(minutes_of(meeting))
    assert without.status_code == 200
    assert "Projekt verknüpfen" not in without.text and "project-modal" not in without.text


def test_a_box_that_cannot_load_gets_a_hint_the_script_shows(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The box carries the translated hint; the script swaps it in on an error, also for readers."""
    user = sign_in(client, settings, db_session, group, READ, WRITE, ORGANISATION_READ)
    item = an_item(db_session, group, SECOND_DAY)
    meeting = running(db_session, item)
    link_by_form(client, meeting, item, a_project_with_content(db_session, group, user))
    reader = TestClient(client.app)
    sign_in(reader, settings, db_session, group, READ, ORGANISATION_READ)

    for visitor in (client, reader):
        page = visitor.get(minutes_of(meeting)).text
        assert 'data-stand-error="Der Stand lässt sich gerade nicht laden."' in page
        assert "committee-projects.js" in page
    script = client.get("/static/js/committee-projects.js").text
    assert "htmx:responseError" in script and "data-stand-error" in script
    assert "innerHTML" not in script


def test_the_button_is_missing_for_a_reader_and_while_the_organisation_is_off(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A reader without the right to write, and a group without the organisation, get no button."""
    item = an_item(db_session, group, SECOND_DAY)
    meeting = running(db_session, item)
    sign_in(client, settings, db_session, group, READ, ORGANISATION_READ)
    assert "Projekt verknüpfen" not in client.get(minutes_of(meeting)).text

    writer = TestClient(client.app)
    sign_in(writer, settings, db_session, group, READ, WRITE, ORGANISATION_READ)
    assert "Projekt verknüpfen" in writer.get(minutes_of(meeting)).text
    group.enabled_modules = [key for key in group.enabled_modules if key != "organisation"]
    db_session.commit()
    off = writer.get(minutes_of(meeting))
    assert off.status_code == 200 and "Projekt verknüpfen" not in off.text


def test_the_search_lists_running_projects_first_and_marks_linked_ones(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The dialog fragment shows running projects first and finds by name."""
    item = an_item(db_session, group, SECOND_DAY)
    meeting = running(db_session, item)
    done = make_project(db_session, group, "Adventskonzert")
    done.status = ProjectStatus.PLANNING
    live = make_project(db_session, group, "Sommerfest")
    live.status = ProjectStatus.RUNNING
    db_session.commit()
    sign_in(client, settings, db_session, group, READ, WRITE, ORGANISATION_READ)
    url = f"{BASE}/meetings/{meeting.id}/project-search?target=item&id={item.id}"

    page = client.get(url).text
    assert page.index("Sommerfest") < page.index("Adventskonzert")
    found = client.get(url + "&q=sommer").text
    assert "Sommerfest" in found and "Adventskonzert" not in found
    link_by_form(client, meeting, item, live)
    assert "Verknüpft" in client.get(url).text
    assert "Kein Projekt passt" in client.get(url + "&q=zzz").text


def test_the_search_answers_403_404_and_refuses_foreign_objects(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """No right: 403; organisation off: 404; an item of another group: 404."""
    item = an_item(db_session, group, SECOND_DAY)
    meeting = running(db_session, item)
    foreign_group = make_group(db_session, "fremd")
    foreign_group.enabled_modules = [*foreign_group.enabled_modules, "ausschuss"]
    foreign_item = an_item(db_session, foreign_group, SECOND_DAY)
    db_session.commit()
    url = f"{BASE}/meetings/{meeting.id}/project-search?target=item&id="
    sign_in(client, settings, db_session, group, READ, WRITE)
    assert client.get(url + str(item.id)).status_code == 403

    reader = TestClient(client.app)
    sign_in(reader, settings, db_session, group, READ, WRITE, ORGANISATION_READ)
    assert reader.get(url + str(foreign_item.id)).status_code == 404
    assert reader.get(url + "kein-id").status_code == 404
    assert reader.get(url.replace("item", "other") + str(item.id)).status_code == 404
    group.enabled_modules = [key for key in group.enabled_modules if key != "organisation"]
    db_session.commit()
    assert reader.get(url + str(item.id)).status_code == 404


# --- Linking, state, taking over ----------------------------------------------------------------


def test_linking_shows_the_state_and_unlinking_removes_the_project(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The page lists the project with its progress; "Lösen" removes only the link."""
    user = sign_in(client, settings, db_session, group, READ, WRITE, ORGANISATION_READ)
    project = a_project_with_content(db_session, group, user)
    item = an_item(db_session, group, SECOND_DAY)
    meeting = running(db_session, item)

    answer = link_by_form(client, meeting, item, project)

    assert answer.status_code == 200 and "verknüpft" in answer.text
    # The page names the box; the state is read when the box is opened, not with the page
    assert "Sommerfest" in answer.text and "Stand des Projekts" in answer.text
    assert "Plakate drucken" not in answer.text and "Stand übernehmen" not in answer.text
    link = db_session.scalars(select(CommitteeItemLink)).one()
    assert f"projects/{link.id}/stand" in answer.text
    opened = stand_of(client, meeting, item, link)
    assert opened.status_code == 200
    for text in ("Getränke", "1/3", "Plakate drucken", "Aufbau", "Stand übernehmen"):
        assert text in opened.text, text
    assert "für alle sichtbar" in opened.text
    again = link_by_form(client, meeting, item, project)
    assert "schon verknüpft" in again.text or "bereits" in again.text
    removed = client.post(
        f"{BASE}/meetings/{meeting.id}/items/{item.id}/projects/{link.id}/delete",
        data={"return_to": minutes_of(meeting)},
    )
    assert removed.status_code == 200 and "Verknüpfung gelöst" in removed.text
    assert db_session.scalars(select(CommitteeItemLink)).all() == []
    assert "Stand des Projekts" not in client.get(minutes_of(meeting)).text


def test_the_state_shows_what_is_new_since_the_last_meeting(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """In a later meeting the item names the date of the earlier one and what was done since."""
    user = sign_in(client, settings, db_session, group, READ, WRITE, ORGANISATION_READ)
    project = a_project_with_content(db_session, group, user)
    earlier_item = an_item(db_session, group, FIRST_DAY, held=True)
    earlier = meeting_of(db_session, earlier_item)
    link_by_form(client, earlier, earlier_item, project)
    item = an_item(db_session, group, SECOND_DAY)
    meeting = running(db_session, item)

    link_by_form(client, meeting, item, project)
    link = db_session.scalars(
        select(CommitteeItemLink).where(CommitteeItemLink.item_id == item.id)
    ).one()
    page = stand_of(client, meeting, item, link).text

    assert "Seit der letzten Sitzung mit diesem Projekt am 10.01.2026" in page
    assert "Seit der letzten Sitzung erledigt" in page and "Zelt bestellen" in page
    assert "Seit der letzten Sitzung abgehakt" in page and "Bier" in page


def test_taking_over_writes_the_chosen_parts_into_the_result(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """ "Stand übernehmen" appends text to the result and keeps the state with the link."""
    user = sign_in(client, settings, db_session, group, READ, WRITE, ORGANISATION_READ)
    project = a_project_with_content(db_session, group, user)
    item = an_item(db_session, group, SECOND_DAY)
    meeting = running(db_session, item)
    link_by_form(client, meeting, item, project)
    link = db_session.scalars(select(CommitteeItemLink)).one()

    answer = client.post(
        f"{BASE}/meetings/{meeting.id}/items/{item.id}/projects/{link.id}/adopt",
        data={"part": ["checklists", "tasks"], "return_to": minutes_of(meeting)},
    )

    assert answer.status_code == 200 and "Stand übernommen" in answer.text
    db_session.expire_all()
    result = db_session.get(CommitteeItem, item.id).result
    assert "Getränke" in result and "Plakate drucken" in result and "Aufbau" not in result
    stored = db_session.get(CommitteeItemLink, link.id)
    assert stored.status_snapshot["checklists"][0]["checked"] == 1 and stored.taken_at is not None
    assert "Stand übernommen am" in answer.text and "Übernommener Stand" in answer.text
    none = client.post(
        f"{BASE}/meetings/{meeting.id}/items/{item.id}/projects/{link.id}/adopt",
        data={"return_to": minutes_of(meeting)},
    )
    assert "Unbekannter Teil" in none.text


def test_closed_minutes_show_only_the_state_that_was_taken_over(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """After closing, later work in the project changes nothing and nothing can be edited."""
    user = sign_in(client, settings, db_session, group, READ, WRITE, ORGANISATION_READ)
    project = a_project_with_content(db_session, group, user)
    item = an_item(db_session, group, SECOND_DAY)
    meeting = running(db_session, item)
    link_by_form(client, meeting, item, project)
    link = db_session.scalars(select(CommitteeItemLink)).one()
    client.post(
        f"{BASE}/meetings/{meeting.id}/items/{item.id}/projects/{link.id}/adopt",
        data={"part": ["checklists"], "return_to": minutes_of(meeting)},
    )
    meeting.status = MeetingStatus.REVIEW
    db_session.flush()
    close_meeting(db_session, meeting, user, require_signatures=False)
    db_session.commit()
    from tutti.modules.organisation.service import MilestoneValues, create_milestone

    create_milestone(db_session, group, project, MilestoneValues("Neu danach", date(2027, 7, 1)))
    db_session.commit()

    page = client.get(minutes_of(meeting)).text

    assert "Übernommener Stand" in page and "Getränke" in page and "1/3" in page
    assert "Stand des Projekts" not in page and "Neu danach" not in page
    assert "Stand übernehmen" not in page and "Projekt verknüpfen" not in page
    locked = client.post(
        f"{BASE}/meetings/{meeting.id}/items/{item.id}/projects/{link.id}/adopt",
        data={"part": ["tasks"], "return_to": minutes_of(meeting)},
    )
    assert "gesperrt" in locked.text or "abgeschlossen" in locked.text


def test_without_the_right_of_the_organisation_the_link_shows_no_content(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A member of the committee sees "Verknüpftes Projekt" and nothing of the project."""
    writer = TestClient(client.app)
    user = sign_in(writer, settings, db_session, group, READ, WRITE, ORGANISATION_READ)
    project = a_project_with_content(db_session, group, user)
    item = an_item(db_session, group, SECOND_DAY)
    meeting = running(db_session, item)
    link_by_form(writer, meeting, item, project)
    link = db_session.scalars(select(CommitteeItemLink)).one()
    writer.post(
        f"{BASE}/meetings/{meeting.id}/items/{item.id}/projects/{link.id}/adopt",
        data={"part": ["checklists"], "return_to": minutes_of(meeting)},
    )
    sign_in(client, settings, db_session, group, READ, WRITE)

    page = client.get(minutes_of(meeting))

    assert page.status_code == 200
    assert "Verknüpftes Projekt" in page.text
    for text in ("Plakate drucken", "Stand des Projekts", "Übernommener Stand", "/organisation/"):
        assert text not in page.text, text
    adopt = client.post(
        f"{BASE}/meetings/{meeting.id}/items/{item.id}/projects/{link.id}/adopt",
        data={"part": ["tasks"]},
    )
    assert adopt.status_code == 403
    assert (
        client.post(
            f"{BASE}/meetings/{meeting.id}/items/{item.id}/projects",
            data={"project": str(project.id)},
        ).status_code
        == 403
    )
    # Whoever does not see the project does not untie it either, and reads no state
    removed = client.post(
        f"{BASE}/meetings/{meeting.id}/items/{item.id}/projects/{link.id}/delete", data={}
    )
    assert removed.status_code == 403
    assert stand_of(client, meeting, item, link).status_code == 403
    assert len(db_session.scalars(select(CommitteeItemLink)).all()) == 1
    assert f"projects/{link.id}/delete" not in page.text


def test_a_project_of_another_group_cannot_be_linked(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The form answers 404 for a project that belongs to another group."""
    foreign_group = make_group(db_session, "fremd")
    foreign_group.enabled_modules = [*foreign_group.enabled_modules, "organisation"]
    foreign = make_project(db_session, foreign_group, "Fremdes Fest")
    item = an_item(db_session, group, SECOND_DAY)
    meeting = running(db_session, item)
    sign_in(client, settings, db_session, group, READ, WRITE, ORGANISATION_READ)

    answer = client.post(
        f"{BASE}/meetings/{meeting.id}/items/{item.id}/projects",
        data={"project": str(foreign.id)},
    )

    assert answer.status_code == 404
    assert db_session.scalars(select(CommitteeItemLink)).all() == []


def test_a_confidential_item_is_404_without_the_right(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Linking at a confidential item needs ``ausschuss.vertraulich`` as well."""
    project = make_project(db_session, group, "Sommerfest")
    item = an_item(db_session, group, SECOND_DAY, confidential=True)
    meeting = running(db_session, item)
    sign_in(client, settings, db_session, group, READ, WRITE, ORGANISATION_READ)
    assert link_by_form(client, meeting, item, project).status_code == 404

    allowed = TestClient(client.app)
    sign_in(allowed, settings, db_session, group, READ, WRITE, ORGANISATION_READ, CONFIDENTIAL)
    assert link_by_form(allowed, meeting, item, project).status_code == 200
    assert len(db_session.scalars(select(CommitteeItemLink)).all()) == 1


# --- Decisions -----------------------------------------------------------------------------------


def test_a_decision_gets_a_project_and_the_book_shows_it(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Link a decision at the page of the minutes; the decision book names the project."""
    item = an_item(db_session, group, SECOND_DAY)
    meeting = running(db_session, item)
    project = make_project(db_session, group, "Sommerfest")
    decision = create_decision(
        db_session, group, meeting, DecisionValues(text="Das Fest findet statt.", item_id=item.id)
    )
    db_session.commit()
    sign_in(client, settings, db_session, group, READ, WRITE, ORGANISATION_READ)

    assert 'data-project-target="decision"' in client.get(minutes_of(meeting)).text
    answer = client.post(
        f"{BASE}/decisions/{decision.id}/projects",
        data={"project": str(project.id), "return_to": minutes_of(meeting)},
    )
    assert answer.status_code == 200 and "Projekt:" in answer.text
    assert db_session.scalars(select(CommitteeDecisionLink)).one().ref_id == project.id
    book = client.get(f"{BASE}/decisions?open=1").text
    assert "Projekt:" in book and "Sommerfest" in book

    link = db_session.scalars(select(CommitteeDecisionLink)).one()
    removed = client.post(
        f"{BASE}/decisions/{decision.id}/projects/{link.id}/delete",
        data={"return_to": minutes_of(meeting)},
    )
    assert "Verknüpfung gelöst" in removed.text
    assert db_session.scalars(select(CommitteeDecisionLink)).all() == []


# --- The state loads when the box is opened ---------------------------------------------------


def test_the_page_sends_as_many_queries_for_many_linked_projects_as_for_one(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The state of a project is read when its box opens: no query per link, item or project."""
    user = sign_in(client, settings, db_session, group, READ, WRITE, ORGANISATION_READ)
    projects = [a_project_with_content(db_session, group, user)]
    item = an_item(db_session, group, SECOND_DAY)
    meeting = running(db_session, item)
    link_by_form(client, meeting, item, projects[0])
    section = db_session.get(CommitteeSection, item.section_id)
    items = [item]
    counts = []
    for more in (0, 4):
        for number in range(more):
            projects.append(make_project(db_session, group, f"Projekt {number}"))
            # Each project at an item of its own: the lookup of the projects is once per page
            items.append(make_committee_item(db_session, group, section, f"Punkt {number}"))
            link_by_form(client, meeting, items[-1], projects[-1])
        db_session.expire_all()
        with count_queries(db_session.get_bind()) as statements:
            response = client.get(minutes_of(meeting))
        assert response.status_code == 200
        counts.append(len(statements))

    assert response.text.count("/stand?return_to=") == 5
    assert counts[0] == counts[1]


def test_the_box_is_missing_for_a_deleted_project_and_the_page_marks_it(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A deleted project stays as a link with its name; there is no state to open or take over."""
    user = sign_in(client, settings, db_session, group, READ, WRITE, ORGANISATION_READ)
    project = a_project_with_content(db_session, group, user)
    item = an_item(db_session, group, SECOND_DAY)
    meeting = running(db_session, item)
    link_by_form(client, meeting, item, project)
    link = db_session.scalars(select(CommitteeItemLink)).one()
    db_session.delete(project)
    db_session.commit()

    page = client.get(minutes_of(meeting)).text
    box = stand_of(client, meeting, item, link)
    adopted = client.post(
        f"{BASE}/meetings/{meeting.id}/items/{item.id}/projects/{link.id}/adopt",
        data={"part": ["tasks"], "return_to": minutes_of(meeting)},
    )

    assert "Sommerfest" in page and "Projekt nicht mehr vorhanden" in page
    assert f"projects/{link.id}/stand" not in page
    assert box.status_code == 200 and "gibt es nicht mehr" in box.text
    assert "Das Projekt gibt es nicht mehr" in adopted.text
    assert db_session.get(CommitteeItem, item.id).result in (None, "")


def test_the_box_of_closed_minutes_and_of_a_foreign_link_is_404(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Closed minutes show the state taken over, not the one now; a link of another item: 404."""
    user = sign_in(client, settings, db_session, group, READ, WRITE, ORGANISATION_READ)
    project = a_project_with_content(db_session, group, user)
    item = an_item(db_session, group, SECOND_DAY)
    other = an_item(db_session, group, FIRST_DAY)
    meeting = running(db_session, item)
    link_by_form(client, meeting, item, project)
    link = db_session.scalars(select(CommitteeItemLink)).one()

    assert stand_of(client, meeting, other, link).status_code == 404
    # A link of another item of the same meeting is a foreign link as well
    sibling = make_committee_item(
        db_session, group, db_session.get(CommitteeSection, item.section_id), "Zelt"
    )
    assert stand_of(client, meeting, sibling, link).status_code == 404
    meeting.status = MeetingStatus.SIGNING
    db_session.commit()
    assert stand_of(client, meeting, item, link).status_code == 404


def test_the_box_of_a_confidential_item_and_of_a_reader(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A confidential item is 404 without the right; a reader sees the state without the form."""
    user = sign_in(
        client, settings, db_session, group, READ, WRITE, ORGANISATION_READ, CONFIDENTIAL
    )
    project = a_project_with_content(db_session, group, user)
    item = an_item(db_session, group, SECOND_DAY, confidential=True)
    open_item = make_committee_item(
        db_session, group, db_session.get(CommitteeSection, item.section_id), "Zelt"
    )
    meeting = running(db_session, item)
    link_by_form(client, meeting, item, project)
    link_by_form(client, meeting, open_item, project)
    secret_link, open_link = db_session.scalars(
        select(CommitteeItemLink).order_by(CommitteeItemLink.item_id == open_item.id)
    ).all()

    without_right = TestClient(client.app)
    sign_in(without_right, settings, db_session, group, READ, ORGANISATION_READ)
    assert stand_of(without_right, meeting, item, secret_link).status_code == 404
    assert stand_of(client, meeting, item, secret_link).status_code == 200

    writer_box = stand_of(client, meeting, open_item, open_link)
    reader_box = stand_of(without_right, meeting, open_item, open_link)
    assert "Stand übernehmen" in writer_box.text
    assert reader_box.status_code == 200 and "Plakate drucken" in reader_box.text
    assert "Stand übernehmen" not in reader_box.text and "nw-stand-adopt" not in reader_box.text


def test_taking_over_is_refused_outside_a_running_meeting(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The service takes the state over only while the meeting runs or the draft is reviewed."""
    user = sign_in(client, settings, db_session, group, READ, WRITE, ORGANISATION_READ)
    project = a_project_with_content(db_session, group, user)
    item = an_item(db_session, group, SECOND_DAY)
    meeting = meeting_of(db_session, item)
    link_by_form(client, meeting, item, project)
    link = db_session.scalars(select(CommitteeItemLink)).one()

    answer = client.post(
        f"{BASE}/meetings/{meeting.id}/items/{item.id}/projects/{link.id}/adopt",
        data={"part": ["tasks"], "return_to": minutes_of(meeting)},
    )

    assert "solange die Sitzung läuft" in answer.text
    assert db_session.get(CommitteeItemLink, link.id).status_snapshot is None


def test_a_note_in_the_state_shows_plain_text_not_markdown(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Signs of headings, lists and emphasis do not reach the box nor the text taken over."""
    from tutti.modules.organisation.notes import NoteValues, create_note

    user = sign_in(client, settings, db_session, group, READ, WRITE, ORGANISATION_READ)
    project = make_project(db_session, group, "Sommerfest")
    create_note(
        db_session,
        group,
        project,
        NoteValues(title="Sitzung", body="# Beschlüsse\n\n- **Zelt** bestellen\n- Plakate"),
        user,
    )
    db_session.commit()
    item = an_item(db_session, group, SECOND_DAY)
    meeting = running(db_session, item)
    link_by_form(client, meeting, item, project)
    link = db_session.scalars(select(CommitteeItemLink)).one()

    box = stand_of(client, meeting, item, link).text
    client.post(
        f"{BASE}/meetings/{meeting.id}/items/{item.id}/projects/{link.id}/adopt",
        data={"part": ["notes"], "return_to": minutes_of(meeting)},
    )

    assert "Beschlüsse · Zelt bestellen · Plakate" in box
    result = db_session.get(CommitteeItem, item.id).result
    assert "Beschlüsse · Zelt bestellen · Plakate" in result
    assert "#" not in result.split("Neueste Notizen")[1] and "**Zelt" not in result


def test_a_decision_link_is_not_removed_without_the_right_of_the_organisation(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The decision's link survives a member who may not see projects; the button is gone."""
    item = an_item(db_session, group, SECOND_DAY)
    meeting = running(db_session, item)
    project = make_project(db_session, group, "Jugendfest")
    decision = create_decision(
        db_session, group, meeting, DecisionValues(text="Das Fest findet statt.", item_id=item.id)
    )
    db_session.commit()
    sign_in(client, settings, db_session, group, READ, WRITE, ORGANISATION_READ)
    client.post(
        f"{BASE}/decisions/{decision.id}/projects",
        data={"project": str(project.id), "return_to": minutes_of(meeting)},
    )
    link = db_session.scalars(select(CommitteeDecisionLink)).one()
    plain = TestClient(client.app)
    sign_in(plain, settings, db_session, group, READ, WRITE)

    page = plain.get(minutes_of(meeting)).text
    removed = plain.post(f"{BASE}/decisions/{decision.id}/projects/{link.id}/delete", data={})

    assert f"projects/{link.id}/delete" not in page and "Jugendfest" not in page
    assert removed.status_code == 403
    assert db_session.get(CommitteeDecisionLink, link.id) is not None


def test_the_search_refuses_an_item_or_decision_of_another_meeting(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The dialog of a meeting lists nothing for an item or decision that belongs to another."""
    item = an_item(db_session, group, SECOND_DAY)
    meeting = running(db_session, item)
    other_item = an_item(db_session, group, FIRST_DAY)
    other_meeting = meeting_of(db_session, other_item)
    other_decision = create_decision(
        db_session, group, other_meeting, DecisionValues(text="Anderer Beschluss.")
    )
    own_decision = create_decision(
        db_session, group, meeting, DecisionValues(text="Eigener Beschluss.")
    )
    db_session.commit()
    sign_in(client, settings, db_session, group, READ, WRITE, ORGANISATION_READ)
    url = f"{BASE}/meetings/{meeting.id}/project-search?target="

    assert client.get(f"{url}item&id={other_item.id}").status_code == 404
    assert client.get(f"{url}decision&id={other_decision.id}").status_code == 404
    assert client.get(f"{url}item&id={item.id}").status_code == 200
    assert client.get(f"{url}decision&id={own_decision.id}").status_code == 200


# --- The way back: the page of the project -----------------------------------------------


def test_the_project_page_names_the_meetings_without_confidential_items(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """ "Besprochen im Ausschuss" lists day, item and decision; confidential items are missing."""
    project = make_project(db_session, group, "Sommerfest")
    open_item = an_item(db_session, group, FIRST_DAY, held=True)
    secret_item = an_item(db_session, group, SECOND_DAY, confidential=True, held=True)
    for item in (open_item, secret_item):
        db_session.add(
            CommitteeItemLink(
                group_id=group.id,
                item_id=item.id,
                kind="organisation.project",
                ref_id=project.id,
                label="Sommerfest",
            )
        )
    create_decision(
        db_session,
        group,
        meeting_of(db_session, open_item),
        DecisionValues(text="Das Fest findet statt.", item_id=open_item.id),
    )
    db_session.commit()
    sign_in(client, settings, db_session, group, READ, ORGANISATION_READ, CONFIDENTIAL)

    page = client.get(f"{ORGANISATION}/projects/{project.id}")

    assert page.status_code == 200
    assert "Besprochen im Ausschuss" in page.text
    assert "Sitzung vom 10.01.2026" in page.text and "Sitzung vom 10.02.2026" not in page.text
    assert f"/committee/meetings/{meeting_of(db_session, open_item).id}/minutes" in page.text
    # The dot sits in an element of its own: blanks inside the flex link would collapse
    assert '</span><span class="nw-place-sep" aria-hidden="true">·</span>Sommerfest' in page.text


def test_the_project_page_has_no_section_without_the_committee(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Without the right to read the committee, or with it switched off, the section is missing."""
    project = make_project(db_session, group, "Sommerfest")
    item = an_item(db_session, group, FIRST_DAY, held=True)
    db_session.add(
        CommitteeItemLink(
            group_id=group.id,
            item_id=item.id,
            kind="organisation.project",
            ref_id=project.id,
            label="Sommerfest",
        )
    )
    db_session.commit()
    sign_in(client, settings, db_session, group, ORGANISATION_READ)
    without = client.get(f"{ORGANISATION}/projects/{project.id}")
    assert without.status_code == 200 and "Besprochen im Ausschuss" not in without.text

    reader = TestClient(client.app)
    sign_in(reader, settings, db_session, group, ORGANISATION_READ, READ)
    assert "Besprochen im Ausschuss" in reader.get(f"{ORGANISATION}/projects/{project.id}").text
    group.enabled_modules = [key for key in group.enabled_modules if key != "ausschuss"]
    db_session.commit()
    off = reader.get(f"{ORGANISATION}/projects/{project.id}")
    assert off.status_code == 200 and "Besprochen im Ausschuss" not in off.text


# --- PDF ---------------------------------------------------------------------------------


def test_the_pdf_names_the_project_with_the_state_taken_over(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The minutes as PDF show project and progress at the item; hidden without the right."""
    user = sign_in(client, settings, db_session, group, READ, WRITE, ORGANISATION_READ)
    project = a_project_with_content(db_session, group, user)
    item = an_item(db_session, group, SECOND_DAY)
    meeting = running(db_session, item)
    link_by_form(client, meeting, item, project)
    link = db_session.scalars(select(CommitteeItemLink)).one()
    client.post(
        f"{BASE}/meetings/{meeting.id}/items/{item.id}/projects/{link.id}/adopt",
        data={"part": ["checklists"], "return_to": minutes_of(meeting)},
    )
    meeting.status = MeetingStatus.REVIEW
    db_session.flush()
    close_meeting(db_session, meeting, user, require_signatures=False)
    db_session.commit()

    def text_of(caller: TestClient) -> str:
        """Reads the text of the minutes as PDF for a caller."""
        response = caller.get(f"{BASE}/meetings/{meeting.id}/minutes.pdf")
        assert response.status_code == 200, response.text
        document = pymupdf.open(stream=response.content, filetype="pdf")
        return " ".join(" ".join(page.get_text().split()) for page in document)

    full = text_of(client)
    assert "Projekte" in full and "Sommerfest" in full
    assert "Getränke 1/3" in full and "Stand vom" in full

    plain = TestClient(client.app)
    sign_in(plain, settings, db_session, group, READ)
    hidden = text_of(plain)
    assert "Verknüpftes Projekt" in hidden and "Stand vom" not in hidden
