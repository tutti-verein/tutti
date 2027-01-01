# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shared rules of the committee services (#592): errors, text checks, people, locking.

The services of the module (``meetings``, ``items``, ``topics``, ``decisions``, ``tasks``) are the
only code that writes committee rows, so history and the change numbers of the offline sync stay
complete. Input that breaks a rule raises ``CommitteeError`` with a German message and the form
field it belongs to; an id of another group raises ``LookupError`` (``loading.py``), which routes
turn into 404.

Importing this module registers the mapper events (``events.py``), so every service has them.
"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, time
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.change_seq import lock_groups
from tutti.db import RowGoneError
from tutti.i18n import _
from tutti.models import (
    CommitteeAppointment,
    CommitteeDecision,
    CommitteeItem,
    CommitteeLetter,
    CommitteeLetterTemplate,
    CommitteeMeeting,
    CommitteeSeat,
    CommitteeTask,
    CommitteeTaskAssignee,
    CommitteeTopic,
    Group,
    MeetingStatus,
    Membership,
    User,
)
from tutti.models.base import Base
from tutti.modules.ausschuss import events  # noqa: F401  (registers the change numbers)

# Longest name or title, as in the columns
MAX_NAME = 200
# Longest Markdown text (preparation, result, description, decision, note)
MAX_TEXT = 50_000
# Highest head count of a general meeting and most votes of one kind, a sanity bound
MAX_HEADS = 1_000_000
# Times of day are on a quarter of an hour, like in the module "Organisation" (decision of
# 05.12.2026, confirmed for #592)
QUARTER_HOUR = 15
# Statuses in which the minutes may not be written: they wait for signatures or are final
LOCKED_STATUSES = (MeetingStatus.SIGNING, MeetingStatus.FINAL)


class CommitteeError(ValueError):
    """Input the committee cannot take, with a German message for the person who entered it.

    :param message: German message.
    :param field: Name of the form field the message belongs to, ``None`` for the whole entry.
    """

    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


def check_votes(votes: int | None, field: str, stored: int | None = None) -> None:
    """Refuses a number of votes nobody can have counted.

    :param votes: Entered number, ``None`` for not counted.
    :param field: Form field for the message.
    :param stored: Number noted before, which is never refused.
    :raises CommitteeError: when it is negative or above ``MAX_HEADS``.
    """
    if votes is None or votes == stored:
        return
    if votes < 0:
        raise CommitteeError(_("Stimmen können nicht negativ sein."), field)
    if votes > MAX_HEADS:
        raise CommitteeError(_("Höchstens {limit} Stimmen.").format(limit=MAX_HEADS), field)


class MeetingLocked(CommitteeError):
    """The meeting is in ``signing`` or ``final`` and cannot be written.

    :param meeting: The meeting as it is now.
    """

    api_code = "closed"

    def __init__(self, meeting: CommitteeMeeting) -> None:
        super().__init__(
            _(
                "Das Protokoll ist abgeschlossen und kann nicht mehr geändert werden. "
                "Zum Ändern muss die Sitzung wieder geöffnet werden."
            )
        )
        self.meeting = meeting


class RulesFixed(CommitteeError):
    """The meeting is no longer ``planned``, its rules of procedure stay as they are (#1449)."""

    api_code = "conflict"

    def __init__(self) -> None:
        super().__init__(_("Nur bei einer geplanten Sitzung lassen sich die Regeln ändern."))


class CastingVoteUsed(CommitteeError):
    """The chair has decided a tie in the meeting, so its rules keep the casting vote (#1449).

    A meeting can be planned again after it ran (cancelled and set again), with its decisions.
    """

    api_code = "conflict"

    def __init__(self) -> None:
        super().__init__(
            _(
                "Ein Beschluss dieser Sitzung ist per Stichentscheid gefallen, deshalb bleibt der "
                "Stichentscheid eingeschaltet."
            ),
            "casting_vote",
        )


class DecisionNumbered(CommitteeError):
    """A decision with a number cannot be deleted; it is revoked or replaced instead."""

    api_code = "closed"

    def __init__(self) -> None:
        super().__init__(
            _(
                "Ein nummerierter Beschluss kann nicht gelöscht werden. "
                "Heben Sie ihn stattdessen auf oder ersetzen Sie ihn."
            )
        )


class MinutesKept(CommitteeError):
    """A meeting whose minutes were closed once, or that holds numbered decisions, stays."""

    api_code = "closed"

    def __init__(self) -> None:
        super().__init__(
            _(
                "Die Sitzung hat eine abgeschlossene Fassung des Protokolls oder nummerierte "
                "Beschlüsse und kann deshalb nicht gelöscht werden."
            )
        )


class ItemConflict(CommitteeError):
    """Somebody else changed the agenda item since the caller loaded it.

    :param item: The item as it is now.
    """

    api_code = "version_conflict"

    def __init__(self, item: CommitteeItem) -> None:
        super().__init__(
            _(
                "Der Punkt wurde inzwischen von jemand anderem geändert. Bitte sieh ihn dir "
                "noch einmal an."
            ),
            "version",
        )
        self.item = item


@dataclass(frozen=True)
class Person:
    """A person as entered: a membership of the group or a free-text name.

    :param membership_id: Membership of the group; wins over ``name``.
    :param name: Free-text name for someone without an account.
    """

    membership_id: uuid.UUID | None = None
    name: str | None = None


def text_or_none(value: str | None, field: str, label: str, limit: int = MAX_NAME) -> str | None:
    """Trims a text and checks its length.

    :param value: Entered text.
    :param field: Form field for the message.
    :param label: German name of the field.
    :param limit: Most characters.
    :return: The trimmed text, ``None`` when empty.
    :raises CommitteeError: when it is too long.
    """
    trimmed = (value or "").strip()
    if len(trimmed) > limit:
        raise CommitteeError(
            _("{label} darf höchstens {limit} Zeichen lang sein.").format(label=label, limit=limit),
            field,
        )
    return trimmed or None


def required_text(value: str | None, field: str, label: str, limit: int = MAX_NAME) -> str:
    """Trims a text that must not be empty.

    :param value: Entered text.
    :param field: Form field for the message.
    :param label: German name of the field.
    :param limit: Most characters.
    :return: The trimmed text.
    :raises CommitteeError: when it is empty or too long.
    """
    trimmed = text_or_none(value, field, label, limit)
    if trimmed is None:
        raise CommitteeError(_("{label} fehlt.").format(label=label), field)
    return trimmed


def check_time(value: time | None, field: str) -> time | None:
    """Checks that a time of day lies on a quarter of an hour.

    :param value: Entered time.
    :param field: Form field for the message.
    :return: The time without time zone, ``None`` when empty.
    :raises CommitteeError: when it is not on 00, 15, 30 or 45 minutes.
    """
    if value is None:
        return None
    if value.minute % QUARTER_HOUR or value.second or value.microsecond:
        raise CommitteeError(
            _("Uhrzeiten gehen in Schritten von 15 Minuten (z. B. 14:00, 14:15, 14:30)."), field
        )
    return value.replace(tzinfo=None)


def check_times(
    starts_at: time | None, ends_at: time | None, field: str = "ends_at"
) -> tuple[time | None, time | None]:
    """Checks two times of day: both on a quarter of an hour, the end not before the start.

    :param starts_at: Entered start.
    :param ends_at: Entered end.
    :param field: Form field of the end for the message.
    :return: Both times without time zone.
    :raises CommitteeError: when a time is off the quarter hour or the end precedes the start.
    """
    first = check_time(starts_at, "starts_at")
    last = check_time(ends_at, field)
    if first is not None and last is not None and last < first:
        raise CommitteeError(_("Das Ende liegt vor dem Beginn."), field)
    return first, last


def check_period(first: date | None, last: date | None, field: str, label: str) -> None:
    """Checks that a period does not end before it starts.

    :param first: First day.
    :param last: Last day.
    :param field: Form field of the last day.
    :param label: German name of the last day.
    :raises CommitteeError: when the last day lies before the first.
    """
    if first is not None and last is not None and last < first:
        raise CommitteeError(_("{label} liegt vor dem Beginn.").format(label=label), field)


def resolve_person(
    db: Session, group: Group, person: Person, prefix: str = ""
) -> tuple[uuid.UUID | None, str | None]:
    """Turns an entered person into membership and name as stored.

    A membership is stored alone: the name is read from the member while they belong to the
    group, and the key becomes empty when they leave (the table CHECKs "not both"). The refused
    field is ``membership_id`` or ``name``, whichever holds the wrong value.

    :param db: Database session.
    :param group: Group of the committee.
    :param person: The entered person.
    :param prefix: What stands before the two names in the request, ``chair_`` or
        ``candidates.2.``.
    :return: Membership id and name; at most one of them is set.
    :raises CommitteeError: when the membership is not one of the group or the name is too long.
    """
    if person.membership_id is not None:
        membership = db.get(Membership, person.membership_id)
        if membership is None or membership.group_id != group.id:
            raise CommitteeError(
                _("Dieses Mitglied gehört nicht zur Gruppe."), f"{prefix}membership_id"
            )
        return membership.id, None
    return None, text_or_none(person.name, f"{prefix}name", _("Der Name"))


def person_label(db: Session, membership_id: uuid.UUID | None, name: str | None) -> str | None:
    """Names a person as the minutes show them.

    :param db: Database session.
    :param membership_id: Membership of the person, or none.
    :param name: Free-text name, or none.
    :return: The display name of the member, else the free text, ``None`` for nobody.
    """
    if membership_id is not None:
        membership = db.get(Membership, membership_id)
        if membership is not None:
            return membership.user.display_name
    return name


def membership_names(
    db: Session, membership_ids: Iterable[uuid.UUID | None]
) -> dict[uuid.UUID, str]:
    """Names several members with one query, for lists that show a person per row.

    :param db: Database session.
    :param membership_ids: Memberships, ``None`` and doubles are ignored.
    :return: Display name by membership id; an id that no longer exists is missing.
    """
    ids = {each for each in membership_ids if each is not None}
    if not ids:
        return {}
    return {
        membership_id: display_name
        for membership_id, display_name in db.execute(
            select(Membership.id, User.display_name)
            .join(User, User.id == Membership.user_id)
            .where(Membership.id.in_(ids))
        )
    }


def label_from(
    names: dict[uuid.UUID, str], membership_id: uuid.UUID | None, name: str | None
) -> str | None:
    """Names a person like ``person_label``, from names collected by ``membership_names``.

    :param names: Result of ``membership_names``.
    :param membership_id: Membership of the person, or none.
    :param name: Free-text name, or none.
    :return: The display name of the member, else the free text, ``None`` for nobody.
    """
    if membership_id is not None and membership_id in names:
        return names[membership_id]
    return name


def seat_label(db: Session, seat: CommitteeSeat) -> str:
    """Names a seat of the line-up as a task shows it ("Kassier (Anna Beispiel)").

    :param db: Database session.
    :param seat: The seat.
    :return: Function and holder, else the nickname, else the holder; never empty.
    """
    holder = person_label(db, seat.membership_id, seat.name)
    if seat.function:
        return f"{seat.function} ({holder})" if holder else seat.function
    return seat.short_name or holder or str(seat.id)


def assignee_label(db: Session, assignee: CommitteeTaskAssignee) -> str | None:
    """Names a person responsible for a task, without the mark of uncertainty.

    :param db: Database session.
    :param assignee: The person of the task.
    :return: Member name, free text or seat label; ``None`` when the member or seat is gone.
    """
    if assignee.seat_id is not None:
        seat = db.get(CommitteeSeat, assignee.seat_id)
        return seat_label(db, seat) if seat is not None else None
    return person_label(db, assignee.membership_id, assignee.name)


def values_of(target: Any, fields: Iterable[str]) -> dict[str, Any]:
    """Reads the values of some attributes for the comparison before and after a change.

    :param target: Row.
    :param fields: Attribute names.
    :return: Values by name.
    """
    return {name: getattr(target, name) for name in fields}


def changes_of(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """Lists the fields that changed, with old and new value.

    :param before: Values before the change.
    :param after: Values after the change.
    :return: ``{field: [old, new]}`` for every changed field.
    """
    return {name: [before[name], after[name]] for name in after if before.get(name) != after[name]}


def deleted_flag(confidential: bool) -> dict[str, bool]:
    """Marks the ``deleted`` event of something confidential.

    Stored minutes may still name the object. ``visibility.confidential_object_ids`` finds it by
    this mark and keeps it hidden (#1087).

    :param confidential: Whether the object was confidential when it was deleted.
    :return: The mark for the data of the event, empty for a public object.
    """
    return {"confidential": True} if confidential else {}


def on_confidential_item(db: Session, item_id: uuid.UUID | None) -> bool:
    """Tells whether a decision or task belongs to a confidential item.

    :param db: Database session.
    :param item_id: Id of its item, ``None`` without one.
    :return: ``True`` for a confidential item.
    """
    return bool(db.scalar(select(CommitteeItem.confidential).where(CommitteeItem.id == item_id)))


def lock_and_reread(
    db: Session,
    row: CommitteeAppointment
    | CommitteeDecision
    | CommitteeLetter
    | CommitteeLetterTemplate
    | CommitteeTask
    | CommitteeTopic,
) -> None:
    """Locks the group of a row, then reads the row again.

    Every change of the committee locks the group first (``events``), so nobody changes the row any
    more and a check of its status holds until the commit. Pending changes are flushed first.

    :param db: Database session.
    :param row: The row as the request loaded it, updated in place.
    :raises RowGoneError: when it was deleted in the meantime.
    """
    lock_groups(db, [row.group_id])
    table = type(row)
    if (
        db.scalar(select(table).where(table.id == row.id).execution_options(populate_existing=True))
        is None
    ):
        raise RowGoneError(row.id)


def lock_by_id[Row: Base](db: Session, table: type[Row], row_id: uuid.UUID) -> Row:
    """Locks a row until the transaction ends and reads it freshly.

    :param db: Database session holding the lock of the group already.
    :param table: Model of the row.
    :param row_id: Its id.
    :return: The row with its current values.
    :raises RowGoneError: when it was deleted in the meantime.
    """
    row = db.scalar(
        select(table)
        .where(table.id == row_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise RowGoneError(row_id)
    return row


def lock_meeting(db: Session, meeting_id: uuid.UUID) -> CommitteeMeeting:
    """Reads a meeting freshly and locks it until the transaction ends.

    Pending changes are flushed first, so call it before changing the meeting. The group is locked
    before the meeting: every change raises its number anyway, and a member who leaves holds the
    group and then waits for the meetings that name them (#1188).

    :param db: Database session.
    :param meeting_id: The meeting.
    :return: The meeting with its current values.
    :raises RowGoneError: when it was deleted in the meantime.
    """
    lock_groups(db, db.scalars(select(CommitteeMeeting.group_id).filter_by(id=meeting_id)).all())
    return lock_by_id(db, CommitteeMeeting, meeting_id)


def writable_meeting(db: Session, meeting_id: uuid.UUID) -> CommitteeMeeting:
    """Locks a meeting for a change of it or of what hangs at it, unless it is read-only.

    :param db: Database session.
    :param meeting_id: The meeting.
    :return: The locked meeting.
    :raises MeetingLocked: when it is in ``signing`` or ``final``.
    :raises RowGoneError: when it was deleted in the meantime.
    """
    meeting = lock_meeting(db, meeting_id)
    if meeting.status in LOCKED_STATUSES:
        raise MeetingLocked(meeting)
    return meeting
