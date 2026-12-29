# SPDX-License-Identifier: AGPL-3.0-or-later
"""Proposals for entries that other modules make (#692, sources from #697 on).

A module that spends or takes money (a bought score set, a festival cash desk) proposes an entry
instead of booking it: ``propose`` stores amount, day, text and lines under the source object. The
treasurer accepts or rejects it in the bookkeeping. There is one proposal per source; when the
source changes, ``propose`` is called again and the open proposal follows. If it was accepted
already, nothing is changed in the books, the proposal is only marked ``changed`` so somebody looks
at it (``confirm``). A rejected one stays rejected until somebody opens it again. What is in the
books already is linked with its entry instead of booked twice (``link``). Which objects propose
what is up to ``sources.py``.

The functions flush but never commit. They need no leading group: a proposal of a club that does
not use the bookkeeping is not made at all, the caller checks that.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.i18n import _, format_money
from tutti.models import (
    AccountingCostCenter,
    AccountingDocument,
    AccountingEntry,
    AccountingLedgerAccount,
    AccountingProposal,
    AccountingProposalLine,
    EntryDirection,
    Group,
    ProposalStatus,
    Sphere,
    TaxKey,
    User,
)
from tutti.models.base import utc_now
from tutti.modules.buchhaltung import (  # events registers the change numbers
    documents,
    events,  # noqa: F401
    expense_state,
)
from tutti.modules.buchhaltung.entries import (
    check_not_reversed,
    check_open,
    claims_paid_by,
    lock_entry,
)
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.setup import clean_amount, lock_books


@dataclass(frozen=True)
class ProposalLine:
    """A part of a proposal; everything but the amount may be left to the treasurer."""

    amount: Decimal
    text: str = ""
    ledger_account_id: uuid.UUID | None = None
    cost_center_id: uuid.UUID | None = None
    sphere: Sphere | None = None
    tax_key: TaxKey | None = None


@dataclass(frozen=True)
class ProposalValues:
    """What a source proposes; the names are those of ``AccountingProposal``.

    :param money_account_id: Where the money went, when the source knows it.
    :param lines: Parts that add up to the amount, may be empty.
    """

    direction: EntryDirection
    amount: Decimal
    occurred_on: date | None = None
    text: str = ""
    counterparty: str = ""
    external_reference: str = ""
    document: AccountingDocument | None = None
    money_account_id: uuid.UUID | None = None
    lines: Sequence[ProposalLine] = field(default_factory=tuple)


# An entry was made from it
DONE = (ProposalStatus.ACCEPTED, ProposalStatus.CHANGED)
MAX_REASON = 200


def _line(line: AccountingProposalLine) -> tuple:
    """Reads the values of a line.

    :param line: The line.
    :return: Comparable values.
    """
    names = ("text", "ledger_account_id", "cost_center_id", "sphere", "tax_key", "amount")
    return tuple(getattr(line, name) for name in names)


def _content(proposal: AccountingProposal) -> tuple:
    """Reads what of a proposal matters for an entry.

    :param proposal: The proposal.
    :return: Comparable values.
    """
    return (
        proposal.direction,
        proposal.amount,
        proposal.occurred_on,
        proposal.counterparty,
        proposal.external_reference,
        proposal.document_id,
        [(line.amount, line.text, line.tax_key) for line in proposal.lines],
    )


def _check_line(db: Session, books_id: uuid.UUID, line: ProposalLine) -> None:
    """Checks that a line only names a ledger account and a cost center of the club.

    :param db: Database session.
    :param books_id: The books.
    :param line: The line.
    :raises AccountingError: For one that does not exist here.
    """
    if line.ledger_account_id is not None:
        ledger = db.get(AccountingLedgerAccount, line.ledger_account_id)
        if ledger is None or ledger.books_id != books_id:
            raise AccountingError(_("Dieses Sachkonto gibt es nicht."))
    if line.cost_center_id is not None:
        center = db.get(AccountingCostCenter, line.cost_center_id)
        if center is None or center.books_id != books_id:
            raise AccountingError(_("Diese Kostenstelle gibt es nicht."))


def propose(
    db: Session,
    group: Group,
    source_kind: str,
    source_id: uuid.UUID,
    values: ProposalValues,
    books_id: uuid.UUID | None = None,
    *,
    names_group: bool = True,
) -> AccountingProposal:
    """Creates the proposal of a source or brings it up to date.

    :param db: Database session.
    :param group: Group of the source, not necessarily the leading one.
    :param source_kind: Kind of the source object, ``<module>.<object>``.
    :param source_id: Its id.
    :param values: What is proposed.
    :param books_id: The books, those of the group when left out. What was booked before the group
        got other books stays in the former ones.
    :param names_group: Whether the proposal names the group.
    :return: The proposal, flushed.
    :raises AccountingError: When the amount is not positive, the lines do not add up or a receipt,
        ledger account or cost center belongs to another club.
    """
    books_id = books_id or group.books_id
    lock_books(db, books_id)
    amount = clean_amount(values.amount)
    if values.lines and sum(line.amount for line in values.lines) != values.amount:
        raise AccountingError(_("Die Aufteilung ergibt nicht den Betrag."))
    if values.document is not None and values.document.books_id != books_id:
        raise AccountingError(_("Diesen Beleg gibt es nicht."))
    for line in values.lines:
        _check_line(db, books_id, line)
    proposal = db.scalar(
        select(AccountingProposal)
        .where(
            AccountingProposal.books_id == books_id,
            AccountingProposal.source_kind == source_kind,
            AccountingProposal.source_id == source_id,
        )
        .with_for_update()
    )
    if proposal is None:
        proposal = AccountingProposal(
            books_id=books_id,
            source_kind=source_kind,
            source_id=source_id,
            status=ProposalStatus.OPEN,
        )
        db.add(proposal)
        before = None
    else:
        before = _content(proposal)
    with db.no_autoflush:
        proposal.withdrawn = False
        proposal.group_id = group.id if names_group else None
        proposal.direction = values.direction
        proposal.amount = amount
        proposal.occurred_on = values.occurred_on
        proposal.text = values.text.strip()
        proposal.counterparty = values.counterparty.strip()
        proposal.external_reference = values.external_reference.strip()
        proposal.money_account_id = values.money_account_id
        # A receipt removed at the source stays with the entry, that is no change to look at
        if values.document or proposal.status not in DONE:
            proposal.document_id = values.document.id if values.document else None
        lines = [
            AccountingProposalLine(
                books_id=books_id,
                position=position,
                text=line.text.strip(),
                ledger_account_id=line.ledger_account_id,
                cost_center_id=line.cost_center_id,
                sphere=line.sphere,
                tax_key=line.tax_key,
                amount=clean_amount(line.amount, negative=True),
            )
            for position, line in enumerate(values.lines, start=1)
        ]
        # Equal ones stay, new rows would count as a change of the proposal
        if [_line(line) for line in proposal.lines] != [_line(line) for line in lines]:
            proposal.lines = lines
        if proposal.status == ProposalStatus.ACCEPTED and before != _content(proposal):
            proposal.status = ProposalStatus.CHANGED
    db.flush()
    return proposal


def find_open(
    db: Session, books_id: uuid.UUID, proposal_id: uuid.UUID
) -> AccountingProposal | None:
    """Loads a proposal that still waits, to fill in its entry.

    :param db: Database session.
    :param books_id: The books.
    :param proposal_id: Id of the proposal.
    :return: The proposal with its lines, ``None`` when it is done or not of this club.
    """
    return db.scalar(
        select(AccountingProposal).where(
            AccountingProposal.id == proposal_id,
            AccountingProposal.books_id == books_id,
            AccountingProposal.status == ProposalStatus.OPEN,
        )
    )


def lock_proposal(
    db: Session,
    books_id: uuid.UUID,
    proposal_id: uuid.UUID,
    *states: ProposalStatus,
    version: int | None = None,
) -> AccountingProposal:
    """Locks the books and loads a proposal for a decision.

    :param db: Database session.
    :param books_id: The books.
    :param proposal_id: Id of the proposal.
    :param states: States the decision is possible in.
    :param version: Change number the decision was made on.
    :return: The proposal, freshly read.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When somebody else has decided or the source has changed meanwhile.
    """
    lock_books(db, books_id)
    proposal = db.scalar(
        select(AccountingProposal)
        .where(AccountingProposal.id == proposal_id, AccountingProposal.books_id == books_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if proposal is None:
        raise UnknownObjectError
    if proposal.status not in states:
        raise AccountingError(
            _("Dieser Vorschlag ist schon erledigt."), 409, api_code="already_done"
        )
    if version is not None and version != proposal.change_seq:
        raise AccountingError(
            _("Der Vorschlag hat sich inzwischen geändert. Bitte sieh ihn dir noch einmal an."),
            409,
            api_code="version_conflict",
        )
    return proposal


def _decide(
    db: Session,
    proposal: AccountingProposal,
    status: ProposalStatus,
    user: User | None,
    entry: AccountingEntry | None = None,
    reason: str = "",
) -> AccountingProposal:
    """Stores a decision with who made it and when.

    :param db: Database session.
    :param proposal: The locked proposal.
    :param status: The new state.
    :param user: Who decides.
    :param entry: The entry it belongs to from now on.
    :param reason: Why it is rejected.
    :return: The proposal, flushed.
    """
    proposal.status, proposal.reason = status, reason
    proposal.entry_id = entry.id if entry else None
    proposal.decided_at, proposal.decided_by_id = utc_now(), user.id if user else None
    db.flush()
    expense_state.follow(db, proposal)
    return proposal


def accept(
    db: Session,
    books_id: uuid.UUID,
    proposal_id: uuid.UUID,
    entry: AccountingEntry,
    user: User | None = None,
    version: int | None = None,
) -> AccountingProposal:
    """Marks a proposal as done by an entry.

    :param db: Database session.
    :param books_id: The books.
    :param proposal_id: Id of the proposal.
    :param entry: The entry made from it.
    :param user: Who made the entry.
    :param version: Change number the form of the entry was filled from. When the source has changed
        since, the entry has the old values and the proposal is marked as changed at once.
    :return: The proposal, flushed.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When it is not open any more or a claim is more than the entry holds.
    """
    proposal = lock_proposal(db, books_id, proposal_id, ProposalStatus.OPEN)
    if proposal.source_kind == expense_state.EXPENSE_KIND:
        _check_reimburses(db, proposal, entry, "amount")
    current = version is None or version == proposal.change_seq
    status = ProposalStatus.ACCEPTED if current else ProposalStatus.CHANGED
    return _decide(db, proposal, status, user, entry)


def reject(
    db: Session,
    books_id: uuid.UUID,
    proposal_id: uuid.UUID,
    reason: str,
    user: User | None = None,
    version: int | None = None,
) -> AccountingProposal:
    """Rejects a proposal; it stays rejected, whatever happens to its source.

    :param db: Database session.
    :param books_id: The books.
    :param proposal_id: Id of the proposal.
    :param reason: Why, for whoever asks later.
    :param user: Who rejects it.
    :param version: Change number the page showed.
    :return: The proposal, flushed.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: Without a reason, with one that is too long or when it is not open.
    """
    reason = reason.strip()
    if not reason:
        raise AccountingError(_("Bitte gib an, warum du ablehnst."), field="reason")
    if len(reason) > MAX_REASON:
        raise AccountingError(
            _("Der Text darf höchstens %(max)s Zeichen lang sein.") % {"max": MAX_REASON},
            field="reason",
        )
    proposal = lock_proposal(db, books_id, proposal_id, ProposalStatus.OPEN, version=version)
    if proposal.source_kind == expense_state.EXPENSE_KIND:
        # The member has to hear of it, and the claim would still be waiting for its money
        raise AccountingError(_("Lehne die Auslage selbst ab, nicht ihren Vorschlag."), 409)
    return _decide(db, proposal, ProposalStatus.REJECTED, user, reason=reason)


def reopen(
    db: Session, books_id: uuid.UUID, proposal_id: uuid.UUID, user: User | None = None
) -> AccountingProposal:
    """Takes a rejection back.

    :param db: Database session.
    :param books_id: The books.
    :param proposal_id: Id of the proposal.
    :param user: Who does it.
    :return: The proposal, flushed.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When it is not rejected.
    """
    proposal = lock_proposal(db, books_id, proposal_id, ProposalStatus.REJECTED)
    return _decide(db, proposal, ProposalStatus.OPEN, user)


def _add_receipt(
    db: Session, group: Group, proposal: AccountingProposal, entry: AccountingEntry
) -> None:
    """Links the receipt of a proposal to its entry.

    :param db: Database session with the books locked.
    :param group: Leading group.
    :param proposal: The proposal.
    :param entry: The entry.
    :raises AccountingError: When the entry does not take one, e.g. because it is locked.
    """
    document = db.get(AccountingDocument, proposal.document_id) if proposal.document_id else None
    if document is not None:
        documents.link_document(db, group, entry, document)


def _check_reimburses(
    db: Session, proposal: AccountingProposal, entry: AccountingEntry, field: str
) -> None:
    """Checks that an entry is big enough to pay a claim back, next to the others it paid.

    A purchase may share an invoice and differ. For a claim the member gets told that the money is
    there, so a smaller entry is a slip (#1059).

    :param db: Database session with the books locked.
    :param proposal: The proposal of the claim.
    :param entry: The entry chosen for it.
    :param field: Form field for the message.
    :raises AccountingError: When the money goes the other way or is less than its claims.
    """
    if entry.direction != proposal.direction:
        raise AccountingError(
            _("Diese Buchung passt nicht: Das Geld geht in die andere Richtung."),
            field="direction",
        )
    rest = max(entry.amount - claims_paid_by(db, entry, proposal.id), Decimal(0))
    if proposal.amount > rest:
        raise AccountingError(
            _("Diese Buchung reicht nicht: Frei sind %(rest)s, die Auslage beträgt %(amount)s.")
            % {"rest": format_money(rest), "amount": format_money(proposal.amount)},
            field=field,
        )


def link(
    db: Session,
    group: Group,
    proposal_id: uuid.UUID,
    entry: AccountingEntry,
    user: User | None = None,
    *,
    attach: bool = True,
    version: int | None = None,
) -> AccountingProposal:
    """Says that a purchase is in the books already, e.g. five score sets of one invoice.

    :param db: Database session.
    :param group: Leading group.
    :param proposal_id: Id of the open proposal.
    :param entry: Entry of the books.
    :param user: Who links them.
    :param attach: Adds the receipt of the proposal to the entry when it still takes one.
    :param version: Change number the page showed.
    :return: The proposal, flushed.
    :raises UnknownObjectError: When the club lacks the proposal.
    :raises AccountingError: When it is not open, the entry is reversed, the money of the entry
        goes the other way or is too little for a claim.
    """
    proposal = lock_proposal(db, group.books_id, proposal_id, ProposalStatus.OPEN, version=version)
    entry = lock_entry(db, group, entry)
    check_not_reversed(db, entry)
    if entry.direction != proposal.direction:
        raise AccountingError(
            _("Diese Buchung passt nicht: Das Geld geht in die andere Richtung."),
            field="entry_id",
        )
    if proposal.source_kind == expense_state.EXPENSE_KIND:
        _check_reimburses(db, proposal, entry, "entry_id")
    _decide(db, proposal, ProposalStatus.ACCEPTED, user, entry)
    if attach and takes_receipts(db, entry):
        _add_receipt(db, group, proposal, entry)
    return proposal


def takes_receipts(db: Session, entry: AccountingEntry) -> bool:
    """Tells whether a receipt can still be added to an entry.

    :param db: Database session.
    :param entry: The entry.
    :return: ``False`` for one that is locked, reversed or in a closed year.
    """
    try:
        check_open(db, entry)
        check_not_reversed(db, entry)
    except AccountingError:
        return False
    return True


def confirm(
    db: Session,
    group: Group,
    proposal_id: uuid.UUID,
    user: User | None = None,
    *,
    attach: bool = False,
    version: int | None = None,
) -> AccountingProposal:
    """Says that somebody has looked at a change of the source; the entry stays as it is.

    :param db: Database session.
    :param group: Leading group.
    :param proposal_id: Id of a changed proposal.
    :param user: Who looked.
    :param attach: Adds the receipt the source has now to the entry.
    :param version: Change number the page showed; the source may have changed again.
    :return: The proposal, flushed.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When it is not changed or the entry takes no receipt any more.
    """
    proposal = lock_proposal(
        db, group.books_id, proposal_id, ProposalStatus.CHANGED, version=version
    )
    entry = db.get(AccountingEntry, proposal.entry_id) if proposal.entry_id else None
    if attach and entry is not None:
        _add_receipt(db, group, proposal, entry)
    return _decide(db, proposal, ProposalStatus.ACCEPTED, user, entry)


def withdraw(db: Session, books_id: uuid.UUID, source_kind: str, source_id: uuid.UUID) -> None:
    """Takes a proposal back because its source is gone.

    An open or rejected one is deleted. One that led to an entry is marked ``changed``: the books
    stay as they are, the treasurer decides. Once is enough, a confirmed one stays confirmed.

    :param db: Database session.
    :param books_id: The books.
    :param source_kind: Kind of the source object.
    :param source_id: Its id.
    """
    lock_books(db, books_id)
    proposal = db.scalar(
        select(AccountingProposal)
        .where(
            AccountingProposal.books_id == books_id,
            AccountingProposal.source_kind == source_kind,
            AccountingProposal.source_id == source_id,
        )
        .with_for_update()
    )
    if proposal is None:
        return
    if proposal.status in (ProposalStatus.OPEN, ProposalStatus.REJECTED):
        db.delete(proposal)
    elif not proposal.withdrawn:
        proposal.status, proposal.withdrawn = ProposalStatus.CHANGED, True
    db.flush()
