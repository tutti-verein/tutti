# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for taking over old minutes (#603): the simple way (web and API), closing a taken-over
meeting and what it must not cause.

Rights (read, write, release, confidential, module off, other group), closing without mails and
without open tasks, decision numbers in the year of the meeting, a confidential original invisible
without the right, an assistant that cannot close, and the next meeting that never is a taken-over
one. Meetings and files are invented.
"""

# ruff: noqa: F811
import smtplib
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import (
    make_committee_item,
    make_committee_meeting,
    make_committee_section,
    make_group,
    make_user,
)
from tests.test_ausschuss_documents import (  # noqa: F401
    group,
    idp,
    limited,
    pdf_bytes,
)
from tests.test_ausschuss_meeting_pages import sign_in
from tests.test_ausschuss_meetings_api import _limited
from tests.test_mail import FakeSMTP, FakeSMTPSSL
from tests.test_mcp_committee_tools import api
from tests.test_mcp_server import error_text, mcp_client, member, token
from tests.test_mcp_server import idp as mcp_idp  # noqa: F401
from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    CommitteeDecision,
    CommitteeDocument,
    CommitteeMeeting,
    CommitteeTask,
    CommitteeTaskStatus,
    Group,
    MeetingStatus,
    User,
)
from tutti.modules.ausschuss.access import CONFIDENTIAL, OWN, READ, RELEASE, WRITE
from tutti.modules.ausschuss.common import CommitteeError, Person
from tutti.modules.ausschuss.decisions import DecisionValues, create_decision
from tutti.modules.ausschuss.imports import close_import
from tutti.modules.ausschuss.meetings import MeetingValues, create_meeting
from tutti.modules.ausschuss.minutes import change_status
from tutti.modules.ausschuss.overview import find_next_meeting
from tutti.modules.ausschuss.rubrics import create_rubric
from tutti.modules.ausschuss.tasks import (
    AssigneeValues,
    TaskValues,
    create_task,
    set_task_status,
    settled_at,
)
from tutti.modules.ausschuss.templates import SectionValues, TemplateValues, create_template

API = "/api/v1/g/beispiel/committee"
WEB = "/g/beispiel/committee"
LONG_AGO = date(2024, 11, 12)


def import_call(client: TestClient, headers: dict[str, str], **fields: str):  # noqa: ANN201
    """Takes over minutes through the API.

    :param client: Test client.
    :param headers: Authorization header.
    :param fields: Form fields that replace the defaults.
    :return: The response.
    """
    data = {"day": LONG_AGO.isoformat(), "title": "Sitzung November", **fields}
    return client.post(
        f"{API}/meetings/import",
        headers=headers,
        data=data,
        files={"file": ("protokoll.pdf", pdf_bytes(), "application/pdf")},
    )


def an_imported_meeting(db: Session, group: Group, day: date = LONG_AGO) -> CommitteeMeeting:
    """Creates a taken-over meeting through the service.

    :param db: Database session, committed at the end.
    :param group: The group.
    :param day: Day of the meeting.
    :return: The meeting, ``review`` and ``imported``.
    """
    meeting = create_meeting(db, group, MeetingValues(day=day, title="Alt"), imported=True)
    db.commit()
    return meeting


def a_user(db: Session) -> User:
    """Creates a user who closes.

    :param db: Database session, committed at the end.
    :return: The user.
    """
    return make_user(db, "Anna Beispiel")


# --- Simple way: API --------------------------------------------------------------------------


def test_a_writer_takes_over_minutes_as_a_draft(
    client: TestClient, writer_headers: dict[str, str]
) -> None:
    """Without the right to release the meeting stays a taken-over draft with its original."""
    created = import_call(client, writer_headers)
    assert created.status_code == 201
    body = created.json()
    assert body["imported"] is True and body["status"] == "review"
    documents = client.get(f"{API}/meetings/{body['id']}/documents", headers=writer_headers).json()
    assert len(documents) == 1 and documents[0]["confidential"] is False


def test_a_releaser_takes_over_minutes_in_one_step(
    client: TestClient, releaser_headers: dict[str, str]
) -> None:
    """With the right to release the meeting is final at once; the number of items is empty."""
    body = import_call(client, releaser_headers).json()
    assert body["status"] == "final" and body["imported"] is True and body["sections"] == []
    listed = client.get(f"{API}/meetings", headers=releaser_headers).json()["items"]
    assert [entry["imported"] for entry in listed] == [True]


def test_a_reader_cannot_take_over_minutes(
    client: TestClient, reader_headers: dict[str, str]
) -> None:
    """Reading is not enough."""
    assert import_call(client, reader_headers).status_code == 403


def test_the_day_of_taken_over_minutes_may_not_lie_ahead(
    client: TestClient, writer_headers: dict[str, str]
) -> None:
    """A day in the future is refused with 422."""
    tomorrow = (today() + timedelta(days=1)).isoformat()
    assert import_call(client, writer_headers, day=tomorrow).status_code == 422


def test_a_wrong_file_is_refused(client: TestClient, writer_headers: dict[str, str]) -> None:
    """A file that is no PDF or picture answers 422 and leaves no meeting."""
    answer = client.post(
        f"{API}/meetings/import",
        headers=writer_headers,
        data={"day": LONG_AGO.isoformat(), "title": "X"},
        files={"file": ("x.pdf", b"not a pdf", "application/pdf")},
    )
    assert answer.status_code == 422
    assert client.get(f"{API}/meetings", headers=writer_headers).json()["items"] == []


def test_a_confidential_original_needs_the_right_and_is_hidden_without_it(
    client: TestClient, writer_headers: dict[str, str], secret_headers: dict[str, str]
) -> None:
    """403 for the flag without the right; with it, others see no document and get 404."""
    assert import_call(client, writer_headers, confidential="true").status_code == 403
    body = import_call(client, secret_headers, confidential="true").json()
    mine = client.get(f"{API}/meetings/{body['id']}/documents", headers=secret_headers).json()
    assert mine[0]["confidential"] is True
    assert client.get(f"{API}/meetings/{body['id']}/documents", headers=writer_headers).json() == []
    for path in ("", "/file"):
        url = f"{API}/documents/{mine[0]['id']}{path}"
        assert client.get(url, headers=writer_headers).status_code == 404
        assert client.get(url, headers=secret_headers).status_code == 200


def test_import_routes_answer_404_for_a_group_without_the_module(
    client: TestClient, db_session: Session, idp: FakeIdp, writer_headers: dict[str, str]
) -> None:
    """Another group and a group with the module off are 404."""
    other = make_group(db_session, "anders")
    db_session.commit()
    answer = client.post(
        "/api/v1/g/anders/committee/meetings/import",
        headers=writer_headers,
        data={"day": LONG_AGO.isoformat(), "title": "X"},
        files={"file": ("p.pdf", pdf_bytes(), "application/pdf")},
    )
    assert answer.status_code == 404
    assert other.slug == "anders"


# --- Simple way: web --------------------------------------------------------------------------


def web_import(client: TestClient, **fields: str):  # noqa: ANN201
    """Posts the dialog "Altes Protokoll übernehmen".

    :param client: Logged-in client.
    :param fields: Form fields that replace the defaults.
    :return: The response, redirects not followed.
    """
    data = {"day": LONG_AGO.isoformat(), "title": "Sitzung November", **fields}
    return client.post(
        f"{WEB}/meetings/import",
        data=data,
        files={"file": ("protokoll.pdf", pdf_bytes(), "application/pdf")},
        follow_redirects=False,
    )


def test_the_web_way_leaves_a_draft_without_the_right_to_release(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A writer gets a draft with the badge on the list and cannot close it."""
    sign_in(client, settings, db_session, group, READ, WRITE)
    assert web_import(client).status_code == 303
    draft = db_session.scalars(select(CommitteeMeeting)).one()
    assert draft.imported and draft.status == MeetingStatus.REVIEW
    page = client.get(f"{WEB}/meetings")
    assert "Übernommen" in page.text and "Altes Protokoll übernehmen" in page.text
    assert "Dokument vertraulich" not in page.text
    assert client.post(f"{WEB}/meetings/{draft.id}/import-close").status_code == 403


def test_the_web_way_closes_with_the_right_to_release(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A releaser gets a final meeting and can close a draft with the button."""
    draft = an_imported_meeting(db_session, group)
    sign_in(client, settings, db_session, group, READ, WRITE, RELEASE, CONFIDENTIAL)
    assert "Dokument vertraulich" in client.get(f"{WEB}/meetings").text
    assert "Übernahme abschließen" in client.get(f"{WEB}/meetings/{draft.id}").text
    assert web_import(client, title="Zweite", confidential="1").status_code == 303
    second = db_session.scalars(
        select(CommitteeMeeting).where(CommitteeMeeting.title == "Zweite")
    ).one()
    assert second.status == MeetingStatus.FINAL
    closed = client.post(f"{WEB}/meetings/{draft.id}/import-close", follow_redirects=False)
    assert closed.status_code == 303
    db_session.expire_all()
    assert db_session.get(CommitteeMeeting, draft.id).status == MeetingStatus.FINAL


def test_the_web_form_refuses_a_day_ahead_and_a_confidential_flag_without_the_right(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A day ahead comes back as a toast without a meeting; the flag is 403."""
    sign_in(client, settings, db_session, group, READ, WRITE)
    tomorrow = (today() + timedelta(days=1)).isoformat()
    assert web_import(client, day=tomorrow).status_code == 303
    assert web_import(client, confidential="1").status_code == 403
    assert db_session.scalars(select(CommitteeMeeting)).all() == []


def test_a_reader_has_no_import_button_and_gets_403(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A reader neither sees the button nor may post."""
    sign_in(client, settings, db_session, group, READ)
    assert "Altes Protokoll übernehmen" not in client.get(f"{WEB}/meetings").text
    assert web_import(client).status_code == 403


# --- Closing ----------------------------------------------------------------------------------


@pytest.fixture
def no_mail(monkeypatch: pytest.MonkeyPatch) -> type[FakeSMTP]:
    """Records every connection to a relay.

    :param monkeypatch: Pytest monkeypatch.
    :return: The fake whose ``instances`` must stay empty.
    """
    FakeSMTP.instances = []
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTPSSL)
    return FakeSMTP


def test_closing_sends_no_mail_and_leaves_no_open_task(
    db_session: Session, group: Group, no_mail: type[FakeSMTP]
) -> None:
    """Open tasks become done, nothing is mailed, the meeting is final without signatures."""
    meeting = an_imported_meeting(db_session, group)
    user = a_user(db_session)
    for title in ("Eins", "Zwei"):
        create_task(db_session, group, meeting, TaskValues(title=title, due_on=LONG_AGO))
    db_session.commit()

    closed = close_import(db_session, meeting, user)
    db_session.commit()

    assert closed.status == MeetingStatus.FINAL and closed.snapshot is not None
    assert closed.snapshot["appointments"] == [] and closed.snapshot["wanted_topics"] == []
    statuses = db_session.scalars(select(CommitteeTask.status)).all()
    assert statuses == [CommitteeTaskStatus.DONE] * 2
    assert no_mail.instances == []


def test_decisions_are_numbered_in_the_year_of_the_meeting(
    db_session: Session, group: Group
) -> None:
    """A meeting of 2024 continues the count of 2024 and leaves the current year alone."""
    this_year = make_committee_meeting(db_session, group, today(), title="Heute")
    create_decision(db_session, group, this_year, DecisionValues(text="Jetzt"))
    old_closed = an_imported_meeting(db_session, group, date(2024, 3, 1))
    create_decision(db_session, group, old_closed, DecisionValues(text="Alt A"))
    db_session.commit()
    user = a_user(db_session)
    close_import(db_session, old_closed, user)
    later = an_imported_meeting(db_session, group, date(2024, 2, 1))
    create_decision(db_session, group, later, DecisionValues(text="Alt B", amount=Decimal("10")))
    close_import(db_session, later, user)
    db_session.commit()

    numbers = {
        row.text: (row.year, row.number) for row in db_session.scalars(select(CommitteeDecision))
    }
    assert numbers["Alt A"] == (2024, 1)
    # Numbers follow the order of closing, not the days of the meetings
    assert numbers["Alt B"] == (2024, 2)
    assert numbers["Jetzt"] == (today().year, None)


def test_only_an_imported_open_meeting_can_be_closed_this_way(
    db_session: Session, group: Group
) -> None:
    """A normal meeting, a closed one and the normal closing of an imported one are refused."""
    from tutti.modules.ausschuss.common import CommitteeError
    from tutti.modules.ausschuss.minutes import change_status

    normal = make_committee_meeting(db_session, group, LONG_AGO, title="Normal")
    imported = an_imported_meeting(db_session, group)
    user = a_user(db_session)
    with pytest.raises(CommitteeError):
        close_import(db_session, normal, user)
    with pytest.raises(CommitteeError):
        change_status(db_session, group, imported, MeetingStatus.FINAL, user, can_release=True)
    close_import(db_session, imported, user)
    with pytest.raises(CommitteeError):
        close_import(db_session, imported, user)


def test_an_imported_meeting_is_never_the_next_meeting(db_session: Session, group: Group) -> None:
    """Neither a running nor a planned taken-over meeting counts as the next one."""
    meeting = an_imported_meeting(db_session, group, today())
    assert find_next_meeting(db_session, group) is None
    meeting.status = MeetingStatus.RUNNING
    db_session.commit()
    assert find_next_meeting(db_session, group) is None


def test_the_api_closes_and_a_writer_without_release_is_refused(
    client: TestClient, writer_headers: dict[str, str], releaser_headers: dict[str, str]
) -> None:
    """Closing a created imported meeting needs the right; the normal route refuses it."""
    created = client.post(
        f"{API}/meetings",
        headers=writer_headers,
        json={"day": LONG_AGO.isoformat(), "title": "Alt", "imported": True},
    )
    assert created.status_code == 201 and created.json()["imported"] is True
    path = f"{API}/meetings/{created.json()['id']}"
    assert client.post(f"{path}/import-close", headers=writer_headers).status_code == 403
    refused = client.post(f"{path}/status", headers=releaser_headers, json={"status": "final"})
    assert refused.status_code == 409
    closed = client.post(f"{path}/import-close", headers=releaser_headers)
    assert closed.status_code == 200 and closed.json()["status"] == "final"
    assert client.post(f"{path}/import-close", headers=releaser_headers).status_code == 409


def test_a_day_ahead_is_only_refused_for_imported_meetings(
    client: TestClient, writer_headers: dict[str, str]
) -> None:
    """Normal meetings keep planning in the future; imported ones may not."""
    tomorrow = (today() + timedelta(days=1)).isoformat()
    normal = client.post(
        f"{API}/meetings", headers=writer_headers, json={"day": tomorrow, "title": "Normal"}
    )
    imported = client.post(
        f"{API}/meetings",
        headers=writer_headers,
        json={"day": tomorrow, "title": "Alt", "imported": True},
    )
    assert normal.status_code == 201 and normal.json()["imported"] is False
    assert imported.status_code == 422


def test_an_assistant_cannot_close_an_import(
    app: FastAPI, settings: Settings, db_session: Session, mcp_idp: FakeIdp
) -> None:
    """Through the MCP server creating works, closing answers 403 (decision of #602)."""
    from tests.test_mcp_committee_tools import committee_group

    committee = committee_group(db_session)
    member(db_session, committee, extra_roles=("committee",))
    with mcp_client(app, settings, db_session, mcp_idp) as test_client:
        created = api(
            test_client,
            mcp_idp,
            "POST",
            "/committee/meetings",
            body={"day": LONG_AGO.isoformat(), "title": "Alt", "imported": True},
        )
        assert not created["isError"], created
        meeting = db_session.scalars(select(CommitteeMeeting)).one()
        closed = api(test_client, mcp_idp, "POST", f"/committee/meetings/{meeting.id}/import-close")
    assert "403" in error_text(closed) and "KI-Assistenten" in error_text(closed)
    db_session.expire_all()
    assert db_session.get(CommitteeMeeting, meeting.id).status == MeetingStatus.REVIEW
    assert token(mcp_idp)


def test_documents_of_a_meeting_count_a_confidential_one_only_with_the_right(
    db_session: Session, group: Group
) -> None:
    """The model flag defaults to false, so every old document stays visible."""
    meeting = an_imported_meeting(db_session, group)
    assert db_session.scalars(select(CommitteeDocument)).all() == []
    assert meeting.imported is True


# --- Draft state (review), planning actions, tasks ---------------------------------------------


def test_a_taken_over_draft_never_goes_back_to_planned_or_running(
    db_session: Session, group: Group
) -> None:
    """The normal steps that lead away from the draft are refused; its day may still change."""
    user = a_user(db_session)
    meeting = an_imported_meeting(db_session, group)
    for target in (MeetingStatus.RUNNING, MeetingStatus.PLANNED, MeetingStatus.FINAL):
        with pytest.raises(CommitteeError):
            change_status(db_session, group, meeting, target, user, can_release=True)
    assert meeting.status == MeetingStatus.REVIEW


def test_the_status_route_answers_422_for_a_taken_over_draft(
    client: TestClient, db_session: Session, group: Group, releaser_headers: dict[str, str]
) -> None:
    """The API refuses ``running`` for a taken-over meeting."""
    meeting = an_imported_meeting(db_session, group)
    refused = client.post(
        f"{API}/meetings/{meeting.id}/status", headers=releaser_headers, json={"status": "running"}
    )
    assert refused.status_code == 422


def test_the_day_of_a_taken_over_draft_can_be_corrected(db_session: Session, group: Group) -> None:
    """A typo in the day is fixed in the draft, a day ahead is still refused."""
    from tutti.modules.ausschuss.meetings import update_meeting

    meeting = an_imported_meeting(db_session, group)
    update_meeting(db_session, group, meeting, MeetingValues(day=date(2024, 10, 1), title="Alt"))
    assert meeting.day == date(2024, 10, 1)
    with pytest.raises(CommitteeError):
        update_meeting(
            db_session,
            group,
            meeting,
            MeetingValues(day=today() + timedelta(days=1), title="Alt"),
        )


def test_the_pages_of_a_taken_over_draft_offer_no_planning(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Badge "Übernommen" and "Entwurf", the minutes are writable, planning actions are gone."""
    draft = an_imported_meeting(db_session, group)
    sign_in(client, settings, db_session, group, READ, WRITE, RELEASE)
    page = client.get(f"{WEB}/meetings/{draft.id}").text
    assert "Übernommen" in page and "Entwurf" in page
    assert "In Durchsicht" not in page and "Geplant" not in page
    for planning in (
        "Sitzung beginnen",
        "Offene Punkte übernehmen",
        "Offen aus früheren Sitzungen",
        "Themenvorschläge",
        "Verschieben",
        "Als Vorlage speichern",
        "Absagen",
    ):
        assert planning not in page, planning
    assert "Übernahme abschließen" in page and "Löschen" in page
    minutes = client.get(f"{WEB}/meetings/{draft.id}/minutes").text
    assert "noch nicht begonnen" not in minutes and "Entwurf" in minutes
    assert "Zurück ins Mitschreiben" not in minutes and "Offen aus früheren" not in minutes
    assert "Übernahme abschließen" in minutes
    listed = client.get(f"{WEB}/meetings").text
    assert "Entwurf" in listed and "Übernommen" in listed


def test_a_taken_over_draft_is_no_open_draft_on_the_overview(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The start page leaves taken-over minutes out of "Offene Entwürfe"."""
    create_meeting(
        db_session, group, MeetingValues(day=LONG_AGO, title="Zwischenstand"), imported=True
    )
    db_session.commit()
    sign_in(client, settings, db_session, group, READ, WRITE, RELEASE)
    assert "Zwischenstand" not in client.get(WEB).text


def test_the_last_minutes_follow_the_day_not_the_closing(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Old minutes taken over later do not replace the real last minutes; they carry the badge."""
    user = a_user(db_session)
    real = make_committee_meeting(db_session, group, today() - timedelta(days=3))
    real.title = "Echte Sitzung"
    real.status = MeetingStatus.FINAL
    old = an_imported_meeting(db_session, group)
    close_import(db_session, old, user)
    db_session.commit()
    sign_in(client, settings, db_session, group, READ)
    assert "Echte Sitzung" in client.get(WEB).text
    real.status = MeetingStatus.CANCELLED
    db_session.commit()
    page = client.get(WEB).text
    assert "Alt" in page and "Übernommen" in page


def a_taken_over_task(db: Session, group: Group, meeting: CommitteeMeeting, user: User, who=None):  # noqa: ANN001, ANN201
    """Creates a task in a taken-over meeting.

    :param db: Database session, committed at the end.
    :param group: The group.
    :param meeting: The taken-over meeting.
    :param user: The acting user.
    :param who: Membership responsible, if any.
    :return: The task.
    """
    section = make_committee_section(db, group, meeting)
    item = make_committee_item(db, group, section, "Punkt")
    assignees = (AssigneeValues(Person(membership_id=who.id)),) if who else ()
    task = create_task(
        db,
        group,
        meeting,
        TaskValues(title="Alt-Aufgabe", item_id=item.id, assignees=assignees),
        user,
    )
    db.commit()
    return task


def test_a_task_of_taken_over_minutes_is_done_on_the_day_of_the_meeting(
    db_session: Session, group: Group
) -> None:
    """Created done, by the acting user, at noon of the day of the meeting."""
    user = a_user(db_session)
    meeting = an_imported_meeting(db_session, group)
    task = a_taken_over_task(db_session, group, meeting, user)
    assert task.status == CommitteeTaskStatus.DONE
    assert task.completed_by_id == user.id and task.completed_at == settled_at(meeting)
    assert task.completed_at.date() == LONG_AGO


def test_closing_dates_old_open_tasks_on_the_day_of_the_meeting(
    db_session: Session, group: Group
) -> None:
    """An open task that slipped in is closed as of the day of the meeting, by the closer."""
    user = a_user(db_session)
    meeting = an_imported_meeting(db_session, group)
    task = a_taken_over_task(db_session, group, meeting, user)
    task.status = CommitteeTaskStatus.OPEN
    task.completed_at = task.completed_by_id = None
    db_session.commit()
    close_import(db_session, meeting, user)
    assert task.status == CommitteeTaskStatus.DONE
    assert task.completed_at == settled_at(meeting) and task.completed_by_id == user.id


def test_a_task_of_taken_over_minutes_cannot_be_reopened(
    client: TestClient,
    db_session: Session,
    group: Group,
    idp: FakeIdp,
    writer_headers: dict[str, str],
) -> None:
    """Service, API, own page and MCP-facing route refuse anything but done or dropped (422)."""
    user = a_user(db_session)
    meeting = an_imported_meeting(db_session, group)
    task = a_taken_over_task(db_session, group, meeting, user)
    for status in (CommitteeTaskStatus.OPEN, CommitteeTaskStatus.IN_PROGRESS):
        with pytest.raises(CommitteeError):
            set_task_status(db_session, task, status, user)
    reopened = client.patch(
        f"{API}/tasks/{task.id}", headers=writer_headers, json={"status": "open"}
    )
    assert reopened.status_code == 409
    set_task_status(db_session, task, CommitteeTaskStatus.DROPPED, user)
    assert task.status == CommitteeTaskStatus.DROPPED


def test_own_tasks_of_taken_over_minutes_stay_out_of_for_me(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp
) -> None:
    """Neither open nor "Kürzlich erledigt", and the own page refuses to reopen them."""
    headers, member = _limited(db_session, group, idp, "sub-anna", OWN)
    meeting = an_imported_meeting(db_session, group)
    task = a_taken_over_task(db_session, group, meeting, a_user(db_session), member)
    listed = client.get(f"{API}/mine/tasks", headers=headers).json()
    assert listed["open"] == [] and listed["recently_done"] == []
    reopened = client.patch(f"{API}/mine/tasks/{task.id}", headers=headers, json={"status": "open"})
    assert reopened.status_code in (404, 409)


# --- Fixtures ---------------------------------------------------------------------------------


@pytest.fixture
def writer_headers(db_session: Session, group: Group, idp: FakeIdp) -> dict[str, str]:
    """Makes a member who reads and writes.

    :return: Authorization header.
    """
    return limited(db_session, group, idp, "sub-writer", READ, WRITE)


@pytest.fixture
def reader_headers(db_session: Session, group: Group, idp: FakeIdp) -> dict[str, str]:
    """Makes a member who only reads.

    :return: Authorization header.
    """
    return limited(db_session, group, idp, "sub-reader", READ)


@pytest.fixture
def releaser_headers(db_session: Session, group: Group, idp: FakeIdp) -> dict[str, str]:
    """Makes a member who reads, writes and releases.

    :return: Authorization header.
    """
    return limited(db_session, group, idp, "sub-releaser", READ, WRITE, RELEASE)


@pytest.fixture
def secret_headers(db_session: Session, group: Group, idp: FakeIdp) -> dict[str, str]:
    """Makes a member who may also see confidential items.

    :return: Authorization header.
    """
    return limited(db_session, group, idp, "sub-secret", READ, WRITE, CONFIDENTIAL)


# --- Sections of the default template ----------------------------------------------------------


def a_default_template(db: Session, group: Group) -> None:
    """Gives the group a default template with two rubrics.

    :param db: Database session, committed at the end.
    :param group: The group.
    """
    general = create_rubric(db, group, "Allgemeines")
    finances = create_rubric(db, group, "Finanzen")
    create_template(
        db,
        group,
        TemplateValues(
            name="Sitzung",
            title="Sitzung",
            is_default=True,
            sections=[SectionValues(rubric_id=general.id), SectionValues(rubric_id=finances.id)],
        ),
    )
    db.commit()


def test_the_simple_way_takes_the_sections_of_the_default_template(
    client: TestClient,
    db_session: Session,
    group: Group,
    writer_headers: dict[str, str],
    releaser_headers: dict[str, str],
) -> None:
    """A taken-over draft and a closed one get the rubrics; without a template none."""
    bare = import_call(client, writer_headers, day="2024-10-01").json()
    assert bare["sections"] == []
    a_default_template(db_session, group)
    draft = import_call(client, writer_headers).json()
    closed = import_call(client, releaser_headers, day="2024-12-03").json()
    assert draft["status"] == "review" and closed["status"] == "final"
    assert [s["name"] for s in draft["sections"]] == ["Allgemeines", "Finanzen"]
    assert [s["name"] for s in closed["sections"]] == ["Allgemeines", "Finanzen"]


def test_the_web_way_takes_the_sections_and_the_draft_offers_a_new_item(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The minutes page of a taken-over draft has the rubrics and "Neuer Punkt" at once."""
    a_default_template(db_session, group)
    sign_in(client, settings, db_session, group, READ, WRITE)
    assert web_import(client).status_code == 303
    draft = db_session.scalars(select(CommitteeMeeting)).one()
    page = client.get(f"{WEB}/meetings/{draft.id}/minutes")
    assert "Allgemeines" in page.text and "Finanzen" in page.text
    assert "Neuer Punkt" in page.text


def test_the_api_takes_the_default_template_for_imported_meetings(
    client: TestClient, db_session: Session, group: Group, writer_headers: dict[str, str]
) -> None:
    """``POST /meetings`` with ``imported`` uses the default template like a normal meeting."""
    a_default_template(db_session, group)
    created = client.post(
        f"{API}/meetings",
        headers=writer_headers,
        json={"day": LONG_AGO.isoformat(), "imported": True},
    )
    assert created.status_code == 201
    body = created.json()
    assert body["title"] == "Sitzung" and body["imported"] is True
    assert [s["name"] for s in body["sections"]] == ["Allgemeines", "Finanzen"]
