# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for the regulations of the club in the committee (#752).

Below ``/api/v1/g/{slug}/committee/bylaws``: the regulations (statute, rules of procedure, youth
and fee regulation), their versions with the outline (sections and paragraphs), the comparison of
two versions and ``at`` for the version that applied on a day. A personal router of the module
(``load_personal_api_routers``): the registry checks the module switch only, every route names its
right. Reading needs ``ausschuss.satzung``, ``ausschuss.lesen`` or ``ausschuss.vorlagen`` and
shows versions in force and superseded ones; drafts and adopted versions, and regulations that have
none of the public ones yet, exist only for ``ausschuss.vorlagen`` (404 for everybody else). Writing
needs ``ausschuss.vorlagen`` (403 without). Another group, a module switched off and an object of
another regulation answer 404, a rule that is broken or a version that is no draft 422. No other
route of the module opens with ``ausschuss.satzung``.
"""

import uuid
from collections.abc import Sequence
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import Field, model_validator
from sqlalchemy.orm import Session

from tutti.api.models import Omittable, RequestModel, ResponseModel
from tutti.api.versions import SEEN_VERSION, SeenText, version_conflict
from tutti.clock import today
from tutti.date_limits import HistoricDay
from tutti.db import DbSession
from tutti.fingerprint import fingerprint
from tutti.i18n import _
from tutti.models import BylawKind, BylawStatus, CommitteeBylaw, CommitteeBylawVersion
from tutti.modules.ausschuss import bylaw_paste, bylaws
from tutti.modules.ausschuss.access import (
    CONFIDENTIAL,
    READ,
    ApiBylawReadAccess,
    ApiBylawWriteAccess,
    can_maintain_bylaws,
    refuse_assistant,
)
from tutti.modules.ausschuss.api import not_found, unprocessable
from tutti.modules.ausschuss.common import MAX_NAME, MAX_TEXT, CommitteeError
from tutti.modules.ausschuss.loading import decision_in_group

router = APIRouter(prefix="/api/v1/g/{slug}/committee/bylaws", tags=["committee"])


# --- Answers ---------------------------------------------------------------------------------


class CommitteeBylawOut(ResponseModel):
    """A regulation of the club."""

    id: uuid.UUID
    kind: BylawKind = Field(description="`statute`, `procedure`, `youth`, `fees` or `other`")
    title: str
    position: int = Field(description="Place in the list, ascending")
    in_force_version_id: uuid.UUID | None = Field(
        description="The version that applies today; `null` while none does"
    )
    draft_version_id: uuid.UUID | None = Field(
        description="The draft; only for `ausschuss.vorlagen`, `null` for every other reader"
    )
    created_at: datetime
    updated_at: datetime


class CommitteeBylawVersionOut(ResponseModel):
    """A version of a regulation, without its text."""

    id: uuid.UUID
    bylaw_id: uuid.UUID
    status: BylawStatus = Field(
        description="`draft`, `adopted`, `in_force` or `superseded`. A version with a later "
        "`in_force_from` is `in_force` already, the one before it `superseded`; which one applies "
        "today is in `in_force_version_id`: the one with the latest `in_force_from` up to today"
    )
    label: str | None = Field(description='Name, e.g. "Fassung 2027"')
    adopted_on: date | None = Field(description="Day of the decision; `null` for a draft")
    adopted_by: str | None = Field(description='Body that decided, e.g. "Mitgliederversammlung"')
    in_force_from: date | None = Field(description="First day it applies; set when in force")
    decision_id: uuid.UUID | None = Field(
        description="Decision of the committee that adopted it; only for readers of the minutes "
        "(`ausschuss.lesen`) who may see that decision, else `null`"
    )
    based_on_id: uuid.UUID | None = Field(description="Version it was copied from")
    created_at: datetime
    updated_at: datetime


class CommitteeBylawParagraphOut(ResponseModel):
    """A paragraph ("Absatz") of a section."""

    number: str | None = Field(description='"1", "2a" …; `null` for an unnumbered paragraph')
    text: str = Field(description="Restricted Markdown; lists are Markdown lists inside it")


class CommitteeBylawSectionOut(ResponseModel):
    """A section ("Paragraph", §) of a version."""

    number: str = Field(description='As text: "8", "8a"')
    heading: str | None
    paragraphs: list[CommitteeBylawParagraphOut]


class CommitteeBylawVersionDetailOut(CommitteeBylawVersionOut):
    """A version with its outline."""

    sections: list[CommitteeBylawSectionOut]
    version: str = Field(
        description="Changes with the outline, send it with `sections` of the `PATCH`; opaque"
    )


class CommitteeBylawParagraphDiffOut(ResponseModel):
    """A paragraph in a comparison."""

    number: str | None
    change: bylaws.Change = Field(
        description="`added`, `changed`, `removed`, `moved` (same text, other place) or `unchanged`"
    )
    before: str | None = Field(description="Text in the earlier version; `null` when added")
    after: str | None = Field(description="Text in the later version; `null` when removed")


class CommitteeBylawSectionDiffOut(ResponseModel):
    """A section in a comparison."""

    number: str
    change: bylaws.Change = Field(
        description="`added`, `changed` (heading or a paragraph differs), `removed`, `moved` "
        "(only its place differs) or `unchanged`"
    )
    heading_before: str | None
    heading_after: str | None
    paragraphs: list[CommitteeBylawParagraphDiffOut]


class CommitteeBylawDiffOut(ResponseModel):
    """The comparison of two versions of one regulation."""

    from_version: CommitteeBylawVersionOut = Field(description="The earlier version (the path)")
    to_version: CommitteeBylawVersionOut = Field(description="The later version (`to`)")
    sections: list[CommitteeBylawSectionDiffOut] = Field(
        description="Per section number, in the order of the later version; removed sections "
        "stand after the one that preceded them"
    )


# --- Bodies ----------------------------------------------------------------------------------


class CommitteeBylawCreate(RequestModel):
    """A new regulation."""

    kind: BylawKind = Field(description="A group has one `statute` (409 for a second)")
    title: str = Field(max_length=MAX_NAME)
    position: int | None = Field(None, ge=0, le=100_000, description="Place; default last")


class CommitteeBylawPatch(RequestModel):
    """Changes of a regulation; only the fields sent change."""

    kind: Omittable[BylawKind] = None
    title: Omittable[str] = Field(None, max_length=MAX_NAME)
    position: Omittable[int] = Field(None, ge=0, le=100_000)


class CommitteeBylawParagraphIn(RequestModel):
    """A paragraph as sent."""

    number: str | None = Field(None, max_length=20)
    text: str = Field(max_length=MAX_TEXT, description="Restricted Markdown")


class CommitteeBylawSectionIn(RequestModel):
    """A section as sent."""

    number: str = Field(max_length=20, description="Unique in the version")
    heading: str | None = Field(None, max_length=300)
    paragraphs: list[CommitteeBylawParagraphIn] = Field(default_factory=list, max_length=200)


class CommitteeBylawVersionCreate(RequestModel):
    """A new draft; it starts as a copy of the version in force."""

    label: str | None = Field(None, max_length=MAX_NAME)


class CommitteeBylawVersionPatch(RequestModel):
    """Changes of a draft; only the fields sent change."""

    label: str | None = Field(None, max_length=MAX_NAME, description="`null` clears it")
    sections: Omittable[list[CommitteeBylawSectionIn]] = Field(
        None,
        max_length=500,
        description="The whole outline: it replaces the existing one, so send every section "
        "and `version`",
    )
    version: Omittable[SeenText] = Field(
        None, description="Required with `sections`: " + SEEN_VERSION
    )

    @model_validator(mode="after")
    def _outline_names_its_base(self) -> "CommitteeBylawVersionPatch":
        """Requires the version for a new outline.

        :return: The input.
        :raises ValueError: For sections without a version.
        """
        if self.sections is not None and self.version is None:
            raise ValueError("version is required with sections")
        return self


class CommitteeBylawParseIn(RequestModel):
    """Pasted text to turn into an outline."""

    text: str = Field(
        max_length=bylaw_paste.MAX_PASTE,
        description="Plain text copied from a PDF or Word file",
    )


class CommitteeBylawParseOut(ResponseModel):
    """The proposal made from pasted text; nothing is stored."""

    sections: list[CommitteeBylawSectionOut]
    warnings: list[str] = Field(
        description="German hints: missing or doubled section numbers, text before the first §, "
        "sections without text"
    )
    ignored: str = Field(description="Text before the first `§`, which the proposal leaves out")


class CommitteeBylawStatusIn(RequestModel):
    """A step of a version: `adopted` for a draft, `in_force` for an adopted version."""

    status: BylawStatus = Field(description="`adopted` or `in_force`, nothing else (422)")
    adopted_on: HistoricDay | None = Field(None, description="For `adopted`: day of the decision")
    adopted_by: str | None = Field(
        None, max_length=MAX_NAME, description="For `adopted`: body that decided"
    )
    decision_id: uuid.UUID | None = Field(
        None,
        description="For `adopted`: decision of the group that adopted it (422 for an unknown "
        "one, one of another group or without `ausschuss.lesen`); shown again only to readers "
        "of the minutes",
    )
    in_force_from: HistoricDay | None = Field(
        None, description="For `in_force`: first day it applies"
    )


# --- Helpers ---------------------------------------------------------------------------------


def _public_version_exists(db: Session, bylaw: CommitteeBylaw) -> bool:
    """Tells whether a regulation has a version every reader may see.

    :param db: Database session.
    :param bylaw: The regulation.
    :return: ``True`` for a version in force or superseded.
    """
    return bool(bylaws.list_versions(db, bylaw, bylaws.PUBLIC_STATUSES))


def _bylaw_out(db: Session, bylaw: CommitteeBylaw, maintainer: bool) -> CommitteeBylawOut:
    """Converts a regulation.

    :param db: Database session.
    :param bylaw: The regulation.
    :param maintainer: Whether the reader holds ``ausschuss.vorlagen``.
    :return: The answer; the draft is named for a maintainer only.
    """
    versions = bylaws.list_versions(db, bylaw)
    applying = bylaws.applying_version(versions, today())
    return CommitteeBylawOut(
        id=bylaw.id,
        kind=bylaw.kind,
        title=bylaw.title,
        position=bylaw.sort,
        in_force_version_id=applying.id if applying is not None else None,
        draft_version_id=(
            next((each.id for each in versions if each.status == BylawStatus.DRAFT), None)
            if maintainer
            else None
        ),
        created_at=bylaw.created_at,
        updated_at=bylaw.updated_at,
    )


def _version_out(
    version: CommitteeBylawVersion, decision_visible: bool
) -> CommitteeBylawVersionOut:
    """Converts a version.

    :param version: The version.
    :param decision_visible: Whether the reader may see the decision it names.
    :return: The answer.
    """
    return CommitteeBylawVersionOut(
        id=version.id,
        bylaw_id=version.bylaw_id,
        status=version.status,
        label=version.label,
        adopted_on=version.adopted_on,
        adopted_by=version.adopted_by,
        in_force_from=version.in_force_from,
        decision_id=version.decision_id if decision_visible else None,
        based_on_id=version.based_on_id,
        created_at=version.created_at,
        updated_at=version.updated_at,
    )


def _decision_visible(db: Session, ctx: ApiBylawReadAccess, version: CommitteeBylawVersion) -> bool:
    """Tells whether the reader may see the decision a version names.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param version: The version.
    :return: ``True`` for a reader of the minutes who may see that decision.
    """
    if version.decision_id is None or not ctx.can(READ):
        return False
    try:
        decision_in_group(
            db, ctx.group, version.decision_id, can_confidential=ctx.can(CONFIDENTIAL)
        )
    except LookupError:
        return False
    return True


def outline_version(sections: Sequence[CommitteeBylawSectionOut]) -> str:
    """Condenses an outline, so that a client notices a change of somebody else (#1111).

    :param sections: The sections with their paragraphs, in order.
    :return: A short fingerprint.
    """
    return fingerprint([section.model_dump(mode="json") for section in sections])


def _detail_out(
    db: Session, ctx: ApiBylawReadAccess, version: CommitteeBylawVersion
) -> CommitteeBylawVersionDetailOut:
    """Converts a version with its outline.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param version: The version.
    :return: The answer.
    """
    base = _version_out(version, _decision_visible(db, ctx, version))
    sections = [
        CommitteeBylawSectionOut(
            number=section.number,
            heading=section.heading,
            paragraphs=[
                CommitteeBylawParagraphOut(number=each.number, text=each.text)
                for each in section.paragraphs
            ],
        )
        for section in bylaws.outline_of(db, version)
    ]
    return CommitteeBylawVersionDetailOut(
        **base.model_dump(),
        sections=sections,
        version=outline_version(sections),
    )


def get_bylaw(bylaw_id: uuid.UUID, ctx: ApiBylawReadAccess, db: DbSession) -> CommitteeBylaw:
    """Loads the regulation of the path from the group.

    :param bylaw_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The regulation.
    :raises HTTPException: 404 for one of another group and, for a reader without
        ``ausschuss.vorlagen``, for one without a version in force or superseded.
    """
    try:
        bylaw = bylaws.bylaw_in_group(db, ctx.group, bylaw_id)
    except LookupError:
        raise not_found() from None
    if not can_maintain_bylaws(ctx) and not _public_version_exists(db, bylaw):
        raise not_found()
    return bylaw


BylawByPath = Annotated[CommitteeBylaw, Depends(get_bylaw)]


def get_version(
    version_id: uuid.UUID, bylaw: BylawByPath, ctx: ApiBylawReadAccess, db: DbSession
) -> CommitteeBylawVersion:
    """Loads the version of the path from the regulation.

    :param version_id: Id from the path.
    :param bylaw: The regulation of the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The version.
    :raises HTTPException: 404 for one of another regulation and, for a reader without
        ``ausschuss.vorlagen``, for a draft or an adopted one.
    """
    try:
        version = bylaws.version_of(db, bylaw, version_id)
    except LookupError:
        raise not_found() from None
    if version.status not in bylaws.PUBLIC_STATUSES and not can_maintain_bylaws(ctx):
        raise not_found()
    return version


VersionByPath = Annotated[CommitteeBylawVersion, Depends(get_version)]


def _failed(db: Session, error: CommitteeError) -> HTTPException:
    """Rolls back and turns a rejected value into the answer.

    :param db: Database session.
    :param error: The error of a service.
    :return: 422 with the message.
    """
    db.rollback()
    return unprocessable(error)


# --- Regulations -----------------------------------------------------------------------------


@router.get("")
def list_bylaws_api(ctx: ApiBylawReadAccess, db: DbSession) -> list[CommitteeBylawOut]:
    """Lists the regulations of the group.

    :param ctx: Group context with ``ausschuss.satzung``, ``ausschuss.lesen`` or
        ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: The regulations, the statute first; without ``ausschuss.vorlagen`` only those with a
        version in force or superseded.
    """
    maintainer = can_maintain_bylaws(ctx)
    return [
        _bylaw_out(db, each, maintainer)
        for each in bylaws.list_bylaws(db, ctx.group.id)
        if maintainer or _public_version_exists(db, each)
    ]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_bylaw_api(
    ctx: ApiBylawWriteAccess, body: CommitteeBylawCreate, db: DbSession
) -> CommitteeBylawOut:
    """Creates a regulation without versions.

    :param body: Kind, title and place.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: The regulation.
    :raises HTTPException: 422 for a second statute or an empty title.
    """
    try:
        bylaw = bylaws.create_bylaw(db, ctx.group, body.kind, body.title, body.position)
    except CommitteeError as error:
        raise _failed(db, error) from None
    db.commit()
    return _bylaw_out(db, bylaw, True)


@router.get("/{bylaw_id}")
def get_bylaw_api(bylaw: BylawByPath, ctx: ApiBylawReadAccess, db: DbSession) -> CommitteeBylawOut:
    """Shows a regulation.

    :param bylaw: The regulation of the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The regulation.
    :raises HTTPException: 404 for another group's, or one without a public version for a reader
        without ``ausschuss.vorlagen``.
    """
    return _bylaw_out(db, bylaw, can_maintain_bylaws(ctx))


@router.patch("/{bylaw_id}")
def update_bylaw_api(
    ctx: ApiBylawWriteAccess, body: CommitteeBylawPatch, bylaw: BylawByPath, db: DbSession
) -> CommitteeBylawOut:
    """Changes title, kind or place of a regulation.

    :param body: Fields to change.
    :param bylaw: The regulation of the path.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: The regulation.
    :raises HTTPException: 422 for a second statute or an empty title.
    """
    try:
        bylaws.update_bylaw(db, bylaw, title=body.title, kind=body.kind, sort=body.position)
    except CommitteeError as error:
        raise _failed(db, error) from None
    db.commit()
    return _bylaw_out(db, bylaw, True)


@router.delete("/{bylaw_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_bylaw_api(ctx: ApiBylawWriteAccess, bylaw: BylawByPath, db: DbSession) -> Response:
    """Deletes a regulation that has no version beyond drafts.

    :param bylaw: The regulation of the path.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: Empty answer.
    :raises HTTPException: 422 when a version is adopted, in force or superseded.
    """
    try:
        bylaws.delete_bylaw(db, bylaw)
    except CommitteeError as error:
        raise _failed(db, error) from None
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Versions --------------------------------------------------------------------------------


@router.get("/{bylaw_id}/at")
def bylaw_at_api(
    bylaw: BylawByPath,
    ctx: ApiBylawReadAccess,
    db: DbSession,
    day: Annotated[date | None, Query(description="Day, default today")] = None,
) -> CommitteeBylawVersionDetailOut:
    """Shows the version that applied on a day, with its outline.

    :param bylaw: The regulation of the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param day: The day (`YYYY-MM-DD`), default today.
    :return: The version.
    :raises HTTPException: 404 when no version applied on that day yet.
    """
    version = bylaws.version_at(db, bylaw, day or today())
    if version is None:
        raise not_found()
    return _detail_out(db, ctx, version)


@router.get("/{bylaw_id}/versions")
def list_bylaw_versions_api(
    bylaw: BylawByPath, ctx: ApiBylawReadAccess, db: DbSession
) -> list[CommitteeBylawVersionOut]:
    """Lists the versions of a regulation, the newest first.

    :param bylaw: The regulation of the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: Versions in force or superseded; with ``ausschuss.vorlagen`` also draft and adopted.
    """
    statuses = None if can_maintain_bylaws(ctx) else bylaws.PUBLIC_STATUSES
    return [
        _version_out(each, _decision_visible(db, ctx, each))
        for each in bylaws.list_versions(db, bylaw, statuses)
    ]


@router.post("/{bylaw_id}/versions", status_code=status.HTTP_201_CREATED)
def create_version_api(
    ctx: ApiBylawWriteAccess,
    body: CommitteeBylawVersionCreate,
    bylaw: BylawByPath,
    db: DbSession,
) -> CommitteeBylawVersionDetailOut:
    """Starts a draft as a copy of the version in force (empty when there is none).

    :param body: Name of the version.
    :param bylaw: The regulation of the path.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: The draft with its outline.
    :raises HTTPException: 422 when the regulation has a draft already.
    """
    try:
        version = bylaws.create_version(db, bylaw, ctx.user, body.label)
    except CommitteeError as error:
        raise _failed(db, error) from None
    db.commit()
    return _detail_out(db, ctx, version)


@router.get("/{bylaw_id}/versions/{version_id}")
def get_version_api(
    version: VersionByPath, ctx: ApiBylawReadAccess, db: DbSession
) -> CommitteeBylawVersionDetailOut:
    """Shows a version with its outline.

    :param version: The version of the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The version, sections and paragraphs in order.
    :raises HTTPException: 404 for a draft or an adopted version without ``ausschuss.vorlagen``.
    """
    return _detail_out(db, ctx, version)


@router.patch("/{bylaw_id}/versions/{version_id}")
def update_version_api(
    ctx: ApiBylawWriteAccess,
    body: CommitteeBylawVersionPatch,
    version: VersionByPath,
    db: DbSession,
) -> CommitteeBylawVersionDetailOut:
    """Changes the name and the outline of a draft.

    :param body: Fields to change; `sections` replaces the whole outline.
    :param version: The version of the path.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: The draft as it is now.
    :raises HTTPException: 422 for a version that is no draft or an outline that breaks a rule,
        409 when the outline changed since the `version` sent.
    """
    sent = body.model_dump(exclude_unset=True)
    try:
        if "label" in sent:
            bylaws.update_version_label(db, version, body.label)
        if body.sections is not None:
            version = bylaws.lock_version(db, version)
            if _detail_out(db, ctx, version).version != body.version:
                raise version_conflict(db)
            bylaws.replace_outline(
                db,
                version,
                [
                    bylaws.SectionInput(
                        section.number,
                        section.heading,
                        [
                            bylaws.ParagraphInput(each.text, each.number)
                            for each in section.paragraphs
                        ],
                    )
                    for section in body.sections
                ],
            )
    except CommitteeError as error:
        raise _failed(db, error) from None
    db.commit()
    return _detail_out(db, ctx, version)


@router.delete("/{bylaw_id}/versions/{version_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_version_api(ctx: ApiBylawWriteAccess, version: VersionByPath, db: DbSession) -> Response:
    """Deletes a draft.

    :param version: The version of the path.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: Empty answer.
    :raises HTTPException: 422 for a version that is no draft.
    """
    try:
        bylaws.delete_version(db, version)
    except CommitteeError as error:
        raise _failed(db, error) from None
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{bylaw_id}/versions/{version_id}/parse")
def parse_version_text_api(
    ctx: ApiBylawWriteAccess, body: CommitteeBylawParseIn, version: VersionByPath
) -> CommitteeBylawParseOut:
    """Turns pasted text into an outline proposal without storing anything.

    Store the proposal, corrected if need be, with `PATCH` of the version (`sections`).

    :param body: The pasted text.
    :param version: The version of the path.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :return: Sections, warnings and the text before the first section.
    :raises HTTPException: 422 for a version that is no draft.
    """
    try:
        bylaws.require_draft(version)
    except CommitteeError as error:
        raise unprocessable(error) from None
    parsed = bylaw_paste.parse_bylaw_text(body.text)
    return CommitteeBylawParseOut(
        sections=[
            CommitteeBylawSectionOut(
                number=section.number,
                heading=section.heading,
                paragraphs=[
                    CommitteeBylawParagraphOut(number=each.number, text=each.text)
                    for each in section.paragraphs
                ],
            )
            for section in parsed.sections
        ],
        warnings=parsed.warnings,
        ignored=parsed.ignored,
    )


@router.post("/{bylaw_id}/versions/{version_id}/status")
def set_version_status_api(
    ctx: ApiBylawWriteAccess,
    body: CommitteeBylawStatusIn,
    version: VersionByPath,
    db: DbSession,
) -> CommitteeBylawVersionDetailOut:
    """Takes the next step of a version: `adopted` for a draft, `in_force` for an adopted one.

    Putting a version in force supersedes the one in force until now.

    :param body: Target status and the details that belong to it.
    :param version: The version of the path.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: The version as it is now.
    :raises HTTPException: 403 for an AI assistant (decision of #602: adopting and putting in
        force stay with the member), 422 for a step that is not next, a missing day, a version
        without sections or a decision that is unknown, of another group or not visible to the
        caller.
    """
    refuse_assistant(ctx, _("Das Beschließen und Inkraftsetzen einer Fassung"))
    try:
        if body.status == BylawStatus.ADOPTED:
            decision_id = None
            if body.decision_id is not None:
                try:
                    if not ctx.can(READ):
                        raise LookupError(body.decision_id)
                    decision_id = decision_in_group(
                        db,
                        ctx.group,
                        body.decision_id,
                        can_confidential=ctx.can(CONFIDENTIAL),
                    ).id
                except LookupError:
                    raise CommitteeError(
                        _("Der Beschluss wurde nicht gefunden."), "decision_id"
                    ) from None
            bylaws.adopt_version(
                db,
                version,
                adopted_on=body.adopted_on,
                adopted_by=body.adopted_by,
                decision_id=decision_id,
            )
        elif body.status == BylawStatus.IN_FORCE:
            bylaws.put_in_force(db, version, in_force_from=body.in_force_from)
        else:
            raise CommitteeError(
                _("Möglich sind nur die Status „beschlossen“ und „in Kraft“."), "status"
            )
    except CommitteeError as error:
        raise _failed(db, error) from None
    db.commit()
    return _detail_out(db, ctx, version)


@router.get("/{bylaw_id}/versions/{version_id}/diff")
def diff_versions_api(
    version: VersionByPath,
    bylaw: BylawByPath,
    ctx: ApiBylawReadAccess,
    db: DbSession,
    to_version_id: Annotated[
        uuid.UUID, Query(description="Id of the later version of the same regulation")
    ],
) -> CommitteeBylawDiffOut:
    """Compares two versions of a regulation per section and paragraph.

    :param version: The earlier version of the path.
    :param bylaw: The regulation of the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param to_version_id: The version to compare with.
    :return: The sections in the order of the later version, each with its paragraphs.
    :raises HTTPException: 404 when `to_version_id` is not a version of this regulation
        the caller may see.
    """
    other = get_version(to_version_id, bylaw, ctx, db)
    return CommitteeBylawDiffOut(
        from_version=_version_out(version, _decision_visible(db, ctx, version)),
        to_version=_version_out(other, _decision_visible(db, ctx, other)),
        sections=[
            CommitteeBylawSectionDiffOut(
                number=section.number,
                change=section.change,
                heading_before=section.heading_before,
                heading_after=section.heading_after,
                paragraphs=[
                    CommitteeBylawParagraphDiffOut(
                        number=each.number, change=each.change, before=each.before, after=each.after
                    )
                    for each in section.paragraphs
                ],
            )
            for section in bylaws.compare(
                bylaws.outline_of(db, version), bylaws.outline_of(db, other)
            )
        ],
    )
