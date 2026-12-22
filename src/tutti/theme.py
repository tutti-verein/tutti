# SPDX-License-Identifier: AGPL-3.0-or-later
"""Color scheme of the interface: design tokens for light and dark, derived from the accent.

The neutral tokens are the same for every accent; only the accent tokens change. They are derived
in OKLCH with the hue and chroma of the accent; tests/test_theme.py pins the planned table of
the color scheme. ``theme_css`` turns them into the stylesheet served by ``/theme/{key}.css``,
which also feeds the Bootstrap variables, so pages and components only use tokens.
"""

import math
from dataclasses import dataclass
from functools import cache

from tutti.palette import ACCENTS, Accent, accent_by_key

# Neutral tokens: background, raised surfaces, hover, borders and text, light and dark. "surface" is
# the tone of the sidebar and of every box (#901), between bg-2 and bg-3 (accent text stays legible)
NEUTRAL_LIGHT = {
    "bg": "#ffffff",
    "bg-2": "#f5f5f4",
    "surface": "#f3f2f0",
    "bg-3": "#ebeae8",
    "border": "#dcdad6",
    "text": "#1c1b1a",
    "text-muted": "#5c5a56",
}
NEUTRAL_DARK = {
    "bg": "#161615",
    "bg-2": "#1f1f1d",
    "surface": "#232321",
    "bg-3": "#2a2927",
    "border": "#3b3a37",
    "text": "#ecebe9",
    "text-muted": "#a7a5a0",
}
# Accent as text needs this contrast on every surface of its mode: 4.5:1 plus a margin for rounding
TEXT_CONTRAST = 4.6
HOVER_STEP = 0.07
LIGHTNESS_STEP = 0.005


@dataclass(frozen=True)
class AccentTokens:
    """Accent tokens of one accent for both color modes.

    :param fill: Surface of primary buttons and badges, with white text, in both modes.
    :param hover: Hover and pressed state of the surface.
    :param text_light: Accent as text in light mode.
    :param subtle_light: Background of highlighted areas in light mode.
    :param border_light: Border of highlighted areas in light mode.
    :param text_dark: Accent as text in dark mode.
    :param subtle_dark: Background of highlighted areas in dark mode.
    :param border_dark: Border of highlighted areas in dark mode.
    """

    fill: str
    hover: str
    text_light: str
    subtle_light: str
    border_light: str
    text_dark: str
    subtle_dark: str
    border_dark: str


def _channels(color: str) -> tuple[float, float, float]:
    """Splits ``#rrggbb`` into sRGB channels between 0 and 1.

    :param color: Color as ``#rrggbb``.
    :return: Red, green and blue.
    """
    return tuple(int(color[index : index + 2], 16) / 255 for index in (1, 3, 5))


def _to_linear(channel: float) -> float:
    """Converts a gamma encoded sRGB channel to linear light.

    :param channel: Channel between 0 and 1.
    :return: Linear value.
    """
    return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4


def _to_gamma(channel: float) -> float:
    """Converts a linear channel back to gamma encoded sRGB.

    :param channel: Linear value.
    :return: Channel between 0 and 1 (not clamped).
    """
    return 12.92 * channel if channel <= 0.0031308 else 1.055 * channel ** (1 / 2.4) - 0.055


def luminance(color: str) -> float:
    """Relative luminance after WCAG 2.x.

    :param color: Color as ``#rrggbb``.
    :return: Luminance between 0 and 1.
    """
    red, green, blue = (_to_linear(channel) for channel in _channels(color))
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(first: str, second: str) -> float:
    """Contrast ratio between two colors after WCAG 2.x.

    :param first: Color as ``#rrggbb``.
    :param second: Color as ``#rrggbb``.
    :return: Ratio from 1 to 21.
    """
    lighter, darker = sorted((luminance(first), luminance(second)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def to_oklch(color: str) -> tuple[float, float, float]:
    """Converts an sRGB color to OKLCH.

    :param color: Color as ``#rrggbb``.
    :return: Lightness, chroma and hue in degrees.
    """
    red, green, blue = (_to_linear(channel) for channel in _channels(color))
    long = (0.4122214708 * red + 0.5363325363 * green + 0.0514459929 * blue) ** (1 / 3)
    medium = (0.2119034982 * red + 0.6806995451 * green + 0.1073969566 * blue) ** (1 / 3)
    short = (0.0883024619 * red + 0.2817188376 * green + 0.6299787005 * blue) ** (1 / 3)
    lightness = 0.2104542553 * long + 0.7936177850 * medium - 0.0040720468 * short
    a = 1.9779984951 * long - 2.4285922050 * medium + 0.4505937099 * short
    b = 0.0259040371 * long + 0.7827717662 * medium - 0.8086757660 * short
    return lightness, math.hypot(a, b), math.degrees(math.atan2(b, a)) % 360


def from_oklch(lightness: float, chroma: float, hue: float) -> str:
    """Converts OKLCH to ``#rrggbb``, lowering the chroma until the color fits into sRGB.

    :param lightness: OKLCH lightness.
    :param chroma: OKLCH chroma.
    :param hue: Hue in degrees.
    :return: Color as ``#rrggbb``.
    """
    while True:
        a = chroma * math.cos(math.radians(hue))
        b = chroma * math.sin(math.radians(hue))
        long = (lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3
        medium = (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3
        short = (lightness - 0.0894841775 * a - 1.2914855480 * b) ** 3
        linear = (
            4.0767416621 * long - 3.3077115913 * medium + 0.2309699292 * short,
            -1.2684380046 * long + 2.6097574011 * medium - 0.3413193965 * short,
            -0.0041960863 * long - 0.7034186147 * medium + 1.7076147010 * short,
        )
        if all(-1e-4 <= channel <= 1 + 1e-4 for channel in linear) or chroma <= 0:
            break
        chroma -= 0.002
    encoded = (min(1.0, max(0.0, _to_gamma(max(0.0, channel)))) for channel in linear)
    return "#" + "".join(f"{round(channel * 255):02x}" for channel in encoded)


def _readable_text(
    lightness: float, chroma: float, hue: float, surfaces: list[str], step: float
) -> str:
    """Moves the lightness until the accent reaches ``TEXT_CONTRAST`` on every surface.

    :param lightness: Start lightness (the accent itself).
    :param chroma: Chroma of the accent.
    :param hue: Hue of the accent.
    :param surfaces: Backgrounds the text appears on.
    :param step: Lightness change per try, negative to darken.
    :return: The first color that is readable on all surfaces.
    """
    while True:
        candidate = from_oklch(lightness, chroma, hue)
        if min(contrast(candidate, surface) for surface in surfaces) >= TEXT_CONTRAST:
            return candidate
        lightness += step


@cache
def accent_tokens(accent: Accent) -> AccentTokens:
    """Derives the accent tokens of both modes from one accent.

    :param accent: Accent of the palette.
    :return: Tokens, cached per accent.
    """
    lightness, chroma, hue = to_oklch(accent.color)
    subtle_light = from_oklch(0.955, chroma * 0.22, hue)
    subtle_dark = from_oklch(0.28, chroma * 0.45, hue)
    light_surfaces = [NEUTRAL_LIGHT["bg"], NEUTRAL_LIGHT["bg-2"], NEUTRAL_LIGHT["bg-3"]]
    dark_surfaces = [NEUTRAL_DARK["bg"], NEUTRAL_DARK["bg-2"], NEUTRAL_DARK["bg-3"]]
    return AccentTokens(
        fill=accent.color,
        hover=from_oklch(lightness - HOVER_STEP, chroma, hue),
        text_light=_readable_text(
            lightness, chroma, hue, [*light_surfaces, subtle_light], -LIGHTNESS_STEP
        ),
        subtle_light=subtle_light,
        border_light=from_oklch(0.86, chroma * 0.45, hue),
        text_dark=_readable_text(
            lightness, chroma, hue, [*dark_surfaces, subtle_dark], LIGHTNESS_STEP
        ),
        subtle_dark=subtle_dark,
        border_dark=from_oklch(0.40, chroma * 0.6, hue),
    )


def _declarations(neutral: dict[str, str], accent: dict[str, str]) -> str:
    """Writes the tokens of one mode and the Bootstrap variables that use them.

    :param neutral: Neutral tokens of the mode.
    :param accent: Accent tokens of the mode, keyed like the ``--nw-accent-*`` names.
    :return: CSS declarations without selector.
    """
    tokens = {f"--nw-{name}": value for name, value in neutral.items()}
    tokens.update({f"--nw-{name}": value for name, value in accent.items()})
    lines = [f"  {name}: {value};" for name, value in tokens.items()]
    # Bootstrap reads its colors from these variables; the theme only points them at the tokens
    lines += [
        "  --bs-body-bg: var(--nw-bg);",
        "  --bs-body-color: var(--nw-text);",
        "  --bs-secondary-bg: var(--nw-bg-2);",
        "  --bs-tertiary-bg: var(--nw-bg-3);",
        "  --bs-border-color: var(--nw-border);",
        "  --bs-secondary-color: var(--nw-text-muted);",
        "  --bs-emphasis-color: var(--nw-text);",
        "  --bs-primary: var(--nw-accent);",
        "  --bs-primary-text-emphasis: var(--nw-accent-text);",
        "  --bs-primary-bg-subtle: var(--nw-accent-subtle);",
        "  --bs-primary-border-subtle: var(--nw-accent-border);",
        "  --bs-link-color: var(--nw-accent-text);",
        "  --bs-link-hover-color: var(--nw-accent-text);",
        "  --bs-link-color-rgb: var(--nw-accent-text-rgb);",
        "  --bs-link-hover-color-rgb: var(--nw-accent-text-rgb);",
        "  --bs-focus-ring-color: var(--nw-accent-text);",
    ]
    return "\n".join(lines)


def _rgb(color: str) -> str:
    """Writes a color as comma separated channels for Bootstrap's ``*-rgb`` variables.

    :param color: Color as ``#rrggbb``.
    :return: Text like ``15, 118, 110``.
    """
    return ", ".join(str(round(channel * 255)) for channel in _channels(color))


@cache
def theme_css(key: str) -> str:
    """Builds the stylesheet with the tokens of one accent for light and dark mode.

    Light values sit on ``:root``, dark values on ``[data-bs-theme=dark]``, which the base
    layout sets from the color mode cookie or, for "System", from ``prefers-color-scheme``.

    :param key: Key of the accent; unknown keys fall back to the default accent.
    :return: CSS text.
    """
    tokens = accent_tokens(accent_by_key(key))
    light = {
        "accent": tokens.fill,
        "accent-hover": tokens.hover,
        "accent-text": tokens.text_light,
        "accent-text-rgb": _rgb(tokens.text_light),
        "accent-subtle": tokens.subtle_light,
        "accent-border": tokens.border_light,
    }
    dark = {
        "accent": tokens.fill,
        "accent-hover": tokens.hover,
        "accent-text": tokens.text_dark,
        "accent-text-rgb": _rgb(tokens.text_dark),
        "accent-subtle": tokens.subtle_dark,
        "accent-border": tokens.border_dark,
    }
    return (
        "/* Generated by tutti.theme for the accent "
        f"{accent_by_key(key).key}; do not edit */\n"
        f":root, [data-bs-theme=light] {{\n{_declarations(NEUTRAL_LIGHT, light)}\n}}\n"
        f"[data-bs-theme=dark] {{\n{_declarations(NEUTRAL_DARK, dark)}\n}}\n"
    )


ACCENT_KEYS = tuple(accent.key for accent in ACCENTS)
