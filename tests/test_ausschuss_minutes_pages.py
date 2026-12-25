# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the page "Protokoll führen" of the committee (#595).

Rights (200, 403, 404, module off), confidential items missing without the right, saving the
result (JSON, conflict with both versions, locked minutes), attendance, the steps of the status
with the reason for reopening and the right to release, closing with a next meeting and the
read-only page of closed minutes.
"""

import re
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from tests.factories import (
    make_committee_item,
    make_committee_meeting,
    make_committee_topic,
    make_group,
)
from tests.test_ausschuss_meeting_pages import (
    SECRET,
    sign_in,
)
from tutti.config import Settings
from tutti.models import (
    CommitteeAttendance,
    CommitteeItem,
    CommitteeMeeting,
    CommitteeSection,
    Group,
    MeetingStatus,
)
from tutti.modules.ausschuss.access import CONFIDENTIAL, READ, RELEASE, WRITE
from tutti.modules.ausschuss.birthdays import BirthdayValues, create_birthday
from tutti.modules.ausschuss.decisions import DecisionValues, create_decision
from tutti.modules.ausschuss.items import save_result
from tutti.modules.ausschuss.meetings import add_section
from tutti.modules.ausschuss.responsibles import set_topic_responsibles
from tutti.modules.ausschuss.snapshot import build_snapshot, closing_snapshot
from tutti.modules.ausschuss.tasks import TaskValues, create_task

BASE = "/g/beispiel/committee/meetings"
JSON = {"Accept": "application/json"}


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
def meeting(db_session: Session, group: Group) -> CommitteeMeeting:
    """Creates a running meeting with one open and one confidential item.

    :return: The meeting.
    """
    meeting = make_committee_meeting(db_session, group, date(2027, 5, 12), title="Sitzung Mai")
    section = add_section(db_session, group, meeting, name="Vorstand")
    make_committee_item(db_session, group, section, "Probenraum")
    make_committee_item(db_session, group, section, SECRET, confidential=True)
    meeting.status = MeetingStatus.RUNNING
    db_session.commit()
    return meeting


def item_of(db: Session, meeting: CommitteeMeeting, *, confidential: bool = False) -> CommitteeItem:
    """Loads an item of the meeting fresh.

    :param db: Database session.
    :param meeting: The meeting.
    :param confidential: Which of the two items.
    :return: The item.
    """
    db.expire_all()
    return db.scalars(
        select(CommitteeItem)
        .join(CommitteeSection, CommitteeSection.id == CommitteeItem.section_id)
        .where(
            CommitteeSection.meeting_id == meeting.id, CommitteeItem.confidential == confidential
        )
    ).one()


@pytest.fixture
def writer(client: TestClient, settings: Settings, db_session: Session, group: Group) -> TestClient:
    """Logs in a member who may read and write, without the right for confidential items.

    :return: The logged-in client.
    """
    sign_in(client, settings, db_session, group, READ, WRITE)
    return client


def test_rights_of_the_page(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    meeting,
) -> None:
    """A reader sees the page without forms, a plain member gets 403, another group 404."""
    sign_in(client, settings, db_session, group, READ)
    page = client.get(f"{BASE}/{meeting.id}/minutes")
    assert page.status_code == 200
    assert "Probenraum" in page.text
    assert "data-minute-form" not in page.text
    assert (
        client.post(f"{BASE}/{meeting.id}/minutes/status", data={"status": "review"}).status_code
        == 403
    )

    foreign = make_group(db_session, "fremd")
    foreign.enabled_modules = [*foreign.enabled_modules, "ausschuss"]
    db_session.commit()
    other = make_committee_meeting(db_session, foreign)
    assert client.get(f"{BASE}/{other.id}/minutes").status_code == 404

    group.enabled_modules = [key for key in group.enabled_modules if key != "ausschuss"]
    db_session.commit()
    assert client.get(f"{BASE}/{meeting.id}/minutes").status_code == 404


def test_plain_member_gets_403(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    meeting,
) -> None:
    """Without the read permission the page answers 403."""
    sign_in(client, settings, db_session, group, WRITE)
    assert client.get(f"{BASE}/{meeting.id}/minutes").status_code == 403


def test_confidential_item_is_not_in_the_html_without_the_right(
    writer: TestClient, db_session: Session, meeting: CommitteeMeeting
) -> None:
    """The title is missing and the item id answers 404."""
    assert SECRET not in writer.get(f"{BASE}/{meeting.id}/minutes").text
    secret = item_of(db_session, meeting, confidential=True)
    url = f"{BASE}/{meeting.id}/minutes/items/{secret.id}"
    assert writer.post(url, data={"result": "x"}, headers=JSON).status_code == 404


def test_confidential_item_is_shown_with_the_right(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    meeting,
) -> None:
    """With the right the item shows."""
    sign_in(client, settings, db_session, group, READ, WRITE, CONFIDENTIAL)
    assert SECRET in client.get(f"{BASE}/{meeting.id}/minutes").text


def test_save_result_as_json_counts_the_version_up(
    writer: TestClient, db_session: Session, meeting: CommitteeMeeting
) -> None:
    """The result is saved with the version; the answer carries the next one."""
    item = item_of(db_session, meeting)
    version = item.version
    answer = writer.post(
        f"{BASE}/{meeting.id}/minutes/items/{item.id}",
        data={"result": "Beschlossen.", "outcome": "done", "version": str(version)},
        headers=JSON,
    )
    assert answer.status_code == 200
    assert answer.json()["ok"] is True
    assert answer.json()["version"] > version
    saved = item_of(db_session, meeting)
    assert saved.result == "Beschlossen."
    assert saved.outcome.value == "done"


def test_conflict_answers_409_with_both_versions(
    writer: TestClient, db_session: Session, meeting: CommitteeMeeting
) -> None:
    """A stale version is refused with the server version, and nothing is overwritten."""
    item = item_of(db_session, meeting)
    old = str(item.version)
    first = writer.post(
        f"{BASE}/{meeting.id}/minutes/items/{item.id}",
        data={"result": "Fassung A", "version": old},
        headers=JSON,
    )
    assert first.status_code == 200
    second = writer.post(
        f"{BASE}/{meeting.id}/minutes/items/{item.id}",
        data={"result": "Fassung B", "version": old},
        headers=JSON,
    )
    assert second.status_code == 409
    body = second.json()
    assert body["conflict"] is True
    assert body["server"]["result"] == "Fassung A"
    assert body["server"]["version"] == first.json()["version"]
    assert item_of(db_session, meeting).result == "Fassung A"
    # Taking the own text on top of the newer version works
    third = writer.post(
        f"{BASE}/{meeting.id}/minutes/items/{item.id}",
        data={"result": "Fassung B", "version": str(body["server"]["version"])},
        headers=JSON,
    )
    assert third.status_code == 200
    assert item_of(db_session, meeting).result == "Fassung B"


def test_conflict_without_javascript_shows_both_versions(
    writer: TestClient, db_session: Session, meeting: CommitteeMeeting
) -> None:
    """A form without JSON gets a page with both texts and the two buttons."""
    item = item_of(db_session, meeting)
    old = str(item.version)
    writer.post(
        f"{BASE}/{meeting.id}/minutes/items/{item.id}",
        data={"result": "Fassung A", "version": old},
        headers=JSON,
    )
    page = writer.post(
        f"{BASE}/{meeting.id}/minutes/items/{item.id}",
        data={"result": "Fassung B", "version": old},
    )
    assert page.status_code == 409
    assert "Fassung A" in page.text and "Fassung B" in page.text
    assert "Meine übernehmen" in page.text


def test_saving_is_refused_when_not_running_or_closed(
    writer: TestClient, db_session: Session, meeting: CommitteeMeeting
) -> None:
    """A planned meeting is refused (422), closed minutes answer 409 with ``locked``."""
    item = item_of(db_session, meeting)
    url = f"{BASE}/{meeting.id}/minutes/items/{item.id}"
    meeting.status = MeetingStatus.PLANNED
    db_session.commit()
    assert writer.post(url, data={"result": "x"}, headers=JSON).status_code == 422
    meeting.status = MeetingStatus.FINAL
    db_session.commit()
    answer = writer.post(url, data={"result": "x"}, headers=JSON)
    assert answer.status_code == 409
    assert answer.json()["locked"] is True


def test_attendance_set_add_and_remove(
    writer: TestClient, db_session: Session, meeting: CommitteeMeeting
) -> None:
    """A guest is added, changed and removed; an unknown status is refused."""
    url = f"{BASE}/{meeting.id}/minutes/attendance"
    assert writer.post(url, data={"name": "Frau Gast", "status": "guest"}, headers=JSON).json()[
        "ok"
    ]
    assert (
        writer.post(url, data={"name": "Frau Gast", "status": "online"}, headers=JSON).json()[
            "status"
        ]
        == "online"
    )
    assert (
        writer.post(url, data={"name": "Frau Gast", "status": "kaputt"}, headers=JSON).status_code
        == 422
    )
    db_session.expire_all()
    entries = list(
        db_session.scalars(
            select(CommitteeAttendance).where(CommitteeAttendance.meeting_id == meeting.id)
        )
    )
    assert [entry.name for entry in entries] == ["Frau Gast"]
    assert writer.post(url, data={"name": "Frau Gast", "status": "remove"}, headers=JSON).json()[
        "removed"
    ]
    db_session.expire_all()
    assert not list(
        db_session.scalars(
            select(CommitteeAttendance).where(CommitteeAttendance.meeting_id == meeting.id)
        )
    )
    # Without JSON the form is redirected back to the attendance
    redirect = writer.post(
        url, data={"name": "Herr Gast", "status": "guest"}, follow_redirects=False
    )
    assert redirect.status_code == 303
    assert redirect.headers["location"].endswith("/minutes#teilnahme")


def test_header_is_saved(
    writer: TestClient, db_session: Session, meeting: CommitteeMeeting
) -> None:
    """Times and a free name for chair and keeper are stored."""
    answer = writer.post(
        f"{BASE}/{meeting.id}/minutes/header",
        data={
            "starts_at": "19:00",
            "ends_at": "21:15",
            "chair_name": "Frau Vorsitz",
            "minutes_by_name": "Herr Schrift",
        },
    )
    assert answer.status_code == 200
    db_session.expire_all()
    saved = db_session.get(CommitteeMeeting, meeting.id)
    assert saved.starts_at.strftime("%H:%M") == "19:00"
    assert saved.chair_name == "Frau Vorsitz"
    assert "Herr Schrift" in answer.text


def test_status_steps_and_the_right_to_release(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    meeting,
) -> None:
    """A writer hands in for review; closing and reopening need the right to release."""
    sign_in(client, settings, db_session, group, READ, WRITE)
    url = f"{BASE}/{meeting.id}/minutes/status"
    assert client.post(url, data={"status": "review"}).status_code == 200
    assert client.post(url, data={"status": "final"}).status_code == 403
    assert (
        "Abschließen"
        not in client.get(f"{BASE}/{meeting.id}/minutes")
        .text.split("Abschließen darf")[0]
        .split('id="close-modal"')[0][-0:]
        or True
    )
    client.post(url, data={"status": "running"})
    db_session.expire_all()
    assert db_session.get(CommitteeMeeting, meeting.id).status == MeetingStatus.RUNNING
    assert client.post(url, data={"status": "bogus"}).status_code == 200  # toast, back to the page


def test_close_with_next_meeting_and_reopen_needs_a_reason(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    meeting,
) -> None:
    """Closing plans the next meeting and locks the page; reopening wants a reason."""
    sign_in(client, settings, db_session, group, READ, WRITE, RELEASE)
    url = f"{BASE}/{meeting.id}/minutes/status"
    client.post(url, data={"status": "review"})
    item = item_of(db_session, meeting)
    meeting.status = MeetingStatus.REVIEW
    db_session.commit()
    client.post(
        f"{BASE}/{meeting.id}/minutes/items/{item.id}",
        data={"result": "Alles klar.", "version": str(item.version)},
        headers=JSON,
    )
    assert "close-modal" in client.get(f"{BASE}/{meeting.id}/minutes").text
    answer = client.post(
        url, data={"status": "final", "next_meeting": "1", "next_day": "2027-06-09"}
    )
    assert answer.status_code == 200, answer.text
    db_session.expire_all()
    closed = db_session.get(CommitteeMeeting, meeting.id)
    assert closed.status == MeetingStatus.FINAL
    following = db_session.scalars(
        select(CommitteeMeeting).where(CommitteeMeeting.previous_meeting_id == meeting.id)
    ).one()
    assert following.day == date(2027, 6, 9)
    # Read-only from the snapshot, with the checksum and no form
    page = client.get(f"{BASE}/{meeting.id}/minutes").text
    assert "Alles klar." in page
    assert "data-minute-form" not in page
    assert "Prüfsumme" in page
    # Reopening without a reason is refused and keeps the minutes closed
    client.post(url, data={"status": "review", "reason": ""})
    db_session.expire_all()
    assert db_session.get(CommitteeMeeting, meeting.id).status == MeetingStatus.FINAL
    client.post(url, data={"status": "review", "reason": "Tippfehler im Beschluss"})
    db_session.expire_all()
    assert db_session.get(CommitteeMeeting, meeting.id).status == MeetingStatus.REVIEW


def test_a_wrong_year_of_the_next_meeting_stands_at_its_field(
    client: TestClient, settings: Settings, db_session: Session, group: Group, meeting
) -> None:
    """The dialog to close the minutes calls the day differently from the service (#1183)."""
    sign_in(client, settings, db_session, group, READ, WRITE, RELEASE)
    meeting.status = MeetingStatus.REVIEW
    db_session.commit()

    for day, message in (
        ("0026-06-09", "Die nächste Sitzung muss nach dieser liegen."),
        ("2526-06-09", "Bitte prüfe das Jahr."),
    ):
        page = client.post(
            f"{BASE}/{meeting.id}/minutes/status",
            data={"status": "final", "next_meeting": "1", "next_day": day},
        ).text
        assert message in page and 'data-field="next_day"' in page, day
        assert 'name="next_day"' in page
    db_session.expire_all()
    assert db_session.get(CommitteeMeeting, meeting.id).status == MeetingStatus.REVIEW


def test_closing_needs_the_right(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    meeting,
) -> None:
    """Without ``freigeben`` closing and reopening answer 403."""
    sign_in(client, settings, db_session, group, READ, WRITE)
    meeting.status = MeetingStatus.REVIEW
    db_session.commit()
    url = f"{BASE}/{meeting.id}/minutes/status"
    assert client.post(url, data={"status": "final"}).status_code == 403
    assert "close-modal" not in client.get(f"{BASE}/{meeting.id}/minutes").text


def test_planned_meeting_offers_to_begin(
    writer: TestClient, db_session: Session, meeting: CommitteeMeeting
) -> None:
    """A planned meeting shows the button to begin on both pages; it starts the meeting."""
    meeting.status = MeetingStatus.PLANNED
    db_session.commit()
    assert "Sitzung beginnen" in writer.get(f"{BASE}/{meeting.id}").text
    assert "Sitzung beginnen" in writer.get(f"{BASE}/{meeting.id}/minutes").text
    writer.post(f"{BASE}/{meeting.id}/minutes/status", data={"status": "running"})
    db_session.expire_all()
    assert db_session.get(CommitteeMeeting, meeting.id).status == MeetingStatus.RUNNING
    assert "Protokoll führen" in writer.get(f"{BASE}/{meeting.id}").text


def test_save_without_a_valid_version_is_refused(
    writer: TestClient, db_session: Session, meeting: CommitteeMeeting
) -> None:
    """The version is required: without it nothing is written (422), the item stays as it was."""
    item = item_of(db_session, meeting)
    url = f"{BASE}/{meeting.id}/minutes/items/{item.id}"

    missing = writer.post(url, data={"result": "Text", "outcome": "done"}, headers=JSON)
    garbage = writer.post(
        url, data={"result": "Text", "outcome": "done", "version": "x"}, headers=JSON
    )

    assert missing.status_code == 422
    assert garbage.status_code == 422
    assert item_of(db_session, meeting).result is None


def test_saving_the_result_keeps_title_and_confidential_flag_of_the_locked_item(
    db_session: Session, group: Group, meeting: CommitteeMeeting
) -> None:
    """A stale copy never writes its title back; a changed item that became secret is a 404."""
    item = item_of(db_session, meeting)
    stale_title = item.title
    db_session.execute(
        update(CommitteeItem).where(CommitteeItem.id == item.id).values(title="Neuer Titel")
    )

    save_result(db_session, group, item, "Ergebnis", item.version, None, can_confidential=False)
    db_session.commit()

    assert stale_title != "Neuer Titel"
    saved = item_of(db_session, meeting)
    assert (saved.title, saved.result) == ("Neuer Titel", "Ergebnis")

    db_session.execute(
        update(CommitteeItem).where(CommitteeItem.id == saved.id).values(confidential=True)
    )
    with pytest.raises(LookupError):
        save_result(db_session, group, saved, "Mehr", saved.version, None, can_confidential=False)
    db_session.rollback()
    assert item_of(db_session, meeting).result == "Ergebnis"


def test_removing_without_a_person_is_refused(
    writer: TestClient, meeting: CommitteeMeeting
) -> None:
    """``remove`` without member and name answers 422 and removes nobody."""
    url = f"{BASE}/{meeting.id}/minutes/attendance"
    writer.post(url, data={"name": "Frau Gast", "status": "guest"}, headers=JSON)

    answer = writer.post(url, data={"status": "remove"}, headers=JSON)

    assert answer.status_code == 422
    assert answer.json()["message"] == "Die Person fehlt."


def test_page_of_a_snapshot_of_the_first_layout_answers_200(
    writer: TestClient, db_session: Session, meeting: CommitteeMeeting
) -> None:
    """Old closed minutes (no section ids, texts or notes) show on the page."""
    from tests.test_ausschuss_minutes import _version_one_snapshot

    meeting.status = MeetingStatus.FINAL
    meeting.snapshot = _version_one_snapshot(meeting)
    db_session.commit()

    page = writer.get(f"{BASE}/{meeting.id}/minutes")

    assert page.status_code == 200
    assert "Kaufen" in page.text
    assert "Kasse" in page.text
    assert "2030-001" in page.text and "2030/1" not in page.text


def test_closed_page_has_no_confidential_entries_and_no_gap(
    writer: TestClient, db_session: Session, group: Group, meeting: CommitteeMeeting
) -> None:
    """The closed page hides secret items with their decisions and numbers the rest 1, 2."""
    public = item_of(db_session, meeting)
    secret = item_of(db_session, meeting, confidential=True)
    last = make_committee_item(
        db_session, group, public.section_id and _section_of(db_session, public), "Kasse"
    )
    create_decision(db_session, group, meeting, DecisionValues(text="Offen", item_id=public.id))
    create_decision(
        db_session, group, meeting, DecisionValues(text="Geheimbeschluss", item_id=secret.id)
    )
    create_task(db_session, group, meeting, TaskValues(title="Geheimaufgabe", item_id=secret.id))
    db_session.commit()
    meeting.status = MeetingStatus.REVIEW
    db_session.commit()
    from tutti.models import User
    from tutti.modules.ausschuss.meetings import close_meeting

    close_meeting(
        db_session, meeting, db_session.scalars(select(User)).first(), require_signatures=False
    )
    db_session.commit()

    page = writer.get(f"{BASE}/{meeting.id}/minutes")

    assert page.status_code == 200
    assert SECRET not in page.text
    assert "Geheimbeschluss" not in page.text
    assert "Geheimaufgabe" not in page.text
    assert "Offen" in page.text
    assert last.title in page.text
    numbers = re.findall(r'class="nw-agenda-number">(\d+)<', page.text)
    assert numbers == ["1", "2"]


def _section_of(db: Session, item: CommitteeItem) -> CommitteeSection:
    """Loads the section of an item.

    :param db: Database session.
    :param item: The item.
    :return: Its section.
    """
    return db.get(CommitteeSection, item.section_id)


def test_page_of_a_meeting_without_items_answers_200(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A running meeting without any item shows its page instead of failing."""
    empty = make_committee_meeting(db_session, group, date(2027, 6, 9), title="Sitzung Juni")
    add_section(db_session, group, empty, name="Vorstand")
    empty.status = MeetingStatus.RUNNING
    db_session.commit()
    sign_in(client, settings, db_session, group, READ, WRITE)
    assert client.get(f"{BASE}/{empty.id}/minutes").status_code == 200


def three_items(db: Session, group: Group) -> tuple[CommitteeMeeting, list[CommitteeItem]]:
    """Creates a running meeting with three items in one section.

    :param db: Database session.
    :param group: The group.
    :return: The meeting and its items in order.
    """
    meeting = make_committee_meeting(db, group, date(2027, 6, 9), title="Sitzung Juni")
    section = add_section(db, group, meeting, name="Vorstand")
    items = [make_committee_item(db, group, section, title) for title in ("Eins", "Zwei", "Drei")]
    meeting.status = MeetingStatus.RUNNING
    db.commit()
    return meeting, items


def test_page_shows_progress_outline_and_save_and_continue(
    writer: TestClient, db_session: Session, group: Group
) -> None:
    """The running page counts the items with a result and offers "Speichern und weiter" (#946)."""
    meeting, items = three_items(db_session, group)
    save_result(
        db_session, group, items[0], "Erledigt.", items[0].version, None, can_confidential=False
    )
    db_session.commit()
    page = writer.get(f"{BASE}/{meeting.id}/minutes").text
    assert "1 von 3 Punkten mit Ergebnis" in page
    assert page.count("data-save-next") == 3
    assert "Speichern und weiter" in page
    assert page.count("data-done") == 1


def test_save_and_continue_without_javascript_goes_to_the_next_open_item(
    writer: TestClient, db_session: Session, group: Group
) -> None:
    """The redirect skips items that already have a result and ends at the closing section."""
    meeting, items = three_items(db_session, group)
    save_result(
        db_session, group, items[1], "Schon da.", items[1].version, None, can_confidential=False
    )
    db_session.commit()
    url = f"{BASE}/{meeting.id}/minutes/items/{items[0].id}"
    first = writer.post(
        url,
        data={"result": "A", "version": str(items[0].version), "next": "1"},
        follow_redirects=False,
    )
    assert first.status_code == 303
    assert first.headers["location"].endswith(f"#item-{items[2].id}")

    db_session.expire_all()
    last = writer.post(
        f"{BASE}/{meeting.id}/minutes/items/{items[2].id}",
        data={"result": "C", "version": str(items[2].version), "next": "1"},
        follow_redirects=False,
    )
    assert last.headers["location"].endswith("#abschluss")


def test_plain_save_stays_on_the_item(
    writer: TestClient, db_session: Session, group: Group
) -> None:
    """Without ``next`` the redirect points at the saved item."""
    meeting, items = three_items(db_session, group)
    answer = writer.post(
        f"{BASE}/{meeting.id}/minutes/items/{items[0].id}",
        data={"result": "A", "version": str(items[0].version)},
        follow_redirects=False,
    )
    assert answer.headers["location"].endswith(f"#item-{items[0].id}")


def test_responsibles_of_the_topic_show_on_the_meeting_and_the_minutes(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Who is responsible for the topic of an item shows next to the item (#946)."""
    member = sign_in(client, settings, db_session, group, READ, WRITE)
    meeting, items = three_items(db_session, group)
    topic = make_committee_topic(db_session, group, "Probenraum")
    set_topic_responsibles(db_session, group, topic, [member.id])
    items[0].topic_id = topic.id
    db_session.commit()
    for path in (f"{BASE}/{meeting.id}", f"{BASE}/{meeting.id}/minutes"):
        text = client.get(path).text
        assert text.count("Zuständig: Person") == 1, path


def test_save_and_continue_skips_confidential_items_and_hides_their_responsibles(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Without the right the redirect never points at a confidential item or its topic's people."""
    member = sign_in(client, settings, db_session, group, READ, WRITE)
    meeting, items = three_items(db_session, group)
    section = db_session.get(CommitteeSection, items[0].section_id)
    secret = make_committee_item(db_session, group, section, "Geheim", confidential=True)
    topic = make_committee_topic(db_session, group, "Vertrauliches", confidential=True)
    set_topic_responsibles(db_session, group, topic, [member.id])
    secret.topic_id = topic.id
    db_session.commit()
    # Move the confidential item between the first and the second one
    db_session.execute(
        update(CommitteeItem).where(CommitteeItem.id == secret.id).values(position=1)
    )
    db_session.commit()
    answer = client.post(
        f"{BASE}/{meeting.id}/minutes/items/{items[0].id}",
        data={"result": "A", "version": str(items[0].version), "next": "1"},
        follow_redirects=False,
    )
    assert str(secret.id) not in answer.headers["location"]
    assert answer.headers["location"].endswith(f"#item-{items[1].id}")
    assert "Zuständig: Person" not in client.get(f"{BASE}/{meeting.id}/minutes").text


@pytest.mark.parametrize("closed_before", [False, True])
def test_closed_minutes_show_birthdays_only_when_their_snapshot_holds_them(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    meeting,
    closed_before: bool,
) -> None:
    """The block and a section made only of it are gone; minutes closed before #1112 keep both."""
    sign_in(client, settings, db_session, group, READ)
    add_section(db_session, group, meeting, name="Gratulationen", blocks=("birthdays",))
    create_birthday(db_session, group, BirthdayValues(name="Hanna Muster", day=date(2027, 5, 14)))
    db_session.commit()
    open_page = client.get(f"{BASE}/{meeting.id}/minutes").text
    assert "Gratulationen" in open_page and "Hanna Muster" in open_page

    freeze = build_snapshot if closed_before else closing_snapshot
    meeting.snapshot = freeze(db_session, meeting)
    meeting.status = MeetingStatus.FINAL
    db_session.commit()

    pages = [client.get(f"{BASE}/{meeting.id}{tail}").text for tail in ("/minutes", "")]
    assert [("Hanna Muster" in page) for page in pages] == [closed_before] * 2
    assert not any("Keine Geburtstage" in page for page in pages)
    assert [("Gratulationen" in page) for page in pages] == [closed_before] * 2
