# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the print view, public share links and the print design of a group."""

import io
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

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
from tutti.clock import today
from tutti.config import Settings
from tutti.filestore import LocalFileStore
from tutti.groups.design import store_logo
from tutti.models import Group, Role, ScoreSet, Setlist, User
from tutti.models.base import utc_now
from tutti.modules.noten.setlists.service import (
    grant_share,
    mark_played,
    revoke_share,
)
from tutti.storage import RejectedUploadError

PNG_HEADER = b"\x89PNG\r\n\x1a\n" + b"\0" * 32
SVG_WITH_SCRIPT = (
    b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg"><script>x()</script></svg>'
)


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with its full name for the print header.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt e.V.")


@pytest.fixture
def admin(db_session: Session, group: Group) -> User:
    """Creates the editor who runs the group, design included.

    :param db_session: Database session of the test.
    :param group: Group the objects belong to.
    :return: The editor.
    """
    user = make_user(db_session, "Ada")
    add_member(db_session, group, user, Role.EDITOR)
    return user


@pytest.fixture
def member(db_session: Session, group: Group) -> User:
    """Creates a plain member of the group.

    :param db_session: Database session of the test.
    :param group: Group the objects belong to.
    :return: The member.
    """
    user = make_user(db_session, "Max")
    add_member(db_session, group, user, Role.MEMBER)
    return user


@pytest.fixture
def score_set(db_session: Session, group: Group) -> ScoreSet:
    """Creates a score set with composer, arranger, duration and an internal archive number.

    :param db_session: Database session of the test.
    :param group: Group the objects belong to.
    :return: The score set.
    """
    score_set = make_score_set(
        db_session,
        group,
        "Böhmischer Traum",
        composer="Norbert Gälle",
        arranger="Franz Watz",
        archive_number="GEHEIM-7",
    )
    score_set.piece.duration_seconds = 200
    score_set.piece.publisher = "Musterverlag"
    score_set.piece.gema_work_number = "W-4711"
    db_session.commit()
    return score_set


@pytest.fixture
def setlist(db_session: Session, group: Group, score_set: ScoreSet) -> Setlist:
    """Creates a dated setlist with the piece, an internal note and a heading.

    :param db_session: Database session of the test.
    :param group: Group the objects belong to.
    :param score_set: Score set to put on the setlist.
    :return: The setlist.
    """
    setlist = make_setlist(
        db_session, group, "Frühjahrskonzert", event_date=date(2027, 4, 17), location="Stadthalle"
    )
    entry = add_piece_entry(db_session, setlist, score_set)
    entry.text = "Interne Bemerkung"
    add_heading_entry(db_session, setlist, "Pause")
    return setlist


def test_print_view_shows_the_setlist_for_members(
    client: TestClient, settings: Settings, setlist: Setlist, member: User
) -> None:
    """Members see all details including internal notes and archive numbers."""
    log_in(client, member, settings)

    page = client.get(f"/g/beispiel/setlists/{setlist.id}/print").text

    for expected in [
        "Stadtkapelle Beispielstadt e.V.",
        "Frühjahrskonzert",
        "17.04.2027",
        "Stadthalle",
        "Konzert",
        "Böhmischer Traum",
        "Norbert Gälle",
        "Arr. Franz Watz",
        "GEHEIM-7",
        "Pause",
        "Gesamtdauer 3:20",
    ]:
        assert expected in page
    # Pieces carry no comment of their own, older ones stay hidden
    assert "Interne Bemerkung" not in page


def test_print_view_links_group_design_and_a4_stylesheet(
    client: TestClient, settings: Settings, setlist: Setlist, member: User
) -> None:
    """The print view uses the group design and an A4 print stylesheet."""
    log_in(client, member, settings)

    page = client.get(f"/g/beispiel/setlists/{setlist.id}/print").text
    stylesheet = client.get("/static/css/print.css").text

    assert 'href="/g/beispiel/design.css"' in page
    assert "data-print-base" in page
    assert "size: A4" in stylesheet
    assert "@media print" in stylesheet


def test_stylesheets_pass_the_content_security_policy(
    client: TestClient, settings: Settings, setlist: Setlist, member: User
) -> None:
    """The page has no inline styles or handlers, which the CSP would block."""
    log_in(client, member, settings)

    page = client.get(f"/g/beispiel/setlists/{setlist.id}/print").text

    assert "<style" not in page
    assert " style=" not in page
    assert "onclick" not in page


def test_design_css_uses_the_group_settings(
    client: TestClient, settings: Settings, db_session: Session, group: Group, member: User
) -> None:
    """The design route renders the saved settings."""
    group.print_primary_color = "#112233"
    group.print_accent_color = "#445566"
    group.print_font = "sans"
    db_session.commit()
    log_in(client, member, settings)

    response = client.get("/g/beispiel/design.css")

    assert response.headers["content-type"].startswith("text/css")
    assert "--print-primary: #112233" in response.text
    assert "--print-accent: #445566" in response.text
    assert "Inter" in response.text


def test_share_link_works_without_login(
    client: TestClient, db_session: Session, setlist: Setlist
) -> None:
    """Anyone with the link can open the setlist."""
    grant_share(db_session, setlist, None)

    response = client.get(f"/s/{setlist.share_token}")

    assert response.status_code == 200
    assert "data-print-base" in response.text
    assert 'data-fit-columns="2"' in response.text
    assert "Böhmischer Traum" in response.text
    assert "Norbert Gälle" in response.text


def test_share_link_hides_internal_data_and_files(
    client: TestClient, db_session: Session, setlist: Setlist
) -> None:
    """The public view leaves out archive numbers, notes and links into the app."""
    grant_share(db_session, setlist, None)

    page = client.get(f"/s/{setlist.share_token}").text

    assert "GEHEIM-7" not in page
    assert "Interne Bemerkung" not in page
    assert "/files/" not in page
    assert "/g/" not in page
    assert "Zurück" not in page


def test_share_link_is_not_cached_and_keeps_token_private(
    client: TestClient, db_session: Session, setlist: Setlist
) -> None:
    """Revoking must take effect at once and the token must not leak via referrer or search."""
    grant_share(db_session, setlist, None)

    response = client.get(f"/s/{setlist.share_token}")

    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "noindex" in response.text


def test_unknown_share_token_gives_404(client: TestClient) -> None:
    """An unknown token shows the German error page."""
    response = client.get("/s/gibt-es-nicht")

    assert response.status_code == 404
    assert "nicht mehr gültig" in response.text


def test_revoked_link_stops_working_at_once(
    client: TestClient, db_session: Session, setlist: Setlist
) -> None:
    """After revoking, the page, design and logo all answer 404."""
    grant_share(db_session, setlist, None)
    token = setlist.share_token
    assert client.get(f"/s/{token}").status_code == 200

    revoke_share(db_session, setlist)

    assert client.get(f"/s/{token}").status_code == 404
    assert client.get(f"/s/{token}/design.css").status_code == 404
    assert client.get(f"/s/{token}/logo").status_code == 404


def test_new_link_replaces_the_old_one(
    client: TestClient, db_session: Session, setlist: Setlist
) -> None:
    """Creating a new link invalidates the previous one."""
    grant_share(db_session, setlist, None)
    old_token = setlist.share_token

    grant_share(db_session, setlist, None)

    assert setlist.share_token != old_token
    assert client.get(f"/s/{old_token}").status_code == 404
    assert client.get(f"/s/{setlist.share_token}").status_code == 200


def test_expired_link_stops_working(
    client: TestClient, db_session: Session, setlist: Setlist
) -> None:
    """A link past its expiry answers 404."""
    grant_share(db_session, setlist, None)
    setlist.share_expires_at = utc_now() - timedelta(seconds=1)
    db_session.commit()

    assert client.get(f"/s/{setlist.share_token}").status_code == 404


def test_link_is_valid_through_the_chosen_day(
    client: TestClient, db_session: Session, setlist: Setlist
) -> None:
    """The link works until the end of its last day.

    The day counts in the local time zone of the installation (``TZ``, #36, #307): between local
    midnight and midnight UTC the two days differ.
    """
    grant_share(db_session, setlist, today())

    assert client.get(f"/s/{setlist.share_token}").status_code == 200


def test_link_of_played_setlist_shows_the_snapshot(
    client: TestClient, db_session: Session, setlist: Setlist, score_set: ScoreSet
) -> None:
    """The public view of a played setlist shows the frozen data."""
    mark_played(db_session, setlist)
    grant_share(db_session, setlist, None)
    score_set.piece.title = "Später geändert"
    db_session.commit()

    page = client.get(f"/s/{setlist.share_token}").text

    assert "Böhmischer Traum" in page
    assert "Später geändert" not in page


def test_editor_creates_and_revokes_link_in_the_app(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    setlist: Setlist,
) -> None:
    """Editors can create a link with expiry date and revoke it again."""
    editor = make_user(db_session, "Edda")
    add_member(db_session, group, editor, Role.EDITOR)
    log_in(client, editor, settings)
    base = f"/g/beispiel/setlists/{setlist.id}"

    page = client.post(f"{base}/share", data={"expires_on": "2030-01-31"}).text

    db_session.refresh(setlist)
    assert f"/s/{setlist.share_token}" in page
    assert "Gültig bis 31.01.2030" in page

    page = client.post(f"{base}/share/revoke").text

    db_session.refresh(setlist)
    assert setlist.share_token is None
    assert "Link erzeugen" in page


def test_member_sees_no_share_link(
    client: TestClient, settings: Settings, db_session: Session, setlist: Setlist, member: User
) -> None:
    """Members get the print view but not the share link."""
    grant_share(db_session, setlist, None)
    log_in(client, member, settings)

    page = client.get(f"/g/beispiel/setlists/{setlist.id}").text

    assert setlist.share_token not in page
    assert "Druckansicht" in page


def test_admin_saves_design(
    client: TestClient, settings: Settings, db_session: Session, group: Group, admin: User
) -> None:
    """Admins can change the name and the print design."""
    log_in(client, admin, settings)

    response = client.post(
        "/g/beispiel/admin/settings",
        data={
            "name": "Stadtkapelle Beispielstadt",
            "print_primary_color": "#102030",
            "print_accent_color": "#a0b0c0",
            "print_font": "classic",
        },
        follow_redirects=False,
    )

    db_session.refresh(group)
    assert response.status_code == 303
    assert group.name == "Stadtkapelle Beispielstadt"
    assert group.print_accent_color == "#a0b0c0"
    assert group.print_font == "classic"


@pytest.mark.parametrize(
    "changes",
    [
        {"print_primary_color": "#000;}body{display:none"},
        {"print_accent_color": "red"},
        {"print_font": "comic-sans"},
        {"name": "   "},
    ],
    ids=["css-injection", "named-color", "unknown-font", "blank-name"],
)
def test_invalid_design_is_rejected(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    admin: User,
    changes: dict[str, str],
) -> None:
    """Invalid colors, fonts and names are rejected and nothing is saved.

    :param changes: Form fields that override a valid design.
    """
    log_in(client, admin, settings)
    form = {
        "name": "Beispiel",
        "print_primary_color": "#102030",
        "print_accent_color": "#a0b0c0",
        "print_font": "serif",
        **changes,
    }

    response = client.post("/g/beispiel/admin/settings", data=form)

    db_session.refresh(group)
    assert response.status_code == 400
    assert group.name == "Stadtkapelle Beispielstadt e.V."
    assert group.print_primary_color == "#1c1917"


def upload_logo(client: TestClient, content: bytes, filename: str = "logo.png") -> object:
    """Uploads a logo like the settings form does.

    :param client: Logged-in admin client.
    :param content: File content.
    :param filename: Client file name.
    :return: Response of the upload, without following the redirect.
    """
    return client.post(
        "/g/beispiel/admin/settings/logo",
        files={"logo": (filename, content)},
        follow_redirects=False,
    )


def logos_on_disk(settings: Settings, group: Group) -> list[Path]:
    """Lists the logo files stored for a group.

    :param settings: Settings with the data directory.
    :param group: Group whose logos are listed.
    :return: Sorted paths, empty when the directory does not exist.
    """
    directory = settings.data_dir / str(group.id)
    return sorted(directory.glob("logo-*")) if directory.exists() else []


def test_admin_uploads_logo(
    client: TestClient, settings: Settings, db_session: Session, group: Group, admin: User
) -> None:
    """An uploaded logo is served with its detected type."""
    log_in(client, admin, settings)

    response = upload_logo(client, PNG_HEADER)

    db_session.refresh(group)
    logo = client.get("/g/beispiel/logo")
    assert response.status_code == 303
    assert group.logo_path.endswith(".png")
    assert logo.headers["content-type"] == "image/png"
    assert logo.content == PNG_HEADER


def test_new_logo_replaces_the_old_file(
    client: TestClient, settings: Settings, db_session: Session, group: Group, admin: User
) -> None:
    """A new logo deletes the previous file."""
    log_in(client, admin, settings)

    upload_logo(client, PNG_HEADER)
    upload_logo(client, b"\xff\xd8\xff\xe0" + b"\0" * 32)

    db_session.refresh(group)
    assert [path.name for path in logos_on_disk(settings, group)] == [group.logo_path]
    assert group.logo_path.endswith(".jpg")


def test_svg_logo_cannot_run_scripts_when_opened_directly(
    client: TestClient, settings: Settings, admin: User
) -> None:
    """SVG logos are served sandboxed, so embedded scripts do not run."""
    log_in(client, admin, settings)
    upload_logo(client, SVG_WITH_SCRIPT, "logo.svg")

    response = client.get("/g/beispiel/logo")

    assert response.headers["content-type"].startswith("image/svg+xml")
    assert "sandbox" in response.headers["content-security-policy"]
    assert response.headers["x-content-type-options"] == "nosniff"


def test_logo_of_wrong_type_is_rejected(
    client: TestClient, settings: Settings, group: Group, admin: User
) -> None:
    """Files that are no image are rejected and not stored."""
    log_in(client, admin, settings)

    response = upload_logo(client, b"#!/bin/sh\nnur Text")

    assert response.status_code == 400
    assert "SVG-, PNG-, JPEG- oder WebP" in response.text
    assert logos_on_disk(settings, group) == []


def test_logo_over_two_megabytes_is_rejected(tmp_path: Path) -> None:
    """Logos over the size limit are rejected before anything is written.

    :param tmp_path: Temporary directory from pytest.
    """
    with pytest.raises(RejectedUploadError, match="zu groß"):
        store_logo(
            io.BytesIO(PNG_HEADER + b"\0" * (2 * 1024 * 1024)), LocalFileStore(tmp_path), "g"
        )

    assert list(tmp_path.iterdir()) == []


def test_logo_can_be_removed(
    client: TestClient, settings: Settings, db_session: Session, group: Group, admin: User
) -> None:
    """Removing the logo deletes the file and the route answers 404."""
    log_in(client, admin, settings)
    upload_logo(client, PNG_HEADER)

    client.post("/g/beispiel/admin/settings/logo/delete")

    db_session.refresh(group)
    assert group.logo_path is None
    assert logos_on_disk(settings, group) == []
    assert client.get("/g/beispiel/logo").status_code == 404


def test_group_without_logo_prints_without_image(
    client: TestClient, db_session: Session, setlist: Setlist
) -> None:
    """Without logo the print view has no image."""
    grant_share(db_session, setlist, None)

    assert "<img" not in client.get(f"/s/{setlist.share_token}").text
    assert client.get(f"/s/{setlist.share_token}/logo").status_code == 404


def test_share_link_serves_logo_and_design_without_login(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    setlist: Setlist,
    admin: User,
) -> None:
    """The public view loads logo and design through its own token routes."""
    log_in(client, admin, settings)
    upload_logo(client, PNG_HEADER)
    grant_share(db_session, setlist, None)
    client.cookies.clear()

    page = client.get(f"/s/{setlist.share_token}").text
    logo = client.get(f"/s/{setlist.share_token}/logo")
    design = client.get(f"/s/{setlist.share_token}/design.css")

    assert f'src="/s/{setlist.share_token}/logo"' in page
    assert logo.content == PNG_HEADER
    assert "--print-accent" in design.text


def print_page(client: TestClient, setlist: Setlist, query: str = "") -> str:
    """Fetches the print view of a setlist of the test group.

    :param client: Logged-in test client.
    :param setlist: Setlist to print.
    :param query: Query string without the leading question mark.
    :return: HTML of the print view.
    """
    return client.get(f"/g/beispiel/setlists/{setlist.id}/print?{query}").text


def test_musician_variant_is_a_plain_list(
    client: TestClient, settings: Settings, setlist: Setlist, member: User
) -> None:
    """For the stage only numbers and titles are printed, nothing else."""
    log_in(client, member, settings)

    page = print_page(client, setlist, "variante=musiker")

    assert "Böhmischer Traum" in page
    for hidden in ["Norbert Gälle", "GEHEIM-7", "Musterverlag", "W-4711", "Gesamtdauer", "3:20"]:
        assert hidden not in page


def test_organizer_variant_shows_duration_and_archive_number(
    client: TestClient, settings: Settings, setlist: Setlist, member: User
) -> None:
    """The organizers get duration, total and archive number, but no GEMA data."""
    log_in(client, member, settings)

    page = print_page(client, setlist, "variante=orga")

    for expected in ["GEHEIM-7", "3:20", "Gesamtdauer 3:20", "Norbert Gälle"]:
        assert expected in page
    assert "Musterverlag" not in page
    assert "W-4711" not in page


def test_gema_variant_shows_composer_publisher_and_work_number(
    client: TestClient, settings: Settings, setlist: Setlist, member: User
) -> None:
    """GEMA needs composer, arranger, publisher and work number, not the internal archive."""
    log_in(client, member, settings)

    page = print_page(client, setlist, "variante=gema")

    for expected in ["Norbert Gälle", "Arr. Franz Watz", "Musterverlag", "W-4711", "3:20"]:
        assert expected in page
    assert "GEHEIM-7" not in page


def test_unknown_variant_falls_back_to_the_default(
    client: TestClient, settings: Settings, setlist: Setlist, member: User
) -> None:
    """A hand-edited address never breaks the page; the default shows what it did before."""
    log_in(client, member, settings)

    assert print_page(client, setlist, "variante=quatsch") == print_page(client, setlist)
    assert "GEHEIM-7" in print_page(client, setlist, "variante=quatsch")


def test_ticked_columns_override_the_variant(
    client: TestClient, settings: Settings, setlist: Setlist, member: User
) -> None:
    """With the column form only the ticked columns are shown, unknown keys are ignored."""
    log_in(client, member, settings)

    page = print_page(client, setlist, "anpassen=1&spalten=duration&spalten=unfug")

    assert "3:20" in page
    for hidden in ["Norbert Gälle", "GEHEIM-7", "Musterverlag", "W-4711"]:
        assert hidden not in page


def test_form_without_any_tick_prints_only_numbers_and_titles(
    client: TestClient, settings: Settings, setlist: Setlist, member: User
) -> None:
    """Unticking everything is a valid choice and must not fall back to the default."""
    log_in(client, member, settings)

    page = print_page(client, setlist, "anpassen=1")

    assert "Böhmischer Traum" in page
    assert "GEHEIM-7" not in page
    assert "3:20" not in page


def test_heading_rows_span_all_shown_columns(
    client: TestClient, settings: Settings, setlist: Setlist, member: User
) -> None:
    """The heading row covers number, title and every optional column."""
    log_in(client, member, settings)

    assert 'colspan="2"' in print_page(client, setlist, "variante=musiker")
    assert 'colspan="4"' in print_page(client, setlist, "variante=orga")
    assert 'colspan="5"' in print_page(client, setlist, "variante=gema")


def test_share_link_ignores_the_variant_query(
    client: TestClient, db_session: Session, setlist: Setlist
) -> None:
    """The public link never shows more than before, whatever the address asks for."""
    grant_share(db_session, setlist, None)

    page = client.get(
        f"/s/{setlist.share_token}?variante=gema&anpassen=1&spalten=archive_number"
    ).text

    assert "GEHEIM-7" not in page
    assert "Musterverlag" not in page
    assert "W-4711" not in page
    assert "3:20" in page


def test_print_script_fits_long_setlists_on_one_a4_page() -> None:
    """The script scales the sheet to the printable height of A4 before it prints."""
    script = (Path(__file__).parent.parent / "src/tutti/static/js/print.js").read_text()
    stylesheet = (Path(__file__).parent.parent / "src/tutti/static/css/print.css").read_text()

    assert 'PRINTABLE_HEIGHT = "263mm"' in script
    assert '"beforeprint"' in script
    assert "zoom: var(--fit-zoom, 1);" in stylesheet


def test_logo_sits_in_the_top_right_corner_of_the_print_header() -> None:
    """The stylesheet puts the logo behind the text and pushes it to the right edge.

    Print, share link and the design preview in the settings share ``print.css``.
    """
    css = (Path(__file__).parent.parent / "src/tutti/static/css/print.css").read_text()
    header_image_rule = css.split(".sheet-header img {")[1].split("}")[0]
    assert "order: 2;" in header_image_rule
    assert "margin-left: auto;" in header_image_rule
    assert "align-self: flex-start;" in header_image_rule


def test_narrow_tables_are_marked_for_two_columns(
    client: TestClient, settings: Settings, setlist: Setlist, member: User
) -> None:
    """Only title plus at most one short column may print in two columns (#852)."""
    log_in(client, member, settings)

    assert 'data-fit-columns="2"' in print_page(client, setlist, "variante=musiker")
    assert 'data-fit-columns="2"' in print_page(client, setlist, "anpassen=1&spalten=")
    assert 'data-fit-columns="2"' in print_page(client, setlist, "anpassen=1&spalten=duration")
    assert 'data-fit-columns="2"' in print_page(
        client, setlist, "anpassen=1&spalten=archive_number"
    )
    assert 'data-fit-columns="2"' not in print_page(client, setlist, "variante=orga")
    assert 'data-fit-columns="2"' not in print_page(client, setlist, "variante=gema")
    assert 'data-fit-columns="2"' not in print_page(client, setlist, "anpassen=1&spalten=musical")
    assert 'data-fit-columns="2"' not in print_page(client, setlist, "variante=musiker&aufnahmen=1")


def test_print_view_gives_the_printable_width_to_measure_at(
    client: TestClient, settings: Settings, setlist: Setlist, member: User
) -> None:
    """print.js measures at 210 mm minus the @page margins, whatever the window width is (#852)."""
    log_in(client, member, settings)

    assert 'data-fit-width="178mm"' in print_page(client, setlist, "variante=orga")


def test_print_view_shows_section_durations_in_the_duration_column(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    setlist: Setlist,
    member: User,
) -> None:
    """The heading row carries the sum of its pieces when the duration column is printed (#995)."""
    second = make_score_set(db_session, group, "Polka")
    second.piece.duration_seconds = 100
    add_piece_entry(db_session, setlist, second)
    log_in(client, member, settings)

    page = client.get(f"/g/beispiel/setlists/{setlist.id}/print").text

    assert '<span class="section-time">1:40</span>' in page
    assert "setlist_heading" not in page
