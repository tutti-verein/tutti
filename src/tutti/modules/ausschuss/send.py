# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sending the agenda or the minutes of a meeting to the committee by email (#599).

Only with a configured relay (``mail.mail_enabled``, #547): pages and API hide or refuse the
function without it, everything else keeps working. What is sent follows the status of the
meeting: before and while it runs the agenda, afterwards the minutes.

**Confidential items never go by email.** The text of the mail is built from what a reader without
``ausschuss.vertraulich`` sees (``visibility`` with ``can_confidential=False``, whatever the sender
holds), and an attached PDF is always the version without the confidential items
(``pdf.agenda_pdf`` and ``pdf.minutes_pdf`` with ``confidential=False``). By default the mail holds
a link only and the PDF is attached on request (decision of the issue).

Recipients are the people of the current line-up (``seats``) with an account, an address and the
right to read the minutes; whoever may not read them gets nothing, as the link would be useless
and the text would hand them what the roles keep from them. Every mail goes to one person, so the
addresses stay private. A successful sending is written to the history of the meeting with the
names (never the addresses) and the sender.
"""

import logging
import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session

from tutti.access import GroupContext, all_permission_keys, permissions_of
from tutti.clock import today
from tutti.config import Settings
from tutti.error_codes import coded
from tutti.history.service import record_event
from tutti.i18n import _, format_day
from tutti.input_limits import MAX_IDS, check_count
from tutti.mail import MailAttachment, MailError, mail_enabled, send_mail
from tutti.models import CommitteeDecision, CommitteeMeeting, Group, MeetingStatus, Membership
from tutti.modules.ausschuss.access import READ
from tutti.modules.ausschuss.common import CommitteeError, seat_label
from tutti.modules.ausschuss.decisions import decision_number
from tutti.modules.ausschuss.history import MEETING_KIND
from tutti.modules.ausschuss.history_text import RESULT_LABELS
from tutti.modules.ausschuss.pdf import agenda_pdf, minutes_pdf
from tutti.modules.ausschuss.quorum import committee_seats
from tutti.modules.ausschuss.seats import seats_of
from tutti.modules.ausschuss.visibility import visible_decisions, visible_items

logger = logging.getLogger(__name__)

AGENDA = "agenda"
MINUTES = "minutes"
# Statuses in which the minutes, not the agenda, are what the committee gets
MINUTES_STATUSES = (MeetingStatus.REVIEW, MeetingStatus.SIGNING, MeetingStatus.FINAL)


class MailOff(CommitteeError):
    """Email is not set up on this installation (``SMTP_HOST`` is empty)."""

    def __init__(self) -> None:
        super().__init__(_("Der E-Mail-Versand ist nicht eingerichtet."))


class SendFailed(CommitteeError):
    """No mail could be delivered to the relay.

    :param failed: Names of the people the sending failed for.
    :param reason: Message of the relay, without secrets.
    """

    def __init__(self, failed: list[str], reason: str) -> None:
        super().__init__(
            _("Die E-Mail konnte nicht versendet werden: {reason}").format(reason=reason)
        )
        self.failed = failed


@dataclass(frozen=True)
class Recipient:
    """A person of the line-up who can get the mail.

    :param membership_id: Membership of the person, the key of the choice.
    :param name: Name as the line-up shows it.
    :param email: Address of the account.
    :param in_committee: Whether the person belongs to the committee; the dialog preselects only
        those, auditors can be added by hand (#1452).
    """

    membership_id: uuid.UUID
    name: str
    email: str
    in_committee: bool


@dataclass(frozen=True)
class SendResult:
    """What a sending did.

    :param what: ``agenda`` or ``minutes``.
    :param sent: Names of the people the mail went to.
    :param failed: Names of the people it did not reach.
    :param attached: Whether a PDF went along.
    """

    what: str
    sent: list[str]
    failed: list[str]
    attached: bool


def what_to_send(meeting: CommitteeMeeting) -> str:
    """Decides what the committee gets for the state of the meeting.

    :param meeting: The meeting.
    :return: ``minutes`` once the meeting is over (review, signing, final), else ``agenda``.
    """
    return MINUTES if meeting.status in MINUTES_STATUSES else AGENDA


def may_send(meeting: CommitteeMeeting) -> bool:
    """Tells whether a meeting can be sent at all.

    :param meeting: The meeting.
    :return: ``False`` for a cancelled meeting.
    """
    return meeting.status != MeetingStatus.CANCELLED


def committee_recipients(
    db: Session, group: Group, meeting: CommitteeMeeting | None = None
) -> list[Recipient]:
    """Lists who the mail can go to: the line-up with address and read right.

    The agenda goes to those in office on the day of the meeting, so somebody who starts in
    January gets the one of January in December already. Minutes go to those in office today.
    Who belongs to the committee on that day says ``quorum.committee_seats``, as for the
    attendance list.

    :param db: Database session.
    :param group: Group of the committee.
    :param meeting: The meeting to send, ``None`` for the line-up of today.
    :return: One entry per member, in line-up order.
    """
    day = today()
    if meeting is not None and what_to_send(meeting) == AGENDA:
        day = max(day, meeting.day)
    members = {seat.membership_id for seat, _chair, _order in committee_seats(db, group.id, day)}
    found: dict[uuid.UUID, Recipient] = {}
    for seat in seats_of(db, group, on=day):
        if seat.membership_id is None or seat.membership_id in found:
            continue
        membership = db.get(Membership, seat.membership_id)
        if membership is None or not membership.user.email:
            continue
        granted = (
            all_permission_keys()
            if membership.user.is_admin
            else permissions_of(db, group, membership, None)
        )
        if READ not in granted:
            continue
        found[seat.membership_id] = Recipient(
            seat.membership_id,
            seat_label(db, seat),
            membership.user.email,
            seat.membership_id in members,
        )
    return list(found.values())


def _link(settings: Settings, group: Group, meeting: CommitteeMeeting, what: str) -> str:
    """Builds the address of the page the mail points to.

    :param settings: Settings with the base address of the installation.
    :param group: Group of the committee.
    :param meeting: The meeting.
    :param what: ``agenda`` or ``minutes``.
    :return: The absolute address.
    """
    tail = "/minutes" if what == MINUTES else ""
    return f"{settings.base_url.rstrip('/')}/g/{group.slug}/committee/meetings/{meeting.id}{tail}"


def _decision_line(decision: CommitteeDecision) -> str:
    """Writes a decision for the mail, so a rejected motion does not read as if it were decided.

    :param decision: The decision.
    :return: Number (none while the minutes are open), result and text in one line.
    """
    result = _(RESULT_LABELS[decision.result.value])
    number = decision_number(decision)
    return f"- {f'{number}, ' if number else ''}{result}: {decision.text}"


def compose(
    db: Session, settings: Settings, group: Group, meeting: CommitteeMeeting, what: str
) -> tuple[str, str]:
    """Writes subject and text of the mail from what the public part of the meeting shows.

    :param db: Database session.
    :param settings: Settings with the base address.
    :param group: Group of the committee.
    :param meeting: The meeting.
    :param what: ``agenda`` or ``minutes``.
    :return: Subject and body, with the day written as the language of the request writes it
        (like the PDF; a group has no language of its own). The body names the public items by
        title and, for the minutes, the public decisions with number and result; confidential
        items, their decisions and tasks do not appear anywhere.
    """
    heading = _("Tagesordnung") if what == AGENDA else _("Protokoll")
    title = meeting.title or _("Ausschusssitzung")
    day = format_day(meeting.day)
    subject = f"{group.name}: {heading} {title}, {day}"
    lines = [f"{heading}: {title}", f"{_('Tag')}: {day}"]
    if meeting.starts_at:
        lines.append(f"{_('Beginn')}: {meeting.starts_at:%H:%M}")
    if meeting.location:
        lines.append(f"{_('Ort')}: {meeting.location}")
    if what == MINUTES and meeting.status != MeetingStatus.FINAL:
        lines.append(_("Dieses Protokoll ist noch ein Entwurf."))
    items = visible_items(db, meeting, False)
    if items:
        lines += ["", _("Punkte:")]
        lines += [f"{number}. {item.title}" for number, item in enumerate(items, start=1)]
    if what == MINUTES:
        decisions = visible_decisions(db, meeting, False)
        if decisions:
            lines += ["", _("Beschlüsse:")]
            lines += [_decision_line(decision) for decision in decisions]
    lines += ["", _("Zur Sitzung: {link}").format(link=_link(settings, group, meeting, what))]
    return subject, "\n".join(lines) + "\n"


def send_to_committee(
    db: Session,
    ctx: GroupContext,
    settings: Settings,
    meeting: CommitteeMeeting,
    membership_ids: list[uuid.UUID],
    *,
    attach_pdf: bool = False,
) -> SendResult:
    """Sends the agenda or the minutes to chosen people of the line-up.

    :param db: Database session, the caller commits (the history entry is added to it).
    :param ctx: Group context of the sender, with ``ausschuss.schreiben`` (checked by the route).
    :param settings: Settings with the relay.
    :param meeting: The meeting, loaded with ``loading.meeting_in_group``.
    :param membership_ids: Chosen people; each must be in ``committee_recipients``.
    :param attach_pdf: Attach the PDF without confidential items; off sends the link only.
    :return: Who got it and who did not; the history has an entry when at least one went out.
    :raises MailOff: when email is not set up.
    :raises CommitteeError: for a cancelled meeting, nobody chosen or a person who is no
        recipient.
    :raises SendFailed: when no mail reached the relay.
    """
    if not mail_enabled(settings):
        raise MailOff()
    if not may_send(meeting):
        raise coded(
            CommitteeError(_("Eine abgesagte Sitzung kann nicht versendet werden.")), "conflict"
        )
    available = {
        recipient.membership_id: recipient
        for recipient in committee_recipients(db, ctx.group, meeting)
    }
    chosen = list(dict.fromkeys(membership_ids))
    if not chosen:
        raise CommitteeError(_("Bitte mindestens eine Person wählen."), "member_ids")
    check_count("member_ids", len(chosen), MAX_IDS, refuse=CommitteeError)
    if any(membership_id not in available for membership_id in chosen):
        raise CommitteeError(
            _("Mindestens eine gewählte Person kann diese E-Mail nicht bekommen."),
            "member_ids",
        )
    what = what_to_send(meeting)
    subject, text = compose(db, settings, ctx.group, meeting, what)
    attachments: list[MailAttachment] = []
    if attach_pdf:
        make = agenda_pdf if what == AGENDA else minutes_pdf
        content, filename = make(db, ctx, meeting, confidential=False, settings=settings)
        attachments.append(MailAttachment(filename, content))
    sent: list[str] = []
    failed: list[str] = []
    reason = ""
    for membership_id in chosen:
        recipient = available[membership_id]
        try:
            send_mail(settings, recipient.email, subject, text, attachments)
        except MailError as error:
            reason = str(error)
            failed.append(recipient.name)
            continue
        sent.append(recipient.name)
    if not sent:
        raise SendFailed(failed, reason)
    record_event(
        db,
        group_id=meeting.group_id,
        kind=MEETING_KIND,
        object_id=meeting.id,
        event="sent",
        data={"recipients": sent, "what": what, "attached": attach_pdf},
    )
    db.flush()
    return SendResult(what, sent, failed, attach_pdf)
