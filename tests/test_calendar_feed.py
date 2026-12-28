# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the personal calendar subscription (#604).

Covers the iCal writer (escaping, folding, all-day ends), the page under "Für mich" (make, make
anew, choose, delete), the feed behind the secret link (rights checked on every fetch, nothing
confidential, a moved task keeps its UID, ETag), the API under ``/api/v1/me/calendar``, the switch
``CALENDAR_FEEDS_ENABLED`` and the masking of the token in the access log.
"""

import logging
import re
from datetime import UTC, date, datetime, time, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_project, make_task, make_user
from tests.helpers import log_in
from tests.test_links import own_app
from tutti.calendar_feed.ical import IcalEvent, calendar_text, escape_text, fold
from tutti.calendar_feed.service import hash_token
from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    CalendarFeed,
    Group,
    Membership,
    PlanningContact,
    Role,
    ShiftDayKind,
    TaskStatus,
)
from tutti.modules.organisation.helpers import PersonValues, create_person
from tutti.modules.organisation.service import Person, TaskValues, set_task_status, update_task
from tutti.modules.organisation.shifts import (
    AreaValues,
    AssignmentValues,
    DayValues,
    ShiftValues,
    add_assignment,
    create_area,
    create_day,
    create_shift,
)
from tutti.observability import MaskCalendarToken

PAGE = "/g/beispiel/profile/calendar"
FORMER_PAGE = "/g/beispiel/calendar"
API = "/api/v1/me/calendar"
LINK = re.compile(r"/calendar/([A-Za-z0-9_-]{20,})\.ics")


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the module Organisation switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "organisation"]
    db_session.commit()
    return created


@pytest.fixture
def member(db_session: Session, group: Group) -> Membership:
    """Adds the plain member Max.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The membership.
    """
    return add_member(db_session, group, make_user(db_session, "Max Mitglied"), Role.MEMBER)


def make_link(client: TestClient) -> str:
    """Makes the link on the page and reads it from the answer, the only place it is shown.

    :param client: Logged-in test client.
    :return: The path of the feed.
    """
    response = client.post(f"{PAGE}/link")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    found = LINK.search(response.text)
    assert found is not None
    return f"/calendar/{found.group(1)}.ics"


def unfolded(text: str) -> str:
    """Undoes the folding of an iCal text, for searching in it.

    :param text: The iCal text.
    :return: The text with continuation lines joined.
    """
    return text.replace("\r\n ", "")


# --- iCal writer --------------------------------------------------------------------------------


def test_text_values_are_escaped_and_lines_folded_at_75_octets() -> None:
    """Commas, semicolons, backslashes and line breaks are escaped; long lines fold."""
    assert escape_text("a,b;c\\d\ne\r\nf") == "a\\,b\\;c\\\\d\\ne\\nf"
    line = "SUMMARY:" + "ä" * 60
    folded = fold(line)
    for part in folded.split("\r\n"):
        assert len(part.encode("utf-8")) <= 75
    assert folded.replace("\r\n ", "") == line


def test_all_day_events_end_the_day_after_and_timed_ones_are_utc() -> None:
    """An all-day event ends exclusively the next day; a timed one is written in UTC."""
    stamp = datetime(2026, 12, 1, tzinfo=UTC)
    text = calendar_text(
        "Tutti",
        [
            IcalEvent(uid="a@x", summary="Frist", day=date(2026, 12, 24)),
            IcalEvent(
                uid="b@x",
                summary="Kasse",
                day=date(2026, 12, 24),
                starts=datetime(2026, 12, 24, 10, tzinfo=UTC),
                ends=datetime(2026, 12, 24, 14, tzinfo=UTC),
            ),
        ],
        stamp,
    )
    assert "DTSTART;VALUE=DATE:20261224\r\nDTEND;VALUE=DATE:20261225" in text
    assert "DTSTART:20261224T100000Z\r\nDTEND:20261224T140000Z" in text
    assert text.startswith("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n")
    assert text.endswith("END:VCALENDAR\r\n")
    assert "VTODO" not in text


def test_the_token_is_masked_in_the_access_log() -> None:
    """uvicorn's access line keeps its format, the token of the path becomes ``***``."""
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        "",
        0,
        '%s - "%s %s HTTP/%s" %d',
        ("1.2.3.4:5", "GET", "/calendar/SecretToken_123.ics?x=1", "1.1", 200),
        None,
    )
    MaskCalendarToken().filter(record)
    assert "SecretToken" not in record.getMessage()
    assert "/calendar/***.ics" in record.getMessage()


# --- Page and feed ------------------------------------------------------------------------------


def test_member_makes_a_link_and_sees_own_tasks_only(
    client: TestClient, settings: Settings, db_session: Session, group: Group, member: Membership
) -> None:
    """The feed holds the own open task with a due day, nothing confidential, nothing of others."""
    project = make_project(db_session, group, "Sommerfest", event_starts_on=today())
    project.description = "Geheime Kalkulation"
    project.location = "Festplatz"
    other = add_member(db_session, group, make_user(db_session, "Olga Andere"), Role.MEMBER)
    task = make_task(
        db_session, project, "Plakate aufhängen", assignee_membership_id=member.id, due_on=today()
    )
    task.description = "Schlüssel liegt bei Frau Vertraulich"
    make_task(
        db_session, project, "Fremde Aufgabe", assignee_membership_id=other.id, due_on=today()
    )
    make_task(db_session, project, "Ohne Frist", assignee_membership_id=member.id)
    db_session.add(
        PlanningContact(
            group_id=group.id, name="Lieferant", phone="0171 999", email="x@example.org"
        )
    )
    db_session.commit()
    log_in(client, member.user, settings)

    page = client.get(PAGE)
    assert page.status_code == 200
    assert "Link erzeugen" in page.text
    assert LINK.search(page.text) is None
    feed_path = make_link(client)
    # Only the hash is stored
    stored = db_session.scalar(select(CalendarFeed).where(CalendarFeed.user_id == member.user_id))
    assert stored is not None
    assert stored.token_hash == hash_token(feed_path.split("/")[-1].removesuffix(".ics"))
    assert stored.kinds == ["organisation.tasks"]
    # The page shows the link only in the answer that made it
    assert LINK.search(client.get(PAGE).text) is None

    client.cookies.clear()
    response = client.get(feed_path)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/calendar")
    assert "noindex" in response.headers["x-robots-tag"]
    assert response.headers["referrer-policy"] == "no-referrer"
    text = unfolded(response.text)
    assert "SUMMARY:Plakate aufhängen · Sommerfest" in text
    assert f"UID:organisation-task-{task.id}@" in text
    assert "LOCATION:Festplatz" in text
    assert "CATEGORIES:Stadtkapelle Beispielstadt" in text
    # The whole number: "0171" alone is also part of a time like T101710Z
    for secret in ("Fremde Aufgabe", "Ohne Frist", "Geheime", "Vertraulich", "0171 999", "Olga"):
        assert secret not in text
    # The event day is not chosen by default
    assert f"organisation-project-{project.id}" not in text

    again = client.get(feed_path, headers={"If-None-Match": response.headers["etag"]})
    assert again.status_code == 304


def test_a_new_link_makes_the_old_one_invalid_at_once(
    client: TestClient, settings: Settings, db_session: Session, member: Membership
) -> None:
    """Making the link anew answers 404 for the old one; deleting ends the new one."""
    log_in(client, member.user, settings)
    first = make_link(client)
    second = make_link(client)

    assert first != second
    assert client.get(first).status_code == 404
    assert client.get(second).status_code == 200
    assert client.post(f"{PAGE}/delete", follow_redirects=False).status_code == 303
    assert client.get(second).status_code == 404


def test_rights_are_checked_on_every_fetch(
    client: TestClient, settings: Settings, db_session: Session, group: Group, member: Membership
) -> None:
    """Losing the right, a switched-off module and leaving the group empty the feed or end it."""
    project = make_project(db_session, group, event_starts_on=today())
    make_task(
        db_session, project, "Noten kopieren", assignee_membership_id=member.id, due_on=today()
    )
    log_in(client, member.user, settings)
    feed_path = make_link(client)
    assert "Noten kopieren" in client.get(feed_path).text

    roles = list(member.roles)
    member.roles = []
    db_session.commit()
    assert "Noten kopieren" not in client.get(feed_path).text

    member.roles = roles
    group.enabled_modules = [key for key in group.enabled_modules if key != "organisation"]
    db_session.commit()
    assert "Noten kopieren" not in client.get(feed_path).text

    db_session.delete(member)
    db_session.commit()
    assert client.get(feed_path).status_code == 404


def test_an_app_admin_gets_only_what_their_roles_give(
    client: TestClient, settings: Settings, db_session: Session, group: Group, member: Membership
) -> None:
    """The link works on without signing in, so being an app admin must not count there (#1046)."""
    project = make_project(db_session, group, event_starts_on=today())
    make_task(
        db_session, project, "Noten kopieren", assignee_membership_id=member.id, due_on=today()
    )
    member.user.is_admin = True
    db_session.commit()
    log_in(client, member.user, settings)
    feed_path = make_link(client)
    assert "Noten kopieren" in client.get(feed_path).text

    member.roles = []
    db_session.commit()
    assert "Noten kopieren" not in client.get(feed_path).text


def test_entries_of_other_groups_follow_the_rights_there(
    client: TestClient, settings: Settings, db_session: Session, group: Group, member: Membership
) -> None:
    """One link covers all groups; each adds entries only where right and module allow it."""
    project = make_project(db_session, group, event_starts_on=today())
    make_task(db_session, project, "Aufgabe A", assignee_membership_id=member.id, due_on=today())
    second = make_group(db_session, "zweite", "Musikfreunde Musterhausen")
    second.enabled_modules = [*second.enabled_modules, "organisation"]
    in_second = add_member(db_session, second, member.user, Role.MEMBER)
    second_project = make_project(db_session, second, event_starts_on=today())
    make_task(
        db_session, second_project, "Aufgabe B", assignee_membership_id=in_second.id, due_on=today()
    )
    third = make_group(db_session, "dritte", "Blaskapelle Beispieldorf")
    third.enabled_modules = [*third.enabled_modules, "organisation"]
    in_third = add_member(db_session, third, member.user, Role.MEMBER)
    third_project = make_project(db_session, third, event_starts_on=today())
    make_task(
        db_session, third_project, "Aufgabe C", assignee_membership_id=in_third.id, due_on=today()
    )
    db_session.commit()
    log_in(client, member.user, settings)
    feed_path = make_link(client)

    text = unfolded(client.get(feed_path).text)
    assert "Aufgabe A" in text and "Aufgabe B" in text and "Aufgabe C" in text
    assert "CATEGORIES:Musikfreunde Musterhausen" in text

    # No right in the second group, module off in the third: only the first group stays
    in_second.roles = []
    third.enabled_modules = [key for key in third.enabled_modules if key != "organisation"]
    db_session.commit()
    text = unfolded(client.get(feed_path).text)
    assert "Aufgabe A" in text
    assert "Aufgabe B" not in text and "Aufgabe C" not in text
    assert "Musterhausen" not in text and "Beispieldorf" not in text


def test_feed_and_misses_are_rate_limited(
    settings: Settings, db_session: Session, member: Membership
) -> None:
    """With ``calendar=2/60`` the third fetch of a link and the third wrong link answer 429."""
    application = own_app(
        settings, db_session, FakeIdp(), rate_limits_enabled=True, rate_limits="calendar=2/60"
    )
    with TestClient(application) as limited:
        log_in(limited, member.user, settings)
        feed_path = make_link(limited)
        hits = [limited.get(feed_path).status_code for _ in range(3)]
        misses = [limited.get(f"/calendar/{'x' * 43}.ics").status_code for _ in range(3)]

    assert hits == [200, 200, 429]
    assert misses == [404, 404, 429]


def test_a_moved_task_keeps_its_uid_and_a_done_one_disappears(
    client: TestClient, settings: Settings, db_session: Session, group: Group, member: Membership
) -> None:
    """A new due day moves the event (same UID); a finished task leaves the feed."""
    project = make_project(db_session, group, event_starts_on=today())
    day = today() + timedelta(days=3)
    task = make_task(
        db_session, project, "Saal buchen", assignee_membership_id=member.id, due_on=day
    )
    log_in(client, member.user, settings)
    feed_path = make_link(client)
    before = client.get(feed_path).text

    moved = day + timedelta(days=7)
    update_task(
        db_session,
        group,
        task,
        TaskValues(title=task.title, assignee=Person(membership_id=member.id), due_on=moved),
    )
    db_session.commit()
    after = client.get(feed_path).text

    uid = f"UID:organisation-task-{task.id}@"
    assert before.count(uid) == 1 and after.count(uid) == 1
    assert f"DTSTART;VALUE=DATE:{moved:%Y%m%d}" in after
    assert f"DTSTART;VALUE=DATE:{day:%Y%m%d}" not in after

    set_task_status(db_session, task, TaskStatus.DONE, member.user)
    db_session.commit()
    assert uid not in client.get(feed_path).text


def test_chosen_kinds_add_shifts_and_event_days(
    client: TestClient, settings: Settings, db_session: Session, group: Group, member: Membership
) -> None:
    """Shifts carry their time, event days span the project; drafts stay out."""
    fest = today() + timedelta(days=10)
    project = make_project(db_session, group, "Sommerfest", event_starts_on=fest)
    draft = make_project(db_session, group, "Idee", event_starts_on=fest, status="draft")
    shift_day = create_day(db_session, group, project, DayValues(fest, ShiftDayKind.EVENT))
    area = create_area(db_session, group, project, AreaValues("Kasse"))
    shift = create_shift(
        db_session, group, project, ShiftValues(area.id, shift_day.id, time(10), time(14))
    )
    own = create_person(db_session, group, PersonValues(last_name="Mitglied", first_name="Max"))
    own.membership_id = member.id
    add_assignment(db_session, group, shift, AssignmentValues(person_id=own.id))
    db_session.commit()
    log_in(client, member.user, settings)
    feed_path = make_link(client)

    response = client.post(
        f"{PAGE}/kinds",
        data={"kinds": ["organisation.tasks", "organisation.shifts", "organisation.events"]},
        follow_redirects=False,
    )
    assert response.status_code == 303
    text = unfolded(client.get(feed_path).text)

    assert "SUMMARY:Kasse · Sommerfest" in text
    starts = datetime.combine(fest, time(10)).astimezone().astimezone(UTC)
    assert f"DTSTART:{starts:%Y%m%dT%H%M%SZ}" in text
    assert f"UID:organisation-project-{project.id}@" in text
    assert f"organisation-project-{draft.id}" not in text
    assert "Max" not in text

    refused = client.post(f"{PAGE}/kinds", data={"kinds": ["noten.geheim"]})
    assert refused.status_code == 400


def test_switched_off_instance_answers_404(
    client: TestClient, settings: Settings, db_session: Session, member: Membership, app: FastAPI
) -> None:
    """With CALENDAR_FEEDS_ENABLED=false page, feed, former address and profile section are gone."""
    log_in(client, member.user, settings)
    feed_path = make_link(client)
    assert f'href="{PAGE}"' in client.get("/g/beispiel/profile").text

    app.state.settings = settings.model_copy(update={"calendar_feeds_enabled": False})

    assert client.get(PAGE).status_code == 404
    assert client.get(feed_path).status_code == 404
    assert client.get(FORMER_PAGE, follow_redirects=False).status_code == 404
    assert PAGE not in client.get("/g/beispiel/profile").text


def test_the_former_address_leads_to_the_profile_for_good(
    client: TestClient, settings: Settings, member: Membership
) -> None:
    """Bookmarks of "Für mich → Kalender-Abo" arrive, with nothing secret in the address (#1364)."""
    log_in(client, member.user, settings)
    feed_path = make_link(client)

    answer = client.get(FORMER_PAGE, follow_redirects=False)

    assert answer.status_code == 308
    assert answer.headers["location"] == PAGE
    assert client.get(feed_path).status_code == 200


def test_only_the_profile_leads_to_the_page(
    client: TestClient, settings: Settings, member: Membership
) -> None:
    """Sidebar and start page have no way there, the profile shows the state without the link."""
    log_in(client, member.user, settings)
    before = client.get("/g/beispiel/profile").text
    assert "Abo einrichten" in before and PAGE in before
    token = make_link(client).removeprefix("/calendar/").removesuffix(".ics")

    profile = client.get("/g/beispiel/profile").text
    start = client.get("/g/beispiel").text

    assert "Abo verwalten" in profile and "Noch von keinem Kalender abgerufen." in profile
    assert token not in profile and token not in client.get(PAGE).text
    assert "Kalender-Abo" not in start


def test_the_profile_offers_nothing_without_calendar_kinds(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """A member whose groups have nothing for the calendar sees no section."""
    plain = make_group(db_session, "ohne")
    user = make_user(db_session, "Nina")
    add_member(db_session, plain, user, Role.MEMBER)
    log_in(client, user, settings)

    assert "Kalender-Abo" not in client.get("/g/ohne/profile").text


def test_unknown_link_answers_404(client: TestClient, member: Membership) -> None:
    """A made-up link finds nothing."""
    assert (
        client.get("/calendar/abcdefghijklmnopqrstuvwxyz0123456789ABCDEFG.ics").status_code == 404
    )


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


def test_api_makes_reads_chooses_and_deletes(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp
) -> None:
    """The link is only in the answer that made it; reading shows the state, never the link."""
    api_member(db_session, group, Role.MEMBER)
    headers = bearer(idp.token())

    empty = client.get(API, headers=headers)
    assert empty.status_code == 200
    assert empty.json()["exists"] is False
    assert [kind["key"] for kind in empty.json()["kinds"]] == [
        "organisation.tasks",
        "organisation.shifts",
        "organisation.events",
    ]
    assert client.put(f"{API}/kinds", json={"kinds": []}, headers=headers).status_code == 404

    made = client.post(API, headers=headers)
    assert made.status_code == 201
    body = made.json()
    assert body["webcal_url"].startswith("webcal://")
    assert body["url"].endswith(".ics")
    path = "/calendar/" + body["url"].rsplit("/calendar/", 1)[1]
    assert client.get(path).status_code == 200

    state = client.get(API, headers=headers).json()
    assert state["exists"] is True and "url" not in state
    assert [kind["key"] for kind in state["kinds"] if kind["selected"]] == ["organisation.tasks"]

    chosen = client.put(f"{API}/kinds", json={"kinds": ["organisation.events"]}, headers=headers)
    assert chosen.status_code == 200
    assert [k["key"] for k in chosen.json()["kinds"] if k["selected"]] == ["organisation.events"]
    unknown = client.put(f"{API}/kinds", json={"kinds": ["x.y"]}, headers=headers)
    assert unknown.status_code == 422

    assert client.delete(API, headers=headers).status_code == 204
    assert client.get(path).status_code == 404


def test_api_answers_404_when_switched_off(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp, app: FastAPI
) -> None:
    """The API follows the switch of the instance."""
    api_member(db_session, group, Role.MEMBER)
    app.state.settings = app.state.settings.model_copy(update={"calendar_feeds_enabled": False})

    assert client.get(API, headers=bearer(idp.token())).status_code == 404
    assert client.post(API, headers=bearer(idp.token())).status_code == 404
