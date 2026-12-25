# SPDX-License-Identifier: AGPL-3.0-or-later
"""Upload of a forScore setlist export (``.4ss``) into the import assistant (#390).

A setlist export holds a setlist and, if the musician chose so, the PDFs in it with what forScore
knows about each. The upload turns it into two things at once:

- a planned setlist of the group, named after the file: separators become headings, every line
  a hint ("Noch nicht importiert: …") until its PDF is confirmed in the review, lines whose PDF
  is not in the export a hint that says so;
- one import job per PDF, carrying the forScore fields (``fields.metadata_json``) and the text
  of its hint line, so confirming puts the score set in its place (``forscore.place_in_setlist``).

The setlist is committed before the jobs, each job commits on its own (``create_job``); a quota
that runs out halfway leaves the remaining lines as hints, the result says how many jobs exist.
"""

import io
import uuid
from dataclasses import dataclass, field
from typing import BinaryIO

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.change_seq import lock_groups
from tutti.config import Settings
from tutti.forscore import ForscoreFileError, SetlistExport, read_setlist_export
from tutti.forscore.fields import (  # noqa: F401  (re-exported for the routes and the API)
    GZIP_MAGIC,
    MAX_NAME_LENGTH,
    is_backup,
    is_setlist_export,
    metadata_json,
    setlist_name,
)
from tutti.i18n import N_, _
from tutti.models import (
    Group,
    ImportJob,
    QuotaMetric,
    Setlist,
    SetlistEntry,
    SetlistEntryKind,
    SetlistKind,
    SetlistStatus,
)
from tutti.modules.importer.forscore import (
    MAX_HINT_LENGTH,
    NO_PDF_PREFIX,
    PENDING_PREFIX,
    hint_text,
)
from tutti.modules.importer.service import create_job
from tutti.modules.noten.setlists.types import default_setlist_type
from tutti.quotas.usage import QuotaExceededError, ensure_room
from tutti.storage import RejectedUploadError

# PDFs hardly compress, so the unpacked export is about as large as the upload; twice the upload
# limit leaves room for the archive around them without letting a gzip bomb through
UNPACKED_FACTOR = 2

# Most PDFs one export may queue; a setlist of a concert has a few dozen, and the multipart limit
# of a plain upload (1000 files) must not be bypassed by packing them into one file
MAX_PDFS = 200

# A setlist export creates a setlist, which the import right alone does not allow
SETLIST_PERMISSION = "noten.schreiben"

# Marked with ``N_``; routes and API translate them where they answer (``_(NO_SETLISTS)``)
NO_SETLISTS = N_("Für eine forScore-Setlist brauchst du das Recht, Setlists anzulegen.")
BACKUP_REFUSED = N_(
    "Ein forScore-Backup (.4sb) enthält keine PDFs. Exportiere die Setlist mit PDFs als .4ss oder "
    "gleiche das Backup unter „forScore-Abgleich“ mit dem Bestand ab."
)


@dataclass
class ForscoreUpload:
    """What a setlist export became.

    :param setlist: The draft setlist.
    :param jobs: The queued import jobs, one per PDF.
    :param without_pdf: Titles of lines whose PDF was not in the export.
    :param failure: Why the jobs stopped early (quota or a broken PDF), ``None`` when all exist.
    :param failed_file: Name of the PDF that failed.
    """

    setlist: Setlist
    jobs: list[ImportJob] = field(default_factory=list)
    without_pdf: list[str] = field(default_factory=list)
    failure: RejectedUploadError | QuotaExceededError | None = None
    failed_file: str | None = None

    @property
    def error(self) -> str | None:
        """Names the PDF the jobs stopped at and why.

        :return: German text, ``None`` when every PDF got its job.
        """
        if self.failure is None:
            return None
        return f"{self.failed_file}: {self.failure.message}"


def forscore_message(outcome: ForscoreUpload) -> str:
    """Says in one message what a setlist export became.

    :param outcome: Result of ``import_setlist_export``.
    :return: German text for a toast or the API.
    """
    jobs = len(outcome.jobs)
    text = _("Setlist „{name}“ angelegt, {jobs} PDF(s) werden verarbeitet.").format(
        name=outcome.setlist.name, jobs=jobs
    )
    if outcome.without_pdf:
        text += " " + _("{count} Stück(e) ohne PDF im Export.").format(
            count=len(outcome.without_pdf)
        )
    if outcome.error:
        text += " " + _("Abgebrochen bei {error}").format(error=outcome.error)
    return text


def read_upload(upload: BinaryIO, filename: str, settings: Settings) -> SetlistExport:
    """Reads an uploaded setlist export, within the upload limit.

    :param upload: Readable stream of the upload.
    :param filename: Name of the upload; the setlist is named after it.
    :param settings: Settings with ``MAX_UPLOAD_MB``.
    :return: The setlist and its PDFs.
    :raises RejectedUploadError: When the file is too large or no setlist export.
    """
    limit = settings.max_upload_mb * 1024 * 1024
    data = upload.read(limit + 1)
    if len(data) > limit:
        raise RejectedUploadError(
            _("Die Datei ist größer als {mb} MB.").format(mb=settings.max_upload_mb)
        )
    try:
        return read_setlist_export(data, setlist_name(filename), limit * UNPACKED_FACTOR)
    except ForscoreFileError as error:
        raise RejectedUploadError(str(error)) from error


def import_setlist_export(
    db: Session,
    settings: Settings,
    group_id: uuid.UUID,
    user_id: uuid.UUID,
    export: SetlistExport,
) -> ForscoreUpload:
    """Creates the draft setlist and queues one import job per PDF of the export.

    :param db: Database session; the setlist and every job are committed.
    :param settings: Settings for the file store and the limits.
    :param group_id: Group the setlist and jobs belong to; the caller checked the rights.
    :param user_id: User who uploaded.
    :param export: The read export.
    :return: The setlist, the jobs and the lines without PDF.
    :raises RejectedUploadError: When the export has neither lines nor PDFs, or too many PDFs.
    :raises QuotaExceededError: When storage or import pages are used up already; nothing is
        created then.
    """
    if not export.setlist.items and not export.files:
        raise RejectedUploadError(_("Die forScore-Setlist ist leer."))
    if len(export.files) > MAX_PDFS:
        raise RejectedUploadError(
            _(
                "Die forScore-Setlist enthält mehr als {max} PDFs. Teile sie in forScore auf."
            ).format(max=MAX_PDFS)
        )
    # The group first, as in every change of a setlist (#1085): before the counters, and before the
    # type of the setlist is read
    lock_groups(db, [group_id])
    # A full account would leave a setlist of hints behind on every try
    account_id = db.scalar(select(Group.account_id).where(Group.id == group_id))
    for metric in (QuotaMetric.STORAGE, QuotaMetric.IMPORT_PAGES):
        ensure_room(db, settings, account_id, metric)
    with_pdf = {exported.metadata.file_path for exported in export.files}
    # Hints never repeat a heading or each other, the review finds its line by the text
    taken = {item.title[:MAX_HINT_LENGTH] for item in export.setlist.items if item.heading}
    # One hint per PDF: a piece that comes twice in the setlist shares it, so confirming fills
    # both places
    hints: dict[str, str] = {}
    setlist = Setlist(
        group_id=group_id,
        name=export.setlist.name[:MAX_NAME_LENGTH],
        kind=SetlistKind.EVENT,
        type=default_setlist_type(db, db.get(Group, group_id)),
        status=SetlistStatus.PLANNED,
    )
    db.add(setlist)
    db.flush()
    result = ForscoreUpload(setlist=setlist)
    for position, item in enumerate(export.setlist.items):
        if item.heading:
            text = item.title[:MAX_HINT_LENGTH]
        elif item.file_path in with_pdf:
            if item.file_path not in hints:
                hints[item.file_path] = hint_text(PENDING_PREFIX, item.title, taken)
            text = hints[item.file_path]
        else:
            text = hint_text(NO_PDF_PREFIX, item.title, taken)
            result.without_pdf.append(item.title)
        db.add(
            SetlistEntry(
                group_id=group_id,
                setlist_id=setlist.id,
                position=position,
                kind=SetlistEntryKind.HEADING,
                text=text,
            )
        )
    db.commit()
    for exported in export.files:
        metadata = exported.metadata
        try:
            job = create_job(
                db,
                settings,
                group_id,
                user_id,
                metadata.file_path,
                io.BytesIO(exported.pdf),
                source_metadata=metadata_json(metadata),
                setlist_id=setlist.id,
                setlist_placeholder=hints.get(metadata.file_path),
            )
        except (RejectedUploadError, QuotaExceededError) as error:
            result.failure, result.failed_file = error, metadata.file_path
            break
        result.jobs.append(job)
    return result
