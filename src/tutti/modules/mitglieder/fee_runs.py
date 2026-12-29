# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fee runs: prepare, close, hand the file over, take it back (#720).

A draft holds the days, the kinds and who is left out. ``close`` turns it into charges and direct
debits (``fee_preview.build`` says which) and writes the file for the bank once and for all. From
then on the run does not change any more; what comes back later is written at the debit
(``fee_charges.py``).

**Nobody pays twice.** Everything that writes charges or debits holds the settings row of the club
(``lock_fees``), so two runs cannot be closed at the same moment. The caller sends the fingerprint
of the preview it saw, a run that would collect something else by now is refused. Behind that stand
two keys of the database: one charge per person, kind and period, and one live debit per charge.

``cancel`` is for a file the bank did not carry out: what the run charged is taken back, so a new
run can charge it again. Whoever cancels a run the bank did carry out would collect twice, so it is
refused once a debit came back or the books hold the entry. Nothing here commits.
"""

import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tutti import data_crypto
from tutti.access import GroupContext
from tutti.accounting_sources.kinds import SourceStatus
from tutti.accounting_sources.service import bookkeeping
from tutti.clock import now, to_local, today
from tutti.config import Settings
from tutti.date_limits import check_days
from tutti.i18n import _
from tutti.models import (
    CreditorFields,
    FeeChargeStatus,
    FeeRunStatus,
    PaymentMethod,
    RegisterFeeCharge,
    RegisterFeeCoverage,
    RegisterFeeDebit,
    RegisterFeeDebitCharge,
    RegisterFeeKind,
    RegisterFeeRun,
    RegisterFeeRunExclusion,
    RegisterFeeRunKind,
    RegisterPerson,
    RegisterSettings,
)
from tutti.modules.mitglieder import bank_log
from tutti.modules.mitglieder.direct_debit import Collection as Debit
from tutti.modules.mitglieder.direct_debit import Creditor, direct_debit
from tutti.modules.mitglieder.fee_accounting import FEE_RUN_KIND
from tutti.modules.mitglieder.fee_entities import creditor_name, creditor_of, mandate_of
from tutti.modules.mitglieder.fee_periods import period_label
from tutti.modules.mitglieder.fee_preview import (
    Blocker,
    Caution,
    Item,
    Position,
    Preview,
    build,
    date_blockers,
)
from tutti.modules.mitglieder.fees import RegisterFeeError, field_error
from tutti.modules.mitglieder.people import display_name
from tutti.sepa_xml import PURPOSE_LENGTH, clean, new_reference

MAX_TITLE = 100
# Days between the first and the last due day of a run
MAX_DAYS = 366


@dataclass(frozen=True)
class RunFields:
    """What a run is asked for; ``None`` keeps the value of a draft.

    :param title: Name in the list.
    :param due_from: First due day.
    :param due_to: Last due day.
    :param collect_on: Day the bank is to debit.
    :param kind_ids: Fee kinds.
    """

    title: str | None = None
    due_from: date | None = None
    due_to: date | None = None
    collect_on: date | None = None
    kind_ids: Collection[uuid.UUID] | None = None


def lock_fees(db: Session, account_id: uuid.UUID) -> RegisterSettings:
    """Lets only one request at a time charge and collect fees of a club, until it commits.

    :param db: Database session.
    :param account_id: The club.
    :return: Its settings, freshly read.
    """
    db.execute(insert(RegisterSettings).values(account_id=account_id).on_conflict_do_nothing())
    return db.scalars(
        select(RegisterSettings)
        .where(RegisterSettings.account_id == account_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one()


def find_run(
    db: Session, account_id: uuid.UUID, run_id: uuid.UUID, *, lock: bool = False
) -> RegisterFeeRun:
    """Loads a run of the club.

    :param db: Database session.
    :param account_id: The club.
    :param run_id: Id of the run.
    :param lock: Lock it first and read it anew.
    :return: The run.
    :raises RegisterFeeError: 404 for a run of another club.
    """
    query = select(RegisterFeeRun).where(
        RegisterFeeRun.id == run_id, RegisterFeeRun.account_id == account_id
    )
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    run = db.scalar(query)
    if run is None:
        raise RegisterFeeError("", 404)
    return run


def list_runs(
    db: Session, account_id: uuid.UUID, limit: int | None = None, offset: int = 0
) -> tuple[list[RegisterFeeRun], int]:
    """Lists the runs of the club, the newest first.

    :param db: Database session.
    :param account_id: The club.
    :param limit: At most so many, all when left out.
    :param offset: How many to leave out before.
    :return: The runs and how many there are.
    """
    own = RegisterFeeRun.account_id == account_id
    total = db.scalar(select(func.count()).select_from(RegisterFeeRun).where(own)) or 0
    rows = db.scalars(
        select(RegisterFeeRun)
        .where(own)
        .order_by(RegisterFeeRun.created_at.desc(), RegisterFeeRun.id)
        .limit(limit)
        .offset(offset)
    )
    return list(rows), total


def run_kinds(
    db: Session, run_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, list[RegisterFeeKind]]:
    """Names the fee kinds of runs.

    :param db: Database session.
    :param run_ids: Ids of the runs.
    :return: Kinds by run, in the order of the club.
    """
    found: dict[uuid.UUID, list[RegisterFeeKind]] = {each: [] for each in run_ids}
    for run_id, kind in db.execute(
        select(RegisterFeeRunKind.run_id, RegisterFeeKind)
        .join(RegisterFeeKind, RegisterFeeKind.id == RegisterFeeRunKind.fee_kind_id)
        .where(RegisterFeeRunKind.run_id.in_(run_ids))
        .order_by(RegisterFeeKind.position, RegisterFeeKind.name)
    ).tuples():
        found[run_id].append(kind)
    return found


def runs_with_file(db: Session, run_ids: Collection[uuid.UUID]) -> set[uuid.UUID]:
    """Tells which runs have a file for the bank, without loading the files.

    :param db: Database session.
    :param run_ids: Ids of the runs.
    :return: Ids of the closed runs with a file; a run that came with another account has none.
    """
    return set(
        db.scalars(
            select(RegisterFeeRun.id).where(
                RegisterFeeRun.id.in_(run_ids),
                RegisterFeeRun.status == FeeRunStatus.CLOSED,
                RegisterFeeRun.file_token != "",
            )
        )
    )


def run_debits(db: Session, run: RegisterFeeRun) -> list[RegisterFeeDebit]:
    """Lists the direct debits of a run.

    :param db: Database session.
    :param run: The run.
    :return: By name of the payer.
    """
    return list(
        db.scalars(
            select(RegisterFeeDebit)
            .where(RegisterFeeDebit.run_id == run.id)
            .order_by(RegisterFeeDebit.payer_name, RegisterFeeDebit.end_to_end_id)
        )
    )


# ---- drafts --------------------------------------------------------------------------------


def _check_years(fields: RunFields, run: RegisterFeeRun | None = None) -> None:
    """Refuses days with a wrong year.

    :param fields: What was entered.
    :param run: The draft that changes; the days it holds already are taken.
    :raises RegisterFeeError: 422 at the field.
    """
    check_days(
        field_error,
        run,
        due_from=fields.due_from,
        due_to=fields.due_to,
        collect_on=fields.collect_on,
    )


def _check_dates(run: RegisterFeeRun, *, collect: bool) -> None:
    """Checks the days of a draft.

    :param run: The draft with its new values.
    :param collect: Whether the day of the debit was sent and is to be checked.
    :raises RegisterFeeError: 422 for days in the wrong order, too many or no bank day.
    """
    if run.due_from > run.due_to:
        raise RegisterFeeError(_("Das Ende liegt vor dem Beginn."), 422, "due_to")
    if (run.due_to - run.due_from).days >= MAX_DAYS:
        raise RegisterFeeError(_("Ein Lauf umfasst höchstens ein Jahr."), 422, "due_from")
    if run.collect_on < run.due_to:
        raise RegisterFeeError(
            _("Vor der Fälligkeit darf nichts eingezogen werden. Wähle einen späteren Tag."),
            422,
            "collect_on",
        )
    if collect and (found := date_blockers(run.collect_on)):
        raise RegisterFeeError(blocker_text(found[0]), 422, "collect_on")


def _set_kinds(db: Session, run: RegisterFeeRun, kind_ids: Collection[uuid.UUID]) -> None:
    """Sets the fee kinds of a draft and with them the legal entity it collects for.

    :param db: Database session.
    :param run: The draft, flushed.
    :param kind_ids: The kinds.
    :raises RegisterFeeError: 422 without a kind or for those of several legal entities, 404 for
        one of another club.
    """
    wanted = set(kind_ids)
    if not wanted:
        raise RegisterFeeError(_("Bitte wähle mindestens eine Beitragsart."), 422, "fee_kind_ids")
    # Held, so a kind does not go to another legal entity while the run takes it
    found = db.scalars(
        select(RegisterFeeKind)
        .where(RegisterFeeKind.account_id == run.account_id, RegisterFeeKind.id.in_(wanted))
        .order_by(RegisterFeeKind.id)
        .with_for_update(read=True, key_share=True)
        .execution_options(populate_existing=True)
    ).all()
    if {kind.id for kind in found} != wanted:
        raise RegisterFeeError("", 404)
    owners = {kind.accounting_books_id for kind in found}
    if len(owners) > 1:
        raise RegisterFeeError(
            _(
                "Ein Lauf zieht für einen Rechtsträger ein. Lege für die Beitragsarten der anderen "
                "einen eigenen Lauf an."
            ),
            422,
            "fee_kind_ids",
        )
    run.accounting_books_id = owners.pop()
    present = {
        row.fee_kind_id: row
        for row in db.scalars(select(RegisterFeeRunKind).where(RegisterFeeRunKind.run_id == run.id))
    }
    for kind_id, row in present.items():
        if kind_id not in wanted:
            db.delete(row)
    for kind_id in sorted(wanted - present.keys()):
        db.add(RegisterFeeRunKind(run_id=run.id, fee_kind_id=kind_id, account_id=run.account_id))


def _clean_title(text: str) -> str:
    """Checks the name of a run.

    :param text: What was typed.
    :return: The name.
    :raises RegisterFeeError: 422 when it is empty or too long.
    """
    title = " ".join(text.split())
    if not title or len(title) > MAX_TITLE:
        raise RegisterFeeError(
            _("Bitte einen Namen mit höchstens 100 Zeichen eingeben."), 422, "title"
        )
    return title


def create_run(db: Session, ctx: GroupContext, fields: RunFields) -> RegisterFeeRun:
    """Prepares a run.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param fields: Name, last due day, day of the debit and kinds; the first due day is the first
        of January of the last one when left out.
    :return: The draft.
    :raises RegisterFeeError: 422 for a missing or wrong value, 404 for a kind of another club.
    """
    if fields.due_to is None or fields.collect_on is None:
        raise RegisterFeeError(_("Bitte ein gültiges Datum eingeben."), 422, "due_to")
    _check_years(fields)
    run = RegisterFeeRun(
        account_id=ctx.group.account_id,
        group_id=ctx.group.id,
        title=_clean_title(fields.title or ""),
        due_from=fields.due_from or date(fields.due_to.year, 1, 1),
        due_to=fields.due_to,
        collect_on=fields.collect_on,
        status=FeeRunStatus.DRAFT,
        created_by_id=ctx.user.id,
    )
    _check_dates(run, collect=True)
    db.add(run)
    db.flush()
    _set_kinds(db, run, fields.kind_ids or ())
    db.flush()
    return run


def closed_error() -> RegisterFeeError:
    """Builds the refusal for a run that is no draft any more.

    :return: The error.
    """
    return RegisterFeeError(
        _("Der Lauf ist abgeschlossen und lässt sich nicht mehr ändern."), 409, api_code="closed"
    )


def _draft(db: Session, account_id: uuid.UUID, run_id: uuid.UUID) -> RegisterFeeRun:
    """Loads and locks a run that may still change.

    :param db: Database session.
    :param account_id: The club.
    :param run_id: Id of the run.
    :return: The draft.
    :raises RegisterFeeError: 404, or 409 once it is closed.
    """
    run = find_run(db, account_id, run_id, lock=True)
    if run.status != FeeRunStatus.DRAFT:
        raise closed_error()
    return run


def update_run(
    db: Session, account_id: uuid.UUID, run_id: uuid.UUID, fields: RunFields
) -> RegisterFeeRun:
    """Changes a draft.

    :param db: Database session; flushed, not committed.
    :param account_id: The club.
    :param run_id: Id of the run.
    :param fields: What to change.
    :return: The draft.
    :raises RegisterFeeError: 404, 409 once it is closed or 422 for a wrong value.
    """
    run = _draft(db, account_id, run_id)
    _check_years(fields, run)
    if fields.title is not None:
        run.title = _clean_title(fields.title)
    for name in ("due_from", "due_to", "collect_on"):
        if (value := getattr(fields, name)) is not None:
            setattr(run, name, value)
    _check_dates(run, collect=fields.collect_on is not None)
    if fields.kind_ids is not None:
        _set_kinds(db, run, fields.kind_ids)
    db.flush()
    return run


def delete_run(db: Session, account_id: uuid.UUID, run_id: uuid.UUID) -> None:
    """Deletes a draft.

    :param db: Database session; flushed, not committed.
    :param account_id: The club.
    :param run_id: Id of the run.
    :raises RegisterFeeError: 404, or 409 once it is closed.
    """
    db.delete(_draft(db, account_id, run_id))
    db.flush()


def set_excluded(
    db: Session, account_id: uuid.UUID, run_id: uuid.UUID, person_id: uuid.UUID, excluded: bool
) -> RegisterFeeRun:
    """Takes a payer out of a draft or back into it.

    :param db: Database session; flushed, not committed.
    :param account_id: The club.
    :param run_id: Id of the run.
    :param person_id: The payer.
    :param excluded: ``True`` takes them out.
    :return: The draft.
    :raises RegisterFeeError: 404 for a run or person of another club, 409 once it is closed.
    """
    run = _draft(db, account_id, run_id)
    person = db.get(RegisterPerson, person_id)
    if person is None or person.account_id != account_id:
        raise RegisterFeeError("", 404)
    row = db.get(RegisterFeeRunExclusion, (run.id, person_id))
    if excluded and row is None:
        db.add(
            RegisterFeeRunExclusion(run_id=run.id, person_id=person_id, account_id=run.account_id)
        )
    elif not excluded and row is not None:
        db.delete(row)
    db.flush()
    return run


def blocker_text(blocker: Blocker) -> str:
    """Explains why a run cannot be closed.

    :param blocker: The reason.
    :return: Text for the user.
    """
    return {
        Blocker.EMPTY: _("In diesem Zeitraum ist kein Beitrag offen."),
        Blocker.NO_CREDITOR_ID: _("Die Gläubiger-ID fehlt. Trage sie bei den Beitragsarten ein."),
        Blocker.NO_BANK_ACCOUNT: _(
            "Das Konto für die Gutschrift fehlt. Trage es bei den Beitragsarten ein."
        ),
        Blocker.DATA_LOCKED: _(
            "Bankdaten sind gesperrt: Der Schlüssel DATA_ENCRYPTION_KEY ist nicht gesetzt."
        ),
        Blocker.COLLECT_TOO_SOON: _(
            "Die Bank braucht die Datei mindestens einen Bankarbeitstag vor dem Einzug. "
            "Wähle einen späteren Tag."
        ),
        Blocker.COLLECT_TOO_LATE: _("Der Einzug liegt höchstens 90 Tage in der Zukunft."),
        Blocker.NO_BANK_DAY: _(
            "An Wochenenden und Bankfeiertagen wird nichts eingezogen. Wähle einen anderen Tag."
        ),
    }[blocker]


# ---- closing -------------------------------------------------------------------------------


def _purpose(position: Position) -> str:
    """Writes what the payer reads on the statement.

    :param position: Their position.
    :return: Member number, marked as one, kind and period of every charge, shorter when that is
        too long.
    """

    def label(item: Item) -> str:
        """Names the period of a charge.

        :param item: The charge.
        :return: Such as ``2027/Q1``, empty for one without a period.
        """
        return period_label(item.period.first, item.period.last) if item.period else ""

    def number(item: Item) -> str:
        """Names who a charge is for.

        :param item: The charge.
        :return: The member number.
        """
        if item.person is not None:
            return item.person.member_number
        return item.charge.person_number if item.charge else ""

    long = ", ".join(
        " ".join(
            filter(None, (f"Nr. {number(item)}:" if number(item) else "", item.title, label(item)))
        )
        for item in position.items
    )
    if len(clean(long, len(long) + 1)) <= PURPOSE_LENGTH:
        return clean(long, PURPOSE_LENGTH)
    numbers = " ".join(dict.fromkeys(filter(None, map(number, position.items))))
    periods = " ".join(dict.fromkeys(filter(None, map(label, position.items))))
    return clean(f"{periods} Nr. {numbers}" if numbers else periods, PURPOSE_LENGTH)


def _write_charge(
    db: Session, run: RegisterFeeRun, position: Position, item: Item
) -> RegisterFeeCharge:
    """Writes a new charge of a run with whose fee it settles.

    :param db: Database session.
    :param run: The run.
    :param position: The position.
    :param item: The charge.
    :return: The row, open.
    """
    assert item.person is not None and item.period is not None
    charge = RegisterFeeCharge(
        id=uuid.uuid4(),
        account_id=run.account_id,
        accounting_books_id=run.accounting_books_id,
        run_id=run.id,
        payer_person_id=position.payer.id,
        payer_name=display_name(position.payer),
        payer_number=position.payer.member_number,
        person_id=item.person.id,
        person_name=display_name(item.person),
        person_number=item.person.member_number,
        fee_kind_id=item.kind_id,
        title=item.title,
        period_from=item.period.first,
        period_to=item.period.last,
        due_on=item.due_on,
        amount=item.amount,
        status=FeeChargeStatus.OPEN,
        # Whoever pays by direct debit is taken up by the next run once the problem is solved
        to_collect=position.method == PaymentMethod.DIRECT_DEBIT,
    )
    db.add(charge)
    db.flush()
    for person_id in item.covers:
        db.add(
            RegisterFeeCoverage(
                person_id=person_id,
                fee_kind_id=item.kind_id,
                period_from=item.period.first,
                period_to=item.period.last,
                charge_id=charge.id,
                account_id=run.account_id,
            )
        )
    return charge


def _write_debit(
    db: Session,
    run: RegisterFeeRun,
    position: Position,
    charges: Sequence[RegisterFeeCharge],
    number: int,
) -> RegisterFeeDebit:
    """Writes the debit of a payer, marks its charges as paid and uses the mandate.

    :param db: Database session.
    :param run: The run.
    :param position: The position.
    :param charges: Its charges.
    :param number: Number within the file.
    :return: The debit.
    """
    mandate = position.mandate
    assert mandate is not None and mandate.mandate_date and mandate.mandate_reference
    assert position.sequence
    debit = RegisterFeeDebit(
        id=uuid.uuid4(),
        account_id=run.account_id,
        run_id=run.id,
        payer_person_id=position.payer.id,
        payer_name=display_name(position.payer),
        payer_number=position.payer.member_number,
        holder_name=position.holder,
        mandate_reference=mandate.mandate_reference,
        mandate_date=mandate.mandate_date,
        sequence=position.sequence,
        amount=position.amount,
        end_to_end_id=f"{run.reference}-{number}",
        purpose=_purpose(position),
        first_used_before=mandate.mandate_first_used,
        last_used_before=mandate.mandate_last_used,
    )
    db.add(debit)
    db.flush()
    for charge in charges:
        charge.status, charge.to_collect = FeeChargeStatus.PAID, False
        charge.paid_on, charge.paid_via = run.collect_on, PaymentMethod.DIRECT_DEBIT
        db.add(
            RegisterFeeDebitCharge(
                debit_id=debit.id, charge_id=charge.id, account_id=run.account_id
            )
        )
    days = [day for day in (mandate.mandate_first_used, mandate.mandate_last_used) if day]
    if not any(day >= mandate.mandate_date for day in days):
        # Days before the signature belong to the mandate before this one
        mandate.mandate_first_used = mandate.mandate_last_used = run.collect_on
    else:
        mandate.mandate_first_used = mandate.mandate_first_used or min(days)
        mandate.mandate_last_used = max(run.collect_on, *days)
    return debit


def _write_file(
    db: Session,
    settings: Settings,
    run: RegisterFeeRun,
    club: CreditorFields | None,
    debits: Sequence[tuple[RegisterFeeDebit, Position]],
) -> None:
    """Builds the file for the bank and stores it encrypted.

    :param db: Database session.
    :param settings: Settings of the app with the key for the bank data.
    :param run: The run, closed.
    :param club: Creditor data of the legal entity the run collects for.
    :param debits: The debits with their positions.
    :raises DataLockedError: When the server cannot read an IBAN.
    """
    assert run.reference is not None and run.closed_at is not None and club is not None
    content = direct_debit(
        reference=run.reference,
        created_at=to_local(run.closed_at).replace(tzinfo=None),
        collect_on=run.collect_on,
        creditor=Creditor(
            name=creditor_name(db, run.account_id, run.books_id),
            iban=data_crypto.decrypt(settings, club.iban_token),
            creditor_id=club.creditor_id,
        ),
        collections=[
            Debit(
                reference=debit.end_to_end_id,
                sequence=debit.sequence,
                name=debit.holder_name,
                iban=data_crypto.decrypt(settings, position.bank.iban_token),
                amount=debit.amount,
                mandate_reference=debit.mandate_reference,
                mandate_date=debit.mandate_date,
                purpose=debit.purpose,
            )
            for debit, position in debits
            if position.bank is not None
        ],
    )
    run.creditor_id = club.creditor_id
    run.file_token = data_crypto.encrypt(settings, content)


def _locked() -> RegisterFeeError:
    """Builds the refusal for bank data the server cannot read.

    :return: The error.
    """
    return RegisterFeeError(blocker_text(Blocker.DATA_LOCKED), 409, api_code="data_locked")


def _write(
    db: Session,
    settings: Settings,
    ctx: GroupContext,
    run: RegisterFeeRun,
    club: CreditorFields | None,
    preview: Preview,
) -> None:
    """Writes down what a run charges and collects.

    :param db: Database session.
    :param settings: Settings of the app with the key for the bank data.
    :param ctx: Group context of the request.
    :param run: The run.
    :param club: Creditor data of the legal entity the run collects for.
    :param preview: What it does.
    """
    taken = [each for each in preview.positions if not each.excluded]
    run.status, run.closed_at, run.closed_by_id = FeeRunStatus.CLOSED, now(), ctx.user.id
    run.reference = new_reference()
    run.charge_count = sum(len(each.items) for each in taken)
    run.charge_total = preview.debits.amount + preview.others.amount
    run.debit_count, run.debit_total = preview.debits.count, preview.debits.amount
    db.flush()
    debits = []
    for position in taken:
        charges = [item.charge or _write_charge(db, run, position, item) for item in position.items]
        if position.debited:
            debit = _write_debit(db, run, position, charges, len(debits) + 1)
            debits.append((debit, position))
    if debits:
        _write_file(db, settings, run, club, debits)
    db.flush()


def close_run(
    db: Session,
    settings: Settings,
    ctx: GroupContext,
    run_id: uuid.UUID,
    fingerprint: str,
    *,
    confirm_creditor_id: bool = False,
) -> RegisterFeeRun:
    """Closes a run: charges the fees and makes the file for the bank.

    :param db: Database session; flushed, not committed.
    :param settings: Settings of the app with the key for the bank data.
    :param ctx: Group context of the request.
    :param run_id: Id of the run.
    :param fingerprint: ``Preview.fingerprint`` of the preview the user saw.
    :param confirm_creditor_id: Whether they know that mandates were used for another creditor.
    :return: The run.
    :raises RegisterFeeError: 404, 409 when it is closed already, when something changed since the
        preview, when something stands in the way, also an IBAN the server cannot read, or when
        the creditor identifier changed and nobody confirmed it.
    """
    account_id = ctx.group.account_id
    lock_fees(db, account_id)
    run = _draft(db, account_id, run_id)
    club = creditor_of(db, account_id, run.books_id, lock=True)
    preview = build(db, settings, run)
    if preview.blockers:
        raise RegisterFeeError(blocker_text(preview.blockers[0]), 409)
    if preview.fingerprint != fingerprint:
        raise RegisterFeeError(
            _("Seit der Vorschau hat sich etwas geändert. Prüfe den Lauf noch einmal."),
            409,
            api_code="version_conflict",
        )
    if Caution.CREDITOR_ID_CHANGED in preview.warnings and not confirm_creditor_id:
        raise RegisterFeeError(
            _(
                "Die Gläubiger-Identifikationsnummer hat sich geändert. Bestätige, dass die "
                "Mandate auch dafür gelten."
            ),
            409,
            "confirm_creditor_id",
            api_code="creditor_id_changed",
        )
    try:
        with db.begin_nested():
            _write(db, settings, ctx, run, club, preview)
    except IntegrityError as error:
        raise RegisterFeeError(
            _("Ein Teil der Beiträge ist inzwischen berechnet. Prüfe den Lauf noch einmal."),
            409,
            api_code="version_conflict",
        ) from error
    except data_crypto.DataLockedError as error:
        raise _locked() from error
    return run


def run_file(
    db: Session, settings: Settings, ctx: GroupContext, run_id: uuid.UUID
) -> tuple[str, bytes]:
    """Reads the file for the bank, the same one every time, and logs the look at the bank data.

    :param db: Database session; flushed, not committed.
    :param settings: Settings of the app with the key for the bank data.
    :param ctx: Group context of the request.
    :param run_id: Id of a closed run.
    :return: Name and content.
    :raises RegisterFeeError: 404, or 409 for a run without a file or one the server cannot read.
    """
    run = find_run(db, ctx.group.account_id, run_id)
    if run.status != FeeRunStatus.CLOSED or not run.file_token:
        raise RegisterFeeError(
            _("Zu diesem Lauf gibt es keine Datei für die Bank."),
            409,
            api_code="nothing_to_download",
        )
    try:
        content = data_crypto.decrypt(settings, run.file_token).encode()
    except data_crypto.DataLockedError as error:
        raise _locked() from error
    people = db.scalars(
        select(RegisterPerson)
        .join(RegisterFeeDebit, RegisterFeeDebit.payer_person_id == RegisterPerson.id)
        .where(RegisterFeeDebit.run_id == run.id)
        .order_by(RegisterPerson.id)
    ).all()
    bank_log.record_many(db, ctx, bank_log.COLLECT, people)
    return f"{run.reference}.xml", content


# ---- taking a run back ---------------------------------------------------------------------


def _booked(db: Session, run: RegisterFeeRun) -> bool:
    """Tells whether the books hold the entry of a run, and keeps them so until the commit.

    Somebody may be booking the money at this moment, so the books are locked before the look.

    :param db: Database session.
    :param run: The run.
    :return: Whether the treasurer booked the money, so the bank did collect it.
    """
    books = bookkeeping()
    if books is None or run.books_id not in books[1].keeping(db, [run.books_id]):
        return False
    books[1].lock(db, [run.books_id])
    state = books[1].states(db, run.books_id, FEE_RUN_KIND, [run.id]).get(run.id)
    return state is not None and state.status == SourceStatus.BOOKED


def collection_due(run: RegisterFeeRun) -> bool:
    """Tells whether the bank may have collected the money of a run already.

    :param run: A closed run.
    :return: ``True`` from the day of the debit on, unless nothing was to be debited.
    """
    return bool(run.debit_count) and today() >= run.collect_on


def release_mandate(db: Session, run: RegisterFeeRun, debit: RegisterFeeDebit) -> None:
    """Forgets that a debit used its mandate, because the bank never carried it out.

    A first debit that was refused before its day has to be sent as a first one again (``FRST``).
    One that came back afterwards did use the mandate, the next one is a recurring debit.

    :param db: Database session; not flushed.
    :param run: The run of the debit.
    :param debit: The debit.
    """
    mandate = mandate_of(db, debit.payer_person_id, run.account_id, run.books_id)
    if (
        mandate is not None
        and mandate.mandate_reference == debit.mandate_reference
        and mandate.mandate_date == debit.mandate_date
        and mandate.mandate_last_used == run.collect_on
    ):
        mandate.mandate_first_used = debit.first_used_before
        mandate.mandate_last_used = debit.last_used_before


def cancel_run(
    db: Session, ctx: GroupContext, run_id: uuid.UUID, *, confirm_not_collected: bool = False
) -> RegisterFeeRun:
    """Takes back a run whose file the bank did not carry out.

    What it charged goes, except what was paid otherwise or waived meanwhile; charges of earlier
    runs are open again. The mandates say what they said before, so a first debit stays the first
    one.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param run_id: Id of a closed run.
    :param confirm_not_collected: Whether the user says that the bank did not collect, needed from
        the day of the debit on: the next run would take the money a second time.
    :return: The run, cancelled; its debits stay as a record.
    :raises RegisterFeeError: 404, or 409 when it is not closed, a debit came back, the books
        hold the money or the confirmation is missing.
    """
    account_id = ctx.group.account_id
    lock_fees(db, account_id)
    run = find_run(db, account_id, run_id, lock=True)
    if run.status != FeeRunStatus.CLOSED:
        raise RegisterFeeError(_("Nur ein abgeschlossener Lauf lässt sich zurücknehmen."), 409)
    debits = run_debits(db, run)
    if any(each.returned_on for each in debits) or _booked(db, run):
        raise RegisterFeeError(
            _("Die Bank hat diesen Lauf schon ausgeführt. Trage Rücklastschriften einzeln ein."),
            409,
            api_code="already_done",
        )
    if collection_due(run) and not confirm_not_collected:
        raise RegisterFeeError(
            _(
                "Der Tag des Einzugs ist erreicht. Bestätige, dass die Bank nichts eingezogen "
                "hat, sonst zieht der nächste Lauf doppelt ein."
            ),
            409,
            "confirm_not_collected",
            api_code="collection_due",
        )
    for debit in debits:
        release_mandate(db, run, debit)
    collected = {
        link.charge_id: link
        for link in db.scalars(
            select(RegisterFeeDebitCharge)
            .join(RegisterFeeDebit, RegisterFeeDebit.id == RegisterFeeDebitCharge.debit_id)
            .where(RegisterFeeDebit.run_id == run.id)
        )
    }
    for charge in db.scalars(
        select(RegisterFeeCharge)
        .where((RegisterFeeCharge.run_id == run.id) | RegisterFeeCharge.id.in_(collected))
        .execution_options(populate_existing=True)
    ).all():
        if charge.id in collected:
            db.delete(collected[charge.id])
            charge.status, charge.to_collect = FeeChargeStatus.OPEN, True
            charge.paid_on = charge.paid_via = None
        db.flush()
        if charge.run_id == run.id and charge.status == FeeChargeStatus.OPEN:
            db.delete(charge)
    run.status, run.cancelled_at, run.file_token = FeeRunStatus.CANCELLED, now(), ""
    db.flush()
    return run
