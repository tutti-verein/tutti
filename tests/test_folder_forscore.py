# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the forScore export of Meine Mappe (#392): writer, plan, web routes and API.

The writer (``tutti.forscore.writer``) is checked by reading its files back with
``read_setlist_export``. The plan (``plan_forscore``) turns a folder into lines and PDFs, the web
route and the API hand the file out with the same rights as the folder, including the choice of
another part for a Notenwart. PDFs are synthetic, clubs and people are invented
(Stadtkapelle Beispielstadt).
"""

import hashlib
import io
import os
import re
import time
import unicodedata
import uuid
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from urllib.parse import unquote

import pymupdf
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import (
    add_member,
    add_piece_entry,
    make_group,
    make_score_set,
    make_setlist,
    make_user,
)
from tests.helpers import log_in
from tests.test_links import own_app
from tests.test_my_folder import (  # noqa: F401 - pytest fixtures shared with the folder tests
    add_part,
    group,
    setlist,
    trumpeter,
)
from tests.test_score_files import instrument_named
from tutti.config import Settings
from tutti.forscore import (
    ExportedFile,
    ScoreMetadata,
    SetlistItem,
    read_setlist_export,
    write_setlist_export,
)
from tutti.forscore import writer as writer_module
from tutti.forscore.archive import gunzip, load_plist, unarchive
from tutti.forscore.writer import export_fields, line_identifier, write_setlist_export_file
from tutti.models import (
    Group,
    Membership,
    Role,
    ScoreFile,
    ScoreFileRole,
    ScoreSet,
    Setlist,
    UsageDaily,
    User,
)
from tutti.modules.noten.delivery import purge_cache
from tutti.modules.noten.folder import forscore as forscore_module
from tutti.modules.noten.folder.forscore import (
    ForscoreTooLargeError,
    _unique,
    export_bytes,
    file_name,
    forscore_cache_directory,
    forscore_cache_key,
    part_choices,
    plan_forscore,
    write_export_file,
)
from tutti.modules.noten.folder.service import FolderFileMissingError, plan_folder
from tutti.modules.noten.setlists.service import mark_played
from tutti.musical_keys import MusicalKey
from tutti.ratelimit import DEFAULT_LIMITS, Limit
from tutti.storage import score_set_directory

UNSAFE_CHARACTERS = set('/\\|:*?"<>')


def synthetic_pdf(pages: int = 1) -> bytes:
    """Draws a PDF with PyMuPDF.

    :param pages: Number of pages.
    :return: Content of the PDF.
    """
    with pymupdf.open() as document:
        for number in range(pages):
            document.new_page().insert_text((72, 72), f"Seite {number + 1}")
        return document.tobytes()


def page_count(pdf: bytes) -> int:
    """Counts the pages of a PDF.

    :param pdf: Content of the PDF.
    :return: Number of pages.
    """
    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        return document.page_count


def full_metadata(name: str = "Beispielmarsch – Horn.pdf") -> ScoreMetadata:
    """Builds metadata with every field the export writes.

    :param name: File name in forScore.
    :return: The metadata.
    """
    return ScoreMetadata(
        file_path=name,
        title="Beispielmarsch – Horn",
        composer="Anna Muster",
        arranger="Ben Beispiel",
        genre="Marsch",
        tags=("Konzert", "Frühling"),
        labels=("Horn",),
        libraries=("Stadtkapelle Beispielstadt",),
        difficulty=2,
        duration_seconds=185,
        tempo_bpm=96,
        time_signature="6/8",
        key=MusicalKey.from_code("Eb"),
    )


def membership_of(db: Session, user: User) -> Membership:
    """Loads the membership of a user.

    :param db: Database session.
    :param user: The member.
    :return: Their membership.
    """
    return db.scalar(select(Membership).where(Membership.user_id == user.id))


def stored_path(settings: Settings) -> Callable[[ScoreSet, ScoreFile], Path]:
    """Builds the function that finds a part in the test's data directory.

    :param settings: Settings holding the data directory.
    :return: Function of score set and file to the stored PDF.
    """

    def path_of(score_set: ScoreSet, score_file: ScoreFile) -> Path:
        """Maps a part to its stored file.

        :param score_set: Score set of the part.
        :param score_file: The part.
        :return: Its path.
        """
        return (
            score_set_directory(settings.data_dir, score_set.group_id, score_set.id)
            / score_file.stored_name
        )

    return path_of


def written_export(export, settings: Settings) -> bytes:
    """Writes an export with PDFs into a file of the test and reads the bytes.

    :param export: The export plan.
    :param settings: Settings holding the data directory.
    :return: Content of the ``.4ss``.
    """
    out = settings.data_dir / f"export-{uuid.uuid4().hex}.4ss"
    out.parent.mkdir(parents=True, exist_ok=True)
    write_export_file(export, stored_path(settings), out)
    return out.read_bytes()


def export_of(db: Session, settings: Settings, plan_setlist: Setlist, user: User, group_name: str):
    """Plans and writes the export with PDFs for a member and reads it back.

    :param db: Database session.
    :param settings: Settings holding the data directory.
    :param plan_setlist: The setlist.
    :param user: The member whose parts go into the folder.
    :param group_name: Name of the group, the library.
    :return: The export as read from the written file.
    """
    plan = plan_folder(plan_setlist, membership_of(db, user).instruments)
    export = plan_forscore(plan, group_name)
    return read_setlist_export(written_export(export, settings), plan_setlist.name)


def downloads(db: Session, group: Group) -> int:  # noqa: F811
    """Sums the counted downloads of a group.

    :param db: Database session.
    :param group: The group.
    :return: Counter ``downloads`` over all days.
    """
    return db.scalar(
        select(func.coalesce(func.sum(UsageDaily.value), 0)).where(
            UsageDaily.group_id == group.id, UsageDaily.metric == "downloads"
        )
    )


def forscore_cache(settings: Settings, setlist: Setlist) -> list[Path]:  # noqa: F811
    """Lists the built exports in the cache of the setlist's group.

    :param settings: Settings holding the data directory.
    :param setlist: The setlist.
    :return: Finished ``.4ss`` files.
    """
    directory = forscore_cache_directory(settings.data_dir, setlist.group_id)
    return sorted(directory.glob("*.4ss"))


def disposition_name(response) -> str:
    """Reads the file name out of ``Content-Disposition``.

    :param response: Response of a download.
    :return: The decoded name.
    """
    return unquote(response.headers["content-disposition"].split("''", 1)[1])


@pytest.fixture
def horn_keeper(db_session: Session, group: Group) -> User:  # noqa: F811
    """Creates a Notenwart without instruments, who may choose any part.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The user.
    """
    user = make_user(db_session, "Notenwart")
    add_member(db_session, group, user, Role.EDITOR, extra_roles=())
    return user


@pytest.fixture
def horn_key(setlist: Setlist) -> str:  # noqa: F811
    """Finds the key of the part "Horn in F" of the setlist.

    :param setlist: The setlist of the folder tests.
    :return: Value of the query parameter ``part``.
    """
    return next(c.key for c in part_choices(setlist) if c.label == "Horn in F")


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Installs a fake IdP for the API.

    :param app: App under test.
    :param settings: Settings of the test.
    :return: The IdP that signs the tokens.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


def headers_for(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the bearer header of a user.

    :param idp: Fake IdP.
    :param user: The user.
    :return: Header with the token.
    """
    return bearer(idp.token(sub=user.oidc_subject, email=user.email))


# --- writer -----------------------------------------------------------------------------------


def test_writer_round_trip_keeps_metadata_and_pdf() -> None:
    """Every field of a part and its PDF come back unchanged, separators keep ``heading``."""
    pdf = synthetic_pdf(2)
    metadata = full_metadata()
    items = [
        SetlistItem(metadata.title, metadata.file_path),
        SetlistItem("Pause", None, heading=True),
    ]

    data = write_setlist_export(items, [ExportedFile(metadata, pdf)])
    read = read_setlist_export(data, "Frühjahrskonzert")

    assert [(i.title, i.file_path, i.heading) for i in read.setlist.items] == [
        ("Beispielmarsch – Horn", "Beispielmarsch – Horn.pdf", False),
        ("Pause", None, True),
    ]
    assert len(read.files) == 1
    assert read.files[0].pdf == pdf
    back = read.files[0].metadata
    assert (back.title, back.composer, back.arranger, back.genre) == (
        "Beispielmarsch – Horn",
        "Anna Muster",
        "Ben Beispiel",
        "Marsch",
    )
    assert back.tags == ("Konzert", "Frühling")
    assert back.labels == ("Horn",)
    assert back.libraries == ("Stadtkapelle Beispielstadt",)
    assert (back.difficulty, back.duration_seconds, back.tempo_bpm) == (2, 185, 96)
    assert back.time_signature == "6/8"
    assert back.key is not None and back.key.code == "Eb"


def test_writer_without_files_writes_only_the_lines() -> None:
    """An export without PDFs holds the lines and no files."""
    data = write_setlist_export([SetlistItem("Marsch – Horn", "Marsch – Horn.pdf")])

    read = read_setlist_export(data, "Konzert")

    assert [i.file_path for i in read.setlist.items] == ["Marsch – Horn.pdf"]
    assert read.files == ()


def test_export_fields_leave_out_empty_values() -> None:
    """Only the title is written for bare metadata; rating and date added never are."""
    assert export_fields(ScoreMetadata(file_path="a.pdf", title="Titel", rating=5)) == {
        "title": "Titel"
    }


def test_writer_refuses_duplicate_names() -> None:
    """Two files with the same name cannot be told apart by forScore."""
    files = [ExportedFile(full_metadata("a.pdf"), synthetic_pdf()) for _ in range(2)]

    with pytest.raises(ValueError, match="unique"):
        write_setlist_export([], files)


def test_writer_refuses_a_pipe_in_a_name() -> None:
    """``|`` separates file and field in the archive, so a name with it is refused."""
    files = [ExportedFile(full_metadata("a|b.pdf"), synthetic_pdf())]

    with pytest.raises(ValueError, match=r"'\|'"):
        write_setlist_export([], files)


def test_writer_refuses_pdfs_over_the_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """PDFs together above ``MAX_PDF_BYTES`` are refused before anything is written."""
    monkeypatch.setattr(writer_module, "MAX_PDF_BYTES", 10)

    with pytest.raises(ValueError, match="too large"):
        metadata = full_metadata()
        write_setlist_export(
            [SetlistItem(metadata.title, metadata.file_path)],
            [ExportedFile(metadata, synthetic_pdf())],
        )


def test_same_line_gets_the_same_identifier() -> None:
    """The identifier comes from position, title and file, so exports agree; own ids win."""
    item = SetlistItem("Marsch – Horn", "Marsch – Horn.pdf")

    assert line_identifier(0, item) == line_identifier(0, SetlistItem(item.title, item.file_path))
    assert line_identifier(0, item) != line_identifier(1, item)
    assert line_identifier(0, item) != line_identifier(0, SetlistItem("Walzer – Horn", None))
    assert line_identifier(3, SetlistItem("x", None, identifier="ABC")) == "ABC"
    first = read_setlist_export(write_setlist_export([item]), "a").setlist.items[0]
    second = read_setlist_export(write_setlist_export([item]), "a").setlist.items[0]
    assert first.identifier == second.identifier == line_identifier(0, item)


UUID_PATTERN = re.compile(r"^[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}$")


def raw_top(data: bytes) -> dict:
    """Decodes an export into the raw ``$top`` entries, without the reader's normalising.

    :param data: The gzip-compressed ``.4ss``.
    :return: ``setlist`` and, with PDFs, ``files`` as written.
    """
    return unarchive(load_plist(gunzip(data, 50 * 1024 * 1024)))


def test_separator_gets_an_upper_case_uuid_as_file_path() -> None:
    """A separator gets a non-empty upper-case UUID as ``FilePath``, not its identifier."""
    items = [SetlistItem("Pause nach der Ouvertüre", None, heading=True)]

    line = raw_top(write_setlist_export(items))["setlist"][0]

    assert UUID_PATTERN.match(line["FilePath"])
    assert line["FilePath"] != line["Identifier"]
    assert line["Placeholder"] == 1


def test_separator_file_path_is_stable_and_depends_on_the_title() -> None:
    """The same position and title give the same path in two exports, other titles other paths."""
    items = [
        SetlistItem("Pause", None, heading=True),
        SetlistItem("Zugabe", None, heading=True),
    ]

    first = raw_top(write_setlist_export(items))["setlist"]
    second = raw_top(write_setlist_export(items))["setlist"]

    assert [line["FilePath"] for line in first] == [line["FilePath"] for line in second]
    assert first[0]["FilePath"] != first[1]["FilePath"]


def test_file_names_with_umlauts_are_written_decomposed() -> None:
    """Line paths and ``<name>|<field>`` keys are NFD even for NFC input, and they match."""
    name = unicodedata.normalize("NFC", "Ouvertüre zur Hauptprobe – Horn.pdf")
    assert name != unicodedata.normalize("NFD", name)
    metadata = full_metadata(name)

    top = raw_top(
        write_setlist_export(
            [SetlistItem(metadata.title, name)], [ExportedFile(metadata, synthetic_pdf())]
        )
    )

    decomposed = unicodedata.normalize("NFD", name)
    assert top["setlist"][0]["FilePath"] == decomposed
    prefixes = {key.partition("|")[0] for key in top["files"][0] if key != "pdfData"}
    assert prefixes == {decomposed}


def paired_export() -> tuple[bytes, ScoreMetadata, ScoreMetadata, bytes, bytes]:
    """Builds an export whose lines are piece A, separator, piece B, piece A again, separator.

    :return: The export, the metadata of A and B and the PDFs of A and B.
    """
    name_a = unicodedata.normalize("NFC", "Ouvertüre zur Hauptprobe – Horn.pdf")
    meta_a = full_metadata(name_a)
    meta_b = full_metadata("Beispielwalzer – Horn.pdf")
    pdf_a, pdf_b = synthetic_pdf(1), synthetic_pdf(2)
    items = [
        SetlistItem("Ouvertüre", name_a),
        SetlistItem("Pause", None, heading=True),
        SetlistItem("Walzer", meta_b.file_path),
        SetlistItem("Ouvertüre als Zugabe", name_a),
        SetlistItem("Ende", None, heading=True),
    ]
    data = write_setlist_export(items, [ExportedFile(meta_a, pdf_a), ExportedFile(meta_b, pdf_b)])
    return data, meta_a, meta_b, pdf_a, pdf_b


def test_files_are_paired_with_the_lines_by_position() -> None:
    """Each line has one ``files`` entry: the file's entry at the first line of a piece, empty at
    a separator and at a piece that comes again (forScore links it to the PDF it already has)."""
    data, meta_a, meta_b, _, _ = paired_export()

    files = raw_top(data)["files"]

    assert len(files) == 5
    assert files[1] == {} and files[3] == {} and files[4] == {}
    prefix_a = unicodedata.normalize("NFD", meta_a.file_path)
    prefix_b = unicodedata.normalize("NFD", meta_b.file_path)
    for index, prefix in ((0, prefix_a), (2, prefix_b)):
        assert "pdfData" in files[index]
        assert {k.partition("|")[0] for k in files[index] if k != "pdfData"} == {prefix}


def test_paired_export_reads_back_each_file_once_in_order() -> None:
    """A repeated file and the empty entries do not show up in the files, the lines stay five."""
    data, meta_a, meta_b, pdf_a, pdf_b = paired_export()

    read = read_setlist_export(data, "Probe")

    assert [f.metadata.file_path for f in read.files] == [meta_a.file_path, meta_b.file_path]
    assert [f.pdf for f in read.files] == [pdf_a, pdf_b]
    assert len(read.setlist.items) == 5
    assert [i.heading for i in read.setlist.items] == [False, True, False, False, True]


def test_size_limit_counts_a_repeated_piece_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """With a limit between one and two PDF sizes a piece fits, also when it comes twice."""
    metadata = full_metadata()
    pdf = synthetic_pdf()
    monkeypatch.setattr(writer_module, "MAX_PDF_BYTES", len(pdf) + len(pdf) // 2)
    line = SetlistItem(metadata.title, metadata.file_path)

    once = write_setlist_export([line], [ExportedFile(metadata, pdf)])
    assert len(raw_top(once)["files"]) == 1

    twice = raw_top(write_setlist_export([line, line], [ExportedFile(metadata, pdf)]))["files"]
    assert "pdfData" in twice[0] and twice[1] == {}

    with pytest.raises(ValueError, match="too large"):
        write_setlist_export(
            [line], [ExportedFile(metadata, pdf), ExportedFile(full_metadata("Zweiter.pdf"), pdf)]
        )


def test_export_without_files_has_no_files_key() -> None:
    """Without PDFs the archive holds only ``setlist``, not even an empty ``files``."""
    items = [SetlistItem("Marsch", "Marsch.pdf"), SetlistItem("Pause", None, heading=True)]

    assert "files" not in raw_top(write_setlist_export(items))


def test_read_back_gives_composed_paths_that_match_and_bare_separators() -> None:
    """The reader returns NFC paths equal for line and file; separators have no file path."""
    name = unicodedata.normalize("NFC", "Ouvertüre zur Hauptprobe – Horn.pdf")
    metadata = full_metadata(name)
    items = [
        SetlistItem(metadata.title, name),
        SetlistItem("Pause", None, heading=True),
    ]

    read = read_setlist_export(
        write_setlist_export(items, [ExportedFile(metadata, synthetic_pdf())]), "Probe"
    )

    assert read.setlist.items[0].file_path == name
    assert read.files[0].metadata.file_path == name
    assert (read.setlist.items[1].heading, read.setlist.items[1].file_path) == (True, None)


# --- plan -------------------------------------------------------------------------------------


def test_plan_has_a_line_per_part_and_separators(
    db_session: Session,
    group: Group,  # noqa: F811
    trumpeter: User,  # noqa: F811
    setlist: Setlist,  # noqa: F811
) -> None:
    """A part is a line "<piece> – <part>", a piece without part and a heading are separators."""
    plan = plan_folder(setlist, membership_of(db_session, trumpeter).instruments)

    export = plan_forscore(plan, group.name)

    assert [(i.title, i.heading, i.file_path is None) for i in export.items] == [
        ("Marsch – Trompete in B 2", False, False),
        ("Pause", True, True),
        ("Walzer – keine Stimme", True, True),
        ("Polka – keine Stimme", True, True),
    ]
    assert len(export.parts) == 1


def test_parts_of_one_instrument_are_merged_into_one_pdf(
    db_session: Session,
    settings: Settings,
    group: Group,  # noqa: F811
    horn_keeper: User,
    setlist: Setlist,  # noqa: F811
    horn_key: str,
) -> None:
    """Two files of the same part become one line and one PDF with the sum of the pages."""
    march = setlist.entries[0].score_set
    extra = synthetic_pdf(3)
    path = score_set_directory(settings.data_dir, march.group_id, march.id) / "Horn_extra.pdf"
    path.write_bytes(extra)
    db_session.add(
        ScoreFile(
            score_set_id=march.id,
            role=ScoreFileRole.PART,
            instrument_id=instrument_named(db_session, "Horn").id,
            tuning="F",
            part=None,
            stored_name=path.name,
            sha256=hashlib.sha256(extra).hexdigest(),
            size_bytes=len(extra),
            page_count=3,
        )
    )
    db_session.commit()
    db_session.refresh(march)
    choice = next(c for c in part_choices(setlist) if c.key == horn_key)
    export = plan_forscore(plan_folder(setlist, [choice]), group.name)

    read = read_setlist_export(written_export(export, settings), "x")

    horn_march = [f for f in read.files if f.metadata.title == "Marsch – Horn in F"]
    assert len(horn_march) == 1
    assert page_count(horn_march[0].pdf) == 4 + 3
    assert [i.title for i in read.setlist.items].count("Marsch – Horn in F") == 1


def test_file_names_are_stable_and_safe(
    db_session: Session,
    settings: Settings,
    group: Group,  # noqa: F811
    trumpeter: User,  # noqa: F811
) -> None:
    """The name depends on piece and part only and holds none of ``/\\|:*?"<>``."""
    odd = make_setlist(db_session, group, "Seltsam")
    score_set = make_score_set(db_session, group, 'A/B\\C|D:E*F?G"H<I>', archive_number="Z-1")
    add_part(db_session, settings, score_set, "Trompete in B", 2, 1)
    add_piece_entry(db_session, odd, score_set)
    plan = plan_folder(odd, membership_of(db_session, trumpeter).instruments)

    first = plan_forscore(plan, group.name).items[0].file_path
    second = plan_forscore(plan, group.name).items[0].file_path

    assert first == second and first.endswith(".pdf")
    assert not UNSAFE_CHARACTERS & set(first)
    assert file_name("Marsch", "Horn in F", score_set) == "Marsch – Horn in F (Z-1).pdf"
    assert not UNSAFE_CHARACTERS & set(file_name('x/y|z:"w"', "a*b", score_set))


def test_two_sets_with_the_same_title_get_the_archive_number(
    db_session: Session,
    settings: Settings,
    group: Group,  # noqa: F811
    trumpeter: User,  # noqa: F811
) -> None:
    """Names must be unique in an export: every name carries the archive number of its set."""
    both = make_setlist(db_session, group, "Doppelt")
    for number in ("A-10", "A-11"):
        score_set = make_score_set(db_session, group, "Beispielmarsch", archive_number=number)
        add_part(db_session, settings, score_set, "Trompete in B", 2, 1)
        add_piece_entry(db_session, both, score_set)

    read = export_of(db_session, settings, both, trumpeter, group.name)

    names = [i.file_path for i in read.setlist.items]
    assert names == [
        "Beispielmarsch – Trompete in B 2 (A-10).pdf",
        "Beispielmarsch – Trompete in B 2 (A-11).pdf",
    ]
    assert {f.metadata.file_path for f in read.files} == set(names)


def test_names_do_not_depend_on_the_order_in_a_setlist(
    db_session: Session,
    settings: Settings,
    group: Group,  # noqa: F811
    trumpeter: User,  # noqa: F811
) -> None:
    """The same score set has the same name in every setlist; without archive number the name
    carries the first 8 characters of the id."""
    first = make_score_set(db_session, group, "Beispielmarsch", archive_number="A-20")
    second = make_score_set(db_session, group, "Beispielmarsch", archive_number="A-21")
    nameless = make_score_set(db_session, group, "Beispielmarsch")
    for score_set in (first, second, nameless):
        add_part(db_session, settings, score_set, "Trompete in B", 2, 1)
    only_second = make_setlist(db_session, group, "Nur zweiter")
    add_piece_entry(db_session, only_second, second)
    reversed_order = make_setlist(db_session, group, "Umgekehrt")
    for score_set in (nameless, second, first):
        add_piece_entry(db_session, reversed_order, score_set)

    alone = export_of(db_session, settings, only_second, trumpeter, group.name)
    both = export_of(db_session, settings, reversed_order, trumpeter, group.name)

    assert alone.setlist.items[0].file_path == "Beispielmarsch – Trompete in B 2 (A-21).pdf"
    assert [i.file_path for i in both.setlist.items] == [
        f"Beispielmarsch – Trompete in B 2 ({nameless.id.hex[:8]}).pdf",
        "Beispielmarsch – Trompete in B 2 (A-21).pdf",
        "Beispielmarsch – Trompete in B 2 (A-20).pdf",
    ]


def test_a_piece_twice_in_the_setlist_is_one_file(
    db_session: Session,
    settings: Settings,
    group: Group,  # noqa: F811
    trumpeter: User,  # noqa: F811
    setlist: Setlist,  # noqa: F811
) -> None:
    """The same score set as an encore gives two lines with one file name but one PDF."""
    add_piece_entry(db_session, setlist, setlist.entries[0].score_set)
    plan = plan_folder(setlist, membership_of(db_session, trumpeter).instruments)

    export = plan_forscore(plan, group.name)
    read = read_setlist_export(written_export(export, settings), setlist.name)

    lines = [i for i in export.items if not i.heading]
    assert len(lines) == 2 and lines[0].file_path == lines[1].file_path
    assert len(export.parts) == 1
    assert len(read.files) == 1


def test_a_piece_twice_has_one_files_entry_per_line(
    db_session: Session,
    settings: Settings,
    group: Group,  # noqa: F811
    trumpeter: User,  # noqa: F811
    setlist: Setlist,  # noqa: F811
) -> None:
    """The raw file pairs ``files`` with the lines: one entry each, the PDF only at the first line
    of a piece, empty ones at separators and at the piece played again."""
    add_piece_entry(db_session, setlist, setlist.entries[0].score_set)
    plan = plan_folder(setlist, membership_of(db_session, trumpeter).instruments)
    export = plan_forscore(plan, group.name)

    files = raw_top(written_export(export, settings))["files"]

    assert len(files) == len(export.items)
    seen: set[str] = set()
    for item, entry in zip(export.items, files, strict=True):
        first = not item.heading and item.file_path not in seen
        assert ("pdfData" in entry) == first
        assert first or entry == {}
        seen.add(item.file_path or "")
    assert sum("pdfData" in entry for entry in files) == len(export.parts)


def test_unique_ignores_case_and_counts_up() -> None:
    """Names that differ only in case collide (an iPad does not tell them apart), the next gets
    " 2" before ``.pdf``."""
    used: set[str] = set()

    assert _unique("Marsch (A-1).pdf", used) == "Marsch (A-1).pdf"
    assert _unique("marsch (a-1).pdf", used) == "marsch (a-1) 2.pdf"
    assert _unique("MARSCH (A-1).pdf", used) == "MARSCH (A-1) 3.pdf"


def test_export_without_pdfs_takes_only_the_plan(
    db_session: Session,
    group: Group,  # noqa: F811
    trumpeter: User,  # noqa: F811
    setlist: Setlist,  # noqa: F811
) -> None:
    """``export_bytes(plan)`` holds the lines and no PDFs."""
    plan = plan_folder(setlist, membership_of(db_session, trumpeter).instruments)

    read = read_setlist_export(export_bytes(plan_forscore(plan, group.name)), setlist.name)

    assert read.files == () and len(read.setlist.items) == 4


def test_size_is_checked_again_after_merging(
    db_session: Session,
    settings: Settings,
    group: Group,  # noqa: F811
    trumpeter: User,  # noqa: F811
    setlist: Setlist,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stored sizes within the limit do not help when the real PDF is larger: too large."""
    for entry in setlist.entries:
        if entry.score_set is not None:
            for score_file in entry.score_set.files:
                score_file.size_bytes = 1
    db_session.commit()
    monkeypatch.setattr(forscore_module, "MAX_PDF_BYTES", 100)
    export = plan_forscore(
        plan_folder(setlist, membership_of(db_session, trumpeter).instruments), group.name
    )

    with pytest.raises(ForscoreTooLargeError):
        write_export_file(export, stored_path(settings), settings.data_dir / "big.4ss")


def test_other_writer_errors_are_not_reported_as_too_large(
    db_session: Session,
    settings: Settings,
    group: Group,  # noqa: F811
    trumpeter: User,  # noqa: F811
    setlist: Setlist,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A ``ValueError`` of the writer for another reason stays a ``ValueError``."""

    def broken(*args: object, **kwargs: object) -> None:
        """Fails like the writer does for a bad name.

        :raises ValueError: always.
        """
        raise ValueError("boom")

    monkeypatch.setattr(forscore_module, "write_setlist_export_file", broken)
    export = plan_forscore(
        plan_folder(setlist, membership_of(db_session, trumpeter).instruments), group.name
    )

    with pytest.raises(ValueError, match="boom"):
        write_export_file(export, stored_path(settings), settings.data_dir / "x.4ss")


def test_streamed_file_reads_back_like_the_in_memory_export(tmp_path: Path) -> None:
    """``write_setlist_export_file`` and ``write_setlist_export`` give the same content."""
    metadata = full_metadata()
    items = [
        SetlistItem(metadata.title, metadata.file_path),
        SetlistItem("Pause", None, heading=True),
    ]
    files = [ExportedFile(metadata, synthetic_pdf(2))]
    target = tmp_path / "streamed.4ss"

    write_setlist_export_file(target, items, files)
    streamed = read_setlist_export(target.read_bytes(), "x")
    in_memory = read_setlist_export(write_setlist_export(items, files), "x")

    assert streamed == in_memory
    assert streamed.files[0].pdf == files[0].pdf


def test_cache_key_contains_the_format_version(
    db_session: Session,
    group: Group,  # noqa: F811
    trumpeter: User,  # noqa: F811
    setlist: Setlist,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A new ``FORSCORE_FORMAT_VERSION`` gives another cache file name."""
    export = plan_forscore(
        plan_folder(setlist, membership_of(db_session, trumpeter).instruments), group.name
    )
    before = forscore_cache_key(export)

    monkeypatch.setattr(
        forscore_module, "FORSCORE_FORMAT_VERSION", forscore_module.FORSCORE_FORMAT_VERSION + 1
    )

    assert forscore_cache_key(export) != before


def test_default_limit_of_forscore_is_ten_per_minute() -> None:
    """The default limit ``forscore`` allows 10 exports with PDFs per 60 seconds."""
    assert DEFAULT_LIMITS["forscore"] == Limit(10, 60)


def test_plan_carries_the_fields_of_the_piece(
    db_session: Session,
    settings: Settings,
    group: Group,  # noqa: F811
    trumpeter: User,  # noqa: F811
) -> None:
    """Difficulty "mittel" is 2, key code "Eb" the key, the label the instrument, the library the
    group, the other fields come from the piece."""
    rich = make_setlist(db_session, group, "Reich")
    score_set = make_score_set(
        db_session,
        group,
        "Beispielmarsch",
        composer="Anna Muster",
        arranger="Ben Beispiel",
        genre="Marsch",
        archive_number="R-1",
    )
    piece = score_set.piece
    piece.tags = ["Konzert", "Frühling"]
    piece.difficulty = "mittel"
    piece.duration_seconds = 185
    piece.tempo_bpm = 96
    piece.time_signature = "6/8"
    piece.musical_key = "Eb"
    db_session.commit()
    add_part(db_session, settings, score_set, "Trompete in B", 2, 1)
    add_piece_entry(db_session, rich, score_set)

    read = export_of(db_session, settings, rich, trumpeter, group.name)

    meta = read.files[0].metadata
    assert meta.title == "Beispielmarsch – Trompete in B 2"
    assert (meta.composer, meta.arranger, meta.genre) == ("Anna Muster", "Ben Beispiel", "Marsch")
    assert meta.tags == ("Konzert", "Frühling")
    assert meta.labels == ("Trompete",)
    assert meta.libraries == (group.name,)
    assert (meta.difficulty, meta.duration_seconds, meta.tempo_bpm) == (2, 185, 96)
    assert meta.time_signature == "6/8"
    assert meta.key is not None and meta.key.code == "Eb"


def test_played_setlist_exports_the_frozen_title_and_tempo(
    db_session: Session,
    settings: Settings,
    group: Group,  # noqa: F811
    trumpeter: User,  # noqa: F811
) -> None:
    """A played setlist keeps title and tempo of its snapshot after the piece was changed."""
    played = make_setlist(db_session, group, "Gespielt")
    score_set = make_score_set(db_session, group, "Alter Titel", archive_number="G-1")
    score_set.piece.tempo_bpm = 100
    db_session.commit()
    add_part(db_session, settings, score_set, "Trompete in B", 2, 1)
    add_piece_entry(db_session, played, score_set)
    mark_played(db_session, played)
    score_set.piece.title = "Neuer Titel"
    score_set.piece.tempo_bpm = 140
    db_session.commit()

    read = export_of(db_session, settings, played, trumpeter, group.name)

    assert read.setlist.items[0].title == "Alter Titel – Trompete in B 2"
    assert read.files[0].metadata.title == "Alter Titel – Trompete in B 2"
    assert read.files[0].metadata.tempo_bpm == 100


# --- web --------------------------------------------------------------------------------------


def test_forscore_download_with_pdfs_is_readable_and_cached(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,  # noqa: F811
    trumpeter: User,  # noqa: F811
    setlist: Setlist,  # noqa: F811
) -> None:
    """200 with a readable ``.4ss`` and its name, the second call comes from the cache file and
    each call with PDFs is counted as a download."""
    log_in(client, trumpeter, settings)
    url = f"/g/beispiel/folder/{setlist.id}/forscore.4ss"

    first = client.get(url)
    built = forscore_cache(settings, setlist)
    # Without the stored parts a second build would fail with 404, a cache hit does not need them
    for pdf in (settings.data_dir / str(setlist.group_id)).rglob("Trompete_in_B-*.pdf"):
        pdf.unlink()
    second = client.get(url)

    assert first.status_code == second.status_code == 200
    assert disposition_name(first) == "Frühjahrskonzert.4ss"
    read = read_setlist_export(first.content, setlist.name)
    assert [i.title for i in read.setlist.items][0] == "Marsch – Trompete in B 2"
    assert page_count(read.files[0].pdf) == 2
    assert second.content == first.content
    assert len(built) == 1 and forscore_cache(settings, setlist) == built
    assert downloads(db_session, group) == 2


def test_forscore_download_without_pdfs_has_no_files_and_is_not_counted(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,  # noqa: F811
    trumpeter: User,  # noqa: F811
    setlist: Setlist,  # noqa: F811
) -> None:
    """``pdfs=false`` gives the lines only, no cache file and no counted download."""
    log_in(client, trumpeter, settings)

    response = client.get(f"/g/beispiel/folder/{setlist.id}/forscore.4ss?pdfs=false")

    assert response.status_code == 200
    read = read_setlist_export(response.content, setlist.name)
    assert read.files == ()
    assert [i.file_path for i in read.setlist.items][0] == "Marsch – Trompete in B 2 (A-1).pdf"
    assert forscore_cache(settings, setlist) == []
    assert downloads(db_session, group) == 0


@pytest.mark.parametrize("pdfs", ["true", "false"])
def test_member_without_parts_gets_409(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,  # noqa: F811
    setlist: Setlist,  # noqa: F811
    pdfs: str,
) -> None:
    """A member without instruments has nothing to export, with and without PDFs."""
    user = make_user(db_session, "Ohne Instrument")
    add_member(db_session, group, user, Role.MEMBER)
    log_in(client, user, settings)

    response = client.get(f"/g/beispiel/folder/{setlist.id}/forscore.4ss?pdfs={pdfs}")

    assert response.status_code == 409


def test_too_large_pdfs_give_409_but_the_export_without_pdfs_works(
    client: TestClient,
    settings: Settings,
    trumpeter: User,  # noqa: F811
    setlist: Setlist,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Above ``MAX_PDF_BYTES`` the export with PDFs answers 409, the one without is still fine."""
    monkeypatch.setattr(forscore_module, "MAX_PDF_BYTES", 1)
    log_in(client, trumpeter, settings)
    url = f"/g/beispiel/folder/{setlist.id}/forscore.4ss"

    assert client.get(url).status_code == 409
    assert client.get(f"{url}?pdfs=false").status_code == 200
    assert forscore_cache(settings, setlist) == []


def test_forscore_route_hides_the_setlist_from_outsiders(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    setlist: Setlist,  # noqa: F811
) -> None:
    """Someone who is not a member of the group gets 404."""
    log_in(client, make_user(db_session, "Fremder"), settings)

    assert client.get(f"/g/beispiel/folder/{setlist.id}/forscore.4ss").status_code == 404


def test_part_parameter_needs_the_right_and_a_known_part(
    client: TestClient,
    settings: Settings,
    trumpeter: User,  # noqa: F811
    horn_keeper: User,
    setlist: Setlist,  # noqa: F811
    horn_key: str,
) -> None:
    """A member without ``noten.schreiben`` gets 403 for ``part``, a Notenwart 404 for a part
    the setlist does not have."""
    url = f"/g/beispiel/folder/{setlist.id}/forscore.4ss"
    log_in(client, trumpeter, settings)
    assert client.get(f"{url}?part={horn_key}").status_code == 403

    log_in(client, horn_keeper, settings)
    assert client.get(f"{url}?part={uuid.uuid4()}::").status_code == 404


def test_part_of_another_group_reaches_nothing(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    horn_keeper: User,
    setlist: Setlist,  # noqa: F811
) -> None:
    """A valid key of a part that only a setlist of another group has gives 404, not its files."""
    other = make_group(db_session, "musterhausen")
    tuba_set = make_score_set(db_session, other, "Tubakonzert")
    add_part(db_session, settings, tuba_set, "Tuba", None, 1)
    other_setlist = make_setlist(db_session, other, "Sommerfest")
    add_piece_entry(db_session, other_setlist, tuba_set)
    tuba_key = next(c.key for c in part_choices(other_setlist) if c.label == "Tuba")
    assert tuba_key not in {c.key for c in part_choices(setlist)}
    log_in(client, horn_keeper, settings)

    for url in (
        f"/g/beispiel/folder/{setlist.id}?part={tuba_key}",
        f"/g/beispiel/folder/{setlist.id}/download?part={tuba_key}",
        f"/g/beispiel/folder/{setlist.id}/forscore.4ss?part={tuba_key}",
        f"/g/beispiel/folder/{other_setlist.id}/forscore.4ss?part={tuba_key}",
    ):
        assert client.get(url).status_code == 404, url


def test_notenwart_exports_the_chosen_part_under_its_name(
    client: TestClient,
    settings: Settings,
    horn_keeper: User,
    setlist: Setlist,  # noqa: F811
    horn_key: str,
) -> None:
    """With ``part`` the folder holds the chosen part, the file is "<setlist> – <part>.4ss"."""
    log_in(client, horn_keeper, settings)

    response = client.get(f"/g/beispiel/folder/{setlist.id}/forscore.4ss?part={horn_key}")

    assert response.status_code == 200
    assert disposition_name(response) == "Frühjahrskonzert – Horn in F.4ss"
    read = read_setlist_export(response.content, setlist.name)
    assert [i.title for i in read.setlist.items] == [
        "Marsch – Horn in F",
        "Pause",
        "Walzer – keine Stimme",
        "Polka – Horn in F",
    ]
    assert {f.metadata.title for f in read.files} == {"Marsch – Horn in F", "Polka – Horn in F"}


def test_forscore_with_pdfs_is_rate_limited_to_429(
    settings: Settings,
    db_session: Session,
    trumpeter: User,  # noqa: F811
    setlist: Setlist,  # noqa: F811
) -> None:
    """With ``forscore=1/60`` the second export with PDFs of a user answers 429."""
    application = own_app(
        settings, db_session, FakeIdp(), rate_limits_enabled=True, rate_limits="forscore=1/60"
    )

    with TestClient(application) as limited:
        log_in(limited, trumpeter, settings)
        url = f"/g/beispiel/folder/{setlist.id}/forscore.4ss"
        answers = [limited.get(url).status_code for _ in range(2)]

    assert answers == [200, 429]


def test_forscore_without_pdfs_is_never_rate_limited(
    settings: Settings,
    db_session: Session,
    trumpeter: User,  # noqa: F811
    setlist: Setlist,  # noqa: F811
) -> None:
    """The small export without PDFs does not use the limit ``forscore``."""
    application = own_app(
        settings, db_session, FakeIdp(), rate_limits_enabled=True, rate_limits="forscore=1/60"
    )

    with TestClient(application) as limited:
        log_in(limited, trumpeter, settings)
        url = f"/g/beispiel/folder/{setlist.id}/forscore.4ss?pdfs=false"
        answers = [limited.get(url).status_code for _ in range(3)]

    assert answers == [200, 200, 200]


def test_folder_page_and_download_follow_the_chosen_part(
    client: TestClient,
    settings: Settings,
    horn_keeper: User,
    setlist: Setlist,  # noqa: F811
    horn_key: str,
) -> None:
    """The page shows the chosen part, the merged PDF holds its parts (4 + 1 pages)."""
    log_in(client, horn_keeper, settings)

    page = client.get(f"/g/beispiel/folder/{setlist.id}?part={horn_key}")
    pdf = client.get(f"/g/beispiel/folder/{setlist.id}/download?format=pdf&part={horn_key}")

    assert page.status_code == 200 and "Horn in F" in page.text
    assert pdf.status_code == 200
    assert len(PdfReader(io.BytesIO(pdf.content)).pages) == 5


# --- API --------------------------------------------------------------------------------------


def test_api_parts_lists_the_choices_for_a_notenwart_only(
    client: TestClient,
    idp: FakeIdp,
    trumpeter: User,  # noqa: F811
    horn_keeper: User,
    setlist: Setlist,  # noqa: F811
    horn_key: str,
) -> None:
    """A Notenwart gets each part once with ``key`` and ``label``, a member gets 403."""
    url = f"/api/v1/g/beispiel/folder/{setlist.id}/parts"

    keeper = client.get(url, headers=headers_for(idp, horn_keeper))
    member = client.get(url, headers=headers_for(idp, trumpeter))

    assert keeper.status_code == 200
    assert sorted(p["label"] for p in keeper.json()) == [
        "Horn in F",
        "Trompete in B 1",
        "Trompete in B 2",
    ]
    assert all(p["key"] for p in keeper.json())
    assert horn_key in {p["key"] for p in keeper.json()}
    assert member.status_code == 403


def test_api_forscore_with_a_token_is_readable(
    client: TestClient,
    idp: FakeIdp,
    trumpeter: User,  # noqa: F811
    setlist: Setlist,  # noqa: F811
) -> None:
    """The API hands out a ``.4ss`` that reads back with the member's part."""
    response = client.get(
        f"/api/v1/g/beispiel/folder/{setlist.id}/forscore", headers=headers_for(idp, trumpeter)
    )

    assert response.status_code == 200
    read = read_setlist_export(response.content, setlist.name)
    assert [i.title for i in read.setlist.items][0] == "Marsch – Trompete in B 2"
    assert [f.metadata.title for f in read.files] == ["Marsch – Trompete in B 2"]
    assert client.get(f"/api/v1/g/beispiel/folder/{setlist.id}/forscore").status_code == 401


def test_api_folder_with_part_names_the_part(
    client: TestClient,
    idp: FakeIdp,
    horn_keeper: User,
    setlist: Setlist,  # noqa: F811
    horn_key: str,
) -> None:
    """``?part=`` sets ``part`` in the result and lists the files of that part."""
    headers = headers_for(idp, horn_keeper)
    url = f"/api/v1/g/beispiel/folder/{setlist.id}"

    chosen = client.get(f"{url}?part={horn_key}", headers=headers).json()
    own = client.get(url, headers=headers).json()

    assert chosen["part"] == horn_key
    assert [[f["label"] for f in p["files"]] for p in chosen["pieces"]] == [
        ["Horn in F"],
        [],
        ["Horn in F"],
    ]
    assert own["part"] is None


def add_second_horn_file(db: Session, settings: Settings, plan_setlist: Setlist) -> None:
    """Gives the Horn part of the first piece a second file of three pages.

    :param db: Database session.
    :param settings: Settings holding the data directory.
    :param plan_setlist: The setlist.
    """
    march = plan_setlist.entries[0].score_set
    extra = synthetic_pdf(3)
    path = score_set_directory(settings.data_dir, march.group_id, march.id) / "Horn_extra.pdf"
    path.write_bytes(extra)
    db.add(
        ScoreFile(
            score_set_id=march.id,
            role=ScoreFileRole.PART,
            instrument_id=instrument_named(db, "Horn").id,
            tuning="F",
            part=None,
            stored_name=path.name,
            sha256=hashlib.sha256(extra).hexdigest(),
            size_bytes=len(extra),
            page_count=3,
        )
    )
    db.commit()
    db.refresh(march)


def test_merged_part_leaves_no_work_directory_behind(
    db_session: Session,
    settings: Settings,
    group: Group,  # noqa: F811
    horn_keeper: User,
    setlist: Setlist,  # noqa: F811
    horn_key: str,
    tmp_path: Path,
) -> None:
    """A part of two files is one merged PDF, and the cache directory holds only the export."""
    add_second_horn_file(db_session, settings, setlist)
    choice = next(c for c in part_choices(setlist) if c.key == horn_key)
    export = plan_forscore(plan_folder(setlist, [choice]), group.name)
    out_dir = tmp_path / "cache"
    out_dir.mkdir()
    out = out_dir / "x.4ss"

    write_export_file(export, stored_path(settings), out)

    read = read_setlist_export(out.read_bytes(), "x")
    merged = [f for f in read.files if f.metadata.title == "Marsch – Horn in F"]
    assert [page_count(f.pdf) for f in merged] == [4 + 3]
    assert [p.name for p in out_dir.iterdir()] == ["x.4ss"]


def test_work_directory_is_removed_when_a_file_is_missing(
    db_session: Session,
    settings: Settings,
    group: Group,  # noqa: F811
    horn_keeper: User,
    setlist: Setlist,  # noqa: F811
    horn_key: str,
    tmp_path: Path,
) -> None:
    """A file missing after a merged part raises FolderFileMissingError and leaves nothing."""
    add_second_horn_file(db_session, settings, setlist)
    choice = next(c for c in part_choices(setlist) if c.key == horn_key)
    export = plan_forscore(plan_folder(setlist, [choice]), group.name)
    real = stored_path(settings)
    merged_files = export.parts[0].files
    assert len(merged_files) == 2 and len(export.parts) > 1

    def path_of(score_set: ScoreSet, score_file: ScoreFile) -> Path:
        """Finds the files of the first (merged) part and none of the others.

        :param score_set: Score set of the part.
        :param score_file: The part.
        :return: Its path, or a missing one.
        """
        if score_file in merged_files:
            return real(score_set, score_file)
        return tmp_path / "missing.pdf"

    out_dir = tmp_path / "cache"
    out_dir.mkdir()

    with pytest.raises(FolderFileMissingError):
        write_export_file(export, path_of, out_dir / "x.4ss")

    assert list(out_dir.iterdir()) == []


def test_purge_cache_removes_old_hidden_directories_only(tmp_path: Path) -> None:
    """An old hidden work directory goes; a fresh one and visible directories stay."""
    old = tmp_path / ".old.4ss.abc"
    fresh = tmp_path / ".fresh.4ss.abc"
    visible = tmp_path / "visible"
    for directory in (old, fresh, visible):
        directory.mkdir()
        (directory / "m.pdf").write_bytes(b"x")
    past = time.time() - 3 * 86400
    os.utime(old, (past, past))
    os.utime(visible, (past, past))

    deleted = purge_cache(tmp_path, timedelta(days=1))

    assert deleted == 1
    assert not old.exists()
    assert fresh.is_dir()
    assert visible.is_dir()
