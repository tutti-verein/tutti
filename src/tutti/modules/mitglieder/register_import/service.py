# SPDX-License-Identifier: AGPL-3.0-or-later
"""Compares lists of members with the card index and writes what is new (#722).

``analyze`` only reads and builds a ``Report``: who is new, what is added to whom, which names of
values and which rows need a choice. ``apply_import`` writes exactly such a report with the
services of the module, so rules, history, memberships and the numbers of the offline sync hold as
for any other change, all in one transaction. Existing data win: an import fills what is empty and
adds what is missing; it overwrites only when the user says so and never deletes. The same files a
second time therefore change nothing.
"""

import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any, NamedTuple

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.fingerprint import fingerprint
from tutti.groups.account_lock import lock_for_move
from tutti.history.service import record_event
from tutti.i18n import _, format_day, ngettext
from tutti.models import (
    GroupRole,
    RegisterAreaPeriod,
    RegisterContact,
    RegisterFunctionPeriod,
    RegisterInstrument,
    RegisterPerson,
    RegisterPersonQualification,
    RegisterStatusPeriod,
    RegisterValue,
    StatusMeaning,
    ValueKind,
)
from tutti.modules.importer.assignment import load_candidates, normalize
from tutti.modules.mitglieder.access import account_scope, can_link_role
from tutti.modules.mitglieder.history import PERSON_FIELDS, PERSON_KIND
from tutti.modules.mitglieder.membership_sync import lock_groups_of_people
from tutti.modules.mitglieder.people import RegisterPersonError, create_person, update_person
from tutti.modules.mitglieder.periods import add_period, find_period, update_period
from tutti.modules.mitglieder.qualifications import RegisterQualificationError, add_entry
from tutti.modules.mitglieder.register import LEFT, default_meaning, next_member_number
from tutti.modules.mitglieder.register_import import matches
from tutti.modules.mitglieder.register_import.matches import Remembered, Target
from tutti.modules.mitglieder.register_import.merging import (
    NEW,
    SKIP,
    Cluster,
    Question,
    merge_rows,
    person_source,
)
from tutti.modules.mitglieder.register_import.reading import (
    ROLE_LABELS,
    End,
    RefusedImportError,
    Row,
    guess_roles,
    read_rows,
    unused_columns,
)
from tutti.modules.mitglieder.values import RegisterValueError, create_value, update_value
from tutti.table_import import (
    MAX_ROWS,
    ImportFileError,
    Sheet,
    normalize_header,
    parse_workbook,
)

# Rows of all files together; one file may have as many as any other import
MAX_TOTAL_ROWS = 5_000
MAX_FILES = 20
# Sheets of all files together; each one is a block of selects on the page
MAX_TOTAL_SHEETS = 100
# Kinds of the names the user can assign, in the order of the page
CHOICE_KINDS = ("status", "area", "function", "instrument", "qualification")
PERIOD_MODELS: dict[str, Any] = {
    "status": RegisterStatusPeriod,
    "area": RegisterAreaPeriod,
    "function": RegisterFunctionPeriod,
}
# Names the period services use for the lists
PERIOD_KINDS = {
    "status": "status",
    "area": "areas",
    "function": "functions",
    "instrument": "instruments",
}
SALUTATIONS = ("Frau", "Herr")
# A name nobody has decided about yet; it stays out like ``SKIP``
OPEN = ""
# Name under which the question for the people without any word about a status is asked
NOBODY_SAID = ""
KEEP = "keep"
EMPTY = "empty"
MAX_LENGTHS = {
    name: RegisterPerson.__table__.c[name].type.length  # type: ignore[attr-defined]
    for name in ("first_name", "last_name", "salutation", "birth_name", "birth_place", "street")
    + ("postal_code", "city", "district", "country", "occupation", "remark")
}


class ImportConflictError(Exception):
    """The card index changed while the import was written; nothing was stored."""


@dataclass(frozen=True)
class Options:
    """The choices of the user.

    :ivar roles: Role per column by sheet, ``None`` to guess them.
    :ivar values: ``new``, ``skip`` or the id of a value or instrument by kind and name; for the
        status and ``NOBODY_SAID`` the one of the people whose status no list tells.
    :ivar salutations: ``keep``, ``empty``, ``Frau`` or ``Herr`` by the salutation of the files.
    :ivar people: ``new``, ``skip`` or the key of a person by the key of a row.
    :ivar left_out: Keys of people who are not imported although they could be.
    :ivar overwrite: Whether differing data of the files replace those of the card index.
    """

    roles: list[list[str]] | None = None
    values: Mapping[tuple[str, str], str] = field(default_factory=dict)
    salutations: Mapping[str, str] = field(default_factory=dict)
    people: Mapping[str, str] = field(default_factory=dict)
    left_out: frozenset[str] = frozenset()
    overwrite: bool = False


@dataclass
class ValueChoice:
    """A name of the files and what it stands for in the club.

    :ivar kind: One of ``CHOICE_KINDS``.
    :ivar source: The name in the files, or ``NOBODY_SAID``.
    :ivar target: ``new``, ``skip``, ``OPEN`` or the id of the value or instrument.
    :ivar count: How many rows name it.
    :ivar options: Id and name of what can be chosen.
    :ivar association_name: What the association calls a function.
    :ivar note: Why it is left out, or what to look at.
    :ivar meaning: What a status means when the header of the file says so.
    :ivar suggestion: The target without a choice of this import.
    """

    kind: str
    source: str
    target: str
    count: int
    options: list[tuple[str, str]]
    association_name: str = ""
    note: str = ""
    meaning: StatusMeaning | None = None
    suggestion: str = OPEN


@dataclass
class SalutationChoice:
    """A salutation of the files and what is stored instead.

    :ivar source: The salutation in the files.
    :ivar target: ``keep``, ``empty``, ``Frau`` or ``Herr``.
    :ivar suggestion: What the word suggests, never taken without being chosen.
    :ivar before: The target without a choice of this import.
    """

    source: str
    target: str
    suggestion: str
    count: int
    before: str = KEEP


@dataclass
class Entry:
    """Something that is added to a person: a period, an instrument or a qualification.

    :ivar kind: One of ``CHOICE_KINDS``.
    :ivar target: Id of the value or instrument, or ``new``.
    :ivar source: Name in the files, finds a new value.
    :ivar name: Name shown.
    :ivar since: First day, ``None`` when nobody knows it.
    :ivar period_id: Period that only gets its missing first day.
    """

    kind: str
    target: str
    source: str
    name: str
    since: date | None = None
    period_id: uuid.UUID | None = None

    @property
    def text(self) -> str:
        """Describes the entry for the report.

        :return: E.g. ``Aktiv seit 01.09.1998``.
        """
        if self.since is None:
            return self.name
        return _("{name} seit {day}").format(name=self.name, day=format_day(self.since))


@dataclass
class PersonPlan:
    """What the import does with one person.

    :ivar key: Key of the person in the form.
    :ivar person: The person of the card index, ``None`` for a new one.
    :ivar values: Master data to store, for a change only what changes.
    :ivar changes: Old and new text of the changed fields by their German name.
    :ivar contacts: Contacts to add.
    :ivar ended: What a leaving would end, as it is now.
    :ivar left_out: Whether the user leaves the person out.
    """

    key: str
    label: str
    sources: list[str]
    person: RegisterPerson | None = None
    number: str = ""
    values: dict[str, Any] = field(default_factory=dict)
    changes: dict[str, tuple[str, str]] = field(default_factory=dict)
    contacts: list[dict[str, str]] = field(default_factory=list)
    entries: list[Entry] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    ended: list[str] = field(default_factory=list)
    left_out: bool = False

    @property
    def action(self) -> str:
        """Names what happens.

        :return: ``create``, ``update``, ``unchanged`` or ``skip``.
        """
        if self.left_out:
            return "skip"
        if self.person is None:
            return "create"
        return "update" if self.values or self.contacts or self.entries else "unchanged"


@dataclass
class Report:
    """What an import would do, and the choices it is based on.

    :ivar roles: Role per column by sheet.
    :ivar guessed: The roles without the choices of this import.
    :ivar notices: What the user should know about the check as a whole.
    """

    sheets: tuple[Sheet, ...]
    roles: list[list[str]]
    guessed: list[list[str]]
    options: Options
    people: list[PersonPlan]
    values: list[ValueChoice]
    salutations: list[SalutationChoice]
    questions: list[Question]
    dropped: list[tuple[str, str]]
    notices: list[str] = field(default_factory=list)

    def unused(self, index: int) -> list[str]:
        """Names the columns of a list that hold something and are left out.

        :param index: Index of the sheet.
        :return: Their headers.
        """
        return unused_columns(self.sheets[index], self.roles[index])

    @property
    def unused_by_sheet(self) -> list[tuple[str, list[str]]]:
        """Collects the columns that are left out for the page.

        :return: Name and headers of each sheet that has some.
        """
        found = [(sheet.name, self.unused(index)) for index, sheet in enumerate(self.sheets)]
        return [(name, headers) for name, headers in found if headers]

    def count(self, action: str) -> int:
        """Counts the people something happens to.

        :param action: See ``PersonPlan.action``.
        :return: Their number.
        """
        return sum(person.action == action for person in self.people)

    @property
    def importable(self) -> int:
        """Counts the people that are created or changed.

        :return: Their number.
        """
        return self.count("create") + self.count("update")

    @property
    def open_questions(self) -> int:
        """Counts the rows nobody has assigned yet.

        :return: Their number.
        """
        return sum(not question.decision for question in self.questions)

    @property
    def digest(self) -> str:
        """Identifies what the user has seen, so confirming writes that and nothing else.

        :return: Digest over the choices and everything that would be written.
        """
        return fingerprint(
            {
                "roles": self.roles,
                "values": [[v.kind, v.source, v.target] for v in self.values],
                "salutations": [[s.source, s.target] for s in self.salutations],
                # With the candidates: somebody created by the same form sent twice is a new one
                "questions": [
                    [q.row.key, q.decision, [c.key for c in q.candidates]] for q in self.questions
                ],
                "people": [
                    [
                        plan.key,
                        plan.action,
                        plan.number,
                        {name: str(value) for name, value in plan.values.items()},
                        [before for before, _after in plan.changes.values()],
                        plan.contacts,
                        [
                            [e.kind, e.target, e.source, str(e.since), str(e.period_id)]
                            for e in plan.entries
                        ],
                        plan.ended,
                    ]
                    for plan in self.people
                ],
            }
        )


@dataclass
class Outcome:
    """What an import wrote.

    :ivar problems: Person and message of what a rule refused.
    """

    created: int = 0
    updated: int = 0
    values: int = 0
    problems: list[tuple[str, str]] = field(default_factory=list)


def read_files(
    files: Iterable[tuple[str, bytes]], max_rows: int = MAX_ROWS, *, sheet_names: bool = False
) -> tuple[Sheet, ...]:
    """Reads the uploaded files; every sheet is named after its file.

    :param files: Name and content of each file.
    :param max_rows: Most rows of one file; all files together have ``MAX_TOTAL_ROWS``.
    :param sheet_names: Whether the name of a sheet counts even when a workbook has only one.
    :return: All sheets.
    :raises RefusedImportError: For a file that is no table, or too many of them or their rows.
    """
    sheets: list[Sheet] = []
    for number, (name, content) in enumerate(files, start=1):
        if number > MAX_FILES:
            raise RefusedImportError(
                _("Höchstens {max} Dateien auf einmal.").format(max=MAX_FILES), "files"
            )
        title = name.rsplit("/", 1)[-1].rsplit(".", 1)[0][:60] or _("Datei {n}").format(n=number)
        try:
            found = parse_workbook(name, content, whole=True, max_rows=max_rows)
        except ImportFileError as error:
            raise RefusedImportError(f"{name}: {error}", f"files.{number - 1}") from error
        for sheet in found:
            alone = len(found) == 1 and not (sheet_names and name.lower().endswith(".xlsx"))
            shown = title if alone else f"{title} · {sheet.name}"[:100]
            sheets.append(Sheet(shown, sheet.table))
        # After each file, so nobody makes the server parse many huge ones only to refuse them
        check_total(sheets)
    if not sheets:
        raise RefusedImportError(_("Wähle mindestens eine Datei."), "files")
    return tuple(sheets)


def check_total(sheets: Sequence[Sheet]) -> None:
    """Checks the limits over all files.

    :param sheets: All sheets.
    :raises RefusedImportError: When there are too many sheets or rows.
    """
    if len(sheets) > MAX_TOTAL_SHEETS:
        raise RefusedImportError(
            _("Die Dateien haben zusammen mehr als {max} Blätter.").format(max=MAX_TOTAL_SHEETS),
            "files",
        )
    if sum(len(sheet.table.rows) for sheet in sheets) > MAX_TOTAL_ROWS:
        raise RefusedImportError(
            _("Die Dateien haben zusammen mehr als {max} Zeilen.").format(max=MAX_TOTAL_ROWS),
            "files",
        )


@dataclass
class _Known:
    """The card index as far as the comparison needs it, read once for all people."""

    people: list[RegisterPerson]
    values: list[RegisterValue]
    contacts: dict[uuid.UUID, list[RegisterContact]]
    periods: dict[tuple[str, uuid.UUID], list[Any]]


def _load(db: Session, account_id: uuid.UUID) -> _Known:
    """Reads the card index of a club.

    :param db: Database session.
    :param account_id: The club.
    :return: People, values, contacts and entries.
    """
    people = list(
        db.scalars(
            select(RegisterPerson)
            .where(RegisterPerson.account_id == account_id)
            .order_by(RegisterPerson.member_number)
        )
    )
    values = list(
        db.scalars(
            select(RegisterValue)
            .where(RegisterValue.account_id == account_id)
            .order_by(RegisterValue.position, RegisterValue.name)
        )
    )
    mine = select(RegisterPerson.id).where(RegisterPerson.account_id == account_id)
    contacts: dict[uuid.UUID, list[RegisterContact]] = defaultdict(list)
    for contact in db.scalars(
        select(RegisterContact)
        .where(RegisterContact.person_id.in_(mine))
        .order_by(RegisterContact.position, RegisterContact.id)
    ):
        contacts[contact.person_id].append(contact)
    return _Known(people, values, contacts, load_entries(db, account_id))


def load_entries(db: Session, account_id: uuid.UUID) -> dict[tuple[str, uuid.UUID], list[Any]]:
    """Reads the periods, instruments and qualifications of all people of a club.

    :param db: Database session.
    :param account_id: The club.
    :return: The rows by kind (``CHOICE_KINDS``) and person.
    """
    mine = select(RegisterPerson.id).where(RegisterPerson.account_id == account_id)
    entries: dict[tuple[str, uuid.UUID], list[Any]] = defaultdict(list)
    models = {
        **PERIOD_MODELS,
        "instrument": RegisterInstrument,
        "qualification": RegisterPersonQualification,
    }
    for kind, model in models.items():
        for row in db.scalars(select(model).where(model.person_id.in_(mine)).order_by(model.id)):
            entries[kind, row.person_id].append(row)
    return entries


def value_of(row: Any) -> uuid.UUID:
    """Reads which value or instrument an entry names.

    :param row: A period, instrument or qualification.
    :return: Its id.
    """
    for name in ("value_id", "instrument_id", "kind_value_id"):
        if hasattr(row, name):
            return getattr(row, name)
    raise TypeError(type(row))  # pragma: no cover


def _instrument_parts(text: str, known: Mapping[str, str]) -> list[str]:
    """Splits "Trompete / Flügelhorn" into its instruments, the main one first.

    :param text: The cell.
    :param known: Instrument id by normalized spelling; a name with a slash of its own stays whole.
    :return: The names.
    """
    if normalize(text) in known:
        return [text]
    parts = [part.strip() for chunk in text.split("/") for part in chunk.split(",")]
    return list(dict.fromkeys(part for part in parts if part))


class _Values:
    """Finds out what the names in the files stand for."""

    def __init__(
        self,
        db: Session,
        ctx: GroupContext,
        known: _Known,
        remembered: Remembered,
        options: Options,
    ) -> None:
        """Prepares the lists of the club.

        :param db: Database session.
        :param ctx: Group context of the request.
        :param known: The card index.
        :param remembered: Choices of earlier imports.
        :param options: Choices of the user.
        """
        self.db, self.ctx = db, ctx
        self.remembered, self.options = remembered, options
        self.lists: dict[str, list[RegisterValue]] = defaultdict(list)
        for value in known.values:
            self.lists[value.kind.value].append(value)
        self.by_id = {str(value.id): value for value in known.values}
        candidates = load_candidates(db, account_scope(ctx))
        self.instruments = {str(c.instrument_id): c.name for c in candidates if not c.is_score}
        self.spellings: dict[str, str] = {}
        for candidate in candidates:
            if not candidate.is_score:
                for alias in candidate.aliases:
                    self.spellings.setdefault(alias, str(candidate.instrument_id))
        self.choices: dict[tuple[str, str], ValueChoice] = {}

    def _suggest(self, kind: str, source: str, meaning: StatusMeaning | None) -> str:
        """Finds what a name certainly stands for, by an earlier choice or exactly this name.

        :param kind: One of ``CHOICE_KINDS``.
        :param source: The name in the files.
        :param meaning: What a status means when the header says so.
        :return: ``skip``, an id or ``OPEN``.
        """
        if source == NOBODY_SAID:
            return SKIP
        before = self.remembered.targets.get((kind, source.lower()[: matches.MAX_SOURCE]))
        if before is not None:
            if before.text == SKIP:
                return SKIP
            if self._offered(kind, str(before.row_id)):
                return str(before.row_id)
        if kind == "instrument":
            return self.spellings.get(normalize(source), OPEN)
        same = self._named(kind, source)
        if not same and kind == "function":
            same = [
                v
                for v in self.lists[kind]
                if v.association_name and v.association_name.casefold() == source.casefold()
            ]
        if not same and meaning:
            same = [v for v in self.lists[kind] if v.meaning == meaning and not v.archived]
        return str(same[0].id) if len(same) == 1 and not same[0].archived else OPEN

    def _named(self, kind: str, source: str) -> list[RegisterValue]:
        """Finds the values of a list that have a name.

        :param kind: One of ``CHOICE_KINDS``.
        :param source: The name in the files.
        :return: The values, also archived ones.
        """
        return [v for v in self.lists[kind] if v.name.casefold() == source.casefold()]

    def _offered(self, kind: str, target: str) -> bool:
        """Tells whether a target can be chosen for a kind.

        :param kind: One of ``CHOICE_KINDS``.
        :param target: Id as text.
        :return: ``True`` for a value of the list that is not archived, or an instrument.
        """
        if kind == "instrument":
            return target in self.instruments
        value = self.by_id.get(target)
        return value is not None and value.kind.value == kind and not value.archived

    def _note(self, choice: ValueChoice) -> str:
        """Explains a choice that needs a look.

        :param choice: The choice.
        :return: The note, empty when all is well.
        """
        if choice.target == OPEN:
            if choice.kind == "instrument":
                return _("Nicht im Instrumentenkatalog. Ordne es zu, sonst bleibt es weg.")
            if any(v.archived for v in self._named(choice.kind, choice.source)):
                return _("Dieser Wert ist in der Werteliste archiviert.")
            return _("Nicht in der Werteliste. Ordne es zu, sonst bleibt es weg.")
        value = self.by_id.get(choice.target)
        role = self.db.get(GroupRole, value.role_id) if value and value.role_id else None
        if role is not None and not can_link_role(self.db, self.ctx, role):
            return _(
                "Mit dieser Funktion ist die Rolle „{role}“ verbunden, die du nicht vergeben "
                "darfst. Sie wird nicht übernommen."
            ).format(role=role.name)
        return ""

    def resolve(
        self,
        kind: str,
        source: str,
        association_name: str = "",
        meaning: StatusMeaning | None = None,
    ) -> ValueChoice:
        """Finds the choice for a name, the same one for every row that has it.

        :param kind: One of ``CHOICE_KINDS``.
        :param source: The name in the files.
        :param association_name: What the association calls a function.
        :param meaning: What a status means when the header says so.
        :return: The choice.
        """
        key = (kind, source.lower())
        choice = self.choices.setdefault(key, self.look_up(kind, source, meaning))
        choice.count += 1
        choice.association_name = choice.association_name or association_name
        return choice

    def look_up(self, kind: str, source: str, meaning: StatusMeaning | None = None) -> ValueChoice:
        """Finds out what a name stands for without asking the user for it.

        :param kind: One of ``CHOICE_KINDS``.
        :param source: The name in the files.
        :param meaning: What a status means when the header says so.
        :return: The choice of the page, or what it would be.
        """
        key = (kind, source.lower())
        if key in self.choices:
            return self.choices[key]
        chosen = self.options.values.get(key, "")
        if chosen == NEW and (
            kind == "instrument" or source == NOBODY_SAID or self._named(kind, source)
        ):
            # Not possible, or the list has it already and creating it would be refused
            chosen = OPEN
        suggestion = self._suggest(kind, source, meaning)
        target = chosen if chosen in (NEW, SKIP) or self._offered(kind, chosen) else suggestion
        choices = (
            list(self.instruments.items())
            if kind == "instrument"
            else [(str(v.id), v.name) for v in self.lists[kind] if not v.archived]
        )
        choice = ValueChoice(
            kind, source, target, 0, choices, meaning=meaning, suggestion=suggestion
        )
        choice.note = self._note(choice)
        return choice

    def keys(self, choice: ValueChoice) -> set[tuple[str, str]]:
        """Names what a choice is about, so two spellings of one value are found.

        :param choice: The choice.
        :return: Kind with the name in the files, the name in the club and the id.
        """
        names = {normalize_header(choice.source), normalize_header(self.name(choice))}
        return {(choice.kind, name) for name in names} | (
            {(choice.kind, choice.target)} if choice.target not in (NEW, SKIP, OPEN) else set()
        )

    def usable(self, choice: ValueChoice) -> bool:
        """Tells whether a name leads to an entry.

        :param choice: The choice.
        :return: ``False`` for one that is left out or that the user may not give.
        """
        return choice.target not in (SKIP, OPEN) and not choice.note

    def name(self, choice: ValueChoice) -> str:
        """Names the value a choice leads to.

        :param choice: The choice.
        :return: The name in the club, for a new value the one of the files.
        """
        if choice.kind == "instrument":
            return self.instruments.get(choice.target, choice.source)
        value = self.by_id.get(choice.target)
        return value.name if value is not None else choice.source

    def meaning(self, choice: ValueChoice) -> StatusMeaning | None:
        """Tells what a status means, also one that does not exist yet.

        :param choice: Choice of a status.
        :return: The meaning, ``None`` when nobody knows it.
        """
        value = self.by_id.get(choice.target)
        if value is None:
            return choice.meaning or default_meaning(ValueKind.STATUS, choice.source)
        return value.meaning

    def leaves(self, choice: ValueChoice) -> bool:
        """Tells whether a status means that somebody left or died.

        :param choice: Choice of a status.
        :return: ``True`` for such a status.
        """
        return self.meaning(choice) in LEFT


def suggested_salutation(source: str) -> str:
    """Suggests a salutation from a word that names the gender, e.g. "Musikfreundin".

    The report to the association reads the gender from the salutation, so it is only a
    suggestion: the user has to choose it.

    :param source: Salutation in the files.
    :return: ``Frau``, ``Herr`` or empty when the word does not tell.
    """
    text = source.strip().lower()
    if "(" in text or "/" in text or not text:
        return ""
    if text.startswith(("frau", "fräulein")) or text.endswith("in"):
        return "Frau"
    if text.startswith("herr") or text.endswith(("freund", "kamerad", "kollege")):
        return "Herr"
    return ""


class _Named(NamedTuple):
    """A value a cell names for a person.

    :ivar since: First day, ``None`` when the file does not say.
    :ivar source: File and line.
    """

    choice: ValueChoice
    since: date | None
    source: str


@dataclass(frozen=True)
class _Sign:
    """Something in the lists or the card index that says that entries are over, or may be.

    :ivar day: Last day, or the day of the leaving; ``None`` when nobody knows it.
    :ivar text: The sign for the user.
    :ivar about: Keys of the value it is about, see ``_Values.keys``.
    :ivar leaving: Whether it is about every status, area and function of the person.
    :ivar entry: The leaving itself when it could come in.
    """

    day: date | None
    text: str
    about: set[tuple[str, str]] = field(default_factory=set)
    leaving: bool = False
    entry: ValueChoice | None = None


def _end_text(end: End, source: str) -> str:
    """Describes a cell that says that a value is over.

    :param end: The cell.
    :param source: File and line.
    :return: E.g. ``„Aktiv“ bis 31.12.2010 (Liste, Zeile 2)``.
    """
    if end.day is not None:
        text = _("„{name}“ bis {day} ({source})")
        return text.format(name=end.value.name, day=format_day(end.day), source=source)
    return _("„{cell}“ bei „{name}“ ({source})").format(
        cell=end.cell[:40], name=end.value.name, source=source
    )


def _earliest(group: Sequence[_Named]) -> date | None:
    """Finds the first day of a value.

    :param group: Entries about it.
    :return: The earliest day known.
    """
    return min((entry.since for entry in group if entry.since), default=None)


def _tell_days(plan: PersonPlan, name: str, group: Sequence[_Named]) -> None:
    """Notes that the lists have several first days for a value.

    :param plan: The plan, gets the warning.
    :param name: Name of the value.
    :param group: Entries about it.
    """
    days = sorted({entry.since for entry in group if entry.since})
    if len(days) > 1:
        plan.warnings.append(
            _("„{name}“ hat in den Listen mehrere Tage: {days}. Übernommen wird der erste.").format(
                name=name, days=", ".join(format_day(day) for day in days)
            )
        )


class _Planner:
    """Compares each person of the files with the card index."""

    def __init__(
        self,
        known: _Known,
        values: _Values,
        remembered: Remembered,
        options: Options,
        questions: Sequence[Question],
    ) -> None:
        """Takes what all people share.

        :param known: The card index.
        :param values: What the names stand for.
        :param remembered: Choices of earlier imports.
        :param options: Choices of the user.
        :param questions: The questions; who is a candidate of an open one is not complete yet.
        """
        self.known, self.values, self.options = known, values, options
        self.unclear: dict[str, list[Row]] = defaultdict(list)
        for question in questions:
            for candidate in () if question.decision else question.candidates:
                self.unclear[candidate.key].append(question.row)
        self.before = remembered.texts(matches.SALUTATION)
        self.salutations: dict[str, SalutationChoice] = {}

    def _salutation(self, source: str) -> str:
        """Applies the choice for a salutation.

        :param source: Salutation in the files.
        :return: What is stored, empty for none.
        """
        choice = self.salutations.get(source)
        if choice is None:
            targets = (KEEP, EMPTY, *SALUTATIONS)
            before = self.before.get(source[: matches.MAX_SOURCE], KEEP)
            before = before if before in targets else KEEP
            chosen = self.options.salutations.get(source, before)
            target = chosen if chosen in targets else KEEP
            choice = SalutationChoice(source, target, suggested_salutation(source), 0, before)
            self.salutations[source] = choice
        choice.count += 1
        return {KEEP: source, EMPTY: ""}.get(choice.target, choice.target)

    def _data(self, plan: PersonPlan, rows: Sequence[Row]) -> dict[str, Any]:
        """Collects the master data of a person; the first file that knows something wins.

        :param plan: The plan, gets a warning for data that differ between the files.
        :param rows: Rows of the person.
        :return: Value by field.
        """
        data: dict[str, Any] = {}
        for row in rows:
            found = {
                "first_name": row.first_name,
                "last_name": row.last_name,
                "birth_date": row.birth_date,
                **row.fields,
            }
            if found.get("salutation"):
                found["salutation"] = self._salutation(found["salutation"])
            for name, value in found.items():
                if not value:
                    continue
                limit = MAX_LENGTHS.get(name)
                if limit and len(value) > limit:
                    plan.warnings.append(
                        _("{field} ist zu lang und wurde gekürzt.").format(
                            field=PERSON_FIELDS[name]
                        )
                    )
                    value = value[:limit]
                if name not in data:
                    data[name] = value
                elif data[name] != value and name != "salutation":
                    plan.warnings.append(
                        _("{field}: „{first}“, in {source} steht „{other}“.").format(
                            field=PERSON_FIELDS[name],
                            first=_shown(data[name]),
                            source=row.source,
                            other=_shown(value),
                        )
                    )
        return data

    def _compare(self, plan: PersonPlan, data: dict[str, Any]) -> None:
        """Keeps only what changes for a person who is there already.

        :param plan: The plan, gets values, changes and warnings.
        :param data: Data of the files.
        """
        person = plan.person
        if person is None:
            plan.values = data
            return
        if plan.number and plan.number != person.member_number:
            data = {"member_number": plan.number, **data}
        for name, new in data.items():
            old = getattr(person, name)
            if old == new:
                continue
            if old and not self.options.overwrite:
                plan.warnings.append(
                    _("{field} bleibt „{old}“, in der Datei steht „{new}“.").format(
                        field=PERSON_FIELDS[name], old=_shown(old), new=_shown(new)
                    )
                )
                continue
            plan.values[name] = new
            plan.changes[str(PERSON_FIELDS[name])] = (_shown(old), _shown(new))

    def _contacts(self, plan: PersonPlan, rows: Sequence[Row]) -> None:
        """Finds the contacts a person does not have yet.

        :param plan: The plan.
        :param rows: Rows of the person.
        """
        there = self.known.contacts.get(plan.person.id, []) if plan.person else []
        seen = {_contact_key(contact.value) for contact in there}
        for row in rows:
            for kind, value in row.contacts:
                key = _contact_key(value)
                if key not in seen:
                    seen.add(key)
                    plan.contacts.append({"kind": kind, "value": value})

    def _named(self, rows: Sequence[Row]) -> list[_Named]:
        """Collects status, areas, functions, instruments and qualifications of a person.

        :param rows: Rows of the person.
        :return: One entry for each cell, also those that are open or left out.
        """
        found = []
        for row in rows:
            for v in row.values:
                choice = self.values.resolve(v.kind, v.name, v.association_name, v.meaning)
                found.append(_Named(choice, v.since, row.source))
            for text in row.instruments:
                for part in _instrument_parts(text, self.values.spellings):
                    found.append(_Named(self.values.resolve("instrument", part), None, row.source))
        return found

    def _leaves(self, choice: ValueChoice) -> bool:
        """Tells whether an entry is a leaving.

        :param choice: Choice of an entry, also an open one or one that is left out.
        :return: ``True`` for a status that means that somebody left or died.
        """
        return choice.kind == "status" and self.values.leaves(choice)

    def _signs(self, plan: PersonPlan, rows: Sequence[Row], named: Sequence[_Named]) -> list[_Sign]:
        """Collects all that says that something of the person is over, or may be.

        From all lists and the card index: last days and a no, leavings (also those that are open
        or left out), statuses nobody has assigned, and a leaving Tutti knows already. Rows that
        wait for an answer count too, they may be about this person.

        :param plan: The plan.
        :param rows: Rows of the person.
        :param named: Entries of the files.
        :return: The signs.
        """
        signs = []
        waiting = self.unclear.get(plan.key, [])
        named = [
            *named,
            *(
                _Named(self.values.look_up(v.kind, v.name, v.meaning), v.since, row.source)
                for row in waiting
                for v in row.values
            ),
        ]
        for row in [*rows, *waiting]:
            for end in row.ends:
                kinds = [end.value.kind] if end.value.kind else list(PERIOD_MODELS)
                about = [self.values.look_up(k, end.value.name, end.value.meaning) for k in kinds]
                signs.append(
                    _Sign(
                        end.day,
                        _end_text(end, row.source),
                        set().union(*(self.values.keys(choice) for choice in about)),
                        leaving=not end.denied and any(self._leaves(choice) for choice in about),
                    )
                )
        for choice, since, source in named:
            if self._leaves(choice):
                day = format_day(since) if since else _("ohne Tag")
                text = _("„{name}“ {day} ({source})").format(
                    name=choice.source, day=day, source=source
                )
                signs.append(_Sign(since, text, leaving=True, entry=choice))
            elif (choice.kind, choice.target) == ("status", OPEN) and not (
                choice.meaning or default_meaning(ValueKind.STATUS, choice.source)
            ):
                text = _("„{name}“ ist noch nicht zugeordnet ({source})").format(
                    name=choice.source, source=source
                )
                signs.append(_Sign(None, text, leaving=True))
        for period in self.known.periods.get(("status", plan.person.id), []) if plan.person else ():
            value = self.values.by_id[str(period.value_id)]
            if value.meaning in LEFT:
                day = period.valid_to or period.valid_from
                text = _("in Tutti steht „{name}“").format(name=value.name)
                signs.append(_Sign(day, text, leaving=True))
        return signs

    def _entries(self, plan: PersonPlan, rows: Sequence[Row]) -> None:
        """Finds the entries a person does not have yet.

        A value the person has or had is left alone: what was ended in Tutti must not come back
        with an old list, only a first day nobody knew is filled in. One rule holds for all that
        comes in and runs on, also for such a day: nothing speaks against it, or it began for
        certain after the end, or a leaving that comes in as well ends it. A leaving has to pass
        ``_may_leave``, no matter whether it is new or only gets its day.

        :param plan: The plan, gets entries and warnings.
        :param rows: Rows of the person.
        """
        named = self._named(rows)
        signs = self._signs(plan, rows, named)
        groups: dict[tuple[str, str], list[_Named]] = {}
        for entry in named:
            choice = entry.choice
            if self.values.usable(choice):
                key = choice.source.lower() if choice.target == NEW else choice.target
                groups.setdefault((choice.kind, key), []).append(entry)
        # With the period of Tutti when only its first day is missing
        found: list[tuple[Any, list[_Named]]] = []
        for group in groups.values():
            same = self._same(plan, group[0].choice)
            if not same:
                found.append((None, group))
            elif group[0].choice.kind in PERIOD_MODELS and [p.valid_from for p in same] == [None]:
                found.append((same[0], group))
            else:
                self._tell_other_days(plan, group, same)
        # Leavings first, what they end depends on them
        found.sort(
            key=lambda each: (
                not self._leaves(each[1][0].choice),
                (_earliest(each[1]) or date.min) if self._leaves(each[1][0].choice) else date.min,
            )
        )
        # What began after every end stays, so no leaving may end it
        again = [
            entry
            for row, group in found
            if row is None
            and group[0].choice.kind in PERIOD_MODELS
            and not self._leaves(group[0].choice)
            for entry in group
            if not self._against(entry, signs, {})
        ]
        begun = {
            row.id: max((entry.since for entry in group if entry.since), default=None)
            for row, group in found
            if row is not None
        }
        held: dict[str, None] = {}
        reasons: dict[str, None] = {}
        coming: dict[int, date | None] = {}
        # A leaving ends the others, so it is written after them
        last: list[Entry] = []
        ways: list[tuple[StatusMeaning | None, str, date | None]] = []
        for row, group in found:
            choice = group[0].choice
            leaving = self._leaves(choice)
            if row is not None:
                day = self._first_day(row, group, signs, coming)
                if (
                    day
                    and leaving
                    and not self._may_leave(plan, choice, day, again, begun, row.valid_to)
                ):
                    day = None
                if day:
                    entry = replace(self._entry(choice, day), period_id=row.id)
                    (last if leaving else plan.entries).append(entry)
                if day and leaving:
                    coming.update((id(entry.choice), day) for entry in group)
                    ways.append((self.values.meaning(choice), self.values.name(choice), day))
                self._tell_other_days(plan, group, [row], day)
                continue
            against = [self._against(entry, signs, coming) for entry in group]
            free = [entry for entry, texts in zip(group, against, strict=True) if not texts]
            if not free:
                held[f"„{self.values.name(choice)}“"] = None
                reasons.update(dict.fromkeys(text for texts in against for text in texts))
                continue
            for entry, texts in zip(group, against, strict=True):
                if texts and entry.since:
                    since_text = _("„{name}“ seit {day}").format(
                        name=self.values.name(choice), day=format_day(entry.since)
                    )
                    held[since_text] = None
                    reasons.update(dict.fromkeys(texts))
            since = _earliest(free)
            _tell_days(plan, self.values.name(choice), free)
            if leaving and not self._may_leave(plan, choice, since, again, begun):
                continue
            if choice.kind == "qualification" and since and since > today():
                # The rule of the qualifications would refuse it while writing
                plan.warnings.append(
                    _(
                        "„{name}“ hat ein Datum in der Zukunft ({day}) und wird nicht übernommen."
                    ).format(name=self.values.name(choice), day=format_day(since))
                )
                continue
            if leaving:
                coming.update((id(entry.choice), since) for entry in group)
                ways.append((self.values.meaning(choice), self.values.name(choice), since))
            (last if leaving else plan.entries).append(self._entry(choice, since))
        plan.entries += last
        self._compare_leavings(plan, ways)
        if held:
            plan.warnings.append(
                _("{names} wird nicht übernommen, dagegen spricht: {reasons}.").format(
                    names=", ".join(held), reasons="; ".join(reasons)
                )
            )

    def _compare_leavings(
        self, plan: PersonPlan, coming: Sequence[tuple[StatusMeaning | None, str, date | None]]
    ) -> None:
        """Notes a leaving after the death, and a death without a day beside a leaving with one.

        :param plan: The plan, gets the warning.
        :param coming: Meaning, name and day of the leavings that come in; without one nothing is
            told, what is in Tutti already has been looked at.
        """
        if not coming:
            return
        filled = {entry.period_id for entry in plan.entries}
        known = [
            (value.meaning, value.name, period.valid_from)
            for period in (
                self.known.periods.get(("status", plan.person.id), []) if plan.person else ()
            )
            for value in [self.values.by_id[str(period.value_id)]]
            if period.valid_to is None and period.id not in filled
        ]
        ways = [*known, *coming]
        for left, name, day in ways:
            for died, other, died_on in ways:
                if (left, died) != (StatusMeaning.LEFT, StatusMeaning.DECEASED) or day is None:
                    continue
                if died_on is None or died_on < day:
                    plan.warnings.append(
                        _(
                            "Bitte prüfen, ob beides stimmt: „{left}“ {day}, „{died}“ {died_on}."
                        ).format(
                            left=name,
                            day=format_day(day),
                            died=other,
                            died_on=format_day(died_on) if died_on else _("ohne Tag"),
                        )
                    )

    def _entry(self, choice: ValueChoice, since: date | None) -> Entry:
        """Builds the entry of a choice.

        :param choice: The choice.
        :param since: First day.
        :return: The entry.
        """
        return Entry(choice.kind, choice.target, choice.source, self.values.name(choice), since)

    def _against(
        self, entry: _Named, signs: Sequence[_Sign], coming: Mapping[int, date | None]
    ) -> list[str]:
        """Lists what speaks against an entry that would run on from now on.

        :param entry: The entry.
        :param signs: What is over, or may be.
        :param coming: First day of the leavings that come in too, by the identity of the choice.
        :return: The texts of the signs; empty when it may come in.
        """
        choice, since, _source = entry
        keys = self.values.keys(choice)
        ends = choice.kind in PERIOD_MODELS and not self._leaves(choice)
        found = []
        for sign in signs:
            if not (sign.about & keys or (sign.leaving and ends)):
                continue
            if sign.day is not None and since is not None and since > sign.day:
                continue
            last = coming.get(id(sign.entry)) if sign.entry else None
            if last is None or (since is not None and since >= last):
                found.append(sign.text)
        return found

    def _same(self, plan: PersonPlan, choice: ValueChoice) -> list[Any]:
        """Finds what Tutti has about a value of a person.

        :param plan: The plan.
        :param choice: Choice of the value.
        :return: Its periods or qualifications, also those that are over.
        """
        rows = self.known.periods.get((choice.kind, plan.person.id), []) if plan.person else []
        return [row for row in rows if str(value_of(row)) == choice.target]

    def _first_day(
        self,
        row: Any,
        group: Sequence[_Named],
        signs: Sequence[_Sign],
        coming: Mapping[int, date | None],
    ) -> date | None:
        """Finds the first day of a period that has none in Tutti.

        :param row: The period.
        :param group: Entries of the files about its value.
        :param signs: What is over, or may be. A day of what is over may not belong to a period
            that runs.
        :param coming: First day of the leavings that come in too.
        :return: The earliest day that fits, ``None`` without one.
        """
        over = row.valid_to is not None and row.valid_to < today()
        return _earliest(
            [
                entry
                for entry in group
                if entry.since and (row.valid_to is None or entry.since <= row.valid_to)
                if over or not self._against(entry, signs, coming)
            ]
        )

    def _tell_other_days(
        self,
        plan: PersonPlan,
        group: Sequence[_Named],
        rows: Sequence[Any],
        filled: date | None = None,
    ) -> None:
        """Notes first days of the files that Tutti does not take over.

        :param plan: The plan, gets the warning.
        :param group: Entries of the files about one value.
        :param rows: What Tutti has about it.
        :param filled: The first day that is filled in.
        """
        choice = group[0].choice
        begun = "obtained_on" if choice.kind == "qualification" else "valid_from"
        there = {filled, *(getattr(row, begun) for row in rows)}
        days = sorted({entry.since for entry in group if entry.since} - there)
        if days:
            plan.warnings.append(
                _(
                    "„{name}“ steht in den Listen auch seit {days}. In Tutti bleibt es, wie es ist."
                ).format(name=self.values.name(choice), days=", ".join(map(format_day, days)))
            )

    def _may_leave(
        self,
        plan: PersonPlan,
        choice: ValueChoice,
        since: date | None,
        again: Sequence[_Named],
        begun: Mapping[uuid.UUID, date | None],
        until: date | None = None,
    ) -> bool:
        """Decides about a leaving that is new or gets its day.

        It ends everything that runs, the membership and its roles too, and shortens what ended
        after it. So when there is something like that it needs a day and the consent to overwrite.

        :param plan: The plan, gets a warning and what would end.
        :param choice: Choice of the leaving.
        :param since: Its day.
        :param again: Entries that began after every end the lists know.
        :param begun: Latest first day in the lists of the periods that have none in Tutti.
        :param until: Last day of a leaving Tutti knows; what began after it is not touched.
        :return: Whether it comes in.
        """
        name = self.values.name(choice)
        there = [
            (self.values.by_id[str(period.value_id)].name, period, first)
            for kind in PERIOD_MODELS
            for period in (
                self.known.periods.get((kind, plan.person.id), []) if plan.person else ()
            )
            # A leaving ends no other leaving
            if self.values.by_id[str(period.value_id)].meaning not in LEFT
            for first in [period.valid_from or begun.get(period.id)]
            if not (until and first and first > until)
        ]
        later = [
            self.values.name(entry.choice)
            for entry in again
            if not (until and entry.since and entry.since > until)
        ] + [
            name for name, _period, first in there if since and first and since <= first <= today()
        ]
        if later:
            plan.warnings.append(
                _("„{status}“ bleibt weg, weil danach „{name}“ begonnen hat.").format(
                    status=name, name=later[0]
                )
            )
            return False
        end = min(since or today(), today())
        runs = [p for _name, p, _first in there if p.valid_to is None or p.valid_to >= end]
        if not runs:
            return True
        # Without a day the rules would refuse it: on which day should everything end?
        ends = self.options.overwrite and since is not None and until is None
        text = (
            _(
                "„{status}“ beendet alles, was für diese Person danach noch läuft, auch ihre "
                "Mitgliedschaft in den Gruppen."
            )
            if ends
            else _(
                "„{status}“ bleibt weg, weil in Tutti ein Status, ein Bereich oder eine Funktion "
                "noch läuft oder erst danach endet."
            )
        )
        plan.warnings.append(text.format(status=name))
        if ends:
            plan.ended = sorted(
                {*plan.ended, *(f"{p.id} {p.valid_from} {p.valid_to}" for p in runs)}
            )
        return ends

    def _missing_status(self, plan: PersonPlan, rows: Sequence[Row]) -> None:
        """Decides about a new person whose status no list tells.

        An empty cell says nothing, so the person has none until the user chooses one for all of
        them at once. Where a cell names a status, an area or a function only the note helps.

        :param plan: The plan, gets a warning or the status the user has chosen.
        :param rows: Rows of the person.
        """
        if plan.key in self.unclear:
            plan.warnings.append(_("Eine offene Frage betrifft vielleicht diese Person."))
        elif not any(row.tells for row in rows):
            choice = self.values.resolve("status", NOBODY_SAID)
            if self.values.usable(choice):
                plan.entries.append(self._entry(choice, None))
                return
        plan.warnings.append(_("Kein Status zugeordnet, die Person kommt ohne in die Kartei."))

    def plan(self, cluster: Cluster) -> PersonPlan:
        """Plans one person.

        :param cluster: The person with the rows of the files.
        :return: The plan.
        """
        rows = cluster.rows
        plan = PersonPlan(
            cluster.key,
            cluster.label,
            [row.source for row in rows],
            cluster.person,
            cluster.wanted,
            warnings=[problem for row in rows for problem in row.problems],
            left_out=cluster.key in self.options.left_out,
        )
        taken = next((row.number for row in rows if row.number), "")
        if plan.person is None and taken and not plan.number:
            plan.warnings.append(
                _(
                    "Die Mitgliedsnummer {number} hat schon jemand anderes, die Person bekommt "
                    "die nächste freie."
                ).format(number=taken)
            )
        data = self._data(plan, rows)
        if not data.get("last_name") and not (plan.person and plan.person.last_name):
            plan.warnings.append(_("Der Nachname fehlt."))
        if not data.get("first_name") and plan.person is None:
            plan.warnings.append(_("Der Vorname fehlt."))
        self._compare(plan, data)
        self._contacts(plan, rows)
        self._entries(plan, rows)
        if plan.person is None and not any(entry.kind == "status" for entry in plan.entries):
            self._missing_status(plan, rows)
        return plan


def _shown(value: Any) -> str:
    """Writes a value of a field for the report.

    :param value: Text or day.
    :return: The text, a day the German way.
    """
    return format_day(value) if isinstance(value, date) else str(value or "")


def _contact_key(value: str) -> str:
    """Reduces a contact so that the same number in another spelling is found.

    :param value: Number or address.
    :return: Digits with the German prefix as ``0``, or the address in lower case.
    """
    if "@" in value:
        return value.strip().lower()
    digits = "".join(char for char in value if char.isdigit())
    if value.strip().startswith("+49") or digits.startswith("0049"):
        digits = "0" + digits.removeprefix("00").removeprefix("49").removeprefix("0")
    return digits or value.strip().lower()


def checked_roles(sheets: Sequence[Sheet], roles: Sequence[Sequence[str]]) -> list[list[str]]:
    """Fits the roles of a form to the sheets.

    :param sheets: The sheets.
    :param roles: Roles from the request.
    :return: One known role per column.
    """
    fitted = []
    for index, sheet in enumerate(sheets):
        given = roles[index] if index < len(roles) else []
        fitted.append(
            [
                given[column] if column < len(given) and given[column] in ROLE_LABELS else ""
                for column in range(len(sheet.table.headers))
            ]
        )
    return fitted


def analyze(db: Session, ctx: GroupContext, sheets: tuple[Sheet, ...], options: Options) -> Report:
    """Compares the lists with the card index and writes nothing.

    :param db: Database session.
    :param ctx: Group context of the request; its account is the club.
    :param sheets: The parsed lists.
    :param options: Choices of the user.
    :return: The report.
    """
    account_id = account_scope(ctx)
    remembered = matches.load(db, account_id)
    known = _load(db, account_id)
    names = {
        kind: frozenset(normalize_header(v.name) for v in known.values if v.kind.value == kind)
        for kind in PERIOD_MODELS
    }
    guessed = guess_roles(sheets, remembered.texts(matches.COLUMN), names)
    roles = guessed if options.roles is None else checked_roles(sheets, options.roles)
    merged = merge_rows(
        read_rows(sheets, roles), known.people, options.people, remembered.ids(matches.PERSON)
    )
    values = _Values(db, ctx, known, remembered, options)
    planner = _Planner(known, values, remembered, options, merged.questions)
    people = [planner.plan(cluster) for cluster in merged.clusters]
    order = {kind: position for position, kind in enumerate(CHOICE_KINDS)}
    return Report(
        sheets=sheets,
        roles=roles,
        guessed=guessed,
        options=options,
        people=sorted(people, key=lambda plan: plan.label.lower()),
        values=sorted(values.choices.values(), key=lambda v: (order[v.kind], v.source.lower())),
        salutations=sorted(planner.salutations.values(), key=lambda s: s.source),
        questions=merged.questions,
        dropped=[(row.source, reason) for row, reason in merged.dropped],
        notices=[
            _(
                "Es sind zu viele Namen, um alle auf ähnliche Schreibweisen zu vergleichen. "
                "Achte auf doppelte Personen oder importiere weniger Listen auf einmal."
            )
        ]
        if merged.incomplete
        else [],
    )


def _create_values(db: Session, ctx: GroupContext, report: Report, outcome: Outcome) -> None:
    """Creates the values the user wants and notes the names of the association.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param report: The report; its choices get the ids of the new values.
    :param outcome: Gets the number of new values and what was refused.
    """
    account_id = account_scope(ctx)
    for choice in report.values:
        try:
            if choice.target == NEW:
                kind = ValueKind(choice.kind)
                value = create_value(
                    db,
                    account_id,
                    kind,
                    choice.source,
                    association_name=choice.association_name,
                    meaning=choice.meaning,
                    ctx=ctx,
                )
                choice.target = str(value.id)
                outcome.values += 1
            elif choice.association_name and choice.target not in (SKIP, OPEN):
                value = db.get(RegisterValue, uuid.UUID(choice.target))
                if value is not None and not value.association_name:
                    update_value(db, value, {"association_name": choice.association_name}, ctx)
        except RegisterValueError as error:
            if error.status == 409:
                raise ImportConflictError from error
            outcome.problems.append((choice.source, str(error)))
            choice.target = OPEN


def _write_entry(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    entry: Entry,
    target: str,
    held: set[uuid.UUID],
) -> None:
    """Writes one entry of a person.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param person: The person.
    :param entry: The entry.
    :param target: Id of the value or instrument.
    :param held: The groups locked for the whole import.
    :raises RegisterPersonError: When a rule of the periods refuses it.
    :raises RegisterQualificationError: When a rule of the qualifications refuses it.
    """
    if entry.kind == "qualification":
        value = db.get(RegisterValue, uuid.UUID(target))
        if value is None:
            raise ImportConflictError
        add_entry(db, ctx, person, value, obtained_on=entry.since)
        return
    kind = PERIOD_KINDS[entry.kind]
    if entry.period_id is not None:
        row = find_period(db, person, kind, entry.period_id)
        update_period(db, ctx, person, kind, row, {"valid_from": entry.since}, held=held)
        return
    add_period(db, ctx, person, kind, ref_id=uuid.UUID(target), valid_from=entry.since, held=held)


def _write_person(
    db: Session,
    ctx: GroupContext,
    plan: PersonPlan,
    contacts: Sequence[RegisterContact],
    number: str,
) -> RegisterPerson:
    """Creates or changes the record of a person.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param plan: The plan.
    :param contacts: Contacts the person has already.
    :param number: Member number of a new person.
    :return: The person.
    :raises RegisterPersonError: When a rule of the records refuses it.
    """
    if plan.person is None:
        return create_person(
            db,
            ctx,
            plan.values,
            member_number=number,
            contacts=plan.contacts,
            # The user has seen the hits as questions
            confirm_duplicate=True,
        )
    changes = dict(plan.values)
    if plan.contacts:
        kept = [
            {
                "kind": contact.kind,
                "scope": contact.scope,
                "value": contact.value,
                "remark": contact.remark,
                "sharing": contact.sharing,
            }
            for contact in contacts
        ]
        changes["contacts"] = [*kept, *plan.contacts]
    return update_person(db, ctx, plan.person, changes) if changes else plan.person


def _choices(report: Report, people: Mapping[str, RegisterPerson]) -> dict:
    """Collects what the next import should know.

    What the import found out by itself is not stored, it would find it again. So a column nobody
    knew stays open the next time, and one the user left out stays out.

    :param report: The report; new values have their ids.
    :param people: The people by their key in the report.
    :return: Target by kind and source.
    """
    found: dict[tuple[str, str], Target] = {}
    for sheet, roles, before in zip(report.sheets, report.roles, report.guessed, strict=True):
        for header, role, guess in zip(sheet.table.headers, roles, before, strict=True):
            if role != guess and (key := normalize_header(header)[:300]):
                found[matches.COLUMN, key] = Target(role)
    for choice in report.values:
        if choice.source == NOBODY_SAID or choice.target in (OPEN, choice.suggestion):
            continue
        found[choice.kind, choice.source.lower()] = (
            Target(SKIP) if choice.target in (SKIP, NEW) else Target("", uuid.UUID(choice.target))
        )
    for salutation in report.salutations:
        if salutation.target == salutation.before:
            continue
        found[matches.SALUTATION, salutation.source] = Target(salutation.target)
    for question in report.questions:
        key = f"r:{question.row.key}" if question.decision == NEW else question.decision
        person = people.get(key)
        if person is not None:
            found[matches.PERSON, person_source(question.row)] = Target("", person.id)
    return found


def lock_import(db: Session, account_id: uuid.UUID) -> None:
    """Waits for every other change of the card index and keeps new ones out until the commit.

    An import writes one person after the other and holds the change number of the account in
    between. Whoever changes another person meanwhile, or adds one with the number the import is
    about to give, holds that row and waits for the account, so each would wait for the other. No
    order of the rows helps there. Therefore the import has the lock alone that everybody else
    who changes the card index shares, step 0 in ``change_seq.py``, and holds nothing else while
    it waits. Take it before ``analyze``; what came in during the wait is read like the rest.

    :param db: Database session.
    :param account_id: The club.
    """
    lock_for_move(db, account_id)


def _lock_groups(db: Session, ctx: GroupContext, report: Report) -> set[uuid.UUID]:
    """Locks the groups whose memberships the entries of a report decide on, all in one go.

    People who are new or have no login belong to no group yet, neither do new values.

    :param db: Database session; nothing is written yet.
    :param ctx: Group context of the request.
    :param report: The report.
    :return: The groups, for the changes of the histories.
    """
    chosen = {(choice.kind, choice.source.lower()): choice.target for choice in report.values}
    people: set[uuid.UUID] = set()
    areas: set[uuid.UUID] = set()
    for plan in report.people:
        if plan.person is None or plan.action in ("skip", "unchanged"):
            continue
        for entry in plan.entries:
            if entry.kind not in ("status", "area", "function"):
                continue
            people.add(plan.person.id)
            target = chosen.get((entry.kind, entry.source.lower()), entry.target)
            if entry.kind == "area" and target not in (SKIP, NEW, OPEN):
                areas.add(uuid.UUID(target))
    return lock_groups_of_people(db, account_scope(ctx), people, value_ids=areas)


def apply_import(db: Session, ctx: GroupContext, report: Report) -> Outcome:
    """Writes a report.

    Call ``lock_import`` before ``analyze``, so nothing changes in between. The groups are locked
    here, once and before anything is written. What a rule refuses for one entry (a function whose
    role the user may not give, two periods that overlap) is reported and the rest is written. A
    refused record or value means that the report is out of date.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param report: The report of ``analyze``.
    :return: What was written.
    :raises ImportConflictError: When somebody else changed the card index meanwhile; the caller
        rolls back.
    """
    outcome = Outcome()
    held = _lock_groups(db, ctx, report)
    _create_values(db, ctx, report, outcome)
    targets = {(choice.kind, choice.source.lower()): choice.target for choice in report.values}
    contacts = _load(db, account_scope(ctx)).contacts
    people: dict[str, RegisterPerson] = {
        plan.key: plan.person for plan in report.people if plan.person is not None
    }
    # Those with a number first, so nobody else gets it as the next free one
    free = 0
    for plan in sorted(report.people, key=lambda p: not p.number):
        if plan.action in ("skip", "unchanged"):
            continue
        created = plan.person is None
        if created and not plan.number:
            # Asked once, all numbers of the files are in the card index by now
            free = free + 1 if free else int(next_member_number(db, account_scope(ctx)))
        there = contacts.get(plan.person.id, []) if plan.person else []
        try:
            person = _write_person(db, ctx, plan, there, plan.number or str(free))
        except RegisterPersonError as error:
            if error.status == 409:
                raise ImportConflictError from error
            outcome.problems.append((plan.label, str(error)))
            continue
        people[plan.key] = person
        for entry in plan.entries:
            target = targets.get((entry.kind, entry.source.lower()), entry.target)
            if target in (SKIP, NEW, OPEN):
                continue
            try:
                _write_entry(db, ctx, person, entry, target, held)
            except (RegisterPersonError, RegisterQualificationError) as error:
                outcome.problems.append((plan.label, f"{entry.name}: {error}"))
            except HTTPException as error:
                outcome.problems.append((plan.label, f"{entry.name}: {error.detail}"))
        record_event(
            db,
            group_id=ctx.group.id,
            kind=PERSON_KIND,
            object_id=person.id,
            event="imported",
            note=_("Aus Import vom {day}").format(day=format_day(today())),
        )
        if created:
            outcome.created += 1
        else:
            outcome.updated += 1
    db.flush()
    matches.remember(db, account_scope(ctx), _choices(report, people))
    return outcome


def outcome_counts(outcome: Outcome) -> str:
    """Counts what an import wrote.

    :param outcome: What was written.
    :return: E.g. ``5 neu, 2 geändert``.
    """
    parts = [
        _("{count} neu").format(count=outcome.created),
        _("{count} geändert").format(count=outcome.updated),
    ]
    if outcome.values:
        parts.append(
            ngettext("%(num)s Wert angelegt", "%(num)s Werte angelegt", outcome.values)
            % {"num": outcome.values}
        )
    return ", ".join(parts)


def outcome_text(outcome: Outcome) -> str:
    """Sums an import up in one sentence.

    :param outcome: What was written.
    :return: The sentence for the message after the import.
    """
    return _("Import abgeschlossen: {parts}.").format(parts=outcome_counts(outcome))
