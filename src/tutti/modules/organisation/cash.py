# SPDX-License-Identifier: AGPL-3.0-or-later
"""Cash registers of events (#698): the only place that writes them.

A project has registers (entrance, food, drinks). The money of a register is counted note by note:
the change at the start, what is taken out in between and what lies in it at the end. With the
expenses paid out of it that gives its income::

    income = taken out + end - change + expenses

- **Kinds of income.** A register has one or more lines (food, drinks) with ledger account, tax
  area and tax key as suggestions for the bookkeeping. The club counts one sum and splits it at the
  end; with a single line there is nothing to split.
- **Two people.** The register closes once two members have confirmed its figures in the app, at
  least one of whom had no part in counting: neither counted nor entered or corrected a count
  (decisions of 22.12.2026 and #1126).
  Every change before that takes the confirmations back, and ``version`` keeps somebody from
  confirming figures they have not seen.
  Closing stores the sheet as a PDF (``cash_pdf.py``). Changing something later means opening the
  register again, with a reason.
- **Who sees it.** ``organisation.kasse`` sees and sets up all registers. Whoever is responsible
  for one or counted it sees only that one, records counts and expenses and confirms (``may_see``).
  For everybody else a register does not exist.
- **Offline.** The app keeps the registers somebody may see (``visible_to``) with the planning
  (``sync.py``) and sends counts and expenses made without a network later. An id of its own
  (``client_id``) makes sending one again harmless (#706).
- **Bookkeeping.** All of this works without it. A closed register is an ``AccountingSource``
  (``accounting.py``), from which the treasurer gets one proposal.
- **Files.** Receipts and sheets are ``PlanningAttachment`` rows with ``cash_register_id``, so
  quota, export and clean-up treat them like documents; they never show among the documents.

Every function that writes locks the group and the register first (``_open``) and never commits.
"""

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import ColumnElement, false, func, or_, select, true, update
from sqlalchemy.orm import Session, selectinload

from tutti.access import GroupContext
from tutti.accounting_sources.service import BookingChoices, booking_choices
from tutti.clock import now
from tutti.config import Settings
from tutti.date_limits import check_days
from tutti.error_codes import coded
from tutti.file_cleanup import delete_after_commit
from tutti.filestore import FileStore, file_store
from tutti.history.service import record_event
from tutti.i18n import _, _l, format_money
from tutti.models import (
    AttachmentKind,
    CashCountKind,
    CashRegisterStatus,
    Group,
    ObjectEvent,
    PlanningAttachment,
    PlanningCashConfirmation,
    PlanningCashCount,
    PlanningCashExpense,
    PlanningCashLine,
    PlanningCashPerson,
    PlanningCashRegister,
    PlanningDrinkArticle,
    PlanningProject,
    PlanningShiftArea,
    Sphere,
    TaxKey,
)
from tutti.models.base import utc_now
from tutti.modules.organisation.access import CASH, OWN
from tutti.modules.organisation.cash_figures import (
    CASH_KIND,
    COUNT_LABELS,
    ZERO,
    CashResult,
    final_count,
    result_of,
    shares,
)
from tutti.modules.organisation.documents import add_document, file_key, preview_key
from tutti.modules.organisation.service import (
    OPEN_STATUSES,
    Person,
    PlanningError,
    member_choices,
    resolve_person,
)
from tutti.modules.organisation.value_checks import (
    checked_amount,
    lock_group,
    required_text,
    short_text,
)
from tutti.project_links.service import project_costs

# Notes and coins of the euro in cents, the largest first
DENOMINATIONS = (50000, 20000, 10000, 5000, 2000, 1000, 500, 200, 100, 50, 20, 10, 5, 2, 1)
NOTES = tuple(value for value in DENOMINATIONS if value >= 500)
# Pieces of one kind, amounts and rows that no festival reaches; more is a typing error
MAX_PIECES = 99_999
MAX_REGISTERS = 50
MAX_LINES = 12
MAX_COUNTS = 50
# With the kinds of income no more than an entry of the books has lines (50)
MAX_EXPENSES = 38
MAX_PEOPLE = 6
MAX_NAME = 100
MAX_TEXT = 200
MAX_NOTE = 300
# Members who confirm a register before it closes
CONFIRMATIONS = 2
# Clocks of phones may be a little ahead
CLOCK_SKEW = timedelta(minutes=10)

STATUS_LABELS = {
    CashRegisterStatus.OPEN: _l("Offen"),
    CashRegisterStatus.CLOSED: _l("Abgeschlossen"),
}


# --- Values -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class LineValues:
    """A kind of income of a register as entered.

    :param text: What it is ("Speisen").
    :param id: The line it changes, ``None`` for a new one.
    """

    text: str
    ledger_account_id: uuid.UUID | None = None
    sphere: Sphere | None = None
    tax_key: TaxKey | None = None
    id: uuid.UUID | None = None


@dataclass(frozen=True)
class RegisterValues:
    """A register as entered.

    :param name: Its name ("Kasse Essen").
    :param lines: Kinds of income, at least one; without any it gets one with its own name.
    :param people: Who is responsible.
    :param area_id: Area of the shift plan.
    :param money_account_id: Money account the income goes to.
    """

    name: str
    lines: Sequence[LineValues] = ()
    people: Sequence[Person] = ()
    area_id: uuid.UUID | None = None
    money_account_id: uuid.UUID | None = None


@dataclass(frozen=True)
class CountValues:
    """A count as entered.

    :param kind: Change, taken out or end.
    :param pieces: How many of each note and coin, by value in cents.
    :param amount: The sum, for the change without counting its pieces.
    :param counted_at: When, ``None`` for now.
    :param people: Who counted.
    """

    kind: CashCountKind
    pieces: Mapping[int, int] = field(default_factory=dict)
    amount: Decimal | None = None
    counted_at: datetime | None = None
    people: Sequence[Person] = ()
    note: str = ""


@dataclass(frozen=True)
class Upload:
    """A receipt as uploaded."""

    content: bytes
    filename: str | None


def missing(register: PlanningCashRegister) -> str:
    """Names what keeps a register from being confirmed.

    :param register: The register.
    :return: ``count`` without the count at the end, ``negative`` when less money was there than
        change went in, ``split`` when the lines do not add up to the income, or nothing.
    """
    if final_count(register) is None:
        return "count"
    income = result_of(register).income
    if income < 0:
        return "negative"
    split = shares(register)
    return "" if None not in split and sum(split) == income else "split"


def has_counted(db: Session, ctx: GroupContext, register: PlanningCashRegister) -> bool:
    """Tells whether the member asking had a part in counting what counts for the result.

    Preparing the change does not count. Whoever enters a count for others or corrects one had a
    hand in it as well (#1126); the corrections stand in the history of the register, because a
    count only keeps who entered it first. Somebody entered by name instead of being chosen from
    the members is recognised by it, else they could confirm as the one who did not count.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param register: The register.
    :return: Whether they are among those who took money out or counted the end, or entered or
        corrected one of these counts.
    """
    if not ctx.is_member:
        return False
    corrections = db.scalars(
        select(ObjectEvent.data).where(
            ObjectEvent.group_id == register.group_id,
            ObjectEvent.kind == CASH_KIND,
            ObjectEvent.object_id == register.id,
            ObjectEvent.event == "count_changed",
            ObjectEvent.actor_id == ctx.user.id,
        )
    )
    # A new note or time changes no figure and nobody who counted
    if any(each["changes"] and each["count"] != CashCountKind.FLOAT for each in corrections):
        return True
    name = ctx.user.display_name.strip().casefold()
    return any(
        count.created_by_id == ctx.user.id
        or any(
            person.membership_id == ctx.membership.id
            or (person.membership_id is None and person.name.strip().casefold() == name)
            for person in count.people
        )
        for count in register.counts
        if count.kind != CashCountKind.FLOAT
    )


# --- Who may see what ---------------------------------------------------------------------------


def may_manage(ctx: GroupContext) -> bool:
    """Tells whether the member asking sets up registers and sees all of them.

    :param ctx: Group context of the request.
    :return: Whether they hold ``organisation.kasse``.
    """
    return ctx.can(CASH)


def _works_at(ctx: GroupContext, register: PlanningCashRegister) -> bool:
    """Tells whether the member asking is responsible for a register or counted it.

    :param ctx: Group context of the request.
    :param register: The register.
    :return: Whether they do.
    """
    if not ctx.is_member or not ctx.can(OWN):
        return False
    people = [*register.people, *(each for count in register.counts for each in count.people)]
    return any(person.membership_id == ctx.membership.id for person in people)


def may_see(ctx: GroupContext, register: PlanningCashRegister) -> bool:
    """Tells whether the member asking sees a register, records in it and confirms it.

    :param ctx: Group context of the request.
    :param register: The register, of the group of the request.
    :return: Whether they do.
    """
    return may_manage(ctx) or _works_at(ctx, register)


def _working_at(ctx: GroupContext) -> ColumnElement[bool]:
    """Builds the condition for the registers the member asking is responsible for or counted.

    :param ctx: Group context of a member of the group.
    :return: A condition on ``PlanningCashRegister``.
    """
    person, mine = PlanningCashPerson, ctx.membership.id
    counted = (
        select(PlanningCashCount.register_id)
        .join(person, person.count_id == PlanningCashCount.id)
        .where(person.membership_id == mine)
    )
    responsible = select(person.register_id).where(
        person.membership_id == mine, person.register_id.is_not(None)
    )
    return or_(PlanningCashRegister.id.in_(responsible), PlanningCashRegister.id.in_(counted))


def visible_to(ctx: GroupContext) -> ColumnElement[bool]:
    """Builds the condition for the registers the member asking may see, as ``may_see`` tells.

    :param ctx: Group context of the request.
    :return: A condition on ``PlanningCashRegister``.
    """
    if may_manage(ctx):
        return true()
    return _working_at(ctx) if ctx.is_member and ctx.can(OWN) else false()


# --- Loading ------------------------------------------------------------------------------------

REGISTER_PARTS = (
    selectinload(PlanningCashRegister.lines),
    selectinload(PlanningCashRegister.counts).selectinload(PlanningCashCount.people),
    selectinload(PlanningCashRegister.expenses),
    selectinload(PlanningCashRegister.people),
    selectinload(PlanningCashRegister.confirmations),
)


def register_for(db: Session, ctx: GroupContext, register_id: uuid.UUID) -> PlanningCashRegister:
    """Loads a register the member asking may see.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param register_id: Its id.
    :return: The register with its parts.
    :raises LookupError: For one of another group or one that is none of their business.
    """
    register = db.scalar(
        select(PlanningCashRegister)
        .where(
            PlanningCashRegister.id == register_id, PlanningCashRegister.group_id == ctx.group.id
        )
        .options(*REGISTER_PARTS)
    )
    if register is None or not may_see(ctx, register):
        raise LookupError(register_id)
    return register


def registers_of(
    db: Session, ctx: GroupContext, project: PlanningProject
) -> list[PlanningCashRegister]:
    """Lists the registers of a project the member asking may see.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param project: The project, of the group of the request.
    :return: Registers in their order.
    """
    rows = db.scalars(
        select(PlanningCashRegister)
        .where(PlanningCashRegister.project_id == project.id)
        .order_by(PlanningCashRegister.position, PlanningCashRegister.name)
        .options(*REGISTER_PARTS)
    )
    return [register for register in rows if may_see(ctx, register)]


def my_registers(db: Session, ctx: GroupContext) -> list[tuple[PlanningCashRegister, str]]:
    """Lists the open registers the member asking works at, for "Meine Aufgaben".

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: Registers of projects that are not over with the name of the project.
    """
    if not ctx.is_member:
        return []
    return list(
        db.execute(
            select(PlanningCashRegister, PlanningProject.name)
            .join(PlanningProject, PlanningProject.id == PlanningCashRegister.project_id)
            .where(
                PlanningCashRegister.group_id == ctx.group.id,
                PlanningCashRegister.status == CashRegisterStatus.OPEN,
                PlanningProject.status.in_(OPEN_STATUSES),
                _working_at(ctx),
            )
            .order_by(PlanningProject.name, PlanningCashRegister.position)
        )
        .tuples()
        .all()
    )


def people_choices(
    db: Session, ctx: GroupContext, register: PlanningCashRegister | None = None
) -> list[tuple[uuid.UUID, str]]:
    """Lists the members to choose from as responsible or counting.

    Only who sets up registers sees all members of the group; whoever is responsible for one finds
    themselves and those already named in it, and may write any other name.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param register: The register, ``None`` for a new one.
    :return: Membership and name, by name.
    """
    members = member_choices(db, ctx.group)
    if may_manage(ctx):
        return members
    known = {ctx.membership.id} if ctx.is_member else set()
    if register is not None:
        people = [*register.people, *(each for count in register.counts for each in count.people)]
        known |= {person.membership_id for person in people if person.membership_id is not None}
    return [choice for choice in members if choice[0] in known]


def _lock(db: Session, register: PlanningCashRegister) -> PlanningCashRegister:
    """Locks a register and reads it again with everything in it.

    :param db: Database session.
    :param register: The register as loaded by the route.
    :return: The same object, as it is now.
    :raises LookupError: When it was deleted meanwhile.
    """
    lock_group(db, register.group_id)
    found = db.scalar(
        select(PlanningCashRegister)
        .where(PlanningCashRegister.id == register.id)
        .options(*REGISTER_PARTS)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if found is None:
        raise LookupError(register.id)
    return found


def _open(db: Session, register: PlanningCashRegister, version: int | None = None) -> None:
    """Locks a register for a change; the confirmations so far no longer hold.

    :param db: Database session.
    :param register: The register.
    :param version: Version the change was made on, ``None`` when it does not matter.
    :raises PlanningError: When it is closed or somebody else changed it.
    :raises LookupError: When it was deleted meanwhile.
    """
    _lock(db, register)
    if register.status == CashRegisterStatus.CLOSED:
        raise coded(
            PlanningError(
                _("Die Kasse ist abgeschlossen. Zum Ändern muss sie wieder geöffnet werden.")
            ),
            "closed",
        )
    _check_version(register, version)
    register.version += 1
    register.confirmations = []


def _check_version(register: PlanningCashRegister, version: int | None) -> None:
    """Checks that somebody decides on the figures as they are.

    :param register: The locked register.
    :param version: Version they saw.
    :raises PlanningError: When it changed since.
    """
    if version is not None and version != register.version:
        raise coded(
            PlanningError(
                _(
                    "Die Kasse hat sich inzwischen geändert. Bitte sieh dir die "
                    "Zahlen noch einmal an."
                ),
                "version",
            ),
            "version_conflict",
        )


def _event(
    db: Session,
    register: PlanningCashRegister,
    event: str,
    note: str | None = None,
    **data: Any,
) -> None:
    """Notes a change in the history of a register.

    :param db: Database session.
    :param register: The register.
    :param event: What happened.
    :param note: Free text.
    :param data: Details.
    """
    record_event(
        db,
        group_id=register.group_id,
        kind=CASH_KIND,
        object_id=register.id,
        event=event,
        data=data,
        note=note,
    )


# --- Checks -------------------------------------------------------------------------------------


def _people(
    db: Session, group: Group, people: Iterable[Person], field_name: str
) -> list[PlanningCashPerson]:
    """Turns entered people into rows, each member once.

    :param db: Database session.
    :param group: Group of the register.
    :param people: Members or names.
    :param field_name: Field of the list, the message names the place in it.
    :return: New rows.
    :raises PlanningError: For somebody who is no member of the group or too many.
    """
    found: list[tuple[uuid.UUID | None, str]] = []
    for index, person in enumerate(people):
        place = f"{field_name}.{index}.membership_id"
        membership_id, name = resolve_person(db, group, person, place)
        if name and (membership_id, name) not in found:
            found.append((membership_id, name))
    if len(found) > MAX_PEOPLE:
        raise PlanningError(_("Höchstens {count} Personen.").format(count=MAX_PEOPLE), field_name)
    return [
        PlanningCashPerson(
            group_id=group.id, membership_id=membership_id, name=name[:200], position=position
        )
        for position, (membership_id, name) in enumerate(found, start=1)
    ]


def _same_people(
    now_there: Sequence[PlanningCashPerson], new: Sequence[PlanningCashPerson]
) -> bool:
    """Compares people with those stored.

    :param now_there: Stored rows.
    :param new: New rows.
    :return: Whether they are the same in the same order.
    """
    return [(p.membership_id, p.name) for p in now_there] == [
        (p.membership_id, p.name) for p in new
    ]


# --- Registers ----------------------------------------------------------------------------------


def _check_choices(
    db: Session, group: Group, values: RegisterValues, register: PlanningCashRegister
) -> None:
    """Checks ledger accounts, tax keys and the money account against the books of the club.

    :param db: Database session.
    :param group: Group of the register.
    :param values: The register as entered.
    :param register: The register as stored. What it has already may stay, also when it is archived
        or the club keeps no books any more.
    :raises PlanningError: For one the bookkeeping does not offer.
    """
    choices = booking_choices(db, group) or BookingChoices()
    ledgers = {each.id for each in choices.ledgers}
    ledgers |= {line.ledger_account_id for line in register.lines if line.ledger_account_id}
    taxes = {each.key for each in choices.tax_keys}
    taxes |= {line.tax_key.value for line in register.lines if line.tax_key}
    for index, line in enumerate(values.lines):
        if line.ledger_account_id is not None and line.ledger_account_id not in ledgers:
            raise PlanningError(
                _("Dieses Sachkonto gibt es nicht."), f"lines.{index}.ledger_account_id"
            )
        if line.tax_key is not None and line.tax_key.value not in taxes:
            raise PlanningError(
                _("Diesen Steuerschlüssel gibt es für Einnahmen nicht."), f"lines.{index}.tax_key"
            )
    money = {each.id for each in choices.money_accounts} | {register.money_account_id, None}
    if values.money_account_id not in money:
        raise PlanningError(_("Dieses Geldkonto gibt es nicht."), "money_account_id")


def _apply(
    db: Session, group: Group, register: PlanningCashRegister, values: RegisterValues
) -> None:
    """Writes entered values to a register.

    :param db: Database session.
    :param group: Its group.
    :param register: The locked or new register.
    :param values: The values.
    :raises PlanningError: When one breaks a rule.
    """
    name = required_text(values.name, "name", _("Name"), MAX_NAME)
    if values.area_id is not None:
        area = db.get(PlanningShiftArea, values.area_id)
        if area is None or area.project_id != register.project_id:
            raise PlanningError(_("Diesen Bereich gibt es im Projekt nicht."), "area_id")
    present = {line.id: line for line in register.lines}
    _check_choices(db, group, values, register)
    if len(values.lines) > MAX_LINES:
        raise PlanningError(
            _("Eine Kasse hat höchstens {count} Einnahmen-Zeilen.").format(count=MAX_LINES),
            "lines",
        )
    people = _people(db, group, values.people, "people")
    lines = []
    for index, entered in enumerate(values.lines or [LineValues(name)]):
        line = present.pop(entered.id, None) if entered.id else None
        if line is None:
            line = PlanningCashLine(group_id=group.id)
        line.position = index + 1
        line.text = required_text(entered.text, f"lines.{index}.text", _("Bezeichnung"), MAX_NAME)
        line.ledger_account_id = entered.ledger_account_id
        line.sphere, line.tax_key = entered.sphere, entered.tax_key
        lines.append(line)
    register.name, register.area_id = name, values.area_id
    register.money_account_id = values.money_account_id
    if present:
        # Drinks of a line that goes (#1005) are compared with nothing until somebody chooses: with
        # the whole register their income would be mixed with that of the food
        db.execute(
            update(PlanningDrinkArticle)
            .where(PlanningDrinkArticle.line_id.in_(present))
            .values(register_id=None, line_id=None, version=PlanningDrinkArticle.version + 1)
        )
    register.lines = lines
    if len(lines) == 1:
        lines[0].amount = None
    if not _same_people(register.people, people):
        register.people = people


def create_register(
    db: Session, group: Group, project: PlanningProject, values: RegisterValues
) -> PlanningCashRegister:
    """Adds a register to a project.

    :param db: Database session.
    :param group: The group.
    :param project: The project, of the group.
    :param values: The register as entered.
    :return: The register, flushed.
    :raises PlanningError: When a value breaks a rule or the project has too many.
    """
    lock_group(db, group.id)
    count, last = db.execute(
        select(func.count(), func.max(PlanningCashRegister.position)).where(
            PlanningCashRegister.project_id == project.id
        )
    ).one()
    if count >= MAX_REGISTERS:
        raise coded(
            PlanningError(
                _("Ein Projekt hat höchstens {count} Kassen.").format(count=MAX_REGISTERS)
            ),
            "limit_reached",
        )
    register = PlanningCashRegister(
        id=uuid.uuid4(),
        group_id=group.id,
        project_id=project.id,
        position=(last or 0) + 1,
        status=CashRegisterStatus.OPEN,
        version=1,
    )
    _apply(db, group, register, values)
    db.add(register)
    db.flush()
    _event(db, register, "created", name=register.name)
    return register


def update_register(
    db: Session,
    group: Group,
    register: PlanningCashRegister,
    values: RegisterValues,
    version: int | None = None,
) -> None:
    """Changes name, kinds of income, people and accounts of an open register.

    :param db: Database session.
    :param group: Its group.
    :param register: The register.
    :param values: The values as entered.
    :param version: Version the form showed.
    :raises PlanningError: When it is closed or a value breaks a rule.
    """
    _open(db, register, version)
    before = register.name
    _apply(db, group, register, values)
    db.flush()
    changes = {"name": [before, register.name]} if before != register.name else {}
    _event(db, register, "updated", changes=changes)


def _forget_files(db: Session, store: FileStore, ids: Iterable[uuid.UUID | None]) -> None:
    """Deletes files of a register, through the session so the quota gets the bytes back.

    :param db: Database session.
    :param store: The file store.
    :param ids: The attachments.
    """
    for document in db.scalars(
        select(PlanningAttachment).where(
            PlanningAttachment.id.in_([each for each in ids if each is not None]),
            PlanningAttachment.cash_register_id.is_not(None),
        )
    ).all():
        delete_after_commit(db, store, [file_key(document), preview_key(document)])
        db.delete(document)


def delete_register(
    db: Session,
    settings: Settings,
    register: PlanningCashRegister,
    version: int | None = None,
) -> None:
    """Deletes an open register with everything counted; its history stays.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param register: The register.
    :param version: Version the page showed.
    :raises PlanningError: When it is closed or changed.
    """
    _open(db, register, version)
    _forget_files(db, file_store(settings), [each.receipt_id for each in register.expenses])
    _event(db, register, "deleted", name=register.name, project=register.project_id)
    db.delete(register)
    db.flush()


def forget_project_registers(db: Session, project_id: uuid.UUID) -> list[uuid.UUID]:
    """Deletes the registers of a project about to go, through the session.

    The bookkeeping hears of a closed one that way and keeps its receipt. Their files are
    documents of the project and go before (``documents.forget_project_documents``).

    :param db: Database session.
    :param project_id: The project.
    :return: Their ids, for the history.
    """
    rows = db.scalars(
        select(PlanningCashRegister).where(PlanningCashRegister.project_id == project_id)
    ).all()
    for register in rows:
        db.delete(register)
    db.flush()
    return [register.id for register in rows]


# --- Counts -------------------------------------------------------------------------------------


def _checked_pieces(values: CountValues) -> tuple[dict[str, int], Decimal]:
    """Adds up the notes and coins of a count.

    :param values: The count as entered.
    :return: Pieces by value in cents without zeros, and the sum.
    :raises PlanningError: When nothing was counted, a number is out of range or an entered sum
        differs from the pieces.
    """
    for value, number in values.pieces.items():
        if value not in DENOMINATIONS or not 0 <= number <= MAX_PIECES:
            raise PlanningError(_("Bitte die Anzahl als ganze Zahl angeben."), f"pieces.{value}")
    if not values.pieces:
        # Nothing left at the end is a count as well, when it is said and not just left out
        if values.amount is None or (values.kind != CashCountKind.FLOAT and values.amount != 0):
            raise PlanningError(_("Bitte die Scheine und Münzen zählen."), "pieces")
        return {}, checked_amount(values.amount, "amount")
    total = Decimal(sum(value * number for value, number in values.pieces.items())) / 100
    if values.amount is not None and values.amount != total:
        raise PlanningError(_("Die Summe passt nicht zu den Scheinen und Münzen."), "amount")
    pieces = {
        str(value): values.pieces[value] for value in DENOMINATIONS if values.pieces.get(value)
    }
    return pieces, checked_amount(total, "pieces")


def save_count(
    db: Session,
    ctx: GroupContext,
    register: PlanningCashRegister,
    values: CountValues,
    count_id: uuid.UUID | None = None,
    version: int | None = None,
    client_id: uuid.UUID | None = None,
) -> PlanningCashCount:
    """Records a count or corrects one.

    :param db: Database session.
    :param ctx: Group context of the request; who asks is noted as the one who entered it.
    :param register: The register.
    :param values: The count as entered.
    :param count_id: The count to correct, ``None`` for a new one.
    :param version: Version of the register the correction was made on.
    :param client_id: Id an app chose for a new count, checked with ``sent_before``.
    :return: The count, flushed.
    :raises PlanningError: When the register is closed, a value breaks a rule or the register has
        a start or an end already.
    :raises LookupError: When the register has no such count.
    """
    _open(db, register, version)
    count = _part(register.counts, count_id) if count_id is not None else None
    if values.kind != CashCountKind.SKIM and any(
        each.kind == values.kind and each is not count for each in register.counts
    ):
        raise coded(
            PlanningError(
                _("{kind} ist schon eingetragen. Bitte ändere den Eintrag.").format(
                    kind=COUNT_LABELS[values.kind]
                ),
                "kind",
            ),
            "already_exists",
        )
    pieces, amount = _checked_pieces(values)
    people = _people(db, ctx.group, values.people, "people")
    if not people and values.kind != CashCountKind.FLOAT:
        raise PlanningError(_("Bitte angeben, wer gezählt hat."), "people")
    counted_at = values.counted_at or now()
    if counted_at > utc_now() + CLOCK_SKEW:
        raise PlanningError(_("Die Zählung liegt in der Zukunft."), "counted_at")
    check_days(PlanningError, count, counted_at=counted_at)
    note = short_text(values.note, "note", _("Notiz"), MAX_NOTE) or None
    if count is None:
        if len(register.counts) >= MAX_COUNTS:
            raise coded(
                PlanningError(
                    _("Eine Kasse hat höchstens {count} Zählungen.").format(count=MAX_COUNTS)
                ),
                "limit_reached",
            )
        count = PlanningCashCount(
            id=uuid.uuid4(),
            group_id=ctx.group.id,
            client_id=client_id,
            created_by_id=ctx.user.id,
        )
        before, counted_by = None, []
    else:
        before, counted_by = count.amount, [each.name for each in count.people]
    count.kind, count.pieces, count.amount = values.kind, pieces, amount
    count.counted_at, count.note = counted_at, note
    if not _same_people(count.people, people):
        count.people = people
    if before is None:
        register.counts.append(count)
        _event(db, register, "cash_counted", count=values.kind.value, amount=amount)
    else:
        changes: dict[str, list[Any]] = {}
        if before != amount:
            changes["amount"] = [before, amount]
        # Who counted decides who may confirm as the one who did not
        if counted_by != (names := [each.name for each in people]):
            changes["people"] = [", ".join(counted_by), ", ".join(names)]
        _event(db, register, "count_changed", count=values.kind.value, changes=changes)
    db.flush()
    return count


class ClientIdTakenError(PlanningError):
    """The ``client_id`` of a new count or expense names one of somebody else."""

    api_code = "client_id_taken"


def sent_before[Part: (PlanningCashCount, PlanningCashExpense)](
    db: Session,
    ctx: GroupContext,
    register: PlanningCashRegister,
    model: type[Part],
    client_id: uuid.UUID | None,
) -> bool:
    """Tells whether an app has sent a count or an expense already but got no answer.

    Locks the register until the transaction ends, so two requests cannot both record it. Called
    before the register is opened for a change: a repetition must neither fail because the register
    was closed meanwhile nor take confirmations back.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param register: The register.
    :param model: ``PlanningCashCount`` or ``PlanningCashExpense``.
    :param client_id: Id the app chose, ``None`` for a request without one.
    :return: Whether it is recorded; the register is read again.
    :raises ClientIdTakenError: When it is of somebody else.
    :raises LookupError: When the register was deleted meanwhile.
    """
    if client_id is None:
        return False
    _lock(db, register)
    found = db.scalar(
        select(model).where(model.register_id == register.id, model.client_id == client_id)
    )
    if found is None:
        return False
    if found.created_by_id != ctx.user.id:
        raise ClientIdTakenError(
            _("Diese Kennung gehört schon zu einem anderen Eintrag."), "client_id"
        )
    return True


def _part[Part: (PlanningCashCount, PlanningCashExpense)](
    rows: Sequence[Part], part_id: uuid.UUID
) -> Part:
    """Finds a count or an expense of a register.

    :param rows: The counts or expenses.
    :param part_id: Its id.
    :return: The row.
    :raises LookupError: When the register has none with this id.
    """
    for row in rows:
        if row.id == part_id:
            return row
    raise LookupError(part_id)


def delete_count(
    db: Session, register: PlanningCashRegister, count_id: uuid.UUID, version: int | None = None
) -> None:
    """Deletes a count of an open register.

    :param db: Database session.
    :param register: The register.
    :param count_id: The count.
    :param version: Version of the register the page showed.
    :raises PlanningError: When the register is closed or changed.
    :raises LookupError: When it has no such count.
    """
    _open(db, register, version)
    count = _part(register.counts, count_id)
    register.counts.remove(count)
    _event(db, register, "count_deleted", count=count.kind.value, amount=count.amount)
    db.flush()


# --- Expenses -----------------------------------------------------------------------------------


def save_expense(
    db: Session,
    ctx: GroupContext,
    settings: Settings,
    register: PlanningCashRegister,
    text: str,
    amount: Decimal,
    receipt: Upload | None = None,
    expense_id: uuid.UUID | None = None,
    *,
    remove_receipt: bool = False,
    version: int | None = None,
    client_id: uuid.UUID | None = None,
) -> PlanningCashExpense:
    """Records something paid out of a register or corrects it.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param settings: Settings naming the file store and the quota.
    :param register: The register.
    :param text: What was bought.
    :param amount: What it cost.
    :param receipt: Photo or PDF of the receipt, replaces the one there.
    :param expense_id: The expense to correct, ``None`` for a new one.
    :param remove_receipt: Take the receipt away.
    :param version: Version of the register the correction was made on.
    :param client_id: Id an app chose for a new expense, checked with ``sent_before``.
    :return: The expense, flushed.
    :raises PlanningError: When the register is closed or a value breaks a rule.
    :raises AttachmentFileError: For a file that is no picture and no PDF.
    :raises QuotaExceededError: When the account has used up its storage.
    :raises LookupError: When the register has no such expense.
    """
    _open(db, register, version)
    expense = _part(register.expenses, expense_id) if expense_id is not None else None
    text = required_text(text, "text", _("Bezeichnung"), MAX_TEXT)
    amount = checked_amount(amount, "amount", positive=True)
    before = expense.amount if expense is not None else None
    if expense is None:
        if len(register.expenses) >= MAX_EXPENSES:
            raise coded(
                PlanningError(
                    _("Eine Kasse hat höchstens {count} Ausgaben.").format(count=MAX_EXPENSES)
                ),
                "limit_reached",
            )
        expense = PlanningCashExpense(
            id=uuid.uuid4(),
            group_id=ctx.group.id,
            client_id=client_id,
            created_by_id=ctx.user.id,
        )
        register.expenses.append(expense)
    expense.text, expense.amount = text, amount
    if receipt is not None or remove_receipt:
        _swap_receipt(db, ctx, settings, register, expense, receipt)
    if before is None:
        _event(db, register, "expense_added", text=text, amount=amount)
    else:
        changes = {"amount": [before, amount]} if before != amount else {}
        _event(db, register, "expense_changed", text=text, changes=changes)
    db.flush()
    return expense


def set_receipt(
    db: Session,
    ctx: GroupContext,
    settings: Settings,
    register: PlanningCashRegister,
    expense_id: uuid.UUID,
    receipt: Upload | None,
) -> None:
    """Puts a receipt to an expense or takes it away.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param settings: Settings naming the file store and the quota.
    :param register: The register.
    :param expense_id: The expense.
    :param receipt: Photo or PDF, ``None`` to have none.
    :raises PlanningError: When the register is closed.
    :raises AttachmentFileError: For a file that is no picture and no PDF.
    :raises QuotaExceededError: When the account has used up its storage.
    :raises LookupError: When the register has no such expense.
    """
    _open(db, register)
    expense = _part(register.expenses, expense_id)
    _swap_receipt(db, ctx, settings, register, expense, receipt)
    _event(db, register, "expense_changed", text=expense.text, changes={})
    db.flush()


def _swap_receipt(
    db: Session,
    ctx: GroupContext,
    settings: Settings,
    register: PlanningCashRegister,
    expense: PlanningCashExpense,
    receipt: Upload | None,
) -> None:
    """Replaces the receipt of an expense.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param settings: Settings naming the file store and the quota.
    :param register: The locked register.
    :param expense: Its expense.
    :param receipt: The new receipt, ``None`` for none.
    """
    old, expense.receipt_id = expense.receipt_id, None
    db.flush()
    _forget_files(db, file_store(settings), [old])
    if receipt is not None:
        expense.receipt_id = _store(db, ctx, settings, register, receipt).id


def _store(
    db: Session,
    ctx: GroupContext,
    settings: Settings,
    register: PlanningCashRegister,
    upload: Upload,
    *,
    check_quota: bool = True,
) -> PlanningAttachment:
    """Stores a file of a register.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param settings: Settings naming the file store.
    :param register: The register.
    :param upload: The file.
    :param check_quota: Refuse when the storage of the account is full.
    :return: The attachment, flushed.
    """
    return add_document(
        db,
        settings,
        db.get_one(PlanningProject, register.project_id),
        AttachmentKind.DOCUMENT,
        upload.content,
        upload.filename,
        cash_register_id=register.id,
        user=ctx.user,
        check_quota=check_quota,
    )


def delete_expense(
    db: Session,
    settings: Settings,
    register: PlanningCashRegister,
    expense_id: uuid.UUID,
    version: int | None = None,
) -> None:
    """Deletes an expense of an open register with its receipt.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param register: The register.
    :param expense_id: The expense.
    :param version: Version of the register the page showed.
    :raises PlanningError: When the register is closed or changed.
    :raises LookupError: When it has no such expense.
    """
    _open(db, register, version)
    expense = _part(register.expenses, expense_id)
    register.expenses.remove(expense)
    _event(db, register, "expense_deleted", text=expense.text, amount=expense.amount)
    db.flush()
    _forget_files(db, file_store(settings), [expense.receipt_id])
    db.flush()


def file_of(db: Session, register: PlanningCashRegister, file_id: uuid.UUID) -> PlanningAttachment:
    """Loads the receipt of an expense.

    :param db: Database session.
    :param register: The register, of which the member asking may see everything.
    :param file_id: Id of the attachment.
    :return: The attachment.
    :raises LookupError: When it does not belong to the register.
    """
    document = db.get(PlanningAttachment, file_id)
    if document is None or document.cash_register_id != register.id:
        raise LookupError(file_id)
    return document


def files_of(
    db: Session, registers: Iterable[PlanningCashRegister]
) -> dict[uuid.UUID, PlanningAttachment]:
    """Loads the files of registers, for their names on a page.

    :param db: Database session.
    :param registers: The registers.
    :return: Attachment by id.
    """
    ids = [register.id for register in registers]
    return {
        document.id: document
        for document in db.scalars(
            select(PlanningAttachment).where(PlanningAttachment.cash_register_id.in_(ids))
        )
    }


# --- Splitting, confirming, opening again -------------------------------------------------------


def split_income(
    db: Session,
    register: PlanningCashRegister,
    amounts: Mapping[uuid.UUID, Decimal],
    basis: str,
    version: int | None = None,
) -> None:
    """Splits the income of a register between its lines.

    :param db: Database session.
    :param register: The register.
    :param amounts: Share by id of the line, zero for a missing one.
    :param basis: What the split rests on.
    :param version: Version the form showed.
    :raises PlanningError: When the register is closed or changed, the end was not counted yet, the
        shares do not add up to the income or one is no amount, its field is ``share_<id of the
        line>``.
    """
    _open(db, register, version)
    if final_count(register) is None:
        raise coded(PlanningError(_("Der Endstand ist noch nicht gezählt.")), "conflict")
    if unknown := amounts.keys() - {line.id for line in register.lines}:
        raise LookupError(next(iter(unknown)))
    for line in register.lines:
        line.amount = checked_amount(amounts.get(line.id, ZERO), f"share_{line.id}")
    register.split_basis = short_text(basis, "basis", _("Grundlage"), MAX_NOTE) or None
    income = result_of(register).income
    if (total := sum(line.amount for line in register.lines)) != income:
        raise PlanningError(
            _("Aufgeteilt sind {total}, eingenommen wurden {income}.").format(
                total=format_money(total), income=format_money(income)
            ),
            "shares",
        )
    _event(db, register, "split", income=income)
    db.flush()


def confirm(
    db: Session,
    ctx: GroupContext,
    settings: Settings,
    register: PlanningCashRegister,
    version: int,
) -> bool:
    """Confirms the figures of a register; the second member closes it.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param settings: Settings naming the file store.
    :param register: The register.
    :param version: Version of the figures they saw.
    :return: Whether the register is closed now.
    :raises PlanningError: When something is missing, the figures changed, they confirmed already
        or are no member of the group.
    """
    if not ctx.is_member:
        raise PlanningError(_("Nur Mitglieder der Gruppe bestätigen eine Kassenabrechnung."))
    _lock(db, register)
    if register.status == CashRegisterStatus.CLOSED:
        raise coded(PlanningError(_("Die Kasse ist schon abgeschlossen.")), "closed")
    _check_version(register, version)
    if lacking := missing(register):
        raise coded(PlanningError(shown_missing(lacking)), "conflict")
    if any(each.user_id == ctx.user.id for each in register.confirmations):
        raise coded(PlanningError(_("Du hast die Abrechnung schon bestätigt.")), "already_done")
    register.confirmations.append(
        PlanningCashConfirmation(
            group_id=ctx.group.id,
            user_id=ctx.user.id,
            name=ctx.user.display_name[:200],
            counted=has_counted(db, ctx, register),
            confirmed_at=utc_now(),
        )
    )
    _event(db, register, "cash_confirmed", version=register.version)
    db.flush()
    if enough(register):
        _close(db, ctx, settings, register)
        return True
    return False


def enough(register: PlanningCashRegister) -> bool:
    """Tells whether the confirmations close a register.

    :param register: The register.
    :return: Whether two members confirmed and one of them had no part in counting.
    """
    return len(register.confirmations) >= CONFIRMATIONS and any(
        not each.counted for each in register.confirmations
    )


def shown_missing(lacking: str) -> str:
    """Says what keeps a register from being confirmed.

    :param lacking: Answer of ``missing``.
    :return: A sentence.
    """
    return {
        "count": _("Der Endstand ist noch nicht gezählt."),
        "negative": _(
            "Gezählt ist weniger als das Wechselgeld abzüglich der Ausgaben. Bitte prüfe die "
            "Zählungen."
        ),
        "split": _("Die Einnahmen sind noch nicht auf die Zeilen aufgeteilt."),
    }[lacking]


def _close(
    db: Session, ctx: GroupContext, settings: Settings, register: PlanningCashRegister
) -> None:
    """Fixes the figures of a register and stores its sheet.

    The bookkeeping takes over when the transaction commits (``accounting_sources/watch.py``); the
    project becomes a cost center there, so the income is found under it.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param settings: Settings naming the file store.
    :param register: The confirmed register.
    """
    # Here, because it draws what this file calculates
    from tutti.modules.organisation.cash_pdf import load_sheet, render_sheet

    for line, amount in zip(register.lines, shares(register), strict=True):
        line.amount = amount
    register.status, register.closed_at = CashRegisterStatus.CLOSED, utc_now()
    register.version += 1
    db.flush()
    content = render_sheet(load_sheet(db, ctx.group, settings, register, receipts=True))
    # A full storage must not keep the money of a festival from being accounted for
    document = _store(
        db, ctx, settings, register, Upload(content, sheet_name(register)), check_quota=False
    )
    register.protocol_id = document.id
    _event(db, register, "closed", income=result_of(register).income)
    db.flush()
    project = db.get_one(PlanningProject, register.project_id)
    if (costs := project_costs(db, ctx.group)) is not None and costs.code(db, project) is None:
        costs.switch(db, project, True)


def sheet_name(register: PlanningCashRegister) -> str:
    """Names the PDF of a register.

    :param register: The register.
    :return: File name.
    """
    return f"Kassenabrechnung {register.name}.pdf"


def reopen(db: Session, settings: Settings, register: PlanningCashRegister, reason: str) -> None:
    """Opens a closed register again, e.g. to correct a count.

    The proposal for the bookkeeping is taken back; an entry made from it stays and is marked as
    changed for the treasurer.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param register: The register.
    :param reason: Why, for the history.
    :raises PlanningError: When it is open or the reason is missing.
    """
    _lock(db, register)
    if register.status == CashRegisterStatus.OPEN:
        raise PlanningError(_("Die Kasse ist offen."))
    reason = required_text(reason, "reason", _("Der Grund"), MAX_NOTE)
    old, register.protocol_id = register.protocol_id, None
    register.status, register.closed_at = CashRegisterStatus.OPEN, None
    register.version += 1
    register.confirmations = []
    _event(db, register, "reopened", note=reason)
    db.flush()
    _forget_files(db, file_store(settings), [old])
    db.flush()


# --- What a page shows --------------------------------------------------------------------------


@dataclass(frozen=True)
class CashView:
    """A register with everything a page or the API says about it.

    :param register: The register.
    :param result: Its figures.
    :param shares: Share of the income by line.
    :param missing: What keeps it from being confirmed, see ``missing``.
    :param area: Name of the area of the shift plan.
    :param can_manage: Whether the member may set it up, delete it and open it again.
    :param can_confirm: Whether the member may confirm it now.
    :param confirmed: Whether the member confirmed it already.
    """

    register: PlanningCashRegister
    result: CashResult
    shares: list[Decimal | None]
    missing: str
    area: str = ""
    can_manage: bool = False
    can_confirm: bool = False
    confirmed: bool = False

    @property
    def is_open(self) -> bool:
        """Tells whether the figures may still change.

        :return: Whether the register is open.
        """
        return self.register.status == CashRegisterStatus.OPEN


def view_of(db: Session, ctx: GroupContext, register: PlanningCashRegister) -> CashView:
    """Describes a register for the member asking.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param register: The register, which they may see.
    :return: The view.
    """
    area = db.get(PlanningShiftArea, register.area_id) if register.area_id else None
    confirmed = any(each.user_id == ctx.user.id for each in register.confirmations)
    lacking = missing(register)
    view = CashView(
        register=register,
        result=result_of(register),
        shares=shares(register),
        missing=lacking,
        area=area.name if area is not None else "",
        can_manage=may_manage(ctx),
        confirmed=confirmed,
    )
    ready = view.is_open and not lacking and not confirmed and ctx.is_member
    return replace(view, can_confirm=ready and not ctx.assistant)


def totals(views: Iterable[CashView]) -> CashResult:
    """Adds up several registers.

    :param views: The registers.
    :return: Their figures together.
    """
    results = [view.result for view in views]
    return CashResult(
        sum((each.start for each in results), ZERO),
        sum((each.counted for each in results), ZERO),
        sum((each.expenses for each in results), ZERO),
    )
