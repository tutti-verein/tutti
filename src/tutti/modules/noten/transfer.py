# SPDX-License-Identifier: AGPL-3.0-or-later
"""Score sets, setlists and their templates in the import of an account.

They are older than the modules: ``tutti.groups.account_export`` writes them into the group itself
(``score_sets``, ``setlists``, …), not below ``modules.noten`` like the other modules. The import
hands the whole group to ``import_scores``, the hook ``ModuleSpec.account_transfer``. The archive is
untrusted, so every value is checked like a form, and what does not fit is left out with a note.

Version 1 named tuned instruments like "Klarinette in B" and numbered parts; such names are split
into instrument and tuning (``tutti.parts.split_tuned_name``) the way migration 0046 did (#282).
"""

import hashlib
import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.config import Settings
from tutti.filestore import file_store
from tutti.groups.transfer_kinds import AccountTransfer, ArchiveReader, ImportedGroup, Objects
from tutti.i18n import N_, _
from tutti.models import (
    Group,
    Instrument,
    PartRequest,
    PartRequestReason,
    PartRequestStatus,
    Piece,
    ScoreFile,
    ScoreFileRole,
    ScoreSet,
    ScoreSetComment,
    ScoreSetLineupEntry,
    ScoreSetStatus,
    Setlist,
    SetlistEntry,
    SetlistEntryKind,
    SetlistKind,
    SetlistSortMode,
    SetlistStatus,
    SetlistTemplate,
    SetlistTemplateEntry,
    SetlistType,
)
from tutti.models.base import utc_now
from tutti.modules.noten.catalog.service import SCORE_SET_KIND, clean_tags
from tutti.modules.noten.scores.lineup import MAX_PART_COUNT, parts_from_count
from tutti.modules.noten.setlists.ordering import sort_entries
from tutti.modules.noten.setlists.recordings import safe_recordings
from tutti.modules.noten.setlists.references import REFERENCE_KIND as SETLIST_REFERENCE
from tutti.modules.noten.setlists.service import SetlistDetails, apply_details
from tutti.modules.noten.setlists.types import (
    SetlistTypeError,
    clean_name,
    setlist_types,
    type_by_name,
)
from tutti.musical_keys import MusicalKey, check_tempo, clean_time_signature
from tutti.parts import PartError, clean_part, clean_tuning, part_sort_key, split_tuned_name
from tutti.purchase import (
    PurchaseError,
    StoredReceipt,
    apply_purchase,
    clean_filename,
    parse_purchase,
    receipt_type,
    set_receipt,
)
from tutti.storage import receipt_key, score_file_key
from tutti.value_lists import shop_checker
from tutti.web_links import InvalidUrlError, clean_url


def import_scores(
    db: Session,
    settings: Settings,
    entry: ImportedGroup,
    objects: Objects,
    reader: ArchiveReader,
    notes: list[str],
) -> None:
    """Creates the score sets with their files, then the setlists and templates that name them.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param entry: The new group with all of its data in the export.
    :param objects: Gets the new ids of the score sets and setlists.
    :param reader: Reads the files of the archive.
    :param notes: Collects what could not be taken over.
    """
    group, data = entry.group, entry.data
    instruments = {i.name: i for i in db.scalars(select(Instrument))}
    set_ids: dict[str, uuid.UUID] = {}
    for set_data in data.get("score_sets", []):
        score_set = _import_score_set(db, settings, reader, group, set_data, instruments, notes)
        set_ids[str(set_data.get("id"))] = score_set.id
    types = _import_setlist_types(db, group, data.get("setlist_types"))
    setlist_ids = _import_setlists(db, group, data.get("setlists", []), set_ids, types)
    _import_setlist_templates(db, group, data.get("setlist_templates"), set_ids)
    _import_part_requests(db, group, data.get("part_requests"), set_ids, instruments)
    objects.update({(SCORE_SET_KIND, old): new for old, new in set_ids.items()})
    # Projects of the organisation refer to setlists by their id in the export (#451)
    objects.update({(SETLIST_REFERENCE.key, old): new for old, new in setlist_ids.items()})


def _when(value: str | None) -> datetime | None:
    """Parses an ISO timestamp.

    :param value: Text or ``None``.
    :return: The timestamp or ``None``.
    """
    return datetime.fromisoformat(value) if value else None


def _checked_tempo(value: object) -> int | None:
    """Checks an exported tempo, which must be a whole number in range.

    :param value: The value from ``export.json``.
    :return: The tempo.
    :raises ValueError: When it is no integer or out of range.
    """
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"not a tempo: {value!r}")
    return check_tempo(value)


def _checked_key(value: object) -> str | None:
    """Checks an exported key code such as ``Eb`` or ``F#m``.

    :param value: The value from ``export.json``.
    :return: The normalised code.
    :raises ValueError: When it is no known key.
    """
    if not isinstance(value, str):
        raise ValueError(f"not a key: {value!r}")
    return MusicalKey.from_code(value).code


def _checked_time_signature(value: object) -> str | None:
    """Checks an exported time signature such as ``6/8``.

    :param value: The value from ``export.json``.
    :return: The normalised time signature.
    :raises ValueError: When it is no valid time signature.
    """
    if not isinstance(value, str):
        raise ValueError(f"not a time signature: {value!r}")
    return clean_time_signature(value)


# Field, German name for notes and check of the musical fields of a piece (#388)
_MUSICAL_FIELDS = (
    ("tempo_bpm", N_("Tempo"), _checked_tempo),
    ("time_signature", N_("Taktart"), _checked_time_signature),
    ("musical_key", N_("Tonart"), _checked_key),
)


def musical_fields(piece_data: dict[str, Any], notes: list[str]) -> dict[str, Any]:
    """Checks tempo, time signature and key of an exported piece like the form does (#388).

    Exports before #388 have none of them; a value that does not pass is dropped with a note,
    the piece itself is still imported.

    :param piece_data: The piece as written by the export.
    :param notes: Collects what could not be taken over.
    :return: ``tempo_bpm``, ``time_signature`` and ``musical_key`` for the new piece.
    """
    title = piece_data.get("title") or _("Ohne Titel")
    values: dict[str, Any] = {}
    for name, label, check in _MUSICAL_FIELDS:
        value = piece_data.get(name)
        values[name] = None
        if value is None:
            continue
        try:
            values[name] = check(value)
        except ValueError:
            notes.append(
                _("{label} von „{title}“ ist ungültig und wurde übersprungen.").format(
                    label=_(label), title=title
                )
            )
    return values


def _import_score_set(
    db: Session,
    settings: Settings,
    reader: ArchiveReader,
    group: Group,
    set_data: dict[str, Any],
    instruments: dict[str, Instrument],
    notes: list[str],
) -> ScoreSet:
    """Creates one score set with its piece, lineup, comments and files.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param reader: Reads the files of the archive.
    :param group: Group the score set joins.
    :param set_data: The score set as written by the export.
    :param instruments: Instruments of this installation by name.
    :param notes: Collects what could not be taken over.
    :return: The new score set.
    """
    piece_data = set_data.get("piece") or {}
    piece = Piece(
        account_id=group.account_id,
        title=str(piece_data.get("title") or "Ohne Titel"),
        composer=piece_data.get("composer"),
        arranger=piece_data.get("arranger"),
        publisher=piece_data.get("publisher"),
        genre=piece_data.get("genre"),
        gema_work_number=piece_data.get("gema_work_number"),
        duration_seconds=piece_data.get("duration_seconds"),
        difficulty=piece_data.get("difficulty"),
        tags=clean_tags(str(tag) for tag in piece_data.get("tags") or []),
        **musical_fields(piece_data, notes),
    )
    score_set = ScoreSet(
        group_id=group.id,
        piece=piece,
        archive_number=set_data.get("archive_number"),
        storage_location=set_data.get("storage_location"),
        publisher_url=_link(set_data.get("publisher_url"), notes),
        recording_url=_link(set_data.get("recording_url"), notes),
        status=ScoreSetStatus(set_data.get("status", ScoreSetStatus.MISSING.value)),
    )
    db.add(score_set)
    db.flush()
    lines: dict[tuple[uuid.UUID, str], ScoreSetLineupEntry] = {}
    for entry in set_data.get("lineup", []):
        instrument, tuning = _instrument_of(entry.get("instrument"), instruments)
        if instrument is None:
            notes.append(
                _("Instrument „{name}“ gibt es hier nicht (Besetzung).").format(
                    name=entry.get("instrument")
                )
            )
            continue
        tuning = None if instrument.is_score else _clean(clean_tuning, entry.get("tuning"), tuning)
        if "parts" in entry:
            raw_parts = [str(part) for part in entry.get("parts") or []]
        else:
            raw_parts = parts_from_count(min(_count(entry.get("part_count")), MAX_PART_COUNT))
        parts = [] if instrument.is_score else _lineup_parts(raw_parts)
        key = (instrument.id, (tuning or "").lower())
        if key in lines:
            # Version 1 had "Trompete in B" and "Trompete in Bb"; both become one line, named
            # parts win over a line with one unnamed part, as in migration 0046
            merged = lines[key]
            merged.parts = _lineup_parts([*merged.parts, *parts])
            continue
        lines[key] = ScoreSetLineupEntry(
            score_set_id=score_set.id, instrument_id=instrument.id, tuning=tuning, parts=parts
        )
    db.add_all(lines.values())
    for body in set_data.get("comments", []):
        db.add(ScoreSetComment(score_set_id=score_set.id, body=str(body)))
    _import_purchase(db, settings, reader, group, score_set, set_data, notes)
    seen: set[str] = set()
    for file_data in set_data.get("files", []):
        path = str(file_data.get("path") or "")
        sha256 = str(file_data.get("sha256") or "")
        if sha256 in seen:
            notes.append(_("Datei übersprungen: {path}").format(path=path or _("fehlt im Export")))
            continue
        content = reader.read(path)
        if content is None:
            continue
        if not content.startswith(b"%PDF-"):
            notes.append(_("Kein PDF: {path}").format(path=path))
            continue
        if hashlib.sha256(content).hexdigest() != sha256:
            notes.append(_("Prüfsumme stimmt nicht: {path}").format(path=path))
            continue
        seen.add(sha256)
        stored_name = f"{uuid.uuid4()}.pdf"
        file_store(settings).write_bytes(
            score_file_key(group.id, score_set.id, stored_name), content
        )
        instrument, name_tuning = _instrument_of(file_data.get("instrument"), instruments)
        if file_data.get("instrument") and instrument is None:
            notes.append(
                _("Instrument „{name}“ gibt es hier nicht ({path}).").format(
                    name=file_data["instrument"], path=path
                )
            )
        role = ScoreFileRole(file_data.get("role", ScoreFileRole.OTHER.value))
        if role == ScoreFileRole.PART and instrument is None:
            # A part belongs to an instrument; without one it is kept as an "other" file
            role = ScoreFileRole.OTHER
        is_part = instrument is not None and not instrument.is_score
        raw_part = file_data["part"] if "part" in file_data else file_data.get("part_number")
        db.add(
            ScoreFile(
                score_set_id=score_set.id,
                role=role,
                instrument_id=instrument.id if instrument else None,
                tuning=_clean(clean_tuning, file_data.get("tuning"), name_tuning)
                if is_part
                else None,
                part=_clean(clean_part, raw_part) if is_part else None,
                stored_name=stored_name,
                sha256=sha256,
                size_bytes=len(content),
                page_count=int(file_data.get("page_count", 1)),
            )
        )
    return score_set


def _instrument_of(
    name: object, instruments: dict[str, Instrument]
) -> tuple[Instrument | None, str | None]:
    """Finds the instrument of an exported name, splitting a tuned name of version 1.

    :param name: Instrument name from the export.
    :param instruments: Instruments of this installation by name.
    :return: The instrument (``None`` when unknown) and the tuning the name held.
    """
    if not name:
        return None, None
    instrument = instruments.get(str(name))
    if instrument is not None:
        return instrument, None
    split = split_tuned_name(str(name))
    if split is None:
        return None, None
    return instruments.get(split[0]), split[1]


def _clean(check, value: object, fallback: str | None = None) -> str | None:
    """Checks a tuning or part from the export, dropping what does not fit.

    :param check: ``clean_tuning`` or ``clean_part``.
    :param value: Value from the export.
    :param fallback: Value used when the export has none.
    :return: The checked value, ``None`` for an empty or too long one.
    """
    if value in (None, ""):
        value = fallback
    if value is not None and not isinstance(value, str | int):
        return None
    try:
        return check(str(value) if value is not None else None)
    except PartError:
        return None


def _link(value: object, notes: list[str]) -> str | None:
    """Checks a link of a score set from the export (#530), dropping one that is no web address.

    :param value: Value from the export; exports from before #530 have none.
    :param notes: Notes of the import, a dropped link is named there.
    :return: The checked address, ``None`` when it is empty or was dropped.
    """
    if value in (None, ""):
        return None
    try:
        if not isinstance(value, str):
            raise InvalidUrlError(str(value))
        return clean_url(value)
    except InvalidUrlError:
        notes.append(
            _("Link übersprungen, keine Webadresse: {value}").format(value=str(value)[:80])
        )
        return None


def _count(value: object) -> int:
    """Reads the part count of a version 1 lineup line.

    :param value: Value from the export.
    :return: The count, 1 for anything that is not a positive whole number.
    """
    try:
        return max(1, int(value))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 1


def _lineup_parts(raw: list[str]) -> list[str]:
    """Checks the parts of an exported lineup line like ``set_lineup`` does.

    :param raw: Designations from the export.
    :return: Each part once, in part order, at most 99; ``[]`` for one part.
    """
    parts: list[str] = []
    for value in raw:
        part = _clean(clean_part, value)
        if part is not None and part.lower() not in {p.lower() for p in parts}:
            parts.append(part)
    parts = sorted(parts, key=part_sort_key)[:MAX_PART_COUNT]
    return [] if parts == ["1"] else parts


def _import_purchase(
    db: Session,
    settings: Settings,
    reader: ArchiveReader,
    group: Group,
    score_set: ScoreSet,
    set_data: dict[str, Any],
    notes: list[str],
) -> None:
    """Takes over the purchase data of a score set and its receipt.

    Values are checked like a form; a receipt only counts when its content is a PDF, JPEG or PNG.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param reader: Reads the files of the archive.
    :param group: Group of the score set.
    :param score_set: The new score set.
    :param set_data: The score set as written by the export.
    :param notes: Collects what could not be taken over.
    """
    data = set_data.get("purchase") or {}
    try:
        values = parse_purchase(
            data.get("purchase_date"),
            data.get("purchase_shop"),
            data.get("invoice_number"),
            str(data["purchase_cost"]) if data.get("purchase_cost") is not None else None,
            shop_checker(db, group.id, extend=True),
        )
    except PurchaseError as error:
        notes.append(
            _("Kaufdaten übersprungen ({number}): {error}").format(
                number=score_set.archive_number or _("ohne Nummer"), error=error
            )
        )
        values = None
    if values is not None:
        apply_purchase(score_set, values)
    receipt = data.get("receipt") or {}
    path = str(receipt.get("path") or "")
    if not path:
        return
    content = reader.read_receipt(path)
    if content is None:
        return
    try:
        content_type, suffix = receipt_type(content[:16])
    except PurchaseError:
        notes.append(_("Beleg ist kein PDF, JPEG oder PNG: {path}").format(path=path))
        return
    stored_name = f"{uuid.uuid4()}{suffix}"
    file_store(settings).write_bytes(receipt_key(group.id, score_set.id, stored_name), content)
    set_receipt(
        score_set,
        StoredReceipt(
            stored_name=stored_name,
            filename=clean_filename(receipt.get("filename"), suffix),
            content_type=content_type,
            size_bytes=len(content),
        ),
    )


# Positions of the types the occasions of exports before #853 become
LEGACY_KIND_POSITIONS = {"concert": 0, "rehearsal": 1, "parade": 2}


def _import_setlist_types(db: Session, group: Group, names: Any) -> list[SetlistType]:
    """Creates the setlist types of an export (#853) in their order.

    :param db: Database session.
    :param group: Group the types join.
    :param names: Names as written under ``setlist_types``; exports from before have none, the
        group then gets the default types.
    :return: The types of the group in their order, never empty.
    """
    if not isinstance(names, list) or not names:
        return setlist_types(db, group)
    types: list[SetlistType] = []
    for name in names:
        try:
            cleaned = clean_name(str(name))
        except SetlistTypeError:
            continue
        if type_by_name(types, cleaned) is None:
            types.append(SetlistType(group_id=group.id, name=cleaned, position=len(types)))
    if not types:
        return setlist_types(db, group)
    db.add_all(types)
    db.flush()
    return types


def _setlist_type_of(
    db: Session, group: Group, types: list[SetlistType], setlist_data: dict[str, Any]
) -> SetlistType:
    """Finds the type of an event setlist of an export.

    :param db: Database session.
    :param group: Group the setlist joins.
    :param types: Types of the group, as ``_import_setlist_types`` returned them.
    :param setlist_data: Setlist as written by the export; ``type`` names the type, the kinds
        ``concert``, ``rehearsal`` and ``parade`` of older exports map to the first three types.
    :return: The type; a name the group does not have is created, an unknown one falls back to
        the first type.
    """
    name = setlist_data.get("type")
    if isinstance(name, str):
        found = type_by_name(types, name)
        if found is not None:
            return found
        try:
            cleaned = clean_name(name)
        except SetlistTypeError:
            return types[0]
        created = SetlistType(group_id=group.id, name=cleaned, position=len(types))
        db.add(created)
        db.flush()
        types.append(created)
        return created
    position = LEGACY_KIND_POSITIONS.get(str(setlist_data.get("kind")), 0)
    return types[position] if position < len(types) else types[0]


def _import_setlists(
    db: Session,
    group: Group,
    setlists: list[dict[str, Any]],
    set_ids: dict[str, uuid.UUID],
    types: list[SetlistType] | None = None,
) -> dict[str, uuid.UUID]:
    """Creates the setlists of a group, pointing their entries at the new score sets.

    :param db: Database session.
    :param group: Group the setlists join.
    :param setlists: Setlists as written by the export.
    :param set_ids: New score set ids by the id in the export.
    :param types: Setlist types of the group, see ``_import_setlist_types``; the group's own
        (the defaults for a group without any) when left out.
    :return: New setlist ids by the id in the export; exports before #451 carry none.
    """
    found: dict[str, uuid.UUID] = {}
    types = setlist_types(db, group) if types is None else types
    for setlist_data in setlists:
        event_date = setlist_data.get("event_date")
        # Exports before #853 name the occasion as the kind: concert, rehearsal or parade
        raw_kind = str(setlist_data.get("kind", SetlistKind.EVENT.value))
        kind = SetlistKind.EVENT if raw_kind in LEGACY_KIND_POSITIONS else SetlistKind(raw_kind)
        setlist = Setlist(group_id=group.id)
        # The same rules as in the app: a folder has no date and is never played, only a folder
        # sorts alphabetically. Exports from before #408 have no sort mode and no entry dates.
        apply_details(
            setlist,
            SetlistDetails(
                name=str(setlist_data.get("name") or "").strip() or "Setlist",
                kind=kind,
                type=(
                    None
                    if kind == SetlistKind.REPERTOIRE
                    else _setlist_type_of(db, group, types, setlist_data)
                ),
                event_date=date.fromisoformat(event_date) if event_date else None,
                location=setlist_data.get("location"),
                sort_mode=SetlistSortMode(
                    setlist_data.get("sort_mode", SetlistSortMode.MANUAL.value)
                ),
            ),
        )
        if kind != SetlistKind.REPERTOIRE:
            setlist.status = SetlistStatus(setlist_data.get("status", SetlistStatus.PLANNED.value))
            setlist.played_at = _when(setlist_data.get("played_at"))
            setlist.played_snapshot = setlist_data.get("played_snapshot")
        # Since #778; exports from before have none, broken lines are dropped
        setlist.recordings = safe_recordings(setlist_data.get("recordings"))
        setlist.share_show_recordings = setlist_data.get("share_show_recordings") is True
        db.add(setlist)
        db.flush()
        listed: set[uuid.UUID] = set()
        # Counted anew: exports from before #1083 can hold the same position twice
        entries = sorted(
            setlist_data.get("entries", []), key=lambda entry: int(entry.get("position", 0))
        )
        for position, entry in enumerate(entries):
            entry_kind = SetlistEntryKind(entry.get("kind", SetlistEntryKind.HEADING.value))
            score_set_id = set_ids.get(str(entry.get("score_set")))
            if entry_kind == SetlistEntryKind.PIECE and score_set_id is None:
                continue
            if kind == SetlistKind.REPERTOIRE and score_set_id is not None:
                # A folder lists each score set once; a second line is dropped
                if score_set_id in listed:
                    continue
                listed.add(score_set_id)
            db.add(
                SetlistEntry(
                    group_id=group.id,
                    setlist_id=setlist.id,
                    position=position,
                    kind=entry_kind,
                    score_set_id=score_set_id,
                    text=entry.get("text"),
                    added_at=_when(entry.get("added_at")) or setlist.created_at,
                )
            )
        if setlist.sort_mode == SetlistSortMode.ALPHABETICAL:
            db.flush()
            db.refresh(setlist, ["entries"])
            sort_entries(setlist)
        if setlist_data.get("id") is not None:
            found[str(setlist_data["id"])] = setlist.id
    return found


def _import_setlist_templates(
    db: Session, group: Group, templates: Any, set_ids: dict[str, uuid.UUID]
) -> None:
    """Creates the setlist and folder templates of a group (#854).

    Exports from before have none. A line whose score set is not in the import keeps its title and
    loses the score set, like a template whose score set was deleted. A name that is empty, too
    long or taken for the kind is skipped.

    :param db: Database session.
    :param group: Group the templates join.
    :param templates: Templates as written under ``setlist_templates``.
    :param set_ids: New score set ids by the id in the export.
    """
    if not isinstance(templates, list):
        return
    taken: set[tuple[SetlistKind, str]] = set()
    for data in templates:
        try:
            kind = SetlistKind(str(data.get("kind")))
            name = clean_name(str(data.get("name") or ""))
        except (ValueError, AttributeError, SetlistTypeError):
            continue
        if (kind, name.lower()) in taken:
            continue
        taken.add((kind, name.lower()))
        template = SetlistTemplate(group_id=group.id, kind=kind, name=name)
        seen: set[uuid.UUID] = set()
        for entry in data.get("entries") or []:
            entry_kind = SetlistEntryKind(entry.get("kind", SetlistEntryKind.HEADING.value))
            score_set_id = set_ids.get(str(entry.get("score_set")))
            if entry_kind == SetlistEntryKind.HEADING:
                score_set_id = None
            elif score_set_id is not None:
                if kind == SetlistKind.REPERTOIRE and score_set_id in seen:
                    continue
                seen.add(score_set_id)
            template.entries.append(
                SetlistTemplateEntry(
                    group_id=group.id,
                    position=int(entry.get("position", len(template.entries))),
                    kind=entry_kind,
                    score_set_id=score_set_id,
                    title=entry.get("title"),
                    text=entry.get("text"),
                )
            )
        db.add(template)
    db.flush()


def _import_part_requests(
    db: Session,
    group: Group,
    requests: Any,
    set_ids: dict[str, uuid.UUID],
    instruments: dict[str, Instrument],
) -> None:
    """Creates the requests for printed parts of a group (#1467).

    Exports from before have none. The members of the export do not exist here, so every request
    is for a name. One without name, title or known state is skipped; an unknown score set or
    instrument stays empty.

    :param db: Database session.
    :param group: Group the requests join.
    :param requests: Requests as written under ``part_requests``.
    :param set_ids: New score set ids by the id in the export.
    :param instruments: Instruments of this installation by name.
    """
    if not isinstance(requests, list):
        return
    for data in requests:
        try:
            person, title = str(data.get("person") or ""), str(data.get("title") or "")
            reason = PartRequestReason(str(data.get("reason")))
            status = PartRequestStatus(str(data.get("status")))
            created_at = _when(data.get("created_at")) or utc_now()
            status_at = _when(data.get("status_at")) or created_at
        except (ValueError, AttributeError, TypeError):
            continue
        if not person.strip() or not title.strip():
            continue
        instrument, tuning = _instrument_of(data.get("instrument"), instruments)
        db.add(
            PartRequest(
                group_id=group.id,
                person_name=person[:200],
                score_set_id=set_ids.get(str(data.get("score_set"))),
                title=title[:300],
                instrument_id=instrument.id if instrument else None,
                tuning=_clean(clean_tuning, data.get("tuning"), tuning),
                part=_clean(clean_part, data.get("part")),
                reason=reason,
                note=str(data["note"])[:500] if data.get("note") else None,
                status=status,
                answer=str(data["answer"])[:500] if data.get("answer") else None,
                created_at=created_at,
                status_at=status_at,
            )
        )
    db.flush()


# Score sets and files are one step: the notes of a score set stay together, and the setlists after
# them need the score sets
ACCOUNT_TRANSFER = AccountTransfer(import_files=import_scores)
