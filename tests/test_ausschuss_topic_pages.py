# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the pages of the topic store of the committee (#598).

The page "Themen" with its filters and forms, the page of one topic with its course, the
suggestions on the page of a planned meeting, taking several topics onto an agenda, the end of the
minutes (live and from the snapshot), rights (200, 403, 404, module off), confidential topics
missing everywhere without ``ausschuss.vertraulich`` and refused entries. Names are invented.
"""

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import (
    make_committee_item,
    make_committee_meeting,
    make_group,
    make_user,
)
from tests.helpers import log_in
from tests.test_ausschuss_meeting_pages import sign_in, with_permissions
from tests.test_ausschuss_pdf import collapse, text_of
from tutti.access import load_group_context
from tutti.config import Settings
from tutti.models import (
    CommitteeItem,
    CommitteeMeeting,
    CommitteeSection,
    CommitteeTopic,
    Group,
    MeetingStatus,
    TopicStatus,
)
from tutti.modules.ausschuss.access import CONFIDENTIAL, READ, WRITE
from tutti.modules.ausschuss.common import Person
from tutti.modules.ausschuss.items import defer_item, schedule_topic
from tutti.modules.ausschuss.meetings import (
    add_section,
    close_meeting,
    start_meeting,
    submit_for_review,
)
from tutti.modules.ausschuss.pdf import minutes_pdf
from tutti.modules.ausschuss.rubrics import create_rubric
from tutti.modules.ausschuss.signing_views import signing_page
from tutti.modules.ausschuss.topics import TopicValues, create_topic, delete_topic

BASE = "/g/beispiel/committee"
SECRET = "Mitglied ausschließen"
DAY = date(2027, 6, 9)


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
    """Creates a planned meeting on ``DAY``.

    :return: The meeting.
    """
    return make_committee_meeting(db_session, group, DAY, title="Sitzung Juni")


@pytest.fixture
def writer(client: TestClient, settings: Settings, db_session: Session, group: Group) -> TestClient:
    """Logs in a member who reads and writes, without the right for confidential items.

    :return: The logged-in client.
    """
    sign_in(client, settings, db_session, group, READ, WRITE)
    return client


def make_topic(db: Session, group: Group, title: str, **fields: object) -> CommitteeTopic:
    """Creates a topic through the service.

    :param db: Database session, committed at the end.
    :param group: The group.
    :param title: Title of the topic.
    :param fields: Further fields of ``TopicValues``.
    :return: The topic.
    """
    topic = create_topic(db, group, TopicValues(title=title, **fields))  # type: ignore[arg-type]
    db.commit()
    return topic


def reload(db: Session, topic: CommitteeTopic) -> CommitteeTopic:
    """Reads a topic again after a request changed it.

    :param db: Database session.
    :param topic: The topic.
    :return: The fresh topic.
    """
    db.expire_all()
    return db.get(CommitteeTopic, topic.id)  # type: ignore[return-value]


def close_with(db: Session, meeting: CommitteeMeeting, *items: tuple[CommitteeItem, bool]) -> None:
    """Runs a meeting through the minutes to ``final``, postponing the flagged items.

    :param db: Database session, committed at the end.
    :param meeting: The planned meeting.
    :param items: Items and whether to postpone them.
    """
    for item, postpone in items:
        if postpone:
            defer_item(db, item)
    user = make_user(db, "Schriftführung")
    start_meeting(db, meeting)
    submit_for_review(db, meeting)
    close_meeting(db, meeting, user, require_signatures=False)
    db.commit()


# --- Title of the window ----------------------------------------------------------------------


def test_a_confidential_topic_is_not_named_in_the_title(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The title goes into the history of the browser, so it names only the open topic (#1103)."""
    secret = make_topic(db_session, group, "Streit in der Kasse", confidential=True)
    plain = make_topic(db_session, group, "Jugendkonzert")
    sign_in(client, settings, db_session, group, READ, CONFIDENTIAL)
    titles = {}
    for topic in (secret, plain):
        page = client.get(f"{BASE}/topics/{topic.id}").text
        assert f"<h1>{topic.title}</h1>" in page
        titles[topic.title] = page.split("<title>")[1].split("</title>")[0]

    assert titles[secret.title].startswith("Themen · Ausschuss · ")
    assert titles[plain.title].startswith("Jugendkonzert · ")


# --- Access -----------------------------------------------------------------------------------


@pytest.mark.parametrize("tail", ["", "{topic}"])
def test_pages_follow_the_read_right_and_the_module_switch(
    client: TestClient, settings: Settings, db_session: Session, group: Group, tail: str
) -> None:
    """A reader gets 200, a plain member 403, a group with the module off 404."""
    topic = make_topic(db_session, group, "Jugendkonzert")
    path = f"{BASE}/topics/{tail.format(topic=topic.id)}".rstrip("/")
    sign_in(client, settings, db_session, group, READ)
    assert client.get(path).status_code == 200

    other = TestClient(client.app)
    user, _member = with_permissions(db_session, group, "Ohne Recht")
    log_in(other, user, settings)
    assert other.get(path).status_code == 403

    group.enabled_modules = [key for key in group.enabled_modules if key != "ausschuss"]
    db_session.commit()
    assert client.get(path).status_code == 404


def test_reader_sees_the_list_without_buttons_and_every_form_is_403(
    client: TestClient, settings: Settings, db_session: Session, group: Group, meeting
) -> None:
    """A reader sees topics without forms; every form route answers 403."""
    topic = make_topic(db_session, group, "Jugendkonzert", description="- Saal anfragen")
    sign_in(client, settings, db_session, group, READ)

    page = client.get(f"{BASE}/topics").text
    assert "Jugendkonzert" in page and "Saal anfragen" in page
    assert "topic-modal" not in page and "take-form" not in page
    assert (
        "Vorschläge aus dem Themenspeicher" not in client.get(f"{BASE}/meetings/{meeting.id}").text
    )
    for path in (
        "/topics",
        "/topics/take",
        f"/topics/{topic.id}",
        f"/topics/{topic.id}/status",
        f"/topics/{topic.id}/delete",
        f"/meetings/{meeting.id}/topics",
    ):
        assert client.post(f"{BASE}{path}", data={"title": "x"}).status_code == 403, path


def test_foreign_objects_answer_404(
    writer: TestClient, db_session: Session, group: Group, meeting
) -> None:
    """A topic or meeting of another group does not exist for the writer."""
    foreign = make_group(db_session, "fremd")
    foreign.enabled_modules = [*foreign.enabled_modules, "ausschuss"]
    db_session.commit()
    other_topic = make_topic(db_session, foreign, "Fremd")
    other_meeting = make_committee_meeting(db_session, foreign, DAY)
    own = make_topic(db_session, group, "Eigenes")

    assert writer.get(f"{BASE}/topics/{other_topic.id}").status_code == 404
    assert writer.post(f"{BASE}/topics/{other_topic.id}", data={"title": "x"}).status_code == 404
    assert writer.post(f"{BASE}/topics/{other_topic.id}/delete").status_code == 404
    assert writer.post(f"{BASE}/meetings/{other_meeting.id}/topics").status_code == 404
    assert (
        writer.post(
            f"{BASE}/topics/take", data={"topic_ids": str(own.id), "meeting": str(other_meeting.id)}
        ).status_code
        == 404
    )
    assert (
        writer.post(
            f"{BASE}/meetings/{meeting.id}/topics", data={"topic_ids": str(other_topic.id)}
        ).status_code
        == 404
    )
    assert (
        writer.post(
            f"{BASE}/topics", data={"title": "x", "wanted_meeting": str(other_meeting.id)}
        ).status_code
        == 404
    )


# --- Confidential -----------------------------------------------------------------------------


def test_confidential_topics_are_missing_everywhere_without_the_right(
    client: TestClient, settings: Settings, db_session: Session, group: Group, meeting
) -> None:
    """List, page, suggestions, the course and the end of the minutes leave them out."""
    hidden = make_topic(db_session, group, SECRET, confidential=True, wanted_for=DAY)
    section = add_section(db_session, group, meeting, name="Vorstand")
    secret_item = make_committee_item(db_session, group, section, "Aussprache", confidential=True)
    secret_item.topic_id = hidden.id
    db_session.commit()
    sign_in(client, settings, db_session, group, READ, WRITE)

    for path in (
        "/topics?status=all",
        f"/meetings/{meeting.id}",
        f"/meetings/{meeting.id}/minutes",
    ):
        assert SECRET not in client.get(f"{BASE}{path}").text, path
    assert client.get(f"{BASE}/topics/{hidden.id}").status_code == 404
    assert client.post(f"{BASE}/topics/{hidden.id}", data={"title": "x"}).status_code == 404
    assert client.post(f"{BASE}/topics/{hidden.id}/delete").status_code == 404
    taken = client.post(f"{BASE}/meetings/{meeting.id}/topics", data={"topic_ids": str(hidden.id)})
    assert taken.status_code == 404
    assert (
        client.post(f"{BASE}/topics", data={"title": "x", "confidential": "1"}).status_code == 403
    )

    second = TestClient(client.app)
    user, _member = with_permissions(db_session, group, "Vertraut", READ, WRITE, CONFIDENTIAL)
    log_in(second, user, settings)
    assert SECRET in second.get(f"{BASE}/topics").text
    assert SECRET in second.get(f"{BASE}/meetings/{meeting.id}").text
    assert second.get(f"{BASE}/topics/{hidden.id}").status_code == 200


def test_confidential_items_are_missing_from_the_course_of_a_topic(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A confidential item of the course shows only to a reader with the right."""
    topic = make_topic(db_session, group, "Sommerfest")
    first = make_committee_meeting(db_session, group, date(2027, 3, 3), title="Sitzung März")
    section = add_section(db_session, group, first, name="Vorstand")
    secret_item = schedule_topic(db_session, group, topic, section)
    secret_item.confidential = True
    secret_item.result = "Gehaltsverhandlung läuft"
    db_session.commit()
    sign_in(client, settings, db_session, group, READ)

    assert "Gehaltsverhandlung" not in client.get(f"{BASE}/topics/{topic.id}").text
    second = TestClient(client.app)
    user, _member = with_permissions(db_session, group, "Vertraut", READ, CONFIDENTIAL)
    log_in(second, user, settings)
    assert "Gehaltsverhandlung" in second.get(f"{BASE}/topics/{topic.id}").text


# --- Page "Themen" ----------------------------------------------------------------------------


def test_list_groups_by_rubric_and_filters(
    writer: TestClient, db_session: Session, group: Group, meeting
) -> None:
    """Open topics stand under their rubric; the filters narrow by state, rubric and month."""
    music = create_rubric(db_session, group, "Musik")
    youth = create_rubric(db_session, group, "Jugend")
    make_topic(db_session, group, "Marschbücher", rubric_id=music.id)
    make_topic(db_session, group, "Zeltlager", rubric_id=youth.id, wanted_for=date(2027, 9, 1))
    parked = make_topic(db_session, group, "Neue Webseite")
    done = make_topic(db_session, group, "Alter Kram")
    section = add_section(db_session, group, meeting, name="Vorstand")
    item = schedule_topic(db_session, group, parked, section)
    db_session.commit()
    defer_item(db_session, item)
    parked.status = TopicStatus.DEFERRED
    done.status = TopicStatus.DONE
    db_session.commit()

    page = writer.get(f"{BASE}/topics").text
    assert "Marschbücher" in page and "Zeltlager" in page and "Neue Webseite" in page
    assert "Alter Kram" not in page
    assert page.index("Musik") < page.index("Jugend") < page.index("Ohne Rubrik")
    assert "Zeltlager" not in writer.get(f"{BASE}/topics?rubric={music.id}").text
    only_deferred = writer.get(f"{BASE}/topics?status=deferred").text
    assert "Neue Webseite" in only_deferred and "Marschbücher" not in only_deferred
    september = writer.get(f"{BASE}/topics?month=2027-09").text
    assert "Zeltlager" in september and "Marschbücher" not in september
    assert "September 2027" in writer.get(f"{BASE}/topics").text
    assert "Alter Kram" in writer.get(f"{BASE}/topics?status=done").text
    assert "Der Monat ist keine gültige Angabe" in writer.get(f"{BASE}/topics?month=bald").text
    assert "Diese Rubrik gibt es nicht" in writer.get(f"{BASE}/topics?rubric=xyz").text


def test_submitting_a_topic_with_a_meeting_or_a_month(
    writer: TestClient, db_session: Session, group: Group, meeting
) -> None:
    """The dialog stores the day of a chosen meeting or the first of a chosen month."""
    rubric = create_rubric(db_session, group, "Musik")
    answer = writer.post(
        f"{BASE}/topics",
        data={
            "title": "Probenwochenende",
            "description": "- Unterkunft",
            "rubric": str(rubric.id),
            "wanted_meeting": str(meeting.id),
        },
    )
    assert answer.status_code == 200 and "Thema eingereicht." in answer.text
    by_month = writer.post(
        f"{BASE}/topics", data={"title": "Herbstausflug", "wanted_month": "2027-10"}
    )
    assert by_month.status_code == 200

    topics = {topic.title: topic for topic in db_session.scalars(select(CommitteeTopic))}
    first = topics["Probenwochenende"]
    assert (first.wanted_for, first.rubric_id, first.status) == (
        DAY,
        rubric.id,
        TopicStatus.REQUESTED,
    )
    assert first.requested_by_membership_id is not None
    assert topics["Herbstausflug"].wanted_for == date(2027, 10, 1)
    page = writer.get(f"{BASE}/topics").text
    assert "Sitzung vom 09.06.2027" in page and "Oktober 2027" in page


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"title": ""}, "Titel"),
        ({"title": "x", "wanted_month": "2027-13"}, "gültigen Monat"),
        ({"title": "x", "wanted_month": "2027-10", "wanted_meeting": "MEETING"}, "entweder"),
        ({"title": "x", "rubric": "kaputt"}, "Rubrik gibt es nicht"),
        ({"title": "x" * 300}, "lang"),
    ],
)
def test_refused_entries_come_back_as_a_toast(
    writer: TestClient, db_session: Session, meeting, data: dict, message: str
) -> None:
    """A value that breaks a rule stores nothing and says why on the page."""
    data = {key: str(meeting.id) if value == "MEETING" else value for key, value in data.items()}
    answer = writer.post(f"{BASE}/topics", data=data)

    assert answer.status_code == 200
    assert message in answer.text
    assert db_session.scalars(select(CommitteeTopic)).first() is None


def test_refused_topic_names_its_field_for_the_modal(writer: TestClient, meeting) -> None:
    """The toast after a refusal names the field, so the dialog opens again with it (#790)."""
    page = writer.post(f"{BASE}/topics", data={"title": "Neu", "wanted_month": "2027-13"}).text

    assert "nw-toast-danger" in page
    assert 'data-field="wanted_month"' in page
    assert 'id="topic-modal"' in page and 'name="wanted_month"' in page


def test_a_wrong_year_stands_at_the_month_of_the_dialog(
    writer: TestClient, db_session: Session, group: Group, meeting
) -> None:
    """The service knows only the day it is wanted for, the dialog a month (#1183)."""
    topic = make_topic(db_session, group, "Neue Halle")
    data = {"title": "Neue Halle", "wanted_month": "0026-05"}

    for path in (f"{BASE}/topics", f"{BASE}/topics/{topic.id}"):
        page = writer.post(path, data=data).text
        assert "Bitte prüfe das Jahr." in page
        # The input carries the attribute as well, so look at the toast
        assert 'aria-atomic="true" data-field="wanted_month" data-nw-refused' in page, path


@pytest.mark.parametrize("day", [date(1885, 5, 10), date(26, 5, 10)])
def test_a_topic_is_wanted_for_a_meeting_of_any_year(
    writer: TestClient, db_session: Session, group: Group, meeting, day: date
) -> None:
    """Nobody enters the day of the chosen meeting, so it is taken as it is (#1183)."""
    meeting.day = day
    topic = make_topic(db_session, group, "Neue Halle")
    data = {"title": "Neue Halle", "wanted_meeting": str(meeting.id)}

    for path in (f"{BASE}/topics", f"{BASE}/topics/{topic.id}"):
        assert "Bitte prüfe das Jahr." not in writer.post(path, data=data).text

    db_session.expire_all()
    assert set(db_session.scalars(select(CommitteeTopic.wanted_for))) == {day}
    assert len(db_session.scalars(select(CommitteeTopic)).all()) == 2


def test_changing_ticking_off_and_deleting_a_topic(
    writer: TestClient, db_session: Session, group: Group, meeting
) -> None:
    """Change keeps who submitted it, "Erledigt" and reopening move the status, delete removes."""
    topic = make_topic(db_session, group, "Alt", requested_by=Person(name="Anna Beispiel"))
    change = writer.post(
        f"{BASE}/topics/{topic.id}",
        data={"title": "Neu", "description": "Text", "wanted_month": "2027-08"},
    )
    assert change.status_code == 200 and "Thema gespeichert." in change.text
    topic = reload(db_session, topic)
    assert (topic.title, topic.description, topic.wanted_for) == ("Neu", "Text", date(2027, 8, 1))
    assert topic.requested_by_name == "Anna Beispiel"

    writer.post(f"{BASE}/topics/{topic.id}/status", data={"status": "done"})
    assert reload(db_session, topic).status == TopicStatus.DONE
    writer.post(f"{BASE}/topics/{topic.id}/status", data={"status": "requested"})
    assert reload(db_session, topic).status == TopicStatus.REQUESTED
    refused = writer.post(f"{BASE}/topics/{topic.id}/status", data={"status": "deferred"})
    assert "Tagesordnung" in refused.text
    assert writer.post(f"{BASE}/topics/{topic.id}/status", data={"status": "x"}).status_code == 200

    deleted = writer.post(
        f"{BASE}/topics/{topic.id}/delete", data={"return_to": f"{BASE}/topics/{topic.id}"}
    )
    assert "Thema gelöscht." in deleted.text
    assert db_session.get(CommitteeTopic, topic.id) is None


# --- Taking in --------------------------------------------------------------------------------


def test_several_topics_go_onto_the_agenda_in_their_rubrics(
    writer: TestClient, db_session: Session, group: Group, meeting
) -> None:
    """One request takes several topics: an item each, in the section of the rubric."""
    music = create_rubric(db_session, group, "Musik")
    first = make_topic(
        db_session, group, "Marschbücher", rubric_id=music.id, description="40 Stück"
    )
    second = make_topic(db_session, group, "Zeltlager")
    third = make_topic(db_session, group, "Uniformen", rubric_id=music.id)
    db_session.commit()

    answer = writer.post(
        f"{BASE}/topics/take",
        data={
            "meeting": str(meeting.id),
            "topic_ids": [str(first.id), str(second.id), str(third.id)],
        },
    )

    assert answer.status_code == 200 and "3 Themen auf die Tagesordnung gesetzt." in answer.text
    rows = db_session.execute(
        select(CommitteeItem.title, CommitteeSection.name)
        .join(CommitteeSection, CommitteeSection.id == CommitteeItem.section_id)
        .where(CommitteeSection.meeting_id == meeting.id)
        .order_by(CommitteeItem.title)
    ).all()
    assert [tuple(row) for row in rows] == [
        ("Marschbücher", "Musik"),
        ("Uniformen", "Musik"),
        ("Zeltlager", "Sonstiges"),
    ]
    assert reload(db_session, first).status == TopicStatus.SCHEDULED
    # The item points back to the topic
    page = writer.get(f"{BASE}/meetings/{meeting.id}").text
    assert f"{BASE}/topics/{first.id}" in page and "Thema ansehen" in page


def test_taking_in_is_all_or_nothing_and_refuses_what_does_not_fit(
    writer: TestClient, db_session: Session, group: Group, meeting
) -> None:
    """A scheduled topic, no choice or a closed meeting stores nothing and says why."""
    fresh = make_topic(db_session, group, "Frisch")
    taken = make_topic(db_session, group, "Schon dran")
    section = add_section(db_session, group, meeting, name="Vorstand")
    schedule_topic(db_session, group, taken, section)
    db_session.commit()
    path = f"{BASE}/meetings/{meeting.id}/topics"

    both = writer.post(path, data={"topic_ids": [str(fresh.id), str(taken.id)]})
    assert "steht schon auf einer Tagesordnung" in both.text
    assert reload(db_session, fresh).status == TopicStatus.REQUESTED
    assert "kein Thema" in writer.post(path, data={}).text
    assert "mehrfach" in writer.post(path, data={"topic_ids": [str(fresh.id)] * 2}).text
    assert "Dieses Thema gibt es nicht" in writer.post(path, data={"topic_ids": "kaputt"}).text
    assert (
        "Bitte eine Sitzung wählen"
        in writer.post(f"{BASE}/topics/take", data={"topic_ids": str(fresh.id)}).text
    )

    meeting.status = MeetingStatus.FINAL
    db_session.commit()
    closed = writer.post(path, data={"topic_ids": str(fresh.id)})
    assert "abgeschlossen" in closed.text
    assert reload(db_session, fresh).status == TopicStatus.REQUESTED


# --- Suggestions ------------------------------------------------------------------------------


def test_suggestions_on_the_page_of_a_planned_meeting(
    writer: TestClient, db_session: Session, group: Group, meeting
) -> None:
    """Wished, postponed and open topics are suggested with their reason, a later wish is not."""
    make_topic(db_session, group, "Fürs Datum", wanted_for=DAY)
    make_topic(db_session, group, "Im Juni", wanted_for=date(2027, 6, 1))
    make_topic(db_session, group, "Erst im Herbst", wanted_for=date(2027, 10, 1))
    make_topic(db_session, group, "Wartet seit Jahren")
    parked = make_topic(db_session, group, "Zurückgestellt")
    parked.status = TopicStatus.DEFERRED
    db_session.commit()

    page = writer.get(f"{BASE}/meetings/{meeting.id}").text

    assert "Vorschläge aus dem Themenspeicher" in page
    for title in ("Fürs Datum", "Im Juni", "Wartet seit Jahren", "Zurückgestellt"):
        assert title in page
    assert "Erst im Herbst" not in page
    assert "Gewünscht für diesen Zeitraum" in page
    assert page.index("Fürs Datum") < page.index("Im Juni") < page.index("Zurückgestellt")
    assert page.index("Zurückgestellt") < page.index("Wartet seit Jahren")

    form_ids = [
        str(topic.id)
        for topic in db_session.scalars(select(CommitteeTopic))
        if topic.title in ("Fürs Datum", "Zurückgestellt")
    ]
    answer = writer.post(f"{BASE}/meetings/{meeting.id}/topics", data={"topic_ids": form_ids})
    assert "2 Themen auf die Tagesordnung gesetzt." in answer.text
    assert "Fürs Datum" not in answer.text.split('id="vorschlaege"')[-1].split("</section>")[0]


def test_suggestions_are_only_for_planned_meetings(
    writer: TestClient, db_session: Session, group: Group, meeting
) -> None:
    """A running meeting shows no suggestions."""
    make_topic(db_session, group, "Wartet")
    meeting.status = MeetingStatus.RUNNING
    db_session.commit()

    assert (
        "Vorschläge aus dem Themenspeicher" not in writer.get(f"{BASE}/meetings/{meeting.id}").text
    )


# --- Course and minutes -----------------------------------------------------------------------


def test_the_course_of_a_topic_runs_over_the_meetings_newest_first(
    writer: TestClient, db_session: Session, group: Group
) -> None:
    """A topic postponed twice shows both meetings, the newer first, with decisions and tasks."""
    from tutti.modules.ausschuss.decisions import DecisionValues, create_decision
    from tutti.modules.ausschuss.tasks import TaskValues, create_task

    topic = make_topic(db_session, group, "Neue Webseite")
    march = make_committee_meeting(db_session, group, date(2027, 3, 3), title="Sitzung März")
    march_item = schedule_topic(
        db_session, group, topic, add_section(db_session, group, march, name="Vorstand")
    )
    march_item.result = "Angebote einholen"
    close_with(db_session, march, (march_item, True))
    april = make_committee_meeting(db_session, group, date(2027, 4, 7), title="Sitzung April")
    topic = reload(db_session, topic)
    assert topic.status == TopicStatus.DEFERRED
    april_item = schedule_topic(
        db_session, group, topic, add_section(db_session, group, april, name="Vorstand")
    )
    create_decision(
        db_session,
        group,
        april,
        DecisionValues(text="Angebot der Agentur nehmen", item_id=april_item.id),
    )
    create_task(db_session, group, april, TaskValues(title="Vertrag prüfen", item_id=april_item.id))
    db_session.commit()

    page = writer.get(f"{BASE}/topics/{topic.id}").text

    assert page.index("Sitzung vom 07.04.2027") < page.index("Sitzung vom 03.03.2027")
    assert "Angebote einholen" in page
    assert "Angebot der Agentur nehmen" in page and "Vertrag prüfen" in page
    assert f"{BASE}/meetings/{april.id}" in page


def test_the_end_of_the_minutes_lists_postponed_and_wished_topics(
    writer: TestClient, db_session: Session, group: Group, meeting
) -> None:
    """Running minutes read the store as it is, closed ones the snapshot; secrets stay out."""
    make_topic(db_session, group, "Herbstausflug", wanted_for=date(2027, 9, 1))
    make_topic(db_session, group, SECRET, confidential=True)
    parked = make_topic(db_session, group, "Webseite", description="Angebote")
    section = add_section(db_session, group, meeting, name="Vorstand")
    item = schedule_topic(db_session, group, parked, section)
    start_meeting(db_session, meeting)
    db_session.commit()
    path = f"{BASE}/meetings/{meeting.id}/minutes"

    live = writer.get(path).text
    assert "Gewünschte Themen" in live and "Herbstausflug" in live and "September 2027" in live
    assert SECRET not in live
    assert 'id="zurueckgestellt"' not in live

    defer_item(db_session, item)
    submit_for_review(db_session, meeting)
    close_meeting(
        db_session, meeting, make_user(db_session, "Schriftführung"), require_signatures=False
    )
    db_session.commit()
    # A topic wished for after closing is not part of the closed minutes
    make_topic(db_session, group, "Später gewünscht")
    closed = writer.get(path).text
    assert "Zurückgestellt" in closed and "Webseite" in closed and "Herbstausflug" in closed
    assert "Später gewünscht" not in closed
    assert SECRET not in closed


LATER_SECRET = "Nachträglich vertraulich"
LATER_GONE = "Nachträglich gelöscht"
STAYS_PUBLIC = "Bleibt öffentlich"


def close_with_topics(
    db: Session, group: Group, meeting: CommitteeMeeting, *, require_signatures: bool = False
) -> None:
    """Closes a meeting whose minutes end with three wished topics, then changes two of them (#795).

    The snapshot keeps the state at closing: one topic is flagged confidential afterwards, one
    deleted, one stays as it was.

    :param db: Database session, committed at the end.
    :param group: The group.
    :param meeting: The meeting, still planned.
    :param require_signatures: Leave the meeting in ``signing`` instead of ``final``.
    """
    secret = make_topic(db, group, LATER_SECRET)
    gone = make_topic(db, group, LATER_GONE)
    make_topic(db, group, STAYS_PUBLIC)
    start_meeting(db, meeting)
    submit_for_review(db, meeting)
    close_meeting(
        db, meeting, make_user(db, "Schriftführung"), require_signatures=require_signatures
    )
    db.commit()
    secret.confidential = True
    delete_topic(db, gone)
    db.commit()


def test_closed_minutes_page_follows_the_topics_as_they_are_now(
    writer: TestClient, db_session: Session, group: Group, meeting: CommitteeMeeting
) -> None:
    """A topic flagged confidential or deleted after closing is gone from the page (#795)."""
    close_with_topics(db_session, group, meeting)

    page = writer.get(f"{BASE}/meetings/{meeting.id}/minutes").text

    assert STAYS_PUBLIC in page
    assert LATER_SECRET not in page and LATER_GONE not in page


def test_closed_minutes_page_shows_the_later_confidential_topic_with_the_right(
    client: TestClient, settings: Settings, db_session: Session, group: Group, meeting
) -> None:
    """With ``ausschuss.vertraulich`` the topic stays; a deleted one is gone for everybody."""
    close_with_topics(db_session, group, meeting)
    sign_in(client, settings, db_session, group, READ, CONFIDENTIAL)

    page = client.get(f"{BASE}/meetings/{meeting.id}/minutes").text

    assert STAYS_PUBLIC in page and LATER_SECRET in page
    assert LATER_GONE not in page


def test_minutes_pdf_follows_the_topics_as_they_are_now(
    db_session: Session, settings: Settings, group: Group, meeting: CommitteeMeeting
) -> None:
    """The PDF leaves out a topic flagged confidential or deleted since closing (#795)."""
    close_with_topics(db_session, group, meeting)
    plain, _ = with_permissions(db_session, group, "Lena Lesend", READ)
    full, _ = with_permissions(db_session, group, "Vera Vertraut", READ, CONFIDENTIAL)

    shown = collapse(
        text_of(
            minutes_pdf(
                db_session,
                load_group_context(group.slug, plain, db_session),
                meeting,
                confidential=False,
                settings=settings,
            )[0]
        )
    )
    full_text = collapse(
        text_of(
            minutes_pdf(
                db_session,
                load_group_context(group.slug, full, db_session),
                meeting,
                confidential=True,
                settings=settings,
            )[0]
        )
    )

    assert STAYS_PUBLIC in shown
    assert LATER_SECRET not in shown and LATER_GONE not in shown
    assert LATER_SECRET in full_text and LATER_GONE not in full_text


def test_sign_page_data_follows_the_topics_as_they_are_now(
    db_session: Session, group: Group, meeting: CommitteeMeeting
) -> None:
    """The data of the page to sign leaves out topics flagged confidential or deleted since (#795).

    The template of the page does not print the topics at the end; ``signing_page`` hands the
    document on, so it is checked there.
    """
    close_with_topics(db_session, group, meeting, require_signatures=True)
    db_session.refresh(meeting)
    plain, _ = with_permissions(db_session, group, "Lena Lesend", READ)
    full, _ = with_permissions(db_session, group, "Vera Vertraut", READ, CONFIDENTIAL)

    shown = signing_page(db_session, load_group_context(group.slug, plain, db_session), meeting)
    allowed = signing_page(db_session, load_group_context(group.slug, full, db_session), meeting)

    assert meeting.status == MeetingStatus.SIGNING
    assert [each["title"] for each in shown.document["wanted_topics"]] == [STAYS_PUBLIC]
    assert sorted(each["title"] for each in allowed.document["wanted_topics"]) == sorted(
        [STAYS_PUBLIC, LATER_SECRET]
    )
