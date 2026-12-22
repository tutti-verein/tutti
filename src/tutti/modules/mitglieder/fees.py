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

All of it belongs to the fees right (``mitglieder.beitraege``); the history of a person only
records that fees or bank data changed, never an IBAN (the hint and the other fields are not
written either). The creditor identifier of the club is a setting of the account. Nothing here
commits; the caller owns the transaction.
"""

import re
import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tutti import data_crypto
from tutti.access import GroupContext
from tutti.amounts import plain_amount
from tutti.clock import today
from tutti.config import Settings
from tutti.history.service import record_event
from tutti.i18n import _
from tutti.models import (
    FeeRhythm,
    PaymentMethod,
    RegisterBankAccount,
    RegisterFeeKind,
    RegisterPerson,
    RegisterPersonFee,
    RegisterSettings,
    RegisterStatusPeriod,
    RegisterValue,
    ValueKind,
)
from tutti.modules.mitglieder import bank_log
from tutti.modules.mitglieder.history import PERSON_KIND
from tutti.modules.mitglieder.register import running_on

MAX_NAME = 100
MAX_REMARK = 255
MAX_IBAN = 50
MAX_AMOUNT = Decimal("99999.99")
# A mandate that was not used for this many months expires (SEPA rule)
MANDATE_EXPIRY_MONTHS = 36
# Lengths of an IBAN by country for the usual ones; others are only held to 15 to 34 characters
IBAN_LENGTHS = {
    "DE": 22,
    "AT": 20,
    "CH": 21,
    "LI": 21,
    "NL": 18,
    "BE": 16,
    "FR": 27,
    "IT": 27,
    "ES": 24,
    "LU": 20,
    "DK": 18,
    "PL": 28,
}
_IBAN_SHAPE = re.compile(r"^[A-Z]{2}\d{2}[A-Z0-9]{11,30}$")
_BIC_SHAPE = re.compile(r"^[A-Z]{4}[A-Z]{2}[A-Z0-9]{2}([A-Z0-9]{3})?$")
_CREDITOR_SHAPE = re.compile(r"^[A-Z]{2}\d{2}[A-Z0-9]{3}[A-Z0-9]{1,28}$")


class MandateState(StrEnum):
    """Where a SEPA mandate stands on a day."""

    NONE = "none"
    ACTIVE = "active"
    EXPIRED = "expired"


class RegisterFeeError(ValueError):
    """A change of fees or bank data that is refused; the message is for the user."""

    def __init__(self, message: str, status: int, field: str | None = None) -> None:
        """Stores the message and the HTTP status the API answers with.

        :param message: German text for the user, empty for a plain 404.
        :param status: ``404`` (unknown object), ``409`` (in use, taken or bank data locked) or
            ``422`` (wrong input).
        :param field: Form field of the web dialog the message belongs to, ``None`` when unknown.
        """
        super().__init__(message)
        self.status = status
        self.field = field


@dataclass(frozen=True)
class PersonFeeRow:
    """A fee of a person with its kind and the amount it comes to.

    :param entry: The assignment.
    :param kind: The fee kind.
    :param amount: What is charged per payment: ``0`` when exempt, else the own amount or the one
        of the kind.
    :param payer: The person who pays for a family fee, ``None`` when the person pays.
    """

    entry: RegisterPersonFee
    kind: RegisterFeeKind
    amount: Decimal
    payer: RegisterPerson | None


def add_months(day: date, months: int) -> date:
    """Adds calendar months to a day, a day past the end of the month moves to its last day.

    :param day: The start day.
    :param months: Months to add.
    :return: The day.
    """
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    month += 1
    last = (date(year + (month == 12), month % 12 + 1, 1) - date.resolution).day
    return date(year, month, min(day.day, last))


# ---- IBAN, BIC, creditor -------------------------------------------------------------------


def normalize_iban(text: str) -> str:
    """Removes spaces and writes an IBAN in capitals.

    :param text: What the user typed.
    :return: The IBAN without spaces.
    """
    return re.sub(r"\s+", "", text or "").upper()


def valid_iban(iban: str) -> bool:
    """Checks the shape, the length of the country and the check digits of an IBAN.

    :param iban: A normalized IBAN.
    :return: ``True`` when it is a plausible IBAN with correct check digits.
    """
    if not _IBAN_SHAPE.match(iban) or len(iban) < 15 or len(iban) > 34:
        return False
    expected = IBAN_LENGTHS.get(iban[:2])
    if expected is not None and len(iban) != expected:
        return False
    moved = iban[4:] + iban[:4]
    digits = "".join(str(int(char, 36)) for char in moved)
    return int(digits) % 97 == 1


def iban_hint(iban: str) -> str:
    """Builds the masked display of an IBAN: country, check digits hidden, last four digits.

    :param iban: A normalized IBAN.
    :return: For example ``DE•• •••• 3000``.
    """
    return f"{iban[:2]}•• •••• {iban[-4:]}"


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
    :raises RegisterFeeError: 422 for bad input, 404 for a status of another club.
    """
    out: dict[str, object] = {}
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
        raw = str(data["suggest_max_age"] or "").strip()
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


def create_kind(db: Session, account_id: uuid.UUID, data: dict[str, object]) -> RegisterFeeKind:
    """Creates a fee kind at the end of the list.

    :param db: Database session; flushed, not committed.
    :param account_id: The club.
    :param data: ``name`` and ``amount`` are required; ``rhythm`` (default yearly), ``due_month``,
        ``due_day``, ``suggest_max_age``, ``suggest_status_id`` and ``family`` are optional.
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
    :raises RegisterFeeError: 422 for bad input, 409 for a name that is taken.
    """
    for key, value in _kind_fields(db, account_id, data).items():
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
        raise RegisterFeeError(_("Diesen Namen gibt es schon."), 409, "name") from error


def delete_kind(db: Session, account_id: uuid.UUID, kind: RegisterFeeKind) -> None:
    """Deletes a fee kind that nobody uses.

    :param db: Database session; flushed, not committed.
    :param account_id: The club.
    :param kind: The kind.
    :raises RegisterFeeError: 409 when a person has the kind (archive it instead).
    """
    if kind_usage(db, [kind.id]).get(kind.id):
        raise RegisterFeeError(
            _("Die Beitragsart ist vergeben und lässt sich nur archivieren."), 409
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
    result = []
    for entry, kind in rows:
        amount = (
            Decimal("0.00")
            if entry.exempt
            else (entry.amount if entry.amount is not None else kind.amount)
        )
        payer = db.get(RegisterPerson, entry.payer_person_id) if entry.payer_person_id else None
        result.append(PersonFeeRow(entry, kind, amount, payer))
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


def _fee_fields(
    db: Session, account_id: uuid.UUID, person: RegisterPerson, data: dict[str, object]
) -> dict[str, object]:
    """Checks the fields of a fee of a person.

    :param db: Database session.
    :param account_id: The club.
    :param person: The person.
    :param data: The fields given.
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
        raise RegisterFeeError(_("Die Beitragsart ist archiviert."), 409, "fee_kind_id")
    entry = RegisterPersonFee(account_id=person.account_id, person_id=person.id, **values)
    _check_order(entry)
    db.add(entry)
    db.flush()
    _log(db, ctx, person, "fees", None, _describe_fee(entry, kind))
    return entry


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
    :raises RegisterFeeError: 404 or 422.
    """
    before = _describe_fee(entry, db.get(RegisterFeeKind, entry.fee_kind_id))
    for key, value in _fee_fields(db, person.account_id, person, data).items():
        if key == "valid_from" and value is None:
            raise RegisterFeeError(_("Bitte ein gültiges Datum eingeben."), 422, key)
        if key == "fee_kind_id" and value != entry.fee_kind_id:
            new_kind = db.get(RegisterFeeKind, value)
            if new_kind is not None and new_kind.archived:
                raise RegisterFeeError(_("Die Beitragsart ist archiviert."), 409, "fee_kind_id")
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
    """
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


def mandate_state(row: RegisterBankAccount | None, on: date | None = None) -> MandateState:
    """Tells whether the SEPA mandate of a person holds on a day.

    :param row: The bank data, ``None`` for none.
    :param on: The day, today when left out.
    :return: ``none`` without a mandate date, ``expired`` when 36 months passed since the last use
        (or the signing when never used), else ``active``.
    """
    if row is None or row.mandate_date is None:
        return MandateState.NONE
    base = row.mandate_last_used or row.mandate_date
    if (on or today()) > add_months(base, MANDATE_EXPIRY_MONTHS):
        return MandateState.EXPIRED
    return MandateState.ACTIVE


def suggest_reference(db: Session, person: RegisterPerson) -> str:
    """Makes a free mandate reference from the member number.

    :param db: Database session.
    :param person: The person.
    :return: ``M<number>``, with a counter when taken; letters, digits and dashes only.
    """
    base = "M" + re.sub(r"[^A-Za-z0-9]", "", person.member_number or "") or "M"
    base = base[:30]
    candidate, counter = base, 1
    while db.scalar(
        select(func.count())
        .select_from(RegisterBankAccount)
        .where(
            RegisterBankAccount.account_id == person.account_id,
            RegisterBankAccount.mandate_reference == candidate,
            RegisterBankAccount.person_id != person.id,
        )
    ):
        counter += 1
        candidate = f"{base}-{counter}"
    return candidate


def set_bank(
    db: Session,
    settings: Settings,
    ctx: GroupContext,
    person: RegisterPerson,
    data: dict[str, object],
) -> RegisterBankAccount:
    """Stores the given bank data of a person; fields left out stay.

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
        an
        invalid IBAN, BIC or day, 404 for a holder of another club.
    """
    iban_text = normalize_iban(str(data.get("iban") or ""))
    if iban_text and not data_crypto.available(settings):
        raise RegisterFeeError(
            _("Bankdaten sind gesperrt: Der Schlüssel DATA_ENCRYPTION_KEY ist nicht gesetzt."),
            409,
            "iban",
        )
    if len(iban_text) > MAX_IBAN:
        raise RegisterFeeError(_("Die IBAN ist ungültig."), 422, "iban")
    row = db.get(RegisterBankAccount, person.id)
    created = row is None
    if row is None:
        row = RegisterBankAccount(person_id=person.id, account_id=person.account_id)
        db.add(row)
    if "payment_method" in data:
        try:
            row.payment_method = PaymentMethod(str(data["payment_method"]))
        except ValueError as error:
            raise RegisterFeeError(_("Unbekannte Zahlungsart."), 422, "payment_method") from error
    if iban_text:
        if not valid_iban(iban_text):
            raise RegisterFeeError(_("Die IBAN ist ungültig."), 422, "iban")
        row.iban_token = data_crypto.encrypt(settings, iban_text)
        row.iban_hint = iban_hint(iban_text)
    elif data.get("clear_iban"):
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
    for key in ("mandate_date", "mandate_first_used", "mandate_last_used"):
        if key in data:
            raw = data[key]
            if raw in (None, ""):
                setattr(row, key, None)
            elif isinstance(raw, date):
                setattr(row, key, raw)
            else:
                try:
                    setattr(row, key, date.fromisoformat(str(raw)))
                except ValueError as error:
                    raise RegisterFeeError(
                        _("Bitte ein gültiges Datum eingeben."), 422, key
                    ) from error
    if "mandate_reference" in data:
        reference = re.sub(r"\s+", "", str(data["mandate_reference"] or ""))
        if len(reference) > 35 or not re.fullmatch(r"[A-Za-z0-9+?/:().,'-]*", reference):
            raise RegisterFeeError(_("Die Mandatsreferenz ist ungültig."), 422, "mandate_reference")
        row.mandate_reference = reference or None
    if row.mandate_date is not None and not row.mandate_reference:
        row.mandate_reference = suggest_reference(db, person)
    changed = created or db.is_modified(row)
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError as error:
        raise RegisterFeeError(
            _("Diese Mandatsreferenz gibt es schon."), 409, "mandate_reference"
        ) from error
    if changed:
        _log(db, ctx, person, "bank", None if created else "vorhanden", _("Bankdaten geändert"))
        bank_log.record(db, ctx, bank_log.CHANGE, person)
    return row


def delete_bank(db: Session, ctx: GroupContext, person: RegisterPerson) -> bool:
    """Removes all bank data of a person.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The person.
    :return: ``True`` when there was a row.
    """
    row = db.get(RegisterBankAccount, person.id)
    if row is None:
        return False
    _log(db, ctx, person, "bank", "vorhanden", None)
    bank_log.record(db, ctx, bank_log.DELETE, person)
    db.delete(row)
    db.flush()
    return True


# ---- settings of the club ------------------------------------------------------------------


def creditor_id(db: Session, account_id: uuid.UUID) -> str:
    """Reads the creditor identifier of the club.

    :param db: Database session.
    :param account_id: The club.
    :return: The identifier, empty when not set.
    """
    row = db.get(RegisterSettings, account_id)
    return row.creditor_id if row else ""


def set_creditor_id(db: Session, account_id: uuid.UUID, text: str) -> str:
    """Stores the creditor identifier of the club.

    :param db: Database session; flushed, not committed.
    :param account_id: The club.
    :param text: What was typed; empty removes it.
    :return: The normalized identifier.
    :raises RegisterFeeError: 422 when it does not have the shape of a creditor identifier.
    """
    value = re.sub(r"\s+", "", text or "").upper()
    if value and not valid_creditor_id(value):
        raise RegisterFeeError(
            _("Die Gläubiger-ID hat die Form DE98ZZZ09999999999."), 422, "creditor_id"
        )
    row = db.get(RegisterSettings, account_id)
    if row is None:
        row = RegisterSettings(account_id=account_id)
        db.add(row)
    row.creditor_id = value
    db.flush()
    return value
