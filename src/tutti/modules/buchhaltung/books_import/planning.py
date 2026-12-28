# SPDX-License-Identifier: AGPL-3.0-or-later
"""Compares the books of another program with those of the club (#1377) and plans the entries.

``analyze`` changes nothing. It says which accounts stand for which, which entries come in and what
stands in the way, and ``writing`` writes exactly that: the ``digest`` of the report the user has
seen has to be the one of the report that is written.

**Balances.** For each year and money account the opening balance plus the movements has to give
the closing balance of the other program, and the next year has to begin with it. What does not
fit is named, and the import goes on only when the user accepts it. A balance somebody entered in
Tutti is never changed.

**Tax.** The rate of a row only counts while the club charges VAT on that day (``setup``). A small
business has no VAT in its books, so the row comes in with its gross amount.
"""

import hashlib
import uuid
from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.i18n import _, format_day, format_money, ngettext
from tutti.models import (
    AccountingCostCenter,
    AccountingFiscalYear,
    AccountingLedgerAccount,
    AccountingMoneyAccount,
    AccountingOpeningBalance,
    EntryDirection,
    FiscalYearStatus,
    LedgerKind,
    Sphere,
    TaxKey,
    VatStatus,
)
from tutti.modules.buchhaltung.books_import.reading import (
    LedgerSource,
    Reading,
    RowSource,
    number_order,
    read_books,
)
from tutti.modules.buchhaltung.entries import MAX_LINES, TEXT_LIMITS
from tutti.modules.buchhaltung.expiry import RETENTION_YEARS
from tutti.modules.buchhaltung.ledger_groups import side_of
from tutti.modules.buchhaltung.setup import settings_of, vat_periods
from tutti.modules.buchhaltung.tax import RULES, ZERO, effective_key, split_amount
from tutti.modules.buchhaltung.years import list_years, movements, next_bounds, year_bounds
from tutti.table_import import Sheet

NEW, SKIP = "new", "skip"
MONEY, LEDGER, CENTER = "money", "ledger", "center"
# Longest name of the other program, it goes into the reason why an entry has no receipt
PROGRAM_LENGTH = 50
# More years than that are a slip in a date, not the books of a club
MAX_YEARS = 50
# From this rate on a row bears the standard rate of its time, below the reduced one
STANDARD_FROM = 10
# Kinds of ledger accounts in Tutti that can stand for a kind of the file
FITTING = {
    LedgerKind.INCOME: (LedgerKind.INCOME, LedgerKind.TRANSIT, LedgerKind.TAX),
    LedgerKind.EXPENSE: (
        LedgerKind.EXPENSE,
        LedgerKind.ASSET,
        LedgerKind.TRANSIT,
        LedgerKind.TAX,
    ),
    LedgerKind.ASSET: (LedgerKind.ASSET, LedgerKind.EXPENSE),
    LedgerKind.TRANSIT: (LedgerKind.TRANSIT,),
    LedgerKind.TAX: (LedgerKind.TAX, LedgerKind.TRANSIT),
}
_COSTS = (LedgerKind.EXPENSE, LedgerKind.ASSET)
# Usual tax key of the income of a sphere, as for a club that charges VAT
_INCOME_KEYS = {
    Sphere.IDEAL: TaxKey.NOT_TAXABLE,
    Sphere.ASSET_MANAGEMENT: TaxKey.EXEMPT,
    Sphere.PURPOSE_BUSINESS: TaxKey.OUTPUT_REDUCED,
    Sphere.COMMERCIAL: TaxKey.OUTPUT_STANDARD,
}


@dataclass(frozen=True)
class BooksOptions:
    """What the user has chosen.

    :ivar program: Name of the other program.
    :ivar targets: By kind and source ``new``, ``skip`` (only cost centers) or an id.
    :ivar archive: Whether new ledger accounts and cost centers are archived afterwards, ``None``
        for the default: when the club has a chart already.
    :ivar accept_differences: Whether balances that do not fit are accepted.
    """

    program: str = ""
    targets: Mapping[tuple[str, str], str] = field(default_factory=dict)
    archive: bool | None = None
    accept_differences: bool = False


@dataclass(frozen=True)
class Choice:
    """An account or cost center of the file and what it stands for.

    :ivar kind: ``money``, ``ledger`` or ``center``.
    :ivar source: Number of the account, name of the cost center.
    :ivar label: What the file calls it.
    :ivar target: ``new``, ``skip`` or an id, empty when nobody has decided.
    :ivar rows: How many rows name it.
    :ivar options: Id and name of what it can stand for.
    :ivar number: Number a new account gets.
    """

    kind: str
    source: str
    label: str
    target: str
    rows: int
    options: tuple[tuple[str, str], ...]
    number: str = ""


@dataclass(frozen=True)
class Span:
    """A fiscal year of the plan.

    :ivar year_id: Id of the year in Tutti, ``None`` for a new one.
    """

    starts_on: date
    ends_on: date
    year_id: uuid.UUID | None = None

    @property
    def label(self) -> str:
        """Names the year by its calendar years.

        :return: ``2004`` or ``2004/05``.
        """
        if self.starts_on.year == self.ends_on.year:
            return str(self.starts_on.year)
        return f"{self.starts_on.year}/{self.ends_on.year % 100:02d}"


@dataclass(frozen=True)
class PlannedLine:
    """A line of a planned entry; ledger account and cost center are those of the file."""

    ledger: str
    center: str
    sphere: Sphere | None
    tax_key: TaxKey
    tax_rate: Decimal
    amount: Decimal
    net_amount: Decimal
    tax_amount: Decimal
    text: str


@dataclass(frozen=True)
class PlannedEntry:
    """An entry to write, in the terms of the file.

    :ivar year: Index of its ``Span``.
    :ivar transfer: Money account of the file it goes to, empty when it is no transfer.
    """

    year: int
    day: date
    document: str
    money: str
    transfer: str
    direction: EntryDirection
    amount: Decimal
    text: str
    counterparty: str
    lines: tuple[PlannedLine, ...]


@dataclass(frozen=True)
class Opening:
    """An opening balance to store.

    :ivar year: Index of its ``Span``.
    :ivar money: Money account of the file, empty for one that only Tutti has.
    :ivar money_id: Id of a money account that only Tutti has.
    """

    year: int
    money: str
    amount: Decimal
    money_id: uuid.UUID | None = None


@dataclass(frozen=True)
class Difference:
    """A balance that does not fit.

    :ivar what: ``opening`` or ``closing``.
    :ivar expected: What the other program says.
    :ivar computed: What follows from the entries.
    """

    year: str
    account: str
    what: str
    expected: Decimal
    computed: Decimal


@dataclass(frozen=True)
class YearRow:
    """What comes into a fiscal year.

    :ivar new: Whether the year is created.
    """

    label: str
    new: bool
    entries: int
    income: Decimal
    expenses: Decimal
    transfers: int


@dataclass
class BooksReport:
    """The workbook against the books.

    :ivar archive: Whether what is new is archived afterwards.
    :ivar problems: Place and reason of what stops the import.
    """

    sheets: tuple[Sheet, ...]
    reading: Reading
    options: BooksOptions
    archive: bool
    choices: list[Choice] = field(default_factory=list)
    spans: list[Span] = field(default_factory=list)
    entries: list[PlannedEntry] = field(default_factory=list)
    openings: list[Opening] = field(default_factory=list)
    differences: list[Difference] = field(default_factory=list)
    problems: list[tuple[str, str]] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)

    def of_kind(self, kind: str) -> list[Choice]:
        """Lists the choices of a kind.

        :param kind: ``money``, ``ledger`` or ``center``.
        :return: The choices in their order.
        """
        return [choice for choice in self.choices if choice.kind == kind]

    @property
    def ready(self) -> bool:
        """Tells whether it can be written.

        :return: ``True`` without a problem and with every difference accepted.
        """
        accepted = not self.differences or self.options.accept_differences
        return bool(self.entries) and not self.problems and accepted

    @property
    def years(self) -> list[YearRow]:
        """Adds up what comes in by fiscal year.

        :return: Every year the import touches, the first one first. Income and expenses count as in
            the annual report: money paid back lowers its side, a transfer is neither.
        """
        entries: dict[int, list[PlannedEntry]] = defaultdict(list)
        sums: dict[tuple[int, EntryDirection | None], Decimal] = defaultdict(lambda: ZERO)
        for entry in self.entries:
            entries[entry.year].append(entry)
            for line in entry.lines:
                side = side_of(self.reading.ledgers[line.ledger].kind)
                sums[entry.year, side] += line.amount if side == entry.direction else -line.amount
        return [
            YearRow(
                label=span.label,
                new=span.year_id is None,
                entries=len(entries[index]),
                income=sums[index, EntryDirection.IN],
                expenses=sums[index, EntryDirection.OUT],
                transfers=sum(e.direction == EntryDirection.TRANSFER for e in entries[index]),
            )
            for index, span in enumerate(self.spans)
            if span.year_id is None or entries[index]
        ]

    @property
    def digest(self) -> str:
        """Identifies what would be written and what the user was told about it.

        :return: SHA-256 as hex.
        """
        content = (
            self.options.program,
            [(c.kind, c.source, c.label, c.target, c.number) for c in self.choices],
            self.spans,
            self.entries,
            self.openings,
            self.differences,
            self.problems,
        )
        return hashlib.sha256(repr(content).encode()).hexdigest()


# ---- choices -----------------------------------------------------------------------------------


def _free_number(source: str, length: int, taken: Collection[str]) -> str:
    """Finds the number of a new ledger account.

    :param source: Number in the other program.
    :param length: Digits the numbers of the club have.
    :param taken: Numbers that are given.
    :return: The old number filled up with zeros, else the next free one after it; empty when all
        are taken.
    """
    digits = "".join(sign for sign in source if sign in "0123456789")[:length]
    number = int((digits or "9").ljust(length, "0"))
    # One more try than there are numbers taken: then one was free, or there is none
    for _attempt in range(len(taken) + 1):
        if f"{number:0{length}d}" not in taken:
            return f"{number:0{length}d}"
        number = (number + 1) % 10**length
    return ""


def _shown(name: str, archived: bool) -> str:
    """Writes the name of a target for the choice.

    :param name: The name.
    :param archived: Whether it is archived.
    :return: The name, with a word about it.
    """
    return _("{name} (archiviert)").format(name=name) if archived else name


class _Chooser:
    """Finds out what the accounts and cost centers of the file stand for."""

    def __init__(self, db: Session, account_id: uuid.UUID, report: BooksReport) -> None:
        """Loads the accounts and cost centers of the club.

        :param db: Database session.
        :param account_id: The account.
        :param report: Gets the choices.
        """
        self.report = report

        def rows[T](model: type[T], *order: object) -> list[T]:
            """Loads the rows of a table that belong to the club.

            :param model: The table.
            :param order: Columns to sort by.
            :return: The rows.
            """
            return list(
                db.scalars(select(model).where(model.account_id == account_id).order_by(*order))
            )

        self.money = {
            str(row.id): row
            for row in rows(AccountingMoneyAccount, AccountingMoneyAccount.name)
            if not row.archived
        }
        every = rows(AccountingLedgerAccount, AccountingLedgerAccount.number)
        self.taken = {row.number for row in every}
        # Archived ones too, the last: an import archives what it creates, and the next part of the
        # same books belongs there
        self.ledgers = {str(row.id): row for row in sorted(every, key=lambda row: row.archived)}
        self.centers = {
            str(row.id): row
            for row in rows(
                AccountingCostCenter, AccountingCostCenter.archived, AccountingCostCenter.name
            )
        }
        self.length = settings_of(db, account_id).account_number_length

    def _add(
        self,
        kind: str,
        source: str,
        label: str,
        count: int,
        options: Mapping[str, str],
        usual: str,
        *,
        skippable: bool = False,
    ) -> str:
        """Adds a choice; what the user sent only counts when the page offers it.

        :param kind: ``money``, ``ledger`` or ``center``.
        :param source: Key in the file.
        :param label: Name in the file.
        :param count: How many rows name it.
        :param options: Name by id.
        :param usual: Target while the user has chosen nothing.
        :param skippable: Whether it may be left out.
        :return: The target.
        """
        wanted = self.report.options.targets.get((kind, source))
        # Only a money account may stay open, that stops the import
        known = (
            wanted in options
            or wanted == NEW
            or (kind == MONEY and wanted == "")
            or (skippable and wanted == SKIP)
        )
        target = wanted if wanted is not None and known else usual
        number = ""
        if target == NEW and kind != CENTER:
            number = _free_number(source, self.length, self.taken)
            self.taken.add(number)
            if not number:
                self.report.problems.append(
                    (f"{source} {label}", _("Im Kontenplan ist keine Nummer mehr frei."))
                )
        self.report.choices.append(
            Choice(kind, source, label, target, count, tuple(options.items()), number)
        )
        return target

    def choose_money(self, counts: Counter[str]) -> None:
        """Assigns the money accounts, each to one of its own.

        :param counts: How many rows name an account.
        """
        options = {key: row.name for key, row in self.money.items()}
        names = {row.name.casefold(): key for key, row in self.money.items()}
        used: set[str] = set()
        for number, source in sorted(
            self.report.reading.money.items(), key=lambda item: number_order(item[0])
        ):
            # With money accounts of its own the club has to say which one it is
            usual = names.get(source.name.casefold(), "" if self.money else NEW)
            target = self._add(
                MONEY, number, source.name, counts[number], options, "" if usual in used else usual
            )
            place = f"{number} {source.name}"
            if not target:
                self.report.problems.append(
                    (place, _("Bitte wähle, für welches Geldkonto das steht."))
                )
            elif target != NEW and target in used:
                self.report.problems.append(
                    (
                        place,
                        _("„{name}“ ist schon für ein anderes Konto gewählt.").format(
                            name=options[target]
                        ),
                    )
                )
            if target != NEW:
                used.add(target)

    def choose_ledgers(self, counts: Counter[str]) -> None:
        """Assigns the ledger accounts; several may go to the same one.

        :param counts: How many rows name an account; one without rows is left out.
        """
        for number, source in sorted(
            self.report.reading.ledgers.items(), key=lambda item: number_order(item[0])
        ):
            if not counts[number]:
                continue
            fitting = {
                key: row for key, row in self.ledgers.items() if row.kind in FITTING[source.kind]
            }
            usual = next(
                (
                    key
                    for key, row in fitting.items()
                    if row.kind == source.kind and row.name.casefold() == source.name.casefold()
                ),
                NEW,
            )
            options = {
                key: _shown(f"{row.number} {row.name}", row.archived)
                for key, row in fitting.items()
            }
            self._add(LEDGER, number, source.name, counts[number], options, usual)

    def choose_centers(self, rows: Sequence[RowSource]) -> None:
        """Assigns the cost centers by name.

        :param rows: The rows; capital and small letters are the same name.
        """
        counts = Counter(row.center.casefold() for row in rows if row.center)
        names: dict[str, str] = {}
        for row in rows:
            names.setdefault(row.center.casefold(), row.center)
        options = {key: _shown(row.name, row.archived) for key, row in self.centers.items()}
        known: dict[str, str] = {}
        for key, row in self.centers.items():
            known.setdefault(row.name.casefold(), key)
        for key in sorted(counts):
            usual = known.get(key, NEW)
            self._add(CENTER, key, names[key], counts[key], options, usual, skippable=True)


# ---- fiscal years ------------------------------------------------------------------------------


def _plan_years(
    report: BooksReport, years: Sequence[AccountingFiscalYear], month: int, locked: date | None
) -> None:
    """Finds the fiscal years of the file and those needed to leave no gap.

    :param report: Gets the years, the first one first, and what stands in the way.
    :param years: Fiscal years of the club, the newest first.
    :param month: Month a fiscal year starts with.
    :param locked: Last locked day.
    """
    days = [row.day for row in report.reading.rows]
    days += [date(balance.year, month, 1) for balance in report.reading.balances]
    if not days:
        return
    first, last = min(days), max(days)
    place = _("Geschäftsjahre")
    if last.year - first.year >= MAX_YEARS:
        reason = _(
            "Die Daten reichen vom {first} bis zum {last}. Bitte prüfe das erste und letzte."
        )
        report.problems.append(
            (place, reason.format(first=format_day(first), last=format_day(last)))
        )
        return
    spans = [Span(year.starts_on, year.ends_on, year.id) for year in reversed(years)]
    if not spans:
        spans = [Span(*year_bounds(month, first.year - (first.month < month)))]
    while first < spans[0].starts_on:
        begin = spans[0].starts_on
        if begin != date(begin.year, month, 1):
            reason = _(
                "Das erste Geschäftsjahr in Tutti beginnt am {day}. Davor lässt sich kein volles "
                "Jahr anlegen."
            )
            report.problems.append((place, reason.format(day=format_day(begin))))
            return
        spans.insert(0, Span(*year_bounds(month, begin.year - 1)))
    while last > spans[-1].ends_on:
        spans.append(Span(*next_bounds(month, spans[-1])))
    report.spans = spans
    _check_years(report, {year.id: year for year in years}, locked)


def _check_years(
    report: BooksReport, years: Mapping[uuid.UUID, AccountingFiscalYear], locked: date | None
) -> None:
    """Refuses years nothing may come into and tells about those only created to leave no gap.

    :param report: The report with its years.
    :param years: Fiscal years of the club by id.
    :param locked: Last locked day.
    """
    named = {_year_of(report.spans, row.day) for row in report.reading.rows}
    empty = []
    for index, span in enumerate(report.spans):
        year = years.get(span.year_id) if span.year_id else None
        place = _("Geschäftsjahr {name}").format(name=year.name if year else span.label)
        if year is None:
            if index not in named:
                empty.append(span.label)
            # A year before the first one changes what the locked months started with
            if locked is not None and span.starts_on <= locked:
                reason = _("Bis zum {day} ist alles festgeschrieben.").format(
                    day=format_day(locked)
                )
                report.problems.append((place, reason))
        elif index in named:
            if year.status != FiscalYearStatus.OPEN:
                report.problems.append((place, _("Es ist abgeschlossen.")))
            elif locked is not None and span.starts_on <= locked:
                report.problems.append(
                    (
                        place,
                        _("Bis zum {day} ist alles festgeschrieben.").format(
                            day=format_day(locked)
                        ),
                    )
                )
            elif year.last_number:
                report.problems.append(
                    (place, _("Darin ist schon gebucht. Übernommen wird nur in leere Jahre."))
                )
    if empty:
        report.notices.append(
            _("Diese Jahre entstehen ohne Buchungen, damit keine Lücke bleibt: {years}").format(
                years=", ".join(empty)
            )
        )


def _year_of(spans: Sequence[Span], day: date) -> int:
    """Finds the fiscal year of a day.

    :param spans: Years without a gap that hold the day.
    :param day: The day.
    :return: Its index.
    """
    return next(index for index, span in enumerate(spans) if day <= span.ends_on)


# ---- entries -----------------------------------------------------------------------------------


class _Refused(ValueError):  # noqa: N818  (never leaves this file)
    """Rows that make no entry; the message is meant for the user."""


def usual_key(kind: LedgerKind, sphere: Sphere | None) -> TaxKey:
    """Finds the usual tax key of a new ledger account.

    :param kind: Its kind.
    :param sphere: Its sphere.
    :return: The key as for a club that charges VAT, ``effective_key`` turns it into the right one.
    """
    if kind in _COSTS:
        return TaxKey.NO_INPUT_TAX
    if kind == LedgerKind.INCOME and sphere is not None:
        return _INCOME_KEYS[sphere]
    return TaxKey.NOT_TAXABLE


class _Planner:
    """Turns the rows into entries."""

    def __init__(
        self,
        report: BooksReport,
        ledgers: Mapping[str, AccountingLedgerAccount],
        periods: Sequence[tuple[date, VatStatus]],
    ) -> None:
        """Remembers what the ledger accounts stand for.

        :param report: The report with choices and years; gets the entries.
        :param ledgers: Ledger accounts of the club by id.
        :param periods: First day and VAT status, the newest first.
        """
        self.report = report
        self.targets = {
            choice.source: ledgers.get(choice.target) for choice in report.of_kind(LEDGER)
        }
        self.skipped = {c.source for c in report.of_kind(CENTER) if c.target == SKIP}
        self.periods = periods
        self.without_sphere: Counter[str] = Counter()
        self.without_tax = 0

    def _tax(
        self, row: RowSource, source: LedgerSource, sphere: Sphere | None
    ) -> tuple[TaxKey, Decimal]:
        """Finds tax key and rate of a row.

        :param row: The row.
        :param source: Its ledger account in the file.
        :param sphere: Its sphere.
        :return: Key and rate in percent.
        """
        status = next(
            (status for start, status in self.periods if start <= row.day),
            VatStatus.SMALL_BUSINESS,
        )
        target = self.targets[row.ledger]
        kind = target.kind if target is not None else source.kind
        key = target.default_tax_key if target is not None else usual_key(kind, sphere)
        if row.tax_rate and kind not in (LedgerKind.TRANSIT, LedgerKind.TAX):
            if status == VatStatus.STANDARD:
                standard = row.tax_rate > STANDARD_FROM
                if kind in _COSTS:
                    key = TaxKey.INPUT_STANDARD if standard else TaxKey.INPUT_REDUCED
                else:
                    key = TaxKey.OUTPUT_STANDARD if standard else TaxKey.OUTPUT_REDUCED
                return key, row.tax_rate
            self.without_tax += 1
        key = effective_key(key, kind, status)
        if RULES[key].rate is not None:
            # The file says there is no VAT, whatever is usual for the account
            key = TaxKey.NO_INPUT_TAX if kind in _COSTS else TaxKey.EXEMPT
        return key, ZERO

    def _line(self, row: RowSource, sign: int) -> PlannedLine:
        """Plans the line of a row.

        :param row: A row with a ledger account.
        :param sign: 1 for income, -1 for an expense.
        :return: The line.
        """
        source, target = self.report.reading.ledgers[row.ledger], self.targets[row.ledger]
        sphere = row.sphere or source.sphere or (target.sphere if target is not None else None)
        kind = target.kind if target is not None else source.kind
        if sphere is None and kind not in (LedgerKind.TRANSIT, LedgerKind.TAX):
            self.without_sphere[row.ledger] += 1
        key, rate = self._tax(row, source, sphere)
        amount = sign * row.amount
        net_amount, tax_amount = split_amount(amount, key, rate)
        center = row.center.casefold()
        return PlannedLine(
            ledger=row.ledger,
            center="" if center in self.skipped else center,
            sphere=sphere,
            tax_key=key,
            tax_rate=rate,
            amount=amount,
            net_amount=net_amount,
            tax_amount=tax_amount,
            text=row.remark,
        )

    def _entry(self, year: int, rows: Sequence[RowSource]) -> PlannedEntry:
        """Plans an entry with ledger accounts.

        :param year: Index of its year.
        :param rows: Its rows, they do not add up to 0.
        :return: The entry.
        :raises _Refused: When it has too many lines or too long texts.
        """
        if len(rows) > MAX_LINES:
            raise _Refused(_("Eine Buchung hat höchstens {max} Zeilen.").format(max=MAX_LINES))
        total = sum((row.amount for row in rows), ZERO)
        sign = 1 if total > 0 else -1
        return PlannedEntry(
            year=year,
            day=rows[0].day,
            document=rows[0].document,
            money=rows[0].money,
            transfer="",
            direction=EntryDirection.IN if total > 0 else EntryDirection.OUT,
            amount=abs(total),
            text=_joined("; ", (row.text for row in rows), "text"),
            counterparty=_joined(", ", (row.counterparty for row in rows), "counterparty"),
            lines=tuple(self._line(row, sign) for row in rows),
        )

    def _transfer(self, year: int, row: RowSource) -> PlannedEntry:
        """Plans a transfer; it has no lines, so its remark goes into the text.

        :param year: Index of its year.
        :param row: The row.
        :return: The entry, from the account the money leaves.
        :raises _Refused: When the text is too long.
        """
        source, target = row.money, row.transfer
        if row.amount > 0:
            source, target = target, source
        return PlannedEntry(
            year=year,
            day=row.day,
            document=row.document,
            money=source,
            transfer=target,
            direction=EntryDirection.TRANSFER,
            amount=abs(row.amount),
            text=_joined("; ", (row.text, row.remark), "text"),
            counterparty=row.counterparty,
            lines=(),
        )

    def _of_document(self, year: int, rows: Sequence[RowSource]) -> list[PlannedEntry]:
        """Plans the entries of one document.

        :param year: Index of its year.
        :param rows: Its rows.
        :return: Each transfer on its own and one entry for the rest. Tutti has no entry over 0
            euros, so rows that cancel each other out become one entry each.
        :raises _Refused: When the rows make no entry.
        """
        entries = [self._transfer(year, row) for row in rows if row.transfer]
        parts = [row for row in rows if not row.transfer]
        if parts and sum(row.amount for row in parts):
            entries.append(self._entry(year, parts))
        else:
            entries += [self._entry(year, [row]) for row in parts]
        return entries

    def plan(self) -> None:
        """Plans every entry in the order of the file, so that its numbers follow the old ones."""
        report = self.report
        documents: dict[tuple[object, ...], list[RowSource]] = {}
        for index, row in enumerate(report.reading.rows):
            year = _year_of(report.spans, row.day)
            # Without a number a row stands for itself. Other programs count per account
            own = row.document or index
            documents.setdefault((year, own, row.day, row.money), []).append(row)
        entries = []
        for (year, *_rest), rows in documents.items():
            try:
                entries += self._of_document(year, rows)
            except _Refused as error:
                report.problems.append((rows[0].source, str(error)))
        report.entries = entries
        for number, count in self.without_sphere.items():
            report.problems.append(
                (
                    f"{number} {report.reading.ledgers[number].name}",
                    ngettext(
                        "Für {num} Zeile fehlt der Bereich. Trage ihn in der Datei ein oder wähle "
                        "ein Sachkonto, das einen hat.",
                        "Für {num} Zeilen fehlt der Bereich. Trage ihn in der Datei ein oder wähle "
                        "ein Sachkonto, das einen hat.",
                        count,
                    ).format(num=count),
                )
            )
        if self.without_tax:
            report.notices.append(
                ngettext(
                    "{num} Zeile hat in der Datei einen Steuersatz und kommt mit dem Bruttobetrag "
                    "ohne Umsatzsteuer, weil der Verein an dem Tag in Tutti Kleinunternehmer ist. "
                    "War er es nicht, trage zuerst den Umsatzsteuerstatus dieser Jahre ein.",
                    "{num} Zeilen haben in der Datei einen Steuersatz und kommen mit dem "
                    "Bruttobetrag ohne Umsatzsteuer, weil der Verein an den Tagen in Tutti "
                    "Kleinunternehmer ist. War er es nicht, trage zuerst den Umsatzsteuerstatus "
                    "dieser Jahre ein.",
                    self.without_tax,
                ).format(num=self.without_tax)
            )


def _joined(separator: str, texts: Iterable[str], field_name: str) -> str:
    """Joins the different texts of the rows of an entry.

    :param separator: What stands between them.
    :param texts: The texts.
    :param field_name: Key of ``TEXT_LIMITS``.
    :return: Each text once.
    :raises _Refused: When the result is too long.
    """
    joined = separator.join(dict.fromkeys(filter(None, texts)))
    if len(joined) > TEXT_LIMITS[field_name]:
        raise _Refused(_("Die Texte dieses Belegs sind zusammen zu lang."))
    return joined


# ---- balances ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Stored:
    """What Tutti knows about the balances of its money accounts.

    :ivar openings: Entered opening balances by year and id of the money account.
    :ivar moved: Movements by year and id of the money account.
    :ivar fixed: Years whose opening balances cannot be changed any more.
    :ivar others: Money accounts in use the file does not name.
    """

    openings: Mapping[tuple[uuid.UUID, str], Decimal]
    moved: Mapping[tuple[uuid.UUID, str], Decimal]
    fixed: Collection[uuid.UUID]
    others: Sequence[uuid.UUID]


def _stored(
    db: Session, account_id: uuid.UUID, report: BooksReport, money: Collection[str]
) -> _Stored:
    """Reads the balances Tutti has.

    :param db: Database session.
    :param account_id: The account.
    :param report: The report with its choices.
    :param money: Ids of the money accounts in use.
    :return: The balances.
    """
    locked = settings_of(db, account_id).locked_until
    years = list_years(db, account_id)
    chosen = {choice.target for choice in report.of_kind(MONEY)}
    return _Stored(
        openings={
            (row.fiscal_year_id, str(row.money_account_id)): row.amount
            for row in db.scalars(
                select(AccountingOpeningBalance).where(
                    AccountingOpeningBalance.account_id == account_id
                )
            )
        },
        moved={
            (year.id, str(money_id)): amount
            for year in years
            if year.last_number
            for money_id, amount in movements(db, year).items()
        },
        fixed={
            year.id
            for year in years
            if year.status != FiscalYearStatus.OPEN
            or (locked is not None and year.starts_on <= locked)
        },
        others=[uuid.UUID(key) for key in money if key not in chosen],
    )


def _check_balances(report: BooksReport, stored: _Stored) -> None:
    """Computes the balances through all years and compares them with those of the file.

    :param report: The report with years and entries; gets opening balances and differences.
    :param stored: What Tutti has.
    """
    moved: dict[tuple[int, str], Decimal] = defaultdict(lambda: ZERO)
    for entry in report.entries:
        sign = 1 if entry.direction == EntryDirection.IN else -1
        moved[entry.year, entry.money] += sign * entry.amount
        if entry.transfer:
            moved[entry.year, entry.transfer] += entry.amount
    # The first of two years that begin in the same calendar year
    begins = {span.starts_on.year: index for index, span in reversed(list(enumerate(report.spans)))}
    told = {}
    for row in report.reading.balances:
        if row.year in begins:
            told[begins[row.year], row.money] = (row.opening, row.closing)
        else:
            # After the first month of the fiscal year was changed
            report.problems.append(
                (
                    _("Anfangsbestände {year}").format(year=row.year),
                    _("In diesem Jahr beginnt kein Geschäftsjahr."),
                )
            )
    named = {entry.year for entry in report.entries} | {year for year, _money in told}
    for choice in report.of_kind(MONEY):
        _check_account(report, stored, choice, told, moved, (min(named), max(named)))
    if report.spans[0].year_id is None:
        # The first year needs a balance for every money account in use
        report.openings += [Opening(0, "", ZERO, money_id) for money_id in stored.others]


def _check_account(
    report: BooksReport,
    stored: _Stored,
    choice: Choice,
    told: Mapping[tuple[int, str], tuple[Decimal, Decimal | None]],
    moved: Mapping[tuple[int, str], Decimal],
    named: tuple[int, int],
) -> None:
    """Computes the balances of one money account.

    :param report: The report; gets opening balances, differences and notices.
    :param stored: What Tutti has.
    :param choice: The money account.
    :param told: Opening and closing balance of the file by year and account.
    :param moved: Planned movements by year and account.
    :param named: First and last year of the file.
    """
    place = f"{choice.source} {choice.label}"
    # What the entries give, and what the other program goes on with
    computed = expected = ZERO
    for index, span in enumerate(report.spans):
        key = (span.year_id, choice.target)
        entered = stored.openings.get(key) if span.year_id else None
        if index > named[1]:
            if entered is not None and entered != computed:
                text = _(
                    "„{account}“ beginnt das Jahr {year} in Tutti mit {entered}, die übernommenen "
                    "Buchungen ergeben {computed}. Der eingetragene Bestand bleibt."
                )
                report.notices.append(
                    text.format(
                        account=place,
                        year=span.label,
                        entered=format_money(entered),
                        computed=format_money(computed),
                    )
                )
            if entered is not None or span.year_id is not None:
                return
            continue
        opening, closing = told.get((index, choice.source), (None, None))
        wanted = expected if entered is None else entered
        # What an account held before the first year of the file is new to Tutti
        known = entered is not None or index > named[0] or (index > 0 and choice.target != NEW)
        if opening is not None and opening != wanted and known:
            report.differences.append(Difference(span.label, place, "opening", opening, wanted))
        if entered is None and span.year_id not in stored.fixed:
            if index == 0 or (opening is not None and opening != computed):
                report.openings.append(Opening(index, choice.source, opening or ZERO))
            computed = computed if opening is None else opening
        elif entered is not None:
            computed = entered
        computed += moved[index, choice.source] + stored.moved.get(key, ZERO)
        if closing is not None and closing != computed:
            report.differences.append(Difference(span.label, place, "closing", closing, computed))
        expected = computed if closing is None else closing


# ---- the report --------------------------------------------------------------------------------


def analyze(
    db: Session, account_id: uuid.UUID, sheets: Sequence[Sheet], options: BooksOptions
) -> BooksReport:
    """Compares the workbook with the books and plans what would be written.

    :param db: Database session; nothing is written but the default settings of new books.
    :param account_id: The account.
    :param sheets: The workbook.
    :param options: The choices of the user.
    :return: The report.
    :raises ImportFileError: When a needed sheet or column is missing.
    """
    reading = read_books(sheets)
    settings = settings_of(db, account_id)
    report = BooksReport(tuple(sheets), reading, options, archive=False)
    report.problems += reading.problems
    report.notices += reading.notices
    chooser = _Chooser(db, account_id, report)
    report.archive = options.archive if options.archive is not None else bool(chooser.taken)
    rows = reading.rows
    chooser.choose_money(
        Counter(row.money for row in rows) + Counter(row.transfer for row in rows if row.transfer)
    )
    chooser.choose_ledgers(Counter(row.ledger for row in rows if row.ledger))
    chooser.choose_centers(rows)
    if not rows:
        report.problems.append((_("Buchungen"), _("Die Datei enthält keine Buchung.")))
    if reading.problems or not rows:
        # Balances of half a file would only confuse
        return report
    years = list_years(db, account_id)
    _plan_years(report, years, settings.fiscal_year_start_month, settings.locked_until)
    if not report.spans:
        return report
    periods = [(period.valid_from, period.status) for period in vat_periods(db, account_id)]
    _Planner(report, chooser.ledgers, periods).plan()
    if report.entries:
        _check_balances(report, _stored(db, account_id, report, chooser.money))
    _tell_expired(report)
    return report


def _tell_expired(report: BooksReport) -> None:
    """Tells which years nobody has to keep any more.

    :param report: The report with its years.
    """
    old = [
        span.label
        for span in report.spans
        if span.year_id is None and span.ends_on.year + RETENTION_YEARS < today().year
    ]
    if old:
        report.notices.append(
            _(
                "Diese Jahre müsst ihr nicht mehr aufbewahren: {years}. Wenn ihr sie nicht "
                "braucht, lasst sie in der Datei weg."
            ).format(years=", ".join(old) if len(old) < 3 else f"{old[0]} – {old[-1]}")
        )
