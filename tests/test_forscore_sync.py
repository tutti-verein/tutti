# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the comparison of a forScore backup or setlist with the stock (#391): the service.

The files are built with ``tutti.seed.samples`` (invented pieces and groups), never real exports.
Routes and API are tested in ``test_forscore_sync_routes.py``.
"""

import base64
import json
import uuid
import zlib

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import make_group, make_score_set
from tutti.fingerprint import fingerprint
from tutti.forscore import encode_key
from tutti.models import Group, Piece, ScoreSet, Setlist, SetlistEntryKind, SetlistStatus
from tutti.modules.noten.forscore_sync.service import (
    FIELDS,
    MISSING_PREFIX,
    UNMATCHED_PREFIX,
    Decision,
    Selection,
    analyze,
    apply_sync,
    check_selection,
    default_selection,
    work_key,
)
from tutti.modules.noten.forscore_sync.source import (
    MAX_CONTAINERS,
    MAX_ENCODED_BYTES,
    MAX_FILES,
    MAX_ITEMS,
    MAX_JSON_BYTES,
    MAX_TOTAL_ITEMS,
    SOURCE_BROKEN,
    SOURCE_TOO_LARGE,
    Source,
    SyncFileError,
    decode_seen,
    encode_seen,
    read_source,
)
from tutti.musical_keys import MusicalKey
from tutti.seed.samples import forscore_backup, forscore_export, part_pdf

LIMIT = 50 * 1024 * 1024
STADT = "Stadtkapelle Beispielstadt"
BRASS = "Brassband Musterhausen"


def line(title: str, path: str = "", **extra: object) -> dict:
    """Builds one setlist line.

    :param title: Title of the line.
    :param path: PDF name, empty for a separator.
    :param extra: More fields such as ``Placeholder``.
    :return: The dictionary.
    """
    return {"Title": title, "FilePath": path, "Identifier": f"id-{title}", **extra}


def backup() -> bytes:
    """Builds a backup with two parts of one march, a waltz and a piece of another library.

    :return: The ``.4sb`` bytes.
    """
    files = {
        "Marsch Horn 1.pdf": {
            "title": "Beispielmarsch Horn 1",
            "composer": "Anna Muster arr. Ben Beispiel",
            "labels": "Horn",
            "libraries": STADT,
            "bpm": 116,
            "signature": "2/4",
            "key": encode_key(MusicalKey.from_code("Eb")),
            "keywords": "Marsch, Frühjahr",
        },
        "Marsch Trompete 2.pdf": {
            "title": "Beispielmarsch Trompete 2",
            "labels": "Trompete",
            "libraries": STADT,
            "bpm": 116,
            "difficulty": 2,
        },
        "Walzer.pdf": {"title": "Abendwalzer", "libraries": STADT, "genre": "Walzer"},
        "Brass.pdf": {"title": "Musterhausener Polka", "libraries": BRASS, "bpm": 132},
    }
    setlists = {
        "Frühjahrskonzert": (
            STADT,
            [
                line("Teil 1", Placeholder=1),
                line("Beispielmarsch Horn 1", "Marsch Horn 1.pdf"),
                line("Beispielmarsch Trompete 2", "Marsch Trompete 2.pdf"),
                line("Abendwalzer", "Walzer.pdf"),
            ],
        ),
        "Brass": (BRASS, [line("Musterhausener Polka", "Brass.pdf")]),
    }
    return forscore_backup(files, setlists)


@pytest.fixture
def group(db_session: Session) -> Group:
    """A group with the march (empty fields) and the waltz (genre set) in its stock.

    :param db_session: Database session.
    :return: The group.
    """
    group = make_group(db_session, "beispiel", name=STADT)
    make_score_set(db_session, group, "Beispielmarsch", composer="Anna Muster")
    make_score_set(db_session, group, "Abendwalzer", genre="Konzertwalzer")
    return group


def source() -> Source:
    """Reads the backup of ``backup``.

    :return: The source.
    """
    return read_source("forscore.4sb", backup(), LIMIT)


def score_set_of(db: Session, group: Group, title: str) -> ScoreSet:
    """Loads the score set of a piece.

    :param db: Database session.
    :param group: Its group.
    :param title: Title of the piece.
    :return: The score set.
    """
    return db.scalars(
        select(ScoreSet).join(Piece).where(ScoreSet.group_id == group.id, Piece.title == title)
    ).one()


def test_read_backup_keeps_fields_and_setlists() -> None:
    """A backup becomes PDFs with checked fields and setlists with their library."""
    read = source()
    assert read.kind == "backup"
    assert read.libraries == (BRASS, STADT)
    assert [s.name for s in read.setlists] == ["Frühjahrskonzert", "Brass"]
    assert read.setlists[0].items[0].heading is True
    march = next(f for f in read.files if f["file_path"] == "Marsch Horn 1.pdf")
    assert march["musical_key"] == "Eb"
    assert march["arranger"] == "Ben Beispiel"


def test_source_survives_the_form_and_the_api() -> None:
    """Encoding for the hidden field and JSON for the API give back the same source."""
    read = source()
    assert Source.decode(read.encode()) == read
    assert Source.from_json(read.to_json()) == read


@pytest.mark.parametrize("packed", ["", "kein base64!", "eJzLSM3JyQcABiwCFQ=="])
def test_broken_hidden_field_is_refused(packed: str) -> None:
    """A tampered or empty hidden field is refused with a German message."""
    with pytest.raises(SyncFileError, match=SOURCE_BROKEN):
        Source.decode(packed)


def test_source_json_is_checked_again() -> None:
    """Values a client sends are checked like the file: wrong types are dropped."""
    raw = {
        "kind": "backup",
        "files": [
            {"file_path": "a.pdf", "title": "Marsch", "tempo_bpm": "schnell", "musical_key": "X"},
            {"file_path": "b.pdf", "title": " "},
        ],
        "setlists": [],
    }
    read = Source.from_json(raw)
    assert [f["file_path"] for f in read.files] == ["a.pdf"]
    assert read.files[0]["tempo_bpm"] is None
    assert read.files[0]["musical_key"] is None


def test_too_many_files_are_refused() -> None:
    """More PDFs than ``MAX_FILES`` are refused instead of filling the form."""
    raw = {"kind": "backup", "files": [{"title": "x", "file_path": "x"}] * (MAX_FILES + 1)}
    with pytest.raises(SyncFileError):
        Source.from_json({**raw, "setlists": []})


def test_other_files_are_refused() -> None:
    """A PDF or any other file is no forScore file."""
    with pytest.raises(SyncFileError, match="keine forScore-Datei"):
        read_source("noten.pdf", part_pdf("Horn", "Marsch"), LIMIT)


def test_default_selection_takes_the_library_named_like_the_group() -> None:
    """The library with the group's name is chosen; no setlist of a backup yet."""
    assert default_selection(source(), "Stadtkapelle Beispielstadt") == Selection(STADT, ())


def test_check_selection_refuses_foreign_library_and_setlist() -> None:
    """A library the file lacks or a setlist of another library are refused."""
    read = source()
    with pytest.raises(SyncFileError, match="Bibliothek"):
        check_selection(read, Selection("Gibt es nicht"))
    with pytest.raises(SyncFileError, match="Setlist"):
        check_selection(read, Selection(STADT, (1,)))
    assert check_selection(read, Selection(STADT, (0, 0))) == Selection(STADT, (0,))


def test_analyze_merges_parts_and_matches_the_stock(db_session: Session, group: Group) -> None:
    """Parts of one piece become one work, found in the stock; other libraries are left out."""
    report = analyze(db_session, group, source(), Selection(STADT, ()))
    titles = {work.title: work for work in report.works}
    assert set(titles) == {"Beispielmarsch", "Abendwalzer"}
    march = titles["Beispielmarsch"]
    assert march.files == 2
    assert sorted(march.parts) == ["Horn 1", "Trompete 2"]
    assert march.status == "matched"
    assert march.score_set_id == score_set_of(db_session, group, "Beispielmarsch").id
    fills = {change.field: change.forscore for change in march.applied}
    assert fills == {
        "arranger": "Ben Beispiel",
        "difficulty": "mittel",
        "musical_key": "Es-Dur",
        "time_signature": "2/4",
        "tempo_bpm": "116 BPM",
        "tags": "Frühjahr, Marsch",
    }


def test_differing_values_are_kept_unless_taken(db_session: Session, group: Group) -> None:
    """A differing value stays by default, the decision or ``prefer_forscore`` take forScore's."""
    read, selection = source(), Selection(STADT, ())
    waltz = next(
        w for w in analyze(db_session, group, read, selection).works if w.title == "Abendwalzer"
    )
    assert [(c.field, c.action, c.current) for c in waltz.changes] == [
        ("genre", "keep", "Konzertwalzer")
    ]
    decision = Decision(take=frozenset({"genre"}))
    report = analyze(db_session, group, read, selection, {waltz.key: decision})
    assert [c.action for w in report.works if w.key == waltz.key for c in w.changes] == ["take"]
    report = analyze(db_session, group, read, selection, prefer_forscore=True)
    assert [c.action for w in report.works if w.key == waltz.key for c in w.changes] == ["take"]


@pytest.mark.parametrize("prefer", [False, True])
def test_values_changed_since_the_report_stay(
    db_session: Session, group: Group, prefer: bool
) -> None:
    """With what the report saw, a value somebody entered, changed or cleared since is kept."""
    read, selection = source(), Selection(STADT, ())
    before = analyze(db_session, group, read, selection)
    waltz = next(work for work in before.works if work.title == "Abendwalzer")
    decisions = {waltz.key: Decision(take=frozenset({"genre"}))}
    march = score_set_of(db_session, group, "Beispielmarsch").piece
    march.tempo_bpm, march.arranger = 96, "Carl Probe"
    score_set_of(db_session, group, "Abendwalzer").piece.genre = None
    db_session.commit()

    report = analyze(db_session, group, read, selection, decisions, prefer, seen=before.seen)
    assert {(work.title, change.field) for work, change in report.changed_since} == {
        ("Beispielmarsch", "tempo_bpm"),
        ("Beispielmarsch", "arranger"),
        ("Abendwalzer", "genre"),
    }
    apply_sync(db_session, group, report)
    db_session.commit()
    assert (march.tempo_bpm, march.arranger) == (96, "Carl Probe")
    assert score_set_of(db_session, group, "Abendwalzer").piece.genre is None
    # What nobody touched is filled as planned
    assert march.time_signature == "2/4"

    again = analyze(db_session, group, read, selection, decisions, prefer)
    assert again.changed_since == []


@pytest.mark.parametrize("touched", [False, True])
@pytest.mark.parametrize("step", ["match", "setlist"])
def test_a_field_not_compared_before_counts_as_seen(
    db_session: Session, group: Group, step: str, touched: bool
) -> None:
    """A choice made after the report decides about it too, unless somebody did change it."""
    march = score_set_of(db_session, group, "Beispielmarsch")
    march.piece.genre = "Tanz"
    db_session.commit()
    files = {
        # Knows no genre
        "Marsch.pdf": {"title": "Beispielmarsch", "composer": "Anna Muster", "bpm": 116},
        "Walzer.pdf": {"title": "Fremder Titel", "composer": "Eva Probe", "genre": "Walzer"},
    }
    libraries = {"Marsch.pdf": STADT, "Walzer.pdf": STADT if step == "match" else "Andere"}
    for path, name in libraries.items():
        files[path]["libraries"] = name
    lines = [line("Fremder Titel", "Walzer.pdf")]
    read = read_source("forscore.4sb", forscore_backup(files, {"Konzert": (STADT, lines)}), LIMIT)
    before = analyze(db_session, group, read, Selection(STADT, ()))
    whole = analyze(db_session, group, read, Selection(STADT, (0,)))
    other = next(work for work in whole.works if work.title == "Fremder Titel")

    if touched:
        march.piece.genre = "Samba"
        db_session.commit()
    chosen = Selection(STADT, () if step == "match" else (0,))
    decisions = {other.key: Decision(score_set_id=march.id, chosen=True)}
    report = analyze(db_session, group, read, chosen, decisions, True, seen=before.seen)

    assert [change.field for _work, change in report.changed_since] == ["genre"] * touched
    apply_sync(db_session, group, report)
    genre = score_set_of(db_session, group, "Beispielmarsch").piece.genre
    assert genre == ("Samba" if touched else "Walzer")


def test_the_state_of_the_largest_file_fits_into_the_form() -> None:
    """A file at the limit, each PDF another score set with a value in every field."""
    seen = {
        uuid.uuid4(): {name: fingerprint([number, name]) for name in FIELDS}
        for number in range(MAX_FILES)
    }
    assert decode_seen(encode_seen(seen)) == seen


def test_a_value_changed_to_the_one_of_forscore_is_nothing_to_report(
    db_session: Session, group: Group
) -> None:
    """Both sides have the same value then."""
    read, selection = source(), Selection(STADT, ())
    before = analyze(db_session, group, read, selection)
    score_set_of(db_session, group, "Beispielmarsch").piece.tempo_bpm = 116
    db_session.commit()
    report = analyze(db_session, group, read, selection, prefer_forscore=True, seen=before.seen)
    assert report.changed_since == []


@pytest.mark.parametrize(
    "exported",
    ["Ben Beispiel / Carl Probe", "Ben Beispiel & Carl Probe", "ben beispiel, carl probe"],
)
def test_arrangers_compare_without_their_separator(
    db_session: Session, group: Group, exported: str
) -> None:
    """Tutti's "A, B" comes back from forScore as "A / B" and is no change (#401)."""
    piece = score_set_of(db_session, group, "Beispielmarsch").piece
    piece.arranger = "Ben Beispiel, Carl Probe"
    db_session.flush()
    files = {
        "Marsch.pdf": {
            "title": "Beispielmarsch",
            "composer": f"Anna Muster arr. {exported}",
            "libraries": STADT,
        }
    }
    read = read_source("forscore.4sb", forscore_backup(files, {}), LIMIT)
    (march,) = [w for w in analyze(db_session, group, read, Selection(STADT, ())).works]
    assert march.status == "matched"
    assert [change.field for change in march.changes] == []


def test_other_arrangers_are_a_change(db_session: Session, group: Group) -> None:
    """Different people stay a difference, whatever separates them."""
    piece = score_set_of(db_session, group, "Beispielmarsch").piece
    piece.arranger = "Ben Beispiel, Carl Probe"
    db_session.flush()
    files = {
        "Marsch.pdf": {
            "title": "Beispielmarsch",
            "composer": "Anna Muster arr. Ben Beispiel / Dora Test",
            "libraries": STADT,
        }
    }
    read = read_source("forscore.4sb", forscore_backup(files, {}), LIMIT)
    (march,) = [w for w in analyze(db_session, group, read, Selection(STADT, ())).works]
    assert [(c.field, c.action) for c in march.changes] == [("arranger", "keep")]


def test_apply_writes_values_and_creates_draft_setlists(db_session: Session, group: Group) -> None:
    """Confirming fills the piece and creates the setlist with heading and score sets."""
    read = source()
    report = analyze(db_session, group, read, Selection(STADT, (0,)))
    result = apply_sync(db_session, group, report)
    db_session.commit()
    march = score_set_of(db_session, group, "Beispielmarsch").piece
    assert (march.tempo_bpm, march.musical_key, march.arranger) == (116, "Eb", "Ben Beispiel")
    assert result.pieces == 1
    assert score_set_of(db_session, group, "Abendwalzer").piece.genre == "Konzertwalzer"
    (setlist,) = result.setlists
    assert setlist.status == SetlistStatus.PLANNED
    lines = [(e.kind, e.text) for e in sorted(setlist.entries, key=lambda e: e.position)]
    # The two parts of the march in a row are one line
    assert lines == [
        (SetlistEntryKind.HEADING, "Teil 1"),
        (SetlistEntryKind.PIECE, None),
        (SetlistEntryKind.PIECE, None),
    ]


def test_piece_without_score_set_becomes_a_hint_line(db_session: Session) -> None:
    """A work that is not in the stock is listed and becomes a hint line, nothing is created."""
    group = make_group(db_session, "leer", name="Leer")
    read = read_source(
        "Konzert.4ss",
        forscore_export([line("Unbekannter Marsch", "u.pdf")], []),
        LIMIT,
    )
    report = analyze(db_session, group, read, default_selection(read, group.name))
    assert [w.status for w in report.works] == ["missing"]
    apply_sync(db_session, group, report)
    setlist = db_session.scalars(select(Setlist).where(Setlist.group_id == group.id)).one()
    assert setlist.name == "Konzert"
    assert [e.text for e in setlist.entries] == [f"{MISSING_PREFIX}Unbekannter Marsch"]
    assert db_session.scalar(select(ScoreSet).where(ScoreSet.group_id == group.id)) is None


def test_close_titles_are_offered_not_taken(db_session: Session) -> None:
    """Two score sets of the same title are offered; the user's choice is taken."""
    group = make_group(db_session, "zwei", name="Zwei")
    first = make_score_set(db_session, group, "Beispielmarsch", archive_number="1")
    make_score_set(db_session, group, "Beispielmarsch", archive_number="2")
    read = read_source(
        "x.4sb", forscore_backup({"m.pdf": {"title": "Beispielmarsch", "bpm": 120}}, {}), LIMIT
    )
    (work,) = analyze(db_session, group, read, Selection()).works
    assert work.status == "uncertain"
    assert len(work.candidates) == 2
    chosen = {work.key: Decision(chosen=True, score_set_id=first.id)}
    (work,) = analyze(db_session, group, read, Selection(), chosen).works
    assert work.score_set_id == first.id


def test_choice_of_a_foreign_score_set_is_refused(db_session: Session, group: Group) -> None:
    """A score set of another group cannot be chosen."""
    other = make_group(db_session, "andere", name="Andere")
    foreign = make_score_set(db_session, other, "Beispielmarsch")
    key = work_key("Beispielmarsch", "Anna Muster")
    with pytest.raises(SyncFileError, match="gehört nicht"):
        analyze(
            db_session,
            group,
            source(),
            Selection(STADT, ()),
            {key: Decision(chosen=True, score_set_id=foreign.id)},
        )


def test_reference_piece_is_copied_not_changed(db_session: Session) -> None:
    """A score set on a reference piece gets its own copy with the values."""
    group = make_group(db_session, "ref", name="Ref")
    reference = Piece(account_id=None, title="Abendwalzer")
    db_session.add(reference)
    score_set = make_score_set(db_session, group, piece=reference)
    read = read_source(
        "x.4sb", forscore_backup({"w.pdf": {"title": "Abendwalzer", "bpm": 90}}, {}), LIMIT
    )
    apply_sync(db_session, group, analyze(db_session, group, read, Selection()))
    db_session.commit()
    db_session.refresh(score_set)
    assert reference.tempo_bpm is None
    assert score_set.piece.tempo_bpm == 90
    assert score_set.piece.account_id == group.account_id


# --- limits of the hidden field and of the source --------------------------------------------


def pack(data: bytes) -> str:
    """Packs raw bytes like ``Source.encode`` does, without any check of the content.

    :param data: What the hidden field should unpack to.
    :return: Compressed, URL-safe Base64.
    """
    return base64.urlsafe_b64encode(zlib.compress(data)).decode("ascii")


def test_field_that_unpacks_over_the_json_limit_is_refused() -> None:
    """A small field that inflates beyond ``MAX_JSON_BYTES`` is a ``SyncFileError``."""
    packed = pack(b" " * (MAX_JSON_BYTES + 1024))
    assert len(packed) < MAX_ENCODED_BYTES

    with pytest.raises(SyncFileError, match=SOURCE_BROKEN):
        Source.decode(packed)


def test_field_with_too_many_objects_is_refused_as_too_large() -> None:
    """More than ``MAX_CONTAINERS`` objects under the byte limit are refused before parsing."""
    data = json.dumps([{}] * (MAX_CONTAINERS + 1), separators=(",", ":")).encode()
    assert len(data) < MAX_JSON_BYTES

    with pytest.raises(SyncFileError, match=SOURCE_TOO_LARGE):
        Source.decode(pack(data))


@pytest.mark.parametrize(
    ("depth", "message"),
    [(5000, SOURCE_BROKEN), (100000, SOURCE_TOO_LARGE)],
)
def test_deeply_nested_json_is_a_sync_error_not_a_recursion_error(depth: int, message: str) -> None:
    """Nested lists end in ``SyncFileError``: too deep for the parser or too many containers."""
    with pytest.raises(SyncFileError, match=message):
        Source.decode(pack(b"[" * depth))


def test_more_lines_than_the_total_limit_are_refused() -> None:
    """Setlists that each stay within ``MAX_ITEMS`` but together exceed ``MAX_TOTAL_ITEMS``."""
    setlist = {"name": "Liste", "items": [{"title": "x", "file_path": "x.pdf"}] * MAX_ITEMS}
    count = MAX_TOTAL_ITEMS // MAX_ITEMS + 1
    raw = {"kind": "backup", "files": [], "setlists": [setlist] * count}

    with pytest.raises(SyncFileError, match=SOURCE_TOO_LARGE):
        Source.from_json(raw)


def test_lines_up_to_the_total_limit_are_accepted() -> None:
    """Exactly ``MAX_TOTAL_ITEMS`` lines over all setlists are still read."""
    setlist = {"name": "Liste", "items": [{"title": "x", "file_path": "x.pdf"}] * MAX_ITEMS}
    count = MAX_TOTAL_ITEMS // MAX_ITEMS
    raw = {"kind": "backup", "files": [], "setlists": [setlist] * count}

    assert len(Source.from_json(raw).setlists) == count


# --- keywords ----------------------------------------------------------------------------------


def tag_source() -> Source:
    """Reads a backup with one march PDF whose keywords are "Polka, Sommer".

    :return: The source.
    """
    data = forscore_backup({"m.pdf": {"title": "Beispielmarsch", "keywords": "Polka, Sommer"}}, {})
    return read_source("tags.4sb", data, LIMIT)


def tag_group(db: Session) -> Group:
    """Creates a group whose march already has the keyword "Marsch".

    :param db: Database session.
    :return: The group.
    """
    group = make_group(db, "tags", name="Tags")
    make_score_set(db, group, "Beispielmarsch").piece.tags = ["Marsch"]
    db.commit()
    return group


def test_keywords_are_kept_without_taking(db_session: Session) -> None:
    """Without taking, a differing keyword list stays ``["Marsch"]`` (action ``keep``)."""
    group = tag_group(db_session)
    report = analyze(db_session, group, tag_source(), Selection())

    (change,) = report.works[0].changes
    assert (change.field, change.action) == ("tags", "keep")
    apply_sync(db_session, group, report)
    assert score_set_of(db_session, group, "Beispielmarsch").piece.tags == ["Marsch"]


@pytest.mark.parametrize("how", ["decision", "prefer_forscore"])
def test_taking_keywords_joins_both_lists_sorted(db_session: Session, how: str) -> None:
    """Taking keywords (per field or for all) writes the union, sorted without case."""
    group = tag_group(db_session)
    read = tag_source()
    key = analyze(db_session, group, read, Selection()).works[0].key
    if how == "decision":
        decisions = {key: Decision(chosen=False, score_set_id=None, take=frozenset({"tags"}))}
        report = analyze(db_session, group, read, Selection(), decisions)
    else:
        report = analyze(db_session, group, read, Selection(), prefer_forscore=True)

    (change,) = report.works[0].changes
    assert (change.action, change.value) == ("take", ["Marsch", "Polka", "Sommer"])
    apply_sync(db_session, group, report)
    assert score_set_of(db_session, group, "Beispielmarsch").piece.tags == [
        "Marsch",
        "Polka",
        "Sommer",
    ]


# --- works on the same score set ---------------------------------------------------------------


def waltz_source() -> Source:
    """Reads a backup with two works of one title: by Anna Muster (2 PDFs) and by Ben Beispiel.

    :return: The source; both works match the only "Abendwalzer" of a group.
    """
    files = {
        "a1.pdf": {"title": "Abendwalzer", "composer": "Anna Muster", "keywords": "Marsch"},
        "a2.pdf": {"title": "Abendwalzer", "composer": "Anna Muster", "bpm": 100},
        "b1.pdf": {
            "title": "Abendwalzer",
            "composer": "Ben Beispiel",
            "genre": "Walzer",
            "keywords": "Polka",
        },
    }
    return read_source("walzer.4sb", forscore_backup(files, {}), LIMIT)


def test_works_on_one_score_set_are_compared_once(db_session: Session) -> None:
    """Only the work with most PDFs carries the merged changes, the other names it."""
    group = make_group(db_session, "walzer", name="Walzer")
    make_score_set(db_session, group, "Abendwalzer")
    report = analyze(db_session, group, waltz_source(), Selection())

    first, other = sorted(report.works, key=lambda w: -w.files)
    assert (first.files, other.files) == (2, 1)
    assert first.score_set_id == other.score_set_id is not None
    assert first.same_as is None
    assert other.changes == [] and other.same_as == first.title
    fields = {change.field: change.value for change in first.changes}
    assert fields == {"genre": "Walzer", "tempo_bpm": 100, "tags": ["Marsch", "Polka"]}
    assert report.changed_fields == len(first.changes) == 3


def test_apply_writes_the_merged_values_of_works_on_one_score_set(db_session: Session) -> None:
    """Confirming writes the values of both works, the keywords joined."""
    group = make_group(db_session, "walzer", name="Walzer")
    make_score_set(db_session, group, "Abendwalzer")
    report = analyze(db_session, group, waltz_source(), Selection())

    result = apply_sync(db_session, group, report)

    piece = score_set_of(db_session, group, "Abendwalzer").piece
    assert (result.pieces, result.fields) == (1, 3)
    assert (piece.genre, piece.tempo_bpm, piece.tags) == ("Walzer", 100, ["Marsch", "Polka"])


def test_decision_can_put_two_titles_on_one_score_set(db_session: Session) -> None:
    """Two differently titled works chosen for one score set are compared once, merged."""
    group = make_group(db_session, "zwei-titel", name="Zwei Titel")
    target = make_score_set(db_session, group, "Abendwalzer")
    files = {
        "a.pdf": {"title": "Abendwalzer", "bpm": 90, "keywords": "Marsch"},
        "m1.pdf": {"title": "Beispielmarsch Horn 1", "labels": "Horn", "genre": "Marsch"},
        "m2.pdf": {"title": "Beispielmarsch Horn 2", "labels": "Horn", "keywords": "Polka"},
    }
    read = read_source("x.4sb", forscore_backup(files, {}), LIMIT)
    keys_by_title = {w.title: w.key for w in analyze(db_session, group, read, Selection()).works}
    decisions = {
        keys_by_title["Beispielmarsch"]: Decision(chosen=True, score_set_id=target.id),
    }

    report = analyze(db_session, group, read, Selection(), decisions)

    carrier = next(w for w in report.works if w.changes)
    other = next(w for w in report.works if w is not carrier)
    assert carrier.title == "Beispielmarsch" and carrier.files == 2
    assert other.changes == [] and other.same_as == "Beispielmarsch"
    assert {c.field: c.value for c in carrier.changes} == {
        "genre": "Marsch",
        "tempo_bpm": 90,
        "tags": ["Marsch", "Polka"],
    }
    assert report.changed_fields == 3


# --- hint lines --------------------------------------------------------------------------------


def test_unsure_and_missing_works_get_different_hint_lines(db_session: Session) -> None:
    """A work with candidates but no choice is "Nicht zugeordnet", none is "Nicht im Bestand"."""
    group = make_group(db_session, "hinweis", name="Hinweis")
    make_score_set(db_session, group, "Beispielmarsch", archive_number="1")
    make_score_set(db_session, group, "Beispielmarsch", archive_number="2")
    read = read_source(
        "Konzert.4ss",
        forscore_export([line("Beispielmarsch", "m.pdf"), line("Zauberflöte", "z.pdf")], []),
        LIMIT,
    )

    report = analyze(db_session, group, read, default_selection(read, group.name))

    assert [(entry.kind, entry.text) for entry in report.setlists[0].lines] == [
        (SetlistEntryKind.HEADING, f"{UNMATCHED_PREFIX}Beispielmarsch"),
        (SetlistEntryKind.HEADING, f"{MISSING_PREFIX}Zauberflöte"),
    ]
    apply_sync(db_session, group, report)
    setlist = db_session.scalars(select(Setlist).where(Setlist.group_id == group.id)).one()
    texts = [e.text for e in sorted(setlist.entries, key=lambda e: e.position)]
    assert texts == [f"{UNMATCHED_PREFIX}Beispielmarsch", f"{MISSING_PREFIX}Zauberflöte"]
