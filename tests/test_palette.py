# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the fixed accent palette and the app icon bundle that belongs to every accent."""

import json
from pathlib import Path

from tutti.palette import ACCENTS, DEFAULT_ACCENT, accent_by_key

ICON_DIR = Path(__file__).resolve().parent.parent / "assets" / "icon"


def relative_luminance(color: str) -> float:
    """Return the WCAG relative luminance of a #rrggbb color.

    :param color: Color as ``#rrggbb``.
    :return: Luminance between 0 and 1.
    """
    channels = []
    for index in (1, 3, 5):
        value = int(color[index : index + 2], 16) / 255
        channels.append(value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4)
    red, green, blue = channels
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def test_every_accent_reaches_aa_contrast_on_white() -> None:
    """Each accent works as text and button color on white without adjustment."""
    for accent in ACCENTS:
        contrast = 1.05 / (relative_luminance(accent.color) + 0.05)
        assert contrast >= 4.5, accent.key


def test_every_accent_has_an_icon_bundle() -> None:
    """The native app can only offer accents whose icon bundle exists."""
    bundles = sorted(path.name for path in ICON_DIR.glob("Tutti*.icon"))
    expected = sorted(
        "Tutti.icon" if accent.key == DEFAULT_ACCENT else f"Tutti-{accent.label}.icon"
        for accent in ACCENTS
    )
    assert bundles == expected
    for bundle in bundles:
        manifest = json.loads((ICON_DIR / bundle / "icon.json").read_text())
        for group in manifest["groups"]:
            for layer in group["layers"]:
                assert (ICON_DIR / bundle / "Assets" / layer["image-name"]).is_file()


def test_unknown_key_falls_back_to_the_default() -> None:
    """An outdated setting keeps the app usable in petrol."""
    assert accent_by_key("magenta").key == DEFAULT_ACCENT
    assert accent_by_key("blue").label == "Blau"
