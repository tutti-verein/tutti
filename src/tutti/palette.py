# SPDX-License-Identifier: AGPL-3.0-or-later
"""The fixed accent palette of Tutti: the only colors a user can choose.

The palette is closed on purpose. Every accent has a matching app icon (one Icon Composer bundle per
accent, built by scripts/build_icons.py), and a native app can only switch between icons that ship
with it. All accents share the lightness of petrol and reach at least 4.5:1 against white (WCAG AA).
This module has no dependencies, so the icon script can import it without the app environment.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Accent:
    """One accent of the palette.

    @param key stable identifier, stored at the user and in the settings, used in icon file names
    @param label name shown in the interface
    @param color base color as #rrggbb; light and dark tokens are derived from it
    """

    key: str
    label: str
    color: str


DEFAULT_ACCENT = "petrol"

# Order is the order of the choice under "Mein Profil"
ACCENTS: tuple[Accent, ...] = (
    Accent("petrol", "Petrol", "#0f766e"),
    Accent("red", "Rot", "#ab383d"),
    Accent("orange", "Orange", "#b2511e"),
    Accent("yellow", "Gelb", "#976b15"),
    Accent("blue", "Blau", "#2765a5"),
    Accent("purple", "Lila", "#754d9e"),
)


def accent_by_key(key: str) -> Accent:
    """Return the accent with the given key, falling back to the default for unknown keys.

    An unknown key can come from an old setting or a typo in the environment; the app keeps
    running in petrol instead of failing.

    @param key accent key
    @return matching accent or the default accent
    """
    for accent in ACCENTS:
        if accent.key == key:
            return accent
    return next(accent for accent in ACCENTS if accent.key == DEFAULT_ACCENT)
