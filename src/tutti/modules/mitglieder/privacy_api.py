# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for the retention and the access log of the card index (#724, #928).

``GET …/register/privacy`` gives what the page "Datenschutz" shows: the retention settings of the
club, the people whose retention period is over and those who left on a day nobody knows (#1256;
needs ``mitglieder.einrichten``).
``GET …/register/bank-log`` gives the page "Zugriffe auf Bankdaten": who looked at or changed bank
data, newest first, page by page (needs ``mitglieder.protokoll``). Neither names a bank value.
``PUT …/register/privacy`` saves the retention settings and
``POST …/register/privacy/{person_id}/erase`` erases the personal data of a person whose period is
over (both need ``mitglieder.einrichten``, #960); the page calls the same functions of
``erasure.py``.
"""

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import Field

from tutti.access import refuse_assistant
from tutti.api.errors import refusal
from tutti.api.models import RequestModel, ResponseModel, Shown
from tutti.api.paging import PageOut, Paging
from tutti.db import DbSession
from tutti.i18n import _
from tutti.modules.mitglieder import bank_log, erasure
from tutti.modules.mitglieder.access import (
    ApiRegisterProtocolAccess,
    ApiRegisterSetupAccess,
    account_scope,
)
from tutti.modules.mitglieder.people import RegisterPersonError, display_name, find_person
from tutti.modules.mitglieder.people_api import RemoveParam

router = APIRouter(prefix="/api/v1/g/{slug}/register/privacy", tags=["register"])
bank_log_router = APIRouter(prefix="/api/v1/g/{slug}/register/bank-log", tags=["register"])


class RetentionOut(ResponseModel):
    """The retention settings of the club."""

    left_months: int = Field(description="Months after leaving until the data may be erased")
    deceased_months: int | None = Field(
        description="Months after death until the data may be erased, `null` for never"
    )
    keep_chronicle: bool = Field(
        description="Whether name, number, honours and periods stay after an erasure"
    )


class DuePersonOut(ResponseModel):
    """A person whose retention period is over."""

    person_id: uuid.UUID
    name: str
    member_number: str
    status: str = Field(description="Name of the leaving status")
    left_on: date = Field(description="First day of that status")
    due_on: date = Field(description="Day the retention period ended")


class UndatedLeaverOut(ResponseModel):
    """A person who left or died on a day nobody knows, so that no retention period runs."""

    person_id: uuid.UUID
    name: str
    member_number: str
    status: str = Field(description="Name of the leaving status")


class PrivacyOut(ResponseModel):
    """What the page "Datenschutz" shows."""

    retention: RetentionOut
    due: list[DuePersonOut] = Field(description="People due for erasure, see `retention`")
    left_on_unknown: list[UndatedLeaverOut] = Field(
        description="People who left (or died, with a period after death) on an unknown day, by "
        "name; no period runs until the day, if need be an estimated one, is entered"
    )


class BankAccessOut(ResponseModel):
    """One look at or change of bank data; it holds no bank value."""

    id: uuid.UUID
    person_id: uuid.UUID | None = Field(description="`null` after the person was erased")
    member_number: str
    user_id: uuid.UUID | None = Field(description="`null` after the user was deleted")
    user_name: str
    action: Literal["view", "change", "delete", "information", "collect"] = Field(
        description="`view`, `change`, `delete`, `information` or `collect` (the file of a fee run "
        "with the IBAN of everybody it debits)"
    )
    at: datetime


class BankLogOut(PageOut[BankAccessOut]):
    """One page of the log of access to bank data, newest first."""


@router.get("", response_model=PrivacyOut)
def get_privacy(ctx: ApiRegisterSetupAccess, db: DbSession) -> PrivacyOut:
    """Reads the retention settings, the people due for erasure and those without a leaving day.

    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session.
    :return: The settings and both lists of people.
    """
    account_id = account_scope(ctx)
    settings = erasure.retention(db, account_id)
    due, undated = erasure.due_and_undated(db, account_id)
    return PrivacyOut(
        retention=RetentionOut(
            left_months=settings.left_months,
            deceased_months=settings.deceased_months,
            keep_chronicle=settings.keep_chronicle,
        ),
        due=[
            DuePersonOut(
                person_id=entry.person.id,
                name=display_name(entry.person),
                member_number=entry.person.member_number,
                status=entry.status,
                left_on=entry.left_on,
                due_on=entry.due_on,
            )
            for entry in due
        ],
        left_on_unknown=[
            UndatedLeaverOut(
                person_id=leaver.person.id,
                name=display_name(leaver.person),
                member_number=leaver.person.member_number,
                status=leaver.status,
            )
            for leaver in undated
        ],
    )


@bank_log_router.get("", response_model=BankLogOut)
def get_bank_log(
    ctx: ApiRegisterProtocolAccess,
    db: DbSession,
    paging: Paging,
) -> BankLogOut:
    """Reads a page of the log of access to bank data, newest first.

    :param ctx: Group context with ``mitglieder.protokoll``.
    :param db: Database session.
    :param paging: Wanted page.
    :return: The page; it holds no bank value.
    """
    log = bank_log.list_log(db, account_scope(ctx), paging.page, paging.per_page)
    return BankLogOut(
        **paging.of(
            log.rows,
            log.total,
            lambda row: BankAccessOut(
                id=row.id,
                person_id=row.person_id,
                member_number=row.member_number,
                user_id=row.user_id,
                user_name=row.user_name,
                action=row.action,
                at=row.at,
            ),
        ),
    )


class RetentionIn(RequestModel):
    """The retention settings to save; all three values are replaced."""

    left_months: Annotated[
        int, Shown(minimum=erasure.LEFT_MONTHS[0], maximum=erasure.LEFT_MONTHS[-1])
    ] = Field(description="Months after leaving, 1 to 240")
    deceased_months: (
        Annotated[
            int, Shown(minimum=erasure.DECEASED_MONTHS[0], maximum=erasure.DECEASED_MONTHS[-1])
        ]
        | None
    ) = Field(None, description="Months after death, 1 to 600, `null` or left out for never")
    keep_chronicle: bool = Field(
        True, description="Whether name, number, honours and periods stay after an erasure"
    )


def _refuse(error: RegisterPersonError) -> HTTPException:
    """Turns a refusal of the service into the HTTP answer.

    :param error: The error of the service.
    :return: The exception to raise; a 404 carries no text.
    """
    return refusal(error.status, error)


@router.put("", response_model=RetentionOut)
def put_privacy(ctx: ApiRegisterSetupAccess, db: DbSession, body: RetentionIn) -> RetentionOut:
    """Saves the retention settings of the club.

    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session.
    :param body: The new settings.
    :return: The stored settings.
    :raises HTTPException: 422 for a number outside its range.
    """
    try:
        settings = erasure.set_retention(
            db, account_scope(ctx), body.left_months, body.deceased_months, body.keep_chronicle
        )
    except RegisterPersonError as error:
        db.rollback()
        raise _refuse(error) from error
    db.commit()
    return RetentionOut(
        left_months=settings.left_months,
        deceased_months=settings.deceased_months,
        keep_chronicle=settings.keep_chronicle,
    )


@router.post("/{person_id}/erase", status_code=status.HTTP_204_NO_CONTENT)
def post_erase(
    request: Request,
    ctx: ApiRegisterSetupAccess,
    db: DbSession,
    person_id: uuid.UUID,
    remove: RemoveParam = [],  # noqa: B006 - FastAPI copies the default
) -> Response:
    """Erases the personal data of a person whose retention period is over.

    What goes and what stays is told by ``erasure.erase_person``; it cannot be undone. What other
    modules hold is cleared as well, see ``GET …/people/{person_id}/erasure`` (#1152).

    :param request: The request, its settings name the file store.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session.
    :param person_id: Id of the person.
    :param remove: What to delete altogether in other modules.
    :return: Empty answer.
    :raises HTTPException: 403 through the MCP server (#1078), 404 for an unknown person or one of
        another club, 409 when the retention period of the person is not over or they still have
        something on loan, 422 for an unknown key in ``remove``.
    """
    refuse_assistant(ctx, _("Das Löschen personenbezogener Daten"))
    try:
        person = find_person(db, account_scope(ctx), person_id)
        erasure.erase_person(db, ctx, person, request.app.state.settings, remove)
    except RegisterPersonError as error:
        db.rollback()
        raise _refuse(error) from error
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
