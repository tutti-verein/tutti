# SPDX-License-Identifier: AGPL-3.0-or-later
"""Data for the documents and the sending on the pages of a meeting (#599).

The page of a meeting and the page "Protokoll führen" show the section "Dokumente" and the dialogs
"Dokument hinzufügen" and "An Ausschuss senden" from the same data, collected here so the routes
stay short. Documents come from ``visibility.visible_documents``, so those of confidential items
are missing for a reader without ``ausschuss.vertraulich``, and so are the confidential items in
the choice of an item. The sending is offered only with a configured relay.
"""

import uuid
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.config import Settings
from tutti.mail import mail_enabled
from tutti.models import CommitteeDocument, CommitteeMeeting
from tutti.modules.ausschuss.access import CONFIDENTIAL, WRITE
from tutti.modules.ausschuss.common import LOCKED_STATUSES
from tutti.modules.ausschuss.send import Recipient, committee_recipients, may_send, what_to_send
from tutti.modules.ausschuss.visibility import item_numbers, visible_documents, visible_items


@dataclass
class MeetingDocuments:
    """What the pages of a meeting show about documents and sending.

    :param can_add: Whether the reader may add and remove documents now (the right to write and
        minutes that are not closed).
    :param by_item: Documents by the id of their item as text (closed minutes read item ids as text
        from their snapshot); the empty text holds those of the meeting.
    :param total: Number of documents the reader sees.
    :param items: Items to choose in the dialog: id, number and title, only the visible ones.
    :param can_send: Whether the button "An Ausschuss senden" is shown: relay set up, the right to
        write and a meeting that is not cancelled.
    :param what: ``agenda`` or ``minutes``, what the sending would send.
    :param recipients: People the mail can go to, for the dialog.
    :param can_confidential: Whether the dialog "PDF" offers the full version.
    """

    can_add: bool
    by_item: dict[str, list[CommitteeDocument]] = field(default_factory=dict)
    total: int = 0
    items: list[tuple[uuid.UUID, int, str]] = field(default_factory=list)
    can_send: bool = False
    what: str = ""
    recipients: list[Recipient] = field(default_factory=list)
    can_confidential: bool = False


def meeting_documents(
    db: Session, ctx: GroupContext, settings: Settings, meeting: CommitteeMeeting
) -> MeetingDocuments:
    """Collects the documents and the sending of a meeting for a reader.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :param settings: Settings, to tell whether email is set up.
    :param meeting: The meeting, loaded with ``loading.meeting_in_group``.
    :return: The data; documents of confidential items are left out without the right.
    """
    can_confidential = ctx.can(CONFIDENTIAL)
    writer = ctx.can(WRITE)
    view = MeetingDocuments(can_add=writer and meeting.status not in LOCKED_STATUSES)
    documents = visible_documents(db, meeting, can_confidential)
    for document in documents:
        view.by_item.setdefault(str(document.item_id or ""), []).append(document)
    view.total = len(documents)
    if view.can_add:
        numbers = item_numbers(db, meeting, can_confidential)
        view.items = [
            (item.id, numbers[item.id], item.title)
            for item in visible_items(db, meeting, can_confidential)
        ]
    view.what = what_to_send(meeting)
    view.can_confidential = can_confidential
    view.can_send = writer and mail_enabled(settings) and may_send(meeting)
    if view.can_send:
        view.recipients = committee_recipients(db, ctx.group, meeting)
    return view
