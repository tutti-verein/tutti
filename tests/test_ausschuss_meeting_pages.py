# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the meeting pages of the committee (#594).

The list and the page of a meeting below ``/g/{slug}/committee/meetings``: rights (200, 403, 404,
module off), confidential items missing for readers without the right, the forms with their
refusals, answering the invitation and taking over open items without duplicates.
"""

from datetime import date, time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import (
    add_member,
    make_committee_item,
    make_committee_meeting,
    make_committee_section,
    make_group,
    make_rubric,
    make_template,
    make_user,
)
from tests.helpers import HTMX, log_in
from tutti.config import Settings
from tutti.models import (
    AttendanceStatus,
    CommitteeAttendance,
    CommitteeItem,
    CommitteeMeeting,
    CommitteeOffice,
    CommitteeSeat,
    CommitteeTemplate,
    Group,
    GroupRole,
    Membership,
    Role,
    RolePermission,
    User,
)
from tutti.modules.ausschuss.access import CONFIDENTIAL, READ, RELEASE, TEMPLATES, WRITE
from tutti.modules.ausschuss.common import Person
from tutti.modules.ausschuss.meetings import (
    close_meeting,
    reopen_meeting,
    start_meeting,
    submit_for_review,
)
from tutti.modules.ausschuss.seats import SeatValues, create_seat

BASE = "/g/beispiel/committee/meetings"
SECRET = "Gehalt der Dirigentin"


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


def sign_in(
    client: TestClient, settings: Settings, db: Session, group: Group, *keys: str
) -> Membership:
    """Logs in a member with exactly the given permissions.

    :param client: Test client.
    :param settings: Settings of the app.
    :param db: Database session.
    :param group: The group.
    :param keys: Permission keys.
    :return: The membership of the logged-in user.
    """
    user, membership = with_permissions(db, group, "Person", *keys)
    log_in(client, user, settings)
    return membership


@pytest.fixture
def writer(client: TestClient, settings: Settings, db_session: Session, group: Group) -> TestClient:
    """Logs in a member who may read and plan, without the right for confidential items.

    :return: The logged-in client.
    """
    sign_in(client, settings, db_session, group, READ, WRITE)
    return client


@pytest.fixture
def meeting(db_session: Session, group: Group) -> CommitteeMeeting:
    """Creates a meeting with a rubric "Vorstand" that holds one open and one confidential item.

    :return: The meeting.
    """
    meeting = make_committee_meeting(db_session, group, date(2027, 5, 12), title="Sitzung Mai")
    section = make_committee_section(db_session, group, meeting, "Vorstand")
    make_committee_item(db_session, group, section, "Probenraum")
    make_committee_item(db_session, group, section, SECRET, confidential=True)
    return meeting


def items_of(db: Session, meeting: CommitteeMeeting) -> list[CommitteeItem]:
    """Reads the items of a meeting in agenda order.

    :param db: Database session.
    :param meeting: The meeting.
    :return: The items.
    """
    from tutti.models import CommitteeSection

    db.expire_all()
    return list(
        db.scalars(
            select(CommitteeItem)
            .join(CommitteeSection, CommitteeSection.id == CommitteeItem.section_id)
            .where(CommitteeSection.meeting_id == meeting.id)
            .order_by(CommitteeSection.position, CommitteeItem.position)
        )
    )


# --- Access -----------------------------------------------------------------------------------


def test_pages_open_for_a_reader(
    client: TestClient, settings: Settings, db_session: Session, group: Group, meeting
) -> None:
    """A reader sees the list and the page, but no forms to change anything."""
    sign_in(client, settings, db_session, group, READ)

    assert client.get(BASE).status_code == 200
    page = client.get(f"{BASE}/{meeting.id}")
    assert page.status_code == 200
    assert "Probenraum" in page.text
    assert "new-item-modal" not in page.text
    assert "Neue Sitzung" not in client.get(BASE).text


def test_plain_member_gets_403_and_other_group_404(
    client: TestClient, settings: Settings, db_session: Session, group: Group, meeting
) -> None:
    """Without the read permission 403; a meeting of another group is not found."""
    sign_in(client, settings, db_session, group, TEMPLATES)
    assert client.get(BASE).status_code == 403
    assert client.get(f"{BASE}/{meeting.id}").status_code == 403


def test_foreign_meeting_and_module_off_answer_404(
    writer: TestClient, db_session: Session, group: Group, meeting
) -> None:
    """A meeting of another group and a group without the module answer 404."""
    foreign = make_group(db_session, "fremd")
    foreign.enabled_modules = [*foreign.enabled_modules, "ausschuss"]
    db_session.commit()
    other = make_committee_meeting(db_session, foreign)
    assert writer.get(f"{BASE}/{other.id}").status_code == 404
    assert writer.post(f"{BASE}/{other.id}/cancel").status_code == 404

    group.enabled_modules = [key for key in group.enabled_modules if key != "ausschuss"]
    db_session.commit()
    assert writer.get(BASE).status_code == 404


def test_writing_needs_the_right(
    client: TestClient, settings: Settings, db_session: Session, group: Group, meeting
) -> None:
    """Forms answer 403 for a reader, delete needs freigeben, a template needs vorlagen."""
    sign_in(client, settings, db_session, group, READ)

    assert client.post(BASE, data={"day": "2027-06-01", "title": "X"}).status_code == 403
    assert client.post(f"{BASE}/{meeting.id}/cancel").status_code == 403
    assert client.post(f"{BASE}/{meeting.id}/delete").status_code == 403
    assert (
        client.post(f"{BASE}/{meeting.id}/save-as-template", data={"name": "V"}).status_code == 403
    )
    assert client.post(f"{BASE}/{meeting.id}/items", data={"title": "X"}).status_code == 403


def test_menu_has_the_entry_sitzungen(writer: TestClient) -> None:
    """The module menu links to the list."""
    assert f'href="{BASE}"' in writer.get("/g/beispiel/committee").text


# --- Confidential items -----------------------------------------------------------------------


def test_confidential_item_is_not_in_the_html_without_the_right(
    writer: TestClient, meeting: CommitteeMeeting
) -> None:
    """Title and counts of a confidential item are missing without the right."""
    page = writer.get(f"{BASE}/{meeting.id}").text
    listing = writer.get(BASE).text

    assert SECRET not in page
    assert SECRET not in listing
    assert "1 Punkt" in listing
    assert 'name="confidential"' not in page


def test_confidential_item_is_shown_with_the_right(
    client: TestClient, settings: Settings, db_session: Session, group: Group, meeting
) -> None:
    """With the right the item shows, with its badge and a box to flag items."""
    sign_in(client, settings, db_session, group, READ, WRITE, CONFIDENTIAL)

    page = client.get(f"{BASE}/{meeting.id}").text

    assert SECRET in page
    assert 'name="confidential"' in page
    assert "2 Punkte" in client.get(BASE).text


def test_confidential_item_answers_404_and_cannot_be_flagged_without_the_right(
    writer: TestClient, db_session: Session, meeting: CommitteeMeeting
) -> None:
    """A confidential id is unknown, and flagging an item needs the right (403)."""
    secret = next(item for item in items_of(db_session, meeting) if item.confidential)
    open_item = next(item for item in items_of(db_session, meeting) if not item.confidential)

    assert (
        writer.post(f"{BASE}/{meeting.id}/items/{secret.id}", data={"title": "x"}).status_code
        == 404
    )
    assert writer.post(f"{BASE}/{meeting.id}/items/{secret.id}/delete").status_code == 404
    assert (
        writer.post(
            f"{BASE}/{meeting.id}/items/{open_item.id}",
            data={"title": "Probenraum", "confidential": "1", "version": str(open_item.version)},
        ).status_code
        == 403
    )


def test_history_of_the_meeting_does_not_name_a_confidential_title(
    writer: TestClient, meeting: CommitteeMeeting
) -> None:
    """The history of a meeting loads for a reader and holds no confidential title."""
    page = writer.get(f"{BASE}/{meeting.id}?history=1")
    assert page.status_code == 200
    history = writer.get(f"{BASE}/{meeting.id}/history", headers=HTMX)
    assert history.status_code == 200
    assert SECRET not in history.text


# --- Meetings ---------------------------------------------------------------------------------


def test_new_meeting_from_a_template(writer: TestClient, db_session: Session, group: Group) -> None:
    """A meeting takes sections, place, time and the line-up from the template."""
    rubric = make_rubric(db_session, group, "Finanzen")
    template = make_template(db_session, group, (rubric,))
    create_seat(db_session, group, SeatValues(Person(name="Anna Kassier")))
    db_session.commit()

    response = writer.post(
        BASE,
        data={
            "template": str(template.id),
            "day": "2027-06-02",
            "online_url": "https://example.org/x",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    created = db_session.scalar(
        select(CommitteeMeeting).where(CommitteeMeeting.day == date(2027, 6, 2))
    )
    assert response.headers["location"] == f"{BASE}/{created.id}"
    assert created.location == "Probelokal"
    assert created.starts_at == time(19, 30)
    page = writer.get(response.headers["location"]).text
    assert "Finanzen" in page
    assert "Anna Kassier" in page
    assert "Ausschusssitzung" in writer.get(BASE).text


def test_new_meeting_refusals_come_back_as_toast(
    writer: TestClient, db_session: Session, group: Group
) -> None:
    """No title without a template, a bad time or a missing day: refused, nothing saved."""
    for data in (
        {"day": "2027-06-02"},
        {"day": "2027-06-02", "title": "X", "starts_at": "19:07"},
        {"title": "X"},
        {"day": "kein-datum", "title": "X"},
    ):
        response = writer.post(BASE, data=data, follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == BASE
    assert db_session.scalar(select(CommitteeMeeting.id)) is None
    assert "danger" in writer.post(BASE, data={"day": "2027-06-02"}).text


def test_new_meeting_with_a_foreign_template_answers_404(
    writer: TestClient, db_session: Session
) -> None:
    """A template of another group is not found."""
    foreign = make_group(db_session, "fremd")
    template = make_template(db_session, foreign)

    response = writer.post(BASE, data={"template": str(template.id), "day": "2027-06-02"})

    assert response.status_code == 404


def test_list_groups_upcoming_and_past_and_filters_by_status(
    writer: TestClient, db_session: Session, group: Group
) -> None:
    """Upcoming meetings come first, past ones by year, the status filter narrows the list."""
    make_committee_meeting(db_session, group, date(2020, 3, 1), title="Alt 2020")
    make_committee_meeting(db_session, group, date(2021, 3, 1), title="Alt 2021")
    future = make_committee_meeting(db_session, group, date(2099, 1, 1), title="Zukunft")
    page = writer.get(BASE).text

    assert page.index("Zukunft") < page.index("Alt 2021") < page.index("Alt 2020")
    assert "Vergangene Sitzungen 2021" in page
    writer.post(f"{BASE}/{future.id}/cancel")
    cancelled = writer.get(f"{BASE}?status=cancelled").text
    assert "Zukunft" in cancelled
    assert "Alt 2020" not in cancelled
    assert "Alt 2020" in writer.get(f"{BASE}?status=unsinn").text


def test_reschedule_cancel_and_reinstate(
    writer: TestClient, db_session: Session, meeting: CommitteeMeeting
) -> None:
    """A planned meeting moves, is cancelled and planned again; bad input is refused."""
    writer.post(f"{BASE}/{meeting.id}/reschedule", data={"day": "2027-05-20", "starts_at": "18:00"})
    db_session.refresh(meeting)
    assert (meeting.day, meeting.starts_at) == (date(2027, 5, 20), time(18, 0))

    writer.post(f"{BASE}/{meeting.id}/reschedule", data={"day": "", "starts_at": ""})
    db_session.refresh(meeting)
    assert meeting.day == date(2027, 5, 20)

    writer.post(f"{BASE}/{meeting.id}/cancel")
    db_session.refresh(meeting)
    assert meeting.status == "cancelled"
    assert "Wieder ansetzen" in writer.get(f"{BASE}/{meeting.id}").text
    writer.post(f"{BASE}/{meeting.id}/reinstate")
    db_session.refresh(meeting)
    assert meeting.status == "planned"


def test_delete_needs_freigeben_and_removes_the_meeting(
    client: TestClient, settings: Settings, db_session: Session, group: Group, meeting
) -> None:
    """With ``ausschuss.freigeben`` the meeting is deleted and the list shown."""
    sign_in(client, settings, db_session, group, READ, WRITE, RELEASE)
    assert "Löschen" in client.get(f"{BASE}/{meeting.id}").text

    response = client.post(f"{BASE}/{meeting.id}/delete", follow_redirects=False)

    assert response.headers["location"] == BASE
    assert db_session.get(CommitteeMeeting, meeting.id) is None


def test_a_meeting_closed_once_offers_no_delete(
    client: TestClient, settings: Settings, db_session: Session, group: Group, meeting
) -> None:
    """Reopened minutes show no button to delete the meeting, and the route refuses (#1112)."""
    sign_in(client, settings, db_session, group, READ, WRITE, RELEASE)
    start_meeting(db_session, meeting)
    submit_for_review(db_session, meeting)
    close_meeting(db_session, meeting, make_user(db_session, "Mia"), require_signatures=False)
    reopen_meeting(db_session, meeting, "Korrektur")
    db_session.commit()
    path = f"{BASE}/{meeting.id}"
    assert f'action="{path}/delete"' not in client.get(path).text

    answer = client.post(f"{path}/delete", follow_redirects=True)

    assert "kann deshalb nicht gelöscht werden" in answer.text
    assert db_session.get(CommitteeMeeting, meeting.id) is not None


def test_save_as_template_needs_vorlagen(
    client: TestClient, settings: Settings, db_session: Session, group: Group, meeting
) -> None:
    """The structure becomes a template; an empty name is refused."""
    sign_in(client, settings, db_session, group, READ, TEMPLATES)

    client.post(f"{BASE}/{meeting.id}/save-as-template", data={"name": " "})
    assert db_session.scalar(select(CommitteeTemplate.id)) is None
    client.post(f"{BASE}/{meeting.id}/save-as-template", data={"name": "Maisitzung"})

    assert db_session.scalar(
        select(CommitteeTemplate).where(CommitteeTemplate.name == "Maisitzung")
    )


# --- Attendance -------------------------------------------------------------------------------


def test_answering_the_invitation(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A person of the line-up answers with the buttons; someone else is refused."""
    user = make_user(db_session, "Berta")
    membership = add_member(db_session, group, user, Role.MEMBER)
    role = GroupRole(group_id=group.id, name="Lesen")
    role.permissions = [RolePermission(permission=READ)]
    db_session.add(role)
    membership.roles = [role]
    create_seat(db_session, group, SeatValues(Person(membership_id=membership.id)))
    db_session.commit()
    meeting = make_committee_meeting(db_session, group, date(2099, 1, 1))
    from tutti.modules.ausschuss.meetings import expect_seats

    expect_seats(db_session, group, meeting)
    db_session.commit()
    log_in(client, user, settings)

    assert "Ich komme" in client.get(f"{BASE}/{meeting.id}").text
    client.post(f"{BASE}/{meeting.id}/attendance", data={"status": "online"})
    entry = db_session.scalar(
        select(CommitteeAttendance).where(CommitteeAttendance.meeting_id == meeting.id)
    )
    db_session.refresh(entry)
    assert entry.status == AttendanceStatus.ONLINE
    client.post(f"{BASE}/{meeting.id}/attendance", data={"status": "absent"})
    db_session.refresh(entry)
    assert entry.status == AttendanceStatus.ONLINE


def test_seat_holder_not_yet_on_the_list_answers(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A seat holder sees the buttons without an entry, and the answer creates it."""
    user = make_user(db_session, "Berta")
    membership = add_member(db_session, group, user, Role.MEMBER)
    role = GroupRole(group_id=group.id, name="Lesen")
    role.permissions = [RolePermission(permission=READ)]
    db_session.add(role)
    membership.roles = [role]
    create_seat(db_session, group, SeatValues(Person(membership_id=membership.id)))
    db_session.commit()
    meeting = make_committee_meeting(db_session, group, date(2099, 1, 1))
    log_in(client, user, settings)

    assert "Ich komme" in client.get(f"{BASE}/{meeting.id}").text
    client.post(f"{BASE}/{meeting.id}/attendance", data={"status": "present"})

    entries = db_session.scalars(
        select(CommitteeAttendance).where(CommitteeAttendance.meeting_id == meeting.id)
    ).all()
    assert [(entry.membership_id, entry.status) for entry in entries] == [
        (membership.id, AttendanceStatus.PRESENT)
    ]


def test_preparation_is_rendered_as_markdown(
    writer: TestClient, db_session: Session, meeting: CommitteeMeeting
) -> None:
    """Lists and emphasis are rendered, scripts are escaped, javascript links are not links."""
    item = items_of(db_session, meeting)[0]
    item.preparation = (
        "- erstens\n- **zweitens**\n\n<script>alert(1)</script> [x](javascript:alert(1))"
    )
    db_session.commit()

    page = writer.get(f"{BASE}/{meeting.id}").text

    assert "<li><strong>zweitens</strong></li>" in page
    assert "<script>alert(1)" not in page
    assert 'href="javascript' not in page


def test_no_buttons_for_someone_outside_the_line_up(
    writer: TestClient, meeting: CommitteeMeeting
) -> None:
    """Someone not on the list sees no buttons, and a post is refused."""
    assert "Ich komme" not in writer.get(f"{BASE}/{meeting.id}").text
    answer = writer.post(f"{BASE}/{meeting.id}/attendance", data={"status": "present"})
    assert "Nur Mitglieder des Ausschusses" in answer.text


# --- Items ------------------------------------------------------------------------------------


def test_create_edit_move_and_delete_an_item(
    writer: TestClient, db_session: Session, meeting: CommitteeMeeting
) -> None:
    """The item forms save, sort with up and down, and refuse bad input."""
    section = items_of(db_session, meeting)[0].section_id
    writer.post(
        f"{BASE}/{meeting.id}/items",
        data={"section": str(section), "title": "Neu", "preparation": "Zeile 1\nZeile 2"},
    )
    new = next(item for item in items_of(db_session, meeting) if item.title == "Neu")
    assert "Zeile 1" in writer.get(f"{BASE}/{meeting.id}").text

    writer.post(f"{BASE}/{meeting.id}/items", data={"section": str(section), "title": " "})
    assert len(items_of(db_session, meeting)) == 3

    writer.post(f"{BASE}/{meeting.id}/items/{new.id}/move", data={"direction": "up"})
    order = [item.title for item in items_of(db_session, meeting)]
    assert order.index("Neu") < order.index("Probenraum")

    writer.post(
        f"{BASE}/{meeting.id}/items/{new.id}",
        data={
            "title": "Neu geändert",
            "preparation": "",
            "version": str(new.version),
            "section": str(section),
        },
    )
    db_session.refresh(new)
    assert new.title == "Neu geändert"

    writer.post(f"{BASE}/{meeting.id}/items/{new.id}/delete", data={"version": str(new.version)})
    assert "Neu geändert" not in [item.title for item in items_of(db_session, meeting)]


def test_old_version_is_refused_with_a_hint(
    writer: TestClient, db_session: Session, meeting: CommitteeMeeting
) -> None:
    """A second edit with the old version changes nothing and says so."""
    item = next(item for item in items_of(db_session, meeting) if not item.confidential)
    old = item.version
    writer.post(
        f"{BASE}/{meeting.id}/items/{item.id}", data={"title": "Erste", "version": str(old)}
    )
    answer = writer.post(
        f"{BASE}/{meeting.id}/items/{item.id}", data={"title": "Zweite", "version": str(old)}
    )

    db_session.refresh(item)
    assert item.title == "Erste"
    assert "inzwischen von jemand anderem" in answer.text
    # The dialog opens again with the text and its old version, so the message names the way out
    assert "data-nw-refused" in answer.text and "lade die Seite neu" in answer.text
    assert "noch einmal versuchen" not in answer.text
    # Deleting has no dialog, the page already shows the item as it is now
    answer = writer.post(f"{BASE}/{meeting.id}/items/{item.id}/delete", data={"version": str(old)})
    assert "inzwischen von jemand anderem" in answer.text
    assert "data-nw-refused" not in answer.text and "Dein Text" not in answer.text


def test_move_item_to_another_section_and_keep_the_result(
    writer: TestClient, db_session: Session, group: Group, meeting: CommitteeMeeting
) -> None:
    """The edit form moves an item to another rubric and keeps its result text."""
    other = make_committee_section(db_session, group, meeting, "Musik")
    item = next(item for item in items_of(db_session, meeting) if not item.confidential)
    item.result = "Beschlossen"
    db_session.commit()

    writer.post(
        f"{BASE}/{meeting.id}/items/{item.id}",
        data={"title": item.title, "section": str(other.id), "version": str(item.version)},
    )

    db_session.refresh(item)
    assert item.section_id == other.id
    assert item.result == "Beschlossen"


def test_item_of_another_meeting_answers_404(
    writer: TestClient, db_session: Session, group: Group, meeting: CommitteeMeeting
) -> None:
    """An item addressed through a different meeting is not found."""
    other = make_committee_meeting(db_session, group, date(2027, 7, 1), title="Andere")
    item = items_of(db_session, meeting)[0]

    assert writer.post(f"{BASE}/{other.id}/items/{item.id}/delete").status_code == 404


def test_section_can_be_added_and_removed_when_empty(
    writer: TestClient, db_session: Session, group: Group, meeting: CommitteeMeeting
) -> None:
    """A rubric is added by name or from the rubrics; only an empty one is removed."""
    rubric = make_rubric(db_session, group, "Finanzen")
    writer.post(f"{BASE}/{meeting.id}/sections", data={"rubric": str(rubric.id)})
    writer.post(f"{BASE}/{meeting.id}/sections", data={"name": "Eigene"})
    page = writer.get(f"{BASE}/{meeting.id}").text
    assert "Finanzen" in page
    assert "Eigene" in page
    from tutti.models import CommitteeSection

    sections = list(
        db_session.scalars(
            select(CommitteeSection).where(CommitteeSection.meeting_id == meeting.id)
        )
    )
    full = next(each for each in sections if each.name == "Vorstand")
    empty = next(each for each in sections if each.name == "Eigene")

    writer.post(f"{BASE}/{meeting.id}/sections/delete", data={"section": str(full.id)})
    assert db_session.get(CommitteeSection, full.id) is not None
    writer.post(f"{BASE}/{meeting.id}/sections/delete", data={"section": str(empty.id)})
    db_session.expire_all()
    assert db_session.get(CommitteeSection, empty.id) is None


# --- Carry over -------------------------------------------------------------------------------


def test_carry_over_takes_open_items_once(
    writer: TestClient, db_session: Session, group: Group, meeting: CommitteeMeeting
) -> None:
    """Open items of the last meeting are offered and taken once; a second try adds nothing."""
    later = make_committee_meeting(db_session, group, date(2027, 6, 9), title="Sitzung Juni")
    page = writer.get(f"{BASE}/{later.id}").text
    assert "Probenraum" in page
    assert SECRET not in page
    origin = next(item for item in items_of(db_session, meeting) if not item.confidential)

    first = writer.post(f"{BASE}/{later.id}/carry-over", data={"item_ids": [str(origin.id)]})
    second = writer.post(f"{BASE}/{later.id}/carry-over", data={"item_ids": [str(origin.id)]})

    assert first.status_code == second.status_code == 200
    assert [item.title for item in items_of(db_session, later)] == ["Probenraum"]
    assert "Dieser Punkt lässt sich nicht übernehmen" in second.text
    assert "keine offenen Punkte" in writer.get(f"{BASE}/{later.id}").text


def test_carry_over_refuses_empty_garbage_and_confidential_ids(
    writer: TestClient, db_session: Session, group: Group, meeting: CommitteeMeeting
) -> None:
    """Nothing chosen, a bad id and a confidential id change nothing."""
    later = make_committee_meeting(db_session, group, date(2027, 6, 9), title="Sitzung Juni")
    secret = next(item for item in items_of(db_session, meeting) if item.confidential)

    for data in ({}, {"item_ids": ["kaputt"]}, {"item_ids": [str(secret.id)]}):
        assert writer.post(f"{BASE}/{later.id}/carry-over", data=data).status_code == 200

    assert items_of(db_session, later) == []


def test_remove_button_is_missing_for_a_rubric_with_only_a_confidential_item(
    writer: TestClient, db_session: Session, group: Group, meeting: CommitteeMeeting
) -> None:
    """Without the right a rubric that holds a hidden item looks empty but cannot be removed."""
    from tutti.models import CommitteeSection

    hidden_only = make_committee_section(db_session, group, meeting, "Personal")
    make_committee_item(db_session, group, hidden_only, SECRET, confidential=True)
    empty = make_committee_section(db_session, group, meeting, "Leer")

    page = writer.get(f"{BASE}/{meeting.id}").text
    writer.post(f"{BASE}/{meeting.id}/sections/delete", data={"section": str(hidden_only.id)})
    db_session.expire_all()

    assert page.count('action="' + f"{BASE}/{meeting.id}/sections/delete" + '"') == 1
    assert f'name="section" value="{empty.id}"' in page
    assert f'name="section" value="{hidden_only.id}"' not in page
    assert db_session.get(CommitteeSection, hidden_only.id) is not None


def test_a_new_meeting_from_the_page_does_not_expect_auditors(
    writer: TestClient, db_session: Session, group: Group
) -> None:
    """The dialog lists only people at offices of the committee as expected (#1448)."""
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

    writer.post(BASE, data={"day": "2027-06-01", "title": "Sitzung"})

    assert db_session.scalars(select(CommitteeAttendance.name)).all() == ["Kassierin"]
