# SPDX-License-Identifier: AGPL-3.0-or-later
"""Letters of the committee (#1433): writing, recipients, the PDF and marking as sent.

The secretary writes an invitation or another letter in the print design of the group, saves or
shares the PDF and marks the letter as sent. Tutti sends nothing itself: the PDF goes to the mail
program of the device or onto paper.

- A letter is a draft until ``mark_sent`` draws the PDF once more, puts it into the file store
  (``storage.committee_letter_file_key``, counted by the storage quota) and closes the letter.
  From then on nothing of it changes (``LetterSent``); ``copy_letter`` makes a new draft from it.
- It may belong to a project of the organisation, kept as kind and id like at an appointment. The
  name is shown, and its placeholders are filled (``letter_texts.py``), only for a writer who may
  read the organisation.
- Recipients are copies. One with an ``address_id`` takes its data from the address book, and as
  long as the letter is a draft it follows the entry (``address_use.follow_address``); one
  without is typed in. No recipient at all gives a plain sheet.
- A letter whose PDF would show a placeholder in braces cannot be marked as sent (``open_points``).

Letters are not confidential: everybody who may read the committee reads them. Writing needs
``ausschuss.schreiben``, deleting a sent letter ``ausschuss.freigeben`` (the callers check it).
Every change leaves a history entry without the text and without the recipients.
"""

import hashlib
import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from datetime import date

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from tutti.address_book.service import COPIED, AddressError, AddressValues, checked_contact
from tutti.clock import today
from tutti.config import Settings
from tutti.date_limits import check_days
from tutti.file_cleanup import delete_after_commit, delete_after_rollback
from tutti.filestore import file_store
from tutti.history.service import record_event
from tutti.i18n import _, format_day
from tutti.models import (
    Address,
    CommitteeLetter,
    CommitteeLetterRecipient,
    CommitteeLetterTemplate,
    Group,
    PlanningProject,
    QuotaMetric,
    User,
)
from tutti.modules.ausschuss.appointments import PROJECT_LINK_KIND
from tutti.modules.ausschuss.common import (
    MAX_NAME,
    MAX_TEXT,
    CommitteeError,
    changes_of,
    lock_and_reread,
    required_text,
    text_or_none,
    values_of,
)
from tutti.modules.ausschuss.history import LETTER_FIELDS, LETTER_KIND
from tutti.modules.ausschuss.letter_pdf import (
    MAX_PAGES,
    LetterRecipient,
    LetterSheet,
    TooManyPages,
    pages_of,
    render,
    salutation_for,
)
from tutti.modules.ausschuss.letter_setup import letter_settings
from tutti.modules.ausschuss.letter_texts import (
    fill,
    open_in,
    project_values,
    recipient_values,
)
from tutti.print_design import load_print_design
from tutti.purchase import clean_filename
from tutti.quotas.usage import ensure_room
from tutti.storage import committee_letter_file_key

# Every recipient is a letter of their own in one PDF that is drawn within a request
MAX_RECIPIENTS = 100
DRAFT = "draft"
SENT = "sent"
# Texts of a letter; the history says that they changed, not what they say
TEXT_FIELDS = ("salutation", "body", "closing")
# Texts the placeholders of the project are filled in
FILLED_FIELDS = ("subject", "salutation", "body", "closing")


class LetterSent(CommitteeError):
    """The letter is marked as sent and cannot be changed any more."""

    api_code = "closed"

    def __init__(self) -> None:
        super().__init__(
            _(
                "Das Schreiben ist als verschickt markiert und kann nicht mehr geändert werden. "
                "Eine Kopie davon lässt sich weiter bearbeiten."
            )
        )


class SentLetterKept(PermissionError):
    """A sent letter may only be deleted with ``ausschuss.freigeben``."""


class LetterFileMissing(LookupError):
    """The PDF of a sent letter is not in the file store."""


@dataclass(frozen=True)
class RecipientValues:
    """A recipient as entered.

    :param id: Id of a recipient the letter has already, ``None`` for a new one.
    :param address_id: Entry of the address book; its data win over ``contact``.
    :param contact: Data typed in, needed without ``address_id``.
    """

    id: uuid.UUID | None = None
    address_id: uuid.UUID | None = None
    contact: AddressValues | None = None


@dataclass(frozen=True)
class LetterValues:
    """What is entered for a letter.

    :param subject: Subject.
    :param written_on: Day above the subject.
    :param salutation: For recipients without their own.
    :param body: Markdown.
    :param place: Place beside the day.
    :param closing: E.g. "Mit freundlichen Grüßen".
    :param signer: Name below the signature.
    :param signer_role: Office below the name.
    :param project_id: Project of the organisation of the same group, ``None`` for none.
    """

    subject: str
    written_on: date
    salutation: str | None = None
    body: str | None = None
    place: str | None = None
    closing: str | None = None
    signer: str | None = None
    signer_role: str | None = None
    project_id: uuid.UUID | None = None


@dataclass(frozen=True)
class OpenPoint:
    """A placeholder that would stand on the paper in braces.

    :param name: Name of the placeholder.
    :param recipient: Name of the recipient it has no value for, ``None`` for the whole letter.
    """

    name: str
    recipient: str | None = None


def values_from(letter: CommitteeLetter) -> LetterValues:
    """Reads the values of a letter, e.g. to change one field of it.

    :param letter: The letter.
    :return: Its values; the project is the id of the link.
    """
    return LetterValues(
        subject=letter.subject,
        written_on=letter.written_on,
        salutation=letter.salutation,
        body=letter.body,
        place=letter.place,
        closing=letter.closing,
        signer=letter.signer,
        signer_role=letter.signer_role,
        project_id=letter.link_id,
    )


# --- Reading -----------------------------------------------------------------------------------


def list_letters(
    db: Session,
    group: Group,
    *,
    state: str | None = None,
    project_id: uuid.UUID | None = None,
    query: str = "",
) -> list[CommitteeLetter]:
    """Lists the letters, drafts first, then by day with the newest first.

    :param db: Database session.
    :param group: Group of the committee.
    :param state: ``draft`` or ``sent``, ``None`` for both.
    :param project_id: Only letters of this project.
    :param query: Only letters with this text in subject, text or the name of a recipient.
    :return: The letters.
    """
    statement = select(CommitteeLetter).where(CommitteeLetter.group_id == group.id)
    if state == DRAFT:
        statement = statement.where(CommitteeLetter.sent_on.is_(None))
    elif state == SENT:
        statement = statement.where(CommitteeLetter.sent_on.is_not(None))
    if project_id is not None:
        statement = statement.where(
            CommitteeLetter.link_kind == PROJECT_LINK_KIND, CommitteeLetter.link_id == project_id
        )
    if query.strip():
        wanted = query.strip()
        named = select(CommitteeLetterRecipient.letter_id).where(
            CommitteeLetterRecipient.group_id == group.id,
            CommitteeLetterRecipient.name.icontains(wanted, autoescape=True),
        )
        statement = statement.where(
            or_(
                CommitteeLetter.subject.icontains(wanted, autoescape=True),
                CommitteeLetter.body.icontains(wanted, autoescape=True),
                CommitteeLetter.id.in_(named),
            )
        )
    return list(
        db.scalars(
            statement.order_by(
                CommitteeLetter.sent_on.is_not(None),
                CommitteeLetter.written_on.desc(),
                CommitteeLetter.created_at.desc(),
                CommitteeLetter.id,
            )
        )
    )


def recipients_of(
    db: Session, letter_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, list[CommitteeLetterRecipient]]:
    """Loads the recipients of several letters with one query.

    :param db: Database session.
    :param letter_ids: The letters.
    :return: Recipients in order by letter; a letter without one is missing.
    """
    found: dict[uuid.UUID, list[CommitteeLetterRecipient]] = {}
    if letter_ids:
        for row in db.scalars(
            select(CommitteeLetterRecipient)
            .where(CommitteeLetterRecipient.letter_id.in_(letter_ids))
            .order_by(CommitteeLetterRecipient.position, CommitteeLetterRecipient.id)
        ):
            found.setdefault(row.letter_id, []).append(row)
    return found


def recipients(db: Session, letter: CommitteeLetter) -> list[CommitteeLetterRecipient]:
    """Loads the recipients of a letter.

    :param db: Database session.
    :param letter: The letter.
    :return: The recipients in order.
    """
    return recipients_of(db, [letter.id]).get(letter.id, [])


def open_points(
    letter: CommitteeLetter, addressed: Sequence[CommitteeLetterRecipient]
) -> list[OpenPoint]:
    """Finds the placeholders that would stand on the paper as they are.

    The salutation counts as it is printed: "Liebe {ansprechperson}," without a person becomes the
    general salutation and is no open point.

    :param letter: The letter.
    :param addressed: Its recipients.
    :return: Those of the whole letter first, then those of single recipients.
    """
    texts = (letter.subject, letter.body, letter.closing)
    if not addressed:
        return [OpenPoint(name) for name in open_in((*texts, letter.salutation))]
    points: list[OpenPoint] = []
    whole: set[str] = set()
    for each in addressed:
        values = recipient_values(each.name, each.contact_person)
        greeting = salutation_for(letter.salutation, each.salutation, values)
        # A salutation of the recipient may name a placeholder of the project, too
        for name in open_in((*texts, greeting), known=values):
            if name in ("verein", "ansprechperson"):
                points.append(OpenPoint(name, each.name))
            elif name not in whole:
                whole.add(name)
                points.append(OpenPoint(name))
    return sorted(points, key=lambda point: point.recipient is not None)


# --- Writing -----------------------------------------------------------------------------------


def _project(
    db: Session, group: Group, project_id: uuid.UUID | None, may_link_project: bool
) -> PlanningProject | None:
    """Loads the project of a letter.

    :param db: Database session.
    :param group: Group of the letter.
    :param project_id: The project, ``None`` for none.
    :param may_link_project: Whether the writer may see projects (``can_see_projects``).
    :return: The project.
    :raises CommitteeError: without the right to see projects or for one of another group.
    """
    if project_id is None:
        return None
    if not may_link_project:
        raise CommitteeError(
            _("Projekte lassen sich nur mit dem Recht zum Lesen der Organisation verknüpfen."),
            "project_id",
        )
    project = db.get(PlanningProject, project_id)
    if project is None or project.group_id != group.id:
        raise CommitteeError(_("Dieses Projekt gibt es in der Gruppe nicht."), "project_id")
    return project


def _apply(
    db: Session,
    group: Group,
    letter: CommitteeLetter,
    values: LetterValues,
    *,
    may_link_project: bool,
    keep_project: bool,
) -> None:
    """Checks the values of a letter and writes them into it.

    :param db: Database session.
    :param group: Group of the letter.
    :param letter: The letter to fill.
    :param values: Entered values.
    :param may_link_project: Whether the writer may see projects; only then the placeholders of
        the project are filled, they would tell its name.
    :param keep_project: Leave the link as it is and ignore ``values.project_id``.
    :raises CommitteeError: when a value breaks a rule.
    """
    check_days(CommitteeError, letter, written_on=values.written_on)
    wanted = letter.link_id if keep_project else values.project_id
    project = None
    if not keep_project:
        project = _project(db, group, wanted, may_link_project)
        letter.link_kind = PROJECT_LINK_KIND if project is not None else None
        letter.link_id = project.id if project is not None else None
    elif wanted is not None and may_link_project:
        # Gone in the meantime: the letter keeps the id and nothing is filled
        project = db.get(PlanningProject, wanted)
    if project is not None and project.group_id == group.id:
        known = project_values(project)
        values = replace(
            values, **{name: fill(getattr(values, name), known) for name in FILLED_FIELDS}
        )
    letter.written_on = values.written_on
    letter.subject = required_text(
        " ".join((values.subject or "").split()), "subject", _("Der Betreff")
    )
    letter.salutation = text_or_none(values.salutation, "salutation", _("Die Anrede"))
    letter.body = text_or_none(values.body, "body", _("Der Text"), MAX_TEXT)
    letter.place = text_or_none(values.place, "place", _("Der Ort"))
    letter.closing = text_or_none(values.closing, "closing", _("Der Gruß"))
    letter.signer = text_or_none(values.signer, "signer", _("Der Name"))
    letter.signer_role = text_or_none(values.signer_role, "signer_role", _("Die Funktion"))


def starting_values(
    db: Session,
    group: Group,
    user: User,
    template: CommitteeLetterTemplate | None = None,
) -> LetterValues:
    """Fills in what a new letter starts with.

    The texts come from the template. The place is that of the last letter of the group, name and
    office of who signs are those of the last letter this user wrote.

    :param db: Database session.
    :param group: Group of the committee.
    :param user: Who writes.
    :param template: Template to start from.
    :return: The values; the subject is empty without one in the template.
    """
    newest = (
        select(CommitteeLetter)
        .where(CommitteeLetter.group_id == group.id)
        .order_by(CommitteeLetter.created_at.desc(), CommitteeLetter.id)
        .limit(1)
    )
    last = db.scalar(newest)
    own = db.scalar(newest.where(CommitteeLetter.created_by_id == user.id))
    closing = template.closing if template is not None else None
    return LetterValues(
        subject=(template.subject if template is not None else None) or "",
        written_on=today(),
        salutation=template.salutation if template is not None else None,
        body=template.body if template is not None else None,
        place=last.place if last is not None else None,
        closing=closing or _("Mit freundlichen Grüßen"),
        signer=own.signer if own is not None else user.display_name[:MAX_NAME],
        signer_role=own.signer_role if own is not None else None,
    )


def create_letter(
    db: Session,
    group: Group,
    user: User,
    values: LetterValues,
    *,
    addressed: Sequence[RecipientValues] = (),
    may_link_project: bool = False,
) -> CommitteeLetter:
    """Adds a draft.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param user: Who writes.
    :param values: Entered values, see ``starting_values``.
    :param addressed: The recipients.
    :param may_link_project: Whether the writer may see projects (``can_see_projects``).
    :return: The new letter, flushed.
    :raises CommitteeError: when a value breaks a rule.
    """
    letter = CommitteeLetter(id=uuid.uuid4(), group_id=group.id, created_by_id=user.id)
    _apply(db, group, letter, values, may_link_project=may_link_project, keep_project=False)
    db.add(letter)
    db.flush()
    _write_recipients(db, letter, addressed)
    record_event(
        db,
        group_id=group.id,
        kind=LETTER_KIND,
        object_id=letter.id,
        event="created",
        data={"title": letter.subject},
    )
    return letter


def update_letter(
    db: Session,
    group: Group,
    letter: CommitteeLetter,
    values: LetterValues,
    *,
    addressed: Sequence[RecipientValues] | None = None,
    may_link_project: bool = False,
    keep_project: bool = False,
) -> CommitteeLetter:
    """Changes a draft and records what changed.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param letter: The letter, loaded with ``loading.letter_in_group``.
    :param values: Entered values, all of them: ``values_from`` plus the change.
    :param addressed: The whole list of recipients, ``None`` leaves it as it is.
    :param may_link_project: Whether the writer may see projects.
    :param keep_project: Leave the project as it is (the writer does not see projects or did not
        send one).
    :return: The letter, flushed.
    :raises LetterSent: when it is sent.
    :raises CommitteeError: when a value breaks a rule.
    :raises RowGoneError: when it was deleted in the meantime.
    """
    lock_and_reread(db, letter)
    if letter.sent_on is not None:
        raise LetterSent
    before = values_of(letter, (*LETTER_FIELDS, *TEXT_FIELDS, "link_id"))
    _apply(db, group, letter, values, may_link_project=may_link_project, keep_project=keep_project)
    db.flush()
    changed = changes_of(before, values_of(letter, before))
    named = {name: change for name, change in changed.items() if name in LETTER_FIELDS}
    if named:
        _record(db, letter, "updated", {"changes": named})
    elif changed.keys() & set(TEXT_FIELDS):
        # Next to other changes the text needs no entry of its own
        _record(db, letter, "text")
    if "link_id" in changed:
        _record(db, letter, "project")
    if addressed is not None:
        set_recipients(db, letter, addressed)
    return letter


def _record(db: Session, letter: CommitteeLetter, event: str, data: dict | None = None) -> None:
    """Writes an entry into the history of a letter.

    :param db: Database session.
    :param letter: The letter.
    :param event: What happened.
    :param data: Details, never the text or a recipient.
    """
    record_event(
        db,
        group_id=letter.group_id,
        kind=LETTER_KIND,
        object_id=letter.id,
        event=event,
        data=data or {},
    )


def as_entered(row: CommitteeLetterRecipient) -> RecipientValues:
    """Turns a recipient back into what is entered, for a list with one change.

    :param row: The recipient.
    :return: Its values.
    """
    return RecipientValues(
        id=row.id,
        address_id=row.address_id,
        contact=AddressValues(**{name: getattr(row, name) for name in COPIED}),
    )


def _checked_contact(values: AddressValues, prefix: str) -> dict[str, str | None]:
    """Checks a recipient typed in like an entry of the address book.

    :param values: Entered values.
    :param prefix: What stands before the names in the request, e.g. ``recipients.2.``.
    :return: The values of ``COPIED`` as stored.
    :raises CommitteeError: when a value breaks a rule.
    """
    try:
        return checked_contact(values, prefix)
    except AddressError as error:
        raise CommitteeError(str(error), error.field) from None


def _write_recipients(
    db: Session, letter: CommitteeLetter, entered: Sequence[RecipientValues]
) -> bool:
    """Replaces the recipients of a draft; those named by their id keep it.

    :param db: Database session holding the lock of the group.
    :param letter: The draft.
    :param entered: The whole list in its new order.
    :return: Whether anything changed.
    :raises CommitteeError: for too many, an id or address of somebody else, the same entry of the
        address book twice, or a value that breaks a rule.
    """
    if len(entered) > MAX_RECIPIENTS:
        raise CommitteeError(
            _("Ein Schreiben geht an höchstens {limit} Empfänger.").format(limit=MAX_RECIPIENTS),
            "recipients",
        )
    rows = {row.id: row for row in recipients(db, letter)}
    wanted = {each.address_id for each in entered if each.address_id is not None}
    book = {
        address.id: address
        for address in db.scalars(
            select(Address).where(Address.group_id == letter.group_id, Address.id.in_(wanted))
        )
    }
    changed = False
    used: set[uuid.UUID] = set()
    kept: set[uuid.UUID] = set()
    for position, each in enumerate(entered):
        prefix = f"recipients.{position}."
        if each.address_id is not None:
            address = book.get(each.address_id)
            if address is None:
                raise CommitteeError(
                    _("Diesen Eintrag gibt es im Adressbuch nicht."), f"{prefix}address_id"
                )
            if address.id in used:
                raise CommitteeError(
                    _("„{name}“ steht schon in der Liste.").format(name=address.name),
                    f"{prefix}address_id",
                )
            used.add(address.id)
            stored = {name: getattr(address, name) for name in COPIED}
        else:
            stored = _checked_contact(each.contact or AddressValues(name=""), prefix)
        if each.id is not None:
            row = rows.get(each.id)
            if row is None or row.id in kept:
                raise CommitteeError(_("Diesen Empfänger hat das Schreiben nicht."), f"{prefix}id")
        else:
            row = CommitteeLetterRecipient(
                id=uuid.uuid4(), group_id=letter.group_id, letter_id=letter.id
            )
            db.add(row)
            changed = True
        kept.add(row.id)
        for name, value in {**stored, "address_id": each.address_id, "position": position}.items():
            if getattr(row, name) != value:
                setattr(row, name, value)
                changed = True
    for row_id, row in rows.items():
        if row_id not in kept:
            db.delete(row)
            changed = True
    db.flush()
    return changed


def set_recipients(
    db: Session, letter: CommitteeLetter, entered: Sequence[RecipientValues]
) -> None:
    """Replaces the recipients of a draft and records it.

    :param db: Database session, the caller commits.
    :param letter: The letter.
    :param entered: The whole list in its new order.
    :raises LetterSent: when it is sent.
    :raises CommitteeError: see ``_write_recipients``.
    :raises RowGoneError: when it was deleted in the meantime.
    """
    lock_and_reread(db, letter)
    if letter.sent_on is not None:
        raise LetterSent
    if _write_recipients(db, letter, entered):
        _record(db, letter, "recipients")


def copy_letter(db: Session, letter: CommitteeLetter, user: User) -> CommitteeLetter:
    """Makes a new draft with the same texts and recipients and the day of today.

    :param db: Database session, the caller commits.
    :param letter: The letter, draft or sent.
    :param user: Who copies it.
    :return: The new draft, flushed.
    """
    lock_and_reread(db, letter)
    copy = CommitteeLetter(
        id=uuid.uuid4(),
        group_id=letter.group_id,
        created_by_id=user.id,
        written_on=today(),
        **values_of(
            letter,
            (
                "subject",
                *TEXT_FIELDS,
                "place",
                "signer",
                "signer_role",
                "link_kind",
                "link_id",
            ),
        ),
    )
    db.add(copy)
    db.flush()
    # An entry of the address book gives its data of today, not those of the old letter
    _write_recipients(
        db, copy, [replace(as_entered(row), id=None) for row in recipients(db, letter)]
    )
    _record(db, copy, "created", {"title": copy.subject})
    return copy


def delete_letter(
    db: Session, settings: Settings, letter: CommitteeLetter, *, may_delete_sent: bool
) -> None:
    """Deletes a letter with its recipients and its stored PDF.

    The right is checked after the lock, so a draft that somebody marks as sent at the same moment
    is not deleted by a person who may only delete drafts.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store.
    :param letter: The letter.
    :param may_delete_sent: Whether the person has ``ausschuss.freigeben``.
    :raises RowGoneError: when it was deleted in the meantime.
    :raises SentLetterKept: for a sent letter without the right.
    """
    lock_and_reread(db, letter)
    if letter.sent_on is not None and not may_delete_sent:
        raise SentLetterKept
    if letter.stored_name is not None:
        delete_after_commit(
            db,
            file_store(settings),
            [committee_letter_file_key(letter.group_id, letter.stored_name)],
        )
    _record(db, letter, "deleted", {"title": letter.subject})
    db.delete(letter)
    db.flush()


# --- PDF and sending ---------------------------------------------------------------------------


def _draw(
    db: Session,
    settings: Settings,
    group: Group,
    letter: CommitteeLetter,
    addressed: Sequence[CommitteeLetterRecipient],
) -> tuple[bytes, list[int]]:
    """Draws the PDF of a letter as it is now.

    :param db: Database session.
    :param settings: Settings naming the file store, for logo and heading font.
    :param group: Group of the letter.
    :param letter: The letter.
    :param addressed: The recipients to draw a letter for.
    :return: The PDF and the number of pages of each letter.
    :raises CommitteeError: when all letters together are too long to draw.
    """
    head = letter_settings(db, group)
    sheet = LetterSheet(
        group_name=group.name,
        design=load_print_design(file_store(settings), group),
        subject=letter.subject,
        body=letter.body or "",
        dateline=", ".join(part for part in (letter.place, format_day(letter.written_on)) if part),
        salutation=letter.salutation,
        closing=letter.closing,
        signer=letter.signer,
        signer_role=letter.signer_role,
        sender=head.sender,
        footer=head.footer,
        recipients=tuple(
            LetterRecipient(each.name, each.contact_person, each.address, each.salutation)
            for each in addressed
        ),
    )
    try:
        return render(sheet)
    except TooManyPages:
        raise CommitteeError(
            _(
                "Die Schreiben an alle Empfänger haben zusammen mehr als {limit} Seiten. Kürze "
                "den Text oder teile die Empfänger auf zwei Schreiben auf."
            ).format(limit=MAX_PAGES),
            "body",
        ) from None


def subject_for(letter: CommitteeLetter, recipient: CommitteeLetterRecipient | None) -> str:
    """Gives the subject as the recipient reads it on the paper.

    :param letter: The letter.
    :param recipient: The recipient, ``None`` for the letter as a whole.
    :return: The subject, with the placeholders of the recipient filled.
    """
    if recipient is None:
        return letter.subject
    values = recipient_values(recipient.name, recipient.contact_person)
    return fill(letter.subject, values) or letter.subject


def letter_filename(letter: CommitteeLetter, recipient: CommitteeLetterRecipient | None) -> str:
    """Names the PDF for the download.

    :param letter: The letter.
    :param recipient: The recipient it is for, ``None`` for all.
    :return: E.g. ``Einladung zum Sommerfest - Brassband Musterhausen.pdf``.
    """
    name = subject_for(letter, recipient)
    if recipient is not None:
        name = f"{name} - {recipient.name}"
    # A dot in the name is no suffix to cut off
    return clean_filename(f"{name}.pdf", ".pdf")


def letter_pdf(
    db: Session,
    settings: Settings,
    group: Group,
    letter: CommitteeLetter,
    recipient_id: uuid.UUID | None = None,
) -> tuple[bytes, str]:
    """Gives the PDF of a letter: drawn now for a draft, the stored one for a sent letter.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param group: Group of the letter.
    :param letter: The letter.
    :param recipient_id: Only the letter of this recipient, ``None`` for all.
    :return: The PDF and its file name.
    :raises CommitteeError: when all letters of a draft together are too long to draw.
    :raises LetterFileMissing: when the stored PDF is gone.
    :raises LookupError: when the letter has no such recipient.
    """
    addressed = recipients(db, letter)
    chosen = next((each for each in addressed if each.id == recipient_id), None)
    if recipient_id is not None and chosen is None:
        raise LookupError(recipient_id)
    filename = letter_filename(letter, chosen)
    if letter.stored_name is None:
        content, _counts = _draw(
            db, settings, group, letter, [chosen] if chosen is not None else addressed
        )
        return content, filename
    key = committee_letter_file_key(letter.group_id, letter.stored_name)
    try:
        with file_store(settings).local_path(key) as path:
            content = path.read_bytes()
    except FileNotFoundError:
        raise LetterFileMissing(key) from None
    if chosen is not None and len(addressed) > 1:
        first = sum(each.page_count or 1 for each in addressed[: addressed.index(chosen)])
        content = pages_of(content, first, chosen.page_count or 1)
    return content, filename


def mark_sent(
    db: Session,
    settings: Settings,
    group: Group,
    letter: CommitteeLetter,
    *,
    check_quota: bool = True,
) -> None:
    """Closes a letter: draws its PDF, stores it and notes the day.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store.
    :param group: Group of the letter.
    :param letter: The letter.
    :param check_quota: Refuse when the storage of the account is full.
    :raises LetterSent: when it is sent already.
    :raises CommitteeError: when it has no text or a placeholder is left.
    :raises QuotaExceededError: when the account has used up its storage.
    :raises RowGoneError: when it was deleted in the meantime.
    """
    lock_and_reread(db, letter)
    if letter.sent_on is not None:
        raise LetterSent
    if not letter.body:
        raise CommitteeError(_("Das Schreiben hat noch keinen Text."), "body")
    addressed = recipients(db, letter)
    points = open_points(letter, addressed)
    if points:
        names = ", ".join(dict.fromkeys(f"{{{point.name}}}" for point in points))
        raise CommitteeError(
            _("Im Schreiben stehen noch Platzhalter ohne Wert: {names}").format(names=names), "body"
        )
    if check_quota:
        ensure_room(db, settings, group.account_id, QuotaMetric.STORAGE)
    content, counts = _draw(db, settings, group, letter, addressed)
    stored_name = f"{uuid.uuid4().hex}.pdf"
    key = committee_letter_file_key(letter.group_id, stored_name)
    store = file_store(settings)
    delete_after_rollback(db, store, [key])
    store.write_bytes(key, content)
    letter.sent_on = today()
    letter.stored_name = stored_name
    letter.size_bytes = len(content)
    letter.sha256 = hashlib.sha256(content).hexdigest()
    for each, count in zip(addressed, counts, strict=False):
        each.page_count = count
    db.flush()
    _record(db, letter, "mailed")


def count_drafts(db: Session, group: Group) -> int:
    """Counts the drafts of a group, for the overview.

    :param db: Database session.
    :param group: Group of the committee.
    :return: The number.
    """
    return (
        db.scalar(
            select(func.count())
            .select_from(CommitteeLetter)
            .where(CommitteeLetter.group_id == group.id, CommitteeLetter.sent_on.is_(None))
        )
        or 0
    )
