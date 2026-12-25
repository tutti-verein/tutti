# SPDX-License-Identifier: AGPL-3.0-or-later
"""Import of the existing stock from CSV or Excel: reading, column mapping, dry run, creating.

Many groups keep their archive in a spreadsheet. An editor uploads it, maps the columns to the
fields of a score set and sees a report of what would happen before anything is created: missing
titles, archive numbers that are taken (in the file or in the group), and pieces that already exist
in the catalog and are reused instead of duplicated. Only after confirmation the score sets are
created, all in one transaction. The uploaded file is read from memory and never stored; the web
pages carry the parsed table from step to step instead.

Limits keep a bad file from hurting the server: size (caller), number of rows and columns, length of
a cell. Nothing here checks rights, the callers work on the group of an editor.
"""

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tutti.date_limits import any_day
from tutti.i18n import N_, _, _l
from tutti.models import Piece, ScoreSet, ScoreSetStatus
from tutti.modules.noten.catalog.service import (
    InvalidDurationError,
    InvalidMusicalFieldError,
    parse_duration,
    parse_musical_key,
    parse_tags,
    parse_tempo,
    parse_time_signature,
    visible_to,
)
from tutti.pieces import normalized_search
from tutti.purchase import PurchaseError, PurchaseValues, apply_purchase, parse_purchase
from tutti.table_import import (  # noqa: F401  (re-exported for the routes, the API and tests)
    MAX_ROWS,
    ImportFileError,
    Table,
    normalize_header,
    parse_csv,
    parse_table,
    parse_xlsx,
)
from tutti.value_lists import shop_checker

# Order is the order of the mapping form; ``required`` fields must be mapped
FIELDS: dict[str, str] = {
    "title": _l("Titel"),
    "composer": _l("Komponist"),
    "arranger": _l("Arrangeur"),
    "publisher": _l("Verlag"),
    "genre": _l("Genre"),
    "archive_number": _l("Archivnummer"),
    "storage_location": _l("Lagerort"),
    "duration": _l("Dauer"),
    "gema_work_number": _l("GEMA-Werknummer"),
    "difficulty": _l("Schwierigkeit"),
    "musical_key": _l("Tonart"),
    "time_signature": _l("Taktart"),
    "tempo": _l("Tempo"),
    "tags": _l("Schlagworte"),
    "purchase_date": _l("Kaufdatum"),
    "purchase_shop": _l("Shop"),
    "invoice_number": _l("Rechnungsnummer"),
    "purchase_cost": _l("Kosten"),
}
REQUIRED_FIELDS = ("title",)

# Normalized header names (see ``normalize_header``) that fill a field automatically
HEADER_SYNONYMS: dict[str, tuple[str, ...]] = {
    "title": ("titel", "title", "stueck", "musikstueck", "name"),
    "composer": ("komponist", "composer", "komp", "autor"),
    "arranger": ("arrangeur", "arranger", "arr", "bearbeiter"),
    "publisher": ("verlag", "publisher"),
    "genre": ("genre", "gattung", "kategorie"),
    "archive_number": ("archivnummer", "archivnr", "archiv", "nummer", "nr", "signatur"),
    "storage_location": ("lagerort", "ort", "standort", "fach", "schrank"),
    "duration": ("dauer", "spieldauer", "laenge", "duration", "zeit"),
    "gema_work_number": ("gemawerknummer", "werknummer", "gema", "gemanr", "gemanummer"),
    "difficulty": ("schwierigkeit", "schwierigkeitsgrad", "stufe", "difficulty"),
    "musical_key": ("tonart", "key", "tonalitaet"),
    "time_signature": ("taktart", "takt", "timesignature", "metrum"),
    "tempo": ("tempo", "bpm", "metronom", "metronomzahl"),
    "tags": ("tags", "schlagworte", "stichworte", "schlagwort"),
    "purchase_date": ("kaufdatum", "gekauftam", "kaufdat", "datumkauf"),
    "purchase_shop": ("shop", "haendler", "laden", "bezugsquelle", "gekauftbei"),
    "invoice_number": ("rechnungsnummer", "rechnungsnr", "rechnung", "belegnummer", "belegnr"),
    "purchase_cost": ("kosten", "preis", "kaufpreis", "betrag", "euro"),
}


Mapping = dict[str, int]


class ColumnMappingError(ImportFileError):
    """The columns of a readable file do not fit the fields; the message is German."""

    field = "mapping"


def suggest_mapping(headers: Sequence[str]) -> Mapping:
    """Guesses which column fills which field from the header names.

    :param headers: Headers of the table.
    :return: Field key mapped to the column index, only for fields that were recognized; every
        column is used at most once.
    """
    mapping: Mapping = {}
    taken: set[int] = set()
    normalized = [normalize_header(h) for h in headers]
    for key, names in HEADER_SYNONYMS.items():
        for name in names:
            index = next(
                (i for i, h in enumerate(normalized) if h == name and i not in taken), None
            )
            if index is not None:
                mapping[key] = index
                taken.add(index)
                break
    return mapping


def resolve_mapping(headers: Sequence[str], raw: dict[str, object]) -> Mapping:
    """Reads a mapping given by an API client: column index or header name per field.

    :param headers: Headers of the table.
    :param raw: Field key mapped to an index or a header name; unknown fields are an error.
    :return: Field key mapped to the column index.
    :raises ColumnMappingError: For unknown fields or columns.
    """
    mapping: Mapping = {}
    for key, column in raw.items():
        if key not in FIELDS:
            raise ColumnMappingError(_("Unbekanntes Feld „{key}“.").format(key=key))
        if column in (None, ""):
            continue
        if isinstance(column, bool) or not isinstance(column, int | str):
            raise ColumnMappingError(_("Ungültige Spalte für „{key}“.").format(key=key))
        if isinstance(column, int):
            index = column
        else:
            matches = [i for i, h in enumerate(headers) if h == column]
            if not matches:
                raise ColumnMappingError(
                    _("Die Spalte „{column}“ gibt es nicht.").format(column=column)
                )
            index = matches[0]
        if not 0 <= index < len(headers):
            raise ColumnMappingError(_("Die Spalte für „{key}“ gibt es nicht.").format(key=key))
        mapping[key] = index
    return mapping


@dataclass
class RowResult:
    """What the import would do with one row of the table.

    :param number: Row number as shown in a spreadsheet (header is row 1).
    :param values: Text per field, empty fields left out.
    :param action: ``create`` (new piece and score set), ``reuse`` (existing piece from the
        catalog), ``skip`` (already there) or ``error``.
    :param messages: Reasons, German, for the report.
    :param piece_id: The catalog piece that is reused, ``None`` otherwise.
    """

    number: int
    values: dict[str, str]
    action: str = "create"
    messages: list[str] = field(default_factory=list)
    piece_id: uuid.UUID | None = None

    @property
    def will_import(self) -> bool:
        """Tells whether the row creates a score set.

        :return: ``True`` for ``create`` and ``reuse``.
        """
        return self.action in ("create", "reuse")


@dataclass
class ImportReport:
    """The dry run: one result per row."""

    rows: list[RowResult]

    def count(self, action: str) -> int:
        """Counts the rows with an action.

        :param action: ``create``, ``reuse``, ``skip`` or ``error``.
        :return: Number of rows.
        """
        return sum(1 for row in self.rows if row.action == action)

    @property
    def importable(self) -> int:
        """Number of score sets that confirming would create.

        :return: Rows that create or reuse.
        """
        return sum(1 for row in self.rows if row.will_import)


def _row_values(row: Sequence[str], mapping: Mapping) -> dict[str, str]:
    """Picks the mapped cells of a row.

    :param row: Cells of the row.
    :param mapping: Field key mapped to the column index.
    :return: Non-empty text per field.
    """
    values = {key: row[index] for key, index in mapping.items() if index < len(row)}
    return {key: value for key, value in values.items() if value}


# Excel stores a typed "6/8" as a date, which arrives here as "2026-08-06"
_DATE_TEXT = re.compile(r"\d{4}-\d{2}-\d{2}")
TIME_SIGNATURE_AS_DATE = N_(
    "Die Taktart ist in der Datei ein Datum. Bitte die Spalte in Excel als Text formatieren und "
    "die Taktarten neu eintragen."
)


def musical_values(values: dict[str, str]) -> dict[str, int | str | None]:
    """Reads tempo, time signature and key of a row like the form does (#388).

    A table is typed by people, so the key is read German first ("B-Dur", "Es-Dur", "g-Moll").

    :param values: Mapped values of a row.
    :return: ``tempo_bpm``, ``time_signature`` and ``musical_key`` of the new piece.
    :raises InvalidMusicalFieldError: When one of them cannot be read.
    """
    if _DATE_TEXT.fullmatch(values.get("time_signature", "").strip()):
        raise InvalidMusicalFieldError(_(TIME_SIGNATURE_AS_DATE), "time_signature")
    return {
        "tempo_bpm": parse_tempo(values.get("tempo", "")),
        "time_signature": parse_time_signature(values.get("time_signature", "")),
        "musical_key": parse_musical_key(values.get("musical_key", "")),
    }


def _piece_key(values: dict[str, str]) -> str:
    """Builds the text that identifies a piece, like ``Piece.search_text`` does.

    :param values: Fields of the row.
    :return: Title, composer and arranger joined by spaces.
    """
    return " ".join(
        [values.get("title", ""), values.get("composer", ""), values.get("arranger", "")]
    )


def analyze(
    db: Session, group_id: uuid.UUID, account_id: uuid.UUID, table: Table, mapping: Mapping
) -> ImportReport:
    """Checks every row without changing anything.

    :param db: Database session.
    :param group_id: Group the score sets would belong to.
    :param account_id: Account of the group, only its pieces and reference pieces are reused.
    :param table: The parsed table.
    :param mapping: Field key mapped to the column index.
    :return: The report with one result per row.
    :raises ColumnMappingError: When a required field is not mapped.
    """
    for key in REQUIRED_FIELDS:
        if key not in mapping:
            raise ColumnMappingError(
                _("Bitte ordne die Spalte „{field}“ zu.").format(field=FIELDS[key])
            )

    taken_numbers = set(
        db.scalars(
            select(ScoreSet.archive_number).where(
                ScoreSet.group_id == group_id, ScoreSet.archive_number.is_not(None)
            )
        )
    )
    group_pieces = set(db.scalars(select(ScoreSet.piece_id).where(ScoreSet.group_id == group_id)))
    seen_numbers: set[str] = set()
    seen_pieces: set[str] = set()
    results: list[RowResult] = []

    for index, row in enumerate(table.rows):
        result = RowResult(number=index + 2, values=_row_values(row, mapping))
        results.append(result)
        values = result.values
        if not values.get("title"):
            result.action = "error"
            result.messages.append(_("Es fehlt der Titel."))
        if "duration" in values:
            try:
                parse_duration(values["duration"])
            except InvalidDurationError:
                result.action = "error"
                result.messages.append(_("Die Dauer ist weder Minuten noch Minuten:Sekunden."))
        try:
            musical_values(values)
        except InvalidMusicalFieldError as error:
            result.action = "error"
            result.messages.append(str(error))
        try:
            purchase_of(values)
        except PurchaseError as error:
            result.action = "error"
            result.messages.append(str(error))
        number = values.get("archive_number")
        if number:
            if number in taken_numbers:
                result.action = "error"
                result.messages.append(_("Die Archivnummer ist in der Gruppe schon vergeben."))
            elif number in seen_numbers:
                result.action = "error"
                result.messages.append(_("Die Archivnummer steht in der Datei schon einmal."))
            seen_numbers.add(number)
        if result.action == "error":
            continue

        key = _piece_key(values)
        if not number and key in seen_pieces:
            result.action = "skip"
            result.messages.append(
                _("Das Stück steht ohne Archivnummer schon einmal in der Datei.")
            )
            continue
        seen_pieces.add(key)
        existing = db.scalar(
            select(Piece.id)
            .where(Piece.search_text == normalized_search(key), visible_to(account_id))
            # The own piece wins over a reference piece with the same title
            .order_by(Piece.account_id.is_(None))
            .limit(1)
        )
        if existing is not None:
            if existing in group_pieces and not number:
                result.action = "skip"
                result.messages.append(_("Dieses Stück gibt es in der Gruppe schon."))
            else:
                result.action = "reuse"
                result.piece_id = existing
                result.messages.append(_("Stück ist im Katalog, es wird verwendet."))
    return ImportReport(results)


def purchase_of(
    values: dict[str, str], db: Session | None = None, group_id: uuid.UUID | None = None
) -> PurchaseValues:
    """Reads the purchase columns of a row.

    An import never refuses a shop: with a session the shop is added to the shop list of the
    group when it is not on it (#490).

    :param values: Values of the row by field.
    :param db: Database session, to add the shop to the list; without it the shop is only read.
    :param group_id: The group whose shop list grows.
    :return: The checked purchase data.
    :raises PurchaseError: For a wrong date or amount.
    """
    return parse_purchase(
        values.get("purchase_date"),
        values.get("purchase_shop"),
        values.get("invoice_number"),
        values.get("purchase_cost"),
        shop_checker(db, group_id, extend=True) if db is not None and group_id else None,
    )


class ImportConflictError(Exception):
    """The import clashed with a change made in the meantime; nothing was created."""

    api_code = "version_conflict"


@any_day()
def apply_import(
    db: Session, group_id: uuid.UUID, account_id: uuid.UUID, report: ImportReport
) -> int:
    """Creates the score sets of all importable rows in one transaction.

    New pieces are shared by rows with the same title, composer and arranger. Imported score sets
    start as "missing" because they have no files yet.

    :param db: Database session, committed at the end.
    :param group_id: Group that owns the new score sets.
    :param account_id: Account of the group, owner of the new pieces.
    :param report: Report of ``analyze`` for the same table and mapping.
    :return: Number of created score sets.
    :raises ImportConflictError: When an archive number was taken meanwhile; nothing is created.
    """
    created_pieces: dict[str, Piece] = {}
    count = 0
    for row in report.rows:
        if not row.will_import:
            continue
        values = row.values
        # A piece the group may not see (any more) is not reused; the row gets a new piece instead
        piece: Piece | None = (
            db.scalar(select(Piece).where(Piece.id == row.piece_id, visible_to(account_id)))
            if row.piece_id
            else None
        )
        if piece is None:
            key = _piece_key(values).lower()
            piece = created_pieces.get(key)
        if piece is None:
            piece = Piece(
                account_id=account_id,
                title=values["title"],
                composer=values.get("composer"),
                arranger=values.get("arranger"),
                publisher=values.get("publisher"),
                genre=values.get("genre"),
                gema_work_number=values.get("gema_work_number"),
                duration_seconds=parse_duration(values.get("duration", "")),
                difficulty=values.get("difficulty"),
                tags=parse_tags(values.get("tags", "")),
                **musical_values(values),
            )
            created_pieces[_piece_key(values).lower()] = piece
        score_set = ScoreSet(
            group_id=group_id,
            piece=piece,
            archive_number=values.get("archive_number"),
            storage_location=values.get("storage_location"),
            status=ScoreSetStatus.MISSING,
        )
        apply_purchase(score_set, purchase_of(values, db, group_id))
        db.add(score_set)
        count += 1
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise ImportConflictError from error
    return count


def count_group_score_sets(db: Session, group_id: uuid.UUID) -> int:
    """Counts the score sets of a group, for tests and the success message.

    :param db: Database session.
    :param group_id: The group.
    :return: Number of score sets.
    """
    return (
        db.scalar(select(func.count()).select_from(ScoreSet).where(ScoreSet.group_id == group_id))
        or 0
    )
