# SPDX-License-Identifier: AGPL-3.0-or-later
"""What modules that spend money tell the bookkeeping, as the core sees it (#697).

A module names its sources in ``ModuleSpec.accounting_sources`` (a bought score set, an item, a
repair): which rows matter, what they cost and where the receipt lies. The bookkeeping announces an
``AccountingTarget`` and turns that into proposals for entries. The core brings both together when
a transaction commits (``watch.py``), so a purchase gets its proposal no matter whether it was
entered on a page, through the API, by an import or by an assistant.

This file imports nothing of the modules, so the module registry can use it.
"""

import uuid
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum

from sqlalchemy.orm import Session

from tutti.config import Settings


@dataclass(frozen=True)
class SourceFile:
    """The receipt of a source.

    :param key: Key in the file store.
    :param filename: Name of the upload.
    :param content_type: Media type.
    """

    key: str
    filename: str
    content_type: str


@dataclass(frozen=True)
class SourceLine:
    """A part of a source that is booked on its own, e.g. the drinks of a cash register (#698).

    :param amount: Euros, negative for a part that runs against the direction of the source.
    :param text: What it is.
    :param ledger_account_id: Suggested ledger account; one of another club is left out.
    :param sphere: Suggested tax area, a value of ``Sphere``.
    :param tax_key: Suggested tax key, a value of ``TaxKey``.
    :param usual: Whether the usual ledger account of the topic stands in for a missing one.
    """

    amount: Decimal
    text: str = ""
    ledger_account_id: uuid.UUID | None = None
    sphere: str = ""
    tax_key: str = ""
    usual: bool = False


@dataclass(frozen=True)
class SourceFacts:
    """What a source costs or brings right now.

    :param id: Id of the source object.
    :param group_id: Group it belongs to, becomes the cost center.
    :param title: What was bought or repaired, without words of the interface: it is stored.
    :param path: Page of the source below ``/g/{slug}``.
    :param amount: Euros with cents, ``None`` when nothing is known (yet).
    :param occurred_on: Day of the purchase, ``None`` when unknown.
    :param counterparty: Shop or company.
    :param reference: Number of the invoice.
    :param file: The receipt, ``None`` without one.
    :param income: Whether the club got the money instead of spending it.
    :param lines: Parts that add up to the amount; without any the whole amount is one line on the
        usual ledger account of the topic.
    :param money_account_id: Money account the money went to, when the source knows it.
    :param project_id: Project it belongs to; its cost center wins over that of the group.
    :param cost_center_id: Cost center the source names itself, wins over both.
    :param document_date: Day of the receipt when it is not ``occurred_on``.
    :param books_id: Books the source itself belongs to, whatever group it names: the fees of a
        friends' association are collected in the card index of the club (#1391). Without it the
        books of the group count.
    """

    id: uuid.UUID
    group_id: uuid.UUID
    title: str
    path: str
    amount: Decimal | None = None
    occurred_on: date | None = None
    counterparty: str = ""
    reference: str = ""
    file: SourceFile | None = None
    income: bool = False
    lines: tuple[SourceLine, ...] = ()
    money_account_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    cost_center_id: uuid.UUID | None = None
    document_date: date | None = None
    books_id: uuid.UUID | None = None


@dataclass(frozen=True)
class Touch:
    """A source that a flush changes.

    :param group_id: Group it belongs to.
    :param source: Its id, or the new object itself, whose id is only known after the flush.
    :param books_id: Books the source itself belongs to, those of the group without it.
    """

    group_id: uuid.UUID
    source: object
    books_id: uuid.UUID | None = None


@dataclass(frozen=True)
class AccountingSource:
    """One kind of object a module spends money on.

    :param kind: Stored kind, ``<module>.<object>`` (``noten.score_set``).
    :param topic: What it is for the bookkeeping, a value of ``ProposalTopic``.
    :param label: German name of the event (``Notenkauf``).
    :param permission: Permission that lets a member edit the source; whoever may, sees what became
        of the proposal.
    :param read_permission: Permission that lets a member open its page.
    :param models: Classes whose rows matter, the source itself or its attachments.
    :param touched: Tells which sources a row of a flush changes; only when something changed that
        matters for the books.
    :param load: Looks up sources by id, whatever their group; one that is gone is left out.
    :param find: Ids of the sources of some groups with an amount and a day in a period.
    :param of_account: Whether the sources belong to the club and not to a group: they and their
        proposals stay when a group moves to another account or gets other books, and every group
        with the same books shows their state. One that names its books itself is found and shown
        in the whole account.
    """

    kind: str
    topic: str
    label: str
    permission: str
    read_permission: str
    models: tuple[type, ...]
    touched: Callable[[Session, object], Iterable[Touch]]
    load: Callable[[Session, Collection[uuid.UUID]], Mapping[uuid.UUID, SourceFacts]]
    find: Callable[[Session, Collection[uuid.UUID], date, date], Collection[uuid.UUID]]
    of_account: bool = False


class SourceStatus(StrEnum):
    """What became of a purchase in the books, as its own page shows it."""

    # Nothing known: too old, no amount or no day
    NONE = "none"
    OPEN = "open"
    BOOKED = "booked"
    REJECTED = "rejected"


@dataclass(frozen=True)
class SourceState:
    """What became of a source in the books.

    :param status: The state.
    :param booked_on: Day of the entry.
    :param number: Number of the entry (``2027-14``).
    :param entry_id: Its id.
    :param proposal_id: Id of the proposal.
    :param reason: Why the proposal was rejected.
    """

    status: SourceStatus
    booked_on: date | None = None
    number: str = ""
    entry_id: uuid.UUID | None = None
    proposal_id: uuid.UUID | None = None
    reason: str = ""


@dataclass(frozen=True)
class LedgerChoice:
    """A ledger account another module may suggest for income.

    :param label: Number and name (``42052 Festbetrieb``).
    """

    id: uuid.UUID
    label: str


@dataclass(frozen=True)
class MoneyChoice:
    """A money account another module may name."""

    id: uuid.UUID
    label: str


@dataclass(frozen=True)
class KeyChoice:
    """A tax area or a tax key with its German name.

    :param key: Stored value.
    """

    key: str
    label: str


@dataclass(frozen=True)
class BookingChoices:
    """What another module may suggest for the income it proposes (#698): names, never figures."""

    ledgers: tuple[LedgerChoice, ...] = ()
    money_accounts: tuple[MoneyChoice, ...] = ()
    spheres: tuple[KeyChoice, ...] = ()
    tax_keys: tuple[KeyChoice, ...] = ()


@dataclass(frozen=True)
class IncomingPayment:
    """Money on the statement of the bank, for a module that waits for payments (#720).

    :param id: Id of the transaction.
    :param booked_on: Day it came.
    :param amount: Euros, more than zero.
    :param counterparty: Who paid, as the bank says.
    :param purpose: Purpose.
    """

    id: uuid.UUID
    booked_on: date
    amount: Decimal
    counterparty: str
    purpose: str


@dataclass(frozen=True)
class AccountingTarget:
    """What the bookkeeping does with the sources; all of it flushes and never commits.

    :param permission: Permission in the leading group that lets a member see entries.
    :param keeping: Names those of the books given that anybody ever kept, the others have
        nothing to do with purchases. Called while a flush runs, so it only reads.
    :param lock: Locks some books, right before the transaction commits.
    :param keep: Saves receipts whose file goes or moves with this transaction. An error stops the
        transaction, a receipt of the books must not get lost.
    :param sync: Creates, updates or takes back the proposals of sources and returns how many
        failed; those are logged and do not hold up the others.
    :param leave: Takes back what a group proposed, before it moves to another account.
    :param states: What became of sources, by id; one without a proposal is left out. Without books
        whichever ones it was proposed in count.
    :param choices: What a source of income may suggest in some books.
    :param incoming: Money that came in from a day on, never with an IBAN.
    """

    permission: str
    keeping: Callable[[Session, Collection[uuid.UUID]], Collection[uuid.UUID]]
    lock: Callable[[Session, Collection[uuid.UUID]], None]
    keep: Callable[
        [
            Session,
            Settings,
            AccountingSource,
            Collection[uuid.UUID],
            Mapping[uuid.UUID, SourceFacts],
        ],
        None,
    ]
    sync: Callable[
        [
            Session,
            Settings,
            AccountingSource,
            Collection[uuid.UUID],
            Mapping[uuid.UUID, SourceFacts],
        ],
        int,
    ]
    leave: Callable[[Session, uuid.UUID, uuid.UUID], object]
    states: Callable[
        [Session, uuid.UUID | None, str, Collection[uuid.UUID]], Mapping[uuid.UUID, SourceState]
    ]
    choices: Callable[[Session, uuid.UUID], BookingChoices]
    incoming: Callable[[Session, uuid.UUID, date | None], Sequence[IncomingPayment]]
