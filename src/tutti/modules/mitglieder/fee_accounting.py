# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fee runs as a source for the bookkeeping (#720).

The bank credits all direct debits of a run in one sum, so a closed run proposes one entry of that
sum, split by fee kind, on the usual ledger account of the membership fees. The amount stays what
was collected: a debit that comes back is a transaction of its own on the statement. Fees paid by
transfer or in cash are booked from the statement or the cash book like any other money. The run
belongs to the club, not to a group; the group it was made in only names the cost center. A run for
a further legal entity goes into its books (#1391). The module knows nothing of the books, see
``tutti.accounting_sources``.
"""

import uuid
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.accounting_sources.kinds import AccountingSource, SourceFacts, SourceLine, Touch
from tutti.accounting_sources.rows import matters
from tutti.i18n import _l
from tutti.models import (
    FeeRunStatus,
    Group,
    RegisterFeeCharge,
    RegisterFeeDebit,
    RegisterFeeDebitCharge,
    RegisterFeeRun,
)
from tutti.modules.mitglieder.access import FEES

FEE_RUN_KIND = "mitglieder.fee_run"
FIELDS = ("status", "group_id", "title")


def _groups_of(db: Session, account_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
    """Finds a group of each club, for a run whose own one is gone.

    :param db: Session, maybe in the middle of a flush; so it asks the connection.
    :param account_ids: The clubs.
    :return: Id of the oldest group by club, before others one with the books of the club itself.
    """
    found: dict[uuid.UUID, uuid.UUID] = {}
    for account_id, group_id in db.connection().execute(
        select(Group.account_id, Group.id)
        .where(Group.account_id.in_(account_ids))
        .order_by(Group.accounting_books_id.is_(None), Group.created_at.desc(), Group.id)
    ):
        found[account_id] = group_id
    return found


def _touched(session: Session, row: object) -> Iterable[Touch]:
    """Notes a run that is closed or taken back.

    :param session: Session being flushed.
    :param row: A run.
    :return: The run; a draft is no source.
    """
    assert isinstance(row, RegisterFeeRun)
    if row.status == FeeRunStatus.DRAFT or not matters(session, row, FIELDS):
        return ()
    group_id = row.group_id or _groups_of(session, [row.account_id]).get(row.account_id)
    return (Touch(group_id, row.id, row.books_id),) if group_id else ()


def _lines(
    db: Session, runs: Mapping[uuid.UUID, RegisterFeeRun]
) -> dict[uuid.UUID, tuple[SourceLine, ...]]:
    """Splits what runs collected by fee kind.

    :param db: Database session.
    :param runs: Runs by id.
    :return: Parts by run, which add up to its sum.
    """
    link, charge, debit = RegisterFeeDebitCharge, RegisterFeeCharge, RegisterFeeDebit
    sums: dict[uuid.UUID, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    # Also links of debits that came back: the bank credited the whole sum first
    for run_id, title, amount in db.execute(
        select(debit.run_id, charge.title, charge.amount)
        .join(link, link.debit_id == debit.id)
        .join(charge, charge.id == link.charge_id)
        .where(debit.run_id.in_(runs))
    ).tuples():
        sums[run_id][title] += amount
    return {
        run_id: tuple(
            SourceLine(amount=amount, text=title, usual=True)
            for title, amount in sorted(parts.items())
        )
        for run_id, parts in sums.items()
        if sum(parts.values()) == runs[run_id].debit_total
    }


def _load(db: Session, ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, SourceFacts]:
    """Reads what runs collected.

    :param db: Database session.
    :param ids: Their ids.
    :return: Facts by id; without an amount unless the run is closed and has a file.
    """
    runs = {
        run.id: run for run in db.scalars(select(RegisterFeeRun).where(RegisterFeeRun.id.in_(ids)))
    }
    groups, lines = _groups_of(db, {run.account_id for run in runs.values()}), _lines(db, runs)
    found = {}
    for run in runs.values():
        group_id = run.group_id or groups.get(run.account_id)
        if group_id is None:
            continue
        booked = run.status == FeeRunStatus.CLOSED and bool(run.debit_total)
        found[run.id] = SourceFacts(
            id=run.id,
            group_id=group_id,
            title=run.title,
            path=f"/register/fee-runs/{run.id}",
            amount=run.debit_total if booked else None,
            occurred_on=run.collect_on,
            reference=run.reference or "",
            income=True,
            lines=lines.get(run.id, ()) if booked else (),
            books_id=run.books_id,
        )
    return found


def _find(
    db: Session, group_ids: Collection[uuid.UUID], first: date, last: date
) -> Collection[uuid.UUID]:
    """Finds the closed runs whose money came in a period.

    :param db: Database session.
    :param group_ids: Groups of the club that have the module on, whatever their books.
    :param first: First day.
    :param last: Last day.
    :return: Their ids.
    """
    clubs = select(Group.account_id).where(Group.id.in_(group_ids))
    return set(
        db.scalars(
            select(RegisterFeeRun.id).where(
                RegisterFeeRun.account_id.in_(clubs),
                RegisterFeeRun.status == FeeRunStatus.CLOSED,
                RegisterFeeRun.debit_total > 0,
                RegisterFeeRun.collect_on.between(first, last),
            )
        )
    )


SOURCES = (
    AccountingSource(
        kind=FEE_RUN_KIND,
        topic="membership_fee",
        label=_l("Beitragslauf"),
        permission=FEES,
        read_permission=FEES,
        models=(RegisterFeeRun,),
        touched=_touched,
        load=_load,
        find=_find,
        of_account=True,
    ),
)
