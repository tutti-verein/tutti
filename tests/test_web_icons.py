# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for favicon, touch icons and web manifest, which follow the accent of the user."""

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.models import Role
from tutti.palette import ACCENTS
from tutti.ui import MANIFEST_ICONS

ICONS = Path(__file__).parent.parent / "src" / "tutti" / "static" / "icons"
# The logo in all shapes for use outside of the app
VARIANTS = Path(__file__).parent.parent / "assets" / "icon" / "varianten"
SCRIPTS = Path(__file__).parent.parent / "scripts"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# Every PNG the pages and the manifest refer to: file name and edge length
PNG_FILES = (("favicon-32.png", 32), ("apple-touch-icon.png", 180), *MANIFEST_ICONS)


def png_size(path: Path) -> tuple[int, int]:
    """Reads width and height from the header of a PNG file.

    :param path: PNG file.
    :return: Width and height in px.
    """
    header = path.read_bytes()[:24]
    assert header.startswith(PNG_SIGNATURE)
    return int.from_bytes(header[16:20], "big"), int.from_bytes(header[20:24], "big")


@pytest.mark.parametrize("accent", [accent.key for accent in ACCENTS])
def test_every_accent_has_all_icon_files(accent: str) -> None:
    """The palette is closed, so the files of every accent must exist and have the right size.

    :param accent: Key of an accent of the palette.
    """
    assert (ICONS / accent / "favicon.svg").read_text().startswith("<!--")
    for name, size in PNG_FILES:
        assert png_size(ICONS / accent / name) == (size, size), name


@pytest.mark.parametrize(
    "name",
    [
        "logo",
        "logo-fuer-dunkel",
        "logo-schwarz",
        "logo-weiss",
        "quadrat",
        "quadrat-dunkel",
        "squircle",
        "squircle-dunkel",
        "rund",
        "rund-dunkel",
    ],
)
def test_logo_exists_in_every_shape(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Other services take the logo from the repository, each shape as SVG and as PNG.

    The SVG must be what the script writes now, otherwise ``make icons`` was forgotten.

    :param name: Shape and look of the logo.
    :param monkeypatch: Pytest helper, puts the folder of the script on the path.
    """
    monkeypatch.syspath_prepend(str(SCRIPTS))
    from build_icons import variants

    assert (VARIANTS / f"tutti-{name}.svg").read_text() == variants()[name]
    assert png_size(VARIANTS / f"tutti-{name}.png") == (512, 512)


def test_favicon_switches_color_with_the_color_scheme() -> None:
    """Dark tab bars get the lighter accent, so the favicon keeps its contrast there."""
    svg = (ICONS / "blue" / "favicon.svg").read_text()

    assert "svg{color:#2765a5}" in svg
    assert re.search(r"prefers-color-scheme:dark\)\{svg\{color:#[0-9a-f]{6}\}", svg)


def test_page_links_the_icons_of_the_users_accent(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Favicon, touch icon and manifest of a page carry the accent the user chose."""
    group = make_group(db_session, "beispiel")
    user = make_user(db_session, "Max")
    add_member(db_session, group, user, Role.MEMBER)
    log_in(client, user, settings)
    client.post("/me/accent", data={"accent": "purple"}, follow_redirects=False)

    page = client.get("/g/beispiel").text

    assert re.search(r'/static/icons/purple/favicon\.svg\?v=[0-9a-f]+" type="image/svg\+xml"', page)
    assert "/static/icons/purple/favicon-32.png" in page
    assert re.search(
        r"rel=\"apple-touch-icon\" href=\"[^\"]*/icons/purple/apple-touch-icon\.png\?v=[0-9a-f]+\"",
        page,
    )
    assert '<link rel="manifest" href="/manifest/purple.webmanifest">' in page


def test_page_without_login_uses_the_default_accent(client: TestClient) -> None:
    """The logged-out page has no user, so the accent of the installation applies."""
    page = client.get("/auth/logged-out").text

    assert "/static/icons/petrol/favicon.svg" in page
    assert "/manifest/petrol.webmanifest" in page


def test_manifest_needs_no_login_and_names_the_icons_of_the_accent(client: TestClient) -> None:
    """Browsers fetch the manifest without the session cookie, so the address carries the accent."""
    response = client.get("/manifest/orange.webmanifest")

    manifest = response.json()
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/manifest+json")
    assert manifest["display"] == "standalone"
    assert manifest["start_url"] == "/"
    assert [icon["sizes"] for icon in manifest["icons"]] == ["192x192", "512x512"]
    for icon in manifest["icons"]:
        assert icon["src"].startswith("/static/icons/orange/")
        assert client.get(icon["src"]).status_code == 200


def test_manifest_of_unknown_accent_falls_back_to_petrol(client: TestClient) -> None:
    """A key that left the palette must not break the page."""
    manifest = client.get("/manifest/pink.webmanifest").json()

    assert all("/static/icons/petrol/" in icon["src"] for icon in manifest["icons"])


def test_manifest_answers_304_for_an_unchanged_version(client: TestClient) -> None:
    """The browser revalidates with the ETag instead of loading the manifest again."""
    first = client.get("/manifest/blue.webmanifest")

    second = client.get(
        "/manifest/blue.webmanifest", headers={"If-None-Match": first.headers["etag"]}
    )

    assert second.status_code == 304
    assert json.loads(first.text)["name"] == "Tutti: Vereinsverwaltung"
