# SPDX-License-Identifier: AGPL-3.0-or-later
"""Builds tiny synthetic fonts for the tests of the heading font upload.

One glyph (``.notdef``, a square) is enough for a font that fontTools can parse, convert and
save. The helpers return the file content, so a test can upload it as TTF, OTF, WOFF or WOFF2.
"""

from io import BytesIO

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.t2CharStringPen import T2CharStringPen
from fontTools.pens.ttGlyphPen import TTGlyphPen

# OS/2.fsType: 0 installable embedding, 2 restricted license, 4 preview and print
INSTALLABLE = 0
RESTRICTED = 2
PREVIEW_AND_PRINT = 4


def build_font(
    *,
    fs_type: int = INSTALLABLE,
    postscript: bool = False,
    family: str = "Test",
    named: bool = True,
) -> FontBuilder:
    """Builds a font with a single square glyph.

    :param fs_type: Value of ``OS/2.fsType``, the embedding permissions.
    :param postscript: ``True`` for CFF outlines (OTF), ``False`` for TrueType outlines (TTF).
    :param family: Family name in the ``name`` table, the full name becomes "<family> Regular".
    :param named: ``False`` leaves the ``name`` table empty, like a font that names itself nowhere.
    :return: The builder, its ``font`` attribute is the finished font.
    """
    builder = FontBuilder(1000, isTTF=not postscript)
    builder.setupGlyphOrder([".notdef"])
    builder.setupCharacterMap({})
    pen = T2CharStringPen(500, None) if postscript else TTGlyphPen(None)
    pen.moveTo((0, 0))
    pen.lineTo((0, 500))
    pen.lineTo((500, 500))
    pen.lineTo((500, 0))
    pen.closePath()
    if postscript:
        builder.setupCFF(
            "Test-Regular", {"FullName": "Test Regular"}, {".notdef": pen.getCharString()}, {}
        )
    else:
        builder.setupGlyf({".notdef": pen.glyph()})
    builder.setupHorizontalMetrics({".notdef": (500, 0)})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({"familyName": family, "styleName": "Regular"})
    if not named:
        builder.font["name"].names = []
    builder.setupOS2(fsType=fs_type)
    builder.setupPost()
    return builder


def font_bytes(
    flavor: str, *, fs_type: int = INSTALLABLE, family: str = "Test", named: bool = True
) -> bytes:
    """Builds a font in one of the four accepted file formats.

    :param flavor: ``ttf``, ``otf``, ``woff`` or ``woff2``.
    :param fs_type: Value of ``OS/2.fsType``.
    :param family: Family name in the ``name`` table.
    :param named: ``False`` leaves the ``name`` table empty.
    :return: The file content.
    """
    builder = build_font(fs_type=fs_type, postscript=flavor == "otf", family=family, named=named)
    font = builder.font
    if flavor in ("woff", "woff2"):
        font.flavor = flavor
    buffer = BytesIO()
    font.save(buffer)
    return buffer.getvalue()
