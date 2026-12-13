# SPDX-License-Identifier: AGPL-3.0-or-later
# ruff: noqa: F811
"""Tests for the search in the regulations of the club (#752, part 4, #600).

Only the paragraphs of the version in force are found, not drafts and not superseded versions;
a hit leads to ``#pN_M`` of the regulation; the text is searched only for a reader of the
regulations; the year filter means the year the version came in force and a rubric filter leaves
regulations out. Groups, names and texts are invented.
"""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.factories import make_group
from tests.test_ausschuss_bylaws_read import SECRET, Statute, group, statute  # noqa: F401
from tests.test_ausschuss_minutes_pages import writer  # noqa: F401 - fixture
from tutti.models import BylawKind, Group
from tutti.modules.ausschuss import bylaws
from tutti.modules.ausschuss.bylaws import ParagraphInput, SectionInput
from tutti.modules.ausschuss.search import HitKind, search


def test_finds_the_version_in_force_only(
    db_session: Session, group: Group, statute: Statute
) -> None:
    """A word in the old version and the current one gives one hit, the current one."""
    page = search(db_session, group, False, "Blasmusik", can_read_bylaws=True)

    assert [hit.kind for hit in page.hits] == [HitKind.BYLAW]
    hit = page.hits[0]
    assert hit.title == "§ 2 Zweck"
    assert hit.bylaw_title == "Satzung"
    assert hit.path == f"/committee/satzung/{statute.bylaw.id}#p2_1"
    assert hit.meeting_day is None and hit.year == 2024
    assert any(part.marked for part in hit.excerpt)


def test_old_text_and_drafts_are_not_found(
    db_session: Session, group: Group, statute: Statute
) -> None:
    """Text of a superseded version and of a draft stays out."""
    assert search(db_session, group, False, "gestrichen", can_read_bylaws=True).total == 0
    assert search(db_session, group, False, SECRET, can_read_bylaws=True).total == 0


def test_without_the_right_nothing_is_found(
    db_session: Session, group: Group, statute: Statute
) -> None:
    """The text of the regulations is not searched for a reader who may not read them."""
    assert search(db_session, group, False, "Blasmusik").total == 0


def test_filters_year_and_rubric(db_session: Session, group: Group, statute: Statute) -> None:
    """The year is the one the version came in force in; a rubric leaves regulations out."""
    found = search(db_session, group, False, "Blasmusik", year=2024, can_read_bylaws=True)
    other_year = search(db_session, group, False, "Blasmusik", year=2020, can_read_bylaws=True)
    import uuid

    in_rubric = search(
        db_session, group, False, "Blasmusik", rubric_id=uuid.uuid4(), can_read_bylaws=True
    )

    assert found.total == 1
    assert other_year.total == 0
    assert in_rubric.total == 0


def test_other_group_does_not_find_it(db_session: Session, statute: Statute) -> None:
    """The regulations of one group are not found by another."""
    other = make_group(db_session, "anders")
    other.enabled_modules = [*other.enabled_modules, "ausschuss"]
    db_session.commit()

    assert search(db_session, other, False, "Blasmusik", can_read_bylaws=True).total == 0


def test_unnumbered_paragraph_leads_to_the_section(db_session: Session, group: Group) -> None:
    """A paragraph without a number links to its section."""
    rules = bylaws.create_bylaw(db_session, group, BylawKind.PROCEDURE, "Geschäftsordnung")
    version = bylaws.create_version(db_session, rules, None, "GO")
    bylaws.replace_outline(
        db_session, version, [SectionInput("3", "Sitzungen", [ParagraphInput("Fanfarenstoß.")])]
    )
    from datetime import date

    bylaws.adopt_version(db_session, version, adopted_on=date(2025, 1, 1), adopted_by="Vorstand")
    bylaws.put_in_force(db_session, version, in_force_from=date(2025, 1, 1))
    db_session.commit()

    page = search(db_session, group, False, "Fanfarenstoß", can_read_bylaws=True)

    assert page.hits[0].path == f"/committee/satzung/{rules.id}#p3"
    assert page.hits[0].bylaw_title == "Geschäftsordnung"


def test_page_and_api_show_the_hit(writer: TestClient, group: Group, statute: Statute) -> None:
    """The page links the paragraph of the regulation."""
    page = writer.get("/g/beispiel/committee/search?q=Jugend")

    assert page.status_code == 200
    assert f"/g/beispiel/committee/satzung/{statute.bylaw.id}#p2_1" in page.text
