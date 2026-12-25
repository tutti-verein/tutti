# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reads, checks, rewrites and previews uploaded photos and documents (#203, #1092).

Every module that takes such files uses these functions: the attachments of inventory items, the
documents of projects and meetings, certificates and proofs of the card index. ``read_upload``
limits the size (the card index has smaller limits of its own), ``prepare_file`` makes what is
stored of the bytes.

Uploads are judged by their content, never by name or declared type. Photos (JPEG, PNG, WebP,
HEIC/HEIF) are decoded with Pillow (HEIC through the decoder ``pi-heif``), turned upright as the
camera noted, shrunk to ``MAX_EDGE`` and written again without metadata, so the location of a
phone photo never lands in the file store. HEIC becomes JPEG, the other formats keep theirs.
Documents are PDFs or pictures; a PDF is stored as uploaded after a check that it opens, a picture
is treated like a photo. Every file gets a small JPEG preview, for a PDF of its first page
(PyMuPDF). Nothing here touches the database or the file store, the services of the modules do.
"""

import hashlib
import io
from dataclasses import dataclass
from typing import BinaryIO

import pymupdf
from pi_heif import register_heif_opener
from PIL import Image, ImageOps, UnidentifiedImageError

from tutti.config import Settings
from tutti.i18n import N_, _
from tutti.models import AttachmentKind

# Lets Pillow open HEIC and HEIF, the format of iPhone photos
register_heif_opener()

# Read size of an upload
CHUNK_BYTES = 1024 * 1024
# Longest edge of a stored photo, enough to read a type plate
MAX_EDGE = 4000
# Longest edge of a preview, for lists and the detail page
PREVIEW_EDGE = 480
# A decompression bomb is refused before it is decoded
MAX_PIXELS = 60_000_000
JPEG_QUALITY = 85
PREVIEW_QUALITY = 75

PDF_TYPE = "application/pdf"
PREVIEW_TYPE = "image/jpeg"
# Formats Pillow reports: type and suffix of the stored file, format it is saved in
PHOTO_FORMATS = {
    "JPEG": ("image/jpeg", ".jpg", "JPEG"),
    "MPO": ("image/jpeg", ".jpg", "JPEG"),
    "PNG": ("image/png", ".png", "PNG"),
    "WEBP": ("image/webp", ".webp", "WEBP"),
    "HEIF": ("image/jpeg", ".jpg", "JPEG"),
}
# Parsers Pillow may try on an upload; MPO has none of its own, the JPEG parser returns it
OPEN_FORMATS = ("JPEG", "PNG", "WEBP", "HEIF")
REJECTED = N_("Bitte ein Foto (JPEG, PNG, WebP, HEIC) oder ein PDF hochladen.")


class AttachmentFileError(ValueError):
    """A file that cannot be taken as attachment, with a German message.

    :param message: German message.
    :param field: Name of the field the message belongs to, ``file`` for the upload itself. A
        route whose upload has another name translates it.
    """

    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


@dataclass(frozen=True)
class PreparedFile:
    """A checked file ready for the store.

    :param content: Bytes to store.
    :param content_type: Media type of the stored bytes.
    :param suffix: File suffix of the stored bytes, with dot.
    :param sha256: Checksum of ``content``, hex.
    :param preview: JPEG preview, ``None`` when none could be drawn.
    """

    content: bytes
    content_type: str
    suffix: str
    sha256: str
    preview: bytes | None


def read_upload(upload: BinaryIO, settings: Settings) -> bytes:
    """Reads an upload into memory up to ``MAX_UPLOAD_MB``.

    Pictures are decoded in memory anyway; the limit keeps one upload from taking more.

    :param upload: Readable binary stream.
    :param settings: Settings with the limit.
    :return: The bytes.
    :raises AttachmentFileError: When the file is larger than the limit.
    """
    limit = settings.max_upload_mb * 1024 * 1024
    chunks: list[bytes] = []
    size = 0
    while chunk := upload.read(CHUNK_BYTES):
        size += len(chunk)
        if size > limit:
            raise AttachmentFileError(
                _("Die Datei ist zu groß (höchstens {size} MB).").format(
                    size=settings.max_upload_mb
                ),
                "file",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _jpeg(image: Image.Image, quality: int) -> bytes:
    """Writes an image as JPEG without metadata, flattening transparency onto white.

    :param image: The image.
    :param quality: JPEG quality.
    :return: The bytes.
    """
    if image.mode not in ("RGB", "L"):
        rgba = image.convert("RGBA")
        image = Image.new("RGB", rgba.size, "white")
        image.paste(rgba, mask=rgba.getchannel("A"))
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=quality, optimize=True)
    return buffer.getvalue()


def _preview_of(image: Image.Image) -> bytes:
    """Draws the preview of an upright image.

    :param image: The image.
    :return: JPEG bytes.
    """
    small = image.copy()
    small.thumbnail((PREVIEW_EDGE, PREVIEW_EDGE))
    return _jpeg(small, PREVIEW_QUALITY)


def _photo(content: bytes) -> PreparedFile:
    """Rewrites a picture upright and without metadata.

    :param content: Uploaded bytes.
    :return: The prepared file.
    :raises AttachmentFileError: When the bytes are no picture of a known format.
    """
    try:
        # Only the parsers of the allowed formats ever read the unknown bytes
        with Image.open(io.BytesIO(content), formats=OPEN_FORMATS) as opened:
            kind = opened.format or ""
            if kind not in PHOTO_FORMATS:
                raise AttachmentFileError(_(REJECTED), "file")
            if opened.width * opened.height > MAX_PIXELS:
                raise AttachmentFileError(
                    _("Das Bild ist zu groß, bitte mit weniger Pixeln hochladen."), "file"
                )
            image = ImageOps.exif_transpose(opened)
            image.load()
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError) as error:
        raise AttachmentFileError(_(REJECTED), "file") from error
    content_type, suffix, save_as = PHOTO_FORMATS[kind]
    image.thumbnail((MAX_EDGE, MAX_EDGE))
    if save_as == "JPEG":
        stored = _jpeg(image, JPEG_QUALITY)
    else:
        buffer = io.BytesIO()
        # A new file from the pixels only: no EXIF, no text chunks, no colour profile
        options = {"optimize": True} if save_as == "PNG" else {"quality": JPEG_QUALITY}
        image.save(buffer, save_as, **options)
        stored = buffer.getvalue()
    return PreparedFile(
        stored, content_type, suffix, hashlib.sha256(stored).hexdigest(), _preview_of(image)
    )


def _pdf(content: bytes) -> PreparedFile:
    """Checks a PDF and draws its first page as preview; the file is stored unchanged.

    :param content: Uploaded bytes.
    :return: The prepared file.
    :raises AttachmentFileError: When the PDF cannot be opened or has no page.
    """
    try:
        with pymupdf.open(stream=content, filetype="pdf") as document:
            if document.needs_pass or document.page_count == 0:
                raise AttachmentFileError(_("Das PDF lässt sich nicht öffnen."), "file")
            page = document[0]
            scale = PREVIEW_EDGE / max(page.rect.width, page.rect.height, 1)
            pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
            preview = pixmap.tobytes("jpg", jpg_quality=PREVIEW_QUALITY)
    except AttachmentFileError:
        raise
    except Exception as error:  # noqa: BLE001  (MuPDF raises its own types for broken files)
        raise AttachmentFileError(_("Das PDF lässt sich nicht öffnen."), "file") from error
    return PreparedFile(content, PDF_TYPE, ".pdf", hashlib.sha256(content).hexdigest(), preview)


def prepare_file(content: bytes, kind: AttachmentKind) -> PreparedFile:
    """Checks an uploaded file for its kind and prepares what is stored.

    :param content: Uploaded bytes, already limited in size by the caller.
    :param kind: Photo (pictures only) or document (PDF or picture).
    :return: The prepared file.
    :raises AttachmentFileError: For an empty file, another format or a broken file.
    """
    if not content:
        raise AttachmentFileError(_("Die Datei ist leer."), "file")
    if content.startswith(b"%PDF-"):
        if kind is AttachmentKind.PHOTO:
            raise AttachmentFileError(
                _("Ein PDF bitte als Dokument hochladen, nicht als Foto."), "file"
            )
        return _pdf(content)
    return _photo(content)
