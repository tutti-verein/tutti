# SPDX-License-Identifier: AGPL-3.0-or-later
"""Qualifications and teacher data of the card index (#718).

Two parts that belong together.

**Qualifications of a person** (``register_qualifications``): a badge, course or card from the
value list ``qualification`` of the club with the day it was earned, an optional last day it
counts (``valid_to``, empty = never expires), a remark and the proof as a file in the store
(below the folder of the person, so deleting the person or the account takes it with it; its size
counts in the storage of the account). A person may hold the same qualification several times, a
renewed first-aid course is a second entry. The extended certificate of good conduct is entered
the same way with the day of inspection and *no* file: its content is never kept. Every change
writes an event to the history of the person: the name and the days, never more.

**Overview** (``list_qualifications``, ``expiring_soon``): all entries of the club with a filter
by qualification, state and name. The state of an entry is ``valid``, ``expiring`` (it ends
within ``EXPIRING_DAYS``) or ``expired``. Only the entry that leads a person and qualification
(the open one, else the one ending last) can be ``expiring`` or ``expired``: an old entry that a
renewal replaced is ``superseded`` and never warns. People who left or died are not warned about.

**Teacher data** (``register_teachers``): instruments, number of students, weekly hours, hourly
rate and a remark of a person who teaches. The hourly rate belongs to the fees: it is read and
written only with ``mitglieder.beitraege`` and never reaches the history. Nothing here commits;
the caller owns the transaction.
"""

import secrets
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any, BinaryIO

from fastapi import Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.amounts import plain_amount
from tutti.attachment_files import AttachmentFileError, prepare_file
from tutti.clock import today
from tutti.config import Settings
from tutti.date_limits import check_days
from tutti.file_cleanup import delete_after_commit, delete_after_rollback
from tutti.filestore import file_store
from tutti.history.service import record_event
from tutti.i18n import _
from tutti.models import (
    AttachmentKind,
    QuotaMetric,
    RegisterPerson,
    RegisterPersonQualification,
    RegisterStatusPeriod,
    RegisterTeacher,
    RegisterValue,
    ValueKind,
)
from tutti.modules.mitglieder.history import PERSON_KIND
from tutti.modules.mitglieder.register import LEFT, running_on
from tutti.quotas.usage import book, ensure_room

# Longest remark and teacher instruments text, the proof size and the people one list shows
MAX_REMARK = 255
MAX_INSTRUMENTS = 255
MAX_PROOF_BYTES = 10 * 1024 * 1024
# An entry that ends within this many days is "expiring"; the start page (#725) asks the same
EXPIRING_DAYS = 60
# Highest numbers a teacher record takes (the columns are ``Numeric(5, 2)``/``Numeric(8, 2)``)
MAX_STUDENTS = 10_000
MAX_WEEKLY_HOURS = Decimal("168")
MAX_HOURLY_RATE = Decimal("9999.99")
# Status names of people who are gone: no warning about their expiring proofs


class QualificationState(StrEnum):
    """Where an entry stands today."""

    VALID = "valid"
    EXPIRING = "expiring"
    EXPIRED = "expired"
    SUPERSEDED = "superseded"


# The states that warn; they leave out people who are gone
_WARNING_STATES = frozenset({QualificationState.EXPIRING, QualificationState.EXPIRED})


class RegisterQualificationError(ValueError):
    """A change of a qualification or teacher data that is refused; the message is for the user."""

    def __init__(
        self, message: str, status: int, field: str | None = None, *, api_code: str = ""
    ) -> None:
        """Stores the message and the HTTP status the API answers with.

        :param message: German text for the user, empty for a plain 404.
        :param status: ``404`` (unknown entry or value), ``403`` (hourly rate without the fees
            right), ``409`` (archived qualification) or ``422`` (wrong input).
        :param field: Form field of the web dialog the message belongs to, ``None`` when unknown.
        :param api_code: Code for an app (``api/errors.py``), empty for the one of the status.
        """
        super().__init__(message)
        self.status = status
        self.field = field
        self.api_code = api_code


@dataclass(frozen=True)
class QualificationEntry:
    """A qualification of a person with its value list entry."""

    entry: RegisterPersonQualification
    kind: RegisterValue


@dataclass(frozen=True)
class QualificationRow:
    """An entry of the overview of the club.

    :param person: The person.
    :param entry: The entry.
    :param kind: Its value list entry.
    :param state: ``valid``, ``expiring``, ``expired`` or ``superseded``.
    :param days_left: Days until ``valid_to`` (negative when over), ``None`` without an end.
    """

    person: RegisterPerson
    entry: RegisterPersonQualification
    kind: RegisterValue
    state: QualificationState
    days_left: int | None


def display_name(person: RegisterPerson) -> str:
    """Writes the name of a person the way the lists show it.

    :param person: The person.
    :return: ``first last`` without empty parts.
    """
    return " ".join(part for part in (person.first_name, person.last_name) if part)


def state_of(
    entry: RegisterPersonQualification, on: date, *, leading: bool = True
) -> QualificationState:
    """Tells where an entry stands on a day.

    :param entry: The entry.
    :param on: The day to judge by.
    :param leading: ``False`` for an entry a later one of the same qualification replaced.
    :return: ``superseded`` for a replaced entry, else ``expired`` after the last day,
        ``expiring`` within ``EXPIRING_DAYS`` of it, otherwise ``valid``.
    """
    if not leading:
        return QualificationState.SUPERSEDED
    if entry.valid_to is None:
        return QualificationState.VALID
    if entry.valid_to < on:
        return QualificationState.EXPIRED
    if entry.valid_to <= on + timedelta(days=EXPIRING_DAYS):
        return QualificationState.EXPIRING
    return QualificationState.VALID


def days_left(entry: RegisterPersonQualification, on: date | None = None) -> int | None:
    """Counts the days until an entry ends.

    :param entry: The entry.
    :param on: The day to count from, today by default.
    :return: Days until ``valid_to``, negative when over, ``None`` for an entry without an end.
    """
    if entry.valid_to is None:
        return None
    return (entry.valid_to - (on or today())).days


def _lead_key(entry: RegisterPersonQualification) -> tuple[date, date]:
    """Orders the entries of one person and qualification: the leading one sorts last.

    :param entry: The entry.
    :return: The end day (open = latest possible) and the day it was earned (unknown = earliest).
    """
    return (entry.valid_to or date.max, entry.obtained_on or date.min)


# ---- qualifications of a person -----------------------------------------------------------


def find_kind(db: Session, account_id: uuid.UUID, value_id: uuid.UUID) -> RegisterValue:
    """Loads an entry of the qualification list of the club.

    :param db: Database session.
    :param account_id: The club.
    :param value_id: Id of the value.
    :return: The value.
    :raises RegisterQualificationError: 404 for an unknown value, one of another club or of
        another list.
    """
    value = db.get(RegisterValue, value_id)
    if value is None or value.account_id != account_id or value.kind != ValueKind.QUALIFICATION:
        raise RegisterQualificationError("", 404)
    return value


def person_qualifications(
    db: Session, person: RegisterPerson, on: date | None = None
) -> list[tuple[QualificationEntry, QualificationState]]:
    """Lists the qualifications of a person by their order in the list, newest first.

    :param db: Database session.
    :param person: The person.
    :param on: The day to judge by, today by default.
    :return: Entries with their state.
    """
    day = on or today()
    rows = db.execute(
        select(RegisterPersonQualification, RegisterValue)
        .join(RegisterValue, RegisterValue.id == RegisterPersonQualification.kind_value_id)
        .where(RegisterPersonQualification.person_id == person.id)
    ).all()
    leaders: dict[uuid.UUID, RegisterPersonQualification] = {}
    for entry, kind in rows:
        best = leaders.get(kind.id)
        if best is None or _lead_key(entry) > _lead_key(best):
            leaders[kind.id] = entry
    found = [
        (
            QualificationEntry(entry, kind),
            state_of(entry, day, leading=leaders[kind.id].id == entry.id),
        )
        for entry, kind in rows
    ]
    found.sort(
        key=lambda item: (
            item[0].kind.position,
            item[0].kind.name,
            -(item[0].entry.obtained_on or date.min).toordinal(),
        )
    )
    return found


def find_entry(db: Session, person: RegisterPerson, entry_id: uuid.UUID) -> QualificationEntry:
    """Loads a qualification of a person.

    :param db: Database session.
    :param person: The person.
    :param entry_id: Id of the entry.
    :return: The entry with its value.
    :raises RegisterQualificationError: 404 for an unknown entry or one of another person.
    """
    entry = db.get(RegisterPersonQualification, entry_id)
    if entry is None or entry.person_id != person.id:
        raise RegisterQualificationError("", 404)
    return QualificationEntry(entry, db.get(RegisterValue, entry.kind_value_id))  # type: ignore[arg-type]


def _check_remark(value: str | None) -> str:
    """Trims the remark and checks its length.

    :param value: The text, ``None`` for empty.
    :return: The trimmed text.
    :raises RegisterQualificationError: 422 for a text that is too long.
    """
    text = (value or "").strip()
    if len(text) > MAX_REMARK:
        raise RegisterQualificationError(
            _("Höchstens %(max)d Zeichen.") % {"max": MAX_REMARK}, 422, "remark"
        )
    return text


def _field_error(message: str, field: str) -> RegisterQualificationError:
    """Builds the refusal of a wrong input that names its field.

    :param message: German text for the user.
    :param field: Name of the field.
    :return: The error, 422.
    """
    return RegisterQualificationError(message, 422, field)


def _check_days(
    obtained_on: date | None,
    valid_to: date | None,
    entry: RegisterPersonQualification | None = None,
) -> None:
    """Checks the two days of an entry.

    :param obtained_on: Day it was earned, not in the future; ``None`` when nobody knows it (#722).
    :param valid_to: Last day it counts, ``None`` for no end.
    :param entry: The entry being changed, ``None`` for a new one.
    :raises RegisterQualificationError: 422 for an odd day or an end before the start.
    """
    check_days(_field_error, entry, obtained_on=obtained_on, valid_to=valid_to)
    if obtained_on is None:
        return
    if obtained_on > today():
        raise RegisterQualificationError(
            _("Das Datum darf nicht in der Zukunft liegen."), 422, "obtained_on"
        )
    if valid_to is not None and valid_to < obtained_on:
        raise RegisterQualificationError(
            _("Das Ende darf nicht vor dem Datum liegen."), 422, "valid_to"
        )


def _describe(kind: RegisterValue, entry: RegisterPersonQualification) -> str:
    """Writes an entry for the history of the person.

    :param kind: Its value.
    :param entry: The entry.
    :return: The name with the day (``?`` when unknown) and, when there is one, the end.
    """
    text = f"{kind.name} ({entry.obtained_on.strftime('%d.%m.%Y') if entry.obtained_on else '?'}"
    if entry.valid_to:
        text += f" – {entry.valid_to.strftime('%d.%m.%Y')}"
    return text + ")"


def _log(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    key: str,
    before: str | None,
    after: str | None,
) -> None:
    """Writes a change to the history of the person.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param person: The person.
    :param key: The field of the history (``qualifications`` or ``teacher``).
    :param before: Description before, ``None`` when new.
    :param after: Description after, ``None`` when gone.
    """
    if before == after:
        return
    record_event(
        db,
        group_id=ctx.group.id,
        kind=PERSON_KIND,
        object_id=person.id,
        event="updated",
        data={key: [before, after]},
    )


def add_entry(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    kind: RegisterValue,
    *,
    obtained_on: date | None,
    valid_to: date | None = None,
    remark: str | None = None,
) -> RegisterPersonQualification:
    """Enters a qualification for a person.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The person.
    :param kind: The value; an archived one cannot be given.
    :param obtained_on: Day it was earned or checked, ``None`` when nobody knows it.
    :param valid_to: Last day it counts, ``None`` for no end.
    :param remark: Free remark.
    :return: The entry.
    :raises RegisterQualificationError: 404 for a value of another club, 409 for an archived
        value, 422 for a missing or odd day.
    """
    if kind.account_id != person.account_id or kind.kind != ValueKind.QUALIFICATION:
        raise RegisterQualificationError("", 404)
    if kind.archived:
        raise RegisterQualificationError(
            _("Diese Qualifikation ist archiviert."), 409, "kind_value_id", api_code="archived"
        )
    _check_days(obtained_on, valid_to)
    entry = RegisterPersonQualification(
        account_id=person.account_id,
        person_id=person.id,
        kind_value_id=kind.id,
        obtained_on=obtained_on,
        valid_to=valid_to,
        remark=_check_remark(remark),
        created_by_id=ctx.user.id,
    )
    db.add(entry)
    db.flush()
    _log(db, ctx, person, "qualifications", None, _describe(kind, entry))
    return entry


def update_entry(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    found: QualificationEntry,
    changes: Mapping[str, Any],
) -> RegisterPersonQualification:
    """Changes the days or the remark of a qualification of a person.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The person.
    :param found: The entry with its value.
    :param changes: Any of ``obtained_on``, ``valid_to`` and ``remark``; keys left out stay.
    :return: The entry.
    :raises RegisterQualificationError: 422 for a missing or odd day.
    """
    entry = found.entry
    before = _describe(found.kind, entry)
    obtained_on = changes.get("obtained_on", entry.obtained_on)
    valid_to = changes.get("valid_to", entry.valid_to)
    _check_days(obtained_on, valid_to, entry)
    entry.obtained_on = obtained_on
    entry.valid_to = valid_to
    if "remark" in changes:
        entry.remark = _check_remark(changes["remark"])
    db.flush()
    _log(db, ctx, person, "qualifications", before, _describe(found.kind, entry))
    return entry


def delete_entry(
    db: Session,
    settings: Settings,
    ctx: GroupContext,
    person: RegisterPerson,
    found: QualificationEntry,
) -> None:
    """Removes a qualification of a person with its proof.

    :param db: Database session; flushed, not committed.
    :param settings: Settings naming the file store.
    :param ctx: Group context of the request.
    :param person: The person.
    :param found: The entry with its value.
    """
    entry = found.entry
    _log(db, ctx, person, "qualifications", _describe(found.kind, entry), None)
    drop_proof_file(db, settings, entry, group_id=ctx.group.id)
    db.delete(entry)
    db.flush()


# ---- proof --------------------------------------------------------------------------------


def read_proof_upload(stream: BinaryIO, limit: int = MAX_PROOF_BYTES) -> bytes:
    """Reads an uploaded proof into memory, one byte more than the limit allows.

    :param stream: The ``file`` of an ``UploadFile``.
    :param limit: Largest accepted size.
    :return: The bytes; ``set_proof`` refuses them when they are too many.
    """
    return stream.read(limit + 1)


def proof_key(entry: RegisterPersonQualification, suffix: str) -> str:
    """Builds a fresh storage key for the proof of an entry.

    :param entry: The entry.
    :param suffix: File suffix with a dot (``.pdf``, ``.jpg``).
    :return: Key ``accounts/<account>/register/<person>/qualifications/<entry>-<token><suffix>``.
    """
    return (
        f"accounts/{entry.account_id}/register/{entry.person_id}/qualifications/"
        f"{entry.id}-{secrets.token_hex(6)}{suffix}"
    )


def set_proof(
    db: Session,
    settings: Settings,
    ctx: GroupContext,
    found: QualificationEntry,
    content: bytes,
    filename: str | None,
) -> None:
    """Checks a proof and stores it, replacing the previous one.

    The file is judged by its content: a PDF or a picture (JPEG, PNG, WebP, HEIC), pictures are
    turned upright and written again without metadata.

    :param db: Database session; flushed, not committed.
    :param settings: Settings naming the file store and the quota.
    :param ctx: Group context of the request (its group owns the storage booking).
    :param found: The entry with its value.
    :param content: The uploaded bytes.
    :param filename: Name of the upload, kept for the download.
    :raises RegisterQualificationError: 422 for a file that is too large, empty or neither PDF
        nor picture.
    :raises QuotaExceededError: When the storage of the account is full.
    """
    entry = found.entry
    if len(content) > MAX_PROOF_BYTES:
        raise RegisterQualificationError(
            _("Die Datei ist zu groß (höchstens %(size)d MB).")
            % {"size": MAX_PROOF_BYTES // (1024 * 1024)},
            422,
            "file",
        )
    try:
        prepared = prepare_file(content, AttachmentKind.DOCUMENT)
    except AttachmentFileError as error:
        raise RegisterQualificationError(str(error), 422, "file") from error
    # Replacing a file by a smaller one needs no room, so a full storage never blocks that
    if not entry.proof_key or len(prepared.content) > entry.proof_size_bytes:
        ensure_room(db, settings, entry.account_id, QuotaMetric.STORAGE)
    store = file_store(settings)
    key = proof_key(entry, prepared.suffix)
    delete_after_rollback(db, store, [key])
    store.write_bytes(key, prepared.content)
    old_key, old_size = entry.proof_key, entry.proof_size_bytes
    entry.proof_key = key
    entry.proof_type = prepared.content_type
    entry.proof_name = (filename or "").strip()[:255] or f"{found.kind.name}{prepared.suffix}"
    entry.proof_size_bytes = len(prepared.content)
    book(
        db,
        entry.account_id,
        QuotaMetric.STORAGE,
        len(prepared.content) - old_size,
        group_id=ctx.group.id,
        ref=f"register-qualification:{entry.id}",
    )
    if old_key:
        delete_after_commit(db, store, [old_key])
    db.flush()


def drop_proof_file(
    db: Session,
    settings: Settings,
    entry: RegisterPersonQualification,
    *,
    group_id: uuid.UUID | None = None,
) -> bool:
    """Empties the proof columns, gives the bytes back to the counter and drops the file.

    The file goes after the commit.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store.
    :param entry: The entry.
    :param group_id: Group the booking belongs to, for the statistics.
    :return: ``True`` when there was a proof.
    """
    key, size = entry.proof_key, entry.proof_size_bytes
    if not key:
        return False
    entry.proof_key = None
    entry.proof_name = ""
    entry.proof_type = ""
    entry.proof_size_bytes = 0
    book(
        db,
        entry.account_id,
        QuotaMetric.STORAGE,
        -size,
        group_id=group_id,
        ref=f"register-qualification:{entry.id}",
    )
    delete_after_commit(db, file_store(settings), [key])
    return True


def drop_person_files(
    db: Session,
    settings: Settings,
    person: RegisterPerson,
    *,
    group_id: uuid.UUID | None = None,
) -> None:
    """Drops the proofs of all qualifications of a person; used when the person is deleted.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store.
    :param person: The person.
    :param group_id: Group the booking belongs to, for the statistics.
    """
    for entry in db.scalars(
        select(RegisterPersonQualification).where(
            RegisterPersonQualification.person_id == person.id,
            RegisterPersonQualification.proof_key.is_not(None),
        )
    ):
        drop_proof_file(db, settings, entry, group_id=group_id)


def proof_response(
    request: Request, settings: Settings, entry: RegisterPersonQualification
) -> Response:
    """Sends the proof of an entry as a download.

    :param request: Current request.
    :param settings: Settings naming the file store.
    :param entry: The entry.
    :return: The file with its name.
    :raises FileNotFoundError: When the entry has no proof or the file is gone.
    """
    if not entry.proof_key:
        raise FileNotFoundError(str(entry.id))
    return file_store(settings).response(
        request,
        entry.proof_key,
        entry.proof_type or "application/octet-stream",
        {"Cache-Control": "private, no-cache"},
        filename=entry.proof_name or None,
    )


# ---- overview of the club -----------------------------------------------------------------


def _gone_people(db: Session, account_id: uuid.UUID, on: date) -> set[uuid.UUID]:
    """Finds the people whose running status says they left or died.

    :param db: Database session.
    :param account_id: The club.
    :param on: The day.
    :return: Ids of the people with a running status "Ausgetreten" or "Verstorben".
    """
    rows = db.scalars(
        select(RegisterStatusPeriod.person_id)
        .join(RegisterValue, RegisterValue.id == RegisterStatusPeriod.value_id)
        .join(RegisterPerson, RegisterPerson.id == RegisterStatusPeriod.person_id)
        .where(
            RegisterPerson.account_id == account_id,
            running_on(RegisterStatusPeriod, on),
            RegisterValue.meaning.in_(LEFT),
        )
    )
    return set(rows)


def list_qualifications(
    db: Session,
    account_id: uuid.UUID,
    *,
    kind_id: uuid.UUID | None = None,
    state: QualificationState | None = None,
    search: str | None = None,
    on: date | None = None,
) -> list[QualificationRow]:
    """Lists the qualifications of the whole club, the ones ending soonest first.

    :param db: Database session.
    :param account_id: The club.
    :param kind_id: Only this qualification.
    :param state: Only entries in this state; ``expiring`` and ``expired`` leave out people who
        left or died.
    :param search: Part of the name or the member number of the person, ignoring case.
    :param on: The day to judge by, today by default.
    :return: Rows ordered by end day (entries without an end last), then by name.
    """
    day = on or today()
    query = (
        select(RegisterPersonQualification, RegisterValue, RegisterPerson)
        .join(RegisterValue, RegisterValue.id == RegisterPersonQualification.kind_value_id)
        .join(RegisterPerson, RegisterPerson.id == RegisterPersonQualification.person_id)
        .where(RegisterPersonQualification.account_id == account_id)
    )
    found = db.execute(query).all()
    leaders: dict[tuple[uuid.UUID, uuid.UUID], RegisterPersonQualification] = {}
    for entry, kind, person in found:
        key = (person.id, kind.id)
        best = leaders.get(key)
        if best is None or _lead_key(entry) > _lead_key(best):
            leaders[key] = entry
    gone = _gone_people(db, account_id, day) if state in _WARNING_STATES else set()
    needle = (search or "").strip().casefold()
    rows: list[QualificationRow] = []
    for entry, kind, person in found:
        if kind_id is not None and kind.id != kind_id:
            continue
        if needle and needle not in f"{display_name(person)} {person.member_number}".casefold():
            continue
        entry_state = state_of(entry, day, leading=leaders[(person.id, kind.id)].id == entry.id)
        if state is not None and entry_state != state:
            continue
        if state in _WARNING_STATES and person.id in gone:
            continue
        days_left_ = days_left(entry, day)
        rows.append(QualificationRow(person, entry, kind, entry_state, days_left_))
    rows.sort(
        key=lambda row: (
            row.entry.valid_to or date.max,
            row.person.last_name.casefold(),
            row.person.first_name.casefold(),
            row.kind.position,
            row.entry.id,
        )
    )
    return rows


def expiring_soon(
    db: Session, account_id: uuid.UUID, days: int = EXPIRING_DAYS, on: date | None = None
) -> list[QualificationRow]:
    """Lists the proofs that end within the next days, for the start page (#725).

    :param db: Database session.
    :param account_id: The club.
    :param days: How far ahead to look, at most ``EXPIRING_DAYS`` (the state "expiring" ends there).
    :param on: The day to count from, today by default.
    :return: The leading entries of people still in the club whose end lies from ``on`` up to
        ``days`` later, soonest first.
    """
    day = on or today()
    last = day + timedelta(days=days)
    rows = list_qualifications(db, account_id, state=QualificationState.EXPIRING, on=day)
    return [row for row in rows if row.entry.valid_to is not None and row.entry.valid_to <= last]


# ---- teacher data -------------------------------------------------------------------------


def get_teacher(db: Session, person: RegisterPerson) -> RegisterTeacher | None:
    """Loads the teacher data of a person.

    :param db: Database session.
    :param person: The person.
    :return: The row, ``None`` when nothing is kept.
    """
    return db.get(RegisterTeacher, person.id)


def _check_number(value: Any, field: str, *, upper: Decimal, places: int) -> Decimal | None:
    """Reads a non-negative number with a limited number of decimals.

    :param value: A number, a text such as ``"12,50"`` or ``None``/empty for "not stated".
    :param field: Form field for the message.
    :param upper: Highest value allowed.
    :param places: Decimals kept; more are refused, not rounded.
    :return: The number, ``None`` for "not stated".
    :raises RegisterQualificationError: 422 for text that is no number, a negative or too large one.
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        number = Decimal(str(value).strip().replace(",", "."))
    except InvalidOperation as error:
        raise RegisterQualificationError(_("Das ist keine Zahl."), 422, field) from error
    if not number.is_finite() or number < 0 or number > upper:
        raise RegisterQualificationError(_("Die Zahl ist nicht möglich."), 422, field)
    if number != number.quantize(Decimal(1).scaleb(-places)):
        raise RegisterQualificationError(
            _("Höchstens %(n)d Nachkommastellen.") % {"n": places}, 422, field
        )
    return number


def _teacher_summary(row: RegisterTeacher | None) -> str | None:
    """Describes the teacher data for the history, without the hourly rate.

    :param row: The row or ``None``.
    :return: Instruments, students and hours; ``None`` for no row.
    """
    if row is None:
        return None
    parts = [row.instruments]
    if row.students is not None:
        parts.append(_("%(n)d Schüler") % {"n": row.students})
    if row.weekly_hours is not None:
        parts.append(_("%(h)s Wochenstunden") % {"h": f"{row.weekly_hours:g}"})
    return ", ".join(part for part in parts if part) or _("angelegt")


def set_teacher(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    changes: Mapping[str, Any],
    *,
    may_set_rate: bool,
) -> RegisterTeacher:
    """Creates or changes the teacher data of a person.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The person.
    :param changes: Any of ``instruments``, ``students``, ``weekly_hours``, ``hourly_rate`` and
        ``remark``; keys left out stay, ``None`` or an empty text clears a number.
    :param may_set_rate: Whether the caller holds ``mitglieder.beitraege``.
    :return: The row.
    :raises RegisterQualificationError: 403 for an hourly rate without the fees right, 422 for
        odd input.
    """
    if "hourly_rate" in changes and not may_set_rate:
        raise RegisterQualificationError(
            _("Den Stundensatz darf nur ändern, wer die Beiträge verwaltet."), 403, "hourly_rate"
        )
    row = db.get(RegisterTeacher, person.id)
    before = _teacher_summary(row)
    if row is None:
        row = RegisterTeacher(person_id=person.id, account_id=person.account_id)
        db.add(row)
    if "instruments" in changes:
        text = (changes["instruments"] or "").strip()
        if len(text) > MAX_INSTRUMENTS:
            raise RegisterQualificationError(
                _("Höchstens %(max)d Zeichen.") % {"max": MAX_INSTRUMENTS}, 422, "instruments"
            )
        row.instruments = text
    if "students" in changes:
        number = _check_number(
            changes["students"], "students", upper=Decimal(MAX_STUDENTS), places=0
        )
        row.students = None if number is None else int(number)
    if "weekly_hours" in changes:
        row.weekly_hours = _check_number(
            changes["weekly_hours"], "weekly_hours", upper=MAX_WEEKLY_HOURS, places=2
        )
    rate_changed = False
    if "hourly_rate" in changes:
        raw = changes["hourly_rate"]
        # Only typed text: the API sends a number, whose "1.000" is one euro. A lone "€" stays as
        # it is and is refused, only an empty field clears the rate
        typed = (plain_amount(raw) or raw) if isinstance(raw, str) else raw
        rate = _check_number(typed, "hourly_rate", upper=MAX_HOURLY_RATE, places=2)
        rate_changed = rate != row.hourly_rate
        row.hourly_rate = rate
    if "remark" in changes:
        row.remark = _check_remark(changes["remark"])
    db.flush()
    after = _teacher_summary(row)
    if rate_changed:
        after = f"{after}, {_('Stundensatz geändert')}"
    _log(db, ctx, person, "teacher", before, after)
    return row


def delete_teacher(
    db: Session, ctx: GroupContext, person: RegisterPerson, *, may_set_rate: bool = False
) -> bool:
    """Removes the teacher data of a person.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The person.
    :param may_set_rate: Whether the member holds the fees right; the row carries the hourly rate,
        so without the right a row with a rate cannot be removed.
    :return: ``True`` when there was a row.
    :raises RegisterQualificationError: 403 for a row with an hourly rate without the fees right.
    """
    row = db.get(RegisterTeacher, person.id)
    if row is None:
        return False
    if row.hourly_rate is not None and not may_set_rate:
        raise RegisterQualificationError(
            _("Den Stundensatz darf nur ändern, wer die Beiträge verwaltet."), 403, "hourly_rate"
        )
    _log(db, ctx, person, "teacher", _teacher_summary(row), None)
    db.delete(row)
    db.flush()
    return True
