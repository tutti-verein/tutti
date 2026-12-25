# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reads CAMT.053, the statement format of the banks (ISO 20022, #696).

Versions 02 to 08 are read, as one XML file or as the ZIP with one XML per day most banks offer.
From version 08 on a status and a party are one level deeper than before, everything used here is
found in both ways. Only booked entries of the account count.

**One transaction per entry** (``Ntry``), also when the bank booked a whole collection at once:
that is what the paper statement and the CSV export of the same bank show, and what changes the
balance. The parts of a collection are listed in the purpose; assigning the transaction to several
entries splits it.

The file comes from outside: ``defusedxml`` refuses entities and document types, a ZIP is only read
up to fixed limits.
"""

import io
import re
import zipfile
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from xml.etree.ElementTree import Element, ParseError  # noqa: S405 - types only, see above

from defusedxml import ElementTree as SafeET
from defusedxml.common import DefusedXmlException

from tutti.i18n import _
from tutti.iban import normalize_iban
from tutti.models import BankFileFormat
from tutti.modules.buchhaltung.bank_files import (
    BOOKING_TEXT_LENGTH,
    COUNTERPARTY_LENGTH,
    CURRENCY,
    MAX_FILE_BYTES,
    MAX_TRANSACTIONS,
    PAYMENT_REFERENCE_LENGTH,
    PURPOSE_LENGTH,
    REFERENCE_LENGTH,
    BankTransaction,
    Statement,
    check_amount,
    clean_text,
    file_error,
    plausible_day,
)
from tutti.modules.buchhaltung.errors import AccountingError
from tutti.purchase import format_cost
from tutti.sepa_xml import REFERENCE_PREFIX

NAMESPACE = re.compile(r"^\{urn:iso:std:iso:20022:tech:xsd:(camt\.\d{3})\.001\.(\d{2})\}Document$")
VERSIONS = range(2, 9)
# A year of daily statements, unpacked
MAX_FILES = 800
MAX_UNPACKED_BYTES = 60 * 1024 * 1024
# Most tags of one XML file; 5000 transactions have about half as many, and every one costs memory
MAX_TAGS = 1_000_000
OPENING_CODES = ("OPBD", "PRCD")
CLOSING_CODE = "CLBD"
# What banks write when there is no reference
NO_REFERENCE = {"NONREF", "NOTPROVIDED", ""}
# Length of a line of the purpose; the next one goes on in the middle of a word
FULL_LINE = 140


@dataclass(frozen=True)
class _Part:
    """One statement of the file.

    :param key: What tells it from the same statement in another file of the ZIP.
    :param iban: IBAN of the account.
    :param statement: Its content.
    """

    key: tuple[str, ...]
    iban: str
    statement: Statement


# ---- XML -----------------------------------------------------------------------------------


def _plain(root: Element) -> None:
    """Takes the namespace off every tag, so all versions are read alike.

    :param root: Root element, changed in place.
    """
    for element in root.iter():
        if isinstance(element.tag, str):
            element.tag = element.tag.rpartition("}")[2]


def _value(element: Element | None, *paths: str) -> str:
    """Reads the first path that has a text.

    :param element: Where to start.
    :param paths: Paths by preference.
    :return: The text without blanks around it, empty for none.
    """
    if element is None:
        return ""
    for path in paths:
        if text := (element.findtext(path) or "").strip():
            return text
    return ""


def _day(element: Element | None) -> date | None:
    """Reads a date that is given as a day or as a time.

    :param element: Element with ``Dt`` or ``DtTm``.
    :return: The day, ``None`` for none, a wrong or an impossible one.
    """
    text = _value(element, "Dt", "DtTm")[:10]
    try:
        return plausible_day(date.fromisoformat(text)) if text else None
    except ValueError:
        return None


def _amount(element: Element) -> tuple[Decimal, str]:
    """Reads an amount with its sign.

    :param element: Element with ``Amt`` and ``CdtDbtInd``.
    :return: Amount, negative for a debit, and its currency.
    :raises AccountingError: When it is no amount.
    """
    amount = element.find("Amt")
    try:
        value = Decimal((amount.text or "").strip()) if amount is not None else None
    except InvalidOperation:
        value = None
    if value is None:
        raise file_error(_("Die Datei ist kein vollständiger Kontoauszug."))
    # The indicator names the direction of this very entry, also when it takes another one back
    value = check_amount(value)
    signed = -value if _value(element, "CdtDbtInd") == "DBIT" else value
    return signed, amount.get("Ccy", CURRENCY)


def _root(content: bytes) -> Element:
    """Parses a file and checks that it is a statement.

    :param content: The XML.
    :return: The document without namespaces.
    :raises AccountingError: When it is broken, too large or something else.
    """
    if len(content) > MAX_FILE_BYTES or content.count(b"<") > MAX_TAGS:
        raise file_error(_("Die XML-Datei ist zu groß. Bitte teile den Zeitraum auf."))
    try:
        root = SafeET.fromstring(content, forbid_dtd=True)
    except (ParseError, DefusedXmlException, ValueError, LookupError) as error:
        raise file_error(_("Die XML-Datei lässt sich nicht lesen.")) from error
    found = NAMESPACE.match(root.tag)
    if found is None or found[1] != "camt.053" or int(found[2]) not in VERSIONS:
        name = f"{found[1]}.001.{found[2]}" if found else root.tag.rpartition("}")[2][:40]
        raise file_error(
            _(
                "Diese XML-Datei ist kein Kontoauszug im Format CAMT.053 (Version 02 bis 08), "
                "sondern %(name)s."
            )
            % {"name": name}
        )
    _plain(root)
    return root


# ---- entries -------------------------------------------------------------------------------


def _other_side(detail: Element, incoming: bool, own_iban: str) -> tuple[str, str]:
    """Finds who is on the other side.

    :param detail: Details of the transaction (``TxDtls``).
    :param incoming: Whether the money came in.
    :param own_iban: IBAN of the account.
    :return: Name and IBAN, empty for what the bank does not say.
    """
    parties = detail.find("RltdPties")
    if parties is None:
        return "", ""
    # A payment that came back names the parties of the first try, so the own account decides
    for role in ("Dbtr", "Cdtr") if incoming else ("Cdtr", "Dbtr"):
        name = _value(parties, f"{role}/Pty/Nm", f"{role}/Nm")
        iban = normalize_iban(_value(parties, f"{role}Acct/Id/IBAN"))
        if (name or iban) and not (iban and iban == own_iban):
            return name, iban
    return "", ""


def _purpose(detail: Element) -> str:
    """Joins the lines of the purpose.

    :param detail: Details of the transaction.
    :return: The purpose; the reference of the invoice when there is no text.
    """
    text = ""
    for line in detail.findall("RmtInf/Ustrd"):
        content = line.text or ""
        text += content if len(content) >= FULL_LINE else f"{content} "
    return text.strip() or _value(
        detail, "RmtInf/Strd/CdtrRefInf/Ref", "RmtInf/Strd/RfrdDocInf/Nb", "RmtInf/Strd/AddtlRmtInf"
    )


def _collection(details: list[Element], incoming: bool, own_iban: str) -> str:
    """Lists the parts of a collection for the purpose.

    :param details: Their details.
    :param incoming: Whether the money came in.
    :param own_iban: IBAN of the account.
    :return: Name, amount and purpose of each, as many as fit.
    """
    parts: list[str] = []
    for detail in details:
        if sum(map(len, parts)) > PURPOSE_LENGTH:
            break
        amount = _value(detail, "Amt", "AmtDtls/TxAmt/Amt")
        try:
            amount = format_cost(check_amount(Decimal(amount))) if amount else ""
        except (InvalidOperation, AccountingError):
            amount = ""
        words = (_other_side(detail, incoming, own_iban)[0], amount, _purpose(detail))
        parts.append(" ".join(word for word in words if word))
    return "; ".join(part for part in parts if part)


def _payment_reference(entry: Element, details: list[Element]) -> str:
    """Finds the reference of the order behind a transaction.

    :param entry: Element ``Ntry``.
    :param details: Its details.
    :return: The one of a file Tutti made, wherever the bank puts it, else the first one it names;
        empty without one.
    """
    found = [_value(entry, f"NtryDtls/Btch/{name}") for name in ("PmtInfId", "MsgId")]
    for detail in details[:1]:
        found += [_value(detail, f"Refs/{name}") for name in ("PmtInfId", "MsgId")]
        if len(details) == 1:
            # Of several it names only this one, not the whole debit
            found.append(_value(detail, "Refs/EndToEndId"))
    found = [each for each in found if each not in NO_REFERENCE]
    own = [each for each in found if each.startswith(REFERENCE_PREFIX)]
    return (own or found or [""])[0]


def _transaction(entry: Element, own_iban: str) -> BankTransaction | None:
    """Reads an entry of the statement.

    :param entry: Element ``Ntry``.
    :param own_iban: IBAN of the account.
    :return: The transaction, ``None`` for one that is not booked or not in euros.
    :raises AccountingError: When amount or day are missing.
    """
    if _value(entry, "Sts/Cd", "Sts") not in ("BOOK", ""):
        return None
    amount, currency = _amount(entry)
    if currency != CURRENCY or not amount:
        return None
    value_date = _day(entry.find("ValDt"))
    booked_on = _day(entry.find("BookgDt")) or value_date
    if booked_on is None:
        raise file_error(_("Die Datei ist kein vollständiger Kontoauszug."))
    details = entry.findall("NtryDtls/TxDtls")
    name = iban = purpose = ""
    if len(details) == 1:
        name, iban = _other_side(details[0], amount > 0, own_iban)
        purpose = _purpose(details[0]) or _value(details[0], "AddtlTxInf")
    elif details:
        purpose = _collection(details, amount > 0, own_iban)
    reference = _value(entry, "AcctSvcrRef")
    if reference in NO_REFERENCE and len(details) == 1:
        reference = _value(details[0], "Refs/AcctSvcrRef")
    return BankTransaction(
        booked_on=booked_on,
        amount=amount,
        value_date=value_date,
        counterparty=clean_text(name, COUNTERPARTY_LENGTH),
        iban=iban,
        purpose=clean_text(purpose, PURPOSE_LENGTH),
        booking_text=clean_text(_value(entry, "AddtlNtryInf"), BOOKING_TEXT_LENGTH),
        reference="" if reference in NO_REFERENCE else clean_text(reference, REFERENCE_LENGTH),
        payment_reference=clean_text(_payment_reference(entry, details), PAYMENT_REFERENCE_LENGTH),
    )


# ---- statements ----------------------------------------------------------------------------


def _balance(statement: Element, codes: tuple[str, ...]) -> tuple[Decimal | None, date | None]:
    """Reads a balance of a statement.

    :param statement: Element ``Stmt``.
    :param codes: Codes of the balance by preference.
    :return: Amount and day, both ``None`` when it is missing, e.g. on the middle of several pages.
    """
    for code in codes:
        for balance in statement.findall("Bal"):
            if _value(balance, "Tp/CdOrPrtry/Cd") == code:
                return _amount(balance)[0], _day(balance.find("Dt"))
    return None, None


def _parts(root: Element) -> Iterator[_Part]:
    """Reads the statements of a document.

    :param root: The document.
    :return: Its statements.
    :raises AccountingError: For an account in another currency.
    """
    for element in root.iter("Stmt"):
        if _value(element, "Acct/Ccy") not in ("", CURRENCY):
            raise file_error(_("Tutti liest nur Kontoauszüge in Euro."))
        iban = normalize_iban(_value(element, "Acct/Id/IBAN"))
        rows = [_transaction(entry, iban) for entry in element.findall("Ntry")]
        booked = [row for row in rows if row is not None]
        opening, opened = _balance(element, OPENING_CODES)
        closing, closed = _balance(element, (CLOSING_CODE,))
        days = [row.booked_on for row in booked]
        first = [_period(element, "FrDtTm"), *days, opened if closing is None else closed]
        last = [closed, *days, opened if closed is None else None]
        starts, ends = [day for day in first if day], [day for day in last if day]
        if not starts or not ends:
            continue
        key = (
            iban,
            _value(element, "Id"),
            _value(element, "ElctrncSeqNb"),
            _value(element, "StmtPgntn/PgNb", "RptPgntn/PgNb"),
            min(starts).isoformat(),
        )
        yield _Part(
            key,
            iban,
            Statement(
                file_format=BankFileFormat.CAMT,
                starts_on=min(starts),
                ends_on=max(ends),
                transactions=booked,
                opening=opening,
                closing=closing,
                ignored=len(rows) - len(booked),
            ),
        )


def _period(element: Element, name: str) -> date | None:
    """Reads an end of the period a statement covers.

    :param element: Element ``Stmt``.
    :param name: Tag of the end.
    :return: The day, ``None`` when it is not given.
    """
    try:
        return plausible_day(date.fromisoformat(_value(element, f"FrToDt/{name}")[:10]))
    except ValueError:
        return None


def _unpack(content: bytes) -> list[bytes]:
    """Reads the XML files of a ZIP by name, that is usually by day.

    :param content: The ZIP.
    :return: The files.
    :raises AccountingError: When it is broken, too large or holds no XML.
    """
    files, left = [], MAX_UNPACKED_BYTES
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            names = sorted(
                (info for info in archive.infolist() if info.filename.lower().endswith(".xml")),
                key=lambda info: info.filename,
            )
            if len(names) > MAX_FILES:
                raise file_error(_("Die ZIP-Datei enthält zu viele Dateien."))
            for info in names:
                # The size in the directory of a ZIP is only a claim, so the reading itself stops
                with archive.open(info) as stream:
                    data = stream.read(left + 1)
                left -= len(data)
                if left < 0:
                    raise file_error(_("Die ZIP-Datei ist entpackt zu groß."))
                files.append(data)
    except (
        zipfile.BadZipFile,
        zlib.error,
        RuntimeError,
        NotImplementedError,
        OSError,
        EOFError,
    ) as error:
        raise file_error(_("Die ZIP-Datei lässt sich nicht lesen.")) from error
    if not files:
        raise file_error(_("In der ZIP-Datei ist kein Kontoauszug im Format CAMT.053 (XML)."))
    return files


def read_camt(content: bytes, own_iban: str = "") -> Statement:
    """Reads the statements of one account from an XML file or a ZIP.

    :param content: The file.
    :param own_iban: IBAN of the money account, empty when it is not known.
    :return: All statements of the account as one.
    :raises AccountingError: When the file cannot be read, belongs to another account or holds
        several without the IBAN telling which one is meant.
    """
    files = _unpack(content) if content.startswith(b"PK") else [content]
    parts: dict[tuple[str, ...], _Part] = {}
    for data in files:
        for part in _parts(_root(data)):
            # The same statement may be in the ZIP twice; its transactions would count twice
            parts.setdefault(part.key, part)
    ibans = {part.iban for part in parts.values() if part.iban}
    if own_iban and ibans and own_iban not in ibans:
        raise file_error(
            _("Dieser Auszug gehört zu einem anderen Konto als das gewählte Geldkonto.")
        )
    if not own_iban and len(ibans) > 1:
        raise file_error(
            _(
                "Die Datei enthält mehrere Konten. Trage beim Geldkonto die IBAN ein, damit "
                "Tutti das richtige findet."
            )
        )
    mine = [
        part.statement
        for part in parts.values()
        if not own_iban or not part.iban or part.iban == own_iban
    ]
    if not mine:
        raise file_error(_("In der Datei ist kein Kontoauszug."))
    # Stable, so pages and statements of the same day keep the order of the file
    mine.sort(key=lambda row: (row.starts_on, row.ends_on))
    transactions = [row for statement in mine for row in statement.transactions]
    if len(transactions) > MAX_TRANSACTIONS:
        raise file_error(
            _("Die Datei hat mehr als %(max)s Umsätze. Bitte teile sie auf.")
            % {"max": MAX_TRANSACTIONS}
        )
    last_day = max(row.ends_on for row in mine)
    first_day = min(row.starts_on for row in mine)
    return Statement(
        file_format=BankFileFormat.CAMT,
        starts_on=first_day,
        ends_on=last_day,
        transactions=transactions,
        opening=next((r.opening for r in mine if r.opening is not None), None),
        # Only a balance of the last day can be compared with the books of that day
        closing=next(
            (r.closing for r in reversed(mine) if r.closing is not None and r.ends_on == last_day),
            None,
        ),
        ignored=sum(row.ignored for row in mine),
    )
