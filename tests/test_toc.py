# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the table of contents PDF of setlists and repertoire folders (#408).

Covers the pure pieces in ``toc.py`` (sections, rendering, fingerprint, names) and the two routes
that serve the PDF: the web route ``/g/{slug}/setlists/{id}/toc.pdf`` and the API route
``/api/v1/g/{slug}/setlists/{id}/toc``. All groups and titles are invented.
"""

from datetime import date

import pymupdf
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, anonymous, bearer, use_fake_idp
from tests.factories import (
    add_heading_entry,
    add_member,
    add_piece_entry,
    make_group,
    make_score_set,
    make_setlist,
    make_user,
)
from tests.helpers import log_in
from tests.test_links import own_app
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.groups.routes import group_asset_key
from tutti.labels.render import font_buffer
from tutti.models import Group, Role, Setlist, SetlistKind, User
from tutti.modules.noten.setlists.toc import (
    BLACK,
    Toc,
    TocAssets,
    TocSection,
    heading_font_ttf,
    hex_to_rgb,
    render_toc,
    toc_sections,
)

AS_OF = date(2026, 3, 14)


def make_toc(**values: object) -> Toc:
    """Builds a table of contents that needs no files.

    :param values: Fields that replace the defaults.
    :return: The table.
    """
    fields: dict[str, object] = {
        "name": "Frühjahrskonzert",
        "sections": (TocSection("Märsche", ("Alpha", "Beta")),),
        "as_of": AS_OF,
        "load_assets": lambda: TocAssets(logo=None, heading_font=None),
    }
    fields.update(values)
    return Toc(**fields)  # type: ignore[arg-type]


def pdf_text(data: bytes) -> list[str]:
    """Reads the text of every page of a PDF.

    :param data: The PDF file.
    :return: Text per page.
    """
    with pymupdf.open(stream=data, filetype="pdf") as document:
        return [page.get_text() for page in document]


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group the tests work in.

    :param db_session: Database session of the test.
    :return: The group ``beispiel``.
    """
    return make_group(db_session, "beispiel", "Beispielstadt")


@pytest.fixture
def member(db_session: Session, group: Group) -> User:
    """Creates a plain member of the group.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The member.
    """
    user = make_user(db_session, "Mitglied")
    add_member(db_session, group, user, Role.MEMBER)
    return user


@pytest.fixture
def outsider(db_session: Session) -> User:
    """Creates a user who belongs to another group only.

    :param db_session: Database session of the test.
    :return: The user.
    """
    other = make_group(db_session, "muster", "Musterhausen")
    user = make_user(db_session, "Fremde")
    add_member(db_session, other, user, Role.EDITOR)
    return user


@pytest.fixture
def setlist(db_session: Session, group: Group) -> Setlist:
    """Creates a repertoire folder with a piece before the first heading, then two headings.

    Only repertoire folders have a table of contents (#408).

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The folder.
    """
    folder = make_setlist(db_session, group, "Sommerfest")
    folder.kind = SetlistKind.REPERTOIRE
    folder.type = None
    db_session.commit()
    add_piece_entry(db_session, folder, make_score_set(db_session, group, "Eröffnung"))
    add_heading_entry(db_session, folder, "Märsche")
    add_piece_entry(db_session, folder, make_score_set(db_session, group, "Zephyr-Marsch"))
    add_piece_entry(db_session, folder, make_score_set(db_session, group, "Adler-Marsch"))
    add_heading_entry(db_session, folder, "Polkas")
    add_piece_entry(db_session, folder, make_score_set(db_session, group, "Musterhausener Polka"))
    return folder


def test_toc_sections_split_at_headings_in_setlist_order(setlist: Setlist) -> None:
    """Pieces before a heading form an untitled section, headings start new ones, order is kept."""
    assert toc_sections(setlist) == (
        TocSection(None, ("Eröffnung",)),
        TocSection("Märsche", ("Zephyr-Marsch", "Adler-Marsch")),
        TocSection("Polkas", ("Musterhausener Polka",)),
    )


def test_toc_sections_leave_out_headings_without_pieces(db_session: Session, group: Group) -> None:
    """A heading with no piece below it does not appear as a section."""
    folder = make_setlist(db_session, group, "Leer")
    add_heading_entry(db_session, folder, "Nichts")
    add_heading_entry(db_session, folder, "Etwas")
    add_piece_entry(db_session, folder, make_score_set(db_session, group, "Einziges Stück"))
    assert toc_sections(folder) == (TocSection("Etwas", ("Einziges Stück",)),)


def test_render_toc_is_a_pdf_with_all_texts() -> None:
    """The PDF has one A4 page showing heading, name, sections, pieces and the month."""
    toc = make_toc(
        sections=(
            TocSection(None, ("Eröffnung",)),
            TocSection("Märsche", ("Alpha", "Beta")),
        )
    )
    data = render_toc(toc)
    assert data.startswith(b"%PDF")
    with pymupdf.open(stream=data, filetype="pdf") as document:
        assert document.page_count == 1
        text = document[0].get_text()
    for expected in (
        "Inhaltsverzeichnis",
        "Frühjahrskonzert",
        "Eröffnung",
        "Märsche",
        "Alpha",
        "Beta",
        "Stand März 2026",
    ):
        assert expected in text
    assert "Seite 1 von" not in text


def test_render_toc_with_many_pieces_spans_pages_and_continues_section() -> None:
    """150 pieces in one section need several pages, with "(Fortsetzung)" and page numbers."""
    pieces = tuple(f"Stück {number:03d}" for number in range(150))
    pages = pdf_text(render_toc(make_toc(sections=(TocSection("Alles", pieces),))))
    assert len(pages) > 1
    text = "\n".join(pages)
    assert "Alles (Fortsetzung)" in text
    assert f"Seite 1 von {len(pages)}" in pages[0]
    assert f"Seite {len(pages)} von {len(pages)}" in pages[-1]
    assert "Stück 000" in text
    assert "Stück 149" in text


def test_render_toc_without_sections_gives_a_head_only_page() -> None:
    """An empty setlist still yields a valid PDF with the heading."""
    pages = pdf_text(render_toc(make_toc(sections=())))
    assert len(pages) == 1
    assert "Inhaltsverzeichnis" in pages[0]


def small_png() -> bytes:
    """Draws a tiny synthetic PNG to stand in for a group logo.

    :return: The PNG file.
    """
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 20), False)
    pixmap.set_rect(pixmap.irect, (200, 30, 30))
    return pixmap.tobytes("png")


def test_render_toc_with_a_rejected_heading_font_falls_back_to_inter() -> None:
    """Bytes PyMuPDF cannot open as a font still give a valid PDF with every text."""
    toc = make_toc(
        load_assets=lambda: TocAssets(logo=None, heading_font=b"not a font"),
        sections=(TocSection("Märsche", ("Alpha",)),),
    )
    data = render_toc(toc)
    assert data.startswith(b"%PDF")
    text = "\n".join(pdf_text(data))
    for expected in ("Inhaltsverzeichnis", "Frühjahrskonzert", "Märsche", "Alpha"):
        assert expected in text


def test_render_toc_with_heading_font_and_logo_draws_both() -> None:
    """A valid TrueType heading font and a PNG logo render: texts and an image on page 1."""
    toc = make_toc(
        load_assets=lambda: TocAssets(logo=small_png(), heading_font=font_buffer("bold")),
        sections=(TocSection("Märsche", ("Alpha",)),),
    )
    data = render_toc(toc)
    with pymupdf.open(stream=data, filetype="pdf") as document:
        page = document[0]
        text = page.get_text()
        assert page.get_images()
    for expected in ("Inhaltsverzeichnis", "Frühjahrskonzert", "Märsche", "Alpha"):
        assert expected in text


def test_short_heading_with_heading_font_is_not_shortened() -> None:
    """A section title that fits keeps its full text, without an ellipsis."""
    toc = make_toc(
        load_assets=lambda: TocAssets(logo=None, heading_font=font_buffer("bold")),
        sections=(TocSection("Polkas", ("Alpha",)),),
    )
    text = "\n".join(pdf_text(render_toc(toc)))
    assert "Polkas" in text
    assert "…" not in text


def test_hex_to_rgb_reads_a_colour() -> None:
    """``#ff8000`` becomes the matching RGB triple from 0 to 1."""
    assert hex_to_rgb("#ff8000") == (1.0, 128 / 255, 0.0)


@pytest.mark.parametrize("value", ["", "red", "#12", None], ids=["empty", "name", "short", "none"])
def test_hex_to_rgb_gives_black_for_no_colour(value: str | None) -> None:
    """A value that is no hex colour reads as black."""
    assert hex_to_rgb(value) == BLACK  # type: ignore[arg-type]


def test_heading_font_ttf_is_none_for_a_broken_font_file(
    settings: Settings, db_session: Session, group: Group
) -> None:
    """A stored heading font that fontTools cannot read gives ``None``, so Inter is used."""
    group.print_heading_font_path = "kaputt.woff2"
    db_session.commit()
    file_store(settings).write_bytes(group_asset_key(group, "kaputt.woff2"), b"not a font")
    assert heading_font_ttf(file_store(settings), group) is None


def test_heading_font_ttf_is_none_without_a_font(settings: Settings, group: Group) -> None:
    """A group without a heading font has nothing to read."""
    assert heading_font_ttf(file_store(settings), group) is None


def test_fingerprint_is_stable_for_equal_tocs() -> None:
    """Two equal tables have the same fingerprint, and it needs no asset loading."""

    def fail() -> TocAssets:
        """Fails when the assets are read.

        :raises AssertionError: Always.
        """
        raise AssertionError("fingerprint must not load assets")

    assert make_toc(load_assets=fail).fingerprint() == make_toc(load_assets=fail).fingerprint()


@pytest.mark.parametrize(
    "change",
    [
        {"name": "Herbstkonzert"},
        {"sections": (TocSection("Märsche", ("Alpha", "Gamma")),)},
        {"sections": (TocSection("Polkas", ("Alpha", "Beta")),)},
        {"as_of": date(2026, 4, 1)},
        {"color": (0.5, 0.1, 0.1)},
        {"asset_names": ("logo-neu.png", None)},
    ],
    ids=["name", "piece", "section-title", "month", "color", "asset-names"],
)
def test_fingerprint_changes_with_content(change: dict[str, object]) -> None:
    """Every field that changes the drawn table changes the fingerprint."""
    assert make_toc(**change).fingerprint() != make_toc().fingerprint()


def test_fingerprint_ignores_day_within_month() -> None:
    """Only the month of ``as_of`` counts, another day in it keeps the fingerprint."""
    assert make_toc(as_of=date(2026, 3, 31)).fingerprint() == make_toc().fingerprint()


def test_title_and_file_name() -> None:
    """Title is "Inhaltsverzeichnis <name>", the file name drops unsafe characters."""
    toc = make_toc(name="Sommer/Fest: 2026")
    assert toc.title == "Inhaltsverzeichnis Sommer/Fest: 2026"
    assert toc.file_name == "Inhaltsverzeichnis Sommer-Fest- 2026.pdf"
    assert make_toc().file_name == "Inhaltsverzeichnis Frühjahrskonzert.pdf"


def test_web_toc_pdf_for_member(
    client: TestClient, settings: Settings, member: User, setlist: Setlist
) -> None:
    """A member gets the PDF as a non-cached attachment with the pieces in it."""
    log_in(client, member, settings)
    response = client.get(f"/g/beispiel/setlists/{setlist.id}/toc.pdf")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"].startswith("attachment;")
    assert "no-store" in response.headers["cache-control"]
    text = "\n".join(pdf_text(response.content))
    assert "Sommerfest" in text
    assert "Zephyr-Marsch" in text
    assert "Polkas" in text


def test_web_toc_pdf_hidden_from_non_member(
    client: TestClient, settings: Settings, outsider: User, setlist: Setlist
) -> None:
    """A user outside the group gets 404."""
    log_in(client, outsider, settings)
    assert client.get(f"/g/beispiel/setlists/{setlist.id}/toc.pdf").status_code == 404


def test_web_toc_pdf_of_foreign_setlist_is_404(
    client: TestClient, settings: Settings, db_session: Session, member: User
) -> None:
    """A setlist of another group is not found through the own group's URL."""
    other = make_group(db_session, "muster", "Musterhausen")
    foreign = Setlist(group_id=other.id, name="Fremde Mappe", kind=SetlistKind.REPERTOIRE)
    db_session.add(foreign)
    db_session.commit()
    log_in(client, member, settings)
    assert client.get(f"/g/beispiel/setlists/{foreign.id}/toc.pdf").status_code == 404


def test_web_toc_pdf_for_app_admin_without_membership(
    client: TestClient, settings: Settings, db_session: Session, setlist: Setlist
) -> None:
    """The app admin gets the table of a folder without being a member."""
    admin = make_user(db_session, "Admin", is_admin=True)
    log_in(client, admin, settings)
    response = client.get(f"/g/beispiel/setlists/{setlist.id}/toc.pdf")
    assert response.status_code == 200
    assert "Sommerfest" in "\n".join(pdf_text(response.content))


def test_web_toc_pdf_is_rate_limited(
    settings: Settings, db_session: Session, member: User, setlist: Setlist
) -> None:
    """With ``toc=1/60`` the second request of a user answers 429."""
    application = own_app(
        settings, db_session, FakeIdp(), rate_limits_enabled=True, rate_limits="toc=1/60"
    )
    with TestClient(application) as limited:
        log_in(limited, member, settings)
        url = f"/g/beispiel/setlists/{setlist.id}/toc.pdf"
        answers = [limited.get(url).status_code for _ in range(2)]
    assert answers == [200, 429]


def test_detail_page_links_to_toc(
    client: TestClient, settings: Settings, member: User, setlist: Setlist
) -> None:
    """The detail page offers the table of contents to a plain member."""
    log_in(client, member, settings)
    response = client.get(f"/g/beispiel/setlists/{setlist.id}")
    assert response.status_code == 200
    assert f"/g/beispiel/setlists/{setlist.id}/toc.pdf" in response.text


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Connects the app to a fake identity provider.

    :param app: App under test.
    :param settings: Settings of the app.
    :return: The fake IdP.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


def auth(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the token header of a user.

    :param idp: Fake IdP that signs the token.
    :param user: User to act as.
    :return: Authorization header.
    """
    return bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))


def test_api_toc_for_member(
    client: TestClient, idp: FakeIdp, member: User, setlist: Setlist
) -> None:
    """A member with a bearer token gets the PDF."""
    response = anonymous(client).get(
        f"/api/v1/g/beispiel/setlists/{setlist.id}/toc", headers=auth(idp, member)
    )
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert "Zephyr-Marsch" in "\n".join(pdf_text(response.content))


def test_api_toc_hidden_from_non_member(
    client: TestClient, idp: FakeIdp, outsider: User, setlist: Setlist
) -> None:
    """A user outside the group gets 404."""
    response = anonymous(client).get(
        f"/api/v1/g/beispiel/setlists/{setlist.id}/toc", headers=auth(idp, outsider)
    )
    assert response.status_code == 404


def test_api_toc_of_foreign_setlist_is_404(
    client: TestClient, idp: FakeIdp, db_session: Session, member: User
) -> None:
    """A setlist of another group is not found through the own group's URL."""
    other = make_group(db_session, "muster", "Musterhausen")
    foreign = Setlist(group_id=other.id, name="Fremde Mappe", kind=SetlistKind.REPERTOIRE)
    db_session.add(foreign)
    db_session.commit()
    response = anonymous(client).get(
        f"/api/v1/g/beispiel/setlists/{foreign.id}/toc", headers=auth(idp, member)
    )
    assert response.status_code == 404


@pytest.fixture
def concert(db_session: Session, group: Group) -> Setlist:
    """Creates a concert setlist with one piece, which has no table of contents.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The concert setlist.
    """
    setlist = make_setlist(db_session, group, "Herbstkonzert")
    add_piece_entry(db_session, setlist, make_score_set(db_session, group, "Ouvertüre"))
    return setlist


def test_web_toc_pdf_of_concert_setlist_is_404(
    client: TestClient, settings: Settings, member: User, concert: Setlist
) -> None:
    """Only repertoire folders have a table of contents, a concert setlist answers 404."""
    log_in(client, member, settings)
    assert client.get(f"/g/beispiel/setlists/{concert.id}/toc.pdf").status_code == 404


def test_detail_page_of_concert_setlist_has_no_toc_link(
    client: TestClient, settings: Settings, member: User, concert: Setlist
) -> None:
    """The detail page of a concert setlist offers no table of contents."""
    log_in(client, member, settings)
    response = client.get(f"/g/beispiel/setlists/{concert.id}")
    assert response.status_code == 200
    assert "/toc.pdf" not in response.text


def test_api_toc_of_concert_setlist_is_404(
    client: TestClient, idp: FakeIdp, member: User, concert: Setlist
) -> None:
    """The API answers 404 for a setlist that is no repertoire folder."""
    response = anonymous(client).get(
        f"/api/v1/g/beispiel/setlists/{concert.id}/toc", headers=auth(idp, member)
    )
    assert response.status_code == 404
