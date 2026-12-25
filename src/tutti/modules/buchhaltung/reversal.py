# SPDX-License-Identifier: AGPL-3.0-or-later
"""Taking a booked entry back with a reversal (#695).

A booked entry is never deleted. The reversal is an entry of its own with the same accounts, texts
and receipts and the amounts turned around, on a day that is still open. Both stay in the journal
and refer to each other, their sum is zero. The right entry is then made as a new one, for which
the page offers a copy.
"""

import uuid
from datetime import date

from sqlalchemy.orm import Session

from tutti.date_limits import check_days
from tutti.i18n import _
from tutti.models import (
    AccountingEntry,
    AccountingEntryDocument,
    AccountingEntryLine,
    EntryStatus,
    Group,
    User,
)
from tutti.modules.buchhaltung import sources
from tutti.modules.buchhaltung.entries import (
    TEXT_LIMITS,
    documents_of,
    lock_entry,
    number_entry,
    record,
    release_bank,
    reversed_by,
)
from tutti.modules.buchhaltung.errors import AccountingError, field_error

MAX_REASON = 200
# What the reversal takes over as it is
COPIED = (
    "document_date",
    "document_number",
    "external_reference",
    "counterparty",
    "no_document_reason",
    "direction",
    "money_account_id",
    "transfer_money_account_id",
)
COPIED_LINE = (
    "account_id",
    "position",
    "ledger_account_id",
    "cost_center_id",
    "sphere",
    "tax_key",
    "tax_rate",
    "text",
)


def reverse_entry(
    db: Session,
    group: Group,
    entry: AccountingEntry,
    day: date,
    reason: str,
    user: User | None = None,
    version: int | None = None,
) -> AccountingEntry:
    """Takes a booked entry back; it may be locked, the day of the reversal may not.

    :param db: Database session.
    :param group: Leading group.
    :param entry: Booked entry of the account.
    :param day: Day of the reversal, not before the entry.
    :param reason: Why, becomes part of the text.
    :param user: Who reverses it.
    :param version: Version the caller saw.
    :return: The reversal, booked and flushed.
    :raises EntryConflictError: When somebody else changed the entry meanwhile.
    :raises AccountingError: For a draft, a reversal, an entry reversed already, a missing reason
        or a day that is locked, before the entry or in no open fiscal year.
    """
    original = lock_entry(db, group, entry, version)
    if original.status != EntryStatus.BOOKED:
        raise AccountingError(_("Einen Entwurf kannst du löschen, er braucht kein Storno."), 409)
    if original.reversal_of_id is not None:
        raise AccountingError(_("Eine Stornobuchung lässt sich nicht stornieren."), 409)
    if reversed_by(db, original) is not None:
        raise AccountingError(_("Diese Buchung ist schon storniert."), 409, api_code="already_done")
    reason = reason.strip()
    if not reason:
        raise AccountingError(_("Bitte gib an, warum du stornierst."), field="reason")
    if len(reason) > MAX_REASON:
        raise AccountingError(
            _("Der Text darf höchstens %(max)s Zeichen lang sein.") % {"max": MAX_REASON},
            field="reason",
        )
    if day < original.booked_on:
        raise AccountingError(_("Das Storno kann nicht vor der Buchung liegen."), field="booked_on")
    check_days(field_error, original, booked_on=day)
    text = _("Storno zu %(number)s: %(reason)s") % {
        "number": original.display_number,
        "reason": reason,
    }
    reversal = AccountingEntry(
        id=uuid.uuid4(),
        account_id=original.account_id,
        booked_on=day,
        # Without it the day of the reversal would decide about VAT status and rate
        service_date=original.service_date
        or (None if original.document_date else original.booked_on),
        text=text[: TEXT_LIMITS["text"]],
        amount=-original.amount,
        reversal_of_id=original.id,
        version=0,
        created_by_id=user.id if user else None,
        **{name: getattr(original, name) for name in COPIED},
    )
    reversal.lines = [
        AccountingEntryLine(
            amount=-line.amount,
            net_amount=-line.net_amount,
            tax_amount=-line.tax_amount,
            **{name: getattr(line, name) for name in COPIED_LINE},
        )
        for line in original.lines
    ]
    documents = documents_of(db, original)
    number_entry(db, reversal, user)
    db.add(reversal)
    db.flush()
    for document in documents:
        db.add(
            AccountingEntryDocument(
                entry_id=reversal.id, document_id=document.id, account_id=original.account_id
            )
        )
    db.flush()
    # The money still moved, so the right entry has to take the transaction of the bank
    release_bank(db, group, original)
    # What another module proposed waits again; the entry stays named, so correcting it finds it
    sources.release(db, original)
    record(db, group, reversal, "booked", {"number": reversal.display_number})
    record(db, group, original, "reversed", {"number": reversal.display_number, "reason": reason})
    db.flush()
    return reversal
