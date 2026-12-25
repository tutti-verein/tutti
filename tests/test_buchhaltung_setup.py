# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for what the books need before the first entry (#692)."""

from datetime import date
from decimal import Decimal

import pytest
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.accounting_helpers import Books, make_books
from tests.factories import make_group, make_project, make_user
from tutti import data_crypto
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.models import (
    AccountingLedgerAccount,
    CostCenterKind,
    LedgerKind,
    MoneyAccountKind,
    Sphere,
    TaxKey,
    VatStatus,
)
from tutti.modules.buchhaltung.charts import SKR42, chart_accounts
from tutti.modules.buchhaltung.cost_centers import create_cost_center
from tutti.modules.buchhaltung.errors import AccountingError
from tutti.modules.buchhaltung.ledgers import create_ledger_account, load_chart
from tutti.modules.buchhaltung.money_accounts import create_money_account
from tutti.modules.buchhaltung.setup import set_vat_status, settings_of, vat_status_on
from tutti.modules.buchhaltung.tax import (
    RULES,
    effective_key,
    keys_for,
    rate_of,
    split_amount,
    tax_values,
)
from tutti.modules.buchhaltung.years import create_fiscal_year, set_opening_balance

IBAN = "DE89 3704 0044 0532 0130 00"


@pytest.fixture
def books(db_session: Session, settings: Settings) -> Books:
    """Creates the books of a club, with a key for the bank data.

    :param db_session: Database session of the test.
    :param settings: Settings of the test.
    :return: The books.
    """
    settings.data_encryption_key = SecretStr(data_crypto.new_key())
    return make_books(db_session, settings)


# --- values of the law


def test_the_limit_of_the_commercial_activities_rises_in_2026() -> None:
    """45,000 euros until 2025 and 50,000 euros from 2026 (§ 64 Abs. 3 AO)."""
    assert tax_values(2025).commercial_limit == 45000
    assert tax_values(2026).commercial_limit == 50000


def test_a_year_without_values_uses_the_last_known_one_and_says_so() -> None:
    """A page can tell the user that the values of the year are not known yet."""
    known, later, earlier = tax_values(2026), tax_values(2040), tax_values(2001)

    assert known.known and not later.known and not earlier.known
    assert later.commercial_limit == known.commercial_limit
    assert later.source_year <= 2040 and earlier.source_year == 2025


@pytest.mark.parametrize("key", list(TaxKey))
def test_net_and_tax_add_up_to_the_amount(key: TaxKey) -> None:
    """Rounding never loses a cent; only reverse charge comes on top."""
    rate = rate_of(key, date(2026, 5, 4))
    for cents in (1, 99, 1234, 9999, -250):
        amount = Decimal(cents) / 100
        net, tax = split_amount(amount, key, rate)
        assert net == amount if RULES[key].on_top else net + tax == amount


def test_every_ledger_kind_has_a_key_in_both_statuses() -> None:
    """No account but one for money leaves the user without a choice, defaults are allowed ones."""
    for kind in set(LedgerKind) - {LedgerKind.MONEY}:
        for status in VatStatus:
            assert keys_for(kind, status)
            for key in (None, *TaxKey):
                assert effective_key(key, kind, status) in keys_for(kind, status)


def test_the_small_business_hides_only_the_rates() -> None:
    """Reverse charge and the exemptions stay, the keys with 7 and 19 percent go."""
    hidden = {
        key
        for kind in LedgerKind
        for key in set(keys_for(kind, VatStatus.STANDARD))
        - set(keys_for(kind, VatStatus.SMALL_BUSINESS))
    }

    assert hidden == {
        TaxKey.OUTPUT_REDUCED,
        TaxKey.OUTPUT_STANDARD,
        TaxKey.INPUT_REDUCED,
        TaxKey.INPUT_STANDARD,
    }


def test_the_vat_status_changes_on_its_day(books: Books) -> None:
    """Without an entry a club is a small business, a second one on the same day replaces it."""
    account_id = books.group.account_id
    assert vat_status_on(books.db, account_id, date(2026, 1, 1)) == VatStatus.SMALL_BUSINESS

    set_vat_status(books.db, account_id, VatStatus.STANDARD, date(2026, 7, 1))
    assert vat_status_on(books.db, account_id, date(2026, 6, 30)) == VatStatus.SMALL_BUSINESS
    assert vat_status_on(books.db, account_id, date(2026, 7, 1)) == VatStatus.STANDARD

    set_vat_status(books.db, account_id, VatStatus.SMALL_BUSINESS, date(2026, 7, 1))
    assert vat_status_on(books.db, account_id, date(2027, 1, 1)) == VatStatus.SMALL_BUSINESS


# --- chart


def test_the_shipped_chart_is_consistent() -> None:
    """Unique five-digit numbers, a sphere where one is needed and only fitting tax keys."""
    accounts = chart_accounts(SKR42)

    assert len({account.number for account in accounts}) == len(accounts)
    for account in accounts:
        assert len(account.number) == 5 and account.number.isdigit() and account.name
        if account.kind in (LedgerKind.INCOME, LedgerKind.EXPENSE, LedgerKind.ASSET):
            assert account.sphere is not None, account.number
        if account.kind in (LedgerKind.INCOME, LedgerKind.EXPENSE, LedgerKind.ASSET):
            assert account.tax_key in keys_for(account.kind, VatStatus.STANDARD), account.number


def test_food_and_drinks_are_separate_accounts() -> None:
    """The festival needs both, because food is taxed with 7 and drinks with 19 percent."""
    keys = {account.name: account.tax_key for account in chart_accounts(SKR42)}

    assert keys["Festbetrieb: Speisen"] == TaxKey.OUTPUT_REDUCED
    assert keys["Festbetrieb: Getränke"] == TaxKey.OUTPUT_STANDARD


def test_loading_the_chart_again_keeps_changed_accounts(books: Books) -> None:
    """A name the club changed stays, nothing is added twice."""
    books.ledger("68200").name = "Notenmaterial"
    books.db.flush()

    assert load_chart(books.db, books.group.account_id, SKR42) == 0
    assert books.ledger("68200").name == "Notenmaterial"


def test_own_ledger_accounts_are_checked(books: Books) -> None:
    """Length, digits, uniqueness and the tax key are checked."""
    account_id = books.group.account_id
    values = {"name": "Probenlager", "kind": LedgerKind.EXPENSE}
    created = create_ledger_account(books.db, account_id, number="68999", **values)

    assert not created.from_chart
    for number in ("68999", "6899", "6899a", "٦٨٩٩٩"):
        with pytest.raises(AccountingError):
            create_ledger_account(books.db, account_id, number=number, **values)
    with pytest.raises(AccountingError, match="Steuerschlüssel"):
        create_ledger_account(
            books.db, account_id, number="68998", default_tax_key=TaxKey.OUTPUT_STANDARD, **values
        )


def test_a_chart_needs_its_number_length(db_session: Session) -> None:
    """A club with four-digit numbers cannot load the five-digit chart."""
    group = make_group(db_session, "vierstellig")
    settings_of(db_session, group.account_id).account_number_length = 4
    db_session.flush()

    with pytest.raises(AccountingError, match="5 Stellen"):
        load_chart(db_session, group.account_id, SKR42)
    with pytest.raises(LookupError):
        load_chart(db_session, group.account_id, "skr99")


# --- money accounts and cost centers


def test_the_iban_is_stored_encrypted_and_survives_a_new_key(books: Books) -> None:
    """Only the masked hint is readable; a rotation of the key rewrites the value."""
    row = create_money_account(
        books.db,
        books.settings,
        books.group.account_id,
        name="Festkonto",
        kind=MoneyAccountKind.BANK,
        ledger_account_id=books.ledger("18100").id,
        iban=IBAN,
    )
    plain = IBAN.replace(" ", "")
    assert plain not in row.iban_token and row.iban_hint == "DE•• •••• 3000"

    old = books.settings.data_encryption_key
    books.settings.data_encryption_key = SecretStr(data_crypto.new_key())
    books.settings.data_encryption_key_previous = old
    assert data_crypto.rekey(books.db, books.settings) == 1
    books.settings.data_encryption_key_previous = SecretStr("")

    assert data_crypto.decrypt(books.settings, row.iban_token) == plain


def test_money_accounts_are_checked(books: Books) -> None:
    """Wrong IBAN, IBAN of a cash box and a ledger account that is none for money are refused."""
    base = {
        "name": "Kasse",
        "kind": MoneyAccountKind.CASH,
        "ledger_account_id": books.ledger("16100").id,
    }
    for change in (
        {"iban": IBAN},
        {"kind": MoneyAccountKind.BANK, "iban": "DE00 1234"},
        {"ledger_account_id": books.ledger("68200").id},
        {"name": " "},
    ):
        with pytest.raises(AccountingError):
            create_money_account(
                books.db, books.settings, books.group.account_id, **{**base, **change}
            )


def test_cost_centers_outlive_their_group_and_project(books: Books) -> None:
    """Deleting the project keeps the cost center with its name."""
    project = make_project(books.db, books.group, "Herbstkonzert")
    row = create_cost_center(
        books.db, books.group.account_id, name="Herbstkonzert", code="HK26", project=project
    )
    books.db.commit()
    assert row.kind == CostCenterKind.PROJECT

    books.db.delete(project)
    books.db.commit()
    books.db.refresh(row)
    assert (row.planning_project_id, row.name) == (None, "Herbstkonzert")


def test_a_group_and_a_project_have_one_cost_center(books: Books) -> None:
    """A second one is refused with a message, both at once is a mistake of the caller."""
    account_id = books.group.account_id
    project = make_project(books.db, books.group, "Sommerfest")
    create_cost_center(books.db, account_id, name="Fest", code="SF", project=project)
    for target in ({"project": project}, {"group": books.group}):
        with pytest.raises(AccountingError, match="schon eine Kostenstelle"):
            create_cost_center(books.db, account_id, name="Doppelt", code="DOPPELT", **target)
    with pytest.raises(ValueError, match="group or a project"):
        create_cost_center(
            books.db, account_id, name="Beides", code="B", project=project, group=books.group
        )


@pytest.mark.parametrize("code", ["", "Fest Zelt", "MÄRZ", "a_b", "x" * 37, "FEST"])
def test_cost_center_codes_must_fit_datev_and_be_unique(books: Books, code: str) -> None:
    """DATEV takes 36 characters without blanks and umlauts."""
    with pytest.raises(AccountingError):
        create_cost_center(books.db, books.group.account_id, name="Neu", code=code)


def test_a_cost_center_stands_for_a_group_of_the_club(books: Books) -> None:
    """A group of another account is refused."""
    owner = make_user(books.db, "Fremd")
    foreign = make_group(
        books.db, "fremd", account=create_account(books.db, "Fremdverein", [owner])
    )

    with pytest.raises(AccountingError, match="gehört nicht"):
        create_cost_center(books.db, books.group.account_id, name="Fremd", code="FR", group=foreign)


# --- fiscal years


def test_fiscal_years_may_start_in_any_month_and_never_overlap(db_session: Session) -> None:
    """A year from September is named after both years; one that overlaps is refused."""
    group = make_group(db_session, "herbst")
    settings = settings_of(db_session, group.account_id)
    settings.fiscal_year_start_month = 9
    year = create_fiscal_year(db_session, group.account_id, 2026)

    assert (year.name, year.starts_on, year.ends_on) == (
        "2026-27",
        date(2026, 9, 1),
        date(2027, 8, 31),
    )
    with pytest.raises(AccountingError, match="2026-27"):
        create_fiscal_year(db_session, group.account_id, 2026)
    with pytest.raises(AccountingError, match="Lücke"):
        create_fiscal_year(db_session, group.account_id, 2028)
    assert create_fiscal_year(db_session, group.account_id, 2025).ends_on == date(2026, 8, 31)


def test_another_start_month_makes_a_short_year_first(db_session: Session) -> None:
    """The short year fills the time until the first full one, so the years stay without a gap."""
    group = make_group(db_session, "rumpf")
    settings = settings_of(db_session, group.account_id)
    create_fiscal_year(db_session, group.account_id, 2026)
    settings.fiscal_year_start_month = 4
    db_session.flush()
    short = create_fiscal_year(db_session, group.account_id)
    settings.fiscal_year_start_month = 10
    db_session.flush()
    shorter = create_fiscal_year(db_session, group.account_id)
    full = create_fiscal_year(db_session, group.account_id)

    assert [(year.name, year.starts_on, year.ends_on) for year in (short, shorter, full)] == [
        ("2027", date(2027, 1, 1), date(2027, 3, 31)),
        ("2027b", date(2027, 4, 1), date(2027, 9, 30)),
        ("2027-28", date(2027, 10, 1), date(2028, 9, 30)),
    ]


def test_opening_balance_is_replaced_not_added(books: Books) -> None:
    """There is one opening balance per year and money account."""
    set_opening_balance(books.db, books.year, books.bank, Decimal("100.00"))
    row = set_opening_balance(books.db, books.year, books.bank, Decimal("-20.50"))

    assert row.amount == Decimal("-20.50")
    with pytest.raises(AccountingError):
        set_opening_balance(books.db, books.year, books.bank, Decimal("1E+30"))


def test_changes_of_the_setup_get_a_change_number(books: Books) -> None:
    """The apps keep the accounts offline, so each has a number of its own."""
    numbers = books.db.scalars(
        select(AccountingLedgerAccount.change_seq).where(
            AccountingLedgerAccount.account_id == books.group.account_id
        )
    ).all()

    assert all(numbers) and len(set(numbers)) == len(numbers)
    assert books.ledger("40000").sphere == Sphere.IDEAL
