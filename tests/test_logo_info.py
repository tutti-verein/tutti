# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for what Tutti knows about the uploaded group logo (#743).

Covered: name, time and uploader stored on upload and cleared on delete, and ``logo_info`` for
PNG, JPEG, SVG (viewBox, width/height) and a logo uploaded before the data was kept.
"""

import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy.orm import Session

from tests.helpers import log_in
from tests.test_setlist_print import admin, group, upload_logo  # noqa: F401
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.groups.design import clean_logo_name, logo_info
from tutti.models import Group, User
from tutti.print_design import PRINT_CHECK_VERSION, print_failed_name, print_logo_name

SVG_VIEWBOX = (
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120.4 60">'
    b'<rect width="10" height="10"/></svg>'
)
SVG_SIZED = (
    b'<svg xmlns="http://www.w3.org/2000/svg" width="40px" height="20" viewBox="0 0 400 200">'
    b'<rect width="10" height="10"/></svg>'
)


def image_bytes(kind: str, size: tuple[int, int]) -> bytes:
    """Draws a synthetic image.

    :param kind: Pillow format name, ``PNG`` or ``JPEG``.
    :param size: Width and height.
    :return: The encoded image.
    """
    buffer = io.BytesIO()
    Image.new("RGB", size, (200, 30, 30)).save(buffer, format=kind)
    return buffer.getvalue()


def test_upload_stores_name_time_and_uploader_and_delete_clears_them(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,  # noqa: F811
    admin: User,  # noqa: F811
) -> None:
    """The upload keeps the cleaned file name, the time and the uploader; removing clears all."""
    log_in(client, admin, settings)

    upload_logo(client, image_bytes("PNG", (8, 4)), "C:\\fakepath\\Kapelle Logo.png")

    db_session.refresh(group)
    assert group.logo_original_name == "Kapelle Logo.png"
    assert group.logo_uploaded_at is not None
    assert group.logo_uploaded_by_id == admin.id

    client.post("/g/beispiel/admin/settings/logo/delete", follow_redirects=False)
    db_session.refresh(group)
    assert group.logo_path is None
    assert group.logo_original_name is None
    assert group.logo_uploaded_at is None
    assert group.logo_uploaded_by_id is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("../../etc/passwd", "passwd"), ("a\x00b\nc.png", "ab c.png"), ("", None), (None, None)],
)
def test_clean_logo_name(raw: str | None, expected: str | None) -> None:
    """Only the base name survives, control characters go, nothing usable gives ``None``."""
    assert clean_logo_name(raw) == expected


def test_logo_info_without_logo_is_none(settings: Settings, group: Group) -> None:  # noqa: F811
    """A group without logo has no info."""
    assert logo_info(file_store(settings), group) is None


@pytest.mark.parametrize(
    ("kind", "filename", "label"), [("PNG", "a.png", "PNG"), ("JPEG", "a.jpg", "JPEG")]
)
def test_logo_info_for_raster_logos(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,  # noqa: F811
    admin: User,  # noqa: F811
    kind: str,
    filename: str,
    label: str,
) -> None:
    """A raster logo shows format, size, pixels, upload data and is ready to print."""
    log_in(client, admin, settings)
    content = image_bytes(kind, (30, 12))
    upload_logo(client, content, filename)
    db_session.refresh(group)

    info = logo_info(file_store(settings), group)

    assert info is not None
    assert (info.format, info.size_bytes, info.width, info.height) == (label, len(content), 30, 12)
    assert info.print_ready and not info.print_failed
    assert info.original_name == filename
    assert info.uploaded_at is not None
    assert info.uploaded_by == admin.display_name


@pytest.mark.parametrize(("content", "expected"), [(SVG_VIEWBOX, (120, 60)), (SVG_SIZED, (40, 20))])
def test_logo_info_for_svg_logos(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,  # noqa: F811
    admin: User,  # noqa: F811
    content: bytes,
    expected: tuple[int, int],
) -> None:
    """An SVG gives its declared size (width/height before viewBox) and the print PNG state."""
    log_in(client, admin, settings)
    upload_logo(client, content, "logo.svg")
    db_session.refresh(group)

    info = logo_info(file_store(settings), group)

    assert info is not None and info.format == "SVG"
    assert (info.width, info.height) == expected
    assert info.size_bytes == len(content)
    assert info.print_ready and not info.print_failed

    store = file_store(settings)
    store.delete(f"{group.id}/{print_logo_name(group.logo_path)}")
    again = logo_info(store, group)
    assert again is not None and not again.print_ready


def test_logo_info_reports_a_failed_print_conversion(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,  # noqa: F811
    admin: User,  # noqa: F811
) -> None:
    """The failure marker of an SVG logo shows up in the info and on the settings page."""
    log_in(client, admin, settings)
    upload_logo(client, SVG_VIEWBOX, "logo.svg")
    db_session.refresh(group)
    store = file_store(settings)
    store.delete(f"{group.id}/{print_logo_name(group.logo_path)}")
    store.write_bytes(f"{group.id}/{print_failed_name(group.logo_path)}", PRINT_CHECK_VERSION)

    info = logo_info(store, group)

    assert info is not None and info.print_failed and not info.print_ready
    assert "Druckfassung fehlgeschlagen" in client.get("/g/beispiel/admin/settings").text


def test_logo_info_for_a_logo_without_metadata(
    settings: Settings,
    db_session: Session,
    group: Group,  # noqa: F811
) -> None:
    """A logo from before #743 has the file facts only; a missing file leaves them empty."""
    store = file_store(settings)
    store.write_bytes(f"{group.id}/logo-old.png", image_bytes("PNG", (5, 7)))
    group.logo_path = "logo-old.png"
    db_session.commit()

    info = logo_info(store, group)

    assert info is not None and (info.width, info.height) == (5, 7)
    assert info.original_name is None
    assert info.uploaded_at is None
    assert info.uploaded_by is None

    group.logo_path = "logo-missing.png"
    gone = logo_info(store, group)
    assert gone is not None and gone.size_bytes is None and gone.width is None
    assert not gone.print_ready


def test_broken_svg_has_no_dimensions(
    settings: Settings,
    db_session: Session,
    group: Group,  # noqa: F811
) -> None:
    """An SVG with a DTD or broken XML only loses its dimensions."""
    store = file_store(settings)
    store.write_bytes(
        f"{group.id}/logo-x.svg", b'<!DOCTYPE svg [<!ENTITY a "b">]><svg width="1" height="1"/>'
    )
    group.logo_path = "logo-x.svg"
    db_session.commit()

    info = logo_info(store, group)

    assert info is not None and info.width is None and info.height is None


def test_settings_page_shows_the_logo_details(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,  # noqa: F811
    admin: User,  # noqa: F811
) -> None:
    """A fresh upload shows name and format; a logo without metadata says "unbekannt"."""
    log_in(client, admin, settings)
    upload_logo(client, image_bytes("PNG", (8, 4)), "Kapelle Logo.png")

    page = client.get("/g/beispiel/admin/settings").text
    assert "Kapelle Logo.png" in page
    assert "8 × 4 px" in page
    assert "PNG" in page

    store = file_store(settings)
    store.write_bytes(f"{group.id}/logo-old.png", image_bytes("PNG", (5, 7)))
    group.logo_path = "logo-old.png"
    group.logo_original_name = None
    group.logo_uploaded_at = None
    group.logo_uploaded_by_id = None
    db_session.commit()

    page = client.get("/g/beispiel/admin/settings").text
    assert "5 × 7 px" in page
    assert "<dt>Dateiname</dt><dd>unbekannt</dd>" in page
    assert "<dt>Hochgeladen</dt><dd>unbekannt</dd>" in page


def test_settings_page_escapes_the_uploaded_file_name(
    client: TestClient,
    settings: Settings,
    admin: User,  # noqa: F811
) -> None:
    """A file name with markup is shown as text, not rendered."""
    log_in(client, admin, settings)
    # No "/" in the name: clean_logo_name keeps only the last path part.
    upload_logo(client, image_bytes("PNG", (8, 4)), "<b>x.png")

    page = client.get("/g/beispiel/admin/settings").text

    assert "&lt;b&gt;" in page
    assert "<b>x.png" not in page
