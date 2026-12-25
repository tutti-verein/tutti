# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for the card index of helpers and the requests per project (#542).

Below ``/api/v1/g/{slug}/organisation``:

- ``GET|POST …/helpers`` list (search and filters) and add people, ``POST …/helpers/from-members``
  takes members over, ``GET|PATCH …/helpers/settings`` reads and changes circles and the years
  after which a person is suggested for deletion.
- ``POST …/helpers/import`` checks an Excel or CSV list and, with ``dry_run=false``, writes the
  people (and the requests of a chosen project) in one transaction.
- ``GET|PATCH|DELETE …/helpers/{helper_id}`` one person (deleting anonymises their requests),
  ``GET …/helpers/{helper_id}/requests`` the projects the person was asked for.
- ``GET|POST …/projects/{project_id}/requests`` the request list of a project and new requests,
  ``POST …/requests/previous`` takes over last year's list, ``GET …/requests/export`` downloads it.
- ``GET|PATCH|DELETE …/helper-requests/{helper_request_id}`` one request,
  ``GET|POST …/helper-requests/{helper_request_id}/events`` its history and corrections.

Every route needs ``organisation.helfer`` besides the read permission of the module (checked by
the registry): the card index holds phone numbers, emails and notes of people without an account.
A person, request or project of another group answers 404, a value that breaks a rule 422.
"""

import json
import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from pydantic import Field

from tutti.access import GroupContext
from tutti.api.errors import refused_field
from tutti.api.models import Omittable, RequestModel, ResponseModel, Shown
from tutti.api.paging import PageOut, Paging
from tutti.clock import today
from tutti.db import DbSession
from tutti.groups.routes import not_found
from tutti.history.service import add_correction, events_page, history_kind_for
from tutti.history.views import (
    CorrectionInput,
    EventOut,
    EventPageOut,
    event_out,
    event_page_out,
    may_see_recipients,
)
from tutti.i18n import _
from tutti.models import PlanningPerson, PlanningProject, PlanningRequest, RequestStatus
from tutti.modules.organisation.access import ApiOrganisationHelpersAccess
from tutti.modules.organisation.api import ProjectByPath, unprocessable
from tutti.modules.organisation.contacts import MAX_EMAIL, MAX_PHONE
from tutti.modules.organisation.helper_export import FORMATS, file_name, render
from tutti.modules.organisation.helper_import import (
    FIELDS as IMPORT_FIELDS,
)
from tutti.modules.organisation.helper_import import (
    analyze,
    import_report,
    resolve_mapping,
    suggest_mapping,
)
from tutti.modules.organisation.helpers import (
    MAX_PERSON_NAME,
    MAX_RETENTION_YEARS,
    MAX_SHIFTS,
    REQUEST_KIND,
    Asker,
    PeopleFilter,
    PersonRow,
    PersonValues,
    RequestFilter,
    RequestRow,
    RequestValues,
    _previous_requests,
    add_members,
    add_register_people,
    add_requests,
    circles,
    create_person,
    delete_person,
    delete_request,
    is_stale,
    people,
    person_in_group,
    person_project_count,
    person_projects,
    person_row,
    project_requests,
    projects_with_shifts,
    request_in_group,
    retention_years,
    rows_of,
    set_circles,
    set_retention_years,
    shift_counts,
    stale_since,
    take_over_previous,
    update_person,
    update_request,
)
from tutti.modules.organisation.register_link import active as register_active
from tutti.modules.organisation.register_link import candidates as register_candidates
from tutti.modules.organisation.register_link import link as link_register
from tutti.modules.organisation.register_link import may_choose as may_choose_from_register
from tutti.modules.organisation.register_link import suggestions as register_suggestions
from tutti.modules.organisation.service import (
    MAX_DESCRIPTION,
    MAX_NAME,
    PlanningError,
    project_in_group,
)
from tutti.ratelimit import enforce
from tutti.table_import import MAX_PLAN_LENGTH, ImportFileError, parse_table, read_upload
from tutti.value_lists import MAX_LENGTH

router = APIRouter(prefix="/api/v1/g/{slug}/organisation", tags=["organisation"])


class HelperOut(ResponseModel):
    """A person of the card index with phone, email and note."""

    id: uuid.UUID
    name: str = Field(
        description="Name to show: display name of a linked member, else first and last name"
    )
    first_name: str | None
    last_name: str
    phone: str | None
    email: str | None
    circle: str | None = Field(description="Circle from the list of the group, e.g. `Aktiv`")
    affiliation: str | None = Field(description="Where the person is known from")
    note: str | None = Field(description="Note on the person, plain text")
    archived: bool
    membership_id: uuid.UUID | None = Field(description="Linked member, `null` for others")
    register_person_id: uuid.UUID | None = Field(
        description="Linked person of the member register (#721), `null` without a link or while "
        "the module Mitgliederverwaltung is off; name, phone and email then come from there"
    )
    last_asked: date | None = Field(description="Day of the latest request, `null` without one")
    stale: bool = Field(
        description="Neither asked nor in a shift, duty or list to bring for longer than the "
        "retention years of the group"
    )
    created_at: datetime
    updated_at: datetime


class HelperPage(PageOut[HelperOut]):
    """One page of the card index of helpers."""


class HelperInput(RequestModel):
    """A new person of the card index."""

    last_name: str = Field(min_length=1, max_length=MAX_PERSON_NAME)
    first_name: str | None = Field(None, max_length=MAX_PERSON_NAME)
    phone: str | None = Field(None, max_length=MAX_PHONE)
    email: str | None = Field(None, max_length=MAX_EMAIL)
    circle: str | None = Field(None, max_length=MAX_NAME)
    affiliation: str | None = Field(None, max_length=MAX_NAME)
    note: str | None = Field(None, max_length=MAX_DESCRIPTION)
    archived: bool = False


class HelperPatch(RequestModel):
    """Changes to a person; only the fields sent change."""

    last_name: Omittable[str] = Field(None, min_length=1, max_length=MAX_PERSON_NAME)
    first_name: str | None = Field(None, max_length=MAX_PERSON_NAME)
    phone: str | None = Field(None, max_length=MAX_PHONE)
    email: str | None = Field(None, max_length=MAX_EMAIL)
    circle: str | None = Field(None, max_length=MAX_NAME)
    affiliation: str | None = Field(None, max_length=MAX_NAME)
    note: str | None = Field(None, max_length=MAX_DESCRIPTION)
    archived: Omittable[bool] = None


class MembersInput(RequestModel):
    """Members taken into the card index."""

    membership_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    circle: str | None = Field(None, max_length=MAX_NAME, description="Circle of all of them")


class RegisterInput(RequestModel):
    """Register people taken into the card index."""

    register_person_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    circle: str | None = Field(None, max_length=MAX_NAME, description="Circle of all of them")


class RegisterLinkInput(RequestModel):
    """The register person a helper is linked to."""

    register_person_id: uuid.UUID | None = Field(
        description="Person of the member register, `null` removes the link"
    )


class RegisterCandidateOut(ResponseModel):
    """A person of the member register that is not in the card index."""

    register_person_id: uuid.UUID
    name: str


class RegisterMatchOut(ResponseModel):
    """A helper without a link whose name matches exactly one register person."""

    helper_id: uuid.UUID
    register_person_id: uuid.UUID
    name: str = Field(description="Name in the register")


class RegisterCandidatesOut(ResponseModel):
    """People to take over from the register and helpers that can be linked."""

    people: list[RegisterCandidateOut]
    matches: list[RegisterMatchOut]


class HelperSettingsOut(ResponseModel):
    """Settings of the card index of a group."""

    circles: list[str] = Field(
        description="Circles in their order, preset `Aktiv`, `Passiv`, `Extern`"
    )
    retention_years: int = Field(
        description="Years without a request, shift, duty or pledge until the deletion hint"
    )


class HelperSettingsPatch(RequestModel):
    """Changed settings; only the fields sent change."""

    circles: Omittable[list[Annotated[str, Shown(max_length=MAX_LENGTH)]]] = Field(
        None, max_length=100, description="Empty brings back the preset"
    )
    retention_years: Omittable[int] = Field(None, ge=1, le=MAX_RETENTION_YEARS)


class HelperProjectOut(ResponseModel):
    """A project a person was asked for, with the answer."""

    project_id: uuid.UUID
    project_name: str
    event_starts_on: date | None
    request_id: uuid.UUID
    status: RequestStatus
    shifts: int | None = Field(description="Shifts promised")
    shifts_planned: int | None = Field(
        description="Shifts the person is assigned to in the shift plan of the project (#541), "
        "`null` while the project has no shift"
    )


class HelperProjectPage(PageOut[HelperProjectOut]):
    """One page of the projects a person was asked for (#1275)."""


class HelperRequestOut(ResponseModel):
    """A request of a person for a project."""

    id: uuid.UUID
    project_id: uuid.UUID
    person_id: uuid.UUID | None = Field(description="The person, `null` once deleted")
    name: str = Field(description="Name of the person, `Person gelöscht` once deleted")
    circle: str | None
    phone: str | None
    email: str | None
    status: RequestStatus
    requested_by_membership_id: uuid.UUID | None
    requested_by_name: str | None = Field(description="Member who asked, as at the time")
    requested_on: date | None
    shifts: int | None = Field(description="Shifts promised")
    wishes: str | None
    note: str | None = Field(description="Note on this request, does not come along to next year")
    previous_status: RequestStatus | None = Field(description="Answer in the previous project")
    previous_shifts: int | None = Field(description="Shifts promised in the previous project")
    shifts_planned: int | None = Field(
        description="Shifts the person is assigned to in the shift plan of the project (#541), "
        "`null` while the project has no shift"
    )
    mismatch: str | None = Field(
        description="Promise and shift plan disagree (#541): `not_assigned` (promised, not "
        "assigned), `not_promised` (assigned without a yes), `more_than_promised`; `null` when "
        "they agree or there is no plan"
    )
    created_at: datetime
    updated_at: datetime


class HelperRequestInput(RequestModel):
    """People put on the request list of a project."""

    person_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    status: RequestStatus = RequestStatus.OPEN


class HelperRequestPatch(RequestModel):
    """Changes to a request; only the fields sent change."""

    status: Omittable[RequestStatus] = None
    requested_by_membership_id: uuid.UUID | None = None
    requested_on: date | None = None
    shifts: int | None = Field(None, ge=0, le=MAX_SHIFTS)
    wishes: str | None = Field(None, max_length=MAX_DESCRIPTION)
    note: str | None = Field(None, max_length=MAX_DESCRIPTION)


class TakeOverOut(ResponseModel):
    """Result of taking over last year's list."""

    added: int = Field(description="Requests added")


def helper_out(row: PersonRow, since: date) -> HelperOut:
    """Converts a person of the card index.

    :param row: The person with member name and latest request.
    :param since: Day from ``stale_since``.
    :return: The answer.
    """
    person = row.person
    return HelperOut(
        id=person.id,
        name=row.name,
        first_name=row.register.first_name if row.register else person.first_name,
        last_name=row.register.last_name if row.register else person.last_name,
        phone=row.phone,
        email=row.email,
        circle=person.circle,
        affiliation=person.affiliation,
        note=person.note,
        archived=person.archived,
        membership_id=person.membership_id,
        register_person_id=person.register_person_id if row.register else None,
        last_asked=row.last_asked,
        stale=is_stale(row, since),
        created_at=person.created_at,
        updated_at=person.updated_at,
    )


def request_out(row: RequestRow) -> HelperRequestOut:
    """Converts a request with its person and last year's answer.

    :param row: The request row.
    :return: The answer.
    """
    request = row.request
    person = row.person.person if row.person is not None else None
    return HelperRequestOut(
        id=request.id,
        project_id=request.project_id,
        person_id=request.person_id,
        name=row.name,
        circle=person.circle if person else None,
        phone=row.person.phone if row.person else None,
        email=row.person.email if row.person else None,
        status=request.status,
        requested_by_membership_id=request.requested_by_membership_id,
        requested_by_name=request.requested_by_name,
        requested_on=request.requested_on,
        shifts=request.shifts,
        wishes=request.wishes,
        note=request.note,
        previous_status=row.previous.status if row.previous is not None else None,
        previous_shifts=row.previous.shifts if row.previous is not None else None,
        shifts_planned=row.shifts_planned,
        mismatch=row.mismatch,
        created_at=request.created_at,
        updated_at=request.updated_at,
    )


def _asker(ctx: GroupContext) -> Asker:
    """Names the caller as the one who asked.

    :param ctx: Group context.
    :return: Membership (none for an app admin without one) and display name.
    """
    return Asker(ctx.membership.id if ctx.is_member else None, ctx.user.display_name)


def _single_request(db: DbSession, ctx: GroupContext, request: PlanningRequest) -> HelperRequestOut:
    """Converts one request, loading its person and last year's request.

    :param db: Database session.
    :param ctx: Group context.
    :param request: The request.
    :return: The answer.
    """
    row = None
    previous = None
    planned = None
    if projects_with_shifts(db, [request.project_id]):
        planned = 0
    if request.person_id is not None:
        person = db.get(PlanningPerson, request.person_id)
        if person is not None:
            row = person_row(db, ctx.group, person)
        project = db.get(PlanningProject, request.project_id)
        if project is not None:
            previous = _previous_requests(db, project).get(request.person_id)
        if planned is not None:
            planned = shift_counts(db, [request.project_id]).get(
                (request.project_id, request.person_id), 0
            )
    return request_out(RequestRow(request, row, previous, planned))


def get_helper(
    helper_id: uuid.UUID, ctx: ApiOrganisationHelpersAccess, db: DbSession
) -> PlanningPerson:
    """Loads the person of the path from the group.

    :param helper_id: Id from the path.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session of the request.
    :return: The person.
    :raises HTTPException: 404 for a person of another group.
    """
    try:
        return person_in_group(db, ctx.group, helper_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


def get_helper_request(
    helper_request_id: uuid.UUID, ctx: ApiOrganisationHelpersAccess, db: DbSession
) -> PlanningRequest:
    """Loads the request of the path from the group.

    :param helper_request_id: Id from the path.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session of the request.
    :return: The request.
    :raises HTTPException: 404 for a request of another group.
    """
    try:
        return request_in_group(db, ctx.group, helper_request_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


HelperByPath = Annotated[PlanningPerson, Depends(get_helper)]
HelperRequestByPath = Annotated[PlanningRequest, Depends(get_helper_request)]


# --- Card index -----------------------------------------------------------------------------


@router.get("/helpers")
def list_helpers(
    ctx: ApiOrganisationHelpersAccess,
    db: DbSession,
    paging: Paging,
    q: Annotated[
        str, Query(max_length=200, description="Search in name, affiliation, phone, email")
    ] = "",
    circle: Annotated[str, Query(max_length=200, description="Only this circle")] = "",
    affiliation: Annotated[str, Query(max_length=200, description="Only this affiliation")] = "",
    archived: Annotated[bool, Query(description="Archived people instead of active ones")] = False,
    stale: Annotated[bool, Query(description="Only people suggested for deletion")] = False,
) -> HelperPage:
    """Lists the card index of the group by last name.

    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session of the request.
    :param paging: Wanted page.
    :param q: Search text.
    :param circle: Only this circle.
    :param affiliation: Only this affiliation.
    :param archived: Archived people instead of active ones.
    :param stale: Only people neither asked nor planned in for longer than the retention years.
    :return: The people.
    """
    rows = people(db, ctx.group, PeopleFilter(q, circle, affiliation, archived, stale))
    since = stale_since(db, ctx.group)
    ordered = sorted(rows, key=lambda row: (row.sort_key, row.person.id))
    return HelperPage(**paging.cut(ordered, lambda row: helper_out(row, since)))


@router.post("/helpers", status_code=status.HTTP_201_CREATED)
def create_helper(body: HelperInput, ctx: ApiOrganisationHelpersAccess, db: DbSession) -> HelperOut:
    """Adds a person to the card index.

    :param body: The person.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session of the request.
    :return: The new person.
    :raises HTTPException: 422 for a value that breaks a rule or an unknown circle.
    """
    try:
        person = create_person(db, ctx.group, PersonValues(**body.model_dump()))
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return helper_out(person_row(db, ctx.group, person), stale_since(db, ctx.group))


class HelperImportRow(ResponseModel):
    """What happens with one row of the list."""

    row: int = Field(description="Row number as in a spreadsheet, the header is row 1")
    action: Literal["create", "existing", "skip", "error"] = Field(
        description="`create` (new person), `existing` (already in the card index), `skip` "
        "(no name, or repeated in the list) or `error`"
    )
    name: str
    answer: RequestStatus = Field(description="Status for the request list of the project")
    messages: list[str]
    person_id: uuid.UUID | None = Field(None, description="The person for `existing`")


class HelperImportResult(ResponseModel):
    """Report of the check and, after a real run, what was written."""

    headers: list[str]
    mapping: dict[str, int] = Field(description="Field key to column index that was used")
    project_id: uuid.UUID | None = Field(None, description="Project that gets the answers")
    new_circles: list[str] = Field(description="Circles the list of the group gets")
    rows: list[HelperImportRow]
    importable: int = Field(description="New people, plus existing ones when a project is chosen")
    errors: int
    created: int = Field(description="New people written, 0 for a dry run")
    requests: int = Field(description="New requests written, 0 for a dry run")
    skipped: int = Field(description="Rows written without invalid phone or email, 0 for a dry run")


@router.post("/helpers/import")
def import_helpers(
    request: Request,
    ctx: ApiOrganisationHelpersAccess,
    db: DbSession,
    file: Annotated[UploadFile, File()],
    mapping: Annotated[
        str,
        Form(
            max_length=MAX_PLAN_LENGTH,
            description=f"JSON: field to column index or header; fields: {list(IMPORT_FIELDS)}",
        ),
    ] = "",
    project_id: Annotated[
        uuid.UUID | None, Form(description="Project whose request list takes the answers")
    ] = None,
    dry_run: Annotated[bool, Form()] = True,
) -> HelperImportResult:
    """Checks a CSV or xlsx list of helpers and, with ``dry_run=false``, writes it.

    People already in the card index are not added again; a circle the list lacks is added.
    Everything is written in one transaction. The file is never stored.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session of the request.
    :param file: CSV or xlsx file.
    :param mapping: Optional column mapping as JSON, guessed from the headers when empty.
    :param project_id: Optional project of the group for the answer column.
    :param dry_run: ``true`` (default) only reports.
    :return: The report.
    :raises HTTPException: 422 for an unreadable file or mapping, 404 for a project of another
        group, 422 when no name column is mapped or a real run would change nothing, 429 above the
        limit ``upload``.
    """
    enforce(request, "upload", str(ctx.user.id))
    try:
        project = project_in_group(db, ctx.group, project_id) if project_id else None
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    try:
        table = parse_table(file.filename or "", read_upload(request, file))
    except ImportFileError as error:
        raise refused_field("file", str(error)) from error
    try:
        if mapping.strip():
            raw = json.loads(mapping)
            if not isinstance(raw, dict):
                raise ImportFileError(_("Die Zuordnung muss ein JSON-Objekt sein."))
            columns = resolve_mapping(table.headers, raw)
        else:
            columns = suggest_mapping(table.headers)
    except json.JSONDecodeError as error:
        raise refused_field("mapping", _("Die Zuordnung ist kein JSON.")) from error
    except ImportFileError as error:
        raise refused_field("mapping", str(error)) from error
    try:
        report = analyze(db, ctx.group, table, columns, project)
        outcome = None if dry_run else import_report(db, ctx.group, report)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    if outcome is not None:
        db.commit()
    return HelperImportResult(
        headers=list(table.headers),
        mapping=columns,
        project_id=project.id if project else None,
        new_circles=report.new_circles,
        rows=[
            HelperImportRow(
                row=each.number,
                action=each.action,
                name=each.name,
                answer=each.answer,
                messages=each.messages,
                person_id=each.existing_id,
            )
            for each in report.rows
        ],
        importable=report.importable,
        errors=report.count("error"),
        created=outcome.created if outcome else 0,
        requests=outcome.requests if outcome else 0,
        skipped=outcome.skipped if outcome else 0,
    )


@router.post("/helpers/from-members", status_code=status.HTTP_201_CREATED)
def add_helpers_from_members(
    body: MembersInput, ctx: ApiOrganisationHelpersAccess, db: DbSession
) -> list[HelperOut]:
    """Takes members into the card index, linked so their name follows the display name.

    Members already in the card index are skipped.

    :param body: Members and their circle.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session of the request.
    :return: The new people.
    :raises HTTPException: 422 for a member of another group or an unknown circle.
    """
    try:
        created = add_members(db, ctx.group, body.membership_ids, body.circle)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    since = stale_since(db, ctx.group)
    return [helper_out(row, since) for row in rows_of(db, ctx.group, created)]


def _require_register(ctx: GroupContext) -> None:
    """Refuses to show or use the names of the member register without the right to read it (#1113).

    :param ctx: Group context with ``organisation.helfer``.
    :raises HTTPException: 404 while the module is off, 403 without ``mitglieder.lesen``.
    """
    if not register_active(ctx.group):
        raise not_found()
    if not may_choose_from_register(ctx):
        raise HTTPException(status.HTTP_403_FORBIDDEN)


@router.get("/helpers/register-candidates")
def list_register_candidates(
    ctx: ApiOrganisationHelpersAccess, db: DbSession
) -> RegisterCandidatesOut:
    """Lists the people of the member register that are not in the card index yet (#721).

    Helpers without a link whose name matches exactly one register person come as ``matches``.

    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session of the request.
    :return: People and matches; 404 while the module Mitgliederverwaltung is off.
    :raises HTTPException: 403 without ``mitglieder.lesen``, 404 while the module is off.
    """
    _require_register(ctx)
    return RegisterCandidatesOut(
        people=[
            RegisterCandidateOut(register_person_id=key, name=name)
            for key, name in register_candidates(db, ctx.group)
        ],
        matches=[
            RegisterMatchOut(helper_id=helper.id, register_person_id=key, name=name)
            for helper, key, name in register_suggestions(db, ctx.group)
        ],
    )


@router.post("/helpers/from-register", status_code=status.HTTP_201_CREATED)
def add_helpers_from_register(
    body: RegisterInput, ctx: ApiOrganisationHelpersAccess, db: DbSession
) -> list[HelperOut]:
    """Takes people of the member register into the card index, linked to their record (#721).

    People already in the card index are skipped. Name, phone and email come from the register.

    :param body: Register people and their circle.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session of the request.
    :return: The new people.
    :raises HTTPException: 403 without ``mitglieder.lesen``, 404 while the module is off, 422 for
        a person of another club or one who left, or an unknown circle.
    """
    _require_register(ctx)
    try:
        created = add_register_people(db, ctx.group, body.register_person_ids, body.circle)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error, {"register_person_id": "register_person_ids"}) from None
    db.commit()
    since = stale_since(db, ctx.group)
    return [helper_out(row, since) for row in rows_of(db, ctx.group, created)]


@router.put("/helpers/{helper_id}/register-person")
def set_helper_register_person(
    body: RegisterLinkInput,
    ctx: ApiOrganisationHelpersAccess,
    db: DbSession,
    person: HelperByPath,
) -> HelperOut:
    """Links a person to a record of the member register, or removes the link (#721).

    :param body: The register person, ``null`` removes the link.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session of the request.
    :param person: Person from the path.
    :return: The person.
    :raises HTTPException: 403 for a new link without ``mitglieder.lesen``, 404 while the module
        is off, 422 for a person of another club, one who left or one that is a helper already.
    """
    if not register_active(ctx.group):
        raise not_found()
    # Sending the link they have already chooses nobody, as in the form of the page
    if body.register_person_id not in (None, person.register_person_id):
        _require_register(ctx)
    try:
        link_register(db, ctx.group, person, body.register_person_id)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return helper_out(person_row(db, ctx.group, person), stale_since(db, ctx.group))


def _settings_out(db: DbSession, ctx: GroupContext) -> HelperSettingsOut:
    """Reads the settings of the card index.

    :param db: Database session.
    :param ctx: Group context.
    :return: The answer.
    """
    return HelperSettingsOut(
        circles=circles(db, ctx.group), retention_years=retention_years(db, ctx.group)
    )


@router.get("/helpers/settings")
def get_helper_settings(ctx: ApiOrganisationHelpersAccess, db: DbSession) -> HelperSettingsOut:
    """Reads circles and retention years of the card index.

    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session of the request.
    :return: The settings.
    """
    return _settings_out(db, ctx)


@router.patch("/helpers/settings")
def update_helper_settings(
    body: HelperSettingsPatch, ctx: ApiOrganisationHelpersAccess, db: DbSession
) -> HelperSettingsOut:
    """Changes circles and retention years; people keep a circle that leaves the list.

    :param body: Fields to change.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session of the request.
    :return: The settings as stored.
    :raises HTTPException: 422 for a circle that is too long or a number out of range.
    """
    try:
        if body.circles is not None:
            set_circles(db, ctx.group, body.circles)
        if body.retention_years is not None:
            set_retention_years(db, ctx.group, body.retention_years)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return _settings_out(db, ctx)


@router.get("/helpers/{helper_id}")
def get_helper_api(
    ctx: ApiOrganisationHelpersAccess, db: DbSession, person: HelperByPath
) -> HelperOut:
    """Reads one person of the card index.

    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session of the request.
    :param person: Person from the path.
    :return: The person.
    """
    return helper_out(person_row(db, ctx.group, person), stale_since(db, ctx.group))


@router.patch("/helpers/{helper_id}")
def update_helper(
    body: HelperPatch, ctx: ApiOrganisationHelpersAccess, db: DbSession, person: HelperByPath
) -> HelperOut:
    """Changes a person; only the fields sent change.

    :param body: Fields to change.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session of the request.
    :param person: Person from the path.
    :return: The changed person.
    :raises HTTPException: 422 for a value that breaks a rule or an emptied last name.
    """
    sent = body.model_fields_set
    fields = (
        "last_name",
        "first_name",
        "phone",
        "email",
        "circle",
        "affiliation",
        "note",
        "archived",
    )
    values = PersonValues(
        **{name: getattr(body if name in sent else person, name) for name in fields}
    )
    try:
        update_person(db, ctx.group, person, values)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return helper_out(person_row(db, ctx.group, person), stale_since(db, ctx.group))


@router.delete("/helpers/{helper_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_helper(
    ctx: ApiOrganisationHelpersAccess, db: DbSession, person: HelperByPath
) -> Response:
    """Deletes a person; their requests stay without name, note and wishes.

    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session of the request.
    :param person: Person from the path.
    :return: Empty answer.
    """
    delete_person(db, person)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/helpers/{helper_id}/requests")
def list_helper_projects(
    ctx: ApiOrganisationHelpersAccess, db: DbSession, person: HelperByPath, paging: Paging
) -> HelperProjectPage:
    """Lists the projects a person was asked for, newest first.

    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session of the request.
    :param person: Person from the path.
    :param paging: Wanted page.
    :return: The page, project and answer per project.
    """
    return HelperProjectPage(
        **paging.of(
            person_projects(db, person, offset=paging.offset, limit=paging.per_page),
            person_project_count(db, person),
            lambda row: HelperProjectOut(
                project_id=row.project.id,
                project_name=row.project.name,
                event_starts_on=row.project.event_starts_on,
                request_id=row.request.id,
                status=row.request.status,
                shifts=row.request.shifts,
                shifts_planned=row.shifts_planned,
            ),
        )
    )


# --- Requests of a project ------------------------------------------------------------------


@router.get("/projects/{project_id}/requests")
def list_helper_requests(
    ctx: ApiOrganisationHelpersAccess,
    db: DbSession,
    project: ProjectByPath,
    answer: Annotated[
        RequestStatus | None, Query(alias="status", description="Only this answer")
    ] = None,
    mine: Annotated[bool, Query(description="Only requests the caller asked")] = False,
    circle: Annotated[str, Query(max_length=200, description="Only this circle")] = "",
    q: Annotated[str, Query(max_length=200, description="Search in the names")] = "",
) -> list[HelperRequestOut]:
    """Lists the request list of a project with last year's answers.

    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :param answer: Only this answer.
    :param mine: Only requests the caller asked ("von mir angefragt").
    :param circle: Only people of this circle.
    :param q: Search text.
    :return: The requests by name.
    """
    chosen = RequestFilter(
        answer.value if answer else "",
        ctx.membership.id if mine and ctx.is_member else None,
        circle,
        q,
    )
    if mine and not ctx.is_member:
        return []
    return [request_out(row) for row in project_requests(db, ctx.group, project, chosen)]


@router.post("/projects/{project_id}/requests", status_code=status.HTTP_201_CREATED)
def create_helper_requests(
    body: HelperRequestInput,
    ctx: ApiOrganisationHelpersAccess,
    db: DbSession,
    project: ProjectByPath,
) -> list[HelperRequestOut]:
    """Puts people of the card index on the request list; people already on it are skipped.

    :param body: People and the answer to start with.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :return: The new requests.
    :raises HTTPException: 422 for a person of another group.
    """
    try:
        created = add_requests(db, ctx.group, project, body.person_ids, body.status, _asker(ctx))
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return [_single_request(db, ctx, request) for request in created]


@router.post("/projects/{project_id}/requests/previous")
def take_over_previous_requests(
    ctx: ApiOrganisationHelpersAccess, db: DbSession, project: ProjectByPath
) -> TakeOverOut:
    """Puts every person of the previous project on the list, open ("Vorjahr übernehmen").

    The notes of the people stay, notes and wishes of last year's requests do not come along.

    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :return: How many requests were added.
    :raises HTTPException: 422 when the project has no previous project.
    """
    try:
        added = take_over_previous(db, ctx.group, project)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return TakeOverOut(added=added)


@router.get(
    "/projects/{project_id}/requests/export",
    response_class=Response,
    responses={
        200: {
            "content": {media: {} for media in FORMATS.values()},
            "description": "The request list as file",
        }
    },
)
def export_helper_requests(
    request: Request,
    ctx: ApiOrganisationHelpersAccess,
    db: DbSession,
    project: ProjectByPath,
    file_format: Annotated[
        Literal["xlsx", "csv"], Query(alias="format", description="`xlsx` or `csv`")
    ] = "xlsx",
) -> Response:
    """Downloads the request list of a project as Excel or CSV file.

    :param request: Current request, for the rate limit.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :param file_format: ``xlsx`` or ``csv``.
    :return: The file.
    """
    enforce(request, "export", str(ctx.user.id))
    content = render(project_requests(db, ctx.group, project), file_format, project)
    name = file_name(ctx.group.slug, project, file_format, today())
    return Response(
        content,
        media_type=FORMATS[file_format],
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


# --- One request ----------------------------------------------------------------------------


@router.get("/helper-requests/{helper_request_id}")
def get_helper_request_api(
    ctx: ApiOrganisationHelpersAccess, db: DbSession, item: HelperRequestByPath
) -> HelperRequestOut:
    """Reads one request.

    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session of the request.
    :param item: Request from the path.
    :return: The request.
    """
    return _single_request(db, ctx, item)


@router.patch("/helper-requests/{helper_request_id}")
def update_helper_request(
    body: HelperRequestPatch,
    ctx: ApiOrganisationHelpersAccess,
    db: DbSession,
    item: HelperRequestByPath,
) -> HelperRequestOut:
    """Changes a request; only the fields sent change.

    Leaving "open" without naming who asked records the caller and today.

    :param body: Fields to change.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session of the request.
    :param item: Request from the path.
    :return: The changed request.
    :raises HTTPException: 422 for a value that breaks a rule or an emptied status.
    """
    sent = body.model_fields_set
    fields = ("status", "requested_by_membership_id", "requested_on", "shifts", "wishes", "note")
    values = RequestValues(
        **{name: getattr(body if name in sent else item, name) for name in fields}
    )
    try:
        update_request(db, ctx.group, item, values, _asker(ctx))
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return _single_request(db, ctx, item)


@router.delete("/helper-requests/{helper_request_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_helper_request(
    ctx: ApiOrganisationHelpersAccess, db: DbSession, item: HelperRequestByPath
) -> Response:
    """Takes a request off the list; the person stays in the card index.

    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session of the request.
    :param item: Request from the path.
    :return: Empty answer.
    """
    delete_request(db, item)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/helper-requests/{helper_request_id}/events")
def list_helper_request_events(
    ctx: ApiOrganisationHelpersAccess,
    db: DbSession,
    paging: Paging,
    item: HelperRequestByPath,
    event: Annotated[str | None, Query(max_length=32, description="Only this event")] = None,
) -> EventPageOut:
    """Returns the history of a request, newest first.

    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session of the request.
    :param paging: Wanted page.
    :param item: Request from the path.
    :param event: Only this event.
    :return: The page.
    """
    kind = history_kind_for(ctx, REQUEST_KIND)
    page_data = events_page(
        db,
        ctx.group.id,
        kind.key,
        item.id,
        event=event,
        page=paging.page,
        page_size=paging.per_page,
    )
    return event_page_out(page_data, paging, kind, may_see_recipients(ctx, kind))


@router.post("/helper-requests/{helper_request_id}/events", status_code=status.HTTP_201_CREATED)
def add_helper_request_correction(
    ctx: ApiOrganisationHelpersAccess,
    db: DbSession,
    item: HelperRequestByPath,
    data: CorrectionInput,
) -> EventOut:
    """Adds a correction to the history of a request; earlier events stay unchanged.

    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session of the request.
    :param item: Request from the path.
    :param data: Text of the correction.
    :return: The new event.
    :raises HTTPException: 422 for a blank note.
    """
    kind = history_kind_for(ctx, REQUEST_KIND, write=True)
    note = data.note.strip()
    if not note:
        raise refused_field("note", _("Bitte eine Notiz angeben."))
    entry = add_correction(db, ctx, kind, item.id, note)
    db.commit()
    return event_out(kind, entry, may_see_recipients(ctx, kind))
