# SPDX-License-Identifier: AGPL-3.0-or-later
"""What a statement of the bank looks like after reading, whatever file it came from (#696).

``bank_camt.py`` reads CAMT.053 (XML or a ZIP with it), ``bank_csv.py`` tables. Both return a
``Statement``; only ``bank_imports.py`` knows the database. Nothing here is logged: the file holds
names and bank data of people who never use Tutti.
"""

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from functools import cached_property

from tutti.clock import today
from tutti.i18n import _
from tutti.models import BankFileFormat
from tutti.modules.buchhaltung.errors import AccountingError
from tutti.modules.buchhaltung.setup import MAX_AMOUNT

# Largest file and most transactions in it; a club has far fewer in a year
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_TRANSACTIONS = 5000
CENT = Decimal("0.01")
# Days outside of this are a mistake of the file; the last one counts from today
FIRST_DAY = date(1990, 1, 1)
DAYS_AHEAD = timedelta(days=366)
CURRENCY = "EUR"
# Longest texts, as the columns hold them
COUNTERPARTY_LENGTH = 200
PURPOSE_LENGTH = 1000
BOOKING_TEXT_LENGTH = 100
REFERENCE_LENGTH = 100
PAYMENT_REFERENCE_LENGTH = 35
_SPACE = re.compile(r"\s+")
# An IBAN, also in groups of four, wherever it stands in a text
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]){11,30}\b", re.IGNORECASE)
_NO_WORD = re.compile(r"[^0-9a-z]+")
# Some exports of the same bank have no umlauts
_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue"})


@dataclass(frozen=True)
class BankTransaction:
    """A transaction as the file has it.

    :param booked_on: Day the bank booked it.
    :param amount: Euros, negative for money out.
    :param value_date: Day it counts for the interest.
    :param counterparty: Who paid or got the money.
    :param iban: IBAN of the other side without spaces.
    :param purpose: Purpose.
    :param booking_text: What the bank calls the kind of transaction.
    :param reference: Unique reference of the bank.
    :param payment_reference: Reference whoever ordered the payment gave it, for our own files the
        one of the file (``sepa.py``).
    :param fee: What the provider kept back, part of the amount.
    """

    booked_on: date
    amount: Decimal
    value_date: date | None = None
    counterparty: str = ""
    iban: str = ""
    purpose: str = ""
    booking_text: str = ""
    reference: str = ""
    payment_reference: str = ""
    fee: Decimal | None = None

    @cached_property
    def fingerprint(self) -> str:
        """Computes what recognises it in another file, once for all comparisons.

        :return: See the function of the same name.
        """
        return fingerprint(self.booked_on, self.amount, self.purpose)


@dataclass(frozen=True)
class Statement:
    """The content of a file.

    :param file_format: Format of the file.
    :param starts_on: First day.
    :param ends_on: Last day; the closing balance is the one of its evening.
    :param transactions: Booked transactions in the order of the file.
    :param opening: Balance before the first one, ``None`` when the file does not say.
    :param closing: Balance after the last one, ``None`` when the file does not say.
    :param ignored: Rows left out: reserved ones and other currencies.
    """

    file_format: BankFileFormat
    starts_on: date
    ends_on: date
    transactions: Sequence[BankTransaction]
    opening: Decimal | None = None
    closing: Decimal | None = None
    ignored: int = 0


def file_error(message: str) -> AccountingError:
    """Builds the refusal of a file.

    :param message: What is wrong with it.
    :return: The error, status 422, at the field of the file.
    """
    return AccountingError(message, field="file")


def clean_text(text: str | None, limit: int) -> str:
    """Joins the blanks of a text of the bank and cuts it to its column.

    :param text: The text.
    :param limit: Longest value.
    :return: The text, empty for none. Control characters are gone, the database refuses NUL.
    """
    plain = "".join(char if char.isprintable() else " " for char in text or "")
    return _SPACE.sub(" ", plain).strip()[:limit].strip()


def quoted(text: str) -> str:
    """Shortens a cell for an error message, without an IBAN that stands in it.

    :param text: The cell.
    :return: At most 40 characters.
    """
    return _IBAN.sub("…", clean_text(text, PURPOSE_LENGTH))[:40]


def plausible_day(day: date) -> date | None:
    """Drops a day no statement can have; days are added to it later, which has its limits.

    :param day: The day.
    :return: The day, ``None`` when it lies before 1990 or more than a year ahead.
    """
    return day if FIRST_DAY <= day <= today() + DAYS_AHEAD else None


def check_amount(value: Decimal) -> Decimal:
    """Checks an amount of a file.

    :param value: The amount.
    :return: The amount with two decimals.
    :raises AccountingError: When it is too large or has fractions of a cent.
    """
    try:
        # The exponent first: one of a million overflows or fills the memory in any calculation
        small = value.is_finite() and abs(value.adjusted()) < 20
        if small and abs(value) <= MAX_AMOUNT and value == value.quantize(CENT):
            return value.quantize(CENT)
    except InvalidOperation:
        pass
    raise file_error(_("Ein Betrag in der Datei ist ungültig oder zu groß."))


def comparable(text: str) -> str:
    """Reduces a text to what two exports of the same bank have in common.

    :param text: Text of a transaction.
    :return: Small letters without umlauts and digits: banks break the purpose at different
        places.
    """
    return _NO_WORD.sub("", text.casefold().translate(_UMLAUTS))


def fingerprint(booked_on: date, amount: Decimal, purpose: str) -> str:
    """Computes what recognises a transaction in another file.

    :param booked_on: Day.
    :param amount: Amount with its sign.
    :param purpose: Purpose.
    :return: SHA-256 as hex.
    """
    text = f"{booked_on.isoformat()}|{amount:.2f}|{comparable(purpose)}"
    return hashlib.sha256(text.encode()).hexdigest()
