# SPDX-License-Identifier: AGPL-3.0-or-later
"""The cash registers of events as a source for the bookkeeping (#698).

A closed register proposes one entry: what it brought, split into its kinds of income, with the
expenses paid out of it as negative lines and the project as cost center. The stored sheet of the
register, with the receipts of the expenses behind it, is the receipt. The day is that of the last
count. A register that paid out more than it took in proposes an expense instead; one that came out
even has nothing to book. The module knows nothing of the books, see ``tutti.accounting_sources``.
"""

import uuid
from collections.abc import Collection, Iterable, Mapping
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from tutti.accounting_sources.kinds import (
    AccountingSource,
    SourceFacts,
    SourceFile,
    SourceLine,
    Touch,
)
from tutti.accounting_sources.rows import is_new, matters, values_around
from tutti.clock import to_local
from tutti.i18n import _l
from tutti.models import (
    CashRegisterStatus,
    PlanningAttachment,
    PlanningCashCount,
    PlanningCashRegister,
    PlanningProject,
)
from tutti.modules.organisation.access import CASH
from tutti.modules.organisation.cash_figures import final_count, result_of, shares
from tutti.modules.organisation.documents import file_key

CASH_SOURCE = "organisation.cash_register"
# Counts, expenses and lines change only while a register is open, when it is no source yet
FIELDS = ("group_id", "status", "protocol_id")


def _touched(session: Session, row: object) -> Iterable[Touch]:
    """Notes a register that is closed, opened again or deleted.

    :param session: Session being flushed.
    :param row: A register.
    :return: The register, for the group before and after.
    """
    assert isinstance(row, PlanningCashRegister)
    if not matters(session, row, FIELDS):
        return []
    source = row if is_new(row) else row.id
    return [Touch(group_id, source) for group_id in values_around(row, "group_id")]


def _lines(register: PlanningCashRegister, sign: int) -> tuple[SourceLine, ...]:
    """Lists income and expenses of a register as parts of its entry.

    :param register: The closed register.
    :param sign: 1 when the register brought money, -1 when it cost some.
    :return: Parts without those of nothing.
    """
    income = [
        SourceLine(
            amount=sign * share,
            text=line.text,
            ledger_account_id=line.ledger_account_id,
            sphere=line.sphere.value if line.sphere else "",
            tax_key=line.tax_key.value if line.tax_key else "",
            usual=True,
        )
        for line, share in zip(register.lines, shares(register), strict=True)
        if share
    ]
    paid = [SourceLine(amount=-sign * each.amount, text=each.text) for each in register.expenses]
    return (*income, *paid)


def _load(db: Session, ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, SourceFacts]:
    """Reads what registers brought.

    :param db: Database session.
    :param ids: Their ids.
    :return: Facts by id; an open register has no amount.
    """
    rows = db.execute(
        select(PlanningCashRegister, PlanningProject.name, PlanningAttachment)
        .join(PlanningProject, PlanningProject.id == PlanningCashRegister.project_id)
        .outerjoin(PlanningAttachment, PlanningAttachment.id == PlanningCashRegister.protocol_id)
        .where(PlanningCashRegister.id.in_(ids))
        .options(
            selectinload(PlanningCashRegister.lines),
            selectinload(PlanningCashRegister.counts),
            selectinload(PlanningCashRegister.expenses),
        )
        .execution_options(populate_existing=True)
    ).tuples()
    found = {}
    for register, project, sheet in rows:
        end, earned = final_count(register), result_of(register).earned
        booked = register.status == CashRegisterStatus.CLOSED and end is not None and earned != 0
        found[register.id] = SourceFacts(
            id=register.id,
            group_id=register.group_id,
            title=f"{register.name} · {project}",
            path=f"/organisation/cash-registers/{register.id}",
            amount=abs(earned) if booked else None,
            occurred_on=to_local(end.counted_at).date() if end is not None else None,
            file=SourceFile(file_key(sheet), sheet.filename, sheet.content_type)
            if sheet is not None
            else None,
            income=earned > 0,
            lines=_lines(register, 1 if earned > 0 else -1) if booked else (),
            money_account_id=register.money_account_id,
            project_id=register.project_id,
        )
    return found


def _find(
    db: Session, group_ids: Collection[uuid.UUID], first: date, last: date
) -> Collection[uuid.UUID]:
    """Finds the closed registers whose last count is in a period.

    :param db: Database session.
    :param group_ids: Groups that have the module on.
    :param first: First day.
    :param last: Last day.
    :return: Their ids.
    """
    rows = db.execute(
        select(PlanningCashRegister.id, PlanningCashCount.counted_at)
        .join(PlanningCashCount, PlanningCashCount.register_id == PlanningCashRegister.id)
        .where(
            PlanningCashRegister.group_id.in_(group_ids),
            PlanningCashRegister.status == CashRegisterStatus.CLOSED,
            PlanningCashCount.kind == "final",
        )
    ).tuples()
    return {register_id for register_id, moment in rows if first <= to_local(moment).date() <= last}


SOURCES = (
    AccountingSource(
        kind=CASH_SOURCE,
        topic="cash_desk",
        label=_l("Kassenabrechnung"),
        permission=CASH,
        read_permission=CASH,
        models=(PlanningCashRegister,),
        touched=_touched,
        load=_load,
        find=_find,
    ),
)
