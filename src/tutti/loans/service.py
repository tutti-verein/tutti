# SPDX-License-Identifier: AGPL-3.0-or-later
"""Lending objects of any module: issue, extend, take back, list.

Every step writes an event into the history of the object (``tutti.history``) in the same
transaction, in the group that owns the object (``history_group``): for most kinds the lending
group, for shared inventory the primary group of the item, then without the recipient. The loan
itself belongs to the lending group, its lists show it and only it takes the object back. A
single object has at most one open loan, the database enforces it with a partial unique index.
A stock (#483, ``LoanKind.stocks``) goes out in parts: several open loans, each with a quantity,
counted under a lock of the object, so their sum never exceeds the stock. A part can come back
alone (``return_loan`` with a quantity splits the loan: the open loan keeps the rest, a closed
copy with the same issue data holds what came back), and lost units are written off the stock
(``write_off_loan``). The
recipient is a member of the group when the typed name matches exactly one member or the member
was chosen by membership (#435), otherwise free text; the name is kept as it was, so a loan
still reads right after the member left. Names of free-text recipients are removed once the
object is deleted or retired (``forget_object``).
Before a member is removed or leaves, ``open_loans_of_member`` lists what they still have (#424);
removing stays possible and leaves the loans open.

A member who got an object confirms its receipt and the loan terms in the app (#421,
``confirm_loan``) for kinds that allow it (``LoanKind.confirmable``). The loan keeps the time and
a copy of the terms text, so a later change of the terms does not alter what was confirmed; the
copy goes with the loan when the object is deleted. The confirmation is no electronic signature
in the legal sense, the signed slip on paper (#420) stays the proof the club keeps.
"""

import uuid
from collections.abc import Callable, Collection, Iterable, Mapping
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from types import EllipsisType

from babel.support import LazyProxy
from fastapi import HTTPException, status
from sqlalchemy import ColumnElement, Connection, Select, delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.change_seq import lock_groups_needed
from tutti.clock import today
from tutti.conditions import Condition, ConditionError, clean_condition
from tutti.date_limits import check_days
from tutti.display_text import shown_unit
from tutti.error_codes import coded, passed_on
from tutti.history.actor import anonymous_actor
from tutti.history.anonymous import ANONYMOUS, ANONYMOUS_NAMES, DELETED_PERSON
from tutti.history.service import anonymise_recipients, note_recipient, record_event
from tutti.i18n import N_, _, _l
from tutti.loans.kinds import LoanKind, LoanObject, Stock
from tutti.loans.terms import object_terms, terms_digest, terms_scope_key
from tutti.models import Group, Loan, Membership, RecipientKind, RegisterPerson, User
from tutti.models.base import utc_now
from tutti.stats.daily import bump
from tutti.stats.figures import StatFigure
from tutti.suggest.fields import Suggestion

# Loans per page in the list of the group
PAGE_SIZE = 50

# Longest name and contact of a recipient
MAX_NAME_LENGTH = 200

# Messages are marked with ``N_`` and translated where they are raised (``_(CLOSED)``), so the
# language of the request decides; the ``{done}``/``{verb}`` fields are filled after translating.
ALREADY_LENT = N_("Das ist schon {done}.")
ALL_OUT = N_("Alle Einheiten sind schon {done}.")
NOT_A_STOCK = N_("Nur von Beständen lässt sich mehr als eine Einheit {verb}.")
# Most units of a stock, far more than any club has; no loan can be larger
MAX_QUANTITY = 1_000_000

BAD_QUANTITY = N_("Die Menge muss mindestens 1 sein.")
GONE = N_("Das gibt es nicht mehr.")
CLOSED = N_("Die Ausleihe ist schon abgeschlossen.")
# A stock whose units were all written off as lost (#483); refilled by changing its quantity
EMPTY_STOCK = N_("Der Bestand ist leer. Trag erst wieder eine Menge ein.")
# Writing off lowers the stock, the module asks for the right to change the object (#483)
WRITE_OFF_DENIED = N_("Als verloren ausbuchen darf nur, wer den Bestand bearbeiten darf.")


class LoanError(ValueError):
    """A loan step that is not possible, with a German message for the form or the API.

    :param message: German message.
    :param field: Field of the form and the API the message belongs to (``issued_on``), ``None``
        for a message about the whole step.
    """

    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


class WriteOffDeniedError(LoanError):
    """The user may lend but not write units off, which changes the object (#483, API 403)."""


class AlreadyLentError(LoanError):
    """The object has an open loan already (API 409)."""

    api_code = "already_lent"


class TermsChangedError(LoanError):
    """The loan terms changed after the member read them, the confirmation waits (API 409)."""

    api_code = "terms_changed"


TERMS_CHANGED = N_(
    "Die Leihbedingungen wurden inzwischen geändert. Bitte lies sie noch einmal und bestätige dann."
)


@dataclass(frozen=True)
class LoanRow:
    """One loan of the list, with the object it is about.

    :param loan: The loan.
    :param kind: Its kind.
    :param target: How the object is shown, ``None`` when it no longer exists.
    :param overdue: Whether it is open and its return date has passed.
    :param member_left: Whether it went to a member who is no longer in the group.
    """

    loan: Loan
    kind: LoanKind
    target: LoanObject | None
    overdue: bool
    member_left: bool


def loan_kinds(ctx: GroupContext) -> list[LoanKind]:
    """Lists the kinds the user may lend, of the modules the group has on.

    :param ctx: Group context of the request.
    :return: Kinds in registry order.
    """
    from tutti.modules import usable_modules

    return [
        kind
        for module in usable_modules(ctx)
        for kind in module.loan_kinds
        if ctx.can(kind.permission)
    ]


def own_loan_kinds(ctx: GroupContext) -> list[LoanKind]:
    """Lists the kinds whose objects a recipient may see by name among their own loans.

    The rule of the profile before leaving (#424): a kind counts when the group has its module on
    and the user holds ``LoanKind.own_permission`` (scores ``noten.lesen``, inventory
    ``inventar.eigene``); ``None`` shows the names to every recipient. The module's read
    permission is not needed, "Meine Ausrüstung" works with ``inventar.eigene`` alone.

    :param ctx: Group context of the member asking about their own loans.
    :return: Kinds in registry order.
    """
    from tutti.modules import enabled_modules

    return [
        kind
        for module in enabled_modules(ctx.group)
        for kind in module.loan_kinds
        if kind.own_permission is None or ctx.can(kind.own_permission)
    ]


def loan_kind_for(ctx: GroupContext, key: str) -> LoanKind:
    """Finds a kind the user may lend.

    :param ctx: Group context of the request.
    :param key: Kind, ``<module>.<object>``.
    :return: The kind.
    :raises HTTPException: 404 when no usable module announces it, 403 without its permission.
    """
    from tutti.modules import usable_modules

    for module in usable_modules(ctx):
        for kind in module.loan_kinds:
            if kind.key == key:
                if not ctx.can(kind.permission):
                    raise HTTPException(status.HTTP_403_FORBIDDEN)
                return kind
    raise HTTPException(status.HTTP_404_NOT_FOUND)


def object_for(db: Session, ctx: GroupContext, kind: LoanKind, object_id: uuid.UUID) -> LoanObject:
    """Looks up an object of the group.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param kind: Kind of the object.
    :param object_id: Its id.
    :return: How it is shown.
    :raises HTTPException: 404 when it does not belong to the group.
    """
    found = kind.describe(db, ctx.group.id, [object_id]).get(object_id)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return found


def loan_in_group(
    db: Session, ctx: GroupContext, loan_id: uuid.UUID, *, lock: bool = True
) -> tuple[Loan, LoanKind]:
    """Loads a loan of the group whose kind the user may lend.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param loan_id: Id from the path.
    :param lock: Whether to lock the row; only reads (the slip, #340) leave it unlocked.
    :return: The loan and its kind.
    :raises HTTPException: 404 for loans of other groups or unknown kinds, 403 without the
        permission of the kind.
    """
    # Locked, so two returns or extensions at once cannot both pass the check for an open loan.
    # populate_existing reloads a row the session already holds (the handover page lists the
    # loans unlocked first), otherwise a return committed meanwhile would stay unseen.
    query = select(Loan).where(Loan.id == loan_id, Loan.group_id == ctx.group.id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    loan = db.scalar(query)
    if loan is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return loan, loan_kind_for(ctx, loan.kind)


def history_group(db: Session, ctx: GroupContext, kind: str, object_id: uuid.UUID) -> uuid.UUID:
    """Finds the group whose history gets the events of a loan.

    :param db: Database session.
    :param ctx: Group context of the lending group.
    :param kind: Kind of the object.
    :param object_id: Its id.
    :return: The owner the kind names (``LoanKind.owner_of``), otherwise the lending group.
    """
    # Every module the group has on, not only those the user may read: a member with just
    # inventar.eigene confirms a shared item (#421), and its events still belong to the owner.
    from tutti.modules import enabled_modules

    for module in enabled_modules(ctx.group):
        for loan_kind in module.loan_kinds:
            if loan_kind.key == kind and loan_kind.owner_of is not None:
                return loan_kind.owner_of(db, object_id) or ctx.group.id
    return ctx.group.id


def open_loan_by_id(
    db: Session, group_id: uuid.UUID, kind: str, loan_id: uuid.UUID | None
) -> Loan | None:
    """Checks that an id, for instance from the address of a page, names an open loan of a group.

    :param db: Database session.
    :param group_id: The group; loans of other groups are never found.
    :param kind: Kind of the loan.
    :param loan_id: The id, may be anything, ``None`` when none was sent.
    :return: The loan, ``None`` when the id names no open loan of this kind in the group.
    """
    if loan_id is None:
        return None
    return db.scalar(
        select(Loan).where(
            Loan.id == loan_id,
            Loan.group_id == group_id,
            Loan.kind == kind,
            Loan.returned_on.is_(None),
        )
    )


def open_loan(db: Session, group_id: uuid.UUID, kind: str, object_id: uuid.UUID) -> Loan | None:
    """Returns the open loan of an object of a group.

    :param db: Database session.
    :param group_id: The group; loans of other groups are never found.
    :param kind: Kind of the object.
    :param object_id: Its id.
    :return: The loan, ``None`` when the object is not lent.
    """
    return db.scalar(
        select(Loan).where(
            Loan.group_id == group_id,
            Loan.kind == kind,
            Loan.object_id == object_id,
            Loan.returned_on.is_(None),
        )
    )


def last_return(db: Session, group_id: uuid.UUID, kind: str, object_id: uuid.UUID) -> Loan | None:
    """Returns the loan of an object a group took back last, for the receipt on its page (#423).

    :param db: Database session.
    :param group_id: The group; loans of other groups are never found.
    :param kind: Kind of the object.
    :param object_id: Its id.
    :return: The loan with the latest return, ``None`` when the group never took it back.
    """
    return db.scalars(
        select(Loan)
        .where(
            Loan.group_id == group_id,
            Loan.kind == kind,
            Loan.object_id == object_id,
            Loan.returned_on.is_not(None),
            # Lost units came back to nobody, there is no receipt for them (#483)
            Loan.written_off.is_(False),
        )
        .order_by(Loan.returned_on.desc(), Loan.created_at.desc(), Loan.id.desc())
        .limit(1)
    ).first()


def open_loans_for(
    db: Session, group_id: uuid.UUID, kind: str, object_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, Loan]:
    """Returns the open loans of several objects of a group at once, for badges in lists.

    :param db: Database session.
    :param group_id: The group; loans of other groups are never found.
    :param kind: Kind of the objects.
    :param object_ids: Their ids.
    :return: Open loan by object id; objects that are not lent are missing.
    """
    if not object_ids:
        return {}
    loans = db.scalars(
        select(Loan).where(
            Loan.group_id == group_id,
            Loan.kind == kind,
            Loan.object_id.in_(list(object_ids)),
            Loan.returned_on.is_(None),
        )
    )
    return {loan.object_id: loan for loan in loans}


def issued_quantities(
    db: Session, kind: str, object_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, int]:
    """Sums the open quantities of objects over every group that lent them (#483).

    A shared item can be out with its own group and a partner group at once; both count
    against its stock.

    :param db: Database session.
    :param kind: Kind of the objects.
    :param object_ids: Their ids.
    :return: Units out by object id; objects that are not lent are missing.
    """
    if not object_ids:
        return {}
    rows = db.execute(
        select(Loan.object_id, func.sum(Loan.quantity))
        .where(
            Loan.kind == kind,
            Loan.object_id.in_(list(object_ids)),
            Loan.returned_on.is_(None),
        )
        .group_by(Loan.object_id)
    )
    return {object_id: int(total) for object_id, total in rows}


def stock_of(
    db: Session, kind: LoanKind, object_id: uuid.UUID, *, lock: bool = False
) -> Stock | None:
    """Asks the module whether an object is a stock and how many units it has (#483).

    :param db: Database session.
    :param kind: Kind of the object.
    :param object_id: Its id.
    :param lock: Whether the module locks the object's row, before counting free units to issue.
    :return: The stock, ``None`` for a single object or a kind without stocks.
    """
    if kind.stocks is None:
        return None
    return kind.stocks(db, [object_id], lock).get(object_id)


@dataclass(frozen=True)
class FreeUnits:
    """How many units of a stock are still free, for the form to issue (#483).

    :param stock: The stock.
    :param issued: Units out, over every group.
    """

    stock: Stock
    issued: int

    @property
    def free(self) -> int:
        """Counts the units left to issue.

        :return: Units of the stock minus those out, never below 0.
        """
        return max(self.stock.quantity - self.issued, 0)


def free_units(db: Session, kind: LoanKind, object_id: uuid.UUID) -> FreeUnits | None:
    """Tells how many units of a stock can still go out, unlocked, for showing.

    :param db: Database session.
    :param kind: Kind of the object.
    :param object_id: Its id.
    :return: The free units, ``None`` for a single object.
    """
    stock = stock_of(db, kind, object_id)
    if stock is None:
        return None
    return FreeUnits(stock, issued_quantities(db, kind.key, [object_id]).get(object_id, 0))


def member_left(loan: Loan) -> bool:
    """Tells whether a loan went to a member who is no longer in the group.

    :param loan: The loan.
    :return: ``True`` for a member recipient without membership; not for somebody whose data were
        erased (#1152), nothing is said about them any more.
    """
    return (
        loan.recipient_kind == RecipientKind.MEMBER
        and loan.recipient_membership_id is None
        and loan.recipient_name != DELETED_PERSON
    )


def is_overdue(loan: Loan, on: date | None = None) -> bool:
    """Tells whether an open loan should have come back already.

    :param loan: The loan.
    :param on: Day to judge, today by default.
    :return: ``True`` when it is open and its return date lies before the day.
    """
    return loan.returned_on is None and loan.due_on is not None and loan.due_on < (on or today())


def _clean(text: str | None, label: str, field: str) -> str | None:
    """Trims a text field and checks its length.

    :param text: Raw text.
    :param label: German name of the field for the message (marked with ``N_`` by the caller).
    :param field: Name of the field in the form and the API.
    :return: The trimmed text, ``None`` when empty.
    :raises LoanError: When it is too long.
    """
    value = (text or "").strip()
    if len(value) > MAX_NAME_LENGTH:
        raise LoanError(
            _("{label} ist zu lang (höchstens {max} Zeichen).").format(
                label=_(label), max=MAX_NAME_LENGTH
            ),
            field,
        )
    return value or None


def _condition(value: str | None) -> Condition | None:
    """Reads the condition chosen in a form or sent to the API (#492).

    :param value: Key or German label of a condition, empty for none.
    :return: The condition, ``None`` when empty.
    :raises LoanError: When the value names no condition of the list.
    """
    try:
        return clean_condition(value)
    except ConditionError as error:
        raise passed_on(LoanError(str(error), "condition"), error) from error


def _check_quantity(quantity: int) -> None:
    """Checks that a quantity counts at least one unit.

    :param quantity: The quantity.
    :raises LoanError: When it is below 1.
    """
    if quantity < 1:
        raise LoanError(_(BAD_QUANTITY), "quantity")


def resolve_recipient(
    db: Session, group: Group, name: str
) -> tuple[RecipientKind, uuid.UUID | None]:
    """Decides whether a typed name is a member of the group.

    :param db: Database session.
    :param group: The group.
    :param name: Name as typed.
    :return: ``MEMBER`` with the membership when exactly one member has this display name
        (case ignored), otherwise ``TEXT`` without one.
    """
    matches = db.scalars(
        select(Membership.id)
        .join(User, User.id == Membership.user_id)
        .where(Membership.group_id == group.id, func.lower(User.display_name) == name.lower())
        .limit(2)
    ).all()
    if len(matches) == 1:
        return RecipientKind.MEMBER, matches[0]
    return RecipientKind.TEXT, None


def _loan_data(loan: Loan) -> dict[str, object]:
    """Collects what the history keeps about a loan.

    :param loan: The loan.
    :return: Recipient, kind of recipient, contact and dates; for a loan of a stock also its
        quantity (#483).
    """
    data: dict[str, object] = {
        "loan_id": loan.id,
        "recipient_name": loan.recipient_name,
        "recipient_kind": loan.recipient_kind,
        "recipient_contact": loan.recipient_contact,
        "due_on": loan.due_on,
    }
    if loan.stock:
        data["quantity"] = loan.quantity
    return data


def _record_loan_event(
    db: Session,
    ctx: GroupContext,
    loan: Loan,
    event: str,
    data: dict[str, object],
    note: str | None,
    *,
    hide_actor: bool = False,
) -> None:
    """Writes an event of a loan into the history of the group that owns the object.

    When another group owns it (a shared item), its history learns that and when the object went
    out, and which group issued it, but not to whom: recipients stay with the lending group.
    With ``hide_actor`` it does not learn who acted either; the confirmation (#421) uses that,
    because there the actor is the recipient. Issue, extension and return by a partner group keep
    their actor, as since #277: the owner sees who of the partner group handled its item.

    :param db: Database session.
    :param ctx: Group context of the lending group.
    :param loan: The loan.
    :param event: ``loaned``, ``extended``, ``returned``, ``written_off`` or ``confirmed``.
    :param data: Details of the event, recipient data included.
    :param note: Note of the event.
    :param hide_actor: Leave the actor empty when the event goes into another group's history.
    """
    owner = history_group(db, ctx, loan.kind, loan.object_id)
    foreign = owner != ctx.group.id
    if foreign:
        data = {
            key: value
            for key, value in data.items()
            if key not in {"recipient_name", "recipient_kind", "recipient_contact"}
        } | {"lending_group": ctx.group.name}
        note = None
    with anonymous_actor(db) if foreign and hide_actor else nullcontext():
        record_event(
            db,
            group_id=owner,
            kind=loan.kind,
            object_id=loan.object_id,
            event=event,
            data=data,
            note=note,
        )


def check_issue_days(
    issued_on: date | None, due_on: date | None, stored: Loan | None = None
) -> None:
    """Checks the days of an issue on their own (#1077, #1183).

    :param issued_on: Day of issue, ``None`` for today.
    :param due_on: Planned return, which may lie ahead.
    :param stored: The loan that is being changed, its own days pass.
    :raises LoanError: With the field, for an issue in the future or a year out of range.
    """
    check_days(LoanError, stored, issued_on=issued_on, due_on=due_on)
    if issued_on is not None and issued_on > today():
        raise LoanError(_("Die Ausgabe kann nicht in der Zukunft liegen."), "issued_on")


def check_return_day(returned_on: date | None) -> None:
    """Checks that something does not come back on a day that is still to come (#1077).

    :param returned_on: Day of return, ``None`` for today.
    :raises LoanError: With the field, for a day in the future.
    """
    if returned_on is not None and returned_on > today():
        raise LoanError(_("Die Rückgabe kann nicht in der Zukunft liegen."), "returned_on")


def _check_dates(issued_on: date, due_on: date | None) -> None:
    """Checks that a return date does not lie before the day of issue.

    :param issued_on: Day of issue.
    :param due_on: Planned return.
    :raises LoanError: When it does.
    """
    if due_on is not None and due_on < issued_on:
        raise LoanError(_("Die Rückgabe kann nicht vor der Ausgabe liegen."), "due_on")


UNKNOWN_MEMBER = N_("Dieses Mitglied gibt es in der Gruppe nicht.")


def chosen_recipient(
    db: Session, group: Group, recipient: str | None, membership_id: uuid.UUID | None
) -> tuple[str, RecipientKind, uuid.UUID | None]:
    """Decides who gets an object: a member chosen by membership, or a typed name (#435).

    :param db: Database session.
    :param group: The lending group.
    :param recipient: Name as typed; ignored when a membership is given.
    :param membership_id: A member chosen on the page of a person, so two members of the same
        name stay apart; it must belong to ``group``.
    :return: Name to store, kind of recipient and membership; a chosen member keeps the current
        display name, a typed name becomes a member when exactly one member has it.
    :raises LoanError: Without a name, for a name too long, or for a membership of another group
        or none at all (one neutral message for both).
    """
    if membership_id is not None:
        member = db.scalar(
            select(Membership).where(
                Membership.id == membership_id, Membership.group_id == group.id
            )
        )
        if member is None:
            raise LoanError(_(UNKNOWN_MEMBER), "membership_id")
        return member.user.display_name[:MAX_NAME_LENGTH], RecipientKind.MEMBER, member.id
    name = _clean(recipient, N_("Der Name"), "recipient")
    if name is None:
        raise LoanError(_("Bitte angeben, wer es bekommt."), "recipient")
    recipient_kind, found = resolve_recipient(db, group, name)
    return name, recipient_kind, found


UNKNOWN_REGISTER_PERSON = N_("Diese Person steht nicht in der Mitgliederkartei.")
# Key of the module of the member records in ``Group.enabled_modules`` (#721)
REGISTER_MODULE = "mitglieder"
# Permission to read the member records; without it the records are neither suggested nor matched
REGISTER_READ = "mitglieder.lesen"


def _register_name(person: RegisterPerson) -> str:
    """Gives the name of a person of the member records.

    :param person: The person.
    :return: First and last name, cut to the longest name of a recipient.
    """
    name = " ".join(part for part in (person.first_name, person.last_name) if part)
    return name[:MAX_NAME_LENGTH]


def register_recipient(
    db: Session, group: Group, person_id: uuid.UUID
) -> tuple[str, RecipientKind, uuid.UUID]:
    """Takes a person of the member records as recipient (#721).

    :param db: Database session.
    :param group: The lending group; its account holds the records and the module must be on.
    :param person_id: The person, chosen by id.
    :return: Name to store, ``REGISTER`` and the person.
    :raises LoanError: For a person of another club, one whose data were erased or while the module
        is off (one neutral message for all).
    """
    person = db.get(RegisterPerson, person_id) if REGISTER_MODULE in group.enabled_modules else None
    if person is None or person.account_id != group.account_id or person.erased_on is not None:
        raise LoanError(_(UNKNOWN_REGISTER_PERSON), "register_person_id")
    return _register_name(person), RecipientKind.REGISTER, person.id


# What the database says when the recipient of a new loan is gone
GONE_RECIPIENTS = {
    "fk_loans_recipient_membership_id_memberships": UNKNOWN_MEMBER,
    "fk_loans_recipient_register_person_id_register_people": UNKNOWN_REGISTER_PERSON,
}


def _refused_loan(error: IntegrityError, kind: LoanKind, recipient_field: str) -> LoanError | None:
    """Tells why the database did not take a new loan.

    Object and recipient were fine when the request looked; somebody else was a moment faster.

    :param error: The error of the database.
    :param kind: Kind of the object.
    :param recipient_field: Name of the field that chose the recipient.
    :return: The error for the user, ``None`` when it is none a user can cause.
    """
    broken = getattr(getattr(error.orig, "diag", None), "constraint_name", None)
    if broken == "uq_loans_open_object":
        return AlreadyLentError(_(ALREADY_LENT).format(done=kind.done))
    gone = GONE_RECIPIENTS.get(broken or "")
    return LoanError(_(gone), recipient_field) if gone is not None else None


def register_match(db: Session, group: Group, name: str) -> uuid.UUID | None:
    """Finds the one person of the member records who has a typed name.

    :param db: Database session.
    :param group: The lending group.
    :param name: Name as typed.
    :return: The person when the module is on and exactly one person has this name (case
        ignored, first and last name in either order of typing as ``First Last``), else ``None``.
    """
    if REGISTER_MODULE not in group.enabled_modules:
        return None
    full = func.lower(
        func.trim(func.concat(RegisterPerson.first_name, " ", RegisterPerson.last_name))
    )
    found = db.scalars(
        select(RegisterPerson.id)
        .where(
            RegisterPerson.account_id == group.account_id,
            RegisterPerson.erased_on.is_(None),
            full == " ".join(name.lower().split()),
        )
        .limit(2)
    ).all()
    return found[0] if len(found) == 1 else None


def _erased(db: Session, person_id: uuid.UUID) -> bool:
    """Tells whether the data of a person of the member records are gone by now.

    :param db: Database session; asks the database, not an object loaded before.
    :param person_id: The person.
    :return: ``True`` once they were erased.
    """
    return (
        db.scalar(select(RegisterPerson.erased_on).where(RegisterPerson.id == person_id))
        is not None
    )


def _require_issuable(
    db: Session, kind: LoanKind, group_id: uuid.UUID, object_id: uuid.UUID
) -> None:
    """Refuses to issue an object the module does not give out right now.

    :param db: Database session.
    :param kind: Kind of the object.
    :param group_id: The issuing group.
    :param object_id: Its id.
    :raises LoanError: With the reason of the module (``LoanKind.check``).
    """
    refused = kind.check(db, group_id, object_id) if kind.check is not None else None
    if refused:
        raise coded(LoanError(refused), "conflict")


def issue_loan(
    db: Session,
    ctx: GroupContext,
    kind: LoanKind,
    object_id: uuid.UUID,
    *,
    recipient: str,
    membership_id: uuid.UUID | None = None,
    register_person_id: uuid.UUID | None = None,
    contact: str | None = None,
    issued_on: date | None = None,
    due_on: date | None = None,
    condition: str | None = None,
    note: str | None = None,
    quantity: int = 1,
    override_reservation: bool = False,
) -> Loan:
    """Lends an object of the group, or some units of a stock (#483).

    :param db: Database session, the caller commits.
    :param ctx: Group context; the kind was checked with ``loan_kind_for``.
    :param kind: Kind of the object.
    :param object_id: Its id; the caller checked it with ``object_for``.
    :param recipient: Name of the recipient, a member or free text; ignored with a membership.
    :param membership_id: The member who gets it, chosen directly (#435, ``chosen_recipient``);
        ``None`` reads the member from the name.
    :param register_person_id: A person of the member records who gets it (#721), e.g. a child
        without login; without a member or id a typed name that exactly one person has is taken.
    :param contact: How to reach a recipient without account.
    :param issued_on: Day of issue, today by default and never later.
    :param due_on: Planned return, optional.
    :param condition: State at issue, key or German label of a condition (``tutti.conditions``).
    :param note: Free text, e.g. which parts are missing.
    :param quantity: Units to issue; more than 1 only for a stock, at most its free units.
    :param override_reservation: Issue even though a reservation of another module (#453, a
        project) covers the period; only for users who may override it (``reservations``).
    :return: The new loan.
    :raises LoanError: Without recipient, for a membership of another group, with wrong dates,
        an unknown condition, when the kind refuses the object (``LoanKind.check``), when it was
        deleted in the meantime (``LoanKind.lock``), when the recipient was (#1259) or for a
        quantity below 1, above 1 for a single object or above the free units of a stock.
    :raises AlreadyLentError: When the object is lent already, a stock when no unit is free.
    :raises ReservedError: When a reservation covers the period (``reservations.check_issue``),
        a ``LoanError`` as well.
    """
    # Imported here: reservations builds on the errors of this module
    from tutti.loans.reservations import check_issue, overridden_data

    register_id: uuid.UUID | None = None
    if register_person_id is not None:
        if not ctx.can(REGISTER_READ):
            raise LoanError(_(UNKNOWN_REGISTER_PERSON), "register_person_id")
        name, recipient_kind, register_id = register_recipient(db, ctx.group, register_person_id)
        member_id = None
    else:
        name, recipient_kind, member_id = chosen_recipient(db, ctx.group, recipient, membership_id)
        if recipient_kind == RecipientKind.TEXT and ctx.can(REGISTER_READ):
            register_id = register_match(db, ctx.group, name)
            if register_id is not None:
                recipient_kind = RecipientKind.REGISTER
    condition_out = _condition(condition)
    _require_issuable(db, kind, ctx.group.id, object_id)
    issued = issued_on or today()
    check_issue_days(issued, due_on)
    _check_dates(issued, due_on)
    _check_quantity(quantity)
    # Locks the row of a stock, so a second issue at once waits and then counts this loan too
    stock = stock_of(db, kind, object_id, lock=True)
    if kind.stocks is not None:
        # Asked again under the lock: the object may have been deleted or retired while this
        # request waited, and nothing else would stop a loan of something that is gone (#1073)
        _require_issuable(db, kind, ctx.group.id, object_id)
    if kind.lock is not None and not kind.lock(db, object_id):
        raise coded(LoanError(_(GONE)), "conflict")
    out = issued_quantities(db, kind.key, [object_id]).get(object_id, 0)
    free: int | None = None
    if stock is None:
        if quantity != 1:
            raise LoanError(_(NOT_A_STOCK).format(verb=kind.verb), "quantity")
        if out:
            raise AlreadyLentError(_(ALREADY_LENT).format(done=kind.done))
    else:
        free = stock.quantity - out
        if stock.quantity == 0:
            raise coded(LoanError(_(EMPTY_STOCK)), "conflict")
        if free <= 0:
            raise AlreadyLentError(_(ALL_OUT).format(done=kind.done))
        if quantity > free:
            raise LoanError(
                _("Es sind nur noch {free} {unit} frei.").format(
                    free=free, unit=shown_unit(stock.unit)
                ),
                "quantity",
            )
    # A reservation of a project (#453) keeps the object for its period; checked after the lock
    overridden = check_issue(
        db,
        ctx,
        kind,
        object_id,
        issued_on=issued,
        due_on=due_on,
        quantity=quantity,
        free=free,
        override=override_reservation,
    )
    loan = Loan(
        id=uuid.uuid4(),
        group_id=ctx.group.id,
        kind=kind.key,
        object_id=object_id,
        recipient_kind=recipient_kind,
        recipient_membership_id=member_id,
        recipient_register_person_id=register_id,
        recipient_name=name,
        recipient_contact=_clean(contact, N_("Der Kontakt"), "contact")
        if recipient_kind == RecipientKind.TEXT
        else None,
        issued_on=issued,
        issued_by_id=ctx.user.id,
        due_on=due_on,
        condition_out=condition_out,
        note=(note or "").strip() or None,
        quantity=quantity,
        stock=stock is not None,
    )
    # What names the recipient in the request, for a refusal
    chosen_by = {"register_person_id": register_person_id, "membership_id": membership_id}
    by_id = next((name for name, value in chosen_by.items() if value is not None), "recipient")
    # Write what is pending first, so only the new loan runs inside the savepoint; begin_nested
    # flushes on entry, an object added before it would fail outside the savepoint
    db.flush()
    try:
        with db.begin_nested():
            db.add(loan)
            db.flush()
            if register_id is not None and _erased(db, register_id):
                # Erased while this request waited for the group; the savepoint takes the loan back
                raise LoanError(_(UNKNOWN_REGISTER_PERSON), by_id)
    except IntegrityError as error:
        # Someone else lent it in the meantime, or the recipient is gone
        refused = _refused_loan(error, kind, by_id)
        if refused is None:
            raise
        raise refused from error
    data = {**_loan_data(loan), "issued_on": issued, "condition": loan.condition_out}
    if overridden:
        # The history shows that a reservation was set aside on purpose, and which
        data["overridden_reservations"] = overridden_data(overridden)
    _record_loan_event(db, ctx, loan, "loaned", data, loan.note)
    bump(db, ctx.group.account_id, ctx.group.id, f"{kind.module}.loans_out")
    return loan


def record_loan(
    db: Session,
    *,
    group_id: uuid.UUID,
    kind: str,
    object_id: uuid.UUID,
    recipient: str,
    membership_id: uuid.UUID | None,
    issued_on: date,
    due_on: date | None = None,
    returned_on: date | None = None,
    condition_in: Condition | None = None,
    note: str | None = None,
    user_id: uuid.UUID | None = None,
    contact: str | None = None,
    quantity: int = 1,
    stock: bool = False,
    register_person_id: uuid.UUID | None = None,
) -> Loan:
    """Writes a loan that happened already, with its own dates, for imports of old lists.

    Unlike ``issue_loan`` nothing is looked up or counted: the caller checked object, recipient
    and dates, and the daily figures are not raised for loans of the past. The history gets the
    same events as for a loan made in the app, ``loaned`` and, for a returned loan, ``returned``.

    :param db: Database session, the caller commits.
    :param group_id: Group that owns the object.
    :param kind: Kind of the object, ``<module>.<object>``.
    :param object_id: Its id.
    :param recipient: Name as it is stored.
    :param membership_id: Member the name belongs to, ``None`` for a free-text recipient.
    :param issued_on: Day of issue.
    :param due_on: Planned return.
    :param returned_on: Day of return, ``None`` for a loan that is still open.
    :param condition_in: State at return, already read from the list (``map_condition``).
    :param note: Free text.
    :param user_id: The user who records it, stored as the one who issued and took back.
    :param contact: How to reach a free-text recipient.
    :param quantity: Units that went out (#483), 1 for a single object.
    :param stock: Whether the object is a stock; the caller checked the quantity against it.
    :param register_person_id: Person of the member records who has it (#721), the caller checked
        the club; wins over ``membership_id``.
    :return: The new loan; a second open loan of a single object fails at the unique index.
    """
    loan = Loan(
        id=uuid.uuid4(),
        group_id=group_id,
        kind=kind,
        object_id=object_id,
        recipient_kind=(
            RecipientKind.REGISTER
            if register_person_id
            else RecipientKind.MEMBER
            if membership_id
            else RecipientKind.TEXT
        ),
        recipient_membership_id=None if register_person_id else membership_id,
        recipient_register_person_id=register_person_id,
        recipient_name=recipient,
        recipient_contact=contact,
        issued_on=issued_on,
        issued_by_id=user_id,
        due_on=due_on,
        returned_on=returned_on,
        returned_by_id=user_id if returned_on else None,
        condition_in=condition_in,
        note=note,
        quantity=quantity,
        stock=stock,
    )
    db.add(loan)
    record_event(
        db,
        group_id=group_id,
        kind=kind,
        object_id=object_id,
        event="loaned",
        data={**_loan_data(loan), "issued_on": issued_on, "condition": None},
        note=note,
    )
    if returned_on is not None:
        record_event(
            db,
            group_id=group_id,
            kind=kind,
            object_id=object_id,
            event="returned",
            data={**_loan_data(loan), "returned_on": returned_on, "condition": condition_in},
        )
    return loan


def extend_loan(
    db: Session,
    ctx: GroupContext,
    loan: Loan,
    *,
    due_on: date | None,
    note: str | None = None,
    override_reservation: bool = False,
) -> Loan:
    """Changes the planned return of an open loan.

    A later return is checked like an issue (#453): it may not reach into a reservation of a
    project without the override, which only who may issue despite it can use. An earlier return
    or the same one needs no check.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the request.
    :param loan: An open loan of the group.
    :param due_on: New planned return, ``None`` for open-ended.
    :param note: Why, optional.
    :param override_reservation: Extend into a reservation anyway, like issuing despite it.
    :return: The loan.
    :raises LoanError: When it is returned already, the date lies before the issue or its year
        is out of range;
        ``ReservedError`` when the new period reaches into a reservation not overridden.
    """
    if loan.returned_on is not None:
        raise coded(LoanError(_(CLOSED)), "already_done")
    check_issue_days(None, due_on, loan)
    _check_dates(loan.issued_on, due_on)
    before = loan.due_on
    overridden = _check_extension(db, ctx, loan, due_on, override_reservation)
    loan.due_on = due_on
    data = {**_loan_data(loan), "due_on": [before, due_on]}
    if overridden:
        # Imported here: reservations builds on LoanError of this file
        from tutti.loans.reservations import overridden_data

        data["overridden_reservations"] = overridden_data(overridden)
    _record_loan_event(db, ctx, loan, "extended", data, (note or "").strip() or None)
    return loan


def _check_extension(
    db: Session, ctx: GroupContext, loan: Loan, due_on: date | None, override: bool
) -> list:
    """Checks a new planned return against reservations of projects (#453).

    Only the days added count: a reservation within the old period was settled when the loan was
    issued, and one that is over no longer needs the object (#1077).

    :param db: Database session.
    :param ctx: Group context of the request.
    :param loan: The open loan, still with its old return.
    :param due_on: New planned return, ``None`` for open-ended.
    :param override: Extend anyway.
    :return: The reservations overridden, empty when none was in the way or nothing got later.
    :raises ReservedError: When the longer period meets a reservation not overridden.
    """
    # Imported here: reservations builds on LoanError of this file
    from tutti.loans.reservations import check_issue
    from tutti.modules import MODULES

    later = loan.due_on is not None and (due_on is None or due_on > loan.due_on)
    if not later:
        return []
    kind = next(
        (each for module in MODULES for each in module.loan_kinds if each.key == loan.kind), None
    )
    if kind is None:
        return []
    from_day = max(loan.due_on + timedelta(days=1), today())
    if due_on is not None and due_on < from_day:
        return []
    free: int | None = None
    if loan.stock:
        stock = stock_of(db, kind, loan.object_id, lock=True)
        if stock is not None:
            out = issued_quantities(db, kind.key, [loan.object_id]).get(loan.object_id, 0)
            # The units of this loan stay out, they count as free for its own extension
            free = stock.quantity - out + loan.quantity
    return check_issue(
        db,
        ctx,
        kind,
        loan.object_id,
        issued_on=from_day,
        due_on=due_on,
        quantity=loan.quantity,
        free=free,
        override=override,
    )


def _part_to_close(loan: Loan, quantity: int | None) -> tuple[Loan, int]:
    """Picks the loan that a return or write-off of some units closes (#483).

    For all units it is the loan itself. For fewer the loan is split: a new loan with the same
    recipient, issue data, note and confirmation takes the units and is closed by the caller,
    the open loan keeps the rest. So the receipt and the list of returned loans find what came
    back, and the open loan still reads like the handover it came from.

    :param loan: An open loan.
    :param quantity: Units that close, ``None`` for all.
    :return: The loan to close and the units still open afterwards.
    :raises LoanError: For a quantity below 1 or above the units of the loan.
    """
    if quantity is None or quantity == loan.quantity:
        return loan, 0
    _check_quantity(quantity)
    if quantity > loan.quantity:
        raise LoanError(
            _("Es sind nur {count} Einheiten ausgegeben.").format(count=loan.quantity), "quantity"
        )
    part = Loan(
        id=uuid.uuid4(),
        group_id=loan.group_id,
        kind=loan.kind,
        object_id=loan.object_id,
        recipient_kind=loan.recipient_kind,
        recipient_membership_id=loan.recipient_membership_id,
        recipient_register_person_id=loan.recipient_register_person_id,
        recipient_name=loan.recipient_name,
        recipient_contact=loan.recipient_contact,
        issued_on=loan.issued_on,
        issued_by_id=loan.issued_by_id,
        due_on=loan.due_on,
        condition_out=loan.condition_out,
        note=loan.note,
        confirmed_at=loan.confirmed_at,
        confirmed_terms=loan.confirmed_terms,
        quantity=quantity,
        stock=loan.stock,
    )
    loan.quantity -= quantity
    return part, loan.quantity


def lock_returning(
    db: Session,
    ctx: GroupContext,
    kind: LoanKind,
    loans: Collection[Loan],
    *,
    with_companions: bool = False,
) -> None:
    """Locks the loans of a return in one go and by id, before it locks a group (#1259).

    Taking one back locks the group of its object, so the next loan would come too late
    (``tutti.change_seq``). Read the loans again afterwards, one may be back by then.

    :param db: Database session that has locked none of them yet.
    :param ctx: Group context of the lending group.
    :param kind: Kind of the loans.
    :param loans: The loans, read without a lock.
    :param with_companions: Also the open loans of what went out with them, whoever has it:
        ``return_companions`` picks those of the same recipient.
    """
    ids = {loan.id for loan in loans}
    companions: set[uuid.UUID] = set()
    if with_companions:
        for loan in loans:
            companions |= set(companions_of(db, ctx, kind, loan.object_id))
    lent = select(Loan.id).where(
        Loan.group_id == ctx.group.id,
        Loan.kind == kind.key,
        Loan.object_id.in_(companions),
        Loan.returned_on.is_(None),
    )
    lock_groups_needed(db, set, lambda: ids | set(db.scalars(lent)) if companions else ids)


def _close(loan: Loan, ctx: GroupContext, back: date, note: str) -> None:
    """Writes the end of a loan onto it.

    :param loan: The loan to close.
    :param ctx: Group context of the request.
    :param back: Day of return.
    :param note: Free text, appended to the note of the loan.
    """
    loan.returned_on = back
    loan.returned_by_id = ctx.user.id
    if note:
        loan.note = f"{loan.note}\n{note}" if loan.note else note


def return_loan(
    db: Session,
    ctx: GroupContext,
    loan: Loan,
    *,
    returned_on: date | None = None,
    condition: str | None = None,
    note: str | None = None,
    quantity: int | None = None,
) -> Loan:
    """Takes an object back, or some units of a stock (#483).

    :param db: Database session, the caller commits.
    :param ctx: Group context of the request.
    :param loan: An open loan of the group.
    :param returned_on: Day of return, today by default and never later.
    :param condition: State at return, key or German label of a condition (``tutti.conditions``).
    :param note: Free text, appended to the note of the loan.
    :param quantity: Units that come back, ``None`` for all; fewer split the loan, the rest
        stays open (``_part_to_close``).
    :return: The returned loan: the loan itself, after a partial return the new closed part.
    :raises LoanError: When it is returned already, the day lies before the issue or in the
        future, the quantity does not fit or the condition is unknown.
    """
    if loan.returned_on is not None:
        raise coded(LoanError(_(CLOSED)), "already_done")
    back = returned_on or today()
    check_return_day(back)
    # An issue day in the future was possible once; such a loan still comes back today
    if back < min(loan.issued_on, today()):
        raise LoanError(_("Die Rückgabe kann nicht vor der Ausgabe liegen."), "returned_on")
    condition_in = _condition(condition)
    closed, remaining = _part_to_close(loan, quantity)
    text = (note or "").strip()
    _close(closed, ctx, back, text)
    closed.condition_in = condition_in
    if closed is not loan:
        db.add(closed)
    data = {**_loan_data(closed), "returned_on": back, "condition": condition_in}
    if remaining:
        data["remaining"] = remaining
    _record_loan_event(db, ctx, closed, "returned", data, text or None)
    module = loan.kind.split(".", 1)[0]
    bump(db, ctx.group.account_id, ctx.group.id, f"{module}.loans_returned")
    return closed


def write_off_loan(
    db: Session,
    ctx: GroupContext,
    kind: LoanKind,
    loan: Loan,
    *,
    quantity: int | None = None,
    note: str | None = None,
) -> Loan:
    """Writes lost units of a stock off: closes them on the loan and lowers the stock (#483).

    The module lowers the quantity of the object (``LoanKind.write_off``), its history shows
    that change; the loan gets the event ``written_off`` with the number. Units that are still
    out stay on the open loan.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the request.
    :param kind: Kind of the loan.
    :param loan: An open loan of a stock, of the group.
    :param quantity: Lost units, ``None`` for all units of the loan.
    :param note: Why or what happened, appended to the note of the loan.
    :return: The closed loan: the loan itself, for some units the new closed part.
    :raises LoanError: When the loan is closed, not of a stock, the user may not write it off
        (``may_write_off``), the quantity does not fit or the module refuses to lower the stock.
    """
    if loan.returned_on is not None:
        raise coded(LoanError(_(CLOSED)), "already_done")
    if not loan.stock or kind.write_off is None or loan.kind != kind.key:
        raise LoanError(_("Nur Bestände lassen sich als verloren ausbuchen."))
    if not may_write_off(db, ctx, kind, loan):
        raise WriteOffDeniedError(_(WRITE_OFF_DENIED))
    lost = loan.quantity if quantity is None else quantity
    _check_quantity(lost)
    if lost > loan.quantity:
        raise LoanError(
            _("Es sind nur {count} Einheiten ausgegeben.").format(count=loan.quantity), "quantity"
        )
    try:
        # First, so a refusal leaves the loan as it was
        kind.write_off(db, loan.object_id, lost)
    except ValueError as error:
        # An object that was deleted meanwhile is not about the units sent
        gone = kind.owner_of is not None and kind.owner_of(db, loan.object_id) is None
        refused = LoanError(str(error), None if gone else "quantity")
        raise passed_on(refused, error) from error
    closed, remaining = _part_to_close(loan, lost)
    text = (note or "").strip()
    day = today()
    _close(closed, ctx, day if day >= loan.issued_on else loan.issued_on, text)
    closed.written_off = True
    if closed is not loan:
        db.add(closed)
    data = {**_loan_data(closed), "returned_on": closed.returned_on}
    if remaining:
        data["remaining"] = remaining
    _record_loan_event(db, ctx, closed, "written_off", data, text or None)
    return closed


def may_write_off(db: Session, ctx: GroupContext, kind: LoanKind, loan: Loan) -> bool:
    """Tells whether the user may write lost units of a loan off (#483).

    Writing off lowers the stock itself, so the module may ask for more than the right to lend
    (``LoanKind.may_write_off``); the caller checked the right to lend already.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param kind: Kind of the loan.
    :param loan: An open loan of a stock.
    :return: ``True`` when the kind writes off and the module allows it for this object.
    """
    if not loan.stock or kind.write_off is None:
        return False
    return kind.may_write_off is None or kind.may_write_off(db, ctx, loan.object_id)


def may_confirm(ctx: GroupContext, loan: Loan) -> bool:
    """Tells whether the user asking may confirm the receipt of a loan (#421).

    :param ctx: Group context of the request.
    :param loan: The loan.
    :return: ``True`` for an open loan of this group to the user's own membership; never for an
        app admin without membership, free-text recipients or returned loans.
    """
    return (
        ctx.is_member
        and loan.group_id == ctx.group.id
        and loan.returned_on is None
        and loan.recipient_kind == RecipientKind.MEMBER
        and loan.recipient_membership_id == ctx.membership.id
    )


def _confirmed_data(loan: Loan, terms: tuple[str, str] | None) -> dict[str, object]:
    """Collects what the history keeps about a confirmation.

    :param loan: The confirmed loan.
    :param terms: Label and text of the confirmed terms, ``None`` without terms.
    :return: Recipient as for every loan event and the key of the scope of the terms (#581, the
        page names it in the language of the reader), empty without terms; the text itself stays
        on the loan.
    """
    return {**_loan_data(loan), "terms": terms_scope_key(terms[0]) if terms else None}


def _store_confirmation(
    loan: Loan, terms: tuple[str, str] | None, confirmed_at: datetime | None
) -> None:
    """Writes time and terms text of a confirmation onto the loan.

    :param loan: The loan.
    :param terms: Label and text of the terms that applied, ``None`` without terms.
    :param confirmed_at: When, now by default.
    """
    loan.confirmed_at = confirmed_at or utc_now()
    loan.confirmed_terms = terms[1] if terms else None


def confirm_loan(
    db: Session,
    ctx: GroupContext,
    kind: LoanKind,
    loan: Loan,
    *,
    digest: str,
    terms: tuple[str, str] | None | EllipsisType = ...,
) -> bool:
    """Confirms receipt and loan terms of an open loan as its recipient member (#421).

    The terms are those of the lending group for the scope of the object, read in this request;
    their text is copied onto the loan. ``digest`` is the ``terms_digest`` of the text the member
    was shown, so terms changed in between are not confirmed unread. A loan confirmed already
    stays as it is, with its first time and text.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the recipient member.
    :param kind: Kind of the loan.
    :param loan: The loan, loaded for the member (it is locked and read again here).
    :param digest: ``terms_digest`` of the terms text shown to the member.
    :param terms: Current label and text of the terms for the object, ``None`` without terms,
        when the caller read them in this request already (one query for many loans instead of
        one each); left out, they are read here.
    :return: ``True`` when it was confirmed now, ``False`` when it was confirmed before.
    :raises LookupError: When it is no open loan of this group to the member asking, so the
        caller answers like for an unknown object.
    :raises LoanError: For a kind that members do not confirm.
    :raises TermsChangedError: When the terms differ from those shown.
    """
    if not kind.confirmable or loan.kind != kind.key:
        raise LoanError(_("Diese Ausleihe wird nicht in der App bestätigt."))
    # Locked and read again, so two clicks at once write one confirmation and one event
    locked = db.scalar(
        select(Loan)
        .where(Loan.id == loan.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None or not may_confirm(ctx, locked):
        raise LookupError(loan.id)
    if locked.confirmed_at is not None:
        return False
    current = object_terms(db, ctx.group, kind, locked.object_id) if terms is ... else terms
    # Compared only now, under the lock, so a loan confirmed meanwhile never reports changed terms
    if digest != terms_digest(current[1] if current else None):
        raise TermsChangedError(_(TERMS_CHANGED))
    _store_confirmation(locked, current, None)
    # The member's name stays with their own group, the owner of a shared item sees no actor
    _record_loan_event(
        db, ctx, locked, "confirmed", _confirmed_data(locked, current), None, hide_actor=True
    )
    return True


def record_confirmation(
    db: Session,
    loan: Loan,
    terms: tuple[str, str] | None,
    *,
    confirmed_at: datetime | None = None,
) -> None:
    """Writes a confirmation without checks, for the seeds of demo and load test.

    The event goes into the history of the loan's group, like ``record_loan`` does.

    :param db: Database session, the caller commits.
    :param loan: An open loan to a member.
    :param terms: Label and text of the confirmed terms, ``None`` without terms.
    :param confirmed_at: When, now by default.
    """
    _store_confirmation(loan, terms, confirmed_at)
    record_event(
        db,
        group_id=loan.group_id,
        kind=loan.kind,
        object_id=loan.object_id,
        event="confirmed",
        data=_confirmed_data(loan, terms),
    )


def companions_of(
    db: Session, ctx: GroupContext, kind: LoanKind, object_id: uuid.UUID
) -> Mapping[uuid.UUID, LoanObject]:
    """Lists the objects that go out with an object (the parts of a set, #211).

    :param db: Database session.
    :param ctx: Group context of the lending group.
    :param kind: Kind of the object.
    :param object_id: Its id.
    :return: How each companion is shown, by id; empty for kinds without companions.
    """
    if kind.companions is None:
        return {}
    return kind.companions(db, ctx.group.id, object_id)


def issue_companions(
    db: Session,
    ctx: GroupContext,
    kind: LoanKind,
    loan: Loan,
    *,
    override_reservation: bool = False,
) -> tuple[list[Loan], list[str]]:
    """Lends the companions of an object to the recipient of its new loan, as far as possible.

    Each companion gets its own loan with the recipient and dates of the main loan, so it can
    come back on its own. One that cannot go out (lent already, retired, no grant to issue it)
    is skipped and named, the others still go.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the lending group.
    :param kind: Kind of the object.
    :param loan: The new loan of the main object.
    :param override_reservation: Set reservations of the companions aside as well (#453), the
        same confirmation as for the main object.
    :return: The new loans of the companions and a German line for each one skipped.
    """
    loans: list[Loan] = []
    skipped: list[str] = []
    for object_id, target in companions_of(db, ctx, kind, loan.object_id).items():
        try:
            loans.append(
                issue_loan(
                    db,
                    ctx,
                    kind,
                    object_id,
                    recipient=loan.recipient_name,
                    # Two members may share a name, the name alone does not find the chosen one
                    membership_id=loan.recipient_membership_id,
                    register_person_id=loan.recipient_register_person_id,
                    contact=loan.recipient_contact,
                    issued_on=loan.issued_on,
                    due_on=loan.due_on,
                    override_reservation=override_reservation,
                )
            )
        except LoanError as error:
            skipped.append(f"{target.label}: {error}")
    return loans, skipped


def companion_loans(
    db: Session, ctx: GroupContext, kind: LoanKind, loan: Loan, *, lock: bool = False
) -> list[tuple[Loan, LoanObject]]:
    """Finds the open loans of the companions that went to the same recipient as a loan.

    :param db: Database session.
    :param ctx: Group context of the lending group; loans of other groups are never found.
    :param kind: Kind of the object.
    :param loan: The loan of the main object.
    :param lock: Whether to lock the loans, before taking them back.
    :return: Loan and how its object is shown, in the order of the companions.
    """
    companions = companions_of(db, ctx, kind, loan.object_id)
    if not companions:
        return []
    query = select(Loan).where(
        Loan.group_id == ctx.group.id,
        Loan.kind == kind.key,
        Loan.object_id.in_(list(companions)),
        Loan.returned_on.is_(None),
        Loan.recipient_kind == loan.recipient_kind,
        Loan.recipient_name == loan.recipient_name,
    )
    if loan.recipient_membership_id is not None:
        query = query.where(Loan.recipient_membership_id == loan.recipient_membership_id)
    if loan.recipient_register_person_id is not None:
        query = query.where(Loan.recipient_register_person_id == loan.recipient_register_person_id)
    if lock:
        query = query.with_for_update()
    by_object = {found.object_id: found for found in db.scalars(query)}
    return [
        (by_object[object_id], target)
        for object_id, target in companions.items()
        if object_id in by_object
    ]


def return_companions(db: Session, ctx: GroupContext, kind: LoanKind, loan: Loan) -> list[Loan]:
    """Takes back the companions that went to the recipient of a loan just returned.

    :param db: Database session with their loans locked (``lock_returning``), the caller commits.
    :param ctx: Group context of the lending group.
    :param kind: Kind of the object.
    :param loan: The returned loan of the main object; its day of return applies to all.
    :return: The loans taken back.
    """
    returned: list[Loan] = []
    for companion, _target in companion_loans(db, ctx, kind, loan, lock=True):
        # A companion that went out after the return day cannot come back on it; it stays out
        if min(companion.issued_on, today()) <= (loan.returned_on or today()):
            returned.append(return_loan(db, ctx, companion, returned_on=loan.returned_on))
    return returned


def _group_loans_query(
    group: Group,
    kinds: Iterable[LoanKind],
    *,
    module: str | None,
    recipient: str | None,
    overdue: bool,
    returned: bool,
    person: ColumnElement[bool] | None = None,
) -> Select[tuple[Loan]]:
    """Builds the query for the list of the group.

    :param group: The group.
    :param kinds: Kinds the user may see.
    :param module: Only kinds of this module.
    :param recipient: Only recipients whose name contains this text.
    :param overdue: Only overdue loans.
    :param returned: Returned loans instead of open ones.
    :param person: Only the loans of one person (#433, ``people.Recipient.where``).
    :return: The query, open loans by return date, returned ones newest first.
    """
    keys = [kind.key for kind in kinds if module is None or kind.module == module]
    query = select(Loan).where(Loan.group_id == group.id, Loan.kind.in_(keys))
    if returned:
        query = query.where(Loan.returned_on.is_not(None)).order_by(
            Loan.returned_on.desc(), Loan.created_at.desc(), Loan.id.desc()
        )
    else:
        query = query.where(Loan.returned_on.is_(None)).order_by(
            Loan.due_on.asc().nulls_last(), Loan.issued_on, Loan.created_at, Loan.id
        )
    if recipient:
        query = query.where(Loan.recipient_name.icontains(recipient, autoescape=True))
    if overdue:
        query = query.where(Loan.due_on < today())
    if person is not None:
        query = query.where(person)
    return query


def group_loans(
    db: Session,
    ctx: GroupContext,
    *,
    module: str | None = None,
    recipient: str | None = None,
    overdue: bool = False,
    returned: bool = False,
    person: ColumnElement[bool] | None = None,
    limit: int = PAGE_SIZE,
    offset: int = 0,
) -> tuple[list[LoanRow], int]:
    """Lists loans of the group over all modules the user may lend from.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param module: Only this module.
    :param recipient: Only recipients whose name contains this text.
    :param overdue: Only overdue loans.
    :param returned: Returned loans instead of open ones.
    :param person: Only the loans of one person, the condition of ``people.Recipient.where``.
    :param limit: Rows per page.
    :param offset: Rows to skip.
    :return: Rows of the page and the number of all matching loans.
    """
    kinds = {kind.key: kind for kind in loan_kinds(ctx)}
    query = _group_loans_query(
        ctx.group,
        kinds.values(),
        module=module,
        recipient=recipient,
        overdue=overdue,
        returned=returned,
        person=person,
    )
    total = db.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0
    loans = db.scalars(query.limit(limit).offset(offset)).all()
    targets: dict[str, Mapping[uuid.UUID, LoanObject]] = {}
    for key, kind in kinds.items():
        ids = [loan.object_id for loan in loans if loan.kind == key]
        if ids:
            targets[key] = kind.describe(db, ctx.group.id, ids)
    rows = [
        LoanRow(
            loan=loan,
            kind=kinds[loan.kind],
            target=targets.get(loan.kind, {}).get(loan.object_id),
            overdue=is_overdue(loan),
            member_left=member_left(loan),
        )
        for loan in loans
    ]
    return rows, total


@dataclass(frozen=True)
class MemberLoan:
    """One open loan of a group to one of its members (#424).

    :param loan: The loan.
    :param kind: Its kind.
    :param target: How the object is shown, ``None`` when ``describe`` no longer finds it (the
        services remove loans with their object, so this only guards against stray rows).
    """

    loan: Loan
    kind: LoanKind
    target: LoanObject | None

    @property
    def label(self) -> str:
        """Names the object, also when it can no longer be looked up.

        :return: Its label, otherwise the name of the kind.
        """
        return self.target.label if self.target is not None else self.kind.label

    @property
    def overdue(self) -> bool:
        """Tells whether the planned return day has passed.

        :return: ``True`` when a return day is set and lies before today.
        """
        return is_overdue(self.loan)


@dataclass(frozen=True)
class OpenLoansOfKind:
    """The open loans of one kind to a member, as far as the viewer may see them.

    :param kind: The kind.
    :param count: Number of open loans of this kind.
    :param loans: The loans with their objects; empty when the viewer may only see the number.
    """

    kind: LoanKind
    count: int
    loans: tuple[MemberLoan, ...]

    @property
    def counted(self) -> str:
        """Writes the number in the language of the request.

        :return: For example ``2 Notensätze``.
        """
        return self.kind.counted(self.count)


@dataclass(frozen=True)
class OpenLoansSummary:
    """What a member still has of the group, grouped by kind (#424).

    :param kinds: One entry per kind with open loans, in registry order.
    """

    kinds: tuple[OpenLoansOfKind, ...]

    @property
    def total(self) -> int:
        """Counts all open loans.

        :return: The number over every kind.
        """
        return sum(entry.count for entry in self.kinds)

    @property
    def phrase(self) -> str:
        """Writes the numbers of every kind as one German phrase.

        :return: For example ``2 Notensätze und 1 Gegenstand``, empty without open loans.
        """
        parts = [entry.counted for entry in self.kinds]
        if len(parts) < 2:
            return "".join(parts)
        return _("{rest} und {last}").format(rest=", ".join(parts[:-1]), last=parts[-1])


def member_loan_kinds(group: Group) -> dict[str, LoanKind]:
    """Lists the kinds of the modules the group has on, whatever the viewer may do.

    :param group: The group.
    :return: Kinds by key, in registry order.
    """
    from tutti.modules import enabled_modules

    return {kind.key: kind for module in enabled_modules(group) for kind in module.loan_kinds}


def open_loans_of_member(db: Session, group: Group, membership: Membership) -> list[MemberLoan]:
    """Lists what the group lent or issued to a member and has not taken back (#424).

    Only loans of this group to this membership count, and only kinds of modules the group has
    on; loans of other groups never appear, even to the same user. The caller decides what the
    viewer may see of them (``summarise_open_loans``).

    :param db: Database session.
    :param group: The lending group.
    :param membership: The member, a membership of ``group``.
    :return: Open loans, the next return first, open-ended ones last.
    """
    kinds = member_loan_kinds(group)
    if not kinds:
        return []
    loans = db.scalars(
        select(Loan)
        .where(
            Loan.group_id == group.id,
            Loan.recipient_membership_id == membership.id,
            Loan.returned_on.is_(None),
            Loan.kind.in_(list(kinds)),
        )
        .order_by(Loan.due_on.asc().nulls_last(), Loan.issued_on, Loan.id)
    ).all()
    targets: dict[str, Mapping[uuid.UUID, LoanObject]] = {}
    for key, kind in kinds.items():
        ids = [loan.object_id for loan in loans if loan.kind == key]
        if ids:
            targets[key] = kind.describe(db, group.id, ids)
    return [
        MemberLoan(
            loan=loan, kind=kinds[loan.kind], target=targets.get(loan.kind, {}).get(loan.object_id)
        )
        for loan in loans
    ]


def summarise_open_loans(
    loans: Iterable[MemberLoan], may_see: Callable[[LoanKind], bool]
) -> OpenLoansSummary:
    """Groups open loans by kind and hides the objects of kinds the viewer may not see.

    :param loans: Open loans from ``open_loans_of_member``.
    :param may_see: Tells whether the viewer may see the objects of a kind; for the others only
        the number is kept.
    :return: The summary, kinds in registry order, loans in the order given.
    """
    from tutti.modules import MODULES

    order = {kind.key: index for index, kind in enumerate(k for m in MODULES for k in m.loan_kinds)}
    grouped: dict[str, list[MemberLoan]] = {}
    for entry in loans:
        grouped.setdefault(entry.kind.key, []).append(entry)
    return OpenLoansSummary(
        kinds=tuple(
            OpenLoansOfKind(
                kind=entries[0].kind,
                count=len(entries),
                loans=tuple(entries) if may_see(entries[0].kind) else (),
            )
            for key, entries in sorted(grouped.items(), key=lambda pair: order.get(pair[0], 0))
        )
    )


def own_open_loans(db: Session, ctx: GroupContext) -> OpenLoansSummary:
    """Lists what the member asking still has of the group, before they leave (#424).

    The names of their own objects of a kind need its ``LoanKind.own_permission`` (scores
    ``noten.lesen``, inventory ``inventar.eigene``, so the group decides as for "Meine
    Ausrüstung"); without it the member sees only the number. Leaving stays possible either way.

    :param db: Database session of the request.
    :param ctx: Group context of a member.
    :return: Open loans by kind, empty for an app admin without membership.
    """
    if not ctx.is_member:
        return OpenLoansSummary(kinds=())
    return summarise_open_loans(
        open_loans_of_member(db, ctx.group, ctx.membership),
        lambda kind: kind.own_permission is None or ctx.can(kind.own_permission),
    )


def removal_summary(db: Session, ctx: GroupContext, member: Membership) -> OpenLoansSummary:
    """Collects what a member still has of the group, as far as the admin may see it (#424).

    Removing needs only ``gruppe.verwalten``; the objects of a kind are named only to those who
    may see who has them (``LoanKind.permission``), the others learn only the number.

    :param db: Database session of the request.
    :param ctx: Group context of the admin who removes the member.
    :param member: Membership to remove.
    :return: Open loans by kind.
    """
    return summarise_open_loans(
        open_loans_of_member(db, ctx.group, member), lambda kind: ctx.can(kind.permission)
    )


def open_loan_counts(db: Session, group: Group) -> dict[uuid.UUID, int]:
    """Counts the open loans of the group per member, for the member list (#424).

    :param db: Database session.
    :param group: The lending group.
    :return: Number of open loans by membership id; members without one are missing.
    """
    kinds = member_loan_kinds(group)
    if not kinds:
        return {}
    rows = db.execute(
        select(Loan.recipient_membership_id, func.count())
        .where(
            Loan.group_id == group.id,
            Loan.recipient_membership_id.is_not(None),
            Loan.returned_on.is_(None),
            Loan.kind.in_(list(kinds)),
        )
        .group_by(Loan.recipient_membership_id)
    )
    return {membership_id: count for membership_id, count in rows}


def recipient_suggestions(
    db: Session, group: Group, text: str, limit: int, with_register: bool = False
) -> list[Suggestion]:
    """Suggests recipients: members of the group and earlier free-text recipients.

    :param db: Database session.
    :param group: The group.
    :param text: Text typed so far.
    :param limit: Most suggestions.
    :param with_register: Whether to offer people of the member records (#721); the caller
        passes ``True`` only for somebody who may read them.
    :return: Members first, then people of the member records (#721), then earlier recipients,
        each by name; anonymised names are left out.
    """
    pattern = text.strip()
    members = (
        select(User.display_name.label("value"), func.count().label("count"))
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.group_id == group.id)
    )
    earlier = select(Loan.recipient_name.label("value"), func.count().label("count")).where(
        Loan.group_id == group.id,
        Loan.recipient_kind == RecipientKind.TEXT,
        Loan.recipient_name.not_in(ANONYMOUS_NAMES),
    )
    if pattern:
        members = members.where(User.display_name.icontains(pattern, autoescape=True))
        earlier = earlier.where(Loan.recipient_name.icontains(pattern, autoescape=True))
    queries = [members.group_by(User.display_name)]
    if REGISTER_MODULE in group.enabled_modules and with_register:
        # People of the member records, also those without a login (#721)
        name = func.trim(func.concat(RegisterPerson.first_name, " ", RegisterPerson.last_name))
        register = select(name.label("value"), func.count().label("count")).where(
            RegisterPerson.account_id == group.account_id, RegisterPerson.erased_on.is_(None)
        )
        if pattern:
            register = register.where(name.icontains(pattern, autoescape=True))
        queries.append(register.group_by(name))
    queries.append(earlier.group_by(Loan.recipient_name))
    found: dict[str, int] = {}
    for query in queries:
        for value, count in db.execute(query.order_by(func.lower(query.selected_columns[0]))):
            if value not in found and len(found) < limit:
                found[value] = count
    return [Suggestion(value, count) for value, count in found.items()]


def _people_of_members(
    connection: Connection, kind: str, object_id: uuid.UUID
) -> dict[uuid.UUID, uuid.UUID]:
    """Finds the people of the card index behind the loans of an object to members.

    :param connection: Connection of the transaction.
    :param kind: Kind of the object.
    :param object_id: Its id.
    :return: The person by the id of the loan; loans to somebody the card index does not know as
        the owner of the login are left out.
    """
    of_login = (
        select(RegisterPerson.id)
        .join(Membership, Membership.user_id == RegisterPerson.user_id)
        .join(Group, Group.id == Membership.group_id)
        .where(
            Membership.id == Loan.recipient_membership_id,
            RegisterPerson.account_id == Group.account_id,
        )
        .correlate(Loan)
        .scalar_subquery()
    )
    person = func.coalesce(Loan.recipient_register_person_id, of_login)
    rows = connection.execute(
        select(Loan.id, person).where(
            Loan.kind == kind,
            Loan.object_id == object_id,
            Loan.recipient_kind == RecipientKind.MEMBER,
            person.is_not(None),
        )
    )
    return {loan_id: person_id for loan_id, person_id in rows}


def forget_object(connection: Connection, kind: str, object_id: uuid.UUID) -> None:
    """Removes the loans of a deleted object and the names of its free-text recipients.

    The history keeps every loan as an event; only names and contacts of recipients without an
    account are replaced there (decision of 25.11.2026).

    :param connection: Connection of the transaction (also usable during a flush).
    :param kind: Kind of the object.
    :param object_id: Its id.
    """
    note_recipient(connection, kind, object_id, _people_of_members(connection, kind, object_id))
    anonymise_recipients(connection, kind, [object_id])
    connection.execute(
        delete(Loan.__table__).where(
            Loan.__table__.c.kind == kind, Loan.__table__.c.object_id == object_id
        )
    )


def anonymise_objects(connection: Connection, kind: str, object_ids: Collection[uuid.UUID]) -> None:
    """Removes names, contacts and notes of free-text recipients of retired objects.

    Loans and history alike; the condition stays, it describes the object.

    :param connection: Connection of the transaction.
    :param kind: Kind of the objects.
    :param object_ids: Their ids.
    """
    anonymise_recipients(connection, kind, object_ids)
    table = Loan.__table__
    connection.execute(
        update(table)
        .where(
            table.c.kind == kind,
            table.c.object_id.in_(list(object_ids)),
            table.c.recipient_kind.in_((RecipientKind.TEXT.value, RecipientKind.REGISTER.value)),
        )
        .values(
            recipient_name=ANONYMOUS,
            recipient_contact=None,
            recipient_register_person_id=None,
            note=None,
        )
    )


def _lazy_text(template: str, **values: object) -> LazyProxy:
    """Translates a template when it is shown and fills its fields then.

    :param template: German text with ``{name}`` fields, marked with ``N_`` by the caller.
    :param values: Field values; texts among them are translated as well (they may be German
        words a module passes in, such as ``"Notensätze"``).
    :return: Proxy that behaves like the finished text.
    """
    return LazyProxy(
        lambda: _(template).format(
            **{
                name: _(str(value)) if isinstance(value, str) else value
                for name, value in values.items()
            }
        ),
        enable_cache=False,
    )


def loan_figures(
    module: str, label: str, done: str = N_("ausgeliehen"), out: str = N_("Ausleihen")
) -> tuple[StatFigure, ...]:
    """Lists the loan figures a module announces for its kinds.

    :param module: Key of the module.
    :param label: German plural of what it lends (``Notensätze``).
    :param done: German participle for the open loans (``ausgegeben`` for the inventory).
    :param out: German name of a loan per day (``Ausgaben`` for the inventory).
    :return: Open and overdue loans (snapshot), loans and returns per day (counting).
    """
    return (
        StatFigure(
            f"{module}.loans_open", _lazy_text(N_("{label} {done}"), label=label, done=done)
        ),
        StatFigure(f"{module}.loans_overdue", _lazy_text(N_("{label} überfällig"), label=label)),
        StatFigure(f"{module}.loans_out", _l(str(out)), additive=True),
        StatFigure(f"{module}.loans_returned", _l("Rückgaben"), additive=True),
    )


def loan_snapshot(db: Session, group: Group, module: str, kinds: Iterable[str]) -> dict[str, int]:
    """Counts the open and overdue loans of a module for the nightly snapshot.

    :param db: Database session.
    :param group: The group.
    :param module: Key of the module.
    :param kinds: Its loan kinds.
    :return: Values of ``<module>.loans_open`` and ``<module>.loans_overdue``.
    """
    base = select(func.count()).where(
        Loan.group_id == group.id, Loan.kind.in_(list(kinds)), Loan.returned_on.is_(None)
    )
    return {
        f"{module}.loans_open": db.scalar(base) or 0,
        f"{module}.loans_overdue": db.scalar(base.where(Loan.due_on < today())) or 0,
    }


def open_due_days(db: Session, group: Group, kinds: Iterable[str]) -> list[date | None]:
    """Lists the due days of the open loans of a module, for its chart of what falls due (#373).

    :param db: Database session.
    :param group: The lending group.
    :param kinds: The loan kinds of the module.
    :return: One entry per open loan, ``None`` for a loan without due day.
    """
    return list(
        db.scalars(
            select(Loan.due_on).where(
                Loan.group_id == group.id,
                Loan.kind.in_(list(kinds)),
                Loan.returned_on.is_(None),
            )
        )
    )


def undated_note(days: Iterable[date | None], one: str, many: str) -> str:
    """Notes how many open entries have no due day and so are missing in a due chart.

    :param days: The due days of the chart.
    :param one: German singular of the entries (``Ausleihe``).
    :param many: German plural (``Ausleihen``).
    :return: The note, empty when every entry has a day.
    """
    missing = sum(1 for day in days if day is None)
    if not missing:
        return ""
    return _("{count} {what} ohne Rückgabedatum nicht gezählt.").format(
        count=missing, what=_(one if missing == 1 else many)
    )
