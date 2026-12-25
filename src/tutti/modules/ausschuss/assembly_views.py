# SPDX-License-Identifier: AGPL-3.0-or-later
"""Data for the pages that prepare a general meeting (#755, part 2).

``assembly_routes`` keeps the routes and forms, this file collects what the templates show: the
timeline card (latest day to publish the invitation, end of the period for motions, the meeting,
each with its state and the warnings), the motions with the mark of a late one, the point
"Wahlen" with the results made by ``assembly.prepare_elections`` and the elections that are due but
have no row yet, and the version of the statute a decision of the kind ``bylaw_change`` points at.
Everything comes from ``assembly.py``; nothing is calculated twice. Warnings only inform, nothing
here blocks.
"""

import uuid
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.i18n import SUPPORTED, _, format_day, translations
from tutti.models import (
    BylawStatus,
    CommitteeBylaw,
    CommitteeBylawVersion,
    CommitteeDecision,
    CommitteeElection,
    CommitteeMeeting,
    CommitteeSeat,
    CommitteeSection,
    MeetingKind,
    MeetingStatus,
    OfficeAppointment,
)
from tutti.modules.ausschuss import assembly, bylaws
from tutti.modules.ausschuss.access import CONFIDENTIAL, TEMPLATES, WRITE
from tutti.modules.ausschuss.assembly import (
    ASSEMBLY_RUBRICS,
    AssemblyWarning,
    MotionRow,
    Timeline,
)
from tutti.modules.ausschuss.common import LOCKED_STATUSES, person_label
from tutti.modules.ausschuss.offices import offices_of
from tutti.modules.ausschuss.seat_routes import member_options

# Statuses in which the preparation can still be changed in the pages
OPEN_STATUSES = (MeetingStatus.PLANNED, MeetingStatus.RUNNING, MeetingStatus.REVIEW)


def is_assembly(meeting: CommitteeMeeting) -> bool:
    """Tells whether a meeting is a general meeting.

    :param meeting: The meeting.
    :return: ``True`` for the kind ``general_assembly``.
    """
    return meeting.kind == MeetingKind.GENERAL_ASSEMBLY


def elections_names() -> set[str]:
    """Names the rubric "Wahlen" has in every language of the app, in lower case.

    :return: The names, so the point is found whatever language the rubric was made in.
    """
    german = next(name for name, _preset in ASSEMBLY_RUBRICS if name == "Wahlen")
    return {translations(language).ugettext(german).lower() for language in SUPPORTED}


@dataclass(frozen=True)
class TimelineStep:
    """One line of the timeline card.

    :param label: What the step is ("Bekanntmachung spätestens").
    :param day: The day of the step, ``None`` without a period.
    :param state: Short text about where the step stands.
    :param tone: Badge tone: ``ok``, ``warn``, ``danger`` or ``muted``.
    """

    label: str
    day: date | None
    state: str
    tone: str


@dataclass(frozen=True)
class CandidateRow:
    """A candidate with the votes, for the list of a result.

    :param name: Name of the person.
    :param votes: Votes, ``None`` when none were counted.
    :param elected: Whether they are the elected person.
    """

    name: str
    votes: int | None
    elected: bool


@dataclass(frozen=True)
class ElectionRow:
    """The result row of one election, with the person it replaces and what became of it.

    :param election: The row.
    :param predecessor: Name of the person whose seat it replaces, ``None`` for a free place.
    :param elected: Name of the elected person, ``None`` while nobody is.
    :param candidates: The candidates with their votes.
    :param payload: What the dialog "Wahlergebnis" fills in (JSON of the form), by field name.
    :param adopted: Whether the result was taken over into the line-up.
    :param seat: The seat it made, ``None`` before or when it was deleted since.
    :param term_until: End of the term of that seat, ``None`` without one.
    :param problem: Why the result cannot be taken over yet, ``None`` when it can (or was).
    """

    election: CommitteeElection
    predecessor: str | None
    elected: str | None
    candidates: list[CandidateRow] = field(default_factory=list)
    payload: dict = field(default_factory=dict)
    adopted: bool = False
    seat: CommitteeSeat | None = None
    term_until: date | None = None
    problem: str | None = None


@dataclass(frozen=True)
class DueRow:
    """An election that is due but has no result row yet.

    :param office: Name of the office.
    :param person: Who holds the seat now, ``None`` for a free place.
    :param missing: Places missing, for a free place.
    """

    office: str
    person: str | None
    missing: int | None = None


@dataclass
class AssemblyPage:
    """Everything the page of a general meeting shows besides the meeting itself.

    :param timeline: The periods and warnings.
    :param steps: The three lines of the timeline card.
    :param warnings: The hints, in the order notice, motions, statute.
    :param motions: The motions with the mark of a late one.
    :param late_topics: Ids of the topics that are late motions.
    :param motion_topics: Ids of every topic that is a motion.
    :param elections: Result rows of the elections.
    :param due: Elections that are due and have no row.
    :param elections_section: Id of the section "Wahlen" of the agenda, ``None`` without one.
    :param can_write: Whether the reader may change the preparation.
    :param editable: Whether the minutes are still open.
    :param can_prepare: Whether the button "Wahlen vorbereiten" shows.
    :param bylaw_links: Version a change of the statute points at, by decision id.
    :param bylaw_by_key: The same by the id as text, for closed minutes (a snapshot has text ids).
    :param can_adopt: Whether the reader may take a result over and adopt a version
        (``ausschuss.vorlagen``).
    :param members: Members of the group the dialog "Wahlergebnis" offers as candidates.
    :param offices: Offices the general meeting elects, for a result added by hand.
    """

    timeline: Timeline
    steps: list[TimelineStep] = field(default_factory=list)
    warnings: list[AssemblyWarning] = field(default_factory=list)
    motions: list[MotionRow] = field(default_factory=list)
    late_topics: set[uuid.UUID] = field(default_factory=set)
    motion_topics: set[uuid.UUID] = field(default_factory=set)
    elections: list[ElectionRow] = field(default_factory=list)
    due: list[DueRow] = field(default_factory=list)
    elections_section: uuid.UUID | None = None
    can_write: bool = False
    editable: bool = False
    can_prepare: bool = False
    bylaw_links: dict[uuid.UUID, "BylawLink"] = field(default_factory=dict)
    bylaw_by_key: dict[str, "BylawLink"] = field(default_factory=dict)
    can_adopt: bool = False
    members: list[tuple[uuid.UUID, str]] = field(default_factory=list)
    offices: list[tuple[uuid.UUID, str]] = field(default_factory=list)


@dataclass(frozen=True)
class BylawLink:
    """The draft a change of the statute points at, where to compare it and what became of it.

    :param label: Name of the version.
    :param compare_url: Path of the comparison, ``None`` when the reader may not open it.
    :param adopted: Whether the decision made the version the adopted one.
    :param version_url: Path of the version to read, ``None`` when the reader may not open it.
    :param problem: Why the draft cannot be adopted yet (shown to who may adopt it), ``None``
        when it can or was.
    """

    label: str
    compare_url: str | None
    adopted: bool = False
    version_url: str | None = None
    problem: str | None = None


def _steps(meeting: CommitteeMeeting, line: Timeline) -> list[TimelineStep]:
    """Builds the lines of the timeline card with the state of each.

    :param meeting: The meeting.
    :param line: The timeline from ``assembly.timeline``.
    :return: Notice, motions and the meeting.
    """
    now = today()
    if line.notice_deadline is None:
        notice = TimelineStep(_("Bekanntmachung spätestens"), None, _("keine Frist"), "muted")
    elif line.published_on is not None:
        late = line.published_on > line.notice_deadline
        notice = TimelineStep(
            _("Bekanntmachung spätestens"),
            line.notice_deadline,
            _("bekannt gemacht am {day}").format(day=format_day(line.published_on)),
            "danger" if late else "ok",
        )
    elif now > line.notice_deadline:
        notice = TimelineStep(
            _("Bekanntmachung spätestens"),
            line.notice_deadline,
            _("nicht mehr zu halten"),
            "danger",
        )
    else:
        notice = TimelineStep(
            _("Bekanntmachung spätestens"),
            line.notice_deadline,
            _("noch offen, {num} Tage Zeit").format(num=(line.notice_deadline - now).days),
            "warn" if (line.notice_deadline - now).days <= 3 else "muted",
        )
    if line.motion_deadline is None:
        motion = TimelineStep(_("Ende der Antragsfrist"), None, _("keine Frist"), "muted")
    elif now > line.motion_deadline:
        motion = TimelineStep(
            _("Ende der Antragsfrist"), line.motion_deadline, _("abgelaufen"), "muted"
        )
    else:
        motion = TimelineStep(
            _("Ende der Antragsfrist"),
            line.motion_deadline,
            _("noch {num} Tage").format(num=(line.motion_deadline - now).days),
            "ok",
        )
    held = meeting.status != MeetingStatus.PLANNED
    day = TimelineStep(
        _("Versammlung"),
        meeting.day,
        _("hat stattgefunden")
        if held and meeting.status != MeetingStatus.CANCELLED
        else (_("abgesagt") if meeting.status == MeetingStatus.CANCELLED else _("geplant")),
        "muted" if held else "ok",
    )
    return [notice, motion, day]


def _bylaw_links(
    db: Session, ctx: GroupContext, decisions: list[CommitteeDecision]
) -> dict[uuid.UUID, BylawLink]:
    """Finds the draft of every change of the statute and where the reader can compare it.

    A draft is for ``ausschuss.vorlagen`` only, so the link to the comparison shows for them. Once
    the decision adopted the version, everybody who reads the regulations gets the link to it.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :param decisions: Decisions of the kind ``bylaw_change``.
    :return: Link by decision id; decisions whose draft is gone are left out.
    """
    found = {}
    can_adopt = ctx.can(TEMPLATES)
    for decision in decisions:
        version = (
            db.get(CommitteeBylawVersion, decision.bylaw_version_id)
            if decision.bylaw_version_id
            else None
        )
        if version is None:
            continue
        adopted = version.decision_id == decision.id and version.status != BylawStatus.DRAFT
        url = None
        if can_adopt:
            bylaw = db.get(CommitteeBylaw, version.bylaw_id)
            earlier = next(
                (
                    each
                    for each in bylaws.list_versions(db, bylaw)
                    if each.status == BylawStatus.IN_FORCE
                ),
                None,
            )
            query = f"?from={earlier.id}&to={version.id}" if earlier else f"?to={version.id}"
            url = f"/g/{ctx.group.slug}/committee/satzung/{version.bylaw_id}/compare{query}"
        reading = (
            f"/g/{ctx.group.slug}/committee/satzung/{version.bylaw_id}/versions/{version.id}"
            if adopted
            else None
        )
        found[decision.id] = BylawLink(
            version.label or _("Entwurf"),
            url,
            adopted,
            reading,
            None
            if adopted or not can_adopt
            else assembly.bylaw_adoption_problem(db, ctx.group, decision),
        )
    return found


def _election_row(
    db: Session,
    ctx: GroupContext,
    meeting: CommitteeMeeting,
    election: CommitteeElection,
    seats: dict[uuid.UUID, CommitteeSeat],
) -> ElectionRow:
    """Collects one result for the page: candidates, dialog values and what became of it.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :param meeting: The meeting.
    :param election: The result row.
    :param seats: Seats of the group by id.
    :return: The row.
    """
    seat = seats.get(election.seat_id) if election.seat_id else None
    candidates = assembly.candidates_of(db, election)
    winner = next((each for each in candidates if each.elected), None)
    rows = [
        CandidateRow(
            person_label(db, each.membership_id, each.name) or "", each.votes, each.elected
        )
        for each in candidates
    ]
    base = f"/g/{ctx.group.slug}/committee/meetings/{meeting.id}/assembly/elections/{election.id}"
    adopted = election.adopted_at is not None
    made = db.get(CommitteeSeat, election.adopted_seat_id) if election.adopted_seat_id else None
    payload = {
        "action": base,
        "office": election.office_name,
        "accepted": "" if election.accepted is None else ("1" if election.accepted else "0"),
        "by_election": election.by_election,
        "term_starts_on": election.term_starts_on.isoformat() if election.term_starts_on else "",
        "candidates": [
            {
                "member": str(each.membership_id) if each.membership_id else "",
                "name": each.name or "",
                "votes": "" if each.votes is None else each.votes,
                "elected": each.elected,
            }
            for each in candidates
        ],
    }
    return ElectionRow(
        election,
        person_label(db, seat.membership_id, seat.name) if seat else None,
        person_label(db, winner.membership_id, winner.name) if winner else None,
        rows,
        payload,
        adopted,
        made,
        made.elected_until if made else None,
        None if adopted else assembly.adoption_problem(db, election, meeting),
    )


def assembly_page(db: Session, ctx: GroupContext, meeting: CommitteeMeeting) -> AssemblyPage:
    """Collects the preparation of a general meeting for a reader.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :param meeting: The meeting; it must be a general meeting.
    :return: The data. Confidential motions and decisions are left out without the right.
    """
    can_confidential = ctx.can(CONFIDENTIAL)
    line = assembly.timeline(db, meeting, can_confidential=can_confidential)
    editable = meeting.status in OPEN_STATUSES
    can_write = ctx.can(WRITE)
    seats = {
        each.id: each
        for each in db.scalars(select(CommitteeSeat).where(CommitteeSeat.group_id == ctx.group.id))
    }
    rows = [
        _election_row(db, ctx, meeting, election, seats)
        for election in assembly.elections_of(db, meeting)
    ]
    taken = {each.election.seat_id for each in rows if each.election.seat_id}
    places = sum(1 for each in rows if each.election.seat_id is None)
    due = []
    if meeting.status not in LOCKED_STATUSES and meeting.status != MeetingStatus.CANCELLED:
        points = assembly.election_points(db, meeting)
        for each in points.assembly_seats:
            if each.seat.id not in taken:
                due.append(
                    DueRow(
                        each.office.name if each.office else (each.seat.function or _("Amt")),
                        person_label(db, each.seat.membership_id, each.seat.name),
                    )
                )
        wanted = places
        for vacancy in points.assembly_vacancies:
            open_places = max(vacancy.missing - wanted, 0)
            wanted = 0
            if open_places:
                due.append(DueRow(vacancy.office.name, None, open_places))
    names = elections_names()
    section = next(
        (
            each.id
            for each in db.scalars(
                select(CommitteeSection).where(CommitteeSection.meeting_id == meeting.id)
            )
            if each.name.lower() in names
        ),
        None,
    )
    changes = assembly.bylaw_changes(db, meeting, can_confidential)
    links = _bylaw_links(db, ctx, [each for each in changes if each.bylaw_version_id])
    return AssemblyPage(
        timeline=line,
        steps=_steps(meeting, line),
        warnings=line.warnings,
        motions=line.motions,
        late_topics={each.topic.id for each in line.motions if each.late},
        motion_topics={each.topic.id for each in line.motions},
        elections=rows,
        due=due,
        elections_section=section,
        can_write=can_write,
        editable=editable,
        can_prepare=can_write and editable,
        bylaw_links=links,
        bylaw_by_key={str(key): value for key, value in links.items()},
        can_adopt=ctx.can(TEMPLATES),
        members=member_options(db, ctx.group) if can_write else [],
        offices=[
            (each.id, each.name)
            for each in offices_of(db, ctx.group)
            if each.appointment == OfficeAppointment.ELECTED
        ]
        if can_write
        else [],
    )


def bylaw_choices(db: Session, ctx: GroupContext) -> list[tuple[uuid.UUID, str]]:
    """Lists the drafts of new versions a decision can point at.

    :param db: Database session.
    :param ctx: Group context of the writer.
    :return: Id and name ("Satzung: Fassung 2028") of each draft of the group; empty without
        ``ausschuss.vorlagen`` because drafts are not for everybody.
    """
    if not ctx.can(TEMPLATES):
        return []
    choices = []
    for bylaw in bylaws.list_bylaws(db, ctx.group.id):
        for version in bylaws.list_versions(db, bylaw, (BylawStatus.DRAFT,)):
            choices.append((version.id, f"{bylaw.title}: {version.label or _('Entwurf')}"))
    return choices


def assembly_context_of(db: Session, ctx: GroupContext, meeting: CommitteeMeeting) -> dict:
    """Gives the template context a general meeting adds to the pages of a meeting.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :param meeting: The meeting.
    :return: ``assembly``, ``assembly_links`` and ``assembly_choices`` for a general meeting,
        ``assembly`` as ``None`` for a sitting of the committee.
    """
    if not is_assembly(meeting):
        return {"assembly": None}
    page = assembly_page(db, ctx, meeting)
    return {
        "assembly": page,
        "assembly_links": page.bylaw_links,
        "assembly_choices": bylaw_choices(db, ctx) if page.can_write else [],
        "assembly_can_adopt": page.can_adopt,
    }
