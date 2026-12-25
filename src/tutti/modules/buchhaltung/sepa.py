# SPDX-License-Identifier: AGPL-3.0-or-later
"""Builds a SEPA credit transfer file for the online banking (#699).

Format ``pain.001.001.09`` as the Deutsche Kreditwirtschaft describes it in Anlage 3 of the
DFÜ-Abkommen (version 26.11, valid since 15.11.2026, schema ``GBIC_5``). Tutti never talks to a
bank: the treasurer uploads the file and releases it there.

What the rules ask for: names have at most 70 characters, the purpose 140, only the characters of
``sepa_xml.clean`` are allowed, the BIC is left out (``NOTPROVIDED``), and a file with the same
message id is the same order for the bank. Nothing here logs, the file is full of bank data.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from xml.etree import ElementTree

from tutti.sepa_xml import NAME_LENGTH, PURPOSE_LENGTH, add, clean

NAMESPACE = "urn:iso:std:iso:20022:tech:xsd:pain.001.001.09"


@dataclass(frozen=True)
class Transfer:
    """One payment of a file.

    :param reference: Our reference, comes back with the statement (``EndToEndId``).
    :param name: Holder of the account the money goes to.
    :param iban: Their IBAN without spaces.
    :param amount: Euros.
    :param purpose: Purpose.
    """

    reference: str
    name: str
    iban: str
    amount: Decimal
    purpose: str


def credit_transfer(
    *,
    reference: str,
    created_at: datetime,
    execute_on: date,
    debtor: str,
    debtor_iban: str,
    transfers: Sequence[Transfer],
) -> bytes:
    """Builds the file.

    :param reference: Identifies the file, for the bank and for the import of the statement.
    :param created_at: When the file got its content.
    :param execute_on: Day the bank is to pay.
    :param debtor: Name of the club.
    :param debtor_iban: IBAN the money comes from.
    :param transfers: The payments, at least one.
    :return: The XML in UTF-8.
    :raises ValueError: Without a payment.
    """
    if not transfers:
        raise ValueError("a file needs a payment")
    count, total = str(len(transfers)), f"{sum(each.amount for each in transfers):.2f}"
    root = ElementTree.Element("Document", xmlns=NAMESPACE)
    order = ElementTree.SubElement(root, "CstmrCdtTrfInitn")
    header = ElementTree.SubElement(order, "GrpHdr")
    add(header, "MsgId", reference)
    add(header, "CreDtTm", created_at.isoformat(timespec="seconds"))
    add(header, "NbOfTxs", count)
    add(header, "CtrlSum", total)
    add(header, "InitgPty/Nm", clean(debtor, NAME_LENGTH))
    block = ElementTree.SubElement(order, "PmtInf")
    add(block, "PmtInfId", reference)
    add(block, "PmtMtd", "TRF")
    # One debit for all: anything else needs an agreement with the bank
    add(block, "BtchBookg", "true")
    add(block, "NbOfTxs", count)
    add(block, "CtrlSum", total)
    add(block, "PmtTpInf/SvcLvl/Cd", "SEPA")
    add(block, "ReqdExctnDt/Dt", execute_on.isoformat())
    add(block, "Dbtr/Nm", clean(debtor, NAME_LENGTH))
    add(block, "DbtrAcct/Id/IBAN", debtor_iban)
    add(block, "DbtrAgt/FinInstnId/Othr/Id", "NOTPROVIDED")
    add(block, "ChrgBr", "SLEV")
    for each in transfers:
        row = ElementTree.SubElement(block, "CdtTrfTxInf")
        add(row, "PmtId/EndToEndId", each.reference)
        add(row, "Amt/InstdAmt", f"{each.amount:.2f}").set("Ccy", "EUR")
        add(row, "Cdtr/Nm", clean(each.name, NAME_LENGTH))
        add(row, "CdtrAcct/Id/IBAN", each.iban)
        add(row, "RmtInf/Ustrd", clean(each.purpose, PURPOSE_LENGTH))
    ElementTree.indent(root)
    return ElementTree.tostring(root, encoding="UTF-8", xml_declaration=True)
