# SPDX-License-Identifier: AGPL-3.0-or-later
"""Builds a SEPA direct debit file for the online banking of the club (#720).

Format ``pain.008.001.08``, scheme CORE, as the Deutsche Kreditwirtschaft describes it in Anlage 3
of the DFÜ-Abkommen. Tutti never talks to a bank: the treasurer uploads the file and releases it
there. First and recurring debits go into a block (``PmtInf``) each, because the sequence is a
property of the block. What both kinds of files share is in ``tutti.sepa_xml``. The BIC is left out
(``NOTPROVIDED``), banks find it by the IBAN within the European Economic Area; accounts outside of
it are refused before (``fee_preview``). Nothing here logs, the file is full of bank data.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from xml.etree import ElementTree

from tutti.models import DebitSequence
from tutti.sepa_xml import NAME_LENGTH, PURPOSE_LENGTH, add, clean

NAMESPACE = "urn:iso:std:iso:20022:tech:xsd:pain.008.001.08"
# How the bank names the two sequences, in the order of the blocks
SEQUENCES = {DebitSequence.FIRST: "FRST", DebitSequence.RECURRING: "RCUR"}


@dataclass(frozen=True)
class Collection:
    """One direct debit of a file.

    :param reference: Our reference, comes back with the statement (``EndToEndId``).
    :param sequence: First or recurring debit of the mandate.
    :param name: Holder of the account the money comes from.
    :param iban: Their IBAN without spaces.
    :param amount: Euros.
    :param mandate_reference: Reference of the mandate.
    :param mandate_date: Day the mandate was signed.
    :param purpose: What the holder reads on the statement.
    """

    reference: str
    sequence: DebitSequence
    name: str
    iban: str
    amount: Decimal
    mandate_reference: str
    mandate_date: date
    purpose: str


@dataclass(frozen=True)
class Creditor:
    """The club that collects.

    :param name: Holder of its account.
    :param iban: Its IBAN without spaces.
    :param creditor_id: Its creditor identifier.
    """

    name: str
    iban: str
    creditor_id: str


def _totals(parent: ElementTree.Element, rows: Sequence[Collection]) -> None:
    """Adds number and sum of debits.

    :param parent: Header or block.
    :param rows: The debits it speaks of.
    """
    add(parent, "NbOfTxs", str(len(rows)))
    add(parent, "CtrlSum", f"{sum(row.amount for row in rows):.2f}")


def _block(
    order: ElementTree.Element,
    reference: str,
    collect_on: date,
    creditor: Creditor,
    code: str,
    rows: Sequence[Collection],
) -> None:
    """Adds the debits of one sequence.

    :param order: The order.
    :param reference: Identifies the file.
    :param collect_on: Day the money is due.
    :param creditor: The club.
    :param code: ``FRST`` or ``RCUR``.
    :param rows: The debits, at least one.
    """
    block = ElementTree.SubElement(order, "PmtInf")
    add(block, "PmtInfId", f"{reference}-{code}")
    add(block, "PmtMtd", "DD")
    # One credit for all: anything else needs an agreement with the bank
    add(block, "BtchBookg", "true")
    _totals(block, rows)
    kind = ElementTree.SubElement(block, "PmtTpInf")
    add(kind, "SvcLvl/Cd", "SEPA")
    add(kind, "LclInstrm/Cd", "CORE")
    add(kind, "SeqTp", code)
    add(block, "ReqdColltnDt", collect_on.isoformat())
    add(block, "Cdtr/Nm", clean(creditor.name, NAME_LENGTH))
    add(block, "CdtrAcct/Id/IBAN", creditor.iban)
    add(block, "CdtrAgt/FinInstnId/Othr/Id", "NOTPROVIDED")
    add(block, "ChrgBr", "SLEV")
    scheme = ElementTree.SubElement(block, "CdtrSchmeId")
    other = add(scheme, "Id/PrvtId/Othr", "")
    other.text = None
    add(other, "Id", creditor.creditor_id)
    add(other, "SchmeNm/Prtry", "SEPA")
    for each in rows:
        row = ElementTree.SubElement(block, "DrctDbtTxInf")
        add(row, "PmtId/EndToEndId", each.reference)
        add(row, "InstdAmt", f"{each.amount:.2f}").set("Ccy", "EUR")
        mandate = add(row, "DrctDbtTx/MndtRltdInf", "")
        mandate.text = None
        add(mandate, "MndtId", each.mandate_reference)
        add(mandate, "DtOfSgntr", each.mandate_date.isoformat())
        add(row, "DbtrAgt/FinInstnId/Othr/Id", "NOTPROVIDED")
        add(row, "Dbtr/Nm", clean(each.name, NAME_LENGTH))
        add(row, "DbtrAcct/Id/IBAN", each.iban)
        add(row, "RmtInf/Ustrd", clean(each.purpose, PURPOSE_LENGTH))


def direct_debit(
    *,
    reference: str,
    created_at: datetime,
    collect_on: date,
    creditor: Creditor,
    collections: Sequence[Collection],
) -> str:
    """Builds the file.

    :param reference: Identifies the file, for the bank and on the statement.
    :param created_at: When the order was made, local time.
    :param collect_on: Day the money is due.
    :param creditor: The club.
    :param collections: The debits, at least one.
    :return: The XML; it has to be saved as UTF-8.
    :raises ValueError: Without a debit.
    """
    if not collections:
        raise ValueError("a file needs a debit")
    root = ElementTree.Element("Document", xmlns=NAMESPACE)
    order = ElementTree.SubElement(root, "CstmrDrctDbtInitn")
    header = ElementTree.SubElement(order, "GrpHdr")
    add(header, "MsgId", reference)
    add(header, "CreDtTm", created_at.isoformat(timespec="seconds"))
    _totals(header, collections)
    add(header, "InitgPty/Nm", clean(creditor.name, NAME_LENGTH))
    for sequence, code in SEQUENCES.items():
        if rows := [each for each in collections if each.sequence == sequence]:
            _block(order, reference, collect_on, creditor, code, rows)
    ElementTree.indent(root)
    return ElementTree.tostring(root, encoding="UTF-8", xml_declaration=True).decode()
