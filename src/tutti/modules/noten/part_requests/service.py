# SPDX-License-Identifier: AGPL-3.0-or-later
"""The list of printed parts single musicians still need (#1467).

The Notenwart notes who lost which part, or a member asks for it, for example without a printer at
home. Both store the same row (``PartRequest``); pages, API and assistants call the functions here.

A member only ever sees and withdraws their own requests, the list of all needs ``noten.schreiben``;
the routes check it. The Notenwart moves a request between any two states, so a wrong click can be
taken back. What is handed over or declined is deleted ``KEEP`` after that.

Nothing here commits; the caller owns the transaction.
"""

import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum

from sqlalchemy import ColumnElement, delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from tutti import parts
from tutti.i18n import _, _l
from tutti.input_limits import MAX_IDS, check_count, check_text
from tutti.loans.service import resolve_recipient
from tutti.models import (
    Group,
    Instrument,
    MemberInstrument,
    Membership,
    PartRequest,
    PartRequestReason,
    PartRequestStatus,
    Piece,
    ScoreFile,
    ScoreSet,
    User,
)
from tutti.models.base import utc_now
from tutti.modules.noten.scores.service import is_own_file

MAX_PERSON = 200
MAX_TITLE = 300
MAX_NOTE = 500
# Parts of one form or request
MAX_WANTED = 100
# Parts a member may wait for at the same time
MAX_PENDING = 200
# How long a request stays after it was handed over or declined
KEEP = timedelta(days=365)
PENDING = (PartRequestStatus.OPEN, PartRequestStatus.READY)

REASON_LABELS = {
    PartRequestReason.LOST: _l("Noten verloren"),
    PartRequestReason.NO_PRINTER: _l("Kann nicht selbst drucken"),
    PartRequestReason.NEVER_RECEIVED: _l("Nie bekommen"),
    PartRequestReason.OTHER: _l("Anderer Grund"),
}
STATUS_LABELS = {
    PartRequestStatus.OPEN: _l("Offen"),
    PartRequestStatus.READY: _l("Liegt bereit"),
    PartRequestStatus.HANDED_OVER: _l("Übergeben"),
    PartRequestStatus.DECLINED: _l("Abgelehnt"),
}


class PartRequestFilter(StrEnum):
    """Which requests a list shows."""

    PENDING = "pending"
    OPEN = "open"
    READY = "ready"
    HANDED_OVER = "handed_over"
    DECLINED = "declined"
    ALL = "all"


class PartRequestSort(StrEnum):
    """The order of the list, which is also what it is grouped by."""

    PERSON = "person"
    PIECE = "piece"


class PartRequestError(ValueError):
    """A request is refused; the message is meant for the user."""

    def __init__(self, message: str, field: str | None = None, *, api_code: str = "") -> None:
        """Stores the message and where it belongs.

        :param message: Translated text.
        :param field: Field of the request the message belongs to.
        :param api_code: Code for an app (``error_codes.py``), empty for the one of the status.
        """
        super().__init__(message)
        self.field = field
        self.api_code = api_code


@dataclass(frozen=True)
class Person:
    """Who needs the part.

    :param name: Display name, or the name as typed.
    :param membership: The membership in the group, ``None`` for somebody without one.
    """

    name: str
    membership: Membership | None = None


@dataclass(frozen=True)
class Wanted:
    """One part somebody needs.

    :param score_set: Score set of the group, ``None`` for a piece the archive does not know.
    :param title: Title of a piece without score set; ignored with one.
    :param instrument_id: The instrument, ``None`` when nobody said; for a member without tuning
        and part too the one of the profile (``default_part``).
    :param tuning: Its tuning, as typed.
    :param part: Its part, as typed.
    """

    score_set: ScoreSet | None = None
    title: str = ""
    instrument_id: uuid.UUID | None = None
    tuning: str | None = None
    part: str | None = None


@dataclass(frozen=True)
class PartKey:
    """A part as the select of a form names it, with the fields ``is_own_file`` compares.

    :param instrument_id: The instrument.
    :param tuning: Tuning, ``None`` for any.
    :param part: Part, ``None`` for any.
    :param label: Name as on the files ("Horn in F 2"), empty when read from a form.
    """

    instrument_id: uuid.UUID
    tuning: str | None
    part: str | None
    label: str = ""

    @property
    def key(self) -> str:
        """Builds the value of the select, the same as in "Meine Mappe".

        :return: ``<instrument id>:<tuning>:<part>``, empty parts for ``None``.
        """
        return f"{self.instrument_id}:{self.tuning or ''}:{self.part or ''}"

    @classmethod
    def read(cls, key: str) -> "PartKey | None":
        """Reads the value of the select back.

        :param key: The value.
        :return: The part, ``None`` for an empty value.
        :raises PartRequestError: For anything a select would not send.
        """
        if not key:
            return None
        instrument, *rest = key.split(":", 2)
        try:
            tuning, part = rest
            return cls(uuid.UUID(instrument), tuning or None, part or None)
        except ValueError as error:
            raise PartRequestError(_("Diese Stimme gibt es nicht."), "part_key") from error


def own_parts(membership: Membership) -> list[MemberInstrument]:
    """Lists the instruments of a profile in the order of a score.

    :param membership: The membership.
    :return: The instruments, the first one stands for the member when nothing else decides.
    """
    return sorted(
        membership.instruments,
        key=lambda own: (
            own.instrument.sort_order,
            parts.tuning_sort_key(own.tuning),
            parts.part_sort_key(own.part),
        ),
    )


def own_options(own: Sequence[MemberInstrument]) -> list[PartKey]:
    """Lists the instruments of a profile as choices of a form.

    :param own: The instruments (``own_parts``).
    :return: One choice each.
    """
    return [
        PartKey(
            each.instrument_id,
            each.tuning,
            each.part,
            parts.describe(each.instrument.name, each.tuning, each.part),
        )
        for each in own
    ]


def default_part(
    score_set: ScoreSet | None, own: Sequence[MemberInstrument]
) -> MemberInstrument | None:
    """Decides which part a member needs when the request does not say.

    :param score_set: The score set, ``None`` for a piece the archive does not know.
    :param own: Instruments of the profile (``own_parts``).
    :return: The first one the score set has a file for, else the first one; ``None`` without any.
    """
    files = score_set.files if score_set is not None else ()
    for each in own:
        if any(is_own_file(file, [each]) for file in files):
            return each
    return own[0] if own else None


def part_options(score_set: ScoreSet, own: Sequence[MemberInstrument]) -> list[PartKey]:
    """Lists the parts to choose from on the page of a score set.

    :param score_set: The score set with files and lineup.
    :param own: Instruments of the profile, added when the score set lacks them.
    :return: The parts of files and lineup in the order of a score, each once.
    """
    found: dict[tuple, tuple[tuple, PartKey]] = {}

    def add(instrument: Instrument, tuning: str | None, part: str | None) -> None:
        """Takes a part in unless it is there.

        :param instrument: The instrument.
        :param tuning: Its tuning.
        :param part: Its part.
        """
        identity = (instrument.id, (tuning or "").lower(), (part or "").lower())
        order = (instrument.sort_order, parts.tuning_sort_key(tuning), parts.part_sort_key(part))
        label = parts.describe(instrument.name, tuning, part)
        found.setdefault(identity, (order, PartKey(instrument.id, tuning, part, label)))

    for file in score_set.files:
        if file.instrument is not None:
            add(file.instrument, file.tuning, file.part)
    for line in score_set.lineup:
        for part in line.parts or [None]:
            add(line.instrument, line.tuning, part)
    for each in own:
        if not any(is_own_file(file, [each]) for file in score_set.files):
            add(each.instrument, each.tuning, each.part)
    return [option for _order, option in sorted(found.values(), key=lambda pair: pair[0])]


def person_of(db: Session, group: Group, name: str) -> Person:
    """Finds out whom a typed name means.

    :param db: Database session.
    :param group: The group.
    :param name: Name as typed.
    :return: The member when exactly one has this name, else a person without membership.
    :raises PartRequestError: Without a name or for one that is too long.
    """
    name = " ".join(name.split())
    if not name:
        raise PartRequestError(_("Bitte gib an, wer die Noten braucht."), "person_name")
    check_text("person_name", _("Der Name"), name, MAX_PERSON, refuse=PartRequestError)
    _kind, membership_id = resolve_recipient(db, group, name)
    membership = db.get(Membership, membership_id) if membership_id is not None else None
    return member_person(membership) if membership is not None else Person(name)


def member_person(membership: Membership) -> Person:
    """Describes a member as the one who needs the parts.

    :param membership: The membership.
    :return: The person.
    """
    return Person(membership.user.display_name[:MAX_PERSON], membership)


def piece_text(title: str, archive_number: str | None) -> str:
    """Names a score set in a text field, so that ``find_score_set`` finds it again.

    :param title: Title of the piece.
    :param archive_number: Archive number, if it has one.
    :return: ``Titel (Archivnummer)``, or only the title.
    """
    return f"{title} ({archive_number})" if archive_number else title


def find_score_set(db: Session, group: Group, text: str) -> ScoreSet | None:
    """Finds the score set a typed piece means.

    :param db: Database session.
    :param group: The group.
    :param text: A title or what ``piece_text`` made.
    :return: The only score set with this title, or the one with title and archive number;
        ``None`` when the archive has none or several, the piece then stays a text.
    """
    text = " ".join(text.split()).lower()
    if not text:
        return None
    title = func.lower(Piece.title)
    numbered = func.concat(title, " (", func.lower(ScoreSet.archive_number), ")")
    for matches in (numbered == text, title == text):
        found = db.scalars(
            select(ScoreSet)
            .join(Piece, Piece.id == ScoreSet.piece_id)
            .where(ScoreSet.group_id == group.id, matches)
            .limit(2)
        ).all()
        if len(found) == 1:
            return found[0]
    return None


def score_set_of(db: Session, group: Group, score_set_id: uuid.UUID) -> ScoreSet | None:
    """Loads a score set of the group.

    :param db: Database session.
    :param group: The group.
    :param score_set_id: Id from a form or request.
    :return: The score set, ``None`` for an unknown one or one of another group.
    """
    return db.scalar(
        select(ScoreSet).where(ScoreSet.id == score_set_id, ScoreSet.group_id == group.id)
    )


def _build(
    db: Session, group: Group, user: User, person: Person, wanted: Wanted, path: str
) -> PartRequest:
    """Checks one part and builds its row, without reason and note.

    :param db: Database session.
    :param group: The group.
    :param user: Who enters it.
    :param person: Who needs it.
    :param wanted: The part.
    :param path: Start of the names of its fields in an error, ``items.2.`` or empty.
    :return: The row, not added yet.
    :raises PartRequestError: For a missing or long title, a wrong instrument, tuning or part.
    """
    title = wanted.score_set.piece.title if wanted.score_set else " ".join(wanted.title.split())
    if not title:
        raise PartRequestError(_("Bitte gib das Stück an."), f"{path}title")
    if wanted.score_set is None:
        check_text(f"{path}title", _("Der Titel"), title, MAX_TITLE, refuse=PartRequestError)
    instrument_id = wanted.instrument_id
    if instrument_id is not None and db.get(Instrument, instrument_id) is None:
        raise PartRequestError(_("Das Instrument gibt es nicht."), f"{path}instrument_id")
    try:
        tuning = parts.clean_tuning(wanted.tuning)
    except parts.PartError as error:
        raise PartRequestError(str(error), f"{path}tuning") from error
    try:
        part = parts.clean_part(wanted.part)
    except parts.PartError as error:
        raise PartRequestError(str(error), f"{path}part") from error
    if person.membership is not None and instrument_id is None:
        own = own_parts(person.membership)
        # A tuning or part that was typed stays; with it the matching instrument of the profile
        fitting = [each for each in own if not tuning or each.tuning == tuning]
        chosen = default_part(wanted.score_set, fitting or own)
        if chosen is not None:
            instrument_id = chosen.instrument_id
            tuning, part = tuning or chosen.tuning, part or chosen.part
    return PartRequest(
        group_id=group.id,
        membership=person.membership,
        person_name=person.name,
        score_set=wanted.score_set,
        title=title[:MAX_TITLE],
        instrument_id=instrument_id,
        tuning=tuning,
        part=part,
        created_by_id=user.id,
    )


def create(
    db: Session,
    group: Group,
    user: User,
    person: Person,
    wanted: Sequence[Wanted],
    reason: PartRequestReason,
    note: str | None = None,
    *,
    in_list: bool = True,
) -> list[PartRequest]:
    """Notes one or several parts a person needs.

    All of them are stored or none. The membership is locked, so two forms sent at once cannot
    pass the limit together.

    :param db: Database session.
    :param group: The group.
    :param user: Who enters them: the member or a Notenwart.
    :param person: Who needs them.
    :param wanted: The parts, at least one.
    :param reason: Why.
    :param note: Remark for the Notenwart, may be empty.
    :param in_list: Whether errors name the field of an item (``items.2.title``) or, for a form
        with one part, the plain field (``title``).
    :return: The new requests in the order given.
    :raises PartRequestError: Without a part, for bad input, for a part the member already waits
        for (``already_exists``) or too many at once (``limit_reached``).
    """
    if not wanted:
        raise PartRequestError(_("Bitte wähl mindestens ein Stück aus."), "items")
    check_count("items", len(wanted), MAX_WANTED, refuse=PartRequestError)
    note = (note or "").strip() or None
    check_text("note", _("Die Bemerkung"), note, MAX_NOTE, refuse=PartRequestError)
    requests = [
        _build(db, group, user, person, each, f"items.{place}." if in_list else "")
        for place, each in enumerate(wanted)
    ]
    if person.membership is not None:
        _check_limit(db, person.membership, len(requests))
    for request in requests:
        request.reason = reason
        request.note = note
        _store(db, request)
    return requests


def _check_limit(db: Session, membership: Membership, more: int) -> None:
    """Refuses more parts than a member may wait for at the same time.

    :param db: Database session; the membership stays locked until the commit.
    :param membership: The membership.
    :param more: Number of new requests.
    :raises PartRequestError: ``limit_reached``, or when the member just left.
    """
    locked = select(Membership.id).where(Membership.id == membership.id).with_for_update()
    if db.scalar(locked) is None:
        # Left the group a moment ago
        raise PartRequestError(_("Das Mitglied gibt es nicht."), "membership_id")
    waiting = db.scalar(
        select(func.count())
        .select_from(PartRequest)
        .where(PartRequest.membership_id == membership.id, PartRequest.status.in_(PENDING))
    )
    if (waiting or 0) + more > MAX_PENDING:
        raise PartRequestError(
            _("Es sind höchstens {max} offene Anfragen je Person möglich.").format(max=MAX_PENDING),
            api_code="limit_reached",
        )


def _store(db: Session, request: PartRequest) -> None:
    """Writes a new or changed request and names the part when the member waits for it already.

    :param db: Database session.
    :param request: The request.
    :raises PartRequestError: ``already_exists``, or for a score set deleted a moment ago; the
        caller rolls back.
    """
    piece = request.piece_title
    try:
        with db.begin_nested():
            db.add(request)
            db.flush()
    except IntegrityError as error:
        broken = getattr(getattr(error.orig, "diag", None), "constraint_name", None)
        if broken == "fk_part_requests_score_set_id_score_sets":
            raise PartRequestError(_("Den Notensatz gibt es nicht.")) from error
        if broken != "uq_part_requests_pending":
            raise
        raise PartRequestError(
            _("„{title}“ ist in dieser Stimme schon angefragt.").format(title=piece),
            api_code="already_exists",
        ) from error


def _status_condition(which: PartRequestFilter) -> list[ColumnElement[bool]]:
    """Translates a filter by status.

    :param which: The filter.
    :return: Conditions on ``PartRequest``.
    """
    if which == PartRequestFilter.ALL:
        return []
    if which == PartRequestFilter.PENDING:
        return [PartRequest.status.in_(PENDING)]
    return [PartRequest.status == PartRequestStatus(which.value)]


_PERSON = func.coalesce(User.display_name, PartRequest.person_name)
_TITLE = func.coalesce(Piece.title, PartRequest.title)
_ORDER = {
    PartRequestSort.PERSON: (func.lower(_PERSON), PartRequest.membership_id, func.lower(_TITLE)),
    PartRequestSort.PIECE: (func.lower(_TITLE), PartRequest.score_set_id, func.lower(_PERSON)),
}
# What a row of a list shows
_LOADED = (
    joinedload(PartRequest.membership).joinedload(Membership.user),
    joinedload(PartRequest.score_set).joinedload(ScoreSet.piece),
    joinedload(PartRequest.score_set).selectinload(ScoreSet.files).joinedload(ScoreFile.instrument),
    joinedload(PartRequest.instrument),
    joinedload(PartRequest.created_by),
)


def list_requests(
    db: Session,
    group: Group,
    *,
    which: PartRequestFilter = PartRequestFilter.PENDING,
    q: str = "",
    membership_id: uuid.UUID | None = None,
    score_set_id: uuid.UUID | None = None,
    sort: PartRequestSort = PartRequestSort.PERSON,
    limit: int | None = None,
    offset: int = 0,
) -> tuple[list[PartRequest], int]:
    """Lists the requests of a group for the Notenwart.

    :param db: Database session.
    :param group: The group.
    :param which: Filter by status.
    :param q: Only people or pieces whose name contains this text.
    :param membership_id: Only the requests of this member.
    :param score_set_id: Only requests for this score set.
    :param sort: By person and then piece, or the other way round.
    :param limit: Most rows, ``None`` for all.
    :param offset: Rows to skip.
    :return: The requests of the page and the number of all matching ones.
    """
    conditions = [PartRequest.group_id == group.id, *_status_condition(which)]
    if text := q.strip():
        conditions.append(
            or_(_PERSON.icontains(text, autoescape=True), _TITLE.icontains(text, autoescape=True))
        )
    if membership_id is not None:
        conditions.append(PartRequest.membership_id == membership_id)
    if score_set_id is not None:
        conditions.append(PartRequest.score_set_id == score_set_id)
    query = (
        select(PartRequest)
        .outerjoin(Membership, Membership.id == PartRequest.membership_id)
        .outerjoin(User, User.id == Membership.user_id)
        .outerjoin(ScoreSet, ScoreSet.id == PartRequest.score_set_id)
        .outerjoin(Piece, Piece.id == ScoreSet.piece_id)
        .where(*conditions)
    )
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(
        query.options(*_LOADED)
        .order_by(*_ORDER[sort], PartRequest.created_at, PartRequest.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return list(rows), total


def own_requests(
    db: Session,
    membership: Membership,
    *,
    pending: bool = False,
    limit: int | None = None,
    offset: int = 0,
) -> tuple[list[PartRequest], int]:
    """Lists what a member asked for or what was noted for them.

    :param db: Database session.
    :param membership: The membership.
    :param pending: Only what they still wait for.
    :param limit: Most rows, ``None`` for all.
    :param offset: Rows to skip.
    :return: What is ready first, then what is open, then what is done, each the latest first; and
        the number of all.
    """
    where = [PartRequest.membership_id == membership.id]
    if pending:
        where += _status_condition(PartRequestFilter.PENDING)
    total = db.scalar(select(func.count()).select_from(PartRequest).where(*where)) or 0
    rows = db.scalars(
        select(PartRequest)
        .where(*where)
        .options(*_LOADED)
        .order_by(
            (PartRequest.status == PartRequestStatus.READY).desc(),
            (PartRequest.status == PartRequestStatus.OPEN).desc(),
            PartRequest.status_at.desc(),
            PartRequest.id,
        )
        .limit(limit)
        .offset(offset)
    ).all()
    return list(rows), total


def open_requests(db: Session, group: Group, limit: int) -> tuple[list[PartRequest], int]:
    """Lists what the Notenwart has to do next, for the start pages.

    :param db: Database session.
    :param group: The group.
    :param limit: Most rows.
    :return: The open requests, the oldest first, and the number of all.
    """
    where = (PartRequest.group_id == group.id, PartRequest.status == PartRequestStatus.OPEN)
    total = db.scalar(select(func.count()).select_from(PartRequest).where(*where)) or 0
    if not total:
        return [], 0
    rows = db.scalars(
        select(PartRequest)
        .where(*where)
        .options(
            joinedload(PartRequest.membership).joinedload(Membership.user),
            joinedload(PartRequest.score_set).joinedload(ScoreSet.piece),
            joinedload(PartRequest.instrument),
        )
        .order_by(PartRequest.created_at, PartRequest.id)
        .limit(limit)
    ).all()
    return list(rows), total


def pending_sets(
    db: Session, membership: Membership, score_set_ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """Tells for which score sets a member waits for a part already.

    :param db: Database session.
    :param membership: The membership.
    :param score_set_ids: The score sets of a page.
    :return: Those with an open or ready request.
    """
    return set(
        db.scalars(
            select(PartRequest.score_set_id).where(
                PartRequest.membership_id == membership.id,
                PartRequest.score_set_id.in_(score_set_ids),
                PartRequest.status.in_(PENDING),
            )
        )
    )


def load(
    db: Session, group: Group, ids: Collection[uuid.UUID], *, lock: bool = False
) -> list[PartRequest]:
    """Loads requests of a group by id.

    :param db: Database session.
    :param group: The group.
    :param ids: The ids, each counts once.
    :param lock: Whether the rows stay locked until the commit.
    :return: The requests by person and piece.
    :raises PartRequestError: Without ids or for too many.
    :raises LookupError: When one is unknown or belongs to another group.
    """
    wanted = set(ids)
    if not wanted:
        raise PartRequestError(_("Bitte wähl mindestens eine Anfrage aus."), "ids")
    check_count("ids", len(wanted), MAX_IDS, refuse=PartRequestError)
    mine = (PartRequest.group_id == group.id, PartRequest.id.in_(wanted))
    if lock:
        db.scalars(
            select(PartRequest)
            .where(*mine)
            .order_by(PartRequest.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()
    found = db.scalars(select(PartRequest).where(*mine).options(*_LOADED)).all()
    if len(found) != len(wanted):
        raise LookupError("part request")
    return sorted(found, key=lambda each: (each.name.lower(), each.piece_title.lower(), each.id))


def set_status(
    db: Session,
    group: Group,
    ids: Collection[uuid.UUID],
    status: PartRequestStatus,
    answer: str | None = None,
) -> list[PartRequest]:
    """Moves requests to a state, with a word to the members.

    :param db: Database session.
    :param group: The group.
    :param ids: The requests.
    :param status: The new state; every other state may lead there.
    :param answer: What the member reads next to it, for example where the parts lie. It belongs
        to the state: without one an earlier answer goes. Needed to decline.
    :return: The changed requests by person and piece.
    :raises PartRequestError: Without ids, for a missing or long answer, or when a request comes
        back although the member asked for the same part anew (``already_exists``).
    :raises LookupError: When a request is unknown or belongs to another group.
    """
    answer = (answer or "").strip() or None
    check_text("answer", _("Die Nachricht"), answer, MAX_NOTE, refuse=PartRequestError)
    if status == PartRequestStatus.DECLINED and answer is None:
        raise PartRequestError(_("Bitte schreib dazu, warum es nicht geht."), "answer")
    requests = load(db, group, ids, lock=True)
    for request in requests:
        if request.status != status:
            request.status = status
            request.status_at = utc_now()
        request.answer = answer
        _store(db, request)
    return requests


def delete_request(db: Session, group: Group, request_id: uuid.UUID) -> None:
    """Deletes a request of the group, whatever its state.

    :param db: Database session.
    :param group: The group.
    :param request_id: The request.
    :raises LookupError: When it is unknown or belongs to another group.
    """
    (request,) = load(db, group, [request_id], lock=True)
    db.delete(request)
    db.flush()


def withdraw(db: Session, membership: Membership, request_id: uuid.UUID) -> None:
    """Takes back an own request while nobody worked on it.

    :param db: Database session.
    :param membership: The member who asks.
    :param request_id: The request.
    :raises LookupError: When it is unknown or not theirs.
    :raises PartRequestError: ``closed`` once it is ready, handed over or declined.
    """
    request = db.scalar(
        select(PartRequest)
        .where(PartRequest.id == request_id, PartRequest.membership_id == membership.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if request is None:
        raise LookupError("part request")
    if request.status != PartRequestStatus.OPEN:
        raise PartRequestError(
            _("Der Notenwart hat die Anfrage schon bearbeitet."), api_code="closed"
        )
    db.delete(request)
    db.flush()


def matching_files(request: PartRequest) -> list[ScoreFile]:
    """Finds the PDFs of the part a request asks for, with the rule of the member's own parts.

    :param request: The request.
    :return: The files in score order; none without score set or instrument.
    """
    if request.score_set is None or request.instrument_id is None:
        return []
    files = sorted(request.score_set.files, key=lambda each: each.sort_key)
    return [each for each in files if is_own_file(each, [request])]


def purge_finished(db: Session) -> int:
    """Deletes what was handed over or declined ``KEEP`` ago; commits.

    :param db: Database session.
    :return: Number of deleted requests.
    """
    deleted = db.execute(
        delete(PartRequest).where(
            PartRequest.status.not_in(PENDING), PartRequest.status_at < utc_now() - KEEP
        )
    ).rowcount
    db.commit()
    return deleted
