# SPDX-License-Identifier: AGPL-3.0-or-later
"""Confirming an import: the editor's corrected assignment becomes a score set with parts.

The recognition only makes suggestions. In the review an editor changes instruments and numbers,
moves pages between parts, discards parts and fixes title, composer, arranger and archive number.
Nothing is saved before this function runs. It then creates a score set (or extends an existing
one), cuts every kept part out of the uploaded PDF into its own file below the key
``<group_id>/<score_set_id>/`` of the file store and removes the import. Download names are not
stored, they are built from archive number, title and part when a file is delivered
(``download_filename``).

A correction an editor confirms can become a synonym of the instrument, so the next import reads
the same header correctly. Synonyms belong to the global instrument list; adding them is allowed
for editors like everywhere else.

Files are written before the commit and removed again if the commit fails, so a failed confirm
leaves neither rows nor files behind.
"""

import hashlib
import logging
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

from pypdf import PageObject, PdfReader, PdfWriter
from pypdf.generic import DictionaryObject, NameObject
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import ObjectDeletedError

from tutti.config import Settings
from tutti.error_codes import coded
from tutti.filestore import FileStore, file_store, staging_path
from tutti.forscore.metadata import MAX_TEXT_LENGTH
from tutti.i18n import _
from tutti.input_limits import check_count, check_text
from tutti.models import (
    Group,
    ImportJob,
    ImportJobStatus,
    ImportPart,
    Instrument,
    InstrumentSynonym,
    Piece,
    ScoreFile,
    ScoreSet,
    ScoreSetStatus,
)
from tutti.modules.importer.forscore import apply_piece_metadata, place_in_setlist
from tutti.modules.importer.service import import_key, job_pdf, lock_job
from tutti.modules.noten.catalog.service import (
    SCORE_SET_TEXTS,
    lock_groups_of_pieces,
    piece_for_group,
)
from tutti.modules.noten.scores.lineup import (
    LineupError,
    lineup_from_files,
    lock_lineup,
    merge_lineup_from_files,
    refresh_status,
    set_lineup,
)
from tutti.modules.noten.scores.service import role_for_instrument
from tutti.parts import PartError, clean_part, clean_tuning
from tutti.pieces import PIECE_TEXTS
from tutti.stats.daily import bump
from tutti.storage import score_file_key

logger = logging.getLogger(__name__)

MAX_SYNONYM_LENGTH = 60
# Most parts of one confirmation, more than any score brings
MAX_PARTS = 1000
# Longest PDF the schema of the API names; the pages of the import itself are the real limit
MAX_PAGES = 10_000


class ConfirmError(ValueError):
    """The confirmation cannot be done; the message is German and meant for the editor.

    :param message: Translated text.
    :param field: Name of the field, empty when it is about none.
    """

    def __init__(self, message: str, field: str = "") -> None:
        super().__init__(message)
        self.field = field


class ImportGoneError(ConfirmError):
    """The import was confirmed or deleted by somebody else meanwhile."""

    api_code = "already_done"


@dataclass(frozen=True)
class PartInput:
    """One part as the editor left it in the review.

    :param instrument_id: Chosen instrument, ``None`` only for a discarded part.
    :param part: Part designation ("2", "Solo"), ignored for scores.
    :param tuning: Tuning ("B"), ignored for scores.
    :param pages: 1-based pages of the job's PDF that make up the part.
    :param discard: Whether the part is left out.
    :param learn_synonym: Header text to remember as synonym of the instrument, when confirmed.
    """

    instrument_id: uuid.UUID | None
    part: str | None
    pages: list[int]
    tuning: str | None = None
    discard: bool = False
    learn_synonym: str | None = None


@dataclass(frozen=True)
class ConfirmInput:
    """Everything the review sends on confirmation.

    :param title: Title of a new piece; ignored when an existing piece or score set is chosen.
    :param composer: Composer of a new piece.
    :param arranger: Arranger of a new piece.
    :param archive_number: Archive number of a new score set.
    :param piece_id: Existing catalog piece to use for a new score set of this group.
    :param target_score_set_id: Score set of this group to extend instead of creating one.
    :param parts: The parts to save.
    """

    title: str = ""
    composer: str | None = None
    arranger: str | None = None
    archive_number: str | None = None
    piece_id: uuid.UUID | None = None
    target_score_set_id: uuid.UUID | None = None
    parts: list[PartInput] = field(default_factory=list)


def check_parts(db: Session, job: ImportJob, parts: list[PartInput]) -> dict[uuid.UUID, Instrument]:
    """Validates the kept parts.

    :param db: Database session.
    :param job: The job whose PDF the pages refer to.
    :param parts: Parts of the confirmation.
    :return: The instruments of the kept parts by id.
    :raises ConfirmError: For a missing instrument, a bad page, a too long part or tuning, a page
        used twice, too many parts or no part at all.
    """
    check_count("parts", len(parts), MAX_PARTS, refuse=ConfirmError)
    # With their place among all parts sent, for the name of a refused field
    kept = [(place, part) for place, part in enumerate(parts) if not part.discard]
    if not kept:
        raise ConfirmError(_("Es bleibt keine Stimme übrig. Wähle mindestens eine aus."), "parts")
    ids = {part.instrument_id for _place, part in kept if part.instrument_id}
    instruments = {i.id: i for i in db.scalars(select(Instrument).where(Instrument.id.in_(ids)))}
    used: set[int] = set()
    for place, part in kept:
        path = f"parts.{place}"
        if part.instrument_id is None or part.instrument_id not in instruments:
            raise ConfirmError(
                _("Bitte wähle für jede Stimme ein Instrument oder verwirf sie."),
                f"{path}.instrument_id",
            )
        if not part.pages:
            raise ConfirmError(
                _("Eine Stimme hat keine Seiten. Verwirf sie oder weise Seiten zu."),
                f"{path}.pages",
            )
        for page in part.pages:
            if not 1 <= page <= job.page_count:
                raise ConfirmError(
                    _("Seite {page} gibt es im PDF nicht.").format(page=page), f"{path}.pages"
                )
            if page in used:
                raise ConfirmError(
                    _("Seite {page} steht in zwei Stimmen.").format(page=page), f"{path}.pages"
                )
            used.add(page)
        for name, clean in (("part", clean_part), ("tuning", clean_tuning)):
            try:
                clean(getattr(part, name))
            except PartError as error:
                raise ConfirmError(str(error), f"{path}.{name}") from None
    return instruments


def resolve_score_set(db: Session, job: ImportJob, data: ConfirmInput) -> ScoreSet:
    """Finds or builds the score set the parts go to (not yet committed).

    :param db: Database session.
    :param job: The job, its group owns the score set.
    :param data: The confirmation.
    :return: An existing score set of the group, or a new one added to the session.
    :raises ConfirmError: For an unknown score set or piece, a missing title or a too long text.
    """
    if data.target_score_set_id:
        score_set = db.scalar(
            select(ScoreSet).where(
                ScoreSet.id == data.target_score_set_id, ScoreSet.group_id == job.group_id
            )
        )
        if score_set is None:
            raise ConfirmError(
                _("Der gewählte Notensatz gehört nicht zu dieser Gruppe."), "target_score_set_id"
            )
        return score_set
    group = db.get(Group, job.group_id)
    piece = piece_for_group(db, group, data.piece_id)
    if data.piece_id and piece is None:
        raise ConfirmError(_("Das gewählte Stück gibt es nicht mehr."), "piece_id")
    if piece is None:
        title = data.title.strip()
        if not title:
            raise ConfirmError(_("Bitte gib einen Titel an."), "title")
        for name in ("title", "composer", "arranger"):
            value = getattr(data, name)
            check_text(name, _(PIECE_TEXTS[name]), value, MAX_TEXT_LENGTH, refuse=ConfirmError)
        piece = Piece(
            account_id=group.account_id,
            title=title,
            composer=(data.composer or "").strip() or None,
            arranger=(data.arranger or "").strip() or None,
        )
    check_text(
        "archive_number",
        _(SCORE_SET_TEXTS["archive_number"]),
        data.archive_number,
        MAX_TEXT_LENGTH,
        refuse=ConfirmError,
    )
    score_set = ScoreSet(
        group_id=job.group_id,
        piece=piece,
        archive_number=(data.archive_number or "").strip() or None,
        status=ScoreSetStatus.INCOMPLETE,
    )
    db.add(score_set)
    return score_set


XOBJECT_USE = re.compile(rb"/([^\s/\[\]()<>{}%]+)\s+Do\b")


def drop_unused_xobjects(page: PageObject) -> None:
    """Keeps only the images and forms the page draws in its resources.

    Scanned collections often share one resource dictionary that lists the scans of every page.
    Copied unchanged, each cut part would carry the scans of the whole collection. Forms without
    resources of their own draw from the page's resources, their names count as drawn too. When
    nothing drawn can be found (no ``Do`` at all, for example in a damaged stream), the resources
    stay as they are: a part too large is better than a part with a missing scan.

    :param page: Page of the uploaded PDF; its resources are replaced by a reduced copy.
    """
    resources = page.get("/Resources")
    contents = page.get_contents()
    if resources is None or contents is None:
        return
    resources = resources.get_object()
    xobjects = resources.get("/XObject")
    if xobjects is None:
        return
    xobjects = xobjects.get_object()
    used = drawn_names(contents.get_data())
    pending = list(used)
    while pending:
        drawn = xobjects.get(NameObject("/" + pending.pop()))
        if drawn is None:
            continue
        drawn = drawn.get_object()
        if drawn.get("/Subtype") != "/Form" or "/Resources" in drawn:
            continue
        for name in drawn_names(drawn.get_data()) - used:
            used.add(name)
            pending.append(name)
    if not used:
        return
    kept = DictionaryObject(
        {NameObject(name): value for name, value in xobjects.items() if name[1:] in used}
    )
    reduced = DictionaryObject(resources)
    reduced[NameObject("/XObject")] = kept
    page[NameObject("/Resources")] = reduced


def drawn_names(content: bytes) -> set[str]:
    """Names a content stream draws with ``Do``, with ``#xx`` escapes decoded."""
    return {unescape_name(name) for name in XOBJECT_USE.findall(content)}


def unescape_name(raw: bytes) -> str:
    """Decodes the ``#xx`` escapes of a PDF name as it appears in a content stream."""
    decoded = re.sub(rb"#([0-9A-Fa-f]{2})", lambda match: bytes([int(match.group(1), 16)]), raw)
    return decoded.decode("latin-1")


def cut_pages(source: BinaryIO, pages: list[int], target: Path) -> tuple[str, int, int]:
    """Writes the given pages of a PDF into a new PDF in page order.

    The reader takes from the open file only what the pages need. One for each part, because a
    reader keeps every object it read, for a large scan that would be the whole file.

    :param source: The uploaded PDF, opened for reading.
    :param pages: 1-based pages to keep.
    :param target: File to write.
    :return: Checksum, size in bytes and number of pages of the new file.
    """
    reader = PdfReader(source)
    writer = PdfWriter()
    for page in sorted(pages):
        # Reduced before copying: the writer keeps every object it copied, used or not.
        original = reader.pages[page - 1]
        drop_unused_xobjects(original)
        writer.add_page(original)
    with target.open("wb") as handle:
        writer.write(handle)
    with target.open("rb") as handle:
        checksum = hashlib.file_digest(handle, "sha256").hexdigest()
    return checksum, target.stat().st_size, len(pages)


def count_review(
    db: Session,
    job: ImportJob,
    account_id: uuid.UUID,
    kept: list[PartInput],
    instruments: dict[uuid.UUID, Instrument],
) -> None:
    """Counts the confirmed parts and those the review left exactly as recognised.

    The share is a running measure of the recognition with real scores. Only numbers are kept.

    :param db: Database session, committed by the caller.
    :param job: The job that is confirmed.
    :param account_id: Account of the group.
    :param kept: The parts the person kept.
    :param instruments: The instruments of the kept parts by id.
    """

    def shape(part: ImportPart | PartInput) -> tuple:
        instrument = instruments.get(part.instrument_id)
        if instrument is not None and instrument.is_score:
            return (part.instrument_id, None, None, tuple(sorted(part.pages)))
        tuning = (clean_tuning(part.tuning) or "").lower()
        return (part.instrument_id, tuning, clean_part(part.part), tuple(sorted(part.pages)))

    recognised = {
        shape(part) for part in db.scalars(select(ImportPart).where(ImportPart.job_id == job.id))
    }
    unchanged = sum(1 for part in kept if shape(part) in recognised)
    bump(db, account_id, job.group_id, "import_parts", len(kept))
    bump(db, account_id, job.group_id, "import_parts_unchanged", unchanged)


def group_account_id(db: Session, job: ImportJob) -> uuid.UUID:
    """Finds the account of the group of a job.

    :param db: Database session.
    :param job: The import job.
    :return: Id of the account.
    :raises ConfirmError: when the group is gone.
    """
    group = db.get(Group, job.group_id)
    if group is None:
        raise ConfirmError(_("Die Gruppe gibt es nicht mehr."))
    return group.account_id


def learn_synonyms(db: Session, parts: list[PartInput], account_id: uuid.UUID) -> int:
    """Adds the confirmed header texts as synonyms of the account, skipping ones that count.

    :param db: Database session, committed by the caller.
    :param account_id: Account of the group, owner of the new synonyms.
    :param parts: The kept parts.
    :return: Number of new synonyms.
    """
    added = 0
    for part in parts:
        text = (part.learn_synonym or "").strip()
        if not text or part.instrument_id is None or len(text) > MAX_SYNONYM_LENGTH:
            continue
        exists = db.scalar(
            select(InstrumentSynonym.id).where(
                func.lower(InstrumentSynonym.synonym) == text.lower(),
                or_(
                    InstrumentSynonym.account_id.is_(None),
                    InstrumentSynonym.account_id == account_id,
                ),
            )
        )
        clash = db.scalar(select(Instrument.id).where(func.lower(Instrument.name) == text.lower()))
        if exists is None and clash is None:
            # Learned spellings count only in the account of the group. A parallel review may have
            # added the same spelling meanwhile; a learned synonym is optional, so that is no error
            try:
                with db.begin_nested():
                    db.add(
                        InstrumentSynonym(
                            instrument_id=part.instrument_id,
                            synonym=text,
                            account_id=account_id,
                            # The tuning the editor gave the part comes with its header (#282)
                            tuning=clean_tuning(part.tuning),
                        )
                    )
            except IntegrityError:
                continue
            added += 1
    return added


def confirm_import(db: Session, settings: Settings, job: ImportJob, data: ConfirmInput) -> ScoreSet:
    """Saves the reviewed import as a score set with its parts and removes the import.

    :param db: Database session, committed at the end.
    :param settings: Settings holding the data directory.
    :param job: A finished job of the group of the editor.
    :param data: What the editor confirmed.
    :return: The score set that got the parts.
    :raises ConfirmError: When the input is invalid or an archive number is taken; nothing is
        saved then.
    :raises ImportGoneError: When the import was confirmed or deleted meanwhile, or somebody deleted
        the score set right after it was saved; the import is done then.
    """
    if job.status != ImportJobStatus.DONE:
        raise coded(ConfirmError(_("Der Import ist noch nicht fertig.")), "running")
    # The lock keeps the nightly cleanup (``purge_old_jobs``) and a manual delete away from the
    # PDF while it is cut; one that got here first leaves no row behind
    if lock_job(db, job) is None:
        raise ImportGoneError(_("Der Import wurde inzwischen bestätigt oder gelöscht."))
    instruments = check_parts(db, job, data.parts)
    if job.source_metadata:
        # The forScore fields may change a piece that other groups play as well (#1085)
        target = select(ScoreSet.piece_id).where(
            ScoreSet.id == data.target_score_set_id, ScoreSet.group_id == job.group_id
        )
        chosen = [data.piece_id] if data.piece_id else []
        lock_groups_of_pieces(db, job.group_id, target if data.target_score_set_id else chosen)
    score_set = resolve_score_set(db, job, data)
    is_new = not data.target_score_set_id
    try:
        # A new score set needs its id for the directory; its archive number may clash right here
        db.flush()
    except IntegrityError as error:
        db.rollback()
        raise coded(
            ConfirmError(_("Die Archivnummer ist in der Gruppe schon vergeben."), "archive_number"),
            "already_exists",
        ) from error

    store = file_store(settings)
    existing = set(
        db.scalars(select(ScoreFile.sha256).where(ScoreFile.score_set_id == score_set.id))
    )
    written: list[str] = []
    added: list[ScoreFile] = []
    kept = [part for part in data.parts if not part.discard]
    # Parts are cut into the staging directory first; whatever was not stored is removed below
    staged: list[Path] = []
    try:
        cut = []
        with job_pdf(settings, job) as path, path.open("rb") as source:
            for part in kept:
                target = staging_path(settings, ".pdf")
                staged.append(target)
                cut.append((part, target, *cut_pages(source, part.pages, target)))
        for part, target, sha256, size, page_count in cut:
            if sha256 in existing:
                target.unlink()  # the very same part is in the score set already
                continue
            instrument = instruments[part.instrument_id]
            stored_name = f"{uuid.uuid4()}.pdf"
            key = score_file_key(job.group_id, score_set.id, stored_name)
            written.append(key)
            store.save(key, target)
            existing.add(sha256)
            new_file = ScoreFile(
                score_set_id=score_set.id,
                role=role_for_instrument(instrument),
                instrument_id=instrument.id,
                tuning=None if instrument.is_score else clean_tuning(part.tuning),
                part=None if instrument.is_score else clean_part(part.part),
                stored_name=stored_name,
                sha256=sha256,
                size_bytes=size,
                page_count=page_count,
                uploaded_by_id=job.created_by_id,
            )
            db.add(new_file)
            added.append(new_file)
        account_id = group_account_id(db, job)
        learn_synonyms(db, kept, account_id)
        count_review(db, job, account_id, kept, instruments)
        # forScore jobs (#390) bring the fields of the piece and a place in a draft setlist
        apply_piece_metadata(score_set.piece, job.source_metadata, account_id)
        place_in_setlist(db, job, score_set)
        # In the same transaction: whoever waits for the lock then finds the import gone instead of
        # confirming it a second time
        uploads = import_key(job.group_id, job.id)
        db.delete(job)
        db.commit()
    except IntegrityError as error:
        db.rollback()
        _remove(store, written)
        raise coded(
            ConfirmError(_("Die Archivnummer ist in der Gruppe schon vergeben."), "archive_number"),
            "already_exists",
        ) from error
    except Exception:
        db.rollback()
        _remove(store, written)
        raise
    finally:
        for target in staged:
            target.unlink(missing_ok=True)
    try:
        store.delete_prefix(uploads)
    except Exception:  # noqa: BLE001  (the score set is saved, a stray file is no reason to fail)
        logger.exception("The file of the confirmed import %s could not be deleted", uploads)
    try:
        _finish_lineup(db, score_set, [f.id for f in added], is_new=is_new)
    except ObjectDeletedError as error:
        db.rollback()
        raise ImportGoneError(
            _("Der Import ist gespeichert, aber der Notensatz wurde inzwischen gelöscht.")
        ) from error
    return score_set


def _finish_lineup(
    db: Session, score_set: ScoreSet, new_file_ids: list[uuid.UUID], *, is_new: bool
) -> None:
    """Completes the lineup after the import was saved, or leaves it as it is.

    Score set and files are saved and the import is gone: a lineup that does not fit, or that
    another import changed meanwhile, must not end in an error page.

    :param db: Database session without an open change.
    :param score_set: The score set that got the parts.
    :param new_file_ids: Ids of the files this confirmation added.
    :param is_new: Whether the confirmation created the score set.
    :raises ObjectDeletedError: When somebody deleted the score set meanwhile.
    """
    # Read before a rollback, it takes the loaded values along
    score_set_id = score_set.id
    try:
        complete_lineup(db, score_set, new_file_ids, is_new=is_new)
    except ObjectDeletedError:
        raise
    except (LineupError, SQLAlchemyError) as error:
        db.rollback()
        logger.warning(
            "Lineup of score set %s not completed after import: %s",
            score_set_id,
            type(error).__name__,
        )
        refresh_status(db, score_set)


def complete_lineup(
    db: Session, score_set: ScoreSet, new_file_ids: list[uuid.UUID], *, is_new: bool
) -> None:
    """Brings the lineup in line with the confirmed parts and updates the status (#903).

    One that has a lineup keeps it and gets what the new parts add and nothing else
    (``merge_lineup_from_files``), also a new one somebody gave a lineup right away. A new score set
    gets its lineup from the files, an existing one without stays without, its status is set by
    hand. The group is locked before the lineup is read, so a change at the same time stays (#1304).
    Goes through the session, so history and sync stay correct.

    :param db: Database session without an open change; everything loaded is read anew here, and a
        change is committed.
    :param score_set: The score set that got the parts.
    :param new_file_ids: Ids of the files this confirmation added.
    :param is_new: Whether the confirmation created the score set.
    :raises LineupError: When a merged line does not fit the limits of a lineup.
    :raises ObjectDeletedError: When somebody deleted the score set meanwhile.
    """
    lock_lineup(db, score_set)
    if score_set.lineup:
        new_files = [f for f in score_set.files if f.id in set(new_file_ids)]
        set_lineup(db, score_set, merge_lineup_from_files(score_set, new_files))
    elif is_new:
        set_lineup(db, score_set, lineup_from_files(score_set))
    else:
        refresh_status(db, score_set)


def _remove(store: FileStore, keys: list[str]) -> None:
    """Deletes files written by a confirmation that did not go through.

    :param store: The file store.
    :param keys: Keys to remove, missing ones are ignored.
    """
    for key in keys:
        store.delete(key)
