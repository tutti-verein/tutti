# SPDX-License-Identifier: AGPL-3.0-or-later
"""Rules for the decisions of a meeting (#592, #597).

A decision gets the next running number of its group in the year of the meeting (``2026-007``)
when the minutes are closed (``assign_numbers``, called by ``meetings.close_meeting``); until then
it has none. The year comes from the day of the meeting, not from the day it was typed in. The
numbers are taken under a lock on the group row, so two meetings closed at once get different,
consecutive numbers. A number stays with its decision, also when the minutes are reopened; a new
decision of a reopened meeting gets the next one on closing again. A later decision may replace
or revoke an earlier one (``replace_decision``); both point at each other (``replaced_by_id`` and
the reverse ``replaces_of``) and the earlier one stays readable. Decisions of a closed meeting
(``signing``, ``final``) are read-only; a decision of a confidential item is confidential with it
(``visibility.py``, ``list_decisions``). The decision book (``list_decisions``,
``decisions_csv``) searches by text, year, rubric and amount.
"""

import re
import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.groups.account_export import csv_bytes
from tutti.history.service import record_event
from tutti.i18n import _
from tutti.input_limits import check_count
from tutti.models import (
    BylawStatus,
    CommitteeBylawVersion,
    CommitteeDecision,
    CommitteeItem,
    CommitteeMeeting,
    CommitteeSection,
    DecisionKind,
    DecisionResult,
    Group,
    Majority,
)
from tutti.modules.ausschuss.common import (
    MAX_TEXT,
    CommitteeError,
    DecisionNumbered,
    changes_of,
    check_votes,
    deleted_flag,
    on_confidential_item,
    required_text,
    text_or_none,
    values_of,
    writable_meeting,
)
from tutti.modules.ausschuss.history import DECISION_FIELDS, DECISION_KIND
from tutti.modules.ausschuss.quorum import decide, quorum_of
from tutti.modules.ausschuss.visibility import decision_query, item_visible

# Largest amount the column holds (Numeric(12, 2))
MAX_AMOUNT = Decimal("9999999999.99")


@dataclass(frozen=True)
class CastingVote:
    """The deciding vote of the chair on a tie (#754).

    :param used: Whether the chair decided the tie.
    :param result: Result they decided for; needed when ``used``, cleared when not.
    """

    used: bool = False
    result: DecisionResult | None = None


@dataclass(frozen=True)
class DecisionAssembly:
    """What a decision of a general meeting is about (#755).

    :param kind: ``general``, ``discharge`` or ``bylaw_change``.
    :param discharge_body: Body that is discharged ("Vorstand"); only for ``discharge``.
    :param bylaw_version_id: Draft of the new version of the regulations; only for
        ``bylaw_change``.
    :param announced: Whether the invitation named the change; the invitation sets it
        (``assembly.publish``), it is also entered by hand.
    """

    kind: DecisionKind = DecisionKind.GENERAL
    discharge_body: str | None = None
    bylaw_version_id: uuid.UUID | None = None
    announced: bool = False


@dataclass(frozen=True)
class DecisionValues:
    """What is entered for a decision.

    :param text: The decision, short ("Kaufen!" is fine).
    :param result: Accepted or rejected.
    :param item_id: Agenda item of the same meeting it belongs to, or none.
    :param votes_yes: Votes in favour, none when no vote was counted.
    :param votes_no: Votes against.
    :param votes_abstain: Abstentions.
    :param amount: Amount in euros, if the decision is about money.
    :param condition: Condition the decision is tied to.
    :param majority: Majority the decision needed (#754); ``None`` keeps it, a new decision
        starts with the default majority of the rules of the meeting.
    :param casting_vote: Deciding vote of the chair; ``None`` keeps it, a new decision starts
        without one.
    :param assembly: Kind of the decision, discharge and change of the statute (#755); ``None``
        keeps them, a new decision is a ``general`` one.
    """

    text: str
    result: DecisionResult = DecisionResult.ACCEPTED
    item_id: uuid.UUID | None = None
    votes_yes: int | None = None
    votes_no: int | None = None
    votes_abstain: int | None = None
    amount: Decimal | None = None
    condition: str | None = None
    majority: Majority | None = None
    casting_vote: CastingVote | None = None
    assembly: DecisionAssembly | None = None


def _checked_assembly(
    db: Session, group_id: uuid.UUID, entered: DecisionAssembly
) -> DecisionAssembly:
    """Checks the kind of a decision and what belongs to it.

    :param db: Database session.
    :param group_id: Group of the decision.
    :param entered: Entered kind and details.
    :return: The details cleaned of what does not fit the kind.
    :raises CommitteeError: for a draft that is not one of the group or no draft any more, or a
        change of the statute without one.
    """
    body = text_or_none(entered.discharge_body, "discharge_body", _("Das Gremium"))
    version_id = entered.bylaw_version_id
    if entered.kind != DecisionKind.DISCHARGE:
        body = None
    if entered.kind != DecisionKind.BYLAW_CHANGE:
        version_id = None
    if entered.kind == DecisionKind.BYLAW_CHANGE and version_id is None:
        raise CommitteeError(
            _("Eine Satzungsänderung braucht den Entwurf der neuen Fassung."), "bylaw_version_id"
        )
    if version_id is not None:
        version = db.get(CommitteeBylawVersion, version_id)
        if version is None or version.group_id != group_id:
            raise CommitteeError(_("Dieser Entwurf wurde nicht gefunden."), "bylaw_version_id")
    return DecisionAssembly(entered.kind, body, version_id, entered.announced)


def _item_of_meeting(
    db: Session, meeting: CommitteeMeeting, item_id: uuid.UUID | None
) -> uuid.UUID | None:
    """Checks that an item belongs to the meeting.

    :param db: Database session.
    :param meeting: The meeting of the decision.
    :param item_id: Entered item, or none.
    :return: The item id.
    :raises CommitteeError: when the item is not on the agenda of this meeting.
    """
    if item_id is None:
        return None
    found = db.scalar(
        select(CommitteeItem.id)
        .join(CommitteeSection, CommitteeSection.id == CommitteeItem.section_id)
        .where(CommitteeItem.id == item_id, CommitteeSection.meeting_id == meeting.id)
    )
    if found is None:
        raise CommitteeError(_("Der Punkt gehört nicht zu dieser Sitzung."), "item")
    return found


def _apply_decision(
    db: Session, meeting: CommitteeMeeting, decision: CommitteeDecision, values: DecisionValues
) -> None:
    """Checks the values of a decision and writes them into it.

    :param db: Database session.
    :param meeting: The meeting.
    :param decision: The decision to fill.
    :param values: Entered values.
    :raises CommitteeError: when a value breaks a rule.
    """
    for field, votes in (
        ("votes_yes", values.votes_yes),
        ("votes_no", values.votes_no),
        ("votes_abstain", values.votes_abstain),
    ):
        check_votes(votes, field, getattr(decision, field))
    amount = values.amount
    if amount is not None:
        try:
            amount = Decimal(amount).quantize(Decimal("0.01"))
        except (InvalidOperation, ValueError) as error:
            raise CommitteeError(_("Der Betrag ist keine Zahl."), "amount") from error
        if abs(amount) > MAX_AMOUNT:
            raise CommitteeError(_("Der Betrag ist zu groß."), "amount")
    is_new = decision.majority is None
    counted_before = (
        decision.votes_yes,
        decision.votes_no,
        decision.votes_abstain,
        decision.majority,
    )
    decision.text = required_text(values.text, "text", _("Der Beschluss"), MAX_TEXT)
    decision.result = values.result
    decision.item_id = _item_of_meeting(db, meeting, values.item_id)
    decision.votes_yes = values.votes_yes
    decision.votes_no = values.votes_no
    decision.votes_abstain = values.votes_abstain
    decision.amount = amount
    decision.condition = text_or_none(values.condition, "condition", _("Die Bedingung"), MAX_TEXT)
    counted_after = (
        decision.votes_yes,
        decision.votes_no,
        decision.votes_abstain,
        values.majority if values.majority is not None else counted_before[3],
    )
    _apply_vote_rules(
        db, meeting, decision, values, recount=is_new or counted_before != counted_after
    )
    if values.assembly is not None:
        entered = _checked_assembly(db, meeting.group_id, values.assembly)
        if (
            entered.bylaw_version_id is not None
            and entered.bylaw_version_id != decision.bylaw_version_id
        ):
            _require_open_draft(db, entered.bylaw_version_id)
        decision.kind = entered.kind
        decision.discharge_body = entered.discharge_body
        decision.bylaw_version_id = entered.bylaw_version_id
        decision.announced = entered.announced
    elif is_new:
        decision.kind = DecisionKind.GENERAL
        decision.announced = False


def _apply_vote_rules(
    db: Session,
    meeting: CommitteeMeeting,
    decision: CommitteeDecision,
    values: DecisionValues,
    *,
    recount: bool,
) -> None:
    """Writes the majority, the deciding vote and the quorum of a decision (#754).

    The quorum is noted from the attendance at the time the vote is written: when the decision
    is new or its votes or majority change. Editing only the text or the amount of a decision
    keeps the mark, because the attendance may have changed since. It only marks the decision
    and never blocks it. Taken-over minutes (#603) leave it unknown: the line-up of today says
    nothing about a meeting long ago.

    The deciding vote of the chair has to fit the vote: a tie under a simple majority, rules
    that give the chair the deciding vote, and a result equal to what the chair decided.

    :param db: Database session.
    :param meeting: The meeting.
    :param decision: The decision to fill.
    :param values: Entered values.
    :param recount: Whether the quorum is counted again.
    :raises CommitteeError: for a deciding vote without a result or one that does not fit.
    """
    if values.majority is not None:
        decision.majority = values.majority
    elif decision.majority is None:
        decision.majority = meeting.default_majority
    vote = values.casting_vote
    if vote is not None:
        if vote.used and vote.result is None:
            raise CommitteeError(_("Der Stichentscheid braucht ein Ergebnis."), "casting_vote")
        decision.casting_vote_used = vote.used
        decision.casting_vote_for = vote.result if vote.used else None
    elif decision.casting_vote_used is None:
        decision.casting_vote_used = False
        decision.casting_vote_for = None
    if decision.casting_vote_used:
        _check_casting_vote(meeting, decision)
    if recount:
        decision.quorate_at_decision = None if meeting.imported else quorum_of(db, meeting).met


def _require_open_draft(db: Session, version_id: uuid.UUID) -> None:
    """Checks that the version a change of the statute points at is still a draft.

    :param db: Database session.
    :param version_id: The version.
    :raises CommitteeError: when it is adopted already.
    """
    version = db.get(CommitteeBylawVersion, version_id)
    if version is not None and version.status != BylawStatus.DRAFT:
        raise CommitteeError(
            _("Nur der Entwurf einer neuen Fassung kann beschlossen werden."), "bylaw_version_id"
        )


def _check_casting_vote(meeting: CommitteeMeeting, decision: CommitteeDecision) -> None:
    """Checks that the deciding vote of the chair fits the vote of the decision.

    :param meeting: The meeting; its rules say whether the chair has a deciding vote.
    :param decision: The decision with votes, majority, result and deciding vote filled in.
    :raises CommitteeError: when the rules give no deciding vote, the vote is no tie under a
        simple majority, or the result differs from what the chair decided.
    """
    if not meeting.casting_vote:
        raise CommitteeError(
            _("Die Regeln der Sitzung sehen keinen Stichentscheid vor."), "casting_vote"
        )
    proposal = decide(
        decision.votes_yes,
        decision.votes_no,
        decision.votes_abstain,
        decision.majority,
        meeting.casting_vote,
        decision.casting_vote_for,
    )
    if not (proposal.tie and proposal.casting_vote_used):
        raise CommitteeError(
            _("Der Stichentscheid ist nur bei Stimmengleichheit und einfacher Mehrheit möglich."),
            "casting_vote",
        )
    if decision.result != decision.casting_vote_for:
        raise CommitteeError(
            _("Das Ergebnis muss dem Stichentscheid der Leitung entsprechen."), "casting_vote"
        )


def decision_number(decision: CommitteeDecision) -> str | None:
    """Writes the number of a decision the way the decision book shows it.

    :param decision: The decision.
    :return: ``2026-007`` (year, running number with at least three digits); ``None`` while the
        minutes are open and the decision has no number yet.
    """
    if decision.number is None:
        return None
    return f"{decision.year}-{decision.number:03d}"


_OLD_NUMBER = re.compile(r"(\d{4})/(\d+)")


def normalised_number(written: str | None) -> str | None:
    """Brings a decision number of an old snapshot into the form of the decision book.

    Snapshots written before the form ``2026-007`` was settled hold ``2026/7``; the snapshot
    itself stays untouched (its checksum), the number is converted when it is delivered.

    :param written: The number as the snapshot holds it, or none.
    :return: ``2026-007`` for ``2026/7``; any other value unchanged.
    """
    if written is None:
        return None
    found = _OLD_NUMBER.fullmatch(written)
    if found is None:
        return written
    return f"{found.group(1)}-{int(found.group(2)):03d}"


def next_number(db: Session, group_id: uuid.UUID, year: int) -> int:
    """Finds the next running number of decisions in a year, under a lock on the group.

    The lock (``FOR NO KEY UPDATE``) lets other writers of the group go on but makes a second
    numbering wait until the first one has committed.

    :param db: Database session; the lock lasts until the caller commits.
    :param group_id: The group.
    :param year: Year of the meeting.
    :return: The highest number of the year plus one, 1 for the first.
    """
    db.execute(select(Group.id).where(Group.id == group_id).with_for_update(key_share=True))
    highest = db.scalar(
        select(func.max(CommitteeDecision.number)).where(
            CommitteeDecision.group_id == group_id, CommitteeDecision.year == year
        )
    )
    return (highest or 0) + 1


def assign_numbers(db: Session, meeting: CommitteeMeeting) -> list[CommitteeDecision]:
    """Numbers the decisions of a meeting that have no number yet; part of closing the minutes.

    The decisions are numbered in the order they were noted, after the highest number of their
    group in the year of the meeting. The lock on the group row makes two meetings that are
    closed at once take turns, so numbers are unique and consecutive. Each number is recorded in
    the history.

    :param db: Database session, the caller commits.
    :param meeting: The meeting that is closed.
    :return: The decisions that got a number now, in that order; empty when all had one.
    """
    pending = list(
        db.scalars(
            select(CommitteeDecision)
            .where(CommitteeDecision.meeting_id == meeting.id, CommitteeDecision.number.is_(None))
            .order_by(CommitteeDecision.created_at, CommitteeDecision.id)
        )
    )
    if not pending:
        return []
    year = meeting.day.year
    number = next_number(db, meeting.group_id, year)
    for decision in pending:
        decision.year = year
        decision.number = number
        number += 1
        db.flush()
        record_event(
            db,
            group_id=decision.group_id,
            kind=DECISION_KIND,
            object_id=decision.id,
            event="numbered",
            data={"number": decision_number(decision), "meeting": str(meeting.id)},
        )
    return pending


def create_decision(
    db: Session, group: Group, meeting: CommitteeMeeting, values: DecisionValues
) -> CommitteeDecision:
    """Notes a decision of a meeting; it is numbered when the minutes are closed.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param meeting: The meeting, loaded with ``loading.meeting_in_group``.
    :param values: Entered values.
    :return: The new decision, flushed, without a number.
    :raises MeetingLocked: when the minutes are closed.
    :raises CommitteeError: when a value breaks a rule.
    :raises LookupError: when the meeting belongs to another group.
    """
    if meeting.group_id != group.id:
        raise LookupError(meeting.id)
    meeting = writable_meeting(db, meeting.id)
    decision = CommitteeDecision(
        id=uuid.uuid4(), group_id=group.id, meeting_id=meeting.id, year=meeting.day.year
    )
    _apply_decision(db, meeting, decision, values)
    db.add(decision)
    db.flush()
    record_event(
        db,
        group_id=group.id,
        kind=DECISION_KIND,
        object_id=decision.id,
        event="created",
        data={**values_of(decision, DECISION_FIELDS), "meeting": str(meeting.id)},
    )
    return decision


def update_decision(
    db: Session, decision: CommitteeDecision, values: DecisionValues
) -> CommitteeDecision:
    """Changes a decision and records what changed; its number stays.

    :param db: Database session, the caller commits.
    :param decision: The decision, loaded with ``loading.decision_in_group``.
    :param values: Entered values.
    :return: The decision, flushed.
    :raises MeetingLocked: when the minutes are closed.
    :raises CommitteeError: when a value breaks a rule.
    """
    meeting = writable_meeting(db, decision.meeting_id)
    before = values_of(decision, DECISION_FIELDS)
    _apply_decision(db, meeting, decision, values)
    db.flush()
    changes = changes_of(before, values_of(decision, DECISION_FIELDS))
    if changes:
        record_event(
            db,
            group_id=decision.group_id,
            kind=DECISION_KIND,
            object_id=decision.id,
            event="updated",
            data={"changes": changes, "meeting": str(meeting.id)},
        )
    return decision


def _replaces_itself(
    db: Session, decision: CommitteeDecision, replaced_by: CommitteeDecision
) -> bool:
    """Tells whether the replacing decision is itself replaced by the earlier one, directly or not.

    :param db: Database session.
    :param decision: The decision that is to be replaced.
    :param replaced_by: The decision that is to replace it.
    :return: ``True`` when following ``replaced_by_id`` from the replacing decision leads back.
    """
    seen: set[uuid.UUID] = set()
    current: CommitteeDecision | None = replaced_by
    while current is not None and current.id not in seen:
        if current.id == decision.id:
            return True
        seen.add(current.id)
        current = (
            db.get(CommitteeDecision, current.replaced_by_id) if current.replaced_by_id else None
        )
    return False


def replace_decision(
    db: Session, decision: CommitteeDecision, replaced_by: CommitteeDecision | None
) -> CommitteeDecision:
    """Marks a decision as replaced (or revoked) by a later one, or takes the mark away.

    A replaced decision stays readable. The replacing decision may be of a later meeting, which
    is not touched, so a decision of a closed meeting can still be replaced. The replacing
    decision finds the earlier ones with ``replaces_of``.

    :param db: Database session, the caller commits.
    :param decision: The decision that is replaced.
    :param replaced_by: The replacing decision of the same group, ``None`` to clear.
    :return: The decision, flushed.
    :raises CommitteeError: when a decision would replace itself, directly or in a circle, or the
        groups differ.
    """
    if replaced_by is not None and (
        replaced_by.id == decision.id
        or replaced_by.group_id != decision.group_id
        or _replaces_itself(db, decision, replaced_by)
    ):
        raise CommitteeError(_("Dieser Beschluss kann nicht ersetzt werden."), "replaced_by")
    old = decision.replaced_by_id
    decision.replaced_by_id = replaced_by.id if replaced_by else None
    db.flush()
    if old != decision.replaced_by_id:
        record_event(
            db,
            group_id=decision.group_id,
            kind=DECISION_KIND,
            object_id=decision.id,
            event="replaced",
            data={
                "replaced_by": [old, decision.replaced_by_id],
                "meeting": str(decision.meeting_id),
            },
        )
    return decision


def delete_decision(db: Session, decision: CommitteeDecision) -> None:
    """Deletes a decision.

    :param db: Database session, the caller commits.
    :param decision: The decision.
    :raises MeetingLocked: when the minutes are closed.
    :raises DecisionNumbered: when the decision has a number; it is never deleted then, because
        its number is part of the decision book and the next number is the highest plus one
        (revoke or replace it instead).
    """
    meeting = writable_meeting(db, decision.meeting_id)
    if decision.number is not None:
        raise DecisionNumbered
    record_event(
        db,
        group_id=decision.group_id,
        kind=DECISION_KIND,
        object_id=decision.id,
        event="deleted",
        data={
            "number": decision_number(decision),
            "meeting": str(meeting.id),
            **deleted_flag(on_confidential_item(db, decision.item_id)),
        },
    )
    db.delete(decision)
    db.flush()


def replaces_of(
    db: Session, decisions: Sequence[CommitteeDecision]
) -> dict[uuid.UUID, list[CommitteeDecision]]:
    """Finds the earlier decisions each given one replaces (the reverse of ``replaced_by_id``).

    :param db: Database session.
    :param decisions: The replacing decisions.
    :return: The replaced decisions by id of the replacing one, by year and number; a decision
        that replaces nothing is missing. Confidential ones are not filtered here, for a reader
        there is ``visible_links``.
    """
    ids = [decision.id for decision in decisions]
    found: dict[uuid.UUID, list[CommitteeDecision]] = {}
    if not ids:
        return found
    rows = db.scalars(
        select(CommitteeDecision)
        .where(CommitteeDecision.replaced_by_id.in_(ids))
        .order_by(
            CommitteeDecision.year,
            CommitteeDecision.number.is_(None),
            CommitteeDecision.number,
            CommitteeDecision.created_at,
            CommitteeDecision.id,
        )
    )
    for row in rows:
        found.setdefault(row.replaced_by_id, []).append(row)  # type: ignore[arg-type]
    return found


def set_replaced(
    db: Session,
    decision: CommitteeDecision,
    earlier: Sequence[CommitteeDecision],
    *,
    can_confidential: bool,
    selectable: Collection[uuid.UUID] | None = None,
) -> CommitteeDecision:
    """Makes a decision replace exactly the given earlier decisions the caller could choose.

    Decisions it replaced before, that the caller could choose and that are not listed any more
    are released, new ones are marked as replaced by it. Links the caller could not choose stay:
    a confidential decision without the right, or one the dialog did not offer.

    :param db: Database session, the caller commits.
    :param decision: The replacing decision.
    :param earlier: The decisions it replaces, of the same group.
    :param can_confidential: Whether the caller holds the right for confidential items.
    :param selectable: Ids the caller could choose from (the candidates of the dialog), ``None``
        when every visible decision can be chosen.
    :return: The decision, flushed.
    :raises CommitteeError: when one of them is the decision itself or would make a circle, or
        there are too many.
    """
    wanted = {each.id: each for each in earlier}
    before = replaces_of(db, [decision]).get(decision.id, [])
    check_count("replaces", len(wanted), stored=len(before), refuse=CommitteeError)
    for each in before:
        if each.id in wanted:
            continue
        if visible_decision(db, each.id, can_confidential) is None:
            continue
        if selectable is not None and each.id not in selectable:
            continue
        replace_decision(db, each, None)
    for each in wanted.values():
        replace_decision(db, each, decision)
    return decision


@dataclass(frozen=True)
class DecisionRow:
    """A decision of the decision book with what the list needs besides it.

    :param decision: The decision.
    :param meeting_day: Day of its meeting.
    :param rubric_id: Rubric of the section of its item, none without an item or rubric.
    :param rubric_name: Name of the section as the minutes show it.
    :param item_title: Title of its item.
    """

    decision: CommitteeDecision
    meeting_day: date
    rubric_id: uuid.UUID | None
    rubric_name: str | None
    item_title: str | None


def _like_pattern(text: str) -> str:
    """Builds a ``LIKE`` pattern that finds the text anywhere, with ``%`` and ``_`` taken literally.

    :param text: Entered search text.
    :return: The pattern, to be used with ``escape="\\\\"``.
    """
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def list_decisions(
    db: Session,
    group: Group,
    can_confidential: bool,
    *,
    query: str | None = None,
    year: int | None = None,
    rubric_id: uuid.UUID | None = None,
    amount_min: Decimal | None = None,
    amount_max: Decimal | None = None,
    meeting_id: uuid.UUID | None = None,
    numbered_only: bool = False,
    limit: int | None = None,
) -> list[DecisionRow]:
    """Searches the decisions of a group, the decision book.

    The decisions of confidential items are left out for a reader without the right, here and so
    in every list, count and export that builds on this function.

    :param db: Database session.
    :param group: The group.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :param query: Text to find in the decision or its condition, upper and lower case alike.
    :param year: Only decisions of this year.
    :param rubric_id: Only decisions whose item is in a section of this rubric.
    :param amount_min: Only decisions with an amount of at least this.
    :param amount_max: Only decisions with an amount of at most this.
    :param meeting_id: Only decisions of this meeting.
    :param numbered_only: Only decisions of closed minutes, which have a number.
    :param limit: Only so many of the first ones; the database cuts, the rest is never loaded.
    :return: The newest first: by year and number descending, decisions without a number (open
        minutes) before them, by day of the meeting.
    """
    statement = (
        decision_query(group, can_confidential)
        .join(CommitteeMeeting, CommitteeMeeting.id == CommitteeDecision.meeting_id)
        .outerjoin(CommitteeSection, CommitteeSection.id == CommitteeItem.section_id)
        .add_columns(
            CommitteeMeeting.day,
            CommitteeSection.rubric_id,
            CommitteeSection.name,
            CommitteeItem.title,
        )
    )
    text = (query or "").strip()
    if text:
        pattern = _like_pattern(text)
        statement = statement.where(
            CommitteeDecision.text.ilike(pattern, escape="\\")
            | CommitteeDecision.condition.ilike(pattern, escape="\\")
        )
    if year is not None:
        statement = statement.where(CommitteeDecision.year == year)
    if rubric_id is not None:
        statement = statement.where(CommitteeSection.rubric_id == rubric_id)
    if amount_min is not None:
        statement = statement.where(CommitteeDecision.amount >= amount_min)
    if amount_max is not None:
        statement = statement.where(CommitteeDecision.amount <= amount_max)
    if meeting_id is not None:
        statement = statement.where(CommitteeDecision.meeting_id == meeting_id)
    if numbered_only:
        statement = statement.where(CommitteeDecision.number.is_not(None))
    statement = statement.order_by(
        CommitteeDecision.number.is_(None).desc(),
        CommitteeDecision.year.desc(),
        CommitteeDecision.number.desc(),
        CommitteeMeeting.day.desc(),
        CommitteeDecision.created_at.desc(),
        CommitteeDecision.id,
    )
    if limit is not None:
        statement = statement.limit(limit)
    return [DecisionRow(*row) for row in db.execute(statement).all()]


def _german_amount(amount: Decimal | None) -> str:
    """Writes an amount the way a German spreadsheet reads it.

    :param amount: Amount in euros or none.
    :return: ``1234,50``, empty for none.
    """
    return "" if amount is None else f"{amount:.2f}".replace(".", ",")


def visible_decisions_by_id(
    db: Session, decision_ids: Collection[uuid.UUID], can_confidential: bool
) -> dict[uuid.UUID, CommitteeDecision]:
    """Loads decisions that others point at with one query, without those the reader may not see.

    :param db: Database session.
    :param decision_ids: The decisions; none is fine and asks nothing.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: The decisions by id; a missing one and one of a confidential item the reader may not
        see are left out alike (a link must not tell that it exists).
    """
    if not decision_ids:
        return {}
    rows = db.scalars(
        select(CommitteeDecision)
        .outerjoin(CommitteeItem, CommitteeItem.id == CommitteeDecision.item_id)
        .where(CommitteeDecision.id.in_(decision_ids), item_visible(can_confidential))
    )
    return {row.id: row for row in rows}


def visible_decision(
    db: Session, decision_id: uuid.UUID | None, can_confidential: bool
) -> CommitteeDecision | None:
    """Loads a decision that another one points at, unless the reader may not see it.

    For one decision; a list takes ``visible_links`` or ``visible_decisions_by_id``.

    :param db: Database session.
    :param decision_id: The decision, or none.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: The decision; ``None`` for none, a missing one or one of a confidential item the
        reader may not see (a link must not tell that it exists).
    """
    if decision_id is None:
        return None
    return visible_decisions_by_id(db, {decision_id}, can_confidential).get(decision_id)


@dataclass(frozen=True)
class DecisionLinks:
    """What a decision replaces and what replaces it, as far as the reader may see it.

    :param replaced_by: The later decision that replaces or revokes it, or none.
    :param replaces: The earlier decisions it replaces or revokes, by year and number.
    """

    replaced_by: CommitteeDecision | None
    replaces: list[CommitteeDecision]


def visible_links(
    db: Session, decisions: Sequence[CommitteeDecision], can_confidential: bool
) -> dict[uuid.UUID, DecisionLinks]:
    """Finds the links of the decisions of a list, with two queries however many there are (#1262).

    :param db: Database session.
    :param decisions: The decisions of the list.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: The links by id of the decision, an entry for each; links to decisions of
        confidential items are left out for a reader without the right.
    """
    earlier = replaces_of(db, decisions)
    linked = {each.replaced_by_id for each in decisions if each.replaced_by_id is not None}
    linked.update(each.id for replaced in earlier.values() for each in replaced)
    visible = visible_decisions_by_id(db, linked, can_confidential)
    return {
        decision.id: DecisionLinks(
            replaced_by=visible.get(decision.replaced_by_id),
            replaces=[each for each in earlier.get(decision.id, []) if each.id in visible],
        )
        for decision in decisions
    }


def decisions_csv(rows: Sequence[DecisionRow], db: Session, can_confidential: bool) -> bytes:
    """Writes decisions as CSV for the decision book (semicolon, UTF-8 with BOM).

    The caller passes what ``list_decisions`` found, so the file holds exactly what the reader
    may see; cells a spreadsheet would run as a formula start with a quote.

    :param rows: The decisions to write.
    :param db: Database session, to look up the number of the replacing decision.
    :param can_confidential: Whether the reader holds the right for confidential items; the
        replacing decision of a confidential item stays unnamed without it.
    :return: The file content.
    """
    header = [
        _("Nummer"),
        _("Datum der Sitzung"),
        _("Rubrik"),
        _("Beschluss"),
        _("Ergebnis"),
        _("Ja-Stimmen"),
        _("Nein-Stimmen"),
        _("Enthaltungen"),
        _("Betrag"),
        _("Bedingung"),
        _("Ersetzt durch"),
    ]
    result_labels = {
        DecisionResult.ACCEPTED: _("Angenommen"),
        DecisionResult.REJECTED: _("Abgelehnt"),
    }
    unnumbered = _("(noch ohne Nummer)")
    later = {row.decision.replaced_by_id for row in rows if row.decision.replaced_by_id is not None}
    visible = visible_decisions_by_id(db, later, can_confidential)
    lines = []
    for row in rows:
        decision = row.decision
        replacing = visible.get(decision.replaced_by_id)
        lines.append(
            [
                decision_number(decision) or "",
                row.meeting_day.strftime("%d.%m.%Y"),
                row.rubric_name or "",
                decision.text,
                result_labels[decision.result],
                "" if decision.votes_yes is None else decision.votes_yes,
                "" if decision.votes_no is None else decision.votes_no,
                "" if decision.votes_abstain is None else decision.votes_abstain,
                _german_amount(decision.amount),
                decision.condition or "",
                (decision_number(replacing) or unnumbered) if replacing is not None else "",
            ]
        )
    return csv_bytes(lines, header)
