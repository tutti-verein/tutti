# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the search of the committee (#600): service and ``GET /committee/search``.

A word of a two-year-old minute is found, a typo and a word stem too, filters by year and rubric
narrow it, an excerpt carries marked parts and never HTML. The main point: what is confidential
is not to be guessed through the search: not by the word, not by a typo of it, not through the
decisions, tasks and topics of a confidential item, not through the total or the pages, and not
through the excerpt. Groups, names and dates are invented.
"""

# ruff: noqa: F811
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from tests.factories import make_committee_meeting, make_group, make_rubric, make_user
from tests.test_ausschuss_meetings_api import (  # noqa: F401 - fixtures of the meeting routes
    BASE,
    _limited,
    group,
    idp,
    maintainer,
    reader,
    writer,
)
from tutti.models import (
    CommitteeMeeting,
    CommitteeRubric,
    Group,
    MeetingStatus,
)
from tutti.modules.ausschuss.decisions import DecisionValues, create_decision
from tutti.modules.ausschuss.items import ItemValues, create_item
from tutti.modules.ausschuss.meetings import add_section, close_meeting
from tutti.modules.ausschuss.search import (
    MAX_LIMIT,
    HitKind,
    _bylaw_hits,
    _decision_hits,
    _item_hits,
    _Matcher,
    _task_hits,
    _topic_hits,
    clean_query,
    excerpt_parts,
    search,
    title_parts,
)
from tutti.modules.ausschuss.tasks import TaskValues, create_task
from tutti.modules.ausschuss.topics import TopicValues, create_topic


class World:
    """The objects of the committee the tests look for.

    :param old: The closed meeting of 2024 with a public and a confidential part.
    :param planned: The planned meeting of 2030.
    :param called_off: The meeting that did not take place.
    :param vorstand: Rubric of the sections of the board.
    :param finanzen: Rubric of the finances.
    """

    old: CommitteeMeeting
    planned: CommitteeMeeting
    called_off: CommitteeMeeting
    vorstand: CommitteeRubric
    finanzen: CommitteeRubric


def build_world(db: Session, group: Group) -> World:
    """Builds the minutes: a closed one with a confidential item, a planned and a called-off one.

    The confidential item, its decision and task and a confidential topic all talk about
    "Zeppelin", and the confidential item shares the word "Probenraum" with a public item.

    :param db: Database session, committed at the end.
    :param group: The group with the module on.
    :return: The meetings and rubrics.
    """
    world = World()
    world.vorstand = make_rubric(db, group, "Vorstand", 0)
    world.finanzen = make_rubric(db, group, "Finanzen", 1)
    old = make_committee_meeting(db, group, date(2024, 3, 5), title="Sitzung im März 2024")
    board = add_section(db, group, old, rubric_id=world.vorstand.id)
    money = add_section(db, group, old, rubric_id=world.finanzen.id)
    roof = create_item(
        db,
        group,
        board,
        ItemValues(
            title="Sanierung des Probenraums",
            preparation="Zwei Angebote für das **Dach** liegen vor.",
            result="Der Ausschuss beschließt die Dachsanierung bis zum Herbst.",
        ),
    )
    create_item(
        db,
        group,
        money,
        ItemValues(title="Kassenbericht", preparation="Kontostand der Rücklagen geprüft."),
    )
    secret = create_item(
        db,
        group,
        board,
        ItemValues(
            title="Personalie Dirigent",
            preparation="Der Probenraum bleibt Thema.",
            result="Kündigung wegen Gehaltsstreit mit Herrn Zeppelin.",
            confidential=True,
        ),
    )
    create_decision(
        db, group, old, DecisionValues(text="Die Dachsanierung wird beauftragt.", item_id=roof.id)
    )
    create_decision(
        db,
        group,
        old,
        DecisionValues(
            text="Abfindung für Zeppelin beschlossen.",
            item_id=secret.id,
            condition="Nur gegen Verschwiegenheit.",
        ),
    )
    create_task(db, group, old, TaskValues(title="Angebote für das Dach einholen", item_id=roof.id))
    create_task(
        db,
        group,
        old,
        TaskValues(title="Zeppelinvertrag prüfen", note="Mit der Anwältin", item_id=secret.id),
    )
    create_topic(db, group, TopicValues(title="Zeppelin Nachfolge", confidential=True))
    create_topic(db, group, TopicValues(title="Jugendkonzert im Herbst"))
    db.flush()
    old.status = MeetingStatus.REVIEW
    db.flush()
    close_meeting(db, old, make_user(db), require_signatures=False)
    world.old = old

    planned = make_committee_meeting(db, group, date(2030, 2, 10), title="Sitzung im Februar 2030")
    section = add_section(db, group, planned, rubric_id=world.vorstand.id)
    create_item(
        db,
        group,
        section,
        ItemValues(title="Dachfest planen", preparation="Das Dach der Probenhalle feiern."),
    )
    world.planned = planned

    called_off = make_committee_meeting(db, group, date(2025, 6, 1), title="Abgesagt")
    gone = add_section(db, group, called_off, name="Vorstand")
    create_item(db, group, gone, ItemValues(title="Dachboden entrümpeln"))
    called_off.status = MeetingStatus.CANCELLED
    db.commit()
    world.called_off = called_off
    return world


@pytest.fixture
def world(db_session: Session, group: Group) -> World:
    """Builds the minutes of the group ``beispiel``.

    :param db_session: Database session of the test.
    :param group: The group with the module on.
    :return: The meetings and rubrics.
    """
    return build_world(db_session, group)


def titles(page) -> set[str]:  # noqa: ANN001
    """Collects the titles of the hits of a page.

    :param page: A ``SearchPage``.
    :return: The titles.
    """
    return {hit.title for hit in page.hits}


def test_a_word_of_an_old_closed_minute_is_found_with_year_and_link(
    db_session: Session, group: Group, world: World
) -> None:
    """The closed minutes of 2024 are searched in the tables; the hit leads to the minutes."""
    page = search(db_session, group, False, "Dachsanierung")

    found = {hit.kind: hit for hit in page.hits}
    assert set(found) == {HitKind.ITEM, HitKind.DECISION}
    item = found[HitKind.ITEM]
    assert (item.title, item.year, item.meeting_day) == (
        "Sanierung des Probenraums",
        2024,
        date(2024, 3, 5),
    )
    assert item.rubric_name == "Vorstand"
    assert item.path == f"/committee/meetings/{world.old.id}/minutes#item-{item.item_id}"
    decision = found[HitKind.DECISION]
    assert decision.item_id == item.item_id
    assert page.total == 2


def test_word_stems_and_typos_find_the_word(
    db_session: Session, group: Group, world: World
) -> None:
    """A plural finds the singular (German stems) and a typo still finds the word (trigrams)."""
    plural = search(db_session, group, False, "Probenräume")
    typo = search(db_session, group, False, "Dachsanirung")

    assert "Sanierung des Probenraums" in titles(plural)
    assert "Sanierung des Probenraums" in titles(typo)
    assert search(db_session, group, False, "Raumschiff").total == 0


def test_search_syntax_and_odd_input_do_not_break(
    db_session: Session, group: Group, world: World
) -> None:
    """Phrases, ``or`` and minus work; quotes, percent signs and blanks are harmless."""
    assert titles(search(db_session, group, False, "Dach -Dachfest")) >= {
        "Sanierung des Probenraums"
    }
    assert "Dachfest planen" not in titles(search(db_session, group, False, "Dach -Dachfest"))
    assert search(db_session, group, False, "Kassenbericht or Jugendkonzert").total == 2
    for odd in ('"', "'", "%", "\\", "_", "((", "a", "   ", "x", "!!!"):
        search(db_session, group, False, odd)
    assert search(db_session, group, False, None).hits == ()
    assert search(db_session, group, False, "   ").total == 0
    assert len(clean_query("a" * 500)) == 200


def test_filters_by_year_and_rubric(db_session: Session, group: Group, world: World) -> None:
    """The year of the meeting and the rubric of the section narrow the hits."""
    anything = search(db_session, group, False, "Dach")
    in_2024 = search(db_session, group, False, "Dach", year=2024)
    in_2030 = search(db_session, group, False, "Dach", year=2030)
    money = search(db_session, group, False, "Dach", rubric_id=world.finanzen.id)
    board = search(db_session, group, False, "Dach", rubric_id=world.vorstand.id)

    assert anything.total == in_2024.total + in_2030.total
    assert titles(in_2030) == {"Dachfest planen"}
    assert "Dachfest planen" not in titles(in_2024)
    assert money.total == 0
    assert board.total == anything.total
    assert search(db_session, group, False, "Dach", year=1999).total == 0


def test_meetings_called_off_are_not_searched(
    db_session: Session, group: Group, world: World
) -> None:
    """What was written for a meeting that did not take place is not a hit."""
    assert "Dachboden entrümpeln" not in titles(search(db_session, group, True, "Dachboden"))


def test_pages_cover_the_hits_without_overlap(
    db_session: Session, group: Group, world: World
) -> None:
    """Pages follow each other in the same order and the total is the same on each."""
    everything = search(db_session, group, False, "Dach", limit=50)
    first = search(db_session, group, False, "Dach", limit=2, offset=0)
    second = search(db_session, group, False, "Dach", limit=2, offset=2)

    assert first.total == second.total == everything.total
    assert [hit.id for hit in (*first.hits, *second.hits)] == [
        hit.id for hit in everything.hits[:4]
    ]
    assert search(db_session, group, False, "Dach", limit=999).limit == MAX_LIMIT
    assert search(db_session, group, False, "Dach", offset=500).hits == ()


def test_excerpt_marks_the_word_and_carries_no_html(
    db_session: Session, group: Group, world: World
) -> None:
    """Parts are plain text with ``marked`` on the found words; markdown signs are gone."""
    page = search(db_session, group, False, "Dach", limit=50)

    item = next(hit for hit in page.hits if hit.title == "Sanierung des Probenraums")
    assert any(part.marked and part.text.lower().startswith("dach") for part in item.excerpt)
    joined = "".join(part.text for part in item.excerpt)
    assert "**" not in joined
    assert "" not in joined and "" not in joined


def test_markup_in_a_text_stays_text(db_session: Session, group: Group, world: World) -> None:
    """HTML in a minute is returned as it is, as text of a part, and never as markup of ours."""
    section = add_section(db_session, group, world.planned, name="Sonstiges")
    create_item(
        db_session,
        group,
        section,
        ItemValues(title="Hinweis", result='<script>alert("x")</script> Dachrinne   <b>fett</b>'),
    )
    db_session.commit()

    page = search(db_session, group, False, "Dachrinne")

    parts = page.hits[0].excerpt
    joined = "".join(part.text for part in parts)
    assert "alert" not in "".join(part.text for part in parts if part.marked)
    assert "" not in joined and "" not in joined
    assert [part.text for part in parts if part.marked] == ["Dachrinne"]
    assert all("<mark>" not in part.text for part in parts)


def test_markdown_syntax_goes_but_the_words_stay() -> None:
    """Lists, links and emphasis lose their syntax; ">", "_" and "|" inside a sentence stay."""
    start, stop = "\ue000", "\ue001"
    text_in = (
        f"- Punkt {start}Dach{stop} und mehr\n- zweiter Punkt\n1. Nummer\n"
        "Beitrag > 50 € bei a_b | c, siehe [die Seite](https://example.org/x) "
        "mit **fett**, _kursiv_ und `code`\n> Zitat"
    )

    parts = excerpt_parts(text_in)

    joined = "".join(part.text for part in parts)
    assert joined == (
        "Punkt Dach und mehr · zweiter Punkt · Nummer Beitrag > 50 € bei a_b | c, "
        "siehe die Seite mit fett, kursiv und code · Zitat"
    )
    assert [part.text for part in parts if part.marked] == ["Dach"]


def test_the_title_marks_the_found_word(db_session: Session, group: Group, world: World) -> None:
    """A word in the title is marked in ``title_parts``, the title stays whole."""
    page = search(db_session, group, False, "Probenraum")

    hit = next(hit for hit in page.hits if hit.title == "Sanierung des Probenraums")
    assert "".join(part.text for part in hit.title_parts) == hit.title
    assert [part.text for part in hit.title_parts if part.marked] == ["Probenraums"]
    assert title_parts(None, "Titel") == (excerpt_parts("Titel")[0].__class__("Titel", False),)


def test_excerpt_parts_cut_at_the_marks() -> None:
    """The headline of PostgreSQL is cut into parts; empty and unmarked text work."""
    parts = excerpt_parts("Das Dach ist **neu** … Dach")

    assert [(part.text, part.marked) for part in parts] == [
        ("Das ", False),
        ("Dach", True),
        (" ist neu … ", False),
        ("Dach", True),
    ]
    assert excerpt_parts(None) == ()
    assert excerpt_parts("") == ()
    assert [part.text for part in excerpt_parts("  nichts markiert  ")] == ["nichts markiert"]


@pytest.mark.parametrize(
    "word",
    [
        "Zeppelin",
        "Zepelin",
        "Zeppelins",
        "Gehaltsstreit",
        "Verschwiegenheit",
        "Anwältin",
        "Kündigung",
    ],
)
def test_confidential_words_cannot_be_guessed(
    db_session: Session, group: Group, world: World, word: str
) -> None:
    """No hit, no total and no excerpt for a reader without the right, also not by a typo.

    The words come from the confidential item, its decision (text and condition), its task (title
    and note) and the confidential topic.
    """
    without = search(db_session, group, False, word)
    with_right = search(db_session, group, True, word)

    assert (without.total, without.hits) == (0, ())
    assert with_right.total >= 1


def test_the_right_shows_item_decision_task_and_topic(
    db_session: Session, group: Group, world: World
) -> None:
    """With the right all four kinds are found."""
    page = search(db_session, group, True, "Zeppelin")

    assert {hit.kind for hit in page.hits} == {
        HitKind.ITEM,
        HitKind.DECISION,
        HitKind.TASK,
        HitKind.TOPIC,
    }
    assert page.total == 4


def test_a_shared_word_gives_the_same_total_as_without_the_confidential_item(
    db_session: Session, group: Group, world: World
) -> None:
    """The total, the pages and the excerpts of a word both texts have do not betray the other."""
    public = search(db_session, group, False, "Probenraum", limit=50)
    everything = search(db_session, group, True, "Probenraum", limit=50)

    assert titles(public) == {"Sanierung des Probenraums"}
    assert public.total == len(public.hits) == 1
    assert everything.total == 2
    paged = search(db_session, group, False, "Probenraum", limit=1, offset=1)
    assert (paged.total, paged.hits) == (1, ())
    for hit in public.hits:
        text_found = " ".join(part.text for part in hit.excerpt)
        assert "Zeppelin" not in text_found and "bleibt Thema" not in text_found


def test_the_filters_do_not_leak_either(db_session: Session, group: Group, world: World) -> None:
    """A year or rubric that only holds confidential hits answers like an empty one."""
    for year in (2024, None):
        for rubric in (world.vorstand.id, None):
            page = search(db_session, group, False, "Zeppelin", year=year, rubric_id=rubric)
            assert (page.total, page.hits) == (0, ())


def test_a_confidential_item_made_public_is_found_and_the_other_way_round(
    db_session: Session, group: Group, world: World
) -> None:
    """The flag decides at the moment of the search, with its decisions and tasks."""
    from tutti.models import CommitteeItem

    secret = db_session.scalar(select(CommitteeItem).where(CommitteeItem.confidential.is_(True)))
    secret.confidential = False
    db_session.commit()

    assert {hit.kind for hit in search(db_session, group, False, "Zeppelin").hits} == {
        HitKind.ITEM,
        HitKind.DECISION,
        HitKind.TASK,
    }


def test_other_groups_are_not_searched(db_session: Session, group: Group, world: World) -> None:
    """The same word in another group is not a hit and not counted."""
    other = make_group(db_session, "nachbar")
    other.enabled_modules = [*other.enabled_modules, "ausschuss"]
    db_session.commit()
    meeting = make_committee_meeting(db_session, other, date(2024, 3, 5))
    section = add_section(db_session, other, meeting, name="Vorstand")
    create_item(db_session, other, section, ItemValues(title="Dachsanierung drüben"))
    db_session.commit()

    assert "Dachsanierung drüben" not in titles(search(db_session, group, True, "Dachsanierung"))
    assert titles(search(db_session, other, True, "Dachsanierung")) == {"Dachsanierung drüben"}


def test_the_search_uses_the_indexes(db_session: Session, group: Group, world: World) -> None:
    """Every part of the real query (all four tables) runs on one of its GIN indexes."""
    # The test tables are tiny, so the planner would scan the btree of the group instead of the
    # GIN index. Inside the test transaction (rolled back) the other indexes and unique
    # constraints are dropped, so the plan shows which GIN index the query can use.
    tables = ("committee_items", "committee_decisions", "committee_tasks", "committee_topics")
    for table, constraint in db_session.execute(
        text(
            "SELECT conrelid::regclass::text, conname FROM pg_constraint "
            "WHERE contype = 'u' AND conrelid::regclass::text = ANY(:tables)"
        ),
        {"tables": list(tables)},
    ).all():
        db_session.execute(text(f'ALTER TABLE {table} DROP CONSTRAINT "{constraint}" CASCADE'))
    for name in db_session.scalars(
        text(
            "SELECT indexname FROM pg_indexes WHERE tablename = ANY(:tables) "
            "AND indexname NOT LIKE '%search%' AND indexname NOT IN "
            "(SELECT c.relname FROM pg_constraint k JOIN pg_class c ON c.oid = k.conindid)"
        ),
        {"tables": list(tables)},
    ).all():
        db_session.execute(text(f'DROP INDEX "{name}"'))
    db_session.execute(text("SET LOCAL enable_seqscan = off"))
    db_session.execute(text("SET LOCAL enable_indexscan = off"))
    matcher = _Matcher("dach")
    parts = {
        "committee_items": _item_hits(group, True, matcher, None, None),
        "committee_decisions": _decision_hits(group, True, matcher, None, None),
        "committee_tasks": _task_hits(group, True, matcher, None, None),
        "committee_topics": _topic_hits(group, True, matcher, None, None),
    }

    for table, statement in parts.items():
        compiled = statement.compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
        sql = str(compiled).replace("%%", "%")
        plan = "\n".join(db_session.scalars(text(f"EXPLAIN {sql}")))
        assert f"ix_{table}_search_vector" in plan or f"ix_{table}_search_trigrams" in plan, table


def test_the_search_uses_indexes_that_lead_with_the_group(
    db_session: Session, group: Group, world: World
) -> None:
    """The plan of the real queries (also regulations) names a search index with ``group_id``."""
    tables = (
        "committee_items",
        "committee_decisions",
        "committee_tasks",
        "committee_topics",
        "committee_bylaw_paragraphs",
    )
    # Inside the test transaction (rolled back) everything but the search indexes goes, so the
    # planner has no other choice on these tiny tables
    for table, constraint in db_session.execute(
        text(
            "SELECT conrelid::regclass::text, conname FROM pg_constraint "
            "WHERE contype = 'u' AND conrelid::regclass::text = ANY(:tables)"
        ),
        {"tables": list(tables)},
    ).all():
        db_session.execute(text(f'ALTER TABLE {table} DROP CONSTRAINT "{constraint}" CASCADE'))
    for name in db_session.scalars(
        text(
            "SELECT indexname FROM pg_indexes WHERE tablename = ANY(:tables) "
            "AND indexname NOT LIKE '%search%' AND indexname NOT IN "
            "(SELECT c.relname FROM pg_constraint k JOIN pg_class c ON c.oid = k.conindid)"
        ),
        {"tables": list(tables)},
    ).all():
        db_session.execute(text(f'DROP INDEX "{name}"'))
    db_session.execute(text("SET LOCAL enable_seqscan = off"))
    db_session.execute(text("SET LOCAL enable_indexscan = off"))
    matcher = _Matcher("dach")
    parts = {
        "committee_items": _item_hits(group, True, matcher, None, None),
        "committee_decisions": _decision_hits(group, True, matcher, None, None),
        "committee_tasks": _task_hits(group, True, matcher, None, None),
        "committee_topics": _topic_hits(group, True, matcher, None, None),
        "committee_bylaw_paragraphs": _bylaw_hits(group, matcher, None, None),
    }

    for table, statement in parts.items():
        compiled = statement.compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
        sql = str(compiled).replace("%%", "%")
        plan = "\n".join(db_session.scalars(text(f"EXPLAIN {sql}")))
        candidates = (f"ix_{table}_search_vector", f"ix_{table}_search_trigrams")
        used = [name for name in candidates if name in plan]
        assert used, table
        for name in used:
            definition = db_session.scalar(
                text("SELECT indexdef FROM pg_indexes WHERE indexname = :name"), {"name": name}
            )
            assert "USING gin (group_id, " in definition, name


# --- The route ------------------------------------------------------------------------------


def test_the_route_answers_with_hits_year_and_parts(
    client: TestClient, group: Group, world: World, reader: dict[str, str]
) -> None:
    """The answer carries total, paging and per hit the parts of the excerpt."""
    response = client.get(f"{BASE}/search", params={"q": "Dachsanierung"}, headers=reader)

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["query"], body["total"], body["limit"], body["offset"]) == (
        "Dachsanierung",
        2,
        20,
        0,
    )
    item = next(hit for hit in body["hits"] if hit["kind"] == "item")
    assert (item["year"], item["rubric_name"], item["meeting_status"]) == (
        2024,
        "Vorstand",
        "final",
    )
    assert item["path"].endswith(f"/minutes#item-{item['item_id']}")
    assert any(part["marked"] for part in item["excerpt"])
    assert set(item["excerpt"][0]) == {"text", "marked"}
    assert "".join(part["text"] for part in item["title_parts"]) == item["title"]


def test_the_route_refuses_a_text_of_blanks(
    client: TestClient, group: Group, world: World, reader: dict[str, str]
) -> None:
    """Blanks around ``q`` are stripped before the check, so only blanks are empty (422)."""
    assert client.get(f"{BASE}/search", params={"q": "   "}, headers=reader).status_code == 422
    padded = client.get(f"{BASE}/search", params={"q": "  Dachsanierung  "}, headers=reader)
    assert padded.status_code == 200
    assert padded.json()["query"] == "Dachsanierung"


def test_the_route_filters_and_pages(
    client: TestClient, group: Group, world: World, reader: dict[str, str]
) -> None:
    """Year, rubric and paging are query parameters; a bad value is 422."""
    in_2030 = client.get(f"{BASE}/search?q=Dach&year=2030", headers=reader).json()
    page = client.get(f"{BASE}/search?q=Dach&limit=1&offset=1", headers=reader).json()
    by_rubric = client.get(
        f"{BASE}/search", params={"q": "Dach", "rubric_id": str(world.finanzen.id)}, headers=reader
    ).json()

    assert [hit["title"] for hit in in_2030["hits"]] == ["Dachfest planen"]
    assert (page["limit"], page["offset"], len(page["hits"])) == (1, 1, 1)
    assert page["total"] > 1
    assert by_rubric["total"] == 0
    for query in (
        "",
        "?q=",
        "?q=x&limit=0",
        f"?q=x&limit={MAX_LIMIT + 1}",
        "?q=x&offset=-1",
        "?q=x&year=abc",
        "?q=x&rubric_id=nope",
    ):
        assert client.get(f"{BASE}/search{query}", headers=reader).status_code == 422


def test_the_route_hides_confidential_hits_without_the_right(
    client: TestClient,
    group: Group,
    world: World,
    reader: dict[str, str],
    writer: dict[str, str],
    maintainer: dict[str, str],
) -> None:
    """Readers and writers get nothing of it, the committee role does."""
    for headers in (reader, writer):
        body = client.get(f"{BASE}/search?q=Zeppelin", headers=headers).json()
        assert (body["total"], body["hits"]) == (0, [])
        typo = client.get(f"{BASE}/search?q=Zepelin", headers=headers).json()
        assert (typo["total"], typo["hits"]) == (0, [])
    shared = client.get(f"{BASE}/search?q=Probenraum", headers=reader).json()
    assert shared["total"] == 1
    assert "Zeppelin" not in str(shared) and "Personalie" not in str(shared)
    allowed = client.get(f"{BASE}/search?q=Zeppelin", headers=maintainer).json()
    assert allowed["total"] == 4


def test_the_route_needs_the_read_right_and_the_module(
    client: TestClient, db_session: Session, group: Group, world: World, idp, reader: dict[str, str]
) -> None:
    """403 without the read right, 404 for an outsider and for a group with the module off."""
    own, _membership = _limited(db_session, group, idp, "sub-own", "ausschuss.eigene")
    outsider = make_group(db_session, "fremd")
    outsider.enabled_modules = [*outsider.enabled_modules, "ausschuss"]
    db_session.commit()

    assert client.get(f"{BASE}/search?q=Dach", headers=own).status_code == 403
    assert client.get("/api/v1/g/fremd/committee/search?q=Dach", headers=reader).status_code == 404
    group.enabled_modules = [key for key in group.enabled_modules if key != "ausschuss"]
    db_session.commit()
    assert client.get(f"{BASE}/search?q=Dach", headers=reader).status_code == 404
    assert client.get(f"{BASE}/search?q=Dach").status_code == 401
