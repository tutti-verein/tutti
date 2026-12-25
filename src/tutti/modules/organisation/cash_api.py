# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the cash registers of an event (#698).

Below ``/api/v1/g/{slug}/organisation``:

- ``GET …/cash-registers`` lists the open registers the caller works at, for "Meine Aufgaben",
- ``GET|POST …/projects/{project_id}/cash-registers`` lists those of a project and adds one,
- ``GET …/cash-choices`` names the accounts and tax keys a register may suggest,
- ``GET|PUT|DELETE …/cash-registers/{id}`` reads, sets up and deletes one,
- ``POST …/cash-registers/{id}/counts`` and ``PUT|DELETE …/counts/{count_id}`` record counts,
- ``POST …/cash-registers/{id}/expenses``, ``PUT|DELETE …/expenses/{expense_id}`` and
  ``PUT|DELETE …/expenses/{expense_id}/receipt`` record what was paid out of it,
- ``POST …/cash-registers/{id}/split``, ``…/confirm`` and ``…/reopen`` close it and open it again,
- ``GET …/cash-registers/{id}/files/{cash_file_id}`` and ``…/sheet`` send a receipt and the PDF.

A personal router like the pages (``cash_routes.py``): ``organisation.kasse`` or the own tasks get
in, a register that is none of the caller's business answers 404. Every changing answer is the
whole register. ``version`` counts its changes; a change made on an older one answers 409, so an
app reads the register again and shows the figures as they are. A new count or expense may bring a
``client_id`` (#706): sent again, because the answer got lost, it is recorded once and answers 200
instead of 201; one of somebody else answers 409 with the code ``client_id_taken``. Two people
confirm, not an assistant: through the MCP server ``confirm`` answers 403.
"""

import uuid
from collections.abc import Callable, Mapping
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile, status
from pydantic import Field, field_validator

from tutti.access import GroupContext, refuse_assistant
from tutti.accounting_sources.service import booking_choices
from tutti.api.answers import PDF, UPLOADED, file_answer, repeated_answer
from tutti.api.errors import refusal
from tutti.api.models import RequestModel, ResponseModel, Shown
from tutti.api.versions import SEEN_VERSION, SeenNumber
from tutti.attachment_files import AttachmentFileError, read_upload
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.history.api import add_event_routes
from tutti.i18n import _
from tutti.models import (
    CashCountKind,
    CashRegisterStatus,
    PlanningAttachment,
    PlanningCashCount,
    PlanningCashExpense,
    PlanningCashRegister,
    PlanningProject,
    Sphere,
    TaxKey,
)
from tutti.modules.organisation import cash
from tutti.modules.organisation.access import (
    ApiOrganisationCashAccess,
    ApiOrganisationCashSetupAccess,
    ApiOrganisationOwnAccess,
)
from tutti.modules.organisation.api import unprocessable
from tutti.modules.organisation.cash_pdf import load_sheet, render_sheet
from tutti.modules.organisation.document_api import FILE_HEADERS
from tutti.modules.organisation.documents import file_key
from tutti.modules.organisation.service import Person, PlanningError, project_in_group
from tutti.quotas.guard import api_error
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce

router = APIRouter(prefix="/api/v1/g/{slug}/organisation", tags=["organisation"])

Euros = Annotated[Decimal, Field(ge=0, max_digits=10, decimal_places=2)]
ClientId = Annotated[
    uuid.UUID | None,
    Field(description="Id the app chose when it captured this offline; repeating it is harmless"),
]
Version = Annotated[
    SeenNumber | None, Field(description="Version the change was made on, 409 if older")
]


# --- What the API answers -----------------------------------------------------------------------


class CashPersonOut(ResponseModel):
    """Somebody responsible for a register or counting it."""

    membership_id: uuid.UUID | None = Field(description="`null` for a name typed in")
    name: str


class CashLineOut(ResponseModel):
    """A kind of income of a register."""

    id: uuid.UUID
    text: str
    ledger_account_id: uuid.UUID | None = Field(description="Suggestion for the bookkeeping")
    sphere: Sphere | None = Field(description="Tax area, suggestion for the bookkeeping")
    tax_key: TaxKey | None = Field(description="Suggestion for the bookkeeping")
    share: Decimal | None = Field(
        description="Part of the income, `null` before the split; a single line has all of it"
    )


class CashCountOut(ResponseModel):
    """A count of a register."""

    id: uuid.UUID
    client_id: uuid.UUID | None = Field(description="Id the app chose when it captured the count")
    kind: CashCountKind = Field(
        description="`float` (change at the start), `skim` (taken out in between) or `final`"
    )
    pieces: dict[str, int] = Field(
        description="How many of each note and coin, by value in cents; empty when only the sum "
        "of the change was entered"
    )
    amount: Decimal
    counted_at: datetime
    people: list[CashPersonOut] = Field(description="Who counted")
    note: str | None


class CashFileOut(ResponseModel):
    """A receipt or the PDF of a register."""

    id: uuid.UUID
    filename: str
    content_type: str
    size_bytes: int


class CashExpenseOut(ResponseModel):
    """Something paid out of a register."""

    id: uuid.UUID
    client_id: uuid.UUID | None = Field(description="Id the app chose when it captured this")
    text: str
    amount: Decimal
    receipt: CashFileOut | None


class CashConfirmationOut(ResponseModel):
    """A member who confirmed the figures."""

    name: str
    counted: bool = Field(
        description="Whether they had a part in counting: counted, entered or corrected a count"
    )
    confirmed_at: datetime


class CashRegisterOut(ResponseModel):
    """A cash register of an event with its figures."""

    id: uuid.UUID
    project_id: uuid.UUID
    project_name: str
    name: str
    status: CashRegisterStatus = Field(description="`open` or `closed`")
    area_id: uuid.UUID | None = Field(description="Area of the shift plan")
    area_name: str
    money_account_id: uuid.UUID | None = Field(description="Where the money goes")
    people: list[CashPersonOut] = Field(description="Who is responsible")
    lines: list[CashLineOut] = Field(description="Kinds of income, at least one")
    counts: list[CashCountOut]
    expenses: list[CashExpenseOut]
    confirmations: list[CashConfirmationOut] = Field(description="Every change removes them")
    start: Decimal = Field(description="Change put in at the start")
    counted: Decimal = Field(description="Taken out in between and lying in it at the end")
    paid: Decimal = Field(description="Sum of the expenses")
    earned: Decimal = Field(description="`counted` without `start`; negative when it cost money")
    income: Decimal = Field(description="What the guests paid: `earned` and `paid`")
    split_basis: str | None = Field(description="What the split of the income rests on")
    missing: Literal["count", "negative", "split"] | None = Field(
        description="What keeps it from being confirmed: the count at the end, more change than "
        "money, or the split of the income"
    )
    can_manage: bool = Field(description="Whether the caller may set it up and open it again")
    can_confirm: bool = Field(description="Whether the caller may confirm it now")
    confirmed: bool = Field(description="Whether the caller confirmed it already")
    closed_at: datetime | None
    sheet: CashFileOut | None = Field(description="The signed-off PDF, once it is closed")
    version: int = Field(description="Counts the changes, sent back with the next one")


class CashChoiceOut(ResponseModel):
    """An account a register may suggest."""

    id: uuid.UUID
    label: str = Field(description="Number and name")


class CashKeyOut(ResponseModel):
    """A tax area or tax key a register may suggest."""

    key: str
    label: str


class CashChoicesOut(ResponseModel):
    """What the books of the club offer for the income of a register."""

    keeps_books: bool = Field(description="`false` without bookkeeping, the lists are empty then")
    ledger_accounts: list[CashChoiceOut]
    money_accounts: list[CashChoiceOut]
    spheres: list[CashKeyOut]
    tax_keys: list[CashKeyOut]


# --- What the API takes -------------------------------------------------------------------------


class CashPersonInput(RequestModel):
    """Somebody by membership or by name."""

    membership_id: uuid.UUID | None = None
    name: str | None = Field(
        None, max_length=cash.MAX_NAME, description="For somebody without an account"
    )


class CashLineInput(RequestModel):
    """A kind of income."""

    id: uuid.UUID | None = Field(None, description="The line it changes, none for a new one")
    text: str = Field(max_length=cash.MAX_NAME)
    ledger_account_id: uuid.UUID | None = None
    sphere: Sphere | None = None
    tax_key: TaxKey | None = None


class CashRegisterInput(RequestModel):
    """A register to add."""

    name: str = Field(max_length=cash.MAX_NAME)
    area_id: uuid.UUID | None = Field(None, description="Area of the project's shift plan")
    money_account_id: uuid.UUID | None = None
    people: list[CashPersonInput] = Field(default_factory=list, max_length=cash.MAX_PEOPLE)
    lines: list[CashLineInput] = Field(
        default_factory=list,
        max_length=cash.MAX_LINES,
        description="Without any it gets one with its own name",
    )


class CashRegisterUpdate(CashRegisterInput):
    """The whole register as it shall be; a line left out is removed."""

    version: SeenNumber = Field(description=SEEN_VERSION)


class CashCountFields(RequestModel):
    """What a count says."""

    kind: CashCountKind
    pieces: dict[str, Annotated[int, Shown(minimum=0, maximum=cash.MAX_PIECES)]] = Field(
        default_factory=dict,
        max_length=len(cash.DENOMINATIONS),
        description="How many of each note and coin, by value in cents: `50000` to `1`",
    )
    amount: Euros | None = Field(
        None,
        description="Only without pieces: the sum of a `float`, or 0 when nothing is left",
    )
    counted_at: datetime | None = Field(None, description="With time zone, now without it")
    people: list[CashPersonInput] = Field(
        default_factory=list,
        max_length=cash.MAX_PEOPLE,
        description="Who counted, needed except for `float`",
    )
    note: str = Field("", max_length=cash.MAX_NOTE)

    @field_validator("counted_at")
    @classmethod
    def with_zone(cls, value: datetime | None) -> datetime | None:
        """Refuses a moment without a time zone.

        :param value: The moment.
        :return: The same moment.
        :raises ValueError: Without a time zone.
        """
        if value is not None and value.tzinfo is None:
            raise ValueError("counted_at needs a time zone")
        return value


class CashCountInput(CashCountFields):
    """A count to record."""

    client_id: ClientId = None


class CashCountUpdate(CashCountFields):
    """The whole count as it shall be."""

    version: SeenNumber = Field(description=SEEN_VERSION)


class CashExpenseFields(RequestModel):
    """What an expense says."""

    text: str = Field(max_length=cash.MAX_TEXT)
    amount: Euros


class CashExpenseInput(CashExpenseFields):
    """An expense to record; its receipt follows on its own route."""

    client_id: ClientId = None


class CashExpenseUpdate(CashExpenseFields):
    """The whole expense as it shall be, its receipt stays."""

    version: SeenNumber = Field(description=SEEN_VERSION)


class CashShareInput(RequestModel):
    """The part of a line in the income."""

    line_id: uuid.UUID
    amount: Euros


class CashSplitInput(RequestModel):
    """The income split between all lines."""

    shares: list[CashShareInput] = Field(
        min_length=1, max_length=cash.MAX_LINES, description="A line left out gets nothing"
    )
    basis: str = Field(
        "", max_length=cash.MAX_NOTE, description="What it rests on, printed on the sheet"
    )
    version: Version = None


class CashConfirmInput(RequestModel):
    """The figures somebody confirms."""

    version: SeenNumber = Field(description="Version of the register the member saw")


class CashReopenInput(RequestModel):
    """Why a closed register is opened again."""

    reason: str = Field(max_length=cash.MAX_NOTE)


# --- Loading and converting ---------------------------------------------------------------------


def _not_found() -> HTTPException:
    """Answers a register the caller may not see like one that does not exist.

    :return: 404.
    """
    return HTTPException(status.HTTP_404_NOT_FOUND)


def get_register(
    cash_register_id: uuid.UUID, ctx: ApiOrganisationCashAccess, db: DbSession
) -> PlanningCashRegister:
    """Loads the register of the path if the caller may see it.

    :param cash_register_id: Id from the path.
    :param ctx: Group context with the right for the registers or the own tasks.
    :param db: Database session.
    :return: The register with its parts.
    :raises HTTPException: 404 for one of another group or one that is none of their business.
    """
    try:
        return cash.register_for(db, ctx, cash_register_id)
    except LookupError:
        raise _not_found() from None


RegisterByPath = Annotated[PlanningCashRegister, Depends(get_register)]


def get_project(
    project_id: uuid.UUID, ctx: ApiOrganisationCashAccess, db: DbSession
) -> PlanningProject:
    """Loads the project of the path.

    :param project_id: Id from the path.
    :param ctx: Group context with the right for the registers or the own tasks.
    :param db: Database session.
    :return: The project.
    :raises HTTPException: 404 for one of another group.
    """
    try:
        return project_in_group(db, ctx.group, project_id)
    except LookupError:
        raise _not_found() from None


ProjectByPath = Annotated[PlanningProject, Depends(get_project)]


def _file_out(document: PlanningAttachment | None) -> CashFileOut | None:
    """Converts a file of a register.

    :param document: The file.
    :return: The answer, ``None`` without one.
    """
    if document is None:
        return None
    return CashFileOut(
        id=document.id,
        filename=document.filename,
        content_type=document.content_type,
        size_bytes=document.size_bytes,
    )


def register_out(
    db: DbSession, ctx: GroupContext, registers: list[PlanningCashRegister]
) -> list[CashRegisterOut]:
    """Converts registers for the caller.

    :param db: Database session.
    :param ctx: Group context.
    :param registers: Registers they may see.
    :return: The answers in the same order.
    """
    files, found = cash.files_of(db, registers), []
    for register in registers:
        view = cash.view_of(db, ctx, register)
        found.append(
            CashRegisterOut(
                id=register.id,
                project_id=register.project_id,
                project_name=db.get_one(PlanningProject, register.project_id).name,
                name=register.name,
                status=register.status,
                area_id=register.area_id,
                area_name=view.area,
                money_account_id=register.money_account_id,
                people=[_person_out(each) for each in register.people],
                lines=[
                    CashLineOut(
                        id=line.id,
                        text=line.text,
                        ledger_account_id=line.ledger_account_id,
                        sphere=line.sphere,
                        tax_key=line.tax_key,
                        share=share,
                    )
                    for line, share in zip(register.lines, view.shares, strict=True)
                ],
                counts=[
                    CashCountOut(
                        id=count.id,
                        client_id=count.client_id,
                        kind=count.kind,
                        pieces=count.pieces,
                        amount=count.amount,
                        counted_at=count.counted_at,
                        people=[_person_out(each) for each in count.people],
                        note=count.note,
                    )
                    for count in register.counts
                ],
                expenses=[
                    CashExpenseOut(
                        id=each.id,
                        client_id=each.client_id,
                        text=each.text,
                        amount=each.amount,
                        receipt=_file_out(files.get(each.receipt_id)) if each.receipt_id else None,
                    )
                    for each in register.expenses
                ],
                confirmations=[
                    CashConfirmationOut(
                        name=each.name, counted=each.counted, confirmed_at=each.confirmed_at
                    )
                    for each in register.confirmations
                ],
                start=view.result.start,
                counted=view.result.counted,
                paid=view.result.expenses,
                earned=view.result.earned,
                income=view.result.income,
                split_basis=register.split_basis,
                missing=view.missing or None,  # type: ignore[arg-type]
                can_manage=view.can_manage,
                can_confirm=view.can_confirm,
                confirmed=view.confirmed,
                closed_at=register.closed_at,
                sheet=_file_out(files.get(register.protocol_id)) if register.protocol_id else None,
                version=register.version,
            )
        )
    return found


def _person_out(person: object) -> CashPersonOut:
    """Converts somebody named in a register.

    :param person: The row.
    :return: The answer.
    """
    return CashPersonOut.model_validate(person, from_attributes=True)


def _people(people: list[CashPersonInput]) -> list[Person]:
    """Reads people of a request.

    :param people: As sent.
    :return: As the service takes them.
    """
    return [Person(each.membership_id, each.name) for each in people]


def _values(body: CashRegisterInput) -> cash.RegisterValues:
    """Reads a register of a request.

    :param body: As sent.
    :return: As the service takes it.
    """
    return cash.RegisterValues(
        name=body.name,
        lines=[
            cash.LineValues(each.text, each.ledger_account_id, each.sphere, each.tax_key, each.id)
            for each in body.lines
        ],
        people=_people(body.people),
        area_id=body.area_id,
        money_account_id=body.money_account_id,
    )


def _count_values(body: CashCountFields) -> cash.CountValues:
    """Reads a count of a request.

    :param body: As sent.
    :return: As the service takes it.
    :raises PlanningError: For a key that is no note or coin.
    """
    known = {str(value): value for value in cash.DENOMINATIONS}
    if unknown := body.pieces.keys() - known.keys():
        value = sorted(unknown)[0][:20]
        raise PlanningError(
            _("Einen Schein oder eine Münze zu {value} Cent gibt es nicht.").format(value=value),
            f"pieces.{value}",
        )
    return cash.CountValues(
        kind=body.kind,
        pieces={known[value]: number for value, number in body.pieces.items()},
        amount=body.amount,
        counted_at=body.counted_at,
        people=_people(body.people),
        note=body.note,
    )


def _changed(
    db: DbSession,
    ctx: GroupContext,
    register: PlanningCashRegister,
    change: Callable[[], object],
    names: Mapping[str, str] | None = None,
) -> CashRegisterOut:
    """Runs a change of a register and answers with the register as it is then.

    :param db: Database session.
    :param ctx: Group context.
    :param register: The register.
    :param change: The change.
    :param names: Fields of the request by their name in the service, where the two differ.
    :return: The register.
    :raises HTTPException: 422 for a value that breaks a rule, 409 when somebody changed the
        register meanwhile or the storage is full, 404 when the thing is gone.
    """
    try:
        change()
    except cash.ClientIdTakenError as error:
        db.rollback()
        raise refusal(status.HTTP_409_CONFLICT, error) from None
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error, names or {}) from None
    except AttachmentFileError as error:
        db.rollback()
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    except QuotaExceededError as error:
        db.rollback()
        raise api_error(error) from error
    except LookupError:
        db.rollback()
        raise _not_found() from None
    db.commit()
    return register_out(db, ctx, [register])[0]


# --- Registers ----------------------------------------------------------------------------------


@router.get("/cash-registers")
def list_my_cash_registers_api(
    ctx: ApiOrganisationOwnAccess, db: DbSession
) -> list[CashRegisterOut]:
    """Lists the open registers the caller is responsible for or counted, across projects.

    :param ctx: Group context with ``organisation.eigene``.
    :param db: Database session.
    :return: Registers of projects that are not over.
    """
    return register_out(db, ctx, [register for register, _name in cash.my_registers(db, ctx)])


@router.get("/cash-choices")
def get_cash_choices_api(ctx: ApiOrganisationCashSetupAccess, db: DbSession) -> CashChoicesOut:
    """Names the accounts, tax areas and tax keys a register may suggest for its income.

    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :return: The choices, empty while the club keeps no books.
    """
    found = booking_choices(db, ctx.group)
    if found is None:
        return CashChoicesOut(
            keeps_books=False, ledger_accounts=[], money_accounts=[], spheres=[], tax_keys=[]
        )
    return CashChoicesOut(
        keeps_books=True,
        ledger_accounts=[CashChoiceOut(id=each.id, label=each.label) for each in found.ledgers],
        money_accounts=[
            CashChoiceOut(id=each.id, label=each.label) for each in found.money_accounts
        ],
        spheres=[CashKeyOut(key=each.key, label=_(each.label)) for each in found.spheres],
        tax_keys=[CashKeyOut(key=each.key, label=_(each.label)) for each in found.tax_keys],
    )


@router.get("/projects/{project_id}/cash-registers")
def list_cash_registers_api(
    ctx: ApiOrganisationCashAccess, db: DbSession, project: ProjectByPath
) -> list[CashRegisterOut]:
    """Lists the registers of a project: all with ``organisation.kasse``, else the own ones.

    :param ctx: Group context with the right for the registers or the own tasks.
    :param db: Database session.
    :param project: Project of the path.
    :return: Registers in their order.
    :raises HTTPException: 404 for a project of another group and for a caller who works at none
        of its registers.
    """
    registers = cash.registers_of(db, ctx, project)
    if not registers and not cash.may_manage(ctx):
        raise _not_found()
    return register_out(db, ctx, registers)


@router.post("/projects/{project_id}/cash-registers", status_code=status.HTTP_201_CREATED)
def create_cash_register_api(
    body: CashRegisterInput,
    ctx: ApiOrganisationCashSetupAccess,
    db: DbSession,
    project: ProjectByPath,
) -> CashRegisterOut:
    """Adds a register to a project.

    :param body: The register.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param project: Project of the path.
    :return: The register.
    :raises HTTPException: 404 for a project of another group, 422 for a value that breaks a rule.
    """
    try:
        register = cash.create_register(db, ctx.group, project, _values(body))
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return register_out(db, ctx, [register])[0]


@router.get("/cash-registers/{cash_register_id}")
def get_cash_register_api(
    ctx: ApiOrganisationCashAccess, db: DbSession, register: RegisterByPath
) -> CashRegisterOut:
    """Reads a register with counts, expenses and result.

    :param ctx: Group context with the right for the registers or the own tasks.
    :param db: Database session.
    :param register: Register of the path.
    :return: The register.
    """
    return register_out(db, ctx, [register])[0]


@router.put("/cash-registers/{cash_register_id}")
def update_cash_register_api(
    body: CashRegisterUpdate,
    ctx: ApiOrganisationCashSetupAccess,
    db: DbSession,
    register: RegisterByPath,
) -> CashRegisterOut:
    """Changes name, people, kinds of income and accounts of an open register.

    :param body: The whole register as it shall be.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param register: Register of the path.
    :return: The register.
    """
    return _changed(
        db,
        ctx,
        register,
        lambda: cash.update_register(db, ctx.group, register, _values(body), body.version),
    )


@router.delete("/cash-registers/{cash_register_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_cash_register_api(
    request: Request,
    ctx: ApiOrganisationCashSetupAccess,
    db: DbSession,
    register: RegisterByPath,
    version: SeenNumber | None = None,
) -> Response:
    """Deletes an open register with its counts, expenses and receipts.

    :param request: Current request.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param register: Register of the path.
    :param version: Version the caller saw, 409 if older.
    :return: Empty answer.
    :raises HTTPException: 422 for a closed register, 409 when it changed meanwhile.
    """
    del ctx  # checked by the dependency
    try:
        cash.delete_register(db, request.app.state.settings, register, version)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    except LookupError:
        db.rollback()
        raise _not_found() from None
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Counts and expenses ------------------------------------------------------------------------


@router.post(
    "/cash-registers/{cash_register_id}/counts",
    status_code=status.HTTP_201_CREATED,
    responses=repeated_answer(CashRegisterOut),
)
def add_cash_count_api(
    body: CashCountInput,
    response: Response,
    ctx: ApiOrganisationCashAccess,
    db: DbSession,
    register: RegisterByPath,
) -> CashRegisterOut:
    """Records a count, once for every ``client_id``.

    :param body: The count.
    :param response: Answer, 200 instead of 201 for a repeated ``client_id``.
    :param ctx: Group context with the right for the registers or the own tasks.
    :param db: Database session.
    :param register: Register of the path.
    :return: The register.
    """

    def record() -> None:
        """Records the count unless the app has sent it before."""
        if cash.sent_before(db, ctx, register, PlanningCashCount, body.client_id):
            response.status_code = status.HTTP_200_OK
            return
        cash.save_count(db, ctx, register, _count_values(body), client_id=body.client_id)

    return _changed(db, ctx, register, record)


@router.put("/cash-registers/{cash_register_id}/counts/{cash_count_id}")
def update_cash_count_api(
    body: CashCountUpdate,
    ctx: ApiOrganisationCashAccess,
    db: DbSession,
    register: RegisterByPath,
    cash_count_id: uuid.UUID,
) -> CashRegisterOut:
    """Corrects a count.

    :param body: The whole count as it shall be.
    :param ctx: Group context with the right for the registers or the own tasks.
    :param db: Database session.
    :param register: Register of the path.
    :param cash_count_id: The count.
    :return: The register.
    """
    return _changed(
        db,
        ctx,
        register,
        lambda: cash.save_count(
            db, ctx, register, _count_values(body), cash_count_id, body.version
        ),
    )


@router.delete("/cash-registers/{cash_register_id}/counts/{cash_count_id}")
def delete_cash_count_api(
    ctx: ApiOrganisationCashAccess,
    db: DbSession,
    register: RegisterByPath,
    cash_count_id: uuid.UUID,
    version: SeenNumber | None = None,
) -> CashRegisterOut:
    """Deletes a count.

    :param ctx: Group context with the right for the registers or the own tasks.
    :param db: Database session.
    :param register: Register of the path.
    :param cash_count_id: The count.
    :param version: Version the caller saw, 409 if older.
    :return: The register.
    """
    return _changed(
        db, ctx, register, lambda: cash.delete_count(db, register, cash_count_id, version)
    )


@router.post(
    "/cash-registers/{cash_register_id}/expenses",
    status_code=status.HTTP_201_CREATED,
    responses=repeated_answer(CashRegisterOut),
)
def add_cash_expense_api(
    request: Request,
    response: Response,
    body: CashExpenseInput,
    ctx: ApiOrganisationCashAccess,
    db: DbSession,
    register: RegisterByPath,
) -> CashRegisterOut:
    """Records something paid out of a register, once for every ``client_id``.

    Its receipt is sent on its own route.

    :param request: Current request.
    :param response: Answer, 200 instead of 201 for a repeated ``client_id``.
    :param body: The expense.
    :param ctx: Group context with the right for the registers or the own tasks.
    :param db: Database session.
    :param register: Register of the path.
    :return: The register, the new expense is the last one.
    """

    def record() -> None:
        """Records the expense unless the app has sent it before."""
        if cash.sent_before(db, ctx, register, PlanningCashExpense, body.client_id):
            response.status_code = status.HTTP_200_OK
            return
        settings = request.app.state.settings
        cash.save_expense(
            db, ctx, settings, register, body.text, body.amount, client_id=body.client_id
        )

    return _changed(db, ctx, register, record)


@router.put("/cash-registers/{cash_register_id}/expenses/{cash_expense_id}")
def update_cash_expense_api(
    request: Request,
    body: CashExpenseUpdate,
    ctx: ApiOrganisationCashAccess,
    db: DbSession,
    register: RegisterByPath,
    cash_expense_id: uuid.UUID,
) -> CashRegisterOut:
    """Corrects text and amount of an expense.

    :param request: Current request.
    :param body: The expense as it shall be.
    :param ctx: Group context with the right for the registers or the own tasks.
    :param db: Database session.
    :param register: Register of the path.
    :param cash_expense_id: The expense.
    :return: The register.
    """
    settings = request.app.state.settings
    return _changed(
        db,
        ctx,
        register,
        lambda: cash.save_expense(
            db,
            ctx,
            settings,
            register,
            body.text,
            body.amount,
            expense_id=cash_expense_id,
            version=body.version,
        ),
    )


@router.delete("/cash-registers/{cash_register_id}/expenses/{cash_expense_id}")
def delete_cash_expense_api(
    request: Request,
    ctx: ApiOrganisationCashAccess,
    db: DbSession,
    register: RegisterByPath,
    cash_expense_id: uuid.UUID,
    version: SeenNumber | None = None,
) -> CashRegisterOut:
    """Deletes an expense with its receipt.

    :param request: Current request.
    :param ctx: Group context with the right for the registers or the own tasks.
    :param db: Database session.
    :param register: Register of the path.
    :param cash_expense_id: The expense.
    :param version: Version the caller saw, 409 if older.
    :return: The register.
    """
    settings = request.app.state.settings
    return _changed(
        db,
        ctx,
        register,
        lambda: cash.delete_expense(db, settings, register, cash_expense_id, version),
    )


@router.put("/cash-registers/{cash_register_id}/expenses/{cash_expense_id}/receipt")
def put_cash_receipt_api(
    request: Request,
    ctx: ApiOrganisationCashAccess,
    db: DbSession,
    register: RegisterByPath,
    cash_expense_id: uuid.UUID,
    file: Annotated[UploadFile, File()],
) -> CashRegisterOut:
    """Stores the receipt of an expense, a photo or a PDF; it replaces the one there.

    :param request: Current request.
    :param ctx: Group context with the right for the registers or the own tasks.
    :param db: Database session.
    :param register: Register of the path.
    :param cash_expense_id: The expense.
    :param file: The upload, at most ``MAX_UPLOAD_MB``.
    :return: The register.
    """
    enforce(request, "upload", str(ctx.user.id))
    settings = request.app.state.settings
    return _changed(
        db,
        ctx,
        register,
        lambda: cash.set_receipt(
            db,
            ctx,
            settings,
            register,
            cash_expense_id,
            cash.Upload(read_upload(file.file, settings), file.filename),
        ),
    )


@router.delete("/cash-registers/{cash_register_id}/expenses/{cash_expense_id}/receipt")
def delete_cash_receipt_api(
    request: Request,
    ctx: ApiOrganisationCashAccess,
    db: DbSession,
    register: RegisterByPath,
    cash_expense_id: uuid.UUID,
) -> CashRegisterOut:
    """Deletes the receipt of an expense.

    :param request: Current request.
    :param ctx: Group context with the right for the registers or the own tasks.
    :param db: Database session.
    :param register: Register of the path.
    :param cash_expense_id: The expense.
    :return: The register.
    """
    settings = request.app.state.settings
    return _changed(
        db,
        ctx,
        register,
        lambda: cash.set_receipt(db, ctx, settings, register, cash_expense_id, None),
    )


# --- Files --------------------------------------------------------------------------------------


@router.get(
    "/cash-registers/{cash_register_id}/files/{cash_file_id}",
    response_class=Response,
    responses=file_answer(UPLOADED, ranges=True),
)
def get_cash_file_api(
    request: Request,
    ctx: ApiOrganisationCashAccess,
    db: DbSession,
    register: RegisterByPath,
    cash_file_id: uuid.UUID,
) -> Response:
    """Sends a receipt or the signed-off PDF of a register, answering ``Range`` with ``206``.

    :param request: Current request.
    :param ctx: Group context with the right for the registers or the own tasks.
    :param db: Database session.
    :param register: Register of the path.
    :param cash_file_id: The file.
    :return: The file with its name.
    :raises HTTPException: 404 for a file that does not belong to the register.
    """
    del ctx  # checked by the dependency
    try:
        document = cash.file_of(db, register, cash_file_id)
        return file_store(request.app.state.settings).response(
            request,
            file_key(document),
            document.content_type,
            FILE_HEADERS,
            filename=document.filename,
        )
    except (LookupError, FileNotFoundError):
        raise _not_found() from None


@router.get(
    "/cash-registers/{cash_register_id}/sheet", response_class=Response, responses=file_answer(PDF)
)
def get_cash_sheet_api(
    request: Request, ctx: ApiOrganisationCashAccess, db: DbSession, register: RegisterByPath
) -> Response:
    """Sends the PDF of a register: to count by hand, as it stands, or the signed-off one.

    :param request: Current request.
    :param ctx: Group context with the right for the registers or the own tasks.
    :param db: Database session.
    :param register: Register of the path.
    :return: The PDF.
    """
    settings = request.app.state.settings
    if register.protocol_id is not None:
        return get_cash_file_api(request, ctx, db, register, register.protocol_id)
    enforce(request, "shifts", str(ctx.user.id))
    pdf = render_sheet(load_sheet(db, ctx.group, settings, register))
    return Response(
        pdf, media_type="application/pdf", headers={"Cache-Control": "private, no-store"}
    )


# --- Closing ------------------------------------------------------------------------------------


@router.post("/cash-registers/{cash_register_id}/split")
def split_cash_register_api(
    body: CashSplitInput, ctx: ApiOrganisationCashAccess, db: DbSession, register: RegisterByPath
) -> CashRegisterOut:
    """Splits the income between the lines; needed with more than one.

    :param body: The shares, they add up to the income.
    :param ctx: Group context with the right for the registers or the own tasks.
    :param db: Database session.
    :param register: Register of the path.
    :return: The register.
    """
    amounts = {each.line_id: each.amount for each in body.shares}
    names = {
        f"share_{each.line_id}": f"shares.{place}.amount" for place, each in enumerate(body.shares)
    }
    return _changed(
        db,
        ctx,
        register,
        lambda: cash.split_income(db, register, amounts, body.basis, body.version),
        names,
    )


@router.post("/cash-registers/{cash_register_id}/confirm")
def confirm_cash_register_api(
    request: Request,
    body: CashConfirmInput,
    ctx: ApiOrganisationCashAccess,
    db: DbSession,
    register: RegisterByPath,
) -> CashRegisterOut:
    """Confirms the figures; the second member closes the register.

    One of the two must have neither counted nor entered or corrected a count (#1126).

    :param request: Current request.
    :param body: Version the member saw.
    :param ctx: Group context with the right for the registers or the own tasks.
    :param db: Database session.
    :param register: Register of the path.
    :return: The register.
    :raises HTTPException: 403 through the MCP server, a person confirms.
    """
    refuse_assistant(ctx, _("Das Bestätigen einer Kassenabrechnung"))
    settings = request.app.state.settings
    return _changed(
        db, ctx, register, lambda: cash.confirm(db, ctx, settings, register, body.version)
    )


@router.post("/cash-registers/{cash_register_id}/reopen")
def reopen_cash_register_api(
    request: Request,
    body: CashReopenInput,
    ctx: ApiOrganisationCashSetupAccess,
    db: DbSession,
    register: RegisterByPath,
) -> CashRegisterOut:
    """Opens a closed register again to correct it; the confirmations are gone then.

    :param request: Current request.
    :param body: The reason, for the history.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param register: Register of the path.
    :return: The register.
    :raises HTTPException: 403 through the MCP server, the confirmations of two people would be
        gone (#1078).
    """
    refuse_assistant(ctx, _("Das Wiederöffnen einer Kasse"))
    settings = request.app.state.settings
    return _changed(db, ctx, register, lambda: cash.reopen(db, settings, register, body.reason))


add_event_routes(
    router,
    path="/cash-registers/{cash_register_id}",
    kind_key=cash.CASH_KIND,
    loader=RegisterByPath,
    name="cash_register",
    label="a cash register",
)
