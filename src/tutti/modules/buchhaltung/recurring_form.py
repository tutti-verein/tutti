# SPDX-License-Identifier: AGPL-3.0-or-later
"""The form of a recurring entry (#1004): the form of an entry with a rhythm.

It shares fields, choices and script with ``entry_form.py``; ``booked_on`` is the next date. What
belongs to a single payment is missing: receipts, dates of the document and the service, numbers.
"""

from dataclasses import dataclass, field, replace
from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.models import AccountingEntry, AccountingRecurringEntry, RecurringRhythm
from tutti.modules.buchhaltung.entry_form import (
    EntryForm,
    LineForm,
    Text,
    copy_of,
    posted_form,
    read_entry,
)
from tutti.modules.buchhaltung.reading import read_choice, read_day
from tutti.modules.buchhaltung.recurring import NAME_LENGTH, RecurringValues, following
from tutti.purchase import format_cost


@dataclass(frozen=True)
class RecurringForm:
    """What was typed into the form; ``seen_on`` is the next date it was opened with."""

    name: str = ""
    rhythm: str = RecurringRhythm.MONTHLY.value
    ends_on: str = ""
    paused: bool = False
    entry: EntryForm = field(default_factory=EntryForm)
    seen_on: str = ""


def posted_recurring(
    entry: Annotated[EntryForm, Depends(posted_form)],
    name: Text = "",
    rhythm: Text = "",
    ends_on: Text = "",
    paused: Text = "",
    seen_on: Text = "",
) -> RecurringForm:
    """Collects the fields of the form.

    :param entry: The fields it shares with the form of an entry.
    :param name: Name of the template.
    :param rhythm: How often it comes due.
    :param ends_on: Last day, empty without an end.
    :param paused: Not empty when the box is ticked.
    :param seen_on: Next date the form was opened with, empty for a new template.
    :return: The form.
    """
    return RecurringForm(name, rhythm, ends_on, bool(paused), entry, seen_on)


def read_recurring(form: RecurringForm) -> RecurringValues:
    """Turns the form into the values of the service.

    :param form: The form.
    :return: The values.
    :raises AccountingError: When a field cannot be read; it names the field.
    """
    return RecurringValues(
        name=form.name,
        rhythm=read_choice(RecurringRhythm, form.rhythm, "rhythm"),
        entry=replace(read_entry(form.entry), document_ids=None),
        ends_on=read_day(form.ends_on, "ends_on") if form.ends_on else None,
        paused=form.paused,
    )


def form_of(row: AccountingRecurringEntry) -> RecurringForm:
    """Fills the form with a template to change.

    :param row: The template with its lines.
    :return: The form.
    """
    single = len(row.lines) == 1 and row.lines[0].amount == row.amount
    return RecurringForm(
        name=row.name,
        rhythm=row.rhythm.value,
        ends_on=row.ends_on.isoformat() if row.ends_on else "",
        paused=row.paused,
        seen_on=row.next_on.isoformat(),
        entry=EntryForm(
            booked_on=row.next_on.isoformat(),
            direction=row.direction.value,
            amount=format_cost(row.amount),
            money_account_id=str(row.money_account_id),
            transfer_money_account_id=str(row.transfer_money_account_id or ""),
            counterparty=row.counterparty,
            text=row.text,
            no_document_reason=row.no_document_reason,
            lines=[
                LineForm(
                    ledger=str(line.ledger_account_id),
                    # A single line follows the amount
                    amount="" if single else format_cost(line.amount),
                    center=str(line.cost_center_id or ""),
                    tax=line.tax_key.value if line.tax_key else "",
                    sphere=line.sphere.value if line.sphere else "",
                    text=line.text,
                )
                for line in row.lines
            ]
            or [LineForm()],
        ),
    )


def form_from(db: Session, entry: AccountingEntry) -> RecurringForm:
    """Fills the form for a new template with an entry that was made once.

    :param db: Database session.
    :param entry: The entry with its lines.
    :return: The form, monthly, with the first date after today that continues the entry.
    """
    day = entry.booked_on
    while day <= today():
        day = following(day, RecurringRhythm.MONTHLY, entry.booked_on.day)
    name = entry.text or entry.counterparty
    return RecurringForm(
        name=name[:NAME_LENGTH], entry=replace(copy_of(db, entry), booked_on=day.isoformat())
    )
