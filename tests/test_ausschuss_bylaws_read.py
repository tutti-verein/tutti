# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the reading pages, the comparison and the PDFs of the regulations (#752, part 3).

``ausschuss.satzung`` reads the versions in force and the superseded ones below
``/committee/satzung`` and nothing else of the module (403 on every other page), drafts and adopted
versions exist for ``ausschuss.vorlagen`` only (404 for the others), another group and a module that
is off answer 404. The page shows anchors, the table of contents, ``?at=`` and the notice "nicht
mehr gültig"; the comparison shows exactly the changed paragraphs; the PDFs of a reader hold no text
of a draft. The sidebar shows "Satzung" for a member with ``ausschuss.satzung`` alone. Groups,
names and texts are invented.
"""

import uuid
from datetime import date, timedelta

import pymupdf
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import make_group
from tests.helpers import log_in
from tests.test_ausschuss_bylaws_admin import with_permissions
from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    BylawKind,
    CommitteeBylaw,
    CommitteeBylawVersion,
    Group,
    GroupRole,
    Role,
    RolePermission,
)
from tutti.modules.ausschuss import bylaws
from tutti.modules.ausschuss.access import READ, SATZUNG, TEMPLATES
from tutti.modules.ausschuss.bylaw_read import DiffOp, DiffPiece, read_outline, spaced, word_diff
from tutti.modules.ausschuss.bylaws import ParagraphInput, ParagraphView, SectionInput, SectionView

BASE = "/g/beispiel/committee/satzung"
SECRET = "GEHEIMERENTWURFSTEXT"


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


class Statute:
    """A statute with an old version, the one in force and a draft that holds a secret text."""

    def __init__(self, db: Session, group: Group) -> None:
        """Builds the three versions.

        :param db: Database session, committed at the end.
        :param group: The group.
        """
        self.bylaw: CommitteeBylaw = bylaws.create_bylaw(db, group, BylawKind.STATUTE, "Satzung")
        self.old = self._publish(
            db,
            "Fassung 2020",
            date(2020, 1, 1),
            [
                SectionInput("1", "Name", [ParagraphInput("Der Verein heißt Stadtkapelle.", "1")]),
                SectionInput(
                    "2",
                    "Zweck",
                    [
                        ParagraphInput("Er pflegt die Blasmusik.", "1"),
                        ParagraphInput("Er ist gemeinnützig.", "2"),
                    ],
                ),
                SectionInput("5", "Alte Regel", [ParagraphInput("Wird bald gestrichen.", "1")]),
            ],
        )
        self.current = self._publish(
            db,
            "Fassung 2024",
            date(2024, 5, 1),
            [
                SectionInput("1", "Name", [ParagraphInput("Der Verein heißt Stadtkapelle.", "1")]),
                SectionInput(
                    "2",
                    "Zweck",
                    [
                        ParagraphInput("Er pflegt die Blasmusik und die Jugend.", "1"),
                        ParagraphInput("Er ist gemeinnützig.", "2"),
                    ],
                ),
                SectionInput(
                    "8", "Organe", [ParagraphInput("Organe sind:\n\n- die Versammlung", "5")]
                ),
            ],
        )
        draft = bylaws.create_version(db, self.bylaw, None, "Fassung 2028")
        bylaws.replace_outline(
            db, draft, [SectionInput("1", "Name", [ParagraphInput(SECRET, "1")])]
        )
        db.commit()
        self.draft: CommitteeBylawVersion = draft

    def _publish(
        self, db: Session, label: str, day: date, outline: list[SectionInput]
    ) -> CommitteeBylawVersion:
        """Creates a version and puts it in force.

        :param db: Database session.
        :param label: Name of the version.
        :param day: Day it comes in force.
        :param outline: Its sections.
        :return: The version in force.
        """
        version = bylaws.create_version(db, self.bylaw, None, label)
        bylaws.replace_outline(db, version, outline)
        bylaws.adopt_version(db, version, adopted_on=day, adopted_by="Mitgliederversammlung")
        bylaws.put_in_force(db, version, in_force_from=day)
        db.commit()
        return version


@pytest.fixture
def statute(db_session: Session, group: Group) -> Statute:
    """Creates the statute of the group.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The statute with its versions.
    """
    return Statute(db_session, group)


def reader(
    client: TestClient, settings: Settings, db: Session, group: Group, name: str, *keys: str
) -> TestClient:
    """Logs in a member who holds exactly the given permissions.

    :param client: Test client.
    :param settings: Settings of the app.
    :param db: Database session.
    :param group: The group.
    :param name: Name of the user.
    :param keys: Permission keys.
    :return: The logged-in client.
    """
    log_in(client, with_permissions(db, group, name, *keys), settings)
    return client


# --- Rights ------------------------------------------------------------------------------------


def test_member_with_satzung_reads_the_version_in_force_and_the_old_one(
    client: TestClient, settings: Settings, db_session: Session, group: Group, statute: Statute
) -> None:
    """The list and the pages show the versions in force and superseded, never the draft."""
    reader(client, settings, db_session, group, "Lena", SATZUNG)

    listing = client.get(BASE)
    page = client.get(f"{BASE}/{statute.bylaw.id}")
    old = client.get(f"{BASE}/{statute.bylaw.id}/versions/{statute.old.id}")

    assert listing.status_code == page.status_code == old.status_code == 200
    assert "Satzung" in listing.text
    assert "Er pflegt die Blasmusik und die Jugend." in page.text
    assert "Diese Fassung ist nicht mehr gültig." not in page.text
    assert "Diese Fassung ist nicht mehr gültig." in old.text
    assert "Wird bald gestrichen." in old.text
    assert SECRET not in page.text + old.text + listing.text
    assert "Entwurf vorhanden" not in listing.text


def test_page_has_anchors_and_a_table_of_contents(
    client: TestClient, settings: Settings, db_session: Session, group: Group, statute: Statute
) -> None:
    """Sections and paragraphs have anchors, the contents link to them, Markdown is rendered."""
    reader(client, settings, db_session, group, "Lena", SATZUNG)

    text = client.get(f"{BASE}/{statute.bylaw.id}").text

    assert 'id="p8"' in text
    assert 'id="p8_5"' in text
    assert 'href="#p8"' in text
    assert "<li>die Versammlung</li>" in text


def test_anchors_of_a_section_and_a_paragraph_never_meet() -> None:
    """Section "8-5" and paragraph 5 of § 8 get different anchors, an unnumbered one has its own."""
    outline = [
        SectionView(
            id=uuid.uuid4(),
            number="8",
            heading=None,
            paragraphs=[
                ParagraphView(uuid.uuid4(), "5", "Fünf."),
                ParagraphView(uuid.uuid4(), "u1", "Eins."),
                ParagraphView(uuid.uuid4(), None, "Ohne."),
            ],
        ),
        SectionView(id=uuid.uuid4(), number="8-5", heading=None, paragraphs=[]),
    ]

    sections = read_outline(outline)

    anchors = [sections[0].anchor, sections[1].anchor] + [
        each.anchor for each in sections[0].paragraphs
    ]
    assert anchors == ["p8", "p8-5", "p8_5", "p8_u1", "p8__1"]
    assert len(set(anchors)) == len(anchors)


def test_drafts_are_not_readable_for_readers_but_for_maintainers(
    client: TestClient, settings: Settings, db_session: Session, group: Group, statute: Statute
) -> None:
    """A draft is 404 for ``ausschuss.satzung`` and shown for ``ausschuss.vorlagen``."""
    path = f"{BASE}/{statute.bylaw.id}/versions/{statute.draft.id}"
    reader(client, settings, db_session, group, "Lena", SATZUNG)
    assert client.get(path).status_code == 404
    assert client.get(f"{path}.pdf").status_code == 404
    assert (
        client.get(
            f"{BASE}/{statute.bylaw.id}/compare?from={statute.current.id}&to={statute.draft.id}"
        ).status_code
        == 404
    )

    reader(client, settings, db_session, group, "Pia", TEMPLATES)
    shown = client.get(path)

    assert shown.status_code == 200
    assert SECRET in shown.text
    assert "Diese Fassung gilt noch nicht" in shown.text


def test_member_without_a_right_is_refused_and_foreign_objects_are_404(
    client: TestClient, settings: Settings, db_session: Session, group: Group, statute: Statute
) -> None:
    """Without any right: 403. Another group, another regulation and a module that is off: 404."""
    foreign = make_group(db_session, "fremd")
    foreign.enabled_modules = [*foreign.enabled_modules, "ausschuss"]
    db_session.commit()
    reader(client, settings, db_session, group, "Ohne", "noten.lesen")

    assert client.get(BASE).status_code == 403
    assert client.get(f"{BASE}/{statute.bylaw.id}").status_code == 403

    reader(client, settings, db_session, group, "Lena", SATZUNG)
    assert client.get(f"/g/fremd/committee/satzung/{statute.bylaw.id}").status_code == 404
    group.enabled_modules = [key for key in group.enabled_modules if key != "ausschuss"]
    db_session.commit()
    assert client.get(BASE).status_code == 404


def test_regulation_without_a_public_version_is_hidden_from_readers(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A regulation that has only a draft is not listed and answers 404 for a reader."""
    bylaw = bylaws.create_bylaw(db_session, group, BylawKind.PROCEDURE, "Geschäftsordnung")
    bylaws.create_version(db_session, bylaw, None, "Entwurf")
    db_session.commit()
    reader(client, settings, db_session, group, "Lena", SATZUNG)

    assert "Geschäftsordnung" not in client.get(BASE).text
    assert client.get(f"{BASE}/{bylaw.id}").status_code == 404


def test_member_with_satzung_alone_reaches_no_other_page_of_the_module(
    client: TestClient, settings: Settings, db_session: Session, group: Group, statute: Statute
) -> None:
    """The other pages of the module stay closed, also the maintenance of the regulations."""
    reader(client, settings, db_session, group, "Lena", SATZUNG)

    for path in (
        "/g/beispiel/committee",
        "/g/beispiel/committee/meetings",
        "/g/beispiel/committee/decisions",
        "/g/beispiel/committee/bylaws",
        f"/g/beispiel/committee/bylaws/{statute.bylaw.id}",
    ):
        assert client.get(path).status_code in (403, 404), path


def test_sidebar_shows_satzung_and_nothing_else_of_the_module(
    client: TestClient, settings: Settings, db_session: Session, group: Group, statute: Statute
) -> None:
    """``ausschuss.satzung`` alone shows the entry only; the read right shows it with the rest."""
    reader(client, settings, db_session, group, "Lena", SATZUNG)
    text = client.get("/g/beispiel").text

    assert f'href="{BASE}"' in text
    assert "/committee/meetings" not in text
    assert "/committee/decisions" not in text

    reader(client, settings, db_session, group, "Rita", READ)
    text = client.get("/g/beispiel").text

    assert f'href="{BASE}"' in text
    assert "/committee/meetings" in text

    reader(client, settings, db_session, group, "Ohne", "noten.lesen")
    assert BASE not in client.get("/g/beispiel").text


# --- At a day, print ---------------------------------------------------------------------------


def test_at_shows_the_version_that_applied_on_the_day(
    client: TestClient, settings: Settings, db_session: Session, group: Group, statute: Statute
) -> None:
    """``?at=`` answers with the older version before 2024-05-01 and 404 before the first one."""
    reader(client, settings, db_session, group, "Lena", SATZUNG)
    path = f"{BASE}/{statute.bylaw.id}"

    before = client.get(f"{path}?at=2023-06-01")
    after = client.get(f"{path}?at=2024-05-01")

    assert "Wird bald gestrichen." in before.text
    assert "Gezeigt wird die Fassung, die am" in before.text
    assert "Wird bald gestrichen." not in after.text
    assert client.get(f"{path}?at=2019-12-31").status_code == 404
    assert client.get(f"{path}?at=kein-datum").status_code == 422


def test_print_view_is_a_sheet_of_the_group(
    client: TestClient, settings: Settings, db_session: Session, group: Group, statute: Statute
) -> None:
    """``?print=1`` renders the print base with the sections and without the app layout."""
    reader(client, settings, db_session, group, "Lena", SATZUNG)

    response = client.get(f"{BASE}/{statute.bylaw.id}?print=1")

    assert response.status_code == 200
    assert "data-print-base" in response.text
    assert "§ 8 Organe" in response.text


# --- Comparison --------------------------------------------------------------------------------


def test_comparison_shows_exactly_the_changed_paragraphs(
    client: TestClient, settings: Settings, db_session: Session, group: Group, statute: Statute
) -> None:
    """By default the one before the one in force against it: § 2 (1) changed, § 5 gone, § 8 new."""
    reader(client, settings, db_session, group, "Lena", SATZUNG)

    text = client.get(f"{BASE}/{statute.bylaw.id}/compare").text

    assert '<ins class="nw-diff-ins">' in text
    assert "und die Jugend" in text
    assert '<del class="nw-diff-del">Wird bald gestrichen.</del>' in text
    assert "Organe sind" in text
    assert 'id="p8"' in text
    # Unchanged paragraphs and the unchanged section are left out
    assert "Er ist gemeinnützig." not in text
    assert "Der Verein heißt Stadtkapelle." not in text
    assert SECRET not in text

    everything = client.get(f"{BASE}/{statute.bylaw.id}/compare?all=1").text
    assert "Er ist gemeinnützig." in everything


def test_comparison_of_draft_against_the_current_version_is_for_maintainers(
    client: TestClient, settings: Settings, db_session: Session, group: Group, statute: Statute
) -> None:
    """The default of a maintainer is the version in force against the draft."""
    reader(client, settings, db_session, group, "Pia", TEMPLATES)

    text = client.get(f"{BASE}/{statute.bylaw.id}/compare").text

    assert SECRET in text


def test_comparison_escapes_the_text(
    client: TestClient, settings: Settings, db_session: Session, group: Group, statute: Statute
) -> None:
    """Markup in a paragraph is shown as text, never as markup."""
    version = statute.draft
    bylaws.replace_outline(
        db_session,
        version,
        [SectionInput("1", "Name", [ParagraphInput("<script>x()</script>", "1")])],
    )
    db_session.commit()
    reader(client, settings, db_session, group, "Pia", TEMPLATES)

    text = client.get(
        f"{BASE}/{statute.bylaw.id}/compare?from={statute.current.id}&to={version.id}"
    ).text

    assert "<script>x()" not in text
    assert "&lt;script&gt;" in text


def test_word_diff_marks_the_words_that_changed() -> None:
    """Equal words stay, new ones are added, gone ones removed, and joining gives the texts back."""
    pieces = word_diff("Der Verein heißt A.", "Der Verein heißt jetzt B.")

    assert "".join(each.text for each in pieces if each.op != DiffOp.ADDED) == "Der Verein heißt A."
    assert "".join(each.text for each in pieces if each.op != DiffOp.REMOVED) == (
        "Der Verein heißt jetzt B."
    )
    assert [each.text for each in pieces if each.op == DiffOp.REMOVED] == ["A"]
    assert word_diff(None, "Neu")[0].op == DiffOp.ADDED
    assert word_diff("Alt", None)[0].op == DiffOp.REMOVED


def test_a_replaced_word_is_shown_with_a_blank_between_old_and_new() -> None:
    """A replaced "20" -> "24" must not read as "2024"; the diff pieces stay as they are."""
    pieces = word_diff("Jahr 20", "Jahr 24")
    shown = spaced(pieces)

    assert [(each.op, each.text) for each in pieces][1:] == [
        (DiffOp.REMOVED, "20"),
        (DiffOp.ADDED, "24"),
    ]
    assert [(each.op, each.text) for each in shown][1:] == [
        (DiffOp.REMOVED, "20"),
        (DiffOp.SAME, " "),
        (DiffOp.ADDED, "24"),
    ]
    # Blanks that are already there are not doubled
    assert spaced([DiffPiece(DiffOp.REMOVED, "a "), DiffPiece(DiffOp.ADDED, "b")]) == [
        DiffPiece(DiffOp.REMOVED, "a "),
        DiffPiece(DiffOp.ADDED, "b"),
    ]


# --- PDF ---------------------------------------------------------------------------------------


def pdf_text(content: bytes) -> str:
    """Reads all text of a PDF.

    :param content: The file.
    :return: The text of every page.
    """
    document = pymupdf.open(stream=content, filetype="pdf")
    return " ".join(page.get_text() for page in document)


def test_pdf_of_a_version_holds_the_text_and_no_draft(
    client: TestClient, settings: Settings, db_session: Session, group: Group, statute: Statute
) -> None:
    """The PDF is a PDF with the sections of the version; the draft is no business of a reader."""
    reader(client, settings, db_session, group, "Lena", SATZUNG)

    response = client.get(f"{BASE}/{statute.bylaw.id}/versions/{statute.current.id}.pdf")
    text = pdf_text(response.content)

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert "Er pflegt die Blasmusik und die Jugend." in text.replace("\n", " ")
    assert "Organe" in text
    assert SECRET not in text


def test_pdf_of_an_old_version_says_it_no_longer_applies(
    client: TestClient, settings: Settings, db_session: Session, group: Group, statute: Statute
) -> None:
    """A superseded version is drawn with the note, a version in force without it."""
    reader(client, settings, db_session, group, "Lena", SATZUNG)

    old = pdf_text(client.get(f"{BASE}/{statute.bylaw.id}/versions/{statute.old.id}.pdf").content)
    current = pdf_text(
        client.get(f"{BASE}/{statute.bylaw.id}/versions/{statute.current.id}.pdf").content
    )

    assert "gilt nicht mehr" in old.replace("\n", " ")
    assert "gilt nicht mehr" not in current.replace("\n", " ")


def test_pdf_of_the_comparison_names_the_changes_and_hides_the_draft(
    client: TestClient, settings: Settings, db_session: Session, group: Group, statute: Statute
) -> None:
    """The comparison as an attachment holds the changed paragraphs and the kind of change."""
    reader(client, settings, db_session, group, "Lena", SATZUNG)
    path = f"{BASE}/{statute.bylaw.id}/compare.pdf"

    response = client.get(path)
    text = pdf_text(response.content).replace("\n", " ")

    assert response.headers["content-type"] == "application/pdf"
    assert "geändert" in text
    assert "entfallen" in text
    assert "hinzugefügt" in text
    assert "Er ist gemeinnützig." not in text
    assert SECRET not in text
    assert client.get(f"{path}?from={statute.current.id}&to={statute.draft.id}").status_code == 404


def test_api_pdfs_follow_the_visibility_of_the_api(
    app: FastAPI,
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    statute: Statute,
) -> None:
    """The API draws version and comparison; a draft is 404 for a reader, ``to`` is needed."""
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    membership = api_member(db_session, group, Role.MEMBER, subject="sub-lena")
    role = GroupRole(group_id=group.id, name="Nur Satzung")
    role.permissions = [RolePermission(permission=SATZUNG)]
    db_session.add(role)
    membership.roles = [role]
    db_session.commit()
    headers = bearer(idp.token(sub="sub-lena", email="lena@example.org"))
    base = f"/api/v1/g/beispiel/committee/bylaws/{statute.bylaw.id}/versions"

    version = client.get(f"{base}/{statute.current.id}.pdf", headers=headers)
    diff = client.get(
        f"{base}/{statute.old.id}/diff.pdf?to_version_id={statute.current.id}", headers=headers
    )

    assert version.status_code == diff.status_code == 200
    assert version.headers["content-type"] == diff.headers["content-type"] == "application/pdf"
    assert SECRET not in pdf_text(version.content) + pdf_text(diff.content)
    assert client.get(f"{base}/{statute.draft.id}.pdf", headers=headers).status_code == 404
    assert (
        client.get(
            f"{base}/{statute.old.id}/diff.pdf?to_version_id={statute.draft.id}", headers=headers
        ).status_code
        == 404
    )
    assert client.get(f"{base}/{statute.old.id}/diff.pdf", headers=headers).status_code == 422


def test_a_version_of_next_year_does_not_apply_yet(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Until the day comes, members see the earlier version as the one that applies (#1088)."""
    bylaw = bylaws.create_bylaw(db_session, group, BylawKind.STATUTE, "Satzung")
    coming = today() + timedelta(days=200)
    versions = []
    for text, day in (("Beitrag 50 Euro", date(2020, 1, 1)), ("Beitrag 90 Euro", coming)):
        version = bylaws.create_version(db_session, bylaw, None, text)
        paragraphs = [ParagraphInput(text, "1")]
        bylaws.replace_outline(db_session, version, [SectionInput("1", "Beitrag", paragraphs)])
        bylaws.adopt_version(
            db_session, version, adopted_on=date(2020, 1, 1), adopted_by="Versammlung"
        )
        bylaws.put_in_force(db_session, version, in_force_from=day)
        versions.append(version)
    db_session.commit()
    now, later = versions
    log_in(client, with_permissions(db_session, group, "Lena", SATZUNG, READ), settings)

    listed = client.get(BASE).text
    page = client.get(f"{BASE}/{bylaw.id}").text
    ahead = client.get(f"{BASE}/{bylaw.id}/versions/{later.id}").text
    printed = pdf_text(client.get(f"{BASE}/{bylaw.id}/current.pdf").content)
    ahead_printed = pdf_text(client.get(f"{BASE}/{bylaw.id}/versions/{later.id}.pdf").content)
    hits = client.get("/g/beispiel/committee/search?q=Beitrag").text

    assert "Beitrag 50 Euro, in Kraft seit 01.01.2020" in " ".join(listed.split())
    assert f"ab {coming:%d.%m.%Y} gilt: Beitrag 90 Euro" in listed
    assert "frühere Fassung" not in listed
    assert "nicht mehr gültig" not in page and "Beitrag 50 Euro" in page
    assert f"Diese Fassung gilt erst ab {coming:%d.%m.%Y}." in ahead
    assert "Du siehst sie, weil" not in ahead
    assert "50 Euro" in printed and "Abgelöst" not in printed
    assert "Diese Fassung gilt noch nicht" in ahead_printed
    assert "50 Euro" in hits and "90 Euro" not in hits
    # The draft that comes next still builds on the newest text
    assert bylaws.create_version(db_session, bylaw, None, "Neu").based_on_id == later.id

    every = bylaws.list_versions(db_session, bylaw)
    assert bylaws.applying_version(every, today()) == now
    assert bylaws.applying_version(every, coming) == later
    assert bylaws.shown_statuses(every, coming)[now.id].value == "superseded"
    assert bylaws.upcoming_version(every, coming) is None
