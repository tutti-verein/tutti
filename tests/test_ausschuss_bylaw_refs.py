# SPDX-License-Identifier: AGPL-3.0-or-later
# ruff: noqa: F811
"""Tests for the references to the regulations in the texts of the committee (#752, part 4).

"§ 8 Abs. 5" in an item, a decision or a topic becomes a link to the version that applied on the
day of the meeting; only when the regulation, a version of that day and the section exist, and
only for a reader of the regulations. The link names a day, so the minutes of a closed meeting
keep showing the text of their time. Groups, names and texts are invented.
"""

from datetime import date
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from markupsafe import Markup
from sqlalchemy.orm import Session

from tests.helpers import count_queries
from tests.test_ausschuss_bylaws_read import Statute, group, statute  # noqa: F401 - fixtures
from tests.test_ausschuss_minutes_pages import (  # noqa: F401 - fixtures
    item_of,
    meeting,
    writer,
)
from tutti.markdown_text import render_linked_text, render_markdown
from tutti.models import BylawKind, CommitteeMeeting, Group
from tutti.modules.ausschuss import bylaws
from tutti.modules.ausschuss.bylaw_refs import BylawLinks, tie_section_signs
from tutti.modules.ausschuss.bylaws import ParagraphInput, SectionInput


def links_for(db: Session, group: Group, *, may_read: bool = True) -> BylawLinks:
    """Builds the helper of a page for a reader with or without the right.

    :param db: Database session.
    :param group: The group.
    :param may_read: Whether the reader may read the regulations.
    :return: The helper.
    """
    ctx = SimpleNamespace(group=group, can=lambda key: may_read)
    return BylawLinks(db, ctx)  # type: ignore[arg-type]


def test_reference_links_to_the_version_of_the_day(
    db_session: Session, group: Group, statute: Statute
) -> None:
    """A reference with a paragraph points at ``p8_5`` and names the day, not a version."""
    linker = links_for(db_session, group).linker_for(date(2025, 3, 1))

    html = render_markdown("Siehe § 8 Abs. 5 und § 8 Absatz 5.", linker)

    target = f"/g/beispiel/committee/satzung/{statute.bylaw.id}?at=2025-03-01#p8_5"
    assert str(html).count(f'<a href="{target}"') == 2
    assert ">§\u00a08 Abs. 5</a>" in html
    assert ">§\u00a08 Absatz 5</a>" in html


def test_the_section_sign_sticks_to_its_number() -> None:
    """A no-break space follows "§" before a digit; a second run and other text stay as they are."""
    tied = tie_section_signs("§ 8 Abs. 2 und § 9a")

    assert tied == "§\u00a08 Abs. 2 und §\u00a09a"
    assert tie_section_signs(tied) == tied
    assert tie_section_signs("Paragraph § x und ohne") == "Paragraph § x und ohne"
    assert tie_section_signs("kein Zeichen") == "kein Zeichen"


def test_reference_shows_the_text_of_its_time(
    db_session: Session, group: Group, statute: Statute
) -> None:
    """§ 5 existed in 2022 only, § 8 only since 2024: the day decides, else the text stays."""
    links = links_for(db_session, group)

    early = str(render_markdown("§ 5 und § 8", links.linker_for(date(2022, 6, 1))))
    late = str(render_markdown("§ 5 und § 8", links.linker_for(date(2025, 6, 1))))
    before_all = str(render_markdown("§ 1", links.linker_for(date(2019, 1, 1))))

    assert "#p5" in early and "#p8" not in early
    assert "#p8" in late and "#p5" not in late
    assert "<a" not in before_all


def test_unknown_paragraph_falls_back_to_the_section(
    db_session: Session, group: Group, statute: Statute
) -> None:
    """A paragraph the section lacks links to the section; a missing section stays text."""
    linker = links_for(db_session, group).linker_for(date(2025, 3, 1))

    html = str(render_markdown("§ 8 Abs. 9 und § 8a und § 99", linker))

    assert '#p8"' in html
    assert "#p8a" not in html
    assert "#p99" not in html
    assert "§\u00a08a und §\u00a099" in html


def test_regulation_by_name(db_session: Session, group: Group, statute: Statute) -> None:
    """A named regulation links when it exists; the statute is the default."""
    rules = bylaws.create_bylaw(db_session, group, BylawKind.PROCEDURE, "Geschäftsordnung")
    version = bylaws.create_version(db_session, rules, None, "GO 2025")
    bylaws.replace_outline(
        db_session, version, [SectionInput("3", "Sitzungen", [ParagraphInput("Text.", "1")])]
    )
    bylaws.adopt_version(db_session, version, adopted_on=date(2025, 1, 1), adopted_by="Vorstand")
    bylaws.put_in_force(db_session, version, in_force_from=date(2025, 1, 1))
    db_session.commit()
    linker = links_for(db_session, group).linker_for(date(2025, 3, 1))

    html = str(render_markdown("§ 3 GO, § 3 Geschäftsordnung, § 3 JO, § 1 Satzung, § 1", linker))

    assert html.count(f"/committee/satzung/{rules.id}?at=2025-03-01#p3") == 2
    assert html.count(f"/committee/satzung/{statute.bylaw.id}?at=2025-03-01#p1") == 2
    assert "§\u00a03 JO" in html and '<a href="/g/beispiel/committee/satzung/' in html
    assert ">§\u00a03 JO<" not in html


def test_code_and_existing_links_stay_as_written(
    db_session: Session, group: Group, statute: Statute
) -> None:
    """References inside code or inside a link are not touched."""
    linker = links_for(db_session, group).linker_for(date(2025, 3, 1))

    html = str(render_markdown("`§ 1` und [§ 1](https://example.org/)", linker))

    assert "<code>§ 1</code>" in html
    assert html.count("<a ") == 1
    assert "https://example.org/" in html


def test_reader_without_the_right_gets_no_link(
    db_session: Session, group: Group, statute: Statute
) -> None:
    """Without the right there is no linker and the text stays."""
    links = links_for(db_session, group, may_read=False)

    assert links.linker_for(date(2025, 3, 1)) is None
    assert "<a" not in render_markdown("§ 1", links.linker_for(date(2025, 3, 1)))


def test_plain_text_is_escaped_and_linked(
    db_session: Session, group: Group, statute: Statute
) -> None:
    """The wording of a decision is escaped, the reference in it linked."""
    linker = links_for(db_session, group).linker_for(date(2025, 3, 1))

    html = render_linked_text("<b>Nach § 1 Abs. 1</b>", linker)

    assert isinstance(html, Markup)
    assert "&lt;b&gt;Nach " in html
    assert ">§\u00a01 Abs. 1</a>&lt;/b&gt;" in html


def test_first_use_loads_in_three_queries(
    db_session: Session, group: Group, statute: Statute
) -> None:
    """The regulations, the version of the day and its sections: three reads, then none."""
    links = links_for(db_session, group)
    linker = links.linker_for(date(2025, 3, 1))
    assert linker is not None

    with count_queries(db_session.get_bind()) as seen:
        for _ in range(10):
            render_markdown("§ 1 Abs. 1, § 2, § 8 Abs. 5 und § 8", linker)

    assert len(seen) == 3


def test_minutes_page_links_the_reference_to_the_day_of_the_meeting(
    writer: TestClient,
    db_session: Session,
    group: Group,
    meeting: CommitteeMeeting,
    statute: Statute,
) -> None:
    """The minutes of 12.05.2027 link with ``at=2027-05-12``; a newer version changes no link."""
    item = item_of(db_session, meeting)
    item.preparation = "Vorbereitet nach § 8 Abs. 5, auch § 2 Abs. 1 und § 77."
    db_session.commit()

    page = writer.get(f"/g/beispiel/committee/meetings/{meeting.id}/minutes")

    assert page.status_code == 200
    base = f"/g/beispiel/committee/satzung/{statute.bylaw.id}?at=2027-05-12"
    assert f'href="{base}#p8_5"' in page.text
    assert f'href="{base}#p2_1"' in page.text
    assert "§\u00a077" in page.text and "#p77" not in page.text


def test_old_minutes_keep_showing_the_old_version(
    writer: TestClient,
    db_session: Session,
    group: Group,
    meeting: CommitteeMeeting,
    statute: Statute,
) -> None:
    """The link of a 2022 meeting reads the 2020 version, § 8 of 2024 does not exist there."""
    meeting.day = date(2022, 6, 1)
    db_session.commit()
    item = item_of(db_session, meeting)
    item.preparation = "§ 5 Abs. 1 und § 8 Abs. 5"
    db_session.commit()

    page = writer.get(f"/g/beispiel/committee/meetings/{meeting.id}/minutes")
    link = f"/g/beispiel/committee/satzung/{statute.bylaw.id}?at=2022-06-01"
    target = writer.get(f"{link}#p5_1".split("#")[0])

    assert f'href="{link}#p5_1"' in page.text
    assert "#p8" not in page.text
    assert target.status_code == 200
    assert "Wird bald gestrichen." in target.text


@pytest.mark.parametrize("text", ["", "ohne Verweis", "§ ohne Zahl", "§ 8Abs"])
def test_texts_without_a_reference_stay_unchanged(
    db_session: Session, group: Group, statute: Statute, text: str
) -> None:
    """No match, no change."""
    linker = links_for(db_session, group).linker_for(date(2025, 3, 1))

    assert "<a" not in render_markdown(text, linker)
