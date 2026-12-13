# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the pages of the offices show (#753): labels, seats grouped by office, the chronicle.

The pages (``office_routes``, ``election_routes``, ``seat_routes``) only read forms and hand the
templates what this file builds: the names of the kinds of seats and ways of filling an office, the
line-up grouped by office with its places, the chronicle grouped by office, the elections due with
the names of the people and the references to the regulations of an office as links. Nothing here
writes.
"""

import re
import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.i18n import _, _l
from tutti.markdown_text import TextLinker
from tutti.models import (
    CommitteeOffice,
    CommitteeSeat,
    OfficeAppointment,
    SeatKind,
)
from tutti.modules.ausschuss.bylaw_refs import tie_section_signs
from tutti.modules.ausschuss.common import CommitteeError, membership_names
from tutti.modules.ausschuss.offices import ChronicleEntry, DueSeat, ElectionsDue, Vacancy

# How an office is filled, as the pages name it
APPOINTMENT_LABELS = {
    OfficeAppointment.ELECTED: _l("Wahl"),
    OfficeAppointment.APPOINTED: _l("Bestellung"),
}
# How a seat came about, as the pages name it
KIND_LABELS = {
    SeatKind.ELECTED: _l("gewählt"),
    SeatKind.APPOINTED: _l("bestellt"),
    SeatKind.BY_ELECTION: _l("Ersatzwahl"),
    SeatKind.ACTING: _l("kommissarisch"),
}
# Kinds that hold only until the next ordinary general meeting and are marked on the pages
INTERIM_KINDS = (SeatKind.BY_ELECTION, SeatKind.ACTING)
# Prefix of the ids in a form fragment: letters, digits and dashes only, it ends up in attributes
_PREFIX = re.compile(r"[A-Za-z0-9-]{1,80}")

# Pieces of a text with the link target of those that are references
Pieces = list[tuple[str, str | None]]


def parse_kind(value: str) -> SeatKind:
    """Reads the kind of a seat from a selection.

    :param value: Value of the selection, empty for the usual ``elected``.
    :return: The kind.
    :raises CommitteeError: for a text that names no kind.
    """
    text = value.strip()
    if not text:
        return SeatKind.ELECTED
    try:
        return SeatKind(text)
    except ValueError:
        raise CommitteeError(_("Diese Art der Besetzung gibt es nicht."), "kind") from None


def parse_appointment(value: str) -> OfficeAppointment:
    """Reads how an office is filled from a selection.

    :param value: Value of the selection, empty for the usual ``elected``.
    :return: The way of filling.
    :raises CommitteeError: for a text that names none.
    """
    text = value.strip()
    if not text:
        return OfficeAppointment.ELECTED
    try:
        return OfficeAppointment(text)
    except ValueError:
        raise CommitteeError(_("Diese Besetzungsart gibt es nicht."), "appointment") from None


def parse_int(value: str, field_name: str, message: str) -> int:
    """Reads a whole number from a number input.

    :param value: Text of the input.
    :param field_name: Form field for the error.
    :param message: German message for a text that is no number.
    :return: The number.
    :raises CommitteeError: for a text that is no whole number.
    """
    try:
        return int(value.strip())
    except ValueError:
        raise CommitteeError(message, field_name) from None


def safe_prefix(value: str) -> str:
    """Checks the prefix a form fragment puts before its ids.

    :param value: Prefix from the query.
    :return: The prefix, ``seat`` when it holds anything but letters, digits and dashes.
    """
    return value if _PREFIX.fullmatch(value) else "seat"


def reference_pieces(
    linker: TextLinker | None, offices: Iterable[CommitteeOffice]
) -> dict[uuid.UUID, Pieces]:
    """Splits the references to the regulations of the offices into text and link targets.

    :param linker: ``BylawLinks.linker_for`` of the reader, ``None`` for one who may not read the
        regulations (the reference stays text).
    :param offices: The offices.
    :return: Pieces of the reference by office id; offices without a reference are missing.
    """
    pieces: dict[uuid.UUID, Pieces] = {}
    for office in offices:
        if not office.bylaw_ref:
            continue
        pieces[office.id] = (
            list(linker(office.bylaw_ref))
            if linker
            else [(tie_section_signs(office.bylaw_ref), None)]
        )
    return pieces


# --- Line-up ------------------------------------------------------------------------------


@dataclass(frozen=True)
class SeatRow:
    """A seat as the page of the line-up shows it.

    :param seat: The seat.
    :param label: Name of the person.
    :param is_member: Whether the person is a member of the group.
    :param without_read: Whether the member holds no right to read the minutes.
    :param office_name: Name of its office, ``None`` for a seat without one.
    :param overdue: The term has ended and the person still holds the seat.
    """

    seat: CommitteeSeat
    label: str
    is_member: bool
    without_read: bool
    office_name: str | None = None
    overdue: bool = False


@dataclass(frozen=True)
class SeatGroup:
    """The seats of one office, or the seats without an office.

    :param office: The office, ``None`` for the seats without one.
    :param rows: Its seats in the order of the line-up.
    """

    office: CommitteeOffice | None
    rows: list[SeatRow] = field(default_factory=list)

    @property
    def missing(self) -> int:
        """Places below the minimum of the office.

        :return: How many people are missing, 0 for a seat group without an office.
        """
        if self.office is None:
            return 0
        return max(0, self.office.seats_min - len(self.rows))

    @property
    def excess(self) -> int:
        """People above the maximum of the office.

        :return: How many people are too many, 0 for a seat group without an office.
        """
        if self.office is None:
            return 0
        return max(0, len(self.rows) - self.office.seats_max)


def seat_row(
    seat: CommitteeSeat, label: str, without_read: bool, office_names: dict[uuid.UUID, str]
) -> SeatRow:
    """Builds the row of a seat.

    :param seat: The seat.
    :param label: Name of the person.
    :param without_read: Whether the member holds no right to read the minutes.
    :param office_names: Names of the offices of the group by id.
    :return: The row; ``overdue`` is set for a current seat whose term lies in the past.
    """
    current = seat.active_to is None or seat.active_to >= today()
    return SeatRow(
        seat,
        label,
        seat.membership_id is not None,
        without_read,
        office_names.get(seat.office_id) if seat.office_id else None,
        current and seat.elected_until is not None and seat.elected_until < today(),
    )


def group_by_office(
    rows: Sequence[SeatRow], offices: Sequence[CommitteeOffice], *, keep_empty: bool
) -> list[SeatGroup]:
    """Groups the seats by office in the order of the offices; seats without one come last.

    :param rows: The rows in the order of the line-up.
    :param offices: The offices of the group in their order.
    :param keep_empty: Also list offices without a seat (so a missing person shows).
    :return: The groups.
    """
    by_office: dict[uuid.UUID | None, list[SeatRow]] = defaultdict(list)
    for row in rows:
        by_office[row.seat.office_id].append(row)
    groups = [
        SeatGroup(office, by_office.get(office.id, []))
        for office in offices
        if keep_empty or office.id in by_office
    ]
    if by_office.get(None):
        groups.append(SeatGroup(None, by_office[None]))
    return groups


# --- Chronicle ----------------------------------------------------------------------------


@dataclass(frozen=True)
class ChronicleGroup:
    """The entries of the chronicle that belong to one office.

    :param name: Name of the office, else the function the seats carry.
    :param office: The office, ``None`` for seats whose office is gone or was never set.
    :param entries: Who held it, by start.
    """

    name: str
    office: CommitteeOffice | None
    entries: list[ChronicleEntry]


def chronicle_groups(
    entries: Sequence[ChronicleEntry], offices: Sequence[CommitteeOffice]
) -> list[ChronicleGroup]:
    """Groups the chronicle by office in the order of the offices.

    Seats without an office are grouped by their function, after the offices, by name.

    :param entries: Entries from ``offices.office_history``.
    :param offices: The offices of the group in their order.
    :return: The groups; offices without an entry are left out.
    """
    by_office: dict[uuid.UUID, list[ChronicleEntry]] = defaultdict(list)
    loose: dict[str, list[ChronicleEntry]] = defaultdict(list)
    for entry in entries:
        if entry.office is not None:
            by_office[entry.office.id].append(entry)
        else:
            loose[entry.office_name].append(entry)
    groups = [
        ChronicleGroup(office.name, office, by_office[office.id])
        for office in offices
        if office.id in by_office
    ]
    groups.extend(ChronicleGroup(name, None, loose[name]) for name in sorted(loose, key=str.lower))
    return groups


# --- Elections due ------------------------------------------------------------------------


@dataclass(frozen=True)
class DueRow:
    """A seat that is up for election, with the name of the person.

    :param due: The seat with its reason.
    :param person: Name of the holder.
    :param office_name: Name of the office, else the function of the seat.
    """

    due: DueSeat
    person: str
    office_name: str


@dataclass(frozen=True)
class ElectionsView:
    """What the page "Wahlen fällig" shows.

    :param due: Result of ``offices.elections_due``.
    :param rows: The due seats with names, by the end of the term.
    :param vacancies: Offices below their minimum.
    """

    due: ElectionsDue
    rows: list[DueRow]
    vacancies: list[Vacancy]

    @property
    def assembly_rows(self) -> list[DueRow]:
        """Lists the due seats of offices the general meeting elects.

        :return: The rows, by the end of the term.
        """
        return [row for row in self.rows if not row.due.appointed]

    @property
    def committee_rows(self) -> list[DueRow]:
        """Lists the due seats of offices the committee itself appoints.

        :return: The rows, by the end of the term.
        """
        return [row for row in self.rows if row.due.appointed]

    @property
    def assembly_vacancies(self) -> list[Vacancy]:
        """Lists the understaffed offices the general meeting elects.

        :return: The vacancies.
        """
        return [each for each in self.vacancies if not each.appointed]

    @property
    def committee_vacancies(self) -> list[Vacancy]:
        """Lists the understaffed offices the committee appoints.

        :return: The vacancies.
        """
        return [each for each in self.vacancies if each.appointed]

    @property
    def total(self) -> int:
        """Counts everything that is due, elections and appointments.

        :return: Due seats plus offices that miss people.
        """
        return len(self.rows) + len(self.vacancies)


def elections_view(db: Session, due: ElectionsDue) -> ElectionsView:
    """Adds the names to the elections that are due.

    :param db: Database session.
    :param due: Result of ``offices.elections_due``.
    :return: The view.
    """
    names = membership_names(db, (each.seat.membership_id for each in due.seats))
    rows = [
        DueRow(
            each,
            (names.get(each.seat.membership_id) if each.seat.membership_id else each.seat.name)
            or "",
            each.office.name if each.office else (each.seat.function or ""),
        )
        for each in due.seats
    ]
    return ElectionsView(due, rows, due.vacancies)


def parse_cutoff(value: str) -> date | None:
    """Reads the cut-off day of the page leniently; a link with a broken day still opens.

    :param value: ``YYYY-MM-DD`` from the query.
    :return: The day, ``None`` for an empty or unreadable text.
    """
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        return None


def members_in_chronicle(
    db: Session, entries: Sequence[ChronicleEntry]
) -> list[tuple[uuid.UUID, str]]:
    """Lists the members who appear in the chronicle, for the filter.

    :param db: Database session.
    :param entries: Unfiltered entries of the chronicle.
    :return: Membership id and name, by name.
    """
    ids = {entry.seat.membership_id for entry in entries if entry.seat.membership_id}
    names = membership_names(db, ids)
    return sorted(
        ((each, names[each]) for each in ids if each in names), key=lambda row: row[1].lower()
    )
