# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for cache busting of ``/static`` and the cache headers of HTML pages (#679)."""

import asyncio
import re
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient

from tutti.static_assets import (
    IMMUTABLE,
    REVALIDATE,
    STATIC_DIR,
    SVG_CSP,
    VersionedStaticFiles,
    asset_hash,
    file_hash,
    versioned_static_url,
)

CSS = "css/layout.css"


def test_pages_link_static_files_with_their_content_hash(client: TestClient) -> None:
    """Every ``/static`` URL in a rendered page has ``?v=`` with the hash of the file."""
    html = client.get("/login").text
    urls = re.findall(r'(?:href|src)="([^"]*/static/[^"]*)"', html)
    assert urls
    for url in urls:
        path, _, query = url.partition("?")
        assert query.startswith("v="), url
        relative = path.split("/static/", 1)[1]
        assert query == f"v={asset_hash(STATIC_DIR, relative)}"


def test_hash_changes_with_the_content(tmp_path: Path) -> None:
    """A changed file gets another hash, an unchanged one keeps it."""
    asset = tmp_path / "a.css"
    asset.write_text("a { color: red; }")
    first = file_hash(asset)
    assert file_hash(asset) == first
    asset.write_text("a { color: blue; }")
    assert file_hash(asset) != first
    assert versioned_static_url("/static/a.css", tmp_path, "a.css").endswith(
        f"?v={file_hash(asset)}"
    )


def test_unknown_and_escaping_paths_get_no_version(tmp_path: Path) -> None:
    """A missing file or a path outside the directory stays as it is."""
    assert asset_hash(tmp_path, "missing.css") is None
    assert asset_hash(tmp_path, "../x") is None
    assert (
        versioned_static_url("/static/missing.css", tmp_path, "missing.css")
        == "/static/missing.css"
    )


def test_matching_version_is_cached_for_a_year(client: TestClient) -> None:
    """With the current hash the file is immutable."""
    response = client.get(f"/static/{CSS}?v={asset_hash(STATIC_DIR, CSS)}")
    assert response.status_code == 200
    assert response.headers["cache-control"] == IMMUTABLE


def test_missing_or_wrong_version_is_revalidated(client: TestClient) -> None:
    """Without ``v`` or with an old one the browser must ask again."""
    assert client.get(f"/static/{CSS}").headers["cache-control"] == REVALIDATE
    assert client.get(f"/static/{CSS}?v=old").headers["cache-control"] == REVALIDATE


def test_not_modified_answer_keeps_the_cache_header(client: TestClient) -> None:
    """A 304 carries the same ``Cache-Control`` as the full answer."""
    url = f"/static/{CSS}?v={asset_hash(STATIC_DIR, CSS)}"
    first = client.get(url)
    for extra in (
        {"If-None-Match": first.headers["etag"]},
        {"If-Modified-Since": first.headers["last-modified"]},
    ):
        again = client.get(url, headers=extra)
        assert again.status_code == 304
        assert again.headers["cache-control"] == IMMUTABLE
    bare = client.get(f"/static/{CSS}", headers={"If-None-Match": first.headers["etag"]})
    assert bare.status_code == 304
    assert bare.headers["cache-control"] == REVALIDATE


def test_svg_files_get_their_own_csp(client: TestClient) -> None:
    """A favicon keeps its inline style: the SVG policy replaces the general one (#829)."""
    csp = "sandbox; default-src 'none'; style-src 'unsafe-inline'"
    assert csp == SVG_CSP
    first = client.get("/static/icons/blue/favicon.svg")
    assert first.status_code == 200
    assert first.headers["content-security-policy"] == csp
    again = client.get(
        "/static/icons/blue/favicon.svg", headers={"If-None-Match": first.headers["etag"]}
    )
    assert again.status_code == 304
    assert again.headers["content-security-policy"] == csp


def test_other_static_files_keep_the_general_csp(client: TestClient) -> None:
    """CSS and JS under ``/static`` still get the CSP of the security middleware."""
    assert "default-src 'self'" in client.get(f"/static/{CSS}").headers["content-security-policy"]
    script = next(p for p in (STATIC_DIR / "js").glob("*.js")).name
    response = client.get(f"/static/js/{script}")
    assert "default-src 'self'" in response.headers["content-security-policy"]


def test_html_pages_are_revalidated(client: TestClient) -> None:
    """A rendered page asks the cache to revalidate."""
    assert client.get("/login").headers["cache-control"] == REVALIDATE


def test_existing_cache_control_of_html_stays(app: FastAPI, client: TestClient) -> None:
    """A route that sets its own header is not overridden, other types are untouched."""

    @app.get("/_cache-test/strict", response_class=HTMLResponse)
    def strict() -> HTMLResponse:
        """Answers HTML with its own ``Cache-Control``."""
        return HTMLResponse("<p>x</p>", headers={"Cache-Control": "private, no-store"})

    @app.get("/_cache-test/json")
    def plain_json() -> dict[str, bool]:
        """Answers JSON without any ``Cache-Control``."""
        return {"ok": True}

    assert client.get("/_cache-test/strict").headers["cache-control"] == "private, no-store"
    assert "cache-control" not in client.get("/_cache-test/json").headers


def test_raw_non_utf8_query_bytes_do_not_break_static_files() -> None:
    """A raw 0xFF byte in the query string is revalidated instead of causing a 500."""
    messages: list[dict] = []

    async def receive() -> dict:
        """Empty request body."""
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict) -> None:
        """Collects the ASGI messages of the response."""
        messages.append(message)

    scope = {
        "type": "http",
        "method": "GET",
        "path": f"/{CSS}",
        "raw_path": f"/{CSS}".encode(),
        "query_string": b"v=\xff",
        "headers": [],
        "root_path": "",
        "asgi": {"spec_version": "2.4"},
    }
    asyncio.run(VersionedStaticFiles(directory=STATIC_DIR)(scope, receive, send))
    start = messages[0]
    assert start["status"] == 200
    assert (b"cache-control", REVALIDATE.encode()) in start["headers"]


def test_generated_theme_and_manifest_are_revalidated(client: TestClient) -> None:
    """Answers without a version in the address use ``no-cache`` and an ETag."""
    for url in ("/theme/petrol.css", "/theme/swatches.css", "/manifest/petrol.webmanifest"):
        response = client.get(url)
        assert response.headers["cache-control"] == REVALIDATE
        again = client.get(url, headers={"If-None-Match": response.headers["etag"]})
        assert again.status_code == 304
        assert again.headers["cache-control"] == REVALIDATE


def test_manifest_icons_carry_the_hash(client: TestClient) -> None:
    """The icons named in the manifest are versioned."""
    icons = client.get("/manifest/petrol.webmanifest").json()["icons"]
    assert icons and all("?v=" in icon["src"] for icon in icons)


def test_no_template_builds_an_unversioned_static_url() -> None:
    """Templates use ``url_for('static', ...)`` only, never a hand-written ``/static/`` URL."""
    root = Path(__file__).parent.parent / "src" / "tutti"
    pattern = re.compile(r"""(?:href|src|action)=["'](?:https?://[^"']*)?/static/""")
    offenders = [
        str(path)
        for path in root.rglob("*.html")
        if "static/vendor" not in str(path) and pattern.search(path.read_text())
    ]
    assert offenders == []
