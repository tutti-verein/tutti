# SPDX-License-Identifier: AGPL-3.0-or-later
"""Finds out which rows of the lists are the same person (#722).

Most lists have no member number, only names, and names are written differently from list to list.
Rows are joined on their own only when the number or the exact name says so and nothing speaks
against it. Two people of the same name, another number, a name that is only similar or the name
of somebody whose data were erased become a ``Question``: the user decides, until then the row is
left out. Rows with a number come first, then those with a birth date, so the lists that know
least find somebody to belong to.
"""

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from difflib import SequenceMatcher

from tutti.groups.service import slugify
from tutti.i18n import _, format_day
from tutti.models import RegisterPerson
from tutti.modules.mitglieder.register_import.reading import Row

NEW = "new"
SKIP = "skip"
# From this likeness on a name is offered as "perhaps the same"
SIMILAR = 0.84
# Comparisons of similar names per import, so a huge file cannot keep the server busy
MAX_COMPARISONS = 200_000
MAX_CANDIDATES = 8
# Characters of a name that are compared; the time grows with the square of the length
MAX_COMPARED = 80


@dataclass
class Cluster:
    """One person: somebody of the card index, rows of the files or both.

    :ivar key: ``p:<id>`` for a person of the card index, else ``r:<key of the first row>``.
    :ivar wanted: Member number of the files, empty when somebody else has it already.
    """

    key: str
    person: RegisterPerson | None = None
    rows: list[Row] = field(default_factory=list)
    number: str = ""
    first_name: str = ""
    last_name: str = ""
    birth_date: date | None = None
    wanted: str = ""

    @property
    def label(self) -> str:
        """Describes the person for a choice: name, number, birth date.

        :return: E.g. ``Muster, Eva (Nr. 12, geboren am 01.02.1990)``.
        """
        details = []
        if self.number:
            details.append(_("Nr. {number}").format(number=self.number))
        if self.birth_date:
            details.append(_("geboren am {day}").format(day=format_day(self.birth_date)))
        street = self.person.street if self.person else ""
        street = street or next((r.fields["street"] for r in self.rows if "street" in r.fields), "")
        if street:
            details.append(street)
        name = ", ".join(part for part in (self.last_name, self.first_name) if part)
        return f"{name} ({', '.join(details)})" if details else name

    def take(self, row: Row) -> None:
        """Adds a row and learns from it what is not known yet.

        :param row: The row.
        """
        self.rows.append(row)
        self.number = self.number or self.wanted
        self.first_name = self.first_name or row.first_name
        self.last_name = self.last_name or row.last_name
        self.birth_date = self.birth_date or row.birth_date


@dataclass
class Question:
    """A row the user has to assign.

    :ivar row: The row.
    :ivar reason: Why it is not clear.
    :ivar candidates: Who it could be.
    :ivar decision: ``new``, ``skip`` or the key of a candidate; empty while open.
    """

    row: Row
    reason: str
    candidates: list[Cluster]
    decision: str = ""


@dataclass
class Merged:
    """The people of the files, the questions and the rows that belong to nobody.

    :ivar incomplete: Whether similar names were left unnoticed because of ``MAX_COMPARISONS``.
    """

    clusters: list[Cluster]
    questions: list[Question]
    dropped: list[tuple[Row, str]]
    incomplete: bool = False


def person_source(row: Row) -> str:
    """Names a row for the next import without storing what it says.

    :param row: The row.
    :return: Digest of the number, name, birth date, street and first day of the row.
    """
    since = next((str(value.since) for value in row.values if value.since), "")
    parts = (
        row.number,
        slugify(row.last_name),
        slugify(row.first_name),
        str(row.birth_date or ""),
        slugify(row.fields.get("street", "")),
        since,
    )
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def _exact(first_name: str, last_name: str) -> tuple[str, str]:
    """Builds the key two equal names share.

    :param first_name: First name.
    :param last_name: Last name.
    :return: Both in lower case; ``ß`` stays different from ``ss`` on purpose.
    """
    return first_name.strip().lower(), last_name.strip().lower()


def _alike(a: tuple[str, str], b: tuple[str, str]) -> bool:
    """Tells whether two names are similar enough to ask.

    :param a: First and last name, reduced by ``slugify``.
    :param b: The other one.
    :return: ``True`` for another spelling, swapped names or a typing error.
    """
    if a == b or a == (b[1], b[0]):
        return True
    matcher = SequenceMatcher(None, " ".join(a), " ".join(b), autojunk=False)
    return matcher.quick_ratio() >= SIMILAR and matcher.ratio() >= SIMILAR


class _Merger:
    """Assigns the rows one after the other; holds the indexes over the clusters."""

    def __init__(
        self,
        people: Sequence[RegisterPerson],
        decisions: Mapping[str, str],
        remembered: Mapping[str, str],
    ) -> None:
        """Starts with the people of the card index.

        :param people: The people of the club.
        :param decisions: Choices of the user by the key of a row.
        :param remembered: Id of the person by ``person_source`` from earlier imports.
        """
        self.clusters: dict[str, Cluster] = {}
        self.by_number: dict[str, Cluster] = {}
        self.by_name: dict[tuple[str, str], list[Cluster]] = {}
        self.by_start: dict[str, list[Cluster]] = {}
        # The person a question led to, by number and name of the row: other lists repeat both
        self.settled: dict[tuple[str, tuple[str, str]], Cluster] = {}
        # Names of rows with a number that wait for an answer
        self.waiting: set[tuple[str, str]] = set()
        # People whose data were erased: their numbers, their names and the names of rows left out
        self.erased: dict[str, tuple[str, str]] = {}
        self.erased_names: set[tuple[str, str]] = set()
        self.gone: set[tuple[str, str]] = set()
        self.decisions = decisions
        self.remembered = remembered
        self.questions: list[Question] = []
        self.dropped: list[tuple[Row, str]] = []
        self.comparisons = 0
        self.incomplete = False
        for person in people:
            if person.erased_on is not None:
                # Their data were deleted on purpose, a list from before must not bring them back
                name = _plain(person.first_name, person.last_name)
                self.erased[person.member_number] = name
                self.erased_names.add(name)
                continue
            self._add(
                Cluster(
                    f"p:{person.id}",
                    person,
                    number=person.member_number,
                    first_name=person.first_name,
                    last_name=person.last_name,
                    birth_date=person.birth_date,
                )
            )

    def _starts(self, first_name: str, last_name: str) -> set[str]:
        """Names the drawers in which a similar name is searched.

        :param first_name: First name.
        :param last_name: Last name.
        :return: The first name, and the start of each name; swapped names share a drawer too.
        """
        first, last = slugify(first_name), slugify(last_name)
        return {part for part in (f"={first}", last[:3], first[:3]) if len(part) > 1}

    def _add(self, cluster: Cluster) -> None:
        """Puts a new cluster into the indexes.

        :param cluster: The cluster.
        """
        self.clusters[cluster.key] = cluster
        self._index(cluster)

    def _index(self, cluster: Cluster) -> None:
        """Makes a cluster known under its number and name, again after it learned them.

        :param cluster: The cluster.
        """
        if cluster.number:
            self.by_number.setdefault(cluster.number, cluster)
        if not cluster.first_name and not cluster.last_name:
            return
        same = self.by_name.setdefault(_exact(cluster.first_name, cluster.last_name), [])
        if not any(other is cluster for other in same):
            same.append(cluster)
            for start in self._starts(cluster.first_name, cluster.last_name):
                self.by_start.setdefault(start, []).append(cluster)

    def _join(self, cluster: Cluster, row: Row) -> None:
        """Gives a row to a cluster.

        :param cluster: The cluster.
        :param row: The row.
        """
        self._claim(cluster, row)
        cluster.take(row)
        self._index(cluster)

    def _claim(self, cluster: Cluster, row: Row) -> None:
        """Notes the number of a row for its person unless somebody else has it.

        :param cluster: The person.
        :param row: The row.
        """
        if not row.number or row.number in self.erased:
            return
        if self.by_number.setdefault(row.number, cluster) is cluster:
            cluster.wanted = cluster.wanted or row.number

    def _new(self, row: Row) -> None:
        """Starts a new person with a row.

        :param row: The row.
        """
        cluster = Cluster(f"r:{row.key}")
        self._claim(cluster, row)
        cluster.take(row)
        self._add(cluster)

    def _similar(self, row: Row) -> list[Cluster]:
        """Searches people whose name is written nearly like the one of a row.

        :param row: The row.
        :return: The people, each once.
        """
        name = _plain(row.first_name, row.last_name)
        found: dict[str, Cluster] = {}
        for start in sorted(self._starts(row.first_name, row.last_name)):
            for cluster in self.by_start.get(start, ()):
                if cluster.key in found:
                    continue
                if self.comparisons >= MAX_COMPARISONS:
                    self.incomplete = True
                    break
                self.comparisons += 1
                other = _plain(cluster.first_name, cluster.last_name)
                if _alike(name, other) and (_fits(cluster, row) or _renumbered(cluster, row)):
                    found[cluster.key] = cluster
        return list(found.values())[:MAX_CANDIDATES]

    def _ask(self, row: Row, reason: str, candidates: Sequence[Cluster]) -> None:
        """Puts a question or follows the answer that is there already.

        :param row: The row.
        :param reason: Why it is not clear.
        :param candidates: Who it could be.
        """
        known = self.clusters.get(f"p:{self.remembered.get(person_source(row), '')}")
        decision = self.decisions.get(row.key, "")
        if not decision and known is not None:
            decision = known.key
            if all(candidate is not known for candidate in candidates):
                candidates = [known, *candidates]
        allowed = {candidate.key for candidate in candidates} | {NEW, SKIP}
        if decision not in allowed:
            decision = ""
        self.questions.append(Question(row, reason, list(candidates), decision))
        if decision == NEW:
            self._new(row)
        elif decision and decision != SKIP:
            self._join(self.clusters[decision], row)
        name = _plain(row.first_name, row.last_name)
        if not decision and row.number:
            self.waiting.add(name)
        elif decision and decision != SKIP and row.number:
            key = f"r:{row.key}" if decision == NEW else decision
            self.settled[row.number, name] = self.clusters[key]

    def assign(self, row: Row) -> None:
        """Finds the person of a row.

        :param row: The row.
        """
        name = _plain(row.first_name, row.last_name)
        same = self.by_name.get(_exact(row.first_name, row.last_name), []) if row.name else []
        before = self.erased.get(row.number)
        if (before is not None and (not row.name or not any(before) or _alike(name, before))) or (
            name in self.gone and not row.number and not same
        ):
            self.dropped.append((row, _("Die Daten dieser Person wurden gelöscht (Datenschutz).")))
            if row.name:
                self.gone.add(name)
            return
        settled = self.settled.get((row.number, name)) if row.number else None
        numbered = self.by_number.get(row.number) if row.number else None
        if settled is not None:
            self._join(settled, row)
            return
        if numbered is not None or before is not None:
            self._assign_numbered(row, numbered)
            return
        if not row.name:
            self.dropped.append((row, _("Die Zeile hat keinen Namen.")))
            return
        if not row.number and name in self.waiting:
            self.dropped.append((row, _("Zu diesem Namen ist noch eine Frage offen.")))
            return
        namesakes = [c for c in same if _renumbered(c, row)]
        fitting = [c for c in same if _fits(c, row)]
        if row.birth_date and len(fitting) > 1:
            born = [c for c in fitting if c.birth_date == row.birth_date]
            fitting = born if len(born) == 1 else fitting
        if len(fitting) > 1:
            self._ask(row, _("Mehrere Personen haben diesen Namen."), fitting[:MAX_CANDIDATES])
        elif fitting and not row.number and self._twice(fitting[0], row):
            self._ask(row, _("Dieser Name steht mehrmals in der Liste."), fitting)
        elif fitting:
            self._join(fitting[0], row)
        elif namesakes:
            self._ask(
                row,
                _("Diesen Namen gibt es schon mit einer anderen Mitgliedsnummer."),
                namesakes[:MAX_CANDIDATES],
            )
        elif not same and name in self.erased_names:
            # Perhaps a namesake, so the user may say that it is somebody new
            self._ask(
                row,
                _("Die Daten einer Person mit diesem Namen wurden gelöscht (Datenschutz)."),
                [],
            )
        elif similar := [c for c in self._similar(row) if c not in same]:
            self._ask(row, _("Es gibt einen ähnlichen Namen."), similar)
        else:
            self._new(row)

    def _assign_numbered(self, row: Row, cluster: Cluster | None) -> None:
        """Gives a row to the person with its number, unless the name is quite another.

        :param row: The row.
        :param cluster: The person with this number, ``None`` when their data were erased.
        """
        if cluster is not None:
            name = _plain(row.first_name, row.last_name)
            other = _plain(cluster.first_name, cluster.last_name)
            if (
                not row.name
                or not any(other)
                or name in (other, other[::-1])
                or (_alike(name, other) and _born_alike(cluster, row))
            ):
                self._join(cluster, row)
                return
        same = self.by_name.get(_exact(row.first_name, row.last_name), [])
        found = [c for c in same if _born_alike(c, row)] or self._similar(row)
        candidates = [c for c in found if c is not cluster][: MAX_CANDIDATES - 1]
        self._ask(
            row,
            _("Diese Mitgliedsnummer gehört zu einem anderen Namen."),
            [*candidates, cluster] if cluster is not None else candidates,
        )

    def _twice(self, cluster: Cluster, row: Row) -> bool:
        """Tells whether a list names somebody again who may be somebody else.

        A list of offices names a person once per office; there only another street makes doubts.
        In every other list each line is a person, unless the birth date says it is the same one.

        :param cluster: The person found.
        :param row: The row.
        :return: ``True`` when the user has to say who it is.
        """
        before = [other for other in cluster.rows if other.sheet == row.sheet]
        if not row.several:
            return any(not row.birth_date or b.birth_date != row.birth_date for b in before)
        street = slugify(row.fields.get("street", ""))
        return any(
            street and other and other != street
            for other in (slugify(b.fields.get("street", "")) for b in before)
        )


def _plain(first_name: str, last_name: str) -> tuple[str, str]:
    """Reduces a name for a comparison that forgives another spelling.

    :param first_name: First name.
    :param last_name: Last name.
    :return: Both by ``slugify``, cut to a length that can be compared quickly.
    """
    return slugify(first_name)[:MAX_COMPARED], slugify(last_name)[:MAX_COMPARED]


def _born_alike(cluster: Cluster, row: Row) -> bool:
    """Tells whether the birth dates do not contradict each other.

    :param cluster: The person.
    :param row: The row.
    :return: ``False`` for two different birth dates.
    """
    return not (cluster.birth_date and row.birth_date and cluster.birth_date != row.birth_date)


def _renumbered(cluster: Cluster, row: Row) -> bool:
    """Tells whether a row may be a person who has another number in the card index.

    The members a club had before the card index got numbers from 1 on and no birth date. Two
    people of the files with two numbers are two people unless they share the birth date.

    :param cluster: A person of the same or a similar name.
    :param row: The row.
    :return: ``True`` when the user has to look.
    """
    if not row.number or not cluster.number or cluster.number == row.number:
        return False
    if cluster.birth_date and row.birth_date:
        return cluster.birth_date == row.birth_date
    return cluster.person is not None


def _fits(cluster: Cluster, row: Row) -> bool:
    """Tells whether nothing speaks against a row being a person.

    :param cluster: The person.
    :param row: The row.
    :return: ``False`` with another number or another birth date.
    """
    if cluster.number and row.number and cluster.number != row.number:
        return False
    return _born_alike(cluster, row)


def merge_rows(
    rows: Sequence[Row],
    people: Sequence[RegisterPerson],
    decisions: Mapping[str, str],
    remembered: Mapping[str, str],
) -> Merged:
    """Joins the rows of all lists to people.

    :param rows: The rows.
    :param people: The people of the card index.
    :param decisions: Choices of the user by the key of a row.
    :param remembered: Id of the person by ``person_source`` from earlier imports.
    :return: The people with at least one row, the questions and the rows left out.
    """
    merger = _Merger(people, decisions, remembered)
    for row in sorted(rows, key=lambda r: 0 if r.number else 1 if r.birth_date else 2):
        merger.assign(row)
    clusters = [cluster for cluster in merger.clusters.values() if cluster.rows]
    return Merged(clusters, merger.questions, merger.dropped, merger.incomplete)
