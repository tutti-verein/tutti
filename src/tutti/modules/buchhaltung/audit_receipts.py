# SPDX-License-Identifier: AGPL-3.0-or-later
"""All receipts of the period of an audit as one ZIP file (#704).

The files are named by the number of their entry, so the auditors read them in the order of the
books, without a connection too. The archive is written while it is sent: nothing is stored on the
server, and a year of receipts needs the memory of one chunk. What cannot be read is named in the
list ``_belege.csv`` at the end instead of breaking the download.
"""

import io
import logging
import time
import zipfile
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import PurePosixPath

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from tutti.filestore import FileStore
from tutti.groups.account_export import readable
from tutti.i18n import _
from tutti.models import AccountingAudit, AccountingEntry
from tutti.modules.buchhaltung.audits import in_period
from tutti.modules.buchhaltung.documents import document_file_key
from tutti.table_file import to_csv

logger = logging.getLogger(__name__)

CHUNK_BYTES = 256 * 1024
# Sorts before the numbers of the entries
INDEX_NAME = "_belege.csv"


@dataclass(frozen=True)
class ReceiptLine:
    """A receipt of an entry, or an entry without one, as a line of the list.

    Plain values, because the session of the request may be closed while the archive is sent.

    :param number: Number of the entry.
    :param booked_on: Its day.
    :param text: What it was for.
    :param counterparty: Who paid or was paid.
    :param amount: Its amount.
    :param reason: Why there is no receipt.
    :param name: Name of the file in the archive, empty without a receipt.
    :param key: Key in the file store, empty without a receipt.
    """

    number: str
    booked_on: date
    text: str
    counterparty: str
    amount: Decimal
    reason: str = ""
    name: str = ""
    key: str = ""


def list_receipts(db: Session, row: AccountingAudit) -> list[ReceiptLine]:
    """Lists what goes into the archive.

    :param db: Database session.
    :param row: The audit.
    :return: One line per entry and receipt by number; a receipt of several entries is one file.
    """
    entry = AccountingEntry
    entries = db.scalars(
        select(entry)
        .where(*in_period(row))
        .options(selectinload(entry.documents), selectinload(entry.fiscal_year))
        .order_by(entry.number)
    )
    names: dict[object, str] = {}
    used: set[str] = set()
    lines = []
    for each in entries:
        values = (
            each.display_number,
            each.booked_on,
            each.text,
            each.counterparty,
            each.amount,
        )
        if not each.documents:
            lines.append(ReceiptLine(*values, reason=each.no_document_reason))
        for document in each.documents:
            if document.id not in names:
                start = f"{each.number:04d}_{each.booked_on.isoformat()}"
                names[document.id] = _file_name(start, document.filename, used)
            lines.append(
                ReceiptLine(*values, name=names[document.id], key=document_file_key(document))
            )
    return lines


def _file_name(start: str, filename: str, used: set[str]) -> str:
    """Names a file in the archive.

    :param start: Number and day of the entry.
    :param filename: Name the receipt was uploaded with.
    :param used: Names in lower case that are taken, the new one is added.
    :return: For example ``0017_2026-03-04_Rechnung.pdf``.
    """
    path = PurePosixPath(readable(filename.replace("/", " "), "beleg"))
    # The suffix comes from the full name, a long name loses it when it is cut
    suffix = PurePosixPath(filename).suffix[:10]
    stem = readable(path.stem, "beleg")
    name, count = f"{start}_{stem}{suffix}", 1
    while name.casefold() in used:
        count += 1
        name = f"{start}_{stem}-{count}{suffix}"
    used.add(name.casefold())
    return name


class _Outbox(io.RawIOBase):
    """Takes what ``zipfile`` writes and gives it on in pieces; it cannot seek."""

    def __init__(self) -> None:
        """Starts empty."""
        super().__init__()
        self._parts: list[bytes] = []

    def writable(self) -> bool:
        """Tells that it can be written to.

        :return: Always ``True``.
        """
        return True

    def write(self, data: bytes) -> int:  # type: ignore[override]
        """Keeps a piece until it is taken.

        :param data: The piece.
        :return: Its length.
        """
        self._parts.append(bytes(data))
        return len(data)

    def take(self) -> bytes:
        """Takes what was written since the last call.

        :return: The bytes, may be empty.
        """
        data, self._parts = b"".join(self._parts), []
        return data


def stream_zip(
    store: FileStore, lines: Sequence[ReceiptLine], header: Sequence[str], missing: str
) -> Iterator[bytes]:
    """Writes the archive piece by piece.

    :param store: The file store.
    :param lines: What goes into it.
    :param header: Names of the columns of the list, in the language of the request.
    :param missing: Remark for a file that cannot be read.
    :return: The pieces.
    """
    outbox, done, lost = _Outbox(), set(), set()
    with zipfile.ZipFile(outbox, "w", zipfile.ZIP_STORED) as archive:
        for line in lines:
            if not line.key or line.name in done:
                continue
            done.add(line.name)
            try:
                with store.local_path(line.key) as path, path.open("rb") as source:
                    # Photos and PDFs hardly compress, so they go in as they are
                    info = zipfile.ZipInfo(line.name, time.localtime()[:6])
                    with archive.open(info, "w") as target:
                        while chunk := source.read(CHUNK_BYTES):
                            target.write(chunk)
                            yield outbox.take()
            except Exception:  # store errors: OSError, botocore ClientError
                lost.add(line.name)
                logger.exception("A receipt of the archive of an audit could not be read")
        rows = [
            (
                line.number,
                line.booked_on,
                line.text,
                line.counterparty,
                line.amount,
                line.name,
                missing if line.name in lost else line.reason,
            )
            for line in lines
        ]
        archive.writestr(INDEX_NAME, to_csv(header, rows))
        yield outbox.take()
    yield outbox.take()


def list_header() -> list[str]:
    """Names the columns of the list while the language of the request is known.

    :return: The seven columns.
    """
    return [
        _("Belegnummer"),
        _("Datum"),
        _("Text"),
        _("Von/An"),
        _("Betrag"),
        _("Datei"),
        _("Bemerkung"),
    ]
