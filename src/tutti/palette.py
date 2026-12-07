# SPDX-License-Identifier: AGPL-3.0-or-later
"""The fixed accent palette of Tutti: the only colors a user can choose.

The palette is closed on purpose. Every accent has a matching app icon (one Icon Composer bundle per
accent, built by scripts/build_icons.py), and a native app can only switch between icons that ship
with it. All accents share the lightness of petrol and reach at least 4.5:1 against white (WCAG AA).
This module has no dependencies, so the icon script can import it without the app environment.
"""

from dataclasses import dataclass


def N_(message: str) -> str:
    """Marks a label for translation without translating it (``tutti.i18n.N_``).

    Defined here so the module stays free of dependencies; templates translate with ``_()``.

    :param message: German label.
    :return: The label unchanged.
    """
    return message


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
    Accent("petrol", N_("Petrol"), "#0f766e"),
    Accent("red", N_("Rot"), "#ab383d"),
    Accent("orange", N_("Orange"), "#b2511e"),
    Accent("yellow", N_("Gelb"), "#976b15"),
    Accent("blue", N_("Blau"), "#2765a5"),
    Accent("purple", N_("Lila"), "#754d9e"),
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
