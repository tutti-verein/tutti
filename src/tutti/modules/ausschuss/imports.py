# SPDX-License-Identifier: AGPL-3.0-or-later
"""Taking over old minutes (#603): the simple way and the closing of a taken-over meeting.

Minutes from before Tutti arrive as a meeting flagged ``imported``. They are not planned, held or
reviewed in Tutti, so they are closed in one step (``close_import``) and leave no trace in what
looks ahead:

- no signatures (the status goes straight to ``final``), no mail, no push message and no
  invitation: the committee sends nothing when minutes are closed, and a taken-over meeting never
  becomes the next meeting, a draft of the start page's "next meeting" or an appointment;
- the open tasks of the meeting are set to done, so hundreds of old tasks do not appear as open;
- the decisions are numbered inside the year of the meeting (``decisions.assign_numbers``), by
  group and year, after the highest number that year already has. A meeting of an earlier year
  therefore continues that year's count and never touches the count of the current year. Several
  taken-over meetings of one year get their numbers in the order they are closed, not in the
  order of their days; whoever wants the days in order closes them in that order;
- the snapshot holds no appointments, birthdays, topic lists or tasks of other meetings (they
  are living objects of today and would be wrong for a day long ago).

The simple way (``import_minutes``) needs no assistant: day, title and the original as a file,
stored as a document of the meeting, optionally confidential. The way with an assistant (the API
and the MCP server) creates the meeting with ``imported`` and writes the minutes with the usual
services; a person then closes it with ``close_import``.
"""

from sqlalchemy.orm import Session

from tutti.config import Settings
from tutti.models import AttachmentKind, CommitteeDocument, CommitteeMeeting, Group, User
from tutti.modules.ausschuss.documents import add_document
from tutti.modules.ausschuss.meetings import MeetingValues, close_meeting, create_meeting
from tutti.modules.ausschuss.templates import default_template


def close_import(db: Session, meeting: CommitteeMeeting, user: User) -> CommitteeMeeting:
    """Closes taken-over minutes: straight to ``final``, without signatures, mails or open tasks.

    The caller has checked ``ausschuss.freigeben`` and that the call does not come from an
    assistant.

    :param db: Database session, the caller commits.
    :param meeting: The meeting, loaded with ``loading.meeting_in_group``.
    :param user: The user closing it.
    :return: The meeting, ``final``, with its snapshot.
    :raises CommitteeError: when the meeting was not taken over or is closed or cancelled
        already.
    """
    return close_meeting(db, meeting, user, require_signatures=False, from_open=True)


def import_minutes(
    db: Session,
    settings: Settings,
    group: Group,
    user: User,
    values: MeetingValues,
    content: bytes,
    filename: str | None,
    *,
    confidential: bool = False,
    close: bool = False,
) -> tuple[CommitteeMeeting, CommitteeDocument]:
    """Takes over old minutes as a meeting with the original as its document (simple way).

    The meeting has the sections of the default template of the group, if there is one (as with
    ``plan_meeting``), and no line-up. With ``close`` it is closed at once, otherwise it
    stays a taken-over draft that somebody with ``ausschuss.freigeben`` closes.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store and the quota.
    :param group: Group of the committee.
    :param user: Who takes it over.
    :param values: Day (today or earlier) and title of the meeting.
    :param content: Bytes of the original (``documents.read_upload``).
    :param filename: Name of the upload.
    :param confidential: The original needs ``ausschuss.vertraulich`` to be seen; the caller has
        checked that the user holds it.
    :param close: Close the meeting at once; the caller has checked ``ausschuss.freigeben``.
    :return: The meeting and its document, flushed.
    :raises CommitteeError: when a value breaks a rule, e.g. a day ahead.
    :raises AttachmentFileError: for a file of the wrong kind or a broken one.
    :raises QuotaExceededError: when the account has used up its storage.
    """
    meeting = create_meeting(db, group, values, default_template(db, group), imported=True)
    document = add_document(
        db,
        settings,
        meeting,
        AttachmentKind.DOCUMENT,
        content,
        filename,
        user=user,
        confidential=confidential,
    )
    if close:
        close_import(db, meeting, user)
    return meeting, document
