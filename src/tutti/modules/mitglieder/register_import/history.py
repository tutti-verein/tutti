# SPDX-License-Identifier: AGPL-3.0-or-later
"""Brings the history of members from another program into the card index (#1376).

The lists of ``service`` tell who is a member today. This step adds what was before and what
belongs to it: periods with their end, honours, qualifications, relations, fees and bank data, all
from the workbook of ``history_reading``. The people have to be in the card index already, they are
found by their member number.

Like the other import it first only reports (``analyze``) and then writes exactly that report
(``apply_history``) in one transaction. It adds what is missing and fills what is empty. What Tutti
says otherwise stays, and the report says so; the same workbook a second time changes nothing.
"""

import uuid
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti import data_crypto
from tutti.access import GroupContext
from tutti.clock import today
from tutti.config import Settings
from tutti.fingerprint import fingerprint
from tutti.history.service import record_event
from tutti.i18n import N_, _, format_day, ngettext
from tutti.iban import iban_hint
from tutti.models import (
    GroupRole,
    HonourIssuer,
    HonourState,
    MandateFields,
    RegisterBankAccount,
    RegisterFeeKind,
    RegisterHonour,
    RegisterMandate,
    RegisterPerson,
    RegisterPersonFee,
    RegisterPersonHonour,
    RegisterRelation,
    RegisterValue,
    ValueKind,
)
from tutti.modules.importer.assignment import load_candidates, normalize
from tutti.modules.mitglieder import (
    fee_entities,
    fees,
    honours,
    periods,
    qualifications,
    relations,
)
from tutti.modules.mitglieder.access import FEES, account_scope, can_link_role
from tutti.modules.mitglieder.fee_entities import Entity
from tutti.modules.mitglieder.history import PERSON_FIELDS, PERSON_KIND
from tutti.modules.mitglieder.membership_sync import lock_groups_of_people
from tutti.modules.mitglieder.people import RegisterPersonError, update_person
from tutti.modules.mitglieder.register import LEFT, default_meaning
from tutti.modules.mitglieder.register_import import matches
from tutti.modules.mitglieder.register_import.history_reading import (
    FEE_KINDS,
    Fact,
    Reading,
    read_facts,
    sheet_kind,
)
from tutti.modules.mitglieder.register_import.matches import Remembered, Target
from tutti.modules.mitglieder.register_import.merging import NEW, SKIP
from tutti.modules.mitglieder.register_import.service import (
    OPEN,
    PERIOD_KINDS,
    ImportConflictError,
    load_entries,
    value_of,
)
from tutti.modules.mitglieder.values import RegisterValueError, create_value
from tutti.table_import import Sheet, normalize_header

# Kinds of the names the user can assign, in the order of the page
KIND_LABELS = {
    "status": N_("Status"),
    "area": N_("Bereiche"),
    "function": N_("Funktionen"),
    "instrument": N_("Instrumente"),
    "honour": N_("Ehrungen"),
    "qualification": N_("Qualifikationen"),
    "relation": N_("Beziehungen"),
    "fee": N_("Beitragsarten"),
}
# What an entry of the report is about, also the ones without a name to assign
ENTRY_LABELS = {
    "details": N_("Angaben"),
    "status": N_("Status"),
    "area": N_("Bereich"),
    "function": N_("Funktion"),
    "instrument": N_("Instrument"),
    "honour": N_("Ehrung"),
    "qualification": N_("Qualifikation"),
    "relation": N_("Beziehung"),
    "fee": N_("Beitrag"),
    "bank": N_("Bankdaten"),
}
# What a report calls the fields in which a row and the card index differ
FIELD_LABELS = {
    "valid_from": N_("Von"),
    "valid_to": N_("Bis"),
    "obtained_on": N_("Erworben am"),
    "counts_for_honours": N_("Zählt für Ehrungen"),
    "occasion": N_("Anlass"),
    "amount": N_("Betrag"),
    "exempt": N_("Befreit"),
    "payment_method": N_("Zahlungsart"),
    "bic": N_("BIC"),
    "holder_name": N_("Kontoinhaber"),
    "mandate_reference": N_("Mandatsreferenz"),
    "mandate_date": N_("Mandat vom"),
    "mandate_last_used": N_("Mandat zuletzt genutzt"),
    "remark": N_("Bemerkung"),
}
# A new instrument belongs to the whole installation, a new relation needs both of its names
_NOT_CREATED = frozenset({"instrument", "relation"})
# These are remembered as text, the table has no reference for them
_BY_TEXT = frozenset({"honour", "relation", "fee"})
_MAX_NAMES = {"honour": honours.MAX_NAME, "fee": fees.MAX_NAME}
_MAX_VALUE_NAME = 120
# Bank data that are about the mandate, not about the account
_MANDATE = ("mandate_reference", "mandate_date", "mandate_last_used")
_REFUSALS = (
    RegisterPersonError,
    honours.RegisterHonourError,
    qualifications.RegisterQualificationError,
    relations.RelationError,
    fees.RegisterFeeError,
)


@dataclass(frozen=True)
class HistoryOptions:
    """The choices of the user.

    :ivar names: ``new``, ``skip`` or an id by kind and name in lower case.
    :ivar fees_from: First day of the fees whose row has none.
    """

    names: Mapping[tuple[str, str], str] = field(default_factory=dict)
    fees_from: date | None = None


@dataclass
class NameChoice:
    """A name of the workbook and what it stands for in the club.

    :ivar kind: Key of ``KIND_LABELS``.
    :ivar target: ``new``, ``skip``, ``OPEN`` or an id; for a relation ``<id>:<side>``.
    :ivar suggestion: The target without a choice of this import.
    :ivar options: Id and name of what can be chosen.
    """

    kind: str
    source: str
    target: str
    suggestion: str
    options: list[tuple[str, str]]
    count: int = 0
    note: str = ""

    @property
    def creatable(self) -> bool:
        """Tells whether the name can become a new entry of its list.

        :return: ``False`` for instruments and relations.
        """
        return self.kind not in _NOT_CREATED

    @property
    def shown(self) -> str:
        """Names what the choice leads to.

        :return: The name in the club, for a new one that of the workbook.
        """
        return next((name for key, name in self.options if key == self.target), self.source)


@dataclass
class HistoryEntry:
    """What becomes of one row.

    :ivar action: ``add``, ``change`` (fills something that is empty), ``same`` or ``skip``.
    :ivar reason: Why it is left out.
    :ivar choice: The name it uses.
    :ivar row_id: The entry of the card index that is changed.
    :ivar data: What is written.
    """

    kind: str
    source: str
    text: str
    action: str = "add"
    reason: str = ""
    choice: NameChoice | None = None
    row_id: uuid.UUID | None = None
    data: dict[str, Any] = field(default_factory=dict)

    @property
    def writes(self) -> bool:
        """Tells whether the entry changes something.

        :return: ``True`` for an entry that is added or filled in.
        """
        return self.action in ("add", "change")


@dataclass
class HistoryPlan:
    """All entries of one person."""

    person: RegisterPerson
    label: str
    entries: list[HistoryEntry] = field(default_factory=list)

    @property
    def written(self) -> list[HistoryEntry]:
        """Lists what is written.

        :return: The entries.
        """
        return [entry for entry in self.entries if entry.writes]

    @property
    def skipped(self) -> list[HistoryEntry]:
        """Lists what is left out.

        :return: The entries.
        """
        return [entry for entry in self.entries if entry.action == "skip"]


@dataclass
class HistoryReport:
    """What the import would do, and the choices it is based on.

    :ivar kinds: What each sheet is about, empty for an unknown one.
    :ivar dropped: Row and reason of what belongs to nobody or cannot be read.
    :ivar asks_day: Whether there are fees without a first day.
    """

    sheets: tuple[Sheet, ...]
    kinds: list[str]
    options: HistoryOptions
    names: list[NameChoice]
    people: list[HistoryPlan]
    dropped: list[tuple[str, str]]
    notices: list[str]
    asks_day: bool = False

    def count(self, action: str) -> int:
        """Counts the entries something happens to.

        :param action: See ``HistoryEntry.action``.
        :return: Their number.
        """
        return sum(entry.action == action for plan in self.people for entry in plan.entries)

    @property
    def importable(self) -> int:
        """Counts what would be written.

        :return: Number of entries.
        """
        return self.count("add") + self.count("change")

    @property
    def open_names(self) -> int:
        """Counts the names nobody has assigned yet.

        :return: Their number.
        """
        return sum(choice.target == OPEN for choice in self.names)

    @property
    def digest(self) -> str:
        """Identifies what the user has seen, so confirming writes that and nothing else.

        :return: Digest over the choices and everything that would be written.
        """
        return fingerprint(
            {
                "names": [[c.kind, c.source, c.target] for c in self.names],
                "fees_from": self.options.fees_from,
                "people": [
                    [
                        plan.person.id,
                        [
                            [e.kind, e.source, e.action, e.text, e.row_id, e.data]
                            for e in plan.entries
                        ],
                    ]
                    for plan in self.people
                ],
            }
        )


@dataclass
class HistoryOutcome:
    """What an import wrote.

    :ivar created: New values, honours and fee kinds.
    :ivar problems: Person and message of what a rule refused.
    """

    people: int = 0
    entries: int = 0
    created: int = 0
    problems: list[tuple[str, str]] = field(default_factory=list)


class _Names:
    """Finds out what the names of the workbook stand for."""

    def __init__(
        self,
        db: Session,
        ctx: GroupContext,
        remembered: Remembered,
        options: HistoryOptions,
    ) -> None:
        """Reads the lists of the club.

        :param db: Database session.
        :param ctx: Group context of the request.
        :param remembered: Choices of earlier imports.
        :param options: Choices of the user.
        """
        self.db, self.ctx = db, ctx
        self.remembered, self.options = remembered, options
        account_id = account_scope(ctx)
        self.offered: dict[str, list[tuple[str, str]]] = {kind: [] for kind in KIND_LABELS}
        self.archived: set[tuple[str, str]] = set()
        self.values: dict[str, RegisterValue] = {}
        self.official: dict[str, str] = {}
        self.amounts: dict[str, Decimal] = {}
        for value in db.scalars(
            select(RegisterValue)
            .where(RegisterValue.account_id == account_id)
            .order_by(RegisterValue.position, RegisterValue.name)
        ):
            self.values[str(value.id)] = value
            if value.kind != ValueKind.RELATION:
                self._offer(value.kind.value, value)
                if value.association_name and not value.archived:
                    self.official[normalize_header(value.association_name)] = str(value.id)
        for option in relations.relation_options(db, account_id):
            self.offered["relation"].append((option.key, option.label))
        for kind, model in (("honour", RegisterHonour), ("fee", RegisterFeeKind)):
            for row in db.scalars(
                select(model).where(model.account_id == account_id).order_by(model.position)
            ):
                self._offer(kind, row)
                if isinstance(row, RegisterFeeKind):
                    self.amounts[str(row.id)] = row.amount
        self.spellings: dict[str, str] = {}
        for candidate in load_candidates(db, account_id):
            if not candidate.is_score:
                self.offered["instrument"].append((str(candidate.instrument_id), candidate.name))
                for alias in candidate.aliases:
                    self.spellings.setdefault(alias, str(candidate.instrument_id))
        self.choices: dict[tuple[str, str], NameChoice] = {}

    def _offer(self, kind: str, row: Any) -> None:
        """Adds an entry of a list to what can be chosen, an archived one only as a hint.

        :param kind: Key of ``KIND_LABELS``.
        :param row: Value, honour or fee kind.
        """
        if row.archived:
            self.archived.add((kind, normalize_header(row.name)))
        else:
            self.offered[kind].append((str(row.id), row.name))

    def _suggest(self, kind: str, source: str) -> str:
        """Finds what a name stands for: an earlier choice, the same name, else a new entry.

        :param kind: Key of ``KIND_LABELS``.
        :param source: The name.
        :return: A target.
        """
        ids = {key for key, _name in self.offered[kind]}
        before = self.remembered.targets.get((kind, source.lower()[: matches.MAX_SOURCE]))
        if before is not None:
            target = str(before.row_id) if before.row_id else before.text
            if target == SKIP or target in ids:
                return target
        if kind == "instrument":
            return self.spellings.get(normalize(source), OPEN)
        wanted = normalize_header(source)
        same = [key for key, name in self.offered[kind] if normalize_header(name) == wanted]
        if not same and kind == "function" and wanted in self.official:
            same = [self.official[wanted]]
        if len(same) == 1:
            return same[0]
        blocked = same or kind in _NOT_CREATED or (kind, wanted) in self.archived
        return OPEN if blocked or len(source) > _MAX_NAMES.get(kind, _MAX_VALUE_NAME) else NEW

    def resolve(self, kind: str, source: str) -> NameChoice:
        """Finds the choice for a name, the same one for every row that has it.

        :param kind: Key of ``KIND_LABELS``.
        :param source: The name.
        :return: The choice.
        """
        key = (kind, source.lower())
        choice = self.choices.get(key)
        if choice is None:
            suggestion = self._suggest(kind, source)
            chosen = self.options.names.get(key, "")
            possible = chosen == SKIP or any(chosen == option for option, _n in self.offered[kind])
            # A name the list has already cannot be created a second time
            if chosen == NEW and suggestion in (NEW, SKIP, OPEN):
                possible = kind not in _NOT_CREATED and self._free(kind, source)
            choice = NameChoice(
                kind, source, chosen if possible else suggestion, suggestion, self.offered[kind]
            )
            if choice.target == OPEN:
                choice.note = (
                    _("Dieser Name ist archiviert.")
                    if (kind, normalize_header(source)) in self.archived
                    else _("Nicht gefunden. Ordne den Namen zu, sonst bleibt er weg.")
                )
            self.choices[key] = choice
        choice.count += 1
        return choice

    def _free(self, kind: str, source: str) -> bool:
        """Tells whether a list has no entry with a name yet, not even an archived one.

        :param kind: Key of ``KIND_LABELS``.
        :param source: The name.
        :return: ``True`` when it can be created.
        """
        wanted = normalize_header(source)
        return (kind, wanted) not in self.archived and all(
            normalize_header(name) != wanted for _key, name in self.offered[kind]
        )

    def leaves(self, choice: NameChoice) -> bool:
        """Tells whether a status means that somebody left or died.

        :param choice: Choice of a status.
        :return: ``True`` for such a status.
        """
        value = self.values.get(choice.target)
        meaning = value.meaning if value else default_meaning(ValueKind.STATUS, choice.source)
        return meaning in LEFT

    def refused_role(self, choice: NameChoice) -> str:
        """Names the role of a function the user may not give.

        :param choice: Choice of a function.
        :return: Name of the role, empty when there is none in the way.
        """
        value = self.values.get(choice.target)
        role = self.db.get(GroupRole, value.role_id) if value and value.role_id else None
        return role.name if role and not can_link_role(self.db, self.ctx, role) else ""


@dataclass
class _Span:
    """A period of a person, in the card index or about to be written.

    :ivar row: The period of the card index, ``None`` for one of the workbook.
    :ivar entry: The entry that writes it, ``None`` for one of the card index.
    """

    kind: str
    target: str
    name: str
    since: date | None
    until: date | None
    leaves: bool
    row: Any = None
    entry: HistoryEntry | None = None

    def meets(self, since: date | None, until: date | None) -> bool:
        """Tells whether the period shares a day with others.

        :param since: First day, ``None`` from the beginning.
        :param until: Last day, ``None`` without an end.
        :return: ``True`` for an overlap.
        """
        return (self.since or date.min) <= (until or date.max) and (since or date.min) <= (
            self.until or date.max
        )


@dataclass
class _Course:
    """A qualification of a person, in the card index or about to be written.

    :ivar row: The entry of the card index, ``None`` for one of the workbook.
    :ivar entry: The entry that writes it, ``None`` for one of the card index.
    """

    key: str
    day: date | None
    until: date | None
    row: Any = None
    entry: HistoryEntry | None = None

    def fits(self, fact: Fact) -> bool:
        """Tells whether a row may be about the same one: nothing ends before it was obtained.

        :param fact: The row.
        :return: ``True`` when the days of both go together.
        """
        day, until = self.day or fact.since, self.until or fact.until
        return day is None or all(
            end is None or day <= end for end in (until, self.until, fact.until)
        )


def _days(since: date | None, until: date | None) -> str:
    """Writes the days of an entry.

    :param since: First day.
    :param until: Last day.
    :return: E.g. ``01.09.1998 bis 31.12.2010``, empty without days.
    """
    if since and until:
        return _("{since} bis {until}").format(since=format_day(since), until=format_day(until))
    if since:
        return _("seit {day}").format(day=format_day(since))
    return _("bis {day}").format(day=format_day(until)) if until else ""


def _with(name: str, *details: str) -> str:
    """Adds details in brackets to a name.

    :param name: The name.
    :param details: Texts, empty ones are left out.
    :return: E.g. ``Aktiv (seit 01.09.1998)``.
    """
    found = ", ".join(detail for detail in details if detail)
    return f"{name} ({found})" if found else name


def _money(amount: Decimal) -> str:
    """Writes an amount the German way.

    :param amount: The amount.
    :return: E.g. ``25,00 €``.
    """
    return f"{amount:.2f} €".replace(".", ",")


class _Planner:
    """Compares the facts of the people with the card index."""

    def __init__(
        self,
        db: Session,
        settings: Settings,
        ctx: GroupContext,
        names: _Names,
        options: HistoryOptions,
        people: Mapping[str, RegisterPerson],
    ) -> None:
        """Reads what the card index says about the people.

        :param db: Database session.
        :param settings: Settings of the app (the key of the bank data).
        :param ctx: Group context of the request.
        :param names: The names of the workbook.
        :param options: Choices of the user.
        :param people: People of the club by member number.
        """
        self.db, self.settings, self.names, self.options = db, settings, names, options
        self.people = people
        # Names of the fees with an amount in any row that can be written
        self.priced: set[str] = set()
        # What earlier rows of the workbook fill in, by entry of the card index
        self.filled: dict[uuid.UUID, dict[str, Any]] = defaultdict(dict)
        account_id = account_scope(ctx)
        self.known = load_entries(db, account_id)
        self.honours = _by_person(db, RegisterPersonHonour, account_id)
        self.fees = _by_person(db, RegisterPersonFee, account_id)
        self.bank = {
            row.person_id: row
            for row in db.scalars(
                select(RegisterBankAccount).where(RegisterBankAccount.account_id == account_id)
            )
        }
        # Books of the legal entities by name (#1391); the club itself is called like the account
        self.entities: dict[str, Entity] = {}
        # Renaming the account may give two of them one name, which then says nothing
        self.ambiguous: set[str] = set()
        for entity in fee_entities.entities(db, account_id):
            if self.entities.setdefault(entity.name.casefold(), entity) is not entity:
                self.ambiguous.add(entity.name.casefold())
        self.mandates = {
            (row.person_id, row.books_id): row
            for row in db.scalars(
                select(RegisterMandate).where(RegisterMandate.account_id == account_id)
            )
        }
        # Who has a reference, by the books of the legal entity it was given to
        self.references = {
            (row.account_id, row.mandate_reference): row.person_id for row in self.bank.values()
        } | {(row.books_id, row.mandate_reference): row.person_id for row in self.mandates.values()}
        # IBAN the workbook brings, by person
        self.accounts: dict[uuid.UUID, str] = {}
        self.relations = {
            (row.kind_value_id, row.person_a_id, row.person_b_id)
            for row in db.scalars(
                select(RegisterRelation).where(RegisterRelation.account_id == account_id)
            )
        }

    def plan(self, person: RegisterPerson, facts: Sequence[Fact]) -> HistoryPlan:
        """Plans the entries of one person.

        :param person: The person.
        :param facts: The rows about them.
        :return: The plan, in the order in which it is written.
        """
        plan = HistoryPlan(person, f"{person.last_name}, {person.first_name}".strip(", "))
        by_kind: dict[str, list[Fact]] = defaultdict(list)
        for fact in facts:
            by_kind["period" if fact.kind in PERIOD_KINDS else fact.kind].append(fact)
        plan.entries += self._details(person, by_kind["details"])
        plan.entries += self._periods(person, by_kind["period"])
        plan.entries += self._honours(person, by_kind["honour"])
        plan.entries += self._qualifications(person, by_kind["qualification"])
        plan.entries += self._bank(person, by_kind["bank"])
        plan.entries += self._relations(person, by_kind["relation"])
        plan.entries += self._fees(person, by_kind["fee"])
        return plan

    def _start(self, fact: Fact, *details: str) -> HistoryEntry:
        """Begins an entry with its name.

        :param fact: The row.
        :param details: What stands in brackets behind the name.
        :return: The entry, already left out when the name leads nowhere.
        """
        choice = self.names.resolve(fact.kind, fact.name)
        entry = HistoryEntry(fact.kind, fact.source, _with(choice.shown, *details), choice=choice)
        if choice.target in (SKIP, OPEN):
            entry.action = "skip"
            entry.reason = _("„{name}“ ist nicht zugeordnet.").format(name=fact.name)
        return entry

    def _match(self, entry: HistoryEntry, row: Any, given: Mapping[str, Any]) -> None:
        """Compares a row with the entry of the card index it is about.

        What is empty there is filled in, what differs stays and is named.

        :param entry: Entry of the report, gets the decision.
        :param row: The period or qualification of the card index.
        :param given: What the workbook says, empty for what it leaves out.
        """
        filled = self.filled[row.id]
        there = {name: filled.get(name, getattr(row, name)) for name in given}
        entry.row_id = row.id
        entry.data = {
            name: value
            for name, value in given.items()
            if value not in (None, "") and there[name] in (None, "")
        }
        filled.update(entry.data)
        entry.action = "change" if entry.data else "same"
        _name_differences(
            entry, given, {name: there[name] for name in given if name not in entry.data}
        )

    def _details(self, person: RegisterPerson, facts: Sequence[Fact]) -> list[HistoryEntry]:
        """Plans the further master data; several notes of a person become one.

        :param person: The person.
        :param facts: The rows.
        :return: The entries, one per field.
        """
        found: dict[str, tuple[Any, str]] = {}
        for fact in facts:
            for name, value in fact.data.items():
                if name == "memo" and name in found:
                    value = f"{found[name][0]}\n{value}"
                found[name] = (value, fact.source)
        entries = []
        for name, (value, source) in found.items():
            there = getattr(person, name)
            label = str(PERSON_FIELDS[name])
            shown = format_day(value) if isinstance(value, date) else value
            # The note may hold anything, the report only says that there is one
            text = label if name == "memo" else f"{label}: {shown}"
            entry = HistoryEntry("details", source, text, "change", data={name: value})
            if there:
                entry.action = "same" if there == value else "skip"
                entry.reason = "" if there == value else _("In Tutti steht etwas anderes.")
            entries.append(entry)
        return entries

    def _spans(self, person: RegisterPerson) -> list[_Span]:
        """Reads the periods of a person.

        :param person: The person.
        :return: The periods and instruments of the card index.
        """
        found = []
        for kind in PERIOD_KINDS:
            for row in self.known.get((kind, person.id), []):
                target = str(value_of(row))
                value = self.names.values.get(target)
                name = value.name if value else dict(self.names.offered[kind]).get(target, "")
                leaves = kind == "status" and value is not None and value.meaning in LEFT
                found.append(_Span(kind, target, name, row.valid_from, row.valid_to, leaves, row))
        return found

    def _periods(self, person: RegisterPerson, facts: Sequence[Fact]) -> list[HistoryEntry]:
        """Plans the periods, the leavings last: they end what still runs.

        :param person: The person.
        :param facts: The rows.
        :return: The entries.
        """
        spans = self._spans(person)
        planned = [(fact, self._start(fact, _days(fact.since, fact.until))) for fact in facts]
        planned.sort(
            key=lambda pair: (
                pair[0].kind == "status" and self.names.leaves(pair[1].choice),
                # A row without a start joins one that has it, so it comes later
                pair[0].since or date.max,
            )
        )
        open_ones = [pair for pair in planned if pair[1].action != "skip"]
        # First what is there already, then the empty starts, then what is new: in the other order a
        # start filled in late would let the next import add what this one left out
        for step in (self._same_period, self._fill_period, self._add_period):
            open_ones = [
                (fact, entry) for fact, entry in open_ones if not step(person, fact, entry, spans)
            ]
        return [entry for _fact, entry in planned]

    def _same_period(
        self,
        person: RegisterPerson,
        fact: Fact,
        entry: HistoryEntry,
        spans: list[_Span],
        new: bool = False,
    ) -> bool:
        """Finds the period a row repeats.

        :param person: The person.
        :param fact: The row.
        :param entry: Its entry, gets the decision.
        :param spans: Periods of the person.
        :param new: Whether the starts that were empty are filled already: only then a row without
            a start also means a period that has one.
        :return: ``True`` when there is one.
        """
        found = [
            span
            for span in _spans_of(fact, entry, spans)
            if span.until == fact.until
            and (span.since == fact.since or (new and fact.since is None))
        ]
        if not found:
            return False
        # The earliest one, so the next import finds the same period again
        span = min(found, key=lambda span: (span.since != fact.since, span.since or date.min))
        if span.entry is not None:
            _merge(entry, span.entry, _period_extras(fact))
        else:
            self._match(entry, span.row, _period_extras(fact))
            if entry.writes and (refused := self._refused(fact, entry)):
                entry.action, entry.reason = "skip", refused
        return True

    def _fill_period(
        self, person: RegisterPerson, fact: Fact, entry: HistoryEntry, spans: list[_Span]
    ) -> bool:
        """Fills the start of a period of the card index that has none.

        :param person: The person.
        :param fact: The row.
        :param entry: Its entry, gets the decision.
        :param spans: Periods of the person; the filled one gets its start.
        :return: ``True`` when there is such a period.
        """
        for span in _spans_of(fact, entry, spans):
            if span.row is None or span.since is not None or span.until != fact.until:
                continue
            former = fees.Leaving(None, span.until)
            if blocked := self._blocked(person, fact, entry, spans, former):
                entry.action, entry.reason = "skip", blocked
            else:
                self._match(entry, span.row, {"valid_from": fact.since, **_period_extras(fact)})
                span.since = fact.since
            return True
        return False

    def _add_period(
        self, person: RegisterPerson, fact: Fact, entry: HistoryEntry, spans: list[_Span]
    ) -> bool:
        """Plans a new period, unless it overlaps the same one or contradicts another.

        :param person: The person.
        :param fact: The row.
        :param entry: Its entry, gets the decision.
        :param spans: Periods of the person, gets the new one.
        :return: ``True``, nothing is left to decide.
        """
        assert entry.choice is not None
        # Another row of the workbook may just have said the same
        if self._same_period(person, fact, entry, spans, new=True):
            return True
        entry.data = {"valid_from": fact.since, "valid_to": fact.until}
        entry.data |= {
            name: value for name, value in _period_extras(fact).items() if value is not None
        }
        there = next((s for s in _spans_of(fact, entry, spans) if s.row is not None), None)
        if there is not None:
            entry.action = "skip"
            entry.reason = _("In Tutti steht dafür schon: {span}.").format(
                span=_with(there.name, _days(there.since, there.until))
            )
        elif blocked := self._blocked(person, fact, entry, spans):
            entry.action, entry.reason = "skip", blocked
        else:
            leaves = fact.kind == "status" and self.names.leaves(entry.choice)
            target, shown = _target(fact, entry), entry.choice.shown
            spans.append(
                _Span(fact.kind, target, shown, fact.since, fact.until, leaves, entry=entry)
            )
        return True

    def _refused(self, fact: Fact, entry: HistoryEntry) -> str:
        """Tells whether a function comes with a role the user may not give.

        :param fact: The row.
        :param entry: Its entry.
        :return: The reason, empty when nothing is in the way.
        """
        assert entry.choice is not None
        runs = fact.until is None or fact.until >= today()
        if (
            fact.kind != "function"
            or not runs
            or not (role := self.names.refused_role(entry.choice))
        ):
            return ""
        return _(
            "Mit dieser Funktion ist die Rolle „{role}“ verbunden, die du nicht vergeben darfst."
        ).format(role=role)

    def _blocked(
        self,
        person: RegisterPerson,
        fact: Fact,
        entry: HistoryEntry,
        spans: Sequence[_Span],
        former: fees.Leaving | None = None,
    ) -> str:
        """Tells what speaks against a period.

        Somebody who has left has no other status, area or function at the same time, and pays no
        fee. The rules of the card index would end those without a word, so the import rather
        leaves the leaving out.

        :param person: The person.
        :param fact: The row.
        :param entry: Its entry.
        :param spans: Periods of the person.
        :param former: The days of a leaving that is there and gets its start.
        :return: The reason, empty when it can be written.
        """
        assert entry.choice is not None
        if fact.kind == "instrument":
            return ""
        if refused := self._refused(fact, entry):
            return refused
        leaves = fact.kind == "status" and self.names.leaves(entry.choice)
        for span in spans:
            if span.kind == "instrument" or span.leaves == leaves:
                continue
            mine = (fact.since, fact.until)
            leaving, other = (
                (mine, (span.since, span.until)) if leaves else ((span.since, span.until), mine)
            )
            if leaving[0] is None:
                # On which day it began nobody knows, so only what is over or what begins after its
                # end is certainly outside
                again = other[0] and leaving[1] and other[0] > leaving[1]
                clash = not again and (other[1] is None or other[1] >= today())
            else:
                clash = span.meets(fact.since, fact.until)
            if clash:
                return _("Passt nicht zu: {span}.").format(
                    span=_with(span.name, _days(span.since, span.until))
                )
        if leaves:
            leaving_days = fees.Leaving(fact.since, fact.until)
            count = len(fees.fees_ended_by(self.db, person, leaving_days, former))
            if count:
                return ngettext(
                    "Damit würde %(num)s Beitrag enden. Beende ihn zuerst in Tutti.",
                    "Damit würden %(num)s Beiträge enden. Beende sie zuerst in Tutti.",
                    count,
                ) % {"num": count}
        return ""

    def _honours(self, person: RegisterPerson, facts: Sequence[Fact]) -> list[HistoryEntry]:
        """Plans the honours; a person holds each one once.

        :param person: The person.
        :param facts: The rows.
        :return: The entries.
        """
        held = {
            str(row.honour_id): row.awarded_on if row.state == HonourState.AWARDED else None
            for row in self.honours[person.id]
        }
        rows = {str(row.honour_id): row for row in self.honours[person.id]}
        planned: dict[str, HistoryEntry] = {}
        entries = []
        for fact in sorted(facts, key=lambda fact: fact.since or date.min):
            assert fact.since is not None
            entry = self._start(fact, format_day(fact.since))
            entries.append(entry)
            if not entry.writes:
                continue
            assert entry.choice is not None
            key = _target(fact, entry)
            entry.data = {
                "awarded_on": fact.since,
                "occasion": fact.data["occasion"],
                "remark": fact.remark,
            }
            if len(fact.data["occasion"]) > honours.MAX_OCCASION:
                entry.action, entry.reason = "skip", _("Der Anlass ist zu lang.")
            elif key in held:
                day = held[key]
                entry.action = "same" if day == fact.since else "skip"
                if entry.action == "skip":
                    entry.reason = (
                        _("Die Person hat diese Ehrung schon seit {day}.").format(
                            day=format_day(day)
                        )
                        if day
                        else _("Die Ehrung ist in Tutti für die Person vorgesehen.")
                    )
                    continue
                given = {"occasion": fact.data["occasion"], "remark": fact.remark}
                if key in rows:
                    _name_differences(entry, given, _values(rows[key], given))
                else:
                    _merge(entry, planned[key], given)
            elif fact.since > today():
                entry.action, entry.reason = "skip", _("Der Tag liegt in der Zukunft.")
            else:
                held[key], planned[key] = fact.since, entry
        return entries

    def _qualifications(self, person: RegisterPerson, facts: Sequence[Fact]) -> list[HistoryEntry]:
        """Plans the qualifications.

        :param person: The person.
        :param facts: The rows.
        :return: The entries.
        """
        held = [
            _Course(str(row.kind_value_id), row.obtained_on, row.valid_to, row=row)
            for row in self.known.get(("qualification", person.id), [])
        ]
        planned = []
        # A row without a day joins one that has it, so it comes later; one with an end only fits
        # some of them and may become an entry of its own, which the others then join
        for fact in sorted(facts, key=lambda f: (f.since or date.max, f.until or date.max)):
            until = _("gültig bis {day}").format(day=format_day(fact.until)) if fact.until else ""
            planned.append((fact, self._start(fact, _day_text(fact.since), until)))
        open_ones = [pair for pair in planned if pair[1].writes]
        # The same day first, then an entry without one, then the earliest that fits, else new:
        # this order finds the same entries again in the next import
        for step in ("same", "fill", "new"):
            left = []
            for fact, entry in open_ones:
                key = _target(fact, entry)
                mine = [course for course in held if course.key == key]
                if step == "same":
                    fitting = [c for c in mine if c.day == fact.since]
                elif step == "fill":
                    fitting = [c for c in mine if fact.since and c.day is None and c.fits(fact)]
                else:
                    fitting = [c for c in mine if c.day == fact.since] or sorted(
                        (c for c in mine if fact.since is None and c.day and c.fits(fact)),
                        key=lambda course: course.day or date.max,
                    )
                if fitting:
                    self._course(fact, entry, fitting[0])
                elif step == "new":
                    entry.data = _course_facts(fact)
                    held.append(_Course(key, fact.since, fact.until, entry=entry))
                else:
                    left.append((fact, entry))
            open_ones = left
        return [entry for _fact, entry in planned]

    def _course(self, fact: Fact, entry: HistoryEntry, course: "_Course") -> None:
        """Compares a row with the qualification it is about.

        :param fact: The row.
        :param entry: Its entry, gets the decision.
        :param course: The qualification, gets the days that are filled in.
        """
        if course.entry is not None:
            _merge(entry, course.entry, _course_facts(fact))
        else:
            self._match(entry, course.row, _course_facts(fact))
        course.day, course.until = course.day or fact.since, course.until or fact.until

    def _relations(self, person: RegisterPerson, facts: Sequence[Fact]) -> list[HistoryEntry]:
        """Plans the relations; the other side of one that is there is no second one.

        :param person: The person.
        :param facts: The rows.
        :return: The entries.
        """
        entries = []
        for fact in facts:
            other = self.people.get(fact.data["other"])
            shown = f"{other.last_name}, {other.first_name}" if other else fact.data["other"]
            entry = self._start(fact, shown)
            entries.append(entry)
            if not entry.writes:
                continue
            assert entry.choice is not None
            if other is None or other.id == person.id or other.erased_on is not None:
                entry.action = "skip"
                entry.reason = _("Die andere Person ist nicht in der Kartei.")
                continue
            kind_id, _colon, side = entry.choice.target.partition(":")
            value = self.names.values[kind_id]
            pair = (other.id, person.id) if side == "name" else (person.id, other.id)
            twins = [pair]
            if not value.reverse_name or value.reverse_name == value.name:
                twins.append(pair[::-1])
            if any((value.id, *twin) in self.relations for twin in twins):
                entry.action = "same"
                continue
            self.relations.add((value.id, *pair))
            entry.data = {"other": other.id, "kind_id": value.id, "side": side}
        return entries

    def _fees(self, person: RegisterPerson, facts: Sequence[Fact]) -> list[HistoryEntry]:
        """Plans the fees; one that has the kind already in these days stays as it is.

        :param person: The person.
        :param facts: The rows.
        :return: The entries.
        """
        held: list[tuple[str, date, date | None, RegisterPersonFee | HistoryEntry]] = [
            (str(row.fee_kind_id), row.valid_from, row.valid_to, row)
            for row in self.fees[person.id]
        ]
        entries = []
        # With an amount first: when two rows overlap, a new kind of fee needs the one that has it
        for fact in sorted(facts, key=lambda fact: fact.data["amount"] is None):
            since = fact.since or self.options.fees_from
            amount = fact.data["amount"]
            entry = self._start(
                fact,
                _money(amount) if amount is not None else "",
                _("befreit") if fact.data["exempt"] else "",
                _days(since, fact.until),
            )
            entries.append(entry)
            if not entry.writes:
                continue
            assert entry.choice is not None
            if since is None:
                entry.action = "skip"
                entry.reason = _("Wähle, ab wann die Beiträge gelten.")
                continue
            priced = fact.name.lower() in self.priced
            if entry.choice.target == NEW and amount is None and not priced:
                entry.action = "skip"
                entry.reason = _("Für die neue Beitragsart fehlt der Betrag.")
                continue
            if fact.until and fact.until < since:
                entry.action, entry.reason = "skip", _("Der Beitrag endet vor dem Beginn.")
                continue
            key = _target(fact, entry)
            there = [
                (begun != since or ended != fact.until, place, row)
                for place, (kind, begun, ended, row) in enumerate(held)
                if kind == key
                and begun <= (fact.until or date.max)
                and since <= (ended or date.max)
            ]
            if there:
                # The one with the same days first
                other_days, _place, row = min(there, key=lambda one: one[:2])
                given = {"amount": amount, "exempt": fact.data["exempt"], "remark": fact.remark}
                if isinstance(row, RegisterPersonFee):
                    entry.action = "same"
                    self._name_fee(fact, entry, row)
                elif other_days:
                    entry.action = "skip"
                    entry.reason = _("Die Datei hat für diese Zeit schon einen solchen Beitrag.")
                else:
                    _merge(entry, row, given)
                continue
            held.append((key, since, fact.until, entry))
            entry.data = {
                "valid_from": since,
                "valid_to": fact.until,
                "amount": amount,
                "exempt": fact.data["exempt"],
                "remark": fact.remark,
            }
        return entries

    def _name_fee(self, fact: Fact, entry: HistoryEntry, row: RegisterPersonFee) -> None:
        """Names where a fee of the card index differs from the workbook.

        :param fact: The row.
        :param entry: Its entry, left out when something differs.
        :param row: The fee of the card index.
        """
        own = row.amount if row.amount is not None else self.names.amounts[str(row.fee_kind_id)]
        given = {
            "valid_from": fact.since,
            "valid_to": fact.until,
            "amount": fact.data["amount"],
            "exempt": fact.data["exempt"],
            "remark": fact.remark,
        }
        _name_differences(entry, given, {**_values(row, given), "amount": own})

    def _bank(self, person: RegisterPerson, facts: Sequence[Fact]) -> list[HistoryEntry]:
        """Plans the bank data; what is there already is never replaced.

        :param person: The person.
        :param facts: The rows; only the first one for each legal entity counts, a person has one
            account.
        :return: The entries, those with a mandate for a further legal entity last.
        """
        entries: list[HistoryEntry] = []
        further: list[HistoryEntry] = []
        seen: set[uuid.UUID] = set()
        own: list[Fact] = []
        others: list[tuple[Fact, Entity | None]] = []
        for fact in facts:
            name = fact.data.get("legal_entity", "")
            unclear = name.casefold() in self.ambiguous
            entity = None if unclear else self.entities.get(name.casefold())
            if not name or (entity is not None and entity.main):
                own.append(fact)
            else:
                others.append((fact, entity))
        for place, fact in enumerate(own):
            iban = fact.data.get("iban", "")
            data = {name: value for name, value in fact.data.items() if name != "legal_entity"}
            entry = HistoryEntry(
                "bank",
                fact.source,
                _with(iban_hint(iban) if iban else _("ohne IBAN"), _mandate_text(fact)),
                data=data,
            )
            entries.append(entry)
            row = self.bank.get(person.id)
            reference = "".join(fact.data.get("mandate_reference", "").split())
            if place:
                entry.action = "skip"
                entry.reason = _("Für die Person gibt es schon eine Zeile.")
            elif iban and not data_crypto.available(self.settings):
                entry.action = "skip"
                entry.reason = _("Bankdaten sind gesperrt, weil DATA_ENCRYPTION_KEY fehlt.")
            elif row is not None:
                entry.action = "same"
                if iban and not fees.same_iban(self.settings, row, iban):
                    entry.action, entry.reason = "skip", _("Bankdaten sind schon da.")
                else:
                    given = _bank_facts(fact, row)
                    _name_differences(entry, given, _values(row, given))
            elif self._taken(person.account_id, reference, person):
                entry.action = "skip"
                entry.reason = _("Diese Mandatsreferenz hat schon jemand anderes.")
            else:
                self.accounts[person.id] = iban
        for fact, entity in others:
            further.append(self._mandate(person, fact, entity, seen))
        return entries + further

    def _taken(self, books_id: uuid.UUID, reference: str, person: RegisterPerson) -> bool:
        """Tells whether somebody else has a mandate reference, and keeps it for the person if not.

        :param books_id: Books of the legal entity, every one has references of its own.
        :param reference: The reference, empty for none.
        :param person: Who gets it.
        :return: Whether it is taken.
        """
        if not reference:
            return False
        return self.references.setdefault((books_id, reference), person.id) != person.id

    def _mandate(
        self, person: RegisterPerson, fact: Fact, entity: Entity | None, seen: set[uuid.UUID]
    ) -> HistoryEntry:
        """Plans a mandate for a further legal entity (#1391).

        It belongs to the one account of the person: the row brings it when Tutti has none yet, and
        a mandate for another account is left out.

        :param person: The person.
        :param fact: The row.
        :param entity: The legal entity, ``None`` for a name the club does not have or has twice.
        :param seen: Books earlier rows of the person were about.
        :return: The entry.
        """
        name = fact.data["legal_entity"]
        iban = fact.data.get("iban", "")
        entry = HistoryEntry("bank", fact.source, _with(name, _mandate_text(fact)))

        def left_out(reason: str) -> HistoryEntry:
            """Leaves the row out for a reason."""
            entry.action, entry.reason = "skip", reason
            return entry

        if name.casefold() in self.ambiguous:
            return left_out(_("So heißen in Tutti mehrere Rechtsträger."))
        if entity is None:
            return left_out(_("Diesen Rechtsträger gibt es in Tutti nicht."))
        if entity.id in seen:
            return left_out(_("Für die Person gibt es schon eine Zeile."))
        seen.add(entity.id)
        given = {key: fact.data[key] for key in _MANDATE if key in fact.data}
        if not given:
            return left_out(_("Die Zeile enthält kein Mandat."))
        account, planned = self.bank.get(person.id), self.accounts.get(person.id)
        if iban and not data_crypto.available(self.settings):
            return left_out(_("Bankdaten sind gesperrt, weil DATA_ENCRYPTION_KEY fehlt."))
        if account is not None:
            if iban and not fees.same_iban(self.settings, account, iban):
                return left_out(_("Das Mandat gilt für ein anderes Konto als das gespeicherte."))
            has_iban = bool(account.iban_token)
        elif planned is not None:
            if iban and iban != planned:
                return left_out(_("Das Mandat gilt für ein anderes Konto als das gespeicherte."))
            has_iban = bool(planned)
        else:
            has_iban = bool(iban)
        row = self.mandates.get((person.id, entity.id))
        if row is not None:
            there = _bank_facts(replace(fact, data=given), row)
            entry.action = "same"
            _name_differences(entry, there, _values(row, there))
            return entry
        if not has_iban:
            return left_out(_("Zum Mandat fehlt die IBAN."))
        if self._taken(entity.id, "".join(given.get("mandate_reference", "").split()), person):
            return left_out(_("Diese Mandatsreferenz hat schon jemand anderes."))
        if account is None and planned is None:
            self.accounts[person.id] = iban
            given = {key: value for key, value in fact.data.items() if key != "legal_entity"}
        entry.data = {"books_id": entity.id, **given}
        return entry


def _target(fact: Fact, entry: HistoryEntry) -> str:
    """Names what a row is about, so rows with the same name find each other.

    :param fact: The row.
    :param entry: Its entry; its name has to be assigned.
    :return: The id in the club, for something new its name.
    """
    assert entry.choice is not None
    target = entry.choice.target
    return target if target != NEW else f"new:{fact.name.lower()}"


def _spans_of(fact: Fact, entry: HistoryEntry, spans: Iterable[_Span]) -> list[_Span]:
    """Finds the periods with the same value that share a day with a row.

    :param fact: The row.
    :param entry: Its entry.
    :param spans: Periods of the person.
    :return: The periods.
    """
    wanted = (fact.kind, _target(fact, entry))
    return [s for s in spans if (s.kind, s.target) == wanted and s.meets(fact.since, fact.until)]


def _period_extras(fact: Fact) -> dict[str, Any]:
    """Reads what a row says about a period besides its days.

    :param fact: The row.
    :return: Remark and, for a status that says so, whether it counts for the honours.
    """
    found: dict[str, Any] = {"remark": fact.remark or None}
    if fact.data.get("counts_for_honours") is not None:
        found["counts_for_honours"] = fact.data["counts_for_honours"]
    return found


def _course_facts(fact: Fact) -> dict[str, Any]:
    """Reads what a row says about a qualification.

    :param fact: The row.
    :return: The fields of the card index.
    """
    return {
        "obtained_on": fact.since,
        "valid_to": fact.until,
        "remark": fact.remark or None,
    }


def _merge(entry: HistoryEntry, planned: HistoryEntry, given: Mapping[str, Any]) -> None:
    """Adds what a further row of the workbook says to the entry an earlier row has planned.

    :param entry: Entry of the further row, writes nothing itself; what differs is named.
    :param planned: The entry that is written.
    :param given: What the further row says, empty for what it leaves out.
    """
    entry.action, entry.data = "same", {}
    names = []
    for name, value in given.items():
        if value in (None, ""):
            continue
        if planned.data.get(name) in (None, ""):
            planned.data[name] = value
            planned.text = entry.text if name == "valid_to" else planned.text
        elif planned.data[name] != value:
            names.append(str(_(FIELD_LABELS[name])))
    if names:
        entry.action = "skip"
        entry.reason = _("Steht in der Datei zweimal und weicht ab: {fields}.").format(
            fields=", ".join(names)
        )


def _bank_facts(fact: Fact, row: MandateFields) -> dict[str, Any]:
    """Reads the bank data of a row the way they are stored, to compare them.

    :param fact: The row.
    :param row: The bank data of the card index, or a mandate for a further legal entity.
    :return: The fields without the IBAN and the legal entity. A last collection Tutti knows a
        later one of is none.
    """
    left_out = ("iban", "legal_entity")
    found = {name: value for name, value in fact.data.items() if name not in left_out}
    for name in ("bic", "mandate_reference"):
        if name in found:
            found[name] = "".join(found[name].split())
    if "bic" in found:
        found["bic"] = found["bic"].upper()
    used = found.get("mandate_last_used")
    if used and row.mandate_last_used and row.mandate_last_used > used:
        del found["mandate_last_used"]
    return found


def _values(row: Any, names: Iterable[str]) -> dict[str, Any]:
    """Reads fields of an entry of the card index.

    :param row: The entry.
    :param names: Names of the fields.
    :return: Value by name.
    """
    return {name: getattr(row, name) for name in names}


def _name_differences(
    entry: HistoryEntry, given: Mapping[str, Any], there: Mapping[str, Any]
) -> None:
    """Names the fields in which the card index says something else than a row.

    :param entry: Entry of the report; one that writes nothing counts as left out.
    :param given: What the workbook says, empty for what it leaves out.
    :param there: What the card index says; a field that is missing here is not compared.
    """
    names = [
        str(_(FIELD_LABELS[name]))
        for name, value in given.items()
        if value not in (None, "") and name in there and there[name] != value
    ]
    if names:
        entry.reason = _("In Tutti weicht ab: {fields}.").format(fields=", ".join(names))
        if not entry.writes:
            entry.action = "skip"


def _day_text(day: date | None) -> str:
    """Writes a day or nothing.

    :param day: The day.
    :return: The text.
    """
    return format_day(day) if day else ""


def _mandate_text(fact: Fact) -> str:
    """Says whether bank data come with a mandate and whether it can still be used.

    :param fact: The row.
    :return: The text, empty without a mandate.
    """
    day = fact.data.get("mandate_date")
    if day is None:
        return ""
    used = fact.data.get("mandate_last_used") or day
    if today() > fees.add_months(used, fees.MANDATE_EXPIRY_MONTHS):
        return _("Mandat vom {day}, verfallen").format(day=format_day(day))
    return _("Mandat vom {day}").format(day=format_day(day))


def _by_person(db: Session, model: Any, account_id: uuid.UUID) -> dict[uuid.UUID, list[Any]]:
    """Reads the entries of a club by person.

    :param db: Database session.
    :param model: Table with ``account_id`` and ``person_id``.
    :param account_id: The club.
    :return: The rows.
    """
    found: dict[uuid.UUID, list[Any]] = defaultdict(list)
    for row in db.scalars(select(model).where(model.account_id == account_id).order_by(model.id)):
        found[row.person_id].append(row)
    return found


def _other_person(fact: Fact, person: RegisterPerson) -> bool:
    """Tells whether the name of a row belongs to somebody else than its number.

    Only the first word of the first name counts, many programs keep all of them.

    :param fact: The row.
    :param person: Who has the number.
    :return: ``True`` when a name is given and differs.
    """
    pairs = ((fact.last_name, person.last_name), (fact.first_name, person.first_name))
    for given, stored in pairs:
        words, others = given.split(), (stored or "").split()
        if not words or not others:
            continue
        if given is fact.first_name:
            words, others = words[:1], others[:1]
        if normalize_header(" ".join(words)) != normalize_header(" ".join(others)):
            return True
    return False


def _assign(
    reading: Reading, people: Mapping[str, RegisterPerson]
) -> tuple[dict[uuid.UUID, list[Fact]], list[tuple[str, str]]]:
    """Finds the people of the rows.

    :param reading: The rows.
    :param people: People of the club by member number.
    :return: The rows by person, and what belongs to nobody with the reason.
    """
    found: dict[uuid.UUID, list[Fact]] = defaultdict(list)
    dropped = list(reading.problems)
    for fact in reading.facts:
        person = people.get(fact.number)
        if person is None or person.erased_on is not None:
            reason = _("Es gibt keine Person mit der Mitgliedsnummer {number}.")
            dropped.append((fact.source, reason.format(number=fact.number[:32])))
        elif _other_person(fact, person):
            reason = _("Die Mitgliedsnummer {number} hat in Tutti jemand mit anderem Namen.")
            dropped.append((fact.source, reason.format(number=fact.number)))
        else:
            found[person.id].append(fact)
    return found, dropped


def analyze(
    db: Session,
    settings: Settings,
    ctx: GroupContext,
    sheets: tuple[Sheet, ...],
    options: HistoryOptions,
) -> HistoryReport:
    """Compares the workbook with the card index and writes nothing.

    :param db: Database session.
    :param settings: Settings of the app (the key of the bank data).
    :param ctx: Group context of the request; its account is the club.
    :param sheets: The parsed sheets.
    :param options: Choices of the user.
    :return: The report. Fees and bank data only for whoever may see them.
    :raises RefusedImportError: When the workbook has no known sheet or misses a needed column.
    """
    reading = read_facts(sheets)
    if not ctx.can(FEES) and FEE_KINDS.intersection(reading.kinds):
        reading.notices.append(
            _("Beiträge und Bankdaten bleiben weg, dafür fehlt dir das Recht „Beiträge“.")
        )
        reading.facts = [fact for fact in reading.facts if fact.kind not in FEE_KINDS]
    account_id = account_scope(ctx)
    people = {
        person.member_number: person
        for person in db.scalars(
            select(RegisterPerson).where(RegisterPerson.account_id == account_id)
        )
    }
    facts, dropped = _assign(reading, people)
    names = _Names(db, ctx, matches.load(db, account_id), options)
    planner = _Planner(db, settings, ctx, names, options, people)
    for fact in (fact for rows in facts.values() for fact in rows if fact.kind == "fee"):
        begins = fact.since or options.fees_from
        if fact.data["amount"] is not None and begins and begins <= (fact.until or date.max):
            planner.priced.add(fact.name.lower())
    plans = [
        planner.plan(person, facts[person.id]) for person in people.values() if person.id in facts
    ]
    order = {kind: place for place, kind in enumerate(KIND_LABELS)}
    return HistoryReport(
        sheets=sheets,
        kinds=reading.kinds,
        options=options,
        names=sorted(names.choices.values(), key=lambda c: (order[c.kind], c.source.lower())),
        people=sorted(plans, key=lambda plan: (plan.label.lower(), plan.person.member_number)),
        dropped=dropped,
        notices=reading.notices,
        asks_day=any(f.kind == "fee" and f.since is None for f in reading.facts),
    )


def without_hidden(ctx: GroupContext, sheets: Iterable[Sheet]) -> tuple[Sheet, ...]:
    """Takes the sheets with fees and bank data out for whoever may not see them.

    The page carries the sheets from step to step, so they have to go before it is built.

    :param ctx: Group context of the request.
    :param sheets: The parsed sheets.
    :return: The sheets, the hidden ones with their header only.
    """
    kept = []
    for sheet in sheets:
        hidden = not ctx.can(FEES) and sheet_kind(sheet.name) in FEE_KINDS
        kept.append(replace(sheet, table=replace(sheet.table, rows=())) if hidden else sheet)
    return tuple(kept)


def _create_names(
    db: Session, ctx: GroupContext, report: HistoryReport, outcome: HistoryOutcome
) -> None:
    """Creates the values, honours and fee kinds that are new.

    A new honour has no rule: from when on it falls due only the club knows. A new fee kind gets
    the amount most of its rows have.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param report: The report; its choices get the ids of what was created.
    :param outcome: Gets the number and what was refused.
    :raises ImportConflictError: When somebody else created the same name meanwhile.
    """
    account_id = account_scope(ctx)
    used: dict[int, list[HistoryEntry]] = defaultdict(list)
    for plan in report.people:
        for entry in plan.written:
            used[id(entry.choice)].append(entry)
    issuers: dict[str, Counter[HonourIssuer]] = defaultdict(Counter)
    for fact in read_facts(report.sheets).facts:
        if fact.kind == "honour" and fact.data["issuer"]:
            issuers[fact.name.lower()][fact.data["issuer"]] += 1
    for choice in report.names:
        if choice.target != NEW or not used[id(choice)]:
            continue
        try:
            if choice.kind == "honour":
                known = issuers[choice.source.lower()].most_common(1)
                row: Any = honours.create_honour(
                    db,
                    account_id,
                    choice.source,
                    issuer=known[0][0] if known else HonourIssuer.CLUB,
                )
            elif choice.kind == "fee":
                amounts = Counter(
                    entry.data["amount"]
                    for entry in used[id(choice)]
                    if entry.data["amount"] is not None
                )
                row = fees.create_kind(
                    db,
                    account_id,
                    {"name": choice.source, "amount": amounts.most_common(1)[0][0]},
                )
            else:
                row = create_value(db, account_id, ValueKind(choice.kind), choice.source, ctx=ctx)
        except (RegisterValueError, honours.RegisterHonourError, fees.RegisterFeeError) as error:
            if error.status == 409:
                raise ImportConflictError from error
            outcome.problems.append((choice.source, str(error)))
            choice.target = OPEN
            continue
        # Found by its name the next time, nothing to remember, unless an earlier import was told
        # to leave the name out
        choice.target = str(row.id)
        if choice.suggestion != SKIP:
            choice.suggestion = choice.target
        outcome.created += 1


def _write(
    db: Session,
    settings: Settings,
    ctx: GroupContext,
    person: RegisterPerson,
    entry: HistoryEntry,
    held: set[uuid.UUID],
) -> None:
    """Writes one entry with the services of the card index.

    :param db: Database session.
    :param settings: Settings of the app (the key of the bank data).
    :param ctx: Group context of the request.
    :param person: The person.
    :param entry: The entry.
    :param held: The groups locked for the whole import.
    :raises ImportConflictError: When something the report names is gone.
    """
    data = dict(entry.data)
    if entry.kind == "details":
        update_person(db, ctx, person, data)
        return
    if entry.kind == "bank":
        books_id = data.pop("books_id", None)
        mandate = {key: data.pop(key) for key in _MANDATE if key in data} if books_id else {}
        if data:
            fees.set_bank(db, settings, ctx, person, data)
        if books_id:
            fees.set_mandate(db, settings, ctx, person, books_id, mandate)
        return
    assert entry.choice is not None
    target = entry.choice.target
    if entry.kind == "relation":
        other = db.get(RegisterPerson, data["other"])
        if other is None:
            raise ImportConflictError
        relations.add_relation(db, ctx, person, other, data["kind_id"], data["side"])
    elif entry.kind == "honour":
        honour = db.get(RegisterHonour, uuid.UUID(target))
        if honour is None:
            raise ImportConflictError
        honours.add_entry(db, ctx, person, honour, state=HonourState.AWARDED, **data)
    elif entry.kind == "fee":
        kind = db.get(RegisterFeeKind, uuid.UUID(target))
        if kind is not None and kind.amount == data["amount"]:
            # Without an amount of its own the fee follows the kind when that changes
            data["amount"] = None
        fees.add_fee(db, ctx, person, {"fee_kind_id": target, **data})
    elif entry.kind == "qualification":
        if entry.row_id is not None:
            found = qualifications.find_entry(db, person, entry.row_id)
            qualifications.update_entry(db, ctx, person, found, data)
            return
        value = db.get(RegisterValue, uuid.UUID(target))
        if value is None:
            raise ImportConflictError
        qualifications.add_entry(db, ctx, person, value, **data)
    else:
        name = PERIOD_KINDS[entry.kind]
        if entry.row_id is not None:
            row = periods.find_period(db, person, name, entry.row_id)
            periods.update_period(db, ctx, person, name, row, data, held=held)
            return
        periods.add_period(db, ctx, person, name, ref_id=uuid.UUID(target), held=held, **data)


def _lock_groups(db: Session, ctx: GroupContext, report: HistoryReport) -> set[uuid.UUID]:
    """Locks the groups whose memberships the periods decide on, all in one go.

    :param db: Database session; nothing is written yet.
    :param ctx: Group context of the request.
    :param report: The report.
    :return: The groups, for the changes of the periods.
    """
    people: set[uuid.UUID] = set()
    areas: set[uuid.UUID] = set()
    for plan in report.people:
        for entry in plan.written:
            if entry.kind not in ("status", "area", "function"):
                continue
            people.add(plan.person.id)
            if entry.kind == "area" and entry.choice and entry.choice.target != NEW:
                areas.add(uuid.UUID(entry.choice.target))
    return lock_groups_of_people(db, account_scope(ctx), people, value_ids=areas)


def _choices(report: HistoryReport) -> dict[tuple[str, str], Target]:
    """Collects what the next import should know, only what the user has decided.

    :param report: The report; new names have their ids.
    :return: Target by kind and name.
    """
    found = {}
    for choice in report.names:
        if choice.target in (OPEN, NEW, choice.suggestion):
            continue
        key = (choice.kind, choice.source.lower())
        if choice.target == SKIP or choice.kind in _BY_TEXT:
            found[key] = Target(choice.target)
        else:
            found[key] = Target("", uuid.UUID(choice.target))
    return found


def apply_history(
    db: Session, settings: Settings, ctx: GroupContext, report: HistoryReport
) -> HistoryOutcome:
    """Writes a report.

    Call ``service.lock_import`` before ``analyze``, so nothing changes in between. What a rule
    refuses for one entry is reported and the rest is written.

    :param db: Database session; flushed, not committed.
    :param settings: Settings of the app (the key of the bank data).
    :param ctx: Group context of the request.
    :param report: The report of ``analyze``.
    :return: What was written.
    :raises ImportConflictError: When somebody else changed the lists meanwhile; the caller rolls
        back.
    """
    outcome = HistoryOutcome()
    held = _lock_groups(db, ctx, report)
    _create_names(db, ctx, report, outcome)
    for plan in report.people:
        done = 0
        for entry in plan.written:
            if entry.choice is not None and entry.choice.target in (OPEN, NEW):
                continue
            try:
                # A refusal inside may leave half a change behind, the savepoint takes it back
                with db.begin_nested():
                    _write(db, settings, ctx, plan.person, entry, held)
            except _REFUSALS as error:
                reason = str(error) or _("Der Eintrag passt nicht mehr zur Kartei.")
                outcome.problems.append((plan.label, f"{entry.text}: {reason}"))
            except HTTPException as error:
                outcome.problems.append((plan.label, f"{entry.text}: {error.detail}"))
            else:
                done += 1
        if done:
            outcome.people += 1
            outcome.entries += done
            record_event(
                db,
                group_id=ctx.group.id,
                kind=PERSON_KIND,
                object_id=plan.person.id,
                event="imported",
                note=_("Geschichte aus Import vom {day}").format(day=format_day(today())),
            )
    db.flush()
    matches.remember(db, account_scope(ctx), _choices(report))
    return outcome


def history_counts(outcome: HistoryOutcome) -> str:
    """Counts what an import wrote.

    :param outcome: What was written.
    :return: E.g. ``12 Einträge bei 3 Personen, 2 Namen angelegt``.
    """
    entries = ngettext("%(num)s Eintrag", "%(num)s Einträge", outcome.entries)
    people = ngettext("bei %(num)s Person", "bei %(num)s Personen", outcome.people)
    parts = [f"{entries % {'num': outcome.entries}} {people % {'num': outcome.people}}"]
    if outcome.created:
        created = ngettext("%(num)s Name angelegt", "%(num)s Namen angelegt", outcome.created)
        parts.append(created % {"num": outcome.created})
    return ", ".join(parts)
