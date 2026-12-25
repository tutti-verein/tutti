# SPDX-License-Identifier: AGPL-3.0-or-later
"""Preparing and recording a general meeting (#755): periods, warnings, elections, statute.

A general meeting is a meeting of the kind ``general_assembly`` (``assembly_rules.py``): its
template carries the periods of the statute and the minutes follow the usual path (``meetings``,
``minutes``). This file adds what is special about it:

- ``create_assembly_template`` makes the template "Mitgliederversammlung" at the press of a button:
  the fixed points of the agenda as rubrics, quorum mode ``any``, ordinary periods (14 days notice,
  7 days for motions). It adds nothing that exists and runs only on request.
- ``timeline`` works out the latest day to publish the invitation (day of the meeting minus
  ``notice_days``), the end of the period for motions and warnings: the invitation is late or can
  no longer be on time (judged by ``published_on``, else by today), a motion came in after the
  period (a late motion, ``late_motion``) and a change of the statute the invitation did not
  name (``bylaw_not_announced``). Warnings block nothing.
- ``update_assembly`` writes ``published_on``, ``voters_present``, ``guests`` and the rules of a
  meeting. Setting the day of publication marks every change of the statute that is on the agenda
  at that moment as announced (``CommitteeDecision.announced``); one added later is not.
- ``election_points`` and ``prepare_elections`` list the seats and places the general meeting
  elects on the day of the meeting (``offices.elections_due``; offices that the committee itself
  appoints are left out) and make a result row each. ``create_election`` and friends keep the
  result of one election: candidates with their votes, the elected person, whether they accepted
  and the start of the term.
- ``adopt_election`` takes an accepted result over into the line-up (``seats.create_seat``): a seat
  of the kind ``elected`` (``by_election`` for a by-election) with ``elected_on`` the day of the
  meeting, ``elected_until`` from the term of the office (``seats.suggested_until``) and
  ``active_from`` the start of the term. The seat of the predecessor ends the day before the start
  of the term (``active_to``), so nobody holds two seats of the office on one day. Taking over
  twice does nothing the second time, also after the minutes were reopened.
- ``adopt_bylaw_change`` makes the draft of an accepted change of the statute the adopted version
  (``bylaws.adopt_version``, adopted on the day of the meeting) once the decision had at least a
  two-thirds majority.

Which predecessor an election replaces: the seat named in ``seat_id``; without one and for an
office of a single place the current seats of the office whose term has ended (or that are
by-election or acting seats), and the seats of the person elected at the same office (re-election).
Everything is written through the services, so history and sync stay complete.
"""

import dataclasses
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.date_limits import any_day, check_days, day_problem
from tutti.error_codes import coded
from tutti.history.service import record_event
from tutti.i18n import N_, SUPPORTED, _, format_day, gettext, translations
from tutti.models import (
    BylawStatus,
    CommitteeBylawVersion,
    CommitteeDecision,
    CommitteeElection,
    CommitteeElectionCandidate,
    CommitteeItem,
    CommitteeMeeting,
    CommitteeOffice,
    CommitteeRubric,
    CommitteeSeat,
    CommitteeSection,
    CommitteeTemplate,
    CommitteeTopic,
    DecisionKind,
    DecisionResult,
    Group,
    Majority,
    MeetingKind,
    MeetingStatus,
    OfficeAppointment,
    QuorumMode,
    SeatKind,
)
from tutti.models.base import utc_now
from tutti.modules.ausschuss import bylaws
from tutti.modules.ausschuss.assembly_rules import (
    DEFAULT_MOTION_DAYS,
    DEFAULT_NOTICE_DAYS,
    AssemblyRules,
    apply_assembly,
    assembly_rules_of,
    checked_assembly,
)
from tutti.modules.ausschuss.common import (
    MAX_HEADS,
    CommitteeError,
    Person,
    changes_of,
    check_votes,
    lock_and_reread,
    lock_by_id,
    lock_meeting,
    person_label,
    resolve_person,
    text_or_none,
    values_of,
    writable_meeting,
)
from tutti.modules.ausschuss.history import DECISION_KIND, ELECTION_KIND, MEETING_KIND
from tutti.modules.ausschuss.loading import office_in_group, seat_in_group
from tutti.modules.ausschuss.offices import ElectionsDue, Vacancy, elections_due
from tutti.modules.ausschuss.quorum import Rules, decide
from tutti.modules.ausschuss.rubrics import create_rubric, rubrics_of, set_rubric_archived
from tutti.modules.ausschuss.seats import SeatValues, create_seat, end_seat, suggested_until
from tutti.modules.ausschuss.templates import SectionValues, TemplateValues, create_template

# Most candidates of one election, far more than any ballot has
MAX_CANDIDATES = 50

# Statuses in which the result of an election may be taken over: the meeting was held
HELD_STATUSES = (
    MeetingStatus.RUNNING,
    MeetingStatus.REVIEW,
    MeetingStatus.SIGNING,
    MeetingStatus.FINAL,
)
# Fields of a meeting this file changes, for the history
ASSEMBLY_MEETING_FIELDS = (
    "kind",
    "published_on",
    "voters_present",
    "guests",
    "notice_days",
    "notice_form",
    "motion_days",
    "extraordinary",
)

# Fixed points of the agenda of a general meeting, as rubrics: German name and the text the
# preparation of a new item of the rubric starts with (both marked now, written translated)
ASSEMBLY_RUBRICS: tuple[tuple[str, str | None], ...] = (
    (
        N_("Begrüßung und Feststellung der Einberufung"),
        N_(
            "- Begrüßung\n- Feststellung der ordnungsgemäßen Einberufung\n"
            "- Feststellung der anwesenden Stimmberechtigten"
        ),
    ),
    (
        N_("Berichte"),
        N_(
            "- Bericht des Vorstands\n- Bericht des Kassiers\n- Bericht der Kassenprüfer\n"
            "- Berichte weiterer Ämter"
        ),
    ),
    (N_("Entlastung"), None),
    (N_("Wahlen"), None),
    (N_("Anträge"), None),
    (N_("Verschiedenes"), None),
)


# --- Template on request ---------------------------------------------------------------------


def _rubric_named(db: Session, group: Group, german: str) -> CommitteeRubric:
    """Finds the rubric of a name in any language of the app, or makes it.

    :param db: Database session.
    :param group: Group of the committee.
    :param german: German source name.
    :return: The rubric; an archived one is taken out of the archive.
    """
    known = {translations(language).ugettext(german).lower() for language in SUPPORTED}
    for rubric in rubrics_of(db, group):
        if rubric.name.lower() in known:
            if rubric.archived:
                set_rubric_archived(db, rubric, False)
            return rubric
    return create_rubric(db, group, gettext(german))


def create_assembly_template(db: Session, group: Group) -> tuple[CommitteeTemplate, bool]:
    """Makes the template "Mitgliederversammlung" with the fixed points of the agenda.

    Idempotent by kind: a group that has a template of the kind ``general_assembly`` gets that one
    back, whatever its name, and nothing is added. The new template is not the default of the group.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :return: The template and whether it was made now.
    :raises CommitteeError: when the group already has a template of that name.
    """
    existing = db.scalar(
        select(CommitteeTemplate)
        .where(
            CommitteeTemplate.group_id == group.id,
            CommitteeTemplate.kind == MeetingKind.GENERAL_ASSEMBLY,
        )
        .order_by(CommitteeTemplate.created_at, CommitteeTemplate.id)
        .limit(1)
    )
    if existing is not None:
        return existing, False
    name = gettext("Mitgliederversammlung")
    taken = db.scalar(
        select(CommitteeTemplate.id)
        .where(CommitteeTemplate.group_id == group.id, CommitteeTemplate.name == name)
        .limit(1)
    )
    if taken is not None:
        raise coded(
            CommitteeError(
                _(
                    "Es gibt schon eine Vorlage „{name}“ einer anderen Art. Benenne sie zuerst um."
                ).format(name=name),
                "name",
            ),
            "already_exists",
        )
    sections = [
        SectionValues(
            rubric_id=_rubric_named(db, group, name).id,
            preset=gettext(preset) if preset is not None else None,
        )
        for name, preset in ASSEMBLY_RUBRICS
    ]
    had_templates = (
        db.scalar(
            select(CommitteeTemplate.id).where(CommitteeTemplate.group_id == group.id).limit(1)
        )
        is not None
    )
    template = create_template(
        db,
        group,
        TemplateValues(
            name=name,
            title=gettext("Ordentliche Mitgliederversammlung"),
            sections=sections,
            rules=Rules(quorum_mode=QuorumMode.ANY, default_majority=Majority.SIMPLE),
            assembly=AssemblyRules(
                kind=MeetingKind.GENERAL_ASSEMBLY,
                notice_days=DEFAULT_NOTICE_DAYS,
                motion_days=DEFAULT_MOTION_DAYS,
            ),
        ),
    )
    if not had_templates:
        # The first template of a group becomes its default; this one is no everyday template
        template.is_default = False
        db.flush()
    return template, True


# --- Timeline and warnings -------------------------------------------------------------------


@dataclass(frozen=True)
class AssemblyWarning:
    """A hint about the preparation of a general meeting; it blocks nothing.

    :param code: ``notice_late``, ``notice_overdue``, ``late_motion`` or
        ``bylaw_not_announced``.
    :param message: German message in the language of the request.
    :param topic_id: Motion the warning is about.
    :param decision_id: Decision the warning is about.
    """

    code: str
    message: str
    topic_id: uuid.UUID | None = None
    decision_id: uuid.UUID | None = None


@dataclass(frozen=True)
class MotionRow:
    """A motion of a member for the meeting.

    :param topic: The topic that is the motion.
    :param late: Whether it came in after the period for motions (a late motion).
    """

    topic: CommitteeTopic
    late: bool


@dataclass(frozen=True)
class Timeline:
    """The periods of a general meeting and what is wrong with them.

    :param meeting_day: Day of the meeting.
    :param notice_deadline: Latest day to publish the invitation; ``None`` without a period.
    :param motion_deadline: Last day for motions; ``None`` without a period.
    :param published_on: Day the invitation was published, ``None`` while it was not.
    :param motions: Motions for the meeting the reader may see, oldest first.
    :param warnings: Hints, in the order notice, motions, statute.
    """

    meeting_day: date
    notice_deadline: date | None
    motion_deadline: date | None
    published_on: date | None
    motions: list[MotionRow] = field(default_factory=list)
    warnings: list[AssemblyWarning] = field(default_factory=list)


def motions_of(
    db: Session, meeting: CommitteeMeeting, can_confidential: bool
) -> list[CommitteeTopic]:
    """Lists the motions of members for a meeting: on its agenda or wanted for its day.

    :param db: Database session.
    :param meeting: The meeting.
    :param can_confidential: Whether the reader holds ``ausschuss.vertraulich``.
    :return: Topics flagged as motions, by day received, then creation.
    """
    on_agenda = (
        select(CommitteeItem.topic_id)
        .join(CommitteeSection, CommitteeSection.id == CommitteeItem.section_id)
        .where(CommitteeSection.meeting_id == meeting.id, CommitteeItem.topic_id.is_not(None))
    )
    query = select(CommitteeTopic).where(
        CommitteeTopic.group_id == meeting.group_id,
        CommitteeTopic.is_motion.is_(True),
        (CommitteeTopic.id.in_(on_agenda)) | (CommitteeTopic.wanted_for == meeting.day),
    )
    if not can_confidential:
        query = query.where(CommitteeTopic.confidential.is_(False))
    return list(
        db.scalars(
            query.order_by(CommitteeTopic.received_on, CommitteeTopic.created_at, CommitteeTopic.id)
        )
    )


def bylaw_changes(
    db: Session, meeting: CommitteeMeeting, can_confidential: bool
) -> list[CommitteeDecision]:
    """Lists the decisions of a meeting that change the statute.

    :param db: Database session.
    :param meeting: The meeting.
    :param can_confidential: Whether the reader holds ``ausschuss.vertraulich``.
    :return: The decisions of the kind ``bylaw_change``, in the order they were noted; those of a
        confidential item are left out without the right.
    """
    decisions = db.scalars(
        select(CommitteeDecision)
        .where(
            CommitteeDecision.meeting_id == meeting.id,
            CommitteeDecision.kind == DecisionKind.BYLAW_CHANGE,
        )
        .order_by(CommitteeDecision.created_at, CommitteeDecision.id)
    )
    found = []
    for decision in decisions:
        item = db.get(CommitteeItem, decision.item_id) if decision.item_id else None
        if item is not None and item.confidential and not can_confidential:
            continue
        found.append(decision)
    return found


def deadline(meeting: CommitteeMeeting, days: int | None) -> date | None:
    """Counts a period back from the day of a meeting.

    :param meeting: The meeting.
    :param days: Length of the period, ``None`` without one.
    :return: Its last day; ``None`` without a period or when no calendar has the day, for a meeting
        stored in the year 1.
    """
    if days is None:
        return None
    try:
        return meeting.day - timedelta(days=days)
    except OverflowError:
        return None


def timeline(db: Session, meeting: CommitteeMeeting, *, can_confidential: bool) -> Timeline:
    """Works out the periods of a general meeting and the warnings.

    The latest day to publish is the day of the meeting minus ``notice_days``, the last day for
    motions the day minus ``motion_days``. The invitation is late when ``published_on`` lies after
    its deadline; while it was not published and the deadline has passed (today after it) it can no
    longer be on time. A motion that came in after its deadline is marked late (Tutti does not
    judge whether it is admissible). A change of the statute that the invitation did not name is
    flagged once an invitation was published.

    :param db: Database session.
    :param meeting: The meeting.
    :param can_confidential: Whether the reader holds ``ausschuss.vertraulich``; confidential
        motions and decisions are neither listed nor named in a warning without it.
    :return: The timeline.
    """
    notice = deadline(meeting, meeting.notice_days)
    motion = deadline(meeting, meeting.motion_days)
    warnings: list[AssemblyWarning] = []
    if notice is not None and meeting.status != MeetingStatus.CANCELLED:
        if meeting.published_on is not None and meeting.published_on > notice:
            warnings.append(
                AssemblyWarning(
                    "notice_late",
                    _(
                        "Die Einladung wurde am {published} bekannt gemacht, spätestens am "
                        "{deadline} wäre nötig gewesen ({days} Tage vor der Versammlung)."
                    ).format(
                        published=format_day(meeting.published_on),
                        deadline=format_day(notice),
                        days=meeting.notice_days,
                    ),
                )
            )
        elif meeting.published_on is None and today() > notice:
            warnings.append(
                AssemblyWarning(
                    "notice_overdue",
                    _(
                        "Die Frist für die Bekanntmachung ({days} Tage vor der Versammlung) "
                        "ist am {deadline} abgelaufen und ist nicht mehr einzuhalten."
                    ).format(deadline=format_day(notice), days=meeting.notice_days),
                )
            )
    rows = []
    for topic in motions_of(db, meeting, can_confidential):
        late = motion is not None and topic.received_on is not None and topic.received_on > motion
        rows.append(MotionRow(topic, late))
        if late:
            warnings.append(
                AssemblyWarning(
                    "late_motion",
                    _(
                        "Der Antrag „{title}“ ging am {received} ein, nach dem Ende der "
                        "Antragsfrist ({deadline})."
                    ).format(
                        title=topic.title,
                        received=format_day(topic.received_on),  # type: ignore[arg-type]
                        deadline=format_day(motion),  # type: ignore[arg-type]
                    ),
                    topic_id=topic.id,
                )
            )
    if meeting.published_on is not None:
        for decision in bylaw_changes(db, meeting, can_confidential):
            if not decision.announced:
                warnings.append(
                    AssemblyWarning(
                        "bylaw_not_announced",
                        _("Die Satzungsänderung ist nicht als angekündigt markiert."),
                        decision_id=decision.id,
                    )
                )
    return Timeline(meeting.day, notice, motion, meeting.published_on, rows, warnings)


# --- Details of the meeting ------------------------------------------------------------------


@dataclass(frozen=True)
class AssemblyDetails:
    """What is entered about a general meeting.

    :param rules: Kind and rules (periods, form of publication, extraordinary).
    :param published_on: Day the invitation was published, ``None`` for not yet.
    :param voters_present: People entitled to vote who were there.
    :param guests: Guests, optional.
    """

    rules: AssemblyRules
    published_on: date | None = None
    voters_present: int | None = None
    guests: int | None = None


def details_of(meeting: CommitteeMeeting) -> AssemblyDetails:
    """Reads the details of a meeting, as a base for a change.

    :param meeting: The meeting.
    :return: Its kind, rules, day of publication and head counts.
    """
    return AssemblyDetails(
        assembly_rules_of(meeting), meeting.published_on, meeting.voters_present, meeting.guests
    )


def _head_count(value: int | None, field: str, label: str) -> int | None:
    """Checks a head count.

    :param value: Entered number.
    :param field: Form field for the message.
    :param label: German name of the number.
    :return: The number.
    :raises CommitteeError: when it is negative or absurdly large.
    """
    if value is not None and not 0 <= value <= MAX_HEADS:
        raise CommitteeError(
            _("{label} muss zwischen 0 und {limit} liegen.").format(label=label, limit=MAX_HEADS),
            field,
        )
    return value


def update_assembly(
    db: Session, group: Group, meeting: CommitteeMeeting, details: AssemblyDetails
) -> CommitteeMeeting:
    """Writes kind, rules, publication day and head counts of a meeting.

    Setting ``published_on`` (it was empty or another day) marks the changes of the statute that
    are on the agenda now as announced.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param meeting: The meeting, loaded with ``loading.meeting_in_group``.
    :param details: Entered details.
    :return: The meeting, flushed.
    :raises MeetingLocked: when the minutes are closed.
    :raises CommitteeError: when a value breaks a rule, e.g. an invitation after the meeting.
    """
    meeting = writable_meeting(db, meeting.id)
    rules = checked_assembly(details.rules)
    # Historic like the day of the meeting itself, see ``meetings``
    check_days(CommitteeError, meeting, historic=True, published_on=details.published_on)
    if details.published_on is not None and details.published_on > meeting.day:
        raise CommitteeError(
            _("Die Einladung kann nicht nach der Versammlung bekannt gemacht werden."),
            "published_on",
        )
    voters = _head_count(details.voters_present, "voters_present", _("Die Zahl der Anwesenden"))
    guests = _head_count(details.guests, "guests", _("Die Zahl der Gäste"))
    before = values_of(meeting, ASSEMBLY_MEETING_FIELDS)
    apply_assembly(meeting, rules)
    newly_published = (
        details.published_on is not None and details.published_on != meeting.published_on
    )
    meeting.published_on = details.published_on
    meeting.voters_present = voters
    meeting.guests = guests
    db.flush()
    changes = changes_of(before, values_of(meeting, ASSEMBLY_MEETING_FIELDS))
    if changes:
        record_event(
            db,
            group_id=group.id,
            kind=MEETING_KIND,
            object_id=meeting.id,
            event="updated",
            data={"changes": changes},
        )
    if newly_published:
        mark_announced(db, meeting)
    return meeting


def mark_announced(db: Session, meeting: CommitteeMeeting) -> list[CommitteeDecision]:
    """Marks the changes of the statute on the agenda as named in the invitation.

    :param db: Database session, the caller commits.
    :param meeting: The meeting.
    :return: The decisions that were marked now.
    """
    marked = []
    for decision in bylaw_changes(db, meeting, True):
        if decision.announced:
            continue
        decision.announced = True
        db.flush()
        record_event(
            db,
            group_id=decision.group_id,
            kind=DECISION_KIND,
            object_id=decision.id,
            event="updated",
            data={"changes": {"announced": [False, True]}, "meeting": str(meeting.id)},
        )
        marked.append(decision)
    return marked


# --- Elections -------------------------------------------------------------------------------


def election_points(db: Session, meeting: CommitteeMeeting) -> ElectionsDue:
    """Finds what the general meeting has to elect on its day (``offices.elections_due``).

    Seats of offices the committee itself appoints do not belong here; ``assembly_seats`` and
    ``assembly_vacancies`` of the result are the point "Wahlen".

    :param db: Database session.
    :param meeting: The meeting.
    :return: Seats whose term ends by the day of the meeting, by-election and acting seats and
        offices below their minimum, as of the day of the meeting.
    """
    group = db.get(Group, meeting.group_id)
    return elections_due(db, group, meeting.day)  # type: ignore[arg-type]


@dataclass(frozen=True)
class CandidateValues:
    """A candidate of an election.

    :param person: A member of the group or a free-text name.
    :param votes: Votes they got, ``None`` when none were counted.
    :param elected: Whether they are the elected person.
    """

    person: Person
    votes: int | None = None
    elected: bool = False


@dataclass(frozen=True)
class ElectionValues:
    """What is entered for the result of an election.

    :param office_id: Office of the group the general meeting elects; ``None`` for a free name.
    :param office_name: Name of the office as the minutes show it; left out, the one of the office.
    :param seat_id: Seat of the predecessor this election replaces.
    :param by_election: Whether it fills a place early (the new seat is a by-election seat).
    :param term_starts_on: First day of the term; left out, the day of the meeting.
    :param accepted: Whether the elected person accepts; ``None`` while unanswered.
    :param candidates: Candidates with their votes; ``None`` keeps the ones of an existing
        election.
    """

    office_id: uuid.UUID | None = None
    office_name: str | None = None
    seat_id: uuid.UUID | None = None
    by_election: bool = False
    term_starts_on: date | None = None
    accepted: bool | None = None
    candidates: Sequence[CandidateValues] | None = None


def replace_values(values: ElectionValues, key: str, value: object) -> ElectionValues:
    """Gives election values one field changed.

    :param values: The values.
    :param key: Name of the field.
    :param value: New value.
    :return: A copy with the field set.
    """
    return dataclasses.replace(values, **{key: value})


def candidates_of(db: Session, election: CommitteeElection) -> list[CommitteeElectionCandidate]:
    """Lists the candidates of an election in their order.

    :param db: Database session.
    :param election: The election.
    :return: The candidates by position.
    """
    return list(
        db.scalars(
            select(CommitteeElectionCandidate)
            .where(CommitteeElectionCandidate.election_id == election.id)
            .order_by(CommitteeElectionCandidate.position, CommitteeElectionCandidate.id)
        )
    )


def elections_of(db: Session, meeting: CommitteeMeeting) -> list[CommitteeElection]:
    """Lists the results of the elections of a meeting in their order.

    :param db: Database session.
    :param meeting: The meeting.
    :return: The elections by position.
    """
    return list(
        db.scalars(
            select(CommitteeElection)
            .where(CommitteeElection.meeting_id == meeting.id)
            .order_by(
                CommitteeElection.position, CommitteeElection.created_at, CommitteeElection.id
            )
        )
    )


def elected_candidate(
    db: Session, election: CommitteeElection
) -> CommitteeElectionCandidate | None:
    """Finds the elected person of an election.

    :param db: Database session.
    :param election: The election.
    :return: The candidate marked as elected, ``None`` when nobody is.
    """
    return db.scalar(
        select(CommitteeElectionCandidate).where(
            CommitteeElectionCandidate.election_id == election.id,
            CommitteeElectionCandidate.elected.is_(True),
        )
    )


def election_state(db: Session, election: CommitteeElection) -> dict[str, object]:
    """Describes an election for the history; candidates are shown by name and votes.

    :param db: Database session.
    :param election: The election.
    :return: Values by the names of ``history.ELECTION_FIELDS``.
    """
    candidates = [
        f"{person_label(db, each.membership_id, each.name)}"
        f"{' *' if each.elected else ''}"
        f"{'' if each.votes is None else f' ({each.votes})'}"
        for each in candidates_of(db, election)
    ]
    return {
        "office_name": election.office_name,
        "by_election": election.by_election,
        "term_starts_on": election.term_starts_on,
        "accepted": election.accepted,
        "candidates": candidates,
    }


def _lock_open_election(db: Session, election: CommitteeElection) -> CommitteeMeeting:
    """Locks the meeting of an election for a change and refuses one that was taken over.

    :param db: Database session.
    :param election: The election, read again with a row lock.
    :return: The locked meeting.
    :raises MeetingLocked: when the minutes are closed.
    :raises CommitteeError: when the result was taken over into the line-up already.
    :raises RowGoneError: when the election or its meeting was deleted in the meantime.
    """
    meeting = writable_meeting(db, election.meeting_id)
    # Same order as ``lock_for_adoption`` (meeting, then election), so two requests cannot deadlock
    lock_by_id(db, CommitteeElection, election.id)
    if election.adopted_seat_id is not None or election.adopted_at is not None:
        raise coded(
            CommitteeError(
                _(
                    "Das Ergebnis wurde schon in die Besetzung übernommen und kann nicht mehr "
                    "geändert werden."
                )
            ),
            "closed",
        )
    return meeting


def _write_candidates(
    db: Session,
    group: Group,
    election: CommitteeElection,
    entered: Sequence[CandidateValues],
) -> None:
    """Replaces the candidates of an election.

    :param db: Database session.
    :param group: Group of the committee.
    :param election: The election.
    :param entered: Entered candidates in order.
    :raises CommitteeError: for too many, one without a person, a person twice, negative votes or
        more than one elected.
    """
    if len(entered) > MAX_CANDIDATES:
        raise CommitteeError(
            _("Eine Wahl hat höchstens {limit} Kandidaten.").format(limit=MAX_CANDIDATES),
            "candidates",
        )
    if sum(1 for each in entered if each.elected) > 1:
        raise CommitteeError(_("Es kann nur eine Person gewählt sein."), "candidates")
    votes_before = {each.votes for each in candidates_of(db, election)}
    seen: set[str] = set()
    rows = []
    for position, each in enumerate(entered):
        row = f"candidates.{position}."
        membership_id, name = resolve_person(db, group, each.person, row)
        if membership_id is None and name is None:
            raise CommitteeError(_("Ein Mitglied oder ein Name fehlt."), f"{row}membership_id")
        key = f"m:{membership_id}" if membership_id else f"n:{(name or '').lower()}"
        if key in seen:
            raise CommitteeError(
                _("Eine Person steht nur einmal zur Wahl."),
                f"{row}membership_id" if membership_id else f"{row}name",
            )
        seen.add(key)
        if each.votes not in votes_before:
            check_votes(each.votes, f"{row}votes")
        rows.append(
            CommitteeElectionCandidate(
                id=uuid.uuid4(),
                group_id=group.id,
                election_id=election.id,
                membership_id=membership_id,
                name=name,
                votes=each.votes,
                elected=each.elected,
                position=position,
            )
        )
    for old in candidates_of(db, election):
        db.delete(old)
    db.flush()
    db.add_all(rows)
    db.flush()


def _apply_election(
    db: Session, group: Group, election: CommitteeElection, values: ElectionValues
) -> None:
    """Checks the values of an election and writes them into it.

    :param db: Database session.
    :param group: Group of the committee.
    :param election: The election to fill.
    :param values: Entered values.
    :raises CommitteeError: when a value breaks a rule.
    :raises LookupError: when the office or the seat is not one of the group.
    """
    # Historic like the day of the meeting that voted, see ``meetings``
    check_days(CommitteeError, election, historic=True, term_starts_on=values.term_starts_on)
    office = office_in_group(db, group, values.office_id) if values.office_id else None
    if office is not None and office.appointment != OfficeAppointment.ELECTED:
        raise CommitteeError(
            _("Dieses Amt besetzt der Ausschuss selbst, die Versammlung wählt es nicht."),
            "office_id",
        )
    seat = seat_in_group(db, group, values.seat_id) if values.seat_id else None
    if seat is not None and office is not None and seat.office_id != office.id:
        raise CommitteeError(_("Dieser Sitz gehört zu einem anderen Amt."), "seat_id")
    name = text_or_none(values.office_name, "office_name", _("Das Amt"))
    name = name or (office.name if office else None)
    if name is None:
        raise CommitteeError(_("Das Amt fehlt."), "office_name")
    election.office_id = office.id if office else None
    election.office_name = name
    election.seat_id = seat.id if seat else None
    election.by_election = values.by_election
    election.term_starts_on = values.term_starts_on
    election.accepted = values.accepted
    if values.candidates is not None:
        db.flush()
        _write_candidates(db, group, election, values.candidates)
    if values.accepted and elected_candidate(db, election) is None:
        raise CommitteeError(_("Die Annahme setzt eine gewählte Person voraus."), "accepted")


def _next_position(db: Session, meeting: CommitteeMeeting) -> int:
    """Finds the place behind the last election of a meeting.

    :param db: Database session.
    :param meeting: The meeting.
    :return: The position for a new election.
    """
    return len(elections_of(db, meeting))


def create_election(
    db: Session, group: Group, meeting: CommitteeMeeting, values: ElectionValues
) -> CommitteeElection:
    """Notes the result of an election of a meeting.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param meeting: The meeting, loaded with ``loading.meeting_in_group``.
    :param values: Entered values.
    :return: The new election, flushed.
    :raises MeetingLocked: when the minutes are closed.
    :raises CommitteeError: when a value breaks a rule.
    :raises LookupError: when the office or the seat is not one of the group.
    """
    meeting = writable_meeting(db, meeting.id)
    election = CommitteeElection(
        id=uuid.uuid4(),
        group_id=group.id,
        meeting_id=meeting.id,
        office_name="",
        position=_next_position(db, meeting),
    )
    db.add(election)
    _apply_election(db, group, election, values)
    db.flush()
    record_event(
        db,
        group_id=group.id,
        kind=ELECTION_KIND,
        object_id=election.id,
        event="created",
        data={**election_state(db, election), "meeting": str(meeting.id)},
    )
    return election


def update_election(
    db: Session, group: Group, election: CommitteeElection, values: ElectionValues
) -> CommitteeElection:
    """Changes the result of an election and records what changed.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param election: The election, loaded with ``loading.election_in_group``.
    :param values: Entered values; ``candidates`` of ``None`` keeps the candidates.
    :return: The election, flushed.
    :raises MeetingLocked: when the minutes are closed.
    :raises CommitteeError: when a value breaks a rule or the result was taken over already.
    :raises LookupError: when the office or the seat is not one of the group.
    """
    _lock_open_election(db, election)
    before = election_state(db, election)
    _apply_election(db, group, election, values)
    db.flush()
    changes = changes_of(before, election_state(db, election))
    if changes:
        record_event(
            db,
            group_id=group.id,
            kind=ELECTION_KIND,
            object_id=election.id,
            event="updated",
            data={"changes": changes, "meeting": str(election.meeting_id)},
        )
    return election


def delete_election(db: Session, election: CommitteeElection) -> None:
    """Deletes the result of an election that was not taken over.

    :param db: Database session, the caller commits.
    :param election: The election.
    :raises MeetingLocked: when the minutes are closed.
    :raises CommitteeError: when the result was taken over into the line-up already.
    """
    _lock_open_election(db, election)
    record_event(
        db,
        group_id=election.group_id,
        kind=ELECTION_KIND,
        object_id=election.id,
        event="deleted",
        data={"office_name": election.office_name, "meeting": str(election.meeting_id)},
    )
    db.delete(election)
    db.flush()


def prepare_elections(
    db: Session, group: Group, meeting: CommitteeMeeting
) -> list[CommitteeElection]:
    """Makes an empty result row for every seat and place the meeting has to elect.

    One row per due seat of an office the general meeting elects (``seat_id`` is the seat it
    replaces) and one per missing place of an understaffed office. Idempotent: a seat or place
    that has a row already gets none.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param meeting: The meeting, loaded with ``loading.meeting_in_group``.
    :return: The rows made now, in order; empty when everything had one.
    :raises MeetingLocked: when the minutes are closed.
    """
    meeting = writable_meeting(db, meeting.id)
    due = election_points(db, meeting)
    existing = elections_of(db, meeting)
    taken_seats = {each.seat_id for each in existing if each.seat_id is not None}
    open_places: dict[uuid.UUID, int] = {}
    for each in existing:
        if each.seat_id is None and each.office_id is not None:
            open_places[each.office_id] = open_places.get(each.office_id, 0) + 1
    made: list[CommitteeElection] = []

    def add(office: CommitteeOffice | None, seat: CommitteeSeat | None, name: str) -> None:
        election = CommitteeElection(
            id=uuid.uuid4(),
            group_id=group.id,
            meeting_id=meeting.id,
            office_id=office.id if office else None,
            office_name=name[:200],
            seat_id=seat.id if seat else None,
            position=len(existing) + len(made),
        )
        db.add(election)
        db.flush()
        record_event(
            db,
            group_id=group.id,
            kind=ELECTION_KIND,
            object_id=election.id,
            event="created",
            data={**election_state(db, election), "meeting": str(meeting.id)},
        )
        made.append(election)

    for each in due.assembly_seats:
        if each.seat.id in taken_seats:
            continue
        name = each.office.name if each.office else (each.seat.function or "")
        add(each.office, each.seat, name or _("Amt"))
    vacancies: list[Vacancy] = due.assembly_vacancies
    for vacancy in vacancies:
        wanted = vacancy.missing - open_places.get(vacancy.office.id, 0)
        for _place in range(max(wanted, 0)):
            add(vacancy.office, None, vacancy.office.name)
    return made


def _person_key(membership_id: uuid.UUID | None, name: str | None) -> str | None:
    """Tells which person a seat or candidate is.

    :param membership_id: Membership, or none.
    :param name: Free-text name, or none.
    :return: A key equal for the same person, ``None`` for nobody.
    """
    if membership_id is not None:
        return f"m:{membership_id}"
    return f"n:{name.strip().lower()}" if name else None


def _predecessors(
    db: Session,
    election: CommitteeElection,
    candidate: CommitteeElectionCandidate,
    start: date,
) -> list[CommitteeSeat]:
    """Finds the seats the new seat replaces.

    :param db: Database session.
    :param election: The election.
    :param candidate: The elected person.
    :param start: First day of the new term.
    :return: The seat named in the election; for an office of a single place its current seats
        whose term has ended (and by-election and acting seats); the seats the elected person
        holds at the same office whose term has ended.
    """
    found: dict[uuid.UUID, CommitteeSeat] = {}
    if election.seat_id is not None:
        seat = db.get(CommitteeSeat, election.seat_id)
        if seat is not None:
            found[seat.id] = seat
    if election.office_id is not None:
        office = db.get(CommitteeOffice, election.office_id)
        person = _person_key(candidate.membership_id, candidate.name)
        current = db.scalars(
            select(CommitteeSeat).where(
                CommitteeSeat.office_id == election.office_id,
                (CommitteeSeat.active_to.is_(None)) | (CommitteeSeat.active_to >= start),
            )
        )
        for seat in current:
            ended = seat.kind in (SeatKind.BY_ELECTION, SeatKind.ACTING) or (
                seat.elected_until is not None and seat.elected_until <= start
            )
            single_place = election.seat_id is None and office is not None and office.seats_max == 1
            same_person = _person_key(seat.membership_id, seat.name) == person
            if ended and (single_place or same_person):
                found[seat.id] = seat
    return list(found.values())


def adoption_problem(
    db: Session, election: CommitteeElection, meeting: CommitteeMeeting
) -> str | None:
    """Tells why a result cannot be taken over into the line-up yet.

    :param db: Database session.
    :param election: The election.
    :param meeting: Its meeting.
    :return: The reason in the language of the request (meeting not held, nobody elected, not
        accepted, no usable start of the term); ``None`` when ``adopt_election`` would work.
    """
    if meeting.status not in HELD_STATUSES:
        return _("Ein Wahlergebnis wird erst übernommen, wenn die Versammlung begonnen hat.")
    if elected_candidate(db, election) is None:
        return _("Es ist keine Person gewählt.")
    if election.accepted is not True:
        return _("Die gewählte Person hat die Wahl noch nicht angenommen.")
    start = election.term_starts_on or meeting.day
    if day_problem(start, historic=True):
        # The seats of the predecessors and the term count from it. The day of a meeting that was
        # held stays as it is (``meetings.update_meeting``), the start can still be entered.
        return _(
            "Die Amtszeit begänne am {day}, das Jahr stimmt nicht. Bitte trage bei der Wahl den "
            "Beginn der Amtszeit ein."
        ).format(day=format_day(start))
    return None


def adopt_election(db: Session, group: Group, election: CommitteeElection) -> CommitteeSeat:
    """Takes an accepted result over into the line-up of the offices.

    The elected person gets a seat of the office: kind ``elected`` (``by_election`` for a
    by-election), ``elected_on`` the day of the meeting, ``active_from`` the start of the term,
    ``elected_until`` from the term of the office (counted from the start of the term when the day
    of the meeting was stored with a wrong year). The seats of the predecessors
    (``_predecessors``) end the day before the start of the term. Idempotent: a result that was
    taken over gives its seat back and changes nothing, also after the minutes were reopened.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param election: The election, loaded with ``loading.election_in_group``.
    :return: The seat of the elected person.
    :raises CommitteeError: when the meeting was not held yet, nobody is elected, the elected
        person did not accept or the term would start in a year that cannot be meant.
    """
    meeting = lock_for_adoption(db, election)
    if election.adopted_seat_id is not None:
        seat = db.get(CommitteeSeat, election.adopted_seat_id)
        if seat is not None:
            return seat
    if election.adopted_at is not None and election.adopted_seat_id is None:
        raise CommitteeError(_("Das Ergebnis wurde übernommen, der Sitz wurde seitdem gelöscht."))
    problem = adoption_problem(db, election, meeting)
    if problem is not None:
        raise CommitteeError(problem)
    winner = elected_candidate(db, election)
    assert winner is not None  # adoption_problem names a missing winner
    office = db.get(CommitteeOffice, election.office_id) if election.office_id else None
    start = election.term_starts_on or meeting.day
    ended_on = start - timedelta(days=1)
    term_from = start if day_problem(meeting.day, historic=True) else meeting.day
    seat_kind = SeatKind.BY_ELECTION if election.by_election else SeatKind.ELECTED
    ended: list[str] = []
    # The day of the meeting is taken over, nobody enters it here
    with any_day():
        for old in _predecessors(db, election, winner, start):
            if old.active_from is not None and old.active_from > ended_on:
                continue
            if old.active_to is not None and old.active_to <= ended_on:
                continue
            end_seat(db, group, old, ended_on)
            ended.append(str(old.id))
        seat = create_seat(
            db,
            group,
            SeatValues(
                person=Person(winner.membership_id, winner.name),
                function=election.office_name,
                active_from=start,
                office_id=office.id if office else None,
                elected_on=meeting.day,
                elected_until=(
                    suggested_until(term_from, office.term_years)
                    if office is not None and seat_kind == SeatKind.ELECTED
                    else None
                ),
                kind=seat_kind,
            ),
        )
    election.adopted_seat_id = seat.id
    election.adopted_at = utc_now()
    db.flush()
    record_event(
        db,
        group_id=group.id,
        kind=ELECTION_KIND,
        object_id=election.id,
        event="adopted",
        data={"seat": str(seat.id), "ended": ended, "meeting": str(meeting.id)},
    )
    return seat


def lock_for_adoption(db: Session, election: CommitteeElection) -> CommitteeMeeting:
    """Locks the meeting, then the election, and reads both freshly.

    Two requests do not take it over twice, and a change of the result (``_lock_open_election``,
    same order: meeting before election) cannot slip in between.

    :param db: Database session.
    :param election: The election.
    :return: Its meeting.
    :raises RowGoneError: when the election or its meeting was deleted in the meantime.
    """
    lock_meeting(db, election.meeting_id)
    locked = lock_by_id(db, CommitteeElection, election.id)
    return db.get(CommitteeMeeting, locked.meeting_id)  # type: ignore[return-value]


# --- Change of the statute -------------------------------------------------------------------


def _checked_bylaw_change(
    db: Session, group: Group, decision: CommitteeDecision
) -> tuple[CommitteeMeeting, CommitteeBylawVersion]:
    """Checks that the decision can make its draft the adopted version.

    :param db: Database session.
    :param group: Group of the committee.
    :param decision: The decision, loaded with ``loading.decision_in_group``.
    :return: Its meeting and the draft (or the version the decision adopted before).
    :raises CommitteeError: when it is no change of the statute, was not accepted with the needed
        majority, the meeting was not held yet or the version is no draft.
    """
    meeting = db.get(CommitteeMeeting, decision.meeting_id)
    if decision.kind != DecisionKind.BYLAW_CHANGE or decision.bylaw_version_id is None:
        raise CommitteeError(_("Dieser Beschluss ist keine Satzungsänderung."))
    version = db.get(CommitteeBylawVersion, decision.bylaw_version_id)
    if version is None or version.group_id != group.id:
        raise CommitteeError(_("Dieser Entwurf wurde nicht gefunden."))
    if version.decision_id == decision.id and version.status != BylawStatus.DRAFT:
        return meeting, version  # type: ignore[return-value]
    if meeting is None or meeting.status not in HELD_STATUSES:
        raise coded(
            CommitteeError(
                _("Eine Satzungsänderung wird erst angenommen, wenn die Versammlung begonnen hat.")
            ),
            "conflict",
        )
    if decision.result != DecisionResult.ACCEPTED:
        raise coded(
            CommitteeError(_("Nur ein angenommener Beschluss ändert die Satzung.")), "conflict"
        )
    if decision.majority == Majority.SIMPLE:
        raise CommitteeError(_("Eine Satzungsänderung braucht mindestens eine 2/3-Mehrheit."))
    if decision.votes_yes is not None or decision.votes_no is not None:
        proposal = decide(
            decision.votes_yes, decision.votes_no, decision.votes_abstain, decision.majority, False
        )
        if proposal.result != DecisionResult.ACCEPTED:
            raise CommitteeError(_("Die Stimmen erreichen die nötige Mehrheit nicht."))
    bylaws.require_draft(version)
    if not bylaws.outline_of(db, version):
        raise coded(
            CommitteeError(_("Eine Fassung ohne Paragraphen kann nicht beschlossen werden.")),
            "conflict",
        )
    return meeting, version


def bylaw_adoption_problem(db: Session, group: Group, decision: CommitteeDecision) -> str | None:
    """Tells why a change of the statute cannot be adopted yet, for the page to show.

    :param db: Database session.
    :param group: Group of the committee.
    :param decision: The decision of the kind ``bylaw_change``.
    :return: The reason in the language of the request; ``None`` when ``adopt_bylaw_change`` would
        work (also for a decision that adopted its version already).
    """
    try:
        _checked_bylaw_change(db, group, decision)
    except CommitteeError as error:
        return str(error)
    return None


def adopt_bylaw_change(
    db: Session, group: Group, decision: CommitteeDecision
) -> CommitteeBylawVersion:
    """Makes the draft of an accepted change of the statute the adopted version.

    The decision has to be accepted with at least a two-thirds majority; when votes are entered
    they have to reach it (``quorum.decide``). The version is adopted on the day of the meeting
    by the general meeting, the decision is noted on it. Idempotent for a version this decision
    adopted already.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param decision: The decision, loaded with ``loading.decision_in_group``.
    :return: The adopted version.
    :raises LookupError: when the decision was deleted in the meantime.
    :raises CommitteeError: when it is no change of the statute, was not accepted with the needed
        majority, the meeting was not held yet or the version is no draft.
    """
    lock_and_reread(db, decision)
    lock_meeting(db, decision.meeting_id)
    meeting, version = _checked_bylaw_change(db, group, decision)
    if version.decision_id == decision.id and version.status != BylawStatus.DRAFT:
        return version
    adopted_by = (
        gettext("Mitgliederversammlung")
        if meeting.kind == MeetingKind.GENERAL_ASSEMBLY
        else gettext("Ausschuss")
    )
    # The day of the meeting is taken over, nobody enters it here
    with any_day():
        return bylaws.adopt_version(
            db, version, adopted_on=meeting.day, adopted_by=adopted_by, decision_id=decision.id
        )
