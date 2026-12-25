# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tax keys of a line and the values of the tax law by year (#692, #693).

**Tax keys.** A line does not only say "7 %" but why it is taxed or not (``TaxKey``): a membership
fee is not taxable at all, a lesson is exempt, a concert of a small business is a turnover without
VAT. The cases count differently for the limit of the small business and in a later VAT return, so
``RULES`` holds the properties of each key once. Which keys a user may choose depends on the VAT
status of the day (``keys_for``); the default comes from the ledger account and is translated by
``effective_key``, so a small business never has to think about it.

**Values.** Limits, allowances and rates change with the law. They live as data by year in
``tax_values.toml``, never as constants in the code. ``tax_values`` returns the values of a year or
the last known ones before it, marked with ``known=False`` for a hint on the page.

The rate of a line is stored with it, a later change of the law or of the file touches no entry.
"""

import tomllib
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from functools import cache
from importlib.resources import files
from typing import Literal

from tutti.i18n import N_
from tutti.models import LedgerKind, TaxKey, VatStatus

CENT = Decimal("0.01")
ZERO = Decimal("0.00")
Rate = Literal["reduced", "standard"]


@dataclass(frozen=True)
class TaxRule:
    """Properties of a tax key.

    :param label: German name, marked with ``N_``.
    :param kinds: Kinds of ledger accounts the key fits.
    :param rate: Which rate of the year applies, ``None`` without VAT.
    :param counts_to_turnover: Whether the income counts to the total turnover that decides about
        the small business (§ 19 Abs. 2 UStG).
    :param on_top: The tax is not part of the amount, the club owes it itself (§ 13b UStG).
    :param statuses: VAT statuses in which the key may be chosen.
    :param datev: Tax key of DATEV (BU-Schlüssel) for an account without an automatic function, see
        ``datev_key``.
    """

    label: str
    kinds: frozenset[LedgerKind]
    rate: Rate | None = None
    counts_to_turnover: bool = False
    on_top: bool = False
    statuses: frozenset[VatStatus] = frozenset(VatStatus)
    datev: str = ""


_INCOME = frozenset({LedgerKind.INCOME})
_COSTS = frozenset({LedgerKind.EXPENSE, LedgerKind.ASSET})
_STANDARD = frozenset({VatStatus.STANDARD})

RULES: dict[TaxKey, TaxRule] = {
    # Membership fees, donations, grants; also money that is neither income nor cost
    TaxKey.NOT_TAXABLE: TaxRule(
        N_("Nicht steuerbar"), _INCOME | {LedgerKind.TRANSIT, LedgerKind.TAX}
    ),
    # § 4 Nr. 11 to 29 UStG and the like: lessons, events of a non-profit club, letting
    TaxKey.EXEMPT: TaxRule(N_("Steuerfrei (§ 4 UStG)"), _INCOME),
    # § 4 UStG, but part of the total turnover, e.g. a sale of land that is no side business
    TaxKey.EXEMPT_COUNTING: TaxRule(
        N_("Steuerfrei (§ 4 UStG), zählt zum Gesamtumsatz"), _INCOME, counts_to_turnover=True
    ),
    TaxKey.SMALL_BUSINESS: TaxRule(
        N_("Umsatz als Kleinunternehmer (§ 19 UStG)"),
        _INCOME,
        counts_to_turnover=True,
        statuses=frozenset({VatStatus.SMALL_BUSINESS}),
    ),
    TaxKey.OUTPUT_REDUCED: TaxRule(
        N_("Umsatzsteuer ermäßigt"),
        _INCOME,
        "reduced",
        counts_to_turnover=True,
        statuses=_STANDARD,
        datev="2",
    ),
    TaxKey.OUTPUT_STANDARD: TaxRule(
        N_("Umsatzsteuer"),
        _INCOME,
        "standard",
        counts_to_turnover=True,
        statuses=_STANDARD,
        datev="3",
    ),
    TaxKey.INPUT_REDUCED: TaxRule(
        N_("Vorsteuer ermäßigt"), _COSTS, "reduced", statuses=_STANDARD, datev="8"
    ),
    TaxKey.INPUT_STANDARD: TaxRule(
        N_("Vorsteuer"), _COSTS, "standard", statuses=_STANDARD, datev="9"
    ),
    # The club owes the tax of an invoice from abroad, a small business as well
    TaxKey.REVERSE_CHARGE: TaxRule(
        N_("Reverse-Charge (§ 13b UStG)"), _COSTS, "standard", on_top=True, datev="94"
    ),
    TaxKey.NO_INPUT_TAX: TaxRule(N_("Ausgabe ohne Vorsteuerabzug"), _COSTS),
}


def datev_key(key: TaxKey, status: VatStatus) -> str:
    """Finds the tax key of DATEV for a line.

    :param key: Tax key of the line.
    :param status: VAT status on the day of the service.
    :return: BU-Schlüssel, empty when the line needs none. A small business cannot deduct the tax
        it owes itself, which is a key of its own (footnote 21 of the SKR 42).
    """
    if key == TaxKey.REVERSE_CHARGE and status == VatStatus.SMALL_BUSINESS:
        return "95"
    return RULES[key].datev


@dataclass(frozen=True)
class TaxValues:
    """Limits, allowances and rates of a year; the meaning is explained in ``tax_values.toml``.

    :param year: The year asked for.
    :param source_year: The year the values come from.
    """

    year: int
    source_year: int
    small_business_previous: Decimal
    small_business_current: Decimal
    commercial_limit: Decimal
    commercial_allowance: Decimal
    low_value_asset: Decimal
    simplified_donation_limit: Decimal
    rate_reduced: Decimal
    rate_standard: Decimal

    @property
    def known(self) -> bool:
        """Tells whether the file has an entry of its own for the year.

        :return: ``False`` when the values of another year stand in.
        """
        return self.year == self.source_year


@cache
def _tables() -> dict[int, dict[str, Decimal]]:
    """Reads the file with the values once.

    :return: Values by year.
    """
    text = files("tutti.modules.buchhaltung").joinpath("tax_values.toml").read_text("utf-8")
    return {
        int(year): {key: Decimal(str(value)) for key, value in table.items()}
        for year, table in tomllib.loads(text).items()
    }


def tax_values(year: int) -> TaxValues:
    """Looks up the values of a year.

    :param year: Calendar year.
    :return: Its values, else those of the last known year before it, else of the first one.
    """
    tables = _tables()
    source = max((known for known in tables if known <= year), default=min(tables))
    return TaxValues(year=year, source_year=source, **tables[source])


def may_be_asset(amount: Decimal, day: date) -> bool:
    """Tells whether a purchase is too dear to be written off at once (#697).

    The limit is a net amount, but how much tax an invoice holds is not known here; one from a
    private person or a small business holds none. So the amount itself counts: the hint may come
    for a purchase just below the limit, it never misses one above it.

    :param amount: Amount of the invoice, gross.
    :param day: Day of the purchase.
    :return: Whether somebody should think about a fixed asset.
    """
    return amount > tax_values(day.year).low_value_asset


def rate_of(key: TaxKey, day: date) -> Decimal:
    """Finds the rate of a key on the day of the service.

    :param key: Tax key.
    :param day: Day of the service or of the document.
    :return: Rate in percent, zero without VAT.
    """
    rate = RULES[key].rate
    if rate is None:
        return ZERO
    values = tax_values(day.year)
    return values.rate_reduced if rate == "reduced" else values.rate_standard


def split_amount(amount: Decimal, key: TaxKey, rate: Decimal) -> tuple[Decimal, Decimal]:
    """Splits the amount of a line into net and tax, to the cent.

    :param amount: Amount of the line, gross; what was paid.
    :param key: Tax key.
    :param rate: Rate in percent.
    :return: Net amount and tax. They add up to the amount, except for a key whose tax comes on
        top: there the net amount is the amount and the tax is what the club owes in addition.
    """
    if RULES[key].on_top:
        return amount, (amount * rate / 100).quantize(CENT, ROUND_HALF_UP)
    net = (amount / (1 + rate / 100)).quantize(CENT, ROUND_HALF_UP)
    return net, amount - net


def keys_for(kind: LedgerKind, status: VatStatus) -> list[TaxKey]:
    """Lists the keys a user may choose for a line.

    :param kind: Kind of the ledger account.
    :param status: VAT status on the day.
    :return: Keys in the order of ``RULES``.
    """
    return [key for key, rule in RULES.items() if kind in rule.kinds and status in rule.statuses]


def effective_key(key: TaxKey | None, kind: LedgerKind, status: VatStatus) -> TaxKey:
    """Turns the usual key of a ledger account into the one that applies on the day.

    :param key: Default key of the account, may be missing.
    :param kind: Kind of the account.
    :param status: VAT status on the day.
    :return: The key itself when it is allowed. A small business gets the matching key without
        VAT, and an account without a usable default the harmless one of its kind.
    """
    allowed = keys_for(kind, status)
    if key in allowed:
        return key
    if kind == LedgerKind.INCOME and key is not None:
        # The account usually bears VAT, so its income is a turnover also without it
        return (
            TaxKey.SMALL_BUSINESS if status == VatStatus.SMALL_BUSINESS else TaxKey.OUTPUT_STANDARD
        )
    return TaxKey.NO_INPUT_TAX if kind in _COSTS else TaxKey.NOT_TAXABLE
