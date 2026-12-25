# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web routes that record the results of a general meeting (#755, part 3).

Below ``/g/{slug}/committee``.

The results of the elections: ``POST /meetings/{id}/assembly/elections/new`` adds one by hand,
``…/elections/{election_id}`` saves candidates with votes, the elected person, whether they accepted
and the start of the term, ``…/delete`` removes a result that was not taken over (all
``ausschuss.schreiben``). ``…/adopt`` takes an accepted result over into the line-up of the offices
and ``POST /decisions/{id}/adopt-bylaw`` makes the draft of an accepted change of the statute the
adopted version (both ``ausschuss.vorlagen``, like the service they call). The services do the
work (``assembly.py``), the routes read the dialog and turn a refusal into a toast. A meeting that
is no general meeting answers 404; a result taken over cannot be changed any more.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _, format_day
from tutti.models import CommitteeElection, CommitteeMeeting
from tutti.modules.ausschuss import assembly
from tutti.modules.ausschuss.access import (
    CONFIDENTIAL,
    CommitteeTemplatesAccess,
    CommitteeWriteAccess,
)
from tutti.modules.ausschuss.appointment_routes import back_to
from tutti.modules.ausschuss.assembly import CandidateValues, ElectionValues
from tutti.modules.ausschuss.assembly_routes import AssemblyByPath, whole_or_none
from tutti.modules.ausschuss.common import CommitteeError, Person
from tutti.modules.ausschuss.loading import decision_in_group, election_in_group
from tutti.modules.ausschuss.meeting_routes import meeting_path
from tutti.modules.ausschuss.setup_forms import parse_date, parse_uuid, refuse

router = APIRouter(prefix="/g/{slug}/committee", tags=["committee"])


class ElectionForm(BaseModel):
    """The dialog "Wahlergebnis": the candidates come as parallel lists, one entry per row."""

    office_id: str = ""
    office_name: str = ""
    accepted: str = ""
    by_election: str = ""
    term_starts_on: str = ""
    cand_member: list[str] = []
    cand_name: list[str] = []
    cand_votes: list[str] = []
    elected: str = ""
    return_to: str = ""


class ReturnForm(BaseModel):
    """A button that only needs to know where to come back to."""

    return_to: str = ""


def _entry(rows: list[str], index: int) -> str:
    """Reads one entry of a list of the form.

    :param rows: The list; shorter ones are allowed.
    :param index: Row number.
    :return: The entry, empty when the list has none.
    """
    return rows[index] if index < len(rows) else ""


def candidates_from(form: ElectionForm) -> list[CandidateValues]:
    """Reads the rows of the dialog into candidates; empty rows are skipped.

    :param form: The sent dialog.
    :return: The candidates in order; the row named in ``elected`` is the elected one.
    :raises CommitteeError: for a row with a member and a name, one that names an unknown member,
        or an elected row that is empty.
    """
    found = []
    for index in range(max(len(form.cand_member), len(form.cand_name), len(form.cand_votes))):
        member = parse_uuid(
            _entry(form.cand_member, index),
            f"cand_member#{index}",
            _("Dieses Mitglied wurde nicht gefunden."),
        )
        name = _entry(form.cand_name, index).strip()
        elected = form.elected == str(index)
        if member is None and not name:
            if elected:
                raise CommitteeError(
                    _("Die gewählte Person steht nicht in der Liste der Kandidaten."),
                    f"cand_name#{index}",
                )
            continue
        if member is not None and name:
            raise CommitteeError(
                _("Pro Kandidat entweder ein Mitglied wählen oder einen Namen eintragen."),
                f"cand_name#{index}",
            )
        found.append(
            CandidateValues(
                Person(member, name or None),
                whole_or_none(_entry(form.cand_votes, index), f"cand_votes#{index}"),
                elected,
            )
        )
    return found


def candidate_fields(form: ElectionForm) -> dict[str, str]:
    """Names the fields of the dialog by the names the service gives the candidates.

    :param form: The sent dialog; its empty rows did not reach the service.
    :return: Name in the form by the name in the service, ``cand_name#2`` for the third row.
    """
    rows = range(max(len(form.cand_member), len(form.cand_name)))
    filled = [
        row for row in rows if _entry(form.cand_member, row) or _entry(form.cand_name, row).strip()
    ]
    return {
        f"candidates.{place}.{value}": f"{field}#{row}"
        for place, row in enumerate(filled)
        for value, field in (
            ("membership_id", "cand_member"),
            ("name", "cand_name"),
            ("votes", "cand_votes"),
        )
    }


def accepted_from(value: str) -> bool | None:
    """Reads the choice "hat die Wahl angenommen".

    :param value: ``1``, ``0`` or empty.
    :return: ``True``, ``False`` or ``None`` while unanswered.
    """
    return {"1": True, "0": False}.get(value)


def election_values(form: ElectionForm, current: CommitteeElection | None) -> ElectionValues:
    """Reads the values of a result from the dialog.

    :param form: The sent dialog.
    :param current: The result that is changed (its office and seat stay), ``None`` for a new one.
    :return: The values.
    :raises CommitteeError: for a value that cannot be read.
    """
    office_id = (
        current.office_id
        if current is not None
        else parse_uuid(form.office_id, "office_id", _("Dieses Amt wurde nicht gefunden."))
    )
    return ElectionValues(
        office_id=office_id,
        office_name=current.office_name if current is not None else (form.office_name or None),
        seat_id=current.seat_id if current is not None else None,
        by_election=form.by_election == "1",
        term_starts_on=parse_date(form.term_starts_on, "term_starts_on"),
        accepted=accepted_from(form.accepted),
        candidates=candidates_from(form),
    )


@router.post("/meetings/{meeting_id}/assembly/elections/new", response_model=None)
def create_election_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    meeting: AssemblyByPath,
    form: Annotated[ElectionForm, Form()],
) -> RedirectResponse:
    """Adds the result of an election that "Wahlen vorbereiten" did not make.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: General meeting from the path.
    :param form: The sent dialog; the office is one of the group or a free name.
    :return: Redirect back, with a toast.
    """
    target = back_to(ctx, form.return_to, meeting_path(ctx, meeting, "#wahlen"))
    try:
        assembly.create_election(db, ctx.group, meeting, election_values(form, None))
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target, candidate_fields(form))
    db.commit()
    flash(request, _("Wahlergebnis gespeichert."))
    return redirect_to(target)


def _election_or_404(
    ctx: GroupContext, db: Session, meeting: CommitteeMeeting, election_id: uuid.UUID
) -> CommitteeElection:
    """Loads the result of the path from the meeting.

    :param ctx: Group context.
    :param db: Database session.
    :param meeting: The general meeting of the path.
    :param election_id: Id from the path.
    :return: The result.
    :raises HTTPException: 404 for a result of another meeting or group.
    """
    try:
        return election_in_group(db, ctx.group, meeting, election_id)
    except LookupError:
        raise not_found() from None


@router.post("/meetings/{meeting_id}/assembly/elections/{election_id}", response_model=None)
def save_election_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    meeting: AssemblyByPath,
    election_id: uuid.UUID,
    form: Annotated[ElectionForm, Form()],
) -> RedirectResponse:
    """Saves candidates, votes, the elected person and the answer of a result.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: General meeting from the path.
    :param election_id: Result from the path.
    :param form: The sent dialog.
    :return: Redirect back; a toast says when the minutes are closed or the result was taken over.
    """
    target = back_to(ctx, form.return_to, meeting_path(ctx, meeting, "#wahlen"))
    election = _election_or_404(ctx, db, meeting, election_id)
    try:
        assembly.update_election(db, ctx.group, election, election_values(form, election))
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target, candidate_fields(form))
    db.commit()
    flash(request, _("Wahlergebnis gespeichert."))
    return redirect_to(target)


@router.post("/meetings/{meeting_id}/assembly/elections/{election_id}/delete", response_model=None)
def delete_election_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    meeting: AssemblyByPath,
    election_id: uuid.UUID,
    form: Annotated[ReturnForm, Form()],
) -> RedirectResponse:
    """Deletes a result that was not taken over.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: General meeting from the path.
    :param election_id: Result from the path.
    :param form: Where to come back to.
    :return: Redirect back, with a toast.
    """
    target = back_to(ctx, form.return_to, meeting_path(ctx, meeting, "#wahlen"))
    election = _election_or_404(ctx, db, meeting, election_id)
    try:
        assembly.delete_election(db, election)
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Wahlergebnis gelöscht."))
    return redirect_to(target)


@router.post("/meetings/{meeting_id}/assembly/elections/{election_id}/adopt", response_model=None)
def adopt_election_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    meeting: AssemblyByPath,
    election_id: uuid.UUID,
    form: Annotated[ReturnForm, Form()],
) -> RedirectResponse:
    """Takes an accepted result over into the line-up of the offices.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param meeting: General meeting from the path.
    :param election_id: Result from the path.
    :param form: Where to come back to.
    :return: Redirect back, with a toast that names the term; a refusal comes as a red toast.
    """
    target = back_to(ctx, form.return_to, meeting_path(ctx, meeting, "#wahlen"))
    election = _election_or_404(ctx, db, meeting, election_id)
    try:
        seat = assembly.adopt_election(db, ctx.group, election)
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(
        request,
        _("„{office}“ ist im Ämterverzeichnis eingetragen, Amtszeit bis {until}.").format(
            office=election.office_name,
            until=format_day(seat.elected_until) if seat.elected_until else "–",
        ),
    )
    return redirect_to(target)


@router.post("/decisions/{decision_id}/adopt-bylaw", response_model=None)
def adopt_bylaw_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    decision_id: uuid.UUID,
    form: Annotated[ReturnForm, Form()],
) -> RedirectResponse:
    """Makes the draft of an accepted change of the statute the adopted version.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param decision_id: Decision from the path.
    :param form: Where to come back to.
    :return: Redirect back, with a toast; a refusal (no two-thirds majority, not accepted, …)
        comes as a red toast.
    :raises HTTPException: 404 for a decision of another group or a confidential item.
    """
    try:
        decision = decision_in_group(
            db, ctx.group, decision_id, can_confidential=ctx.can(CONFIDENTIAL)
        )
    except LookupError:
        raise not_found() from None
    meeting = db.get(CommitteeMeeting, decision.meeting_id)
    fallback = meeting_path(ctx, meeting, "#beschluesse") if meeting else f"/g/{ctx.group.slug}"
    target = back_to(ctx, form.return_to, fallback)
    try:
        version = assembly.adopt_bylaw_change(db, ctx.group, decision)
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(
        request,
        _("Neue Fassung beschlossen: {label}.").format(label=version.label or _("Entwurf")),
    )
    return redirect_to(target)
