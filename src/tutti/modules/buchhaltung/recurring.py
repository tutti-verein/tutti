# SPDX-License-Identifier: AGPL-3.0-or-later
"""Recurring entries (#1004): templates of payments that come again and again.

Rent, insurance, the licence of a program: on its date the nightly housekeeping makes a **draft**
of the template (``run_due``), the treasurer looks at it, links the receipt and books it. Nothing
is ever booked by itself. The same happens at once when somebody saves a template whose date is
today or has passed.

A run makes up for every date it missed, e.g. while the server was down, and at most one draft per
date: the draft names the template and the date, both together are unique in the database. Two
instances wait for each other on the lock of the books. Dates somebody left out on purpose are not
made up for: resuming a paused template goes on with the next date from today, and ``skip`` leaves
a single one out.

When no draft can be made, because the date is locked, has no open fiscal year or an account is
archived, the date waits and ``obstacles`` tells why on the start page and in the list. It is
worked out when somebody looks, so nothing has to be cleared once the reason is gone.

The functions take the leading group of the account and flush, only ``run_due`` commits.
"""

import logging
import uuid
from calendar import monthrange
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date

from sqlalchemy import exists, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from tutti.clock import today
from tutti.date_limits import any_day, check_days
from tutti.i18n import _
from tutti.models import (
    Account,
    AccountingEntry,
    AccountingRecurringEntry,
    AccountingRecurringLine,
    AccountModuleGroup,
    AccountState,
    Group,
    RecurringRhythm,
    User,
)
from tutti.modules.buchhaltung.access import MODULE_KEY
from tutti.modules.buchhaltung.entries import (
    EntryValues,
    LineValues,
    check_values,
    create_entry,
)
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError, field_error
from tutti.modules.buchhaltung.setup import check_unlocked, clean_name, lock_books
from tutti.modules.buchhaltung.years import open_year_on

logger = logging.getLogger(__name__)

NAME_LENGTH = 200
# How far ahead the next date may lie; anything beyond is a typing error
YEARS_AHEAD = 10
MONTHS = {
    RecurringRhythm.MONTHLY: 1,
    RecurringRhythm.QUARTERLY: 3,
    RecurringRhythm.HALF_YEARLY: 6,
    RecurringRhythm.YEARLY: 12,
}
# What a template and its draft have in common
SHARED_FIELDS = (
    "direction",
    "amount",
    "money_account_id",
    "transfer_money_account_id",
    "counterparty",
    "text",
    "no_document_reason",
)


@dataclass(frozen=True)
class RecurringValues:
    """What a user enters for a recurring entry.

    :param name: What the template is called in the list.
    :param rhythm: How often it comes due.
    :param entry: What the draft gets; ``booked_on`` is the next date. Documents, their dates and
        numbers belong to a single payment and are ignored.
    :param ends_on: Last day a draft is made for, ``None`` without an end.
    :param paused: Whether nothing is made for now.
    """

    name: str
    rhythm: RecurringRhythm
    entry: EntryValues
    ends_on: date | None = None
    paused: bool = False


# ---- reading -------------------------------------------------------------------------------


def _query(account_id: uuid.UUID):  # noqa: ANN202
    """Builds the query for the templates of a club with everything a view needs.

    :param account_id: The account.
    :return: The query.
    """
    model, line = AccountingRecurringEntry, AccountingRecurringLine
    return (
        select(model)
        .where(model.account_id == account_id)
        .options(
            joinedload(model.money_account),
            joinedload(model.transfer_money_account),
            selectinload(model.lines).options(
                joinedload(line.ledger_account), joinedload(line.cost_center)
            ),
        )
    )


def list_recurring(db: Session, account_id: uuid.UUID) -> list[AccountingRecurringEntry]:
    """Lists the recurring entries of the club.

    :param db: Database session.
    :param account_id: The account.
    :return: Templates by their next date, paused and ended ones last.
    """
    rows = db.scalars(_query(account_id)).all()
    return sorted(
        rows, key=lambda row: (row.ended, row.paused, row.next_on, row.name.casefold(), row.id)
    )


def find_recurring(
    db: Session, account_id: uuid.UUID, recurring_id: uuid.UUID
) -> AccountingRecurringEntry:
    """Loads a recurring entry of the club.

    :param db: Database session.
    :param account_id: The account.
    :param recurring_id: Its id.
    :return: The template with its lines, freshly read.
    :raises UnknownObjectError: When the club has none with this id.
    """
    row = db.scalar(
        _query(account_id)
        .where(AccountingRecurringEntry.id == recurring_id)
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise UnknownObjectError
    return row


def values_of(row: AccountingRecurringEntry) -> RecurringValues:
    """Reads what a user would enter to get this template, for a partial change or the form.

    :param row: The template with its lines.
    :return: Its values.
    """
    return RecurringValues(
        name=row.name,
        rhythm=row.rhythm,
        entry=EntryValues(
            booked_on=row.next_on,
            **{name: getattr(row, name) for name in SHARED_FIELDS},
            lines=tuple(
                LineValues(
                    ledger_account_id=line.ledger_account_id,
                    amount=line.amount,
                    tax_key=line.tax_key,
                    sphere=line.sphere,
                    cost_center_id=line.cost_center_id,
                    text=line.text,
                )
                for line in row.lines
            ),
        ),
        ends_on=row.ends_on,
        paused=row.paused,
    )


# ---- dates ---------------------------------------------------------------------------------


def following(day: date, rhythm: RecurringRhythm, due_day: int) -> date:
    """Computes the date after a date.

    :param day: The date.
    :param rhythm: The rhythm.
    :param due_day: Day of the month the dates were chosen with; a shorter month takes its last
        day.
    :return: The next date.
    """
    year, month = divmod(day.year * 12 + day.month - 1 + MONTHS[rhythm], 12)
    return date(year, month + 1, min(due_day, monthrange(year, month + 1)[1]))


def is_due(row: AccountingRecurringEntry) -> bool:
    """Tells whether a draft has to be made now.

    :param row: The template.
    :return: ``False`` for a later date and for a paused or ended template.
    """
    return not row.paused and not row.ended and row.next_on <= today()


def _advance(row: AccountingRecurringEntry) -> None:
    """Moves a template on to its next date.

    :param row: The template.
    """
    row.next_on = following(row.next_on, row.rhythm, row.due_day)


def obstacle(db: Session, row: AccountingRecurringEntry) -> str:
    """Finds out why no draft can be made for the next date of a template.

    :param db: Database session.
    :param row: The template with its lines.
    :return: The reason for the user, empty when nothing is in the way.
    """
    try:
        open_year_on(db, row.account_id, row.next_on, lock=False)
        check_values(db, row.account_id, values_of(row).entry)
    except AccountingError as error:
        return str(error)
    return ""


def obstacles(
    db: Session, account_id: uuid.UUID, rows: Sequence[AccountingRecurringEntry] | None = None
) -> dict[uuid.UUID, str]:
    """Lists the templates whose date has come but that cannot get a draft.

    :param db: Database session.
    :param account_id: The account.
    :param rows: Templates loaded already, ``None`` looks for the due ones.
    :return: Reason by id of the template; between midnight and the nightly run a due one without a
        reason simply waits.
    """
    if rows is None:
        model = AccountingRecurringEntry
        rows = db.scalars(
            _query(account_id).where(_due()).order_by(model.next_on, model.name, model.id)
        ).all()
    reasons = {row.id: obstacle(db, row) for row in rows if is_due(row)}
    return {row_id: reason for row_id, reason in reasons.items() if reason}


# ---- changing ------------------------------------------------------------------------------


def _write(db: Session, row: AccountingRecurringEntry, values: RecurringValues) -> None:
    """Checks the values and writes them to a template with fresh lines.

    :param db: Database session with the books locked.
    :param row: A new or loaded template.
    :param values: The values.
    :raises AccountingError: When a value is not allowed.
    """
    entry = values.entry
    if entry.booked_on != row.next_on:
        check_days(field_error, booked_on=entry.booked_on)
    check_days(field_error, row, ends_on=values.ends_on)
    used = [line.ledger_account_id for line in row.lines]
    used += [line.cost_center_id for line in row.lines if line.cost_center_id]
    checked = check_values(
        db, row.account_id, entry, [row.money_account_id, row.transfer_money_account_id], used
    )
    if entry.booked_on.year > today().year + YEARS_AHEAD:
        raise AccountingError(
            _("Der nächste Termin liegt zu weit in der Zukunft."), field="booked_on"
        )
    if entry.booked_on != row.next_on:
        # A template may wait on a locked date, but nobody chooses one
        check_unlocked(db, row.account_id, entry.booked_on, "booked_on")
        row.due_day = entry.booked_on.day
    with db.no_autoflush:
        row.name = clean_name(values.name, NAME_LENGTH)
        row.rhythm = values.rhythm
        row.next_on = entry.booked_on
        row.ends_on = values.ends_on
        row.paused = values.paused
        for name in SHARED_FIELDS:
            setattr(row, name, checked.texts.get(name, getattr(entry, name)))
        row.amount = checked.amount
        row.lines = [
            AccountingRecurringLine(
                account_id=row.account_id,
                position=built.position,
                ledger_account_id=line.ledger_account_id,
                cost_center_id=line.cost_center_id,
                sphere=line.sphere,
                tax_key=line.tax_key,
                amount=built.amount,
                text=built.text,
            )
            for line, built in zip(entry.lines, checked.lines, strict=True)
        ]


def create_recurring(
    db: Session, group: Group, values: RecurringValues, user: User | None = None
) -> tuple[AccountingRecurringEntry, int]:
    """Creates a recurring entry and makes the drafts that are due already.

    :param db: Database session.
    :param group: Leading group, its account owns the books.
    :param values: The values, the lines may be incomplete as in a draft.
    :param user: Who creates it.
    :return: The template, flushed, and the number of drafts.
    :raises AccountingError: When a value is not allowed.
    """
    lock_books(db, group.account_id)
    if values.ends_on is not None and values.ends_on < values.entry.booked_on:
        raise AccountingError(_("Das Ende liegt vor dem ersten Termin."), field="ends_on")
    row = AccountingRecurringEntry(
        id=uuid.uuid4(), account_id=group.account_id, created_by_id=user.id if user else None
    )
    _write(db, row, values)
    db.add(row)
    db.flush()
    return row, create_drafts(db, group, row)


def update_recurring(
    db: Session,
    group: Group,
    recurring_id: uuid.UUID,
    change: Callable[[RecurringValues], RecurringValues],
) -> tuple[AccountingRecurringEntry, int]:
    """Changes a recurring entry and makes the drafts that are due; drafts made before stay.

    :param db: Database session.
    :param group: Leading group.
    :param recurring_id: Id of the template.
    :param change: Takes the current values and returns the new ones. It runs under the lock, so a
        date the nightly run moved on meanwhile is not set back. A template that goes on after a
        pause or its end leaves the dates out that passed, unless its next date was changed too.
    :return: The template, flushed, and the number of drafts.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When a value is not allowed.
    """
    lock_books(db, group.account_id)
    row = find_recurring(db, group.account_id, recurring_id)
    values = change(values_of(row))
    resumed = (row.paused or row.ended) and row.next_on == values.entry.booked_on
    _write(db, row, values)
    while resumed and not row.paused and not row.ended and row.next_on < today():
        _advance(row)
    db.flush()
    return row, create_drafts(db, group, row)


def skip_date(
    db: Session, group: Group, recurring_id: uuid.UUID, next_on: date
) -> tuple[AccountingRecurringEntry, int]:
    """Leaves the next date of a recurring entry out.

    :param db: Database session.
    :param group: Leading group.
    :param recurring_id: Id of the template.
    :param next_on: The date to leave out, as the caller saw it.
    :return: The template, flushed, and the number of drafts for dates after it that are due.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When it has ended or its next date is another one by now.
    """
    lock_books(db, group.account_id)
    row = find_recurring(db, group.account_id, recurring_id)
    if row.ended:
        raise AccountingError(_("Diese wiederkehrende Buchung ist beendet."), 409)
    if row.next_on != next_on:
        raise AccountingError(
            _("Der nächste Termin hat sich inzwischen geändert. Bitte lade die Seite neu."),
            409,
            api_code="version_conflict",
        )
    _advance(row)
    db.flush()
    return row, create_drafts(db, group, row)


def delete_recurring(db: Session, group: Group, recurring_id: uuid.UUID) -> None:
    """Deletes a recurring entry; entries made from it stay and lose the reference.

    :param db: Database session.
    :param group: Leading group.
    :param recurring_id: Id of the template.
    :raises UnknownObjectError: When the club has none with this id.
    """
    lock_books(db, group.account_id)
    db.delete(find_recurring(db, group.account_id, recurring_id))
    db.flush()


# ---- drafts --------------------------------------------------------------------------------


def _due():  # noqa: ANN202
    """Builds the condition of a template whose date has come, like ``is_due``.

    :return: SQL condition.
    """
    model = AccountingRecurringEntry
    return (
        model.paused.is_(False)
        & (model.next_on <= today())
        & or_(model.ends_on.is_(None), model.next_on <= model.ends_on)
    )


def create_drafts(db: Session, group: Group, row: AccountingRecurringEntry) -> int:
    """Makes the drafts of every date that has come and moves the template on.

    :param db: Database session with the books locked.
    :param group: Leading group.
    :param row: The template, freshly read.
    :return: Number of drafts; it stops at a date with an obstacle.
    """
    count, entry = 0, AccountingEntry
    while is_due(row):
        made = db.scalar(
            select(
                exists().where(
                    entry.recurring_entry_id == row.id, entry.recurring_on == row.next_on
                )
            )
        )
        if not made:
            reason = obstacle(db, row)
            if reason:
                break
            # The template holds the date already, nobody enters it here
            with any_day():
                draft = create_entry(db, group, values_of(row).entry)
            draft.recurring_entry_id, draft.recurring_on = row.id, row.next_on
            count += 1
        _advance(row)
        db.flush()
    return count


def run_due(db: Session) -> int:
    """Makes the drafts that are due in every club that uses the bookkeeping.

    One club that fails is logged and does not keep the others from their drafts.

    :param db: Database session, committed after every club.
    :return: Number of drafts.
    """
    model, lead = AccountingRecurringEntry, AccountModuleGroup
    groups = db.scalars(
        select(Group)
        .join(lead, lead.group_id == Group.id)
        .join(Account, Account.id == Group.account_id)
        .where(
            # Nothing is written into the books of a club that is read only or about to be deleted
            Account.state == AccountState.ACTIVE,
            lead.module_key == MODULE_KEY,
            Group.account_id.in_(select(model.account_id).where(_due())),
        )
    ).all()
    total = 0
    for group in groups:
        if MODULE_KEY not in group.enabled_modules:
            continue
        account_id = group.account_id
        try:
            lock_books(db, account_id)
            # Read under the lock: another instance may have made them meanwhile
            rows = db.scalars(
                _query(account_id).where(_due()).execution_options(populate_existing=True)
            ).all()
            count = sum(create_drafts(db, group, row) for row in rows)
            db.commit()
        except Exception:
            db.rollback()
            logger.exception("Could not make the recurring drafts of account %s", account_id)
            continue
        if count:
            logger.info("Made %s drafts of recurring entries in account %s", count, account_id)
        total += count
    return total
