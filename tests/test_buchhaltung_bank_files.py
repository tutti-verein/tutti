# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of reading CAMT.053 and CSV files of a bank (#696), without a database."""

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from tests.bank_helpers import (
    MEMBER_IBAN,
    OTHER_IBAN,
    OWN_IBAN,
    SHOP_IBAN,
    Move,
    camt,
    csv_camt,
    details,
    entry,
    paypal,
    zipped,
)
from tutti.models import BankFileFormat
from tutti.modules.buchhaltung import bank_camt
from tutti.modules.buchhaltung.bank_camt import read_camt
from tutti.modules.buchhaltung.bank_csv import (
    CsvMapping,
    UnknownColumnsError,
    check_mapping,
    read_csv,
)
from tutti.modules.buchhaltung.bank_files import comparable, fingerprint
from tutti.modules.buchhaltung.bank_imports import file_suffix
from tutti.modules.buchhaltung.errors import AccountingError

DAY = date(2026, 5, 4)
NEXT = date(2026, 5, 5)
FEE = Move(DAY, "50.00")
STRINGS = Move(NEXT, "-19.90", "Musikhaus Muster", SHOP_IBAN, "Rechnung 4711")


# ---- CAMT ----------------------------------------------------------------------------------


@pytest.mark.parametrize("version", ["02", "04", "08"])
def test_every_version_of_camt_reads_the_same(version: str) -> None:
    """Name and status are deeper from version 08 on, the result is the same."""
    statement = read_camt(camt([FEE, STRINGS], version=version), OWN_IBAN)
    assert statement.file_format == BankFileFormat.CAMT
    assert (statement.starts_on, statement.ends_on) == (DAY, NEXT)
    assert (statement.opening, statement.closing) == (Decimal("100.00"), Decimal("130.10"))
    paid, spent = statement.transactions
    assert (paid.amount, paid.counterparty, paid.iban) == (
        Decimal("50.00"),
        "Erika Beispiel",
        MEMBER_IBAN,
    )
    assert (spent.amount, spent.counterparty, spent.purpose) == (
        Decimal("-19.90"),
        "Musikhaus Muster",
        "Rechnung 4711",
    )
    assert (spent.value_date, spent.booking_text) == (NEXT, "SEPA")


def test_reserved_entries_are_left_out() -> None:
    """Only booked entries count, the others are counted as ignored."""
    statement = read_camt(camt([FEE, Move(NEXT, "-5.00", status="PDNG")]))
    assert len(statement.transactions) == 1
    assert statement.ignored == 1


def test_a_collection_is_one_transaction_with_its_parts_in_the_purpose() -> None:
    """The balance moves once, so the entry is one transaction."""
    parts = [Move(DAY, "30.00", purpose="Beitrag A"), Move(DAY, "20.00", "Max Muster")]
    whole = Move(DAY, "50.00")
    xml = entry(whole, parts="".join(details(part) for part in parts))
    row = read_camt(camt([whole], entries=xml)).transactions[0]
    assert row.amount == Decimal("50.00")
    assert row.counterparty == ""
    assert row.purpose == ("Erika Beispiel 30,00 Beitrag A; Max Muster 20,00 Mitgliedsbeitrag")


def test_a_returned_payment_names_the_other_side_not_the_club() -> None:
    """A returned payment keeps the parties of the first try, the own account is not the other."""
    back = Move(DAY, "50.00")
    parties = (
        f"<TxDtls><RltdPties><Dbtr><Pty><Nm>Stadtkapelle Beispielstadt</Nm></Pty></Dbtr>"
        f"<DbtrAcct><Id><IBAN>{OWN_IBAN}</IBAN></Id></DbtrAcct>"
        f"<Cdtr><Pty><Nm>Musikhaus Muster</Nm></Pty></Cdtr>"
        f"<CdtrAcct><Id><IBAN>{SHOP_IBAN}</IBAN></Id></CdtrAcct></RltdPties></TxDtls>"
    )
    row = read_camt(camt([back], entries=entry(back, parts=parties)), OWN_IBAN).transactions[0]
    assert (row.amount, row.counterparty, row.iban) == (
        Decimal("50.00"),
        "Musikhaus Muster",
        SHOP_IBAN,
    )


def test_a_zip_with_daily_statements_is_one_statement() -> None:
    """The files count by day, not by name, and one that is there twice counts once."""
    first = camt([FEE], opening="100.00", number="1")
    second = camt([STRINGS], opening="150.00", number="2")
    archive = zipped({"b.xml": first, "a.xml": second, "copy.XML": first, "info.txt": b"x"})
    statement = read_camt(archive, OWN_IBAN)
    assert [row.booked_on for row in statement.transactions] == [DAY, NEXT]
    assert (statement.opening, statement.closing) == (Decimal("100.00"), Decimal("130.10"))


def test_statements_of_other_accounts_are_not_mixed_in() -> None:
    """The IBAN of the money account picks its statements; without it several are refused."""
    archive = zipped({"a.xml": camt([FEE]), "b.xml": camt([STRINGS], iban=OTHER_IBAN)})
    assert len(read_camt(archive, OWN_IBAN).transactions) == 1
    with pytest.raises(AccountingError, match="mehrere Konten"):
        read_camt(archive)
    with pytest.raises(AccountingError, match="anderen Konto"):
        read_camt(camt([FEE]), OTHER_IBAN)


def test_a_day_without_transactions_still_has_its_balance() -> None:
    """Some banks send a statement every day."""
    statement = read_camt(camt([FEE], entries="", closes_on=NEXT))
    assert statement.transactions == []
    assert statement.closing == Decimal("150.00")


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (camt([FEE]).replace(b"camt.053", b"camt.052"), "camt.052.001.08"),
        (camt([FEE], version="13"), "camt.053.001.13"),
        (b"<html></html>", "html"),
        (b"<Document", "nicht lesen"),
        (b'<!DOCTYPE a [<!ENTITY x "y">]><a>&x;</a>', "nicht lesen"),
        (b"PK\x03\x04broken", "ZIP-Datei"),
        (zipped({"a.txt": b"x"}), "kein Kontoauszug"),
        (camt([FEE]).replace(b"<Ccy>EUR</Ccy>", b"<Ccy>CHF</Ccy>"), "in Euro"),
        (camt([FEE]).replace(b">50.00<", b">1e400<"), "ungültig oder zu groß"),
        (camt([FEE]).replace(b">50.00<", b">x<"), "kein vollständiger"),
    ],
)
def test_other_xml_is_refused(content: bytes, message: str) -> None:
    """The message says what the file is, nothing crashes."""
    with pytest.raises(AccountingError, match=message):
        read_camt(content)


def test_a_zip_bomb_is_not_unpacked(monkeypatch: pytest.MonkeyPatch) -> None:
    """Reading stops at the limit, whatever the ZIP claims."""
    monkeypatch.setattr(bank_camt, "MAX_UNPACKED_BYTES", 1000)
    with pytest.raises(AccountingError, match="zu groß"):
        read_camt(zipped({"a.xml": b" " * 5000}))


def test_an_enormous_xml_is_refused_before_it_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every tag costs memory, so they are counted first."""
    content = camt([FEE])
    monkeypatch.setattr(bank_camt, "MAX_TAGS", 20)
    with pytest.raises(AccountingError, match="zu groß"):
        read_camt(content)
    monkeypatch.undo()
    monkeypatch.setattr(bank_camt, "MAX_FILE_BYTES", 100)
    with pytest.raises(AccountingError, match="zu groß"):
        read_camt(content)


HUGE = ("1E+2000000", "1E+999999999", "1E-999999999", "sNaN", "NaN", "Infinity", "100000000.00")


@pytest.mark.parametrize("amount", HUGE)
def test_an_impossible_amount_is_refused_or_left_out(amount: str) -> None:
    """An exponent is never calculated with; in the parts of a collection it is only a text."""
    content = camt([FEE]).decode()
    with pytest.raises(AccountingError):
        old, new = (f">{each}</Amt><CdtDbtInd>" for each in (FEE.amount, amount))
        read_camt(content.replace(old, new).encode())
    parts = "".join(details(FEE) for _part in range(2)).replace(f">{FEE.amount}<", f">{amount}<")
    row = read_camt(camt([FEE], entries=entry(FEE, parts=parts))).transactions[0]
    assert row.purpose == "Erika Beispiel Mitgliedsbeitrag; Erika Beispiel Mitgliedsbeitrag"
    with pytest.raises(AccountingError):
        read_csv(csv_camt([replace(FEE, amount=amount)]))


@pytest.mark.parametrize("day", ["9999-12-31", "9999-12-01", "0001-01-01", "1989-12-31"])
def test_an_impossible_day_is_refused(day: str) -> None:
    """Days are added to it later, which would leave the calendar."""
    with pytest.raises(AccountingError):
        read_camt(camt([FEE]).replace(str(DAY).encode(), day.encode()))
    mapping = CsvMapping(booked_on="Tag", amount="Wert")
    with pytest.raises(AccountingError, match="kein Datum"):
        read_csv(f"Tag;Wert\n{day};1,00\n".encode(), mapping)


# ---- CSV -----------------------------------------------------------------------------------


def test_csv_camt_needs_no_mapping() -> None:
    """The layout of many German banks is known; reserved rows are left out."""
    rows = [FEE, STRINGS, Move(NEXT, "-7.00", status="PDNG")]
    statement = read_csv(csv_camt(rows), own_iban=OWN_IBAN)
    assert statement.file_format == BankFileFormat.CSV
    assert [row.amount for row in statement.transactions] == [Decimal("50.00"), Decimal("-19.90")]
    assert statement.transactions[1].iban == SHOP_IBAN
    assert statement.ignored == 1
    assert statement.opening is None
    with pytest.raises(AccountingError, match="anderen Konto"):
        read_csv(csv_camt(rows, OTHER_IBAN), own_iban=OWN_IBAN)


def test_the_report_of_paypal_books_net_amounts_with_their_fee() -> None:
    """Pending rows, notes and other currencies did not move the balance in euros."""
    statement = read_csv(
        paypal(
            [
                '"05.05.2026","10:00","CET","Max Muster","Zahlung","Abgeschlossen","EUR","20,00",'
                '"-0,85","19,15","x@example.org","T2","Karte","119,15","Haben"',
                '"05.05.2026","09:00","CET","Eva","Zahlung","Ausstehend","EUR","9,00","0,00",'
                '"9,00","","T3","","100,00","Memo"',
                '"04.05.2026","09:00","CET","Shop","Zahlung","Abgeschlossen","USD","-9,00","0,00",'
                '"-9,00","","T4","","0,00","Soll"',
                '"04.05.2026","08:00","CET","Bank","Abbuchung","Abgeschlossen","EUR","-1.200,00",'
                '"0,00","-1.200,00","","T1","","100,00","Soll"',
            ]
        )
    )
    paid, withdrawn = statement.transactions
    assert (paid.amount, paid.fee, paid.reference) == (Decimal("19.15"), Decimal("-0.85"), "T2")
    assert (withdrawn.amount, withdrawn.fee) == (Decimal("-1200.00"), None)
    assert statement.ignored == 2
    # The newest row is on top, the balances fit from bottom to top
    assert (statement.opening, statement.closing) == (Decimal("1300.00"), Decimal("119.15"))


OWN_LAYOUT = (
    b"Kontoauszug;;;;\nZeitraum;01.05.2026;;;\n\n"
    b"Tag;Wer;Wof\xfcr;Eingang;Ausgang\n04/05/2026;Eva;Beitrag;1,234.50;\n"
    b"2026-05-05;Shop;Noten;;20\nSumme;;;1,234.50;20\n"
)
OWN_MAPPING = CsvMapping(
    booked_on="Tag",
    counterparty="Wer",
    purpose=("Wofür",),
    amount_in="Eingang",
    amount_out="Ausgang",
)


def test_an_unknown_layout_works_with_a_mapping() -> None:
    """Notes above the table and a total below it do not matter."""
    statement = read_csv(OWN_LAYOUT, OWN_MAPPING)
    assert [row.amount for row in statement.transactions] == [Decimal("1234.50"), Decimal("-20.00")]
    assert statement.transactions[0].booked_on == DAY
    restored = CsvMapping.from_json(OWN_MAPPING.to_json())
    assert restored == OWN_MAPPING


def test_an_unknown_layout_without_a_mapping_names_its_columns() -> None:
    """The page asks what they mean, the API answers with the same text."""
    with pytest.raises(UnknownColumnsError, match="Tag, Wer, Wofür") as caught:
        read_csv(OWN_LAYOUT)
    assert caught.value.table.headers[0] == "Tag"


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"Tag;Eingang;Ausgang\n45.13.2026;1,00;\n", "kein Datum"),
        (b"Tag;Eingang;Ausgang\n04.05.2026;eins;\n", "kein Betrag"),
        (b"Tag;Eingang;Ausgang\n", "kein gebuchter Umsatz"),
        (b"Tag;Eingang;Ausgang\n04.05.2026;1.000.000.000,00;\n", "zu groß"),
    ],
)
def test_a_mapping_that_does_not_fit_says_so(content: bytes, message: str) -> None:
    """Nothing is imported when a cell cannot be read."""
    with pytest.raises(AccountingError, match=message):
        read_csv(content, CsvMapping(booked_on="Tag", amount_in="Eingang", amount_out="Ausgang"))


@pytest.mark.parametrize(
    "mapping",
    [
        CsvMapping(amount="Betrag"),
        CsvMapping(booked_on="Tag"),
        CsvMapping(booked_on="Tag", amount="Betrag", amount_in="Ein"),
        CsvMapping(booked_on="Tag", amount="B" * 101),
        CsvMapping(booked_on="Tag", amount="Betrag", purpose=("a", "b", "c", "d")),
    ],
)
def test_an_incomplete_mapping_is_refused(mapping: CsvMapping) -> None:
    """Day and amount are needed, an amount only one way."""
    with pytest.raises(AccountingError):
        check_mapping(mapping)


def test_an_error_never_shows_an_iban() -> None:
    """A wrong mapping points at any column, and a file may come without a header."""
    mapping = CsvMapping(booked_on="Tag", amount="Wer")
    for iban in (MEMBER_IBAN, "DE89 3704 0044 0532 0130 00"):
        content = f"Tag;Wer;Wert\n04.05.2026;{iban};1,00\n".encode()
        with pytest.raises(AccountingError, match="kein Betrag") as caught:
            read_csv(content, mapping)
        assert "3000" not in str(caught.value)
        assert "0044" not in str(caught.value)
    with pytest.raises(AccountingError, match="Namen der Spalten") as caught:
        read_csv(f"04.05.2026;{MEMBER_IBAN};1,00\n05.05.2026;{MEMBER_IBAN};2,00\n".encode())
    assert MEMBER_IBAN not in str(caught.value)


@pytest.mark.parametrize(
    ("days", "closing"),
    [
        (("05.05.2026", "04.05.2026"), "100.00"),
        (("04.05.2026", "05.05.2026"), "110.00"),
        (("04.05.2026", "04.05.2026"), None),
    ],
)
def test_a_payment_and_its_return_fit_both_ways(days: tuple[str, str], closing: str | None) -> None:
    """Which row is the newest is said by the days; on the same day nothing says it."""
    # Newest first: 90 -> +10 -> 100; oldest first: 100 -> ... the balances alone allow both
    content = f"Tag;Wert;Saldo\n{days[0]};10,00;100,00\n{days[1]};-10,00;90,00\n"
    if closing == "110.00":
        content = f"Tag;Wert;Saldo\n{days[0]};-10,00;100,00\n{days[1]};10,00;110,00\n"
    statement = read_csv(
        content.encode(), CsvMapping(booked_on="Tag", amount="Wert", balance="Saldo")
    )
    assert statement.closing == (Decimal(closing) if closing else None)


# ---- file and fingerprint ------------------------------------------------------------------


def test_the_kind_of_a_file_follows_from_its_content() -> None:
    """The name does not matter; a PDF gets a hint what to download instead."""
    assert file_suffix(camt([FEE])) == "xml"
    assert file_suffix(zipped({"a.xml": b"<a/>"})) == "zip"
    assert file_suffix(csv_camt([FEE])) == "csv"
    for content, message in ((b"%PDF-1.4", "PDF"), (b"", "leer"), (b"\x89PNG\x00", "CAMT.053")):
        with pytest.raises(AccountingError, match=message):
            file_suffix(content)


def test_the_fingerprint_ignores_how_a_bank_breaks_lines() -> None:
    """Blanks, case and umlauts differ between exports, amount and day do not."""
    assert comparable("Für  Noten-\nHeft") == comparable("FUER NOTENHEFT")
    one = fingerprint(DAY, Decimal("5"), "Beitrag 2026")
    assert one == fingerprint(DAY, Decimal("5.00"), "BEITRAG2026")
    assert one != fingerprint(DAY, Decimal("-5.00"), "Beitrag 2026")
