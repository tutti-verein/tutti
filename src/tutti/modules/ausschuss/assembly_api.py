# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for preparing and recording a general meeting (#755).

Below ``/api/v1/g/{slug}/committee``: the template on request (``ausschuss.vorlagen``), the
timeline with warnings, the results of the elections of a meeting (create, change, delete,
``prepare``, ``adopt``) and adopting an accepted change of the statute. Reading needs
``ausschuss.lesen`` (the registry checks it), writing ``ausschuss.schreiben``; taking over an
election needs the line-up right ``ausschuss.vorlagen``, adopting a change of the statute that and
the read right of the regulations. Adopting is refused for an AI assistant: a person does that in
Tutti itself. Members who only read the regulations see the general meeting through
``assembly_member_api``.
"""

import uuid
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import Field
from sqlalchemy.orm import Session

from tutti.api.models import Omittable, RequestModel, ResponseModel, Shown
from tutti.date_limits import HistoricDay
from tutti.db import DbSession
from tutti.i18n import _
from tutti.models import BylawStatus, CommitteeElection, CommitteeMeeting
from tutti.modules.ausschuss import assembly
from tutti.modules.ausschuss.access import (
    CONFIDENTIAL,
    ApiCommitteeTemplatesAccess,
    ApiCommitteeWriteAccess,
    refuse_assistant,
)
from tutti.modules.ausschuss.api import not_found, refused, unprocessable
from tutti.modules.ausschuss.assembly import MAX_CANDIDATES
from tutti.modules.ausschuss.assembly_rules_api import (
    MeetingAssemblyOut,
    meeting_assembly_out,
)
from tutti.modules.ausschuss.common import MAX_HEADS, MAX_NAME, CommitteeError, Person
from tutti.modules.ausschuss.loading import decision_in_group, election_in_group, meeting_in_group
from tutti.modules.ausschuss.meetings_api import MeetingByPath
from tutti.modules.ausschuss.setup_api import CommitteeTemplateOut, template_out

router = APIRouter(prefix="/api/v1/g/{slug}/committee", tags=["committee"])


class ElectionCandidateOut(ResponseModel):
    """A candidate of an election."""

    id: uuid.UUID
    membership_id: uuid.UUID | None = Field(description="Member of the group, or `null`")
    name: str | None = Field(description="Free-text name, or `null` for a member")
    display_name: str | None
    votes: int | None
    elected: bool = Field(description="The elected person; at most one per election")


class ElectionOut(ResponseModel):
    """The result of one election of a general meeting."""

    id: uuid.UUID
    meeting_id: uuid.UUID
    office_id: uuid.UUID | None
    office_name: str = Field(description="Name of the office as the minutes show it")
    seat_id: uuid.UUID | None = Field(description="Seat of the predecessor this election replaces")
    by_election: bool
    term_starts_on: date | None = Field(description="First day of the term; `null`: meeting day")
    accepted: bool | None = Field(description="Whether the elected person accepts; `null`: open")
    position: int
    adopted_seat_id: uuid.UUID | None = Field(
        description="Seat made by taking the result over; `null` before"
    )
    adopted: bool = Field(description="Whether the result was taken over into the line-up")
    candidates: list[ElectionCandidateOut]


# People or votes counted; the service checks the bound (#1233)
HeadCount = Annotated[int, Shown(maximum=MAX_HEADS)]


class ElectionCandidateInput(RequestModel):
    """A candidate of an election: a member or a name."""

    membership_id: uuid.UUID | None = None
    name: str | None = Field(None, max_length=MAX_NAME)
    votes: HeadCount | None = Field(None, ge=0)
    elected: bool = False


Candidates = Annotated[list[ElectionCandidateInput], Shown(max_items=MAX_CANDIDATES)]


class ElectionInput(RequestModel):
    """The result of an election to note."""

    office_id: uuid.UUID | None = Field(None, description="Office of the group, if there is one")
    office_name: str | None = Field(
        None, max_length=MAX_NAME, description="Left out: the name of the office"
    )
    seat_id: uuid.UUID | None = Field(None, description="Seat of the predecessor")
    by_election: bool = False
    term_starts_on: HistoricDay | None = None
    accepted: bool | None = None
    candidates: Candidates = Field(default_factory=list)


class ElectionPatch(RequestModel):
    """Changes to an election; only the fields sent change, `candidates` replaces the list."""

    office_id: uuid.UUID | None = None
    office_name: Omittable[str] = Field(None, max_length=MAX_NAME)
    seat_id: uuid.UUID | None = None
    by_election: Omittable[bool] = None
    term_starts_on: HistoricDay | None = None
    accepted: bool | None = None
    candidates: Omittable[Candidates] = None


class ElectionPointOut(ResponseModel):
    """A seat or place the general meeting has to elect on the day of the meeting."""

    kind: Literal["seat", "vacancy"] = Field(
        description="`seat` (a term that ends) or `vacancy` (a place missing)"
    )
    office_id: uuid.UUID | None
    office_name: str
    seat_id: uuid.UUID | None
    reason: str | None = Field(description="Why the seat is due, as `offices.elections_due` says")
    missing: int | None = Field(description="Places missing, for a `vacancy`")


class AssemblyOut(ResponseModel):
    """The preparation of a general meeting."""

    assembly: MeetingAssemblyOut
    elections_due: list[ElectionPointOut] = Field(
        description="What the point `Wahlen` has to cover on the day of the meeting"
    )
    elections: list[ElectionOut]


class AssemblyTemplateOut(ResponseModel):
    """The template of the general meeting."""

    created: bool = Field(description="`false` when the group had one already")
    template: CommitteeTemplateOut


class BylawAdoptedOut(ResponseModel):
    """The version adopted by a decision."""

    version_id: uuid.UUID
    status: BylawStatus
    adopted_on: date | None


def _election_out(db: Session, election: CommitteeElection) -> ElectionOut:
    """Converts an election.

    :param db: Database session.
    :param election: The election.
    :return: The answer.
    """
    candidates = assembly.candidates_of(db, election)
    return ElectionOut(
        id=election.id,
        meeting_id=election.meeting_id,
        office_id=election.office_id,
        office_name=election.office_name,
        seat_id=election.seat_id,
        by_election=election.by_election,
        term_starts_on=election.term_starts_on,
        accepted=election.accepted,
        position=election.position,
        adopted_seat_id=election.adopted_seat_id,
        adopted=election.adopted_at is not None,
        candidates=[
            ElectionCandidateOut(
                id=each.id,
                membership_id=each.membership_id,
                name=each.name,
                display_name=assembly.person_label(db, each.membership_id, each.name),
                votes=each.votes,
                elected=each.elected,
            )
            for each in candidates
        ],
    )


def _candidates(entered: list[ElectionCandidateInput]) -> list[assembly.CandidateValues]:
    """Converts the candidates of a request.

    :param entered: Candidates as sent.
    :return: Values for the service.
    """
    return [
        assembly.CandidateValues(Person(each.membership_id, each.name), each.votes, each.elected)
        for each in entered
    ]


def _election_values(election: CommitteeElection, sent: dict) -> assembly.ElectionValues:
    """Puts what a request sent over the values an election has.

    :param election: The election.
    :param sent: Fields sent (``model_dump(exclude_unset=True)``).
    :return: Values for the service.
    """
    values = assembly.ElectionValues(
        office_id=election.office_id,
        office_name=election.office_name,
        seat_id=election.seat_id,
        by_election=election.by_election,
        term_starts_on=election.term_starts_on,
        accepted=election.accepted,
    )
    for key in ("office_id", "office_name", "seat_id", "by_election", "term_starts_on", "accepted"):
        if key in sent:
            values = assembly.replace_values(values, key, sent[key])
    if sent.get("candidates") is not None:
        values = assembly.replace_values(
            values,
            "candidates",
            _candidates([ElectionCandidateInput(**c) for c in sent["candidates"]]),
        )
    return values


def _get_election(
    election_id: uuid.UUID, meeting: MeetingByPath, ctx: ApiCommitteeWriteAccess, db: DbSession
) -> CommitteeElection:
    """Loads the election of the path from the meeting of the path.

    :param election_id: Id from the path.
    :param meeting: Meeting from the path.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :return: The election.
    :raises HTTPException: 404 for an election of another meeting or group.
    """
    try:
        return election_in_group(db, ctx.group, meeting, election_id)
    except LookupError:
        raise not_found() from None


ElectionByPath = Annotated[CommitteeElection, Depends(_get_election)]


def _require_assembly(meeting: CommitteeMeeting) -> None:
    """Refuses a sitting of the committee: it has no elections of a general meeting.

    :param meeting: The meeting.
    :raises HTTPException: 422 for a meeting of another kind.
    """
    if meeting.kind != assembly.MeetingKind.GENERAL_ASSEMBLY:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            _("Das gibt es nur bei einer Mitgliederversammlung."),
        )


def _due_out(db: Session, meeting: CommitteeMeeting) -> list[ElectionPointOut]:
    """Lists the seats and places to elect on the day of the meeting.

    :param db: Database session.
    :param meeting: The meeting.
    :return: Seats first, then missing places.
    """
    due = assembly.election_points(db, meeting)
    points = [
        ElectionPointOut(
            kind="seat",
            office_id=each.office.id if each.office else None,
            office_name=each.office.name if each.office else (each.seat.function or ""),
            seat_id=each.seat.id,
            reason=getattr(each.reason, "value", str(each.reason)),
            missing=None,
        )
        for each in due.assembly_seats
    ]
    points += [
        ElectionPointOut(
            kind="vacancy",
            office_id=each.office.id,
            office_name=each.office.name,
            seat_id=None,
            reason=None,
            missing=each.missing,
        )
        for each in due.assembly_vacancies
    ]
    return points


@router.post("/templates/general-assembly-default", status_code=status.HTTP_200_OK)
def general_assembly_default_api(
    ctx: ApiCommitteeTemplatesAccess, db: DbSession
) -> AssemblyTemplateOut:
    """Makes the template of the general meeting with the fixed points of the agenda.

    Needs ``ausschuss.vorlagen``. Idempotent by kind: a group that has a template of the kind
    `general_assembly` gets it back with `created` `false`, whatever its name.

    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: The template and whether it was made now.
    :raises HTTPException: 422 when a template of the same name but another kind exists.
    """
    try:
        template, created = assembly.create_assembly_template(db, ctx.group)
    except CommitteeError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return AssemblyTemplateOut(created=created, template=template_out(db, template))


@router.get("/meetings/{meeting_id}/assembly")
def get_meeting_assembly_api(
    ctx: ApiCommitteeWriteAccess, db: DbSession, meeting: MeetingByPath
) -> AssemblyOut:
    """Reads the preparation of a general meeting: periods, warnings, elections to hold.

    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: Timeline with warnings, what is due for election and the results noted so far.
    :raises HTTPException: 422 for a sitting of the committee.
    """
    _require_assembly(meeting)
    return AssemblyOut(
        assembly=meeting_assembly_out(
            meeting, assembly.timeline(db, meeting, can_confidential=ctx.can(CONFIDENTIAL))
        ),
        elections_due=_due_out(db, meeting),
        elections=[_election_out(db, each) for each in assembly.elections_of(db, meeting)],
    )


@router.get("/meetings/{meeting_id}/elections")
def list_elections_api(
    ctx: ApiCommitteeWriteAccess, db: DbSession, meeting: MeetingByPath
) -> list[ElectionOut]:
    """Lists the results of the elections of a meeting.

    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The elections in order.
    """
    del ctx
    return [_election_out(db, each) for each in assembly.elections_of(db, meeting)]


@router.post("/meetings/{meeting_id}/elections", status_code=status.HTTP_201_CREATED)
def create_election_api(
    body: ElectionInput, ctx: ApiCommitteeWriteAccess, db: DbSession, meeting: MeetingByPath
) -> ElectionOut:
    """Notes the result of an election.

    :param body: The result.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The new election.
    :raises HTTPException: 404 for an office or seat of another group, 409 for closed minutes,
        422 for a value that breaks a rule.
    """
    _require_assembly(meeting)
    try:
        election = assembly.create_election(
            db,
            ctx.group,
            meeting,
            assembly.ElectionValues(
                office_id=body.office_id,
                office_name=body.office_name,
                seat_id=body.seat_id,
                by_election=body.by_election,
                term_starts_on=body.term_starts_on,
                accepted=body.accepted,
                candidates=_candidates(body.candidates),
            ),
        )
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        raise refused(error) from None
    db.commit()
    return _election_out(db, election)


@router.post("/meetings/{meeting_id}/elections/prepare")
def prepare_elections_api(
    ctx: ApiCommitteeWriteAccess, db: DbSession, meeting: MeetingByPath
) -> list[ElectionOut]:
    """Makes an empty result row for every seat and place the meeting has to elect.

    Idempotent: what has a row already gets none.

    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The rows made now.
    """
    _require_assembly(meeting)
    try:
        made = assembly.prepare_elections(db, ctx.group, meeting)
    except CommitteeError as error:
        db.rollback()
        raise refused(error) from None
    db.commit()
    return [_election_out(db, each) for each in made]


@router.get("/meetings/{meeting_id}/elections/{election_id}")
def get_election_api(
    ctx: ApiCommitteeWriteAccess, db: DbSession, election: ElectionByPath
) -> ElectionOut:
    """Reads one election.

    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param election: Election from the path.
    :return: The election.
    """
    del ctx
    return _election_out(db, election)


@router.patch("/meetings/{meeting_id}/elections/{election_id}")
def update_election_api(
    body: ElectionPatch, ctx: ApiCommitteeWriteAccess, db: DbSession, election: ElectionByPath
) -> ElectionOut:
    """Changes the result of an election that was not taken over yet.

    :param body: The fields to change.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param election: Election from the path.
    :return: The election.
    :raises HTTPException: 404 for an office or seat of another group, 409 for closed minutes,
        422 for a value that breaks a rule or a result that was taken over.
    """
    sent = body.model_dump(exclude_unset=True)
    try:
        updated = assembly.update_election(
            db, ctx.group, election, _election_values(election, sent)
        )
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        raise refused(error) from None
    db.commit()
    return _election_out(db, updated)


@router.delete(
    "/meetings/{meeting_id}/elections/{election_id}", status_code=status.HTTP_204_NO_CONTENT
)
def delete_election_api(
    ctx: ApiCommitteeWriteAccess, db: DbSession, election: ElectionByPath
) -> None:
    """Deletes the result of an election that was not taken over yet.

    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param election: Election from the path.
    :raises HTTPException: 409 for closed minutes, 422 for a result that was taken over.
    """
    del ctx
    try:
        assembly.delete_election(db, election)
    except CommitteeError as error:
        db.rollback()
        raise refused(error) from None
    db.commit()


@router.post("/meetings/{meeting_id}/elections/{election_id}/adopt")
def adopt_election_api(
    ctx: ApiCommitteeTemplatesAccess, db: DbSession, meeting: MeetingByPath, election_id: uuid.UUID
) -> ElectionOut:
    """Takes an accepted result over into the line-up of the offices.

    Needs the right of the line-up. Idempotent: a result taken over before gives the same seat.

    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param election_id: Id of the election from the path.
    :return: The election with `adopted_seat_id`.
    :raises HTTPException: 403 through an assistant, 404 for another group, 422 when the meeting
        was not held, nobody is elected or the person did not accept.
    """
    refuse_assistant(ctx, _("Das Übernehmen eines Wahlergebnisses"))
    try:
        election = election_in_group(
            db, ctx.group, meeting_in_group(db, ctx.group, meeting.id), election_id
        )
        assembly.adopt_election(db, ctx.group, election)
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        raise refused(error) from None
    db.commit()
    return _election_out(db, election)


@router.post("/decisions/{decision_id}/adopt-bylaw")
def adopt_bylaw_api(
    decision_id: uuid.UUID, ctx: ApiCommitteeTemplatesAccess, db: DbSession
) -> BylawAdoptedOut:
    """Makes the draft of an accepted change of the statute the adopted version.

    The decision needs the kind `bylaw_change`, a draft, the result `accepted` and at least a
    two-thirds majority; the version is adopted on the day of the meeting. Putting it in force
    stays a separate step (`POST …/bylaws/{bylaw_id}/versions/{version_id}/status`).

    :param decision_id: Id of the decision.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: The adopted version.
    :raises HTTPException: 403 through an assistant, 404 for another group or a confidential
        item, 422 when a rule is not met.
    """
    refuse_assistant(ctx, _("Das Annehmen einer Satzungsänderung"))
    try:
        decision = decision_in_group(
            db, ctx.group, decision_id, can_confidential=ctx.can(CONFIDENTIAL)
        )
        version = assembly.adopt_bylaw_change(db, ctx.group, decision)
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        raise refused(error) from None
    db.commit()
    return BylawAdoptedOut(
        version_id=version.id, status=version.status.value, adopted_on=version.adopted_on
    )
