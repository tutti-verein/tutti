# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the heading font of the print design: upload, conversion, delivery, share link."""

import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_setlist, make_user
from tests.fonts import PREVIEW_AND_PRINT, RESTRICTED, font_bytes
from tests.helpers import log_in
from tutti.config import Settings
from tutti.filestore import LocalFileStore
from tutti.groups.design import (
    MAX_FONT_BYTES,
    MAX_FONT_NAME_LENGTH,
    design_css,
    store_heading_font,
)
from tutti.models import Group, Role, User
from tutti.modules.noten.setlists.service import grant_share, revoke_share
from tutti.storage import RejectedUploadError

STATIC_CSS = Path(__file__).parent.parent / "src/tutti/static/css"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel``.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt e.V.")


@pytest.fixture
def editor(db_session: Session, group: Group) -> User:
    """Creates the editor who may change the print design.

    :param db_session: Database session of the test.
    :param group: Group the user belongs to.
    :return: The editor.
    """
    user = make_user(db_session, "Ada")
    add_member(db_session, group, user, Role.EDITOR)
    return user


@pytest.fixture
def member(db_session: Session, group: Group) -> User:
    """Creates a plain member.

    :param db_session: Database session of the test.
    :param group: Group the user belongs to.
    :return: The member.
    """
    user = make_user(db_session, "Max")
    add_member(db_session, group, user, Role.MEMBER)
    return user


def upload_font(client: TestClient, content: bytes, filename: str = "schrift.ttf") -> object:
    """Uploads a font like the settings form does.

    :param client: Logged-in editor client.
    :param content: File content.
    :param filename: Client file name, the server must not trust it.
    :return: Response of the upload, without following the redirect.
    """
    return client.post(
        "/g/beispiel/admin/settings/heading-font",
        files={"heading_font": (filename, content)},
        follow_redirects=False,
    )


def stored_files(settings: Settings, group: Group) -> list[Path]:
    """Lists everything in the data directory of the group.

    :param settings: Settings with the data directory.
    :param group: Group whose files are listed.
    :return: Sorted paths, empty when the directory does not exist.
    """
    directory = settings.data_dir / str(group.id)
    return sorted(directory.iterdir()) if directory.exists() else []


@pytest.fixture
def editor_client(client: TestClient, settings: Settings, editor: User, group: Group) -> TestClient:
    """Logs the test client in as the editor of ``beispiel``.

    :param client: Test client of the app.
    :param settings: Settings of the app under test.
    :param editor: Editor to act as.
    :param group: Group of the editor, created before the login.
    :return: The logged-in client.
    """
    log_in(client, editor, settings)
    return client


@pytest.mark.parametrize("flavor", ["ttf", "otf", "woff", "woff2"])
def test_every_accepted_format_is_stored_as_woff2(
    flavor: str,
    editor_client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
) -> None:
    """The file is judged by its content and always written anew as WOFF2.

    :param flavor: File format of the upload.
    """
    # The name lies on purpose: only the content counts
    response = upload_font(editor_client, font_bytes(flavor), "falsch.png")

    db_session.refresh(group)
    files = stored_files(settings, group)
    assert response.status_code == 303
    assert group.print_heading_font_path is not None
    assert group.print_heading_font_path.endswith(".woff2")
    assert [path.name for path in files] == [group.print_heading_font_path]
    assert files[0].read_bytes()[:4] == b"wOF2"


def test_new_upload_replaces_the_previous_font(
    editor_client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Only one font file stays on disk."""
    upload_font(editor_client, font_bytes("ttf"))
    db_session.refresh(group)
    first = group.print_heading_font_path

    upload_font(editor_client, font_bytes("otf"))

    db_session.refresh(group)
    assert group.print_heading_font_path != first
    assert [path.name for path in stored_files(settings, group)] == [group.print_heading_font_path]


def test_file_that_is_no_font_is_rejected(
    editor_client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A text file named like a font gives a clear message and stores nothing."""
    response = upload_font(editor_client, b"Das ist keine Schrift", "schrift.woff2")

    db_session.refresh(group)
    assert response.status_code == 400
    assert "keine gültige Schrift" in response.text
    assert group.print_heading_font_path is None
    assert stored_files(settings, group) == []


def test_font_over_two_megabytes_is_rejected(tmp_path: Path) -> None:
    """The size limit applies before anything is parsed (the upload limit of the app is higher)."""
    with pytest.raises(RejectedUploadError, match="zu groß"):
        store_heading_font(io.BytesIO(b"\0" * (MAX_FONT_BYTES + 1)), LocalFileStore(tmp_path), "g")

    assert list(tmp_path.iterdir()) == []


def test_font_that_unpacks_to_too_much_is_rejected(
    editor_client: TestClient, monkeypatch: pytest.MonkeyPatch, group: Group
) -> None:
    """A small WOFF2 file must not unpack to an unreasonable size."""
    monkeypatch.setattr("tutti.groups.design.MAX_FONT_UNPACKED_BYTES", 10)

    response = upload_font(editor_client, font_bytes("woff2"))

    assert response.status_code == 400
    assert "keine gültige Schrift" in response.text


def test_font_with_restricted_license_is_rejected(
    editor_client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The vendor forbids embedding (fsType Restricted), so the upload is refused."""
    response = upload_font(editor_client, font_bytes("ttf", fs_type=RESTRICTED))

    db_session.refresh(group)
    assert response.status_code == 400
    assert "Restricted" in response.text
    assert group.print_heading_font_path is None
    assert stored_files(settings, group) == []


def test_font_that_allows_preview_and_print_is_accepted(
    editor_client: TestClient, db_session: Session, group: Group
) -> None:
    """Only the Restricted bit blocks a font, printing is what the group does."""
    response = upload_font(editor_client, font_bytes("ttf", fs_type=PREVIEW_AND_PRINT))

    db_session.refresh(group)
    assert response.status_code == 303
    assert group.print_heading_font_path is not None


def test_design_css_declares_the_font_only_with_an_upload(
    editor_client: TestClient, group: Group
) -> None:
    """Without a font the headings use the print font, with one the font face comes first."""
    before = editor_client.get("/g/beispiel/design.css").text
    upload_font(editor_client, font_bytes("ttf"))
    after = editor_client.get("/g/beispiel/design.css").text

    assert "@font-face" not in before
    assert "--print-heading-font: var(--print-font);" in before
    assert '@font-face {\n  font-family: "Tutti Heading";' in after
    assert 'url("/g/beispiel/heading-font")' in after
    assert '--print-heading-font: "Tutti Heading", var(--print-font);' in after


def test_design_css_function_names_the_url_of_the_caller(group: Group) -> None:
    """The share link and the group have different addresses for the same font."""
    css = design_css(group, "/s/abc/heading-font")

    assert 'url("/s/abc/heading-font")' in css


def test_member_gets_the_font_with_etag_and_revalidation(
    client: TestClient,
    settings: Settings,
    editor_client: TestClient,
    member: User,
) -> None:
    """The print view of every member loads the font; an unchanged font answers 304."""
    upload_font(editor_client, font_bytes("woff"))
    log_in(client, member, settings)

    response = client.get("/g/beispiel/heading-font")
    again = client.get(
        "/g/beispiel/heading-font", headers={"If-None-Match": response.headers["etag"]}
    )

    assert response.status_code == 200
    assert response.headers["content-type"] == "font/woff2"
    assert response.headers["cache-control"] == "no-cache"
    assert response.content[:4] == b"wOF2"
    assert again.status_code == 304


def test_member_cannot_change_the_font(
    client: TestClient, settings: Settings, member: User, group: Group
) -> None:
    """Uploading and removing is for editors."""
    log_in(client, member, settings)

    upload = upload_font(client, font_bytes("ttf"))
    removal = client.post("/g/beispiel/admin/settings/heading-font/delete")

    assert upload.status_code == 403
    assert removal.status_code == 403


def test_outsider_gets_404_for_the_font_of_another_group(
    client: TestClient,
    settings: Settings,
    editor_client: TestClient,
    db_session: Session,
) -> None:
    """The font is reachable only through the membership in its group."""
    upload_font(editor_client, font_bytes("ttf"))
    other = make_group(db_session, "fremd")
    outsider = make_user(db_session, "Eva")
    add_member(db_session, other, outsider, Role.EDITOR)
    log_in(client, outsider, settings)

    assert client.get("/g/beispiel/heading-font").status_code == 404


def test_group_without_font_answers_404(editor_client: TestClient) -> None:
    """No font, no file."""
    assert editor_client.get("/g/beispiel/heading-font").status_code == 404


def test_removing_the_font_restores_the_headings(
    editor_client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The file is deleted and the design falls back to the print font."""
    upload_font(editor_client, font_bytes("ttf"))

    response = editor_client.post(
        "/g/beispiel/admin/settings/heading-font/delete", follow_redirects=False
    )

    db_session.refresh(group)
    assert response.status_code == 303
    assert group.print_heading_font_path is None
    assert stored_files(settings, group) == []
    assert editor_client.get("/g/beispiel/heading-font").status_code == 404
    assert "@font-face" not in editor_client.get("/g/beispiel/design.css").text


def test_share_link_serves_the_font_without_caching(
    client: TestClient,
    editor_client: TestClient,
    db_session: Session,
    group: Group,
) -> None:
    """The public print view loads the font through its own address, revoking ends it at once."""
    upload_font(editor_client, font_bytes("ttf"))
    setlist = make_setlist(db_session, group)
    grant_share(db_session, setlist, None)
    token = setlist.share_token
    editor_client.cookies.clear()

    css = client.get(f"/s/{token}/design.css").text
    font = client.get(f"/s/{token}/heading-font")
    revoke_share(db_session, setlist)

    assert f'url("/s/{token}/heading-font")' in css
    assert font.status_code == 200
    assert font.content[:4] == b"wOF2"
    assert font.headers["cache-control"] == "no-store"
    assert client.get(f"/s/{token}/heading-font").status_code == 404


def test_share_link_without_font_answers_404(
    client: TestClient, db_session: Session, group: Group
) -> None:
    """A group without a heading font has nothing to serve on the share link either."""
    setlist = make_setlist(db_session, group)
    grant_share(db_session, setlist, None)

    assert client.get(f"/s/{setlist.share_token}/heading-font").status_code == 404


def test_interface_never_uses_the_heading_font(editor_client: TestClient, group: Group) -> None:
    """The font is for print view and share link only, the pages of the app stay as they are."""
    upload_font(editor_client, font_bytes("ttf"))

    overview = editor_client.get("/g/beispiel").text
    settings_page = editor_client.get("/g/beispiel/admin/settings").text

    assert "Tutti Heading" not in overview
    assert "Tutti Heading" not in settings_page
    assert 'href="/g/beispiel/design.css"' not in overview
    assert "print-heading-font" not in (STATIC_CSS / "layout.css").read_text()


def test_print_stylesheet_applies_the_font_to_the_right_elements() -> None:
    """Group name, title and table head use the heading font, the body keeps the print font."""
    css = (STATIC_CSS / "print.css").read_text()

    assert (
        ".group-name,\nh1,\nth {\n  font-family: var(--print-heading-font, var(--print-font));"
        in css
    )
    assert "font-family: var(--print-font);" in css


def test_settings_page_names_the_license_and_the_formats(editor_client: TestClient) -> None:
    """The form tells what is accepted and warns about the license."""
    page = editor_client.get("/g/beispiel/admin/settings").text

    assert 'accept=".woff2,.woff,.ttf,.otf"' in page
    assert "einbetten darfst" in page
    assert "Originaldatei bleibt nicht erhalten" in page


def test_settings_show_the_name_of_the_font_and_a_sample(
    editor_client: TestClient, db_session: Session, group: Group
) -> None:
    """After the upload the settings name the font and embed a sample, like the logo preview."""
    before = editor_client.get("/g/beispiel/admin/settings").text
    upload_font(editor_client, font_bytes("ttf", family="Trajan Test"), "irgendwas.ttf")
    after = editor_client.get("/g/beispiel/admin/settings").text

    db_session.refresh(group)
    assert group.print_heading_font_name == "Trajan Test"
    assert "font-sample" not in before
    assert "In Benutzung" in after
    assert "Trajan Test" in after
    assert 'src="/g/beispiel/admin/settings/font-sample"' in after
    # The font itself never appears in the page, only in the frame
    assert "Tutti Heading" not in after


def test_font_without_a_name_is_shown_by_its_file_name(
    editor_client: TestClient, db_session: Session, group: Group
) -> None:
    """A font that names itself nowhere falls back to the name of the uploaded file."""
    upload_font(editor_client, font_bytes("ttf", named=False), "Meine Vereinsschrift.ttf")

    db_session.refresh(group)
    assert group.print_heading_font_name == "Meine Vereinsschrift"


def test_font_name_is_cleaned_and_cut(
    editor_client: TestClient, db_session: Session, group: Group
) -> None:
    """Control characters and a very long name cannot reach the page."""
    family = "Bad\x07  Name\nHere" + "x" * 300
    upload_font(editor_client, font_bytes("ttf", family=family))

    db_session.refresh(group)
    assert "\x07" not in group.print_heading_font_name
    assert "\n" not in group.print_heading_font_name
    assert group.print_heading_font_name.startswith("Bad Name Herexxx")
    assert len(group.print_heading_font_name) <= MAX_FONT_NAME_LENGTH


def test_font_name_is_escaped_in_the_page(
    editor_client: TestClient, db_session: Session, group: Group
) -> None:
    """A name with markup is shown as text."""
    upload_font(editor_client, font_bytes("ttf", family="<b>Fett</b>"))

    page = editor_client.get("/g/beispiel/admin/settings").text

    assert "&lt;b&gt;Fett&lt;/b&gt;" in page
    assert "<b>Fett</b>" not in page


def test_removing_the_font_removes_its_name_and_sample(
    editor_client: TestClient, db_session: Session, group: Group
) -> None:
    """Nothing of the font stays on the settings page after the removal."""
    upload_font(editor_client, font_bytes("ttf", family="Trajan Test"))

    editor_client.post("/g/beispiel/admin/settings/heading-font/delete")

    db_session.refresh(group)
    page = editor_client.get("/g/beispiel/admin/settings").text
    assert group.print_heading_font_name is None
    assert "Trajan Test" not in page
    assert "font-sample" not in page


def test_font_sample_frame_uses_the_design_of_the_group(
    editor_client: TestClient, settings: Settings, member: User
) -> None:
    """The sample is a page of its own with the print stylesheets and the design, not cached."""
    upload_font(editor_client, font_bytes("ttf"))

    response = editor_client.get("/g/beispiel/admin/settings/font-sample")

    assert response.status_code == 200
    assert "/g/beispiel/design.css" in response.text
    assert "css/print.css" in response.text
    assert "Stadtkapelle Beispielstadt e.V." in response.text
    assert "ABCDEFGHIJKLM" in response.text
    assert response.headers["cache-control"] == "no-cache"
    log_in(editor_client, member, settings)
    assert editor_client.get("/g/beispiel/admin/settings/font-sample").status_code == 403


def test_previews_and_design_are_not_cached(editor_client: TestClient) -> None:
    """After an upload the browser must not show an old design, the previews ask each time."""
    for path in (
        "/g/beispiel/admin/settings/preview",
        "/g/beispiel/admin/settings/font-sample",
        "/g/beispiel/design.css",
    ):
        assert editor_client.get(path).headers["cache-control"] == "no-cache", path
