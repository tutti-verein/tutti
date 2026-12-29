# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of fee kinds, fees and bank data below ``/api/v1/g/{slug}/register`` (#719).

Four routers. The **fee kinds** (``/fee-kinds``) are what the club charges; they are listed with
the fees right or the setup right and created, changed and deleted with ``mitglieder.einrichten``.
The **settings** (``/fee-settings``) hold the creditor identifier and the account of the club for
direct debits and say whether the bank data are unlocked (``DATA_ENCRYPTION_KEY`` set). The
**fees of a person** (``/people/{id}/fees``) and the **bank data of a person**
(``/people/{id}/bank``) need ``mitglieder.beitraege`` for every
call, also for reading: ``mitglieder.lesen`` sees none of it. The IBAN is never returned, only a
masked hint; it can only be set or removed. A person or object of another club answers 404, bad
input 422, a taken name or reference, a fee kind in use and locked bank data 409.
"""

import uuid
from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import Field
from sqlalchemy.orm import Session

from tutti import data_crypto
from tutti.access import ApiGroupAccess, refuse_assistant
from tutti.api.errors import refusal
from tutti.api.models import (
    BlankText,
    Omittable,
    OptionalText,
    RequestModel,
    ResponseModel,
    Shown,
    iban_changes,
)
from tutti.db import DbSession
from tutti.i18n import _
from tutti.models import PaymentMethod, RegisterFeeKind, RegisterPerson
from tutti.models.register import FeeRhythm
from tutti.modules.mitglieder import bank_log, fee_entities
from tutti.modules.mitglieder import fees as service
from tutti.modules.mitglieder.access import (
    FEES,
    SETUP,
    ApiRegisterFeesAccess,
    ApiRegisterSetupAccess,
    account_scope,
)
from tutti.modules.mitglieder.people import RegisterPersonError, find_person

kind_router = APIRouter(prefix="/api/v1/g/{slug}/register/fee-kinds", tags=["register"])
settings_router = APIRouter(prefix="/api/v1/g/{slug}/register/fee-settings", tags=["register"])
fee_router = APIRouter(
    prefix="/api/v1/g/{slug}/register/people/{person_id}/fees", tags=["register"]
)
bank_router = APIRouter(
    prefix="/api/v1/g/{slug}/register/people/{person_id}/bank", tags=["register"]
)


class FeeKindOut(ResponseModel):
    """A fee kind of the club or a further legal entity."""

    id: uuid.UUID
    name: str
    books_id: uuid.UUID = Field(
        description="Books of the legal entity the fee goes to, for the club itself the id of the "
        "account"
    )
    legal_entity: str = Field(description="Name of that legal entity")
    amount: Decimal = Field(description="Euros per payment as decimal text")
    rhythm: FeeRhythm
    due_month: int = Field(description="Month it falls due (first month of the cycle), 1 to 12")
    due_day: int = Field(description="Day of that month, 1 to 28")
    suggest_max_age: int | None = Field(description="Suggested up to this age, `null` for none")
    suggest_status_id: uuid.UUID | None = Field(description="Suggested for people with this status")
    family: bool = Field(description="One person pays for several")
    archived: bool
    in_use: int = Field(description="How many fees of people use the kind")


class FeeKindIn(RequestModel):
    """A fee kind to create."""

    name: str = Field(min_length=1, max_length=service.MAX_NAME)
    amount: Decimal = Field(ge=0, le=service.MAX_AMOUNT, decimal_places=2)
    rhythm: FeeRhythm = FeeRhythm.YEARLY
    due_month: int = Field(1, ge=1, le=12)
    due_day: int = Field(1, ge=1, le=28)
    suggest_max_age: int | None = Field(None, ge=0, le=120)
    suggest_status_id: uuid.UUID | None = None
    family: bool = False
    books_id: uuid.UUID | None = Field(
        None,
        description="Books of the legal entity the fee goes to (`legal_entities` of the settings); "
        "left out: the club itself",
    )


class FeeKindPatch(RequestModel):
    """Changes of a fee kind; fields left out stay."""

    name: Omittable[str] = Field(None, min_length=1, max_length=service.MAX_NAME)
    amount: Omittable[Decimal] = Field(None, ge=0, le=service.MAX_AMOUNT, decimal_places=2)
    rhythm: Omittable[FeeRhythm] = None
    due_month: Omittable[int] = Field(None, ge=1, le=12)
    due_day: Omittable[int] = Field(None, ge=1, le=28)
    suggest_max_age: int | None = Field(None, ge=0, le=120, description="`null` removes it")
    suggest_status_id: uuid.UUID | None = Field(None, description="`null` removes it")
    family: Omittable[bool] = None
    archived: Omittable[bool] = Field(None, description="An archived kind cannot be assigned")
    books_id: Omittable[uuid.UUID] = Field(
        None,
        description="Books of the legal entity the fee goes to; `409` once somebody has the fee or "
        "a run used it",
    )


class LegalEntityOut(ResponseModel):
    """What a legal entity of the club collects its fees with."""

    books_id: uuid.UUID = Field(description="Its books, for the club itself the id of the account")
    name: str
    main: bool = Field(description="It is the club itself")
    creditor_id: OptionalText = Field(
        description="Creditor identifier for direct debits, `null` when unset"
    )
    has_iban: bool = Field(description="Whether the account for the credit is stored")
    iban_hint: OptionalText = Field(description="Country and last four digits of it")
    account_holder: OptionalText = Field(
        description="Holder of that account, `null` for the name of the legal entity"
    )
    honorary_exempt: bool = Field(description="Honorary members pay it no fee")


class FeeSettingsOut(ResponseModel):
    """Settings of the fees of the club."""

    creditor_id: OptionalText = Field(
        description="Creditor identifier for direct debits, `null` when unset"
    )
    has_iban: bool = Field(description="Whether the account for the credit is stored")
    iban_hint: OptionalText = Field(
        description="Country and last four digits of it, for example `DE•• •••• 3000`"
    )
    account_holder: OptionalText = Field(
        description="Holder of that account, `null` for the name of the club"
    )
    honorary_exempt: bool = Field(description="Honorary members pay the club no fee")
    data_encryption_available: bool = Field(
        description="`false` while `DATA_ENCRYPTION_KEY` is not set: IBANs cannot be stored or read"
    )
    legal_entities: list[LegalEntityOut] = Field(
        description="Every legal entity that may charge fees: first the club itself, whose data "
        "are also the fields above, then further ones like a friends' association"
    )


class FeeSettingsPatch(RequestModel):
    """Changes of the settings of one legal entity; fields left out stay."""

    books_id: uuid.UUID | None = Field(
        None, description="Books of the legal entity; left out: the club itself"
    )
    creditor_id: BlankText = Field(None, max_length=40, description="Empty removes it")
    iban: Annotated[str, Shown(max_length=service.MAX_IBAN)] | None = Field(
        None,
        description="Account of the legal entity the direct debits are credited to, stored "
        "encrypted; `null` removes it. `409` while `DATA_ENCRYPTION_KEY` is not set",
    )
    account_holder: BlankText = Field(
        None, max_length=service.MAX_NAME, description="Empty for the name of the legal entity"
    )
    honorary_exempt: Omittable[bool] = Field(
        None,
        description="Honorary members pay the legal entity no fee: whoever has a status of that "
        "meaning on the day a fee falls due; what was charged before stays",
    )


class PersonFeeOut(ResponseModel):
    """A fee of a person."""

    id: uuid.UUID
    fee_kind_id: uuid.UUID
    fee_kind_name: str
    valid_from: date
    valid_to: date | None
    amount: Decimal = Field(
        description="What is charged per payment: 0 when exempt or free as an honorary member, "
        "else the own amount or the one of the kind"
    )
    own_amount: Decimal | None = Field(
        description="The amount of this assignment, `null` for the kind's"
    )
    exempt: bool
    honorary_exempt: bool = Field(
        description="Free today because honorary members pay the legal entity no fee "
        "(`honorary_exempt` of the settings)"
    )
    payer_person_id: uuid.UUID | None = Field(description="Who pays for a family fee")
    payer_name: OptionalText = Field(None, description="Name of who pays for a family fee")
    remark: OptionalText


class PersonFeeIn(RequestModel):
    """A fee to assign to a person."""

    fee_kind_id: uuid.UUID
    valid_from: date
    valid_to: date | None = None
    amount: Decimal | None = Field(None, ge=0, le=service.MAX_AMOUNT, decimal_places=2)
    exempt: bool = False
    payer_person_id: uuid.UUID | None = None
    remark: str | None = Field(None, max_length=service.MAX_REMARK)


class PersonFeePatch(RequestModel):
    """Changes of a fee of a person; fields left out stay."""

    fee_kind_id: Omittable[uuid.UUID] = None
    valid_from: Omittable[date] = None
    valid_to: date | None = Field(None, description="`null` removes the end")
    amount: Decimal | None = Field(
        None, ge=0, le=service.MAX_AMOUNT, decimal_places=2, description="`null` uses the kind's"
    )
    exempt: Omittable[bool] = None
    payer_person_id: uuid.UUID | None = Field(None, description="`null` removes it")
    remark: BlankText = Field(None, max_length=service.MAX_REMARK)


class MandateOut(ResponseModel):
    """The SEPA mandate of a person for a further legal entity."""

    books_id: uuid.UUID = Field(description="Books of the legal entity")
    legal_entity: str
    mandate_reference: str | None
    mandate_date: date | None
    mandate_first_used: date | None
    mandate_last_used: date | None
    mandate_state: service.MandateState = Field(
        description="As for the bank data, `none` without a mandate"
    )


class BankOut(ResponseModel):
    """The bank data of a person; the IBAN is only shown masked."""

    exists: bool = Field(description="`false` when nothing is stored for the person")
    data_encryption_available: bool = Field(
        description="`false` while `DATA_ENCRYPTION_KEY` is not set"
    )
    payment_method: PaymentMethod
    has_iban: bool
    iban_hint: OptionalText = Field(
        description="Country and last four digits, for example `DE•• •••• 3000`"
    )
    bic: OptionalText
    holder_name: OptionalText
    holder_person_id: uuid.UUID | None
    mandate_reference: str | None
    mandate_date: date | None
    mandate_first_used: date | None
    mandate_last_used: date | None
    mandate_state: service.MandateState = Field(
        description="`none`, `active`, `expired` (36 months without use) or `iban_changed` "
        "(signed for another account; nothing is collected before the reference or the day of "
        "the mandate is renewed). The `mandate_` fields here are those for the club itself"
    )
    mandates: list[MandateOut] = Field(
        description="One entry for each further legal entity of the club, also without a mandate; "
        "empty when there is none"
    )


class MandateFieldsPatch(RequestModel):
    """Changes of a SEPA mandate; fields left out stay."""

    mandate_reference: str | None = Field(
        None, max_length=35, description="Empty: made from the member number once a day is set"
    )
    mandate_date: date | None = Field(None, description="Day the mandate was signed")
    mandate_first_used: date | None = None
    mandate_last_used: date | None = None


class BankPatch(RequestModel):
    """Changes of the bank data; fields left out stay."""

    payment_method: Omittable[PaymentMethod] = None
    iban: Annotated[str, Shown(max_length=service.MAX_IBAN)] | None = Field(
        None,
        description="A new IBAN, checked and stored encrypted; `null` removes it. "
        "`409` while `DATA_ENCRYPTION_KEY` is not set",
    )
    bic: BlankText = Field(None, max_length=20)
    holder_name: BlankText = Field(None, max_length=service.MAX_NAME)
    holder_person_id: uuid.UUID | None = Field(None, description="`null` removes it")
    mandate_reference: str | None = Field(
        None, max_length=35, description="Empty: made from the member number once a day is set"
    )
    mandate_date: date | None = Field(None, description="Day the mandate was signed")
    mandate_first_used: date | None = None
    mandate_last_used: date | None = None


def refuse(error: service.RegisterFeeError | RegisterPersonError) -> HTTPException:
    """Turns a refused change into the HTTP answer.

    :param error: The error of a service.
    :return: The exception to raise; a 404 carries no text.
    """
    return refusal(error.status, error)


def get_person(ctx: ApiGroupAccess, db: DbSession, person_id: uuid.UUID) -> RegisterPerson:
    """Loads a person of the club of the group.

    :param ctx: Group context.
    :param db: Database session.
    :param person_id: Id from the path.
    :return: The person.
    :raises HTTPException: 404 for an unknown person or one of another club.
    """
    try:
        return find_person(db, account_scope(ctx), person_id)
    except RegisterPersonError as error:
        raise refuse(error) from error


def kind_out(names: Mapping[uuid.UUID, str], kind: RegisterFeeKind, in_use: int) -> FeeKindOut:
    """Builds the answer for a fee kind.

    :param names: Names of the legal entities by their books, read once for the whole answer.
    :param kind: The kind.
    :param in_use: Number of assignments.
    :return: The answer.
    """
    return FeeKindOut(
        id=kind.id,
        name=kind.name,
        books_id=kind.books_id,
        legal_entity=names[kind.books_id],
        amount=kind.amount,
        rhythm=kind.rhythm,
        due_month=kind.due_month,
        due_day=kind.due_day,
        suggest_max_age=kind.suggest_max_age,
        suggest_status_id=kind.suggest_status_id,
        family=kind.family,
        archived=kind.archived,
        in_use=in_use,
    )


def fee_out(row: service.PersonFeeRow) -> PersonFeeOut:
    """Builds the answer for a fee of a person.

    :param row: The fee with its kind and amount.
    :return: The answer.
    """
    return PersonFeeOut(
        id=row.entry.id,
        fee_kind_id=row.kind.id,
        fee_kind_name=row.kind.name,
        valid_from=row.entry.valid_from,
        valid_to=row.entry.valid_to,
        amount=row.amount,
        own_amount=row.entry.amount,
        exempt=row.entry.exempt,
        honorary_exempt=row.honorary,
        payer_person_id=row.entry.payer_person_id,
        payer_name=service_name(row.payer),
        remark=row.entry.remark,
    )


def service_name(person: RegisterPerson | None) -> str:
    """Writes the name of a person, empty for none.

    :param person: The person or ``None``.
    :return: ``first last``.
    """
    if person is None:
        return ""
    return " ".join(part for part in (person.first_name, person.last_name) if part)


def mandates_out(db: Session, person: RegisterPerson, on: date | None = None) -> list[MandateOut]:
    """Builds the entries of the mandates for the further legal entities.

    :param db: Database session.
    :param person: The person.
    :param on: The day the state is computed for, today when left out.
    :return: One entry for each such entity, by name.
    """
    given = fee_entities.further_mandates(db, [person.id])[person.id]
    found = []
    for entity in fee_entities.entities(db, person.account_id)[1:]:
        row = given.get(entity.id)
        found.append(
            MandateOut(
                books_id=entity.id,
                legal_entity=entity.name,
                mandate_reference=row.mandate_reference if row else None,
                mandate_date=row.mandate_date if row else None,
                mandate_first_used=row.mandate_first_used if row else None,
                mandate_last_used=row.mandate_last_used if row else None,
                mandate_state=service.mandate_state(row, on),
            )
        )
    return found


def bank_out(
    request: Request, db: Session, person: RegisterPerson, on: date | None = None
) -> BankOut:
    """Builds the answer for the bank data of a person.

    :param request: Current request (the settings say whether the bank data are unlocked).
    :param db: Database session.
    :param person: The person.
    :param on: The day the mandate state is computed for, today when left out.
    :return: The answer; the IBAN itself is never part of it.
    """
    available = data_crypto.available(request.app.state.settings)
    row, mandates = service.get_bank(db, person), mandates_out(db, person, on)
    if row is None:
        return BankOut(
            exists=False,
            data_encryption_available=available,
            payment_method=PaymentMethod.TRANSFER,
            has_iban=False,
            iban_hint="",
            bic="",
            holder_name="",
            holder_person_id=None,
            mandate_reference=None,
            mandate_date=None,
            mandate_first_used=None,
            mandate_last_used=None,
            mandate_state=service.MandateState.NONE,
            mandates=mandates,
        )
    return BankOut(
        exists=True,
        data_encryption_available=available,
        payment_method=row.payment_method,
        has_iban=bool(row.iban_token),
        iban_hint=row.iban_hint,
        bic=row.bic,
        holder_name=row.holder_name,
        holder_person_id=row.holder_person_id,
        mandate_reference=row.mandate_reference,
        mandate_date=row.mandate_date,
        mandate_first_used=row.mandate_first_used,
        mandate_last_used=row.mandate_last_used,
        mandate_state=service.mandate_state(row, on),
        mandates=mandates,
    )


# ---- fee kinds -----------------------------------------------------------------------------


@kind_router.get("", response_model=list[FeeKindOut])
def list_kinds(ctx: ApiGroupAccess, db: DbSession) -> list[FeeKindOut]:
    """Lists the fee kinds of the club, archived ones included.

    :param ctx: Group context; the fees or the setup right is needed.
    :param db: Database session.
    :return: The kinds in the order of the list.
    :raises HTTPException: 403 without ``mitglieder.beitraege`` and ``mitglieder.einrichten``.
    """
    if not (ctx.can(FEES) or ctx.can(SETUP)):
        raise HTTPException(status.HTTP_403_FORBIDDEN)
    kinds = service.list_kinds(db, account_scope(ctx))
    usage = service.kind_usage(db, [kind.id for kind in kinds])
    names = fee_entities.entity_names(db, account_scope(ctx))
    return [kind_out(names, kind, usage.get(kind.id, 0)) for kind in kinds]


def fee_values(
    body: FeeKindIn | FeeKindPatch | PersonFeeIn | PersonFeePatch, *, only_sent: bool = False
) -> dict[str, Any]:
    """Turns a request body into the values the service checks.

    The amount stays a number: as text its "1.000" would be read like a typed amount, a thousand
    euros instead of one (#1013).

    :param body: The checked body.
    :param only_sent: Leave out the fields the client did not send (for a change).
    :return: The values by field.
    """
    values = body.model_dump(exclude_unset=only_sent, mode="json")
    if "amount" in values:
        values["amount"] = body.amount
    return values


@kind_router.post("", response_model=FeeKindOut, status_code=status.HTTP_201_CREATED)
def create_kind(ctx: ApiRegisterSetupAccess, db: DbSession, body: FeeKindIn) -> FeeKindOut:
    """Creates a fee kind at the end of the list.

    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session.
    :param body: The kind.
    :return: The new kind.
    :raises HTTPException: 409 for a taken name, 422 for bad input.
    """
    try:
        kind = service.create_kind(db, account_scope(ctx), fee_values(body))
    except service.RegisterFeeError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return kind_out(fee_entities.entity_names(db, kind.account_id), kind, 0)


@kind_router.patch("/{fee_kind_id}", response_model=FeeKindOut)
def update_kind(
    ctx: ApiRegisterSetupAccess, db: DbSession, fee_kind_id: uuid.UUID, body: FeeKindPatch
) -> FeeKindOut:
    """Changes a fee kind.

    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session.
    :param fee_kind_id: Id of the kind.
    :param body: The changes.
    :return: The kind.
    :raises HTTPException: 404 for a kind of another club, 409 for a taken name, 422.
    """
    try:
        kind = service.find_kind(db, account_scope(ctx), fee_kind_id)
        service.update_kind(db, account_scope(ctx), kind, fee_values(body, only_sent=True))
    except service.RegisterFeeError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    names = fee_entities.entity_names(db, kind.account_id)
    return kind_out(names, kind, service.kind_usage(db, [kind.id]).get(kind.id, 0))


@kind_router.delete("/{fee_kind_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_kind(ctx: ApiRegisterSetupAccess, db: DbSession, fee_kind_id: uuid.UUID) -> Response:
    """Deletes a fee kind nobody uses.

    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session.
    :param fee_kind_id: Id of the kind.
    :return: Empty answer.
    :raises HTTPException: 404 for a kind of another club, 409 when it is in use.
    """
    try:
        kind = service.find_kind(db, account_scope(ctx), fee_kind_id)
        service.delete_kind(db, account_scope(ctx), kind)
    except service.RegisterFeeError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---- settings ------------------------------------------------------------------------------


def settings_out(request: Request, db: DbSession, ctx: ApiGroupAccess) -> FeeSettingsOut:
    """Builds the answer for the settings.

    :param request: Current request.
    :param db: Database session.
    :param ctx: Group context.
    :return: The settings, the IBAN only masked.
    """
    account_id, found = account_scope(ctx), []
    for entity in fee_entities.entities(db, account_id):
        row = fee_entities.creditor_of(db, account_id, entity.id)
        found.append(
            LegalEntityOut(
                books_id=entity.id,
                name=entity.name,
                main=entity.main,
                creditor_id=row.creditor_id if row else "",
                has_iban=bool(row and row.iban_token),
                iban_hint=row.iban_hint if row else "",
                account_holder=row.account_holder if row else "",
                honorary_exempt=row is not None and row.honorary_exempt,
            )
        )
    club = found[0]
    return FeeSettingsOut(
        creditor_id=club.creditor_id,
        has_iban=club.has_iban,
        iban_hint=club.iban_hint,
        account_holder=club.account_holder,
        honorary_exempt=club.honorary_exempt,
        data_encryption_available=data_crypto.available(request.app.state.settings),
        legal_entities=found,
    )


@settings_router.get("", response_model=FeeSettingsOut)
def get_settings(request: Request, ctx: ApiGroupAccess, db: DbSession) -> FeeSettingsOut:
    """Reads the settings of the fees.

    :param request: Current request.
    :param ctx: Group context; the fees or the setup right is needed.
    :param db: Database session.
    :return: Creditor identifier, account of the club and whether the bank data are unlocked.
    :raises HTTPException: 403 without ``mitglieder.beitraege`` and ``mitglieder.einrichten``.
    """
    if not (ctx.can(FEES) or ctx.can(SETUP)):
        raise HTTPException(status.HTTP_403_FORBIDDEN)
    return settings_out(request, db, ctx)


@settings_router.patch("", response_model=FeeSettingsOut)
def patch_settings(
    request: Request, ctx: ApiRegisterSetupAccess, db: DbSession, body: FeeSettingsPatch
) -> FeeSettingsOut:
    """Changes the settings of the fees.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session.
    :param body: The changes.
    :return: The settings.
    :raises HTTPException: 403 for an IBAN sent by an assistant, 404 for books of another club, 409
        while the bank data are locked, 422 for a creditor identifier or IBAN of the wrong shape.
    """
    if "iban" in body.model_fields_set:
        refuse_assistant(ctx, _("Das Eintragen von Bankdaten"))
    # Also when nothing else was sent, else unknown books would look like saved ones
    if fee_entities.find_entity(db, account_scope(ctx), body.books_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    try:
        if body.creditor_id is not None:
            service.set_creditor_id(db, account_scope(ctx), body.creditor_id, body.books_id)
        account = iban_changes(
            body.model_dump(
                exclude_unset=True, exclude={"creditor_id", "books_id", "honorary_exempt"}
            )
        )
        if account:
            service.set_club_account(
                db, request.app.state.settings, account_scope(ctx), account, body.books_id
            )
        if body.honorary_exempt is not None:
            service.set_honorary_exempt(db, account_scope(ctx), body.honorary_exempt, body.books_id)
    except service.RegisterFeeError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return settings_out(request, db, ctx)


# ---- fees of a person ----------------------------------------------------------------------


@fee_router.get("", response_model=list[PersonFeeOut])
def list_person_fees(
    ctx: ApiRegisterFeesAccess, db: DbSession, person_id: uuid.UUID
) -> list[PersonFeeOut]:
    """Lists the fees of a person, the running ones first.

    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session.
    :param person_id: Id of the person.
    :return: The fees.
    :raises HTTPException: 404 for an unknown person or one of another club.
    """
    person = get_person(ctx, db, person_id)
    return [fee_out(row) for row in service.person_fees(db, person)]


@fee_router.post("", response_model=PersonFeeOut, status_code=status.HTTP_201_CREATED)
def add_person_fee(
    ctx: ApiRegisterFeesAccess, db: DbSession, person_id: uuid.UUID, body: PersonFeeIn
) -> PersonFeeOut:
    """Assigns a fee kind to a person.

    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session.
    :param person_id: Id of the person.
    :param body: The fee.
    :return: The new fee.
    :raises HTTPException: 404, 409 for an archived kind, 422 for bad input.
    """
    person = get_person(ctx, db, person_id)
    try:
        entry = service.add_fee(db, ctx, person, fee_values(body))
    except service.RegisterFeeError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return fee_out(next(row for row in service.person_fees(db, person) if row.entry.id == entry.id))


@fee_router.patch("/{fee_id}", response_model=PersonFeeOut)
def update_person_fee(
    ctx: ApiRegisterFeesAccess,
    db: DbSession,
    person_id: uuid.UUID,
    fee_id: uuid.UUID,
    body: PersonFeePatch,
) -> PersonFeeOut:
    """Changes a fee of a person.

    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session.
    :param person_id: Id of the person.
    :param fee_id: Id of the fee.
    :param body: The changes.
    :return: The fee.
    :raises HTTPException: 404, 422.
    """
    person = get_person(ctx, db, person_id)
    try:
        entry = service.find_fee(db, person, fee_id)
        service.update_fee(db, ctx, person, entry, fee_values(body, only_sent=True))
    except service.RegisterFeeError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return fee_out(next(row for row in service.person_fees(db, person) if row.entry.id == entry.id))


@fee_router.delete("/{fee_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_person_fee(
    ctx: ApiRegisterFeesAccess, db: DbSession, person_id: uuid.UUID, fee_id: uuid.UUID
) -> Response:
    """Removes a fee of a person.

    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session.
    :param person_id: Id of the person.
    :param fee_id: Id of the fee.
    :return: Empty answer.
    :raises HTTPException: 404 for an unknown person or fee.
    """
    person = get_person(ctx, db, person_id)
    try:
        service.delete_fee(db, ctx, person, service.find_fee(db, person, fee_id))
    except service.RegisterFeeError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---- bank data -----------------------------------------------------------------------------


@bank_router.get("", response_model=BankOut)
def get_bank(
    request: Request, ctx: ApiRegisterFeesAccess, db: DbSession, person_id: uuid.UUID
) -> BankOut:
    """Reads the bank data of a person; the IBAN only masked.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session.
    :param person_id: Id of the person.
    :return: The bank data, ``exists: false`` when nothing is stored.
    :raises HTTPException: 404 for an unknown person or one of another club.
    """
    person = get_person(ctx, db, person_id)
    if service.get_bank(db, person) is not None:
        bank_log.record(db, ctx, bank_log.VIEW, person)
        db.commit()
    return bank_out(request, db, person)


@bank_router.patch("", response_model=BankOut)
def patch_bank(
    request: Request,
    ctx: ApiRegisterFeesAccess,
    db: DbSession,
    person_id: uuid.UUID,
    body: BankPatch,
) -> BankOut:
    """Changes the bank data of a person; fields left out stay.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session.
    :param person_id: Id of the person.
    :param body: The changes.
    :return: The bank data, the IBAN masked.
    :raises HTTPException: 403 for an IBAN sent by an assistant, 404, 409 for locked bank data or
        a taken reference, 422 for an invalid IBAN, BIC or day.
    """
    # Where money comes from is entered by a person, as in the accounting module (#1078)
    if "iban" in body.model_fields_set:
        refuse_assistant(ctx, _("Das Eintragen von Bankdaten"))
    person = get_person(ctx, db, person_id)
    try:
        service.set_bank(
            db,
            request.app.state.settings,
            ctx,
            person,
            iban_changes(body.model_dump(exclude_unset=True, mode="json")),
        )
    except service.RegisterFeeError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return bank_out(request, db, person)


@bank_router.patch("/mandates/{books_id}", response_model=BankOut)
def patch_mandate(
    request: Request,
    ctx: ApiRegisterFeesAccess,
    db: DbSession,
    person_id: uuid.UUID,
    books_id: uuid.UUID,
    body: MandateFieldsPatch,
) -> BankOut:
    """Changes the mandate of a person for a legal entity; fields left out stay (#1391).

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session.
    :param person_id: Id of the person.
    :param books_id: Books of the legal entity; those of the club itself change the mandate of the
        bank data.
    :param body: The changes.
    :return: The bank data with all mandates.
    :raises HTTPException: 404 for an unknown person or books of another club, 409 for a taken
        reference, 422 for a wrong day.
    """
    person = get_person(ctx, db, person_id)
    try:
        service.set_mandate(
            db,
            request.app.state.settings,
            ctx,
            person,
            books_id,
            body.model_dump(exclude_unset=True, mode="json"),
        )
    except service.RegisterFeeError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return bank_out(request, db, person)


@bank_router.delete("", status_code=status.HTTP_204_NO_CONTENT)
def delete_bank(ctx: ApiRegisterFeesAccess, db: DbSession, person_id: uuid.UUID) -> Response:
    """Removes all bank data of a person.

    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session.
    :param person_id: Id of the person.
    :return: Empty answer.
    :raises HTTPException: 403 through the MCP server (#1078), 404 for an unknown person or one
        without bank data.
    """
    refuse_assistant(ctx, _("Das Löschen von Bankdaten"))
    person = get_person(ctx, db, person_id)
    if not service.delete_bank(db, ctx, person):
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
