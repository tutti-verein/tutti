# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the direct debit file, the bank days and the periods of fees (#720).

There is no schema of ``pain.008.001.08`` in the repository, so ``check`` looks at what it asks for
and the file uses: which elements stand where, in which order, and what their texts look like.
Names and amounts are invented, the IBANs are the examples of the standard.
"""

import re
import unicodedata
from datetime import date, datetime
from decimal import Decimal
from xml.etree import ElementTree

import pytest

from tests.fee_run_helpers import CLUB_IBAN, CREDITOR, IBAN, NS
from tutti.bank_days import add_bank_days, easter_sunday, is_bank_day, next_bank_day
from tutti.models import DebitSequence, FeeRhythm, RegisterFeeKind
from tutti.modules.mitglieder.direct_debit import NAMESPACE, Collection, Creditor, direct_debit
from tutti.modules.mitglieder.fee_periods import Period, due_days, period_around, period_label
from tutti.sepa_xml import clean

# Children in the order of the message definition; a star marks what may come more than once
STRUCTURE = {
    "Document": ("CstmrDrctDbtInitn",),
    "CstmrDrctDbtInitn": ("GrpHdr", "PmtInf*"),
    "GrpHdr": ("MsgId", "CreDtTm", "NbOfTxs", "CtrlSum", "InitgPty"),
    "InitgPty": ("Nm",),
    "PmtInf": (
        "PmtInfId",
        "PmtMtd",
        "BtchBookg",
        "NbOfTxs",
        "CtrlSum",
        "PmtTpInf",
        "ReqdColltnDt",
        "Cdtr",
        "CdtrAcct",
        "CdtrAgt",
        "ChrgBr",
        "CdtrSchmeId",
        "DrctDbtTxInf*",
    ),
    "PmtTpInf": ("SvcLvl", "LclInstrm", "SeqTp"),
    "SvcLvl": ("Cd",),
    "LclInstrm": ("Cd",),
    "Cdtr": ("Nm",),
    "CdtrAcct": ("Id",),
    "CdtrAgt": ("FinInstnId",),
    "FinInstnId": ("Othr",),
    "CdtrSchmeId": ("Id",),
    "PrvtId": ("Othr",),
    "DrctDbtTxInf": ("PmtId", "InstdAmt", "DrctDbtTx", "DbtrAgt", "Dbtr", "DbtrAcct", "RmtInf"),
    "PmtId": ("EndToEndId",),
    "DrctDbtTx": ("MndtRltdInf",),
    "MndtRltdInf": ("MndtId", "DtOfSgntr"),
    "DbtrAgt": ("FinInstnId",),
    "Dbtr": ("Nm",),
    "DbtrAcct": ("Id",),
    "RmtInf": ("Ustrd",),
}
# Elements whose children depend on where they stand
CHOICES = {
    "Id": {(), ("IBAN",), ("PrvtId",)},
    "Othr": {("Id",), ("Id", "SchmeNm")},
    "SchmeNm": {("Prtry",)},
}
AMOUNT = r"\d{1,16}\.\d{2}"
DAY = r"\d{4}-\d{2}-\d{2}"
# What banks take, with the umlauts they may convert
TEXT = r"[A-Za-z0-9ÄÖÜäöüß':?,\-(+.)/&* ]"
REFERENCE = rf"{TEXT}{{1,35}}"
LEAVES = {
    "MsgId": REFERENCE,
    "PmtInfId": REFERENCE,
    "EndToEndId": REFERENCE,
    "MndtId": REFERENCE,
    "CreDtTm": rf"{DAY}T\d{{2}}:\d{{2}}:\d{{2}}",
    "NbOfTxs": r"\d{1,15}",
    "CtrlSum": AMOUNT,
    "InstdAmt": AMOUNT,
    "PmtMtd": "DD",
    "BtchBookg": "true",
    "Cd": "SEPA|CORE",
    "SeqTp": "FRST|RCUR",
    "ReqdColltnDt": DAY,
    "DtOfSgntr": DAY,
    "ChrgBr": "SLEV",
    "Nm": rf"{TEXT}{{1,70}}",
    "IBAN": r"[A-Z]{2}\d{2}[A-Z0-9]{1,30}",
    "Id": rf"NOTPROVIDED|{CREDITOR}",
    "Prtry": "SEPA",
    "Ustrd": rf"{TEXT}{{1,140}}",
}


def check(element: ElementTree.Element) -> None:
    """Checks an element and everything below it against the message definition.

    :param element: The element, the root of the file at first.
    :raises AssertionError: For an element that is missing, too many or in the wrong place, or a
        text a bank does not take.
    """
    space, _brace, name = element.tag[1:].partition("}")
    assert space == NAMESPACE
    children = [child.tag.partition("}")[2] for child in element]
    if name in CHOICES:
        assert tuple(children) in CHOICES[name], (name, children)
    elif name in STRUCTURE:
        pattern = "".join(
            f"(?:{each[:-1]};)+" if each.endswith("*") else f"{each};" for each in STRUCTURE[name]
        )
        assert re.fullmatch(pattern, "".join(f"{each};" for each in children)), (name, children)
    if not children:
        assert re.fullmatch(LEAVES[name], element.text or ""), (name, element.text)
    for child in element:
        check(child)


def debit(number: int = 1, **values: object) -> Collection:
    """Builds a debit.

    :param number: Number within the file.
    :param values: What is different.
    :return: The debit.
    """
    fields = {
        "reference": f"TUTTI-270301-ABCDEFGH-{number}",
        "sequence": DebitSequence.RECURRING,
        "name": "Erika Beispiel",
        "iban": IBAN,
        "amount": Decimal("30.00"),
        "mandate_reference": f"M-{number}",
        "mandate_date": date(2026, 11, 2),
        "purpose": f"Nr. {number}: Jahresbeitrag 2027",
    }
    return Collection(**(fields | values))


def build(*debits: Collection, name: str = "Stadtkapelle Beispielstadt e.V.") -> bytes:
    """Builds a file.

    :param debits: The debits.
    :param name: Holder of the account of the club.
    :return: Its bytes.
    """
    return direct_debit(
        reference="TUTTI-270301-ABCDEFGH",
        created_at=datetime(2027, 3, 1, 10),
        collect_on=date(2027, 4, 1),
        creditor=Creditor(name, CLUB_IBAN, CREDITOR),
        collections=debits,
    ).encode()


def test_the_file_has_a_block_per_sequence() -> None:
    """First and recurring debits stand apart, each with its number and sum; all of it is valid."""
    content = build(
        debit(1),
        debit(2, sequence=DebitSequence.FIRST, amount=Decimal("12.5")),
        debit(3, amount=Decimal("0.01")),
    )
    assert content.startswith(b"<?xml version='1.0' encoding='UTF-8'?>")
    root = ElementTree.fromstring(content)
    check(root)
    header = root.find("d:CstmrDrctDbtInitn/d:GrpHdr", NS)
    assert header is not None
    assert header.findtext("d:NbOfTxs", namespaces=NS) == "3"
    assert header.findtext("d:CtrlSum", namespaces=NS) == "42.51"
    blocks = root.findall("d:CstmrDrctDbtInitn/d:PmtInf", NS)
    assert [
        (
            block.findtext("d:PmtInfId", namespaces=NS),
            block.findtext("d:PmtTpInf/d:SeqTp", namespaces=NS),
            block.findtext("d:NbOfTxs", namespaces=NS),
            block.findtext("d:CtrlSum", namespaces=NS),
            block.findtext("d:ReqdColltnDt", namespaces=NS),
        )
        for block in blocks
    ] == [
        ("TUTTI-270301-ABCDEFGH-FRST", "FRST", "1", "12.50", "2027-04-01"),
        ("TUTTI-270301-ABCDEFGH-RCUR", "RCUR", "2", "30.01", "2027-04-01"),
    ]
    for block in blocks:
        assert block.findtext("d:CdtrAcct/d:Id/d:IBAN", namespaces=NS) == CLUB_IBAN
        scheme = block.find("d:CdtrSchmeId/d:Id/d:PrvtId/d:Othr", NS)
        assert scheme is not None
        assert scheme.findtext("d:Id", namespaces=NS) == CREDITOR
        assert scheme.findtext("d:SchmeNm/d:Prtry", namespaces=NS) == "SEPA"
    row = blocks[0].find("d:DrctDbtTxInf", NS)
    assert row is not None
    amount = row.find("d:InstdAmt", NS)
    assert amount is not None and amount.attrib == {"Ccy": "EUR"} and amount.text == "12.50"
    mandate = row.find("d:DrctDbtTx/d:MndtRltdInf", NS)
    assert mandate is not None
    assert mandate.findtext("d:MndtId", namespaces=NS) == "M-2"
    assert mandate.findtext("d:DtOfSgntr", namespaces=NS) == "2026-11-02"
    assert row.findtext("d:DbtrAcct/d:Id/d:IBAN", namespaces=NS) == IBAN


def test_one_sequence_makes_one_block() -> None:
    """A block without a debit would be invalid; a file without any is refused."""
    root = ElementTree.fromstring(build(debit()))
    check(root)
    assert len(root.findall("d:CstmrDrctDbtInitn/d:PmtInf", NS)) == 1
    with pytest.raises(ValueError, match="needs a debit"):
        build()


def test_what_banks_do_not_take_is_replaced() -> None:
    """Accents, signs and long texts never reach the bank."""
    content = build(
        debit(name="Zoë Čapek <&> " + "x" * 90, purpose="Beitrag 2027 – „Jugend“ " + "y" * 200),
        name="Brassband Musterhausen™ | " + "z" * 80,
    )
    root = ElementTree.fromstring(content)
    check(root)
    row = root.find(".//d:DrctDbtTxInf", NS)
    assert row is not None
    assert (row.findtext("d:Dbtr/d:Nm", namespaces=NS) or "").startswith("Zoe Capek & x")
    assert (row.findtext("d:RmtInf/d:Ustrd", namespaces=NS) or "").startswith(
        "Beitrag 2027 Jugend y"
    )


def test_an_umlaut_of_two_characters_stays_an_umlaut() -> None:
    """Names from a Mac may come as a letter and its dots; the bank reads the same name."""
    apart = unicodedata.normalize("NFD", "Jürgen Müller-Čapek")
    assert len(apart) > len("Jürgen Müller-Čapek")
    assert clean(apart, 70) == "Jürgen Müller-Capek"


# ---- bank days -----------------------------------------------------------------------------


def test_bank_days() -> None:
    """Weekends and the six holidays of TARGET are none, holidays of a country are."""
    assert [easter_sunday(year) for year in (2026, 2027, 2030, 2038)] == [
        date(2026, 4, 5),
        date(2027, 3, 28),
        date(2030, 4, 21),
        date(2038, 4, 25),
    ]
    closed = [(1, 1), (3, 26), (3, 29), (5, 1), (12, 25), (12, 26), (4, 3), (4, 4)]
    assert not any(is_bank_day(date(2027, month, day)) for month, day in closed)
    # Ascension and the national holiday: the states close, the banks do not
    assert is_bank_day(date(2027, 5, 6)) and is_bank_day(date(2028, 10, 3))
    assert next_bank_day(date(2027, 3, 26)) == date(2027, 3, 30)
    assert add_bank_days(date(2027, 3, 25), 2) == date(2027, 3, 31)
    assert add_bank_days(date(2026, 12, 24), 1) == date(2026, 12, 28)


# ---- periods -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("rhythm", "first", "last", "label"),
    [
        (FeeRhythm.YEARLY, date(2028, 1, 1), date(2028, 12, 31), "2028"),
        (FeeRhythm.HALF_YEARLY, date(2028, 1, 1), date(2028, 6, 30), "2028/H1"),
        (FeeRhythm.QUARTERLY, date(2028, 1, 1), date(2028, 3, 31), "2028/Q1"),
        (FeeRhythm.MONTHLY, date(2028, 2, 1), date(2028, 2, 29), "02/2028"),
    ],
)
def test_the_period_of_a_due_day(rhythm: FeeRhythm, first: date, last: date, label: str) -> None:
    """A fee is for the part of the calendar year its due day lies in."""
    assert period_around(date(2028, 2, 15), rhythm) == Period(first, last)
    assert period_label(first, last) == label


def test_due_days_repeat_within_the_year() -> None:
    """The due month is the first of the cycle; days outside of the range are left out."""
    kind = RegisterFeeKind(rhythm=FeeRhythm.QUARTERLY, due_month=2, due_day=15)
    assert list(due_days(kind, date(2027, 2, 16), date(2028, 2, 15))) == [
        date(2027, 5, 15),
        date(2027, 8, 15),
        date(2027, 11, 15),
        date(2028, 2, 15),
    ]
    kind.due_month = 11
    assert next(due_days(kind, date(2027, 1, 1), date(2027, 12, 31))) == date(2027, 2, 15)
    kind.rhythm = FeeRhythm.YEARLY
    assert list(due_days(kind, date(2027, 1, 1), date(2027, 12, 31))) == [date(2027, 11, 15)]
    assert period_label(None, None) == ""
