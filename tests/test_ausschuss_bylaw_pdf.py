# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the PDF of the regulations in the design of the group (#859).

Every version of every kind of regulation can be drawn as a PDF in each of its four statuses. The
PDF carries the print design of the group (title in its primary colour), the footer "Seite x von y"
on every page, a marker for what does not apply (draft, adopted but not in force, superseded) and
the facts the model stores (day adopted, body, day in force). Long text breaks across pages with
headings kept to their text and enumerations set as a hanging list. The route ``current.pdf`` draws
the version in force. Who may print is who may read: drafts and adopted versions only for
``ausschuss.vorlagen``. Groups, bodies and texts are invented.
"""

import io
from datetime import date, timedelta

import pymupdf
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import make_group
from tests.test_ausschuss_bylaws_read import BASE, SECRET, Statute, group, pdf_text, reader, statute
from tutti.clock import today
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.models import (
    BylawKind,
    BylawStatus,
    CommitteeBylaw,
    CommitteeBylawVersion,
    Group,
    GroupRole,
    Role,
    RolePermission,
)
from tutti.modules.ausschuss import bylaws
from tutti.modules.ausschuss.access import READ, SATZUNG, TEMPLATES
from tutti.modules.ausschuss.bylaws import ParagraphInput, SectionInput

__all__ = ["group", "statute"]

WINE = "#7a1f3d"
WINE_INT = 0x7A1F3D
# What the marker says per status, as the PDF text holds it (lines joined by a blank)
MARKERS = {
    BylawStatus.DRAFT: "Entwurf – nicht beschlossen",
    BylawStatus.ADOPTED: "noch nicht in Kraft",
    BylawStatus.IN_FORCE: None,
    BylawStatus.SUPERSEDED: "Abgelöste Fassung",
}
TITLES = {
    BylawKind.STATUTE: "Satzung",
    BylawKind.PROCEDURE: "Geschäftsordnung",
    BylawKind.YOUTH: "Jugendordnung",
    BylawKind.FEES: "Beitragsordnung",
    BylawKind.OTHER: "Weitere Ordnung",
}


def flat(content: bytes) -> str:
    """Reads the text of a PDF on one line.

    :param content: The file.
    :return: The text with line breaks as blanks.
    """
    return " ".join(pdf_text(content).split())


def make_version(
    db: Session, bylaw: CommitteeBylaw, status: BylawStatus, outline: list[SectionInput]
) -> CommitteeBylawVersion:
    """Creates a version and brings it to a status.

    :param db: Database session.
    :param bylaw: The regulation.
    :param status: Wanted status.
    :param outline: Its sections.
    :return: The version.
    """
    version = bylaws.create_version(db, bylaw, None, "Fassung 2025")
    bylaws.replace_outline(db, version, outline)
    if status != BylawStatus.DRAFT:
        bylaws.adopt_version(
            db, version, adopted_on=date(2025, 3, 4), adopted_by="Jahresversammlung"
        )
    if status in (BylawStatus.IN_FORCE, BylawStatus.SUPERSEDED):
        bylaws.put_in_force(db, version, in_force_from=date(2025, 4, 1))
    if status == BylawStatus.SUPERSEDED:
        later = bylaws.create_version(db, bylaw, None, "Fassung 2026")
        bylaws.replace_outline(db, later, outline)
        bylaws.adopt_version(db, later, adopted_on=date(2026, 3, 1), adopted_by="Jahresversammlung")
        bylaws.put_in_force(db, later, in_force_from=date(2026, 4, 1))
    db.commit()
    db.refresh(version)
    return version


def short_outline() -> list[SectionInput]:
    """Gives a small outline.

    :return: Two sections.
    """
    return [
        SectionInput("1", "Name", [ParagraphInput("Der Verein heißt Stadtkapelle.", "1")]),
        SectionInput("2", "Zweck", [ParagraphInput("Er pflegt die Blasmusik.", "1")]),
    ]


def long_outline() -> list[SectionInput]:
    """Gives an outline that fills several pages, with enumerations.

    :return: Thirty sections of three paragraphs, the last of each with an enumeration.
    """
    sentence = "Die Mitglieder wählen den Vorstand und beschließen über den Haushalt des Vereins. "
    return [
        SectionInput(
            str(number),
            f"Paragraph Nummer {number}",
            [
                ParagraphInput(sentence * 6, "1"),
                ParagraphInput(sentence * 4, "2"),
                ParagraphInput(
                    "Zu den Aufgaben gehören:\n\n"
                    "- a) die Wahl der Vorsitzenden und ihrer Stellvertretung im Wechsel;\n"
                    "- b) die Entgegennahme des Berichts der Kassenprüfung und die Entlastung;\n"
                    "- c) die Änderung dieser Ordnung mit der erforderlichen Mehrheit.",
                    "3",
                ),
            ],
        )
        for number in range(1, 31)
    ]


@pytest.mark.parametrize("kind", list(BylawKind))
@pytest.mark.parametrize("status", list(BylawStatus))
def test_pdf_for_every_status_and_kind(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    kind: BylawKind,
    status: BylawStatus,
) -> None:
    """A maintainer prints each status of each kind with its facts, marker and page number."""
    bylaw = bylaws.create_bylaw(db_session, group, kind, TITLES[kind])
    version = make_version(db_session, bylaw, status, short_outline())
    reader(client, settings, db_session, group, "Pia", TEMPLATES)

    response = client.get(f"{BASE}/{bylaw.id}/versions/{version.id}.pdf")
    text = flat(response.content)

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert "Der Verein heißt Stadtkapelle." in text
    assert "Fassung 2025" in text
    assert text.count(TITLES[kind]) >= 2
    assert "Seite 1 von 1" in text
    marker = MARKERS[status]
    if marker is None:
        assert "gilt noch nicht" not in text
        assert "Abgelöste Fassung" not in text
    else:
        assert marker in text
    if status == BylawStatus.DRAFT:
        assert "Beschlossen am" not in text
    else:
        assert "Beschlossen am" in text and "04.03.2025" in text
        assert "Beschlossen von" in text and "Jahresversammlung" in text
    if status in (BylawStatus.IN_FORCE, BylawStatus.SUPERSEDED):
        assert "In Kraft ab" in text and "01.04.2025" in text
    else:
        assert "In Kraft ab" not in text


def test_marked_versions_carry_the_watermark(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The watermark names what the version is; a version in force has none."""
    reader(client, settings, db_session, group, "Pia", TEMPLATES)
    seen = {}
    for status, kind in zip(BylawStatus, BylawKind, strict=False):
        bylaw = bylaws.create_bylaw(db_session, group, kind, TITLES[kind])
        version = make_version(db_session, bylaw, status, short_outline())
        content = client.get(f"{BASE}/{bylaw.id}/versions/{version.id}.pdf").content
        seen[status] = flat(content).upper()

    assert "ENTWURF" in seen[BylawStatus.DRAFT]
    assert "NOCH NICHT IN KRAFT" in seen[BylawStatus.ADOPTED]
    assert "ABGELÖST" in seen[BylawStatus.SUPERSEDED]
    assert "ENTWURF" not in seen[BylawStatus.IN_FORCE]
    assert "ABGELÖST" not in seen[BylawStatus.IN_FORCE]


def test_a_version_in_force_from_a_later_day_is_marked_until_then(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The band follows the day (#1088): entered as in force, but it only applies from tomorrow."""
    reader(client, settings, db_session, group, "Pia", TEMPLATES)
    bylaw = bylaws.create_bylaw(db_session, group, BylawKind.STATUTE, "Satzung")
    version = make_version(db_session, bylaw, BylawStatus.ADOPTED, short_outline())
    bylaws.put_in_force(db_session, version, in_force_from=today() + timedelta(days=1))
    db_session.commit()

    text = flat(client.get(f"{BASE}/{bylaw.id}/versions/{version.id}.pdf").content)

    assert MARKERS[BylawStatus.ADOPTED] in text
    assert "Abgelöste Fassung" not in text


def test_pdf_takes_the_colour_of_the_group_for_the_title(
    client: TestClient, settings: Settings, db_session: Session, group: Group, statute: Statute
) -> None:
    """The title of the head stands in the primary colour of the group, as in the other PDFs."""
    group.print_primary_color = WINE
    db_session.commit()
    reader(client, settings, db_session, group, "Lena", SATZUNG)

    content = client.get(f"{BASE}/{statute.bylaw.id}/versions/{statute.current.id}.pdf").content

    with pymupdf.open(stream=content, filetype="pdf") as document:
        blocks = document[0].get_text("dict")["blocks"]
    spans = [s for b in blocks for line in b.get("lines", []) for s in line["spans"]]
    assert any(s["text"].strip() == "Satzung" and s["color"] == WINE_INT for s in spans)


def test_long_version_numbers_pages_keeps_headings_and_sets_enumerations(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Pages say "Seite x von y", no page ends in a heading and entries show one marker each."""
    bylaw = bylaws.create_bylaw(db_session, group, BylawKind.PROCEDURE, "Geschäftsordnung")
    version = make_version(db_session, bylaw, BylawStatus.IN_FORCE, long_outline())
    reader(client, settings, db_session, group, "Lena", SATZUNG)

    content = client.get(f"{BASE}/{bylaw.id}/versions/{version.id}.pdf").content

    with pymupdf.open(stream=content, filetype="pdf") as document:
        count = document.page_count
        pages = [page.get_text() for page in document]
        assert count > 3
        for number, page in enumerate(pages, start=1):
            assert f"Seite {number} von {count}" in page
        for page in pages:
            body = [line for line in page.splitlines() if line.strip()][:-1]
            # The last line above the footer is text, never the heading "§ n Paragraph Nummer n"
            assert not body[-1].startswith("§"), page
            assert not body[-1].startswith("Paragraph Nummer"), page
    text = flat(content)
    assert "§ 30" in text and "Paragraph Nummer 30" in text
    assert "• a)" not in text
    assert "a) die Wahl der Vorsitzenden" in text
    assert "c) die Änderung dieser Ordnung" in text


def test_typed_enumeration_lines_stay_separate_entries(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Entries typed as ``a) …`` one per line are not run together into one paragraph."""
    bylaw = bylaws.create_bylaw(db_session, group, BylawKind.OTHER, "Ordnung")
    outline = [
        SectionInput(
            "1",
            "Organe",
            [ParagraphInput("Organe sind:\na) die Versammlung\nb) der Vorstand", "1")],
        )
    ]
    version = make_version(db_session, bylaw, BylawStatus.IN_FORCE, outline)
    reader(client, settings, db_session, group, "Lena", SATZUNG)

    content = client.get(f"{BASE}/{bylaw.id}/versions/{version.id}.pdf").content

    lines = [line.strip() for line in pdf_text(content).splitlines()]
    assert any(line.startswith("a)") for line in lines)
    assert any(line.startswith("b)") for line in lines)
    assert any("die Versammlung" in line and "der Vorstand" not in line for line in lines)


def test_long_version_label_wraps_instead_of_being_cut(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A long name of a version is wrapped in the title, not cut (the footer may shorten it)."""
    bylaw = bylaws.create_bylaw(db_session, group, BylawKind.OTHER, "Ordnung")
    outline = [SectionInput("1", "Organe", [ParagraphInput("Text.", "1")])]
    version = make_version(db_session, bylaw, BylawStatus.IN_FORCE, outline)
    label = "Fassung nach der ausserordentlichen Jahreshauptversammlung " * 3
    version.label = label.strip()
    db_session.flush()
    reader(client, settings, db_session, group, "Lena", SATZUNG)

    content = client.get(f"{BASE}/{bylaw.id}/versions/{version.id}.pdf").content

    text = flat(content)
    assert label.strip() in text


def test_abbreviation_in_list_item_is_no_enumerator(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """``z. B.`` at the start of a list item stays text; ``a)`` still is a marker."""
    bylaw = bylaws.create_bylaw(db_session, group, BylawKind.OTHER, "Ordnung")
    outline = [
        SectionInput(
            "1",
            "Organe",
            [ParagraphInput("Gremien:\n- z. B. die Kassenprüfer\n- a) der Vorstand", "1")],
        )
    ]
    version = make_version(db_session, bylaw, BylawStatus.IN_FORCE, outline)
    reader(client, settings, db_session, group, "Lena", SATZUNG)

    content = client.get(f"{BASE}/{bylaw.id}/versions/{version.id}.pdf").content

    lines = [line.strip() for line in pdf_text(content).splitlines()]
    assert any("z. B. die Kassenprüfer" in line for line in lines)
    assert any(line.startswith("a)") and "der Vorstand" in line for line in lines)


def test_comparison_pdf_uses_the_same_design(
    client: TestClient, settings: Settings, db_session: Session, group: Group, statute: Statute
) -> None:
    """The comparison has the footer with page numbers and names the status of both versions."""
    reader(client, settings, db_session, group, "Pia", TEMPLATES)

    response = client.get(
        f"{BASE}/{statute.bylaw.id}/compare.pdf?from={statute.current.id}&to={statute.draft.id}"
    )
    text = flat(response.content)

    assert response.status_code == 200
    assert "Seite 1 von 1" in text
    assert "Entwurf – nicht beschlossen" in text
    assert "Fassung 2024 (In Kraft)" in text
    assert "Fassung 2028 (Entwurf)" in text


def test_current_pdf_draws_the_version_in_force(
    client: TestClient, settings: Settings, db_session: Session, group: Group, statute: Statute
) -> None:
    """``current.pdf`` is the version in force, for a reader without a draft in sight."""
    reader(client, settings, db_session, group, "Lena", SATZUNG)

    response = client.get(f"{BASE}/{statute.bylaw.id}/current.pdf")
    text = flat(response.content)

    assert response.status_code == 200
    assert "Fassung 2024" in text
    assert "Fassung 2020" not in text
    assert SECRET not in text
    assert "gilt nicht mehr" not in text


def test_current_pdf_is_404_without_a_version_in_force(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Before the first day of a regulation ``current.pdf`` is 404, its version can be read."""
    bylaw = bylaws.create_bylaw(db_session, group, BylawKind.FEES, "Beitragsordnung")
    first = make_version(db_session, bylaw, BylawStatus.ADOPTED, short_outline())
    bylaws.put_in_force(db_session, first, in_force_from=today() + timedelta(days=1))
    db_session.commit()
    reader(client, settings, db_session, group, "Lena", SATZUNG)

    assert client.get(f"{BASE}/{bylaw.id}/current.pdf").status_code == 404
    assert client.get(f"{BASE}/{bylaw.id}/versions/{first.id}.pdf").status_code == 200


def test_pdf_permissions_follow_reading(
    client: TestClient, settings: Settings, db_session: Session, group: Group, statute: Statute
) -> None:
    """A reader prints public versions, maintainers also drafts and adopted ones, others fail."""
    adopted_bylaw = bylaws.create_bylaw(db_session, group, BylawKind.YOUTH, "Jugendordnung")
    adopted = make_version(db_session, adopted_bylaw, BylawStatus.ADOPTED, short_outline())
    foreign = make_group(db_session, "fremd")
    foreign.enabled_modules = [*foreign.enabled_modules, "ausschuss"]
    db_session.commit()

    reader(client, settings, db_session, group, "Ohne", "noten.lesen")
    assert client.get(f"{BASE}/{statute.bylaw.id}/current.pdf").status_code == 403

    reader(client, settings, db_session, group, "Lena", SATZUNG)
    old = f"{BASE}/{statute.bylaw.id}/versions/{statute.old.id}.pdf"
    assert client.get(old).status_code == 200
    assert (
        client.get(f"{BASE}/{statute.bylaw.id}/versions/{statute.draft.id}.pdf").status_code == 404
    )
    assert client.get(f"{BASE}/{adopted_bylaw.id}/versions/{adopted.id}.pdf").status_code == 404
    assert client.get(f"{BASE}/{adopted_bylaw.id}/current.pdf").status_code == 404
    assert (
        client.get(f"/g/fremd/committee/satzung/{statute.bylaw.id}/current.pdf").status_code == 404
    )

    reader(client, settings, db_session, group, "Pia", TEMPLATES)
    assert (
        client.get(f"{BASE}/{statute.bylaw.id}/versions/{statute.draft.id}.pdf").status_code == 200
    )
    assert client.get(f"{BASE}/{adopted_bylaw.id}/versions/{adopted.id}.pdf").status_code == 200


def test_print_buttons_on_every_page_a_reader_sees(
    client: TestClient, settings: Settings, db_session: Session, group: Group, statute: Statute
) -> None:
    """The reading pages, the list and the maintenance pages link to the PDFs."""
    reader(client, settings, db_session, group, "Pia", READ, TEMPLATES)
    base = f"{BASE}/{statute.bylaw.id}"

    shown = client.get(f"{base}/versions/{statute.old.id}")
    assert "Als PDF drucken" in shown.text
    assert f"{base}/versions/{statute.old.id}.pdf" in shown.text
    assert f"{base}/versions/{statute.draft.id}.pdf" in shown.text
    assert f"{base}/current.pdf" in shown.text
    assert "Aktuelle Fassung als PDF" in shown.text
    assert f"{base}/current.pdf" in client.get(BASE).text

    admin = "/g/beispiel/committee/bylaws"
    page = client.get(f"{admin}/{statute.bylaw.id}")
    assert f"{base}/versions/{statute.draft.id}.pdf" in page.text
    assert f"{base}/versions/{statute.current.id}.pdf" in page.text
    version = client.get(f"{admin}/{statute.bylaw.id}/versions/{statute.draft.id}")
    assert f"{base}/versions/{statute.draft.id}.pdf" in version.text
    assert "Als PDF drucken" in version.text


def test_api_current_pdf(
    app: FastAPI,
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    statute: Statute,
) -> None:
    """The API draws the version in force; a regulation without one is 404."""
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    membership = api_member(db_session, group, Role.MEMBER, subject="sub-lena")
    role = GroupRole(group_id=group.id, name="Nur Satzung")
    role.permissions = [RolePermission(permission=SATZUNG)]
    db_session.add(role)
    membership.roles = [role]
    empty = bylaws.create_bylaw(db_session, group, BylawKind.YOUTH, "Jugendordnung")
    make_version(db_session, empty, BylawStatus.DRAFT, short_outline())
    headers = bearer(idp.token(sub="sub-lena", email="lena@example.org"))
    base = "/api/v1/g/beispiel/committee/bylaws"

    response = client.get(f"{base}/{statute.bylaw.id}/current.pdf", headers=headers)

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert "Fassung 2024" in flat(response.content)
    assert SECRET not in flat(response.content)
    assert client.get(f"{base}/{empty.id}/current.pdf", headers=headers).status_code == 404


def give_logo(settings: Settings, db: Session, group: Group) -> None:
    """Gives the group an invented PNG logo.

    :param settings: App settings, for the store.
    :param db: Database session.
    :param group: Group that gets the logo.
    """
    buffer = io.BytesIO()
    Image.new("RGB", (120, 60), (200, 30, 30)).save(buffer, format="PNG")
    file_store(settings).write_bytes(f"{group.id}/logo.png", buffer.getvalue())
    group.logo_path = "logo.png"
    db.commit()


def image_count(content: bytes) -> int:
    """Counts the images on the first page of a PDF.

    :param content: The file.
    :return: Number of images on page one.
    """
    with pymupdf.open(stream=content, filetype="pdf") as document:
        return len(document[0].get_images())


def test_version_and_comparison_pdf_carry_the_logo_of_the_group(
    client: TestClient, settings: Settings, db_session: Session, group: Group, statute: Statute
) -> None:
    """The letterhead of both PDFs shows the logo of the group, and none without a logo."""
    reader(client, settings, db_session, group, "Pia", TEMPLATES)
    version_url = f"{BASE}/{statute.bylaw.id}/versions/{statute.current.id}.pdf"
    compare_url = (
        f"{BASE}/{statute.bylaw.id}/compare.pdf?from={statute.current.id}&to={statute.draft.id}"
    )

    assert image_count(client.get(version_url).content) == 0
    assert image_count(client.get(compare_url).content) == 0

    give_logo(settings, db_session, group)

    assert image_count(client.get(version_url).content) == 1
    assert image_count(client.get(compare_url).content) == 1
