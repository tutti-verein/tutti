# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the setup of the books below ``/api/v1/g/{slug}/accounting/setup`` (#693).

Reading needs ``buchhaltung.lesen`` (checked by the registry), so an auditor sees how the books are
set up; every change needs ``buchhaltung.einrichten``. An object of another club answers 404, bad
input 422, and a change the entries do not allow any more 409 with the reason. An IBAN goes in and
never comes out, only its last digits do.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request, Response, status
from pydantic import Field

from tutti import data_crypto
from tutti.access import ApiGroupAccess, refuse_assistant
from tutti.api.models import (
    BlankText,
    Omittable,
    OptionalText,
    RequestModel,
    ResponseModel,
    iban_changes,
)
from tutti.clock import today
from tutti.db import DbSession
from tutti.i18n import _
from tutti.models import (
    AccountingFiscalYear,
    CostCenterKind,
    FiscalYearStatus,
    LedgerKind,
    MoneyAccountKind,
    ProposalTopic,
    Sphere,
    TaxKey,
    VatStatus,
)
from tutti.modules.buchhaltung import cost_centers, ledgers, money_accounts, setup, years
from tutti.modules.buchhaltung.access import (
    ApiAccountingSetupAccess,
    books_scope,
    refuse_bank_data,
)
from tutti.modules.buchhaltung.answers import DryRun, api_change
from tutti.modules.buchhaltung.charts import SKR42
from tutti.modules.buchhaltung.expiry import retain_until
from tutti.modules.buchhaltung.start import checklist
from tutti.modules.buchhaltung.tax import RULES, datev_key, rate_of, tax_values

router = APIRouter(prefix="/api/v1/g/{slug}/accounting/setup", tags=["accounting"])

Name = Annotated[str, Field(min_length=1, max_length=100)]
Amount = Annotated[Decimal, Field(max_digits=10, decimal_places=2)]


# ---- settings ------------------------------------------------------------------------------


class AccountingSettingsOut(ResponseModel):
    """General settings of the books of the club."""

    fiscal_year_start_month: int = Field(description="Month a fiscal year starts with, 1 to 12")
    nonprofit: bool = Field(description="The club is recognised as non-profit")
    tax_number: OptionalText
    tax_office: OptionalText
    datev_consultant_number: OptionalText = Field(
        description="`null` until the tax adviser gave it"
    )
    datev_client_number: OptionalText = Field(description="`null` until the tax adviser gave it")
    account_number_length: int = Field(description="Digits of every ledger account number")
    second_approval_from: Decimal | None = Field(
        description="Expense claims from this amount on need a second approval, `null` for never"
    )
    expense_sheet_note: OptionalText = Field(
        description="Hint at the end of the blank sheet for expenses, `null` for the built-in one"
    )
    expense_sheet_footer: OptionalText = Field(
        description="Footer of that sheet, a blank line starts the next of three columns"
    )
    chart: OptionalText = Field(
        description="Shipped chart of accounts that was loaded, `null` for none"
    )
    vat_status: VatStatus = Field(description="Status that applies today")
    data_encryption_available: bool = Field(
        description="`false` while `DATA_ENCRYPTION_KEY` is not set: no IBAN can be stored"
    )


class AccountingSettingsPatch(RequestModel):
    """Changes of the settings; fields left out stay."""

    fiscal_year_start_month: Omittable[int] = Field(None, ge=1, le=12)
    nonprofit: Omittable[bool] = None
    tax_number: BlankText = Field(None, max_length=30)
    tax_office: BlankText = Field(None, max_length=100)
    datev_consultant_number: BlankText = Field(None, max_length=7, description="4 to 7 digits")
    datev_client_number: BlankText = Field(None, max_length=5, description="1 to 5 digits")
    account_number_length: Omittable[int] = Field(
        None, ge=4, le=8, description="Only while there are no ledger accounts"
    )
    second_approval_from: Decimal | None = Field(
        None,
        gt=0,
        max_digits=10,
        decimal_places=2,
        description="Amount in euros; `null` means one approval is enough",
    )
    expense_sheet_note: BlankText = Field(
        None, max_length=1000, description="`null` brings the built-in hint back"
    )
    expense_sheet_footer: BlankText = Field(None, max_length=1000)


def settings_out(request: Request, ctx: ApiGroupAccess, db: DbSession) -> AccountingSettingsOut:
    """Builds the settings of the club for an answer.

    :param request: Current request, for the settings of the app.
    :param ctx: Group context.
    :param db: Database session.
    :return: The settings.
    """
    row = setup.settings_of(db, books_scope(ctx))
    return AccountingSettingsOut(
        **{
            name: getattr(row, name)
            for name in AccountingSettingsPatch.model_fields.keys() | {"chart"}
        },
        vat_status=setup.vat_status_on(db, books_scope(ctx), today()),
        data_encryption_available=data_crypto.available(request.app.state.settings),
    )


@router.get("/settings")
def get_settings(request: Request, ctx: ApiGroupAccess, db: DbSession) -> AccountingSettingsOut:
    """Reads the general settings of the books.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :return: The settings with the VAT status of today.
    """
    return settings_out(request, ctx, db)


@router.patch("/settings")
def patch_settings(
    request: Request, ctx: ApiAccountingSetupAccess, db: DbSession, body: AccountingSettingsPatch
) -> AccountingSettingsOut:
    """Changes the general settings of the books; from which amount on a claim needs two people
    only a member decides, never an assistant.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session.
    :param body: The changes.
    :return: The settings.
    """
    if "second_approval_from" in body.model_fields_set:
        refuse_assistant(ctx, _("Der Betrag für die zweite Freigabe"))
    with api_change(db):
        setup.update_settings(db, books_scope(ctx), body.model_dump(exclude_unset=True))
    return settings_out(request, ctx, db)


class AccountingChecklistOut(ResponseModel):
    """What of the setup is done; entries can be made once all of it is."""

    complete: bool
    vat_status: bool = Field(description="Small business or not was said")
    chart: bool = Field(description="There are ledger accounts")
    money_accounts: bool = Field(description="There is a money account in use")
    fiscal_year: bool = Field(description="There is a fiscal year for today")
    opening_balances: bool = Field(
        description="Every money account has an opening balance in the first fiscal year"
    )


@router.get("/checklist")
def get_checklist(ctx: ApiGroupAccess, db: DbSession) -> AccountingChecklistOut:
    """Tells which steps of the setup are still open.

    :param ctx: Group context.
    :param db: Database session.
    :return: The steps.
    """
    steps = checklist(db, books_scope(ctx))
    return AccountingChecklistOut(complete=steps.complete, **vars(steps))


# ---- VAT status ----------------------------------------------------------------------------


class VatPeriodOut(ResponseModel):
    """A VAT status from a day on."""

    id: uuid.UUID
    status: VatStatus
    valid_from: date


class VatPeriodsOut(ResponseModel):
    """The VAT statuses of the club, the newest first."""

    periods: list[VatPeriodOut]
    entries_against_status: int = Field(
        description="Entries whose tax key does not fit the status of their day; look at them"
    )


class VatPeriodIn(RequestModel):
    """A new VAT status; one that starts on the same day is replaced."""

    status: VatStatus
    valid_from: date = Field(description="Day of the service it applies from")


def vat_out(ctx: ApiGroupAccess, db: DbSession) -> VatPeriodsOut:
    """Builds the VAT statuses for an answer.

    :param ctx: Group context.
    :param db: Database session.
    :return: The statuses with the number of entries that do not fit.
    """
    return VatPeriodsOut(
        periods=[
            VatPeriodOut(id=row.id, status=row.status, valid_from=row.valid_from)
            for row in setup.vat_periods(db, books_scope(ctx))
        ],
        entries_against_status=setup.entries_against_status(db, books_scope(ctx)),
    )


@router.get("/vat-periods")
def list_vat_periods(ctx: ApiGroupAccess, db: DbSession) -> VatPeriodsOut:
    """Lists the VAT statuses of the club; without any it is a small business.

    :param ctx: Group context.
    :param db: Database session.
    :return: The statuses.
    """
    return vat_out(ctx, db)


@router.post("/vat-periods", status_code=status.HTTP_201_CREATED)
def add_vat_period(
    ctx: ApiAccountingSetupAccess, db: DbSession, body: VatPeriodIn
) -> VatPeriodsOut:
    """Sets the VAT status from a day on.

    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session.
    :param body: Status and first day.
    :return: All statuses.
    """
    with api_change(db):
        setup.set_vat_status(db, books_scope(ctx), body.status, body.valid_from)
    return vat_out(ctx, db)


@router.delete("/vat-periods/{vat_period_id}")
def remove_vat_period(
    ctx: ApiAccountingSetupAccess, db: DbSession, vat_period_id: uuid.UUID
) -> VatPeriodsOut:
    """Removes a VAT status entered by mistake; the one before it goes on.

    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session.
    :param vat_period_id: Id of the status.
    :return: The statuses left.
    """
    with api_change(db):
        setup.delete_vat_period(db, books_scope(ctx), vat_period_id)
    return vat_out(ctx, db)


class TaxKeyOut(ResponseModel):
    """A tax key and what it means."""

    key: TaxKey
    label: str
    rate: Decimal = Field(description="Percent on that day, `0` without VAT")
    kinds: list[LedgerKind] = Field(description="Kinds of ledger accounts it fits")
    available: bool = Field(description="May be chosen with the VAT status of that day")
    counts_to_turnover: bool = Field(
        description="The income counts to the total turnover that decides about the small business"
    )
    on_top: bool = Field(description="The tax comes on top, the club owes it itself (§ 13b UStG)")
    datev_key: OptionalText = Field(
        description="BU-Schlüssel in the export for DATEV, `null` for none"
    )


class TaxKeysOut(ResponseModel):
    """The tax keys on a day."""

    day: date
    vat_status: VatStatus
    values_from: int = Field(description="Year of the rates used")
    values_known: bool = Field(description="`false` when the rates of that year are not known yet")
    keys: list[TaxKeyOut]


@router.get("/tax-keys")
def list_tax_keys(
    ctx: ApiGroupAccess,
    db: DbSession,
    day: Annotated[date | None, Query(description="Day of the service, today without it")] = None,
) -> TaxKeysOut:
    """Lists the tax keys with their rate on a day.

    :param ctx: Group context.
    :param db: Database session.
    :param day: Day of the service.
    :return: Every key, marked whether it may be chosen on that day.
    """
    on = day or today()
    vat_status = setup.vat_status_on(db, books_scope(ctx), on)
    values = tax_values(on.year)
    return TaxKeysOut(
        day=on,
        vat_status=vat_status,
        values_from=values.source_year,
        values_known=values.known,
        keys=[
            TaxKeyOut(
                key=key,
                label=_(rule.label),
                rate=rate_of(key, on),
                kinds=[kind for kind in LedgerKind if kind in rule.kinds],
                available=vat_status in rule.statuses,
                counts_to_turnover=rule.counts_to_turnover,
                on_top=rule.on_top,
                datev_key=datev_key(key, vat_status),
            )
            for key, rule in RULES.items()
        ],
    )


# ---- ledger accounts -----------------------------------------------------------------------


class LedgerAccountOut(ResponseModel):
    """A ledger account of the chart of the club."""

    id: uuid.UUID
    number: str
    name: str
    kind: LedgerKind
    sphere: Sphere | None = Field(description="Usual sphere of a line, a line may differ")
    default_tax_key: TaxKey | None = Field(description="Usual tax key, as for a club with VAT")
    ledger_group_id: uuid.UUID | None = Field(description="Group for budget and reports")
    from_chart: bool = Field(description="Came with the shipped chart of accounts")
    archived: bool
    entries: int = Field(description="Lines of entries on it; with any, the number is fixed")
    in_use: bool = Field(description="Cannot be deleted, only archived")


class LedgerAccountIn(RequestModel):
    """A ledger account to add."""

    number: str = Field(min_length=4, max_length=8, description="As long as the settings say")
    name: Name
    kind: LedgerKind
    sphere: Sphere | None = None
    default_tax_key: TaxKey | None = None
    ledger_group_id: uuid.UUID | None = Field(
        None, description="Group for budget and reports, on the side of the kind"
    )


class LedgerAccountPatch(RequestModel):
    """Changes of a ledger account; fields left out stay."""

    number: Omittable[str] = Field(None, min_length=4, max_length=8)
    name: Omittable[Name] = None
    kind: Omittable[LedgerKind] = None
    sphere: Sphere | None = Field(None, description="`null` removes it")
    default_tax_key: TaxKey | None = Field(None, description="`null` removes it")
    ledger_group_id: uuid.UUID | None = Field(None, description="`null` removes it")
    archived: Omittable[bool] = None


class ChartIn(RequestModel):
    """The shipped chart of accounts to load."""

    chart: Literal["skr42"] = SKR42
    dry_run: DryRun = False


class ChartAccountOut(ResponseModel):
    """A ledger account that came from the chart."""

    number: str
    name: str


class ChartOut(ResponseModel):
    """What loading a chart did."""

    added: int = Field(description="New ledger accounts; numbers that existed stayed as they were")
    ledger_accounts: list[ChartAccountOut] = Field(description="The new ones by number")


def ledger_out(row: ledgers.LedgerRow) -> LedgerAccountOut:
    """Converts a ledger account.

    :param row: The account with its use.
    :return: The answer.
    """
    ledger = row.ledger
    return LedgerAccountOut(
        id=ledger.id,
        number=ledger.number,
        name=ledger.name,
        kind=ledger.kind,
        sphere=ledger.sphere,
        default_tax_key=ledger.default_tax_key,
        ledger_group_id=ledger.ledger_group_id,
        from_chart=ledger.from_chart,
        archived=ledger.archived,
        entries=row.entries,
        in_use=row.in_use,
    )


@router.get("/ledger-accounts")
def list_ledger_accounts(ctx: ApiGroupAccess, db: DbSession) -> list[LedgerAccountOut]:
    """Lists the chart of accounts by number, archived accounts included.

    :param ctx: Group context.
    :param db: Database session.
    :return: The ledger accounts.
    """
    return [ledger_out(row) for row in ledgers.list_ledgers(db, books_scope(ctx))]


@router.post("/ledger-accounts", status_code=status.HTTP_201_CREATED)
def add_ledger_account(
    ctx: ApiAccountingSetupAccess, db: DbSession, body: LedgerAccountIn
) -> LedgerAccountOut:
    """Adds a ledger account.

    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session.
    :param body: The account.
    :return: The new ledger account.
    """
    with api_change(db):
        ledger = ledgers.create_ledger_account(db, books_scope(ctx), **body.model_dump())
    return ledger_out(ledgers.find_ledger(db, books_scope(ctx), ledger.id))


@router.post("/ledger-accounts/load-chart")
def load_chart_api(ctx: ApiAccountingSetupAccess, db: DbSession, body: ChartIn) -> ChartOut:
    """Copies the shipped chart into the books; accounts that exist stay as they are.

    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session.
    :param body: Which chart.
    :return: The accounts that were added.
    """
    books_id = books_scope(ctx)
    with api_change(db, dry_run=body.dry_run):
        setup.lock_books(db, books_id)
        before = {row.number for row in ledgers.ledger_accounts(db, books_id)}
        added = ledgers.load_chart(db, books_id, body.chart)
        answer = ChartOut(
            added=added,
            ledger_accounts=[
                ChartAccountOut(number=row.number, name=row.name)
                for row in ledgers.ledger_accounts(db, books_id)
                if row.number not in before
            ],
        )
    return answer


@router.patch("/ledger-accounts/{ledger_account_id}")
def patch_ledger_account(
    ctx: ApiAccountingSetupAccess,
    db: DbSession,
    ledger_account_id: uuid.UUID,
    body: LedgerAccountPatch,
) -> LedgerAccountOut:
    """Changes a ledger account; entries keep the sphere and the tax they were made with.

    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session.
    :param ledger_account_id: Id of the account.
    :param body: The changes.
    :return: The ledger account.
    """
    with api_change(db):
        ledgers.update_ledger(
            db, books_scope(ctx), ledger_account_id, body.model_dump(exclude_unset=True)
        )
    return ledger_out(ledgers.find_ledger(db, books_scope(ctx), ledger_account_id))


@router.delete("/ledger-accounts/{ledger_account_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_ledger_account(
    ctx: ApiAccountingSetupAccess, db: DbSession, ledger_account_id: uuid.UUID
) -> Response:
    """Deletes a ledger account nothing refers to.

    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session.
    :param ledger_account_id: Id of the account.
    :return: Empty answer.
    """
    with api_change(db):
        ledgers.delete_ledger(db, books_scope(ctx), ledger_account_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class ProposalAccountOut(ResponseModel):
    """The usual ledger account of the proposals for a topic."""

    topic: ProposalTopic
    ledger_account_id: uuid.UUID | None


class ProposalAccountsPatch(RequestModel):
    """New usual accounts; topics left out stay."""

    accounts: dict[ProposalTopic, uuid.UUID | None] = Field(
        description="Id of the ledger account by topic, `null` removes it"
    )


def proposal_accounts_out(ctx: ApiGroupAccess, db: DbSession) -> list[ProposalAccountOut]:
    """Builds the usual accounts for an answer.

    :param ctx: Group context.
    :param db: Database session.
    :return: One row per topic.
    """
    chosen = ledgers.proposal_accounts(db, books_scope(ctx))
    return [ProposalAccountOut(topic=topic, ledger_account_id=chosen[topic]) for topic in chosen]


@router.get("/proposal-accounts")
def get_proposal_accounts(ctx: ApiGroupAccess, db: DbSession) -> list[ProposalAccountOut]:
    """Lists which ledger account the proposals of other modules get.

    :param ctx: Group context.
    :param db: Database session.
    :return: One row per topic.
    """
    return proposal_accounts_out(ctx, db)


@router.patch("/proposal-accounts")
def patch_proposal_accounts(
    ctx: ApiAccountingSetupAccess, db: DbSession, body: ProposalAccountsPatch
) -> list[ProposalAccountOut]:
    """Chooses the ledger accounts of proposals.

    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session.
    :param body: Ledger accounts by topic.
    :return: One row per topic.
    """
    with api_change(db, names={topic.value: f"accounts.{topic.value}" for topic in ProposalTopic}):
        ledgers.set_proposal_accounts(db, books_scope(ctx), body.accounts)
    return proposal_accounts_out(ctx, db)


# ---- money accounts ------------------------------------------------------------------------


class MoneyAccountOut(ResponseModel):
    """A bank account, a cash box or another place for money."""

    id: uuid.UUID
    name: str
    kind: MoneyAccountKind
    ledger_account_id: uuid.UUID
    ledger_account_number: str
    iban_hint: OptionalText = Field(
        description="Country and last four digits, `null` without an IBAN"
    )
    archived: bool
    entries: int = Field(description="Entries on it; with any, it can only be archived")


class MoneyAccountIn(RequestModel):
    """A money account to add."""

    name: Name
    kind: MoneyAccountKind
    ledger_account_id: uuid.UUID = Field(
        description="Ledger account of kind `money` that no other money account has"
    )
    iban: str = Field("", max_length=60, description="Only for a bank account, stored encrypted")


class MoneyAccountPatch(RequestModel):
    """Changes of a money account; fields left out stay."""

    name: Omittable[Name] = None
    kind: Omittable[MoneyAccountKind] = None
    ledger_account_id: Omittable[uuid.UUID] = Field(None, description="Only without entries")
    iban: str | None = Field(None, max_length=60, description="`null` removes it")
    archived: Omittable[bool] = None


def money_out(row: money_accounts.MoneyRow) -> MoneyAccountOut:
    """Converts a money account.

    :param row: The account with its use.
    :return: The answer.
    """
    money = row.money
    return MoneyAccountOut(
        id=money.id,
        name=money.name,
        kind=money.kind,
        ledger_account_id=money.ledger_account_id,
        ledger_account_number=money.ledger_account.number,
        iban_hint=money.iban_hint,
        archived=money.archived,
        entries=row.entries,
    )


@router.get("/money-accounts")
def list_money_accounts_api(ctx: ApiGroupAccess, db: DbSession) -> list[MoneyAccountOut]:
    """Lists the money accounts by name, archived ones last.

    :param ctx: Group context.
    :param db: Database session.
    :return: The money accounts.
    """
    return [money_out(row) for row in money_accounts.list_money_accounts(db, books_scope(ctx))]


@router.post("/money-accounts", status_code=status.HTTP_201_CREATED)
def add_money_account(
    request: Request, ctx: ApiAccountingSetupAccess, db: DbSession, body: MoneyAccountIn
) -> MoneyAccountOut:
    """Adds a money account.

    :param request: Current request, for the key of the bank data.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session.
    :param body: The account.
    :return: The new money account.
    :raises HTTPException: 403 for an IBAN from an assistant.
    """
    refuse_bank_data(ctx, body)
    with api_change(db):
        money = money_accounts.create_money_account(
            db, request.app.state.settings, books_scope(ctx), **body.model_dump()
        )
    return money_out(money_accounts.find_money_account(db, books_scope(ctx), money.id))


@router.patch("/money-accounts/{money_account_id}")
def patch_money_account(
    request: Request,
    ctx: ApiAccountingSetupAccess,
    db: DbSession,
    money_account_id: uuid.UUID,
    body: MoneyAccountPatch,
) -> MoneyAccountOut:
    """Changes a money account.

    :param request: Current request, for the key of the bank data.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session.
    :param money_account_id: Id of the account.
    :param body: The changes.
    :return: The money account.
    :raises HTTPException: 403 for an IBAN from an assistant and, through the MCP server, for
        another kind that would remove the stored IBAN (#1124).
    """
    refuse_bank_data(ctx, body)
    with api_change(db):
        money_accounts.update_money_account(
            db,
            request.app.state.settings,
            books_scope(ctx),
            money_account_id,
            iban_changes(body.model_dump(exclude_unset=True)),
            assistant=ctx.assistant,
        )
    return money_out(money_accounts.find_money_account(db, books_scope(ctx), money_account_id))


@router.delete("/money-accounts/{money_account_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_money_account(
    ctx: ApiAccountingSetupAccess, db: DbSession, money_account_id: uuid.UUID
) -> Response:
    """Deletes a money account without entries, with its opening balances.

    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session.
    :param money_account_id: Id of the account.
    :return: Empty answer.
    :raises HTTPException: 403 through the MCP server for an account with an IBAN (#1124).
    """
    with api_change(db):
        money_accounts.delete_money_account(
            db, books_scope(ctx), money_account_id, assistant=ctx.assistant
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---- cost centers --------------------------------------------------------------------------


class CostCenterOut(ResponseModel):
    """A cost center: a group, a project or something of its own."""

    id: uuid.UUID
    name: str
    code: str = Field(description="Short form, goes to KOST2 in the export for DATEV")
    kind: CostCenterKind
    group_id: uuid.UUID | None = Field(description="`null` for other kinds or once it is deleted")
    project_id: uuid.UUID | None = Field(description="`null` for other kinds or once it is deleted")
    archived: bool
    entries: int = Field(description="Lines of entries and proposals on it")
    deletable: bool = Field(description="`false` with entries or while its group or project exists")


class CostCenterIn(RequestModel):
    """A cost center of its own to add."""

    name: str = Field(min_length=1, max_length=200)
    code: str = Field(
        min_length=1, max_length=36, description="Letters A to Z, digits and `$ & % * + - /`"
    )


class CostCenterPatch(RequestModel):
    """Changes of a cost center; fields left out stay."""

    name: Omittable[str] = Field(None, min_length=1, max_length=200)
    code: Omittable[str] = Field(None, min_length=1, max_length=36)
    archived: Omittable[bool] = None


def center_out(row: cost_centers.CenterRow) -> CostCenterOut:
    """Converts a cost center.

    :param row: The cost center with its use.
    :return: The answer.
    """
    center = row.center
    return CostCenterOut(
        id=center.id,
        name=center.name,
        code=center.code,
        kind=center.kind,
        group_id=center.group_id,
        project_id=center.planning_project_id,
        archived=center.archived,
        entries=row.entries,
        deletable=row.deletable,
    )


@router.get("/cost-centers")
def list_cost_centers_api(ctx: ApiGroupAccess, db: DbSession) -> list[CostCenterOut]:
    """Lists the cost centers: groups, projects and custom ones.

    :param ctx: Group context.
    :param db: Database session.
    :return: The cost centers.
    """
    return [center_out(row) for row in cost_centers.list_cost_centers(db, books_scope(ctx))]


@router.post("/cost-centers", status_code=status.HTTP_201_CREATED)
def add_cost_center(
    ctx: ApiAccountingSetupAccess, db: DbSession, body: CostCenterIn
) -> CostCenterOut:
    """Adds a cost center of its own; groups have one, projects are switched on at the project.

    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session.
    :param body: Name and code.
    :return: The new cost center.
    """
    with api_change(db):
        center = cost_centers.create_cost_center(db, books_scope(ctx), **body.model_dump())
    return center_out(cost_centers.find_cost_center(db, books_scope(ctx), center.id))


@router.patch("/cost-centers/{cost_center_id}")
def patch_cost_center(
    ctx: ApiAccountingSetupAccess,
    db: DbSession,
    cost_center_id: uuid.UUID,
    body: CostCenterPatch,
) -> CostCenterOut:
    """Changes name, code or the archive mark of a cost center.

    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session.
    :param cost_center_id: Id of the cost center.
    :param body: The changes.
    :return: The cost center.
    """
    with api_change(db):
        cost_centers.update_cost_center(
            db, books_scope(ctx), cost_center_id, body.model_dump(exclude_unset=True)
        )
    return center_out(cost_centers.find_cost_center(db, books_scope(ctx), cost_center_id))


@router.delete("/cost-centers/{cost_center_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_cost_center(
    ctx: ApiAccountingSetupAccess, db: DbSession, cost_center_id: uuid.UUID
) -> Response:
    """Deletes a cost center without entries that stands for no group and no project.

    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session.
    :param cost_center_id: Id of the cost center.
    :return: Empty answer.
    """
    with api_change(db):
        cost_centers.delete_cost_center(db, books_scope(ctx), cost_center_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---- fiscal years --------------------------------------------------------------------------


class FiscalYearOut(ResponseModel):
    """A fiscal year."""

    id: uuid.UUID
    name: str = Field(description="First part of the document numbers, `2027` or `2027-28`")
    starts_on: date
    ends_on: date
    status: FiscalYearStatus
    last_number: int = Field(description="Last document number given out, `0` before the first")
    closed_at: datetime | None
    retain_until: date = Field(description="Last day its data has to be kept")


class FiscalYearIn(RequestModel):
    """A fiscal year to open, right before the first or right after the last one."""

    year: int | None = Field(
        None,
        ge=2000,
        le=2100,
        description="Calendar year it starts in; without it the next one, or the one of today",
    )


class OpeningBalanceOut(ResponseModel):
    """What a money account held at the start of a fiscal year."""

    money_account_id: uuid.UUID
    money_account_name: str
    amount: Decimal | None = Field(description="`null` while nothing is entered")
    suggestion: Decimal | None = Field(
        description="Closing balance of the year before, `null` without such a year"
    )


class OpeningBalanceIn(RequestModel):
    """The opening balance of a money account."""

    money_account_id: uuid.UUID
    amount: Amount | None = Field(description="Euros, may be negative; `null` removes it")


class OpeningBalancesIn(RequestModel):
    """Opening balances to set; money accounts left out stay."""

    balances: list[OpeningBalanceIn] = Field(max_length=200)


def year_out(year: AccountingFiscalYear) -> FiscalYearOut:
    """Converts a fiscal year.

    :param year: The year.
    :return: The answer.
    """
    return FiscalYearOut(
        id=year.id,
        name=year.name,
        starts_on=year.starts_on,
        ends_on=year.ends_on,
        status=year.status,
        last_number=year.last_number,
        closed_at=year.closed_at,
        retain_until=retain_until(year),
    )


def balances_out(db: DbSession, year: AccountingFiscalYear) -> list[OpeningBalanceOut]:
    """Builds the opening balances of a year for an answer.

    :param db: Database session.
    :param year: The year.
    :return: One row per money account.
    """
    return [
        OpeningBalanceOut(
            money_account_id=row.money.id,
            money_account_name=row.money.name,
            amount=row.amount,
            suggestion=row.suggestion,
        )
        for row in years.balance_rows(db, year)
    ]


@router.get("/fiscal-years")
def list_fiscal_years(ctx: ApiGroupAccess, db: DbSession) -> list[FiscalYearOut]:
    """Lists the fiscal years, the newest first.

    :param ctx: Group context.
    :param db: Database session.
    :return: The years.
    """
    return [year_out(year) for year in years.list_years(db, books_scope(ctx))]


@router.post("/fiscal-years", status_code=status.HTTP_201_CREATED)
def add_fiscal_year(
    ctx: ApiAccountingSetupAccess, db: DbSession, body: FiscalYearIn
) -> FiscalYearOut:
    """Opens a fiscal year.

    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session.
    :param body: Which year.
    :return: The new year.
    """
    with api_change(db):
        year = years.create_fiscal_year(db, books_scope(ctx), body.year)
    return year_out(year)


@router.delete("/fiscal-years/{fiscal_year_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_fiscal_year(
    ctx: ApiAccountingSetupAccess, db: DbSession, fiscal_year_id: uuid.UUID
) -> Response:
    """Deletes the first or last fiscal year while nothing is booked in it.

    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session.
    :param fiscal_year_id: Id of the year.
    :return: Empty answer.
    """
    with api_change(db):
        years.delete_year(db, books_scope(ctx), fiscal_year_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/fiscal-years/{fiscal_year_id}/opening-balances")
def get_opening_balances(
    ctx: ApiGroupAccess, db: DbSession, fiscal_year_id: uuid.UUID
) -> list[OpeningBalanceOut]:
    """Lists the opening balances of a fiscal year with what they should be.

    :param ctx: Group context.
    :param db: Database session.
    :param fiscal_year_id: Id of the year.
    :return: One row per money account.
    """
    with api_change(db):
        year = years.find_year(db, books_scope(ctx), fiscal_year_id)
    return balances_out(db, year)


@router.put("/fiscal-years/{fiscal_year_id}/opening-balances")
def put_opening_balances(
    ctx: ApiAccountingSetupAccess,
    db: DbSession,
    fiscal_year_id: uuid.UUID,
    body: OpeningBalancesIn,
) -> list[OpeningBalanceOut]:
    """Sets the opening balances of a fiscal year.

    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session.
    :param fiscal_year_id: Id of the year.
    :param body: The balances.
    :return: One row per money account.
    """
    # An account that is sent twice counts once, with its last amount and at its last place
    places = {row.money_account_id: index for index, row in enumerate(body.balances)}
    names = {
        f"{name}#{number}": f"balances.{place}.{name}"
        for number, place in enumerate(places.values())
        for name in OpeningBalanceIn.model_fields
    }
    with api_change(db, names=names):
        year = years.find_year(db, books_scope(ctx), fiscal_year_id)
        years.set_opening_balances(
            db, year, {row.money_account_id: row.amount for row in body.balances}
        )
    return balances_out(db, year)
