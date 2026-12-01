# SPDX-License-Identifier: AGPL-3.0-or-later
"""QR codes of short links as SVG, PNG and as a module matrix for the label PDFs (#214).

Built with segno (BSD, pure Python). Error correction is at least level M, so a label that got
scratched in the archive or on an instrument case still reads; segno raises the level by itself
when the code has room for it. No logo in the code, it would cost readability.
"""

import io

import segno

# Error correction level, the lowest one segno may use; "boost_error" picks a higher one for free
ERROR_LEVEL = "m"
# Quiet zone around the code in modules; four is what the standard asks for
BORDER = 4
# Allowed edge lengths of the PNG in pixels
MIN_PNG_SIZE = 64
MAX_PNG_SIZE = 2048


def make_qr(url: str) -> segno.QRCode:
    """Encodes a short link.

    :param url: Full address of the short link.
    :return: The QR code (never a Micro QR code, phones do not read those).
    """
    return segno.make_qr(url, error=ERROR_LEVEL, boost_error=True)


def qr_svg(url: str) -> bytes:
    """Draws the QR code of a link as SVG, black on white (also in dark mode), scaling with its box.

    :param url: Full address of the short link.
    :return: The SVG document.
    """
    buffer = io.BytesIO()
    make_qr(url).save(
        buffer,
        kind="svg",
        border=BORDER,
        light="#fff",
        xmldecl=False,
        svgclass=None,
        lineclass=None,
        omitsize=True,
    )
    return buffer.getvalue()


def qr_png(url: str, size: int) -> bytes:
    """Draws the QR code of a link as PNG of about the asked size.

    The modules stay whole pixels, so the picture is as large as possible without exceeding
    ``size``, but at least one pixel per module.

    :param url: Full address of the short link.
    :param size: Wished edge length in pixels, clamped to ``MIN_PNG_SIZE`` … ``MAX_PNG_SIZE``.
    :return: The PNG file.
    """
    code = make_qr(url)
    modules, _ = code.symbol_size(scale=1, border=BORDER)
    edge = min(max(size, MIN_PNG_SIZE), MAX_PNG_SIZE)
    buffer = io.BytesIO()
    code.save(buffer, kind="png", scale=max(1, edge // modules), border=BORDER)
    return buffer.getvalue()


def qr_matrix(url: str) -> list[list[bool]]:
    """Returns the modules of the QR code of a link, without quiet zone.

    :param url: Full address of the short link.
    :return: Rows of modules, ``True`` for dark.
    """
    return [[bool(value) for value in row] for row in make_qr(url).matrix]
