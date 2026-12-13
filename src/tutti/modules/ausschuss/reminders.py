# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reminder mail to the responsible members before a committee meeting (#842).

A few days before a meeting every member who is responsible for a topic on its agenda (the
responsibles of the topic and of its rubric together, ``responsibles.py``) gets one mail that lists
their topics, so they look at them again. The board (``ausschuss.vorlagen``) switches the
function on per group and sets the days before the meeting and the local hour; it is off by
default so no club gets mail it did not ask for, and it needs the mail relay (``mail_enabled``).

What is sent is decided by ``due_reminders`` (pure reading, testable with a given moment) and done
by ``send_reminders``. A row of ``CommitteeReminderSent`` is written and committed *before* the
mail goes out: the unique key lets several app instances run the job at once and still send each
person at most one mail per meeting. A crash between that commit and the send loses the mail
(at most once, never twice). A mail that fails keeps its row with ``sent_at`` empty; it is tried
again at most ``MAX_ATTEMPTS`` times in total, at least ``RETRY_AFTER`` apart, and then given up
with one warning, so a broken address does not cause a mail attempt every round.
Confidential items and topics are listed only to a person who holds
``ausschuss.vertraulich``, and only a person who holds ``ausschuss.lesen`` is written to at all,
because the links would lead nowhere otherwise. The mails are written in the default language of
the installation (``DEFAULT_LANGUAGE``), as accounts hold no language of their own.
"""

import logging
import threading
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tutti.access import all_permission_keys, permissions_of
from tutti.clock import to_local
from tutti.config import Settings
from tutti.i18n import _, format_day, reset_language, set_language
from tutti.mail import MailError, mail_enabled, send_mail
from tutti.models import (
    AccountState,
    CommitteeItem,
    CommitteeMeeting,
    CommitteeReminderSent,
    CommitteeRubric,
    CommitteeSection,
    CommitteeSettings,
    CommitteeTopic,
    Group,
    MeetingStatus,
    Membership,
)
from tutti.models.base import utc_now
from tutti.modules import module_enabled
from tutti.modules.ausschuss.access import CONFIDENTIAL, READ
from tutti.modules.ausschuss.common import CommitteeError
from tutti.modules.ausschuss.responsibles import effective_responsibles_of

logger = logging.getLogger(__name__)

# Allowed range of the days before the meeting and of the hour of the day
MIN_DAYS, MAX_DAYS = 1, 14
MIN_HOUR, MAX_HOUR = 0, 23
# Seconds between two rounds of the worker; a reminder is at most this late
POLL_SECONDS = 600
# A reminder is tried at most this often (the first send included) ...
MAX_ATTEMPTS = 3
# ... and a failed one waits at least this long before the next try
RETRY_AFTER = timedelta(hours=1)
# Statuses of a meeting that is still to come; cancelled and closed meetings get no reminder
UPCOMING = (MeetingStatus.PLANNED, MeetingStatus.RUNNING)


@dataclass(frozen=True)
class ReminderSettings:
    """What a group set for the reminders.

    :param enabled: Whether reminders are sent at all (default off).
    :param days_before: Days before the day of the meeting the reminder is due (1 to 14).
    :param hour: Local hour of that day from which it is due (0 to 23).
    """

    enabled: bool = False
    days_before: int = 3
    hour: int = 18


@dataclass(frozen=True)
class ReminderTopic:
    """A topic as the reminder lists it.

    :param topic_id: The topic, for the link.
    :param title: Title of the topic.
    :param rubric: Name of its rubric, ``None`` without one.
    """

    topic_id: uuid.UUID
    title: str
    rubric: str | None


@dataclass(frozen=True)
class Reminder:
    """One mail that is due: a person, a meeting and the topics they are responsible for.

    :param group_id: The group.
    :param group_name: Name of the group, for the subject.
    :param group_slug: Slug of the group, for the links.
    :param meeting_id: The meeting.
    :param meeting_title: Title of the meeting.
    :param day: Day of the meeting.
    :param starts_at: Start time, ``None`` when none was set.
    :param location: Place, ``None`` when none was set.
    :param membership_id: The person to write to.
    :param email: Their address.
    :param topics: Their topics on the agenda, in agenda order.
    :param attempts: Failed attempts so far; above 0 the record row exists and this is a retry.
    """

    group_id: uuid.UUID
    group_name: str
    group_slug: str
    meeting_id: uuid.UUID
    meeting_title: str
    day: date
    starts_at: time | None
    location: str | None
    membership_id: uuid.UUID
    email: str
    topics: list[ReminderTopic]
    attempts: int = 0


def check_settings(values: ReminderSettings) -> None:
    """Checks the days and the hour of the settings.

    :param values: The settings to check.
    :raises CommitteeError: when the days are not 1 to 14 or the hour is not 0 to 23.
    """
    if not MIN_DAYS <= values.days_before <= MAX_DAYS:
        raise CommitteeError(
            _("Die Zahl der Tage muss zwischen 1 und 14 liegen."), "reminder_days_before"
        )
    if not MIN_HOUR <= values.hour <= MAX_HOUR:
        raise CommitteeError(_("Die Uhrzeit muss zwischen 0 und 23 liegen."), "reminder_hour")


def reminder_settings(db: Session, group: Group) -> ReminderSettings:
    """Reads the reminder settings of the group; a missing row means the defaults.

    :param db: Database session.
    :param group: Group of the committee.
    :return: The settings.
    """
    row = db.get(CommitteeSettings, group.id)
    if row is None:
        return ReminderSettings()
    return ReminderSettings(row.reminders_enabled, row.reminder_days_before, row.reminder_hour)


def store_reminder_settings(
    db: Session, group: Group, values: ReminderSettings
) -> ReminderSettings:
    """Writes the reminder settings; the other settings of the group stay as they are.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param values: The new settings.
    :return: The settings as stored.
    :raises CommitteeError: when the days or the hour are out of range.
    """
    check_settings(values)
    row = db.get(CommitteeSettings, group.id)
    if row is None:
        row = CommitteeSettings(group_id=group.id)
        db.add(row)
    row.reminders_enabled = values.enabled
    row.reminder_days_before = values.days_before
    row.reminder_hour = values.hour
    db.flush()
    return values


def reminder_moment(meeting: CommitteeMeeting, values: ReminderSettings) -> datetime:
    """Computes from when the reminder of a meeting is due.

    :param meeting: The meeting.
    :param values: The settings of its group.
    :return: The local moment: ``days_before`` days before the day of the meeting at ``hour``.
    """
    return datetime.combine(
        meeting.day - timedelta(days=values.days_before), time(values.hour)
    ).astimezone()


def meeting_start(meeting: CommitteeMeeting) -> datetime:
    """Computes the local moment a meeting starts; without a time the day starts at midnight.

    :param meeting: The meeting.
    :return: The start as a local, timezone-aware moment.
    """
    return datetime.combine(meeting.day, meeting.starts_at or time.min).astimezone()


def _agenda_topics(
    db: Session, meetings: list[CommitteeMeeting]
) -> dict[uuid.UUID, list[tuple[CommitteeTopic, bool]]]:
    """Lists the topics on the agenda of meetings in agenda order.

    :param db: Database session.
    :param meetings: The meetings.
    :return: Per meeting id the topics once each, with whether any item or the topic itself is
        confidential.
    """
    found: dict[uuid.UUID, dict[uuid.UUID, tuple[CommitteeTopic, bool]]] = {
        meeting.id: {} for meeting in meetings
    }
    rows = db.execute(
        select(CommitteeSection.meeting_id, CommitteeItem.confidential, CommitteeTopic)
        .join(CommitteeSection, CommitteeSection.id == CommitteeItem.section_id)
        .join(CommitteeTopic, CommitteeTopic.id == CommitteeItem.topic_id)
        .where(CommitteeSection.meeting_id.in_(found))
        .order_by(CommitteeSection.position, CommitteeItem.position, CommitteeItem.id)
    ).tuples()
    for meeting_id, item_confidential, topic in rows:
        secret = item_confidential or topic.confidential
        previous = found[meeting_id].get(topic.id)
        found[meeting_id][topic.id] = (topic, secret or (previous[1] if previous else False))
    return {meeting_id: list(topics.values()) for meeting_id, topics in found.items()}


def _reminders_for(
    db: Session, group: Group, values: ReminderSettings, now: datetime
) -> list[Reminder]:
    """Builds the due reminders of one group.

    :param db: Database session.
    :param group: A group with the module on and reminders enabled.
    :param values: Its reminder settings.
    :param now: The current moment.
    :return: One entry per meeting and person who has not got the mail yet.
    """
    today = to_local(now).date()
    meetings = [
        meeting
        for meeting in db.scalars(
            select(CommitteeMeeting)
            .where(
                CommitteeMeeting.group_id == group.id,
                CommitteeMeeting.status.in_(UPCOMING),
                CommitteeMeeting.imported.is_(False),
                CommitteeMeeting.day >= today,
                CommitteeMeeting.day <= today + timedelta(days=MAX_DAYS),
            )
            .order_by(CommitteeMeeting.day, CommitteeMeeting.id)
        )
        if reminder_moment(meeting, values) <= now < meeting_start(meeting)
    ]
    if not meetings:
        return []
    agenda = _agenda_topics(db, meetings)
    topics = {topic.id: topic for entries in agenda.values() for topic, _secret in entries}
    responsibles = effective_responsibles_of(db, list(topics.values()))
    rubric_ids = {topic.rubric_id for topic in topics.values() if topic.rubric_id}
    rubrics: dict[uuid.UUID, str] = {}
    if rubric_ids:
        for rubric_id, name in db.execute(
            select(CommitteeRubric.id, CommitteeRubric.name).where(
                CommitteeRubric.id.in_(rubric_ids)
            )
        ).tuples():
            rubrics[rubric_id] = name
    # (meeting, member) -> attempts so far; None when the mail is delivered or not to be tried now
    records: dict[tuple[uuid.UUID, uuid.UUID], int | None] = {}
    for record in db.scalars(
        select(CommitteeReminderSent).where(
            CommitteeReminderSent.meeting_id.in_([meeting.id for meeting in meetings])
        )
    ):
        retry = (
            record.sent_at is None
            and record.attempts < MAX_ATTEMPTS
            and record.last_attempt_at <= now - RETRY_AFTER
        )
        records[(record.meeting_id, record.membership_id)] = record.attempts if retry else None
    allowed: dict[uuid.UUID, tuple[Membership | None, frozenset[str]]] = {}

    def rights(membership_id: uuid.UUID) -> tuple[Membership | None, frozenset[str]]:
        """Reads a member and their permissions once per round."""
        if membership_id not in allowed:
            membership = db.get(Membership, membership_id)
            if membership is None or membership.group_id != group.id or not membership.user.email:
                allowed[membership_id] = (None, frozenset())
            elif membership.user.is_admin:
                allowed[membership_id] = (membership, all_permission_keys())
            else:
                allowed[membership_id] = (membership, permissions_of(db, group, membership, None))
        return allowed[membership_id]

    reminders: list[Reminder] = []
    for meeting in meetings:
        per_person: dict[uuid.UUID, list[ReminderTopic]] = {}
        for topic, secret in agenda[meeting.id]:
            for person in responsibles[topic.id]:
                membership, granted = rights(person.membership_id)
                if membership is None or READ not in granted:
                    continue
                if secret and CONFIDENTIAL not in granted:
                    continue
                per_person.setdefault(person.membership_id, []).append(
                    ReminderTopic(topic.id, topic.title, rubrics.get(topic.rubric_id))
                )
        for membership_id, listed in per_person.items():
            key = (meeting.id, membership_id)
            if key in records and records[key] is None:
                continue
            membership = allowed[membership_id][0]
            assert membership is not None
            reminders.append(
                Reminder(
                    group.id,
                    group.name,
                    group.slug,
                    meeting.id,
                    meeting.title,
                    meeting.day,
                    meeting.starts_at,
                    meeting.location,
                    membership_id,
                    membership.user.email,
                    listed,
                    records.get(key) or 0,
                )
            )
    return reminders


def due_reminders(db: Session, now: datetime) -> list[Reminder]:
    """Finds the reminders that are due at a moment and not sent yet; sends nothing.

    A group counts with the module switched on and reminders enabled. A meeting counts while it is
    planned or running, was not taken over from before Tutti, its reminder moment has come and it
    has not started. The relay is not looked at here (``send_reminders`` does).

    :param db: Database session.
    :param now: The moment, timezone-aware.
    :return: The mails to write, one per meeting and person.
    """
    found: list[Reminder] = []
    rows = db.execute(
        select(Group, CommitteeSettings)
        .join(CommitteeSettings, CommitteeSettings.group_id == Group.id)
        .where(CommitteeSettings.reminders_enabled.is_(True))
        .order_by(Group.slug)
    ).tuples()
    for group, row in rows:
        if not module_enabled(group, "ausschuss"):
            continue
        if group.account.state == AccountState.DELETION:
            # Same rule as access.py: a group in deletion is gone for everybody
            continue
        values = ReminderSettings(
            row.reminders_enabled, row.reminder_days_before, row.reminder_hour
        )
        found += _reminders_for(db, group, values, now)
    return found


def compose(settings: Settings, reminder: Reminder) -> tuple[str, str]:
    """Writes subject and text of one reminder in the language of the installation.

    :param settings: Settings with the base address of the installation.
    :param reminder: What is due.
    :return: Subject and body: the meeting, the topics with their rubric and links to them.
    """
    token = set_language(settings.default_language)
    try:
        base = f"{settings.base_url.rstrip('/')}/g/{reminder.group_slug}/committee"
        title = reminder.meeting_title or _("Ausschusssitzung")
        day = format_day(reminder.day)
        subject = f"{reminder.group_name}: {_('Erinnerung')} {title}, {day}"
        lines = [
            _(
                "Bald ist eine Sitzung, zu der Sie Themen betreuen. "
                "Bitte sehen Sie sich diese noch einmal an."
            ),
            "",
            f"{title}",
            f"{_('Tag')}: {day}",
        ]
        if reminder.starts_at:
            lines.append(f"{_('Beginn')}: {reminder.starts_at:%H:%M}")
        if reminder.location:
            lines.append(f"{_('Ort')}: {reminder.location}")
        lines += ["", _("Ihre Themen:")]
        for topic in reminder.topics:
            label = f"{topic.title} ({topic.rubric})" if topic.rubric else topic.title
            lines += [f"- {label}", f"  {base}/topics/{topic.topic_id}"]
        lines += [
            "",
            _("Zur Sitzung: {link}").format(link=f"{base}/meetings/{reminder.meeting_id}"),
        ]
        return subject, "\n".join(lines) + "\n"
    finally:
        reset_language(token)


def send_reminders(db: Session, settings: Settings, now: datetime) -> int:
    """Sends the reminders that are due, each person once per meeting.

    :param db: Database session; it is committed after each mail's record.
    :param settings: Settings with the relay and the base address.
    :param now: The moment, timezone-aware.
    :return: Number of mails sent; 0 without a relay.
    """
    if not mail_enabled(settings):
        return 0
    sent = 0
    for reminder in due_reminders(db, now):
        if not _claim(db, reminder):
            continue
        try:
            subject, text = compose(settings, reminder)
            send_mail(settings, reminder.email, subject, text)
        except Exception as error:  # noqa: BLE001 - one failed mail must not stop the others
            attempts = reminder.attempts + 1
            logger.warning(
                "Reminder for meeting %s to member %s failed (attempt %d of %d): %s",
                reminder.meeting_id,
                reminder.membership_id,
                attempts,
                MAX_ATTEMPTS,
                error if isinstance(error, MailError) else type(error).__name__,
            )
            if attempts >= MAX_ATTEMPTS:
                logger.warning(
                    "Giving up the reminder for meeting %s to member %s",
                    reminder.meeting_id,
                    reminder.membership_id,
                )
            db.execute(
                update(CommitteeReminderSent)
                .where(
                    CommitteeReminderSent.meeting_id == reminder.meeting_id,
                    CommitteeReminderSent.membership_id == reminder.membership_id,
                )
                .values(sent_at=None, last_attempt_at=utc_now())
            )
            db.commit()
            continue
        sent += 1
    return sent


def _claim(db: Session, reminder: Reminder) -> bool:
    """Writes and commits the record of an attempt before the mail goes out.

    A first attempt inserts the row; a retry takes over the failed row (``sent_at`` empty, the
    attempt count unchanged since it was read). The unique key and the conditional update make
    sure only one instance sends.

    :param db: Database session; committed on success, rolled back otherwise.
    :param reminder: The mail about to be sent.
    :return: ``True`` when this instance may send, ``False`` when another one was faster.
    """
    now = utc_now()
    try:
        if reminder.attempts == 0:
            with db.begin_nested():
                db.add(
                    CommitteeReminderSent(
                        group_id=reminder.group_id,
                        meeting_id=reminder.meeting_id,
                        membership_id=reminder.membership_id,
                        sent_at=now,
                        attempts=1,
                        last_attempt_at=now,
                    )
                )
        else:
            taken = db.execute(
                update(CommitteeReminderSent)
                .where(
                    CommitteeReminderSent.meeting_id == reminder.meeting_id,
                    CommitteeReminderSent.membership_id == reminder.membership_id,
                    CommitteeReminderSent.sent_at.is_(None),
                    CommitteeReminderSent.attempts == reminder.attempts,
                )
                .values(sent_at=now, attempts=reminder.attempts + 1, last_attempt_at=now)
            )
            if taken.rowcount == 0:
                db.rollback()
                return False
        db.commit()
    except IntegrityError:
        # Another instance was faster: it sends this one
        db.rollback()
        return False
    return True


class ReminderWorker:
    """Runs ``send_reminders`` every ``POLL_SECONDS`` on a daemon thread until stopped."""

    def __init__(
        self, factory: Callable[[], AbstractContextManager[Session]], settings: Settings
    ) -> None:
        """Prepares the worker; ``start`` begins the loop.

        :param factory: Session factory of the app.
        :param settings: Settings with the relay.
        """
        self.factory = factory
        self.settings = settings
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="committee-reminders", daemon=True)

    def start(self) -> None:
        """Starts the thread."""
        self._thread.start()

    def stop(self) -> None:
        """Ends the loop after the round in progress."""
        self._stop.set()
        self._thread.join(timeout=self.settings.import_stop_timeout_seconds)

    def request_stop(self) -> None:
        """Lets the loop end without waiting; the round in progress runs on."""
        self._stop.set()

    def wait(self, timeout: float) -> bool:
        """Waits for the loop to end, so ``stop_workers`` can stop it with the import threads.

        :param timeout: Seconds to wait at most.
        :return: ``True`` when the loop has ended.
        """
        self._thread.join(timeout=max(timeout, 0))
        return not self._thread.is_alive()

    def _loop(self) -> None:
        """Sends what is due, then waits; a failed round is logged and tried again."""
        while not self._stop.is_set():
            try:
                with self.factory() as db:
                    send_reminders(db, self.settings, utc_now())
            except Exception:  # noqa: BLE001 - a database hiccup must not kill the thread
                logger.exception("Committee reminders failed")
            self._stop.wait(POLL_SECONDS)
