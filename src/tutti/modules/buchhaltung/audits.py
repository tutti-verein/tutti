# SPDX-License-Identifier: AGPL-3.0-or-later
"""The audit of the books by the auditors of the club (Kassenprüfung, #704).

Two members audit a period of a fiscal year. They need an account of their own with
``buchhaltung.pruefen`` in the leading group, and whoever may enter bookings cannot be one of them
(decided on 22.12.2026). They draw samples, look at entries and leave a mark: checked, a
question the treasurer answers, or an objection. Nothing here changes an entry.

Only the auditors of an audit work on it, whatever other rights somebody holds. With the report the
audit is closed (``audit_report.close_audit``) and nobody changes it any more, triggers of the
database see to that (migration 0147). There may always be a new one. What the audit shows of the
books is in ``audit_view.py``; ``audit.py`` is the log of the books, not this.
"""

import hashlib
import secrets
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from tutti.clock import today
from tutti.i18n import _, format_day
from tutti.models import (
    AccountingAudit,
    AccountingAuditMark,
    AccountingAuditSample,
    AccountingEntry,
    AuditMarkState,
    AuditSampleKind,
    EntryStatus,
    Group,
    Membership,
    RolePermission,
    User,
    membership_roles,
)
from tutti.models.base import utc_now
from tutti.modules.buchhaltung import audit
from tutti.modules.buchhaltung.access import AUDIT, WRITE
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.journal import find_entry
from tutti.modules.buchhaltung.setup import clean_amount, lock_books
from tutti.modules.buchhaltung.sources import leader_of
from tutti.modules.buchhaltung.years import find_year

# Entries a random sample may have, and characters of a question or an answer
MAX_SAMPLE = 500
MAX_TEXT = 1000
MAX_AUDITORS = 2
SEEDS = 1_000_000
# States in which an auditor has made up their mind
DECIDED = frozenset({AuditMarkState.CHECKED, AuditMarkState.FINDING})


# ---- auditors ------------------------------------------------------------------------------


def candidates(db: Session, group: Group) -> list[User]:
    """Lists the members who can audit the books.

    :param db: Database session.
    :param group: The leading group.
    :return: Members with a role that holds ``buchhaltung.pruefen`` and none that lets them enter
        bookings, by name.
    """

    def holding(permission: str) -> Any:
        """Selects the memberships with a permission.

        :param permission: Key of the permission.
        :return: Query of their ids.
        """
        return (
            select(membership_roles.c.membership_id)
            .join(RolePermission, RolePermission.role_id == membership_roles.c.role_id)
            .where(RolePermission.permission == permission)
        )

    return list(
        db.scalars(
            select(User)
            .join(Membership, Membership.user_id == User.id)
            .where(
                Membership.group_id == group.id,
                Membership.id.in_(holding(AUDIT)),
                Membership.id.not_in(holding(WRITE)),
                # The app admin may do everything in every group, so they enter bookings too
                User.is_admin.is_(False),
            )
            .order_by(User.display_name, User.id)
        )
    )


def able_auditors(db: Session, row: AccountingAudit) -> set[uuid.UUID]:
    """Finds the auditors of an audit who can still work on it.

    :param db: Database session.
    :param row: The audit.
    :return: Ids of those who are still members, still hold ``buchhaltung.pruefen`` and have not
        been allowed to enter bookings since the audit started.
    """
    group = leader_of(db, row.account_id)
    able = {user.id for user in candidates(db, group)} if group is not None else set()
    return able.intersection(user_id for user_id in row.auditor_ids if user_id is not None)


def may_delete(db: Session, row: AccountingAudit, user: User) -> bool:
    """Tells whether somebody who holds ``buchhaltung.pruefen`` may delete an open audit.

    :param db: Database session.
    :param row: The audit.
    :param user: The user.
    :return: ``True`` for its auditors, for whoever started it while nothing is noted, and for
        everybody once none of its auditors can go on: the period would stay blocked for ever.
    """
    able = able_auditors(db, row)
    if user.id in able or not able:
        return True
    return user.id == row.created_by_id and not count_notes(db, row)


def _pick_auditors(db: Session, group: Group, ids: Sequence[uuid.UUID]) -> list[User]:
    """Checks who was chosen as auditor.

    :param db: Database session.
    :param group: The leading group.
    :param ids: The chosen users.
    :return: One or two users in their order.
    :raises AccountingError: For nobody, too many, the same one twice or somebody who cannot.
    """
    if not ids:
        raise AccountingError(_("Bitte wähle, wer prüft."), field="first_auditor_id")
    if len(ids) > MAX_AUDITORS or len(set(ids)) != len(ids):
        raise AccountingError(
            _("Bitte wähle zwei verschiedene Personen."), field="second_auditor_id"
        )
    able = {user.id: user for user in candidates(db, group)}
    if any(user_id not in able for user_id in ids):
        raise AccountingError(
            _(
                "Prüfen kann nur, wer die Rolle „Kassenprüfer“ hat und selbst nicht bucht. Die "
                "Rolle vergibt die Verwaltung der Gruppe."
            ),
            field="first_auditor_id",
        )
    return [able[user_id] for user_id in ids]


# ---- audits --------------------------------------------------------------------------------


def list_audits(db: Session, account_id: uuid.UUID) -> list[AccountingAudit]:
    """Lists the audits of a club.

    :param db: Database session.
    :param account_id: The account.
    :return: The newest first, with their fiscal years.
    """
    return list(
        db.scalars(
            select(AccountingAudit)
            .where(AccountingAudit.account_id == account_id)
            .options(joinedload(AccountingAudit.fiscal_year))
            .order_by(
                AccountingAudit.starts_on.desc(),
                AccountingAudit.created_at.desc(),
                AccountingAudit.id,
            )
        )
    )


def find_audit(db: Session, account_id: uuid.UUID, audit_id: uuid.UUID) -> AccountingAudit:
    """Loads an audit of the club, freshly read.

    :param db: Database session.
    :param account_id: The account.
    :param audit_id: Its id.
    :return: The audit.
    :raises UnknownObjectError: When the club has none with this id.
    """
    row = db.scalar(
        select(AccountingAudit)
        .where(AccountingAudit.id == audit_id, AccountingAudit.account_id == account_id)
        .options(joinedload(AccountingAudit.fiscal_year))
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise UnknownObjectError
    return row


def lock_audit(
    db: Session, account_id: uuid.UUID, audit_id: uuid.UUID, user: User | None = None
) -> AccountingAudit:
    """Locks the books and loads an audit that is still open.

    :param db: Database session.
    :param account_id: The account.
    :param audit_id: Its id.
    :param user: Who works on it as an auditor, ``None`` when that does not matter.
    :return: The audit.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: 409 for a closed one, 403 for somebody who is not one of its auditors
        or may enter bookings by now, as every app admin may.
    """
    lock_books(db, account_id)
    row = find_audit(db, account_id, audit_id)
    if row.closed_at is not None:
        raise AccountingError(
            _("Diese Kassenprüfung ist abgeschlossen und lässt sich nicht mehr ändern."),
            409,
            api_code="closed",
        )
    if user is not None and user.id not in row.auditor_ids:
        raise AccountingError(
            _("Das können nur die Personen, die für diese Kassenprüfung eingetragen sind."), 403
        )
    # ``able_auditors`` knows only what is stored, a token may make somebody app admin (#1081)
    if user is not None and (user.is_admin or user.id not in able_auditors(db, row)):
        raise AccountingError(
            _("Wer selbst Buchungen erfassen darf, kann die Kasse nicht prüfen."), 403
        )
    return row


def in_period(row: AccountingAudit) -> tuple[Any, ...]:
    """Builds the conditions for the entries an audit is about.

    :param row: The audit.
    :return: Conditions on ``AccountingEntry``: booked, with a day in the period.
    """
    entry = AccountingEntry
    return (
        entry.account_id == row.account_id,
        entry.fiscal_year_id == row.fiscal_year_id,
        entry.status == EntryStatus.BOOKED,
        entry.booked_on.between(row.starts_on, row.ends_on),
    )


def label_of(row: AccountingAudit) -> str:
    """Names an audit.

    :param row: The audit.
    :return: The fiscal year, or the days when it covers only a part of it.
    """
    year = row.fiscal_year
    if (row.starts_on, row.ends_on) == (year.starts_on, year.ends_on):
        return year.name
    return f"{format_day(row.starts_on)} – {format_day(row.ends_on)}"


@dataclass(frozen=True)
class AuditValues:
    """What a new audit is about.

    :param fiscal_year_id: The fiscal year.
    :param auditor_ids: One or two members.
    :param starts_on: First day, ``None`` for the start of the year.
    :param ends_on: Last day, ``None`` for the end of the year, or today while it is running.
    """

    fiscal_year_id: uuid.UUID
    auditor_ids: Sequence[uuid.UUID]
    starts_on: date | None = None
    ends_on: date | None = None


def start_audit(db: Session, group: Group, user: User, values: AuditValues) -> AccountingAudit:
    """Starts an audit.

    :param db: Database session.
    :param group: The leading group.
    :param user: Who starts it.
    :param values: Period and auditors.
    :return: The audit, flushed.
    :raises UnknownObjectError: When the club has no such fiscal year.
    :raises AccountingError: When the period is not over, not in the year, has no entries or is
        being audited already, or when somebody cannot audit.
    """
    account_id = group.account_id
    lock_books(db, account_id)
    year = find_year(db, account_id, values.fiscal_year_id)
    first = values.starts_on or year.starts_on
    last = values.ends_on or max(first, min(year.ends_on, today()))
    if not year.starts_on <= first <= last <= year.ends_on:
        raise AccountingError(
            _("Der Zeitraum muss im Geschäftsjahr %(name)s liegen.") % {"name": year.name},
            field="starts_on",
        )
    if last > today():
        raise AccountingError(
            _("Geprüft wird ein Zeitraum, der vorbei ist. Wähle als Ende höchstens heute."),
            field="ends_on",
        )
    auditors = _pick_auditors(db, group, values.auditor_ids)
    running = db.scalar(
        select(AccountingAudit.id).where(
            AccountingAudit.account_id == account_id,
            AccountingAudit.closed_at.is_(None),
            AccountingAudit.starts_on <= last,
            AccountingAudit.ends_on >= first,
        )
    )
    if running is not None:
        raise AccountingError(
            _("Für diesen Zeitraum läuft schon eine Kassenprüfung. Schließe sie zuerst ab."),
            409,
            api_code="already_exists",
        )
    row = AccountingAudit(
        id=uuid.uuid4(),
        account_id=account_id,
        fiscal_year_id=year.id,
        starts_on=first,
        ends_on=last,
        first_auditor_id=auditors[0].id,
        first_auditor_name=auditors[0].display_name[:200],
        second_auditor_id=auditors[1].id if len(auditors) > 1 else None,
        second_auditor_name=auditors[1].display_name[:200] if len(auditors) > 1 else "",
        created_by_id=user.id,
    )
    if not db.scalar(select(func.count()).select_from(AccountingEntry).where(*in_period(row))):
        raise AccountingError(
            _("In diesem Zeitraum ist nichts gebucht, es gibt nichts zu prüfen."), 409, "starts_on"
        )
    db.add(row)
    db.flush()
    row = find_audit(db, account_id, row.id)
    _log(db, row, "audit_started", {"auditors": list(row.auditor_names)})
    return row


def _log(db: Session, row: AccountingAudit, action: str, data: dict[str, Any]) -> None:
    """Writes to the audit log of the books that an audit started, was deleted or closed.

    :param db: Database session with the books locked.
    :param row: The audit.
    :param action: Key of ``audit.ACTIONS``.
    :param data: Details; the period is added.
    """
    period = {"starts_on": row.starts_on, "ends_on": row.ends_on}
    audit.log(
        db, row.account_id, action, audit.AUDIT_KIND, row.id, label_of(row), {**period, **data}
    )


def log_closed(db: Session, row: AccountingAudit) -> None:
    """Writes to the audit log of the books that an audit was closed.

    :param db: Database session with the books locked.
    :param row: The closed audit.
    """
    _log(db, row, "audit_closed", {"advice": row.advice, "sha256": row.sha256})


def delete_audit(db: Session, account_id: uuid.UUID, audit_id: uuid.UUID, user: User) -> None:
    """Deletes an open audit, e.g. one with the wrong period; the log keeps that it existed.

    :param db: Database session.
    :param account_id: The account.
    :param audit_id: Its id.
    :param user: Somebody ``may_delete`` lets.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: For a closed one or anybody else.
    """
    row = lock_audit(db, account_id, audit_id)
    if not may_delete(db, row, user):
        # Says why not
        lock_audit(db, account_id, audit_id, user)
    marks = db.scalars(
        select(AccountingAuditMark).where(AccountingAuditMark.audit_id == row.id)
    ).all()
    _log(db, row, "audit_deleted", {"marks": sum(1 for mark in marks if mark.notes)})
    samples = db.scalars(
        select(AccountingAuditSample).where(AccountingAuditSample.audit_id == row.id)
    ).all()
    for part in (*marks, *samples):
        db.delete(part)
    db.flush()
    db.delete(row)
    db.flush()


# ---- samples -------------------------------------------------------------------------------


def rank(seed: int, number: int) -> str:
    """Computes the place of an entry in the order of a random sample.

    Anybody can repeat the draw with the seed in the report and a tool for SHA-256.

    :param seed: The seed.
    :param number: Running number of the entry in its fiscal year.
    :return: SHA-256 of ``<seed>:<number>`` as hex; the smallest ones are drawn.
    """
    return hashlib.sha256(f"{seed}:{number}".encode()).hexdigest()


def draw_sample(
    db: Session,
    account_id: uuid.UUID,
    audit_id: uuid.UUID,
    user: User,
    *,
    size: int | None = None,
    min_amount: Decimal | None = None,
) -> AccountingAuditSample:
    """Draws a sample: random entries, or all from an amount on.

    Entries that have a mark already keep it, they only count as drawn.

    :param db: Database session.
    :param account_id: The account.
    :param audit_id: The audit.
    :param user: One of its auditors.
    :param size: Number of random entries; more than there are takes all.
    :param min_amount: Smallest amount instead, whatever its sign.
    :return: The sample, flushed.
    :raises UnknownObjectError: When the club has no such audit.
    :raises AccountingError: When it is closed, somebody else asks, both or none of the two are
        given, the number or the amount makes no sense, or no entry is that large.
    """
    if (size is None) == (min_amount is None):
        raise AccountingError(_("Gib entweder eine Anzahl oder einen Betrag an."), field="size")
    if size is not None and not 1 <= size <= MAX_SAMPLE:
        raise AccountingError(
            _("Eine Stichprobe hat 1 bis %(count)s Buchungen.") % {"count": MAX_SAMPLE},
            field="size",
        )
    if min_amount is not None:
        min_amount = clean_amount(min_amount, field="min_amount")
    row = lock_audit(db, account_id, audit_id, user)
    entries = db.execute(
        select(AccountingEntry.id, AccountingEntry.number, AccountingEntry.amount).where(
            *in_period(row)
        )
    ).all()
    seed = None
    if min_amount is not None:
        drawn = [entry_id for entry_id, _number, amount in entries if abs(amount) >= min_amount]
        if not drawn:
            raise AccountingError(_("Keine Buchung ist so groß."), field="min_amount")
    else:
        seed = secrets.randbelow(SEEDS)
        chosen = seed
        order = sorted(entries, key=lambda each: rank(chosen, each.number))
        drawn = [each.id for each in order[:size]]
    sample = AccountingAuditSample(
        account_id=account_id,
        audit_id=row.id,
        kind=AuditSampleKind.RANDOM if seed is not None else AuditSampleKind.AMOUNT,
        seed=seed,
        size=size,
        min_amount=min_amount,
        population=len(entries),
        drawn=len(drawn),
    )
    db.add(sample)
    marks = {
        mark.entry_id: mark
        for mark in db.scalars(
            select(AccountingAuditMark).where(AccountingAuditMark.audit_id == row.id)
        )
    }
    for entry_id in drawn:
        if mark := marks.get(entry_id):
            mark.sampled = True
        else:
            db.add(
                AccountingAuditMark(
                    account_id=account_id, audit_id=row.id, entry_id=entry_id, sampled=True
                )
            )
    db.flush()
    return sample


# ---- marks ---------------------------------------------------------------------------------


def version_of(mark: AccountingAuditMark | None) -> int:
    """Tells how often something was noted about an entry, so nobody overwrites what is new.

    :param mark: The mark, ``None`` for an entry without one.
    :return: Number of its notes.
    """
    return len(mark.notes) if mark is not None else 0


def count_notes(db: Session, row: AccountingAudit) -> int:
    """Counts everything noted in an audit, so nobody closes one with a note they have not seen.

    :param db: Database session.
    :param row: The audit.
    :return: Number of notes of all marks.
    """
    mark = AccountingAuditMark
    return (
        db.scalar(
            select(func.sum(func.jsonb_array_length(mark.notes))).where(mark.audit_id == row.id)
        )
        or 0
    )


def _clean_text(text: str, required: bool, message: str = "") -> str:
    """Checks a question, an answer or a remark.

    :param text: What was typed.
    :param required: Whether it may not be empty.
    :param message: What to say when it is.
    :return: The text without spaces around it.
    :raises AccountingError: When it is missing or too long.
    """
    text = text.strip()
    if required and not text:
        raise AccountingError(message, field="text")
    if len(text) > MAX_TEXT:
        raise AccountingError(
            _("Der Text darf höchstens %(count)s Zeichen haben.") % {"count": MAX_TEXT},
            field="text",
        )
    return text


def _find_mark(
    db: Session, audit_id: uuid.UUID, entry_id: uuid.UUID, version: int | None
) -> AccountingAuditMark | None:
    """Loads the mark of an entry, freshly read, and checks that nothing is new about it.

    :param db: Database session with the books locked.
    :param audit_id: The audit.
    :param entry_id: The entry.
    :param version: Number of notes the page showed, ``None`` when it does not matter.
    :return: The mark, ``None`` without one.
    :raises AccountingError: 409 when somebody noted something meanwhile.
    """
    mark = db.scalar(
        select(AccountingAuditMark)
        .where(AccountingAuditMark.audit_id == audit_id, AccountingAuditMark.entry_id == entry_id)
        .execution_options(populate_existing=True)
    )
    if version is not None and version != version_of(mark):
        raise AccountingError(
            _("Zu dieser Buchung gibt es inzwischen einen neuen Vermerk. Bitte sieh ihn dir an."),
            409,
            api_code="version_conflict",
        )
    return mark


def _note(mark: AccountingAuditMark, state: AuditMarkState, user: User, text: str) -> None:
    """Moves a mark to a state and keeps who did it.

    :param mark: The mark.
    :param state: The new state.
    :param user: Who did it.
    :param text: Question, answer or remark.
    """
    note = {
        "kind": state.value,
        "at": utc_now().isoformat(),
        "by_id": str(user.id),
        "by_name": user.display_name[:200],
        "text": text,
    }
    # A new list, SQLAlchemy does not see a change inside the old one
    mark.notes = [*mark.notes, note]
    mark.state = state


def mark_entry(
    db: Session,
    account_id: uuid.UUID,
    audit_id: uuid.UUID,
    entry_id: uuid.UUID,
    user: User,
    state: AuditMarkState,
    text: str = "",
    version: int | None = None,
    *,
    seen_digest: str | None = None,
    only_ask: bool = False,
) -> AccountingAuditMark | None:
    """Notes what an auditor thinks of an entry.

    :param db: Database session.
    :param account_id: The account.
    :param audit_id: The audit.
    :param entry_id: A booked entry of the period, or one with a mark that was moved out of it.
    :param user: One of the auditors.
    :param state: ``checked``, ``question``, ``finding``, or ``open`` to take the mark back.
    :param text: The question or the objection; a remark for ``checked``.
    :param version: Number of notes the page showed.
    :param seen_digest: Checksum of the entry the page showed (``audit.entry_digest``), ``None``
        when it does not matter.
    :param only_ask: The caller may not take back what an auditor decided, an assistant.
    :return: The mark, ``None`` when nothing is left of it.
    :raises UnknownObjectError: When the club has no such audit or entry.
    :raises AccountingError: When the audit is closed, somebody else asks, the entry is not part of
        the period, a text is missing, something new was noted or the entry was changed.
    """
    if state == AuditMarkState.ANSWERED:
        raise AccountingError(_("Bitte wähle einen Eintrag aus der Liste."), field="state")
    if state == AuditMarkState.QUESTION:
        text = _clean_text(text, True, _("Bitte schreib, was du wissen möchtest."))
    else:
        text = _clean_text(
            text, state == AuditMarkState.FINDING, _("Bitte schreib, was du beanstandest.")
        )
    row = lock_audit(db, account_id, audit_id, user)
    entry = find_entry(db, account_id, entry_id)
    mark = _find_mark(db, row.id, entry.id, version)
    if mark is None and (
        entry.status != EntryStatus.BOOKED
        or entry.fiscal_year_id != row.fiscal_year_id
        or not row.starts_on <= entry.booked_on <= row.ends_on
    ):
        raise AccountingError(_("Diese Buchung liegt nicht im geprüften Zeitraum."), 409)
    if seen_digest is not None and seen_digest != audit.entry_digest(entry):
        raise AccountingError(
            _("Die Buchung wurde inzwischen geändert. Bitte sieh sie dir noch einmal an."),
            409,
            api_code="version_conflict",
        )
    if only_ask and mark is not None and mark.state in DECIDED:
        raise AccountingError(
            _("Diese Buchung ist schon geprüft oder beanstandet. Das ändern nur die Kassenprüfer."),
            403,
        )
    if state == AuditMarkState.OPEN:
        if mark is None:
            return None
        if not mark.sampled and not _was_asked(mark):
            db.delete(mark)
            db.flush()
            return None
    if mark is None:
        mark = AccountingAuditMark(
            account_id=account_id, audit_id=row.id, entry_id=entry.id, notes=[]
        )
        db.add(mark)
    _note(mark, state, user, text)
    mark.entry_digest = "" if state == AuditMarkState.OPEN else audit.entry_digest(entry)
    db.flush()
    return mark


@dataclass(frozen=True)
class Note:
    """Something an auditor or the treasurer noted about an entry.

    :param kind: State it led to.
    :param at: When.
    :param by_name: Who.
    :param text: Question, answer, objection or remark, may be empty.
    """

    kind: AuditMarkState
    at: datetime
    by_name: str
    text: str


def notes_of(mark: AccountingAuditMark) -> list[Note]:
    """Reads the notes of a mark.

    :param mark: The mark.
    :return: The notes, the oldest first.
    """
    return [
        Note(
            AuditMarkState(note["kind"]),
            datetime.fromisoformat(note["at"]),
            note["by_name"],
            note["text"],
        )
        for note in mark.notes
    ]


def _was_asked(mark: AccountingAuditMark) -> bool:
    """Tells whether a mark holds something that must not vanish.

    :param mark: The mark.
    :return: Whether anybody wrote a text.
    """
    return any(note["text"] for note in mark.notes)


def answer_question(
    db: Session,
    account_id: uuid.UUID,
    audit_id: uuid.UUID,
    entry_id: uuid.UUID,
    user: User,
    text: str,
    version: int | None = None,
) -> AccountingAuditMark:
    """Answers a question of the auditors.

    :param db: Database session.
    :param account_id: The account.
    :param audit_id: The audit.
    :param entry_id: The entry.
    :param user: Who answers; the caller checked that they enter bookings.
    :param text: The answer.
    :param version: Number of notes the page showed.
    :return: The mark, now with the auditors again.
    :raises UnknownObjectError: When the club has no such audit or entry.
    :raises AccountingError: When it is closed, no question is open or the text is missing.
    """
    text = _clean_text(text, True, _("Bitte schreib eine Antwort."))
    row = lock_audit(db, account_id, audit_id)
    find_entry(db, account_id, entry_id)
    mark = _find_mark(db, row.id, entry_id, version)
    if mark is None or mark.state != AuditMarkState.QUESTION:
        raise AccountingError(_("Zu dieser Buchung ist keine Rückfrage offen."), 409)
    _note(mark, AuditMarkState.ANSWERED, user, text)
    db.flush()
    return mark
