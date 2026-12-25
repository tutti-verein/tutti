# SPDX-License-Identifier: AGPL-3.0-or-later
"""What a club has to set up before it can confirm donations (#700).

Whoever issues a wrong donation receipt is liable for the lost tax (§ 10b Abs. 4 EStG), so this file
answers whether the club may issue one at all: ``problems`` names everything that is missing or too
old. A notice of the tax office only counts for a while (§ 63 Abs. 5 AO): five years for an
exemption or the annex of a corporate tax notice, three for the finding after § 60a AO.

A receipt needs a signature by hand unless the club told the tax office that it makes its receipts
by machine (R 10b.1 Abs. 4 EStR). Then the picture of the signature is printed (``machine_ready``),
but only for money: a thing or a waived expense always needs the signature by hand.

Nothing here commits.
"""

import io
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any, BinaryIO

from PIL import Image, UnidentifiedImageError
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.config import Settings
from tutti.date_limits import check_days
from tutti.file_cleanup import delete_after_commit, delete_after_rollback
from tutti.filestore import file_store
from tutti.i18n import _, format_day
from tutti.models import AccountingDonationSettings, AccountingSettings, NoticeKind
from tutti.modules.buchhaltung import audit
from tutti.modules.buchhaltung.errors import AccountingError, field_error
from tutti.modules.buchhaltung.setup import lock_books, settings_of
from tutti.storage import accounting_signature_key

# § 63 Abs. 5 AO: years after its date a notice is too old, counted to the day
VALID_YEARS = {NoticeKind.EXEMPTION: 5, NoticeKind.ASSESSMENT: 5, NoticeKind.STATUTES: 3}
# From this many days before the end on the page says that a new notice is due
WARN_DAYS = 180
# Longest texts; the names are those of ``AccountingDonationSettings``
TEXT_LIMITS = {
    "club_name": 200,
    "street": 200,
    "postal_code": 32,
    "city": 120,
    "notice_period": 40,
    "purposes": 400,
    "signer": 120,
}
# Largest picture of a signature as it is sent, and its longest edge as it is kept
MAX_SIGNATURE_BYTES = 2 * 1024 * 1024
SIGNATURE_EDGE = 1000
MAX_SIGNATURE_PIXELS = 25_000_000


@dataclass(frozen=True)
class DonationSetup:
    """The settings for donation receipts together with those of the books.

    :param donations: What only the receipts need.
    :param books: Tax number, tax office and whether the club is nonprofit.
    """

    donations: AccountingDonationSettings
    books: AccountingSettings


def read_setup(db: Session, account_id: uuid.UUID) -> DonationSetup:
    """Reads the settings and creates them empty if needed.

    :param db: Database session.
    :param account_id: The account.
    :return: The settings, flushed.
    """
    row = db.get(AccountingDonationSettings, account_id)
    if row is None:
        # Pages read the settings without the lock of the books, so two may be the first at once
        db.execute(
            insert(AccountingDonationSettings)
            .values(account_id=account_id)
            .on_conflict_do_nothing()
        )
        row = db.get_one(AccountingDonationSettings, account_id)
    return DonationSetup(row, settings_of(db, account_id))


def valid_until(row: AccountingDonationSettings) -> date | None:
    """Computes the last day receipts can be issued with the notice.

    :param row: The settings.
    :return: The day, ``None`` without a notice.
    """
    if row.notice_kind is None or row.notice_date is None:
        return None
    day, years = row.notice_date, VALID_YEARS[row.notice_kind]
    try:
        return day.replace(year=day.year + years)
    except ValueError:  # 29 February
        return day.replace(year=day.year + years, day=28)


def machine_ready(row: AccountingDonationSettings) -> bool:
    """Tells whether receipts for money are valid without a signature by hand.

    :param row: The settings.
    :return: Whether the tax office was told and there is a signature to print.
    """
    return bool(row.machine_reported_on and row.signer and row.signature_key)


def problems(setup: DonationSetup, day: date | None = None) -> list[str]:
    """Lists why the club cannot issue a donation receipt.

    :param setup: The settings.
    :param day: Day of issue, today without one.
    :return: Sentences for the user, empty when it can.
    """
    row, books = setup.donations, setup.books
    found = []
    if not books.nonprofit:
        found.append(_("Der Verein ist in der Einrichtung nicht als gemeinnützig eingetragen."))
    if not (row.club_name and row.street and row.postal_code and row.city):
        found.append(_("Name oder Anschrift des Vereins fehlen."))
    if not (books.tax_number and books.tax_office):
        found.append(_("Steuernummer oder Finanzamt fehlen."))
    if not row.purposes:
        found.append(_("Die begünstigten Zwecke fehlen."))
    end = valid_until(row)
    if end is None:
        found.append(_("Art oder Datum des Bescheids vom Finanzamt fehlen."))
    elif end < (day or today()):
        found.append(
            _(
                "Der Bescheid vom Finanzamt ist seit dem %(day)s zu alt. Mit ihm darf der Verein "
                "keine Zuwendungsbestätigung mehr ausstellen."
            )
            % {"day": format_day(end)}
        )
    if row.notice_kind not in (None, NoticeKind.STATUTES) and not row.notice_period:
        found.append(_("Der letzte Veranlagungszeitraum des Bescheids fehlt."))
    return found


def expires_soon(row: AccountingDonationSettings) -> bool:
    """Tells whether the club should ask for a new notice.

    :param row: The settings.
    :return: Whether the notice ends within ``WARN_DAYS``.
    """
    end = valid_until(row)
    return end is not None and 0 <= (end - today()).days <= WARN_DAYS


def update(
    db: Session, account_id: uuid.UUID, changes: Mapping[str, Any]
) -> AccountingDonationSettings:
    """Changes the settings; the audit log keeps what was there before.

    :param db: Database session.
    :param account_id: The account.
    :param changes: New values by column name; what is left out stays.
    :return: The settings, flushed.
    :raises AccountingError: For a text that is too long or a day in the future.
    """
    lock_books(db, account_id)
    row, values = read_setup(db, account_id).donations, dict(changes)
    for name, limit in TEXT_LIMITS.items():
        if name in values:
            values[name] = " ".join(values[name].split())
            if len(values[name]) > limit:
                raise AccountingError(
                    _("Der Text darf höchstens %(max)s Zeichen lang sein.") % {"max": limit},
                    field=name,
                )
    for name in ("notice_date", "machine_reported_on"):
        if values.get(name) is not None and values[name] > today():
            raise AccountingError(_("Das Datum liegt in der Zukunft."), field=name)
        check_days(field_error, row, **{name: values.get(name)})
    changed = {
        name: [getattr(row, name), value]
        for name, value in values.items()
        if getattr(row, name) != value
    }
    for name, value in values.items():
        setattr(row, name, value)
    db.flush()
    if changed:
        audit.log(
            db,
            account_id,
            "donation_setup_changed",
            audit.BOOKS_KIND,
            None,
            "",
            {"changes": changed},
        )
    return row


# ---- signature -----------------------------------------------------------------------------


def signature_png(upload: BinaryIO) -> bytes:
    """Reads a picture of a signature and makes a small PNG of it.

    :param upload: Readable stream of the upload.
    :return: The PNG.
    :raises AccountingError: When it is too large or no PNG or JPEG.
    """
    content = upload.read(MAX_SIGNATURE_BYTES + 1)
    refused = AccountingError(
        _("Bitte wähle ein Bild der Unterschrift als PNG oder JPEG, höchstens 2 MB groß."),
        field="signature",
    )
    if not content or len(content) > MAX_SIGNATURE_BYTES:
        raise refused
    try:
        with Image.open(io.BytesIO(content), formats=("PNG", "JPEG")) as opened:
            if opened.width * opened.height > MAX_SIGNATURE_PIXELS:
                raise refused
            opened.thumbnail((SIGNATURE_EDGE, SIGNATURE_EDGE))
            image = opened.convert("RGBA")
    except (OSError, SyntaxError, UnidentifiedImageError, Image.DecompressionBombError) as error:
        raise refused from error
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def store_signature(
    db: Session, settings: Settings, account_id: uuid.UUID, upload: BinaryIO
) -> AccountingDonationSettings:
    """Stores the picture of the signature; the former one goes with the commit.

    A few kilobytes per club, so it does not count in the storage. Receipts keep the one they were
    issued with, it is part of the PDF.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param account_id: The account.
    :param upload: Readable stream of the upload.
    :return: The settings, flushed.
    :raises AccountingError: When it is no usable picture.
    """
    content = signature_png(upload)
    lock_books(db, account_id)
    row, store = read_setup(db, account_id).donations, file_store(settings)
    key = accounting_signature_key(account_id, f"{uuid.uuid4()}.png")
    delete_after_rollback(db, store, [key])
    store.write_bytes(key, content)
    if row.signature_key:
        delete_after_commit(db, store, [row.signature_key])
    row.signature_key = key
    db.flush()
    audit.log(db, account_id, "donation_signature_stored", audit.BOOKS_KIND, None, "", {})
    return row


def remove_signature(db: Session, settings: Settings, account_id: uuid.UUID) -> None:
    """Deletes the picture of the signature; from then on receipts are signed by hand.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param account_id: The account.
    """
    lock_books(db, account_id)
    row = read_setup(db, account_id).donations
    if row.signature_key is None:
        return
    delete_after_commit(db, file_store(settings), [row.signature_key])
    row.signature_key = None
    db.flush()
    audit.log(db, account_id, "donation_signature_removed", audit.BOOKS_KIND, None, "", {})
