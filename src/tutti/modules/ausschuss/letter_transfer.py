# SPDX-License-Identifier: AGPL-3.0-or-later
"""The letters of the committee in the account export and import (#1433).

Part of ``transfer.py``: the templates and the letters with their recipients travel in
``export.json``, the PDF of a sent letter as a file of the archive. The address book comes with the
group (``tutti.address_book.transfer``), before the letters, which find its entries in the objects.
The archive is untrusted: texts and dates are read by the type of their column
(``transfer_rows.read_value``), contacts and templates pass the checks of the forms, and an entry
that does not fit is left out with a note.

A letter arrives as a draft and is closed only when its PDF is in the archive and is one. Without
it the letter stays a draft and a note names it, so nobody takes a letter for filed whose sheet
nobody can open. Who wrote a letter is an account and is not taken over.
"""

import hashlib
import uuid
from collections.abc import Callable
from typing import Any

import pymupdf
from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.address_book.service import COPIED, AddressValues, checked_contact
from tutti.address_book.transfer import ADDRESS_KIND
from tutti.attachment_files import AttachmentFileError, prepare_file
from tutti.config import Settings
from tutti.file_cleanup import delete_after_rollback
from tutti.filestore import file_store
from tutti.groups.transfer_kinds import ArchiveReader, ArchiveWriter, ImportedGroup, Objects
from tutti.groups.transfer_rows import read_value
from tutti.history.service import jsonable
from tutti.i18n import _
from tutti.models import (
    Address,
    AttachmentKind,
    CommitteeLetter,
    CommitteeLetterRecipient,
    CommitteeLetterTemplate,
    Group,
)
from tutti.modules.ausschuss.appointments import PROJECT_LINK_KIND
from tutti.modules.ausschuss.common import MAX_TEXT, required_text, text_or_none
from tutti.modules.ausschuss.history import LETTER_KIND
from tutti.modules.ausschuss.letter_export import letter_file_path
from tutti.modules.ausschuss.letter_setup import (
    MAX_TEMPLATES,
    LetterSettings,
    TemplateValues,
    checked_letterhead,
    checked_template,
)
from tutti.storage import committee_letter_file_key

TEMPLATE_FIELDS = ("name", "subject", "salutation", "body", "closing")
LETTER_FIELDS = (
    "subject",
    "salutation",
    "body",
    "place",
    "written_on",
    "closing",
    "signer",
    "signer_role",
    "created_at",
)

# Writes one entry in a savepoint: German name of the entry for the note, and the function
type Attempt = Callable[[str, Callable[[], Any]], Any]


# --- Export ------------------------------------------------------------------------------------


def _entry(row: Any, fields: tuple[str, ...]) -> dict[str, Any]:
    """Writes columns of a row for the archive.

    :param row: The row.
    :param fields: Names of the columns.
    :return: JSON values by name.
    """
    return {name: jsonable(getattr(row, name)) for name in fields}


def export_letters(db: Session, group: Group) -> dict[str, Any]:
    """Describes templates and letters of a group.

    :param db: Database session.
    :param group: The group.
    :return: The keys ``letter_templates`` and ``letters`` of the committee's part.
    """
    recipients: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for each in db.scalars(
        select(CommitteeLetterRecipient)
        .where(CommitteeLetterRecipient.group_id == group.id)
        .order_by(CommitteeLetterRecipient.position, CommitteeLetterRecipient.id)
    ):
        recipients.setdefault(each.letter_id, []).append(
            {
                "address_id": str(each.address_id) if each.address_id else None,
                "page_count": each.page_count,
                **_entry(each, COPIED),
            }
        )
    return {
        "letter_templates": [
            _entry(each, TEMPLATE_FIELDS)
            for each in db.scalars(
                select(CommitteeLetterTemplate)
                .where(CommitteeLetterTemplate.group_id == group.id)
                .order_by(CommitteeLetterTemplate.name, CommitteeLetterTemplate.id)
            )
        ],
        "letters": [
            {
                "id": str(each.id),
                **_entry(each, LETTER_FIELDS),
                "project": str(each.link_id) if each.link_id else None,
                "sent_on": jsonable(each.sent_on),
                "sha256": each.sha256,
                "recipients": recipients.get(each.id, []),
            }
            for each in db.scalars(
                select(CommitteeLetter)
                .where(CommitteeLetter.group_id == group.id)
                .order_by(CommitteeLetter.written_on, CommitteeLetter.id)
            )
        ],
    }


def export_letter_files(
    db: Session, group: Group, data: dict[str, Any], writer: ArchiveWriter
) -> None:
    """Puts the PDFs of the sent letters into the archive.

    :param db: Database session.
    :param group: The group.
    :param data: The committee's part of the group; its sent letters get their ``path``.
    :param writer: Writes the files into the archive.
    """
    # Imported here: the module package imports this file when it builds its spec
    from tutti.modules.ausschuss.letters import letter_filename

    entries = {entry["id"]: entry for entry in data["letters"]}
    for letter in db.scalars(
        select(CommitteeLetter)
        .where(CommitteeLetter.group_id == group.id, CommitteeLetter.stored_name.is_not(None))
        .order_by(CommitteeLetter.written_on, CommitteeLetter.id)
    ):
        assert letter.stored_name is not None
        entries[str(letter.id)]["path"] = writer.add(
            committee_letter_file_key(group.id, letter.stored_name),
            letter_filename(letter, None),
            letter_file_path(letter),
        )


# --- Import ------------------------------------------------------------------------------------


def _entries(data: Any, key: str) -> list[dict[str, Any]]:
    """Reads a list of the archive, leaving out what is no object.

    :param data: An object of the archive.
    :param key: Name of the list.
    :return: The entries that are objects.
    """
    value = data.get(key)
    return [each for each in value if isinstance(each, dict)] if isinstance(value, list) else []


def _values(table: Any, entry: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    """Reads columns of an entry by their type.

    :param table: Model of the row.
    :param entry: The entry of the archive.
    :param fields: Names of the columns.
    :return: Values by name.
    :raises ValueError: for a value that does not fit its column.
    """
    return {name: read_value(table.__table__.c[name], entry.get(name)) for name in fields}


def _named(kind: str, value: Any) -> str:
    """Names an entry for a note.

    :param kind: German text with ``{name}``.
    :param value: Name as the archive has it, whatever it is.
    :return: The text with the name in quotation marks.
    """
    return kind.format(name=f"„{str(value or '?')[:80]}“")


def imported_letterhead(settings: dict[str, Any]) -> LetterSettings:
    """Reads sender and footer from the settings of the archive.

    :param settings: ``office_settings`` of the committee's part.
    :return: Both, empty for what is missing or does not fit.
    """
    sender, footer = settings.get("letter_sender"), settings.get("letter_footer")
    if not isinstance(sender, str) or not isinstance(footer, str) or "\0" in sender + footer:
        return LetterSettings()
    try:
        return checked_letterhead(LetterSettings(sender, footer))
    except ValueError:
        return LetterSettings()


def import_letters(
    db: Session, group: Group, data: dict[str, Any], objects: Objects, attempt: Attempt
) -> None:
    """Writes templates and letters of an imported group; every letter as a draft.

    :param db: Database session, the caller commits.
    :param group: The new group.
    :param data: The committee's part of the group.
    :param objects: New ids by kind and old id: read for the projects and the address
        book, filled with the letters.
    :param attempt: Writes one entry in a savepoint and notes one that does not fit.
    """
    for entry in _entries(data, "letter_templates")[:MAX_TEMPLATES]:

        def write_template(entry: dict[str, Any] = entry) -> None:
            """Writes one template."""
            values = _values(CommitteeLetterTemplate, entry, TEMPLATE_FIELDS)
            template = TemplateValues(**{**values, "name": values["name"] or ""})
            db.add(CommitteeLetterTemplate(group_id=group.id, **checked_template(template)))

        attempt(_named(_("Briefvorlage {name}"), entry.get("name")), write_template)
    for entry in _entries(data, "letters"):

        def write_letter(entry: dict[str, Any] = entry) -> None:
            """Writes one letter with its recipients."""
            letter = _import_letter(db, group, entry, objects)
            objects[(LETTER_KIND, str(entry.get("id")))] = letter.id

        attempt(_named(_("Schreiben {name}"), entry.get("subject")), write_letter)


def _import_letter(
    db: Session,
    group: Group,
    entry: dict[str, Any],
    objects: Objects,
) -> CommitteeLetter:
    """Writes one letter as a draft.

    :param db: Database session.
    :param group: The new group.
    :param entry: The letter of the archive.
    :param objects: New ids, for the project and the entries of the address book.
    :return: The letter, flushed.
    :raises ValueError: for a value that does not fit or too many recipients.
    """
    # As in ``export_letter_files``
    from tutti.modules.ausschuss.letters import MAX_RECIPIENTS

    values = _values(CommitteeLetter, entry, LETTER_FIELDS)
    created_at = values.pop("created_at")
    if values["written_on"] is None:
        raise ValueError("written_on")
    values["subject"] = required_text(values["subject"] or "", "subject", "")
    values["body"] = text_or_none(values["body"], "body", "", MAX_TEXT)
    # A project that did not come along leaves the letter without one, as at an appointment
    project = objects.get((PROJECT_LINK_KIND, str(entry.get("project"))))
    letter = CommitteeLetter(
        id=uuid.uuid4(),
        group_id=group.id,
        link_kind=PROJECT_LINK_KIND if project else None,
        link_id=project,
        **values,
    )
    if created_at is not None:
        letter.created_at = created_at
    db.add(letter)
    db.flush()
    recipients = _entries(entry, "recipients")
    if len(recipients) > MAX_RECIPIENTS:
        raise ValueError("recipients")
    linked: set[uuid.UUID] = set()
    for position, each in enumerate(recipients):
        contact = _values(CommitteeLetterRecipient, each, COPIED)
        address_id = _own_address(db, group, objects, each.get("address_id"))
        # A letter names an entry of the address book once; a second one keeps only its data
        if address_id in linked:
            address_id = None
        elif address_id is not None:
            linked.add(address_id)
        db.add(
            CommitteeLetterRecipient(
                group_id=group.id,
                letter_id=letter.id,
                position=position,
                address_id=address_id,
                **checked_contact(AddressValues(**{**contact, "name": contact["name"] or ""})),
            )
        )
    db.flush()
    return letter


def _own_address(db: Session, group: Group, objects: Objects, old_id: object) -> uuid.UUID | None:
    """Finds the new entry of the address book for the id a recipient names.

    The objects hold the entries of all groups of the account, and the archive is untrusted: an
    entry of another group would hand its changes on to this one.

    :param db: Database session.
    :param group: The new group.
    :param objects: New ids by kind and old id.
    :param old_id: ``address_id`` in the export.
    :return: The entry, ``None`` when this group has none for it.
    """
    found = objects.get((ADDRESS_KIND, str(old_id)))
    address = db.get(Address, found) if found else None
    return address.id if address is not None and address.group_id == group.id else None


def import_letter_files(
    db: Session,
    settings: Settings,
    imported: ImportedGroup,
    objects: Objects,
    reader: ArchiveReader,
    notes: list[str],
) -> None:
    """Stores the PDFs of the sent letters and closes those letters.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store.
    :param imported: The new group with its part of the archive.
    :param objects: New ids of the letters by the id in the export.
    :param reader: Reads the files from the archive.
    :param notes: Collects the letters that stay a draft.
    """
    for entry in _entries(imported.data, "letters"):
        letter_id = objects.get((LETTER_KIND, str(entry.get("id"))))
        letter = db.get(CommitteeLetter, letter_id) if letter_id else None
        if letter is None or letter.group_id != imported.group.id or not entry.get("sent_on"):
            continue
        # Two entries with the same id name the same letter
        if letter.sent_on is None and not _close(db, settings, letter, entry, reader):
            notes.append(
                _named(
                    _("Schreiben {name} ist wieder ein Entwurf: Sein PDF fehlt im Archiv."),
                    letter.subject,
                )
            )


def _close(
    db: Session,
    settings: Settings,
    letter: CommitteeLetter,
    entry: dict[str, Any],
    reader: ArchiveReader,
) -> bool:
    """Stores the PDF of one letter and marks it as sent on the day of the archive.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param letter: The imported letter, a draft.
    :param entry: Its entry in the archive.
    :param reader: Reads the file.
    :return: Whether the letter is closed; ``False`` without a file that is a PDF with the pages
        the recipients name, or for a broken day.
    """
    content = reader.read(str(entry.get("path") or ""), str(entry.get("sha256") or ""))
    if content is None:
        return False
    try:
        sent_on = read_value(CommitteeLetter.__table__.c.sent_on, entry["sent_on"])
        prepared = prepare_file(content, AttachmentKind.DOCUMENT)
    except (ValueError, AttachmentFileError):
        return False
    rows = list(
        db.scalars(
            select(CommitteeLetterRecipient)
            .where(CommitteeLetterRecipient.letter_id == letter.id)
            .order_by(CommitteeLetterRecipient.position)
        )
    )
    counts = [each.get("page_count") for each in _entries(entry, "recipients")]
    if prepared.suffix != ".pdf" or not _fits(content, counts):
        return False
    stored_name = f"{uuid.uuid4().hex}.pdf"
    key = committee_letter_file_key(letter.group_id, stored_name)
    store = file_store(settings)
    delete_after_rollback(db, store, [key])
    # As it was filed, not as ``prepare_file`` would tidy it
    store.write_bytes(key, content)
    letter.sent_on = sent_on
    letter.stored_name = stored_name
    letter.size_bytes = len(content)
    letter.sha256 = hashlib.sha256(content).hexdigest()
    for row, count in zip(rows, counts, strict=True):
        row.page_count = count
    db.flush()
    return True


def _fits(content: bytes, counts: list[Any]) -> bool:
    """Checks that the pages of the recipients are the pages of the PDF.

    :param content: The PDF.
    :param counts: Pages per recipient as the archive names them.
    :return: Whether they are positive numbers that add up; always for a letter without recipients.
    """
    if not counts:
        return True
    if any(type(count) is not int or count < 1 for count in counts):
        return False
    with pymupdf.open(stream=content, filetype="pdf") as document:
        return bool(document.page_count == sum(counts))
