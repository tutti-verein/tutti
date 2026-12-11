# SPDX-License-Identifier: AGPL-3.0-or-later
"""Print design of a group: colors, font, heading font and logo for printed setlists."""

import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import BinaryIO

from defusedxml import ElementTree as SafeET
from fontTools.ttLib import TTFont
from PIL import Image, UnidentifiedImageError

from tutti.filestore import FileStore
from tutti.i18n import N_, _
from tutti.models import Group
from tutti.print_design import LOGO_PARSERS, print_failed_name, print_logo_name
from tutti.storage import RejectedUploadError

HEX_COLOR = re.compile(r"#[0-9a-fA-F]{6}")
MAX_LOGO_BYTES = 2 * 1024 * 1024
MAX_FONT_BYTES = 2 * 1024 * 1024
# A WOFF or WOFF2 file unpacks to more than it weighs, more than this is no print font
MAX_FONT_UNPACKED_BYTES = 16 * 1024 * 1024
# OS/2.fsType bit 1: the vendor forbids embedding the font in documents
FS_TYPE_RESTRICTED = 0x0002
HEADING_FONT_FAMILY = "Tutti Heading"
HEADING_FONT_MEDIA_TYPE = "font/woff2"
NOT_A_FONT = N_("Das ist keine gültige Schrift. Erlaubt sind WOFF2, WOFF, TTF und OTF.")
# Longest font name shown in the settings; longer names are cut
MAX_FONT_NAME_LENGTH = 80
# The browser asks again each time, the ETag of the file answers with 304 while it is unchanged
HEADING_FONT_HEADERS = {"Cache-Control": "no-cache"}
SVG_SNIFF_BYTES = 1024
# Scripts inside an SVG must not run when somebody opens the logo address directly
LOGO_HEADERS = {
    "Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'",
    "Cache-Control": "private, no-cache",
}
LOGO_MEDIA_TYPES = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "webp": "image/webp",
    "svg": "image/svg+xml",
}


@dataclass(frozen=True)
class PrintFont:
    """Font choice for printouts: label in the form and CSS font stack."""

    label: str
    stack: str


PRINT_FONTS = {
    "serif": PrintFont("Source Serif", '"Source Serif 4", Georgia, serif'),
    "sans": PrintFont("Inter", "Inter, Helvetica, Arial, sans-serif"),
    "classic": PrintFont("EB Garamond", '"EB Garamond", Garamond, serif'),
}


def design_css(group: Group, heading_font_url: str | None = None) -> str:
    """Builds the CSS for the print design of a group.

    :param group: Group with validated colors and font key.
    :param heading_font_url: Address of the heading font, ``None`` when the group has none. The
        address differs between the print view of the group and the share link, so the caller
        names it.
    :return: CSS text with a ``:root`` rule and, with a heading font, an ``@font-face`` rule.
    """
    # Colors and the font key are validated when saved, so they are safe to place in CSS
    font = PRINT_FONTS[group.print_font]
    heading_font = "var(--print-font)"
    face = ""
    if heading_font_url is not None:
        # The body font is the fallback while the heading font loads
        heading_font = f'"{HEADING_FONT_FAMILY}", var(--print-font)'
        face = (
            "@font-face {\n"
            f'  font-family: "{HEADING_FONT_FAMILY}";\n'
            f'  src: url("{heading_font_url}") format("woff2");\n'
            "  font-display: swap;\n"
            "}\n"
        )
    return (
        f"{face}"
        ":root {\n"
        f"  --print-primary: {group.print_primary_color};\n"
        f"  --print-accent: {group.print_accent_color};\n"
        f"  --print-font: {font.stack};\n"
        f"  --print-heading-font: {heading_font};\n"
        "}\n"
    )


def detect_logo_type(content: bytes) -> str:
    """Detects the image type of a logo from its first bytes.

    :param content: Content of the uploaded file.
    :return: File extension: ``png``, ``jpg``, ``webp`` or ``svg``.
    :raises RejectedUploadError: For any other file type.
    """
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if content.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "webp"
    if b"<svg" in content[:SVG_SNIFF_BYTES].lower():
        return "svg"
    raise RejectedUploadError(_("Bitte eine SVG-, PNG-, JPEG- oder WebP-Datei hochladen."))


def store_logo(upload: BinaryIO, store: FileStore, prefix: str) -> str:
    """Stores an uploaded logo under a new random name.

    :param upload: Readable binary stream of the upload.
    :param store: The file store.
    :param prefix: Key of the group directory, the group id.
    :return: File name of the stored logo.
    :raises RejectedUploadError: When the file is too large or no supported image.
    """
    content = upload.read(MAX_LOGO_BYTES + 1)
    if len(content) > MAX_LOGO_BYTES:
        raise RejectedUploadError(_("Das Logo ist zu groß, erlaubt sind 2 MB."))

    logo_name = f"logo-{uuid.uuid4()}.{detect_logo_type(content)}"
    store.write_bytes(f"{prefix}/{logo_name}", content)
    return logo_name


def logo_media_type(logo_name: str) -> str:
    """Returns the media type matching a stored logo.

    :param logo_name: File name as returned by ``store_logo``.
    :return: Media type like ``image/png``.
    """
    return LOGO_MEDIA_TYPES[logo_name.rsplit(".", 1)[1]]


def read_font(content: bytes) -> TTFont:
    """Parses and checks the content of an uploaded font file.

    :param content: The uploaded bytes, TTF, OTF, WOFF or WOFF2.
    :return: The parsed font, its tables are not unpacked yet.
    :raises RejectedUploadError: When the content is no usable font or its vendor forbids embedding.
    """
    try:
        font = TTFont(BytesIO(content))
        unpacked = sum(
            getattr(entry, "origLength", entry.length) for entry in font.reader.tables.values()
        )
        has_outlines = any(table in font for table in ("glyf", "CFF ", "CFF2"))
        fs_type = font["OS/2"].fsType if "OS/2" in font else 0
    except Exception as error:  # fontTools raises many kinds of errors for broken files
        raise RejectedUploadError(_(NOT_A_FONT)) from error
    if unpacked > MAX_FONT_UNPACKED_BYTES or not has_outlines:
        raise RejectedUploadError(_(NOT_A_FONT))
    if fs_type & FS_TYPE_RESTRICTED:
        raise RejectedUploadError(
            _("Der Hersteller erlaubt das Einbetten dieser Schrift nicht (Lizenz „Restricted“).")
        )
    return font


def clean_text(text: str) -> str:
    """Makes a text from a file safe to show in one line.

    Line breaks and tabs become spaces, other control characters are dropped, runs of spaces
    shrink to one.

    :param text: Raw text, for example a name from a font.
    :return: Printable text without line breaks.
    """
    single_line = " ".join(text.split())
    return " ".join("".join(c for c in single_line if c.isprintable()).split())


def font_display_name(font: TTFont, fallback: str) -> str:
    """Reads the name of a font for the settings page.

    Takes the full name from the ``name`` table (for example "Trajan Pro Regular"), then the
    family name, then the fallback. Control characters are dropped and the length is limited, so
    a crafted name cannot do harm where it is shown.

    :param font: Parsed font.
    :param fallback: Name to use when the font names itself nowhere, usually the file name.
    :return: A short, printable name; never empty.
    """
    try:
        names = font["name"]
        raw = names.getBestFullName() or names.getBestFamilyName() or ""
    except Exception:  # a broken name table only costs the name
        raw = ""
    cleaned = clean_text(str(raw))
    name = cleaned[:MAX_FONT_NAME_LENGTH].strip()
    if name:
        return name
    stem = clean_text(Path(fallback).stem)
    return stem[:MAX_FONT_NAME_LENGTH].strip() or "Schmuckschrift"


@dataclass(frozen=True)
class StoredFont:
    """A heading font after the upload.

    :param file_name: Name of the stored WOFF2 file in the directory of the group.
    :param display_name: Name of the font as shown in the settings.
    """

    file_name: str
    display_name: str


def store_heading_font(
    upload: BinaryIO, store: FileStore, prefix: str, original_name: str = ""
) -> StoredFont:
    """Checks an uploaded font and stores it as WOFF2 under a new random name.

    The file is judged by its content, not by its name. The original file is never stored: the
    font is written anew as WOFF2, the smallest format all current browsers load, which also
    drops anything in the upload that is not a font.

    :param upload: Readable binary stream of the upload.
    :param store: The file store.
    :param prefix: Key of the group directory, the group id.
    :param original_name: Name of the uploaded file, used as the display name when the font
        names itself nowhere. The name is never used for the stored file.
    :return: File name and display name of the stored font.
    :raises RejectedUploadError: When the file is too large, no font or not allowed to embed.
    """
    content = upload.read(MAX_FONT_BYTES + 1)
    if len(content) > MAX_FONT_BYTES:
        raise RejectedUploadError(_("Die Schrift ist zu groß, erlaubt sind 2 MB."))

    font = read_font(content)
    display_name = font_display_name(font, original_name)
    converted = BytesIO()
    try:
        font.flavor = "woff2"
        font.save(converted)
    except Exception as error:  # a broken table only shows up while unpacking it
        raise RejectedUploadError(_(NOT_A_FONT)) from error

    font_name = f"heading-{uuid.uuid4()}.woff2"
    store.write_bytes(f"{prefix}/{font_name}", converted.getvalue())
    return StoredFont(font_name, display_name)


# Longest client file name kept with the logo, as long as the column
MAX_LOGO_NAME_LENGTH = 255
LOGO_FORMAT_LABELS = {"png": "PNG", "jpg": "JPEG", "webp": "WebP", "svg": "SVG"}
SVG_LENGTH = re.compile(r"\s*([0-9]*\.?[0-9]+)\s*(px)?\s*")


def clean_logo_name(name: str | None) -> str | None:
    """Reduces a client file name to something safe to store and show.

    Only the last path part is kept (browsers differ in whether they send a path), control
    characters and line breaks are dropped, the length is limited.

    :param name: File name as sent by the browser, may be empty.
    :return: The cleaned name, ``None`` when nothing usable is left.
    """
    if not name:
        return None
    base = re.split(r"[\\/]", name)[-1]
    cleaned = clean_text(base)[:MAX_LOGO_NAME_LENGTH].strip()
    return cleaned or None


@dataclass(frozen=True)
class LogoInfo:
    """What is known about the stored logo of a group.

    :param format: Readable type: ``SVG``, ``PNG``, ``JPEG`` or ``WebP``.
    :param size_bytes: Size of the stored file, ``None`` when the file is missing.
    :param width: Width in pixels (for an SVG its ``width`` or ``viewBox``), ``None`` when unknown.
    :param height: Height in pixels, ``None`` when unknown.
    :param print_ready: Whether sheets can print the logo: always for PNG, JPEG and WebP, for an
        SVG when its print PNG exists.
    :param print_failed: Whether the SVG could not be converted for printing (marker file).
    :param original_name: File name at the upload, ``None`` for logos uploaded before #743.
    :param uploaded_at: Time of the upload, ``None`` for older logos.
    :param uploaded_by: Display name of the uploader, ``None`` for older logos or a deleted user.
    """

    format: str
    size_bytes: int | None
    width: int | None
    height: int | None
    print_ready: bool
    print_failed: bool
    original_name: str | None
    uploaded_at: datetime | None
    uploaded_by: str | None


def _svg_length(value: str | None) -> float | None:
    """Reads an SVG length that is plain pixels.

    :param value: Attribute value, e.g. ``"40"`` or ``"40px"``.
    :return: The number, ``None`` for other units, percentages or no value.
    """
    match = SVG_LENGTH.fullmatch(value) if value else None
    return float(match.group(1)) if match else None


def svg_dimensions(content: bytes) -> tuple[int, int] | None:
    """Reads the size an SVG declares, without drawing it.

    ``width`` and ``height`` in pixels win, else the ``viewBox``. The parser is ``defusedxml``
    (no DTD, no entities, nothing is fetched).

    :param content: The SVG file.
    :return: Width and height in pixels, ``None`` when the file does not parse or declares none.
    """
    try:
        root = SafeET.fromstring(content, forbid_dtd=True)
    except Exception:  # broken or hostile XML only costs the dimensions
        return None
    width, height = _svg_length(root.get("width")), _svg_length(root.get("height"))
    if width is None or height is None:
        parts = (root.get("viewBox") or "").replace(",", " ").split()
        try:
            width, height = float(parts[2]), float(parts[3])
        except (IndexError, ValueError):
            return None
    if not 0 < width < 1e7 or not 0 < height < 1e7:
        return None
    return round(width), round(height)


def raster_dimensions(store: FileStore, key: str) -> tuple[int, int] | None:
    """Reads the pixel size of a PNG, JPEG or WebP from its header.

    :param store: The file store.
    :param key: Key of the image.
    :return: Width and height, ``None`` when the file cannot be read.
    """
    try:
        with store.local_path(key) as path, Image.open(path, formats=LOGO_PARSERS) as opened:
            return opened.width, opened.height
    except (OSError, SyntaxError, UnidentifiedImageError, Image.DecompressionBombError):
        return None


def logo_info(store: FileStore, group: Group) -> LogoInfo | None:
    """Collects what the settings page shows about the logo of a group.

    Works for logos uploaded before the upload data was kept: those have no name, time or
    uploader, the rest comes from the file itself. A missing or unreadable file only leaves the
    affected fields empty.

    :param store: The file store.
    :param group: The group.
    :return: The facts, ``None`` when the group has no logo.
    """
    if group.logo_path is None:
        return None
    extension = group.logo_path.rsplit(".", 1)[-1]
    key = f"{group.id}/{group.logo_path}"
    size = store.size(key)
    dimensions = None
    if size is not None:
        if extension == "svg":
            try:
                with store.local_path(key) as path, path.open("rb") as handle:
                    dimensions = svg_dimensions(handle.read(MAX_LOGO_BYTES + 1))
            except OSError:
                dimensions = None
        else:
            dimensions = raster_dimensions(store, key)
    if extension == "svg":
        print_ready = store.size(f"{group.id}/{print_logo_name(group.logo_path)}") is not None
        print_failed = store.size(f"{group.id}/{print_failed_name(group.logo_path)}") is not None
    else:
        print_ready, print_failed = size is not None, False
    uploader = group.logo_uploaded_by
    return LogoInfo(
        format=LOGO_FORMAT_LABELS.get(extension, extension.upper()),
        size_bytes=size,
        width=dimensions[0] if dimensions else None,
        height=dimensions[1] if dimensions else None,
        print_ready=print_ready,
        print_failed=print_failed,
        original_name=group.logo_original_name,
        uploaded_at=group.logo_uploaded_at,
        uploaded_by=uploader.display_name if uploader else None,
    )
