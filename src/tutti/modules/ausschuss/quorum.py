# SPDX-License-Identifier: AGPL-3.0-or-later
"""Quorum, majorities and the chair of a meeting after the rules of the regulations (#754).

``Rules`` are what a template says ("mindestens die Hälfte der Mitglieder", online counts, simple
majority, deciding vote of the chair, chair from the offices, lines to sign) and what a meeting
copies when it is made: ``apply_rules`` writes them, so a later change of the template leaves
old meetings as they were. ``meetings.update_rules`` changes the copy of a planned meeting (#1449).
``quorum_of`` counts the members of the committee and who of them is there; ``suggested_chair``
names the chair who is present; ``decide`` proposes the result of a vote. Nothing here blocks
anything: a decision without a quorum stays possible and is only marked.

Members of the committee are the people holding a seat on the day of the meeting at an office that
belongs to the committee (``CommitteeOffice.in_committee``), each person once, whatever number of
offices. A group without offices has no such distinction: then every seat of the line-up counts.
Once offices exist, a seat without an office does not (the regulations name who is a member).
Present are members with the attendance ``present``, and ``online`` when ``online_counts``; guests,
excused and absent people and non-members do not count. The quorum is met with at least
``members * numerator / denominator`` people, rounded up (``>=``: half of twelve is six). The mode
``any`` is always met. A general meeting (#755, ``MeetingKind.GENERAL_ASSEMBLY``) has no line-up:
it counts the people entitled to vote who were there as a number (``voters_present``), and with the
mode ``any`` of its template it is always quorate.
"""

import uuid
from dataclasses import dataclass, replace
from datetime import date
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from tutti.i18n import N_, _, _l
from tutti.models import (
    AttendanceStatus,
    CommitteeAttendance,
    CommitteeMeeting,
    CommitteeOffice,
    CommitteeSeat,
    CommitteeTemplate,
    DecisionResult,
    Majority,
    MeetingKind,
    QuorumMode,
    SignatureRole,
)
from tutti.modules.ausschuss.common import CommitteeError, Person

# Roles of the lines to sign by default: who chairs and who keeps the minutes
DEFAULT_SIGNATURE_LINES: tuple[str, ...] = (SignatureRole.CHAIR.value, SignatureRole.MINUTES.value)
# German label of every majority by its value, for the PDF (the pages label it in the template)
MAJORITY_LABELS: dict[str, Any] = {
    Majority.SIMPLE.value: _l("Einfache Mehrheit"),
    Majority.TWO_THIRDS.value: _l("2/3-Mehrheit"),
    Majority.THREE_QUARTERS.value: _l("3/4-Mehrheit"),
}
# Label of a line to sign by the role (``SignatureRole``), marked now and translated when drawn
SIGNATURE_ROLE_LABELS = {
    "chair": N_("Sitzungsleitung"),
    "minutes": N_("Protokollführung"),
    "other": N_("Weitere Unterschrift"),
}
# Largest denominator of the quorum, as the CHECK of the tables
MAX_DENOMINATOR = 100
# Most lines to sign, far more than any minutes carry
MAX_SIGNATURE_LINES = 6
# The share of the valid votes a majority needs, as (numerator, denominator); the simple majority
# is "more yes than no" and has no share
_SHARES: dict[Majority, tuple[int, int]] = {
    Majority.TWO_THIRDS: (2, 3),
    Majority.THREE_QUARTERS: (3, 4),
}


@dataclass(frozen=True)
class Rules:
    """The rules of procedure of a template or a meeting.

    :param quorum_mode: ``share`` asks for a share of the members, ``any`` for nobody in
        particular.
    :param quorum_numerator: Numerator of the share (default 1).
    :param quorum_denominator: Denominator of the share (default 2: half).
    :param online_counts: Whether people taking part online count as present.
    :param default_majority: Majority a new decision starts with.
    :param casting_vote: Whether the chair decides a tie.
    :param chair_from_offices: Whether the chair of the offices is suggested as chair.
    :param signature_lines: Roles of the lines to sign under the minutes (``SignatureRole``).
    """

    quorum_mode: QuorumMode = QuorumMode.SHARE
    quorum_numerator: int = 1
    quorum_denominator: int = 2
    online_counts: bool = True
    default_majority: Majority = Majority.SIMPLE
    casting_vote: bool = False
    chair_from_offices: bool = False
    signature_lines: tuple[str, ...] = DEFAULT_SIGNATURE_LINES


# Names of the rule fields, in order, for copying and for the history
RULE_FIELDS: tuple[str, ...] = tuple(Rules.__dataclass_fields__)


def rules_of(source: Any) -> Rules:
    """Reads the rules of a template or a meeting.

    :param source: ``CommitteeTemplate`` or ``CommitteeMeeting``.
    :return: Its rules.
    """
    return Rules(
        quorum_mode=source.quorum_mode,
        quorum_numerator=source.quorum_numerator,
        quorum_denominator=source.quorum_denominator,
        online_counts=source.online_counts,
        default_majority=source.default_majority,
        casting_vote=source.casting_vote,
        chair_from_offices=source.chair_from_offices,
        signature_lines=tuple(source.signature_lines or ()),
    )


def rules_for(kind: MeetingKind, rules: Rules) -> Rules:
    """Fits rules to the kind of a meeting: a general meeting asks for no share of the members.

    :param kind: Kind of the meeting that takes the rules over.
    :param rules: Rules of the template or the meeting they come from.
    :return: The rules, with the mode ``any`` for a general meeting (``require_open_quorum``).
    """
    if kind == MeetingKind.GENERAL_ASSEMBLY:
        return replace(rules, quorum_mode=QuorumMode.ANY)
    return rules


def rules_from_template(meeting: CommitteeMeeting, template: CommitteeTemplate) -> Rules:
    """Reads the rules of a template as a meeting takes them over later (#1449).

    :param meeting: The meeting.
    :param template: Its template.
    :return: The rules fitted to the kind of the meeting. With the mode ``any`` the share has no
        effect, then the meeting keeps its own, so nothing without a meaning counts as a change.
    """
    rules = rules_for(meeting.kind, rules_of(template))
    if rules.quorum_mode != QuorumMode.ANY:
        return rules
    return replace(
        rules,
        quorum_numerator=meeting.quorum_numerator,
        quorum_denominator=meeting.quorum_denominator,
    )


def recorded_rules(source: Any) -> dict[str, Any]:
    """Reads the rules of a template or a meeting as the history compares them.

    The share of the quorum is one entry ``1/2``, so a change reads "1/2 → 2/3" even when only
    the numerator or only the denominator changed.

    :param source: ``CommitteeTemplate`` or ``CommitteeMeeting``.
    :return: Values by the names of ``history.RULE_LABELS``.
    """
    values = {name: getattr(source, name) for name in RULE_FIELDS}
    share = f"{values.pop('quorum_numerator')}/{values.pop('quorum_denominator')}"
    return {**values, "quorum_share": share}


def apply_rules(target: Any, rules: Rules) -> None:
    """Writes rules into a template or a meeting; the caller has checked them.

    :param target: ``CommitteeTemplate`` or ``CommitteeMeeting``.
    :param rules: The rules.
    """
    for name in RULE_FIELDS:
        value = getattr(rules, name)
        setattr(target, name, list(value) if name == "signature_lines" else value)


def checked_rules(rules: Rules) -> Rules:
    """Checks entered rules and cleans the lines to sign.

    :param rules: Entered rules.
    :return: The rules with every role once, in the order entered.
    :raises CommitteeError: for a share that is not between 1/100 and 1, or an unknown role.
    """
    if not 1 <= rules.quorum_numerator <= rules.quorum_denominator <= MAX_DENOMINATOR:
        raise CommitteeError(
            _("Der Anteil für die Beschlussfähigkeit muss zwischen 1/100 und 1 liegen."),
            "quorum_numerator",
        )
    roles = {role.value for role in SignatureRole}
    lines: list[str] = []
    for line in rules.signature_lines:
        if line not in roles:
            raise CommitteeError(_("Diese Unterschriftszeile ist unbekannt."), "signature_lines")
        if line not in lines:
            lines.append(line)
    if len(lines) > MAX_SIGNATURE_LINES:
        raise CommitteeError(
            _("Höchstens {limit} Unterschriftszeilen sind möglich.").format(
                limit=MAX_SIGNATURE_LINES
            ),
            "signature_lines",
        )
    return Rules(**{**rules.__dict__, "signature_lines": tuple(lines)})


def require_open_quorum(kind: MeetingKind, rules: Rules) -> None:
    """Refuses a share of the members for a general meeting.

    A general meeting counts no line-up, so Tutti derives no "needed" number from the head count
    the minute taker enters; whether a general meeting is quorate is the statute's business.

    :param kind: Kind of the template or meeting.
    :param rules: Its rules.
    :raises CommitteeError: for a general meeting with the mode ``share``.
    """
    if kind == MeetingKind.GENERAL_ASSEMBLY and rules.quorum_mode != QuorumMode.ANY:
        raise CommitteeError(
            _(
                "Für eine Mitgliederversammlung gilt „ohne Rücksicht auf die Zahl“. "
                "Tutti rechnet keinen Anteil der Anwesenden aus."
            ),
            "quorum_mode",
        )


def person_key(membership_id: uuid.UUID | str | None, name: str | None) -> str | None:
    """Tells which person an entry belongs to, a member or a free-text name.

    :param membership_id: Membership of the group.
    :param name: Free-text name.
    :return: A key equal for all entries of one person, ``None`` for an entry without a person.
    """
    if membership_id is not None:
        return f"m:{membership_id}"
    if name:
        return f"n:{name.strip().lower()}"
    return None


@dataclass(frozen=True)
class Quorum:
    """Whether the committee is quorate in a meeting.

    :param mode: ``share`` or ``any``.
    :param members: Members of the committee on the day of the meeting.
    :param present: Members who are there (online ones when the rules count them).
    :param required: Fewest present members for a quorum; 0 in the mode ``any``.
    :param met: Whether the quorum is met.
    """

    mode: QuorumMode
    members: int
    present: int
    required: int
    met: bool


def seats_on_day(db: Session, meeting: CommitteeMeeting) -> list[tuple[CommitteeSeat, bool, int]]:
    """Lists the seats that count as membership of the committee on the day of the meeting.

    :param db: Database session.
    :param meeting: The meeting.
    :return: ``(seat, office is chair, order of the office)`` per seat, see ``committee_seats``.
    """
    return committee_seats(db, meeting.group_id, meeting.day)


def committee_seats(
    db: Session, group_id: uuid.UUID, day: date
) -> list[tuple[CommitteeSeat, bool, int]]:
    """Lists the seats that count as membership of the committee on a day.

    :param db: Database session.
    :param group_id: Group of the committee.
    :param day: The day asked for.
    :return: ``(seat, office is chair, order of the office)`` per seat; every seat of a group
        without offices, otherwise the seats at offices that belong to the committee.
    """
    has_offices = (
        db.scalar(
            select(func.count())
            .select_from(CommitteeOffice)
            .where(CommitteeOffice.group_id == group_id)
        )
        or 0
    ) > 0
    query = (
        select(CommitteeSeat, CommitteeOffice.is_chair, CommitteeOffice.position)
        .outerjoin(CommitteeOffice, CommitteeOffice.id == CommitteeSeat.office_id)
        .where(
            CommitteeSeat.group_id == group_id,
            or_(CommitteeSeat.active_from.is_(None), CommitteeSeat.active_from <= day),
            or_(CommitteeSeat.active_to.is_(None), CommitteeSeat.active_to >= day),
        )
        .order_by(
            CommitteeOffice.position,
            CommitteeSeat.position,
            CommitteeSeat.created_at,
            CommitteeSeat.id,
        )
    )
    if has_offices:
        query = query.where(CommitteeOffice.in_committee.is_(True))
    return [
        (seat, bool(is_chair), order if order is not None else 0)
        for seat, is_chair, order in db.execute(query).tuples()
    ]


def _present_keys(db: Session, meeting: CommitteeMeeting, online_counts: bool) -> set[str]:
    """Collects the people who are there.

    :param db: Database session.
    :param meeting: The meeting.
    :param online_counts: Whether ``online`` counts as present.
    :return: Person keys of everyone whose attendance counts.
    """
    counted = [AttendanceStatus.PRESENT]
    if online_counts:
        counted.append(AttendanceStatus.ONLINE)
    keys = {
        person_key(entry.membership_id, entry.name)
        for entry in db.scalars(
            select(CommitteeAttendance).where(
                CommitteeAttendance.meeting_id == meeting.id,
                CommitteeAttendance.status.in_(counted),
            )
        )
    }
    keys.discard(None)
    return {key for key in keys if key is not None}


def required_for(members: int, rules: Rules) -> int:
    """Computes how many members have to be there.

    :param members: Number of members of the committee.
    :param rules: The rules.
    :return: 0 in the mode ``any``, else the share of the members rounded up, at least 1 (with
        nobody in the committee nobody can form a quorum).
    """
    if rules.quorum_mode == QuorumMode.ANY:
        return 0
    share = -(-members * rules.quorum_numerator // rules.quorum_denominator)
    return max(share, 1)


def quorum_of(db: Session, meeting: CommitteeMeeting, rules: Rules | None = None) -> Quorum:
    """Counts the members and who of them is there, live from the line-up and the attendance.

    :param db: Database session.
    :param meeting: The meeting.
    :param rules: Rules to apply; left out, the ones of the meeting.
    :return: The quorum. Closed minutes keep theirs in the snapshot (``snapshot.build_snapshot``).
    """
    rules = rules or rules_of(meeting)
    if meeting.kind == MeetingKind.GENERAL_ASSEMBLY:
        # A general meeting counts heads, not a line-up, and says nothing about a number that is
        # "needed": the statute decides that, so the mode is always ``any`` here (#755)
        counted = meeting.voters_present or 0
        return Quorum(mode=QuorumMode.ANY, members=counted, present=counted, required=0, met=True)
    members = {
        key
        for seat, _chair, _order in seats_on_day(db, meeting)
        if (key := person_key(seat.membership_id, seat.name)) is not None
    }
    present = members & _present_keys(db, meeting, rules.online_counts)
    required = required_for(len(members), rules)
    return Quorum(
        mode=rules.quorum_mode,
        members=len(members),
        present=len(present),
        required=required,
        met=len(present) >= required,
    )


@dataclass(frozen=True)
class ChairSuggestion:
    """Who may chair the meeting after the offices.

    :param person: The chair who is there; ``None`` when nobody is suggested.
    :param office: Name of their office ("1. Vorsitz").
    :param hint: German hint when nobody is suggested although the rules ask for it.
    """

    person: Person | None
    office: str | None = None
    hint: str | None = None


def suggested_chair(
    db: Session, meeting: CommitteeMeeting, rules: Rules | None = None
) -> ChairSuggestion:
    """Suggests the chair: the first present holder of a chair office, in the order of the offices.

    :param db: Database session.
    :param meeting: The meeting.
    :param rules: Rules to apply; left out, the ones of the meeting.
    :return: The suggestion. Without ``chair_from_offices`` nobody and no hint (the people there
        pick the chair); with it and nobody there a hint says so.
    """
    rules = rules or rules_of(meeting)
    if not rules.chair_from_offices:
        return ChairSuggestion(None)
    chairs = [(seat, order) for seat, is_chair, order in seats_on_day(db, meeting) if is_chair]
    if not chairs:
        return ChairSuggestion(None, hint=_("In den Ämtern ist kein Vorsitz eingetragen."))
    present = _present_keys(db, meeting, rules.online_counts)
    for seat, _order in chairs:
        if person_key(seat.membership_id, seat.name) not in present:
            continue
        office = db.get(CommitteeOffice, seat.office_id) if seat.office_id else None
        return ChairSuggestion(
            Person(membership_id=seat.membership_id, name=seat.name),
            office=office.name if office else None,
        )
    return ChairSuggestion(
        None, hint=_("Kein Vorsitz ist anwesend. Die Anwesenden bestimmen die Leitung.")
    )


@dataclass(frozen=True)
class Proposal:
    """What a vote suggests.

    :param result: ``accepted`` or ``rejected``; ``None`` while a tie waits for the deciding vote
        of the chair.
    :param tie: Whether yes and no are equal under a simple majority.
    :param casting_vote_used: Whether the result came from the deciding vote of the chair.
    """

    result: DecisionResult | None
    tie: bool = False
    casting_vote_used: bool = False


def decide(
    yes: int | None,
    no: int | None,
    abstain: int | None,
    majority: Majority,
    casting_vote: bool,
    chair_vote: DecisionResult | None = None,
) -> Proposal:
    """Proposes the result of a vote after the majority.

    Abstentions are not valid votes and count for nothing; ``abstain`` is only part of the
    signature. The simple majority needs more yes than no. 2/3 and 3/4 need at least that share of
    the valid votes (8 yes and 5 no are 8/13 and fail 2/3). A tie under a simple majority goes to
    the chair when the rules give them the deciding vote, else it is rejected. Without a single
    valid vote nothing is accepted.

    :param yes: Votes in favour (``None`` counts as 0).
    :param no: Votes against (``None`` counts as 0).
    :param abstain: Abstentions, never counted.
    :param majority: The majority the decision needs.
    :param casting_vote: Whether the chair decides a tie.
    :param chair_vote: What the chair decides on a tie, ``None`` while they have not.
    :return: The proposal.
    """
    del abstain
    yes_votes, no_votes = max(yes or 0, 0), max(no or 0, 0)
    valid = yes_votes + no_votes
    if valid == 0:
        return Proposal(DecisionResult.REJECTED)
    if majority != Majority.SIMPLE:
        numerator, denominator = _SHARES[majority]
        accepted = yes_votes * denominator >= numerator * valid
        return Proposal(DecisionResult.ACCEPTED if accepted else DecisionResult.REJECTED)
    if yes_votes != no_votes:
        return Proposal(
            DecisionResult.ACCEPTED if yes_votes > no_votes else DecisionResult.REJECTED
        )
    if not casting_vote:
        return Proposal(DecisionResult.REJECTED, tie=True)
    return Proposal(chair_vote, tie=True, casting_vote_used=chair_vote is not None)


def quorum_entry(quorum: Quorum) -> dict[str, Any]:
    """Describes a quorum as JSON, for the snapshot and the answers of the API.

    :param quorum: The quorum.
    :return: ``mode``, ``members``, ``present``, ``required`` and ``met``.
    """
    return {
        "mode": quorum.mode.value,
        "members": quorum.members,
        "present": quorum.present,
        "required": quorum.required,
        "met": quorum.met,
    }
