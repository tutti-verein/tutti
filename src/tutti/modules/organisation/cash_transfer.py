# SPDX-License-Identifier: AGPL-3.0-or-later
"""Cash registers in the account export and import (#698), a part of ``transfer.py``.

``register_data`` describes the registers of a project for ``export.json``, ``import_registers``
creates them again. Amounts travel as text, counts note by note. Tax area and tax key come along;
the ledger accounts and the money account of a register belong to the books, whose import gives
them back (#706, ``buchhaltung/transfer_import.py``). Accounts are not exported: who confirmed keeps
their name, without the link to an account.

A register arrives closed only when its figures still add up (end counted, income split
completely), otherwise it is open and somebody has to settle it again. The first of two
confirmations of an open register stays behind, because without the account nobody could tell that
the same person confirms twice. Receipts and sheets travel
with the documents of the project; ``link_file`` ties them to their expense or register again.

``transfer.py`` imports this file when it needs it, because the module registry loads that one
before the services of the registers can be imported.
"""

import uuid
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy.orm import Session

from tutti.history.service import jsonable
from tutti.i18n import _
from tutti.models import (
    CashCountKind,
    CashRegisterStatus,
    PlanningAttachment,
    PlanningCashConfirmation,
    PlanningCashCount,
    PlanningCashExpense,
    PlanningCashLine,
    PlanningCashPerson,
    PlanningCashRegister,
    PlanningProject,
    Sphere,
    TaxKey,
)
from tutti.models.base import utc_now
from tutti.modules.organisation import cash
from tutti.modules.organisation.cash_figures import CASH_KIND, final_count, result_of
from tutti.modules.organisation.service import PlanningError
from tutti.modules.organisation.transfer import (
    MAX_POSITION,
    _attempt,
    _entries,
    _id,
    _Import,
    _moment,
    _quoted,
    _rows_of,
    _text,
    _who,
    _whole,
)
from tutti.modules.organisation.value_checks import checked_amount, required_text

# Kind of expenses in ``objects``, so their receipts find them again
EXPENSE_KIND = "organisation.cash_expense"
# Kind of the kinds of income in ``objects``, for the drinks compared with one (#1005)
LINE_KIND = "organisation.cash_line"


def _people_data(people: list[PlanningCashPerson]) -> list[dict[str, Any]]:
    """Describes who is responsible or counted.

    :param people: The rows in their order.
    :return: One entry per person.
    """
    return [_who(each.membership_id, each.name) for each in people]


def register_data(db: Session, project: PlanningProject) -> list[dict[str, Any]]:
    """Describes the registers of a project with everything in them.

    :param db: Database session.
    :param project: The project.
    :return: JSON-compatible description of each register.
    """
    return [
        {
            "id": str(register.id),
            "name": register.name,
            "position": register.position,
            "area": _id(register.area_id),
            "status": register.status.value,
            "split_basis": register.split_basis,
            "closed_at": jsonable(register.closed_at),
            "created_at": jsonable(register.created_at),
            "people": _people_data(register.people),
            "lines": [
                {
                    "id": str(line.id),
                    "text": line.text,
                    "sphere": line.sphere.value if line.sphere else None,
                    "tax_key": line.tax_key.value if line.tax_key else None,
                    "amount": None if line.amount is None else str(line.amount),
                }
                for line in register.lines
            ],
            "counts": [
                {
                    "kind": count.kind.value,
                    "pieces": count.pieces,
                    "amount": str(count.amount),
                    "counted_at": jsonable(count.counted_at),
                    "note": count.note,
                    "people": _people_data(count.people),
                }
                for count in register.counts
            ],
            "expenses": [
                {
                    "id": str(expense.id),
                    "text": expense.text,
                    "amount": str(expense.amount),
                    "created_at": jsonable(expense.created_at),
                }
                for expense in register.expenses
            ],
            "confirmations": [
                {
                    "name": each.name,
                    "counted": each.counted,
                    "confirmed_at": jsonable(each.confirmed_at),
                }
                for each in register.confirmations
            ],
        }
        for register in _rows_of(
            db,
            PlanningCashRegister,
            PlanningCashRegister.project_id,
            project.id,
            PlanningCashRegister.position,
        )
    ]


def _money(value: Any) -> Decimal:
    """Reads an amount of the archive.

    :param value: The amount as text.
    :return: Euros; the service checks sign and size.
    :raises ValueError: For something that is no number.
    """
    if not isinstance(value, str) or len(value) > 20:
        raise ValueError(value)
    try:
        return Decimal(value)
    except InvalidOperation:
        raise ValueError(value) from None


def _people(run: _Import, data: dict[str, Any]) -> list[PlanningCashPerson]:
    """Creates the people of a register or count.

    :param run: The import of the group.
    :param data: The entry with ``people``.
    :return: New rows, not yet added.
    :raises PlanningError: For too many.
    """
    return cash._people(  # noqa: SLF001
        run.db, run.group, [run.person(each) for each in _entries(data, "people")], "people"
    )


def _count(run: _Import, data: dict[str, Any]) -> PlanningCashCount:
    """Creates a count.

    :param run: The import of the group.
    :param data: The count as exported.
    :return: The new count, not yet added.
    :raises PlanningError: When its sum differs from its notes and coins.
    :raises ValueError: For a broken value.
    """
    pieces = data.get("pieces") or {}
    if not isinstance(pieces, dict) or not all(type(each) is int for each in pieces.values()):
        raise ValueError(pieces)
    values = cash.CountValues(
        CashCountKind(str(data.get("kind"))),
        {int(value): number for value, number in pieces.items()},
        _money(data.get("amount")),
    )
    found, amount = cash._checked_pieces(values)  # noqa: SLF001
    return PlanningCashCount(
        id=uuid.uuid4(),
        group_id=run.group.id,
        kind=values.kind,
        pieces=found,
        amount=amount,
        counted_at=min(_moment(data.get("counted_at")) or utc_now(), utc_now()),
        note=_text(data.get("note"), cash.MAX_NOTE),
        people=_people(run, data),
    )


def _line(run: _Import, data: dict[str, Any], position: int) -> PlanningCashLine:
    """Creates a kind of income.

    :param run: The import of the group.
    :param data: The line as exported.
    :param position: Its place, from 1.
    :return: The new line, not yet added.
    :raises PlanningError: Without a text or with a broken amount.
    """
    sphere, tax_key, amount = data.get("sphere"), data.get("tax_key"), data.get("amount")
    return PlanningCashLine(
        id=uuid.uuid4(),
        group_id=run.group.id,
        position=position,
        text=required_text(
            _text(data.get("text"), cash.MAX_NAME) or "", "lines", _("Bezeichnung"), cash.MAX_NAME
        ),
        sphere=Sphere(sphere) if sphere else None,
        tax_key=TaxKey(tax_key) if tax_key else None,
        amount=None if amount is None else checked_amount(_money(amount), "lines"),
    )


def _close(register: PlanningCashRegister, data: dict[str, Any]) -> None:
    """Closes an imported register like the original when its figures add up.

    :param register: The new register with lines, counts and expenses.
    :param data: The register as exported.
    :raises ValueError: For a broken confirmation.
    """
    amounts = [line.amount for line in register.lines]
    if (
        data.get("status") != CashRegisterStatus.CLOSED.value
        or final_count(register) is None
        or None in amounts
        or sum(amounts) != result_of(register).income
    ):
        if len(register.lines) == 1:
            register.lines[0].amount = None
        return
    register.status = CashRegisterStatus.CLOSED
    register.closed_at = min(_moment(data.get("closed_at")) or utc_now(), utc_now())
    register.confirmations = [
        PlanningCashConfirmation(
            group_id=register.group_id,
            name=_text(each.get("name"), 200) or "",
            counted=each.get("counted") is True,
            confirmed_at=min(_moment(each.get("confirmed_at")) or utc_now(), utc_now()),
        )
        for each in _entries(data, "confirmations")[: cash.MAX_COUNTS]
    ]


def _register(
    run: _Import, project: PlanningProject, data: dict[str, Any], areas: dict[str, uuid.UUID]
) -> tuple[PlanningCashRegister, dict[str, uuid.UUID]]:
    """Creates a register with its lines, counts and expenses.

    :param run: The import of the group.
    :param project: The new project.
    :param data: The register as exported.
    :param areas: New areas of the shift plan by their id in the export.
    :return: The register, added, and its new expenses by their id in the export.
    :raises PlanningError: When a value breaks a rule; a register with a wrong figure would be
        worse than none.
    """
    lines, counts, spent = (_entries(data, key) for key in ("lines", "counts", "expenses"))
    if (
        not 1 <= len(lines) <= cash.MAX_LINES
        or len(counts) > cash.MAX_COUNTS
        or len(spent) > cash.MAX_EXPENSES
    ):
        raise PlanningError(_("Die Kasse ist unvollständig oder zu groß."))
    register = PlanningCashRegister(
        id=uuid.uuid4(),
        group_id=run.group.id,
        project_id=project.id,
        name=required_text(
            _text(data.get("name"), cash.MAX_NAME) or "", "name", _("Name"), cash.MAX_NAME
        ),
        position=_whole(data.get("position"), 0, MAX_POSITION, 0),
        area_id=areas.get(str(data.get("area"))) if data.get("area") else None,
        split_basis=_text(data.get("split_basis"), cash.MAX_NOTE),
        status=CashRegisterStatus.OPEN,
        created_at=min(_moment(data.get("created_at")) or utc_now(), utc_now()),
        people=_people(run, data),
        lines=[_line(run, each, number) for number, each in enumerate(lines, start=1)],
        counts=[_count(run, each) for each in counts],
    )
    expenses = {}
    for each in spent:
        expense = PlanningCashExpense(
            id=uuid.uuid4(),
            group_id=run.group.id,
            text=required_text(
                _text(each.get("text"), cash.MAX_TEXT) or "",
                "text",
                _("Bezeichnung"),
                cash.MAX_TEXT,
            ),
            amount=checked_amount(_money(each.get("amount")), "amount", positive=True),
            created_at=min(_moment(each.get("created_at")) or utc_now(), utc_now()),
        )
        register.expenses.append(expense)
        expenses[str(each.get("id"))] = expense.id
    _close(register, data)
    run.db.add(register)
    return register, expenses


def import_registers(
    run: _Import,
    entry: dict[str, Any],
    project: PlanningProject,
    prefix: str,
    areas: dict[str, uuid.UUID],
) -> None:
    """Creates the registers of a project of the archive.

    :param run: The import of the group; ``objects`` gets the registers, for their history and
        files, their kinds of income and the expenses.
    :param entry: The project as written by the export.
    :param project: The new project.
    :param prefix: Start of every note, names the project.
    :param areas: New areas of the shift plan by their id in the export.
    """
    for data in _entries(entry, "cash_registers")[: cash.MAX_REGISTERS]:
        created = _attempt(
            run.db,
            run.notes,
            _("{prefix} Kasse {name}").format(prefix=prefix, name=_quoted(data.get("name"))),
            lambda data=data: _register(run, project, data, areas),
        )
        if created is None:
            continue
        register, expenses = created
        if data.get("id") is not None:
            run.objects[(CASH_KIND, str(data["id"]))] = register.id
        for old_line, line in zip(_entries(data, "lines"), register.lines, strict=True):
            if old_line.get("id") is not None:
                run.objects[(LINE_KIND, str(old_line["id"]))] = line.id
        for old, new in expenses.items():
            run.objects[(EXPENSE_KIND, old)] = new


def file_data(db: Session, document: PlanningAttachment) -> dict[str, str]:
    """Tells what a file of a register belongs to, for its entry among the documents.

    :param db: Database session.
    :param document: The file.
    :return: ``cash_register`` and, for a receipt, ``cash_expense``; empty for any other document.
    """
    if document.cash_register_id is None:
        return {}
    register = db.get_one(PlanningCashRegister, document.cash_register_id)
    owner = next((each for each in register.expenses if each.receipt_id == document.id), None)
    return {
        "cash_register": str(register.id),
        **({"cash_expense": str(owner.id)} if owner is not None else {}),
    }


def link_file(
    db: Session, register: PlanningCashRegister, document: PlanningAttachment, expense: Any
) -> None:
    """Ties an imported file to its expense, or to its register as the sheet.

    :param db: Database session.
    :param register: The new register.
    :param document: The new file.
    :param expense: New id of the expense, empty for the sheet of a closed register.
    :raises LookupError: When there is nothing the file belongs to.
    """
    if expense is None:
        if register.status != CashRegisterStatus.CLOSED or register.protocol_id is not None:
            raise LookupError(document.id)
        register.protocol_id = document.id
    else:
        owner = next((e for e in register.expenses if e.id == expense), None)
        if owner is None or owner.receipt_id is not None:
            raise LookupError(document.id)
        owner.receipt_id = document.id
    db.flush()
