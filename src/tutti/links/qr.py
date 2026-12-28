# SPDX-License-Identifier: AGPL-3.0-or-later
"""QR codes of short links as SVG, PNG and as a module matrix for the label PDFs (#214).

Built with segno (BSD, pure Python). Error correction is at least level M, so a label that got
scratched in the archive or on an instrument case still reads; segno raises the level by itself
when the code has room for it.

Large codes on screen can carry the Tutti sign in the middle (``sign=True``, #1342). They use
level H, which restores up to 30 % of the code, and the modules behind the sign are left out with
a margin around it, so a camera meets white paper and not a pattern that is nearly right. Codes on
labels never carry it: their modules are small and paper gets dirty, they need the reserve
themselves. The sign stands beside the code there (``labels/render.py``).
"""

import io
from functools import cache
from pathlib import Path

import segno
from PIL import Image

# Error correction level, the lowest one segno may use; "boost_error" picks a higher one for free
ERROR_LEVEL = "m"
# Quiet zone around the code in modules; four is what the standard asks for
BORDER = 4
# Allowed edge lengths of the PNG in pixels
MIN_PNG_SIZE = 64
MAX_PNG_SIZE = 2048
# Error correction level of codes with the sign in the middle, the highest there is
SIGN_LEVEL = "h"
# Edge of the square cleared for the sign, at most this share of the edge of the code. It costs
# about half of what level H restores or less, so a code with the sign bears about as much dirt and
# as many scratches as a plain one of level M; tests/test_links.py counts it for many sizes
SIGN_SHARE = 0.24
# The sign, written by scripts/build_icons.py, its viewBox and its width divided by its height
SIGN_FILE = Path(__file__).resolve().parent.parent / "static" / "icons" / "qr-sign.svg"
SIGN_VIEW_BOX = "13 15 66 71"
SIGN_RATIO = 66 / 71


@cache
def sign_png() -> bytes:
    """Reads the Tutti sign as PNG with transparent background.

    :return: The PNG file.
    """
    return SIGN_FILE.with_suffix(".png").read_bytes()


@cache
def _sign_shapes() -> str:
    """Reads the drawing inside the SVG of the sign, without its outer element.

    :return: SVG elements in the coordinates of ``SIGN_VIEW_BOX``.
    """
    svg = SIGN_FILE.read_text()
    start = svg.index(">", svg.index("<svg")) + 1
    return svg[start : svg.rindex("</svg>")]


def make_qr(url: str) -> segno.QRCode:
    """Encodes a short link.

    :param url: Full address of the short link.
    :return: The QR code (never a Micro QR code, phones do not read those).
    """
    return segno.make_qr(url, error=ERROR_LEVEL, boost_error=True)


def make_sign_qr(url: str) -> tuple[segno.QRCode, tuple[float, float, float, float]]:
    """Encodes a short link with an empty square in the middle for the sign.

    :param url: Full address of the short link.
    :return: The QR code and the box of the sign: left, top, width and height in modules, counted
        from the edge of the quiet zone.
    """
    code = segno.make_qr(url, error=SIGN_LEVEL)
    modules = len(code.matrix)
    cleared = int(modules * SIGN_SHARE)
    # The same parity as the code, which is always odd, puts the square exactly in the middle;
    # never rounded up, small codes have little to spare
    cleared -= (modules - cleared) % 2
    start = (modules - cleared) // 2
    for row in code.matrix[start : start + cleared]:
        row[start : start + cleared] = bytes(cleared)
    # Half a module of white above and below; the sign is narrower than high, so more at the sides
    height = cleared - 1
    width = height * SIGN_RATIO
    middle = BORDER + modules / 2
    return code, (middle - width / 2, middle - height / 2, width, height)


def qr_svg(url: str, *, sign: bool = False) -> bytes:
    """Draws the QR code of a link as SVG, black on white (also in dark mode), scaling with its box.

    :param url: Full address of the short link.
    :param sign: Put the Tutti sign in the middle, for large codes on screen.
    :return: The SVG document.
    """
    code, box = make_sign_qr(url) if sign else (make_qr(url), None)
    buffer = io.BytesIO()
    code.save(
        buffer,
        kind="svg",
        border=BORDER,
        light="#fff",
        xmldecl=False,
        svgclass=None,
        lineclass=None,
        omitsize=True,
    )
    svg = buffer.getvalue()
    if box is None:
        return svg
    left, top, width, height = box
    drawing = (
        f'<svg x="{left:.3f}" y="{top:.3f}" width="{width:.3f}" height="{height:.3f}" '
        f'viewBox="{SIGN_VIEW_BOX}">{_sign_shapes()}</svg></svg>'
    )
    return svg[: svg.rindex(b"</svg>")] + drawing.encode()


def qr_png(url: str, size: int, *, sign: bool = False) -> bytes:
    """Draws the QR code of a link as PNG of about the asked size.

    The modules stay whole pixels, so the picture is as large as possible without exceeding
    ``size``, but at least one pixel per module.

    :param url: Full address of the short link.
    :param size: Wished edge length in pixels, clamped to ``MIN_PNG_SIZE`` … ``MAX_PNG_SIZE``.
    :param sign: Put the Tutti sign in the middle, for large codes on screen.
    :return: The PNG file.
    """
    code, box = make_sign_qr(url) if sign else (make_qr(url), None)
    modules, _ = code.symbol_size(scale=1, border=BORDER)
    edge = min(max(size, MIN_PNG_SIZE), MAX_PNG_SIZE)
    buffer = io.BytesIO()
    scale = max(1, edge // modules)
    code.save(buffer, kind="png", scale=scale, border=BORDER)
    if box is None:
        return buffer.getvalue()
    left, top, width, height = (round(value * scale) for value in box)
    with Image.open(buffer) as drawn, Image.open(io.BytesIO(sign_png())) as mark:
        picture = drawn.convert("RGB")
        small = mark.convert("RGBA").resize((width, height), Image.Resampling.LANCZOS)
    picture.paste(small, (left, top), small)
    output = io.BytesIO()
    picture.save(output, format="PNG", optimize=True)
    return output.getvalue()


def qr_matrix(url: str) -> list[list[bool]]:
    """Returns the modules of the QR code of a link, without quiet zone.

    :param url: Full address of the short link.
    :return: Rows of modules, ``True`` for dark.
    """
    return [[bool(value) for value in row] for row in make_qr(url).matrix]
