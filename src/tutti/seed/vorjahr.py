# SPDX-License-Identifier: AGPL-3.0-or-later
"""Demo data of the fiscal year before the books of the demo club start (#703).

A finished year with one entry per topic, locked and closed, so the report for the assembly and the
reports by tax area have something to compare with. The money accounts end where the running year
starts. All amounts are invented.
"""

from collections.abc import Callable
from datetime import date
from decimal import Decimal

from sqlalchemy.orm import Session

from tutti.config import Settings
from tutti.models import AccountingFiscalYear, AccountingMoneyAccount, EntryDirection, Group
from tutti.modules.buchhaltung.entries import EntryValues, LineValues, book_entry, create_entry
from tutti.modules.buchhaltung.locking import close_year, lock_until
from tutti.modules.buchhaltung.years import set_opening_balance

# Cost centers of the lines: the band, the youth work and the festival
BAND, YOUTH, FESTIVAL = "", "J", "F"
# Month, text, whether it was cash, then number, amount and cost center of each line. Income is
# positive, the lines of an entry are all on one side
ENTRIES: tuple[tuple[int, str, bool, tuple[tuple[str, str, str], ...]], ...] = (
    (1, "Mitgliedsbeiträge", False, (("40000", "1080.00", BAND), ("40000", "140.00", YOUTH))),
    (1, "Versicherung der Instrumente", False, (("64000", "-298.40", BAND),)),
    (2, "Beitrag an den Musikverband", False, (("64200", "-184.00", BAND),)),
    (3, "Zuschuss der Gemeinde", False, (("48280", "600.00", BAND),)),
    (4, "Eintritt Frühjahrskonzert", True, (("42010", "1184.00", BAND),)),
    (4, "GEMA Frühjahrskonzert", False, (("68370", "-146.30", BAND),)),
    (5, "Notenkauf für das Sommerprogramm", False, (("68200", "-412.70", BAND),)),
    (6, "Honorar für den Satzprobentag", False, (("63070", "-350.00", BAND),)),
    (
        7,
        "Einnahmen am Sommerfest",
        True,
        (("42051", "1420.00", FESTIVAL), ("42052", "1105.50", FESTIVAL)),
    ),
    (
        7,
        "Einkauf für das Sommerfest",
        True,
        (("52001", "-486.20", FESTIVAL), ("52002", "-391.80", FESTIVAL)),
    ),
    (7, "Zelt und Bühne", False, (("68350", "-420.00", FESTIVAL),)),
    (8, "Unterrichtsgebühren", False, (("42070", "540.00", YOUTH),)),
    (9, "Jugendleiterkurs", False, (("68210", "-190.00", YOUTH),)),
    (10, "Anzeigen im Programmheft", False, (("42110", "330.00", BAND),)),
    (10, "Miete für das Probelokal", False, (("63080", "-1320.00", BAND),)),
    (11, "Überholung der Tuba", False, (("64700", "-268.00", BAND),)),
    (12, "Zinsen", False, (("71100", "6.15", BAND),)),
    (12, "Kontoführung", False, (("68550", "-11.40", BAND),)),
)


def seed_year_before(
    db: Session,
    settings: Settings,
    group: Group,
    year: AccountingFiscalYear,
    bank: tuple[AccountingMoneyAccount, Decimal],
    cash: tuple[AccountingMoneyAccount, Decimal],
    line: Callable[[str, str, str], LineValues],
) -> None:
    """Books a year, locks and closes it.

    :param db: Database session, the caller commits.
    :param settings: Settings of the app.
    :param group: Leading group of the books.
    :param year: The year; the one after it exists already.
    :param bank: Bank account and what lies on it at the end of the year.
    :param cash: Cash box and what lies in it at the end of the year.
    :param line: Builds a line from number, amount and cost center (``BAND``, ``YOUTH`` or
        ``FESTIVAL``).
    """
    sums = {
        in_cash: sum(
            (
                Decimal(amount)
                for _, _, where, lines in ENTRIES
                for _, amount, _ in lines
                if where == in_cash
            ),
            Decimal(0),
        )
        for in_cash in (False, True)
    }
    # The takings of concert and festival went to the bank
    paid_in = sums[True] // 100 * 100
    for (money, closing), moved in ((bank, sums[False] + paid_in), (cash, sums[True] - paid_in)):
        set_opening_balance(db, year, money, closing - moved)
    for month, text, in_cash, lines in ENTRIES:
        total = sum((Decimal(amount) for _, amount, _ in lines), Decimal(0))
        values = EntryValues(
            booked_on=date(year.starts_on.year, month, 15),
            direction=EntryDirection.IN if total > 0 else EntryDirection.OUT,
            amount=abs(total),
            money_account_id=(cash if in_cash else bank)[0].id,
            text=text,
            no_document_reason="Beleg liegt im Ordner des Vorjahres",
            lines=[line(number, amount.lstrip("-"), center) for number, amount, center in lines],
        )
        book_entry(db, group, create_entry(db, group, values))
    values = EntryValues(
        booked_on=year.ends_on,
        direction=EntryDirection.TRANSFER,
        amount=paid_in,
        money_account_id=cash[0].id,
        transfer_money_account_id=bank[0].id,
        text="Bareinnahmen eingezahlt",
        no_document_reason="Umbuchung zwischen eigenen Konten",
    )
    book_entry(db, group, create_entry(db, group, values))
    lock_until(db, settings, group, year.ends_on)
    close_year(db, group, year.id)
