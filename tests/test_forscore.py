# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for ``tutti.forscore``: keyed archives, metadata rules and the readers for
setlist exports (``.4ss``) and backups (``.4sb``), all built from synthetic data (#389)."""

import gzip
import os
import plistlib
import time
import tracemalloc
import unicodedata
from datetime import UTC, datetime
from pathlib import Path

import fitz
import pytest

from tutti.forscore import (
    PART_ABBREVIATIONS,
    ForscoreFileError,
    SetlistItem,
    decode_key,
    encode_key,
    join_composer,
    read_backup,
    read_setlist_export,
    split_composer,
    split_part,
)
from tutti.forscore import reader as reader_module
from tutti.forscore import writer as writer_module
from tutti.forscore.archive import (
    STREAM_COMPRESS_LEVEL,
    PaddedData,
    archive,
    gunzip,
    gzip_bytes,
    load_plist,
    unarchive,
    write_gzip_archive,
)
from tutti.forscore.metadata import MAX_TEXT_LENGTH, ExportedFile, ScoreMetadata
from tutti.forscore.reader import BACKUP_MAGIC, unpacked_limit
from tutti.forscore.writer import write_setlist_export_file
from tutti.musical_keys import FLAT, SHARP, MusicalKey


def make_pdf(text: str = "Beispielmarsch") -> bytes:
    """Builds a one-page PDF with PyMuPDF.

    :param text: Text on the page.
    :return: The PDF bytes.
    """
    document = fitz.open()
    document.new_page().insert_text((72, 72), text)
    return document.tobytes()


def make_4ss(top: dict) -> bytes:
    """Builds a ``.4ss`` file from the entries of ``$top``.

    :param top: Plain values for ``$top``.
    :return: The gzip-compressed archive.
    """
    return gzip_bytes(archive(top))


def make_4sb(
    table: dict, extra_before: list[tuple[str, bytes]] | None = None, main_name: str = "library"
) -> bytes:
    """Builds a ``.4sb`` container by hand.

    :param table: The main property list.
    :param extra_before: Further ``(name, data)`` entries placed before the main entry.
    :param main_name: Name of the main entry (without ``|``).
    :return: The backup bytes.
    """
    main = gzip_bytes(plistlib.dumps(table, fmt=plistlib.FMT_BINARY))
    return BACKUP_MAGIC + b"".join(
        entry(name, data) for name, data in [*(extra_before or []), (main_name, main)]
    )


def entry(name: str, data: bytes) -> bytes:
    """Writes one container entry: two 16-byte ASCII lengths, name, data.

    :param name: Entry name.
    :param data: Entry data.
    :return: The bytes of the entry.
    """
    raw_name = name.encode()
    return f"{len(raw_name):>16}{len(data):>16}".encode() + raw_name + data


def line(title: str, path: str, **extra) -> dict:
    """Builds one setlist line.

    :param title: Title of the line.
    :param path: PDF name.
    :param extra: More fields such as ``Placeholder``.
    :return: The dictionary.
    """
    return {"Title": title, "FilePath": path, "Identifier": f"id-{title}", **extra}


def forged_archive(objects: list, top: dict) -> bytes:
    """Builds a hand-made keyed archive, gzip-compressed.

    :param objects: ``$objects`` including ``"$null"`` at index 0.
    :param top: ``$top`` with UID references.
    :return: The ``.4ss`` bytes.
    """
    document = {
        "$archiver": "NSKeyedArchiver",
        "$version": 100000,
        "$top": top,
        "$objects": objects,
    }
    return gzip_bytes(plistlib.dumps(document, fmt=plistlib.FMT_BINARY))


# --- archive ---------------------------------------------------------------------------


def test_archive_round_trip():
    """Dicts with lists, strings, ints, floats and bytes survive archive -> unarchive unchanged."""
    top = {
        "setlist": [{"Title": "Beispielmarsch", "n": 3, "x": 1.5, "raw": b"\x00\x01"}, "text", 7],
        "files": [],
        "name": "Stadtkapelle Beispielstadt",
    }
    assert unarchive(plistlib.loads(archive(top))) == top


def test_gunzip_round_trip():
    """gzip_bytes output is read back by gunzip."""
    assert gunzip(gzip_bytes(b"abc" * 10), 1000) == b"abc" * 10


def test_gunzip_rejects_non_gzip():
    """Bytes that are no gzip raise ForscoreFileError."""
    with pytest.raises(ForscoreFileError):
        gunzip(b"not gzip at all", 1000)


def test_unarchive_resolves_dates():
    """NSDate objects become datetimes in UTC (seconds since 2001-01-01)."""
    objects = [
        "$null",
        {"NS.time": 86400.0, "$class": plistlib.UID(2)},
        {"$classname": "NSDate", "$classes": ["NSDate", "NSObject"]},
    ]
    result = unarchive(
        plistlib.loads(
            plistlib.dumps(_document(objects, {"d": plistlib.UID(1)}), fmt=plistlib.FMT_BINARY)
        )
    )
    assert result == {"d": datetime(2001, 1, 2, tzinfo=UTC)}


def test_archive_rejects_unsupported_type():
    """archive refuses a value it cannot store."""
    with pytest.raises(TypeError):
        archive({"x": object()})


def _document(objects: list, top: dict) -> dict:
    """Wraps objects into a keyed-archive dictionary, ready for ``unarchive`` or ``plistlib``.

    :param objects: ``$objects`` including ``"$null"`` at index 0.
    :param top: ``$top`` with UID references.
    :return: The property list as a dictionary.
    """
    return {"$archiver": "NSKeyedArchiver", "$version": 100000, "$top": top, "$objects": objects}


# --- musical key numbers ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("number", "key"),
    [
        (300, MusicalKey("E", FLAT)),
        (600, MusicalKey("A", FLAT)),
        (210, MusicalKey("D")),
        (511, MusicalKey("G", minor=True)),
        (421, MusicalKey("F", SHARP, minor=True)),
    ],
)
def test_decode_and_encode_key(number, key):
    """forScore's key numbers translate to the key and back."""
    assert decode_key(number) == key
    assert encode_key(key) == number


def test_decode_key_names():
    """The decoded keys read as expected in German."""
    assert decode_key(300).german == "Es-Dur"
    assert decode_key(421).german == "fis-Moll"


def test_key_round_trip_for_all_valid_numbers():
    """encode(decode(n)) == n for every valid number, and exactly 42 numbers are valid."""
    valid = [n for n in range(1000) if decode_key(n) is not None]
    assert len(valid) == 42
    assert all(encode_key(decode_key(n)) == n for n in valid)


@pytest.mark.parametrize("number", [0, 800, 330, 302, 99, 999])
def test_decode_key_rejects_invalid_numbers(number):
    """Numbers off the pattern give None."""
    assert decode_key(number) is None


# --- composer ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Anna Muster arr. Ben Beispiel", ("Anna Muster", "Ben Beispiel")),
        ("arr. Ben Beispiel", (None, "Ben Beispiel")),
        ("Anna Muster", ("Anna Muster", None)),
        ("Anna Muster, Bearb. Ben Beispiel", ("Anna Muster", "Ben Beispiel")),
        ("Anna Muster arranged by Ben Beispiel", ("Anna Muster", "Ben Beispiel")),
        ("Anna Muster bearbeitet von Ben Beispiel", ("Anna Muster", "Ben Beispiel")),
        ("", (None, None)),
        (None, (None, None)),
        ("Barry Beispiel", ("Barry Beispiel", None)),
        ("Harry Muster", ("Harry Muster", None)),
        ("Harry Muster arr. Barry Beispiel", ("Harry Muster", "Barry Beispiel")),
    ],
)
def test_split_composer(text, expected):
    """Composer and arranger are separated; names containing 'arr' are left alone."""
    assert split_composer(text) == expected


@pytest.mark.parametrize(
    ("composer", "arranger", "expected"),
    [
        ("Anna Muster", "Ben Beispiel", "Anna Muster arr. Ben Beispiel"),
        (None, "Ben Beispiel", "arr. Ben Beispiel"),
        ("Anna Muster", None, "Anna Muster"),
        (None, None, None),
        ("", "", None),
        # forScore splits at commas into several people (#401)
        ("Anna Muster, Ben Beispiel", None, "Anna Muster / Ben Beispiel"),
        ("Muster, Anna", None, "Muster / Anna"),
        (
            "Anna Muster; Ben Beispiel",
            "Carl Probe, Dora Test",
            "Anna Muster / Ben Beispiel arr. Carl Probe / Dora Test",
        ),
        ("Anna Muster / Ben Beispiel", None, "Anna Muster / Ben Beispiel"),
        (" , ", "Ben Beispiel,", "arr. Ben Beispiel"),
    ],
)
def test_join_composer(composer, arranger, expected):
    """join_composer writes forScore's single field."""
    assert join_composer(composer, arranger) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Anna Muster arr. Ben Beispiel",
        "arr. Ben Beispiel",
        "Anna Muster",
        "Anna Muster / Ben Beispiel arr. Carl Probe / Dora Test",
    ],
)
def test_composer_round_trip(text):
    """join_composer undoes split_composer."""
    assert join_composer(*split_composer(text)) == text


# --- part -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "instruments", "expected"),
    [
        ("Beispielmarsch Horn 2 F", ["Horn"], ("Beispielmarsch", "Horn 2 F")),
        ("Beispielmarsch-Horn-2-F.pdf", ["Horn"], ("Beispielmarsch", "Horn 2 F")),
        ("Beispielmarsch Horn1F", ["Horn"], ("Beispielmarsch", "Horn1F")),
        ("Hornpipe Beispiel", ["Horn"], ("Hornpipe Beispiel", None)),
        ("Horn 2 F Beispielmarsch", ["Horn"], ("Horn 2 F Beispielmarsch", None)),
        ("Beispielmarsch Horn Tuba", ["Tuba", "Horn"], ("Beispielmarsch", "Horn Tuba")),
        ("Beispielmarsch Tuba Horn", ["Horn", "Tuba"], ("Beispielmarsch", "Tuba Horn")),
        ("Beispielmarsch Horn.pdf", [], ("Beispielmarsch Horn", None)),
        ("Beispielmarsch horn 1", ["Horn"], ("Beispielmarsch", "horn 1")),
    ],
)
def test_split_part(title, instruments, expected):
    """The part is cut at the earliest whole-word instrument after the piece name."""
    assert split_part(title, instruments) == expected


# --- ScoreMetadata ----------------------------------------------------------------------


def test_from_fields_full_record():
    """A complete record is translated to typed values."""
    added = datetime(2024, 5, 1, tzinfo=UTC)
    meta = ScoreMetadata.from_fields(
        "Beispielmarsch Horn.pdf",
        {
            "title": "Beispielmarsch Horn",
            "composer": "Anna Muster arr. Ben Beispiel",
            "genre": "Marsch",
            "keywords": "Konzert, Marsch, Konzert, ",
            "labels": "Horn",
            "libraries": "Stadtkapelle Beispielstadt, Brassband Musterhausen",
            "rating": 4,
            "difficulty": 2,
            "minutes": 3,
            "seconds": 25,
            "bpm": 120,
            "signature": "6/8",
            "key": 300,
            "added": added,
        },
    )
    assert meta.title == "Beispielmarsch Horn"
    assert (meta.composer, meta.arranger) == ("Anna Muster", "Ben Beispiel")
    assert meta.genre == "Marsch"
    assert meta.tags == ("Konzert", "Marsch")
    assert meta.labels == ("Horn",)
    assert meta.instrument == "Horn"
    assert meta.libraries == ("Stadtkapelle Beispielstadt", "Brassband Musterhausen")
    assert (meta.rating, meta.difficulty) == (4, 2)
    assert meta.duration_seconds == 205
    assert meta.tempo_bpm == 120
    assert meta.time_signature == "6/8"
    assert meta.key == MusicalKey("E", FLAT)
    assert meta.added == added


def test_from_fields_empty_record_uses_file_name_as_title():
    """Without fields the title is the file name without .pdf and everything else is empty."""
    meta = ScoreMetadata.from_fields("Beispielmarsch.PDF", {})
    assert meta.title == "Beispielmarsch"
    assert meta.instrument is None
    assert meta.tags == () and meta.key is None and meta.duration_seconds is None


@pytest.mark.parametrize(
    ("field", "value", "attribute"),
    [
        ("bpm", 0, "tempo_bpm"),
        ("bpm", 401, "tempo_bpm"),
        ("difficulty", 4, "difficulty"),
        ("difficulty", 0, "difficulty"),
        ("rating", 6, "rating"),
        ("signature", "0/4", "time_signature"),
        ("signature", "4/0", "time_signature"),
        ("signature", "abc", "time_signature"),
        ("key", 330, "key"),
        ("bpm", True, "tempo_bpm"),
        ("rating", True, "rating"),
        ("difficulty", False, "difficulty"),
        ("title", 5, "composer"),
    ],
)
def test_from_fields_drops_invalid_values(field, value, attribute):
    """Out-of-range values, bools and wrong types are dropped, never guessed."""
    assert getattr(ScoreMetadata.from_fields("a.pdf", {field: value}), attribute) is None


def test_from_fields_accepts_boundaries_and_digit_strings():
    """Boundary values and numbers written as text are taken over."""
    meta = ScoreMetadata.from_fields(
        "a.pdf", {"bpm": "400", "rating": 1.0, "difficulty": 3, "signature": " 12 / 8 "}
    )
    assert (meta.tempo_bpm, meta.rating, meta.difficulty, meta.time_signature) == (
        400,
        1,
        3,
        "12/8",
    )


def test_from_fields_seconds_only_and_out_of_range_seconds():
    """Seconds alone make a duration; seconds above 59 are dropped."""
    assert ScoreMetadata.from_fields("a.pdf", {"seconds": 45}).duration_seconds == 45
    assert ScoreMetadata.from_fields("a.pdf", {"minutes": 2, "seconds": 75}).duration_seconds == 120


def test_from_fields_title_falls_back_when_not_text():
    """A non-text or blank title falls back to the file name."""
    assert ScoreMetadata.from_fields("Marsch.pdf", {"title": 5}).title == "Marsch"
    assert ScoreMetadata.from_fields("Marsch.pdf", {"title": "  "}).title == "Marsch"


def test_from_fields_clips_long_texts():
    """Texts longer than MAX_TEXT_LENGTH are cut."""
    long = "x" * (MAX_TEXT_LENGTH + 100)
    meta = ScoreMetadata.from_fields("a.pdf", {"title": long, "genre": long, "composer": long})
    assert len(meta.title) == len(meta.genre) == len(meta.composer) == MAX_TEXT_LENGTH
    assert len(ScoreMetadata.from_fields(long, {}).file_path) == MAX_TEXT_LENGTH


# --- read_setlist_export ----------------------------------------------------------------


def test_read_setlist_keeps_order_and_headings():
    """Pieces and separators come out in order; a Placeholder line is a heading without file."""
    data = make_4ss(
        {
            "setlist": [
                line("Teil 1", "", Placeholder=1),
                line("Beispielmarsch", "Beispielmarsch.pdf"),
                line("Walzer", "Walzer.pdf", Placeholder=0),
            ]
        }
    )
    export = read_setlist_export(data, "  Frühjahrskonzert ")
    assert export.files == ()
    assert export.setlist.name == "Frühjahrskonzert"
    first, second, third = export.setlist.items
    assert (first.title, first.heading, first.file_path) == ("Teil 1", True, None)
    assert (second.title, second.heading, second.file_path, second.identifier) == (
        "Beispielmarsch",
        False,
        "Beispielmarsch.pdf",
        "id-Beispielmarsch",
    )
    assert (third.title, third.heading) == ("Walzer", False)


def test_read_setlist_item_without_title_uses_file_name():
    """A line without title is named after its PDF; an empty line is dropped."""
    data = make_4ss({"setlist": [{"FilePath": "Polka.pdf"}, {"Title": "", "FilePath": ""}]})
    items = read_setlist_export(data, "x").setlist.items
    assert [(i.title, i.file_path) for i in items] == [("Polka", "Polka.pdf")]


def test_read_setlist_blank_name_falls_back():
    """A blank setlist name becomes the default 'forScore'."""
    assert read_setlist_export(make_4ss({"setlist": []}), "  ").setlist.name == "forScore"


def test_read_setlist_with_files_extracts_pdf_and_metadata():
    """pdfData loses its zero padding, metadata is read, page fields and drawings are ignored."""
    pdf = make_pdf()
    file_entry = {
        "Beispielmarsch Horn.pdf|title": "Beispielmarsch Horn",
        "Beispielmarsch Horn.pdf|composer": "Anna Muster arr. Ben Beispiel",
        "Beispielmarsch Horn.pdf|key": 300,
        "Beispielmarsch Horn.pdf|1|zoom": 1.5,
        "Beispielmarsch Horn.pdf|1.png": b"png",
        "pdfData": b"\0" * len(pdf) + pdf,
    }
    data = make_4ss(
        {"setlist": [line("Beispielmarsch Horn", "Beispielmarsch Horn.pdf")], "files": [file_entry]}
    )
    export = read_setlist_export(data, "Konzert")
    (exported,) = export.files
    assert exported.pdf == pdf
    assert fitz.open(stream=exported.pdf).page_count == 1
    assert exported.metadata.file_path == "Beispielmarsch Horn.pdf"
    assert exported.metadata.title == "Beispielmarsch Horn"
    assert exported.metadata.arranger == "Ben Beispiel"
    assert exported.metadata.key == MusicalKey("E", FLAT)


def test_read_setlist_without_files_key_has_no_files():
    """An export without 'files' gives an empty tuple."""
    assert read_setlist_export(make_4ss({"setlist": []}), "x").files == ()


def test_read_setlist_rejects_non_gzip():
    """Plain bytes are no forScore file."""
    with pytest.raises(ForscoreFileError):
        read_setlist_export(b"hello", "x")


def test_read_setlist_rejects_truncated_gzip():
    """A cut-off gzip stream is refused as incomplete."""
    data = make_4ss({"setlist": [line(f"Stück {n}", f"s{n}.pdf") for n in range(200)]})
    with pytest.raises(ForscoreFileError):
        read_setlist_export(data[: len(data) // 2], "x")


def test_read_setlist_rejects_too_large_when_unpacked():
    """More unpacked bytes than max_bytes is refused."""
    with pytest.raises(ForscoreFileError, match="zu groß"):
        read_setlist_export(make_4ss({"setlist": []}), "x", max_bytes=10)


def test_read_setlist_rejects_xml_plist():
    """An XML property list is refused, only binary ones are read."""
    data = gzip_bytes(plistlib.dumps({"$archiver": "NSKeyedArchiver"}, fmt=plistlib.FMT_XML))
    with pytest.raises(ForscoreFileError):
        read_setlist_export(data, "x")


def test_read_setlist_rejects_plist_without_keyed_archiver():
    """A binary plist that is no NSKeyedArchiver archive is refused."""
    data = gzip_bytes(plistlib.dumps({"a": 1}, fmt=plistlib.FMT_BINARY))
    with pytest.raises(ForscoreFileError):
        read_setlist_export(data, "x")


def test_read_setlist_rejects_missing_setlist():
    """An archive without 'setlist' is no setlist export."""
    with pytest.raises(ForscoreFileError, match="keine forScore-Setlist"):
        read_setlist_export(make_4ss({"files": []}), "x")


@pytest.mark.parametrize("pdf_data", [b"\0\0\0hello", "text", None])
def test_read_setlist_rejects_pdf_data_without_pdf(pdf_data):
    """pdfData that holds data but no %PDF is refused; empty data is a separator (#769)."""
    entry_ = {"a.pdf|title": "A"}
    if pdf_data is not None:
        entry_["pdfData"] = pdf_data
    with pytest.raises(ForscoreFileError, match="kein PDF"):
        read_setlist_export(make_4ss({"setlist": [], "files": [entry_]}), "x")


def separator_entry(uuid: str, pdf_data: bytes) -> dict:
    """Builds the ``files`` entry forScore writes for a separator line (#769).

    :param uuid: Invented identifier of the separator.
    :param pdf_data: Content of ``pdfData``, empty or zero bytes only.
    :return: The entry with title, libraries and ``pdfData``.
    """
    return {
        f"{uuid}|title": "Zweiter Teil",
        f"{uuid}|libraries": "Konzert Beispielstadt",
        "pdfData": pdf_data,
    }


@pytest.mark.parametrize("pdf_data", [b"", b"\0" * 64], ids=["empty", "only-zero-bytes"])
def test_read_setlist_skips_separator_entries_without_pdf(pdf_data):
    """A separator's entry (title, libraries, empty or all-zero pdfData) is skipped: the heading
    stays in the setlist, only the real PDFs are in ``files`` and nothing is raised (#769)."""
    first, second = make_pdf("Beispielmarsch"), make_pdf("Abendlied")
    data = make_4ss(
        {
            "setlist": [
                line("Erster Teil", "", Placeholder=1),
                line("Beispielmarsch", "marsch.pdf"),
                line("Zweiter Teil", "", Placeholder=1),
                line("Abendlied", "abendlied.pdf"),
            ],
            "files": [
                separator_entry("0F1E2D3C-0000-4000-8000-000000000001", pdf_data),
                {"marsch.pdf|title": "Beispielmarsch", "pdfData": b"\0" * 8 + first},
                separator_entry("0F1E2D3C-0000-4000-8000-000000000002", pdf_data),
                {"abendlied.pdf|title": "Abendlied", "pdfData": b"\0" * 8 + second},
            ],
        }
    )
    export = read_setlist_export(data, "Konzert")
    assert [(i.title, i.heading) for i in export.setlist.items] == [
        ("Erster Teil", True),
        ("Beispielmarsch", False),
        ("Zweiter Teil", True),
        ("Abendlied", False),
    ]
    assert [(f.metadata.file_path, f.pdf) for f in export.files] == [
        ("marsch.pdf", first),
        ("abendlied.pdf", second),
    ]


def test_read_setlist_still_rejects_piece_entry_without_pdf():
    """An entry with the fields of a piece but pdfData without a PDF is no separator: it still
    fails with ForscoreFileError (#769)."""
    piece = {
        "marsch.pdf|title": "Beispielmarsch",
        "marsch.pdf|composer": "Anna Muster",
        "pdfData": b"\0\0\0hello",
    }
    data = make_4ss({"setlist": [line("Beispielmarsch", "marsch.pdf")], "files": [piece]})
    with pytest.raises(ForscoreFileError, match="kein PDF"):
        read_setlist_export(data, "x")


def test_read_setlist_rejects_file_without_name():
    """A file entry with a PDF but no 'name|field' key is refused."""
    with pytest.raises(ForscoreFileError, match="keinen Namen"):
        read_setlist_export(make_4ss({"setlist": [], "files": [{"pdfData": make_pdf()}]}), "x")


def test_read_setlist_rejects_cycle():
    """An object that refers to itself raises instead of looping."""
    objects = [
        "$null",
        {"NS.objects": [plistlib.UID(1)], "$class": plistlib.UID(2)},
        {"$classname": "NSArray", "$classes": ["NSArray", "NSObject"]},
    ]
    data = forged_archive(objects, {"setlist": plistlib.UID(1)})
    with pytest.raises(ForscoreFileError, match="Zirkelverweis"):
        read_setlist_export(data, "x")


def test_read_setlist_rejects_unknown_class():
    """An object of a class forScore does not use is refused."""
    objects = [
        "$null",
        {"NS.objects": [], "$class": plistlib.UID(2)},
        {"$classname": "NSEvilThing", "$classes": ["NSEvilThing", "NSObject"]},
    ]
    with pytest.raises(ForscoreFileError, match="unbekannte"):
        read_setlist_export(forged_archive(objects, {"setlist": plistlib.UID(1)}), "x")


def test_read_setlist_rejects_reference_out_of_range():
    """A UID beyond $objects is refused."""
    with pytest.raises(ForscoreFileError):
        read_setlist_export(forged_archive(["$null"], {"setlist": plistlib.UID(5)}), "x")


def test_read_setlist_rejects_too_deep_nesting():
    """Arrays nested deeper than the limit are refused."""
    nested: list = []
    for _ in range(60):
        nested = [nested]
    with pytest.raises(ForscoreFileError, match="tief"):
        read_setlist_export(forged_archive(["$null", nested], {"setlist": plistlib.UID(1)}), "x")


# --- read_backup ------------------------------------------------------------------------


def test_read_backup_metadata_and_ignored_entries():
    """Fields are grouped per file; PNG, page and system entries are ignored."""
    table = {
        "Beispielmarsch Horn.pdf|title": "Beispielmarsch Horn",
        "Beispielmarsch Horn.pdf|libraries": "Stadtkapelle Beispielstadt",
        "Beispielmarsch Horn.pdf|key": 511,
        "Beispielmarsch Horn.pdf|1|zoom": 2.0,
        "Beispielmarsch Horn.pdf|1.png": b"png",
        "Walzer.pdf|composer": "Anna Muster",
        "&SYS;volume": 3,
    }
    backup = read_backup(make_4sb(table))
    by_path = {item.file_path: item for item in backup.files}
    assert set(by_path) == {"Beispielmarsch Horn.pdf", "Walzer.pdf"}
    assert by_path["Beispielmarsch Horn.pdf"].key == MusicalKey("G", minor=True)
    assert by_path["Beispielmarsch Horn.pdf"].libraries == ("Stadtkapelle Beispielstadt",)
    assert by_path["Walzer.pdf"].title == "Walzer"
    assert by_path["Walzer.pdf"].composer == "Anna Muster"
    assert backup.setlists == ()


def test_read_backup_setlist_order_and_libraries():
    """Setlists follow &SYS;setlists, unlisted ones last, libraries from the system entry."""
    table = {
        "&SET;Zeta": [line("Walzer", "Walzer.pdf")],
        "&SET;Alpha": [line("Pause", "", Placeholder=1)],
        "&SET;Mitte": [],
        "&SYS;setlists": ["&SET;Mitte", "&SET;Zeta", "&SET;Gibtesnicht", 5],
        "&SYS;setlistLibraries": {"Zeta": "Brassband Musterhausen", "Mitte": ""},
    }
    backup = read_backup(make_4sb(table))
    assert [s.name for s in backup.setlists] == ["Mitte", "Zeta", "Alpha"]
    assert [s.library for s in backup.setlists] == [None, "Brassband Musterhausen", None]
    assert backup.setlists[1].items[0].file_path == "Walzer.pdf"
    assert backup.setlists[2].items[0].heading is True


def test_read_backup_libraries_sorted_from_files_and_setlists():
    """Backup.libraries merges files and setlists, deduplicated and sorted case-insensitively."""
    table = {
        "a.pdf|libraries": "stadtkapelle Beispielstadt, Brassband Musterhausen",
        "b.pdf|libraries": "Brassband Musterhausen",
        "&SET;Konzert": [],
        "&SYS;setlistLibraries": {"Konzert": "Alphorn Beispieldorf"},
    }
    assert read_backup(make_4sb(table)).libraries == (
        "Alphorn Beispieldorf",
        "Brassband Musterhausen",
        "stadtkapelle Beispielstadt",
    )


def test_read_backup_main_entry_is_first_without_pipe_after_png_entries():
    """PNG entries before the main entry are skipped; the main entry has no '|' in its name."""
    data = make_4sb(
        {"a.pdf|title": "Beispielmarsch"},
        extra_before=[("a.pdf|1.png", b"\x89PNG not gzip"), ("a.pdf|2.png", b"more")],
    )
    assert [item.title for item in read_backup(data).files] == ["Beispielmarsch"]


def test_read_backup_rejects_wrong_signature():
    """Data without the 4SB signature is no backup."""
    with pytest.raises(ForscoreFileError, match="kein forScore-Backup"):
        read_backup(b"<--4SBV01-->" + b"x" * 40)


def test_read_backup_rejects_letters_in_length_field():
    """A length field with letters is refused."""
    data = BACKUP_MAGIC + f"{'abc':>16}{5:>16}".encode() + b"library12345"
    with pytest.raises(ForscoreFileError, match="beschädigt"):
        read_backup(data)


def test_read_backup_rejects_length_beyond_end():
    """A data length that runs past the end of the file is refused."""
    data = BACKUP_MAGIC + f"{7:>16}{9999:>16}".encode() + b"library" + b"short"
    with pytest.raises(ForscoreFileError, match="beschädigt"):
        read_backup(data)


def test_read_backup_rejects_truncated_length_field():
    """A file that ends inside a length field is refused."""
    with pytest.raises(ForscoreFileError, match="beschädigt"):
        read_backup(BACKUP_MAGIC + b"      12")


def test_read_backup_rejects_missing_main_entry():
    """A container with only drawing entries has no library."""
    data = BACKUP_MAGIC + entry("a.pdf|1.png", b"png") + entry("b.pdf|1.png", b"png")
    with pytest.raises(ForscoreFileError, match="keine Bibliothek"):
        read_backup(data)


def test_read_backup_rejects_empty_container():
    """A file that is only the signature has no main entry."""
    with pytest.raises(ForscoreFileError, match="keine Bibliothek"):
        read_backup(BACKUP_MAGIC)


def test_read_backup_rejects_main_entry_too_large_when_unpacked():
    """The main property list is limited when unpacked."""
    with pytest.raises(ForscoreFileError, match="zu groß"):
        read_backup(make_4sb({"a.pdf|title": "x" * 1000}), max_plist_bytes=100)


def test_read_backup_rejects_main_entry_that_is_not_a_dict():
    """A main property list that is an array is refused."""
    main = gzip_bytes(plistlib.dumps([1, 2], fmt=plistlib.FMT_BINARY))
    with pytest.raises(ForscoreFileError, match="beschädigt"):
        read_backup(BACKUP_MAGIC + entry("library", main))


# --- hostile files ----------------------------------------------------------------------

ARRAY_CLASS = plistlib.UID(1)
DICT_CLASS = plistlib.UID(2)


def class_objects() -> list:
    """Starts a hand-made ``$objects`` list: ``$null`` and the NSArray and NSDictionary classes.

    :return: The list; indexes 1 (array) and 2 (dictionary) are the class descriptions.
    """
    return [
        "$null",
        {"$classname": "NSArray", "$classes": ["NSArray", "NSObject"]},
        {"$classname": "NSDictionary", "$classes": ["NSDictionary", "NSObject"]},
    ]


def bplist_with_nested_arrays(depth: int) -> bytes:
    """Writes a binary property list of arrays nested ``depth`` levels, byte by byte.

    ``plistlib.dumps`` cannot write this deep itself, so the format is written by hand: each
    array holds one reference to the next object, the innermost holds the number 1.

    :param depth: Number of nested arrays.
    :return: The ``bplist00`` bytes.
    """
    body = b"bplist00"
    offsets = []
    for index in range(depth):
        offsets.append(len(body))
        body += b"\xa1" + (index + 1).to_bytes(2, "big")
    offsets.append(len(body))
    body += b"\x10\x01"
    table_offset = len(body)
    body += b"".join(offset.to_bytes(4, "big") for offset in offsets)
    # trailer: 6 unused bytes, offset size, reference size, object count, top object, table offset
    return (
        body
        + bytes(6)
        + bytes([4, 2])
        + (depth + 1).to_bytes(8, "big")
        + bytes(8)
        + table_offset.to_bytes(8, "big")
    )


def test_shared_references_are_resolved_once():
    """A chain of arrays that each refer 50 times to the next is read at once, not 50^10 times."""
    objects = class_objects()
    levels = 10
    for _ in range(levels):
        target = plistlib.UID(len(objects) + 1)
        objects.append({"NS.objects": [target] * 50, "$class": ARRAY_CLASS})
    objects.append("Beispielmarsch")
    started = time.process_time()
    result = unarchive(_document(objects, {"setlist": plistlib.UID(3)}))["setlist"]
    assert time.process_time() - started < 1
    for _ in range(levels - 1):
        assert len(result) == 50
        assert all(child is result[0] for child in result)
        result = result[0]
    assert result == ["Beispielmarsch"] * 50


def test_shared_references_beyond_max_depth_are_refused_quickly():
    """A chain of 40 arrays with two references each is refused for its depth, quickly."""
    objects = class_objects()
    for _ in range(40):
        target = plistlib.UID(len(objects) + 1)
        objects.append({"NS.objects": [target, target], "$class": ARRAY_CLASS})
    objects.append("x")
    started = time.process_time()
    with pytest.raises(ForscoreFileError, match="tief"):
        unarchive(_document(objects, {"setlist": plistlib.UID(3)}))
    assert time.process_time() - started < 1


def test_unarchive_refuses_more_values_than_max_nodes(monkeypatch):
    """An archive with more values than MAX_NODES is refused."""
    monkeypatch.setattr("tutti.forscore.archive.MAX_NODES", 10)
    data = make_4ss({"setlist": [line(f"Stück {n}", f"s{n}.pdf") for n in range(20)]})
    with pytest.raises(ForscoreFileError, match="zu groß"):
        read_setlist_export(data, "x")


def test_unarchive_within_max_nodes_is_read(monkeypatch):
    """The same archive is read when the budget is large enough."""
    monkeypatch.setattr("tutti.forscore.archive.MAX_NODES", 10_000)
    data = make_4ss({"setlist": [line(f"Stück {n}", f"s{n}.pdf") for n in range(20)]})
    assert len(read_setlist_export(data, "x").setlist.items) == 20


def shared_pdf_archive(pdf: bytes, copies: int) -> bytes:
    """Builds an export whose ``files`` list refers ``copies`` times to one entry with one PDF.

    The PDF is stored once in the file, but every reference makes it count again.

    :param pdf: The PDF bytes.
    :param copies: How often the entry is listed.
    :return: The gzip-compressed ``.4ss``.
    """
    objects = class_objects()
    objects += [pdf, "pdfData", "a.pdf|title", "A"]  # 3, 4, 5, 6
    objects.append(
        {
            "NS.keys": [plistlib.UID(4), plistlib.UID(5)],
            "NS.objects": [plistlib.UID(3), plistlib.UID(6)],
            "$class": DICT_CLASS,
        }
    )  # 7
    objects.append({"NS.objects": [plistlib.UID(7)] * copies, "$class": ARRAY_CLASS})  # 8
    objects.append({"NS.objects": [], "$class": ARRAY_CLASS})  # 9
    return forged_archive(objects, {"setlist": plistlib.UID(9), "files": plistlib.UID(8)})


def test_pdfs_together_over_max_bytes_are_refused():
    """Many entries with the same large pdfData are refused once their sum exceeds max_bytes."""
    pdf = make_pdf() + b"\n%" + b"x" * 20_000
    data = shared_pdf_archive(pdf, copies=3)
    with pytest.raises(ForscoreFileError, match="PDFs.*zu groß"):
        read_setlist_export(data, "x", max_bytes=2 * len(pdf) + 2000)


def test_pdfs_within_max_bytes_are_read():
    """Entries whose PDFs together fit into max_bytes are read; a repeated file comes back once."""
    pdf = make_pdf() + b"\n%" + b"x" * 20_000
    export = read_setlist_export(
        shared_pdf_archive(pdf, copies=2), "x", max_bytes=2 * len(pdf) + 2000
    )
    assert [exported.pdf for exported in export.files] == [pdf]


def test_single_pdf_exactly_in_budget_is_taken():
    """A PDF of exactly the budget is taken, one byte less budget refuses it."""
    pdf = make_pdf()
    assert reader_module._pdf(b"\0" * 10 + pdf, len(pdf)) == pdf
    with pytest.raises(ForscoreFileError, match="zu groß"):
        reader_module._pdf(pdf, len(pdf) - 1)


def test_load_plist_refuses_nesting_that_breaks_plistlib():
    """A binary plist of 3000 nested arrays raises ForscoreFileError, not RecursionError."""
    with pytest.raises(ForscoreFileError):
        load_plist(bplist_with_nested_arrays(3000))


def test_load_plist_reads_the_hand_built_format_when_shallow():
    """The hand-built writer makes valid plists: three levels are read back."""
    assert load_plist(bplist_with_nested_arrays(3)) == [[[1]]]


@pytest.mark.parametrize("value", [1e20, float("nan"), float("inf"), "86400", True])
def test_unarchive_refuses_invalid_dates(value):
    """NSDate values that are huge, NaN, infinite, text or bool raise ForscoreFileError."""
    objects = class_objects()
    objects.append({"NS.time": value, "$class": plistlib.UID(4)})  # 3
    objects.append({"$classname": "NSDate", "$classes": ["NSDate", "NSObject"]})  # 4
    with pytest.raises(ForscoreFileError, match="Datum"):
        unarchive(_document(objects, {"setlist": plistlib.UID(3)}))


@pytest.mark.parametrize("field", ["key", "bpm"])
def test_from_fields_ignores_huge_digit_strings(field):
    """A text of 5000 digits gives None and no error (Python's int() limit is never hit)."""
    meta = ScoreMetadata.from_fields("a.pdf", {field: "9" * 5000})
    assert meta.key is None
    assert meta.tempo_bpm is None


@pytest.mark.parametrize("text", ["123456", "1234567"])
def test_from_fields_digit_strings_out_of_range_give_none(text):
    """Six and seven digits are out of range for key and bpm and give None."""
    meta = ScoreMetadata.from_fields("a.pdf", {"key": text, "bpm": text})
    assert meta.key is None
    assert meta.tempo_bpm is None


def test_from_fields_six_digit_text_with_leading_zeros_is_read():
    """A six-digit text still counts as a number: leading zeros do not matter."""
    assert ScoreMetadata.from_fields("a.pdf", {"key": "000300"}).key == MusicalKey("E", FLAT)


def test_read_backup_handles_huge_setlist_order_quickly():
    """&SYS;setlists with 100000 entries is read fast and the order still holds."""
    table = {
        "&SET;Alpha": [line("Walzer", "Walzer.pdf")],
        "&SET;Beta": [],
        "&SYS;setlists": ["&SET;Beta", "&SET;Alpha"] * 50_000,
    }
    started = time.process_time()
    backup = read_backup(make_4sb(table))
    assert time.process_time() - started < 2
    assert [setlist.name for setlist in backup.setlists] == ["Beta", "Alpha"]


def test_read_backup_refuses_too_many_lines_in_all_setlists(monkeypatch):
    """The sum of all setlist lines is limited by MAX_BACKUP_ITEMS."""
    monkeypatch.setattr(reader_module, "MAX_BACKUP_ITEMS", 3)
    two_lines = [line("Walzer", "Walzer.pdf"), line("Polka", "Polka.pdf")]
    with pytest.raises(ForscoreFileError, match="zu viele Einträge"):
        read_backup(make_4sb({"&SET;A": two_lines, "&SET;B": two_lines}))
    assert len(read_backup(make_4sb({"&SET;A": two_lines})).setlists) == 1


def test_unpacked_limit_depends_on_compressed_size(monkeypatch):
    """A small file unpacks to MIN_UNPACKED_LIMIT, a larger one to MAX_EXPANSION times its size."""
    monkeypatch.setattr(reader_module, "MIN_UNPACKED_LIMIT", 100)
    monkeypatch.setattr(reader_module, "MAX_EXPANSION", 4)
    assert unpacked_limit(b"x" * 10, 10_000) == 100
    assert unpacked_limit(b"x" * 100, 10_000) == 400
    assert unpacked_limit(b"x" * 100, 300) == 300


def test_small_export_that_unpacks_to_zeros_is_refused(monkeypatch):
    """A tiny .4ss that expands to far more than its size allows is refused as too large."""
    monkeypatch.setattr(reader_module, "MIN_UNPACKED_LIMIT", 100)
    monkeypatch.setattr(reader_module, "MAX_EXPANSION", 2)
    with pytest.raises(ForscoreFileError, match="zu groß"):
        read_setlist_export(gzip_bytes(bytes(100_000)), "x")


def test_small_backup_that_unpacks_to_zeros_is_refused(monkeypatch):
    """A tiny backup whose main entry expands too far is refused as too large."""
    monkeypatch.setattr(reader_module, "MIN_UNPACKED_LIMIT", 100)
    monkeypatch.setattr(reader_module, "MAX_EXPANSION", 2)
    with pytest.raises(ForscoreFileError, match="zu groß"):
        read_backup(BACKUP_MAGIC + entry("library", gzip_bytes(bytes(100_000))))


def test_export_with_too_many_files_is_refused(monkeypatch):
    """More entries in 'files' than MAX_FILES are refused."""
    monkeypatch.setattr(reader_module, "MAX_FILES", 2)
    data = make_4ss({"setlist": [], "files": [{"a": 1}, {"b": 2}, {"c": 3}]})
    with pytest.raises(ForscoreFileError, match="beschädigt"):
        read_setlist_export(data, "x")


def test_backup_with_too_many_files_is_refused(monkeypatch):
    """More PDFs in a backup than MAX_FILES are refused."""
    monkeypatch.setattr(reader_module, "MAX_FILES", 2)
    table = {f"{name}.pdf|title": name for name in ("a", "b", "c")}
    with pytest.raises(ForscoreFileError, match="zu viele Dateien"):
        read_backup(make_4sb(table))


def test_setlist_with_too_many_lines_is_refused(monkeypatch):
    """A setlist with more lines than MAX_SETLIST_ITEMS is refused."""
    monkeypatch.setattr(reader_module, "MAX_SETLIST_ITEMS", 2)
    data = make_4ss({"setlist": [line(f"S{n}", f"s{n}.pdf") for n in range(3)]})
    with pytest.raises(ForscoreFileError, match="zu viele Einträge"):
        read_setlist_export(data, "x")


def test_backup_with_too_many_setlists_is_refused(monkeypatch):
    """More setlists in a backup than MAX_SETLISTS are refused."""
    monkeypatch.setattr(reader_module, "MAX_SETLISTS", 2)
    with pytest.raises(ForscoreFileError, match="zu viele Setlists"):
        read_backup(make_4sb({"&SET;A": [], "&SET;B": [], "&SET;C": []}))


def test_backup_entry_name_over_max_entry_name_is_refused(monkeypatch):
    """An entry name longer than MAX_ENTRY_NAME is refused."""
    monkeypatch.setattr(reader_module, "MAX_ENTRY_NAME", 5)
    with pytest.raises(ForscoreFileError, match="beschädigt"):
        read_backup(make_4sb({"a.pdf|title": "x"}))


@pytest.mark.parametrize("instruments", [["Horn", "Horn in F"], ["Horn in F", "Horn"]])
def test_split_part_prefers_the_longer_name_at_the_same_place(instruments):
    """With 'Horn' and 'Horn in F' the longer name wins, whatever the order given."""
    assert split_part("Beispielmarsch Horn in F 2", instruments) == (
        "Beispielmarsch",
        "Horn in F 2",
    )
    assert split_part("Beispielmarsch Horn 2", instruments) == ("Beispielmarsch", "Horn 2")


def test_decomposed_texts_are_composed() -> None:
    """Apple's decomposed umlauts (NFD) come out composed (NFC), names and lines alike."""
    title = unicodedata.normalize("NFD", "Böhmische Polka Flügelhorn 1")
    path = unicodedata.normalize("NFD", "Böhmische Polka.pdf")
    setlist = unicodedata.normalize("NFD", "Frühjahr")
    table = {
        f"{path}|title": title,
        f"&SET;{setlist}": [line(title, path)],
        "&SYS;setlistLibraries": {setlist: unicodedata.normalize("NFD", "Musterhausen Süd")},
    }
    backup = read_backup(make_4sb(table))
    (item,) = backup.files
    (read,) = backup.setlists
    assert item.title == "Böhmische Polka Flügelhorn 1"
    assert read.items[0].file_path == item.file_path == "Böhmische Polka.pdf"
    assert (read.name, read.library) == ("Frühjahr", "Musterhausen Süd")
    assert split_part(item.title, ["Flügelhorn"]) == ("Böhmische Polka", "Flügelhorn 1")


def test_part_abbreviations_cut_the_part_off_the_title():
    """With the abbreviations as names 'Abendwalzer Flgh 1' is the title and the part 'Flgh 1'."""
    assert split_part("Abendwalzer Flgh 1", PART_ABBREVIATIONS) == ("Abendwalzer", "Flgh 1")


@pytest.mark.parametrize(
    "title", ["Klangbild", "Parkpolka", "Im Park", "Kleiner Marsch", "Pkw Polka"]
)
def test_short_abbreviations_do_not_cut_inside_a_word(title):
    """'Kl' and 'Pk' only count as words of their own, so words that contain them stay whole."""
    assert split_part(title, PART_ABBREVIATIONS) == (title, None)


def streamed_top(path: Path, pdf: bytes) -> tuple[dict, dict]:
    """Builds the same ``$top`` twice: once with a file-backed PDF, once with plain bytes.

    :param path: File to write the PDF to.
    :param pdf: The PDF bytes.
    :return: ``(top with PaddedData, top with bytes)``.
    """
    path.write_bytes(pdf)
    padded = {"files": [{"name": "a.pdf", "pdfData": PaddedData.of(path)}], "n": 1}
    plain = {"files": [{"name": "a.pdf", "pdfData": bytes(len(pdf)) + pdf}], "n": 1}
    return padded, plain


def exported(name: str, pdf: bytes | Path) -> ExportedFile:
    """Builds a file of an export with minimal metadata.

    :param name: File name in forScore.
    :param pdf: The PDF as bytes or as a file.
    :return: The file.
    """
    return ExportedFile(ScoreMetadata(file_path=name, title=name.removesuffix(".pdf")), pdf)


def test_streamed_archive_is_byte_identical_to_the_in_memory_one(tmp_path: Path):
    """``write_gzip_archive`` with PaddedData unpacks to exactly the plist ``archive`` builds."""
    padded, plain = streamed_top(tmp_path / "a.pdf", make_pdf() + b"\n%" + b"x" * 5000)
    target = tmp_path / "out.4ss"

    write_gzip_archive(padded, target)

    assert gzip.decompress(target.read_bytes()) == archive(plain)
    assert archive(padded) == archive(plain)


def test_padded_data_size_and_read(tmp_path: Path):
    """PaddedData is as long as padding plus file, and reads as zeros followed by the file."""
    path = tmp_path / "p.bin"
    path.write_bytes(b"abc")
    data = PaddedData.of(path)
    assert (data.padding, data.length, data.size) == (3, 3, 6)
    assert data.read() == b"\0\0\0abc"


def test_padded_data_refuses_a_file_that_changed(tmp_path: Path):
    """A file that grows or shrinks after the value was made breaks the export loudly.

    The length in the archive is fixed when the value is made; copying a different number of
    bytes would give a broken ``.4ss`` that the cache keeps serving.
    """
    path = tmp_path / "p.bin"
    path.write_bytes(b"abc")
    data = PaddedData.of(path)
    path.write_bytes(b"abcd")
    with pytest.raises(ValueError, match="changed"):
        data.read()
    with pytest.raises(ValueError, match="changed"):
        write_gzip_archive({"files": [{"pdfData": data}]}, tmp_path / "out.4ss")
    path.write_bytes(b"ab")
    with pytest.raises(ValueError, match="changed"):
        write_gzip_archive({"files": [{"pdfData": data}]}, tmp_path / "out.4ss")


def test_file_backed_pdfs_are_read_back_unchanged(tmp_path: Path):
    """An export written with Path PDFs, also mixed with bytes, reads back with every PDF intact."""
    first, second = make_pdf("Eins"), make_pdf("Zwei")
    path = tmp_path / "first.pdf"
    path.write_bytes(first)
    target = tmp_path / "mixed.4ss"
    items = [SetlistItem("Eins", "eins.pdf"), SetlistItem("Zwei", "zwei.pdf")]

    write_setlist_export_file(
        target, items, [exported("eins.pdf", path), exported("zwei.pdf", second)]
    )

    read = read_setlist_export(target.read_bytes(), "x")
    assert {f.metadata.file_path: f.pdf for f in read.files} == {
        "eins.pdf": first,
        "zwei.pdf": second,
    }


def test_streaming_a_large_pdf_keeps_memory_far_below_its_size(tmp_path: Path):
    """Writing an export with a 30 MB file-backed PDF peaks far below 30 MB of Python heap."""
    size = 30 * 1024 * 1024
    path = tmp_path / "big.pdf"
    path.write_bytes(os.urandom(size))
    target = tmp_path / "big.4ss"

    tracemalloc.start()
    try:
        write_setlist_export_file(
            target, [SetlistItem("Gross", "big.pdf")], [exported("big.pdf", path)]
        )
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()

    assert peak < 8 * 1024 * 1024
    assert target.stat().st_size > size


def test_default_compression_is_the_fastest_level(tmp_path: Path):
    """The default level is 1, the gzip header marks it as fastest (XFL 4); level 9 differs."""
    assert STREAM_COMPRESS_LEVEL == 1
    fast, slow = tmp_path / "fast.gz", tmp_path / "slow.gz"
    write_gzip_archive({"n": 1}, fast)
    write_gzip_archive({"n": 1}, slow, compresslevel=9)
    assert fast.read_bytes()[8] == 4
    assert slow.read_bytes()[8] == 2


def test_exported_file_size_for_bytes_and_path(tmp_path: Path):
    """``ExportedFile.size`` is the length of the bytes or of the file."""
    path = tmp_path / "s.pdf"
    path.write_bytes(b"x" * 123)
    assert exported("a.pdf", b"x" * 7).size == 7
    assert exported("b.pdf", path).size == 123


def test_max_pdf_bytes_counts_file_sizes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """PDFs given as files count towards ``MAX_PDF_BYTES``; within the limit they are written."""
    path = tmp_path / "s.pdf"
    path.write_bytes(b"x" * 100)
    items = [SetlistItem("S", "s.pdf")]
    monkeypatch.setattr(writer_module, "MAX_PDF_BYTES", 99)
    with pytest.raises(ValueError, match="too large"):
        write_setlist_export_file(tmp_path / "a.4ss", items, [exported("s.pdf", path)])
    monkeypatch.setattr(writer_module, "MAX_PDF_BYTES", 100)
    write_setlist_export_file(tmp_path / "b.4ss", items, [exported("s.pdf", path)])
    assert (tmp_path / "b.4ss").is_file()
