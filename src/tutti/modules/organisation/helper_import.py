# SPDX-License-Identifier: AGPL-3.0-or-later
"""Import of an existing list of helpers from Excel or CSV into the card index (#542).

Clubs keep their helpers in a spreadsheet with first and last name, phone, a status (Aktiv,
Passiv, Extern), where they know the person from, a comment and the answer of this year. The
import works like the stock import of the scores: upload, column mapping with a preview and the
report of a dry run, then confirming. The file is never stored, the pages carry the parsed table
from step to step.

- A person whose name (first and last name, any case) is already in the card index is not added
  again; a name that appears twice in the file is taken once.
- The status of the file becomes the circle. A circle the list of the group lacks is added to it
  while it has room, an import never refuses a row for it.
- A phone number or email address the form would refuse goes to the note, the report says so.
- With a project chosen, the answer column ("Offen", "Angefragt", "Ja", "Nein") puts every row on
  the request list of that project, also people already in the card index.

``analyze`` changes nothing, ``apply_import`` writes the report in one transaction. Rights are
checked by the callers (``organisation.helfer``).
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field, replace

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.i18n import _, _l
from tutti.models import Group, PlanningPerson, PlanningProject, PlanningRequest, RequestStatus
from tutti.modules.organisation.contacts import EMAIL, MAX_EMAIL, MAX_PHONE, PHONE
from tutti.modules.organisation.helpers import (
    MAX_PERSON_NAME,
    PersonValues,
    _text,
    add_requests,
    circles,
    create_person,
    split_name,
)
from tutti.modules.organisation.service import MAX_DESCRIPTION, MAX_NAME, PlanningError
from tutti.table_import import ImportFileError, Table, normalize_header
from tutti.value_lists import CIRCLE, MAX_LENGTH, MAX_VALUES, extend_list, find_value

# Fields of the mapping form, in its order
FIELDS = {
    "first_name": _l("Vorname"),
    "last_name": _l("Nachname"),
    "name": _l("Name (Vor- und Nachname in einer Spalte)"),
    "phone": _l("Telefon"),
    "email": _l("E-Mail"),
    "circle": _l("Kreis (Status)"),
    "affiliation": _l("Zuordnung"),
    "note": _l("Kommentar"),
    "answer": _l("Antwort"),
}
# Normalized header names (``normalize_header``) that fill a field automatically
HEADER_SYNONYMS: dict[str, tuple[str, ...]] = {
    "first_name": ("vorname", "firstname"),
    "last_name": ("nachname", "familienname", "lastname", "zuname"),
    "name": ("name", "person", "helfer", "helferin"),
    "phone": ("telefon", "telefonnummer", "tel", "handy", "mobil", "telnr", "phone"),
    "email": ("email", "mail", "emailadresse"),
    "circle": ("status", "kreis", "mitgliedschaft", "art"),
    "affiliation": ("zuordnung", "herkunft", "bekanntueber", "gruppe"),
    "note": ("kommentar", "bemerkung", "bemerkungen", "notiz", "anmerkung"),
    "answer": ("antwort", "rueckmeldung", "zusage"),
}
# Answers of the file and the status they become
ANSWERS: dict[str, RequestStatus] = {
    "": RequestStatus.OPEN,
    "offen": RequestStatus.OPEN,
    "angefragt": RequestStatus.ASKED,
    "gefragt": RequestStatus.ASKED,
    "ja": RequestStatus.YES,
    "zugesagt": RequestStatus.YES,
    "zusage": RequestStatus.YES,
    "nein": RequestStatus.NO,
    "abgesagt": RequestStatus.NO,
    "absage": RequestStatus.NO,
}

Mapping = dict[str, int]


def suggest_mapping(headers: Sequence[str]) -> Mapping:
    """Guesses which column fills which field from the header names.

    :param headers: Headers of the table.
    :return: Field key mapped to the column index; every column at most once.
    """
    mapping: Mapping = {}
    taken: set[int] = set()
    normalized = [normalize_header(header) for header in headers]
    for key, names in HEADER_SYNONYMS.items():
        for name in names:
            index = next(
                (i for i, value in enumerate(normalized) if value == name and i not in taken), None
            )
            if index is not None:
                mapping[key] = index
                taken.add(index)
                break
    # "Name" next to first and last name is mostly the full name again
    if "name" in mapping and "last_name" in mapping:
        del mapping["name"]
    return mapping


def resolve_mapping(headers: Sequence[str], raw: dict[str, object]) -> Mapping:
    """Reads a mapping given by an API client: column index or header name per field.

    :param headers: Headers of the table.
    :param raw: Field key mapped to an index or a header name; empty values leave a field out.
    :return: Field key mapped to the column index.
    :raises ImportFileError: for an unknown field or column.
    """
    mapping: Mapping = {}
    for key, column in raw.items():
        if key not in FIELDS:
            raise ImportFileError(_("Unbekanntes Feld „{key}“.").format(key=key))
        if column in (None, ""):
            continue
        if isinstance(column, bool) or not isinstance(column, int | str):
            raise ImportFileError(_("Ungültige Spalte für „{key}“.").format(key=key))
        if isinstance(column, int):
            index = column
        else:
            matches = [i for i, header in enumerate(headers) if header == column]
            if not matches:
                raise ImportFileError(
                    _("Die Spalte „{column}“ gibt es nicht.").format(column=column)
                )
            index = matches[0]
        if not 0 <= index < len(headers):
            raise ImportFileError(_("Die Spalte für „{key}“ gibt es nicht.").format(key=key))
        mapping[key] = index
    return mapping


@dataclass
class ImportRow:
    """What happens with one row of the file.

    :param number: Row number as the spreadsheet shows it (header is 1).
    :param values: Person as read.
    :param action: ``create`` (new person), ``existing`` (already in the card index), ``skip``
        (repeated in the file) or ``error``.
    :param answer: Status for the request list of the chosen project.
    :param messages: German notes for the report.
    :param existing_id: The person of the card index for ``existing``.
    :param invalid: Whether phone or email are invalid and left out of the fields.
    """

    number: int
    values: PersonValues | None
    action: str
    answer: RequestStatus = RequestStatus.OPEN
    messages: list[str] = field(default_factory=list)
    existing_id: uuid.UUID | None = None
    invalid: bool = False

    @property
    def name(self) -> str:
        """Name of the row for the report.

        :return: First and last name, or a placeholder.
        """
        if self.values is None:
            return _("(ohne Namen)")
        return " ".join(part for part in (self.values.first_name, self.values.last_name) if part)


@dataclass
class ImportReport:
    """Result of the dry run.

    :param rows: Every row of the file.
    :param new_circles: Circles the list of the group gets.
    :param project: Project whose request list the answers go to, ``None`` for none.
    """

    rows: list[ImportRow]
    new_circles: list[str]
    project: PlanningProject | None = None

    def count(self, action: str) -> int:
        """Counts the rows with an action.

        :param action: One of the actions of ``ImportRow``.
        :return: The number.
        """
        return sum(1 for row in self.rows if row.action == action)

    @property
    def importable(self) -> int:
        """Counts the rows that change something.

        :return: New people, plus people already there when a project gets their requests.
        """
        return self.count("create") + (self.count("existing") if self.project else 0)


def _key(first: str | None, last: str) -> str:
    """Builds the key two names are compared by.

    :param first: First name.
    :param last: Last name.
    :return: Both names, spaces collapsed, any case.
    """
    return " ".join(f"{first or ''} {last}".split()).casefold()


def _cell(row: Sequence[str], mapping: Mapping, key: str) -> str:
    """Reads the cell of a field.

    :param row: The row.
    :param mapping: Column per field.
    :param key: Field.
    :return: Trimmed text, empty when the field is not mapped.
    """
    index = mapping.get(key)
    if index is None or index >= len(row):
        return ""
    return row[index].strip()


def analyze(
    db: Session,
    group: Group,
    table: Table,
    mapping: Mapping,
    project: PlanningProject | None = None,
) -> ImportReport:
    """Checks every row and reports what an import would do, without changing anything.

    :param db: Database session.
    :param group: Group of the card index.
    :param table: The parsed table.
    :param mapping: Column per field.
    :param project: Project whose request list takes the answers, ``None`` for none.
    :return: The report.
    :raises PlanningError: when neither a name nor a last name column is mapped.
    """
    if "last_name" not in mapping and "name" not in mapping and "first_name" not in mapping:
        raise PlanningError(_("Bitte ordne mindestens eine Spalte mit dem Namen zu."), "mapping")
    known = {
        _key(person.first_name, person.last_name): person.id
        for person in db.scalars(select(PlanningPerson).where(PlanningPerson.group_id == group.id))
    }
    listed: set[uuid.UUID] = set()
    if project is not None:
        listed = {
            each
            for each in db.scalars(
                select(PlanningRequest.person_id).where(PlanningRequest.project_id == project.id)
            )
            if each is not None
        }
    circle_list = circles(db, group)
    new_circles: list[str] = []
    seen: set[str] = set()
    rows: list[ImportRow] = []
    for index, raw in enumerate(table.rows, start=2):
        first = _cell(raw, mapping, "first_name") or None
        last = _cell(raw, mapping, "last_name")
        full = _cell(raw, mapping, "name")
        if not last and full:
            split_first, last = split_name(full)
            first = first or split_first
        if not last and first:
            first, last = None, first
        if not last:
            rows.append(ImportRow(index, None, "skip", messages=[_("Zeile ohne Namen.")]))
            continue
        messages: list[str] = []
        circle_text = " ".join(_cell(raw, mapping, "circle").split())[:MAX_LENGTH]
        circle = find_value([*circle_list, *new_circles], circle_text) if circle_text else None
        if circle_text and circle is None and len(circle_list) + len(new_circles) >= MAX_VALUES:
            messages.append(
                _("Die Liste der Kreise ist voll, „{name}“ wird weggelassen.").format(
                    name=circle_text
                )
            )
        elif circle_text and circle is None:
            new_circles.append(circle_text)
            circle = circle_text
            messages.append(_("Neuer Kreis „{name}“.").format(name=circle_text))
        answer_text = _cell(raw, mapping, "answer").casefold()
        answer = ANSWERS.get(answer_text)
        if answer is None:
            messages.append(
                _("Antwort „{answer}“ unbekannt, gilt als offen.").format(
                    answer=_cell(raw, mapping, "answer")
                )
            )
            answer = RequestStatus.OPEN
        values, notes = _reachable(
            PersonValues(
                last_name=last,
                first_name=first,
                phone=_cell(raw, mapping, "phone") or None,
                email=_cell(raw, mapping, "email") or None,
                circle=circle,
                affiliation=_cell(raw, mapping, "affiliation") or None,
                note=_cell(raw, mapping, "note") or None,
            )
        )
        key = _key(first, last)
        if key in seen:
            rows.append(
                ImportRow(index, values, "skip", answer, [_("Name steht schon weiter oben.")])
            )
            continue
        seen.add(key)
        if key in known:
            note = _("Steht schon in der Kartei.")
            if project is not None:
                if known[key] in listed:
                    note += " " + _("Steht schon auf der Anfrageliste.")
                else:
                    note += " " + _("Kommt auf die Anfrageliste.")
            rows.append(ImportRow(index, values, "existing", answer, [note, *messages], known[key]))
            continue
        try:
            _check(values)
        except PlanningError as error:
            rows.append(ImportRow(index, values, "error", answer, [str(error)]))
            continue
        rows.append(
            ImportRow(index, values, "create", answer, [*messages, *notes], invalid=bool(notes))
        )
    return ImportReport(rows, new_circles, project)


def _reachable(values: PersonValues) -> tuple[PersonValues, list[str]]:
    """Moves a phone number or email address the form would refuse into the note.

    Old lists hold "0171 123 (abends)" or two numbers in one cell. Nobody may be lost over that,
    and nobody may lose the number without being told (#1053).

    :param values: The person as read.
    :return: The person with valid values only, and what the report says about the others.
    """
    messages = []
    for name, label, pattern, limit in (
        ("phone", _("Telefon"), PHONE, MAX_PHONE),
        ("email", _("E-Mail"), EMAIL, MAX_EMAIL),
    ):
        text = getattr(values, name)
        if text is None or (len(text) <= limit and pattern.match(text)):
            continue
        # Cells are cut at 500 characters, so the note has room for all of them
        note = "\n".join(part for part in (values.note, f"{label}: {text}") if part)
        values = replace(values, note=note, **{name: None})
        message = _("{field} „{text}“ ist ungültig und kommt in die Notiz.")
        messages.append(message.format(field=label, text=text))
    return values, messages


def _check(values: PersonValues) -> None:
    """Checks the lengths of a person read from the file, as the form would.

    :param values: The person.
    :raises PlanningError: when a value is too long.
    """
    _text(values.last_name, "last_name", _("Der Nachname"), MAX_PERSON_NAME)
    _text(values.first_name, "first_name", _("Der Vorname"), MAX_PERSON_NAME)
    _text(values.affiliation, "affiliation", _("Die Zuordnung"), MAX_NAME)
    _text(values.note, "note", _("Der Kommentar"), MAX_DESCRIPTION)


@dataclass(frozen=True)
class ImportOutcome:
    """What an import wrote.

    :param created: New people.
    :param requests: New requests of the chosen project.
    :param skipped: New people whose phone or email was invalid and is missing in their fields.
    """

    created: int
    requests: int
    skipped: int


def apply_import(db: Session, group: Group, report: ImportReport) -> ImportOutcome:
    """Writes the people and requests of a report.

    :param db: Database session, the caller commits.
    :param group: Group of the card index.
    :param report: Report of ``analyze``.
    :return: What was written.
    """
    if report.new_circles:
        extend_list(db, group.id, CIRCLE, "", circles(db, group) + report.new_circles)
    created = 0
    requests = 0
    by_status: dict[RequestStatus, list[uuid.UUID]] = {}
    for row in report.rows:
        if row.action == "create" and row.values is not None:
            person = create_person(db, group, row.values)
            created += 1
            by_status.setdefault(row.answer, []).append(person.id)
        elif row.action == "existing" and row.existing_id is not None:
            by_status.setdefault(row.answer, []).append(row.existing_id)
    if report.project is not None:
        for status, ids in by_status.items():
            requests += len(add_requests(db, group, report.project, ids, status))
    skipped = sum(1 for row in report.rows if row.invalid)
    return ImportOutcome(created, requests, skipped)


def import_report(db: Session, group: Group, report: ImportReport) -> ImportOutcome:
    """Writes a report, refusing one that would change nothing.

    :param db: Database session, the caller commits.
    :param group: Group of the card index.
    :param report: Report of ``analyze``.
    :return: What was written.
    :raises PlanningError: when no row changes anything.
    """
    if report.importable == 0:
        raise PlanningError(
            _("Es gibt nichts zu übernehmen. Prüfe die Zuordnung und die Hinweise.")
        )
    return apply_import(db, group, report)
