# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup pages of the regulations of the club (#752), below ``/committee/bylaws``.

``/bylaws`` lists the regulations (statute, rules of procedure, …), ``/bylaws/{id}`` shows one with
its versions and starts a new draft, ``/bylaws/{id}/versions/{vid}`` shows a version. A draft is
edited there: sections and paragraphs are added, changed, moved and removed, pasted text replaces
the outline after a preview, and the steps "adopted" and "in force" are taken. Every change of the
outline reads the stored outline, changes it in memory and writes the whole of it through
``bylaws.replace_outline``, so the history records it once and a rule of the service holds for the
pages as for the API. Sections and paragraphs are addressed by their place in the outline, because
a written outline gets new ids.

The forms are modals (#760). Their content comes from ``…/form/{form_name}`` (htmx) into one shared
dialog, so a page with fifty paragraphs does not hold fifty dialogs. What a refused form of it held
comes back on the page (#1314, ``TypedEntry``): the dialog is empty after a redirect, so
``modal-retry.js`` has no form to fill, and a paragraph of a statute is too long to type twice.

Everything needs ``ausschuss.vorlagen`` (403 without); a regulation or version of another group
answers 404; a version that is no draft refuses every change. AI assistants have no web pages, so
the rule of #602 (no adopting by an assistant) is kept by the API only.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.db import DbSession
from tutti.error_codes import coded, is_outdated
from tutti.flash import flash
from tutti.forms import errors_at
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _, _l
from tutti.models import BylawKind, BylawStatus, CommitteeBylaw, CommitteeBylawVersion
from tutti.modules.ausschuss import bylaw_paste, bylaws
from tutti.modules.ausschuss.access import CONFIDENTIAL, CommitteeTemplatesAccess
from tutti.modules.ausschuss.bylaws import ParagraphInput, SectionInput
from tutti.modules.ausschuss.common import CommitteeError
from tutti.modules.ausschuss.decisions import decision_number, list_decisions, visible_decision
from tutti.modules.ausschuss.loading import decision_in_group
from tutti.modules.ausschuss.setup_forms import committee_path, moved, parse_date, refuse
from tutti.parts import is_number
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/committee", tags=["committee"])

# Names the pages show for the kinds and statuses
KIND_LABELS = {
    BylawKind.STATUTE: _l("Satzung"),
    BylawKind.PROCEDURE: _l("Geschäftsordnung"),
    BylawKind.YOUTH: _l("Jugendordnung"),
    BylawKind.FEES: _l("Beitragsordnung"),
    BylawKind.OTHER: _l("Sonstige Ordnung"),
}
STATUS_LABELS = {
    BylawStatus.DRAFT: _l("Entwurf"),
    BylawStatus.ADOPTED: _l("Beschlossen"),
    BylawStatus.IN_FORCE: _l("In Kraft"),
    BylawStatus.SUPERSEDED: _l("Abgelöst"),
}
# Forms the shared dialog loads
FORM_KINDS = ("section", "paragraph", "paste", "adopt", "force", "label")
# Decisions offered when a version is marked as adopted
MAX_DECISION_CHOICES = 200


class BylawForm(BaseModel):
    """Fields of a regulation."""

    kind: str = ""
    title: str = ""


class LabelForm(BaseModel):
    """Name of a version."""

    label: str = ""


class SectionForm(BaseModel):
    """Number and heading of a section."""

    number: str = ""
    heading: str = ""
    stamp: str = ""
    place: str = ""


class ParagraphForm(BaseModel):
    """Number and text of a paragraph."""

    number: str = ""
    text: str = ""
    stamp: str = ""
    place: str = ""


class MoveForm(BaseModel):
    """The direction to move an entry: ``up`` or ``down``."""

    direction: str = ""
    stamp: str = ""


class StampForm(BaseModel):
    """The state of the outline the person saw, for the buttons without other fields."""

    stamp: str = ""


class AdoptForm(BaseModel):
    """The decision that adopted a version."""

    adopted_on: str = ""
    adopted_by: str = ""
    decision: str = ""


class ForceForm(BaseModel):
    """The day a version comes in force."""

    in_force_from: str = ""


# Longest text that names the place of an entry: the number and heading of a section and some words
MAX_PLACE = 400


@dataclass(frozen=True)
class TypedField:
    """One field of a refused form with what was typed.

    :ivar name: Name in the form.
    :ivar label: Label on the page, translated.
    :ivar value: What was typed.
    :ivar limit: Highest length the form accepts.
    :ivar rows: Lines of the text field, ``0`` for a single line.
    """

    name: str
    label: str
    value: str
    limit: int
    rows: int = 0


@dataclass(frozen=True)
class TypedEntry:
    """What a form of the shared dialog sent, to show it again when it is refused (#1314).

    :ivar action: Path of the form below the version, e.g. ``/sections/1``.
    :ivar fields: The fields somebody typed into.
    :ivar stamp: Stamp of the outline the form was opened on; sent again unchanged, so a change in
        between is still noticed.
    :ivar place: What the form was opened for (``_place_of``), empty when it did not say so.
    :ivar replaces: Whether the form replaces the whole outline and asks before.
    """

    action: str
    fields: tuple[TypedField, ...]
    stamp: str = ""
    place: str = ""
    replaces: bool = False


def typed_section(action: str, form: SectionForm) -> TypedEntry:
    """Keeps number and heading of a section.

    :param action: Path of the form below the version.
    :param form: The form as sent.
    :return: The entry to show again.
    """
    return TypedEntry(
        action,
        (
            TypedField("number", _("Nummer"), form.number, 20),
            TypedField("heading", _("Überschrift"), form.heading, 300),
        ),
        form.stamp,
        form.place[:MAX_PLACE],
    )


def typed_paragraph(action: str, form: ParagraphForm) -> TypedEntry:
    """Keeps number and text of a paragraph.

    :param action: Path of the form below the version.
    :param form: The form as sent.
    :return: The entry to show again.
    """
    return TypedEntry(
        action,
        (
            TypedField("number", _("Nummer"), form.number, 20),
            TypedField("text", _("Text"), form.text, 50_000, rows=8),
        ),
        form.stamp,
        form.place[:MAX_PLACE],
    )


def bylaws_page(ctx: GroupContext) -> str:
    """Builds the path of the list of regulations.

    :param ctx: Group context.
    :return: ``/g/<slug>/committee/bylaws``.
    """
    return committee_path(ctx, "/bylaws")


def bylaw_page(ctx: GroupContext, bylaw: CommitteeBylaw) -> str:
    """Builds the path of the page of one regulation.

    :param ctx: Group context.
    :param bylaw: The regulation.
    :return: ``/g/<slug>/committee/bylaws/<id>``.
    """
    return f"{bylaws_page(ctx)}/{bylaw.id}"


def version_page(ctx: GroupContext, version: CommitteeBylawVersion) -> str:
    """Builds the path of the page of one version.

    :param ctx: Group context.
    :param version: The version.
    :return: ``/g/<slug>/committee/bylaws/<id>/versions/<vid>``.
    """
    return f"{bylaws_page(ctx)}/{version.bylaw_id}/versions/{version.id}"


def get_bylaw(
    committee_bylaw_id: uuid.UUID, ctx: CommitteeTemplatesAccess, db: DbSession
) -> CommitteeBylaw:
    """Loads the regulation of the path from the group.

    :param committee_bylaw_id: Id from the path.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: The regulation.
    :raises HTTPException: 404 for one of another group.
    """
    try:
        return bylaws.bylaw_in_group(db, ctx.group, committee_bylaw_id)
    except LookupError:
        raise not_found() from None


BylawByPath = Annotated[CommitteeBylaw, Depends(get_bylaw)]


def get_version(
    committee_bylaw_version_id: uuid.UUID, bylaw: BylawByPath, db: DbSession
) -> CommitteeBylawVersion:
    """Loads the version of the path from the regulation.

    :param committee_bylaw_version_id: Id from the path.
    :param bylaw: The regulation of the path.
    :param db: Database session of the request.
    :return: The version.
    :raises HTTPException: 404 for one of another regulation.
    """
    try:
        return bylaws.version_of(db, bylaw, committee_bylaw_version_id)
    except LookupError:
        raise not_found() from None


VersionByPath = Annotated[CommitteeBylawVersion, Depends(get_version)]

# The outline in memory: ``[number, heading, [[paragraph number, text], …]]`` per section
Outline = list[list]


def load_outline(db: Session, version: CommitteeBylawVersion) -> Outline:
    """Reads the stored outline of a version as lists that can be changed.

    :param db: Database session.
    :param version: The version.
    :return: One entry per section in order.
    """
    return [
        [section.number, section.heading, [[each.number, each.text] for each in section.paragraphs]]
        for section in bylaws.outline_of(db, version)
    ]


def _section_at(outline: Outline, position: int) -> list:
    """Takes the section at a place of the outline.

    :param outline: The outline.
    :param position: Place from 0.
    :return: The section entry.
    :raises HTTPException: 404 when there is no such section.
    """
    if not 0 <= position < len(outline):
        raise not_found()
    return outline[position]


def _paragraph_at(section: list, index: int) -> list:
    """Takes the paragraph at a place of a section.

    :param section: The section entry.
    :param index: Place from 0.
    :return: The paragraph entry.
    :raises HTTPException: 404 when there is no such paragraph.
    """
    if not 0 <= index < len(section[2]):
        raise not_found()
    return section[2][index]


def outline_stamp(version: CommitteeBylawVersion) -> str:
    """Names the state of the outline of a version, for the check against a concurrent change.

    Every write of the outline sets ``updated_at``; the pages carry the value as a hidden field
    and a change with another value is refused.

    :param version: The version.
    :return: The time of the last change as text.
    """
    return version.updated_at.isoformat()


def change_outline(
    request: Request,
    ctx: GroupContext,
    db: Session,
    version: CommitteeBylawVersion,
    stamp: str,
    change: Callable[[Outline], tuple[Outline, str]],
    message: str | None,
    typed: TypedEntry | None = None,
) -> HTMLResponse | RedirectResponse:
    """Locks the version, checks the stamp, changes the stored outline and writes it.

    The lock comes before the outline is read, so two changes run one after the other and the
    second works on what the first wrote. A change sent from an older state (another stamp) is
    refused and nothing is written; the answer shows the current outline and what was typed.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param version: The draft.
    :param stamp: Stamp of the outline the person saw (``outline_stamp``).
    :param change: Changes the outline it gets and returns the outline to write and the fragment of
        the page to return to; may raise 404 for a place that does not exist and
        ``CommitteeError`` for an entry it cannot use.
    :param message: Toast after success, ``None`` for none.
    :param typed: What was typed, ``None`` for the buttons without a text.
    :return: Redirect to the version; the answer of ``refuse_typed`` when refused.
    """
    version = bylaws.lock_version(db, version)
    try:
        bylaws.require_draft(version)
        if stamp != outline_stamp(version):
            raise coded(
                CommitteeError(
                    _("Der Entwurf wurde inzwischen geändert. Bitte sieh ihn dir noch einmal an.")
                ),
                "version_conflict",
            )
        outline, anchor = change(load_outline(db, version))
    except CommitteeError as error:
        db.rollback()
        return refuse_typed(request, ctx, db, version, error, typed)
    return save_outline(request, ctx, db, version, outline, message, anchor, typed)


def save_outline(
    request: Request,
    ctx: GroupContext,
    db: Session,
    version: CommitteeBylawVersion,
    outline: Outline,
    message: str | None,
    anchor: str = "",
    typed: TypedEntry | None = None,
) -> HTMLResponse | RedirectResponse:
    """Writes the whole outline and answers with the page of the version.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param version: The draft.
    :param outline: The outline to write.
    :param message: Toast after success, ``None`` for none.
    :param anchor: Fragment of the page to return to, without ``#``.
    :param typed: What was typed, ``None`` for the buttons without a text.
    :return: Redirect to the version; the answer of ``refuse_typed`` when the service refused.
    """
    try:
        bylaws.replace_outline(
            db,
            version,
            [
                SectionInput(
                    number,
                    heading,
                    [
                        ParagraphInput(text, paragraph_number)
                        for paragraph_number, text in paragraphs
                    ],
                )
                for number, heading, paragraphs in outline
            ],
        )
    except CommitteeError as error:
        db.rollback()
        return refuse_typed(request, ctx, db, version, error, typed)
    db.commit()
    if message:
        flash(request, message)
    return redirect_to(version_page(ctx, version) + (f"#{anchor}" if anchor else ""))


def refuse_typed(
    request: Request,
    ctx: GroupContext,
    db: Session,
    version: CommitteeBylawVersion,
    error: CommitteeError,
    typed: TypedEntry | None,
) -> HTMLResponse | RedirectResponse:
    """Answers a refused form of the shared dialog without losing what was typed (#1314).

    The page of the version comes with the reason and the text above the outline. A mistake in the
    entry can be corrected there. After a change in between, or when the version is no draft any
    more, the text can only be copied: the places of the outline may have moved, so the old form
    could change another paragraph than the one it was opened on.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session, rolled back.
    :param version: The version.
    :param error: Why it was refused.
    :param typed: What was typed; without it a redirect with a toast is enough.
    :return: The page with status 422 (can be corrected) or 409, or the redirect.
    """
    if typed is None:
        return refuse(request, error, version_page(ctx, version))
    return render_version(request, ctx, db, version, error, typed)


def _refused_at(error: CommitteeError, typed: TypedEntry) -> dict[str, str]:
    """Puts a refusal to the field of the form it is about (#1264).

    The service checks the whole outline and names a place in it, e.g. ``sections.2.number``. The
    stored part was fine before, so the mistake is in what the form sent under that name; a form
    with a single field has no other place.

    :param error: The refusal.
    :param typed: What the form sent.
    :return: The message by the name of the field.
    """
    names = [each.name for each in typed.fields]
    last = (error.field or "").rpartition(".")[2]
    if last not in names and len(names) == 1:
        last = names[0]
    return errors_at(error, {error.field or "": last})


def render_version(
    request: Request,
    ctx: GroupContext,
    db: Session,
    version: CommitteeBylawVersion,
    error: CommitteeError | None = None,
    typed: TypedEntry | None = None,
) -> HTMLResponse:
    """Renders the page of a version, after a refusal with what was typed.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param version: The version.
    :param error: Why a form was refused, ``None`` for the plain page.
    :param typed: What the refused form held.
    :return: The page; 422 when the entry can be corrected, 409 when it can only be copied.
    """
    bylaw = bylaws.bylaw_in_group(db, ctx.group, version.bylaw_id)
    decision = visible_decision(db, version.decision_id, ctx.can(CONFIDENTIAL))
    editable = version.status == BylawStatus.DRAFT
    outdated = error is not None and is_outdated(error)
    correctable = editable and not outdated
    status_code = 200
    if error is not None:
        status_code = 422 if correctable else 409
    return templates.TemplateResponse(
        request,
        "ausschuss/bylaw_version.html",
        {
            "ctx": ctx,
            "bylaw": bylaw,
            "version": version,
            "status": bylaws.shown_statuses(bylaws.list_versions(db, bylaw), today())[version.id],
            "outline": bylaws.outline_of(db, version),
            "editable": editable,
            "decision": decision,
            "decision_number": decision_number(decision) if decision else None,
            "kind_labels": KIND_LABELS,
            "status_labels": STATUS_LABELS,
            "base": bylaws_page(ctx),
            "bylaw_url": bylaw_page(ctx, bylaw),
            "page": version_page(ctx, version),
            "pdf_url": (f"{committee_path(ctx, '/satzung')}/{bylaw.id}/versions/{version.id}.pdf"),
            "stamp": outline_stamp(version),
            "error": error,
            "errors": _refused_at(error, typed) if error and typed else {},
            "typed": typed,
            "correctable": correctable,
        },
        status_code=status_code,
    )


def _place_of(section: list | None, paragraph: list | None = None, *, adds: bool = False) -> str:
    """Names what a form of the dialog is opened for, to tell it again after a refusal (#1314).

    The form carries the text as a hidden field. After a change in between it cannot be worked out
    any more: the stored outline is the new one, and another section may stand at the old place.

    :param section: The section of the form as shown, ``None`` for a new one.
    :param paragraph: The paragraph to change.
    :param adds: Whether the form adds a paragraph to the section.
    :return: Text for the page.
    """
    if section is None:
        return _("Neuer Paragraph")
    name = f"{section[0]} {section[1] or ''}".strip()
    if adds:
        return _("Neuer Absatz in § {section}").format(section=name)
    if paragraph is None:
        return _("Geänderter Paragraph, vorher § {section}").format(section=name)
    if paragraph[0]:
        return _("Geänderter Absatz ({number}) in § {section}").format(
            number=paragraph[0], section=name
        )
    return _("Geänderter Absatz in § {section}").format(section=name)


def _next_number(numbers: list[str | None]) -> str:
    """Suggests the number after the last numeric one.

    :param numbers: Numbers of sections or paragraphs in order.
    :return: One more than the highest plain number, ``1`` for none.
    """
    plain = [int(each) for each in numbers if each and is_number(each)]
    return str(max(plain) + 1) if plain else "1"


# --- Regulations -----------------------------------------------------------------------------


@router.get("/bylaws", response_class=HTMLResponse)
def list_bylaws_page(
    request: Request, ctx: CommitteeTemplatesAccess, db: DbSession
) -> HTMLResponse:
    """Lists the regulations with the version in force and whether a draft exists.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: The page.
    """
    rows = []
    for bylaw in bylaws.list_bylaws(db, ctx.group.id):
        versions = bylaws.list_versions(db, bylaw)
        rows.append(
            (
                bylaw,
                bylaws.applying_version(versions, today()),
                bylaws.upcoming_version(versions, today()),
                next((each for each in versions if each.status == BylawStatus.DRAFT), None),
                len(versions),
            )
        )
    statute_taken = any(bylaw.kind == BylawKind.STATUTE for bylaw, *_rest in rows)
    return templates.TemplateResponse(
        request,
        "ausschuss/bylaws.html",
        {
            "ctx": ctx,
            "rows": rows,
            "kind_labels": KIND_LABELS,
            "kinds": [
                each for each in BylawKind if not (statute_taken and each == BylawKind.STATUTE)
            ],
            "base": bylaws_page(ctx),
        },
    )


def _kind_of(value: str) -> BylawKind:
    """Reads the kind of a regulation from a selection.

    :param value: Text of the selection.
    :return: The kind.
    :raises CommitteeError: for a text that is no kind.
    """
    try:
        return BylawKind(value)
    except ValueError:
        raise CommitteeError(_("Bitte eine Art wählen."), "kind") from None


@router.post("/bylaws", response_model=None)
def create_bylaw_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    form: Annotated[BylawForm, Form()],
) -> RedirectResponse:
    """Creates a regulation without versions.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param form: Kind and title.
    :return: Redirect to the new regulation, or back to the list with a toast.
    """
    try:
        bylaw = bylaws.create_bylaw(db, ctx.group, _kind_of(form.kind), form.title)
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, bylaws_page(ctx))
    db.commit()
    flash(request, _("Ordnung „{title}“ angelegt.").format(title=bylaw.title))
    return redirect_to(bylaw_page(ctx, bylaw))


@router.get("/bylaws/{committee_bylaw_id}", response_class=HTMLResponse)
def show_bylaw(
    request: Request, ctx: CommitteeTemplatesAccess, db: DbSession, bylaw: BylawByPath
) -> HTMLResponse:
    """Shows a regulation with its versions, the newest first.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param bylaw: Regulation from the path.
    :return: The page.
    """
    versions = bylaws.list_versions(db, bylaw)
    statute_other = any(
        each.kind == BylawKind.STATUTE and each.id != bylaw.id
        for each in bylaws.list_bylaws(db, ctx.group.id)
    )
    return templates.TemplateResponse(
        request,
        "ausschuss/bylaw.html",
        {
            "ctx": ctx,
            "bylaw": bylaw,
            "versions": versions,
            "statuses": bylaws.shown_statuses(versions, today()),
            "has_draft": any(each.status == BylawStatus.DRAFT for each in versions),
            "has_kept": any(each.status != BylawStatus.DRAFT for each in versions),
            "kind_labels": KIND_LABELS,
            "status_labels": STATUS_LABELS,
            "kinds": [
                each for each in BylawKind if not (statute_other and each == BylawKind.STATUTE)
            ],
            "base": bylaws_page(ctx),
            "page": bylaw_page(ctx, bylaw),
            "read_base": f"{committee_path(ctx, '/satzung')}/{bylaw.id}",
        },
    )


@router.post("/bylaws/{committee_bylaw_id}", response_model=None)
def update_bylaw_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    bylaw: BylawByPath,
    form: Annotated[BylawForm, Form()],
) -> RedirectResponse:
    """Changes title and kind of a regulation.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param bylaw: Regulation from the path.
    :param form: Kind and title.
    :return: Redirect to the regulation, with a toast.
    """
    try:
        bylaws.update_bylaw(db, bylaw, title=form.title, kind=_kind_of(form.kind))
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, bylaw_page(ctx, bylaw))
    db.commit()
    flash(request, _("Ordnung gespeichert."))
    return redirect_to(bylaw_page(ctx, bylaw))


@router.post("/bylaws/{committee_bylaw_id}/delete", response_model=None)
def delete_bylaw_route(
    request: Request, ctx: CommitteeTemplatesAccess, db: DbSession, bylaw: BylawByPath
) -> RedirectResponse:
    """Deletes a regulation that never applied, with its drafts.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param bylaw: Regulation from the path.
    :return: Redirect to the list, with a toast; a toast with the reason when versions stay.
    """
    title = bylaw.title
    try:
        bylaws.delete_bylaw(db, bylaw)
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, bylaw_page(ctx, bylaw))
    db.commit()
    flash(request, _("Ordnung „{title}“ gelöscht.").format(title=title))
    return redirect_to(bylaws_page(ctx))


# --- Versions --------------------------------------------------------------------------------


@router.post("/bylaws/{committee_bylaw_id}/versions", response_model=None)
def create_version_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    bylaw: BylawByPath,
    form: Annotated[LabelForm, Form()],
) -> RedirectResponse:
    """Starts a draft as a copy of the version in force.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param bylaw: Regulation from the path.
    :param form: Name of the new version.
    :return: Redirect to the draft, or back to the regulation with a toast.
    """
    try:
        draft = bylaws.create_version(db, bylaw, ctx.user, form.label)
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, bylaw_page(ctx, bylaw))
    db.commit()
    flash(request, _("Neue Fassung angelegt."))
    return redirect_to(version_page(ctx, draft))


@router.get("/bylaws/{committee_bylaw_id}/versions/{committee_bylaw_version_id}")
def show_version(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    version: VersionByPath,
) -> HTMLResponse:
    """Shows a version with its outline; a draft with the buttons to edit it.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param version: Version from the path.
    :return: The page.
    """
    return render_version(request, ctx, db, version)


@router.post(
    "/bylaws/{committee_bylaw_id}/versions/{committee_bylaw_version_id}/label", response_model=None
)
def rename_version_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    version: VersionByPath,
    form: Annotated[LabelForm, Form()],
) -> HTMLResponse | RedirectResponse:
    """Renames a draft.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param version: Version from the path.
    :param form: The new name.
    :return: Redirect to the version, with a toast, or its page with the name when refused.
    """
    try:
        bylaws.update_version_label(db, version, form.label)
    except CommitteeError as error:
        db.rollback()
        typed = TypedEntry("/label", (TypedField("label", _("Name der Fassung"), form.label, 200),))
        return refuse_typed(request, ctx, db, version, error, typed)
    db.commit()
    flash(request, _("Name der Fassung gespeichert."))
    return redirect_to(version_page(ctx, version))


@router.post(
    "/bylaws/{committee_bylaw_id}/versions/{committee_bylaw_version_id}/delete",
    response_model=None,
)
def delete_version_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    bylaw: BylawByPath,
    version: VersionByPath,
) -> RedirectResponse:
    """Deletes a draft.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param bylaw: Regulation from the path.
    :param version: Version from the path.
    :return: Redirect to the regulation, with a toast; a toast with the reason for a version that
        is no draft.
    """
    try:
        bylaws.delete_version(db, version)
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, version_page(ctx, version))
    db.commit()
    flash(request, _("Entwurf gelöscht."))
    return redirect_to(bylaw_page(ctx, bylaw))


@router.post(
    "/bylaws/{committee_bylaw_id}/versions/{committee_bylaw_version_id}/adopt", response_model=None
)
def adopt_version_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    version: VersionByPath,
    form: Annotated[AdoptForm, Form()],
) -> RedirectResponse:
    """Marks a draft as adopted by a body on a day, optionally with the decision.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param version: Version from the path.
    :param form: Day, body and the id of a decision.
    :return: Redirect to the version, with a toast.
    """
    try:
        decision_id = None
        if form.decision.strip():
            try:
                decision_id = decision_in_group(
                    db,
                    ctx.group,
                    uuid.UUID(form.decision.strip()),
                    can_confidential=ctx.can(CONFIDENTIAL),
                ).id
            except (LookupError, ValueError):
                raise CommitteeError(_("Der Beschluss wurde nicht gefunden."), "decision") from None
        bylaws.adopt_version(
            db,
            version,
            adopted_on=parse_date(form.adopted_on, "adopted_on"),
            adopted_by=form.adopted_by,
            decision_id=decision_id,
        )
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, version_page(ctx, version))
    db.commit()
    flash(request, _("Fassung als beschlossen eingetragen."))
    return redirect_to(version_page(ctx, version))


@router.post(
    "/bylaws/{committee_bylaw_id}/versions/{committee_bylaw_version_id}/force", response_model=None
)
def put_in_force_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    version: VersionByPath,
    form: Annotated[ForceForm, Form()],
) -> RedirectResponse:
    """Puts an adopted version in force; the one in force until now is superseded.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param version: Version from the path.
    :param form: First day it applies.
    :return: Redirect to the version, with a toast.
    """
    try:
        bylaws.put_in_force(
            db, version, in_force_from=parse_date(form.in_force_from, "in_force_from")
        )
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, version_page(ctx, version))
    db.commit()
    flash(request, _("Fassung in Kraft gesetzt."))
    return redirect_to(version_page(ctx, version))


# --- Forms of the shared dialog --------------------------------------------------------------


@router.get(
    "/bylaws/{committee_bylaw_id}/versions/{committee_bylaw_version_id}/form/{form_name}",
    response_class=HTMLResponse,
)
def show_form(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    version: VersionByPath,
    form_name: str,
    pos: Annotated[int | None, Query(ge=0, le=100_000)] = None,
    index: Annotated[int | None, Query(ge=0, le=100_000)] = None,
) -> HTMLResponse:
    """Returns the content of the dialog for one form (htmx), for a draft only.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param version: Version from the path.
    :param form_name: One of ``FORM_KINDS``.
    :param pos: Place of the section to change; none adds one (``section``) or names the section a
        paragraph belongs to (``paragraph``).
    :param index: Place of the paragraph to change; none adds one.
    :return: The form without the page around it.
    :raises HTTPException: 404 for an unknown form, a place that does not exist or a version that
        is no draft and for adopting or putting in force at the wrong step.
    """
    if form_name not in FORM_KINDS:
        raise not_found()
    outline = load_outline(db, version)
    context: dict = {
        "ctx": ctx,
        "form": form_name,
        "version": version,
        "page": version_page(ctx, version),
        "stamp": outline_stamp(version),
        "has_content": bool(outline),
    }
    needs_draft = form_name in ("section", "paragraph", "paste", "label")
    if needs_draft and version.status != BylawStatus.DRAFT:
        raise not_found()
    if form_name == "section":
        if pos is None:
            context |= {
                "number": _next_number([each[0] for each in outline]),
                "heading": "",
                "place": _place_of(None),
            }
        else:
            section = _section_at(outline, pos)
            context |= {
                "pos": pos,
                "number": section[0],
                "heading": section[1] or "",
                "place": _place_of(section),
            }
    elif form_name == "paragraph":
        section = _section_at(outline, pos if pos is not None else -1)
        context |= {"pos": pos, "section_number": section[0]}
        if index is None:
            context |= {
                "number": _next_number([each[0] for each in section[2]]),
                "text": "",
                "place": _place_of(section, adds=True),
            }
        else:
            paragraph = _paragraph_at(section, index)
            context |= {
                "index": index,
                "number": paragraph[0] or "",
                "text": paragraph[1],
                "place": _place_of(section, paragraph),
            }
    elif form_name == "label":
        context["label"] = version.label or ""
    elif form_name == "adopt":
        if version.status != BylawStatus.DRAFT:
            raise not_found()
        context |= {
            "today": today().isoformat(),
            "decisions": [
                (row.decision.id, decision_number(row.decision), row.meeting_day, row.decision.text)
                for row in list_decisions(
                    db, ctx.group, ctx.can(CONFIDENTIAL), limit=MAX_DECISION_CHOICES
                )
            ],
        }
    elif form_name == "force":
        if version.status != BylawStatus.ADOPTED:
            raise not_found()
        context["today"] = today().isoformat()
    return templates.TemplateResponse(request, "ausschuss/bylaw_form.html", context)


# --- Sections and paragraphs -----------------------------------------------------------------

_VERSION = "/bylaws/{committee_bylaw_id}/versions/{committee_bylaw_version_id}"


@router.post(_VERSION + "/sections", response_model=None)
def add_section_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    version: VersionByPath,
    form: Annotated[SectionForm, Form()],
) -> HTMLResponse | RedirectResponse:
    """Adds a section at the end of the outline.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param version: Version from the path.
    :param form: Number and heading.
    :return: Redirect to the new section, or the page with the entry when it was refused.
    """

    def change(outline: Outline) -> tuple[Outline, str]:
        outline.append([form.number, form.heading, []])
        return outline, f"section-{len(outline) - 1}"

    return change_outline(
        request,
        ctx,
        db,
        version,
        form.stamp,
        change,
        _("§ {number} hinzugefügt.").format(number=form.number.strip()),
        typed_section("/sections", form),
    )


@router.post(_VERSION + "/sections/{pos}", response_model=None)
def change_section_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    version: VersionByPath,
    pos: int,
    form: Annotated[SectionForm, Form()],
) -> HTMLResponse | RedirectResponse:
    """Changes number and heading of a section.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param version: Version from the path.
    :param pos: Place of the section.
    :param form: Number and heading.
    :return: Redirect to the section, with a toast, or the page with the entry when refused.
    """

    def change(outline: Outline) -> tuple[Outline, str]:
        section = _section_at(outline, pos)
        section[0], section[1] = form.number, form.heading
        return outline, f"section-{pos}"

    return change_outline(
        request,
        ctx,
        db,
        version,
        form.stamp,
        change,
        _("Paragraph gespeichert."),
        typed_section(f"/sections/{pos}", form),
    )


@router.post(_VERSION + "/sections/{pos}/delete", response_model=None)
def remove_section_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    version: VersionByPath,
    pos: int,
    form: Annotated[StampForm, Form()],
) -> HTMLResponse | RedirectResponse:
    """Removes a section with its paragraphs.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param version: Version from the path.
    :param pos: Place of the section.
    :param form: The stamp of the outline the person saw.
    :return: Redirect to the version, with a toast.
    """

    def change(outline: Outline) -> tuple[Outline, str]:
        _section_at(outline, pos)
        del outline[pos]
        return outline, ""

    return change_outline(request, ctx, db, version, form.stamp, change, _("Paragraph entfernt."))


@router.post(_VERSION + "/sections/{pos}/move", response_model=None)
def move_section_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    version: VersionByPath,
    pos: int,
    form: Annotated[MoveForm, Form()],
) -> HTMLResponse | RedirectResponse:
    """Moves a section one place up or down.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param version: Version from the path.
    :param pos: Place of the section.
    :param form: The direction.
    :return: Redirect to the section at its new place.
    """

    def change(outline: Outline) -> tuple[Outline, str]:
        _section_at(outline, pos)
        order = moved(list(range(len(outline))), pos, form.direction)
        return [outline[each] for each in order], f"section-{order.index(pos)}"

    return change_outline(request, ctx, db, version, form.stamp, change, None)


@router.post(_VERSION + "/sections/{pos}/paragraphs", response_model=None)
def add_paragraph_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    version: VersionByPath,
    pos: int,
    form: Annotated[ParagraphForm, Form()],
) -> HTMLResponse | RedirectResponse:
    """Adds a paragraph at the end of a section.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param version: Version from the path.
    :param pos: Place of the section.
    :param form: Number and text.
    :return: Redirect to the section, with a toast, or the page with the text when refused.
    """

    def change(outline: Outline) -> tuple[Outline, str]:
        _section_at(outline, pos)[2].append([form.number.strip() or None, form.text])
        return outline, f"section-{pos}"

    return change_outline(
        request,
        ctx,
        db,
        version,
        form.stamp,
        change,
        _("Absatz hinzugefügt."),
        typed_paragraph(f"/sections/{pos}/paragraphs", form),
    )


@router.post(_VERSION + "/sections/{pos}/paragraphs/{index}", response_model=None)
def change_paragraph_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    version: VersionByPath,
    pos: int,
    index: int,
    form: Annotated[ParagraphForm, Form()],
) -> HTMLResponse | RedirectResponse:
    """Changes number and text of a paragraph.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param version: Version from the path.
    :param pos: Place of the section.
    :param index: Place of the paragraph.
    :param form: Number and text.
    :return: Redirect to the section, with a toast, or the page with the text when refused.
    """

    def change(outline: Outline) -> tuple[Outline, str]:
        paragraph = _paragraph_at(_section_at(outline, pos), index)
        paragraph[0], paragraph[1] = form.number.strip() or None, form.text
        return outline, f"section-{pos}"

    return change_outline(
        request,
        ctx,
        db,
        version,
        form.stamp,
        change,
        _("Absatz gespeichert."),
        typed_paragraph(f"/sections/{pos}/paragraphs/{index}", form),
    )


@router.post(_VERSION + "/sections/{pos}/paragraphs/{index}/delete", response_model=None)
def remove_paragraph_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    version: VersionByPath,
    pos: int,
    index: int,
    form: Annotated[StampForm, Form()],
) -> HTMLResponse | RedirectResponse:
    """Removes a paragraph.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param version: Version from the path.
    :param pos: Place of the section.
    :param index: Place of the paragraph.
    :param form: The stamp of the outline the person saw.
    :return: Redirect to the section, with a toast.
    """

    def change(outline: Outline) -> tuple[Outline, str]:
        section = _section_at(outline, pos)
        _paragraph_at(section, index)
        del section[2][index]
        return outline, f"section-{pos}"

    return change_outline(request, ctx, db, version, form.stamp, change, _("Absatz entfernt."))


@router.post(_VERSION + "/sections/{pos}/paragraphs/{index}/move", response_model=None)
def move_paragraph_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    version: VersionByPath,
    pos: int,
    index: int,
    form: Annotated[MoveForm, Form()],
) -> HTMLResponse | RedirectResponse:
    """Moves a paragraph one place up or down inside its section.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param version: Version from the path.
    :param pos: Place of the section.
    :param index: Place of the paragraph.
    :param form: The direction.
    :return: Redirect to the section.
    """

    def change(outline: Outline) -> tuple[Outline, str]:
        section = _section_at(outline, pos)
        _paragraph_at(section, index)
        order = moved(list(range(len(section[2]))), index, form.direction)
        section[2] = [section[2][each] for each in order]
        return outline, f"section-{pos}"

    return change_outline(request, ctx, db, version, form.stamp, change, None)


# --- Pasted text -----------------------------------------------------------------------------


@router.post(_VERSION + "/paste/preview", response_class=HTMLResponse)
def preview_paste(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    version: VersionByPath,
    text: Annotated[str, Form(max_length=bylaw_paste.MAX_PASTE)] = "",
    stamp: Annotated[str, Form()] = "",
) -> HTMLResponse:
    """Shows what the pasted text would become, without storing anything (htmx).

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param version: Version from the path.
    :param text: The pasted text.
    :param stamp: Stamp of the outline the person saw, handed on to the form that takes it over.
    :return: The preview with warnings and the form to take it over.
    :raises HTTPException: 404 for a version that is no draft.
    """
    if version.status != BylawStatus.DRAFT:
        raise not_found()
    return templates.TemplateResponse(
        request,
        "ausschuss/_bylaw_paste_preview.html",
        {
            "ctx": ctx,
            "version": version,
            "page": version_page(ctx, version),
            "parsed": bylaw_paste.parse_bylaw_text(text),
            "text": text,
            "stamp": stamp,
            "has_content": bool(bylaws.outline_of(db, version)),
        },
    )


@router.post(_VERSION + "/paste", response_model=None)
def apply_paste(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    version: VersionByPath,
    text: Annotated[str, Form(max_length=bylaw_paste.MAX_PASTE)] = "",
    stamp: Annotated[str, Form()] = "",
) -> HTMLResponse | RedirectResponse:
    """Replaces the outline of the draft by what the pasted text gives.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param version: Version from the path.
    :param text: The pasted text, as in the preview.
    :param stamp: Stamp of the outline the person saw.
    :return: Redirect to the version, with a toast, or the page with the text when it was refused.
    """
    typed = TypedEntry(
        "/paste",
        (TypedField("text", _("Text der Ordnung"), text, bylaw_paste.MAX_PASTE, rows=10),),
        stamp,
        replaces=True,
    )
    parsed = bylaw_paste.parse_bylaw_text(text)

    def change(_stored: Outline) -> tuple[Outline, str]:
        # Checked here, after the draft and its state: these reasons matter more
        if not parsed.sections:
            raise CommitteeError(_("Es wurde kein Paragraph (§) erkannt."))
        outline = [
            [
                section.number,
                section.heading,
                [[each.number, each.text] for each in section.paragraphs],
            ]
            for section in parsed.sections
        ]
        return outline, ""

    return change_outline(
        request,
        ctx,
        db,
        version,
        stamp,
        change,
        _("Text übernommen: {count} Paragraphen. Bitte noch einmal durchsehen.").format(
            count=len(parsed.sections)
        ),
        typed,
    )
