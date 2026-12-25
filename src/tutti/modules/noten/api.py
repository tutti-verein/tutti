# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON API of the module "Noten" below ``/api/v1/g/{slug}``.

Reading: score sets with search, details with parts and comments, PDF downloads, setlists with
their rows (the frozen snapshot once played). Writing needs the editor role and follows the same
rules as the pages: archive numbers are unique per group, played setlists are read-only, a piece
of another group never becomes an entry. Search, file selection and rows come from the same
services as the pages, so web and app behave alike. The router carries the module switch, see
``tutti.modules.require_api_module``.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import (
    APIRouter,
    Body,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import Response
from pydantic import Field, field_validator
from sqlalchemy import func, nulls_last, select
from sqlalchemy.orm import Session, object_session, selectinload

from tutti.access import ApiGroupAccess, ApiMemberAccess, GroupContext
from tutti.api.answers import CSV, PDF, file_answer
from tutti.api.errors import ApiError, refusal, refused_field
from tutti.api.models import RequestModel, ResponseModel, Shown
from tutti.api.paging import PageOut, Paging
from tutti.api.versions import SEEN_VERSION, SeenText, lock_and_compare
from tutti.date_limits import HistoricDay
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.forscore.metadata import MAX_TEXT_LENGTH
from tutti.history.anonymous import api_recipient
from tutti.history.api import add_event_routes
from tutti.i18n import _
from tutti.input_limits import (
    MAX_ENTRIES,
    MAX_INTEGER,
    MAX_NAME_LENGTH,
    MAX_QUERY_LENGTH,
    InputLimitError,
)
from tutti.links.service import link_for, may_create_links
from tutti.loans.service import is_overdue, open_loan, open_loans_for
from tutti.models import (
    Instrument,
    Loan,
    ObjectLink,
    Piece,
    ScoreFile,
    ScoreFileRole,
    ScoreSet,
    ScoreSetComment,
    ScoreSetStatus,
    Setlist,
    SetlistEntry,
    SetlistEntryKind,
    SetlistKind,
    SetlistSortMode,
    SetlistStatus,
    SetlistTemplate,
    SetlistType,
)
from tutti.models.base import utc_now
from tutti.modules.noten.access import WRITE, ApiWriteAccess
from tutti.modules.noten.catalog import saving as score_saving
from tutti.modules.noten.catalog.columns import COLUMN_KEYS, store_score_columns
from tutti.modules.noten.catalog.comments import (
    EmptyCommentError,
    may_delete_comment,
    write_comment,
)
from tutti.modules.noten.catalog.saving import (
    ArchiveNumberTakenError,
    PurchaseEntry,
    ScoreSetValues,
    TitleMissingError,
    score_set_version,
)
from tutti.modules.noten.catalog.service import (
    MAX_DURATION_SECONDS,
    SCORE_SET_KIND,
    DurationTooLongError,
    ScoreFilters,
    ScoreSetInUseError,
    piece_for_group,
    remove_score_set,
    search_score_sets,
    suggest_pieces,
)
from tutti.modules.noten.delivery import FILE_MISSING, part_response
from tutti.modules.noten.loans import LEND
from tutti.modules.noten.refusals import at_recordings
from tutti.modules.noten.scores.files import UnknownInstrumentError, change_file, remove_file
from tutti.modules.noten.scores.lineup import (
    MAX_LINES,
    LineupError,
    LineupInput,
    lineup_from_files,
    lineup_gaps,
    lock_lineup,
    parts_from_count,
    refresh_status,
    set_lineup,
)
from tutti.modules.noten.scores.service import (
    DuplicateFileError,
    ScoreSetGoneError,
    add_score_file,
    download_filename,
    is_own_file,
)
from tutti.modules.noten.setlists import saving as setlist_saving
from tutti.modules.noten.setlists.export import CSV_MEDIA_TYPE, csv_filename, gema_csv_for
from tutti.modules.noten.setlists.history import SETLIST_KIND
from tutti.modules.noten.setlists.ordering import groups_of_pieces
from tutti.modules.noten.setlists.recordings import (
    MAX_LABEL_LENGTH,
    MAX_RECORDINGS,
    URL_MISSING,
    RecordingError,
    set_recordings,
)
from tutti.modules.noten.setlists.routes import lock_for_change, toc_response
from tutti.modules.noten.setlists.saving import (
    SetlistPlayedError,
    change_setlist,
    check_planned,
    event_type,
    remove_setlist,
    template_to_use,
)
from tutti.modules.noten.setlists.service import (
    MAX_ENTRIES as MAX_SETLIST_ENTRIES,
)
from tutti.modules.noten.setlists.service import (
    EntryDraft,
    InvalidEntryError,
    KindChangeError,
    NotPlayableError,
    SectionDuration,
    SetlistChangedError,
    SetlistDayError,
    SetlistDetails,
    SetlistGoneError,
    SetlistName,
    SetlistRow,
    count_missing_durations,
    grant_share,
    mark_played,
    reopen,
    revoke_share,
    section_durations,
    setlist_rows,
    setlist_version,
    share_link,
    total_duration,
)
from tutti.modules.noten.setlists.templates import (
    TemplateError,
    copy_setlist,
    delete_template,
    list_templates,
    rename_template,
    save_as_template,
    template_for_group,
)
from tutti.modules.noten.setlists.types import (
    MAX_NAME_LENGTH as MAX_TYPE_NAME_LENGTH,
)
from tutti.modules.noten.setlists.types import (
    SetlistTypeError,
    clean_name,
    create_type,
    delete_type,
    place_type,
    rename_type,
    setlist_count,
    setlist_types,
    type_for_group,
)
from tutti.musical_keys import (
    MAX_KEY_LENGTH,
    MAX_TEMPO,
    MIN_TEMPO,
    MusicalKey,
    clean_time_signature,
)
from tutti.parts import (
    MAX_PART_LENGTH,
    MAX_TUNING_LENGTH,
    clean_part,
    clean_tuning,
)
from tutti.purchase import PurchaseError, at_purchase
from tutti.quotas.guard import api_error
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce
from tutti.stats.daily import count_download
from tutti.storage import RejectedUploadError, score_file_key
from tutti.web_links import MAX_URL_LENGTH, clean_url

# Texts of a request that the services check (#1233)
PieceText = Annotated[str, Shown(max_length=MAX_TEXT_LENGTH)]
Tags = Annotated[list[PieceText], Shown(max_items=MAX_ENTRIES)]
Duration = Annotated[int, Shown(maximum=MAX_DURATION_SECONDS)]
# Spaces around the numbers are fine, an empty text means none
TimeSignature = Annotated[str, Shown(pattern=r"^\s*(\d{1,2}\s*/\s*\d{1,2}\s*)?$")]
KeyCode = Annotated[str, Shown(max_length=MAX_KEY_LENGTH)]
ScoreColumns = Annotated[
    list[Annotated[str, Shown(one_of=lambda: COLUMN_KEYS)]], Shown(max_items=MAX_ENTRIES)
]
WebAddress = Annotated[str, Shown(max_length=MAX_URL_LENGTH)]
Location = Annotated[str, Shown(max_length=MAX_NAME_LENGTH)]
TypeName = Annotated[str, Shown(max_length=MAX_TYPE_NAME_LENGTH)]

# What ``PUT`` leaves alone when the request does not name it
ADDED_LATER = frozenset(
    {"tempo_bpm", "time_signature", "musical_key", "publisher_url", "recording_url"}
)
SCORE_SET_VERSION = (
    "Changes when the fields, the piece, the purchase data or the lineup are saved, not with a "
    "file, a comment or a loan. Send it with the next `PUT` of the score set or its lineup; opaque"
)

router = APIRouter(prefix="/api/v1/g/{slug}", tags=["noten"])


# --- Response and request models -------------------------------------------------------------


class PieceOut(ResponseModel):
    """A work with its catalog data; pieces are shared by all groups."""

    id: uuid.UUID
    title: str
    composer: str | None
    arranger: str | None
    publisher: str | None
    genre: str | None
    gema_work_number: str | None
    duration_seconds: int | None
    difficulty: str | None
    tags: list[str]
    tempo_bpm: int | None = Field(description="Tempo in beats per minute")
    time_signature: str | None = Field(description='Time signature such as "2/4"')
    musical_key: str | None = Field(
        description='Sounding key as code: letter, "b" or "#", "m" for minor ("Eb", "F#m")'
    )
    musical_key_name: str | None = Field(description='The key in German, e.g. "Es-Dur"')

    @classmethod
    def of(cls, piece: Piece) -> "PieceOut":
        """Builds the model from a piece.

        :param piece: Piece to describe.
        :return: The model.
        """
        return cls(
            id=piece.id,
            title=piece.title,
            composer=piece.composer,
            arranger=piece.arranger,
            publisher=piece.publisher,
            genre=piece.genre,
            gema_work_number=piece.gema_work_number,
            duration_seconds=piece.duration_seconds,
            difficulty=piece.difficulty,
            tags=list(piece.tags or []),
            tempo_bpm=piece.tempo_bpm,
            time_signature=piece.time_signature,
            musical_key=piece.musical_key,
            musical_key_name=piece.musical_key_name,
        )


class ScoreSetLoanOut(ResponseModel):
    """The open loan of a score set, as far as the role may see it."""

    loan_id: uuid.UUID | None = Field(description="Only for roles with noten.ausleihen")
    recipient_name: str | None = Field(description="Only for roles with noten.ausleihen")
    issued_on: date
    due_on: date | None
    overdue: bool


class PurchaseOut(ResponseModel):
    """Purchase data of a score set, only for roles with noten.schreiben."""

    purchase_date: date | None
    purchase_shop: str | None
    invoice_number: str | None
    purchase_cost: Decimal | None = Field(description="Euros with two decimals")
    receipt_filename: str | None = Field(description="Name of the receipt, empty without one")
    receipt_content_type: str | None
    receipt_size_bytes: int | None


class PurchaseInput(RequestModel):
    """Purchase data of a score set; replaces all four fields, the receipt stays."""

    purchase_date: HistoricDay | None = None
    purchase_shop: str | None = Field(
        None,
        max_length=200,
        description="Shop from the shop list of the group (`/shops`); another value is 422 "
        "unless the score set had it before (#490)",
    )
    invoice_number: str | None = Field(None, max_length=200)
    purchase_cost: Decimal | None = Field(None, ge=0, le=Decimal("99999999.99"), decimal_places=2)


class ScoreSetSummary(ResponseModel):
    """A score set in a list."""

    id: uuid.UUID
    piece: PieceOut
    archive_number: str | None
    storage_location: str | None
    publisher_url: str | None = Field(
        None, description="Web address of the publisher's page of the edition (#530)"
    )
    recording_url: str | None = Field(
        None, description="Web address of a recording to listen to, e.g. on YouTube (#530)"
    )
    status: ScoreSetStatus
    loan: ScoreSetLoanOut | None = Field(
        None, description="Open loan; empty when the score set is in the archive"
    )


class ScoreSetPage(PageOut[ScoreSetSummary]):
    """One page of the score list."""


class ScoreFileOut(ResponseModel):
    """A PDF of a score set."""

    id: uuid.UUID
    role: ScoreFileRole = Field(description="`score`, `part` or `other`")
    instrument_id: uuid.UUID | None
    tuning: str | None = Field(description="Tuning of the part, e.g. `B` (#282)")
    part: str | None = Field(description="Part designation, e.g. `2`, `Solo` or `1+2` (#282)")
    label: str = Field(description="Instrument with tuning and part, e.g. `Klarinette in B 2`")
    filename: str = Field(description="Name the download gets")
    page_count: int
    size_bytes: int
    sha256: str = Field(description="SHA-256 of the content, hex; equal checksum, equal file")
    own: bool = Field(description="Whether it is a part of an instrument the member plays")


class ScoreFilePatch(RequestModel):
    """What a stored file is said to contain; fields left out stay as they are (#284)."""

    instrument_id: uuid.UUID | None = Field(
        default=None, description="New instrument, `null` for other material"
    )
    tuning: str | None = Field(default=None, max_length=MAX_TUNING_LENGTH)
    part: str | None = Field(default=None, max_length=MAX_PART_LENGTH)


class CommentOut(ResponseModel):
    """A note on a score set."""

    id: uuid.UUID
    author_id: uuid.UUID | None
    author_name: str | None
    body: str
    created_at: datetime


class LineupLineOut(ResponseModel):
    """One line of the lineup and what is still missing for it."""

    instrument_id: uuid.UUID
    instrument: str = Field(description="Name of the instrument")
    tuning: str | None = Field(description="Tuning of the line, e.g. `B` (#282)")
    parts: list[str] = Field(description="Part designations, empty for one part (#282)")
    part_count: int = Field(description="Number of parts, at least 1")
    missing_parts: list[str] = Field(
        description='Parts that are not there yet (`["1"]` for a missing one-part line)'
    )


class LineupLineInput(RequestModel):
    """One wanted line of a lineup: an instrument once per tuning (#282).

    ``parts`` names the parts; without it ``part_count`` numbers them 1 to the count.
    """

    instrument_id: uuid.UUID
    tuning: str | None = Field(default=None, max_length=MAX_TUNING_LENGTH)
    parts: list[Annotated[str, Field(max_length=MAX_PART_LENGTH)]] | None = Field(
        default=None, max_length=99
    )
    part_count: int = Field(default=1, ge=1, le=99)

    def wanted(self) -> LineupInput:
        """Turns the line into the input of ``set_lineup``.

        :return: The line with its parts; ``parts`` wins over ``part_count``.
        """
        parts = self.parts if self.parts is not None else parts_from_count(self.part_count)
        return LineupInput(self.instrument_id, self.tuning, parts)


class LineupInputBody(RequestModel):
    """The complete lineup of a score set; an empty list removes it."""

    lines: Annotated[list[LineupLineInput], Shown(max_items=MAX_LINES)]
    version: SeenText = Field(description=SEEN_VERSION)


class ScoreSetDetail(ScoreSetSummary):
    """A score set with its parts, lineup and comments.

    With a non-empty ``lineup`` the ``status`` is calculated from the files.
    """

    files: list[ScoreFileOut]
    lineup: list[LineupLineOut]
    comments: list[CommentOut]
    purchase: PurchaseOut | None = Field(
        None, description="Purchase data, only filled for roles with noten.schreiben"
    )
    short_code: str | None = Field(
        None,
        description="Code of the short link (QR code); the address follows short_link_url of "
        "GET /api/v1/server. GET of the score set creates it, other answers show it once it exists",
    )
    version: str = Field(description=SCORE_SET_VERSION)


class ScoreSetInput(RequestModel):
    """Fields of a score set together with its piece.

    With ``piece_id`` on creation an existing piece is used and the piece fields are ignored.
    """

    piece_id: uuid.UUID | None = None
    title: PieceText = ""
    composer: PieceText | None = None
    arranger: PieceText | None = None
    publisher: PieceText | None = None
    genre: PieceText | None = None
    gema_work_number: PieceText | None = None
    duration_seconds: Duration | None = Field(
        default=None,
        ge=0,
        description=f"At most {MAX_DURATION_SECONDS} (999:59 minutes); only a longer one the piece "
        "has already may go back unchanged",
    )
    difficulty: PieceText | None = None
    tags: Tags = Field(default=[], description="Stored once each and in alphabetical order")
    tempo_bpm: int | None = Field(
        default=None,
        ge=MIN_TEMPO,
        le=MAX_TEMPO,
        description="Beats per minute; left out, the stored value stays unchanged",
    )
    time_signature: TimeSignature | None = Field(
        default=None,
        description='Such as "6/8"; left out, the stored value stays unchanged',
    )
    musical_key: KeyCode | None = Field(
        default=None,
        description='Code such as "Eb" or "F#m" ("B" is B major); left out, the stored value '
        "stays unchanged",
    )
    archive_number: PieceText | None = None
    storage_location: PieceText | None = None
    publisher_url: WebAddress | None = Field(
        default=None,
        description="http or https address of the publisher's page; empty text clears it, "
        "left out, the stored value stays unchanged (#530)",
    )
    recording_url: WebAddress | None = Field(
        default=None,
        description="http or https address of a recording; empty text clears it, left out, the "
        "stored value stays unchanged (#530)",
    )
    status: ScoreSetStatus = ScoreSetStatus.COMPLETE
    purchase: PurchaseInput | None = Field(
        None, description="Purchase data; left out, the stored ones stay unchanged"
    )

    @field_validator("time_signature")
    @classmethod
    def check_time_signature(cls, value: str | None) -> str | None:
        """Checks and normalizes the time signature.

        :param value: As sent.
        :return: Without spaces, ``None`` when empty.
        :raises ValueError: When it is no fraction such as "6/8" (422).
        """
        return clean_time_signature(value)

    @field_validator("publisher_url", "recording_url")
    @classmethod
    def check_url(cls, value: str | None) -> str | None:
        """Checks a link of the score set.

        :param value: As sent.
        :return: The trimmed address, ``None`` when empty.
        :raises ValueError: When it is no http or https address with a host (422).
        """
        return clean_url(value)

    @field_validator("musical_key")
    @classmethod
    def check_musical_key(cls, value: str | None) -> str | None:
        """Checks the key code.

        :param value: As sent.
        :return: The code, ``None`` when empty.
        :raises ValueError: When it is no key code (422).
        """
        text = (value or "").strip()
        return MusicalKey.from_code(text).code if text else None

    def entered(self) -> ScoreSetValues:
        """Hands the fields to the service.

        :return: The values. Fields added later (#388, #530) stay as they are when left out:
            clients that do not know them yet must not clear them.
        """
        given = self.purchase
        return ScoreSetValues(
            title=self.title,
            composer=self.composer,
            arranger=self.arranger,
            publisher=self.publisher,
            genre=self.genre,
            gema_work_number=self.gema_work_number,
            duration=self.duration_seconds,
            difficulty=self.difficulty,
            tags=self.tags,
            tempo=self.tempo_bpm,
            time_signature=self.time_signature,
            musical_key=self.musical_key,
            archive_number=self.archive_number,
            storage_location=self.storage_location,
            publisher_url=self.publisher_url,
            recording_url=self.recording_url,
            status=self.status,
            purchase=None
            if given is None
            else PurchaseEntry(
                given.purchase_date,
                given.purchase_shop,
                given.invoice_number,
                given.purchase_cost,
            ),
            kept=ADDED_LATER - self.model_fields_set,
        )


class ScoreSetUpdate(ScoreSetInput):
    """All fields of a score set and its piece as they shall be."""

    version: SeenText = Field(description=SEEN_VERSION)


class CommentInput(RequestModel):
    """Text of a new comment."""

    body: str = Field(max_length=2000)


class RecordingOut(ResponseModel):
    """One own recording of a setlist, e.g. the concert video (#778)."""

    label: str | None = Field(None, description='Optional name such as "Teil 1" or "Playlist"')
    url: str = Field(description="http or https address of the recording")


class RecordingInput(RequestModel):
    """One recording to save on a setlist (#778)."""

    label: str | None = Field(
        None,
        max_length=MAX_LABEL_LENGTH,
        description='Optional name such as "Teil 1" or "Playlist"; empty text means none',
    )
    url: WebAddress = Field(description="http or https address of the recording")

    @field_validator("url")
    @classmethod
    def check_url(cls, value: str) -> str:
        """Checks the address.

        :param value: As sent.
        :return: The trimmed address.
        :raises ValueError: When it is empty or no http or https address with a host (422).
        """
        checked = clean_url(value)
        if checked is None:
            raise ValueError(_(URL_MISSING))
        return checked


class SetlistSummary(ResponseModel):
    """A setlist or repertoire folder in a list."""

    id: uuid.UUID
    name: str
    event_date: date | None
    location: str | None
    kind: SetlistKind = Field(
        description="`event` for the programme of an event, `repertoire` for a folder of the "
        "current repertoire without date, location or type that is never played and lists each "
        "score set once"
    )
    type_id: uuid.UUID | None = Field(
        description="Type of the event, one of the types of the group (#853); empty for a folder"
    )
    type_name: str | None = Field(
        description="Name of the type as the group wrote it, e.g. Konzert; empty for a folder"
    )
    status: SetlistStatus
    played_at: datetime | None
    sort_mode: SetlistSortMode = Field(
        description="`alphabetical` keeps the pieces sorted by title between two headings; "
        "only folders can have it"
    )
    recordings: list[RecordingOut] = Field(
        default_factory=list,
        description="Own recordings of the event, e.g. the concert video (#778); in the order "
        "they were saved, at most 10. Editable after the setlist was played, not part of the "
        "snapshot",
    )


class SetlistPage(PageOut[SetlistSummary]):
    """One page of the setlists and folders."""


class RowOut(ResponseModel):
    """One line of a setlist: a piece or a heading."""

    kind: SetlistEntryKind
    text: str | None
    number: int | None
    title: str | None
    composer: str | None
    arranger: str | None
    publisher: str | None
    gema_work_number: str | None
    duration_seconds: int | None
    archive_number: str | None
    tempo_bpm: int | None = Field(None, description="Tempo of the piece in beats per minute")
    time_signature: str | None = Field(None, description="Time signature of the piece, e.g. 6/8")
    musical_key: str | None = Field(
        None, description="Sounding key of the piece as a code such as Eb or F#m"
    )
    score_set_id: uuid.UUID | None = Field(
        description="Score set of a piece; empty in the snapshot of a played setlist"
    )


class SectionOut(ResponseModel):
    """Duration of one section of a setlist: a heading and the pieces up to the next heading."""

    row_index: int | None = Field(
        description="Position of the heading in rows, counted from 0; empty for the pieces "
        "before the first heading"
    )
    text: str | None = Field(description="Text of the heading; empty for the leading section")
    piece_count: int
    duration_seconds: int = Field(description="Sum of the known durations, pieces without count 0")
    missing_durations: int = Field(
        description="Pieces of the section without a duration, the sum is then incomplete"
    )


def section_of(section: SectionDuration) -> SectionOut:
    """Describes the duration of a section.

    :param section: Section as summed up for the setlist.
    :return: The model.
    """
    return SectionOut(
        row_index=section.row_index,
        text=section.text,
        piece_count=section.piece_count,
        duration_seconds=section.duration_seconds,
        missing_durations=section.missing_durations,
    )


class SetlistDetail(SetlistSummary):
    """A setlist with its rows; a played setlist shows the frozen snapshot."""

    rows: list[RowOut]
    total_duration_seconds: int
    missing_durations: int = Field(description="Pieces without a duration, total is incomplete")
    sections: list[SectionOut] = Field(
        description="Duration per section (#995); empty when the setlist has no heading"
    )
    version: str = Field(
        description="Changes when the setlist is saved: details, state, entries or recordings "
        "(#1083), not when a piece is renamed. Send it with the next `PUT`; opaque"
    )


class EntryInput(RequestModel):
    """One line of a setlist to save."""

    kind: SetlistEntryKind
    score_set_id: uuid.UUID | None = None
    text: PieceText | None = None


class SetlistFields(RequestModel):
    """Details of a setlist and, if given, all its entries in display order.

    ``entries`` left out keeps the entries as they are; an empty list removes them all.
    """

    name: SetlistName
    kind: SetlistKind = Field(
        description="`event`, or `repertoire` for a folder; fixed once the setlist exists"
    )
    type_id: uuid.UUID | None = Field(
        None,
        description="Type of an event, one of the types of the group (#853); left out uses the "
        "first type for a new setlist and keeps the current one on a change; ignored for a folder",
    )
    event_date: date | None = Field(None, description="Date of the event; ignored for a folder")
    location: Location | None = Field(None, description="Place of the event; ignored for a folder")
    sort_mode: SetlistSortMode | None = Field(
        None,
        description="Order of the pieces of a folder; left out keeps it (`manual` for a new "
        "one), other setlists are always `manual`",
    )
    entries: Annotated[list[EntryInput], Shown(max_items=MAX_SETLIST_ENTRIES)] | None = None
    recordings: list[RecordingInput] | None = Field(
        None,
        max_length=MAX_RECORDINGS,
        description="All own recordings of the event, replacing the stored ones (#778); an empty "
        "list removes them, left out keeps them. The only part of a played setlist that can be "
        "saved: its other fields must then equal the stored ones and `entries` stay left out",
    )

    def details(self, current: SetlistSortMode, setlist_type: SetlistType | None) -> SetlistDetails:
        """Turns the request into the details the service writes.

        :param current: Sort mode to keep when the request leaves it out.
        :param setlist_type: Type of the event as ``event_type`` resolved it.
        :return: The details.
        """
        return SetlistDetails(
            name=self.name,
            kind=self.kind,
            event_date=self.event_date,
            location=blank_to_none(self.location),
            sort_mode=self.sort_mode or current,
            type=setlist_type,
        )

    def drafts(self) -> list[EntryDraft] | None:
        """Turns the entries into the lines the service writes.

        :return: The lines in display order, ``None`` when the request leaves them out.
        """
        if self.entries is None:
            return None
        return [
            EntryDraft(entry.kind, text=(entry.text or "").strip())
            if entry.kind == SetlistEntryKind.HEADING
            else EntryDraft(entry.kind, score_set_id=entry.score_set_id)
            for entry in self.entries
        ]

    def recorded(self) -> list[tuple[str | None, str | None]] | None:
        """Turns the recordings into the pairs the service checks.

        :return: Label and address of each, ``None`` when the request leaves them out.
        """
        if self.recordings is None:
            return None
        return [(line.label, line.url) for line in self.recordings]


class SetlistInput(SetlistFields):
    """A new setlist."""

    template_id: uuid.UUID | None = Field(
        None,
        description="Template whose entries the new setlist starts with (#854), a setlist "
        "template for a setlist, a folder template for a folder; not together with `entries`",
    )


class SetlistUpdate(SetlistFields):
    """A setlist as it shall be; entries and recordings left out stay."""

    version: SeenText = Field(description=SEEN_VERSION)


class SetlistCreated(SetlistDetail):
    """A newly created setlist; tells which pieces of a template could not be taken (#854)."""

    dropped_pieces: list[str] = Field(
        description="Titles of the pieces of the template that were left out because their score "
        "set was deleted since; empty without a template"
    )


class TemplateEntryOut(ResponseModel):
    """One line of a template (#854)."""

    kind: SetlistEntryKind
    score_set_id: uuid.UUID | None = Field(
        description="Score set of a piece; empty for a heading and for a piece whose score set "
        "was deleted since (it is left out when the template is used)"
    )
    title: str | None = Field(description="Title of the piece when the template was saved")
    text: str | None = Field(description="Text of a heading")


class SetlistTemplateOut(ResponseModel):
    """A saved list of pieces and headings to start a setlist or folder from (#854)."""

    id: uuid.UUID
    name: str
    kind: SetlistKind = Field(
        description="`event` for a setlist template, `repertoire` for a folder template"
    )
    entries: list[TemplateEntryOut]


class TemplateNameInput(RequestModel):
    """Name of a template to save or rename (#854)."""

    name: TypeName = Field(min_length=1, description="At most 100 characters, unique per kind")


class SetlistCopyInput(RequestModel):
    """What a copy of a setlist gets of its own (#854)."""

    name: str | None = Field(
        None,
        max_length=MAX_TYPE_NAME_LENGTH,
        description="Name, at most 100 characters; left out or empty gives `Kopie von <name>`",
    )
    event_date: date | None = Field(None, description="Date of the copy; ignored for a folder")
    location: Location | None = Field(None, description="Place of the copy; ignored for a folder")


class SetlistTypeOut(ResponseModel):
    """A setlist type of the group, e.g. Konzert (#853)."""

    id: uuid.UUID
    name: str
    position: int = Field(description="Place in the list of the group, counted from 0")
    setlist_count: int = Field(description="Number of setlists with this type")


class SetlistTypeInput(RequestModel):
    """A setlist type to create or change (#853)."""

    name: TypeName | None = Field(
        None,
        description="Name, at most 100 characters, unique in the group ignoring case; required "
        "on create, left out keeps the name on a change",
    )
    position: Annotated[int, Shown(maximum=MAX_INTEGER)] | None = Field(
        None,
        ge=0,
        description="New place in the list, counted from 0 (too large means last); left out "
        "keeps it, on create the type goes last",
    )


# --- Loading objects of the group ------------------------------------------------------------


def get_score_set(score_set_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession) -> ScoreSet:
    """Loads the score set of the path, restricted to the group of the token's user.

    :param score_set_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: Score set with piece, files and comments.
    :raises HTTPException: 404 when it does not exist in this group.
    """
    score_set = db.scalar(
        select(ScoreSet)
        .where(ScoreSet.id == score_set_id, ScoreSet.group_id == ctx.group.id)
        .options(selectinload(ScoreSet.piece))
    )
    if score_set is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return score_set


GroupScoreSet = Annotated[ScoreSet, Depends(get_score_set)]


def get_score_file(file_id: uuid.UUID, score_set: GroupScoreSet, db: DbSession) -> ScoreFile:
    """Loads the file of the path, restricted to the score set of the path.

    :param file_id: Id from the path.
    :param score_set: Score set from the path, already checked against the group.
    :param db: Database session of the request.
    :return: The file.
    :raises HTTPException: 404 when it does not belong to the score set.
    """
    score_file = db.get(ScoreFile, file_id)
    if score_file is None or score_file.score_set_id != score_set.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return score_file


GroupScoreFile = Annotated[ScoreFile, Depends(get_score_file)]


def get_comment(comment_id: uuid.UUID, score_set: GroupScoreSet, db: DbSession) -> ScoreSetComment:
    """Loads the comment of the path, restricted to the score set of the path.

    :param comment_id: Id from the path.
    :param score_set: Score set from the path, already checked against the group.
    :param db: Database session of the request.
    :return: The comment.
    :raises HTTPException: 404 when it does not belong to the score set.
    """
    comment = db.get(ScoreSetComment, comment_id)
    if comment is None or comment.score_set_id != score_set.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return comment


GroupComment = Annotated[ScoreSetComment, Depends(get_comment)]


def get_setlist(setlist_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession) -> Setlist:
    """Loads the setlist of the path with its entries, restricted to the group.

    :param setlist_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: Setlist with entries, score sets and pieces loaded.
    :raises HTTPException: 404 when it belongs to another group.
    """
    setlist = db.scalar(
        select(Setlist)
        .where(Setlist.id == setlist_id, Setlist.group_id == ctx.group.id)
        .options(
            selectinload(Setlist.entries)
            .selectinload(SetlistEntry.score_set)
            .selectinload(ScoreSet.piece)
        )
    )
    if setlist is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return setlist


GroupSetlist = Annotated[Setlist, Depends(get_setlist)]


def get_planned_setlist(setlist: GroupSetlist) -> Setlist:
    """Lets only planned setlists through, played ones are read-only.

    :param setlist: Setlist from the path, already checked against the group.
    :return: The setlist.
    :raises HTTPException: 409 when the setlist was played.
    """
    try:
        check_planned(setlist)
    except SetlistPlayedError as error:
        raise refusal(status.HTTP_409_CONFLICT, error) from error
    return setlist


PlannedSetlist = Annotated[Setlist, Depends(get_planned_setlist)]


# --- Conversions -----------------------------------------------------------------------------


def loan_of(loan: Loan | None, ctx: GroupContext) -> ScoreSetLoanOut | None:
    """Describes the open loan of a score set for the role of the request.

    :param loan: The open loan, ``None`` when there is none.
    :param ctx: Group context; recipient and id only with ``noten.ausleihen``.
    :return: The model, ``None`` without loan.
    """
    if loan is None:
        return None
    may_see = ctx.can(LEND)
    return ScoreSetLoanOut(
        loan_id=loan.id if may_see else None,
        recipient_name=api_recipient(loan.recipient_name) if may_see else None,
        issued_on=loan.issued_on,
        due_on=loan.due_on,
        overdue=is_overdue(loan),
    )


def purchase_of(score_set: ScoreSet, ctx: GroupContext) -> PurchaseOut | None:
    """Describes the purchase data of a score set for roles with ``noten.schreiben``.

    :param score_set: The score set.
    :param ctx: Group context of the request.
    :return: The model, ``None`` for other roles.
    """
    if not ctx.can(WRITE):
        return None
    return PurchaseOut(
        purchase_date=score_set.purchase_date,
        purchase_shop=score_set.purchase_shop,
        invoice_number=score_set.invoice_number,
        purchase_cost=score_set.purchase_cost,
        receipt_filename=score_set.receipt_filename,
        receipt_content_type=score_set.receipt_content_type,
        receipt_size_bytes=score_set.receipt_size_bytes,
    )


def summary_of(
    score_set: ScoreSet, ctx: GroupContext | None = None, loan: Loan | None = None
) -> ScoreSetSummary:
    """Describes a score set for a list.

    :param score_set: Score set with its piece loaded.
    :param ctx: Group context, decides what of the loan is shown; ``None`` shows no loan.
    :param loan: Open loan of the score set.
    :return: The model.
    """
    return ScoreSetSummary(
        id=score_set.id,
        piece=PieceOut.of(score_set.piece),
        archive_number=score_set.archive_number,
        storage_location=score_set.storage_location,
        publisher_url=score_set.publisher_url,
        recording_url=score_set.recording_url,
        status=score_set.status,
        loan=loan_of(loan, ctx) if ctx is not None else None,
    )


def detail_of(score_set: ScoreSet, ctx: GroupContext) -> ScoreSetDetail:
    """Describes a score set with parts (in score order) and comments.

    :param score_set: Score set with piece, files and comments loaded.
    :param ctx: Group context, its membership says which parts are the member's own.
    :return: The model.
    """
    own_instruments = ctx.membership.instruments
    files = [
        ScoreFileOut(
            id=f.id,
            role=f.role.value,
            instrument_id=f.instrument_id,
            tuning=f.tuning,
            part=f.part,
            label=f.label,
            filename=download_filename(score_set, f),
            page_count=f.page_count,
            size_bytes=f.size_bytes,
            sha256=f.sha256,
            own=is_own_file(f, own_instruments),
        )
        for f in sorted(score_set.files, key=lambda f: f.sort_key)
    ]
    comments = [
        CommentOut(
            id=c.id,
            author_id=c.author_id,
            author_name=c.author.display_name if c.author else None,
            body=c.body,
            created_at=c.created_at,
        )
        for c in score_set.comments
    ]
    lineup = [
        LineupLineOut(
            instrument_id=gap.entry.instrument_id,
            instrument=gap.entry.instrument.name,
            tuning=gap.entry.tuning,
            parts=gap.entry.parts,
            part_count=max(1, len(gap.entry.parts)),
            missing_parts=gap.missing,
        )
        for gap in lineup_gaps(score_set)
    ]
    db = object_session(score_set)
    loan = (
        open_loan(db, score_set.group_id, SCORE_SET_KIND, score_set.id) if db is not None else None
    )
    return ScoreSetDetail(
        **summary_of(score_set, ctx, loan).model_dump(),
        files=files,
        lineup=lineup,
        comments=comments,
        purchase=purchase_of(score_set, ctx),
        version=score_set_version(score_set, ctx),
        short_code=db.scalar(
            select(ObjectLink.code).where(
                ObjectLink.kind == SCORE_SET_KIND, ObjectLink.object_id == score_set.id
            )
        )
        if db is not None
        else None,
    )


def row_of(row: SetlistRow) -> RowOut:
    """Describes a setlist row.

    :param row: Row of a setlist, live or from the snapshot.
    :return: The model.
    """
    return RowOut(
        kind=row.kind,
        text=row.text,
        number=row.number,
        title=row.title,
        composer=row.composer,
        arranger=row.arranger,
        publisher=row.publisher,
        gema_work_number=row.gema_work_number,
        duration_seconds=row.duration_seconds,
        archive_number=row.archive_number,
        tempo_bpm=row.tempo_bpm,
        time_signature=row.time_signature,
        musical_key=row.musical_key,
        score_set_id=row.score_set_id,
    )


def setlist_summary(setlist: Setlist) -> SetlistSummary:
    """Describes a setlist for a list.

    :param setlist: The setlist.
    :return: The model.
    """
    return SetlistSummary(
        id=setlist.id,
        name=setlist.name,
        event_date=setlist.event_date,
        location=setlist.location,
        kind=setlist.kind,
        type_id=setlist.type_id,
        type_name=setlist.type.name if setlist.type is not None else None,
        status=setlist.status,
        played_at=setlist.played_at,
        sort_mode=setlist.sort_mode,
        recordings=[RecordingOut(**line) for line in setlist.recordings or []],
    )


def setlist_detail(setlist: Setlist) -> SetlistDetail:
    """Describes a setlist with its rows, the snapshot when it was played.

    :param setlist: Setlist with entries loaded.
    :return: The model.
    """
    rows = setlist_rows(setlist)
    return SetlistDetail(
        **setlist_summary(setlist).model_dump(),
        rows=[row_of(row) for row in rows],
        total_duration_seconds=total_duration(rows),
        missing_durations=count_missing_durations(rows),
        sections=[section_of(section) for section in section_durations(rows)],
        version=setlist_version(setlist),
    )


def blank_to_none(value: str | None) -> str | None:
    """Turns blank input into ``None``.

    :param value: Text from the request.
    :return: Trimmed text, or ``None`` when it is empty.
    """
    return (value or "").strip() or None


def file_key(score_set: ScoreSet, stored_name: str) -> str:
    """Returns the storage key of a file of a score set.

    :param score_set: Score set the file belongs to.
    :param stored_name: Generated name of the file.
    :return: Key in the file store.
    """
    return score_file_key(score_set.group_id, score_set.id, stored_name)


# --- Own settings of the score list ----------------------------------------------------------


class ScoreColumnsIn(RequestModel):
    """The fields the score list shows next to the title."""

    columns: ScoreColumns | None = Field(
        description="Keys of the fields, see `score_columns` of `GET /api/v1/me`; unknown keys "
        "are dropped. An empty list shows the title only, `null` goes back to the default"
    )


@router.put("/profile/columns")
def set_score_columns(body: ScoreColumnsIn, ctx: ApiMemberAccess, db: DbSession) -> ScoreColumnsIn:
    """Stores the fields the user wants in the score list, valid in all groups (#922).

    :param body: The fields.
    :param ctx: Group context of the Bearer token's user, a member.
    :param db: Database session of the request.
    :return: What is stored: the known keys in column order, `null` for the default.
    """
    stored = store_score_columns(ctx.user, body.columns)
    db.commit()
    return ScoreColumnsIn(columns=stored)


# --- Score sets: reading ---------------------------------------------------------------------


@router.get("/scores")
def list_scores(
    ctx: ApiGroupAccess,
    db: DbSession,
    paging: Paging,
    q: Annotated[str, Query(max_length=MAX_QUERY_LENGTH)] = "",
    composer: str = "",
    genre: str = "",
    status_filter: Annotated[ScoreSetStatus | None, Query(alias="status")] = None,
    loan: Annotated[
        Literal["lent", "overdue"] | None, Query(description="Only lent or overdue score sets")
    ] = None,
    sort: Annotated[
        Literal["title", "purchase_date"],
        Query(description="purchase_date (newest first) only for roles with noten.schreiben"),
    ] = "title",
) -> ScoreSetPage:
    """Searches the score sets of the group, typos tolerated like in the web.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param paging: Wanted page.
    :param q: Search term over title, composer and arranger.
    :param composer: Exact composer filter.
    :param genre: Exact genre filter.
    :param status_filter: Status filter.
    :param loan: ``lent`` or ``overdue``.
    :param sort: ``title`` or ``purchase_date``.
    :return: The page with the total number of matches.
    """
    filters = ScoreFilters(
        query=q.strip(),
        composer=composer,
        genre=genre,
        status=status_filter,
        loan=loan,
        sort=sort if ctx.can(WRITE) else "title",
        page=paging.page,
        per_page=paging.per_page,
    )
    score_sets, total = search_score_sets(db, ctx.group.id, filters)
    loans = open_loans_for(db, ctx.group.id, SCORE_SET_KIND, [s.id for s in score_sets])
    return ScoreSetPage(
        **paging.of(score_sets, total, lambda s: summary_of(s, ctx, loans.get(s.id)))
    )


@router.get("/scores/{score_set_id}")
def get_score_set_detail(
    ctx: ApiGroupAccess, score_set: GroupScoreSet, db: DbSession
) -> ScoreSetDetail:
    """Returns a score set with all its parts and comments; creates its short link on first use.

    :param ctx: Group context of the request.
    :param score_set: Score set from the path, already checked against the group.
    :param db: Database session of the request.
    :return: The score set; ``own`` marks the parts of the member's instruments.
    """
    link_for(db, ctx.group.id, SCORE_SET_KIND, score_set.id, create=may_create_links(ctx.group))
    db.commit()
    return detail_of(score_set, ctx)


@router.get(
    "/scores/{score_set_id}/files/{file_id}",
    response_class=Response,
    responses=file_answer(PDF, ranges=True),
)
def download_score_file(
    request: Request,
    ctx: ApiGroupAccess,
    score_set: GroupScoreSet,
    score_file: GroupScoreFile,
    db: DbSession,
    metadata: bool = False,
) -> Response:
    """Sends a PDF; the download name is built here and never stored.

    By default the bytes are the stored file, ``sha256`` and ``size_bytes`` describe them. With
    ``metadata=true`` a copy carries title, composer, arranger, genre, part and tags in its info
    dictionary (#345), as the web download does.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param score_set: Score set from the path, already checked against the group.
    :param score_file: File from the path.
    :param db: Database session of the request, the access is counted.
    :param metadata: Whether to write PDF metadata into the delivered copy.
    :return: The PDF.
    :raises HTTPException: 404 when the file is missing in the storage.
    """
    store = file_store(request.app.state.settings)
    if store.size(file_key(score_set, score_file.stored_name)) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _(FILE_MISSING))
    count_download(db, ctx.group, score_set.id)
    db.commit()
    return part_response(request, score_set, score_file, metadata=metadata)


@router.get("/pieces/suggest")
def suggest_piece_titles(ctx: ApiWriteAccess, db: DbSession, title: str = "") -> list[PieceOut]:
    """Finds existing pieces for a title, so an editor reuses one instead of making a duplicate.

    :param ctx: Group context, editor role or higher.
    :param db: Database session of the request.
    :param title: Title typed so far.
    :return: The best matches.
    """
    return [PieceOut.of(piece) for piece in suggest_pieces(db, title, ctx.group.account_id)]


# --- Score sets: writing ---------------------------------------------------------------------


@router.post("/scores", status_code=status.HTTP_201_CREATED)
def create_score_set(ctx: ApiWriteAccess, db: DbSession, data: ScoreSetInput) -> ScoreSetDetail:
    """Creates a score set with a new piece or an existing one.

    :param ctx: Group context, editor role or higher.
    :param db: Database session of the request.
    :param data: Fields of the score set and its piece.
    :return: The new score set.
    :raises HTTPException: 404 for an unknown piece, 422 without title, 409 for a taken archive
        number.
    """
    chosen_piece = piece_for_group(db, ctx.group, data.piece_id)
    if data.piece_id and chosen_piece is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    try:
        score_set = score_saving.create_score_set(db, ctx.group, data.entered(), chosen_piece)
    except (TitleMissingError, DurationTooLongError, ArchiveNumberTakenError) as error:
        db.rollback()
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    except PurchaseError as error:
        db.rollback()
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, at_purchase(error)) from error
    db.commit()
    return detail_of(score_set, ctx)


@router.put("/scores/{score_set_id}")
def update_score_set(
    ctx: ApiWriteAccess, score_set: GroupScoreSet, db: DbSession, data: ScoreSetUpdate
) -> ScoreSetDetail:
    """Replaces the fields of a score set and its piece.

    :param ctx: Group context, editor role or higher.
    :param score_set: Score set from the path, already checked against the group.
    :param db: Database session of the request.
    :param data: New field values.
    :return: The changed score set.
    :raises HTTPException: 422 without title, 409 for a taken archive number or when the score
        set no longer has the `version` sent.
    """
    try:
        score_saving.check_title(data.title)
    except TitleMissingError as error:
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    # Other groups that own the piece get new change numbers too
    groups = {ctx.group.id, *groups_of_pieces(db, [score_set.piece_id])}
    lock_and_compare(db, groups, data.version, lambda: score_set_version(score_set, ctx))
    try:
        score_saving.change_score_set(db, ctx.group, score_set, data.entered())
    except (DurationTooLongError, ArchiveNumberTakenError) as error:
        db.rollback()
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    except PurchaseError as error:
        db.rollback()
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, at_purchase(error)) from error
    db.commit()
    refresh_status(db, score_set)
    return detail_of(score_set, ctx)


@router.delete("/scores/{score_set_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_score_set_endpoint(
    request: Request, ctx: ApiWriteAccess, score_set: GroupScoreSet, db: DbSession
) -> Response:
    """Deletes a score set with its files, unless a setlist still uses it.

    :param request: Current request.
    :param ctx: Group context, editor role or higher.
    :param score_set: Score set from the path, already checked against the group.
    :param db: Database session of the request.
    :return: Empty answer.
    :raises HTTPException: 409 naming the setlists that still contain the score set, or when it is
        lent.
    """
    try:
        remove_score_set(db, request.app.state.settings, ctx.group, score_set)
    except ScoreSetInUseError as error:
        raise refusal(status.HTTP_409_CONFLICT, error) from error
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/scores/{score_set_id}/files", status_code=status.HTTP_201_CREATED)
def upload_score_file(
    request: Request,
    ctx: ApiWriteAccess,
    score_set: GroupScoreSet,
    db: DbSession,
    file: Annotated[UploadFile, File()],
    instrument_id: Annotated[uuid.UUID | None, Form()] = None,
    part: Annotated[str | None, Form(max_length=MAX_PART_LENGTH)] = None,
    tuning: Annotated[str | None, Form(max_length=MAX_TUNING_LENGTH)] = None,
) -> ScoreFileOut:
    """Stores an uploaded PDF as a part of the score set.

    :param request: Current request.
    :param ctx: Group context, editor role or higher.
    :param score_set: Score set from the path, already checked against the group.
    :param db: Database session of the request.
    :param file: Uploaded PDF.
    :param instrument_id: Instrument of the part, empty for other material.
    :param part: Part designation ("2", "Solo", "1+2"), ignored for scores.
    :param tuning: Tuning of the part ("B", "Es"), ignored for scores.
    :return: The new file.
    :raises HTTPException: 422 for invalid files, 404 for an unknown instrument, 409 for a file
        the score set has already and (code ``quota_exceeded``) when the storage of the account
        is full.
    """
    instrument = db.get(Instrument, instrument_id) if instrument_id else None
    if instrument_id and instrument is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    part = clean_part(part)
    tuning = clean_tuning(tuning)

    enforce(request, "upload", str(ctx.user.id))
    try:
        score_file = add_score_file(
            db,
            request.app.state.settings,
            ctx.group,
            score_set,
            ctx.user,
            file.file,
            instrument,
            part,
            tuning,
        )
    except QuotaExceededError as error:
        raise api_error(error) from error
    except RejectedUploadError as error:
        raise refused_field("file", error.message) from error
    except DuplicateFileError as error:
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    except ScoreSetGoneError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from error
    refresh_status(db, score_set)
    detail = detail_of(score_set, ctx)
    return next(f for f in detail.files if f.id == score_file.id)


@router.patch("/scores/{score_set_id}/files/{file_id}")
def change_score_file(
    ctx: ApiWriteAccess,
    score_set: GroupScoreSet,
    score_file: GroupScoreFile,
    db: DbSession,
    data: ScoreFilePatch,
) -> ScoreFileOut:
    """Changes instrument, tuning and part of a stored file, without uploading it again (#284).

    Only the fields sent change; ``instrument_id`` ``null`` makes the file other material.

    :param ctx: Group context, editor role or higher.
    :param score_set: Score set from the path, already checked against the group.
    :param score_file: File from the path.
    :param db: Database session of the request.
    :param data: The fields to change.
    :return: The changed file.
    :raises HTTPException: 404 for an unknown instrument.
    """
    sent = data.model_fields_set
    instrument_id = data.instrument_id if "instrument_id" in sent else score_file.instrument_id
    tuning = data.tuning if "tuning" in sent else score_file.tuning
    part = data.part if "part" in sent else score_file.part
    try:
        change_file(db, score_set, score_file, instrument_id, tuning, part)
    except UnknownInstrumentError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from error
    detail = detail_of(score_set, ctx)
    return next(f for f in detail.files if f.id == score_file.id)


@router.delete("/scores/{score_set_id}/files/{file_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_score_file(
    request: Request,
    ctx: ApiWriteAccess,
    score_set: GroupScoreSet,
    score_file: GroupScoreFile,
    db: DbSession,
) -> Response:
    """Deletes a PDF from the database and the storage.

    :param request: Current request.
    :param ctx: Group context, editor role or higher.
    :param score_set: Score set from the path, already checked against the group.
    :param score_file: File from the path.
    :param db: Database session of the request.
    :return: Empty answer.
    """
    remove_file(db, request.app.state.settings, score_set, score_file)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/scores/{score_set_id}/comments", status_code=status.HTTP_201_CREATED)
def add_comment(
    ctx: ApiGroupAccess, score_set: GroupScoreSet, db: DbSession, data: CommentInput
) -> CommentOut:
    """Adds a comment to a score set; every member may comment.

    :param ctx: Group context of the request.
    :param score_set: Score set from the path, already checked against the group.
    :param db: Database session of the request.
    :param data: Comment text.
    :return: The new comment.
    :raises HTTPException: 422 for a blank comment.
    """
    try:
        comment = write_comment(db, score_set, ctx.user, data.body)
    except EmptyCommentError as error:
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    db.commit()
    return CommentOut(
        id=comment.id,
        author_id=ctx.user.id,
        author_name=ctx.user.display_name,
        body=comment.body,
        created_at=comment.created_at,
    )


@router.delete(
    "/scores/{score_set_id}/comments/{comment_id}", status_code=status.HTTP_204_NO_CONTENT
)
def delete_comment(
    ctx: ApiGroupAccess, score_set: GroupScoreSet, comment: GroupComment, db: DbSession
) -> Response:
    """Deletes a comment; authors may delete their own, editors any.

    :param ctx: Group context of the request.
    :param score_set: Score set from the path, already checked against the group.
    :param comment: Comment from the path.
    :param db: Database session of the request.
    :return: Empty answer.
    :raises HTTPException: 403 for other members.
    """
    if not may_delete_comment(comment, ctx.user, can_write=ctx.can(WRITE)):
        raise HTTPException(status.HTTP_403_FORBIDDEN)
    db.delete(comment)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Setlist types ---------------------------------------------------------------------------


def get_setlist_type(type_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession) -> SetlistType:
    """Loads the setlist type of the path, restricted to the group.

    :param type_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The type.
    :raises HTTPException: 404 when it does not exist or belongs to another group.
    """
    setlist_type = type_for_group(db, ctx.group, type_id)
    if setlist_type is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return setlist_type


GroupSetlistType = Annotated[SetlistType, Depends(get_setlist_type)]


def setlist_type_out(db: Session, setlist_type: SetlistType) -> SetlistTypeOut:
    """Describes a setlist type with the number of its setlists.

    :param db: Database session.
    :param setlist_type: The type.
    :return: The description.
    """
    return SetlistTypeOut(
        id=setlist_type.id,
        name=setlist_type.name,
        position=setlist_type.position,
        setlist_count=setlist_count(db, setlist_type),
    )


@router.get("/setlist-types")
def list_setlist_types(ctx: ApiGroupAccess, db: DbSession) -> list[SetlistTypeOut]:
    """Lists the setlist types of the group in their order (#853).

    A group without types gets the defaults Konzert, Probe and Umzug on first use.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The types by position.
    """
    types = setlist_types(db, ctx.group)
    db.commit()
    return [setlist_type_out(db, item) for item in types]


@router.post("/setlist-types", status_code=status.HTTP_201_CREATED)
def create_setlist_type(
    ctx: ApiWriteAccess, db: DbSession, data: SetlistTypeInput
) -> SetlistTypeOut:
    """Creates a setlist type at the end of the list (#853).

    :param ctx: Group context, editor role or higher.
    :param db: Database session of the request.
    :param data: Name; `position` moves the type there afterwards.
    :return: The new type.
    :raises HTTPException: 409 when the group has a type with this name already, 422 for an
        empty or too long name.
    """
    name = checked_type_name(data.name)
    try:
        setlist_type = create_type(db, ctx.group, name)
        if data.position is not None:
            place_type(db, ctx.group, setlist_type, data.position)
    except SetlistTypeError as error:
        db.rollback()
        raise refusal(status.HTTP_409_CONFLICT, error) from error
    db.commit()
    return setlist_type_out(db, setlist_type)


@router.put("/setlist-types/{type_id}")
def update_setlist_type(
    ctx: ApiWriteAccess, setlist_type: GroupSetlistType, db: DbSession, data: SetlistTypeInput
) -> SetlistTypeOut:
    """Renames a setlist type and/or moves it in the list (#853).

    :param ctx: Group context, editor role or higher.
    :param setlist_type: Type from the path, already checked against the group.
    :param db: Database session of the request.
    :param data: New name and/or position; what is left out stays.
    :return: The changed type.
    :raises HTTPException: 409 when another type has the name, 422 for an empty or too long name.
    """
    try:
        if data.name is not None:
            rename_type(db, setlist_type, checked_type_name(data.name))
        if data.position is not None:
            place_type(db, ctx.group, setlist_type, data.position)
    except SetlistTypeError as error:
        db.rollback()
        raise refusal(status.HTTP_409_CONFLICT, error) from error
    db.commit()
    return setlist_type_out(db, setlist_type)


@router.delete("/setlist-types/{type_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_setlist_type(
    ctx: ApiWriteAccess, setlist_type: GroupSetlistType, db: DbSession
) -> Response:
    """Deletes a setlist type that no setlist uses (#853).

    :param ctx: Group context, editor role or higher.
    :param setlist_type: Type from the path, already checked against the group.
    :param db: Database session of the request.
    :return: Empty answer.
    :raises HTTPException: 409 when setlists still use the type or it is the last one.
    """
    try:
        delete_type(db, setlist_type)
    except SetlistTypeError as error:
        db.rollback()
        raise refusal(status.HTTP_409_CONFLICT, error) from error
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def checked_type_name(name: str | None) -> str:
    """Tidies a type name from a request.

    :param name: Name as sent, may be missing.
    :return: The cleaned name.
    :raises HTTPException: 422 when it is missing, empty or too long.
    """
    try:
        return clean_name(name or "")
    except SetlistTypeError as error:
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error


# --- Setlists --------------------------------------------------------------------------------


@router.get("/setlists")
def list_setlists(
    ctx: ApiGroupAccess, db: DbSession, paging: Paging, kind: SetlistKind | None = None
) -> SetlistPage:
    """Lists the setlists and repertoire folders of the group, newest event first.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param paging: Wanted page.
    :param kind: Only this kind, e.g. `repertoire` for the folders; left out lists all.
    :return: The setlists of the group.
    """
    query = select(Setlist).where(Setlist.group_id == ctx.group.id)
    if kind is not None:
        query = query.where(Setlist.kind == kind)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    setlists = db.scalars(
        query.order_by(
            nulls_last(Setlist.event_date.desc()), Setlist.created_at.desc(), Setlist.id.desc()
        )
        .offset(paging.offset)
        .limit(paging.per_page)
    ).all()
    return SetlistPage(**paging.of(setlists, total, setlist_summary))


@router.get("/setlists/{setlist_id}")
def get_setlist_detail(ctx: ApiGroupAccess, setlist: GroupSetlist) -> SetlistDetail:
    """Returns a setlist with its rows; a played setlist shows the frozen snapshot.

    :param ctx: Group context of the request.
    :param setlist: Setlist from the path, already checked against the group.
    :return: The setlist.
    """
    return setlist_detail(setlist)


@router.get("/setlists/{setlist_id}/gema.csv", response_class=Response, responses=file_answer(CSV))
def export_gema_csv(ctx: ApiWriteAccess, setlist: GroupSetlist) -> Response:
    """Sends the music sequence for the GEMA as CSV, from the snapshot once the setlist was played.

    :param ctx: Group context, editor role or higher.
    :param setlist: Setlist from the path, already checked against the group.
    :return: The CSV as download.
    """
    return Response(
        gema_csv_for(setlist),
        media_type=CSV_MEDIA_TYPE,
        headers={
            "Content-Disposition": f"attachment; filename*=utf-8''{quote(csv_filename(setlist))}",
            "Cache-Control": "private, no-store",
        },
    )


@router.get(
    "/setlists/{setlist_id}/toc",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}, "description": "The PDF"}},
)
def get_setlist_toc(request: Request, ctx: ApiGroupAccess, setlist: GroupSetlist) -> Response:
    """Sends the table of contents of a repertoire folder as A4 PDF (#408).

    The pieces stand in two columns, each heading of the folder as a category above them, with
    logo, heading font and colour of the group and the month at the bottom. Other setlists have
    none and answer 404.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param setlist: Setlist from the path, already checked against the group.
    :return: The PDF.
    :raises HTTPException: 404 for a setlist that is no repertoire folder.
    """
    return toc_response(request, ctx, setlist)


@router.post("/setlists", status_code=status.HTTP_201_CREATED)
def create_setlist(ctx: ApiWriteAccess, db: DbSession, data: SetlistInput) -> SetlistCreated:
    """Creates a setlist, with entries if the request carries them or from a template (#854).

    :param ctx: Group context, editor role or higher.
    :param db: Database session of the request.
    :param data: Details, optional recordings and optional entries or `template_id`.
    :return: The new setlist; `dropped_pieces` names the pieces of the template that are gone.
    :raises HTTPException: 422 for an invalid entry or recording, recordings of a folder, a type of
        another group, an unknown template, a template of the other kind or `template_id` together
        with `entries`.
    """
    if data.template_id is not None and data.entries is not None:
        raise refused_field("template_id", _("Entweder eine Vorlage oder Einträge, nicht beides."))
    template = None
    try:
        if data.template_id is not None:
            template = template_to_use(db, ctx.group, data.kind, data.template_id)
        setlist_type = event_type(db, ctx.group, data.kind, data.type_id)
        setlist, dropped = setlist_saving.create_setlist(
            db,
            ctx.group,
            data.details(SetlistSortMode.MANUAL, setlist_type),
            recordings=data.recorded(),
            template=template,
            drafts=data.drafts(),
        )
    except RecordingError as error:
        db.rollback()
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, at_recordings(error)) from error
    except (
        TemplateError,
        SetlistTypeError,
        SetlistDayError,
        InvalidEntryError,
        InputLimitError,
    ) as error:
        db.rollback()
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    db.commit()
    return SetlistCreated(
        **setlist_detail(get_setlist(setlist.id, ctx, db)).model_dump(), dropped_pieces=dropped
    )


@router.put("/setlists/{setlist_id}")
def update_setlist(
    ctx: ApiWriteAccess, setlist: GroupSetlist, db: DbSession, data: SetlistUpdate
) -> SetlistDetail:
    """Saves details and, if the request carries them, all entries and recordings in one step.

    A played setlist accepts only the recordings (#778): the other fields must equal the stored
    ones, so a client can send the setlist back unchanged, and `entries` stay left out.

    :param ctx: Group context, editor role or higher.
    :param setlist: Setlist from the path.
    :param db: Database session of the request.
    :param data: Details, optional entries and optional recordings.
    :return: The changed setlist.
    :raises HTTPException: 409 when the setlist was played and the request changes more than its
        recordings, or when it no longer has the `version` sent, 422 for an invalid entry, when
        a setlist would become a folder or the other way round or `type_id` is no type of the
        group.
    """
    try:
        lock_for_change(db, setlist, data.version, planned=False)
    except SetlistChangedError as error:
        db.rollback()
        raise refusal(status.HTTP_409_CONFLICT, error) from error
    try:
        setlist_type = event_type(db, ctx.group, data.kind, data.type_id, setlist.type)
        change_setlist(
            db,
            setlist,
            data.details(setlist.sort_mode, setlist_type),
            recordings=data.recorded(),
            drafts=data.drafts(),
        )
    except RecordingError as error:
        db.rollback()
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, at_recordings(error)) from error
    except SetlistPlayedError as error:
        db.rollback()
        raise refusal(status.HTTP_409_CONFLICT, error) from error
    except (
        SetlistTypeError,
        KindChangeError,
        SetlistDayError,
        InvalidEntryError,
        InputLimitError,
    ) as error:
        db.rollback()
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    db.commit()
    return setlist_detail(get_setlist(setlist.id, ctx, db))


@router.put("/setlists/{setlist_id}/recordings")
def replace_setlist_recordings(
    ctx: ApiWriteAccess,
    setlist: GroupSetlist,
    db: DbSession,
    data: Annotated[list[RecordingInput], Body(max_length=MAX_RECORDINGS)],
    version: Annotated[SeenText | None, Query(description=SEEN_VERSION)] = None,
) -> SetlistDetail:
    """Replaces the own recordings of a setlist and nothing else (#778).

    A narrow call for clients that only edit the recordings: it does not carry the details back
    and so cannot overwrite a concurrent change of them. Works for a played setlist too. With the
    `version` read it does not replace recordings somebody else saved meanwhile either (#1304).

    :param ctx: Group context, editor role or higher.
    :param setlist: Setlist from the path, planned or played.
    :param db: Database session of the request.
    :param data: All recordings in display order; an empty list removes them.
    :param version: Version of the setlist the list was made from; without one the list counts
        whatever is stored.
    :return: The changed setlist.
    :raises HTTPException: 409 when the setlist no longer has the `version` sent, 422 for an invalid
        recording, more than ten, or a repertoire folder.
    """
    try:
        lock_for_change(db, setlist, version, planned=False)
        set_recordings(setlist, [(line.label, line.url) for line in data])
    except RecordingError as error:
        db.rollback()
        # The body is the list itself
        located = at_recordings(error, path="")
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, located) from error
    except SetlistChangedError as error:
        db.rollback()
        raise refusal(status.HTTP_409_CONFLICT, error) from error
    db.commit()
    return setlist_detail(get_setlist(setlist.id, ctx, db))


@router.delete("/setlists/{setlist_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_setlist(ctx: ApiWriteAccess, setlist: GroupSetlist, db: DbSession) -> Response:
    """Deletes a setlist with all entries.

    :param ctx: Group context, editor role or higher.
    :param setlist: Setlist from the path, already checked against the group.
    :param db: Database session of the request.
    :return: Empty answer.
    """
    try:
        remove_setlist(db, setlist)
    except SetlistGoneError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from error
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class SetlistShareIn(RequestModel):
    """What a new share link of a setlist looks like (#925)."""

    expires_on: date | None = Field(
        default=None, description="Last day the link works, `null` for no expiry"
    )
    show_recordings: bool = Field(
        default=False, description="Whether the public page shows the recordings of the setlist"
    )


class SetlistShareOut(ResponseModel):
    """The share link of a setlist (#925)."""

    active: bool = Field(description="Whether the setlist has a link that works (not expired)")
    url: str | None = Field(description="Public address of the link, `null` without a link")
    expires_at: datetime | None = Field(description="End of the last day the link works")
    show_recordings: bool = Field(description="Whether the public page shows the recordings")


def setlist_share_out(request: Request, setlist: Setlist) -> SetlistShareOut:
    """Describes the share link of a setlist.

    :param request: Current request, names the base URL.
    :param setlist: The setlist.
    :return: The model; an expired link counts as none, the public page answers 404 for it too.
    """
    url = share_link(request.app.state.settings.base_url, setlist)
    expired = setlist.share_expires_at is not None and setlist.share_expires_at <= utc_now()
    if url is None or expired:
        return SetlistShareOut(active=False, url=None, expires_at=None, show_recordings=False)
    return SetlistShareOut(
        active=True,
        url=url,
        expires_at=setlist.share_expires_at,
        show_recordings=bool(setlist.share_show_recordings),
    )


@router.get("/setlists/{setlist_id}/share")
def get_setlist_share(
    request: Request, ctx: ApiWriteAccess, setlist: GroupSetlist
) -> SetlistShareOut:
    """Shows the public share link of a setlist (#925).

    :param request: Current request.
    :param ctx: Group context, editor role or higher; the link is a secret of those who share.
    :param setlist: Setlist from the path, already checked against the group.
    :return: The link, `active: false` without one.
    """
    return setlist_share_out(request, setlist)


@router.put("/setlists/{setlist_id}/share")
def put_setlist_share(
    request: Request,
    ctx: ApiWriteAccess,
    setlist: GroupSetlist,
    db: DbSession,
    data: SetlistShareIn,
) -> SetlistShareOut:
    """Creates a public share link, replacing any earlier one at once (#925).

    :param request: Current request.
    :param ctx: Group context, editor role or higher.
    :param setlist: Setlist from the path, already checked against the group.
    :param db: Database session of the request.
    :param data: Expiry day and whether the page shows the recordings.
    :return: The new link.
    """
    try:
        grant_share(db, setlist, data.expires_on, show_recordings=data.show_recordings)
    except SetlistDayError as error:
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    return setlist_share_out(request, setlist)


@router.delete("/setlists/{setlist_id}/share", status_code=status.HTTP_204_NO_CONTENT)
def delete_setlist_share(ctx: ApiWriteAccess, setlist: GroupSetlist, db: DbSession) -> Response:
    """Revokes the public share link; without one nothing happens (#925).

    :param ctx: Group context, editor role or higher.
    :param setlist: Setlist from the path, already checked against the group.
    :param db: Database session of the request.
    :return: Empty answer.
    """
    revoke_share(db, setlist)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/setlists/{setlist_id}/played")
def mark_setlist_played(
    ctx: ApiWriteAccess, setlist: PlannedSetlist, db: DbSession
) -> SetlistDetail:
    """Marks the setlist as played and freezes its rows.

    :param ctx: Group context, editor role or higher.
    :param setlist: Planned setlist from the path.
    :param db: Database session of the request.
    :return: The played setlist with its snapshot.
    :raises HTTPException: 409 when it was played already or is a repertoire folder.
    """
    lock_for_change(db, setlist)
    try:
        mark_played(db, setlist)
    except NotPlayableError as error:
        raise refusal(status.HTTP_409_CONFLICT, error) from error
    return setlist_detail(setlist)


@router.post("/setlists/{setlist_id}/reopen")
def reopen_setlist(ctx: ApiWriteAccess, setlist: GroupSetlist, db: DbSession) -> SetlistDetail:
    """Makes a played setlist editable again.

    :param ctx: Group context, editor role or higher.
    :param setlist: Setlist from the path, already checked against the group.
    :param db: Database session of the request.
    :return: The planned setlist.
    """
    reopen(db, setlist)
    return setlist_detail(setlist)


# --- Setlist templates and copies ------------------------------------------------------------


def get_setlist_template(
    setlist_template_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession
) -> SetlistTemplate:
    """Loads the template of the path, restricted to the group.

    :param setlist_template_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The template.
    :raises HTTPException: 404 when it does not exist or belongs to another group.
    """
    template = template_for_group(db, ctx.group, setlist_template_id)
    if template is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return template


GroupSetlistTemplate = Annotated[SetlistTemplate, Depends(get_setlist_template)]


def template_out(template: SetlistTemplate) -> SetlistTemplateOut:
    """Describes a template with its lines in order.

    :param template: Template with entries loaded.
    :return: The description.
    """
    return SetlistTemplateOut(
        id=template.id,
        name=template.name,
        kind=template.kind,
        entries=[
            TemplateEntryOut(
                kind=entry.kind,
                score_set_id=entry.score_set_id,
                title=entry.title,
                text=entry.text,
            )
            for entry in sorted(template.entries, key=lambda e: e.position)
        ],
    )


@router.get("/setlist-templates")
def list_setlist_templates(
    ctx: ApiWriteAccess, db: DbSession, kind: SetlistKind | None = None
) -> list[SetlistTemplateOut]:
    """Lists the templates of the group by name (#854), for whoever may edit setlists.

    :param ctx: Group context, editor role or higher.
    :param db: Database session of the request.
    :param kind: Only `event` (setlist templates) or `repertoire` (folder templates); left out
        lists both.
    :return: The templates with their entries.
    """
    return [template_out(item) for item in list_templates(db, ctx.group, kind)]


@router.put("/setlist-templates/{setlist_template_id}")
def rename_setlist_template(
    ctx: ApiWriteAccess, template: GroupSetlistTemplate, db: DbSession, data: TemplateNameInput
) -> SetlistTemplateOut:
    """Renames a template (#854).

    :param ctx: Group context, editor role or higher.
    :param template: Template from the path, already checked against the group.
    :param db: Database session of the request.
    :param data: The new name.
    :return: The template.
    :raises HTTPException: 409 when another template of this kind has the name, 422 for an empty
        or too long name.
    """
    try:
        rename_template(db, template, data.name)
    except TemplateError as error:
        db.rollback()
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    db.commit()
    return template_out(template)


@router.delete("/setlist-templates/{setlist_template_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_setlist_template(
    ctx: ApiWriteAccess, template: GroupSetlistTemplate, db: DbSession
) -> Response:
    """Deletes a template; setlists made from it stay (#854).

    :param ctx: Group context, editor role or higher.
    :param template: Template from the path, already checked against the group.
    :param db: Database session of the request.
    :return: Empty answer.
    """
    delete_template(db, template)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/setlists/{setlist_id}/template", status_code=status.HTTP_201_CREATED)
def save_setlist_template(
    ctx: ApiWriteAccess, setlist: GroupSetlist, db: DbSession, data: TemplateNameInput
) -> SetlistTemplateOut:
    """Saves the entries of a setlist or folder as a template of the same kind (#854).

    :param ctx: Group context, editor role or higher.
    :param setlist: Setlist from the path, already checked against the group; played ones work.
    :param db: Database session of the request.
    :param data: Name of the template.
    :return: The new template.
    :raises HTTPException: 409 when a template of this kind has the name already, 422 for an
        empty or too long name.
    """
    try:
        template = save_as_template(db, setlist, data.name)
    except TemplateError as error:
        db.rollback()
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    db.commit()
    return template_out(template)


@router.post("/setlists/{setlist_id}/copy", status_code=status.HTTP_201_CREATED)
def copy_setlist_route(
    ctx: ApiWriteAccess, setlist: GroupSetlist, db: DbSession, data: SetlistCopyInput
) -> SetlistDetail:
    """Copies a setlist or folder, also a played one, into a new planned one (#854).

    The copy takes entries, type and sort order; not the recordings, share link, played state,
    nor the date and place of the original. A folder stays a folder and takes only the name.

    :param ctx: Group context, editor role or higher.
    :param setlist: Setlist from the path, already checked against the group.
    :param db: Database session of the request.
    :param data: Name, date and place of the copy.
    :return: The new setlist.
    """
    try:
        copy = copy_setlist(db, setlist, data.name, data.event_date, blank_to_none(data.location))
    except InvalidEntryError as gone:
        # A piece of the original was deleted a moment ago, the request has no entries
        db.rollback()
        raise ApiError(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid", str(gone)) from gone
    except (SetlistDayError, TemplateError) as error:
        db.rollback()
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    return setlist_detail(get_setlist(copy.id, ctx, db))


@router.put("/scores/{score_set_id}/lineup")
def replace_lineup(
    ctx: ApiWriteAccess, score_set: GroupScoreSet, db: DbSession, data: LineupInputBody
) -> ScoreSetDetail:
    """Replaces the lineup of a score set and recalculates its status.

    :param ctx: Group context, editor role or higher.
    :param score_set: Score set from the path, already checked against the group.
    :param db: Database session of the request.
    :param data: The complete new lineup; an empty list removes it.
    :return: The changed score set.
    :raises HTTPException: 422 for an unknown instrument or one that appears twice, 409 when the
        score set no longer has the `version` sent.
    """
    lock_and_compare(db, [ctx.group.id], data.version, lambda: score_set_version(score_set, ctx))
    try:
        set_lineup(db, score_set, [line.wanted() for line in data.lines])
    except LineupError as error:
        db.rollback()
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    return detail_of(score_set, ctx)


@router.post("/scores/{score_set_id}/lineup/from-files")
def lineup_from_existing_files(
    ctx: ApiWriteAccess, score_set: GroupScoreSet, db: DbSession
) -> ScoreSetDetail:
    """Makes the parts the score set has now its lineup.

    :param ctx: Group context, editor role or higher.
    :param score_set: Score set from the path, already checked against the group.
    :param db: Database session of the request.
    :return: The changed score set.
    """
    lock_lineup(db, score_set)
    set_lineup(db, score_set, lineup_from_files(score_set))
    return detail_of(score_set, ctx)


# --- History of setlists (#923) --------------------------------------------------------------

add_event_routes(
    router,
    path="/setlists/{setlist_id}",
    kind_key=SETLIST_KIND,
    loader=GroupSetlist,
    name="setlist",
    label="a setlist",
)
