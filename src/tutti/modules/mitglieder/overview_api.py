# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for what is coming up and for the lists of the card index (#727).

``GET /api/v1/g/{slug}/register/upcoming`` gives what the start page shows under "Demnächst":
birthdays and anniversaries, honours and qualifications falling due and, by right, mandates, open
notices and erasures. ``GET /api/v1/g/{slug}/register/lists/{kind}`` gives one of the lists of
the board (address, phone, birthdays, anniversaries, areas, association report) as a table of
text. Both need ``mitglieder.lesen`` and read exactly what the web pages read: consents and
sharing levels decide, bank data and the memo never appear. Nothing is stored.
"""

import uuid
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import Field

from tutti.access import ApiGroupAccess
from tutti.api.errors import refusal
from tutti.api.models import OptionalText, ResponseModel
from tutti.db import DbSession
from tutti.modules.mitglieder import lists
from tutti.modules.mitglieder import people as service
from tutti.modules.mitglieder import qualifications as qualification_service
from tutti.modules.mitglieder.access import account_scope
from tutti.modules.mitglieder.qualifications_api import QualificationRowOut, entry_out
from tutti.modules.mitglieder.start import upcoming

router = APIRouter(prefix="/api/v1/g/{slug}/register", tags=["register"])


class OccasionOut(ResponseModel):
    """A birthday or a membership anniversary within the next days."""

    person_id: uuid.UUID
    name: str
    day: date
    years: int = Field(description="Age turned (birthday) or full years of membership")
    kind: Literal["birthday", "anniversary"] = Field(description="`birthday` or `anniversary`")


class MandateDueOut(ResponseModel):
    """A SEPA mandate that expires soon."""

    person_id: uuid.UUID
    name: str
    expires_on: date
    legal_entity: OptionalText = Field(
        description="Who it was given to when that is not the club itself, else `null`"
    )


class UpcomingOut(ResponseModel):
    """What is coming up in the card index; a part the member may not see is empty or 0."""

    occasions: list[OccasionOut] = Field(
        description='Birthdays (only with the consent "Geburtstag") and anniversaries of the '
        "next days, by day"
    )
    honours_due: int = Field(description="People reaching an honour this year, not yet planned")
    qualifications: list[QualificationRowOut] = Field(
        description="Proofs that end soon, soonest first"
    )
    mandates: list[MandateDueOut] = Field(
        description="Mandates that expire soon; only with `mitglieder.beitraege`, else empty"
    )
    open_changes: int = Field(
        description='Open notices "Geänderte Daten"; only with `mitglieder.bearbeiten`, else 0'
    )
    erasures_due: int = Field(
        description="People whose retention period is over; only with `mitglieder.einrichten`, "
        "else 0"
    )


class RegisterListOut(ResponseModel):
    """One list of the board as a table of text, as the page, the CSV and the PDF show it."""

    kind: Literal[
        "address", "phone", "birthdays", "round_birthdays", "anniversaries", "areas", "report"
    ] = Field(
        description="`address`, `phone`, `birthdays`, `round_birthdays`, `anniversaries`, "
        "`areas` or `report`"
    )
    title: str
    columns: list[str] = Field(description="Column headings")
    rows: list[list[str]] = Field(description="One list of text per row, as long as `columns`")
    note: OptionalText = Field(description="What the list leaves out; `null` for nothing")
    starts_on: date | None = Field(
        description="First day of the period, only for the birthdays and anniversaries"
    )
    ends_on: date | None = Field(description="Last day of the period")
    on: date | None = Field(description="Reference day of the filters")


@router.get("/upcoming", response_model=UpcomingOut)
def get_upcoming(ctx: ApiGroupAccess, db: DbSession) -> UpcomingOut:
    """Lists what is coming up, the same as the start page.

    :param ctx: Group context with ``mitglieder.lesen``.
    :param db: Database session.
    :return: The parts the member may see.
    """
    result = upcoming(db, ctx)
    return UpcomingOut(
        occasions=[
            OccasionOut(
                person_id=item.person_id,
                name=item.name,
                day=item.day,
                years=item.years,
                kind="birthday" if item.birthday else "anniversary",
            )
            for item in result.occasions
        ],
        honours_due=result.honours_due,
        qualifications=[
            QualificationRowOut(
                **entry_out(
                    qualification_service.QualificationEntry(row.entry, row.kind),
                    row.state,
                    row.days_left,
                ).model_dump(),
                person_id=row.person.id,
                person_name=qualification_service.display_name(row.person),
                member_number=row.person.member_number,
            )
            for row in result.qualifications
        ],
        mandates=[
            MandateDueOut(
                person_id=item.person_id,
                name=item.name,
                expires_on=item.expires_on,
                legal_entity=item.legal_entity,
            )
            for item in result.mandates
        ],
        open_changes=result.open_changes,
        erasures_due=result.erasures_due,
    )


Params = Annotated[str, Query(max_length=200)]


@router.get("/lists/{list_kind}", response_model=RegisterListOut)
def get_list(
    ctx: ApiGroupAccess,
    db: DbSession,
    list_kind: str,
    q: Params = "",
    status_id: Annotated[uuid.UUID | None, Query()] = None,
    area_id: Annotated[uuid.UUID | None, Query()] = None,
    function_id: Annotated[uuid.UUID | None, Query()] = None,
    instrument_id: Annotated[uuid.UUID | None, Query()] = None,
    on: date | None = None,
    starts_on: date | None = None,
    ends_on: date | None = None,
    year: Annotated[int | None, Query(ge=lists.MIN_YEAR, le=lists.MAX_YEAR)] = None,
) -> RegisterListOut:
    """Builds one list of the board.

    :param ctx: Group context with ``mitglieder.lesen``.
    :param db: Database session.
    :param list_kind: Kind of list from the path.
    :param q: Words of the search.
    :param status_id: Id of a status to filter by.
    :param area_id: Id of an area.
    :param function_id: Id of a function.
    :param instrument_id: Id of an instrument.
    :param on: Reference day of the filters, today when left out.
    :param starts_on: First day of the period, for birthdays and anniversaries.
    :param ends_on: Last day of the period.
    :param year: Calendar year of the round birthdays, the one of ``on`` when left out.
    :return: The table.
    :raises ApiError: 404 for an unknown kind, 422 for a period out of reach.
    """
    try:
        table = lists.build_list(
            db,
            account_scope(ctx),
            list_kind,
            service.PeopleFilter(
                query=q.strip(),
                status_id=status_id,
                area_id=area_id,
                function_id=function_id,
                instrument_id=instrument_id,
                on=on,
                sort="name",
            ),
            starts_on,
            ends_on,
            year,
        )
    except service.RegisterPersonError as error:
        raise refusal(error.status, error) from error
    return RegisterListOut(
        kind=table.kind,
        title=table.title,
        columns=list(table.columns),
        rows=[list(row) for row in table.rows],
        note=table.note,
        starts_on=table.first,
        ends_on=table.last,
        on=table.on,
    )
