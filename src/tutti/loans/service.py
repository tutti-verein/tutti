# SPDX-License-Identifier: AGPL-3.0-or-later
"""Lending objects of any module: issue, extend, take back, list.

Every step writes an event into the history of the object (``tutti.history``) in the same
transaction, in the group that owns the object (``history_group``): for most kinds the lending
group, for shared inventory the primary group of the item, then without the recipient. The loan
itself belongs to the lending group, its lists show it and only it takes the object back. An
object has at most one open loan, the database enforces it with a partial unique index. The
recipient is a member of the group when the typed name matches exactly one member, otherwise free
text; the name is kept as it was, so a loan still reads right after the member left. Names of
free-text recipients are removed once the object is deleted or retired (``forget_object``).
"""

import uuid
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import date

from fastapi import HTTPException, status
from sqlalchemy import Connection, Select, delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.history.service import ANONYMOUS, anonymise_recipients, record_event
from tutti.loans.kinds import LoanKind, LoanObject
from tutti.models import Group, Loan, Membership, RecipientKind, User
from tutti.stats.daily import bump
from tutti.stats.figures import StatFigure
from tutti.suggest.fields import Suggestion

# Loans per page in the list of the group
PAGE_SIZE = 50

# Longest name and contact of a recipient
MAX_NAME_LENGTH = 200

ALREADY_LENT = "Das ist schon {done}."


class LoanError(ValueError):
    """A loan step that is not possible, with a German message for the form or the API."""


class AlreadyLentError(LoanError):
    """The object has an open loan already (API 409)."""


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
    from tutti.modules import usable_modules

    for module in usable_modules(ctx):
        for loan_kind in module.loan_kinds:
            if loan_kind.key == kind and loan_kind.owner_of is not None:
                return loan_kind.owner_of(db, object_id) or ctx.group.id
    return ctx.group.id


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


def is_overdue(loan: Loan, on: date | None = None) -> bool:
    """Tells whether an open loan should have come back already.

    :param loan: The loan.
    :param on: Day to judge, today by default.
    :return: ``True`` when it is open and its return date lies before the day.
    """
    return loan.returned_on is None and loan.due_on is not None and loan.due_on < (on or today())


def _clean(text: str | None, label: str) -> str | None:
    """Trims a text field and checks its length.

    :param text: Raw text.
    :param label: German name of the field for the message.
    :return: The trimmed text, ``None`` when empty.
    :raises LoanError: When it is too long.
    """
    value = (text or "").strip()
    if len(value) > MAX_NAME_LENGTH:
        raise LoanError(f"{label} ist zu lang (höchstens {MAX_NAME_LENGTH} Zeichen).")
    return value or None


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
    :return: Recipient, kind of recipient, contact and dates.
    """
    return {
        "loan_id": loan.id,
        "recipient_name": loan.recipient_name,
        "recipient_kind": loan.recipient_kind,
        "recipient_contact": loan.recipient_contact,
        "due_on": loan.due_on,
    }


def _record_loan_event(
    db: Session,
    ctx: GroupContext,
    loan: Loan,
    event: str,
    data: dict[str, object],
    note: str | None,
) -> None:
    """Writes an event of a loan into the history of the group that owns the object.

    When another group owns it (a shared item), its history learns that and when the object went
    out, and which group issued it, but not to whom: recipients stay with the lending group.

    :param db: Database session.
    :param ctx: Group context of the lending group.
    :param loan: The loan.
    :param event: ``loaned``, ``extended`` or ``returned``.
    :param data: Details of the event, recipient data included.
    :param note: Note of the event.
    """
    owner = history_group(db, ctx, loan.kind, loan.object_id)
    if owner != ctx.group.id:
        data = {
            key: value
            for key, value in data.items()
            if key not in {"recipient_name", "recipient_kind", "recipient_contact"}
        } | {"lending_group": ctx.group.name}
        note = None
    record_event(
        db,
        group_id=owner,
        kind=loan.kind,
        object_id=loan.object_id,
        event=event,
        data=data,
        note=note,
    )


def _check_dates(issued_on: date, due_on: date | None) -> None:
    """Checks that a return date does not lie before the day of issue.

    :param issued_on: Day of issue.
    :param due_on: Planned return.
    :raises LoanError: When it does.
    """
    if due_on is not None and due_on < issued_on:
        raise LoanError("Die Rückgabe kann nicht vor der Ausgabe liegen.")


def issue_loan(
    db: Session,
    ctx: GroupContext,
    kind: LoanKind,
    object_id: uuid.UUID,
    *,
    recipient: str,
    contact: str | None = None,
    issued_on: date | None = None,
    due_on: date | None = None,
    condition: str | None = None,
    note: str | None = None,
) -> Loan:
    """Lends an object of the group.

    :param db: Database session, the caller commits.
    :param ctx: Group context; the kind was checked with ``loan_kind_for``.
    :param kind: Kind of the object.
    :param object_id: Its id; the caller checked it with ``object_for``.
    :param recipient: Name of the recipient, a member or free text.
    :param contact: How to reach a recipient without account.
    :param issued_on: Day of issue, today by default.
    :param due_on: Planned return, optional.
    :param condition: State at issue.
    :param note: Free text, e.g. which parts are missing.
    :return: The new loan.
    :raises LoanError: Without recipient, with wrong dates or when the kind refuses the object
        (``LoanKind.check``).
    :raises AlreadyLentError: When the object is lent already.
    """
    name = _clean(recipient, "Der Name")
    if name is None:
        raise LoanError("Bitte angeben, wer es bekommt.")
    refused = kind.check(db, ctx.group.id, object_id) if kind.check is not None else None
    if refused:
        raise LoanError(refused)
    issued = issued_on or today()
    _check_dates(issued, due_on)
    if open_loan(db, ctx.group.id, kind.key, object_id) is not None:
        raise AlreadyLentError(ALREADY_LENT.format(done=kind.done))
    recipient_kind, membership_id = resolve_recipient(db, ctx.group, name)
    loan = Loan(
        id=uuid.uuid4(),
        group_id=ctx.group.id,
        kind=kind.key,
        object_id=object_id,
        recipient_kind=recipient_kind,
        recipient_membership_id=membership_id,
        recipient_name=name,
        recipient_contact=_clean(contact, "Der Kontakt")
        if recipient_kind == RecipientKind.TEXT
        else None,
        issued_on=issued,
        issued_by_id=ctx.user.id,
        due_on=due_on,
        condition_out=_clean(condition, "Der Zustand"),
        note=(note or "").strip() or None,
    )
    # Write what is pending first, so only the new loan runs inside the savepoint; begin_nested
    # flushes on entry, an object added before it would fail outside the savepoint
    db.flush()
    try:
        with db.begin_nested():
            db.add(loan)
            db.flush()
    except IntegrityError as error:
        # Someone else lent it in the meantime; the partial unique index caught it
        raise AlreadyLentError(ALREADY_LENT.format(done=kind.done)) from error
    _record_loan_event(
        db,
        ctx,
        loan,
        "loaned",
        {**_loan_data(loan), "issued_on": issued, "condition": loan.condition_out},
        loan.note,
    )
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
    condition_in: str | None = None,
    note: str | None = None,
    user_id: uuid.UUID | None = None,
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
    :param condition_in: State at return.
    :param note: Free text.
    :param user_id: The user who records it, stored as the one who issued and took back.
    :return: The new loan; a second open loan of the object fails at the unique index.
    """
    loan = Loan(
        id=uuid.uuid4(),
        group_id=group_id,
        kind=kind,
        object_id=object_id,
        recipient_kind=RecipientKind.MEMBER if membership_id else RecipientKind.TEXT,
        recipient_membership_id=membership_id,
        recipient_name=recipient,
        issued_on=issued_on,
        issued_by_id=user_id,
        due_on=due_on,
        returned_on=returned_on,
        returned_by_id=user_id if returned_on else None,
        condition_in=condition_in,
        note=note,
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
    db: Session, ctx: GroupContext, loan: Loan, *, due_on: date | None, note: str | None = None
) -> Loan:
    """Changes the planned return of an open loan.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the request.
    :param loan: An open loan of the group.
    :param due_on: New planned return, ``None`` for open-ended.
    :param note: Why, optional.
    :return: The loan.
    :raises LoanError: When it is returned already or the date lies before the issue.
    """
    if loan.returned_on is not None:
        raise LoanError("Die Ausleihe ist schon abgeschlossen.")
    _check_dates(loan.issued_on, due_on)
    before = loan.due_on
    loan.due_on = due_on
    _record_loan_event(
        db,
        ctx,
        loan,
        "extended",
        {**_loan_data(loan), "due_on": [before, due_on]},
        (note or "").strip() or None,
    )
    return loan


def return_loan(
    db: Session,
    ctx: GroupContext,
    loan: Loan,
    *,
    returned_on: date | None = None,
    condition: str | None = None,
    note: str | None = None,
) -> Loan:
    """Takes an object back.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the request.
    :param loan: An open loan of the group.
    :param returned_on: Day of return, today by default.
    :param condition: State at return.
    :param note: Free text, appended to the note of the loan.
    :return: The loan.
    :raises LoanError: When it is returned already or the day lies before the issue.
    """
    if loan.returned_on is not None:
        raise LoanError("Die Ausleihe ist schon abgeschlossen.")
    back = returned_on or today()
    if back < loan.issued_on:
        raise LoanError("Die Rückgabe kann nicht vor der Ausgabe liegen.")
    loan.returned_on = back
    loan.returned_by_id = ctx.user.id
    loan.condition_in = _clean(condition, "Der Zustand")
    text = (note or "").strip()
    if text:
        loan.note = f"{loan.note}\n{text}" if loan.note else text
    _record_loan_event(
        db,
        ctx,
        loan,
        "returned",
        {**_loan_data(loan), "returned_on": back, "condition": loan.condition_in},
        text or None,
    )
    module = loan.kind.split(".", 1)[0]
    bump(db, ctx.group.account_id, ctx.group.id, f"{module}.loans_returned")
    return loan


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
    db: Session, ctx: GroupContext, kind: LoanKind, loan: Loan
) -> tuple[list[Loan], list[str]]:
    """Lends the companions of an object to the recipient of its new loan, as far as possible.

    Each companion gets its own loan with the recipient and dates of the main loan, so it can
    come back on its own. One that cannot go out (lent already, retired, no grant to issue it)
    is skipped and named, the others still go.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the lending group.
    :param kind: Kind of the object.
    :param loan: The new loan of the main object.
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
                    contact=loan.recipient_contact,
                    issued_on=loan.issued_on,
                    due_on=loan.due_on,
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

    :param db: Database session, the caller commits.
    :param ctx: Group context of the lending group.
    :param kind: Kind of the object.
    :param loan: The returned loan of the main object; its day of return applies to all.
    :return: The loans taken back.
    """
    returned: list[Loan] = []
    for companion, _target in companion_loans(db, ctx, kind, loan, lock=True):
        # A companion that went out after the return day cannot come back on it; it stays out
        if companion.issued_on <= (loan.returned_on or today()):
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
) -> Select[tuple[Loan]]:
    """Builds the query for the list of the group.

    :param group: The group.
    :param kinds: Kinds the user may see.
    :param module: Only kinds of this module.
    :param recipient: Only recipients whose name contains this text.
    :param overdue: Only overdue loans.
    :param returned: Returned loans instead of open ones.
    :return: The query, open loans by return date, returned ones newest first.
    """
    keys = [kind.key for kind in kinds if module is None or kind.module == module]
    query = select(Loan).where(Loan.group_id == group.id, Loan.kind.in_(keys))
    if returned:
        query = query.where(Loan.returned_on.is_not(None)).order_by(Loan.returned_on.desc())
    else:
        query = query.where(Loan.returned_on.is_(None)).order_by(
            Loan.due_on.asc().nulls_last(), Loan.issued_on
        )
    if recipient:
        query = query.where(Loan.recipient_name.icontains(recipient, autoescape=True))
    if overdue:
        query = query.where(Loan.due_on < today())
    return query


def group_loans(
    db: Session,
    ctx: GroupContext,
    *,
    module: str | None = None,
    recipient: str | None = None,
    overdue: bool = False,
    returned: bool = False,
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
            member_left=(
                loan.recipient_kind == RecipientKind.MEMBER and loan.recipient_membership_id is None
            ),
        )
        for loan in loans
    ]
    return rows, total


def recipient_suggestions(db: Session, group: Group, text: str, limit: int) -> list[Suggestion]:
    """Suggests recipients: members of the group and earlier free-text recipients.

    :param db: Database session.
    :param group: The group.
    :param text: Text typed so far.
    :param limit: Most suggestions.
    :return: Members first, then earlier recipients, each by name; anonymised names are left out.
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
        Loan.recipient_name != ANONYMOUS,
    )
    if pattern:
        members = members.where(User.display_name.icontains(pattern, autoescape=True))
        earlier = earlier.where(Loan.recipient_name.icontains(pattern, autoescape=True))
    found: dict[str, int] = {}
    for query in (members.group_by(User.display_name), earlier.group_by(Loan.recipient_name)):
        for value, count in db.execute(query.order_by(func.lower(query.selected_columns[0]))):
            if value not in found and len(found) < limit:
                found[value] = count
    return [Suggestion(value, count) for value, count in found.items()]


def forget_object(connection: Connection, kind: str, object_id: uuid.UUID) -> None:
    """Removes the loans of a deleted object and the names of its free-text recipients.

    The history keeps every loan as an event; only names and contacts of recipients without an
    account are replaced there (decision of 25.11.2026).

    :param connection: Connection of the transaction (also usable during a flush).
    :param kind: Kind of the object.
    :param object_id: Its id.
    """
    anonymise_recipients(connection, kind, object_id)
    connection.execute(
        delete(Loan.__table__).where(
            Loan.__table__.c.kind == kind, Loan.__table__.c.object_id == object_id
        )
    )


def anonymise_object(connection: Connection, kind: str, object_id: uuid.UUID) -> None:
    """Removes names, contacts and notes of free-text recipients of a retired object.

    Loans and history alike; the condition stays, it describes the object.

    :param connection: Connection of the transaction.
    :param kind: Kind of the object.
    :param object_id: Its id.
    """
    anonymise_recipients(connection, kind, object_id)
    table = Loan.__table__
    connection.execute(
        update(table)
        .where(
            table.c.kind == kind,
            table.c.object_id == object_id,
            table.c.recipient_kind == RecipientKind.TEXT.value,
        )
        .values(recipient_name=ANONYMOUS, recipient_contact=None, note=None)
    )


def loan_figures(
    module: str, label: str, done: str = "ausgeliehen", out: str = "Ausleihen"
) -> tuple[StatFigure, ...]:
    """Lists the loan figures a module announces for its kinds.

    :param module: Key of the module.
    :param label: German plural of what it lends (``Notensätze``).
    :param done: German participle for the open loans (``ausgegeben`` for the inventory).
    :param out: German name of a loan per day (``Ausgaben`` for the inventory).
    :return: Open and overdue loans (snapshot), loans and returns per day (counting).
    """
    return (
        StatFigure(f"{module}.loans_open", f"{label} {done}"),
        StatFigure(f"{module}.loans_overdue", f"{label} überfällig"),
        StatFigure(f"{module}.loans_out", out, additive=True),
        StatFigure(f"{module}.loans_returned", "Rückgaben", additive=True),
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
    return f"{missing} {one if missing == 1 else many} ohne Rückgabedatum nicht gezählt."
