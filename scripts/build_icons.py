# SPDX-License-Identifier: AGPL-3.0-or-later
"""Builds the Tutti icon and logo SVGs in assets/icon/ from one geometry.

The app icon is the source: three fanned sheets, the front one with a five-line staff and a treble
clef whose spiral circles the G line. This script writes the layers for Icon Composer (iOS, iPadOS,
macOS), one Icon Composer bundle per accent of the palette (src/tutti/palette.py), a flattened
preview of the icon, the web mark and the favicon, so all of them stay in sync. For each accent it
also writes the web icons the app serves (favicon as SVG and PNG, Apple touch icon, manifest icons)
to src/tutti/static/icons/<accent>/. The SVGs need no dependencies; the PNGs are rendered with
a headless Chromium (path in $CHROMIUM, or found on PATH or in $PLAYWRIGHT_BROWSERS_PATH), because
the SVGs use masks and gradients that simpler renderers such as PyMuPDF draw wrongly. Run it with
`make icons` after changing the geometry or the palette; `--svg-only` skips the PNGs. The bundles
are generated completely, changes made in Icon Composer belong in this script.

The clef outline is the SMuFL glyph gClef (U+E050) from Bravura by Steinberg Media Technologies,
licensed under the SIL Open Font License 1.1 (assets/icon/Bravura-OFL.txt). Only the outline of one
glyph is used, no font software is redistributed.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "assets" / "icon"
# Web icons the app serves from /static/icons/<accent>/
WEB_ICONS = ROOT / "src" / "tutti" / "static" / "icons"
# Sizes of the rendered PNGs: file name and edge length in px
FAVICON_PNG = ("favicon-32.png", 32)
TOUCH_ICON_PNG = ("apple-touch-icon.png", 180)
MANIFEST_ICON_PNGS = (("icon-192.png", 192), ("icon-512.png", 512))
# The palette lives in the app; importing it from src keeps one source for app and icons
sys.path.insert(0, str(ROOT / "src"))
from tutti.palette import ACCENTS, DEFAULT_ACCENT, Accent, accent_by_key  # noqa: E402
from tutti.theme import accent_tokens  # noqa: E402


@dataclass(frozen=True)
class IconColors:
    """Colors of one app icon beside the accent itself.

    All values are derived from the accent in OKLCH with the same steps as petrol, so every icon has
    the same depth: background lighter at the top and darker at the bottom, in the dark appearance
    lighter sheets on an almost black background tinted with the accent.

    @param top background gradient at the top
    @param bottom background gradient at the bottom
    @param dark_sheet sheets in the dark appearance
    @param dark_background background, staff and clef in the dark appearance
    """

    top: str
    bottom: str
    dark_sheet: str
    dark_background: str


ICON_COLORS = {
    "petrol": IconColors("#44948e", "#0c5e58", "#14a395", "#0d1f1e"),
    "red": IconColors("#ca5e5e", "#892d30", "#eb4e55", "#251716"),
    "orange": IconColors("#d07449", "#90421a", "#f06c23", "#251812"),
    "yellow": IconColors("#b58b46", "#7b5714", "#cc8f0d", "#211a0e"),
    "blue": IconColors("#4d85c1", "#1e5083", "#378de4", "#131c26"),
    "purple": IconColors("#926eba", "#5d3c7e", "#a26bda", "#1e1824"),
}

# Default accent; the app replaces it with the configured accent when it serves the web assets
ACCENT_LIGHT = accent_by_key(DEFAULT_ACCENT).color
# Liquid Glass of both groups, as tuned in Icon Composer
SHADOW = {"kind": "neutral", "opacity": 0.5}
TRANSLUCENCY = {"enabled": True, "value": 0.5}
# Refraction and frosting of the front sheet, new in the Icon Composer for the latest OS: the sheet
# bends the light of what lies behind it and blurs it slightly, the back sheets stay clear
FRONT_BLUR = 0.5
REFRACTIVITY = {"depth": 0, "enabled": True, "strength": 0.5180078125}

# Bravura gClef in font units: 1000 per em, one staff space is 250, the origin sits on the G line
CLEF_PATH = (
    "M376 415C374 427 376 428 382 434C398 449 419 470 438 491C522 583 572 702 572 815C572 902 "
    "548 988 507 1048C492 1070 466 1098 455 1098C441 1098 410 1072 390 1050C316 968 292 843 "
    "292 739C292 681 299 616 306 575C308 563 309 561 297 551C233 498 164 437 112 373C43 287 0 "
    "194 0 87C0 -87 119 -252 364 -252C387 -252 413 -250 433 -246C444 -244 446 -243 448 "
    "-255C460 -322 475 -409 475 -456C475 -604 375 -622 316 -622C262 -622 236 -606 236 "
    "-593C236 -586 245 -583 268 -576C299 -567 335 -540 335 -482C335 -427 300 -380 239 "
    "-380C172 -380 132 -433 132 -495C132 -560 171 -658 322 -658C389 -658 519 -628 519 "
    "-458C519 -401 501 -306 490 -244C488 -232 489 -233 503 -227C604 -187 671 -102 671 11C671 "
    "139 577 252 430 252C404 252 404 252 401 270ZM470 943C503 943 530 916 530 861C530 792 497 "
    "728 419 650C403 634 379 611 356 591C349 585 345 586 343 599C339 625 337 659 337 691C337 "
    "847 409 943 470 943ZM361 262C364 243 364 244 346 238C258 208 201 129 201 44C201 -46 248 "
    "-110 316 -133C324 -136 336 -139 343 -139C351 -139 355 -134 355 -128C355 -121 347 -118 "
    "340 -115C298 -97 268 -54 268 -8C268 49 307 92 368 109C384 113 386 112 388 101L438 "
    "-197C440 -208 439 -208 424 -211C408 -214 388 -216 368 -216C193 -216 80 -119 80 20C80 79 "
    "90 158 173 252C233 319 279 356 326 394C336 402 338 401 340 390ZM430 103C428 115 429 118 "
    "441 117C522 110 589 42 589 -46C589 -109 551 -160 495 -188C483 -194 481 -194 479 -182Z"
)
CLEF_CENTER_X = 335.5
# Even growth of the outline with round joins: removes hairlines, softens the engraved shape
CLEF_GROWTH = 60

# Canvas is 100 units; the sheet rectangle and the transforms of the three sheets
SHEET = 'x="29" y="17" width="42" height="58" rx="7"'
BACK = "rotate(-16 50 50) translate(-11 5)"
MIDDLE = "rotate(-6 50 50) translate(-4 2)"
FRONT = "rotate(6 50 50) translate(5 -1)"
# Staff and clef are 15 % larger than one staff space of 5.72 units
STAFF_SPACE = 5.2 * 1.1 * 1.15
STAFF_MIDDLE = 46 + (23.3 - 24) * 1.1
LINE_HEIGHT = 1.8 * 1.15
STAFF_OPACITY = 0.32
BACK_OPACITY = 0.22
MIDDLE_OPACITY = 0.45


def staff_lines(fill: str, opacity: float) -> str:
    """Return the five staff lines of the front sheet.

    @param fill fill color of the lines
    @param opacity opacity of the lines
    @return SVG rect elements
    """
    lines = []
    for step in (-2, -1, 0, 1, 2):
        y = STAFF_MIDDLE + step * STAFF_SPACE - LINE_HEIGHT / 2
        lines.append(
            f'<rect x="33" y="{y:.2f}" width="34" height="{LINE_HEIGHT:.2f}" '
            f'rx="{LINE_HEIGHT / 2:.3f}" fill="{fill}" opacity="{opacity}"/>'
        )
    return "".join(lines)


def clef(color: str) -> str:
    """Return the clef scaled to the staff, with its origin on the G line.

    @param color fill and stroke color
    @return SVG group
    """
    scale = STAFF_SPACE / 250
    g_line = STAFF_MIDDLE + STAFF_SPACE
    return (
        f'<g transform="translate(50 {g_line:.2f}) scale({scale:.5f} {-scale:.5f}) '
        f'translate(-{CLEF_CENTER_X} 0)"><path d="{CLEF_PATH}" fill="{color}" stroke="{color}" '
        f'stroke-width="{CLEF_GROWTH}" stroke-linejoin="round" stroke-linecap="round"/></g>'
    )


def sheet(transform: str, fill: str, opacity: float = 1.0, content: str = "") -> str:
    """Return one sheet with optional content in its own coordinate system.

    @param transform rotation and offset of the sheet
    @param fill fill color of the sheet
    @param opacity opacity of the sheet
    @param content elements drawn on the sheet
    @return SVG group
    """
    alpha = "" if opacity == 1.0 else f' opacity="{opacity}"'
    return f'<g transform="{transform}"><rect {SHEET} fill="{fill}"{alpha}/>{content}</g>'


def on_front_sheet(content: str) -> str:
    """Return elements placed in the coordinate system of the front sheet, without the sheet itself.

    @param content elements drawn on the sheet
    @return SVG group
    """
    return f'<g transform="{FRONT}">{content}</g>'


def document(body: str, view_box: str = "0 0 100 100", size: int = 1024, head: str = "") -> str:
    """Wrap SVG elements in a standalone document.

    @param body SVG elements
    @param view_box viewBox of the document
    @param size width and height in px
    @param head elements placed before the body, e.g. defs or style
    @return SVG document
    """
    return (
        "<!-- Generated by scripts/build_icons.py; change the script, not this file -->\n"
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{view_box}" width="{size}" '
        f'height="{size}">{head}{body}</svg>\n'
    )


def layers(accent: str = ACCENT_LIGHT) -> dict[str, str]:
    """Return the foreground layers for Icon Composer, bottom to top, each on the full canvas.

    Opacity of the two back sheets and of the staff is set in Icon Composer, so the layers are
    opaque here; the README lists the values. Staff and clef carry no sheet rectangle, because a
    fill override in Icon Composer (dark appearance) would paint it and cover the front sheet.

    @param accent color of staff and clef
    @return file name to SVG document
    """
    return {
        "01-blatt-hinten.svg": document(sheet(BACK, "#ffffff")),
        "02-blatt-mitte.svg": document(sheet(MIDDLE, "#ffffff")),
        "03-blatt-vorne.svg": document(sheet(FRONT, "#ffffff")),
        "04-notensystem.svg": document(on_front_sheet(staff_lines(accent, 1))),
        "05-schluessel.svg": document(on_front_sheet(clef(accent))),
    }


def srgb(color: str) -> str:
    """Convert #rrggbb to the color notation of Icon Composer.

    @param color color as #rrggbb
    @return color as "srgb:r,g,b,a" with channels from 0 to 1
    """
    channels = [int(color[index : index + 2], 16) / 255 for index in (1, 3, 5)]
    return "srgb:" + ",".join(f"{channel:.5f}" for channel in [*channels, 1.0])


def bundle_name(accent: Accent) -> str:
    """Return the bundle name of an accent, which is also the alternate icon name in the app.

    The default accent is the primary app icon and keeps the plain name.

    @param accent accent of the palette
    @return name without the .icon extension
    """
    if accent.key == DEFAULT_ACCENT:
        return "Tutti"
    return f"Tutti-{accent.label}"


def layer(
    name: str, opacity: float = 1.0, dark: str | None = None, automatic_light: bool = False
) -> dict:
    """Return one layer entry of icon.json, its image named after the layer.

    @param name layer name without extension, as in assets/icon/layers/
    @param opacity opacity in the default appearance
    @param dark fill color in the dark appearance
    @param automatic_light let the system pick the fill in the default appearance, which keeps the
        clef readable on the glass of the front sheet
    @return layer entry
    """
    entry: dict = {
        "image-name": f"{name}.svg",
        "name": name,
        "opacity": int(opacity) if opacity == 1 else opacity,
        "blend-mode": "normal",
        "glass": True,
        "position": {"scale": 1, "translation-in-points": [0, 0]},
    }
    if dark is None:
        return entry
    specializations: list[dict] = []
    if automatic_light:
        specializations.append({"value": "automatic"})
    specializations.append({"appearance": "dark", "value": {"solid": srgb(dark)}})
    entry["fill-specializations"] = specializations
    return entry


def manifest(colors: IconColors) -> dict:
    """Return icon.json of one bundle: two groups of layers, gradient and dark appearance.

    Groups and layers are listed top first, as Icon Composer expects. The front sheet has its own
    group, so Liquid Glass gives it depth against the two back sheets.

    @param colors icon colors of the accent
    @return manifest
    """
    sheet_dark = colors.dark_sheet
    return {
        "features": ["refractivity"],
        "groups": [
            {
                "blur-material": FRONT_BLUR,
                "layers": [
                    layer("05-schluessel", dark=colors.dark_background, automatic_light=True),
                    layer("04-notensystem", STAFF_OPACITY, colors.dark_background),
                    layer("03-blatt-vorne", dark=sheet_dark),
                ],
                "lighting": "individual",
                "name": "Vorderes Blatt",
                "refractivity": REFRACTIVITY,
                "specular": True,
                "shadow": SHADOW,
                "translucency": TRANSLUCENCY,
            },
            {
                "blur-material": None,
                "layers": [
                    layer("02-blatt-mitte", MIDDLE_OPACITY, sheet_dark),
                    layer("01-blatt-hinten", BACK_OPACITY, sheet_dark),
                ],
                "name": "Hintere Blaetter",
                "specular": True,
                "shadow": SHADOW,
                "translucency": TRANSLUCENCY,
            },
        ],
        "supported-platforms": {"squares": "shared"},
        "fill-specializations": [
            {
                "value": {
                    # Icon Composer measures y from the bottom: start is the bottom color
                    "linear-gradient": [srgb(colors.top), srgb(colors.bottom)],
                    "orientation": {"start": {"x": 0.5, "y": 1}, "stop": {"x": 0.5, "y": 0}},
                }
            },
            {"appearance": "dark", "value": {"solid": srgb(colors.dark_background)}},
        ],
    }


def write_bundle(accent: Accent) -> None:
    """Write the Icon Composer bundle of one accent, replacing an existing one completely.

    @param accent accent of the palette
    """
    bundle = TARGET / f"{bundle_name(accent)}.icon"
    shutil.rmtree(bundle, ignore_errors=True)
    (bundle / "Assets").mkdir(parents=True)
    for name, content in layers(accent.color).items():
        (bundle / "Assets" / name).write_text(content)
    content = json.dumps(manifest(ICON_COLORS[accent.key]), indent=2, ensure_ascii=False)
    (bundle / "icon.json").write_text(content + "\n")


def flat_icon(accent: Accent | None = None, size: int = 1024) -> str:
    """Return the complete icon with background, unmasked, for previews and web touch icons.

    @param accent accent of the palette, the default accent when omitted
    @param size width and height in px
    @return SVG document
    """
    accent = accent or accent_by_key(DEFAULT_ACCENT)
    colors = ICON_COLORS[accent.key]
    head = (
        '<defs><linearGradient id="bg" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0" stop-color="{colors.top}"/>'
        f'<stop offset="1" stop-color="{colors.bottom}"/></linearGradient></defs>'
    )
    front = staff_lines(accent.color, STAFF_OPACITY) + clef(accent.color)
    body = (
        '<rect width="100" height="100" fill="url(#bg)"/>'
        + sheet(BACK, "#ffffff", BACK_OPACITY)
        + sheet(MIDDLE, "#ffffff", MIDDLE_OPACITY)
        + sheet(FRONT, "#ffffff", content=front)
    )
    return document(body, size=size, head=head)


def mark(accent: str, simple: bool = False) -> tuple[str, str]:
    """Return defs and body of the web mark: the icon motif without background.

    Staff and clef are cut out of the front sheet with a mask, so the mark works on any background.
    The simple form leaves out the staff: at 32 px and below its lines blur into a gray haze, the
    clef alone stays readable.

    @param accent accent color of the sheets
    @param simple draw the clef without staff, for favicons
    @return defs and body elements
    """
    staff = "" if simple else staff_lines("#000", STAFF_OPACITY)
    head = (
        '<defs><mask id="cut" maskUnits="userSpaceOnUse" x="0" y="0" width="100" height="100">'
        '<rect width="100" height="100" fill="#fff"/>'
        + sheet(FRONT, "none", content=staff + clef("#000"))
        + "</mask></defs>"
    )
    body = (
        sheet(BACK, accent, 0.2)
        + sheet(MIDDLE, accent, 0.4)
        + f'<g mask="url(#cut)">{sheet(FRONT, accent)}</g>'
    )
    return head, body


def favicon(accent: Accent) -> str:
    """Return the favicon: the simple web mark with the accent switching for dark mode.

    The sheets use currentColor, because presentation attributes do not resolve CSS variables in
    every browser; the embedded style sets the color per color scheme. In dark mode the accent as
    text of the interface is used, which is lighter and keeps its contrast on dark tab bars.

    @param accent accent of the palette
    @return SVG document
    """
    head, body = mark("currentColor", simple=True)
    style = (
        f"<style>svg{{color:{accent.color}}}"
        f"@media (prefers-color-scheme:dark){{svg{{color:{accent_tokens(accent).text_dark}}}}}"
        "</style>"
    )
    return document(body, "14 8 72 84", 32, style + head)


def find_browser() -> str:
    """Find a headless Chromium to render the PNGs.

    @return path of the executable
    @raise SystemExit: when none is found; the message names how to point the script to one
    """
    candidates = [os.environ.get("CHROMIUM", "")]
    candidates += [shutil.which(name) or "" for name in ("chromium", "chromium-browser", "chrome")]
    browsers_path = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "/opt/pw-browsers"))
    # The headless shell comes first: it starts reliably without a display, full Chrome may hang
    candidates += [
        str(path)
        for path in sorted(browsers_path.glob("chromium_headless_shell*/*/chrome-headless-shell"))
    ]
    candidates += [str(path) for path in sorted(browsers_path.glob("chromium*/*/chrome"))]
    for candidate in candidates:
        if candidate and Path(candidate).is_file() and os.access(candidate, os.X_OK):
            return candidate
    raise SystemExit(
        "No Chromium found for the PNG icons. Set CHROMIUM to its path, or run "
        "scripts/build_icons.py --svg-only to skip the PNGs."
    )


def render_png(browser: str, svg: str, size: int, target: Path, transparent: bool) -> None:
    """Render an SVG to a PNG with headless Chromium.

    @param browser path of the Chromium executable
    @param svg SVG document whose width and height equal size
    @param size edge length of the square image in px
    @param target PNG file to write
    @param transparent keep the background transparent, otherwise it is white
    @raise SystemExit: when Chromium fails or writes nothing
    """
    background = "00000000" if transparent else "ffffffff"
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "icon.svg"
        source.write_text(svg)
        command = [
            browser,
            "--headless",
            "--no-sandbox",
            "--disable-gpu",
            "--hide-scrollbars",
            "--force-device-scale-factor=1",
            f"--default-background-color={background}",
            f"--window-size={size},{size}",
            f"--screenshot={target}",
            source.as_uri(),
        ]
        result = subprocess.run(command, capture_output=True, text=True, timeout=30, check=False)
    if result.returncode != 0 or not target.is_file():
        raise SystemExit(f"Chromium could not render {target.name}: {result.stderr[-400:]}")


def write_web_icons(accent: Accent, browser: str | None) -> None:
    """Write the web icons of one accent to the folder the app serves them from.

    @param accent accent of the palette
    @param browser Chromium executable, or None to write only the SVG
    """
    folder = WEB_ICONS / accent.key
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "favicon.svg").write_text(favicon(accent))
    if browser is None:
        return
    head, body = mark(accent.color, simple=True)
    small_mark = document(body, "14 8 72 84", FAVICON_PNG[1], head)
    render_png(browser, small_mark, FAVICON_PNG[1], folder / FAVICON_PNG[0], transparent=True)
    # Home screens fill transparency with black, so these icons keep their opaque background
    for name, size in (TOUCH_ICON_PNG, *MANIFEST_ICON_PNGS):
        render_png(browser, flat_icon(accent, size), size, folder / name, transparent=False)


def main() -> None:
    """Write all icon and logo files to assets/icon/ and the web icons of each accent."""
    svg_only = "--svg-only" in sys.argv[1:]
    browser = None if svg_only else find_browser()
    (TARGET / "layers").mkdir(parents=True, exist_ok=True)
    for name, content in layers().items():
        (TARGET / "layers" / name).write_text(content)
    for accent in ACCENTS:
        write_bundle(accent)
    (TARGET / "tutti-icon.svg").write_text(flat_icon())
    head, body = mark(ACCENT_LIGHT)
    (TARGET / "tutti-zeichen.svg").write_text(document(body, "14 8 72 84", 72, head))
    (TARGET / "favicon.svg").write_text(favicon(accent_by_key(DEFAULT_ACCENT)))
    for accent in ACCENTS:
        write_web_icons(accent, browser)


if __name__ == "__main__":
    main()
