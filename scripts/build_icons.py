# SPDX-License-Identifier: AGPL-3.0-or-later
"""Builds the Tutti icon and logo SVGs in assets/icon/ from one geometry.

The app icon is the source: three fanned sheets, the front one with a five-line staff and a treble
clef whose spiral circles the G line. This script writes a flattened preview of the icon, the web
mark, the favicon and the logo in all shapes other services ask for (assets/icon/varianten/), so all
of them stay in sync. For each accent of the palette (src/tutti/palette.py) it also writes the web
icons the app serves (favicon as SVG and PNG, Apple touch icon, manifest icons) to
src/tutti/static/icons/<accent>/, and the sign for QR codes and labels to
src/tutti/static/icons/qr-sign.svg and .png. The icons of the native apps live in their own
repositories. The SVGs need no dependencies; the PNGs are rendered
with a headless Chromium (path in $CHROMIUM, or found on PATH or in $PLAYWRIGHT_BROWSERS_PATH),
because the SVGs use masks and gradients that simpler renderers such as PyMuPDF draw wrongly. Run it
with `make icons` after changing the geometry or the palette; `--svg-only` skips the PNGs.

The clef outline is the SMuFL glyph gClef (U+E050) from Bravura by Steinberg Media Technologies,
licensed under the SIL Open Font License 1.1 (assets/icon/Bravura-OFL.txt). Only the outline of one
glyph is used, no font software is redistributed.
"""

import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "assets" / "icon"
# The logo in every shape for use outside of the app, always petrol like the sign for QR codes
VARIANTS = TARGET / "varianten"
VARIANT_SIZE = 512
# Square around the sheets with a narrow margin, so the logo sits in the middle
LOGO_VIEW_BOX = "9 13.4 74 74"
# Web icons the app serves from /static/icons/<accent>/
WEB_ICONS = ROOT / "src" / "tutti" / "static" / "icons"
# Sizes of the rendered PNGs: file name and edge length in px
FAVICON_PNG = ("favicon-32.png", 32)
TOUCH_ICON_PNG = ("apple-touch-icon.png", 180)
MANIFEST_ICON_PNGS = (("icon-192.png", 192), ("icon-512.png", 512))
# The sign in the middle of a QR code and on printed labels: petrol for every member, printed paper
# knows no accent. The viewBox fits the sheets tightly, so the sign stands exactly in the middle of
# a code and flush with the edge of a label; src/tutti/links/qr.py knows it too. Width and height in
# px are sharp enough for the largest PNG of a QR code
QR_SIGN = "qr-sign"
QR_SIGN_VIEW_BOX = "13 15 66 71"
QR_SIGN_SIZE = (528, 568)
# The palette lives in the app; importing it from src keeps one source for app and icons
sys.path.insert(0, str(ROOT / "src"))
from tutti.palette import ACCENTS, DEFAULT_ACCENT, Accent, accent_by_key  # noqa: E402
from tutti.theme import accent_tokens  # noqa: E402


@dataclass(frozen=True)
class IconColors:
    """Colors of the background gradient of one icon.

    Both are derived from the accent in OKLCH with the same steps as petrol, so every icon has the
    same depth: lighter at the top and darker at the bottom.

    @param top background gradient at the top
    @param bottom background gradient at the bottom
    """

    top: str
    bottom: str


ICON_COLORS = {
    "petrol": IconColors("#44948e", "#0c5e58"),
    "red": IconColors("#ca5e5e", "#892d30"),
    "orange": IconColors("#d07449", "#90421a"),
    "yellow": IconColors("#b58b46", "#7b5714"),
    "blue": IconColors("#4d85c1", "#1e5083"),
    "purple": IconColors("#926eba", "#5d3c7e"),
}

# Default accent; the app replaces it with the configured accent when it serves the web assets
ACCENT_LIGHT = accent_by_key(DEFAULT_ACCENT).color
# Dark variants of the logo: lighter petrol sheets on an almost black background without a tint, the
# same colors as the dark icon of the iOS app
DARK_SHEET = "#14a395"
DARK_BACKGROUND = "#141416"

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


def document(
    body: str,
    view_box: str = "0 0 100 100",
    size: int = 1024,
    head: str = "",
    height: int | None = None,
) -> str:
    """Wrap SVG elements in a standalone document.

    @param body SVG elements
    @param view_box viewBox of the document
    @param size width and height in px
    @param head elements placed before the body, e.g. defs or style
    @param height height in px when the document is not square
    @return SVG document
    """
    return (
        "<!-- Generated by scripts/build_icons.py; change the script, not this file -->\n"
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{view_box}" width="{size}" '
        f'height="{height or size}">{head}{body}</svg>\n'
    )


def motif(sheets: str, engraving: str) -> str:
    """Return the three sheets with staff and clef in solid colors, for icons with a background.

    @param sheets color of the sheets, the two at the back are translucent
    @param engraving color of staff and clef
    @return SVG elements
    """
    front = staff_lines(engraving, STAFF_OPACITY) + clef(engraving)
    return (
        sheet(BACK, sheets, BACK_OPACITY)
        + sheet(MIDDLE, sheets, MIDDLE_OPACITY)
        + sheet(FRONT, sheets, content=front)
    )


def gradient(accent: Accent) -> str:
    """Return the definition of the background gradient, used as fill="url(#bg)".

    @param accent accent of the palette
    @return SVG defs element
    """
    colors = ICON_COLORS[accent.key]
    return (
        '<defs><linearGradient id="bg" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0" stop-color="{colors.top}"/>'
        f'<stop offset="1" stop-color="{colors.bottom}"/></linearGradient></defs>'
    )


def flat_icon(accent: Accent | None = None, size: int = 1024) -> str:
    """Return the complete icon with background, unmasked, for previews and web touch icons.

    @param accent accent of the palette, the default accent when omitted
    @param size width and height in px
    @return SVG document
    """
    accent = accent or accent_by_key(DEFAULT_ACCENT)
    body = '<rect width="100" height="100" fill="url(#bg)"/>' + motif("#ffffff", accent.color)
    return document(body, size=size, head=gradient(accent))


def mark(accent: str, simple: bool = False, through: bool = False) -> tuple[str, str]:
    """Return defs and body of the web mark: the icon motif without background.

    Staff and clef are cut out of the front sheet with a mask, so the mark works on any background.
    The simple form leaves out the staff: at 32 px and below its lines blur into a gray haze, the
    clef alone stays readable.

    @param accent accent color of the sheets
    @param simple draw the clef without staff, for favicons
    @param through cut staff and clef out of the back sheets too. In large sizes and in black or
        white the sheets behind would otherwise show in the clef as gray patches
    @return defs and body elements
    """
    staff = "" if simple else staff_lines("#000", STAFF_OPACITY)
    head = (
        '<defs><mask id="cut" maskUnits="userSpaceOnUse" x="0" y="0" width="100" height="100">'
        '<rect width="100" height="100" fill="#fff"/>'
        + sheet(FRONT, "none", content=staff + clef("#000"))
        + "</mask></defs>"
    )
    behind = sheet(BACK, accent, 0.2) + sheet(MIDDLE, accent, 0.4)
    front = sheet(FRONT, accent)
    if through:
        return head, f'<g mask="url(#cut)">{behind}{front}</g>'
    return head, f'{behind}<g mask="url(#cut)">{front}</g>'


def squircle() -> str:
    """Return the path of a square with continuous corners, the shape of icons on iOS.

    Each corner is made of three curves whose curvature grows evenly, unlike the arc of a rounded
    rectangle. The numbers are the well-known approximation of Apple's shape, in corner radii.

    @return path data on the canvas of 100 units
    """
    radius = 22.37
    # Points of the corner as distance from its two edges: start, then control and end points
    corner = [
        (1.52866483, 0),
        (1.08849296, 0),
        (0.86840694, 0),
        (0.63149379, 0.07491139),
        (0.37282383, 0.16905956),
        (0.16905956, 0.37282383),
        (0.07491139, 0.63149379),
        (0, 0.86840694),
        (0, 1.08849296),
        (0, 1.52866483),
    ]
    near = [(along * radius, across * radius) for along, across in corner]
    corners = [
        [(100 - x, y) for x, y in near],
        [(100 - y, 100 - x) for x, y in near],
        [(x, 100 - y) for x, y in near],
        [(y, x) for x, y in near],
    ]
    path = ""
    for start, *curves in corners:
        path += f"{'L' if path else 'M'}{start[0]:.3f} {start[1]:.3f}"
        path += "C" + " ".join(f"{x:.3f} {y:.3f}" for x, y in curves)
    return path + "Z"


def variants() -> dict[str, str]:
    """Return the logo in all shapes for use outside of the app, e.g. dashboards or a login page.

    The logo alone comes in petrol, in a lighter petrol for dark backgrounds and in black and white.
    Square, squircle and circle come with the gradient of the app icon and with the dark background.
    Everything outside of the shape is transparent.

    @return file name without extension to SVG document
    """
    petrol = accent_by_key(DEFAULT_ACCENT)
    logos = {
        "logo": petrol.color,
        "logo-fuer-dunkel": DARK_SHEET,
        "logo-schwarz": "#000000",
        "logo-weiss": "#ffffff",
    }
    shapes = {
        "quadrat": '<rect width="100" height="100" fill="{fill}"/>',
        "squircle": f'<path d="{squircle()}" fill="{{fill}}"/>',
        "rund": '<circle cx="50" cy="50" r="50" fill="{fill}"/>',
    }
    # A circle cuts off the corners, so the sheets are smaller there and centered by their outline
    place = {"rund": "translate(50 50) scale(0.94) translate(-46 -50.4)"}
    documents = {}
    for name, color in logos.items():
        head, body = mark(color, through=True)
        documents[name] = document(body, LOGO_VIEW_BOX, VARIANT_SIZE, head)
    for name, shape in shapes.items():
        looks = {
            name: (gradient(petrol), "url(#bg)", motif("#ffffff", petrol.color)),
            f"{name}-dunkel": ("", DARK_BACKGROUND, motif(DARK_SHEET, DARK_BACKGROUND)),
        }
        for look, (head, fill, sheets) in looks.items():
            if name in place:
                sheets = f'<g transform="{place[name]}">{sheets}</g>'
            documents[look] = document(
                shape.format(fill=fill) + sheets, size=VARIANT_SIZE, head=head
            )
    return documents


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


def render_png(
    browser: str, svg: str, size: int, target: Path, transparent: bool, height: int | None = None
) -> None:
    """Render an SVG to a PNG with headless Chromium.

    @param browser path of the Chromium executable
    @param svg SVG document as large as the image
    @param size width of the image in px, also its height unless one is given
    @param target PNG file to write
    @param transparent keep the background transparent, otherwise it is white
    @param height height of the image in px when it is not square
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
            f"--window-size={size},{height or size}",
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


def write_variants(browser: str | None) -> None:
    """Write the logo in all shapes, as SVG and as PNG with a transparent surrounding.

    @param browser Chromium executable, or None to write only the SVGs
    """
    VARIANTS.mkdir(parents=True, exist_ok=True)
    for name, svg in variants().items():
        (VARIANTS / f"tutti-{name}.svg").write_text(svg)
        if browser is not None:
            render_png(browser, svg, VARIANT_SIZE, VARIANTS / f"tutti-{name}.png", transparent=True)


def write_qr_sign(browser: str | None) -> None:
    """Write the sign the app puts into QR codes and on labels, as SVG and as transparent PNG.

    The simple mark without staff: on a label it is about five millimetres high. The color is fixed,
    not switched for dark mode like in the favicon, because a QR code is always black on white.

    @param browser Chromium executable, or None to write only the SVG
    """
    head, body = mark(ACCENT_LIGHT, simple=True)
    width, height = QR_SIGN_SIZE
    svg = document(body, QR_SIGN_VIEW_BOX, width, head, height)
    (WEB_ICONS / f"{QR_SIGN}.svg").write_text(svg)
    if browser is not None:
        render_png(browser, svg, width, WEB_ICONS / f"{QR_SIGN}.png", True, height)


def main() -> None:
    """Write all files to assets/icon/, the web icons of each accent and the sign for QR codes."""
    svg_only = "--svg-only" in sys.argv[1:]
    browser = None if svg_only else find_browser()
    (TARGET / "tutti-icon.svg").write_text(flat_icon())
    head, body = mark(ACCENT_LIGHT)
    (TARGET / "tutti-zeichen.svg").write_text(document(body, "14 8 72 84", 72, head))
    (TARGET / "favicon.svg").write_text(favicon(accent_by_key(DEFAULT_ACCENT)))
    for accent in ACCENTS:
        write_web_icons(accent, browser)
    write_qr_sign(browser)
    write_variants(browser)


if __name__ == "__main__":
    main()
