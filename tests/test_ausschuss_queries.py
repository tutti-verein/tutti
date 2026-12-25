# SPDX-License-Identifier: AGPL-3.0-or-later
"""The lists of the committee send as many queries for many meetings as for few (#1090).

Counted are the SELECT statements, no times are measured. The stored minutes
(``CommitteeMeeting.snapshot``) can be large: the lists must not read them, and the places that
need them for many meetings read them with the meetings and not one by one. Groups, names and
dates are invented.
"""

# ruff: noqa: F811
import uuid
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import (
    make_committee_item,
    make_committee_meeting,
    make_committee_section,
)
from tests.helpers import count_queries, log_in
from tests.test_ausschuss_meeting_pages import sign_in, with_permissions
from tests.test_ausschuss_meetings_api import (  # noqa: F401 - fixtures of the meeting routes
    BASE,
    group,
    idp,
    maintainer,
    reader,
)
from tutti.access import load_group_context
from tutti.config import Settings
from tutti.models import (
    CommitteeDecision,
    CommitteeItem,
    CommitteeMeeting,
    CommitteeTopic,
    Group,
    MeetingStatus,
    User,
)
from tutti.modules.ausschuss import work_views
from tutti.modules.ausschuss.access import CONFIDENTIAL, READ
from tutti.modules.ausschuss.confidentiality import open_closed_items
from tutti.modules.ausschuss.decisions import (
    DecisionValues,
    create_decision,
    list_decisions,
    set_replaced,
)
from tutti.modules.ausschuss.meetings import close_meeting
from tutti.modules.ausschuss.table_export import committee_tables
from tutti.modules.ausschuss.tasks import TaskValues, create_task
from tutti.modules.ausschuss.transfer import export_group

SLUG = "beispiel"
FIRST_DAY = date(2026, 1, 14)


def _closed_meetings(
    db: Session, first: int, count: int, topic_id: uuid.UUID | None = None
) -> None:
    """Makes closed minutes, each with an item, a decision and an open task without a due day.

    :param db: Database session, committed at the end.
    :param first: Number of the first meeting, they are 14 days apart.
    :param count: How many.
    :param topic_id: Topic all their items deal with, or none.
    """
    # Read again: the helper below forgets everything loaded
    group = db.scalars(select(Group).where(Group.slug == SLUG)).one()
    user = db.scalars(select(User)).first()
    for number in range(first, first + count):
        meeting = make_committee_meeting(
            db, group, FIRST_DAY + timedelta(days=14 * number), title=f"Sitzung {number}"
        )
        section = make_committee_section(db, group, meeting)
        item = make_committee_item(db, group, section, f"Punkt {number}")
        item.topic_id = topic_id
        create_decision(
            db, group, meeting, DecisionValues(text=f"Beschluss {number}", item_id=item.id)
        )
        create_task(db, group, meeting, TaskValues(title=f"Aufgabe {number}", item_id=item.id))
        meeting.status = MeetingStatus.REVIEW
        db.flush()
        close_meeting(db, meeting, user, require_signatures=False)
    db.commit()


def _minutes_reads(statements: list[str]) -> int:
    """Counts the statements that load stored minutes; one that only searches in them does not.

    :param statements: SELECT statements.
    :return: How many have the column among what they select.
    """
    return sum("committee_meetings.snapshot" in each.split("FROM")[0] for each in statements)


def _statements(db: Session, run: Callable[[], Any]) -> list[str]:
    """Runs something like a request of its own does, with nothing loaded yet.

    :param db: Database session of the test, which the app shares.
    :param run: What to run.
    :return: The SELECT statements it sent.
    """
    db.expunge_all()
    with count_queries(db.get_bind()) as seen:
        run()
    return list(seen)


def _few_and_many(db: Session, run: Callable[[], Any]) -> tuple[list[str], list[str]]:
    """Runs something for two closed meetings and again for eight.

    :param db: Database session of the test.
    :param run: What to run.
    :return: The statements for few and for many meetings.
    """
    _closed_meetings(db, 0, 2)
    # The first request of a process asks for what the app then keeps
    _statements(db, run)
    few = _statements(db, run)
    _closed_meetings(db, 2, 6)
    return few, _statements(db, run)


def _get(client: TestClient, headers: dict[str, str], path: str) -> Callable[[], Any]:
    """Builds the request of a list.

    :param client: Test client.
    :param headers: Token header.
    :param path: Path below the committee.
    :return: The request; it fails for another answer than 200.
    """

    def run() -> Any:
        """Asks for the list.

        :return: The answer.
        """
        response = client.get(f"{BASE}{path}", headers=headers)
        assert response.status_code == 200, response.text
        return response.json()

    return run


@pytest.mark.parametrize("path", ["/tasks", "/decisions", "/meetings"])
def test_a_list_neither_asks_per_meeting_nor_reads_the_stored_minutes(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str], path: str
) -> None:
    """Tasks (each with a day to suggest), decisions and meetings of two and of eight meetings."""
    few, many = _few_and_many(db_session, _get(client, maintainer, path))

    assert len(many) == len(few)
    assert _minutes_reads(many) == 0


def _replaced(
    db: Session, first: int, count: int, *, hidden: str = ""
) -> list[tuple[CommitteeDecision, CommitteeDecision]]:
    """Makes decisions of 2026 that decisions of 2027 replace, each at an item of its own.

    :param db: Database session, committed at the end.
    :param first: Number of the first pair.
    :param count: How many pairs.
    :param hidden: ``old`` or ``new`` when that side is of confidential items.
    :return: The replaced and the replacing decision of each pair.
    """
    group = db.scalars(select(Group).where(Group.slug == SLUG)).one()
    sides: dict[str, list[CommitteeDecision]] = {"old": [], "new": []}
    for side, year in (("old", 2026), ("new", 2027)):
        meeting = make_committee_meeting(db, group, date(year, 1, 1) + timedelta(days=first))
        section = make_committee_section(db, group, meeting)
        for number in range(first, first + count):
            item = make_committee_item(
                db, group, section, f"Punkt {number}", confidential=side == hidden
            )
            text = f"{'Verdeckt' if side == hidden else 'Offen'} {side} {number}"
            values = DecisionValues(text=text, item_id=item.id)
            sides[side].append(create_decision(db, group, meeting, values))
    pairs = list(zip(sides["old"], sides["new"], strict=True))
    for old, new in pairs:
        set_replaced(db, new, [old], can_confidential=True)
    db.commit()
    return pairs


@pytest.mark.parametrize(
    "path",
    [
        f"{BASE}/decisions?numbered=false",
        f"{BASE}/decisions.csv?numbered=false",
        f"/g/{SLUG}/committee/decisions?open=1",
        f"/g/{SLUG}/committee/decisions.csv?open=1",
    ],
)
def test_the_decision_book_does_not_ask_per_replaced_decision(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    reader: dict[str, str],
    path: str,
) -> None:
    """Two and ten replaced decisions cost the same, with both sides in the list or only one."""
    sign_in(client, settings, db_session, group, READ)

    def ask(year: str) -> None:
        """Asks for the book.

        :param year: Query of the year, empty for every year.
        """
        response = client.get(path + year, headers=reader if path.startswith("/api") else {})
        assert response.status_code == 200, response.text

    def counts() -> list[int]:
        """Counts the statements for all years, for the replaced and for the replacing ones.

        :return: The three numbers.
        """
        years = ("", "&year=2026", "&year=2027")
        return [len(_statements(db_session, lambda y=year: ask(y))) for year in years]

    _replaced(db_session, 0, 2)
    # The first request of a process asks for what the app then keeps
    counts()
    few = counts()
    _replaced(db_session, 2, 8)

    assert counts() == few


@pytest.mark.parametrize("hidden", ["old", "new"])
def test_the_decision_book_names_no_linked_decision_the_reader_may_not_see(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    reader: dict[str, str],
    maintainer: dict[str, str],
    hidden: str,
) -> None:
    """A confidential decision is missing as a link too, on either side; with the right it shows."""
    [(old, new)] = _replaced(db_session, 0, 1, hidden=hidden)
    [(open_old, open_new)] = _replaced(db_session, 1, 1)
    secret, shown = (old, new) if hidden == "old" else (new, old)
    ids = [str(each.id) for each in (secret, shown, open_old, open_new)]

    def links(headers: dict[str, str]) -> dict[str, list[str]]:
        """Reads the links of each decision from the API.

        :param headers: Token header.
        :return: Ids of the linked decisions by id of the listed one.
        """
        found = _get(client, headers, "/decisions")()["items"]
        return {
            each["id"]: [
                link["id"] for link in (each["replaced_by"], *each["replaces"]) if link is not None
            ]
            for each in found
        }

    def web(*keys: str) -> list[str]:
        """Reads the page and the CSV of the web.

        :param keys: Permissions of the reader.
        :return: Both texts.
        """
        user, _membership = with_permissions(db_session, group, f"Person {len(keys)}", *keys)
        log_in(client, user, settings)
        page = f"/g/{SLUG}/committee/decisions"
        return [client.get(f"{page}{end}?open=1").text for end in ("", ".csv")]

    both_open = {ids[2]: [ids[3]], ids[3]: [ids[2]]}
    assert links(reader) == {ids[1]: [], **both_open}
    assert links(maintainer) == {ids[0]: [ids[1]], ids[1]: [ids[0]], **both_open}
    # The CSV says in its last column that something replaces a decision, by number or in words
    unnamed = "(noch ohne Nummer)"
    page, csv = web(READ)
    assert "Verdeckt" not in page and "Offen" in page
    assert "Verdeckt" not in csv and csv.count(unnamed) == 1
    page, csv = web(READ, CONFIDENTIAL)
    assert "Verdeckt" in page and csv.count(unnamed) == 2


def test_the_suggested_day_is_the_next_meeting_of_each_task(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Tasks of several meetings in one answer get the day after their own meeting each.

    A cancelled meeting and taken-over minutes are no next meeting.
    """
    _closed_meetings(db_session, 0, 3)
    skipped = [
        make_committee_meeting(db_session, group, FIRST_DAY + timedelta(days=days))
        for days in (1, 2)
    ]
    skipped[0].status = MeetingStatus.CANCELLED
    skipped[1].imported = True
    db_session.commit()

    tasks = _get(client, maintainer, "/tasks")()["items"]

    assert {task["title"]: task["suggested_due"] for task in tasks} == {
        "Aufgabe 0": "2026-01-28",
        "Aufgabe 1": "2026-02-11",
        "Aufgabe 2": None,
    }


def test_the_sync_and_the_exports_read_the_stored_minutes_with_the_meetings(
    client: TestClient, db_session: Session, group: Group, reader: dict[str, str]
) -> None:
    """They need the minutes of every meeting and still do not ask per meeting for them."""
    group_id = group.id

    def of_minutes(run: Callable[[], Any]) -> int:
        """Counts the statements that read stored minutes of meetings.

        :param run: What to run.
        :return: Their number.
        """
        return _minutes_reads(_statements(db_session, run))

    def counts() -> list[int]:
        """Counts for the sync, the account export and the table export.

        :return: The three numbers.
        """
        return [
            of_minutes(_get(client, reader, "/sync")),
            of_minutes(lambda: export_group(db_session, db_session.get(Group, group_id))),
            of_minutes(lambda: committee_tables(db_session, db_session.get(Group, group_id))),
        ]

    _closed_meetings(db_session, 0, 2)
    few = counts()
    _closed_meetings(db_session, 2, 6)

    assert counts() == few
    assert max(few) <= 2


def test_opening_a_topic_reads_the_stored_minutes_with_its_items(
    db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """A topic of many closed meetings needs as many queries as one of few."""
    topic = CommitteeTopic(group_id=group.id, title="Vereinsheim")
    db_session.add(topic)
    db_session.commit()
    topic_id = topic.id
    _closed_meetings(db_session, 0, 6, topic_id)
    for item in _topic_items(db_session, topic_id):
        item.confidential = True
    db_session.commit()

    seen = _statements(db_session, lambda: open_closed_items(db_session, topic_id))

    assert _minutes_reads(seen) == 1
    assert [item.confidential for item in _topic_items(db_session, topic_id)] == [False] * 6


def _topic_items(db: Session, topic_id: uuid.UUID) -> list[CommitteeItem]:
    """Reads the items of a topic.

    :param db: Database session.
    :param topic_id: The topic.
    :return: The items.
    """
    return list(db.scalars(select(CommitteeItem).where(CommitteeItem.topic_id == topic_id)))


def test_the_decisions_to_replace_are_cut_by_the_database(
    db_session: Session,
    group: Group,
    maintainer: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The dialog offers the newest ones and does not load the whole decision book for them."""
    _closed_meetings(db_session, 0, 5)
    monkeypatch.setattr(work_views, "MAX_CANDIDATES", 2)
    found: list[Any] = []

    def run() -> None:
        """Lists the decisions like the dialog does."""
        user = db_session.scalars(select(User)).first()
        context = load_group_context(SLUG, user, db_session)
        found.extend(work_views.earlier_decisions(db_session, context))

    statements = _statements(db_session, run)

    assert [each.label for each in found] == ["2026-005: Beschluss 4", "2026-004: Beschluss 3"]
    book = [each for each in statements if "committee_decisions.text" in each]
    assert len(book) == 1 and "LIMIT" in book[0]


def test_the_limit_counts_only_what_the_reader_may_see(db_session: Session, group: Group) -> None:
    """A confidential decision neither shows nor takes a place among the first ones."""
    meeting = make_committee_meeting(db_session, group, FIRST_DAY)
    section = make_committee_section(db_session, group, meeting)
    for number, hidden in enumerate((False, False, True)):
        item = make_committee_item(
            db_session, group, section, f"Punkt {number}", confidential=hidden
        )
        values = DecisionValues(text=f"Beschluss {number}", item_id=item.id)
        create_decision(db_session, group, meeting, values)
    db_session.commit()

    assert len(list_decisions(db_session, group, True, limit=2)) == 2
    seen = list_decisions(db_session, group, False, limit=2)
    assert {row.decision.text for row in seen} == {"Beschluss 0", "Beschluss 1"}


def test_the_minutes_of_one_meeting_still_show_the_stored_state(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """The page data of closed minutes come from the snapshot, whatever changed since."""
    _closed_meetings(db_session, 0, 1)
    meeting = db_session.scalars(select(CommitteeMeeting)).one()
    db_session.expunge_all()

    body = _get(client, maintainer, f"/meetings/{meeting.id}/minutes")()

    assert body["meeting"]["snapshot_sha256"]
    assert [each["text"] for each in body["decisions"]] == ["Beschluss 0"]
