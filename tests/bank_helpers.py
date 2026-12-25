# SPDX-License-Identifier: AGPL-3.0-or-later
"""Invented statements of a bank for the tests of the import (#696).

Names, IBANs (examples of the standard) and amounts belong to nobody.
"""

import io
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from xml.sax.saxutils import escape

OWN_IBAN = "DE02120300000000202051"
MEMBER_IBAN = "DE89370400440532013000"
SHOP_IBAN = "DE75512108001245126199"
OTHER_IBAN = "AT611904300234573201"


@dataclass(frozen=True)
class Move:
    """A transaction of an invented statement.

    :param day: Day of the booking.
    :param amount: Amount with its sign.
    :param name: Other side.
    :param iban: Its IBAN.
    :param purpose: Purpose.
    :param reference: Reference of the bank.
    :param status: ``BOOK`` or ``PDNG``.
    """

    day: date
    amount: str
    name: str = "Erika Beispiel"
    iban: str = MEMBER_IBAN
    purpose: str = "Mitgliedsbeitrag"
    reference: str = ""
    status: str = "BOOK"


def _nested(tag: str, value: str, deep: bool) -> str:
    """Writes a value the way old or new versions do.

    :param tag: Element that got one level deeper with version 08.
    :param value: Content.
    :param deep: Whether it is the new way.
    :return: The XML.
    """
    return f"<{tag}>{value}</{tag}>" if deep else value


def _party(role: str, move: Move, deep: bool) -> str:
    """Writes one side of a transaction.

    :param role: ``Dbtr`` or ``Cdtr``.
    :param move: The transaction.
    :param deep: Whether the version is 08 or later.
    :return: The XML.
    """
    name = _nested("Pty", f"<Nm>{escape(move.name)}</Nm>", deep)
    account = f"<{role}Acct><Id><IBAN>{move.iban}</IBAN></Id></{role}Acct>" if move.iban else ""
    return f"<RltdPties><{role}>{name}</{role}>{account}</RltdPties>"


def details(move: Move, version: str = "08") -> str:
    """Writes the details of a transaction.

    :param move: The transaction.
    :param version: Version of the format.
    :return: Element ``TxDtls``.
    """
    role = "Dbtr" if Decimal(move.amount) > 0 else "Cdtr"
    amount = str(abs(Decimal(move.amount)))
    return (
        f'<TxDtls><Amt Ccy="EUR">{amount}</Amt>{_party(role, move, version >= "08")}'
        f"<RmtInf><Ustrd>{escape(move.purpose)}</Ustrd></RmtInf></TxDtls>"
    )


def entry(move: Move, version: str = "08", parts: str | None = None) -> str:
    """Writes an entry of a statement.

    :param move: The transaction.
    :param version: Version of the format.
    :param parts: Details, those of the transaction when left out.
    :return: Element ``Ntry``.
    """
    direction = "CRDT" if Decimal(move.amount) > 0 else "DBIT"
    status = _nested("Cd", move.status, version >= "08")
    reference = f"<AcctSvcrRef>{move.reference}</AcctSvcrRef>" if move.reference else ""
    return (
        f'<Ntry><Amt Ccy="EUR">{abs(Decimal(move.amount))}</Amt><CdtDbtInd>{direction}</CdtDbtInd>'
        f"<Sts>{status}</Sts><BookgDt><Dt>{move.day}</Dt></BookgDt>"
        f"<ValDt><Dt>{move.day}</Dt></ValDt>{reference}"
        f"<NtryDtls>{details(move, version) if parts is None else parts}</NtryDtls>"
        "<AddtlNtryInf>SEPA</AddtlNtryInf></Ntry>"
    )


def balance(code: str, amount: str, day: date) -> str:
    """Writes a balance.

    :param code: ``OPBD``, ``PRCD`` or ``CLBD``.
    :param amount: Amount with its sign.
    :param day: Its day.
    :return: Element ``Bal``.
    """
    direction = "DBIT" if Decimal(amount) < 0 else "CRDT"
    return (
        f"<Bal><Tp><CdOrPrtry><Cd>{code}</Cd></CdOrPrtry></Tp>"
        f'<Amt Ccy="EUR">{abs(Decimal(amount))}</Amt><CdtDbtInd>{direction}</CdtDbtInd>'
        f"<Dt><Dt>{day}</Dt></Dt></Bal>"
    )


def camt(
    moves: Sequence[Move],
    *,
    opening: str | None = "100.00",
    version: str = "08",
    iban: str = OWN_IBAN,
    number: str = "1",
    closes_on: date | None = None,
    entries: str | None = None,
) -> bytes:
    """Writes a CAMT.053 file with one statement.

    :param moves: Transactions, at least one.
    :param opening: Opening balance, ``None`` leaves both balances out.
    :param version: Version of the format.
    :param iban: IBAN of the account.
    :param number: Id of the statement.
    :param closes_on: Day of the closing balance, the last transaction when left out.
    :param entries: XML of the entries when they are special.
    :return: The file.
    """
    booked = [move for move in moves if move.status == "BOOK"]
    first, last = moves[0].day, closes_on or max(move.day for move in moves)
    balances = ""
    if opening is not None:
        closing = Decimal(opening) + sum(Decimal(move.amount) for move in booked)
        balances = balance("OPBD", opening, first) + balance("CLBD", str(closing), last)
    body = "".join(entry(move, version) for move in moves) if entries is None else entries
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.{version}"><BkToCstmrStmt>'
        f"<Stmt><Id>{number}</Id><Acct><Id><IBAN>{iban}</IBAN></Id><Ccy>EUR</Ccy></Acct>"
        f"{balances}{body}</Stmt></BkToCstmrStmt></Document>"
    ).encode()


def zipped(files: dict[str, bytes]) -> bytes:
    """Packs files into a ZIP.

    :param files: Content by name.
    :return: The ZIP.
    """
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


CSV_HEADER = (
    "Auftragskonto;Buchungstag;Valutadatum;Buchungstext;Verwendungszweck;Glaeubiger ID;"
    "Mandatsreferenz;Kundenreferenz (End-to-End);Sammlerreferenz;Lastschrift Ursprungsbetrag;"
    "Auslagenersatz Ruecklastschrift;Beguenstigter/Zahlungspflichtiger;Kontonummer/IBAN;"
    "BIC (SWIFT-Code);Betrag;Waehrung;Info"
)


def csv_camt(moves: Sequence[Move], iban: str = OWN_IBAN) -> bytes:
    """Writes the CSV export many German banks call CSV-CAMT.

    :param moves: Transactions.
    :param iban: IBAN of the account.
    :return: The file in the encoding of Windows.
    """
    rows = [CSV_HEADER]
    for move in moves:
        day = f"{move.day:%d.%m.%y}"
        amount = move.amount.replace(".", ",")
        info = "Umsatz gebucht" if move.status == "BOOK" else "Umsatz vorgemerkt"
        cells = [iban, day, day, "GUTSCHRIFT", move.purpose, "", "", "", "", "", ""]
        cells += [move.name, move.iban, "TESTDE00XXX", amount, "EUR", info]
        rows.append(";".join(f'"{cell}"' for cell in cells))
    return "\r\n".join(rows).encode("cp1252")


PAYPAL_HEADER = (
    '"Datum","Uhrzeit","Zeitzone","Name","Typ","Status","Währung","Brutto","Gebühr","Netto",'
    '"Absender E-Mail-Adresse","Transaktionscode","Artikelbezeichnung","Guthaben",'
    '"Auswirkung auf Guthaben"'
)


def paypal(rows: Sequence[str]) -> bytes:
    """Writes an activity report of PayPal.

    :param rows: Rows after the header.
    :return: The file with the mark of UTF-8.
    """
    return ("\ufeff" + "\n".join([PAYPAL_HEADER, *rows])).encode()
