# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the color scheme: derived tokens, their contrast, the theme route and color mode."""

import pytest
from fastapi.testclient import TestClient

from tutti.palette import ACCENTS, accent_by_key
from tutti.theme import (
    NEUTRAL_DARK,
    NEUTRAL_LIGHT,
    accent_tokens,
    contrast,
    from_oklch,
    theme_css,
    to_oklch,
)
from tutti.ui import COLOR_MODE_COOKIE

# Planned table of the color scheme: fill, hover, text, background and border per mode
PLANNED_TOKENS = {
    "petrol": (
        "#0f766e",
        "#046059",
        "#0b756d",
        "#e3f5f2",
        "#b6dad5",
        "#48a198",
        "#0e2f2c",
        "#22514c",
    ),
    "red": ("#ab383d", "#93202a", "#ab383d", "#feebea", "#fbc0bd", "#e46c6c", "#451919", "#703131"),
    "orange": (
        "#b2511e",
        "#993d02",
        "#ab4b16",
        "#feece4",
        "#f6c5af",
        "#db7646",
        "#421d0b",
        "#6c371e",
    ),
    "yellow": (
        "#976b15",
        "#7f5801",
        "#8a6002",
        "#f9efdf",
        "#e3cead",
        "#b7893b",
        "#362508",
        "#5b431a",
    ),
    "blue": (
        "#2765a5",
        "#0e518f",
        "#2765a5",
        "#e7f1fe",
        "#b8d4f4",
        "#5896d9",
        "#132a43",
        "#294a6d",
    ),
    "purple": (
        "#754d9e",
        "#613988",
        "#754d9e",
        "#f4ecff",
        "#dac8f0",
        "#a880d5",
        "#302140",
        "#513c69",
    ),
}


@pytest.mark.parametrize("key", PLANNED_TOKENS)
def test_tokens_match_the_plan(key: str) -> None:
    """The derivation gives exactly the table that the project plan documents."""
    tokens = accent_tokens(accent_by_key(key))

    assert (
        tokens.fill,
        tokens.hover,
        tokens.text_light,
        tokens.subtle_light,
        tokens.border_light,
        tokens.text_dark,
        tokens.subtle_dark,
        tokens.border_dark,
    ) == PLANNED_TOKENS[key]


@pytest.mark.parametrize("accent", ACCENTS, ids=lambda accent: accent.key)
def test_accent_text_is_readable_on_every_surface(accent) -> None:
    """Accent as text reaches 4.5:1 on all surfaces of its mode, white on the fill as well."""
    tokens = accent_tokens(accent)
    light = [
        NEUTRAL_LIGHT["bg"],
        NEUTRAL_LIGHT["bg-2"],
        NEUTRAL_LIGHT["surface"],
        NEUTRAL_LIGHT["bg-3"],
        tokens.subtle_light,
    ]
    dark = [
        NEUTRAL_DARK["bg"],
        NEUTRAL_DARK["bg-2"],
        NEUTRAL_DARK["surface"],
        NEUTRAL_DARK["bg-3"],
        tokens.subtle_dark,
    ]

    assert min(contrast(tokens.text_light, surface) for surface in light) >= 4.5
    assert min(contrast(tokens.text_dark, surface) for surface in dark) >= 4.5
    assert contrast("#ffffff", tokens.fill) >= 4.5


@pytest.mark.parametrize(
    "color",
    ["#ffffff", "#000000", "#ff0000", "#00ff00", "#0000ff", "#fefefe", "#010101", "#976b15"],
)
def test_oklch_round_trip_keeps_the_color(color: str) -> None:
    """Edge cases: very light, very dark and saturated colors survive the conversion."""
    assert from_oklch(*to_oklch(color)) == color


def test_out_of_gamut_colors_lose_chroma_instead_of_failing() -> None:
    """A chroma sRGB cannot show is reduced until the color fits."""
    color = from_oklch(0.95, 0.4, 150)

    assert color.startswith("#") and len(color) == 7


def test_neutral_text_contrast() -> None:
    """Body text and muted text stay readable on all neutral surfaces."""
    for neutral in (NEUTRAL_LIGHT, NEUTRAL_DARK):
        for surface in ("bg", "bg-2", "surface", "bg-3"):
            assert contrast(neutral["text"], neutral[surface]) >= 12.1
            assert contrast(neutral["text-muted"], neutral[surface]) >= 5.7


def test_theme_css_points_bootstrap_at_the_tokens() -> None:
    """The stylesheet carries both modes and feeds the Bootstrap primary color."""
    css = theme_css("blue")

    assert "--nw-accent: #2765a5;" in css
    assert "[data-bs-theme=dark]" in css
    assert "--bs-primary: var(--nw-accent);" in css


def test_theme_route_serves_css_with_etag(client: TestClient) -> None:
    """The theme stylesheet has an ETag and answers 304 for a known version."""
    response = client.get("/theme/purple.css")
    cached = client.get("/theme/purple.css", headers={"If-None-Match": response.headers["etag"]})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/css")
    assert "#754d9e" in response.text
    assert cached.status_code == 304


def test_unknown_accent_falls_back_to_petrol(client: TestClient) -> None:
    """A wrong key in the path still gives a working stylesheet in petrol."""
    response = client.get("/theme/pink.css")

    assert response.status_code == 200
    assert "#0f766e" in response.text


@pytest.mark.parametrize(
    ("cookie", "theme", "mode"),
    [("dark", "dark", "dark"), ("light", "light", "light"), ("system", "light", "system")],
)
def test_cookie_sets_the_color_mode_on_html(
    client: TestClient, cookie: str, theme: str, mode: str
) -> None:
    """The server sets data-bs-theme from the cookie, so the page does not flash."""
    client.cookies.set(COLOR_MODE_COOKIE, cookie)
    response = client.get("/auth/logged-out")

    assert f'data-bs-theme="{theme}" data-nw-color-mode="{mode}"' in response.text


def test_invalid_cookie_falls_back_to_system(client: TestClient) -> None:
    """An unknown value in the cookie counts as "System"."""
    client.cookies.set(COLOR_MODE_COOKIE, "neon")
    response = client.get("/auth/logged-out")

    assert 'data-nw-color-mode="system"' in response.text


def test_choosing_a_mode_stores_the_cookie_and_returns(client: TestClient) -> None:
    """The form in the user menu stores the choice and goes back to the page."""
    response = client.post(
        "/color-mode",
        data={"mode": "dark", "next": "/auth/logged-out"},
        headers={"X-CSRF-Token": csrf_from(client)},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/auth/logged-out"
    assert f"{COLOR_MODE_COOKIE}=dark" in response.headers["set-cookie"]


def test_foreign_return_path_is_ignored(client: TestClient) -> None:
    """Only local paths are allowed as target after choosing the mode."""
    client.get("/auth/logged-out")
    response = client.post(
        "/color-mode",
        data={"mode": "light", "next": "https://example.org/"},
        headers={"X-CSRF-Token": csrf_from(client)},
        follow_redirects=False,
    )

    assert response.headers["location"] == "/"


def csrf_from(client: TestClient) -> str:
    """Reads the CSRF token of the session from a rendered page.

    :param client: Client with a session.
    :return: Token as embedded in ``hx-headers``.
    """
    page = client.get("/auth/logged-out").text
    marker = '"X-CSRF-Token": "'
    start = page.index(marker) + len(marker)
    return page[start : page.index('"', start)]


def test_surface_token_is_shared_and_readable() -> None:
    """The sidebar and card tone (#901) stands out from the page and keeps all text readable."""
    for neutral in (NEUTRAL_LIGHT, NEUTRAL_DARK):
        surface = neutral["surface"]
        assert contrast(surface, neutral["bg"]) >= 1.11
        assert contrast(neutral["text"], surface) >= 12.1
        assert contrast(neutral["text-muted"], surface) >= 5.7
    assert "--nw-surface: #f3f2f0;" in theme_css("blue")
    assert "--nw-surface: #232321;" in theme_css("blue")
