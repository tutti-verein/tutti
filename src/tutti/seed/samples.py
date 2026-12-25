# SPDX-License-Identifier: AGPL-3.0-or-later
"""Synthetic files for the demo data and the load test: parts, receipts and photos.

Nothing here is real sheet music. A part is a few staves with the instrument name at the top,
like the header of a printed part, so the import recognises it from the text layer. Receipts are
plain invoices of invented shops, photos are coloured pictures with a label. A forScore setlist
export (``forscore_export``) packs such parts with invented fields the way forScore does, a
backup (``forscore_backup``) holds only fields and setlists, as a real one. A bank statement
(``statement_camt``) lists invented transactions the way online banking exports them. All of it is
drawn on the fly, so the repository holds no binary sample files.
"""

import io
import plistlib
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from functools import lru_cache
from xml.sax.saxutils import escape

import pymupdf
from PIL import Image, ImageDraw

from tutti.forscore.archive import archive, gzip_bytes
from tutti.forscore.reader import BACKUP_MAGIC


# Both demo groups play the same pieces, so many parts repeat; the result is the same each time
@lru_cache(maxsize=512)
def part_pdf(header: str, footer: str, pages: int = 2, page_word: str = "Seite") -> bytes:
    """Draws a synthetic part with a header line and empty staves.

    :param header: Text at the top of each page, e.g. ``Trompete in B 1``; the import reads the
        instrument from it.
    :param footer: Smaller line below, e.g. the title of the piece.
    :param pages: Number of pages.
    :param page_word: Word before the page number, ``"Page"`` for the English demo group (#576).
    :return: The PDF.
    """
    document = pymupdf.open()
    for page_number in range(1, pages + 1):
        page = document.new_page(width=595, height=842)
        page.insert_text((72, 72), header, fontsize=20)
        page.insert_text((72, 110), f"{footer}, {page_word} {page_number}", fontsize=11)
        # One shape for all staff lines; a drawing call per line is ten times slower
        shape = page.new_shape()
        for staff in range(10):
            top = 160 + staff * 60
            for line in range(5):
                y = top + line * 6
                shape.draw_line((72, y), (523, y))
        shape.finish(width=0.5)
        shape.commit()
    content = document.tobytes(garbage=1, deflate=True)
    document.close()
    return content


def parts_pdf(headers: list[str], footer: str, page_word: str = "Seite") -> bytes:
    """Puts several one-page parts into one PDF, like a scanned stack for the import.

    :param headers: Header line of each part, one page each.
    :param footer: Smaller line below the header.
    :param page_word: Word before the page number, see ``part_pdf``.
    :return: The PDF with one page per header.
    """
    document = pymupdf.open()
    for header in headers:
        with pymupdf.open(
            stream=part_pdf(header, footer, pages=1, page_word=page_word), filetype="pdf"
        ) as part:
            document.insert_pdf(part)
    content = document.tobytes(garbage=3, deflate=True)
    document.close()
    return content


def receipt_pdf(
    shop: str,
    number: str,
    lines: list[tuple[str, str]],
    title: str = "Rechnung",
    footer: str = "Beispieldaten, keine echte Rechnung",
) -> bytes:
    """Draws a simple invoice of an invented shop.

    :param shop: Name of the shop.
    :param number: Invoice number.
    :param lines: Position and amount, e.g. ``("Notensatz", "89,00 €")``.
    :param title: Word before the number, ``"Invoice"`` for the English demo group (#576).
    :param footer: Note at the foot of the page that the data is invented.
    :return: The PDF, one page.
    """
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 80), shop, fontsize=18)
    page.insert_text((72, 120), f"{title} {number}", fontsize=13)
    for index, (text, amount) in enumerate(lines):
        y = 180 + index * 24
        page.insert_text((72, y), text, fontsize=11)
        page.insert_text((440, y), amount, fontsize=11)
    page.insert_text((72, 760), footer, fontsize=9)
    content = document.tobytes(garbage=3, deflate=True)
    document.close()
    return content


def letter_pdf(
    sender: str,
    subject: str,
    lines: list[str],
    footer: str = "Beispieldaten, kein echtes Schreiben",
) -> bytes:
    """Draws a short letter of an invented sender, e.g. a permit or an offer.

    :param sender: Name of the sender, e.g. ``"Ordnungsamt Beispielstadt"``.
    :param subject: Subject line.
    :param lines: Lines of the text, one per line on the page.
    :param footer: Note at the foot of the page that the letter is invented, English for the
        English demo group (#576).
    :return: The PDF, one page.
    """
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 80), sender, fontsize=16)
    page.insert_text((72, 130), subject, fontsize=13)
    for index, text in enumerate(lines):
        page.insert_text((72, 180 + index * 22), text, fontsize=11)
    page.insert_text((72, 760), footer, fontsize=9)
    content = document.tobytes(garbage=3, deflate=True)
    document.close()
    return content


def photo_jpeg(label: str, colour: tuple[int, int, int]) -> bytes:
    """Draws a small photo stand-in: a coloured area with a simple shape and a label.

    :param label: Text in the picture, e.g. the name of the item.
    :param colour: Background colour as RGB.
    :return: JPEG bytes, 800 x 600 pixels.
    """
    picture = Image.new("RGB", (800, 600), colour)
    draw = ImageDraw.Draw(picture)
    darker = tuple(max(0, value - 60) for value in colour)
    draw.ellipse((250, 120, 550, 420), fill=darker)
    draw.rectangle((0, 500, 800, 600), fill=(255, 255, 255))
    draw.text((30, 535), label, fill=(30, 30, 30), font_size=36)
    buffer = io.BytesIO()
    picture.save(buffer, "JPEG", quality=80)
    return buffer.getvalue()


def portrait_jpeg(initials: str, colour: tuple[int, int, int]) -> bytes:
    """Draws a portrait stand-in for a person of the card index (#716): head, shoulders, initials.

    :param initials: Up to two letters shown on the chest, e.g. the initials of an invented person.
    :param colour: Background colour as RGB.
    :return: JPEG bytes, 256 x 256 pixels, no real face.
    """
    picture = Image.new("RGB", (256, 256), colour)
    draw = ImageDraw.Draw(picture)
    darker = tuple(max(0, value - 70) for value in colour)
    draw.ellipse((78, 40, 178, 150), fill=darker)
    draw.ellipse((28, 150, 228, 330), fill=darker)
    draw.text((128, 205), initials, fill=(245, 245, 245), font_size=44, anchor="mm")
    buffer = io.BytesIO()
    picture.save(buffer, "JPEG", quality=80)
    return buffer.getvalue()


def statement_camt(
    iban: str, opening: Decimal, moves: Sequence[tuple[date, str, str, str, str]]
) -> bytes:
    """Writes an invented bank statement as CAMT.053.

    :param iban: IBAN of the account.
    :param opening: Balance before the first transaction.
    :param moves: Day, amount with its sign, other side, its IBAN (may be empty) and purpose of
        each transaction, the oldest first.
    :return: The XML file.
    """
    closing = opening + sum(Decimal(amount) for _day, amount, *_rest in moves)
    parts = []
    for code, amount, day in (("OPBD", opening, moves[0][0]), ("CLBD", closing, moves[-1][0])):
        side = "DBIT" if amount < 0 else "CRDT"
        parts.append(
            f"<Bal><Tp><CdOrPrtry><Cd>{code}</Cd></CdOrPrtry></Tp>"
            f'<Amt Ccy="EUR">{abs(amount)}</Amt><CdtDbtInd>{side}</CdtDbtInd>'
            f"<Dt><Dt>{day}</Dt></Dt></Bal>"
        )
    for number, (day, text, name, other, purpose) in enumerate(moves, start=1):
        amount = Decimal(text)
        side, role = ("DBIT", "Cdtr") if amount < 0 else ("CRDT", "Dbtr")
        account = f"<{role}Acct><Id><IBAN>{other}</IBAN></Id></{role}Acct>" if other else ""
        parts.append(
            f'<Ntry><Amt Ccy="EUR">{abs(amount)}</Amt><CdtDbtInd>{side}</CdtDbtInd>'
            f"<Sts><Cd>BOOK</Cd></Sts><BookgDt><Dt>{day}</Dt></BookgDt>"
            f"<ValDt><Dt>{day}</Dt></ValDt><AcctSvcrRef>{day:%Y%m%d}-{number}</AcctSvcrRef>"
            f'<NtryDtls><TxDtls><Amt Ccy="EUR">{abs(amount)}</Amt><RltdPties><{role}><Pty>'
            f"<Nm>{escape(name)}</Nm></Pty></{role}>{account}</RltdPties>"
            f"<RmtInf><Ustrd>{escape(purpose)}</Ustrd></RmtInf></TxDtls></NtryDtls></Ntry>"
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.08"><BkToCstmrStmt><Stmt>'
        f"<Id>1</Id><Acct><Id><IBAN>{iban}</IBAN></Id><Ccy>EUR</Ccy></Acct>{''.join(parts)}"
        "</Stmt></BkToCstmrStmt></Document>"
    ).encode()


def forscore_export(lines: list[dict], files: list[tuple[str, dict, bytes]]) -> bytes:
    """Packs a forScore setlist export (``.4ss``) like forScore writes it (#390).

    :param lines: Setlist lines with ``Title``, ``FilePath`` and ``Identifier``; ``Placeholder``
        set to ``1`` makes a separator.
    :param files: Per PDF its name, its forScore fields (``title``, ``composer``, ``labels`` as
        comma-separated text, ``bpm``, ``signature``, ``key`` as forScore's number …) and the PDF.
    :return: The gzip-compressed archive.
    """
    entries = []
    for name, fields, pdf in files:
        entry: dict = {f"{name}|{field}": value for field, value in fields.items()}
        # forScore puts zero bytes in front of the PDF
        entry["pdfData"] = b"\0" * 16 + pdf
        entries.append(entry)
    return gzip_bytes(archive({"setlist": lines, "files": entries}))


def forscore_backup(
    files: dict[str, dict], setlists: dict[str, tuple[str | None, list[dict]]]
) -> bytes:
    """Packs a forScore backup (``.4sb``) with fields and setlists but no PDFs, as forScore does.

    :param files: Per PDF name its forScore fields (``title``, ``composer``, ``libraries`` and
        ``labels`` as comma-separated text, ``bpm``, ``signature``, ``key`` as forScore's number …).
    :param setlists: Per setlist name its library (``None`` for none) and its lines with
        ``Title``, ``FilePath`` and ``Identifier``; ``Placeholder`` set to ``1`` makes a separator.
    :return: The backup: a marker, then entries of two 16-byte lengths, name and gzip data.
    """
    table: dict = {
        f"{name}|{field}": value
        for name, fields in files.items()
        for field, value in fields.items()
    }
    for name, (_, lines) in setlists.items():
        table[f"&SET;{name}"] = lines
    table["&SYS;setlists"] = [f"&SET;{name}" for name in setlists]
    table["&SYS;setlistLibraries"] = {
        name: library or "" for name, (library, _) in setlists.items()
    }
    data = gzip_bytes(plistlib.dumps(table, fmt=plistlib.FMT_BINARY))
    name = b"library"
    return BACKUP_MAGIC + f"{len(name):>16}{len(data):>16}".encode() + name + data
