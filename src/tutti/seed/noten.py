# SPDX-License-Identifier: AGPL-3.0-or-later
"""Demo data of the music module: pieces, score sets with parts and lineup, setlists, loans.

Every score set gets a lineup that fits its group (a concert band in Beispielstadt, a brass band
in Musterhausen) and one synthetic PDF per part (``samples.part_pdf``), so the detail page,
downloads, "Meine Mappe" and the offline sync show real files. The status follows from the
lineup as in the app: the waltz lacks "Tenorhorn 2" (incomplete, with a comment saying so), the
evening song has no part yet (missing). Two score sets carry purchase data, one of them with a
receipt; one is lent to another band (with a contact) and overdue, one came back from a member,
one is overdue with the member who also has the clarinet of the inventory, so "Nach Person"
(#433) shows a member with scores and items and a recipient without account. "Fehlende Noten"
(#1467) has a request in every state, among them one for a substitute without account and one for
a piece the archive does not have.
"""

import hashlib
import io
import random
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.conditions import Condition
from tutti.config import Settings
from tutti.filestore import FileStore
from tutti.groups.accounts import default_account
from tutti.loans.service import record_loan
from tutti.models import (
    FolderExport,
    FolderExportFormat,
    FolderExportStatus,
    Group,
    Membership,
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
    User,
)
from tutti.models.base import utc_now
from tutti.modules.noten.catalog.service import SCORE_SET_KIND
from tutti.modules.noten.part_requests import service as part_requests
from tutti.modules.noten.scores.lineup import lineup_status
from tutti.modules.noten.setlists.history import ORIGIN_COPY, note_origin
from tutti.modules.noten.setlists.ordering import sort_entries
from tutti.modules.noten.setlists.service import live_rows, serialize_row
from tutti.modules.noten.setlists.templates import save_as_template
from tutti.modules.noten.setlists.types import create_type, setlist_types
from tutti.purchase import (
    PurchaseValues,
    apply_purchase,
    format_cost,
    set_receipt,
    store_receipt,
)
from tutti.seed.language import english
from tutti.seed.members import instrument_named
from tutti.seed.samples import part_pdf, receipt_pdf
from tutti.storage import receipt_prefix, score_file_key
from tutti.value_lists import SHOP, extend_list

# Contact of the friendly band the polka is lent to, invented like the band (#433)
BAND_CONTACT = "Anna Beispiel, jugend@musterdorf.example"
BAND_CONTACT_EN = "Anna Example, youth@sampletown.example"

# title, composer, arranger, genre, duration in seconds, wanted status
PIECES = [
    ("Marsch der Probenmuffel", "Anna Beispiel", None, "Marsch", 195, ScoreSetStatus.COMPLETE),
    ("Polka vom Notenständer", "Bert Muster", "Clara Probe", "Polka", 210, ScoreSetStatus.COMPLETE),
    ("Walzer für Blech und Holz", "Dora Klang", None, "Walzer", 280, ScoreSetStatus.INCOMPLETE),
    (
        "Ouvertüre zur Hauptprobe",
        "Emil Takt",
        "Clara Probe",
        "Konzert",
        420,
        ScoreSetStatus.COMPLETE,
    ),
    ("Abendlied am Dirigentenpult", "Anna Beispiel", None, "Choral", 160, ScoreSetStatus.MISSING),
]

# Pieces of the English group (#576), same order and roles as ``PIECES`` (the index decides what
# a piece is used for: lineup, loans, setlists); invented like the German ones
ENGLISH_PIECES = [
    ("March of the Rehearsal Rascals", "Anna Example", None, "March", 195, ScoreSetStatus.COMPLETE),
    (
        "Polka from the Music Stand",
        "Bert Sample",
        "Clara Rehearsal",
        "Polka",
        210,
        ScoreSetStatus.COMPLETE,
    ),
    ("Waltz for Brass and Woodwind", "Dora Sound", None, "Waltz", 280, ScoreSetStatus.INCOMPLETE),
    (
        "Overture to the Dress Rehearsal",
        "Emil Beat",
        "Clara Rehearsal",
        "Concert",
        420,
        ScoreSetStatus.COMPLETE,
    ),
    (
        "Evening Hymn at the Conductor's Stand",
        "Anna Example",
        None,
        "Chorale",
        160,
        ScoreSetStatus.MISSING,
    ),
]

# Key, time signature and tempo of the demo pieces (#388), by title in both languages; the
# choral stays empty, so the pages also show a piece without them
MUSICAL_FIELDS: dict[str, tuple[str, str, int]] = {
    "Marsch der Probenmuffel": ("Eb", "2/4", 116),
    "Polka vom Notenständer": ("Bb", "2/4", 126),
    "Walzer für Blech und Holz": ("Ab", "3/4", 168),
    "Ouvertüre zur Hauptprobe": ("Gm", "4/4", 92),
    "March of the Rehearsal Rascals": ("Eb", "2/4", 116),
    "Polka from the Music Stand": ("Bb", "2/4", 126),
    "Waltz for Brass and Woodwind": ("Ab", "3/4", 168),
    "Overture to the Dress Rehearsal": ("Gm", "4/4", 92),
}

# Publisher page and recording of the demo score sets (#530), under the reserved top-level domain
# ".example" so no link leads to a real page; the march has both, the polka only a recording,
# the overture only the publisher page and the others none, so every state shows
WEB_LINKS: dict[str, tuple[str | None, str | None]] = {
    "Marsch der Probenmuffel": (
        "https://verlag.example/noten/marsch-der-probenmuffel",
        "https://video.example/watch?v=probenmuffel",
    ),
    "Polka vom Notenständer": (None, "https://audio.example/track/polka-vom-notenstaender"),
    "Ouvertüre zur Hauptprobe": ("https://verlag.example/noten/ouvertuere-zur-hauptprobe", None),
    "March of the Rehearsal Rascals": (
        "https://publisher.example/scores/march-of-the-rehearsal-rascals",
        "https://video.example/watch?v=rehearsal-rascals",
    ),
    "Polka from the Music Stand": (None, "https://audio.example/track/polka-from-the-music-stand"),
    "Overture to the Dress Rehearsal": (
        "https://publisher.example/scores/overture-to-the-dress-rehearsal",
        None,
    ),
}

# The part an incomplete score set lacks, named in its comment
MISSING_PART = ("Tenorhorn", "2")
# How the comment names it in English; a comment is free text the interface does not translate
MISSING_COMMENT_EN = "Tenor horn 2 is missing"


@dataclass(frozen=True)
class LineupLine:
    """One line of a demo lineup.

    :param instrument: Name of the instrument.
    :param tuning: Its tuning, ``None`` for none.
    :param parts: Part designations, empty for one part.
    """

    instrument: str
    tuning: str | None = None
    parts: tuple[str, ...] = ()


# Lineups per group: the instruments of the members of a group are in its lineup, those of the
# demo users (tutti.demo.users) in both
SCORE_LINE = LineupLine("Partitur/Direktion")
LINEUPS = {
    "beispielstadt": [
        SCORE_LINE,
        LineupLine("Flöte", None, ("1", "2")),
        LineupLine("Klarinette", "B", ("1", "2", "3")),
        LineupLine("Altsaxophon", "Es", ("1", "2")),
        LineupLine("Trompete", "B", ("1", "2")),
        LineupLine("Tenorhorn", "B", ("1", "2")),
        LineupLine("Posaune", None, ("1", "2")),
        LineupLine("Tuba"),
        LineupLine("Schlagwerk"),
    ],
    # The same ensemble as Beispielstadt; instruments are catalog names, shown translated
    "exampleton": [
        SCORE_LINE,
        LineupLine("Flöte", None, ("1", "2")),
        LineupLine("Klarinette", "B", ("1", "2", "3")),
        LineupLine("Altsaxophon", "Es", ("1", "2")),
        LineupLine("Trompete", "B", ("1", "2")),
        LineupLine("Tenorhorn", "B", ("1", "2")),
        LineupLine("Posaune", None, ("1", "2")),
        LineupLine("Tuba"),
        LineupLine("Schlagwerk"),
    ],
    "musterhausen": [
        SCORE_LINE,
        LineupLine("Kornett", "B", ("1", "2")),
        LineupLine("Flügelhorn", "B"),
        LineupLine("Althorn", "Es", ("1", "2")),
        LineupLine("Tenorhorn", "B", ("1", "2")),
        LineupLine("Bariton", "B"),
        LineupLine("Posaune", None, ("1", "2")),
        LineupLine("Tuba"),
        LineupLine("Schlagwerk"),
    ],
}


def ensure_pieces(db: Session, *, english: bool = False) -> list[Piece]:
    """Creates the demo pieces in the default account, or finds them from an earlier run.

    :param db: Database session, the caller commits.
    :param english: The pieces of the English group (#576) instead of the German ones.
    :return: The pieces in the order of ``PIECES`` (or ``ENGLISH_PIECES``).
    """
    account_id = default_account(db).id
    pieces = []
    for title, composer, arranger, genre, duration_seconds, _ in (
        ENGLISH_PIECES if english else PIECES
    ):
        piece = db.scalar(select(Piece).where(Piece.title == title))
        if piece is None:
            piece = Piece(
                account_id=account_id,
                title=title,
                composer=composer,
                arranger=arranger,
                genre=genre,
                duration_seconds=duration_seconds,
            )
            if title in MUSICAL_FIELDS:
                piece.musical_key, piece.time_signature, piece.tempo_bpm = MUSICAL_FIELDS[title]
            db.add(piece)
        pieces.append(piece)
    db.flush()
    return pieces


# One big score set of the concert bands (#904): a full band with 25 lineup lines and 41 parts
# (Posaune 3 is missing), so the detail page shows sections, filter and compact rows.
BIG_PIECE = ("Festouvertüre für großes Orchester", "Fritz Fanfare", None, "Konzert", 540)
BIG_PIECE_EN = ("Grand Festival Overture", "Fiona Fanfare", None, "Concert", 540)
BIG_LINEUP = [
    SCORE_LINE,
    LineupLine("Piccolo"),
    LineupLine("Flöte", None, ("1", "2")),
    LineupLine("Oboe", None, ("1", "2")),
    LineupLine("Fagott", None, ("1", "2")),
    LineupLine("Klarinette", "Es"),
    LineupLine("Klarinette", "B", ("1", "2", "3")),
    LineupLine("Bassklarinette"),
    LineupLine("Altsaxophon", "Es", ("1", "2")),
    LineupLine("Tenorsaxophon", "B"),
    LineupLine("Baritonsaxophon", "Es"),
    LineupLine("Kornett", "B", ("1", "2")),
    LineupLine("Trompete", "B", ("1", "2", "3")),
    LineupLine("Flügelhorn", "B", ("1", "2")),
    LineupLine("Horn", "F", ("1", "2")),
    LineupLine("Althorn", "Es", ("1", "2")),
    LineupLine("Tenorhorn", "B", ("1", "2")),
    LineupLine("Bariton", "B"),
    LineupLine("Euphonium"),
    LineupLine("Posaune", None, ("1", "2", "3")),
    LineupLine("Bassposaune"),
    LineupLine("Tuba"),
    LineupLine("Schlagwerk", None, ("1", "2")),
    LineupLine("Pauken"),
    LineupLine("Mallets"),
]
# The part it lacks (so a section shows a gap), and how the comment names it in English
BIG_MISSING_PART = ("Posaune", "3")
BIG_MISSING_COMMENT_EN = "Trombone 3 is missing"
# Groups that get it: the concert bands
BIG_GROUPS = ("beispielstadt", "exampleton")


def ensure_big_piece(db: Session, *, english: bool = False) -> Piece:
    """Creates the piece of the big demo score set in the default account, or finds it.

    :param db: Database session, the caller commits.
    :param english: The English title instead of the German one (#576).
    :return: The piece.
    """
    title, composer, arranger, genre, duration_seconds = BIG_PIECE_EN if english else BIG_PIECE
    piece = db.scalar(select(Piece).where(Piece.title == title))
    if piece is None:
        piece = Piece(
            account_id=default_account(db).id,
            title=title,
            composer=composer,
            arranger=arranger,
            genre=genre,
            duration_seconds=duration_seconds,
        )
        db.add(piece)
        db.flush()
    return piece


def header_of(line: LineupLine, part: str | None) -> str:
    """Writes the header of a part as a printed part would, e.g. ``Klarinette in B 2``.

    :param line: The lineup line.
    :param part: The part, ``None`` for a line without parts.
    :return: The header text.
    """
    words = [line.instrument]
    if line.tuning:
        words.append(f"in {line.tuning}")
    if part:
        words.append(part)
    return " ".join(words)


def add_files(
    db: Session,
    store: FileStore,
    score_set: ScoreSet,
    lineup: list[LineupLine],
    skip: tuple[str, str] | None,
    page_word: str = "Seite",
) -> None:
    """Gives a score set its lineup and one synthetic PDF per part.

    :param db: Database session, the caller commits.
    :param store: File store for the parts.
    :param score_set: Score set with an id.
    :param lineup: Lines of its lineup.
    :param skip: Instrument and part left out, for an incomplete score set.
    :param page_word: Word before the page number in the PDFs, ``"Page"`` in English (#576).
    """
    title = score_set.piece.title
    for line in lineup:
        instrument = instrument_named(db, line.instrument)
        score_set.lineup.append(
            ScoreSetLineupEntry(
                instrument_id=instrument.id, tuning=line.tuning, parts=list(line.parts)
            )
        )
        for part in line.parts or (None,):
            if skip is not None and (line.instrument, part) == skip:
                continue
            content = part_pdf(header_of(line, part), title, page_word=page_word)
            stored_name = f"{uuid.uuid4().hex}.pdf"
            store.write_bytes(
                score_file_key(score_set.group_id, score_set.id, stored_name), content
            )
            score_set.files.append(
                ScoreFile(
                    role=ScoreFileRole.SCORE if instrument.is_score else ScoreFileRole.PART,
                    instrument_id=instrument.id,
                    tuning=line.tuning,
                    part=part,
                    stored_name=stored_name,
                    sha256=hashlib.sha256(content).hexdigest(),
                    size_bytes=len(content),
                    page_count=2,
                )
            )


def add_receipt(
    settings: Settings, score_set: ScoreSet, shop: str, number: str, *, in_english: bool = False
) -> None:
    """Stores an invented invoice as receipt of a score set.

    :param settings: Settings naming the file store.
    :param score_set: Score set with an id.
    :param shop: Name of the shop.
    :param number: Invoice number.
    :param in_english: Write the line and the file name in English (#576).
    """
    title = score_set.piece.title
    item = f"Score “{title}”" if in_english else f"Notensatz „{title}“"
    lines = [(item, f"{format_cost(score_set.purchase_cost)} €")]
    content = (
        receipt_pdf(shop, number, lines, "Invoice", "Sample data, not a real invoice")
        if in_english
        else receipt_pdf(shop, number, lines)
    )
    stored = store_receipt(
        io.BytesIO(content),
        f"{'Invoice' if in_english else 'Rechnung'} {number}.pdf",
        settings,
        receipt_prefix(score_set.group_id, score_set.id),
    )
    set_receipt(score_set, stored)


def seed_scores(
    db: Session, settings: Settings, store: FileStore, group: Group, pieces: list[Piece]
) -> list[ScoreSet]:
    """Creates the score sets of a group with lineup, parts, comment and purchase data.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store.
    :param store: File store for the parts.
    :param group: The new demo group.
    :param pieces: Pieces in the order of ``PIECES``.
    :return: The score sets in the order of ``PIECES``.
    """
    lineup = LINEUPS.get(group.slug, [SCORE_LINE])
    in_english = english(group)
    score_sets = []
    for number, (piece, values) in enumerate(zip(pieces, PIECES, strict=True), start=1):
        score_set = ScoreSet(
            group_id=group.id,
            piece=piece,
            archive_number=f"A-{number:03d}",
            storage_location=(
                f"Cabinet 1, shelf {number}" if in_english else f"Schrank 1, Fach {number}"
            ),
            status=values[-1],
            publisher_url=WEB_LINKS.get(piece.title, (None, None))[0],
            recording_url=WEB_LINKS.get(piece.title, (None, None))[1],
        )
        db.add(score_set)
        score_sets.append(score_set)
    db.flush()

    for score_set, values in zip(score_sets, PIECES, strict=True):
        wanted = values[-1]
        if wanted == ScoreSetStatus.MISSING:
            # The lineup is known, no part has arrived yet
            for line in lineup:
                score_set.lineup.append(
                    ScoreSetLineupEntry(
                        instrument_id=instrument_named(db, line.instrument).id,
                        tuning=line.tuning,
                        parts=list(line.parts),
                    )
                )
            continue
        skip = MISSING_PART if wanted == ScoreSetStatus.INCOMPLETE else None
        add_files(db, store, score_set, lineup, skip, "Page" if in_english else "Seite")
        if skip is not None:
            body = MISSING_COMMENT_EN if in_english else f"{skip[0]} {skip[1]} fehlt"
            db.add(ScoreSetComment(score_set_id=score_set.id, body=body))
    db.flush()
    for score_set in score_sets:
        score_set.status = lineup_status(score_set) or score_set.status

    marsch, _, third, ouverture, fifth = score_sets
    # The shops of the purchases are on the shop list of the group (#490)
    publisher, mail_order = (
        ("Example Music Publishing", "Sample Sheet Music Mail Order")
        if in_english
        else ("Musikverlag Beispiel", "Notenversand Muster")
    )
    invoice = "INV-2026-0815" if in_english else "RE-2026-0815"
    extend_list(db, group.id, SHOP, "", [publisher, mail_order])
    apply_purchase(
        marsch,
        PurchaseValues(
            purchase_date=date(2024, 3, 12),
            purchase_shop=publisher,
            purchase_cost=Decimal("64.00"),
        ),
    )
    apply_purchase(
        ouverture,
        PurchaseValues(
            purchase_date=today() - timedelta(days=60),
            purchase_shop=mail_order,
            invoice_number=invoice,
            purchase_cost=Decimal("129.50"),
        ),
    )
    add_receipt(settings, ouverture, mail_order, invoice, in_english=in_english)
    # Two more purchases within the year, so the chart of spending shows a course (#373)
    apply_purchase(
        third,
        PurchaseValues(
            purchase_date=today() - timedelta(days=200),
            purchase_shop=publisher,
            purchase_cost=Decimal("89.90"),
        ),
    )
    apply_purchase(
        fifth,
        PurchaseValues(
            purchase_date=today() - timedelta(days=15),
            purchase_shop=mail_order,
            purchase_cost=Decimal("42.00"),
        ),
    )
    if group.slug in BIG_GROUPS:
        # Not in the returned list: setlists and loans refer to the five pieces by position
        number = len(score_sets) + 1
        big = ScoreSet(
            group_id=group.id,
            piece=ensure_big_piece(db, english=in_english),
            archive_number=f"A-{number:03d}",
            storage_location=(
                f"Cabinet 2, shelf {number}" if in_english else f"Schrank 2, Fach {number}"
            ),
            status=ScoreSetStatus.INCOMPLETE,
        )
        db.add(big)
        db.flush()
        add_files(db, store, big, BIG_LINEUP, BIG_MISSING_PART, "Page" if in_english else "Seite")
        body = (
            BIG_MISSING_COMMENT_EN
            if in_english
            else f"{BIG_MISSING_PART[0]} {BIG_MISSING_PART[1]} fehlt"
        )
        db.add(ScoreSetComment(score_set_id=big.id, body=body))
        db.flush()
        big.status = lineup_status(big) or big.status
    return score_sets


# Names and notes of the setlists, German and English (#576)
SETLIST_TEXTS = {
    "spring": "Jahreskonzert",
    "spring_place": "Bürgerhaus",
    "autumn": "Kirchenkonzert",
    "autumn_place": "Stadthalle",
    "break": "Pause",
    "repeat": "mit Wiederholung",
    "awards": "Ehrungen",
    "recording": "Konzertmitschnitt",
    "summer": "Sommerfest",
    "summer_place": "Festwiese",
    "summer_type": "Unterhaltungsauftritt",
    "template": "Weihnachtskonzert",
    "folder_template": "Mappe für Unterhaltung",
    "copy": "Adventskonzert",
}
SETLIST_TEXTS_EN = {
    "spring": "Annual Concert",
    "spring_place": "Town Hall",
    "autumn": "Church Concert",
    "autumn_place": "City Hall",
    "break": "Intermission",
    "repeat": "with repeat",
    "awards": "Awards",
    "recording": "Concert recording",
    "summer": "Summer Fair",
    "summer_place": "Village Green",
    "summer_type": "Entertainment",
    "template": "Christmas Concert",
    "folder_template": "Entertainment Folder Template",
    "copy": "Advent Concert",
}


def seed_setlists(db: Session, group: Group, score_sets: list[ScoreSet]) -> None:
    """Creates an upcoming concert, one that was played a month ago, an upcoming event of an own
    type (#853) and a repertoire folder.

    The played one is frozen like ``mark_played`` does, without its commit, so the seed stays one
    transaction. Both dates follow the day of the seed, the demo always has one of each.

    :param db: Database session, the caller commits.
    :param group: The new demo group.
    :param score_sets: Score sets in the order of ``PIECES``.
    """
    texts = SETLIST_TEXTS_EN if english(group) else SETLIST_TEXTS
    concert = setlist_types(db, group, english=english(group))[0]
    entertainment = create_type(db, group, texts["summer_type"])
    spring = Setlist(
        group_id=group.id,
        name=texts["spring"],
        event_date=today() + timedelta(days=60),
        location=texts["spring_place"],
        kind=SetlistKind.EVENT,
        type=concert,
    )
    autumn = Setlist(
        group_id=group.id,
        name=texts["autumn"],
        event_date=today() - timedelta(days=30),
        location=texts["autumn_place"],
        kind=SetlistKind.EVENT,
        type=concert,
    )
    summer = Setlist(
        group_id=group.id,
        name=texts["summer"],
        event_date=today() + timedelta(days=20),
        location=texts["summer_place"],
        kind=SetlistKind.EVENT,
        type=entertainment,
    )
    # Own recordings of the concert that was played (#778), under the reserved domain ".example"
    # so no link leads to a real page; the second line has no label, so both forms show
    autumn.recordings = [
        {"label": texts["recording"], "url": "https://video.example/watch?v=kirchenkonzert"},
        {"label": None, "url": "https://video.example/playlist?list=kirchenkonzert"},
    ]
    db.add_all([spring, autumn, summer])
    db.flush()
    plans = {
        spring: [
            SetlistEntry(kind=SetlistEntryKind.PIECE, score_set_id=score_sets[3].id),
            SetlistEntry(kind=SetlistEntryKind.PIECE, score_set_id=score_sets[0].id),
            SetlistEntry(kind=SetlistEntryKind.HEADING, text=texts["break"]),
            SetlistEntry(kind=SetlistEntryKind.PIECE, score_set_id=score_sets[1].id),
            SetlistEntry(
                kind=SetlistEntryKind.PIECE, score_set_id=score_sets[2].id, text=texts["repeat"]
            ),
        ],
        autumn: [
            SetlistEntry(kind=SetlistEntryKind.PIECE, score_set_id=score_sets[0].id),
            SetlistEntry(kind=SetlistEntryKind.PIECE, score_set_id=score_sets[1].id),
            SetlistEntry(kind=SetlistEntryKind.HEADING, text=texts["awards"]),
            SetlistEntry(kind=SetlistEntryKind.PIECE, score_set_id=score_sets[3].id),
        ],
        summer: [
            SetlistEntry(kind=SetlistEntryKind.PIECE, score_set_id=score_sets[2].id),
            SetlistEntry(kind=SetlistEntryKind.PIECE, score_set_id=score_sets[1].id),
        ],
    }
    for setlist, entries in plans.items():
        for position, entry in enumerate(entries):
            entry.group_id = group.id
            entry.setlist_id = setlist.id
            entry.position = position
        db.add_all(entries)
    db.flush()
    db.refresh(autumn, ["entries"])
    autumn.played_snapshot = {"rows": [serialize_row(row) for row in live_rows(autumn)]}
    autumn.status = SetlistStatus.PLAYED
    # Played on the evening of the concert, not on the day of the seed
    autumn.played_at = datetime.combine(autumn.event_date, time(22, 0)).astimezone()
    folder = seed_repertoire(db, group, score_sets)
    seed_setlist_templates(db, group, autumn, folder, texts)


def seed_setlist_templates(
    db: Session, group: Group, played: Setlist, folder: Setlist | None, texts: dict[str, str]
) -> None:
    """Creates a setlist template and a folder template and a setlist copied from the played one
    (#854).

    The templates come from the played concert and the folder through ``save_as_template``. The
    copy takes the entries of the played concert and announces its origin like ``copy_setlist``
    does, so the history of the new setlist says where it came from; ``copy_setlist`` itself
    commits, which the seed must not.

    :param db: Database session, the caller commits.
    :param group: The new demo group.
    :param played: The setlist played a month ago, entries loaded.
    :param folder: The repertoire folder, ``None`` when the group has none.
    :param texts: German or English texts of the setlists.
    """
    save_as_template(db, played, texts["template"])
    if folder is not None:
        save_as_template(db, folder, texts["folder_template"])
    copy = Setlist(
        group_id=group.id,
        name=texts["copy"],
        event_date=today() + timedelta(days=90),
        location=played.location,
        kind=SetlistKind.EVENT,
        type=played.type,
    )
    copy.entries = [
        SetlistEntry(
            group_id=group.id,
            position=position,
            kind=entry.kind,
            score_set_id=entry.score_set_id,
            text=entry.text,
        )
        for position, entry in enumerate(sorted(played.entries, key=lambda e: e.position))
    ]
    note_origin(db, copy, ORIGIN_COPY, played.name)
    db.add(copy)
    db.flush()


def seed_folder_exports(db: Session, group: Group, user: User) -> None:
    """Gives a member two finished large downloads of the repertoire folder (#408).

    One whose file has left the cache (the page offers to ask again) and one that failed. Queued
    or running jobs are left out: the worker of the demo would build them at once. The page is
    ``/g/<slug>/folder/<setlist>/exports/<job>``, only for this member.

    :param db: Database session, the caller commits.
    :param group: The new demo group, with its repertoire folder flushed.
    :param user: Member who asked for the downloads.
    """
    folder = db.scalar(
        select(Setlist).where(Setlist.group_id == group.id, Setlist.kind == SetlistKind.REPERTOIRE)
    )
    if folder is None:
        return
    finished = utc_now() - timedelta(hours=2)
    common = {
        "group_id": group.id,
        "user_id": user.id,
        "setlist_id": folder.id,
        # The language the member asked in (#559), the table of contents follows it
        "language": "en" if english(group) else "de",
    }
    db.add_all(
        [
            FolderExport(
                **common,
                format=FolderExportFormat.PDF,
                # Names no cache file, so the download counts as expired
                cache_key="0" * 64,
                status=FolderExportStatus.DONE,
                done_files=len(folder.entries),
                total_files=len(folder.entries),
                attempts=1,
                started_at=finished - timedelta(minutes=1),
                finished_at=finished,
            ),
            FolderExport(
                **common,
                format=FolderExportFormat.FORSCORE,
                cache_key="1" * 64,
                status=FolderExportStatus.FAILED,
                message=(
                    "A file is missing from storage. Please report it to your music librarian."
                    if english(group)
                    else "Eine Datei fehlt im Speicher. Bitte melde das deinem Notenwart."
                ),
                done_files=3,
                total_files=len(folder.entries),
                attempts=1,
                started_at=finished,
                finished_at=finished,
            ),
        ]
    )


# Repertoire folders of the demo groups (#408): name, sort mode and lines, a line being a
# category heading (text) or the index of a piece in ``PIECES``. Beispielstadt sorts by title
# within its categories, Musterhausen keeps the running order of a typical evening.
REPERTOIRE: dict[str, tuple[str, SetlistSortMode, list[str | int]]] = {
    "beispielstadt": (
        "Unterhaltungsmappe",
        SetlistSortMode.ALPHABETICAL,
        ["Unterhaltung", 2, 1, 0, "Konzert", 3, "Kirchennoten", 4],
    ),
    "musterhausen": (
        "Saison",
        SetlistSortMode.MANUAL,
        ["Start", 0, "Block", 2, 1, 3, "Schluss", 4],
    ),
    "exampleton": (
        "Entertainment Folder",
        SetlistSortMode.ALPHABETICAL,
        ["Entertainment", 2, 1, 0, "Concert", 3, "Sacred Music", 4],
    ),
}
# Pieces that came into a folder recently, so the demo shows what is new since a date
RECENTLY_ADDED = {3}


def seed_repertoire(db: Session, group: Group, score_sets: list[ScoreSet]) -> Setlist | None:
    """Creates the repertoire folder of a demo group.

    Entries are listed in a deliberately unsorted order; an alphabetical folder is sorted as
    saving would do it. Most pieces were added half a year ago, the overture a week ago.

    :param db: Database session, the caller commits.
    :param group: The new demo group.
    :param score_sets: Score sets in the order of ``PIECES``.
    :return: The folder, ``None`` when the group has no plan.
    """
    plan = REPERTOIRE.get(group.slug)
    if plan is None:
        return None
    name, sort_mode, lines = plan
    folder = Setlist(
        group_id=group.id,
        name=f"{name} {today().year}",
        kind=SetlistKind.REPERTOIRE,
        sort_mode=sort_mode,
    )
    db.add(folder)
    db.flush()
    now = utc_now()
    for position, line in enumerate(lines):
        if isinstance(line, str):
            entry = SetlistEntry(kind=SetlistEntryKind.HEADING, text=line)
        else:
            entry = SetlistEntry(
                kind=SetlistEntryKind.PIECE,
                score_set_id=score_sets[line].id,
                added_at=now - timedelta(days=7 if line in RECENTLY_ADDED else 180),
            )
        entry.group_id = group.id
        entry.setlist_id = folder.id
        entry.position = position
        db.add(entry)
    db.flush()
    db.refresh(folder, ["entries"])
    sort_entries(folder)
    return folder


def seed_score_loans(
    db: Session,
    group: Group,
    score_sets: list[ScoreSet],
    members: list[tuple[Membership, User]],
    rng: random.Random,
) -> None:
    """Lends the polka to a friendly band (overdue) and records a march a member brought back.

    The waltz is overdue with the third member, who also gets the clarinet in the inventory seed
    (``seed_inventory_extras``), so their page in "Nach Person" (#433) holds both kinds.

    :param db: Database session, the caller commits.
    :param group: The new demo group.
    :param score_sets: Score sets in the order of ``PIECES``.
    :param members: Members of the group, a returned loan goes to one of them.
    :param rng: Random numbers of this group.
    """
    now = today()
    in_english = english(group)
    record_loan(
        db,
        group_id=group.id,
        kind=SCORE_SET_KIND,
        object_id=score_sets[1].id,
        recipient="Sampletown Youth Band" if in_english else "Jugendkapelle Musterdorf",
        membership_id=None,
        issued_on=now - timedelta(days=24),
        due_on=now - timedelta(days=3),
        note="Lent for the summer festival" if in_english else "Für das Sommerfest ausgeliehen",
        # A recipient without account with a way to reach them, shown on their page (#433)
        contact=BAND_CONTACT_EN if in_english else BAND_CONTACT,
    )
    if len(members) > 2 and len(score_sets) > 2:
        # The same member as the clarinet; drawn without rng, the other loans stay as they were
        membership, user = members[2]
        record_loan(
            db,
            group_id=group.id,
            kind=SCORE_SET_KIND,
            object_id=score_sets[2].id,
            recipient=user.display_name,
            membership_id=membership.id,
            issued_on=now - timedelta(days=30),
            due_on=now - timedelta(days=2),
            note="For practising at home" if in_english else "Zum Üben zu Hause",
        )
    if members:
        membership, user = rng.choice(members)
        record_loan(
            db,
            group_id=group.id,
            kind=SCORE_SET_KIND,
            object_id=score_sets[0].id,
            recipient=user.display_name,
            membership_id=membership.id,
            issued_on=now - timedelta(days=45),
            due_on=now - timedelta(days=15),
            returned_on=now - timedelta(days=17),
            condition_in=Condition.GOOD,
            note="Returned complete" if in_english else "Vollständig zurück",
        )


def seed_part_requests(
    db: Session, group: Group, score_sets: list[ScoreSet], members: list[tuple[Membership, User]]
) -> None:
    """Notes printed parts for musicians in every state (#1467).

    The first member, as whom the demo logs in, waits for one part and has one ready, so their
    start page shows both lists.

    :param db: Database session, the caller commits.
    :param group: The new demo group.
    :param score_sets: Score sets in the order of ``PIECES``.
    :param members: Members of the group in the order of ``MEMBERS``.
    """
    if len(members) < 6 or len(score_sets) < 4:
        return
    db.flush()
    in_english = english(group)
    for membership, _user in members:
        # The instruments were added next to the memberships, not to their lists
        db.refresh(membership, ["instruments"])
    lost, no_printer = PartRequestReason.LOST, PartRequestReason.NO_PRINTER
    march, polka, waltz, overture = score_sets[:4]
    # Who, which piece, why, remark, state, answer and how many days ago
    rows = [
        (1, march, lost, ("Beim Umzug nass geworden", "Got wet at the parade"), None, None, 2),
        (1, overture, lost, None, None, None, 2),
        (4, polka, no_printer, None, None, None, 5),
        (0, overture, no_printer, None, None, None, 1),
        (
            0,
            polka,
            PartRequestReason.OTHER,
            ("Kaffeefleck", "Coffee stain"),
            PartRequestStatus.READY,
            ("Liegt im Notenschrank, Fach 3", "In the music cabinet, shelf 3"),
            6,
        ),
        (2, march, lost, None, PartRequestStatus.HANDED_OVER, None, 20),
        (
            5,
            ("Alter Kameradenmarsch", "Old Comrades of Sampletown"),
            PartRequestReason.NEVER_RECEIVED,
            None,
            PartRequestStatus.DECLINED,
            ("Haben wir nicht mehr, wird nicht gespielt", "We no longer have it or play it"),
            12,
        ),
        (
            ("Aushilfe Anna Beispiel", "Anna Example (substitute)"),
            waltz,
            PartRequestReason.NEVER_RECEIVED,
            None,
            None,
            None,
            1,
        ),
    ]
    language = 1 if in_english else 0
    for who, piece, reason, note, status, answer, days in rows:
        if isinstance(who, int):
            membership, user = members[who]
            person = part_requests.member_person(membership)
        else:
            user = members[0][1]
            person = part_requests.person_of(db, group, who[language])
        wanted = (
            part_requests.Wanted(piece, "")
            if isinstance(piece, ScoreSet)
            else part_requests.Wanted(None, piece[language])
        )
        (made,) = part_requests.create(
            db, group, user, person, [wanted], reason, note[language] if note else None
        )
        made.created_at = made.status_at = utc_now() - timedelta(days=days)
        if status is not None:
            text = answer[language] if answer else None
            part_requests.set_status(db, group, [made.id], status, text)
            made.status_at = utc_now() - timedelta(days=days - 1)
    db.flush()
