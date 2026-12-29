# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fee kinds, fees of people, bank data and SEPA mandates of the card index (#719).

**Fee kinds** (``register_fee_kinds``) are what the club charges: a name, an amount, a rhythm
(yearly, half-yearly, quarterly, monthly), the month and day it falls due, an optional hint who
the kind is meant for (a maximum age or a status; it only *suggests*, nothing assigns a kind by
itself) and whether it is a family fee. A kind in use cannot be deleted, only archived.

**Fees of a person** (``register_person_fees``) assign a kind for a time (``valid_from`` to the
open or last day), with a different amount if wanted, or free of charge (``exempt``, honorary
members). For a family fee ``payer_person_id`` names the person who pays for the whole family.

**Bank data** (``register_bank_accounts``): payment method, IBAN, BIC, holder and the SEPA mandate
(reference, day signed, first and last use). The IBAN is checked (country length, check digits
modulo 97) and stored only encrypted (``data_crypto``) with a masked hint for the display; it is
never shown again, a change replaces it. Without ``DATA_ENCRYPTION_KEY`` the bank data are locked
(``DataLockedError`` becomes a 409 with a hint). The mandate reference is made from the member
number and unique in the club. A mandate expires 36 months after its last use (or its signing
when never used); ``mandate_state`` says so for the direct debit (#720).

All of it belongs to the fees right (``mitglieder.beitraege``), only the member themselves also sees
their own bank data masked on "Meine Daten" (``own.own_bank``, #1240); the history of a person only
records that fees or bank data changed, never an IBAN (the hint and the other fields are not
written either). The exception is a leaving, which belongs to who keeps the card index: it ends
the fees of the person and those they pay for others (``end_fees``, #1224). The creditor
identifier of the club is a setting of the account. Nothing here commits; the caller owns the
transaction.

**Legal entities** (#1391): a kind belongs to the club or to a further legal entity of the account,
e.g. its friends' association, which collects with a creditor identifier, a bank account and
mandates of its own (``fee_entities``). IBAN and payment method of a person count for all of them.

Whoever changes an assignment that exists locks the people it hangs on, then the assignments, both
by id (``lock_fees_of_people``, ``_hold_fee``): rows of a person come before the change number of
the card index (``change_seq``), and somebody may delete the person or let them leave meanwhile. No
group is locked for them: a fee raises no change number and decides on no membership.
"""

import calendar
import re
import uuid
from collections import defaultdict
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from enum import StrEnum

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tutti import data_crypto
from tutti.access import GroupContext
from tutti.amounts import plain_amount
from tutti.clock import today
from tutti.config import Settings
from tutti.date_limits import check_days
from tutti.groups.account_lock import stay_in_account
from tutti.history.service import record_event
from tutti.i18n import _
from tutti.iban import iban_hint, normalize_iban, valid_iban
from tutti.models import (
    FeeRhythm,
    MandateFields,
    PaymentMethod,
    RegisterBankAccount,
    RegisterFeeKind,
    RegisterFeeRunKind,
    RegisterMandate,
    RegisterPerson,
    RegisterPersonFee,
    RegisterStatusPeriod,
    RegisterValue,
    ValueKind,
)
from tutti.modules.mitglieder import bank_log, fee_entities
from tutti.modules.mitglieder.events import lock_people
from tutti.modules.mitglieder.history import PERSON_KIND
from tutti.modules.mitglieder.people import display_name
from tutti.modules.mitglieder.register import running_on

MAX_NAME = 100
MAX_REMARK = 255
MAX_IBAN = 50
MAX_AMOUNT = Decimal("99999.99")
# A mandate that was not used for this many months expires (SEPA rule)
MANDATE_EXPIRY_MONTHS = 36
_BIC_SHAPE = re.compile(r"^[A-Z]{4}[A-Z]{2}[A-Z0-9]{2}([A-Z0-9]{3})?$")
_CREDITOR_SHAPE = re.compile(r"^[A-Z]{2}\d{2}[A-Z0-9]{3}[A-Z0-9]{1,28}$")


class MandateState(StrEnum):
    """Where a SEPA mandate stands on a day."""

    NONE = "none"
    ACTIVE = "active"
    EXPIRED = "expired"
    # Signed for another account than the one stored now
    IBAN_CHANGED = "iban_changed"


class RegisterFeeError(ValueError):
    """A change of fees or bank data that is refused; the message is for the user."""

    def __init__(
        self, message: str, status: int, field: str | None = None, *, api_code: str = ""
    ) -> None:
        """Stores the message and the HTTP status the API answers with.

        :param message: German text for the user, empty for a plain 404.
        :param status: ``404`` (unknown object), ``409`` (in use, taken or bank data locked) or
            ``422`` (wrong input).
        :param field: Form field of the web dialog the message belongs to, ``None`` when unknown.
        :param api_code: Code for an app (``api/errors.py``), empty for the one of the status.
        """
        super().__init__(message)
        self.status = status
        self.field = field
        self.api_code = api_code


@dataclass(frozen=True)
class PersonFeeRow:
    """A fee of a person with its kind and the amount it comes to.

    :param entry: The assignment.
    :param kind: The fee kind.
    :param amount: What is charged per payment: ``0`` when exempt or free as an honorary member,
        else the own amount or the one of the kind.
    :param payer: The person who pays for a family fee, ``None`` when the person pays.
    :param honorary: Whether the person pays nothing as an honorary member (#1409).
    """

    entry: RegisterPersonFee
    kind: RegisterFeeKind
    amount: Decimal
    payer: RegisterPerson | None
    honorary: bool = False


@dataclass(frozen=True)
class EndedFee:
    """A fee that ended because somebody left the club (#1224).

    :param fee_id: The assignment.
    :param person_id: The person the fee is assigned to.
    :param person_name: Their name.
    :param fee_kind_name: Name of the fee kind.
    :param valid_from: First day of the assignment.
    :param valid_to: Its new last day, ``None`` when it was to begin after today and is gone.
    :param paid_for_other: The leaving person paid this fee of somebody else.
    """

    fee_id: uuid.UUID
    person_id: uuid.UUID
    person_name: str
    fee_kind_name: str
    valid_from: date
    valid_to: date | None
    paid_for_other: bool


@dataclass(frozen=True)
class Leaving:
    """The days of a status that means a leaving or a death.

    :param day: First day, ``None`` when nobody knows it.
    :param last_day: Last day, ``None`` while it runs.
    """

    day: date | None
    last_day: date | None

    @property
    def over(self) -> bool:
        """Whether the person is back: such a leaving ends no fee."""
        return self.last_day is not None and self.last_day < today()


def add_months(day: date, months: int) -> date:
    """Adds calendar months to a day, a day past the end of the month moves to its last day.

    :param day: The start day.
    :param months: Months to add.
    :return: The day, the last one of the calendar when it would end before.
    """
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    month += 1
    if year > date.max.year:
        return date.max
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


# ---- IBAN, BIC, creditor -------------------------------------------------------------------


def valid_creditor_id(text: str) -> bool:
    """Checks the shape of a creditor identifier (country, two digits, business code, number).

    :param text: A normalized creditor identifier.
    :return: ``True`` when it has the shape; the check digits are not computed.
    """
    return bool(_CREDITOR_SHAPE.match(text)) and len(text) <= 35


# ---- fee kinds -----------------------------------------------------------------------------


def parse_amount(value: object, field: str = "amount") -> Decimal:
    """Reads an amount in euros with at most two decimals.

    :param value: Text as people type it ("12,50", "1.000"), or a number from the API.
    :param field: Form field for the message.
    :return: The amount, not negative.
    :raises RegisterFeeError: 422 for text that is no amount, negative, too big or with more than
        two decimals.
    """
    try:
        amount = Decimal(plain_amount(value) if isinstance(value, str) else str(value))
    except InvalidOperation as error:
        raise RegisterFeeError(_("Bitte einen Betrag in Euro eingeben."), 422, field) from error
    if not amount.is_finite() or amount < 0 or amount > MAX_AMOUNT:
        raise RegisterFeeError(_("Der Betrag muss zwischen 0 und 99999,99 € liegen."), 422, field)
    if amount != amount.quantize(Decimal("0.01")):
        raise RegisterFeeError(
            _("Der Betrag darf höchstens zwei Nachkommastellen haben."), 422, field
        )
    return amount.quantize(Decimal("0.01"))


def list_kinds(
    db: Session, account_id: uuid.UUID, include_archived: bool = True
) -> list[RegisterFeeKind]:
    """Lists the fee kinds of the club.

    :param db: Database session.
    :param account_id: The club.
    :param include_archived: Also the archived kinds.
    :return: The kinds by position and name.
    """
    query = select(RegisterFeeKind).where(RegisterFeeKind.account_id == account_id)
    if not include_archived:
        query = query.where(RegisterFeeKind.archived.is_(False))
    return list(db.scalars(query.order_by(RegisterFeeKind.position, RegisterFeeKind.name)))


def find_kind(db: Session, account_id: uuid.UUID, kind_id: uuid.UUID) -> RegisterFeeKind:
    """Loads a fee kind of the club.

    :param db: Database session.
    :param account_id: The club.
    :param kind_id: Id of the kind.
    :return: The kind.
    :raises RegisterFeeError: 404 for a kind of another club.
    """
    kind = db.get(RegisterFeeKind, kind_id)
    if kind is None or kind.account_id != account_id:
        raise RegisterFeeError("", 404)
    return kind


def kind_usage(db: Session, kind_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    """Counts the assignments of each fee kind.

    :param db: Database session.
    :param kind_ids: Kinds to count for.
    :return: Number of assignments per kind; unused kinds are missing.
    """
    if not kind_ids:
        return {}
    rows = db.execute(
        select(RegisterPersonFee.fee_kind_id, func.count())
        .where(RegisterPersonFee.fee_kind_id.in_(kind_ids))
        .group_by(RegisterPersonFee.fee_kind_id)
    )
    return dict(rows.all())


def _kind_fields(db: Session, account_id: uuid.UUID, data: dict[str, object]) -> dict[str, object]:
    """Checks the fields of a fee kind and turns them into column values.

    :param db: Database session.
    :param account_id: The club.
    :param data: The fields given; only the ones present are checked.
    :return: Column values.
    :raises RegisterFeeError: 422 for bad input, 404 for a status or a legal entity of another
        club.
    """
    out: dict[str, object] = {}
    if "books_id" in data:
        out["accounting_books_id"] = _entity(db, account_id, data["books_id"]).stored_id
    if "name" in data:
        name = str(data["name"] or "").strip()
        if not name or len(name) > MAX_NAME:
            raise RegisterFeeError(
                _("Bitte einen Namen mit höchstens 100 Zeichen eingeben."), 422, "name"
            )
        out["name"] = name
    if "amount" in data:
        out["amount"] = parse_amount(data["amount"])
    if "rhythm" in data:
        try:
            out["rhythm"] = FeeRhythm(str(data["rhythm"]))
        except ValueError as error:
            raise RegisterFeeError(_("Unbekannter Rhythmus."), 422, "rhythm") from error
    for key, low, high, text in (
        ("due_month", 1, 12, _("Der Monat liegt zwischen 1 und 12.")),
        ("due_day", 1, 28, _("Der Tag liegt zwischen 1 und 28.")),
    ):
        if key in data:
            try:
                number = int(str(data[key]).strip())
            except ValueError:
                number = 0
            if not low <= number <= high:
                raise RegisterFeeError(text, 422, key)
            out[key] = number
    if "suggest_max_age" in data:
        raw = "" if data["suggest_max_age"] is None else str(data["suggest_max_age"]).strip()
        if raw:
            try:
                age = int(raw)
            except ValueError:
                age = -1
            if not 0 <= age <= 120:
                raise RegisterFeeError(
                    _("Das Alter liegt zwischen 0 und 120."), 422, "suggest_max_age"
                )
            out["suggest_max_age"] = age
        else:
            out["suggest_max_age"] = None
    if "suggest_status_id" in data:
        raw = str(data["suggest_status_id"] or "").strip()
        if raw:
            try:
                status_id = uuid.UUID(raw)
            except ValueError as error:
                raise RegisterFeeError("", 404) from error
            status_value = db.get(RegisterValue, status_id)
            if (
                status_value is None
                or status_value.account_id != account_id
                or status_value.kind != ValueKind.STATUS
            ):
                raise RegisterFeeError("", 404)
            out["suggest_status_id"] = status_id
        else:
            out["suggest_status_id"] = None
    if "family" in data:
        out["family"] = bool(data["family"])
    if "archived" in data:
        out["archived"] = bool(data["archived"])
    return out


def _entity(db: Session, account_id: uuid.UUID, books_id: object) -> fee_entities.Entity:
    """Finds the legal entity somebody named.

    :param db: Database session.
    :param account_id: The club.
    :param books_id: Id of its books, empty for the club itself.
    :return: The entity.
    :raises RegisterFeeError: 404 for books of another club.
    """
    found = fee_entities.find_entity(db, account_id, books_id)
    if found is None:
        raise RegisterFeeError("", 404)
    return found


def create_kind(db: Session, account_id: uuid.UUID, data: dict[str, object]) -> RegisterFeeKind:
    """Creates a fee kind at the end of the list.

    :param db: Database session; flushed, not committed.
    :param account_id: The club.
    :param data: ``name`` and ``amount`` are required; ``rhythm`` (default yearly), ``due_month``,
        ``due_day``, ``suggest_max_age``, ``suggest_status_id``, ``family`` and ``books_id`` (the
        legal entity, the club itself when left out) are optional.
    :return: The new kind.
    :raises RegisterFeeError: 422 for bad input, 409 for a name that is taken.
    """
    if "name" not in data or "amount" not in data:
        raise RegisterFeeError(_("Name und Betrag sind nötig."), 422, "name")
    values = _kind_fields(db, account_id, data)
    last = db.scalar(
        select(func.max(RegisterFeeKind.position)).where(RegisterFeeKind.account_id == account_id)
    )
    kind = RegisterFeeKind(account_id=account_id, position=(last or 0) + 1, **values)
    db.add(kind)
    _flush_name(db, kind)
    return kind


def update_kind(
    db: Session, account_id: uuid.UUID, kind: RegisterFeeKind, data: dict[str, object]
) -> RegisterFeeKind:
    """Changes the given fields of a fee kind.

    :param db: Database session; flushed, not committed.
    :param account_id: The club.
    :param kind: The kind.
    :param data: Fields to change.
    :return: The kind.
    :raises RegisterFeeError: 422 for bad input, 409 for a name that is taken or another legal
        entity while the kind is in use, 404 when somebody deleted it meanwhile.
    """
    values = _kind_fields(db, account_id, data)
    if "accounting_books_id" in values:
        # What refers to the kind waits for this lock, so nobody starts to use it meanwhile
        held = select(RegisterFeeKind).where(RegisterFeeKind.id == kind.id).with_for_update()
        if db.scalar(held.execution_options(populate_existing=True)) is None:
            raise RegisterFeeError("", 404)
        if values["accounting_books_id"] != kind.accounting_books_id and _kind_in_use(db, kind):
            raise RegisterFeeError(
                _(
                    "Die Beitragsart ist vergeben und bleibt bei ihrem Rechtsträger. Lege für den "
                    "anderen eine neue an."
                ),
                409,
                "books_id",
                api_code="in_use",
            )
    for key, value in values.items():
        setattr(kind, key, value)
    _flush_name(db, kind)
    return kind


def _flush_name(db: Session, kind: RegisterFeeKind) -> None:
    """Flushes a kind and turns a taken name into an error.

    :param db: Database session.
    :param kind: The kind just added or changed.
    :raises RegisterFeeError: 409 when another kind of the club has the name.
    """
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError as error:
        raise RegisterFeeError(
            _("Diesen Namen gibt es schon."), 409, "name", api_code="already_exists"
        ) from error


def _kind_in_use(db: Session, kind: RegisterFeeKind) -> bool:
    """Tells whether a kind is assigned to somebody or part of a fee run.

    :param db: Database session.
    :param kind: The kind.
    :return: Whether it is.
    """
    in_runs = db.scalar(
        select(func.count())
        .select_from(RegisterFeeRunKind)
        .where(RegisterFeeRunKind.fee_kind_id == kind.id)
    )
    return bool(in_runs or kind_usage(db, [kind.id]).get(kind.id))


def delete_kind(db: Session, account_id: uuid.UUID, kind: RegisterFeeKind) -> None:
    """Deletes a fee kind that nobody uses.

    :param db: Database session; flushed, not committed.
    :param account_id: The club.
    :param kind: The kind.
    :raises RegisterFeeError: 409 when a person has the kind or a fee run charged it (archive it
        instead).
    """
    if _kind_in_use(db, kind):
        raise RegisterFeeError(
            _("Die Beitragsart ist vergeben und lässt sich nur archivieren."),
            409,
            api_code="in_use",
        )
    db.delete(kind)
    db.flush()


def suggested_kinds(
    db: Session, person: RegisterPerson, on: date | None = None
) -> list[RegisterFeeKind]:
    """Lists the fee kinds that suit a person by age or status, as a hint.

    :param db: Database session.
    :param person: The person.
    :param on: The day, today when left out.
    :return: Not archived kinds whose maximum age is not exceeded or whose status the person has.
    """
    day = on or today()
    age = None
    if person.birth_date is not None:
        age = (
            day.year
            - person.birth_date.year
            - ((day.month, day.day) < (person.birth_date.month, person.birth_date.day))
        )
    statuses = set(
        db.scalars(
            select(RegisterStatusPeriod.value_id).where(
                RegisterStatusPeriod.person_id == person.id, running_on(RegisterStatusPeriod, day)
            )
        )
    )
    return [
        kind
        for kind in list_kinds(db, person.account_id, include_archived=False)
        if (kind.suggest_max_age is not None and age is not None and age <= kind.suggest_max_age)
        or (kind.suggest_status_id is not None and kind.suggest_status_id in statuses)
    ]


# ---- fees of a person ----------------------------------------------------------------------


def _log(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    key: str,
    before: str | None,
    after: str | None,
) -> None:
    """Writes a change to the history of the person.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param person: The person.
    :param key: The field of the history (``fees`` or ``bank``).
    :param before: Description before, ``None`` when new.
    :param after: Description after, ``None`` when gone.
    """
    if before == after:
        return
    record_event(
        db,
        group_id=ctx.group.id,
        kind=PERSON_KIND,
        object_id=person.id,
        event="updated",
        data={key: [before, after]},
    )


def _free_as_honorary(
    db: Session, person: RegisterPerson, kinds: Collection[RegisterFeeKind], day: date
) -> set[uuid.UUID]:
    """Finds the legal entities a person pays nothing to as an honorary member.

    :param db: Database session.
    :param person: The person.
    :param kinds: The kinds of their fees.
    :param day: The day.
    :return: Ids of the books.
    """
    if not kinds or not fee_entities.honorary_people(db, [person.id], day):
        return set()
    return {
        books_id
        for books_id in {kind.books_id for kind in kinds}
        if fee_entities.honorary_exempt(db, person.account_id, books_id)
    }


def person_fees(db: Session, person: RegisterPerson, on: date | None = None) -> list[PersonFeeRow]:
    """Lists the fees of a person, the running ones first and the newest start first.

    :param db: Database session.
    :param person: The person.
    :param on: The day that counts as "running", today when left out.
    :return: The rows with the kind, the amount and the payer.
    """
    day = on or today()
    rows = db.execute(
        select(RegisterPersonFee, RegisterFeeKind)
        .join(RegisterFeeKind, RegisterFeeKind.id == RegisterPersonFee.fee_kind_id)
        .where(RegisterPersonFee.person_id == person.id)
    ).all()
    free = _free_as_honorary(db, person, [kind for _entry, kind in rows], day)
    result = []
    for entry, kind in rows:
        # An assignment that is over keeps what it cost, whatever the person became afterwards
        over = entry.valid_to is not None and entry.valid_to < day
        honorary = kind.books_id in free and not entry.exempt and not over
        amount = (
            Decimal("0.00")
            if entry.exempt or honorary
            else (entry.amount if entry.amount is not None else kind.amount)
        )
        payer = db.get(RegisterPerson, entry.payer_person_id) if entry.payer_person_id else None
        result.append(PersonFeeRow(entry, kind, amount, payer, honorary))
    result.sort(
        key=lambda row: (
            not (
                row.entry.valid_from <= day
                and (row.entry.valid_to is None or row.entry.valid_to >= day)
            ),
            -row.entry.valid_from.toordinal(),
        )
    )
    return result


def find_fee(db: Session, person: RegisterPerson, fee_id: uuid.UUID) -> RegisterPersonFee:
    """Loads a fee of a person.

    :param db: Database session.
    :param person: The person.
    :param fee_id: Id of the fee.
    :return: The fee.
    :raises RegisterFeeError: 404 when the person has no such fee.
    """
    entry = db.get(RegisterPersonFee, fee_id)
    if entry is None or entry.person_id != person.id:
        raise RegisterFeeError("", 404)
    return entry


def _describe_fee(entry: RegisterPersonFee, kind: RegisterFeeKind) -> str:
    """Describes a fee for the history: name and days, no amount.

    :param entry: The fee.
    :param kind: Its kind.
    :return: Text such as ``Förderndes Mitglied ab 2026-01-01``.
    """
    end = f" bis {entry.valid_to.isoformat()}" if entry.valid_to else ""
    free = " (beitragsfrei)" if entry.exempt else ""
    own = " (eigener Betrag)" if entry.amount is not None else ""
    return f"{kind.name} ab {entry.valid_from.isoformat()}{end}{own}{free}"


def field_error(message: str, field: str) -> RegisterFeeError:
    """Builds the refusal of a wrong input that names its field.

    :param message: German text for the user.
    :param field: Name of the field.
    :return: The error, 422.
    """
    return RegisterFeeError(message, 422, field)


def _fee_fields(
    db: Session,
    account_id: uuid.UUID,
    person: RegisterPerson,
    data: dict[str, object],
    entry: RegisterPersonFee | None = None,
) -> dict[str, object]:
    """Checks the fields of a fee of a person.

    :param db: Database session.
    :param account_id: The club.
    :param person: The person.
    :param data: The fields given.
    :param entry: The fee being changed, ``None`` for a new one.
    :return: Column values.
    :raises RegisterFeeError: 404 for a kind or payer of another club, 422 for bad input.
    """
    out: dict[str, object] = {}
    if "fee_kind_id" in data:
        if not str(data["fee_kind_id"] or "").strip():
            raise RegisterFeeError(_("Beitragsart und Beginn sind nötig."), 422, "fee_kind_id")
        try:
            kind_id = uuid.UUID(str(data["fee_kind_id"]))
        except ValueError as error:
            raise RegisterFeeError("", 404) from error
        out["fee_kind_id"] = find_kind(db, account_id, kind_id).id
    for key in ("valid_from", "valid_to"):
        if key in data:
            raw = data[key]
            if raw in (None, ""):
                out[key] = None
            elif isinstance(raw, date):
                out[key] = raw
            else:
                try:
                    out[key] = date.fromisoformat(str(raw))
                except ValueError as error:
                    raise RegisterFeeError(
                        _("Bitte ein gültiges Datum eingeben."), 422, key
                    ) from error
    check_days(field_error, entry, valid_from=out.get("valid_from"), valid_to=out.get("valid_to"))
    if "amount" in data:
        raw = data["amount"]
        out["amount"] = None if raw in (None, "") else parse_amount(raw)
    if "exempt" in data:
        out["exempt"] = bool(data["exempt"])
    if "remark" in data:
        remark = str(data["remark"] or "").strip()
        if len(remark) > MAX_REMARK:
            raise RegisterFeeError(_("Die Bemerkung ist zu lang."), 422, "remark")
        out["remark"] = remark
    if "payer_person_id" in data:
        raw = str(data["payer_person_id"] or "").strip()
        if raw:
            try:
                payer = db.get(RegisterPerson, uuid.UUID(raw))
            except ValueError as error:
                raise RegisterFeeError("", 404) from error
            if payer is None or payer.account_id != account_id:
                raise RegisterFeeError("", 404)
            if payer.id == person.id:
                raise RegisterFeeError(
                    _("Wer zahlt, muss eine andere Person sein."), 422, "payer_person_id"
                )
            stays = entry is not None and entry.payer_person_id == payer.id
            # Who pays already stays possible after their data were erased
            if payer.erased_on is not None and not stays:
                raise RegisterFeeError(
                    _("Die Daten der Person, die zahlen soll, sind gelöscht."),
                    422,
                    "payer_person_id",
                )
            out["payer_person_id"] = payer.id
        else:
            out["payer_person_id"] = None
    return out


def add_fee(
    db: Session, ctx: GroupContext, person: RegisterPerson, data: dict[str, object]
) -> RegisterPersonFee:
    """Assigns a fee kind to a person.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The person.
    :param data: ``fee_kind_id`` and ``valid_from`` are required; ``valid_to``, ``amount``,
        ``exempt``, ``payer_person_id`` and ``remark`` are optional.
    :return: The new fee.
    :raises RegisterFeeError: 404, 409 for an archived kind or 422 for bad input.
    """
    values = _fee_fields(db, person.account_id, person, data)
    if not values.get("fee_kind_id") or not values.get("valid_from"):
        raise RegisterFeeError(_("Beitragsart und Beginn sind nötig."), 422, "fee_kind_id")
    kind = db.get(RegisterFeeKind, values["fee_kind_id"])
    if kind.archived:
        raise RegisterFeeError(
            _("Die Beitragsart ist archiviert."), 409, "fee_kind_id", api_code="archived"
        )
    entry = RegisterPersonFee(account_id=person.account_id, person_id=person.id, **values)
    _check_order(entry)
    db.add(entry)
    db.flush()
    _log(db, ctx, person, "fees", None, _describe_fee(entry, kind))
    return entry


def _hold_people(db: Session, account_id: uuid.UUID, person_ids: Collection[uuid.UUID]) -> bool:
    """Keeps people from being deleted until the commit, without waiting for other changes.

    Waits for an import of members first (step 0 in ``change_seq.py``): a leaving it brings ends
    fees, so nobody may hold one and then wait for the import.

    :param db: Database session.
    :param account_id: The club.
    :param person_ids: The people.
    :return: ``False`` when one of them is gone already.
    """
    stay_in_account(db, account_id)
    query = select(RegisterPerson.id).where(RegisterPerson.id.in_(person_ids))
    held = db.scalars(
        query.order_by(RegisterPerson.id).with_for_update(read=True, key_share=True)
    ).all()
    return len(held) == len(set(person_ids))


def lock_fees_of_people(
    db: Session, account_id: uuid.UUID, person_ids: Collection[uuid.UUID]
) -> None:
    """Locks the fees that leavings may end, before anything of the card index changes (#1224).

    All of them in one go and by id: two people may pay for each other, and a deletion holds the
    fees before it asks for the change number of the card index.

    :param db: Database session, the locks hold until the commit.
    :param account_id: The club.
    :param person_ids: The people who leave; what they pay for others counts, too.
    """
    _hold_people(db, account_id, person_ids)
    fee = RegisterPersonFee
    db.execute(
        select(fee.id)
        .where(
            fee.account_id == account_id,
            or_(fee.person_id.in_(person_ids), fee.payer_person_id.in_(person_ids)),
        )
        .order_by(fee.id)
        .with_for_update()
    )


def _hold_fee(
    db: Session, person: RegisterPerson, entry: RegisterPersonFee, payer_id: object = None
) -> None:
    """Locks a fee before it changes and reads it anew.

    :param db: Database session, the lock holds until the commit.
    :param person: The person the fee is assigned to.
    :param entry: The fee.
    :param payer_id: Who is to pay for it, ``None`` when that stays or nobody does.
    :raises RegisterFeeError: 404 when it went meanwhile, or who is to pay for it.
    """
    people = [each for each in (person.id, payer_id) if each is not None]
    query = select(RegisterPersonFee).where(
        RegisterPersonFee.id == entry.id, RegisterPersonFee.person_id == person.id
    )
    if (
        not _hold_people(db, person.account_id, people)
        or db.scalar(query.with_for_update().execution_options(populate_existing=True)) is None
    ):
        raise RegisterFeeError("", 404)


def update_fee(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    entry: RegisterPersonFee,
    data: dict[str, object],
) -> RegisterPersonFee:
    """Changes the given fields of a fee of a person.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The person.
    :param entry: The fee.
    :param data: Fields to change.
    :return: The fee.
    :raises RegisterFeeError: 404, also when the fee went with a leaving meanwhile, or 422.
    """
    values = _fee_fields(db, person.account_id, person, data, entry)
    _hold_fee(db, person, entry, values.get("payer_person_id"))
    before = _describe_fee(entry, db.get(RegisterFeeKind, entry.fee_kind_id))
    for key, value in values.items():
        if key == "valid_from" and value is None:
            raise RegisterFeeError(_("Bitte ein gültiges Datum eingeben."), 422, key)
        if key == "fee_kind_id" and value != entry.fee_kind_id:
            new_kind = db.get(RegisterFeeKind, value)
            if new_kind is not None and new_kind.archived:
                raise RegisterFeeError(
                    _("Die Beitragsart ist archiviert."), 409, "fee_kind_id", api_code="archived"
                )
        setattr(entry, key, value)
    _check_order(entry)
    db.flush()
    _log(
        db,
        ctx,
        person,
        "fees",
        before,
        _describe_fee(entry, db.get(RegisterFeeKind, entry.fee_kind_id)),
    )
    return entry


def delete_fee(
    db: Session, ctx: GroupContext, person: RegisterPerson, entry: RegisterPersonFee
) -> None:
    """Removes a fee of a person.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The person.
    :param entry: The fee.
    :raises RegisterFeeError: 404 when it went with a leaving meanwhile.
    """
    _hold_fee(db, person, entry)
    _log(
        db,
        ctx,
        person,
        "fees",
        _describe_fee(entry, db.get(RegisterFeeKind, entry.fee_kind_id)),
        None,
    )
    db.delete(entry)
    db.flush()


def _bound_fees(
    db: Session, person: RegisterPerson, *, lock: bool = False
) -> list[tuple[RegisterPersonFee, RegisterFeeKind, RegisterPerson]]:
    """Reads the assignments that depend on a person: their own and those they pay for others.

    :param db: Database session.
    :param person: The person.
    :param lock: Read the assignments anew and lock them, for who changes them afterwards. The
        caller holds them already (``lock_fees_of_people``), only one that was assigned since then
        is new here.
    :return: Assignment, kind and whose it is, the own ones first.
    """
    query = (
        select(RegisterPersonFee, RegisterFeeKind, RegisterPerson)
        .join(RegisterFeeKind, RegisterFeeKind.id == RegisterPersonFee.fee_kind_id)
        .join(RegisterPerson, RegisterPerson.id == RegisterPersonFee.person_id)
        .where(
            RegisterPersonFee.account_id == person.account_id,
            or_(
                RegisterPersonFee.person_id == person.id,
                RegisterPersonFee.payer_person_id == person.id,
            ),
        )
        .order_by(
            (RegisterPersonFee.person_id == person.id).desc(),
            RegisterPerson.last_name,
            RegisterPerson.first_name,
            RegisterPersonFee.valid_from,
            RegisterPersonFee.id,
        )
    )
    if lock:
        db.flush()
        query = query.with_for_update(of=RegisterPersonFee).execution_options(
            populate_existing=True
        )
    return list(db.execute(query).tuples())


def fees_ending_with(
    db: Session, person: RegisterPerson
) -> list[tuple[RegisterFeeKind, RegisterPerson | None]]:
    """Lists what would end if a person left today, for the hint of the dialog (#1224).

    :param db: Database session.
    :param person: The person.
    :return: Kind and, for a fee the person pays for somebody else, whose it is.
    """
    day = today()
    return [
        (kind, None if owner.id == person.id else owner)
        for entry, kind, owner in _bound_fees(db, person)
        if entry.valid_to is None or entry.valid_to >= day
    ]


def fees_ended_with(
    db: Session, leavings: Mapping[uuid.UUID, tuple[uuid.UUID, Leaving]]
) -> dict[uuid.UUID, set[uuid.UUID]]:
    """Finds the fees that ended with leavings and stay ended when these move or go (#1224).

    Only the days tell: an assignment ends on the day before the leaving, or later when somebody
    entered the leaving late, but never after today.

    :param db: Database session.
    :param leavings: Who left and when, by any key.
    :return: The ids of the assignments by the same key. One that was to begin later is gone and
        not among them; without a known first day every fee that is over counts.
    """
    people = {person_id for person_id, _days in leavings.values()}
    if not people:
        return {}
    fee = RegisterPersonFee
    ended: dict[uuid.UUID, list[tuple[uuid.UUID, date]]] = defaultdict(list)
    for fee_id, person_id, payer_id, last_day in db.execute(
        select(fee.id, fee.person_id, fee.payer_person_id, fee.valid_to).where(
            or_(fee.person_id.in_(people), fee.payer_person_id.in_(people)),
            fee.valid_to.is_not(None),
        )
    ).tuples():
        for bound in {person_id, payer_id} & people:
            ended[bound].append((fee_id, last_day))
    found = {}
    for key, (person_id, leaving) in leavings.items():
        first = leaving.day - timedelta(days=1) if leaving.day else date.min
        last = max(first, min(today(), leaving.last_day or today()))
        found[key] = {fee_id for fee_id, day in ended[person_id] if first <= day <= last}
    return found


def _given_despite(entry: RegisterPersonFee, former: Leaving) -> bool:
    """Tells whether somebody assigned a fee although the person had left already.

    :param entry: An assignment that has not ended with the leaving.
    :param former: The leaving before it was changed.
    :return: ``True`` for one that goes on beyond the first day of the leaving: whatever ran when
        the leaving was entered ended with it, so this one came later. A leaving that was over
        ended nothing, there only the day the assignment began counts. One that begins after the
        last day belongs to the return: the leaving left it alone, and nobody meant it for the
        time the person is away.
    """
    if former.last_day is not None and entry.valid_from > former.last_day:
        return False
    if former.over:
        return entry.valid_from >= (former.day or former.last_day)
    return entry.valid_to is None or entry.valid_to >= (former.day or today())


def fees_ended_by(
    db: Session,
    person: RegisterPerson,
    leaving: Leaving,
    former: Leaving | None = None,
    *,
    lock: bool = False,
) -> list[tuple[RegisterPersonFee, RegisterFeeKind, RegisterPerson, date | None]]:
    """Finds the fees a leaving ends, see ``end_fees`` for the rules.

    :param db: Database session; nothing is written.
    :param person: The person who leaves.
    :param leaving: The days of the leaving.
    :param former: The days before the change of a leaving that was entered already.
    :param lock: Lock the assignments for who changes them afterwards.
    :return: Assignment, kind, whose it is and its new last day, ``None`` for one that has not
        begun and goes.
    """
    if leaving.over:
        return []
    now, last_day = today(), leaving.last_day
    end = max(leaving.day or now, now) - timedelta(days=1)
    found = []
    for entry, kind, owner in _bound_fees(db, person, lock=lock):
        if last_day is not None and entry.valid_from > last_day:
            continue
        if former is not None and _given_despite(entry, former):
            continue
        planned = entry.valid_from > max(end, now)
        last = max(end, entry.valid_from)
        if not planned and entry.valid_to is not None and entry.valid_to <= last:
            continue
        found.append((entry, kind, owner, None if planned else last))
    return found


def end_fees(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    leaving: Leaving,
    former: Leaving | None = None,
) -> list[EndedFee]:
    """Ends the fees of a person who leaves the club or dies, and those they pay for others (#1224).

    What runs gets the day before the leaving as its end, but never one before yesterday: for a
    leaving entered late, or with a wrong year, the time that is past stays as it was. The run
    leaves out what fell due for somebody who had left and names it (``fee_preview``), and the fee
    of somebody who stays is still charged. An assignment that began today ends today. Only what
    was to begin after today and after the leaving is deleted, unless it belongs to a re-entry
    afterwards. A leaving that is over changes nothing: the person is back. Charges stay as they
    are, a run made them.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The person who leaves.
    :param leaving: The days of the leaving; one nobody knows the first day of counts from today.
    :param former: The days before the change of a leaving that was entered already. What was
        assigned after it for the time away stays: somebody did so on purpose. Left out when it
        turns from a leaving into a death or back, then nothing of it holds.
    :return: The fees that ended, the own ones first.
    """
    ended = []
    for entry, kind, owner, last in fees_ended_by(db, person, leaving, former, lock=True):
        before = _describe_fee(entry, kind)
        if last is None:
            db.delete(entry)
        else:
            entry.valid_to = last
        db.flush()
        _log(db, ctx, owner, "fees", before, None if last is None else _describe_fee(entry, kind))
        ended.append(
            EndedFee(
                fee_id=entry.id,
                person_id=owner.id,
                person_name=display_name(owner),
                fee_kind_name=kind.name,
                valid_from=entry.valid_from,
                valid_to=last,
                paid_for_other=owner.id != person.id,
            )
        )
    return ended


def _check_order(entry: RegisterPersonFee) -> None:
    """Checks that a fee does not end before it starts.

    :param entry: The fee.
    :raises RegisterFeeError: 422 when ``valid_to`` lies before ``valid_from``.
    """
    if entry.valid_to is not None and entry.valid_to < entry.valid_from:
        raise RegisterFeeError(_("Das Ende liegt vor dem Beginn."), 422, "valid_to")


# ---- bank data -----------------------------------------------------------------------------


def get_bank(db: Session, person: RegisterPerson) -> RegisterBankAccount | None:
    """Loads the bank data of a person.

    :param db: Database session.
    :param person: The person.
    :return: The row, ``None`` when nothing is stored.
    """
    return db.get(RegisterBankAccount, person.id)


def mandate_state(row: MandateFields | None, on: date | None = None) -> MandateState:
    """Tells whether a SEPA mandate of a person holds on a day.

    :param row: The mandate: the bank data for that of the club, ``None`` for none.
    :param on: The day, today when left out.
    :return: ``none`` without a mandate date, ``iban_changed`` when it was signed for another
        account and not renewed since, ``expired`` when 36 months passed since the last use
        (or the signing when never used or signed anew since), else ``active``.
    """
    if row is None or row.mandate_date is None:
        return MandateState.NONE
    if row.mandate_outdated:
        return MandateState.IBAN_CHANGED
    base = max(row.mandate_date, row.mandate_last_used or row.mandate_date)
    if (on or today()) > add_months(base, MANDATE_EXPIRY_MONTHS):
        return MandateState.EXPIRED
    return MandateState.ACTIVE


def suggest_reference(
    db: Session, person: RegisterPerson, books_id: uuid.UUID | None = None
) -> str:
    """Makes a free mandate reference from the member number.

    :param db: Database session.
    :param person: The person.
    :param books_id: Books of the legal entity the mandate is for, the club when left out. Each has
        references of its own, a bank tells them apart by the creditor identifier.
    :return: ``M<number>``, with a counter when taken; letters, digits and dashes only.
    """
    further = books_id is not None and books_id != person.account_id
    model = RegisterMandate if further else RegisterBankAccount
    of_entity = (
        RegisterMandate.books_id == books_id
        if further
        else RegisterBankAccount.account_id == person.account_id
    )
    base = "M" + re.sub(r"[^A-Za-z0-9]", "", person.member_number or "") or "M"
    base = base[:30]
    candidate, counter = base, 1
    while db.scalar(
        select(func.count())
        .select_from(model)
        .where(of_entity, model.mandate_reference == candidate, model.person_id != person.id)
    ):
        counter += 1
        candidate = f"{base}-{counter}"
    return candidate


def same_iban(settings: Settings, row: RegisterBankAccount, iban: str) -> bool:
    """Tells whether an IBAN is the one that is stored.

    :param settings: Settings of the app (the key of the bank data).
    :param row: The bank data.
    :param iban: The IBAN without spaces.
    :return: ``False`` also for a stored one the server cannot read.
    """
    if not row.iban_token:
        return False
    try:
        return data_crypto.decrypt(settings, row.iban_token) == iban
    except data_crypto.DataLockedError:
        return False


def _check_mandate(
    row: MandateFields, before: tuple[str | None, date | None], used: tuple, moved: bool
) -> None:
    """Keeps a mandate from being used for an account it was not signed for.

    Another account needs another mandate: until its reference or its day changes too, nothing is
    collected. The last mandate is remembered when its day is emptied, so the same one entered
    again is no new one. A renewed mandate was never used, whatever the one before says.

    :param row: The mandate with the new values.
    :param before: Reference and day of the mandate before.
    :param used: Its first and last use before.
    :param moved: Whether the stored account changed or went.
    """
    known = before if before[1] else (row.last_mandate_reference, row.last_mandate_date)
    mandate = (row.mandate_reference, row.mandate_date)
    if known[1] is None:
        row.mandate_outdated = False
    elif row.mandate_date is None or mandate == known:
        row.mandate_outdated = row.mandate_outdated or moved
    elif moved or row.mandate_outdated:
        row.mandate_outdated = False
        if (row.mandate_first_used, row.mandate_last_used) == used:
            row.mandate_first_used = row.mandate_last_used = None
    row.last_mandate_reference, row.last_mandate_date = mandate if row.mandate_date else known


def _write_mandate(
    db: Session,
    person: RegisterPerson,
    books_id: uuid.UUID,
    row: MandateFields,
    data: Mapping[str, object],
    moved: bool = False,
) -> None:
    """Writes the given fields of a mandate and works out what follows from them.

    :param db: Database session; not flushed.
    :param person: Who gave the mandate.
    :param books_id: Books of the legal entity it is for.
    :param row: The mandate.
    :param data: ``mandate_reference`` (empty = made from the member number once a day is set),
        ``mandate_date``, ``mandate_first_used`` and ``mandate_last_used``; fields left out stay.
    :param moved: Whether the stored account of the person changed or went.
    :raises RegisterFeeError: 422 for a wrong day or reference.
    """
    before = (row.mandate_reference, row.mandate_date)
    used = (row.mandate_first_used, row.mandate_last_used)
    for key in ("mandate_date", "mandate_first_used", "mandate_last_used"):
        if key in data:
            raw = data[key] or None
            if raw is not None and not isinstance(raw, date):
                try:
                    raw = date.fromisoformat(str(raw))
                except ValueError as error:
                    raise RegisterFeeError(
                        _("Bitte ein gültiges Datum eingeben."), 422, key
                    ) from error
            check_days(field_error, row, **{key: raw})
            setattr(row, key, raw)
    if "mandate_reference" in data:
        reference = re.sub(r"\s+", "", str(data["mandate_reference"] or ""))
        if len(reference) > 35 or not re.fullmatch(r"[A-Za-z0-9+?/:().,'-]*", reference):
            raise RegisterFeeError(_("Die Mandatsreferenz ist ungültig."), 422, "mandate_reference")
        row.mandate_reference = reference or None
    if row.mandate_date is not None and not row.mandate_reference:
        row.mandate_reference = suggest_reference(db, person, books_id)
    _check_mandate(row, before, used, moved)


def _flush_reference(db: Session) -> None:
    """Flushes a mandate and turns a taken reference into an error.

    :param db: Database session.
    :raises RegisterFeeError: 409 when somebody else has the reference at the same legal entity.
    """
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError as error:
        raise RegisterFeeError(
            _("Diese Mandatsreferenz gibt es schon."),
            409,
            "mandate_reference",
            api_code="already_exists",
        ) from error


def _note_bank(db: Session, ctx: GroupContext, person: RegisterPerson, created: bool) -> None:
    """Notes a change of the bank data in the history of the person and in the log of the access.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param person: The person.
    :param created: Whether there was nothing before.
    """
    _log(db, ctx, person, "bank", None if created else "vorhanden", _("Bankdaten geändert"))
    bank_log.record(db, ctx, bank_log.CHANGE, person)


def _hold_bank(db: Session, person: RegisterPerson) -> RegisterBankAccount | None:
    """Keeps others from changing the bank data and mandates of a person until the commit (#1391).

    A new IBAN ends every mandate. Without the lock it would miss the first mandate for a further
    legal entity that somebody enters at the same moment.

    :param db: Database session.
    :param person: The person.
    :return: The bank data as they are now, ``None`` without any.
    """
    stay_in_account(db, person.account_id)
    lock_people(db, [person.id])
    return db.scalar(
        select(RegisterBankAccount)
        .where(RegisterBankAccount.person_id == person.id)
        .execution_options(populate_existing=True)
    )


def set_mandate(
    db: Session,
    settings: Settings,
    ctx: GroupContext,
    person: RegisterPerson,
    books_id: uuid.UUID,
    data: dict[str, object],
) -> None:
    """Stores the mandate a person gave to a legal entity; fields left out stay (#1391).

    :param db: Database session; flushed, not committed.
    :param settings: Settings of the app (the key of the bank data).
    :param ctx: Group context of the request.
    :param person: The person.
    :param books_id: Books of the entity.
    :param data: ``mandate_reference``, ``mandate_date``, ``mandate_first_used`` and
        ``mandate_last_used`` as for ``set_bank``.
    :raises RegisterFeeError: 404 for books of another club, 409 for a taken reference, 422 for a
        wrong day or reference.
    """
    # Read first: a later query would flush the mandate and stumble over a taken reference
    first = _hold_bank(db, person) is None
    entity = _entity(db, person.account_id, books_id)
    if entity.main:
        set_bank(db, settings, ctx, person, data)
        return
    row = db.get(RegisterMandate, (person.id, entity.id), populate_existing=True)
    created = row is None
    if row is None:
        row = RegisterMandate(person_id=person.id, books_id=entity.id, account_id=person.account_id)
    _write_mandate(db, person, entity.id, row, data)
    if created and not (row.mandate_reference or row.mandate_date):
        # Nothing was entered, so there is nothing to keep
        bank_log.record(db, ctx, bank_log.VIEW, person)
        return
    if first:
        # Account and payment method of the person, so whoever reads bank data finds one row
        db.add(RegisterBankAccount(person_id=person.id, account_id=person.account_id))
    db.add(row)
    changed = created or db.is_modified(row)
    _flush_reference(db)
    if changed:
        _note_bank(db, ctx, person, first)
    else:
        bank_log.record(db, ctx, bank_log.VIEW, person)


def set_bank(
    db: Session,
    settings: Settings,
    ctx: GroupContext,
    person: RegisterPerson,
    data: dict[str, object],
) -> RegisterBankAccount:
    """Stores the given bank data of a person; fields left out stay.

    The log of the access gets a change, or a look when nothing changes.

    :param db: Database session; flushed, not committed.
    :param settings: Settings of the app (the key of the bank data).
    :param ctx: Group context of the request.
    :param person: The person.
    :param data: ``payment_method``, ``iban`` (empty = unchanged, ``clear_iban`` removes it),
        ``bic``, ``holder_name``, ``holder_person_id``, ``mandate_reference`` (empty = made from
        the member number once a mandate date is set), ``mandate_date``, ``mandate_first_used``,
        ``mandate_last_used``.
    :return: The row.
    :raises RegisterFeeError: 409 without ``DATA_ENCRYPTION_KEY`` or for a taken reference, 422 for
        an invalid IBAN, BIC or day, 404 for a holder of another club.
    """
    iban_text = normalize_iban(str(data.get("iban") or ""))
    if iban_text and not data_crypto.available(settings):
        raise RegisterFeeError(
            _("Bankdaten sind gesperrt: Der Schlüssel DATA_ENCRYPTION_KEY ist nicht gesetzt."),
            409,
            "iban",
            api_code="data_locked",
        )
    if len(iban_text) > MAX_IBAN:
        raise RegisterFeeError(_("Die IBAN ist ungültig."), 422, "iban")
    row = _hold_bank(db, person)
    created = row is None
    if row is None:
        row = RegisterBankAccount(person_id=person.id, account_id=person.account_id)
        db.add(row)
    moved = False
    if "payment_method" in data:
        try:
            row.payment_method = PaymentMethod(str(data["payment_method"]))
        except ValueError as error:
            raise RegisterFeeError(_("Unbekannte Zahlungsart."), 422, "payment_method") from error
    if iban_text:
        if not valid_iban(iban_text):
            raise RegisterFeeError(_("Die IBAN ist ungültig."), 422, "iban")
        moved = bool(row.iban_token) and not same_iban(settings, row, iban_text)
        row.iban_token = data_crypto.encrypt(settings, iban_text)
        row.iban_hint = iban_hint(iban_text)
    elif data.get("clear_iban"):
        moved = bool(row.iban_token)
        row.iban_token = ""
        row.iban_hint = ""
    if "bic" in data:
        bic = re.sub(r"\s+", "", str(data["bic"] or "")).upper()
        if bic and not _BIC_SHAPE.match(bic):
            raise RegisterFeeError(_("Die BIC ist ungültig."), 422, "bic")
        row.bic = bic
    if "holder_name" in data:
        holder = str(data["holder_name"] or "").strip()
        if len(holder) > MAX_NAME:
            raise RegisterFeeError(_("Der Name des Kontoinhabers ist zu lang."), 422, "holder_name")
        row.holder_name = holder
    if "holder_person_id" in data:
        raw = str(data["holder_person_id"] or "").strip()
        if raw:
            try:
                holder_person = db.get(RegisterPerson, uuid.UUID(raw))
            except ValueError as error:
                raise RegisterFeeError("", 404) from error
            if holder_person is None or holder_person.account_id != person.account_id:
                raise RegisterFeeError("", 404)
            row.holder_person_id = holder_person.id
        else:
            row.holder_person_id = None
    _write_mandate(db, person, person.account_id, row, data, moved)
    changed = created or db.is_modified(row)
    _flush_reference(db)
    if moved:
        # The mandates for further legal entities were signed for the former account, too
        for further in fee_entities.further_mandates(db, [person.id])[person.id].values():
            _write_mandate(db, person, further.books_id, further, {}, moved)
        db.flush()
    if changed:
        _note_bank(db, ctx, person, created)
    else:
        # The answer shows the bank data all the same, so nobody looks at them unseen (#1068)
        bank_log.record(db, ctx, bank_log.VIEW, person)
    return row


def delete_bank(db: Session, ctx: GroupContext, person: RegisterPerson) -> bool:
    """Removes all bank data of a person with the mandates for every legal entity.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The person.
    :return: ``True`` when there was a row.
    """
    bank = _hold_bank(db, person)
    rows = [*fee_entities.further_mandates(db, [person.id])[person.id].values()]
    if bank is not None:
        rows.append(bank)
    if not rows:
        return False
    _log(db, ctx, person, "bank", "vorhanden", None)
    bank_log.record(db, ctx, bank_log.DELETE, person)
    for row in rows:
        db.delete(row)
    db.flush()
    return True


# ---- settings of the club ------------------------------------------------------------------


def set_club_account(
    db: Session,
    settings: Settings,
    account_id: uuid.UUID,
    data: dict[str, object],
    books_id: object = None,
) -> None:
    """Stores the bank account the direct debits are credited to (#720).

    :param db: Database session; flushed, not committed.
    :param settings: Settings of the app (the key of the bank data).
    :param account_id: The club.
    :param data: ``iban`` (empty = unchanged, ``clear_iban`` removes it) and ``account_holder``
        (empty = the name of the legal entity); fields left out stay.
    :param books_id: Books of the legal entity, the club itself when left out (#1391).
    :raises RegisterFeeError: 409 without ``DATA_ENCRYPTION_KEY``, 422 for an invalid IBAN
        or a name that is too long, 404 for books of another club.
    """
    iban = normalize_iban(str(data.get("iban") or ""))
    if iban and not data_crypto.available(settings):
        raise RegisterFeeError(
            _("Bankdaten sind gesperrt: Der Schlüssel DATA_ENCRYPTION_KEY ist nicht gesetzt."),
            409,
            "iban",
            api_code="data_locked",
        )
    if iban and (len(iban) > MAX_IBAN or not valid_iban(iban)):
        raise RegisterFeeError(_("Die IBAN ist ungültig."), 422, "iban")
    holder = " ".join(str(data.get("account_holder") or "").split())
    if len(holder) > MAX_NAME:
        raise RegisterFeeError(_("Der Name des Kontoinhabers ist zu lang."), 422, "account_holder")
    row = fee_entities.creditor_for(db, account_id, _entity(db, account_id, books_id))
    if iban:
        row.iban_token, row.iban_hint = data_crypto.encrypt(settings, iban), iban_hint(iban)
    elif data.get("clear_iban"):
        row.iban_token = row.iban_hint = ""
    if "account_holder" in data:
        row.account_holder = holder
    db.flush()


def set_honorary_exempt(
    db: Session, account_id: uuid.UUID, value: bool, books_id: object = None
) -> None:
    """Sets whether honorary members pay a legal entity no fee (#1409).

    It counts for every fee that falls due from the next run on; what was charged stays.

    :param db: Database session; flushed, not committed.
    :param account_id: The club.
    :param value: The setting.
    :param books_id: Books of the entity, the club itself when left out.
    :raises RegisterFeeError: 404 for books of another club.
    """
    entity = _entity(db, account_id, books_id)
    if value or fee_entities.creditor_of(db, account_id, entity.id) is not None:
        fee_entities.creditor_for(db, account_id, entity).honorary_exempt = value
        db.flush()


def creditor_id(db: Session, account_id: uuid.UUID) -> str:
    """Reads the creditor identifier of the club.

    :param db: Database session.
    :param account_id: The club.
    :return: The identifier, empty when not set.
    """
    row = fee_entities.creditor_of(db, account_id, account_id)
    return row.creditor_id if row else ""


def set_creditor_id(db: Session, account_id: uuid.UUID, text: str, books_id: object = None) -> str:
    """Stores the creditor identifier of a legal entity.

    :param db: Database session; flushed, not committed.
    :param account_id: The club.
    :param text: What was typed; empty removes it.
    :param books_id: Books of the entity, the club itself when left out (#1391).
    :return: The normalized identifier.
    :raises RegisterFeeError: 422 when it does not have the shape of a creditor identifier, 404 for
        books of another club.
    """
    value = re.sub(r"\s+", "", text or "").upper()
    if value and not valid_creditor_id(value):
        raise RegisterFeeError(
            _("Die Gläubiger-ID hat die Form DE98ZZZ09999999999."), 422, "creditor_id"
        )
    row = fee_entities.creditor_for(db, account_id, _entity(db, account_id, books_id))
    row.creditor_id = value
    db.flush()
    return value
