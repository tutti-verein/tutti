# SPDX-License-Identifier: AGPL-3.0-or-later
"""Purchase data of an object: date, shop, invoice number, cost and receipt.

Shared by the score sets (#228) and later the inventory items (#201), so both modules read, check
and store the same way. A module keeps the fields as columns of its own table (``purchase_date``,
``purchase_shop``, ``invoice_number``, ``purchase_cost``, ``receipt_*``) and stores the receipt
in the file store below a key of the object; the partial template ``_purchase.html`` shows the
fields in forms and on detail pages.
"""

import re
import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import BinaryIO, Protocol

from tutti.amounts import plain_amount
from tutti.clock import today
from tutti.config import Settings
from tutti.date_limits import check_days
from tutti.filestore import file_store, staging_path
from tutti.i18n import _
from tutti.value_lists import ShopCheck, ValueListError

CHUNK_BYTES = 1024 * 1024

# Largest receipt; a scanned invoice is far smaller
MAX_RECEIPT_BYTES = 10 * 1024 * 1024

# Highest cost the column holds, Numeric(10, 2)
MAX_COST = Decimal("99999999.99")

# Longest shop name and invoice number
MAX_TEXT_LENGTH = 200

# Accepted receipts by their first bytes: media type and file suffix
RECEIPT_TYPES: tuple[tuple[bytes, str, str], ...] = (
    (b"%PDF-", "application/pdf", ".pdf"),
    (b"\xff\xd8\xff", "image/jpeg", ".jpg"),
    (b"\x89PNG\r\n\x1a\n", "image/png", ".png"),
)

# The fields of ``PurchaseValues``; the API has them inside of ``purchase``, see ``at_purchase``
PURCHASE_FIELDS = ("purchase_date", "purchase_shop", "invoice_number", "purchase_cost")

# Name of the upload in the API routes that take a receipt
RECEIPT_FIELD = "file"

UNSAFE_FILENAME_CHARACTERS = re.compile(r"[^\w\- .]+")


class PurchaseError(ValueError):
    """Purchase data or a receipt that cannot be taken, with a German message.

    :param message: German message.
    :param field: Name of the field the message belongs to: one of ``PURCHASE_FIELDS``, or
        ``RECEIPT_FIELD`` for the upload.
    """

    def __init__(self, message: str, field: str) -> None:
        super().__init__(message)
        self.field = field


class HasPurchase(Protocol):
    """An object with the purchase columns."""

    purchase_date: date | None
    purchase_shop: str | None
    invoice_number: str | None
    purchase_cost: Decimal | None
    receipt_stored_name: str | None
    receipt_filename: str | None
    receipt_content_type: str | None
    receipt_size_bytes: int | None


@dataclass(frozen=True)
class PurchaseValues:
    """Checked purchase data.

    :param purchase_date: Day of purchase.
    :param purchase_shop: Shop or dealer.
    :param invoice_number: Number of the invoice.
    :param purchase_cost: Cost in euros with cents.
    """

    purchase_date: date | None = None
    purchase_shop: str | None = None
    invoice_number: str | None = None
    purchase_cost: Decimal | None = None


@dataclass(frozen=True)
class StoredReceipt:
    """A receipt that was checked and stored.

    :param stored_name: Generated name in the file store.
    :param filename: Name of the upload, cleaned, for the download.
    :param content_type: Media type found in the content.
    :param size_bytes: Size of the file.
    """

    stored_name: str
    filename: str
    content_type: str
    size_bytes: int


def parse_cost(text: str) -> Decimal | None:
    """Reads an amount in euros as typed in German or English notation.

    :param text: ``12,50``, ``1.234,50``, ``1.000``, ``12.50 €`` or empty.
    :return: The amount with two decimals, ``None`` when empty.
    :raises PurchaseError: When it is no amount, negative or too large.
    """
    value = plain_amount(text)
    if not value:
        return None
    try:
        amount = Decimal(value)
    except InvalidOperation as error:
        raise PurchaseError(
            _("Die Kosten bitte als Betrag angeben, zum Beispiel 49,90."), "purchase_cost"
        ) from error
    return check_cost(amount)


def check_cost(amount: Decimal) -> Decimal:
    """Checks a cost and rounds it to cents.

    :param amount: The amount as a number, from :func:`parse_cost` or the API.
    :return: The amount with two decimals.
    :raises PurchaseError: When it is no finite number, negative or too large.
    """
    try:
        amount = amount.quantize(Decimal("0.01"))
    except InvalidOperation as error:
        raise PurchaseError(
            _("Die Kosten bitte als Betrag angeben, zum Beispiel 49,90."), "purchase_cost"
        ) from error
    if not amount.is_finite() or amount < 0:
        raise PurchaseError(_("Die Kosten können nicht negativ sein."), "purchase_cost")
    if amount > MAX_COST:
        raise PurchaseError(_("Die Kosten sind zu hoch."), "purchase_cost")
    return amount


def format_cost(amount: Decimal | None) -> str:
    """Writes an amount the German way, for forms and pages.

    :param amount: The amount.
    :return: ``1234,50`` without thousands separator, empty for ``None``.
    """
    if amount is None:
        return ""
    return f"{amount:.2f}".replace(".", ",")


def _text(value: str | None, field: str, label: str) -> str | None:
    """Trims a text field and checks its length.

    :param value: Raw text.
    :param field: Name of the field.
    :param label: German name of the field for the message.
    :return: The trimmed text, ``None`` when empty.
    :raises PurchaseError: When it is too long.
    """
    text = (value or "").strip()
    if len(text) > MAX_TEXT_LENGTH:
        raise PurchaseError(
            _("{label} ist zu lang (höchstens {max} Zeichen).").format(
                label=label, max=MAX_TEXT_LENGTH
            ),
            field,
        )
    return text or None


GERMAN_DATE = re.compile(r"^(\d{1,2})\.(\d{1,2})\.(\d{4})$")


def parse_day(text: str | None) -> date | None:
    """Reads a purchase date as ``YYYY-MM-DD`` (forms, API) or ``DD.MM.YYYY`` (tables).

    :param text: The date as text, may be empty.
    :return: The date, ``None`` when empty.
    :raises PurchaseError: When it is no date.
    """
    value = (text or "").strip()
    if not value:
        return None
    try:
        match = GERMAN_DATE.match(value)
        if match:
            day, month, year = (int(part) for part in match.groups())
            return date(year, month, day)
        return date.fromisoformat(value)
    except ValueError as error:
        raise PurchaseError(_("Bitte ein gültiges Kaufdatum angeben."), "purchase_date") from error


def parse_purchase(
    purchase_date: str | date | None,
    purchase_shop: str | None,
    invoice_number: str | None,
    purchase_cost: str | Decimal | None,
    shops: ShopCheck | None = None,
) -> PurchaseValues:
    """Checks purchase data from a form or the API.

    :param purchase_date: ``YYYY-MM-DD``, ``DD.MM.YYYY``, a date or empty.
    :param purchase_shop: Shop or dealer.
    :param invoice_number: Number of the invoice.
    :param purchase_cost: Amount as text or decimal.
    :param shops: Check of the shop against the shop list of the group (``shop_checker``, #490);
        without it the shop is only trimmed (the inventory service checks it itself).
    :return: The checked values; the shop spelled as the list spells it.
    :raises PurchaseError: For a wrong date or amount, a date in the future, too long texts or a
        shop outside the list.
    """
    day = purchase_date if isinstance(purchase_date, date) else parse_day(purchase_date)
    if day is not None and day > today():
        raise PurchaseError(_("Das Kaufdatum liegt in der Zukunft."), "purchase_date")
    if isinstance(purchase_cost, Decimal):
        cost = check_cost(purchase_cost)
    else:
        cost = parse_cost(purchase_cost or "")
    shop = _text(purchase_shop, "purchase_shop", _("Der Shop"))
    if shops is not None:
        try:
            shop = shops(shop)
        except ValueListError as error:
            raise PurchaseError(str(error), "purchase_shop") from error
    return PurchaseValues(
        purchase_date=day,
        purchase_shop=shop,
        invoice_number=_text(invoice_number, "invoice_number", _("Die Rechnungsnummer")),
        purchase_cost=cost,
    )


def check_purchase_day(target: HasPurchase, values: PurchaseValues) -> None:
    """Refuses a new day of purchase of a year that cannot be meant.

    Historic, as an instrument or sheet music may be older than the last century.

    :param target: Object with the purchase columns, still with its old values.
    :param values: Checked values.
    :raises PurchaseError: For such a day.
    """
    check_days(PurchaseError, target, historic=True, purchase_date=values.purchase_date)


def at_purchase[E: Exception](error: E) -> E:
    """Names the field of a refusal as the API does, where purchase data are an object of their own.

    The forms of the pages have the same fields side by side and need no other name.

    :param error: ``PurchaseError`` or the error of a module that passes one on.
    :return: The same error, ``purchase_date`` has become ``purchase.purchase_date``.
    """
    field = getattr(error, "field", None)
    if field in PURCHASE_FIELDS:
        error.field = f"purchase.{field}"  # type: ignore[attr-defined]
    return error


def apply_purchase(target: HasPurchase, values: PurchaseValues) -> None:
    """Copies checked purchase data onto an object.

    :param target: Object with the purchase columns.
    :param values: Checked values.
    :raises PurchaseError: For a new day of a year that cannot be meant.
    """
    check_purchase_day(target, values)
    target.purchase_date = values.purchase_date
    target.purchase_shop = values.purchase_shop
    target.invoice_number = values.invoice_number
    target.purchase_cost = values.purchase_cost


def is_shown(content_type: str) -> bool:
    """Tells whether the browser may show a file; anything else is only ever a download.

    :param content_type: Media type as stored.
    :return: Whether it is a PDF, JPEG or PNG.
    """
    return content_type in {shown for _magic, shown, _suffix in RECEIPT_TYPES}


def has_purchase(target: HasPurchase) -> bool:
    """Tells whether any purchase data or a receipt is filled in.

    :param target: Object with the purchase columns.
    :return: ``True`` when at least one field or the receipt is there.
    """
    return any(
        value is not None
        for value in (
            target.purchase_date,
            target.purchase_shop,
            target.invoice_number,
            target.purchase_cost,
            target.receipt_stored_name,
        )
    )


def receipt_type(head: bytes) -> tuple[str, str]:
    """Recognises a receipt by its first bytes.

    :param head: The first bytes of the file.
    :return: Media type and file suffix.
    :raises PurchaseError: When it is no PDF, JPEG or PNG.
    """
    for magic, content_type, suffix in RECEIPT_TYPES:
        if head.startswith(magic):
            return content_type, suffix
    raise PurchaseError(_("Als Beleg gehen nur PDF, JPEG und PNG."), RECEIPT_FIELD)


def clean_filename(name: str | None, suffix: str) -> str:
    """Builds a safe download name for a receipt.

    :param name: Name of the upload, may be empty.
    :param suffix: Suffix that fits the content.
    :return: Name ending in ``suffix``.
    """
    stem = (name or "beleg").rsplit(".", 1)[0]
    safe = UNSAFE_FILENAME_CHARACTERS.sub("-", stem).strip(" .-")[:100] or "beleg"
    return f"{safe}{suffix}"


def store_receipt(
    upload: BinaryIO, filename: str | None, settings: Settings, prefix: str
) -> StoredReceipt:
    """Streams a receipt to the staging directory and stores it only when the content fits.

    :param upload: Readable binary stream of the upload.
    :param filename: Name of the upload.
    :param settings: Settings naming the file store.
    :param prefix: Key prefix the receipt goes below.
    :return: What was stored; its key is ``<prefix>/<stored_name>``.
    :raises PurchaseError: When it is empty, too large or of a wrong type.
    """
    partial_path = staging_path(settings, ".receipt.partial")
    size_bytes = 0
    head = b""
    try:
        with partial_path.open("wb") as partial_file:
            while chunk := upload.read(CHUNK_BYTES):
                if len(head) < 16:
                    head += chunk[: 16 - len(head)]
                size_bytes += len(chunk)
                if size_bytes > MAX_RECEIPT_BYTES:
                    raise PurchaseError(
                        _("Der Beleg ist zu groß (höchstens 10 MB)."), RECEIPT_FIELD
                    )
                partial_file.write(chunk)
        if size_bytes == 0:
            raise PurchaseError(_("Der Beleg ist leer."), RECEIPT_FIELD)
        content_type, suffix = receipt_type(head)
        stored_name = f"{uuid.uuid4()}{suffix}"
        file_store(settings).save(f"{prefix}/{stored_name}", partial_path)
    finally:
        partial_path.unlink(missing_ok=True)
    return StoredReceipt(stored_name, clean_filename(filename, suffix), content_type, size_bytes)


def set_receipt(target: HasPurchase, receipt: StoredReceipt | None) -> None:
    """Puts a stored receipt on an object, or removes it from it.

    :param target: Object with the purchase columns.
    :param receipt: The receipt, ``None`` to remove it.
    """
    target.receipt_stored_name = receipt.stored_name if receipt else None
    target.receipt_filename = receipt.filename if receipt else None
    target.receipt_content_type = receipt.content_type if receipt else None
    target.receipt_size_bytes = receipt.size_bytes if receipt else None
