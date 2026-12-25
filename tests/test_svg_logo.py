# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for SVG logos on printed PDFs (#681).

Covered: the cleaning of an SVG (no DTD or entities, no scripts, no reference that leaves the
document), the drawing as PNG, the print PNG next to the logo (made on upload, made later for an
older logo, deleted with the logo), and the notice on the settings page when an SVG cannot be
printed.
"""

import time
from pathlib import Path
from urllib.parse import quote

import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.helpers import log_in
from tests.test_setlist_print import admin, group, logos_on_disk, upload_logo  # noqa: F401
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.models import Group, User
from tutti.print_design import (
    PRINT_CHECK_VERSION,
    ensure_print_logo,
    logo_png,
    print_failed_name,
    print_logo_name,
)
from tutti.quotas.reconcile import asset_bytes
from tutti.svg_logo import UnprintableSvg, rasterize_svg, sanitize_svg

ILLUSTRATOR_DOCTYPE = (
    b'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" '
    b'"http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">\n'
)

RED_SQUARE = (
    b'<svg xmlns="http://www.w3.org/2000/svg" width="40" height="20" viewBox="0 0 40 20">'
    b'<rect width="40" height="20" fill="#ff0000"/></svg>'
)


def green_png(directory: Path) -> Path:
    """Writes a green PNG that a hostile SVG could try to load from disk.

    :param directory: Where to write it.
    :return: Its path.
    """
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 30, 30), False)
    pixmap.set_rect(pixmap.irect, (0, 255, 0))
    path = directory / "secret.png"
    path.write_bytes(pixmap.tobytes("png"))
    return path


def pixels(png: bytes) -> set[tuple[int, int, int]]:
    """Lists the opaque RGB colours of a PNG.

    :param png: The image.
    :return: Set of colours with alpha above half.
    """
    pixmap = pymupdf.Pixmap(png)
    found = set()
    for x in range(pixmap.width):
        for y in range(pixmap.height):
            pixel = pixmap.pixel(x, y)
            if pixel[3] > 128:
                found.add(tuple(pixel[:3]))
    return found


def test_svg_is_drawn_as_png_within_the_edge() -> None:
    """A plain SVG becomes a PNG with its long edge at the requested size and its colour."""
    png = rasterize_svg(RED_SQUARE, 100)

    image = pymupdf.Pixmap(png)
    assert max(image.width, image.height) == 100
    assert (255, 0, 0) in pixels(png)


def test_hostile_references_load_nothing(tmp_path: Path) -> None:
    """Files and URLs named by an SVG are removed before MuPDF draws it."""
    secret = green_png(tmp_path)
    hostile = (
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        'width="40" height="40" onload="alert(1)">'
        "<script>alert(1)</script><foreignObject><div>x</div></foreignObject>"
        f'<image width="30" height="30" xlink:href="{secret}"/>'
        f'<image width="30" height="30" href="file://{secret}"/>'
        '<image width="30" height="30" href="/etc/passwd"/>'
        '<image width="30" height="30" href="http://example.invalid/a.png"/>'
        '<use href="http://example.invalid/b.svg#x"/>'
        "<style>@import url(http://example.invalid/c.css); "
        f"rect {{ fill: url(file://{secret}) }}</style>"
        '<rect width="10" height="10" fill="#0000ff" style="fill:url(http://example.invalid/d)"/>'
        "</svg>"
    ).encode()

    cleaned = sanitize_svg(hostile).decode()
    png = rasterize_svg(hostile, 80)

    for forbidden in ("script", "foreignObject", "onload", "example.invalid", "file:", "passwd"):
        assert forbidden not in cleaned
    assert str(secret) not in cleaned
    assert (0, 255, 0) not in pixels(png)


def test_fragment_references_survive() -> None:
    """References that stay inside the document are kept."""
    svg = (
        b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        b'width="10" height="10"><defs><rect id="a" width="10" height="10" fill="#ff0000"/></defs>'
        b'<use xlink:href="#a"/></svg>'
    )

    assert "#a" in sanitize_svg(svg).decode()
    assert (255, 0, 0) in pixels(rasterize_svg(svg, 50))


def test_public_doctype_is_allowed_and_dropped() -> None:
    """Editors write a DOCTYPE line (#832); the logo is drawn and the output has none."""
    svg = ILLUSTRATOR_DOCTYPE + RED_SQUARE

    assert b"DOCTYPE" not in sanitize_svg(svg)
    assert (255, 0, 0) in pixels(rasterize_svg(svg, 50))


_NS = b'xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"'


@pytest.mark.parametrize(
    ("subset", "body", "forbidden"),
    [
        (
            b'<!ATTLIST image href CDATA "file:///etc/passwd">',
            b'<image width="5" height="5"/>',
            b"file:",
        ),
        (b'<!ATTLIST use xlink:href CDATA "http://example.com/x.svg">', b"<use/>", b"example.com"),
        (b'<!ATTLIST svg onload CDATA "alert(1)">', b'<rect width="5" height="5"/>', b"onload"),
    ],
)
def test_attlist_defaults_in_the_internal_subset_do_not_reach_the_output(
    subset: bytes, body: bytes, forbidden: bytes
) -> None:
    """ATTLIST defaults could smuggle a reference or handler in; the parser never applies them."""
    svg = b"<!DOCTYPE svg [" + subset + b"]><svg " + _NS + b">" + body + b"</svg>"

    assert forbidden not in sanitize_svg(svg)


@pytest.mark.parametrize(
    "content",
    [
        b'<!DOCTYPE svg [<!ENTITY x "y">]><svg xmlns="http://www.w3.org/2000/svg">&x;</svg>',
        b'<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
        b'<svg xmlns="http://www.w3.org/2000/svg">&x;</svg>',
        b'<!DOCTYPE svg [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]>'
        b'<svg xmlns="http://www.w3.org/2000/svg">&b;</svg>',
        b'<!DOCTYPE svg [<!ENTITY % p SYSTEM "http://example.com/x.dtd"> %p;]>'
        b'<svg xmlns="http://www.w3.org/2000/svg"/>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><g>',
        b"<html><body/></html>",
        b"not xml at all",
        b'<svg xmlns="http://www.w3.org/2000/svg" width="0" height="0"/>',
        b"<svg xmlns='http://www.w3.org/2000/svg'>" + b"<g>" * 5000 + b"</g>" * 5000 + b"</svg>",
    ],
)
def test_unsafe_or_broken_svg_is_refused_without_crashing(content: bytes) -> None:
    """DTDs, entities, broken and empty files raise the one error the callers handle."""
    with pytest.raises(UnprintableSvg):
        rasterize_svg(content, 100)


def test_upload_makes_the_print_png_and_pdfs_use_it(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,  # noqa: F811
    admin: User,  # noqa: F811
) -> None:
    """An SVG logo gets a print PNG on upload; logo_png returns it; no notice on the page."""
    log_in(client, admin, settings)

    response = upload_logo(client, RED_SQUARE, "logo.svg")

    db_session.refresh(group)
    store = file_store(settings)
    key = f"{group.id}/{print_logo_name(group.logo_path)}"
    assert response.status_code == 303
    assert store.size(key) is not None
    assert (255, 0, 0) in pixels(logo_png(store, group))
    assert asset_bytes(store, group) > (store.size(f"{group.id}/{group.logo_path}") or 0)
    assert "kann nicht gedruckt werden" not in client.get("/g/beispiel/admin/settings").text


def test_replacing_and_removing_the_logo_deletes_the_print_png(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,  # noqa: F811
    admin: User,  # noqa: F811
) -> None:
    """The print PNG goes with its logo, on replacing and on removing."""
    log_in(client, admin, settings)
    upload_logo(client, RED_SQUARE, "logo.svg")
    db_session.refresh(group)
    directory = settings.data_dir / str(group.id)

    upload_logo(client, RED_SQUARE.replace(b"ff0000", b"0000ff"), "logo.svg")
    assert len(list(directory.glob("logo-*.print.png"))) == 1
    assert len(list(directory.glob("logo-*.svg"))) == 1

    upload_logo(client, b"\x89PNG\r\n\x1a\n" + b"\0" * 32)
    assert list(directory.glob("logo-*.print.png")) == []

    upload_logo(client, RED_SQUARE, "logo.svg")
    client.post("/g/beispiel/admin/settings/logo/delete", follow_redirects=False)
    assert logos_on_disk(settings, group) == []


def test_older_svg_logo_gets_its_print_png_on_first_use(
    settings: Settings,
    db_session: Session,
    group: Group,  # noqa: F811
) -> None:
    """A logo stored before #681 has no print PNG; the first drawing makes and stores it."""
    store = file_store(settings)
    store.write_bytes(f"{group.id}/logo-old.svg", RED_SQUARE)
    group.logo_path = "logo-old.svg"
    db_session.commit()
    key = f"{group.id}/logo-old.print.png"
    assert store.size(key) is None

    first = logo_png(store, group)

    assert first is not None and store.size(key) is not None
    assert logo_png(store, group) is not None


def test_unprintable_svg_is_accepted_and_the_page_says_so(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,  # noqa: F811
    admin: User,  # noqa: F811
) -> None:
    """A hostile SVG is stored for the screen, prints without logo and the settings warn."""
    log_in(client, admin, settings)
    hostile = b'<!DOCTYPE svg [<!ENTITY x "y">]><svg xmlns="http://www.w3.org/2000/svg">&x;</svg>'

    response = upload_logo(client, hostile, "logo.svg")

    db_session.refresh(group)
    store = file_store(settings)
    assert response.status_code == 303
    assert group.logo_path.endswith(".svg")
    assert logo_png(store, group) is None
    assert not ensure_print_logo(store, group)
    assert "Das Logo kann nicht gedruckt werden" in client.get("/g/beispiel/admin/settings").text


def test_nested_use_fan_is_refused_quickly() -> None:
    """Ten levels of ten ``<use>`` (10^10 draws) are refused while cleaning, not drawn."""
    levels = ['<rect id="l0" width="10" height="10"/>']
    for level in range(1, 11):
        levels.append(f'<g id="l{level}">' + f'<use href="#l{level - 1}"/>' * 10 + "</g>")
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><defs>'
        + "".join(levels)
        + '</defs><use href="#l10"/></svg>'
    ).encode()

    started = time.process_time()
    with pytest.raises(UnprintableSvg):
        rasterize_svg(svg, 100)

    assert time.process_time() - started < 2


def test_decoy_ids_cannot_hide_nested_references() -> None:
    """A harmless element repeating an id behind each level (first wins in MuPDF) is refused."""
    levels = ['<rect id="l0" width="10" height="10"/>']
    for level in range(1, 11):
        levels.append(f'<g id="l{level}">' + f'<use href="#l{level - 1}"/>' * 20 + "</g>")
        levels.append(f'<rect id="l{level}" width="1" height="1"/>')
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><defs>'
        + "".join(levels)
        + '</defs><use href="#l10"/></svg>'
    ).encode()

    started = time.process_time()
    with pytest.raises(UnprintableSvg):
        rasterize_svg(svg, 100)

    assert time.process_time() - started < 2


def test_many_uses_of_a_big_group_are_refused() -> None:
    """200 ``<use>`` of a group with 4000 elements draw far too much and are refused."""
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><defs><g id="big">'
        + '<rect width="1" height="1"/>' * 4000
        + "</g></defs>"
        + '<use href="#big"/>' * 200
        + "</svg>"
    ).encode()

    with pytest.raises(UnprintableSvg):
        sanitize_svg(svg)


def test_external_url_in_any_attribute_is_removed() -> None:
    """``url()`` to another document is removed from presentation attributes, not just ``style``."""
    svg = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">'
        b'<rect width="10" height="10" fill="url(http://example.invalid/x)" '
        b'mask="url(file:///etc/passwd)" stroke="url(#p)"/></svg>'
    )

    cleaned = sanitize_svg(svg).decode()

    assert "example.invalid" not in cleaned
    assert "file:" not in cleaned
    assert "url(#p)" in cleaned


def test_image_href_is_removed_even_for_a_fragment() -> None:
    """An ``<image>`` keeps no ``href`` at all."""
    svg = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">'
        b'<rect id="a" width="1" height="1"/><image href="#a" width="5" height="5"/></svg>'
    )

    assert "href" not in sanitize_svg(svg).decode()


def test_too_many_elements_or_uses_are_refused() -> None:
    """Element and ``<use>`` counts are capped."""
    head = '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">'
    many = (head + '<rect width="1" height="1"/>' * 5001 + "</svg>").encode()
    uses = (
        head + '<rect id="a" width="1" height="1"/>' + '<use href="#a"/>' * 201 + "</svg>"
    ).encode()

    for content in (many, uses):
        with pytest.raises(UnprintableSvg):
            sanitize_svg(content)


def test_pattern_chain_is_refused() -> None:
    """A pattern that fills with another pattern would multiply like nested ``<use>``."""
    svg = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><defs>'
        b'<pattern id="a" width="1" height="1"><rect width="1" height="1"/></pattern>'
        b'<pattern id="b" width="1" height="1"><rect width="1" height="1" fill="url(#a)"/>'
        b"</pattern>"
        b'</defs><rect width="10" height="10" fill="url(#b)"/></svg>'
    )

    with pytest.raises(UnprintableSvg):
        sanitize_svg(svg)


def test_data_uris_are_removed(tmp_path: Path) -> None:
    """A big ``data:`` PNG and a nested SVG with a file reference never reach MuPDF."""
    inner = (
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">'
        f'<image xlink:href="file://{green_png(tmp_path)}" width="9" height="9"/></svg>'
    )
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">'
        f'<image width="9" height="9" href="data:image/png;base64,{"A" * 200_000}"/>'
        f'<image width="9" height="9" href="data:image/svg+xml;utf8,{quote(inner)}"/>'
        '<rect width="10" height="10" style="fill:url(data:image/png;base64,AAAA)"/></svg>'
    ).encode()

    cleaned = sanitize_svg(svg).decode()

    assert "data:" not in cleaned
    assert "file:" not in cleaned
    assert len(cleaned) < 2000


def test_failed_conversion_is_remembered_until_the_next_upload(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,  # noqa: F811
    admin: User,  # noqa: F811
) -> None:
    """A refused SVG leaves a marker, so no later drawing converts again; a new upload clears it."""
    log_in(client, admin, settings)
    upload_logo(client, b"<svg xmlns='http://www.w3.org/2000/svg'><g>", "logo.svg")
    db_session.refresh(group)
    store = file_store(settings)
    marker = f"{group.id}/{print_failed_name(group.logo_path)}"

    assert store.size(marker) is not None
    assert logo_png(store, group) is None
    old_logo = group.logo_path

    upload_logo(client, RED_SQUARE, "logo.svg")
    db_session.refresh(group)

    assert store.size(marker) is None
    assert store.size(f"{group.id}/{print_failed_name(old_logo)}") is None
    assert logo_png(store, group) is not None


def test_store_error_does_not_abort_the_upload(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,  # noqa: F811
    admin: User,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A store that fails while making the print PNG still lets the upload succeed."""
    log_in(client, admin, settings)

    def broken(*args: object, **kwargs: object) -> bool:
        raise RuntimeError("store down")

    monkeypatch.setattr("tutti.groups.settings.ensure_print_logo", broken)
    response = upload_logo(client, RED_SQUARE, "logo.svg")

    db_session.refresh(group)
    assert response.status_code == 303
    assert group.logo_path.endswith(".svg")


def test_store_failure_in_ensure_print_logo_leaves_no_marker(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,  # noqa: F811
    admin: User,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A store that fails on writing is no verdict on the SVG: no marker, retried next time."""
    log_in(client, admin, settings)
    with monkeypatch.context() as patch:
        patch.setattr("tutti.groups.settings.ensure_print_logo", lambda *a, **k: False)
        upload_logo(client, RED_SQUARE, "logo.svg")
    db_session.refresh(group)
    store = file_store(settings)
    marker = f"{group.id}/{print_failed_name(group.logo_path)}"
    target = f"{group.id}/{print_logo_name(group.logo_path)}"
    assert store.size(target) is None

    def broken(*args: object, **kwargs: object) -> None:
        raise OSError("store down")

    with monkeypatch.context() as patch:
        patch.setattr(type(store), "write_bytes", broken)
        assert ensure_print_logo(store, group) is False

    assert store.size(marker) is None
    assert store.size(target) is None
    assert ensure_print_logo(store, group) is True
    assert store.size(target) is not None


def test_outdated_marker_is_retried_and_removed(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,  # noqa: F811
    admin: User,  # noqa: F811
) -> None:
    """An empty marker of an older check does not block the conversion (#832)."""
    log_in(client, admin, settings)
    upload_logo(client, ILLUSTRATOR_DOCTYPE + RED_SQUARE, "logo.svg")
    db_session.refresh(group)
    store = file_store(settings)
    marker = f"{group.id}/{print_failed_name(group.logo_path)}"
    store.delete(f"{group.id}/{print_logo_name(group.logo_path)}")
    store.write_bytes(marker, b"")

    assert ensure_print_logo(store, group) is True
    assert store.size(f"{group.id}/{print_logo_name(group.logo_path)}") is not None
    assert store.size(marker) is None


def test_current_marker_prevents_a_new_attempt(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,  # noqa: F811
    admin: User,  # noqa: F811
) -> None:
    """A marker of the current check keeps the logo unconverted."""
    log_in(client, admin, settings)
    upload_logo(client, RED_SQUARE, "logo.svg")
    db_session.refresh(group)
    store = file_store(settings)
    target = f"{group.id}/{print_logo_name(group.logo_path)}"
    store.delete(target)
    store.write_bytes(f"{group.id}/{print_failed_name(group.logo_path)}", PRINT_CHECK_VERSION)

    assert ensure_print_logo(store, group) is False
    assert store.size(target) is None


def test_marker_with_other_content_of_the_same_length_is_retried(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,  # noqa: F811
    admin: User,  # noqa: F811
) -> None:
    """The marker is compared by content, not by size: an old version of equal length is stale."""
    log_in(client, admin, settings)
    upload_logo(client, RED_SQUARE, "logo.svg")
    db_session.refresh(group)
    store = file_store(settings)
    target = f"{group.id}/{print_logo_name(group.logo_path)}"
    marker = f"{group.id}/{print_failed_name(group.logo_path)}"
    store.delete(target)
    stale = b"1"
    assert len(stale) == len(PRINT_CHECK_VERSION) and stale != PRINT_CHECK_VERSION
    store.write_bytes(marker, stale)

    assert ensure_print_logo(store, group) is True
    assert store.size(target) is not None
    assert store.size(marker) is None
